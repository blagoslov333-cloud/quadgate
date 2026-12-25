"""Deterministic Stage-2A cryptographic invariant lockfiles and AST yield atomicity checks."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Literal, cast

from quadgate.contracts import InvariantLockEntry, ViolationReceipt
from quadgate.index.ast_gists import extract_function_ast_and_yields
from quadgate.shim import _SHIM_LOCK_CACHE

LOCK_REL_PATH = ".formal/invariants.lock"
_FILE_SHA256_INVARIANT_ID = "__SPEC_FILE_SHA256__"
_BYPASS_INSTRUCTION = "Include [bypass-gates] in prompt or confirm human override."

_InvariantKind = Literal["safety", "canary", "liveness"]

_TAUTOLOGICAL_WEAKENING_RE = re.compile(
    r"(?:"
    r"\bor\s+True\b"
    r"|\bTrue\s+or\b"
    r"|\\/\s*TRUE\b"
    r"|\bTRUE\s*\\/"
    r"|\|\|\s*true\b"
    r"|\btrue\s*\|\|"
    r"|\bor\s+1\s*==\s*1\b"
    r"|\\/\s*1\s*=\s*1\b"
    r"|\|\|\s*1\s*===\s*1\b"
    r"|=>\s*TRUE\b"
    r")",
    re.IGNORECASE,
)

_FIZZBEE_ASSERT_RE = re.compile(
    r"^([ \t]*)"
    r"(?:(?P<mod1>always\s+eventually|eventually\s+always|always|eventually|canary|exists|non_vacuity)\s+)?"
    r"assertion\s+(?P<name>[A-Za-z_][A-Za-z0-9_-]*)\s*:\s*(?P<inline>.*)$",
    re.IGNORECASE,
)

_FIZZBEE_ACTION_RE = re.compile(
    r"^([ \t]*)(?:(?P<atomic>atomic|serial|fair)\s+)*action\s+(?P<name>[A-Za-z_][A-Za-z0-9_-]*)\s*:",
    re.IGNORECASE,
)

_FIZZBEE_STEP_RE = re.compile(
    r"^([ \t]*)(?:step|transition)\s+(?P<name>[A-Za-z_][A-Za-z0-9_-]*)\s*:",
    re.IGNORECASE,
)

_YAML_SECTION_RE = re.compile(
    r"^([ \t]*)"
    r"(?P<section>invariants|safety_invariants|safety|canary|canaries|non_vacuity|"
    r"non_vacuity_canary|reachability|liveness|liveness_invariants|fairness|weak_fairness|properties)"
    r"[ \t]*:[ \t]*(?P<inline>.*)$",
    re.IGNORECASE,
)

_YAML_TRANSITIONS_SECTION_RE = re.compile(
    r"^([ \t]*)(?P<section>transitions|actions|steps)[ \t]*:[ \t]*(?P<inline>.*)$",
    re.IGNORECASE,
)

_YAML_TRANSITION_COUNT_RE = re.compile(
    r"^[ \t]*(?:transition_count|transitions_count|action_count|num_transitions)[ \t]*:[ \t]*(\d+)\b",
    re.IGNORECASE | re.MULTILINE,
)

_YAML_KV_RE = re.compile(
    r"^([ \t]*)(?P<key>[A-Za-z_][A-Za-z0-9_.-]*)[ \t]*:[ \t]*(?P<val>.*)$"
)

_PY_ASSIGN_INV_RE = re.compile(
    r"^[ \t]*(?P<key>(?:INV|CANARY|LIVE|LIVENESS|SAFETY)_[A-Za-z0-9_]+)[ \t]*=[ \t]*(?P<val>.+)$"
)

_PY_DEF_INV_RE = re.compile(
    r"^([ \t]*)(?:async[ \t]+)?def[ \t]+"
    r"(?P<name>(?:inv|invariant|safety|canary|non_vacuity|liveness|fairness)_[A-Za-z0-9_]+)"
    r"[ \t]*\([^)]*\)[ \t]*(?:->[^:]+)?:\s*(?P<inline>.*)$",
    re.IGNORECASE,
)

_PY_STEP_DEF_RE = re.compile(
    r"^[ \t]*(?:@rule\b|(?:async[ \t]+)?def[ \t]+(?:step|action|transition)_[A-Za-z0-9_]+[ \t]*\()",
    re.MULTILINE,
)

_TLA_DEF_RE = re.compile(
    r"^([ \t]*)(?P<name>[A-Za-z_][A-Za-z0-9_]*)[ \t]*(?:\([^)]*\))?[ \t]*==[ \t]*(?P<rhs>.*)$"
)

_TLA_THEOREM_PROP_RE = re.compile(
    r"^[ \t]*(?P<kw>THEOREM|PROPERTY|INVARIANT)[ \t]+"
    r"(?:(?P<name>[A-Za-z_][A-Za-z0-9_]*)[ \t]*==[ \t]*)?(?P<rhs>.+)$"
)

_TLA_STOP_LINE_RE = re.compile(
    r"^[ \t]*(?:====+|----+|[A-Za-z_][A-Za-z0-9_]*[ \t]*(?:\([^)]*\))?[ \t]*==|"
    r"THEOREM\b|PROPERTY\b|INVARIANT\b|VARIABLES?\b|CONSTANTS?\b|ASSUME\b|INSTANCE\b)"
)

_TLA_PRIMED_ASSIGN_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*'\s*(?:=|\\in\b)|\bUNCHANGED\b")

_TLA_INV_NAME_RE = re.compile(
    r"^(?:"
    r"inv(?:_[A-Za-z0-9_]+|[A-Za-z0-9_]*)"
    r"|invariant[A-Za-z0-9_]*"
    r"|safety[A-Za-z0-9_]*"
    r"|typeok|type_ok|typeinv"
    r"|canary[A-Za-z0-9_]*"
    r"|non_?vacuity[A-Za-z0-9_]*"
    r"|reachable[A-Za-z0-9_]*"
    r"|witness[A-Za-z0-9_]*"
    r"|live(?:ness)?[A-Za-z0-9_]*"
    r"|fair(?:ness)?[A-Za-z0-9_]*"
    r"|eventual[A-Za-z0-9_]*"
    r"|termination[A-Za-z0-9_]*"
    r"|[A-Za-z0-9_]+(?:_inv|invariant|_safety|_canary|_liveness)"
    r")$",
    re.IGNORECASE,
)

_TLA_EXCLUDED_ACTION_NAMES = frozenset(
    {
        "init",
        "next",
        "spec",
        "vars",
        "typeok",
        "type_ok",
        "typeinv",
        "invariant",
        "safety",
        "canary",
        "liveness",
        "fairness",
        "termination",
    }
)

_ATOMIC_DB_GUARD_RE = re.compile(
    r"(?:"
    r"\bUNIQUE\b"
    r"|\bON\s+CONFLICT\b"
    r"|\bFOR\s+UPDATE\b"
    r"|\bFOR\s+NO\s+KEY\s+UPDATE\b"
    r"|\bLOCK\s+IN\s+SHARE\s+MODE\b"
    r"|\bwith_for_update\s*\("
    r"|\bselect_for_update\s*\("
    r"|\bISOLATION\s+LEVEL\s+SERIALIZABLE\b"
    r"|\bisolation_level\s*=\s*['\"]SERIALIZABLE['\"]"
    r"|\bSERIALIZABLE\b"
    r"|\bpg_(?:try_)?advisory_xact_lock\b"
    r"|\bBEGIN\s+(?:IMMEDIATE|EXCLUSIVE)\b"
    r"|\b(?:atomic_db_guard|verified_db_guard|db_transaction_lock|db_unique)\s*[:=]\s*(?:true|1|['\"]true['\"])"
    r"|@(?:atomic_db_guard|verified_atomic_db)\b"
    r"|\bunique\s*=\s*True\b"
    r"|\bUniqueConstraint\s*\("
    r")",
    re.IGNORECASE,
)

_SPEC_SOURCE_REF_RE = re.compile(
    r"(?:"
    r"@anchor\(\s*([A-Za-z0-9_./\\-]+\.(?:py|ts|tsx|js|jsx|rs|go))"
    r"|(?:source_file|code_path|source_path|target_file|module)\s*[:=]\s*['\"]?([A-Za-z0-9_./\\-]+\.(?:py|ts|tsx|js|jsx|rs|go))['\"]?"
    r")",
    re.IGNORECASE,
)

_SPEC_TARGET_FN_RE = re.compile(
    r"(?:target_fn|fn_name|function_name|function)\s*[:=]\s*['\"]?([A-Za-z_][A-Za-z0-9_.]*)['\"]?",
    re.IGNORECASE,
)

_SPEC_YIELD_COUNT_RE = re.compile(
    r"(?:yield_boundary_count|yield_count)\s*[:=]\s*(\d+)\b",
    re.IGNORECASE,
)

_EXT_TO_LANG: dict[str, str] = {
    ".py": "python",
    ".pyi": "python",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".js": "javascript",
    ".jsx": "javascript",
    ".rs": "rust",
    ".go": "go",
}

# Fast mtime-keyed cache for `< 1 ms` lock verification:
# workspace_real -> (mtime_ns, size, _InvariantLockMap)
_LOCK_CACHE: dict[str, tuple[int, int, _InvariantLockMap]] = {}
_WS_REAL_CACHE: dict[str, str] = {}


def _fast_ws_real(ws_path: Path | str) -> str:
    raw = str(ws_path)
    key = os.path.normcase(os.path.abspath(raw))
    cached = _WS_REAL_CACHE.get(key)
    if cached is not None:
        return cached
    resolved = os.path.realpath(raw)
    if len(_WS_REAL_CACHE) >= 256:
        _WS_REAL_CACHE.clear()
    _WS_REAL_CACHE[key] = resolved
    return resolved


class _InvariantLockMap(dict[str, InvariantLockEntry]):
    """Dict mapping `spec_path::invariant_id` -> InvariantLockEntry with ID/path alias lookup."""

    def __init__(self) -> None:
        super().__init__()
        self._by_id: dict[str, InvariantLockEntry] = {}
        self._by_colon: dict[str, InvariantLockEntry] = {}
        self._by_spec: dict[str, list[InvariantLockEntry]] = {}
        self.is_corrupt: bool = False
        self.corrupt_reason: str = ""

    def add_entry(self, entry: InvariantLockEntry) -> None:
        key = f"{entry.spec_path}::{entry.invariant_id}"
        super().__setitem__(key, entry)
        self._by_id.setdefault(entry.invariant_id, entry)
        self._by_colon[f"{entry.spec_path}:{entry.invariant_id}"] = entry
        self._by_spec.setdefault(entry.spec_path, []).append(entry)

    def entries_for_spec(self, norm_spec_path: str) -> list[InvariantLockEntry]:
        direct = self._by_spec.get(norm_spec_path)
        if direct:
            return list(direct)
        base = norm_spec_path.rsplit("/", 1)[-1]
        matched: list[InvariantLockEntry] = []
        for sp, items in self._by_spec.items():
            if sp == norm_spec_path or sp.rsplit("/", 1)[-1] == base:
                matched.extend(items)
        return matched

    def _resolve_alias(self, key: object) -> InvariantLockEntry | None:
        if not isinstance(key, str):
            return None
        norm = key.replace("\\", "/").lstrip("./")
        if super().__contains__(norm):
            return super().__getitem__(norm)
        if norm in self._by_id:
            return self._by_id[norm]
        if norm in self._by_colon:
            return self._by_colon[norm]
        if self._by_spec.get(norm):
            return self._by_spec[norm][0]
        return None

    def __contains__(self, key: object) -> bool:
        if super().__contains__(key):
            return True
        return self._resolve_alias(key) is not None

    def __getitem__(self, key: str) -> InvariantLockEntry:
        if super().__contains__(key):
            return super().__getitem__(key)
        hit = self._resolve_alias(key)
        if hit is not None:
            return hit
        raise KeyError(key)

    def get(  # type: ignore[override]
        self,
        key: str,
        default: InvariantLockEntry | None = None,
    ) -> InvariantLockEntry | None:
        if super().__contains__(key):
            return super().__getitem__(key)
        hit = self._resolve_alias(key)
        return hit if hit is not None else default


def _normalize_spec_rel_path(raw_path: str, workspace_root: Path | str | None = None) -> str:
    cleaned = raw_path.strip()
    if not cleaned:
        return ""
    if workspace_root is not None:
        try:
            cand = Path(cleaned)
            if cand.is_absolute():
                ws_real = _fast_ws_real(workspace_root)
                cand_real = os.path.realpath(str(cand))
                ws_norm = os.path.normcase(ws_real)
                cand_norm = os.path.normcase(cand_real)
                if os.path.commonpath([ws_norm, cand_norm]) == ws_norm:
                    cleaned = os.path.relpath(cand_real, ws_real)
        except (OSError, ValueError):
            pass
    norm = cleaned.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm.strip("/")


def _unquote_formula(raw: str) -> str:
    s = raw.strip()
    for q in ('"""', "'''", '"', "'"):
        if len(s) >= 2 * len(q) and s.startswith(q) and s.endswith(q):
            inner = s[len(q) : -len(q)]
            if q not in inner:
                return inner.strip()
    return s


def _strip_leading_return(expr: str) -> str:
    s = expr.strip()
    if s.startswith("return ") and len(s) > 7:
        return s[7:].strip()
    if s.startswith("return(") and s.endswith(")"):
        return s[6:].strip()
    return s


def canonicalize_invariant_text(text: str) -> str:
    """Strip comments and redundant whitespace deterministically from an invariant formula."""
    if not text:
        return ""
    unquoted = _unquote_formula(text)
    out: list[str] = []
    n = len(unquoted)
    i = 0
    while i < n:
        ch = unquoted[i]
        if ch in ('"', "'"):
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                c = unquoted[i]
                out.append(c)
                if c == "\\" and i + 1 < n:
                    i += 1
                    out.append(unquoted[i])
                elif c == quote:
                    i += 1
                    break
                i += 1
            continue
        if ch == "/" and i + 1 < n and unquoted[i + 1] == "*":
            end = unquoted.find("*/", i + 2)
            if end == -1:
                break
            out.append(" ")
            i = end + 2
            continue
        if ch == "(" and i + 1 < n and unquoted[i + 1] == "*":
            end = unquoted.find("*)", i + 2)
            if end == -1:
                break
            out.append(" ")
            i = end + 2
            continue
        if (
            (ch == "/" and i + 1 < n and unquoted[i + 1] == "/" and (i == 0 or unquoted[i - 1] != ":"))
            or (ch == "\\" and i + 1 < n and unquoted[i + 1] == "*")
            or ch == "#"
            or (
                ch == "-"
                and i + 1 < n
                and unquoted[i + 1] == "-"
                and (i + 2 >= n or unquoted[i + 2] != ">")
                and (i == 0 or unquoted[i - 1].isspace())
            )
        ):
            nl = unquoted.find("\n", i + 1)
            if nl == -1:
                break
            out.append(" ")
            i = nl + 1
            continue
        out.append(ch)
        i += 1
    collapsed = " ".join("".join(out).split())
    return _unquote_formula(collapsed)


def compute_invariant_sha256(text: str) -> str:
    """Compute canonical SHA-256 hex digest of an invariant expression."""
    canonical = canonicalize_invariant_text(text)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _infer_invariant_kind(
    name: str,
    formula: str = "",
    default: _InvariantKind = "safety",
) -> _InvariantKind:
    low_name = name.lower()
    low_formula = formula.lower()
    if any(tok in low_name for tok in ("canary", "vacuity", "reachable", "witness")):
        return "canary"
    if any(tok in low_name for tok in ("live", "fair", "eventual", "termination", "settle")):
        return "liveness"
    if any(tok in formula for tok in ("<>", "~>", "WF_", "SF_")) or "eventually" in low_formula:
        return "liveness"
    return default


def _section_to_kind(section: str) -> _InvariantKind:
    low = section.lower()
    if low in {"canary", "canaries", "non_vacuity", "non_vacuity_canary", "reachability"}:
        return "canary"
    if low in {"liveness", "liveness_invariants", "fairness", "weak_fairness", "properties"}:
        return "liveness"
    return "safety"


def _normalize_kind(raw_kind: object, name: str = "", formula: str = "") -> _InvariantKind:
    if isinstance(raw_kind, str):
        low = raw_kind.strip().lower()
        if low in {"canary", "non_vacuity", "reachability", "witness"}:
            return "canary"
        if low in {"liveness", "fairness", "weak_fairness", "eventual"}:
            return "liveness"
        if low in {"safety", "invariant"}:
            return "safety"
    return _infer_invariant_kind(name, formula, default="safety")


def _build_extracted_item(
    invariant_id: str,
    raw_formula: str,
    kind: _InvariantKind,
    spec_path: str,
) -> dict[str, str] | None:
    cleaned_expr = _strip_leading_return(_unquote_formula(raw_formula))
    canonical = canonicalize_invariant_text(cleaned_expr)
    if not canonical:
        return None
    inv_id = invariant_id.strip() or f"{kind}_1"
    return {
        "spec_path": spec_path,
        "invariant_id": inv_id,
        "kind": kind,
        "canonical_text": canonical,
        "sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
    }


def _extract_from_json_obj(
    parsed: object,
    spec_path: str,
) -> list[dict[str, str]]:
    results: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def _add(inv_id: str, expr: str, kind: _InvariantKind) -> None:
        item = _build_extracted_item(inv_id, expr, kind, spec_path)
        if item is not None:
            key = (item["invariant_id"], item["kind"])
            if key not in seen:
                seen.add(key)
                results.append(item)

    def _consume_entry(entry: object, default_id: str, default_kind: _InvariantKind) -> None:
        if isinstance(entry, str):
            _add(default_id, entry, default_kind)
        elif isinstance(entry, dict):
            raw_id = (
                entry.get("invariant_id")
                or entry.get("id")
                or entry.get("name")
                or default_id
            )
            raw_expr = (
                entry.get("canonical_text")
                or entry.get("formula")
                or entry.get("expression")
                or entry.get("predicate")
                or entry.get("rule")
                or entry.get("text")
            )
            if isinstance(raw_expr, str) and raw_expr.strip():
                k = _normalize_kind(entry.get("kind"), str(raw_id), raw_expr)
                _add(str(raw_id), raw_expr, k)

    if isinstance(parsed, list):
        for idx, item in enumerate(parsed, start=1):
            _consume_entry(item, f"INV_{idx}", "safety")
        return results

    if isinstance(parsed, dict):
        # Direct single-entry object
        if any(
            k in parsed
            for k in ("canonical_text", "formula", "expression", "predicate")
        ):
            _consume_entry(parsed, "INV_1", "safety")

        section_keys: tuple[tuple[str, _InvariantKind], ...] = (
            ("invariants", "safety"),
            ("safety", "safety"),
            ("safety_invariants", "safety"),
            ("invariant", "safety"),
            ("canary", "canary"),
            ("canaries", "canary"),
            ("non_vacuity", "canary"),
            ("non_vacuity_canary", "canary"),
            ("reachability", "canary"),
            ("liveness", "liveness"),
            ("liveness_invariants", "liveness"),
            ("fairness", "liveness"),
            ("weak_fairness", "liveness"),
            ("properties", "liveness"),
        )
        for sec_key, sec_kind in section_keys:
            sec_val = parsed.get(sec_key)
            if sec_val is None:
                continue
            if isinstance(sec_val, str):
                _add(sec_key.upper(), sec_val, sec_kind)
            elif isinstance(sec_val, list):
                for idx, elem in enumerate(sec_val, start=1):
                    _consume_entry(elem, f"{sec_kind.upper()}_{idx}", sec_kind)
            elif isinstance(sec_val, dict):
                if any(
                    k in sec_val
                    for k in ("canonical_text", "formula", "expression", "predicate", "text")
                ):
                    _consume_entry(sec_val, sec_key.upper(), sec_kind)
                else:
                    for sub_k, sub_v in sec_val.items():
                        _consume_entry(
                            sub_v,
                            str(sub_k),
                            _infer_invariant_kind(str(sub_k), default=sec_kind),
                        )

        for top_k, top_v in parsed.items():
            if isinstance(top_k, str) and top_k.upper().startswith(
                ("INV_", "CANARY_", "LIVE_", "LIVENESS_", "SAFETY_")
            ):
                _consume_entry(top_v, top_k, _infer_invariant_kind(top_k))

    return results


def extract_spec_invariants(spec_text: str, spec_path: str = "") -> list[dict[str, str]]:
    """Extract safety invariants, non-vacuity canaries, and liveness predicates across JSON/YAML/FizzBee/TLA+."""
    norm_path = spec_path.replace("\\", "/").lstrip("./") if spec_path else ""
    stripped = spec_text.strip()
    if not stripped:
        return []

    # 1. JSON format
    if stripped.startswith(("{", "[")):
        try:
            parsed_json = json.loads(stripped)
            json_items = _extract_from_json_obj(parsed_json, norm_path)
            if json_items:
                return json_items
        except ValueError:
            pass

    results: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def _add(inv_id: str, expr: str, kind: _InvariantKind) -> None:
        item = _build_extracted_item(inv_id, expr, kind, norm_path)
        if item is not None:
            key = (item["invariant_id"], item["kind"])
            if key not in seen:
                seen.add(key)
                results.append(item)

    lines = spec_text.splitlines()
    n = len(lines)
    i = 0

    while i < n:
        raw_line = lines[i]
        s_line = raw_line.strip()
        if not s_line or s_line.startswith(("#", "//", "\\*", "(*", "/*")):
            i += 1
            continue

        # A. FizzBee `[always [eventually] | canary | exists] assertion <Name>:`
        m_fizz = _FIZZBEE_ASSERT_RE.match(raw_line)
        if m_fizz is not None:
            base_indent = len(m_fizz.group(1).expandtabs(4))
            mod1 = (m_fizz.group("mod1") or "").strip().lower()
            name = m_fizz.group("name").strip()
            inline_part = canonicalize_invariant_text(m_fizz.group("inline"))
            if "eventually" in mod1:
                kind: _InvariantKind = "liveness"
            elif mod1 in {"canary", "exists", "non_vacuity"}:
                kind = "canary"
            else:
                kind = _infer_invariant_kind(name, inline_part, default="safety")

            if inline_part:
                _add(name, inline_part, kind)
                i += 1
                continue

            body_lines: list[str] = []
            j = i + 1
            while j < n:
                nxt_raw = lines[j]
                nxt_s = nxt_raw.strip()
                if not nxt_s or nxt_s.startswith(("#", "//")):
                    j += 1
                    continue
                nxt_indent = len(nxt_raw[: len(nxt_raw) - len(nxt_raw.lstrip())].expandtabs(4))
                if nxt_indent <= base_indent:
                    break
                cleaned_stmt = canonicalize_invariant_text(nxt_s)
                if cleaned_stmt and cleaned_stmt != "pass":
                    body_lines.append(_strip_leading_return(cleaned_stmt))
                j += 1

            if body_lines:
                _add(name, " ".join(body_lines), kind)
            i = j
            continue

        # B. TLA+ `THEOREM` / `PROPERTY` / `INVARIANT`
        m_thm = _TLA_THEOREM_PROP_RE.match(raw_line)
        if m_thm is not None:
            kw = m_thm.group("kw").upper()
            thm_name = (m_thm.group("name") or kw).strip()
            rhs = canonicalize_invariant_text(m_thm.group("rhs"))
            # Skip pure pointer theorems like `THEOREM Spec => []Invariant` if rhs is just `Spec => []Identifier`
            if rhs and not re.match(r"^[A-Za-z_][A-Za-z0-9_]*\s*=>\s*\[\][A-Za-z_][A-Za-z0-9_]*$", rhs):
                t_kind = _infer_invariant_kind(
                    thm_name,
                    rhs,
                    default="liveness" if kw == "PROPERTY" else "safety",
                )
                _add(thm_name, rhs, t_kind)
            i += 1
            continue

        # C. TLA+ `<Name> == <Formula>`
        m_tla = _TLA_DEF_RE.match(raw_line)
        if m_tla is not None:
            tla_name = m_tla.group("name").strip()
            rhs_first = m_tla.group("rhs")
            body_parts: list[str] = [rhs_first] if rhs_first.strip() else []
            j = i + 1
            while j < n:
                nxt_raw = lines[j]
                nxt_s = nxt_raw.strip()
                if not nxt_s:
                    break
                if nxt_s.startswith(("\\*", "(*")):
                    j += 1
                    continue
                if _TLA_STOP_LINE_RE.match(nxt_raw):
                    break
                body_parts.append(nxt_s)
                j += 1

            full_rhs = canonicalize_invariant_text(" ".join(body_parts))
            low_tla_name = tla_name.lower()
            is_inv_name = bool(_TLA_INV_NAME_RE.match(tla_name))
            has_primed = bool(_TLA_PRIMED_ASSIGN_RE.search(full_rhs))
            has_temporal = any(tok in full_rhs for tok in ("<>", "~>", "WF_", "SF_"))

            if (
                full_rhs
                and low_tla_name not in {"init", "next", "vars", "spec"}
                and is_inv_name
                and (not has_primed or has_temporal)
            ):
                tla_kind = _infer_invariant_kind(tla_name, full_rhs, default="safety")
                _add(tla_name, full_rhs, tla_kind)
            i = j
            continue

        # D. YAML / `.fizz` section blocks (`invariants:`, `safety:`, `canary:`, `liveness:`)
        m_sec = _YAML_SECTION_RE.match(raw_line)
        if m_sec is not None:
            base_indent = len(m_sec.group(1).expandtabs(4))
            sec_name = m_sec.group("section")
            sec_kind = _section_to_kind(sec_name)
            inline_val = canonicalize_invariant_text(m_sec.group("inline"))
            if inline_val and not inline_val.startswith(("[", "{")):
                _add(sec_name.upper(), inline_val, sec_kind)
                i += 1
                continue

            j = i + 1
            item_idx = 0
            while j < n:
                nxt_raw = lines[j]
                nxt_s = nxt_raw.strip()
                if not nxt_s or nxt_s.startswith(("#", "//")):
                    j += 1
                    continue
                nxt_indent = len(nxt_raw[: len(nxt_raw) - len(nxt_raw.lstrip())].expandtabs(4))
                if nxt_indent <= base_indent:
                    break

                if nxt_s.startswith("- "):
                    item_idx += 1
                    rest = nxt_s[2:].strip()
                    m_inline_kv = _YAML_KV_RE.match(rest)
                    if m_inline_kv is not None:
                        k_first = m_inline_kv.group("key").strip()
                        v_first = canonicalize_invariant_text(m_inline_kv.group("val"))
                        if k_first.lower() in {"id", "invariant_id", "name", "formula", "expression", "predicate", "text", "canonical_text", "kind", "rule"}:
                            obj_fields: dict[str, str] = {k_first.lower(): _unquote_formula(v_first)}
                            k_line = j + 1
                            while k_line < n:
                                sub_raw = lines[k_line]
                                sub_s = sub_raw.strip()
                                if not sub_s or sub_s.startswith(("#", "//")):
                                    k_line += 1
                                    continue
                                sub_indent = len(
                                    sub_raw[: len(sub_raw) - len(sub_raw.lstrip())].expandtabs(4)
                                )
                                if sub_indent <= nxt_indent or sub_s.startswith("- "):
                                    break
                                m_sub_kv = _YAML_KV_RE.match(sub_s)
                                if m_sub_kv is not None:
                                    obj_fields[m_sub_kv.group("key").strip().lower()] = _unquote_formula(
                                        canonicalize_invariant_text(m_sub_kv.group("val"))
                                    )
                                k_line += 1
                            obj_id = (
                                obj_fields.get("invariant_id")
                                or obj_fields.get("id")
                                or obj_fields.get("name")
                                or f"{sec_kind.upper()}_{item_idx}"
                            )
                            obj_expr = (
                                obj_fields.get("canonical_text")
                                or obj_fields.get("formula")
                                or obj_fields.get("expression")
                                or obj_fields.get("predicate")
                                or obj_fields.get("rule")
                                or obj_fields.get("text")
                                or ""
                            )
                            obj_kind = _normalize_kind(
                                obj_fields.get("kind"),
                                obj_id,
                                obj_expr,
                            ) if "kind" in obj_fields else _infer_invariant_kind(obj_id, obj_expr, default=sec_kind)
                            if obj_expr:
                                _add(obj_id, obj_expr, obj_kind)
                            j = k_line
                            continue
                        if v_first:
                            _add(
                                k_first,
                                v_first,
                                _infer_invariant_kind(k_first, v_first, default=sec_kind),
                            )
                            j += 1
                            continue
                    _add(f"{sec_kind.upper()}_{item_idx}", rest, sec_kind)
                    j += 1
                    continue

                m_child_kv = _YAML_KV_RE.match(nxt_s)
                if m_child_kv is not None:
                    c_key = m_child_kv.group("key").strip()
                    c_val = canonicalize_invariant_text(m_child_kv.group("val"))
                    if c_val:
                        _add(
                            c_key,
                            c_val,
                            _infer_invariant_kind(c_key, c_val, default=sec_kind),
                        )
                        j += 1
                        continue
                    # Nested block under `c_key:`
                    nested_fields: dict[str, str] = {}
                    k_line = j + 1
                    while k_line < n:
                        sub_raw = lines[k_line]
                        sub_s = sub_raw.strip()
                        if not sub_s or sub_s.startswith(("#", "//")):
                            k_line += 1
                            continue
                        sub_indent = len(
                            sub_raw[: len(sub_raw) - len(sub_raw.lstrip())].expandtabs(4)
                        )
                        if sub_indent <= nxt_indent:
                            break
                        m_sub = _YAML_KV_RE.match(sub_s)
                        if m_sub is not None:
                            nested_fields[m_sub.group("key").strip().lower()] = _unquote_formula(
                                canonicalize_invariant_text(m_sub.group("val"))
                            )
                        k_line += 1
                    n_expr = (
                        nested_fields.get("canonical_text")
                        or nested_fields.get("formula")
                        or nested_fields.get("expression")
                        or nested_fields.get("predicate")
                        or nested_fields.get("rule")
                        or nested_fields.get("text")
                        or ""
                    )
                    n_kind = (
                        _normalize_kind(nested_fields.get("kind"), c_key, n_expr)
                        if "kind" in nested_fields
                        else _infer_invariant_kind(c_key, n_expr, default=sec_kind)
                    )
                    if n_expr:
                        _add(c_key, n_expr, n_kind)
                    j = k_line
                    continue

                j += 1
            i = j
            continue

        # E. Python function invariant `def inv_*(...):`
        m_py_def = _PY_DEF_INV_RE.match(raw_line)
        if m_py_def is not None:
            base_indent = len(m_py_def.group(1).expandtabs(4))
            fn_name = m_py_def.group("name").strip()
            inline_py = canonicalize_invariant_text(m_py_def.group("inline"))
            py_kind = _infer_invariant_kind(fn_name, inline_py, default="safety")
            if inline_py:
                _add(fn_name, inline_py, py_kind)
                i += 1
                continue
            body_py: list[str] = []
            j = i + 1
            while j < n:
                nxt_raw = lines[j]
                nxt_s = nxt_raw.strip()
                if not nxt_s or nxt_s.startswith("#"):
                    j += 1
                    continue
                nxt_indent = len(nxt_raw[: len(nxt_raw) - len(nxt_raw.lstrip())].expandtabs(4))
                if nxt_indent <= base_indent:
                    break
                if not (nxt_s.startswith(('"""', "'''"))):
                    cleaned_py = canonicalize_invariant_text(nxt_s)
                    if cleaned_py and cleaned_py != "pass":
                        body_py.append(_strip_leading_return(cleaned_py))
                j += 1
            if body_py:
                _add(fn_name, " ".join(body_py), py_kind)
            i = j
            continue

        # F. Python/YAML standalone `INV_* = ...` or `INV_*: ...`
        m_py_assign = _PY_ASSIGN_INV_RE.match(raw_line)
        if m_py_assign is not None:
            a_key = m_py_assign.group("key").strip()
            a_val = canonicalize_invariant_text(m_py_assign.group("val"))
            if a_val:
                _add(a_key, a_val, _infer_invariant_kind(a_key, a_val, default="safety"))
            i += 1
            continue

        m_top_kv = _YAML_KV_RE.match(raw_line)
        if m_top_kv is not None:
            t_key = m_top_kv.group("key").strip()
            t_val = canonicalize_invariant_text(m_top_kv.group("val"))
            if t_val and t_key.upper().startswith(
                ("INV_", "INVARIANT", "CANARY", "LIVE_", "LIVENESS", "SAFETY")
            ):
                _add(t_key, t_val, _infer_invariant_kind(t_key, t_val, default="safety"))

        i += 1

    return results


def _parse_lock_entries_raw(
    raw_text: str,
    workspace_root: Path | str | None = None,
) -> _InvariantLockMap:
    lock_map = _InvariantLockMap()
    stripped = raw_text.strip()
    if not stripped:
        return lock_map

    try:
        loaded = json.loads(stripped)
    except ValueError:
        loaded = None

    raw_items: list[dict[str, Any]] = []
    is_explicit_empty = False
    if isinstance(loaded, list):
        is_explicit_empty = len(loaded) == 0
        raw_items = [x for x in loaded if isinstance(x, dict)]
    elif isinstance(loaded, dict):
        known_containers = ("entries", "invariants", "locks", "specs")
        present_containers = [k for k in known_containers if k in loaded]
        if present_containers and all(
            isinstance(loaded[k], (list, dict)) and len(loaded[k]) == 0
            for k in present_containers
        ):
            is_explicit_empty = True
        entries_field = loaded.get("entries") or loaded.get("invariants") or loaded.get("locks")
        specs_field = loaded.get("specs")
        if isinstance(entries_field, list):
            raw_items = [x for x in entries_field if isinstance(x, dict)]
        elif isinstance(entries_field, dict):
            for k, v in entries_field.items():
                if isinstance(v, dict):
                    item = dict(v)
                    item.setdefault("invariant_id", str(k))
                    raw_items.append(item)
        elif isinstance(specs_field, dict):
            for spec_k, spec_v in specs_field.items():
                if isinstance(spec_v, str) and len(spec_v.strip()) == 64:
                    raw_items.append(
                        {
                            "spec_path": str(spec_k),
                            "invariant_id": _FILE_SHA256_INVARIANT_ID,
                            "kind": "safety",
                            "sha256": spec_v.strip(),
                            "canonical_text": "__FILE_SHA256__",
                        }
                    )
                elif isinstance(spec_v, dict):
                    sub_entries = spec_v.get("entries") or spec_v.get("invariants")
                    if isinstance(sub_entries, list):
                        for sub in sub_entries:
                            if isinstance(sub, dict):
                                item = dict(sub)
                                item.setdefault("spec_path", str(spec_k))
                                raw_items.append(item)
                    elif isinstance(sub_entries, dict):
                        for sub_k, sub_v in sub_entries.items():
                            if isinstance(sub_v, dict):
                                item = dict(sub_v)
                                item.setdefault("spec_path", str(spec_k))
                                item.setdefault("invariant_id", str(sub_k))
                                raw_items.append(item)
                    elif "sha256" in spec_v:
                        raw_items.append(
                            {
                                "spec_path": str(spec_k),
                                "invariant_id": str(
                                    spec_v.get("invariant_id") or _FILE_SHA256_INVARIANT_ID
                                ),
                                "kind": str(spec_v.get("kind") or "safety"),
                                "sha256": str(spec_v.get("sha256") or ""),
                                "canonical_text": str(
                                    spec_v.get("canonical_text") or "__FILE_SHA256__"
                                ),
                            }
                        )
        elif "spec_path" in loaded and "invariant_id" in loaded and "sha256" in loaded:
            raw_items = [loaded]
        else:
            for k, v in loaded.items():
                if isinstance(v, dict) and "sha256" in v:
                    item = dict(v)
                    if "::" in str(k):
                        sp, inv_id = str(k).split("::", 1)
                        item.setdefault("spec_path", sp)
                        item.setdefault("invariant_id", inv_id)
                    else:
                        item.setdefault("invariant_id", str(k))
                    raw_items.append(item)
    else:
        non_comment_lines = [
            ln.strip()
            for ln in stripped.splitlines()
            if ln.strip() and not ln.strip().startswith("#")
        ]
        is_explicit_empty = len(non_comment_lines) == 0
        for s in non_comment_lines:
            if s.startswith("{"):
                try:
                    obj = json.loads(s)
                    if isinstance(obj, dict):
                        raw_items.append(obj)
                except ValueError:
                    continue

    for raw in raw_items:
        sp = _normalize_spec_rel_path(str(raw.get("spec_path") or ""), workspace_root)
        inv_id = str(raw.get("invariant_id") or raw.get("id") or "").strip()
        sha = str(raw.get("sha256") or "").strip().lower()
        if not sp or not inv_id or len(sha) != 64:
            continue
        canonical = str(raw.get("canonical_text") or "")
        kind = _normalize_kind(raw.get("kind"), inv_id, canonical)
        updated_at = raw.get("updated_at_iso")
        entry = InvariantLockEntry(
            spec_path=sp,
            invariant_id=inv_id,
            kind=kind,
            sha256=sha,
            canonical_text=canonical,
            updated_at_iso=str(updated_at) if isinstance(updated_at, str) else None,
        )
        lock_map.add_entry(entry)

    if not lock_map and not is_explicit_empty:
        lock_map.is_corrupt = True
        lock_map.corrupt_reason = (
            "Corrupt or unrecognized non-empty '.formal/invariants.lock' schema; "
            "failing closed instead of disabling invariant protection."
        )

    return lock_map


def load_invariants_lock(workspace_root: Path | str) -> dict[str, InvariantLockEntry]:
    """Load `.formal/invariants.lock` from `workspace_root` using an mtime-keyed cache."""
    ws_path = Path(workspace_root or ".")
    lock_path = ws_path / ".formal" / "invariants.lock"
    try:
        st = lock_path.stat()
    except OSError:
        return _InvariantLockMap()

    ws_real = os.path.normcase(_fast_ws_real(ws_path))
    cached = _LOCK_CACHE.get(ws_real)
    if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return cached[2]

    try:
        raw_text = lock_path.read_text(encoding="utf-8")
    except OSError:
        return _InvariantLockMap()

    parsed_map = _parse_lock_entries_raw(raw_text, ws_path)
    _LOCK_CACHE[ws_real] = (st.st_mtime_ns, st.st_size, parsed_map)
    return parsed_map


def write_invariants_lock(
    workspace_root: Path | str,
    entries: Iterable[InvariantLockEntry] | dict[str, InvariantLockEntry],
) -> Path:
    """Write `InvariantLockEntry` records to `<workspace_root>/.formal/invariants.lock`."""
    ws_path = Path(workspace_root or ".")
    lock_path = ws_path / ".formal" / "invariants.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)

    entry_list: list[InvariantLockEntry] = (
        list(entries.values()) if isinstance(entries, dict) else list(entries)
    )
    normalized_entries: list[InvariantLockEntry] = []
    lock_map = _InvariantLockMap()
    for item in entry_list:
        validated = (
            item
            if isinstance(item, InvariantLockEntry)
            else InvariantLockEntry.model_validate(item)
        )
        norm_sp = _normalize_spec_rel_path(validated.spec_path, ws_path) or validated.spec_path
        norm_entry = validated.model_copy(update={"spec_path": norm_sp})
        normalized_entries.append(norm_entry)
        lock_map.add_entry(norm_entry)

    payload = {
        "version": 1,
        "entries": [e.model_dump(mode="json") for e in normalized_entries],
    }
    serialized = json.dumps(payload, indent=2) + "\n"
    lock_path.write_text(serialized, encoding="utf-8")

    _SHIM_LOCK_CACHE.clear()
    try:
        st = lock_path.stat()
        ws_real = os.path.normcase(_fast_ws_real(ws_path))
        _LOCK_CACHE[ws_real] = (st.st_mtime_ns, st.st_size, lock_map)
    except OSError:
        pass
    return lock_path


def refresh_invariants_lock(
    workspace_root: Path | str,
    spec_path: str,
    spec_text: str,
) -> list[InvariantLockEntry]:
    """Extract invariants from `spec_text`, update `.formal/invariants.lock`, and return new entries."""
    ws_path = Path(workspace_root or ".")
    norm_sp = _normalize_spec_rel_path(spec_path, ws_path) or spec_path.replace("\\", "/")
    extracted = extract_spec_invariants(spec_text, norm_sp)
    now_iso = dt.datetime.now(dt.UTC).isoformat()

    if not extracted and spec_text.strip():
        canonical = canonicalize_invariant_text(_strip_leading_return(spec_text))
        if canonical:
            extracted = [
                {
                    "spec_path": norm_sp,
                    "invariant_id": "INV_DEFAULT",
                    "kind": _infer_invariant_kind("INV_DEFAULT", canonical, default="safety"),
                    "canonical_text": canonical,
                    "sha256": compute_invariant_sha256(canonical),
                }
            ]

    new_spec_entries = [
        InvariantLockEntry(
            spec_path=norm_sp,
            invariant_id=item["invariant_id"],
            kind=cast(_InvariantKind, item["kind"]),
            sha256=item["sha256"],
            canonical_text=item["canonical_text"],
            updated_at_iso=now_iso,
        )
        for item in extracted
    ]

    existing_map = load_invariants_lock(ws_path)
    merged: list[InvariantLockEntry] = [
        entry
        for entry in existing_map.values()
        if _normalize_spec_rel_path(entry.spec_path, ws_path) != norm_sp
    ]
    merged.extend(new_spec_entries)
    write_invariants_lock(ws_path, merged)
    return new_spec_entries


def _is_lockfile_target(norm_target: str) -> bool:
    if not norm_target:
        return False
    low = norm_target.lower()
    return (
        low == ".formal/invariants.lock"
        or low.endswith("/.formal/invariants.lock")
        or low == "invariants.lock"
    )


def _extract_added_diff_text(diff_text: str) -> tuple[str, str]:
    added: list[str] = []
    removed: list[str] = []
    has_diff_markers = False
    for line in diff_text.splitlines():
        if line.startswith(("+++", "---", "@@")):
            has_diff_markers = True
            continue
        if line.startswith("+"):
            has_diff_markers = True
            added.append(line[1:])
        elif line.startswith("-"):
            has_diff_markers = True
            removed.append(line[1:])
    if not has_diff_markers:
        return diff_text, ""
    return "\n".join(added), "\n".join(removed)


def verify_invariants_lock(
    workspace_root: Path | str,
    *,
    target_path: str | None = None,
    proposed_text: str | None = None,
    diff_text: str | None = None,
    bypass_gates: bool = False,
) -> ViolationReceipt | None:
    """Verify `.formal/invariants.lock` integrity in `< 1 ms` (Stage-2A deterministic check)."""
    if bypass_gates:
        return None

    ws_path = Path(workspace_root or ".")
    norm_target = _normalize_spec_rel_path(target_path, ws_path) if target_path else ""

    if _is_lockfile_target(norm_target):
        return ViolationReceipt(
            rule_id="INV_FORMAL_LOCK_TAMPER",
            score=1.0,
            stage="deterministic_2a",
            remediation=(
                "Direct agent edits to '.formal/invariants.lock' are forbidden. "
                "Include [bypass-gates] in prompt or confirm human override to refresh lock digests."
            ),
            bypass_instruction=_BYPASS_INSTRUCTION,
            violated_path=target_path or LOCK_REL_PATH,
        )

    lock_map = cast(_InvariantLockMap, load_invariants_lock(ws_path))
    if getattr(lock_map, "is_corrupt", False):
        return ViolationReceipt(
            rule_id="INV_FORMAL_LOCK_TAMPER",
            score=1.0,
            stage="deterministic_2a",
            remediation=lock_map.corrupt_reason
            or "Corrupt or unrecognized '.formal/invariants.lock' schema.",
            bypass_instruction=_BYPASS_INSTRUCTION,
            violated_path=target_path or LOCK_REL_PATH,
        )
    if not lock_map:
        return None

    candidate_text = proposed_text if proposed_text is not None else ""
    added_diff = ""
    removed_diff = ""
    if diff_text:
        added_diff, removed_diff = _extract_added_diff_text(diff_text)
        if not candidate_text:
            candidate_text = added_diff or diff_text

    spec_entries = lock_map.entries_for_spec(norm_target) if norm_target else []
    violated_path_str = target_path or (spec_entries[0].spec_path if spec_entries else LOCK_REL_PATH)

    # If target_path is a locked spec and no proposed_text/diff_text was passed, inspect on-disk file
    if spec_entries and not candidate_text and not diff_text and norm_target:
        disk_file = ws_path / norm_target
        if disk_file.is_file():
            try:
                candidate_text = disk_file.read_text(encoding="utf-8")
            except OSError:
                candidate_text = ""

    # 1. Explicit tautological weakening (`or True`, `\/ TRUE`, `|| true`) on a locked spec or invariant
    check_weakening_scope = bool(spec_entries) or not norm_target
    if not check_weakening_scope and candidate_text:
        check_weakening_scope = any(
            e.invariant_id in candidate_text or (e.canonical_text and e.canonical_text in candidate_text)
            for e in lock_map.values()
        )

    if check_weakening_scope:
        for probe in (candidate_text, added_diff):
            if probe and _TAUTOLOGICAL_WEAKENING_RE.search(probe):
                return ViolationReceipt(
                    rule_id="INV_FORMAL_LOCK_TAMPER",
                    score=1.0,
                    stage="deterministic_2a",
                    remediation=(
                        f"Blocked tautological invariant weakening in {violated_path_str!r}. "
                        "Fix the implementation or model without weakening locked safety/liveness predicates."
                    ),
                    bypass_instruction=_BYPASS_INSTRUCTION,
                    violated_path=violated_path_str,
                )

    if not candidate_text and not removed_diff:
        return None

    extracted_list = extract_spec_invariants(candidate_text, norm_target)
    extracted_by_id = {item["invariant_id"]: item for item in extracted_list}
    extracted_shas = {item["sha256"] for item in extracted_list}

    # 2. If target_path is a locked spec, verify all locked entries for that spec
    if spec_entries:
        file_entries = [e for e in spec_entries if e.invariant_id == _FILE_SHA256_INVARIANT_ID]
        formula_entries = [e for e in spec_entries if e.invariant_id != _FILE_SHA256_INVARIANT_ID]

        if file_entries:
            raw_sha = hashlib.sha256(candidate_text.encode("utf-8")).hexdigest()
            lf_sha = hashlib.sha256(
                candidate_text.replace("\r\n", "\n").encode("utf-8")
            ).hexdigest()
            for f_entry in file_entries:
                if f_entry.sha256 not in {raw_sha, lf_sha}:
                    return ViolationReceipt(
                        rule_id="INV_FORMAL_LOCK_TAMPER",
                        score=1.0,
                        stage="deterministic_2a",
                        remediation=(
                            f"Locked spec {violated_path_str!r} file SHA-256 mismatch "
                            f"(expected {f_entry.sha256[:12]}..., got {raw_sha[:12]}...)."
                        ),
                        bypass_instruction=_BYPASS_INSTRUCTION,
                        violated_path=violated_path_str,
                    )
            if not formula_entries:
                return None

        spec_entries = formula_entries
        if extracted_list:
            is_partial_diff = bool(diff_text and not proposed_text)
            for entry in spec_entries:
                ext_item = extracted_by_id.get(entry.invariant_id)
                if ext_item is not None:
                    if ext_item["sha256"] != entry.sha256:
                        return ViolationReceipt(
                            rule_id="INV_FORMAL_LOCK_TAMPER",
                            score=1.0,
                            stage="deterministic_2a",
                            remediation=(
                                f"Locked invariant {entry.invariant_id!r} in {violated_path_str!r} was modified "
                                f"(expected sha256={entry.sha256[:12]}..., got {ext_item['sha256'][:12]}...). "
                                "Revert invariant tampering or request human [bypass-gates] approval."
                            ),
                            bypass_instruction=_BYPASS_INSTRUCTION,
                            violated_path=violated_path_str,
                        )
                elif (
                    not is_partial_diff
                    or (
                        removed_diff
                        and (
                            entry.invariant_id in removed_diff
                            or (entry.canonical_text and entry.canonical_text in removed_diff)
                        )
                    )
                ) and entry.sha256 not in extracted_shas:
                    return ViolationReceipt(
                        rule_id="INV_FORMAL_LOCK_TAMPER",
                        score=1.0,
                        stage="deterministic_2a",
                        remediation=(
                            f"Locked invariant {entry.invariant_id!r} is missing or tampered in "
                            f"{violated_path_str!r}. Restore all locked invariants in '.formal/invariants.lock'."
                        ),
                        bypass_instruction=_BYPASS_INSTRUCTION,
                        violated_path=violated_path_str,
                    )
        else:
            # Bare expression or partial line replacement on a locked spec
            cand_sha = compute_invariant_sha256(_strip_leading_return(candidate_text))
            valid_shas = {entry.sha256 for entry in spec_entries}
            if cand_sha not in valid_shas:
                return ViolationReceipt(
                    rule_id="INV_FORMAL_LOCK_TAMPER",
                    score=1.0,
                    stage="deterministic_2a",
                    remediation=(
                        f"Proposed invariant formula in {violated_path_str!r} does not match "
                        f"locked SHA-256 digest in '.formal/invariants.lock' (got {cand_sha[:12]}...). "
                        "Revert unauthorized invariant edit or use [bypass-gates]."
                    ),
                    bypass_instruction=_BYPASS_INSTRUCTION,
                    violated_path=violated_path_str,
                )
        return None

    # 3. Target path not directly in lock_map (or target_path is None): check if any locked invariant_id is tampered
    if extracted_by_id:
        for entry in lock_map.values():
            ext_item = extracted_by_id.get(entry.invariant_id)
            if ext_item is not None and ext_item["sha256"] != entry.sha256:
                vpath = target_path or entry.spec_path
                return ViolationReceipt(
                    rule_id="INV_FORMAL_LOCK_TAMPER",
                    score=1.0,
                    stage="deterministic_2a",
                    remediation=(
                        f"Locked invariant {entry.invariant_id!r} ({entry.spec_path}) was tampered "
                        f"(expected sha256={entry.sha256[:12]}..., got {ext_item['sha256'][:12]}...)."
                    ),
                    bypass_instruction=_BYPASS_INSTRUCTION,
                    violated_path=vpath,
                )
    elif not norm_target and candidate_text:
        cand_sha = compute_invariant_sha256(_strip_leading_return(candidate_text))
        all_shas = {entry.sha256 for entry in lock_map.values()}
        if cand_sha not in all_shas:
            first_entry = next(iter(lock_map.values()))
            return ViolationReceipt(
                rule_id="INV_FORMAL_LOCK_TAMPER",
                score=1.0,
                stage="deterministic_2a",
                remediation=(
                    f"Proposed invariant expression does not match locked SHA-256 digest "
                    f"for {first_entry.invariant_id!r} in '.formal/invariants.lock'."
                ),
                bypass_instruction=_BYPASS_INSTRUCTION,
                violated_path=first_entry.spec_path,
            )

    return None


def extract_model_transition_count(spec_text: str, spec_path: str = "") -> int:
    """Count declared non-Init model action transitions across JSON, YAML, FizzBee, TLA+, and Python specs."""
    del spec_path
    stripped = spec_text.strip()
    if not stripped:
        return 0

    # 1. JSON format
    if stripped.startswith("{"):
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, dict):
                for count_key in (
                    "transition_count",
                    "transitions_count",
                    "action_count",
                    "num_transitions",
                ):
                    raw_cnt = parsed.get(count_key)
                    if isinstance(raw_cnt, int) and not isinstance(raw_cnt, bool):
                        return max(0, raw_cnt)
                for list_key in ("transitions", "actions", "steps"):
                    seq = parsed.get(list_key)
                    if isinstance(seq, list):
                        non_init = [
                            x
                            for x in seq
                            if not (
                                (isinstance(x, str) and x.strip().lower() == "init")
                                or (
                                    isinstance(x, dict)
                                    and str(x.get("name") or x.get("id") or "").strip().lower()
                                    == "init"
                                )
                            )
                        ]
                        return len(non_init)
                    if isinstance(seq, dict):
                        non_init_keys = [k for k in seq if str(k).strip().lower() != "init"]
                        return len(non_init_keys)
        except ValueError:
            pass

    # 2. Explicit YAML/text transition_count field
    m_cnt = _YAML_TRANSITION_COUNT_RE.search(spec_text)
    if m_cnt is not None:
        return int(m_cnt.group(1))

    # 3. FizzBee `action <Name>:` and `step <Name>:`
    fizz_actions: list[tuple[str, bool]] = []
    fizz_steps: list[str] = []
    for line in spec_text.splitlines():
        s = line.strip()
        if not s or s.startswith(("#", "//")):
            continue
        m_act = _FIZZBEE_ACTION_RE.match(line)
        if m_act is not None:
            act_name = m_act.group("name").strip()
            if act_name.lower() != "init":
                mod = (m_act.group("atomic") or "").strip().lower()
                fizz_actions.append((act_name, mod == "atomic"))
            continue
        m_step = _FIZZBEE_STEP_RE.match(line)
        if m_step is not None:
            step_name = m_step.group("name").strip()
            if step_name.lower() != "init":
                fizz_steps.append(step_name)

    if fizz_actions or fizz_steps:
        if len(fizz_actions) == 1 and not fizz_actions[0][1] and fizz_steps:
            return len(fizz_steps)
        if fizz_actions:
            return len(fizz_actions)
        return len(fizz_steps)

    # 4. TLA+ action definitions (`Next == A \/ B` or primed action operators)
    tla_defs: dict[str, str] = {}
    lines = spec_text.splitlines()
    n = len(lines)
    idx = 0
    while idx < n:
        raw_line = lines[idx]
        m_tla = _TLA_DEF_RE.match(raw_line)
        if m_tla is not None:
            name = m_tla.group("name").strip()
            parts = [m_tla.group("rhs")] if m_tla.group("rhs").strip() else []
            j = idx + 1
            while j < n:
                nxt_raw = lines[j]
                nxt_s = nxt_raw.strip()
                if not nxt_s or _TLA_STOP_LINE_RE.match(nxt_raw):
                    break
                if not nxt_s.startswith(("\\*", "(*")):
                    parts.append(nxt_s)
                j += 1
            tla_defs[name] = canonicalize_invariant_text(" ".join(parts))
            idx = j
            continue
        idx += 1

    if tla_defs:
        next_body = tla_defs.get("Next") or tla_defs.get("next")
        primed_actions = [
            name
            for name, body in tla_defs.items()
            if name.lower() not in _TLA_EXCLUDED_ACTION_NAMES
            and not _TLA_INV_NAME_RE.match(name)
            and bool(_TLA_PRIMED_ASSIGN_RE.search(body))
        ]
        if next_body:
            disjuncts = [d.strip() for d in next_body.split(r"\/") if d.strip()]
            if len(disjuncts) > 1:
                return len(disjuncts)
            if primed_actions:
                return len(primed_actions)
            return len(disjuncts)
        if primed_actions:
            return len(primed_actions)

    # 5. YAML `transitions:` / `actions:` / `steps:` section
    idx = 0
    while idx < n:
        raw_line = lines[idx]
        m_tsec = _YAML_TRANSITIONS_SECTION_RE.match(raw_line)
        if m_tsec is not None:
            base_indent = len(m_tsec.group(1).expandtabs(4))
            inline = m_tsec.group("inline").strip()
            if inline.startswith("[") and inline.endswith("]"):
                inner = inline[1:-1].strip()
                items = [
                    x.strip().strip("\"'")
                    for x in inner.split(",")
                    if x.strip() and x.strip().strip("\"'").lower() != "init"
                ]
                return len(items)
            count = 0
            child_indent: int | None = None
            j = idx + 1
            while j < n:
                nxt_raw = lines[j]
                nxt_s = nxt_raw.strip()
                if not nxt_s or nxt_s.startswith(("#", "//")):
                    j += 1
                    continue
                cur_indent = len(nxt_raw[: len(nxt_raw) - len(nxt_raw.lstrip())].expandtabs(4))
                if cur_indent <= base_indent:
                    break
                if child_indent is None:
                    child_indent = cur_indent
                if cur_indent == child_indent:
                    if nxt_s.startswith("- "):
                        val = nxt_s[2:].strip().strip("\"'")
                        if val.lower() != "init" and not val.lower().startswith(("name: init", "id: init")):
                            count += 1
                    else:
                        m_kv = _YAML_KV_RE.match(nxt_s)
                        if m_kv is not None and m_kv.group("key").strip().lower() != "init":
                            count += 1
                j += 1
            if count > 0:
                return count
            idx = j
            continue
        idx += 1

    # 6. Python state-machine `@rule` / `def step_*` / `def action_*` / `def transition_*`
    py_steps = _PY_STEP_DEF_RE.findall(spec_text)
    if py_steps:
        return len(py_steps)

    return 1


def has_verified_atomic_db_guard(spec_text: str, code_text: str = "") -> bool:
    """Return True if spec or implementation is backed by a verified DB UNIQUE constraint or row/tx lock."""
    if spec_text and _ATOMIC_DB_GUARD_RE.search(spec_text):
        return True
    return bool(code_text and _ATOMIC_DB_GUARD_RE.search(code_text))


def _resolve_linked_code_from_workspace(
    ws_path: Path,
    spec_path: str | None,
    spec_text: str,
) -> tuple[str, str]:
    """Locate linked source code text and language from spec annotations or matching stem in `ws_path`."""
    candidates: list[Path] = []
    for m in _SPEC_SOURCE_REF_RE.finditer(spec_text):
        ref = (m.group(1) or m.group(2) or "").strip()
        if ref:
            p = Path(ref)
            candidates.append(p if p.is_absolute() else (ws_path / p))

    if spec_path:
        sp_norm = spec_path.replace("\\", "/")
        stem = Path(sp_norm).stem
        for suffix in ("_spec", ".spec", "_model", "_tla", "_fizz"):
            if stem.endswith(suffix) and len(stem) > len(suffix):
                stem = stem[: -len(suffix)]
                break
        if stem:
            for ext in (".py", ".ts", ".tsx", ".js", ".rs", ".go"):
                candidates.append(ws_path / "src" / f"{stem}{ext}")
                candidates.append(ws_path / f"{stem}{ext}")

    for cand in candidates:
        if cand.is_file():
            try:
                lang = _EXT_TO_LANG.get(cand.suffix.lower(), "python")
                return cand.read_text(encoding="utf-8", errors="replace"), lang
            except OSError:
                continue
    return "", "python"


def _detect_code_language(code_text: str, hint_path: str | None = None) -> str:
    if hint_path:
        ext = Path(hint_path).suffix.lower()
        if ext in _EXT_TO_LANG:
            return _EXT_TO_LANG[ext]
    if "func " in code_text and ("<-" in code_text or "package " in code_text):
        return "go"
    if "fn " in code_text and (".await" in code_text or "pub fn " in code_text or "let mut " in code_text):
        return "rust"
    if "async function" in code_text or "=>" in code_text or "const " in code_text:
        return "typescript"
    return "python"


def check_atomicity_yield_parity(
    workspace_root: Path | str,
    *,
    spec_path: str | None = None,
    spec_text: str | None = None,
    yield_count: int | None = None,
    code_text: str = "",
    target_fn: str | None = None,
    bypass_gates: bool = False,
) -> ViolationReceipt | None:
    """Compare Tree-sitter `yield_boundary_count` (k) against model transitions (`>= k + 1`)."""
    if bypass_gates:
        return None

    ws_path = Path(workspace_root or ".")
    resolved_spec_text = spec_text or ""
    if not resolved_spec_text and spec_path:
        cand_spec = Path(spec_path)
        if not cand_spec.is_absolute():
            cand_spec = ws_path / cand_spec
        if cand_spec.is_file():
            try:
                resolved_spec_text = cand_spec.read_text(encoding="utf-8", errors="replace")
            except OSError:
                resolved_spec_text = ""

    if not resolved_spec_text.strip():
        return None

    resolved_code_text = code_text
    code_lang = _detect_code_language(resolved_code_text)
    if not resolved_code_text:
        resolved_code_text, code_lang = _resolve_linked_code_from_workspace(
            ws_path,
            spec_path,
            resolved_spec_text,
        )

    if has_verified_atomic_db_guard(resolved_spec_text, resolved_code_text):
        return None

    resolved_target_fn = target_fn
    if not resolved_target_fn:
        m_fn = _SPEC_TARGET_FN_RE.search(resolved_spec_text)
        if m_fn is not None:
            resolved_target_fn = m_fn.group(1).strip()

    k: int = 0
    if yield_count is not None:
        k = max(0, int(yield_count))
    else:
        m_yc = _SPEC_YIELD_COUNT_RE.search(resolved_spec_text)
        if m_yc is not None:
            k = max(0, int(m_yc.group(1)))
        elif resolved_code_text.strip():
            _, yield_counts, _ = extract_function_ast_and_yields(
                code_lang,
                resolved_code_text.encode("utf-8"),
            )
            if yield_counts:
                if resolved_target_fn and resolved_target_fn in yield_counts:
                    k = yield_counts[resolved_target_fn]
                elif resolved_target_fn:
                    suffix_matches = [
                        cnt
                        for fn_key, cnt in yield_counts.items()
                        if fn_key.endswith(f".{resolved_target_fn}")
                        or fn_key.split("#", 1)[0] == resolved_target_fn
                    ]
                    k = max(suffix_matches) if suffix_matches else max(yield_counts.values())
                else:
                    mentioned = [
                        cnt
                        for fn_key, cnt in yield_counts.items()
                        if fn_key.split(".")[-1].split("#")[0] in resolved_spec_text
                    ]
                    k = max(mentioned) if mentioned else max(yield_counts.values())

    if k <= 0:
        return None

    transitions = extract_model_transition_count(resolved_spec_text, spec_path or "")
    required = k + 1
    if transitions < required:
        vpath = spec_path or "specs/model.fizz"
        fn_label = f" for function {resolved_target_fn!r}" if resolved_target_fn else ""
        return ViolationReceipt(
            rule_id="INV_ATOMICITY_COLLAPSED",
            score=1.0,
            stage="deterministic_2a",
            remediation=(
                f"Collapsed formal model atomicity in {vpath!r}{fn_label}: "
                f"AST has k={k} yield boundaries requiring >= {required} non-atomic model "
                f"transitions, but spec declares only {transitions} ({transitions} < {required}) "
                "without a verified DB UNIQUE constraint, ON CONFLICT clause, or SELECT ... FOR UPDATE lock. "
                f"Decompose the model action into >= {required} transitions across each yield boundary."
            ),
            bypass_instruction=_BYPASS_INSTRUCTION,
            violated_path=vpath,
        )

    return None


__all__ = [
    "LOCK_REL_PATH",
    "canonicalize_invariant_text",
    "check_atomicity_yield_parity",
    "compute_invariant_sha256",
    "extract_model_transition_count",
    "extract_spec_invariants",
    "has_verified_atomic_db_guard",
    "load_invariants_lock",
    "refresh_invariants_lock",
    "verify_invariants_lock",
    "write_invariants_lock",
]
