"""Zero-token tree-sitter gist & import fan-in builder."""

from __future__ import annotations

import ast
import hashlib
import os
import posixpath
import re
import tempfile
import threading
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from quadgate.contracts import CartridgeSpec, IndexedGist
from quadgate.index.sqlite_fts import (
    check_text_air_gap,
    is_sensitive_content,
    is_sensitive_file,
    is_sensitive_path,
)

_EXCLUDED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        "dist",
        "build",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        "target",
        ".tox",
        ".eggs",
        ".hg",
        ".svn",
        ".next",
        ".nuxt",
        ".svelte-kit",
        ".cache",
        ".turbo",
        ".vercel",
        ".parcel-cache",
        "out",
        "coverage",
        "vendor",
        ".cargo",
        ".gradle",
        "Pods",
        "DerivedData",
        "bin",
        "obj",
        "site-packages",
        "env",
        "tmp",
        ".idea",
        ".vscode",
        "playwright-report",
        "storybook-static",
        "AppData",
        "Application Data",
        "Local Settings",
        "Cloud SDK",
        "google-cloud-sdk",
        ".gcloud",
        ".local",
        ".npm",
        ".rustup",
        ".dotnet",
        "Program Files",
        "Program Files (x86)",
    }
)

_EXT_TO_LANG: dict[str, str] = {
    ".py": "python",
    ".pyi": "python",
    ".ts": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".tsx": "tsx",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".rs": "rust",
    ".go": "go",
    ".md": "markdown",
    ".markdown": "markdown",
    ".mdx": "markdown",
}

_SUPPORTED_EXTS: frozenset[str] = frozenset(_EXT_TO_LANG.keys())
_TS_EXTENSIONS: tuple[str, ...] = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".d.ts")
_TS_INDEX_EXTENSIONS: tuple[str, ...] = (
    "/index.ts",
    "/index.tsx",
    "/index.js",
    "/index.jsx",
)
_SAFE_DOTENV_NAMES: frozenset[str] = frozenset(
    {".env.example", ".env.sample", ".env.template"}
)
_PRIVATE_TAGS: tuple[str, ...] = (
    "[private]",
    "[confidential]",
    "[airgap]",
    "[tier-1]",
    "[tier1]",
    "[tier1-private]",
)

# Module-level parser cache: created once per language, never re-created per file.
_PARSER_CACHE: dict[str, Any] = {}
_PARSER_CACHE_LOCK = threading.Lock()
_THREAD_LOCAL_PARSERS = threading.local()

# Pre-compiled fallback & Markdown extraction regexes.
_RE_WS = re.compile(r"\s+")

_RE_PY_IMPORT = re.compile(r"^[ \t]*import[ \t]+([^\n#;]+)", re.MULTILINE)
_RE_PY_FROM = re.compile(
    r"^[ \t]*from[ \t]+(\.*[\w.]*)[ \t]+import[ \t]+([^\n#]+)", re.MULTILINE
)
_RE_PY_CLASS = re.compile(r"^[ \t]*class[ \t]+([A-Za-z_]\w*)", re.MULTILINE)
_RE_PY_DEF = re.compile(
    r"^[ \t]*(?:async[ \t]+)?def[ \t]+([A-Za-z_]\w*)[ \t]*(\([^)]*\))(?:[ \t]*->[ \t]*([^\n:#]+))?",
    re.MULTILINE,
)

_RE_TS_IMPORT_FROM = re.compile(
    r"""(?:import|export)\s+(?:type\s+)?(?:[^;'"]*?\s+from\s+)?['"]([^'"]+)['"]"""
)
_RE_TS_REQUIRE = re.compile(r"""\b(?:require|import)\s*\(\s*['"]([^'"]+)['"]\s*\)""")
_RE_TS_TYPE_DECL = re.compile(
    r"^[ \t]*(?:export[ \t]+(?:default[ \t]+)?)?(?:declare[ \t]+)?(?:abstract[ \t]+)?"
    r"(?:class|interface|type|enum)[ \t]+([A-Za-z_$][\w$]*)",
    re.MULTILINE,
)
_RE_TS_FUNC = re.compile(
    r"^[ \t]*(?:export[ \t]+(?:default[ \t]+)?)?(?:declare[ \t]+)?(?:async[ \t]+)?"
    r"function\*?[ \t]+([A-Za-z_$][\w$]*)[ \t]*(?:<[^>\n]*>)?[ \t]*(\([^)]*\))"
    r"(?:[ \t]*:[ \t]*([^\{\n;]+))?",
    re.MULTILINE,
)
_RE_TS_ARROW = re.compile(
    r"^[ \t]*(?:export[ \t]+)?(?:const|let|var)[ \t]+([A-Za-z_$][\w$]*)"
    r"(?:[ \t]*:[^=\n]+)?[ \t]*=[ \t]*(?:async[ \t]*)?(?:<[^>\n]*>)?[ \t]*"
    r"(\([^)]*\))(?:[ \t]*:[ \t]*([^=\n]+))?[ \t]*=>",
    re.MULTILINE,
)
_RE_TS_METHOD = re.compile(
    r"^[ \t]{2,}(?:public[ \t]+|private[ \t]+|protected[ \t]+|"
    r"static[ \t]+|readonly[ \t]+|async[ \t]+)*"
    r"([A-Za-z_$][\w$]*)[ \t]*(\([^)]*\))(?:[ \t]*:[ \t]*([^\{\n;]+))?[ \t]*\{",
    re.MULTILINE,
)
_TS_RESERVED_WORDS: frozenset[str] = frozenset(
    {"if", "for", "while", "switch", "catch", "constructor", "return", "else"}
)

_RE_RUST_USE = re.compile(
    r"^[ \t]*(?:pub(?:\([^)]*\))?[ \t]+)?use[ \t]+([^;]+);", re.MULTILINE
)
_RE_RUST_MOD = re.compile(
    r"^[ \t]*(?:pub(?:\([^)]*\))?[ \t]+)?mod[ \t]+([A-Za-z_]\w*)[ \t]*;", re.MULTILINE
)
_RE_RUST_TYPE = re.compile(
    r"^[ \t]*(?:pub(?:\([^)]*\))?[ \t]+)?(?:struct|enum|trait|type)[ \t]+([A-Za-z_]\w*)",
    re.MULTILINE,
)
_RE_RUST_FN = re.compile(
    r"^[ \t]*(?:pub(?:\([^)]*\))?[ \t]+)?(?:async[ \t]+)?(?:unsafe[ \t]+)?(?:const[ \t]+)?"
    r"(?:extern[ \t]+\"[^\"]+\"[ \t]+)?fn[ \t]+([A-Za-z_]\w*)[ \t]*(?:<[^>\n]*>)?[ \t]*"
    r"(\([^)]*\))(?:[ \t]*->[ \t]*([^\{\n;]+))?",
    re.MULTILINE,
)

_RE_GO_MOD = re.compile(r"^\s*module\s+(\S+)", re.MULTILINE)
_RE_GO_IMPORT_SINGLE = re.compile(
    r"""^[ \t]*import[ \t]+(?:[A-Za-z_.\w]*[ \t]+)?"([^"]+)" """, re.MULTILINE | re.VERBOSE
)
_RE_GO_IMPORT_BLOCK = re.compile(r"^[ \t]*import[ \t]*\(([^)]*)\)", re.MULTILINE | re.DOTALL)
_RE_GO_QUOTED = re.compile(r'"([^"]+)"')
_RE_GO_TYPE = re.compile(r"^[ \t]*type[ \t]+([A-Za-z_]\w*)\b", re.MULTILINE)
_RE_GO_FUNC = re.compile(
    r"^[ \t]*func[ \t]+(?:\([^)]+\)[ \t]+)?([A-Za-z_]\w*)[ \t]*(\([^)]*\))"
    r"(?:[ \t]*([^\{\n]+))?",
    re.MULTILINE,
)

_RE_MD_FENCE = re.compile(r"```.*?```|~~~.*?~~~", re.DOTALL)
_RE_MD_ATX = re.compile(r"^[ \t]{0,3}#{1,6}[ \t]+(.+?)[ \t]*#*[ \t]*$", re.MULTILINE)
_RE_MD_SETEXT = re.compile(r"^([^\n]+)\n[ \t]*([=-]{2,})[ \t]*$", re.MULTILINE)
_RE_MD_LINK = re.compile(r"""(?<!!)\[[^\]]+\]\(([^)\s]+)(?:\s+"[^"]*")?\)""")
_RE_MD_WIKI = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|[^\]]+)?\]\]")


@dataclass(slots=True)
class _ParsedRecord:
    rel_path: str
    content_hash: str
    language: str
    semantic_gist: str
    symbols: list[str]
    raw_imports: list[tuple[str, list[str]]]
    mtime_ns: int
    is_private_tier1: bool
    function_hashes: dict[str, str] = field(default_factory=dict)
    yield_boundary_count: dict[str, int] = field(default_factory=dict)
    yield_sites: dict[str, list[dict[str, Any]]] = field(default_factory=dict)


def _collapse_ws(text: str, limit: int = 320) -> str:
    if "\n" not in text and "\r" not in text and "\t" not in text and "  " not in text:
        collapsed = text.strip()
    else:
        collapsed = _RE_WS.sub(" ", text).strip()
    if len(collapsed) > limit:
        return collapsed[: limit - 3].rstrip() + "..."
    return collapsed


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Compile a workspace glob pattern to a POSIX path regex (handling **/* and tags)."""
    norm = pattern.replace("\\", "/").lstrip("./")
    parts: list[str] = ["^"]
    i = 0
    n = len(norm)
    while i < n:
        if norm[i : i + 3] == "**/":
            parts.append("(?:.+/)?")
            i += 3
        elif norm[i : i + 3] == "/**":
            parts.append("(?:/.*)?")
            i += 3
        elif norm[i : i + 2] == "**":
            parts.append(".*")
            i += 2
        elif norm[i] == "*":
            parts.append("[^/]*")
            i += 1
        elif norm[i] == "?":
            parts.append("[^/]")
            i += 1
        else:
            parts.append(re.escape(norm[i]))
            i += 1
    parts.append("$")
    return re.compile("".join(parts))


def _ensure_tslp_cache_dir() -> None:
    if os.environ.get("TREE_SITTER_LANGUAGE_PACK_CACHE_DIR"):
        return
    has_native_cache = bool(
        os.environ.get("LOCALAPPDATA") if os.name == "nt" else (os.environ.get("HOME") or os.environ.get("XDG_CACHE_HOME"))
    )
    if not has_native_cache:
        cache_dir = Path(tempfile.gettempdir()) / "quadgate-tslp-cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        os.environ["TREE_SITTER_LANGUAGE_PACK_CACHE_DIR"] = str(cache_dir)


def _get_ts_parser(language: str) -> Any | None:
    """Return a cached tree-sitter Parser for `language`, or None if unavailable."""
    with _PARSER_CACHE_LOCK:
        if language in _PARSER_CACHE:
            return _PARSER_CACHE[language]
        try:
            import tree_sitter_language_pack as tslp  # type: ignore[import-not-found,import-untyped]
        except ImportError:
            _PARSER_CACHE[language] = None
            return None
        if tslp is None or not hasattr(tslp, "get_parser"):
            _PARSER_CACHE[language] = None
            return None
        _ensure_tslp_cache_dir()
        try:
            parser = tslp.get_parser(cast(Any, language))
        except Exception:  # noqa: BLE001
            cache_dir = Path(tempfile.gettempdir()) / "quadgate-tslp-cache"
            cache_dir.mkdir(parents=True, exist_ok=True)
            os.environ["TREE_SITTER_LANGUAGE_PACK_CACHE_DIR"] = str(cache_dir)
            try:
                parser = tslp.get_parser(cast(Any, language))
            except Exception:  # noqa: BLE001
                _PARSER_CACHE[language] = None
                return None
        _PARSER_CACHE[language] = parser
        return parser


def _get_thread_ts_parser(language: str) -> Any | None:
    """Return a thread-safe cached tree-sitter Parser for `language`."""
    base_parser = _get_ts_parser(language)
    if base_parser is None or threading.current_thread() is threading.main_thread():
        return base_parser
    cache: dict[tuple[str, int], Any] | None = getattr(_THREAD_LOCAL_PARSERS, "parsers", None)
    if cache is None:
        cache = {}
        _THREAD_LOCAL_PARSERS.parsers = cache
    key = (language, id(base_parser))
    local_parser = cache.get(key)
    if local_parser is not None:
        return local_parser
    lang_obj = getattr(base_parser, "language", None)
    if lang_obj is None:
        return base_parser
    try:
        import tree_sitter

        local_parser = tree_sitter.Parser(lang_obj)
    except Exception:  # noqa: BLE001
        return base_parser
    cache[key] = local_parser
    return local_parser


def _strip_quotes(raw: str) -> str:
    s = raw.strip()
    for q in ('"""', "'''", '"', "'", "`"):
        if len(s) >= 2 * len(q) and s.startswith(q) and s.endswith(q):
            return s[len(q) : -len(q)]
    return s


def _dedup_preserve(items: list[str]) -> list[str]:
    if len(items) <= 1:
        return [x for x in items if x]
    return list(dict.fromkeys(x for x in items if x))


def _extract_leading_comments(text: str, prefixes: tuple[str, ...]) -> str:
    lines: list[str] = []
    in_block = False
    for raw_line in text.splitlines():
        s = raw_line.strip()
        if not s:
            if lines:
                break
            continue
        if in_block:
            if "*/" in s:
                cleaned = s.split("*/", 1)[0].lstrip("* ").strip()
                if cleaned:
                    lines.append(cleaned)
                break
            cleaned = s.lstrip("* ").strip()
            if cleaned:
                lines.append(cleaned)
            continue
        if s.startswith(("/**", "/*")):
            rest = s[3:] if s.startswith("/**") else s[2:]
            if "*/" in rest:
                cleaned = rest.split("*/", 1)[0].strip()
                if cleaned:
                    lines.append(cleaned)
                break
            cleaned = rest.lstrip("* ").strip()
            if cleaned:
                lines.append(cleaned)
            in_block = True
            continue
        matched = False
        for p in prefixes:
            if s.startswith(p):
                cleaned = s[len(p) :].strip()
                if cleaned:
                    lines.append(cleaned)
                matched = True
                break
        if not matched:
            break
    return _collapse_ws(" ".join(lines)) if lines else ""


def _expand_rust_use_tree(expr: str) -> list[str]:
    """Expand `crate::a::{b, c::d}` into flat Rust use paths."""
    cleaned = _RE_WS.sub(" ", expr.replace("\n", " ")).strip().rstrip(";")
    if "{" not in cleaned:
        path = cleaned.split(" as ", 1)[0].strip()
        return [path] if path and path != "*" else []

    results: list[str] = []

    def _walk(prefix: str, body: str) -> None:
        items: list[str] = []
        depth = 0
        start = 0
        for idx, ch in enumerate(body):
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            elif ch == "," and depth == 0:
                items.append(body[start:idx].strip())
                start = idx + 1
        tail = body[start:].strip()
        if tail:
            items.append(tail)
        for item in items:
            if not item or item == "*":
                continue
            if "{" in item:
                sub_prefix, sub_rest = item.split("{", 1)
                sub_prefix = sub_prefix.strip().rstrip(":")
                sub_body = sub_rest.rsplit("}", 1)[0]
                joined = (
                    f"{prefix}::{sub_prefix}"
                    if prefix and sub_prefix
                    else (prefix or sub_prefix)
                )
                _walk(joined, sub_body)
            else:
                leaf = item.split(" as ", 1)[0].strip()
                if leaf == "self":
                    if prefix:
                        results.append(prefix)
                elif leaf and leaf != "*":
                    results.append(f"{prefix}::{leaf}" if prefix else leaf)

    head, rest = cleaned.split("{", 1)
    head = head.strip().rstrip(":")
    inner = rest.rsplit("}", 1)[0]
    _walk(head, inner)
    return results


def _normalize_md_link(raw_target: str) -> str | None:
    target = raw_target.strip().strip("<>")
    if not target or target.startswith("#"):
        return None
    lower = target.lower()
    if lower.startswith(("http://", "https://", "mailto:", "tel:", "data:", "javascript:")):
        return None
    target = target.split("#", 1)[0].split("?", 1)[0].strip()
    return target or None


def _read_bytes(path: str, max_bytes: int = 524_288) -> bytes:
    with open(path, "rb") as fh:
        return fh.read(max_bytes)


# ---------------------------------------------------------------------------
# Tree-sitter per-language extractors
# ---------------------------------------------------------------------------


def _ts_extract_python(
    root: Any, data: bytes
) -> tuple[str, list[str], list[tuple[str, list[str]]]]:
    docstring = ""
    symbols: list[str] = []
    imports: list[tuple[str, list[str]]] = []

    def _collect_func(fn_node: Any) -> None:
        name_node = fn_node.child_by_field_name("name")
        if name_node is None:
            return
        name = data[name_node.start_byte : name_node.end_byte].decode("utf-8", "replace")
        if name.startswith("_"):
            return
        for ch in reversed(fn_node.children):
            if ch.type == ":":
                sig = _collapse_ws(
                    data[name_node.start_byte : ch.start_byte].decode("utf-8", "replace"),
                    200,
                )
                if sig:
                    symbols.append(sig)
                    return
                break
        params_node = fn_node.child_by_field_name("parameters")
        params = (
            _collapse_ws(
                data[params_node.start_byte : params_node.end_byte].decode("utf-8", "replace"),
                120,
            )
            if params_node is not None
            else "()"
        )
        ret_node = fn_node.child_by_field_name("return_type")
        ret = (
            " -> "
            + _collapse_ws(
                data[ret_node.start_byte : ret_node.end_byte].decode("utf-8", "replace"),
                60,
            )
            if ret_node is not None
            else ""
        )
        symbols.append(f"{name}{params}{ret}")

    for child in root.children:
        ctype = child.type
        if ctype == "expression_statement" and not docstring:
            ch0 = child.children[0] if child.children else None
            if ch0 is not None and ch0.type == "string":
                docstring = _collapse_ws(
                    _strip_quotes(data[ch0.start_byte : ch0.end_byte].decode("utf-8", "replace"))
                )
                continue
        elif ctype == "string" and not docstring:
            docstring = _collapse_ws(
                _strip_quotes(data[child.start_byte : child.end_byte].decode("utf-8", "replace"))
            )
            continue

        if ctype == "decorated_definition":
            defn = child.child_by_field_name("definition")
            if defn is None:
                for sub in child.children:
                    if sub.type in ("class_definition", "function_definition"):
                        defn = sub
                        break
            if defn is None:
                continue
            child = defn
            ctype = defn.type

        if ctype == "import_statement":
            for sub in child.children:
                if sub.type == "dotted_name":
                    imports.append(
                        (data[sub.start_byte : sub.end_byte].decode("utf-8", "replace"), [])
                    )
                elif sub.type == "aliased_import":
                    nm = sub.child_by_field_name("name")
                    if nm is not None:
                        imports.append(
                            (data[nm.start_byte : nm.end_byte].decode("utf-8", "replace"), [])
                        )
        elif ctype == "import_from_statement":
            mod_node = child.child_by_field_name("module_name")
            mod_text = (
                data[mod_node.start_byte : mod_node.end_byte].decode("utf-8", "replace").strip()
                if mod_node is not None
                else ""
            )
            imported_names: list[str] = []
            seen_import_kw = False
            for sub in child.children:
                st = sub.type
                if st == "import":
                    seen_import_kw = True
                elif seen_import_kw:
                    if st == "dotted_name":
                        imported_names.append(
                            data[sub.start_byte : sub.end_byte].decode("utf-8", "replace").strip()
                        )
                    elif st == "aliased_import":
                        nm = sub.child_by_field_name("name")
                        if nm is not None:
                            imported_names.append(
                                data[nm.start_byte : nm.end_byte].decode("utf-8", "replace").strip()
                            )
            if mod_text.endswith(".") and imported_names:
                for name in imported_names:
                    imports.append((f"{mod_text}{name}", []))
            elif mod_text:
                imports.append((mod_text, imported_names))
        elif ctype == "class_definition":
            name_node = child.child_by_field_name("name")
            if name_node is not None:
                cname = data[name_node.start_byte : name_node.end_byte].decode("utf-8", "replace")
                if not cname.startswith("_"):
                    symbols.append(cname)
                body = child.child_by_field_name("body")
                if body is not None:
                    for member in body.children:
                        mtype = member.type
                        if mtype == "expression_statement" and not docstring:
                            m0 = member.children[0] if member.children else None
                            if m0 is not None and m0.type == "string":
                                docstring = _collapse_ws(
                                    _strip_quotes(
                                        data[m0.start_byte : m0.end_byte].decode("utf-8", "replace")
                                    )
                                )
                                continue
                        elif mtype == "string" and not docstring:
                            docstring = _collapse_ws(
                                _strip_quotes(
                                    data[member.start_byte : member.end_byte].decode(
                                        "utf-8", "replace"
                                    )
                                )
                            )
                            continue
                        if mtype == "decorated_definition":
                            defn = member.child_by_field_name("definition")
                            if defn is not None and defn.type == "function_definition":
                                _collect_func(defn)
                        elif mtype == "function_definition":
                            _collect_func(member)
        elif ctype == "function_definition":
            _collect_func(child)
            if not docstring:
                body = child.child_by_field_name("body")
                if body is not None and body.children:
                    first = body.children[0]
                    if first.type == "expression_statement" and first.children:
                        f0 = first.children[0]
                        if f0.type == "string":
                            docstring = _collapse_ws(
                                _strip_quotes(
                                    data[f0.start_byte : f0.end_byte].decode("utf-8", "replace")
                                )
                            )
                    elif first.type == "string":
                        docstring = _collapse_ws(
                            _strip_quotes(
                                data[first.start_byte : first.end_byte].decode("utf-8", "replace")
                            )
                        )

    return docstring, _dedup_preserve(symbols), imports


def _ts_extract_js_ts(
    root: Any, data: bytes, text: str
) -> tuple[str, list[str], list[tuple[str, list[str]]]]:
    gist = _extract_leading_comments(text, ("//",))
    symbols: list[str] = []
    imports: list[tuple[str, list[str]]] = []

    def _nt(n: Any) -> str:
        return data[n.start_byte : n.end_byte].decode("utf-8", "replace")

    def _fn_sig(fn_node: Any, name: str) -> str:
        params_node = fn_node.child_by_field_name("parameters")
        params = _collapse_ws(_nt(params_node), 120) if params_node is not None else "()"
        ret_node = fn_node.child_by_field_name("return_type")
        ret = _collapse_ws(_nt(ret_node), 60) if ret_node is not None else ""
        if ret and not ret.startswith(":"):
            ret = f": {ret}"
        return f"{name}{params}{ret}"

    def _scan_requires(node: Any) -> None:
        stack = [node]
        while stack:
            cur = stack.pop()
            if cur.type == "call_expression":
                fn = cur.child_by_field_name("function")
                args = cur.child_by_field_name("arguments")
                if fn is not None and args is not None and _nt(fn) in ("require", "import"):
                    for arg in args.children:
                        if arg.type == "string":
                            spec = _strip_quotes(_nt(arg))
                            if spec:
                                imports.append((spec, []))
            stack.extend(cur.children)

    def _handle_decl(node: Any) -> None:
        ntype = node.type
        if ntype in ("class_declaration", "abstract_class_declaration"):
            name_node = node.child_by_field_name("name")
            if name_node is not None:
                symbols.append(_nt(name_node))
            body = node.child_by_field_name("body")
            if body is not None:
                for mem in body.children:
                    if mem.type == "method_definition":
                        mn = mem.child_by_field_name("name")
                        if mn is not None:
                            mname = _nt(mn)
                            if mname != "constructor" and not mname.startswith("#"):
                                symbols.append(_fn_sig(mem, mname))
        elif ntype in ("interface_declaration", "type_alias_declaration", "enum_declaration"):
            name_node = node.child_by_field_name("name")
            if name_node is not None:
                symbols.append(_nt(name_node))
        elif ntype in ("function_declaration", "generator_function_declaration"):
            name_node = node.child_by_field_name("name")
            if name_node is not None:
                symbols.append(_fn_sig(node, _nt(name_node)))
        elif ntype in ("lexical_declaration", "variable_declaration"):
            for sub in node.children:
                if sub.type == "variable_declarator":
                    nm = sub.child_by_field_name("name")
                    val = sub.child_by_field_name("value")
                    if nm is not None and val is not None:
                        if val.type in ("arrow_function", "function_expression", "function"):
                            symbols.append(_fn_sig(val, _nt(nm)))
                        elif val.type == "call_expression":
                            _scan_requires(val)

    has_dyn = "require(" in text or "import(" in text
    for child in root.children:
        ctype = child.type
        if ctype == "import_statement":
            src = child.child_by_field_name("source")
            if src is not None:
                spec = _strip_quotes(_nt(src))
                if spec:
                    imports.append((spec, []))
        elif ctype == "export_statement":
            src = child.child_by_field_name("source")
            if src is not None:
                spec = _strip_quotes(_nt(src))
                if spec:
                    imports.append((spec, []))
            decl = child.child_by_field_name("declaration")
            if decl is not None:
                _handle_decl(decl)
            else:
                for sub in child.children:
                    if sub.type in (
                        "class_declaration",
                        "interface_declaration",
                        "type_alias_declaration",
                        "enum_declaration",
                        "function_declaration",
                        "lexical_declaration",
                    ):
                        _handle_decl(sub)
        else:
            _handle_decl(child)
            if has_dyn and ctype not in (
                "class_declaration",
                "interface_declaration",
                "type_alias_declaration",
            ):
                _scan_requires(child)

    return gist, _dedup_preserve(symbols), imports


def _ts_extract_rust(
    root: Any, data: bytes, text: str
) -> tuple[str, list[str], list[tuple[str, list[str]]]]:
    gist = _extract_leading_comments(text, ("//!", "///", "//"))
    symbols: list[str] = []
    imports: list[tuple[str, list[str]]] = []
    doc_lines: list[str] = []

    def _nt(n: Any) -> str:
        return data[n.start_byte : n.end_byte].decode("utf-8", "replace")

    def _fn_sig(fn_node: Any) -> None:
        nm = fn_node.child_by_field_name("name")
        if nm is None:
            return
        params_node = fn_node.child_by_field_name("parameters")
        params = _collapse_ws(_nt(params_node), 120) if params_node is not None else "()"
        ret_node = fn_node.child_by_field_name("return_type")
        ret = f" -> {_collapse_ws(_nt(ret_node), 60)}" if ret_node is not None else ""
        symbols.append(f"{_nt(nm)}{params}{ret}")

    for child in root.children:
        ctype = child.type
        if ctype == "line_comment" and not gist:
            raw = _nt(child).strip()
            if raw.startswith(("///", "//!")):
                cleaned = raw[3:].strip()
                if cleaned:
                    doc_lines.append(cleaned)
        elif ctype == "use_declaration":
            arg = child.child_by_field_name("argument")
            if arg is not None:
                for path in _expand_rust_use_tree(_nt(arg)):
                    imports.append((path, []))
        elif ctype == "mod_item":
            nm = child.child_by_field_name("name")
            body = child.child_by_field_name("body")
            if nm is not None and body is None:
                imports.append((f"mod::{_nt(nm)}", []))
        elif ctype in ("struct_item", "enum_item", "trait_item", "type_item"):
            nm = child.child_by_field_name("name")
            if nm is not None:
                symbols.append(_nt(nm))
        elif ctype in ("function_item", "function_signature_item"):
            _fn_sig(child)
        elif ctype == "impl_item":
            body = child.child_by_field_name("body")
            if body is not None:
                for mem in body.children:
                    if mem.type in ("function_item", "function_signature_item"):
                        _fn_sig(mem)

    if not gist and doc_lines:
        gist = _collapse_ws(" ".join(doc_lines[:4]))
    return gist, _dedup_preserve(symbols), imports


def _ts_extract_go(
    root: Any, data: bytes, text: str
) -> tuple[str, list[str], list[tuple[str, list[str]]]]:
    gist = _extract_leading_comments(text, ("//",))
    symbols: list[str] = []
    imports: list[tuple[str, list[str]]] = []

    def _nt(n: Any) -> str:
        return data[n.start_byte : n.end_byte].decode("utf-8", "replace")

    def _collect_import_specs(node: Any) -> None:
        for ch in node.children:
            if ch.type == "import_spec":
                p = ch.child_by_field_name("path")
                if p is not None:
                    spec = _strip_quotes(_nt(p))
                    if spec:
                        imports.append((spec, []))
            elif ch.type == "import_spec_list":
                _collect_import_specs(ch)

    for child in root.children:
        ctype = child.type
        if ctype == "import_declaration":
            _collect_import_specs(child)
        elif ctype == "type_declaration":
            for sub in child.children:
                if sub.type == "type_spec":
                    nm = sub.child_by_field_name("name")
                    if nm is not None:
                        symbols.append(_nt(nm))
        elif ctype in ("function_declaration", "method_declaration"):
            nm = child.child_by_field_name("name")
            if nm is None:
                continue
            params_node = child.child_by_field_name("parameters")
            params = _collapse_ws(_nt(params_node), 120) if params_node is not None else "()"
            res_node = child.child_by_field_name("result")
            res = f" {_collapse_ws(_nt(res_node), 60)}" if res_node is not None else ""
            symbols.append(f"{_nt(nm)}{params}{res}")

    return gist, _dedup_preserve(symbols), imports


def _ts_extract_markdown(
    root: Any, data: bytes, text: str
) -> tuple[str, list[str], list[tuple[str, list[str]]]]:
    headings: list[str] = []
    imports: list[tuple[str, list[str]]] = []

    stack = [root]
    while stack:
        cur = stack.pop()
        ctype = cur.type
        if ctype in ("atx_heading", "setext_heading"):
            hc = cur.child_by_field_name("heading_content")
            if hc is not None:
                raw = data[hc.start_byte : hc.end_byte].decode("utf-8", "replace")
            else:
                raw = data[cur.start_byte : cur.end_byte].decode("utf-8", "replace").lstrip("#")
            cleaned = _collapse_ws(raw, 120)
            if cleaned:
                headings.append(cleaned)
            continue
        if ctype == "inline":
            line_txt = data[cur.start_byte : cur.end_byte].decode("utf-8", "replace")
            if "](" in line_txt:
                for m in _RE_MD_LINK.finditer(line_txt):
                    norm = _normalize_md_link(m.group(1))
                    if norm:
                        imports.append((norm, []))
            if "[[" in line_txt:
                for m in _RE_MD_WIKI.finditer(line_txt):
                    wiki = m.group(1).strip()
                    if wiki:
                        imports.append((f"[[{wiki}]]", []))
            continue
        if ctype in ("fenced_code_block", "indented_code_block"):
            continue
        stack.extend(reversed(cur.children))

    gist = _collapse_ws(" | ".join(headings)) if headings else _collapse_ws(text, 200)
    return gist, _dedup_preserve(headings), imports


# ---------------------------------------------------------------------------
# Stdlib AST & Regex Fallbacks
# ---------------------------------------------------------------------------


def _fallback_extract_python_regex(
    text: str,
) -> tuple[str, list[str], list[tuple[str, list[str]]]]:
    symbols: list[str] = []
    imports: list[tuple[str, list[str]]] = []
    for m in _RE_PY_IMPORT.finditer(text):
        for part in m.group(1).split(","):
            mod = part.strip().split(" as ", 1)[0].strip()
            if mod:
                imports.append((mod, []))
    for m in _RE_PY_FROM.finditer(text):
        mod = m.group(1).strip()
        raw_names = [
            p.strip().split(" as ", 1)[0].strip()
            for p in m.group(2).strip("()").split(",")
            if p.strip() and p.strip() != "*"
        ]
        if mod.endswith(".") and raw_names:
            for nm in raw_names:
                imports.append((f"{mod}{nm}", []))
        elif mod:
            imports.append((mod, raw_names))
    for m in _RE_PY_CLASS.finditer(text):
        name = m.group(1)
        if not name.startswith("_"):
            symbols.append(name)
    for m in _RE_PY_DEF.finditer(text):
        name = m.group(1)
        if name.startswith("_"):
            continue
        params = _collapse_ws(m.group(2), 120)
        ret = f" -> {_collapse_ws(m.group(3), 60)}" if m.group(3) else ""
        symbols.append(f"{name}{params}{ret}")
    gist = _extract_leading_comments(text, ("#",))
    return gist, _dedup_preserve(symbols), imports


def _ast_expr_str(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Constant):
        return repr(node.value)
    return ast.unparse(node)


def _format_py_ast_sig(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    args = fn.args
    parts: list[str] = []
    pos_all = list(args.posonlyargs) + list(args.args)
    defaults = [None] * (len(pos_all) - len(args.defaults)) + list(args.defaults)
    for idx, (arg, default) in enumerate(zip(pos_all, defaults)):
        item = arg.arg
        if arg.annotation is not None:
            item += f": {_ast_expr_str(arg.annotation)}"
        if default is not None:
            item += f" = {_ast_expr_str(default)}"
        parts.append(item)
        if args.posonlyargs and idx == len(args.posonlyargs) - 1:
            parts.append("/")
    if args.vararg is not None:
        v = f"*{args.vararg.arg}"
        if args.vararg.annotation is not None:
            v += f": {_ast_expr_str(args.vararg.annotation)}"
        parts.append(v)
    elif args.kwonlyargs:
        parts.append("*")
    for arg, default in zip(args.kwonlyargs, args.kw_defaults):
        item = arg.arg
        if arg.annotation is not None:
            item += f": {_ast_expr_str(arg.annotation)}"
        if default is not None:
            item += f" = {_ast_expr_str(default)}"
        parts.append(item)
    if args.kwarg is not None:
        k = f"**{args.kwarg.arg}"
        if args.kwarg.annotation is not None:
            k += f": {_ast_expr_str(args.kwarg.annotation)}"
        parts.append(k)
    ret = f" -> {_ast_expr_str(fn.returns)}" if fn.returns is not None else ""
    return f"{fn.name}({', '.join(parts)}){ret}"


def _fallback_extract_python(
    text: str,
) -> tuple[str, list[str], list[tuple[str, list[str]]]]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return _fallback_extract_python_regex(text)

    docstring = _collapse_ws(ast.get_docstring(tree) or "")
    symbols: list[str] = []
    imports: list[tuple[str, list[str]]] = []

    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append((alias.name, []))
        elif isinstance(node, ast.ImportFrom):
            prefix = "." * node.level + (node.module or "")
            names = [alias.name for alias in node.names if alias.name != "*"]
            if node.module is None and names:
                for nm in names:
                    imports.append((f"{prefix}{nm}", []))
            elif prefix:
                imports.append((prefix, names))
        elif isinstance(node, ast.ClassDef):
            if not node.name.startswith("_"):
                symbols.append(node.name)
            if not docstring:
                docstring = _collapse_ws(ast.get_docstring(node) or "")
            for mem in node.body:
                if isinstance(mem, (ast.FunctionDef, ast.AsyncFunctionDef)) and not mem.name.startswith("_"):
                    symbols.append(_format_py_ast_sig(mem))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if not node.name.startswith("_"):
                symbols.append(_format_py_ast_sig(node))
            if not docstring:
                docstring = _collapse_ws(ast.get_docstring(node) or "")

    return docstring, _dedup_preserve(symbols), imports


def _fallback_extract_js_ts(
    text: str,
) -> tuple[str, list[str], list[tuple[str, list[str]]]]:
    gist = _extract_leading_comments(text, ("//",))
    imports: list[tuple[str, list[str]]] = []
    for m in _RE_TS_IMPORT_FROM.finditer(text):
        imports.append((m.group(1), []))
    for m in _RE_TS_REQUIRE.finditer(text):
        imports.append((m.group(1), []))

    symbols: list[str] = []
    for m in _RE_TS_TYPE_DECL.finditer(text):
        symbols.append(m.group(1))
    for m in _RE_TS_FUNC.finditer(text):
        ret = f": {_collapse_ws(m.group(3), 60)}" if m.group(3) else ""
        symbols.append(f"{m.group(1)}{_collapse_ws(m.group(2), 120)}{ret}")
    for m in _RE_TS_ARROW.finditer(text):
        ret = f": {_collapse_ws(m.group(3), 60)}" if m.group(3) else ""
        symbols.append(f"{m.group(1)}{_collapse_ws(m.group(2), 120)}{ret}")
    for m in _RE_TS_METHOD.finditer(text):
        name = m.group(1)
        if name in _TS_RESERVED_WORDS or name.startswith("#"):
            continue
        ret = f": {_collapse_ws(m.group(3), 60)}" if m.group(3) else ""
        symbols.append(f"{name}{_collapse_ws(m.group(2), 120)}{ret}")
    return gist, _dedup_preserve(symbols), imports


def _fallback_extract_rust(
    text: str,
) -> tuple[str, list[str], list[tuple[str, list[str]]]]:
    gist = _extract_leading_comments(text, ("//!", "///", "//"))
    imports: list[tuple[str, list[str]]] = []
    for m in _RE_RUST_USE.finditer(text):
        for path in _expand_rust_use_tree(m.group(1)):
            imports.append((path, []))
    for m in _RE_RUST_MOD.finditer(text):
        imports.append((f"mod::{m.group(1)}", []))

    symbols: list[str] = []
    for m in _RE_RUST_TYPE.finditer(text):
        symbols.append(m.group(1))
    for m in _RE_RUST_FN.finditer(text):
        ret = f" -> {_collapse_ws(m.group(3), 60)}" if m.group(3) else ""
        symbols.append(f"{m.group(1)}{_collapse_ws(m.group(2), 120)}{ret}")
    return gist, _dedup_preserve(symbols), imports


def _fallback_extract_go(
    text: str,
) -> tuple[str, list[str], list[tuple[str, list[str]]]]:
    gist = _extract_leading_comments(text, ("//",))
    imports: list[tuple[str, list[str]]] = []
    for m in _RE_GO_IMPORT_SINGLE.finditer(text):
        imports.append((m.group(1), []))
    for m in _RE_GO_IMPORT_BLOCK.finditer(text):
        for q in _RE_GO_QUOTED.finditer(m.group(1)):
            imports.append((q.group(1), []))

    symbols: list[str] = []
    for m in _RE_GO_TYPE.finditer(text):
        symbols.append(m.group(1))
    for m in _RE_GO_FUNC.finditer(text):
        res = f" {_collapse_ws(m.group(3), 60)}" if m.group(3) else ""
        symbols.append(f"{m.group(1)}{_collapse_ws(m.group(2), 120)}{res}")
    return gist, _dedup_preserve(symbols), imports


def _fallback_extract_markdown(
    text: str,
) -> tuple[str, list[str], list[tuple[str, list[str]]]]:
    stripped = _RE_MD_FENCE.sub("", text)
    headings: list[str] = []
    for m in _RE_MD_ATX.finditer(stripped):
        h = _collapse_ws(m.group(1), 120)
        if h:
            headings.append(h)
    for m in _RE_MD_SETEXT.finditer(stripped):
        h = _collapse_ws(m.group(1), 120)
        if h and not h.startswith("#"):
            headings.append(h)

    imports: list[tuple[str, list[str]]] = []
    if "](" in stripped:
        for m in _RE_MD_LINK.finditer(stripped):
            norm = _normalize_md_link(m.group(1))
            if norm:
                imports.append((norm, []))
    if "[[" in stripped:
        for m in _RE_MD_WIKI.finditer(stripped):
            wiki = m.group(1).strip()
            if wiki:
                imports.append((f"[[{wiki}]]", []))

    gist = _collapse_ws(" | ".join(headings)) if headings else _collapse_ws(stripped, 200)
    return gist, _dedup_preserve(headings), imports


# ---------------------------------------------------------------------------
# Normalized Per-Function AST Hashing & Yield-Boundary Extraction
# ---------------------------------------------------------------------------

_COMMENT_NODE_TYPES: frozenset[str] = frozenset(
    {"comment", "line_comment", "block_comment", "doc_comment", "html_comment"}
)
_TRAILING_COMMA_PARENT_TYPES: frozenset[str] = frozenset(
    {"parameters", "formal_parameters", "parameter_list", "argument_list", "arguments"}
)
_STRING_CONTENT_NODE_TYPES: frozenset[str] = frozenset(
    {"string_content", "string_fragment"}
)
_LOCK_CALLEE_NAMES: frozenset[str] = frozenset(
    {
        "acquire",
        "acquire_lock",
        "lock",
        "rlock",
        "mutex",
        "try_lock",
        "trylock",
        "read_lock",
        "write_lock",
    }
)
_TX_CALLEE_NAMES: frozenset[str] = frozenset(
    {"begin", "begin_tx", "commit", "rollback", "transaction", "atomic"}
)
_SYNC_IO_CALLEE_NAMES: frozenset[str] = frozenset(
    {
        "fetch",
        "execute",
        "executemany",
        "exec",
        "query",
        "query_row",
        "write_state",
        "urlopen",
    }
)
_IO_RECEIVER_NAMES: frozenset[str] = frozenset({"requests", "httpx", "db", "cursor"})
_WITH_LOCK_TOKENS: frozenset[str] = frozenset({"lock", "rlock", "mutex", "acquire"})
_WITH_TX_TOKENS: frozenset[str] = frozenset({"transaction", "atomic", "begin"})
_RE_IDENT_TOKENS = re.compile(r"[A-Za-z_]\w*")
_RE_GENERIC_ANGLE = re.compile(r"<[^<>]*>")


def _classify_callee_yield(callee_text: str) -> str | None:
    """Classify a call target as lock, transaction, or sync_io, or None."""
    cleaned = _RE_GENERIC_ANGLE.sub("", callee_text).replace("::", ".").strip()
    if not cleaned:
        return None
    parts = [p.strip().lower() for p in cleaned.split(".") if p.strip()]
    if not parts:
        return None
    leaf = parts[-1]
    receivers = set(parts[:-1])
    if leaf in _LOCK_CALLEE_NAMES:
        return "lock"
    if leaf in _TX_CALLEE_NAMES:
        return "transaction"
    if "transaction" in receivers and leaf in {"start", "enter"}:
        return "transaction"
    if leaf in _SYNC_IO_CALLEE_NAMES or bool(receivers & _IO_RECEIVER_NAMES):
        return "sync_io"
    return None


def _classify_with_clause_text(clause_text: str) -> str | None:
    """Return 'lock' or 'transaction' if a Python `with` clause acquires a lock or TX."""
    tokens = {tok.lower() for tok in _RE_IDENT_TOKENS.findall(clause_text)}
    if tokens & _WITH_TX_TOKENS:
        return "transaction"
    if tokens & _WITH_LOCK_TOKENS:
        return "lock"
    return None


def _extract_ts_python_yields(fn_node: Any, data: bytes) -> list[dict[str, Any]]:
    """Collect single-counted concurrency/I/O yield sites in a tree-sitter Python function."""
    sites: list[dict[str, Any]] = []

    def _nt(n: Any) -> str:
        return data[n.start_byte : n.end_byte].decode("utf-8", "replace")

    def _visit(node: Any, *, in_await: bool) -> None:
        ntype = node.type
        if ntype in _COMMENT_NODE_TYPES:
            return
        if ntype == "await" and node.is_named:
            sites.append(
                {
                    "kind": "await",
                    "line": int(node.start_point[0]) + 1,
                    "text": _collapse_ws(_nt(node), 120),
                }
            )
            for ch in node.children:
                _visit(ch, in_await=True)
            return
        if ntype == "with_statement":
            is_async = any(c.type == "async" for c in node.children)
            with_clause = next((c for c in node.children if c.type == "with_clause"), None)
            body = node.child_by_field_name("body") or next(
                (c for c in node.children if c.type == "block"), None
            )
            if is_async:
                sites.append(
                    {
                        "kind": "async_with",
                        "line": int(node.start_point[0]) + 1,
                        "text": _collapse_ws(_nt(with_clause or node), 120),
                    }
                )
                if body is not None:
                    _visit(body, in_await=False)
                return
            clause_kind = (
                _classify_with_clause_text(_nt(with_clause))
                if with_clause is not None
                else None
            )
            if clause_kind is not None:
                sites.append(
                    {
                        "kind": clause_kind,
                        "line": int(node.start_point[0]) + 1,
                        "text": _collapse_ws(_nt(with_clause), 120),
                    }
                )
                if body is not None:
                    _visit(body, in_await=False)
                return
        if ntype == "for_statement" and any(c.type == "async" for c in node.children):
            sites.append(
                {
                    "kind": "async_for",
                    "line": int(node.start_point[0]) + 1,
                    "text": _collapse_ws(_nt(node).splitlines()[0], 120),
                }
            )
        if ntype == "call":
            func_node = node.child_by_field_name("function")
            if not in_await and func_node is not None:
                kind = _classify_callee_yield(_nt(func_node))
                if kind is not None:
                    sites.append(
                        {
                            "kind": kind,
                            "line": int(node.start_point[0]) + 1,
                            "text": _collapse_ws(_nt(node), 120),
                        }
                    )
            for ch in node.children:
                _visit(ch, in_await=in_await)
            return
        for ch in node.children:
            _visit(ch, in_await=in_await)

    _visit(fn_node, in_await=False)
    return sites


def _extract_py_ast_yields(fn_node: ast.AST) -> list[dict[str, Any]]:
    """Collect single-counted concurrency/I/O yield sites from stdlib Python AST."""
    sites: list[dict[str, Any]] = []

    def _visit(node: ast.AST, *, in_await: bool) -> None:
        if isinstance(node, ast.Await):
            sites.append(
                {
                    "kind": "await",
                    "line": getattr(node, "lineno", 1),
                    "text": _collapse_ws(ast.unparse(node), 120),
                }
            )
            _visit(node.value, in_await=True)
            return
        if isinstance(node, ast.AsyncWith):
            sites.append(
                {
                    "kind": "async_with",
                    "line": getattr(node, "lineno", 1),
                    "text": _collapse_ws(
                        ", ".join(ast.unparse(it.context_expr) for it in node.items), 120
                    ),
                }
            )
            for stmt in node.body:
                _visit(stmt, in_await=False)
            return
        if isinstance(node, ast.AsyncFor):
            sites.append(
                {
                    "kind": "async_for",
                    "line": getattr(node, "lineno", 1),
                    "text": _collapse_ws(ast.unparse(node.iter), 120),
                }
            )
            _visit(node.iter, in_await=False)
            for stmt in node.body:
                _visit(stmt, in_await=False)
            for stmt in node.orelse:
                _visit(stmt, in_await=False)
            return
        if isinstance(node, ast.With):
            clause_text = ", ".join(ast.unparse(it.context_expr) for it in node.items)
            clause_kind = _classify_with_clause_text(clause_text)
            if clause_kind is not None:
                sites.append(
                    {
                        "kind": clause_kind,
                        "line": getattr(node, "lineno", 1),
                        "text": _collapse_ws(clause_text, 120),
                    }
                )
                for stmt in node.body:
                    _visit(stmt, in_await=False)
                return
        if isinstance(node, ast.Call):
            if not in_await:
                try:
                    callee = ast.unparse(node.func)
                except Exception:  # noqa: BLE001
                    callee = ""
                kind = _classify_callee_yield(callee)
                if kind is not None:
                    sites.append(
                        {
                            "kind": kind,
                            "line": getattr(node, "lineno", 1),
                            "text": _collapse_ws(ast.unparse(node), 120),
                        }
                    )
            _visit(node.func, in_await=in_await)
            for arg in node.args:
                _visit(arg, in_await=in_await)
            for kw in node.keywords:
                _visit(kw.value, in_await=in_await)
            return
        for child in ast.iter_child_nodes(node):
            _visit(child, in_await=in_await)

    _visit(fn_node, in_await=False)
    return sites


def _unique_fn_key(existing: dict[str, Any], key: str) -> str:
    """Return `key` if unused, otherwise disambiguate with a `#N` suffix."""
    if key not in existing:
        return key
    idx = 2
    while f"{key}#{idx}" in existing:
        idx += 1
    return f"{key}#{idx}"


def _is_ts_python_docstring_node(node: Any) -> bool:
    """Return True if a Python AST block child represents a docstring expression."""
    if node.type == "string":
        return True
    if node.type == "expression_statement":
        non_comment = [c for c in node.children if c.type not in _COMMENT_NODE_TYPES]
        return len(non_comment) == 1 and non_comment[0].type in (
            "string",
            "concatenated_string",
        )
    return False


def _canonical_ts_tokens(
    node: Any,
    data: bytes,
    language: str,
    *,
    strip_py_docstring: bool = False,
) -> list[str]:
    """Serialize a tree-sitter node into canonical tokens, stripping comments and docstrings."""
    ntype = node.type
    if ntype in _COMMENT_NODE_TYPES:
        return []

    children = node.children
    if not children:
        raw = data[node.start_byte : node.end_byte].decode("utf-8", errors="replace")
        if ntype in _STRING_CONTENT_NODE_TYPES:
            return [f"{ntype}:{raw}"]
        tok = raw.strip()
        if not tok:
            return []
        return [f"{ntype}:{tok}"]

    effective_children = list(children)
    if ntype in _TRAILING_COMMA_PARENT_TYPES:
        filtered: list[Any] = []
        for idx, ch in enumerate(effective_children):
            if ch.type == ",":
                next_non_comment = next(
                    (
                        nxt
                        for nxt in effective_children[idx + 1 :]
                        if nxt.type not in _COMMENT_NODE_TYPES
                    ),
                    None,
                )
                if next_non_comment is not None and next_non_comment.type == ")":
                    continue
            filtered.append(ch)
        effective_children = filtered

    out: list[str] = [f"({ntype}"]
    if language == "python" and ntype == "block" and strip_py_docstring:
        skipped_docstring = False
        for ch in effective_children:
            if ch.type in _COMMENT_NODE_TYPES:
                continue
            if not skipped_docstring and _is_ts_python_docstring_node(ch):
                skipped_docstring = True
                continue
            skipped_docstring = True
            out.extend(_canonical_ts_tokens(ch, data, language, strip_py_docstring=True))
    else:
        for ch in effective_children:
            out.extend(
                _canonical_ts_tokens(
                    ch,
                    data,
                    language,
                    strip_py_docstring=strip_py_docstring,
                )
            )
    out.append(")")
    return out


def _hash_ts_function(node: Any, data: bytes, language: str) -> str:
    """Compute normalized 16-byte BLAKE2b hex digest for a tree-sitter function node."""
    tokens = _canonical_ts_tokens(
        node, data, language, strip_py_docstring=(language == "python")
    )
    payload = " ".join(tokens).encode("utf-8")
    return hashlib.blake2b(payload, digest_size=16).hexdigest()


def _ts_collect_python_functions(
    root: Any, data: bytes
) -> list[tuple[str, Any]]:
    """Collect `(canonical_name, node)` pairs for top-level and class Python functions."""
    collected: list[tuple[str, Any]] = []

    def _nt(n: Any) -> str:
        return data[n.start_byte : n.end_byte].decode("utf-8", "replace")

    def _unwrap_decorated(node: Any) -> tuple[Any, Any]:
        if node.type == "decorated_definition":
            defn = node.child_by_field_name("definition")
            if defn is None:
                for sub in node.children:
                    if sub.type in ("class_definition", "function_definition"):
                        defn = sub
                        break
            return node, defn
        return node, node

    def _walk_class(cls_node: Any, prefix: str) -> None:
        body = cls_node.child_by_field_name("body")
        if body is None:
            return
        for member in body.children:
            outer, inner = _unwrap_decorated(member)
            if inner is None:
                continue
            if inner.type == "function_definition":
                nm = inner.child_by_field_name("name")
                if nm is not None:
                    collected.append((f"{prefix}.{_nt(nm)}", outer))
            elif inner.type == "class_definition":
                nm = inner.child_by_field_name("name")
                if nm is not None:
                    _walk_class(inner, f"{prefix}.{_nt(nm)}")

    for child in root.children:
        outer, inner = _unwrap_decorated(child)
        if inner is None:
            continue
        if inner.type == "function_definition":
            nm = inner.child_by_field_name("name")
            if nm is not None:
                collected.append((_nt(nm), outer))
        elif inner.type == "class_definition":
            nm = inner.child_by_field_name("name")
            if nm is not None:
                _walk_class(inner, _nt(nm))

    return collected


def _ts_collect_js_ts_functions(root: Any, data: bytes) -> list[tuple[str, Any]]:
    """Collect `(canonical_name, node)` pairs for JS/TS/TSX functions and class methods."""
    collected: list[tuple[str, Any]] = []

    def _nt(n: Any) -> str:
        return data[n.start_byte : n.end_byte].decode("utf-8", "replace")

    def _handle_decl(node: Any) -> None:
        ntype = node.type
        if ntype in ("class_declaration", "abstract_class_declaration"):
            name_node = node.child_by_field_name("name")
            cls_name = _nt(name_node) if name_node is not None else "AnonymousClass"
            body = node.child_by_field_name("body")
            if body is not None:
                for mem in body.children:
                    if mem.type == "method_definition":
                        mn = mem.child_by_field_name("name")
                        if mn is not None:
                            collected.append((f"{cls_name}.{_nt(mn)}", mem))
                    elif mem.type in ("public_field_definition", "field_definition"):
                        mn = mem.child_by_field_name("name")
                        val = mem.child_by_field_name("value")
                        if (
                            mn is not None
                            and val is not None
                            and val.type
                            in (
                                "arrow_function",
                                "function_expression",
                                "function",
                                "generator_function",
                            )
                        ):
                            collected.append((f"{cls_name}.{_nt(mn)}", val))
        elif ntype in ("function_declaration", "generator_function_declaration"):
            name_node = node.child_by_field_name("name")
            fn_name = _nt(name_node) if name_node is not None else "default"
            collected.append((fn_name, node))
        elif ntype in ("lexical_declaration", "variable_declaration"):
            for sub in node.children:
                if sub.type == "variable_declarator":
                    nm = sub.child_by_field_name("name")
                    val = sub.child_by_field_name("value")
                    if (
                        nm is not None
                        and val is not None
                        and val.type
                        in (
                            "arrow_function",
                            "function_expression",
                            "function",
                            "generator_function",
                        )
                    ):
                        collected.append((_nt(nm), val))

    for child in root.children:
        if child.type == "export_statement":
            decl = child.child_by_field_name("declaration")
            if decl is not None:
                _handle_decl(decl)
            else:
                for sub in child.children:
                    if sub.type in (
                        "class_declaration",
                        "abstract_class_declaration",
                        "function_declaration",
                        "generator_function_declaration",
                        "lexical_declaration",
                        "variable_declaration",
                    ):
                        _handle_decl(sub)
        else:
            _handle_decl(child)

    return collected


def _ts_rust_type_base(type_node: Any, data: bytes) -> str:
    """Extract base identifier from a Rust impl target type node."""
    raw = data[type_node.start_byte : type_node.end_byte].decode("utf-8", "replace")
    no_generics = _RE_GENERIC_ANGLE.sub("", raw).strip()
    if "::" in no_generics:
        no_generics = no_generics.rsplit("::", 1)[-1]
    return no_generics.strip("&* ") or "Impl"


def _ts_collect_rust_functions(root: Any, data: bytes) -> list[tuple[str, Any]]:
    """Collect `(canonical_name, node)` pairs for Rust functions and impl methods."""
    collected: list[tuple[str, Any]] = []

    def _nt(n: Any) -> str:
        return data[n.start_byte : n.end_byte].decode("utf-8", "replace")

    def _walk_items(container: Any) -> None:
        for child in container.children:
            ctype = child.type
            if ctype == "function_item":
                nm = child.child_by_field_name("name")
                if nm is not None:
                    collected.append((_nt(nm), child))
            elif ctype == "impl_item":
                type_node = child.child_by_field_name("type")
                impl_name = _ts_rust_type_base(type_node, data) if type_node is not None else "Impl"
                body = child.child_by_field_name("body")
                if body is not None:
                    for mem in body.children:
                        if mem.type == "function_item":
                            nm = mem.child_by_field_name("name")
                            if nm is not None:
                                collected.append((f"{impl_name}.{_nt(nm)}", mem))
            elif ctype == "mod_item":
                body = child.child_by_field_name("body")
                if body is not None:
                    _walk_items(body)

    _walk_items(root)
    return collected


def _ts_go_receiver_type(method_node: Any, data: bytes) -> str:
    """Extract the receiver struct/type name from a Go method_declaration node."""
    recv = method_node.child_by_field_name("receiver")
    if recv is None:
        return "Receiver"
    raw = data[recv.start_byte : recv.end_byte].decode("utf-8", "replace")
    raw_no_generics = re.sub(r"\[[^\]]*\]", "", raw)
    tokens = _RE_IDENT_TOKENS.findall(raw_no_generics)
    return tokens[-1] if tokens else "Receiver"


def _ts_collect_go_functions(root: Any, data: bytes) -> list[tuple[str, Any]]:
    """Collect `(canonical_name, node)` pairs for Go functions and methods."""
    collected: list[tuple[str, Any]] = []

    def _nt(n: Any) -> str:
        return data[n.start_byte : n.end_byte].decode("utf-8", "replace")

    for child in root.children:
        ctype = child.type
        if ctype == "function_declaration":
            nm = child.child_by_field_name("name")
            if nm is not None:
                collected.append((_nt(nm), child))
        elif ctype == "method_declaration":
            nm = child.child_by_field_name("name")
            if nm is not None:
                recv_name = _ts_go_receiver_type(child, data)
                collected.append((f"{recv_name}.{_nt(nm)}", child))

    return collected


def _extract_ts_brace_lang_yields(fn_node: Any, data: bytes, language: str) -> list[dict[str, Any]]:
    """Collect single-counted concurrency/I/O yield sites for TS/JS, Rust, or Go."""
    sites: list[dict[str, Any]] = []

    def _nt(n: Any) -> str:
        return data[n.start_byte : n.end_byte].decode("utf-8", "replace")

    def _visit(node: Any, *, in_await: bool) -> None:
        ntype = node.type
        if ntype in _COMMENT_NODE_TYPES:
            return
        if ntype == "await_expression" and node.is_named:
            sites.append(
                {
                    "kind": "await",
                    "line": int(node.start_point[0]) + 1,
                    "text": _collapse_ws(_nt(node), 120),
                }
            )
            for ch in node.children:
                _visit(ch, in_await=True)
            return
        if (
            language in ("typescript", "tsx", "javascript")
            and ntype == "for_in_statement"
            and any(c.type == "await" for c in node.children)
        ):
            sites.append(
                {
                    "kind": "async_for",
                    "line": int(node.start_point[0]) + 1,
                    "text": _collapse_ws(_nt(node).splitlines()[0], 120),
                }
            )
        if language == "go":
            if ntype == "go_statement":
                sites.append(
                    {
                        "kind": "go",
                        "line": int(node.start_point[0]) + 1,
                        "text": _collapse_ws(_nt(node), 120),
                    }
                )
                for ch in node.children:
                    if ch.type == "call_expression":
                        args = ch.child_by_field_name("arguments")
                        if args is not None:
                            _visit(args, in_await=False)
                    else:
                        _visit(ch, in_await=False)
                return
            if ntype == "send_statement":
                sites.append(
                    {
                        "kind": "channel_send",
                        "line": int(node.start_point[0]) + 1,
                        "text": _collapse_ws(_nt(node), 120),
                    }
                )
            elif ntype == "unary_expression":
                op_node = node.child_by_field_name("operator")
                if (op_node is not None and op_node.type == "<-") or (
                    node.children and node.children[0].type == "<-"
                ):
                    sites.append(
                        {
                            "kind": "channel_recv",
                            "line": int(node.start_point[0]) + 1,
                            "text": _collapse_ws(_nt(node), 120),
                        }
                    )
        if ntype == "call_expression":
            func_node = node.child_by_field_name("function")
            if not in_await and func_node is not None:
                kind = _classify_callee_yield(_nt(func_node))
                if kind is not None:
                    sites.append(
                        {
                            "kind": kind,
                            "line": int(node.start_point[0]) + 1,
                            "text": _collapse_ws(_nt(node), 120),
                        }
                    )
            for ch in node.children:
                _visit(ch, in_await=in_await)
            return
        for ch in node.children:
            _visit(ch, in_await=in_await)

    _visit(fn_node, in_await=False)
    return sites


def _extract_fn_ast_and_yields_from_ts(
    language: str, root: Any, data: bytes
) -> tuple[dict[str, str], dict[str, int], dict[str, list[dict[str, Any]]]]:
    """Extract normalized function AST hashes and yield boundaries from a tree-sitter AST."""
    fn_hashes: dict[str, str] = {}
    yield_counts: dict[str, int] = {}
    yield_sites: dict[str, list[dict[str, Any]]] = {}

    if language == "python":
        for raw_key, node in _ts_collect_python_functions(root, data):
            key = _unique_fn_key(fn_hashes, raw_key)
            fn_hashes[key] = _hash_ts_function(node, data, language)
            sites = _extract_ts_python_yields(node, data)
            yield_counts[key] = len(sites)
            yield_sites[key] = sites
    elif language in ("typescript", "tsx", "javascript"):
        for raw_key, node in _ts_collect_js_ts_functions(root, data):
            key = _unique_fn_key(fn_hashes, raw_key)
            fn_hashes[key] = _hash_ts_function(node, data, language)
            sites = _extract_ts_brace_lang_yields(node, data, language)
            yield_counts[key] = len(sites)
            yield_sites[key] = sites
    elif language == "rust":
        for raw_key, node in _ts_collect_rust_functions(root, data):
            key = _unique_fn_key(fn_hashes, raw_key)
            fn_hashes[key] = _hash_ts_function(node, data, language)
            sites = _extract_ts_brace_lang_yields(node, data, language)
            yield_counts[key] = len(sites)
            yield_sites[key] = sites
    elif language == "go":
        for raw_key, node in _ts_collect_go_functions(root, data):
            key = _unique_fn_key(fn_hashes, raw_key)
            fn_hashes[key] = _hash_ts_function(node, data, language)
            sites = _extract_ts_brace_lang_yields(node, data, language)
            yield_counts[key] = len(sites)
            yield_sites[key] = sites

    return fn_hashes, yield_counts, yield_sites


def _strip_py_ast_docstrings(node: ast.AST) -> None:
    """Remove leading docstring expression statements from Python AST function/class bodies."""
    for cur in ast.walk(node):
        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and cur.body:
            first = cur.body[0]
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                cur.body = cur.body[1:]


_TWO_CHAR_OPS: frozenset[str] = frozenset(
    {
        "<=",
        ">=",
        "==",
        "!=",
        "=>",
        "->",
        "<-",
        "::",
        ":=",
        "&&",
        "||",
        "+=",
        "-=",
        "*=",
        "/=",
        "<<",
        ">>",
        "..",
    }
)
_THREE_CHAR_OPS: frozenset[str] = frozenset({"===", "!==", "..=", "..."})


def _tokenize_brace_code(text: str, language: str) -> list[tuple[str, str, int]]:
    """Tokenize JS/TS/Rust/Go source while stripping comments and formatting whitespace."""
    tokens: list[tuple[str, str, int]] = []
    n = len(text)
    i = 0
    line = 1
    while i < n:
        ch = text[i]
        if ch == "\n":
            line += 1
            i += 1
            continue
        if ch.isspace():
            i += 1
            continue
        if ch == "/" and i + 1 < n:
            nxt = text[i + 1]
            if nxt == "/":
                nl = text.find("\n", i + 2)
                if nl == -1:
                    break
                line += 1
                i = nl + 1
                continue
            if nxt == "*":
                end = text.find("*/", i + 2)
                if end == -1:
                    break
                line += text[i + 2 : end].count("\n")
                i = end + 2
                continue
        if ch in ('"', "'", "`"):
            # Rust lifetime `'a` / `'static` (single quote not followed by closing single quote on char)
            if (
                language == "rust"
                and ch == "'"
                and i + 1 < n
                and (text[i + 1].isalpha() or text[i + 1] == "_")
                and (i + 2 >= n or text[i + 2] != "'")
            ):
                j = i + 2
                while j < n and (text[j].isalnum() or text[j] == "_"):
                    j += 1
                tokens.append(("ident", text[i:j], line))
                i = j
                continue
            quote = ch
            j = i + 1
            while j < n:
                c = text[j]
                if c == "\\" and quote != "`":
                    j += 2
                    continue
                if c == "\n":
                    line += 1
                if c == quote:
                    j += 1
                    break
                j += 1
            tokens.append(("string", text[i:j], line))
            i = j
            continue
        if ch.isalpha() or ch in ("_", "$"):
            j = i + 1
            while j < n and (text[j].isalnum() or text[j] in ("_", "$")):
                j += 1
            tokens.append(("ident", text[i:j], line))
            i = j
            continue
        if ch.isdigit():
            j = i + 1
            while j < n and (text[j].isalnum() or text[j] in (".", "_")):
                j += 1
            tokens.append(("number", text[i:j], line))
            i = j
            continue
        if text[i : i + 3] in _THREE_CHAR_OPS:
            tokens.append(("op", text[i : i + 3], line))
            i += 3
            continue
        if text[i : i + 2] in _TWO_CHAR_OPS:
            tokens.append(("op", text[i : i + 2], line))
            i += 2
            continue
        if ch in "(){}[],.;:":
            tokens.append(("punct", ch, line))
        else:
            tokens.append(("op", ch, line))
        i += 1
    return tokens


def _find_matching_delim(
    tokens: list[tuple[str, str, int]], open_idx: int, open_ch: str, close_ch: str
) -> int:
    """Return the index of the matching closing delimiter, or len(tokens)-1."""
    depth = 0
    for idx in range(open_idx, len(tokens)):
        val = tokens[idx][1]
        if val == open_ch:
            depth += 1
        elif val == close_ch:
            depth -= 1
            if depth == 0:
                return idx
    return len(tokens) - 1


def _hash_brace_tokens(tokens: list[tuple[str, str, int]]) -> str:
    """Hash a function's token sequence (ignoring trailing param/arg commas) with BLAKE2b."""
    normalized: list[str] = []
    n = len(tokens)
    for idx, (kind, val, _) in enumerate(tokens):
        if val == "," and idx + 1 < n and tokens[idx + 1][1] == ")":
            continue
        normalized.append(f"{kind}:{val}")
    return hashlib.blake2b(" ".join(normalized).encode("utf-8"), digest_size=16).hexdigest()


def _extract_fallback_brace_yields(
    tokens: list[tuple[str, str, int]], language: str
) -> list[dict[str, Any]]:
    """Single-counted yield extraction over comment-free brace-language tokens."""
    sites: list[dict[str, Any]] = []
    n = len(tokens)
    paren_depth = 0
    await_depths: list[int] = []
    suppressed_call_indices: set[int] = set()
    i = 0

    while i < n:
        kind, val, line = tokens[i]
        if val == "(":
            paren_depth += 1
            i += 1
            continue
        if val == ")":
            paren_depth = max(0, paren_depth - 1)
            while await_depths and paren_depth < await_depths[-1]:
                await_depths.pop()
            i += 1
            continue
        if val == ";":
            while await_depths and paren_depth <= await_depths[-1]:
                await_depths.pop()
            i += 1
            continue

        if language in ("typescript", "tsx", "javascript") and kind == "ident" and val == "await":
            sites.append({"kind": "await", "line": line, "text": "await"})
            await_depths.append(paren_depth)
            i += 1
            continue

        if language == "rust" and val == "." and i + 1 < n and tokens[i + 1][1] == "await":
            sites.append({"kind": "await", "line": line, "text": ".await"})
            i += 2
            continue

        if language == "go":
            if kind == "ident" and val == "go":
                sites.append({"kind": "go", "line": line, "text": "go"})
                # Suppress the immediately following call's `(` token so `go db.Write()` == 1
                j = i + 1
                while j < n and tokens[j][1] not in ("(", ";", "{"):
                    j += 1
                if j < n and tokens[j][1] == "(":
                    suppressed_call_indices.add(j)
                i += 1
                continue
            if kind == "op" and val == "<-":
                # Check if `<-` is unary recv (`:= <-ch`, `(<-ch)`, `= <-ch`) vs send (`ch <- x`)
                prev_val = tokens[i - 1][1] if i > 0 else ""
                is_recv = prev_val in ("=", ":=", "(", ",", "return", "case", "")
                sites.append(
                    {
                        "kind": "channel_recv" if is_recv else "channel_send",
                        "line": line,
                        "text": "<-",
                    }
                )
                i += 1
                continue

        # Detect function call: ident followed by `(`
        if (
            kind == "ident"
            and i + 1 < n
            and tokens[i + 1][1] == "("
            and (i + 1) not in suppressed_call_indices
        ):
            close_paren = _find_matching_delim(tokens, i + 1, "(", ")")
            # In Rust, `<call>(...).await` is awaited, so don't double-count the call
            rust_is_awaited = (
                language == "rust"
                and close_paren + 2 < n
                and tokens[close_paren + 1][1] == "."
                and tokens[close_paren + 2][1] == "await"
            )
            if not await_depths and not rust_is_awaited:
                # Reconstruct dotted/:: callee backwards from `i`
                callee_parts = [val]
                k = i - 1
                while k >= 1 and tokens[k][1] in (".", "::") and tokens[k - 1][0] == "ident":
                    callee_parts.append(tokens[k - 1][1])
                    k -= 2
                callee = ".".join(reversed(callee_parts))
                ykind = _classify_callee_yield(callee)
                if ykind is not None:
                    sites.append({"kind": ykind, "line": line, "text": f"{callee}()"})

        i += 1

    return sites


def _collect_fallback_brace_functions(
    tokens: list[tuple[str, str, int]], language: str
) -> list[tuple[str, list[tuple[str, str, int]], list[tuple[str, str, int]]]]:
    """Extract `(canonical_name, hash_tokens, body_tokens)` for JS/TS, Rust, and Go."""
    results: list[tuple[str, list[tuple[str, str, int]], list[tuple[str, str, int]]]] = []
    n = len(tokens)

    def _scan_js_ts_class_body(cls_name: str, open_brace: int, close_brace: int) -> None:
        idx = open_brace + 1
        while idx < close_brace:
            kind, val, _ = tokens[idx]
            if val == "{":
                idx = _find_matching_delim(tokens, idx, "{", "}") + 1
                continue
            if (
                kind == "ident"
                and val not in _TS_RESERVED_WORDS
                and val not in ("public", "private", "protected", "static", "readonly", "async", "get", "set")
                and idx + 1 < close_brace
                and tokens[idx + 1][1] == "("
            ):
                start_idx = idx
                while start_idx > open_brace + 1 and tokens[start_idx - 1][1] in (
                    "public",
                    "private",
                    "protected",
                    "static",
                    "readonly",
                    "async",
                    "get",
                    "set",
                ):
                    start_idx -= 1
                close_paren = _find_matching_delim(tokens, idx + 1, "(", ")")
                j = close_paren + 1
                while j < close_brace and tokens[j][1] not in ("{", ";"):
                    j += 1
                if j < close_brace and tokens[j][1] == "{":
                    end_brace = _find_matching_delim(tokens, j, "{", "}")
                    results.append(
                        (
                            f"{cls_name}.{val}",
                            tokens[start_idx : end_brace + 1],
                            tokens[j : end_brace + 1],
                        )
                    )
                    idx = end_brace + 1
                    continue
            idx += 1

    def _scan_rust_impl_body(impl_name: str, open_brace: int, close_brace: int) -> None:
        idx = open_brace + 1
        while idx < close_brace:
            kind, val, _ = tokens[idx]
            if val == "{":
                idx = _find_matching_delim(tokens, idx, "{", "}") + 1
                continue
            if kind == "ident" and val == "fn" and idx + 1 < close_brace and tokens[idx + 1][0] == "ident":
                fn_name = tokens[idx + 1][1]
                start_idx = idx
                while start_idx > open_brace + 1 and tokens[start_idx - 1][1] in (
                    "pub",
                    "async",
                    "unsafe",
                    "const",
                ):
                    start_idx -= 1
                j = idx + 2
                while j < close_brace and tokens[j][1] not in ("{", ";"):
                    j += 1
                if j < close_brace and tokens[j][1] == "{":
                    end_brace = _find_matching_delim(tokens, j, "{", "}")
                    results.append(
                        (
                            f"{impl_name}.{fn_name}",
                            tokens[start_idx : end_brace + 1],
                            tokens[j : end_brace + 1],
                        )
                    )
                    idx = end_brace + 1
                    continue
            idx += 1

    i = 0
    while i < n:
        kind, val, _ = tokens[i]
        if language in ("typescript", "tsx", "javascript"):
            if kind == "ident" and val == "class" and i + 1 < n and tokens[i + 1][0] == "ident":
                cls_name = tokens[i + 1][1]
                j = i + 2
                while j < n and tokens[j][1] != "{":
                    j += 1
                if j < n:
                    end_b = _find_matching_delim(tokens, j, "{", "}")
                    _scan_js_ts_class_body(cls_name, j, end_b)
                    i = end_b + 1
                    continue
            if kind == "ident" and val == "function":
                j = i + 1
                if j < n and tokens[j][1] == "*":
                    j += 1
                if j < n and tokens[j][0] == "ident":
                    fn_name = tokens[j][1]
                    start_idx = i - 1 if (i > 0 and tokens[i - 1][1] == "async") else i
                    k = j + 1
                    while k < n and tokens[k][1] not in ("{", ";"):
                        k += 1
                    if k < n and tokens[k][1] == "{":
                        end_b = _find_matching_delim(tokens, k, "{", "}")
                        results.append(
                            (fn_name, tokens[start_idx : end_b + 1], tokens[k : end_b + 1])
                        )
                        i = end_b + 1
                        continue
            if kind == "ident" and val in ("const", "let", "var") and i + 1 < n and tokens[i + 1][0] == "ident":
                fn_name = tokens[i + 1][1]
                eq_idx = i + 2
                while eq_idx < n and tokens[eq_idx][1] not in ("=", ";", "{"):
                    eq_idx += 1
                if eq_idx < n and tokens[eq_idx][1] == "=":
                    k = eq_idx + 1
                    while k < n and tokens[k][1] not in ("=>", ";", "{"):
                        if tokens[k][1] == "(":
                            k = _find_matching_delim(tokens, k, "(", ")") + 1
                        else:
                            k += 1
                    if k < n and tokens[k][1] == "=>":
                        body_idx = k + 1
                        if body_idx < n and tokens[body_idx][1] == "{":
                            end_b = _find_matching_delim(tokens, body_idx, "{", "}")
                            results.append(
                                (
                                    fn_name,
                                    tokens[eq_idx + 1 : end_b + 1],
                                    tokens[body_idx : end_b + 1],
                                )
                            )
                            i = end_b + 1
                            continue
        elif language == "rust":
            if kind == "ident" and val == "impl":
                j = i + 1
                last_ident = "Impl"
                while j < n and tokens[j][1] != "{":
                    if tokens[j][1] == "<":
                        j = _find_matching_delim(tokens, j, "<", ">") + 1
                        continue
                    if tokens[j][0] == "ident" and tokens[j][1] != "for":
                        last_ident = tokens[j][1]
                    j += 1
                if j < n:
                    end_b = _find_matching_delim(tokens, j, "{", "}")
                    _scan_rust_impl_body(last_ident, j, end_b)
                    i = end_b + 1
                    continue
            if kind == "ident" and val == "fn" and i + 1 < n and tokens[i + 1][0] == "ident":
                fn_name = tokens[i + 1][1]
                start_idx = i
                while start_idx > 0 and tokens[start_idx - 1][1] in (
                    "pub",
                    "async",
                    "unsafe",
                    "const",
                ):
                    start_idx -= 1
                j = i + 2
                while j < n and tokens[j][1] not in ("{", ";"):
                    j += 1
                if j < n and tokens[j][1] == "{":
                    end_b = _find_matching_delim(tokens, j, "{", "}")
                    results.append(
                        (fn_name, tokens[start_idx : end_b + 1], tokens[j : end_b + 1])
                    )
                    i = end_b + 1
                    continue
        elif language == "go" and kind == "ident" and val == "func" and i + 1 < n:
            if tokens[i + 1][1] == "(":
                close_recv = _find_matching_delim(tokens, i + 1, "(", ")")
                recv_idents = [
                    tokens[idx][1]
                    for idx in range(i + 2, close_recv)
                    if tokens[idx][0] == "ident"
                ]
                recv_type = recv_idents[-1] if recv_idents else "Receiver"
                if close_recv + 1 < n and tokens[close_recv + 1][0] == "ident":
                    fn_name = f"{recv_type}.{tokens[close_recv + 1][1]}"
                    j = close_recv + 2
                    while j < n and tokens[j][1] != "{":
                        j += 1
                    if j < n:
                        end_b = _find_matching_delim(tokens, j, "{", "}")
                        results.append((fn_name, tokens[i : end_b + 1], tokens[j : end_b + 1]))
                        i = end_b + 1
                        continue
            elif tokens[i + 1][0] == "ident":
                fn_name = tokens[i + 1][1]
                j = i + 2
                while j < n and tokens[j][1] != "{":
                    j += 1
                if j < n:
                    end_b = _find_matching_delim(tokens, j, "{", "}")
                    results.append((fn_name, tokens[i : end_b + 1], tokens[j : end_b + 1]))
                    i = end_b + 1
                    continue
        if val == "{":
            i = _find_matching_delim(tokens, i, "{", "}") + 1
            continue
        i += 1

    return results


def _extract_fn_ast_and_yields_fallback(
    language: str, text: str
) -> tuple[dict[str, str], dict[str, int], dict[str, list[dict[str, Any]]]]:
    """Stdlib AST/regex fallback for per-function AST hashing and yield extraction."""
    fn_hashes: dict[str, str] = {}
    yield_counts: dict[str, int] = {}
    yield_sites: dict[str, list[dict[str, Any]]] = {}

    if language == "python":
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return fn_hashes, yield_counts, yield_sites

        def _visit_py_body(stmts: list[ast.stmt], prefix: str = "") -> None:
            for stmt in stmts:
                if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    raw_key = f"{prefix}.{stmt.name}" if prefix else stmt.name
                    key = _unique_fn_key(fn_hashes, raw_key)
                    _strip_py_ast_docstrings(stmt)
                    dumped = ast.dump(stmt, include_attributes=False).encode("utf-8")
                    fn_hashes[key] = hashlib.blake2b(dumped, digest_size=16).hexdigest()
                    sites = _extract_py_ast_yields(stmt)
                    yield_counts[key] = len(sites)
                    yield_sites[key] = sites
                elif isinstance(stmt, ast.ClassDef):
                    cls_prefix = f"{prefix}.{stmt.name}" if prefix else stmt.name
                    _visit_py_body(stmt.body, cls_prefix)

        _visit_py_body(tree.body)
        return fn_hashes, yield_counts, yield_sites

    if language in ("typescript", "tsx", "javascript", "rust", "go"):
        tokens = _tokenize_brace_code(text, language)
        for raw_key, hash_tokens, body_tokens in _collect_fallback_brace_functions(tokens, language):
            key = _unique_fn_key(fn_hashes, raw_key)
            fn_hashes[key] = _hash_brace_tokens(hash_tokens)
            sites = _extract_fallback_brace_yields(body_tokens, language)
            yield_counts[key] = len(sites)
            yield_sites[key] = sites

    return fn_hashes, yield_counts, yield_sites


def extract_function_ast_and_yields(
    language: str,
    data: bytes,
    *,
    use_tree_sitter: bool = True,
) -> tuple[dict[str, str], dict[str, int], dict[str, list[dict[str, Any]]]]:
    """Extract normalized per-function BLAKE2b AST hashes and single-counted yield boundaries."""
    if language not in ("python", "typescript", "tsx", "javascript", "rust", "go"):
        return {}, {}, {}
    if use_tree_sitter:
        parser = _get_thread_ts_parser(language)
        if parser is not None:
            tree = parser.parse(data)
            return _extract_fn_ast_and_yields_from_ts(language, tree.root_node, data)
    text = data.decode("utf-8", errors="replace")
    return _extract_fn_ast_and_yields_fallback(language, text)


# ---------------------------------------------------------------------------
# Main Indexer Class
# ---------------------------------------------------------------------------


_SIMPLE_INCLUDE_GLOB_RE = re.compile(r"^\*\*/\*(\.[A-Za-z0-9_]+)$")


class AstGistIndexer:
    """Extracts structural AST gists and import fan-in blast radius at $0 LLM cost."""

    def __init__(
        self,
        workspace_root: Path,
        cartridge: CartridgeSpec | None = None,
        *,
        use_tree_sitter: bool = True,
        max_files: int | None = None,
    ) -> None:
        self.workspace_root = Path(workspace_root)
        self.cartridge = cartridge
        self.use_tree_sitter = use_tree_sitter
        self.max_files: int = (
            max_files
            if max_files is not None
            else int(os.environ.get("QUADGATE_MAX_INDEX_FILES", "2000"))
        )
        self._index_lock = threading.RLock()
        self._workspace_real = os.path.realpath(str(self.workspace_root))
        self._workspace_real_norm = os.path.normcase(self._workspace_real)
        self.workspace_hash = hashlib.blake2b(
            self._workspace_real_norm.encode("utf-8"), digest_size=16
        ).hexdigest()

        self._simple_include_exts: frozenset[str] | None = None
        if cartridge is not None:
            cu = cartridge.context_unit
            self._include_res = [_glob_to_regex(g) for g in cu.include_globs]
            self._exclude_res = [_glob_to_regex(g) for g in cu.exclude_globs]
            self._private_res = [(g, _glob_to_regex(g)) for g in cu.private_tier1_globs]
            if cu.include_globs:
                simple_exts: list[str] = []
                for g in cu.include_globs:
                    norm_g = g.replace("\\", "/").lstrip("./")
                    m = _SIMPLE_INCLUDE_GLOB_RE.match(norm_g)
                    if m is None:
                        simple_exts = []
                        break
                    simple_exts.append(m.group(1).lower())
                if simple_exts:
                    self._simple_include_exts = frozenset(simple_exts)
        else:
            self._include_res = []
            self._exclude_res = []
            self._private_res = []

        # Incremental delta caches
        self._dir_mtimes: dict[str, int] = {}
        self._file_stats: dict[str, tuple[int, int]] = {}
        self._records: dict[str, _ParsedRecord] = {}
        self._gists_by_path: dict[str, IndexedGist] = {}
        self._reverse_edges: dict[str, set[str]] = {}
        self._cached_result: list[IndexedGist] | None = None
        self._go_module_name: str | None = None
        self.last_changed_gists: list[IndexedGist] = []
        self.last_removed_paths: list[str] = []

    @staticmethod
    def _detect_language(rel_path: str) -> str:
        lower_name = posixpath.basename(rel_path).lower()
        if lower_name == ".env" or lower_name.startswith(".env."):
            return "dotenv"
        dot_idx = lower_name.rfind(".")
        if dot_idx == -1:
            return "text"
        return _EXT_TO_LANG.get(lower_name[dot_idx:], "text")

    def _is_private_tier1(self, rel_path: str, data: bytes | None = None) -> bool:
        lower = rel_path.lower()
        basename = posixpath.basename(lower)
        if (
            (basename == ".env" or basename.startswith(".env."))
            and basename not in _SAFE_DOTENV_NAMES
        ):
            return True
        if basename.endswith((".pem", ".key")) or basename in (
            "id_rsa",
            "id_ed25519",
            "id_ecdsa",
            "id_dsa",
        ):
            return True
        if "/" in lower:
            parts = lower.split("/")
            for seg in parts[:-1]:
                if seg in (
                    "secrets",
                    "private_vault",
                    "confidential",
                    "privileged",
                    "attorney_client",
                    "payroll",
                    "tax_ids",
                ):
                    return True
            if "vault/private/" in lower or lower.startswith("vault/private/"):
                return True
        if any(tag in lower for tag in _PRIVATE_TAGS):
            return True
        for raw_glob, rx in self._private_res:
            if rx.match(rel_path):
                if basename in _SAFE_DOTENV_NAMES and ".env*" in raw_glob:
                    continue
                return True
        if data is not None and data and b"\x00" not in data[:4096]:
            head_text = data[:262_144].decode("utf-8", errors="ignore")
            if is_sensitive_content(head_text, include_tags=False):
                return True
        return False

    def has_private_files(self) -> bool:
        """Return True if any file in this workspace triggers Tier-1 privacy rules."""
        with self._index_lock:
            if any(gist.is_private_tier1 for gist in self._gists_by_path.values()):
                return True
            if not self.workspace_root.exists():
                return False
            excluded_dirs = _EXCLUDED_DIRS
            has_exclude_res = bool(self._exclude_res)
            indexed = self._gists_by_path
            visited_inodes: set[tuple[int, int]] = set()
            try:
                root_st = os.stat(self._workspace_real)
                if root_st.st_ino:
                    visited_inodes.add((root_st.st_dev, root_st.st_ino))
            except OSError:
                pass
            stack: list[tuple[str, str]] = [(self._workspace_real, "")]
            while stack:
                abs_dir, rel_dir = stack.pop()
                prefix = f"{rel_dir}/" if rel_dir else ""
                try:
                    with os.scandir(abs_dir) as it:
                        for entry in it:
                            name = entry.name
                            if entry.is_file(follow_symlinks=False):
                                rel_path = prefix + name
                                if has_exclude_res and self._is_excluded_path(rel_path, is_dir=False):
                                    continue
                                if rel_path in indexed:
                                    continue
                                if self._is_private_tier1(rel_path):
                                    return True
                                if is_sensitive_file(entry.path, self._workspace_real):
                                    return True
                            elif entry.is_dir(follow_symlinks=False):
                                if name in excluded_dirs:
                                    continue
                                sub_rel = prefix + name
                                if has_exclude_res and self._is_excluded_path(sub_rel, is_dir=True):
                                    continue
                                try:
                                    st = entry.stat(follow_symlinks=False)
                                except OSError:
                                    continue
                                # Skip Windows junctions/reparse points (0x0400) and inode cycles without extra syscalls.
                                if getattr(st, "st_file_attributes", 0) & 0x0400:
                                    continue
                                if st.st_ino:
                                    dir_key = (st.st_dev, st.st_ino)
                                    if dir_key in visited_inodes:
                                        continue
                                    visited_inodes.add(dir_key)
                                stack.append((entry.path, sub_rel))
                except OSError:
                    continue
            return False

    def is_file_sensitive(self, file_path: Path | str) -> bool:
        """Return True if file_path triggers Tier-1 privacy rules by path, glob, or content."""
        rel_path = self._normalize_target_path(str(file_path))
        if self._is_private_tier1(rel_path):
            return True
        candidate = Path(file_path)
        if not candidate.is_absolute():
            candidate = self.workspace_root / candidate
        return is_sensitive_file(candidate, str(self.workspace_root))

    def _is_excluded_path(self, rel_path: str, is_dir: bool = False) -> bool:
        if is_dir:
            probe = f"{rel_path}/"
            return any(rx.match(probe) or rx.match(rel_path) for rx in self._exclude_res)
        return any(rx.match(rel_path) for rx in self._exclude_res)

    def _is_included_file(self, rel_path: str, filename: str) -> bool:
        if self._simple_include_exts is not None:
            dot_idx = filename.rfind(".")
            if dot_idx == -1 or filename[dot_idx:].lower() not in self._simple_include_exts:
                return False
            return not (self._exclude_res and self._is_excluded_path(rel_path, is_dir=False))
        if not self._include_res:
            dot_idx = filename.rfind(".")
            if dot_idx == -1 or filename[dot_idx:].lower() not in _SUPPORTED_EXTS:
                return False
            return not (self._exclude_res and self._is_excluded_path(rel_path, is_dir=False))
        if self._exclude_res and self._is_excluded_path(rel_path, is_dir=False):
            return False
        return any(rx.match(rel_path) for rx in self._include_res)

    def _extract_content(
        self, rel_path: str, language: str, data: bytes, is_private: bool
    ) -> tuple[
        str,
        list[str],
        list[tuple[str, list[str]]],
        dict[str, str],
        dict[str, int],
        dict[str, list[dict[str, Any]]],
    ]:
        if is_private and posixpath.basename(rel_path).lower().startswith(".env"):
            return "Private environment configuration (air-gapped)", [], [], {}, {}, {}
        if language == "dotenv":
            return "Environment template configuration", [], [], {}, {}, {}

        if self.use_tree_sitter:
            parser = _get_thread_ts_parser(language)
            if parser is not None:
                tree = parser.parse(data)
                root = tree.root_node
                fn_hashes, yield_counts, yield_sites = _extract_fn_ast_and_yields_from_ts(
                    language, root, data
                )
                if language == "python":
                    gist, symbols, imports = _ts_extract_python(root, data)
                    return gist, symbols, imports, fn_hashes, yield_counts, yield_sites
                text = data.decode("utf-8", errors="replace")
                if language in ("typescript", "tsx", "javascript"):
                    gist, symbols, imports = _ts_extract_js_ts(root, data, text)
                    return gist, symbols, imports, fn_hashes, yield_counts, yield_sites
                if language == "rust":
                    gist, symbols, imports = _ts_extract_rust(root, data, text)
                    return gist, symbols, imports, fn_hashes, yield_counts, yield_sites
                if language == "go":
                    gist, symbols, imports = _ts_extract_go(root, data, text)
                    return gist, symbols, imports, fn_hashes, yield_counts, yield_sites
                if language == "markdown":
                    gist, symbols, imports = _ts_extract_markdown(root, data, text)
                    return gist, symbols, imports, {}, {}, {}

        text = data.decode("utf-8", errors="replace")
        fn_hashes, yield_counts, yield_sites = _extract_fn_ast_and_yields_fallback(
            language, text
        )
        if language == "python":
            gist, symbols, imports = _fallback_extract_python(text)
            return gist, symbols, imports, fn_hashes, yield_counts, yield_sites
        if language in ("typescript", "tsx", "javascript"):
            gist, symbols, imports = _fallback_extract_js_ts(text)
            return gist, symbols, imports, fn_hashes, yield_counts, yield_sites
        if language == "rust":
            gist, symbols, imports = _fallback_extract_rust(text)
            return gist, symbols, imports, fn_hashes, yield_counts, yield_sites
        if language == "go":
            gist, symbols, imports = _fallback_extract_go(text)
            return gist, symbols, imports, fn_hashes, yield_counts, yield_sites
        if language == "markdown":
            gist, symbols, imports = _fallback_extract_markdown(text)
            return gist, symbols, imports, {}, {}, {}
        return _collapse_ws(text, 200), [], [], {}, {}, {}

    def _to_rel_posix(self, file_path: Path) -> str:
        candidate = Path(file_path)
        if not candidate.is_absolute():
            ws_candidate = self.workspace_root / candidate
            if ws_candidate.exists():
                candidate = ws_candidate
        real_file = os.path.realpath(str(candidate))
        return os.path.relpath(real_file, self._workspace_real).replace("\\", "/")

    def _parse_data(
        self, rel_path: str, data: bytes, mtime_ns: int
    ) -> _ParsedRecord:
        content_hash = hashlib.blake2b(data, digest_size=16).hexdigest()
        language = self._detect_language(rel_path)
        is_private = self._is_private_tier1(rel_path, data)
        (
            gist_text,
            symbols,
            raw_imports,
            fn_hashes,
            yield_counts,
            yield_sites,
        ) = self._extract_content(rel_path, language, data, is_private)
        if not gist_text and symbols:
            gist_text = f"{language} defining {', '.join(symbols[:6])}"
        return _ParsedRecord(
            rel_path=rel_path,
            content_hash=content_hash,
            language=language,
            semantic_gist=gist_text,
            symbols=symbols,
            raw_imports=raw_imports,
            mtime_ns=mtime_ns,
            is_private_tier1=is_private,
            function_hashes=fn_hashes,
            yield_boundary_count=yield_counts,
            yield_sites=yield_sites,
        )

    def index_file(self, file_path: Path) -> IndexedGist:
        """Parse a single file via tree-sitter/fallback into an IndexedGist."""
        candidate = Path(file_path)
        if not candidate.is_absolute():
            ws_candidate = self.workspace_root / candidate
            if ws_candidate.exists():
                candidate = ws_candidate
        abs_path = os.path.realpath(str(candidate))
        st = os.stat(abs_path)
        rel_path = self._to_rel_posix(Path(abs_path))
        data = _read_bytes(abs_path)
        rec = self._parse_data(rel_path, data, st.st_mtime_ns)
        if self._gists_by_path:
            ws_files = set(self._gists_by_path.keys()) | {rel_path}
            imports = self._resolve_file_imports(
                rel_path,
                rec.language,
                rec.raw_imports,
                ws_files,
                self._build_go_dir_index(ws_files),
            )
        else:
            imports = _dedup_preserve([spec for spec, _ in rec.raw_imports])
        return IndexedGist(
            workspace_hash=self.workspace_hash,
            rel_path=rec.rel_path,
            content_hash=rec.content_hash,
            language=rec.language,
            semantic_gist=rec.semantic_gist,
            symbols=rec.symbols,
            imports=imports,
            fan_in_count=0,
            mtime_ns=rec.mtime_ns,
            is_private_tier1=rec.is_private_tier1,
            function_hashes=rec.function_hashes,
            yield_boundary_count=rec.yield_boundary_count,
            yield_sites=rec.yield_sites,
        )

    def _read_go_module_name(self) -> str | None:
        go_mod = self.workspace_root / "go.mod"
        if not go_mod.is_file():
            return None
        try:
            content = go_mod.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        m = _RE_GO_MOD.search(content)
        return m.group(1).strip() if m else None

    @staticmethod
    def _build_go_dir_index(ws_files: set[str]) -> dict[str, list[str]]:
        by_dir: dict[str, list[str]] = {}
        for rel in ws_files:
            if rel.endswith(".go") and not rel.endswith("_test.go"):
                d = posixpath.dirname(rel)
                by_dir.setdefault(d, []).append(rel)
        for files in by_dir.values():
            files.sort()
        return by_dir

    @staticmethod
    def _resolve_python_module(
        mod_parts: list[str], ws_files: set[str]
    ) -> str | None:
        if not mod_parts:
            return None
        joined = "/".join(mod_parts)
        for cand in (
            f"{joined}.py",
            f"{joined}.pyi",
            f"{joined}/__init__.py",
            f"src/{joined}.py",
            f"src/{joined}.pyi",
            f"src/{joined}/__init__.py",
        ):
            if cand in ws_files:
                return cand
        return None

    def _resolve_python_import(
        self, src_rel: str, spec: str, names: list[str], ws_files: set[str]
    ) -> list[str]:
        src_dir = posixpath.dirname(src_rel)
        src_parts = [p for p in src_dir.split("/") if p]
        if spec.startswith("."):
            level = len(spec) - len(spec.lstrip("."))
            mod = spec[level:]
            up = level - 1
            if up > len(src_parts):
                return [spec]
            base_parts = src_parts[: len(src_parts) - up]
            mod_parts = base_parts + ([p for p in mod.split(".") if p] if mod else [])
        else:
            mod_parts = [p for p in spec.split(".") if p]

        resolved: list[str] = []
        if names:
            for nm in names:
                sub_hit = self._resolve_python_module(mod_parts + nm.split("."), ws_files)
                if sub_hit is not None:
                    resolved.append(sub_hit)
            if resolved:
                return resolved

        mod_hit = self._resolve_python_module(mod_parts, ws_files)
        if mod_hit is not None:
            return [mod_hit]
        return [spec]

    @staticmethod
    def _resolve_ts_js_import(
        src_rel: str, spec: str, ws_files: set[str]
    ) -> list[str]:
        if spec.startswith(("./", "../")) or spec in (".", ".."):
            src_dir = posixpath.dirname(src_rel)
            base = posixpath.normpath(posixpath.join(src_dir, spec) if src_dir else spec)
            if base == ".." or base.startswith("../"):
                return [spec]
        elif spec.startswith("@/"):
            base = spec[2:]
        else:
            return [spec]

        candidates: list[str] = [base]
        stem, ext = posixpath.splitext(base)
        if ext in (".js", ".jsx", ".mjs", ".cjs"):
            for ts_ext in _TS_EXTENSIONS:
                candidates.append(f"{stem}{ts_ext}")
        elif not ext:
            for ts_ext in _TS_EXTENSIONS:
                candidates.append(f"{base}{ts_ext}")
            for idx_ext in _TS_INDEX_EXTENSIONS:
                candidates.append(f"{base}{idx_ext}")

        if spec.startswith("@/"):
            src_base = f"src/{base}"
            candidates.append(src_base)
            for ts_ext in _TS_EXTENSIONS:
                candidates.append(f"{src_base}{ts_ext}")
            for idx_ext in _TS_INDEX_EXTENSIONS:
                candidates.append(f"{src_base}{idx_ext}")

        for cand in candidates:
            if cand in ws_files:
                return [cand]
        return [spec]

    @staticmethod
    def _resolve_rust_import(
        src_rel: str, spec: str, ws_files: set[str]
    ) -> list[str]:
        src_dir = posixpath.dirname(src_rel)
        src_stem = posixpath.splitext(posixpath.basename(src_rel))[0]

        if spec.startswith("mod::"):
            mod_name = spec[5:]
            candidates: list[str] = []
            if src_stem in ("lib", "main", "mod"):
                prefix = f"{src_dir}/" if src_dir else ""
                candidates.extend((f"{prefix}{mod_name}.rs", f"{prefix}{mod_name}/mod.rs"))
            else:
                base = f"{src_dir}/{src_stem}" if src_dir else src_stem
                candidates.extend((f"{base}/{mod_name}.rs", f"{base}/{mod_name}/mod.rs"))
            for cand in candidates:
                if cand in ws_files:
                    return [cand]
            return [spec]

        parts = [p for p in spec.split("::") if p]
        if not parts:
            return [spec]

        if parts[0] == "crate":
            rel_parts = parts[1:]
            roots = [""]
            if src_rel.startswith("src/") or any(f.startswith("src/") for f in ws_files):
                roots.insert(0, "src")
        elif parts[0] == "self":
            rel_parts = parts[1:]
            base = (
                src_dir
                if src_stem in ("lib", "main", "mod")
                else (f"{src_dir}/{src_stem}" if src_dir else src_stem)
            )
            roots = [base]
        elif parts[0] == "super":
            up = 0
            while up < len(parts) and parts[up] == "super":
                up += 1
            rel_parts = parts[up:]
            cur_dir = src_dir
            if src_stem in ("lib", "main", "mod"):
                for _ in range(up):
                    cur_dir = posixpath.dirname(cur_dir)
            else:
                for _ in range(max(0, up - 1)):
                    cur_dir = posixpath.dirname(cur_dir)
            roots = [cur_dir]
        else:
            return [spec]

        for end in range(len(rel_parts), 0, -1):
            sub = "/".join(rel_parts[:end])
            for root in roots:
                prefix = f"{root}/" if root else ""
                for cand in (f"{prefix}{sub}.rs", f"{prefix}{sub}/mod.rs"):
                    if cand in ws_files:
                        return [cand]
        return [spec]

    def _resolve_go_import(
        self,
        src_rel: str,
        spec: str,
        go_dirs: dict[str, list[str]],
    ) -> list[str]:
        if not go_dirs:
            return [spec]
        src_dir = posixpath.dirname(src_rel)
        if spec.startswith(("./", "../")):
            norm = posixpath.normpath(posixpath.join(src_dir, spec) if src_dir else spec)
            if norm in go_dirs:
                return go_dirs[norm]
            return [spec]

        if self._go_module_name and spec.startswith(self._go_module_name):
            sub = spec[len(self._go_module_name) :].lstrip("/")
            if sub in go_dirs:
                return go_dirs[sub]

        parts = [p for p in spec.split("/") if p]
        for start in range(len(parts)):
            cand_dir = "/".join(parts[start:])
            if cand_dir in go_dirs and cand_dir != src_dir:
                return go_dirs[cand_dir]
        return [spec]

    @staticmethod
    def _build_md_stem_map(ws_files: set[str]) -> dict[str, str]:
        md_map: dict[str, str] = {}
        for rel in sorted(f for f in ws_files if f.endswith(".md")):
            stem = posixpath.splitext(posixpath.basename(rel))[0].lower()
            md_map.setdefault(stem, rel)
            md_map.setdefault(rel.lower(), rel)
        return md_map

    @staticmethod
    def _resolve_markdown_link(
        src_rel: str,
        spec: str,
        ws_files: set[str],
        md_stem_map: dict[str, str] | None = None,
    ) -> list[str]:
        if spec.startswith("[[") and spec.endswith("]]"):
            target_name = spec[2:-2].strip().lower()
            if md_stem_map is not None:
                hit = md_stem_map.get(target_name)
                return [hit] if hit is not None else [spec]
            for rel in sorted(f for f in ws_files if f.endswith(".md")):
                stem = posixpath.splitext(posixpath.basename(rel))[0].lower()
                if stem == target_name or rel.lower() == target_name:
                    return [rel]
            return [spec]

        src_dir = posixpath.dirname(src_rel)
        norm = posixpath.normpath(posixpath.join(src_dir, spec) if src_dir else spec)
        if norm.startswith("../") or norm == "..":
            return [spec]
        for cand in (norm, f"{norm}.md", f"{norm}/README.md"):
            if cand in ws_files:
                return [cand]
        return [spec]

    def _resolve_file_imports(
        self,
        src_rel: str,
        language: str,
        raw_imports: list[tuple[str, list[str]]],
        ws_files: set[str],
        go_dirs: dict[str, list[str]],
        md_stem_map: dict[str, str] | None = None,
    ) -> list[str]:
        if not raw_imports:
            return []
        resolved: list[str] = []
        for spec, names in raw_imports:
            if language == "python":
                resolved.extend(self._resolve_python_import(src_rel, spec, names, ws_files))
            elif language in ("typescript", "tsx", "javascript"):
                resolved.extend(self._resolve_ts_js_import(src_rel, spec, ws_files))
            elif language == "rust":
                resolved.extend(self._resolve_rust_import(src_rel, spec, ws_files))
            elif language == "go":
                resolved.extend(self._resolve_go_import(src_rel, spec, go_dirs))
            elif language == "markdown":
                resolved.extend(
                    self._resolve_markdown_link(src_rel, spec, ws_files, md_stem_map)
                )
            else:
                resolved.append(spec)
        return _dedup_preserve(resolved)

    def _recompute_graph(self) -> list[IndexedGist]:
        ws_files = set(self._records.keys())
        go_dirs = self._build_go_dir_index(ws_files)
        self._go_module_name = self._read_go_module_name() if go_dirs else None
        md_stem_map = self._build_md_stem_map(ws_files)

        reverse_edges: dict[str, set[str]] = {rel: set() for rel in ws_files}
        resolved_imports_map: dict[str, list[str]] = {}

        for rel, rec in self._records.items():
            resolved = self._resolve_file_imports(
                rel, rec.language, rec.raw_imports, ws_files, go_dirs, md_stem_map
            )
            resolved_imports_map[rel] = resolved
            for target in resolved:
                if target in ws_files and target != rel:
                    reverse_edges[target].add(rel)

        ws_hash = self.workspace_hash
        prev_by_path = self._gists_by_path
        updated_by_path: dict[str, IndexedGist] = {}
        ordered: list[IndexedGist] = []
        changed: list[IndexedGist] = []
        for rel in sorted(ws_files):
            rec = self._records[rel]
            gist = IndexedGist.model_construct(
                workspace_hash=ws_hash,
                rel_path=rec.rel_path,
                content_hash=rec.content_hash,
                language=rec.language,
                semantic_gist=rec.semantic_gist,
                symbols=rec.symbols,
                imports=resolved_imports_map[rel],
                fan_in_count=len(reverse_edges[rel]),
                mtime_ns=rec.mtime_ns,
                is_private_tier1=rec.is_private_tier1,
                function_hashes=rec.function_hashes,
                yield_boundary_count=rec.yield_boundary_count,
                yield_sites=rec.yield_sites,
            )
            updated_by_path[rel] = gist
            ordered.append(gist)
            prev_gist = prev_by_path.get(rel)
            if prev_gist is None or prev_gist != gist:
                changed.append(gist)

        self._reverse_edges = reverse_edges
        self._gists_by_path = updated_by_path
        self._cached_result = ordered
        self.last_changed_gists = changed
        return list(ordered)

    @staticmethod
    def _is_unsafe_broad_root(ws_real: str) -> bool:
        norm_ws = os.path.normcase(ws_real).rstrip("\\/")
        if not norm_ws or os.path.dirname(ws_real) == ws_real:
            return True
        try:
            home_real = os.path.normcase(os.path.realpath(str(Path.home()))).rstrip("\\/")
            if home_real and norm_ws == home_real:
                return True
        except OSError:
            pass
        return False

    def index_workspace(self, incremental: bool = True) -> list[IndexedGist]:
        """Scan workspace files using mtime + content-hash delta skipping."""
        with self._index_lock:
            if (
                not self.workspace_root.exists()
                or self.max_files <= 0
                or self._is_unsafe_broad_root(self._workspace_real)
            ):
                self.last_removed_paths = sorted(self._gists_by_path.keys())
                self.last_changed_gists = []
                self._dir_mtimes.clear()
                self._file_stats.clear()
                self._records.clear()
                self._gists_by_path.clear()
                self._reverse_edges.clear()
                self._cached_result = []
                return []

            if not incremental:
                self._dir_mtimes.clear()
                self._file_stats.clear()
                self._records.clear()
                self._gists_by_path.clear()
                self._reverse_edges.clear()
                self._cached_result = None

            file_stats = self._file_stats
            records = self._records
            excluded_dirs = _EXCLUDED_DIRS
            has_include_res = bool(self._include_res)
            has_exclude_res = bool(self._exclude_res)
            supported_exts = _SUPPORTED_EXTS
            simple_exts = self._simple_include_exts if has_include_res else supported_exts

            seen_paths: list[str] = []
            pending_parse: list[tuple[str, str, int]] = []
            new_dir_mtimes: dict[str, int] = {}
            any_changed = False

            visited_inodes: set[tuple[int, int]] = set()
            try:
                root_st = os.stat(self._workspace_real)
                new_dir_mtimes[""] = root_st.st_mtime_ns
                if root_st.st_ino:
                    visited_inodes.add((root_st.st_dev, root_st.st_ino))
            except OSError:
                pass

            stack: list[tuple[str, str]] = [(self._workspace_real, "")]
            while stack:
                if self.max_files > 0 and len(seen_paths) >= self.max_files:
                    break
                abs_dir, rel_dir = stack.pop()
                prefix = f"{rel_dir}/" if rel_dir else ""
                try:
                    with os.scandir(abs_dir) as it:
                        for entry in it:
                            name = entry.name
                            if entry.is_file(follow_symlinks=False):
                                if simple_exts is not None:
                                    dot_idx = name.rfind(".")
                                    if dot_idx == -1 or name[dot_idx:].lower() not in simple_exts:
                                        continue
                                    rel_path = prefix + name
                                    if has_exclude_res and self._is_excluded_path(
                                        rel_path, is_dir=False
                                    ):
                                        continue
                                else:
                                    rel_path = prefix + name
                                    if not self._is_included_file(rel_path, name):
                                        continue

                                seen_paths.append(rel_path)
                                try:
                                    st = entry.stat(follow_symlinks=False)
                                except OSError:
                                    continue
                                sig = (st.st_mtime_ns, st.st_size)
                                if (
                                    incremental
                                    and file_stats.get(rel_path) == sig
                                    and rel_path in records
                                ):
                                    if self.max_files > 0 and len(seen_paths) >= self.max_files:
                                        break
                                    continue
                                any_changed = True
                                file_stats[rel_path] = sig
                                pending_parse.append((entry.path, rel_path, st.st_mtime_ns))
                                if self.max_files > 0 and len(seen_paths) >= self.max_files:
                                    break
                            elif entry.is_dir(follow_symlinks=False):
                                if name in excluded_dirs:
                                    continue
                                sub_rel = prefix + name
                                if has_exclude_res and self._is_excluded_path(
                                    sub_rel, is_dir=True
                                ):
                                    continue
                                try:
                                    st = entry.stat(follow_symlinks=False)
                                except OSError:
                                    continue
                                # Skip Windows junctions/reparse points (0x0400) and inode cycles without extra syscalls.
                                if getattr(st, "st_file_attributes", 0) & 0x0400:
                                    continue
                                if st.st_ino:
                                    dir_key = (st.st_dev, st.st_ino)
                                    if dir_key in visited_inodes:
                                        continue
                                    visited_inodes.add(dir_key)
                                new_dir_mtimes[sub_rel] = st.st_mtime_ns
                                stack.append((entry.path, sub_rel))
                except OSError:
                    continue

            self._dir_mtimes = new_dir_mtimes

            if (
                not any_changed
                and len(seen_paths) == len(records)
                and self._cached_result is not None
            ):
                self.last_changed_gists = []
                self.last_removed_paths = []
                return list(self._cached_result)

            removed_paths: list[str] = []
            if any_changed or len(seen_paths) != len(records):
                seen_set = set(seen_paths)
                for rel_path in list(records.keys()):
                    if rel_path not in seen_set:
                        records.pop(rel_path, None)
                        file_stats.pop(rel_path, None)
                        removed_paths.append(rel_path)
            self.last_removed_paths = removed_paths

            if len(pending_parse) >= 32:
                if self.use_tree_sitter:
                    seen_langs = {self._detect_language(item[1]) for item in pending_parse}
                    for lang in seen_langs:
                        if lang not in {"dotenv", "text"}:
                            _get_ts_parser(lang)
                workers = min(8, (os.cpu_count() or 4) * 2, len(pending_parse))

                def _read_and_parse(item: tuple[str, str, int]) -> tuple[str, _ParsedRecord]:
                    abs_path, rel_path, mtime_ns = item
                    return rel_path, self._parse_data(rel_path, _read_bytes(abs_path), mtime_ns)

                with ThreadPoolExecutor(max_workers=workers) as executor:
                    for rel_path, rec in executor.map(_read_and_parse, pending_parse):
                        records[rel_path] = rec
            else:
                for abs_path, rel_path, mtime_ns in pending_parse:
                    records[rel_path] = self._parse_data(
                        rel_path, _read_bytes(abs_path), mtime_ns
                    )

            return self._recompute_graph()

    def _normalize_target_path(self, target: str) -> str:
        norm = target.replace("\\", "/").strip()
        while norm.startswith("./"):
            norm = norm[2:]
        if norm in self._gists_by_path:
            return norm
        try:
            p = Path(target)
            if p.is_absolute():
                return os.path.relpath(os.path.realpath(str(p)), self._workspace_real).replace(
                    "\\", "/"
                )
        except OSError:
            pass
        return norm

    def compute_blast_radius(self, target_paths: list[str]) -> float:
        """Compute normalized structural blast radius B in [0.0, 1.0] from fan-in edges."""
        if not target_paths:
            return 0.0
        if self._cached_result is None:
            self.index_workspace(incremental=True)

        total_files = len(self._gists_by_path)
        if total_files <= 1:
            return 0.0

        valid_targets = [
            norm
            for raw in target_paths
            if (norm := self._normalize_target_path(raw)) in self._gists_by_path
        ]
        if not valid_targets:
            return 0.0

        impacted: set[str] = set()
        for target in valid_targets:
            visited: set[str] = {target}
            queue: list[str] = [target]
            while queue:
                cur = queue.pop()
                for importer in self._reverse_edges.get(cur, ()):
                    if importer not in visited:
                        visited.add(importer)
                        impacted.add(importer)
                        queue.append(importer)

        if not impacted:
            return 0.0
        return min(1.0, len(impacted) / float(total_files - 1))


def diff_function_hashes(old_gist: IndexedGist, new_gist: IndexedGist) -> dict[str, list[str]]:
    """Compare per-function AST hashes across two IndexedGist snapshots."""
    old_hashes = old_gist.function_hashes
    new_hashes = new_gist.function_hashes
    old_keys = set(old_hashes.keys())
    new_keys = set(new_hashes.keys())

    unchanged: list[str] = []
    changed: list[str] = []
    for fn_name in sorted(old_keys & new_keys):
        if (
            old_hashes[fn_name] == new_hashes[fn_name]
            and old_gist.yield_boundary_count.get(fn_name, 0)
            == new_gist.yield_boundary_count.get(fn_name, 0)
        ):
            unchanged.append(fn_name)
        else:
            changed.append(fn_name)

    return {
        "unchanged": unchanged,
        "changed": changed,
        "added": sorted(new_keys - old_keys),
        "removed": sorted(old_keys - new_keys),
    }


def format_index_diagnostics(gists: Sequence[IndexedGist]) -> dict[str, Any]:
    """Summarize per-function AST hashes and yield boundaries for CLI diagnostics."""
    total_functions = 0
    total_yields = 0
    functions_with_yields = 0
    languages: dict[str, int] = {}
    files: list[dict[str, Any]] = []

    for gist in gists:
        fn_count = len(gist.function_hashes)
        yield_total = sum(gist.yield_boundary_count.values())
        total_functions += fn_count
        total_yields += yield_total
        functions_with_yields += sum(
            1 for count in gist.yield_boundary_count.values() if count > 0
        )
        languages[gist.language] = languages.get(gist.language, 0) + 1
        files.append(
            {
                "rel_path": gist.rel_path,
                "language": gist.language,
                "function_count": fn_count,
                "yield_boundary_total": yield_total,
                "function_hashes": dict(gist.function_hashes),
                "yield_boundary_count": dict(gist.yield_boundary_count),
                "yield_sites": dict(gist.yield_sites),
            }
        )

    return {
        "total_files": len(gists),
        "total_functions": total_functions,
        "total_yield_boundaries": total_yields,
        "functions_with_yields": functions_with_yields,
        "languages": languages,
        "files": files,
    }


def extract_import_edges(gists: Sequence[IndexedGist]) -> list[tuple[str, str]]:
    """Extract normalized (src_rel, dst_rel) import edge pairs from indexed gists."""
    edges: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for gist in gists:
        src = gist.rel_path.replace("\\", "/").strip("/")
        if not src:
            continue
        for target in gist.imports:
            dst = target.replace("\\", "/").strip("/")
            if not dst or dst == src:
                continue
            edge = (src, dst)
            if edge not in seen:
                seen.add(edge)
                edges.append(edge)
    return edges


__all__ = [
    "AstGistIndexer",
    "check_text_air_gap",
    "diff_function_hashes",
    "extract_function_ast_and_yields",
    "extract_import_edges",
    "format_index_diagnostics",
    "is_sensitive_content",
    "is_sensitive_file",
    "is_sensitive_path",
]
