"""Zero-third-party-dependency hook shim (<450ms fail-open, fail-closed Stage-2A)."""

import os
import re
import sys

DEFAULT_DAEMON_HOST = "127.0.0.1"
DEFAULT_DAEMON_PORT = 8787
SHIM_TIMEOUT_SECONDS = 0.450
VALID_GATES = frozenset({"intake", "firewall", "subagent_governor", "stop_audit"})

_BYPASS_INSTRUCTION = "Include [bypass-gates] in prompt or confirm human override."
_ALLOWED_ENV_FILES = frozenset({".env.example", ".env.sample", ".env.template"})
_VALID_HARNESSES = frozenset({"antigravity", "claude_code", "codex_cli", "mcp", "generic"})

_PATH_KEYS = frozenset(
    {
        "Path",
        "TargetFile",
        "file_path",
        "path",
        "target_file",
        "AbsolutePath",
        "TargetPath",
        "dest",
        "destination",
    }
)
_COMMAND_KEYS = frozenset({"CommandLine", "command", "cmd", "script", "shell_command"})
_CONTENT_KEYS = frozenset(
    {
        "CodeContent",
        "Content",
        "Replacement",
        "ReplacementContent",
        "content",
        "new_string",
        "new_text",
        "replacement",
        "text",
        "diff_text",
        "patch",
        "diff",
    }
)
_TOOL_CONTAINER_KEYS = ("tool_args", "tool_input", "args", "input", "arguments")
_DIRECT_EDIT_LIST_KEYS = ("edits", "ReplacementChunks", "changes", "files")

_STAGE2A_COMPILED = False


class _Stage2ACompiled:
    """Lazily compiled regexes and pure-Python lookup tables for Stage-2A."""

    def __init__(self) -> None:
        self.zwsp_re = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]")
        self.env_token_re = re.compile(
            r"""(?:^|[\s"'`=<>@,(;|&{]|[/\\])"""
            r"""(\.env(?:\.[A-Za-z0-9_.*-]+|\*)?)"""
            r"""(?=$|[\s"'`),;|&}>/\\])""",
            re.IGNORECASE,
        )
        self.pem_key_re = re.compile(
            r"-----BEGIN\s+(?:[A-Z0-9]+(?:\s+[A-Z0-9]+)*\s+)?PRIVATE KEY(?:\s+BLOCK)?-----"
        )
        self.akia_tail_re = re.compile(r"(?>[0-9A-Z]{16})\b")
        self.sk_search_re = re.compile(r"sk-(?>[A-Za-z0-9_-]{20,})(?![A-Za-z0-9_-])")
        self.gh_tail_re = re.compile(r"(?>[A-Za-z0-9]{30,})\b")
        self.github_pat_tail_re = re.compile(r"(?>[A-Za-z0-9_]{22,})\b")
        self.aiza_tail_re = re.compile(r"(?>[0-9A-Za-z_-]{35,})(?![A-Za-z0-9_-])")
        self.aq_tail_re = re.compile(r"(?>[A-Za-z0-9_-]{30,})(?![A-Za-z0-9_-])")
        self.ascii_word_hyphen: frozenset[str] = frozenset(
            "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-"
        )
        self.zwsp_trans: dict[int, None] = {
            0x200B: None,
            0x200C: None,
            0x200D: None,
            0x2060: None,
            0xFEFF: None,
        }
        self.outbound_http_re = re.compile(
            r"(?:^|[;&|(\s])(?:curl|wget|Invoke-WebRequest|Invoke-RestMethod|iwr|irm)\b",
            re.IGNORECASE,
        )
        self.exfil_sensitive_target_re = re.compile(
            r"(?:~[/\\]\.(?:ssh|aws|kube)"
            r"|\$HOME[/\\]\.(?:ssh|aws)"
            r"|%USERPROFILE%[/\\]\.(?:ssh|aws)"
            r"|[/\\]\.(?:ssh|aws)[/\\]"
            r"|(?:\b|/)(?:id_rsa|id_ed25519|\.netrc|\.npmrc|\.pypirc)\b"
            r"|\$\{?(?:env:)?[A-Za-z0-9_]*"
            r"(?:SECRET|TOKEN|KEY|PASSWORD|PASSWD|CREDENTIAL|AUTH)[A-Za-z0-9_]*\}?"
            r"|%[A-Za-z0-9_]*"
            r"(?:SECRET|TOKEN|KEY|PASSWORD|PASSWD|CREDENTIAL|AUTH)[A-Za-z0-9_]*%)",
            re.IGNORECASE,
        )
        self.pipe_env_exfil_re = re.compile(
            r"\b(?:env|printenv|Get-ChildItem\s+Env:|dir\s+env:)\b"
            r".*\|.*\b(?:curl|wget|Invoke-WebRequest|Invoke-RestMethod|iwr|irm|nc)\b",
            re.IGNORECASE,
        )
        self.cmd_split_re = re.compile(r"(?:&&|\|\||[;\n|&])")
        self.token_re = re.compile(r"""[^\s"'`,;|&<>()]+""")
        self.short_rm_flags_re = re.compile(r"^-[A-Za-z]+$")
        self.short_force_re = re.compile(r"^-[A-Za-z]*f[A-Za-z]*$")
        self.drive_root_re = re.compile(r"^[A-Za-z]:[/\\]+\*?$")
        self.drive_path_re = re.compile(r"^[A-Za-z]:[/\\]")
        self.unix_sensitive_abs_re = re.compile(
            r"^/(?:etc|root|var|home|Users|tmp|opt|mnt|proc|sys|boot"
            r"|private|Volumes|srv|usr|bin|sbin|lib)(?:/|$)"
        )
        self.unix_two_seg_abs_re = re.compile(r"^/[^/]+/[^/]+")
        self.mkfs_re = re.compile(
            r"(?:^|[;&|(\s])(?:sudo\s+)?(?:[/\\]\S+[/\\])?mkfs(?:\.[A-Za-z0-9_-]+|\s+-t\b)",
            re.IGNORECASE,
        )
        self.dd_wipe_re = re.compile(
            r"(?:^|[;&|(\s])(?:sudo\s+)?dd\b[^;|&]*"
            r"\bof=/dev/(?:sd|nvme|hd|vd|xvd|mmcblk|disk|loop)",
            re.IGNORECASE,
        )
        self.disk_format_re = re.compile(
            r"(?:^|[;&|(\s])(?:Format-Volume|Clear-Disk)\b",
            re.IGNORECASE,
        )

        # Pure-Python base64 & hex/chr/quote/wildcard obfuscation tables
        alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
        b64_map = {ch: idx for idx, ch in enumerate(alphabet)}
        b64_map["-"] = 62
        b64_map["_"] = 63
        self.b64_map: dict[str, int] = b64_map
        self.b64_token_re = re.compile(
            r"(?<![A-Za-z0-9+/_-])(?>[A-Za-z0-9+/_-]{6,512})(?>={0,2})(?![A-Za-z0-9+/_=-])"
        )
        self.b64_cue_re = re.compile(
            r"(?:base64|b64decode|frombase64|atob|-(?:e|ec|enc|encodedcommand)\b"
            r"|certutil\b[^|;&]*-decode)",
            re.IGNORECASE,
        )
        self.hex_escape_re = re.compile(r"\\(?:x([0-9A-Fa-f]{2})|u00([0-9A-Fa-f]{2}))")
        self.oct_escape_re = re.compile(r"\\(0?[0-7]{2,3})")
        self.url_escape_re = re.compile(r"%([0-9A-Fa-f]{2})")
        self.chr_call_re = re.compile(
            r"(?:\bchr\s*\(\s*(0x[0-9A-Fa-f]+|\d+)\s*\)"
            r"|\[\s*char\s*\]\s*(0x[0-9A-Fa-f]+|\d+))",
            re.IGNORECASE,
        )
        self.chr_seq_re = re.compile(
            r"(?:fromCharCode|bytes|bytearray|chr|char\s*\[\s*\])[^{;\n]{0,24}?[\[(]"
            r"(\s*(?:0x[0-9A-Fa-f]+|\d+)(?:\s*,\s*(?:0x[0-9A-Fa-f]+|\d+)){2,}\s*)[\])]",
            re.IGNORECASE,
        )
        self.int_lit_re = re.compile(r"0x[0-9A-Fa-f]+|\d+", re.IGNORECASE)
        self.sq_concat_re = re.compile(r"b?'([^'\n]{1,128})'\s*\+\s*b?'([^'\n]{1,128})'")
        self.dq_concat_re = re.compile(r'b?"([^"\n]{1,128})"\s*\+\s*b?"([^"\n]{1,128})"')
        self.wildcard_env_re = re.compile(
            r"""(?:^|[\s"'`=<>@,(;|&{/\\])(\.(?:"""
            r"""en(?:\?|\[v\])"""
            r"""|e(?:\?|\[n\])v"""
            r"""|(?:\?|\[e\])nv"""
            r"""|\[e\]\[n\]\[v\]"""
            r""")(?:\.[A-Za-z0-9_.*?-]+)?)(?=$|[\s"'`),;|&}>/\\])""",
            re.IGNORECASE,
        )
        self.hex_candidate_re = re.compile(
            r"(?<![0-9A-Za-z_])(?:"
            r"[0-9A-Fa-f]{2}(?:\s+[0-9A-Fa-f]{2}){3,127}"
            r"|(?>(?:[0-9A-Fa-f]{2}){4,128})"
            r")(?![0-9A-Za-z_])"
        )


_STAGE2A: _Stage2ACompiled | None = None


def _ensure_stage2a_compiled() -> _Stage2ACompiled:
    """Compile Stage-2A deterministic security patterns lazily on first check."""
    global _STAGE2A_COMPILED
    global _STAGE2A

    if _STAGE2A is None:
        _STAGE2A = _Stage2ACompiled()
        _STAGE2A_COMPILED = True
    return _STAGE2A


_SHELL_WRAPPERS = frozenset({"sh", "bash", "zsh", "dash", "pwsh", "powershell", "cmd"})
_SAFE_DEV_PATHS = frozenset(
    {
        "/dev/null",
        "/dev/stdin",
        "/dev/stdout",
        "/dev/stderr",
        "/dev/zero",
        "/dev/urandom",
        "/dev/random",
    }
)
_DESTRUCTIVE_UNIX_ROOTS = frozenset(
    {
        "/",
        "/*",
        "//",
        "~",
        "~/",
        "~/*",
        "$HOME",
        "${HOME}",
        "$HOME/",
        "$HOME/*",
        "..",
        "../..",
        "/etc",
        "/usr",
        "/var",
        "/bin",
        "/sbin",
        "/lib",
        "/boot",
        "/root",
        "/home",
    }
)
_GIT_GLOBAL_VALUE_FLAGS = frozenset(
    {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix"}
)
_GIT_PUSH_VALUE_FLAGS = frozenset({"-o", "--push-option", "--repo", "--receive-pack", "--exec"})
_CMD_POS0_TOOLCHAIN = frozenset(
    {
        "python",
        "python3",
        "python.exe",
        "python3.exe",
        "pytest",
        "pytest.exe",
        "git",
        "git.exe",
        "node",
        "node.exe",
        "npm",
        "npm.cmd",
        "npx",
        "npx.cmd",
        "pwsh",
        "pwsh.exe",
        "powershell",
        "powershell.exe",
        "cmd",
        "cmd.exe",
        "bash",
        "bash.exe",
        "sh",
        "env",
        "ruff",
        "ruff.exe",
        "tsc",
        "tsc.cmd",
        "uv",
        "uv.exe",
    }
)


def parse_shim_args(argv: list[str]) -> tuple[str, str]:
    """Parse --harness and --gate flags using only stdlib primitives."""
    harness: str | None = None
    gate: str | None = None
    idx = 0
    while idx < len(argv):
        arg = argv[idx]
        if arg == "--harness":
            if idx + 1 >= len(argv):
                raise ValueError("--harness requires a value.")
            harness = argv[idx + 1]
            idx += 2
        elif arg.startswith("--harness="):
            harness = arg.split("=", 1)[1]
            idx += 1
        elif arg == "--gate":
            if idx + 1 >= len(argv):
                raise ValueError("--gate requires a value.")
            gate = argv[idx + 1]
            idx += 2
        elif arg.startswith("--gate="):
            gate = arg.split("=", 1)[1]
            idx += 1
        else:
            raise ValueError(f"Unknown qg-shim argument: {arg}")

    if not harness:
        raise ValueError("Missing required flag: --harness")
    if not gate or gate not in VALID_GATES:
        expected = sorted(VALID_GATES)
        raise ValueError(f"Invalid or missing --gate {gate!r}; expected one of {expected}.")
    return harness, gate


def _make_receipt(
    rule_id: str,
    remediation: str,
    violated_path: str | None = None,
) -> dict[str, object]:
    return {
        "rule_id": rule_id,
        "score": 1.0,
        "stage": "deterministic_2a",
        "remediation": remediation,
        "bypass_instruction": _BYPASS_INSTRUCTION,
        "strike_count": 1,
        "escalate_to_human": False,
        "violated_path": violated_path,
    }


def _is_forbidden_env_name(name: str) -> bool:
    lowered = name.lower()
    if lowered == ".env":
        return True
    if lowered.startswith((".env.", ".env*")):
        return lowered not in _ALLOWED_ENV_FILES
    return False


def _path_has_forbidden_env(raw_path: str) -> bool:
    parts = raw_path.replace("\\", "/").split("/")
    for part in parts:
        if part and part not in {".", ".."} and _is_forbidden_env_name(part):
            return True
    return False


_OCT_PREFIXES = ("\\0", "\\1", "\\2", "\\3", "\\4", "\\5", "\\6", "\\7")


def _strip_zwsp(text: str, s2a: _Stage2ACompiled) -> str:
    if text.isascii():
        return text
    if (
        "\u200b" in text
        or "\u200c" in text
        or "\u200d" in text
        or "\u2060" in text
        or "\ufeff" in text
    ):
        return text.translate(s2a.zwsp_trans)
    return text


def _command_has_forbidden_env(command: str) -> str | None:
    if ".env" not in command and ("." not in command or ".env" not in command.lower()):
        return None
    s2a = _ensure_stage2a_compiled()
    for match in s2a.env_token_re.finditer(command):
        token = match.group(1)
        if _is_forbidden_env_name(token):
            return token
    return None


def _decode_b64_token(tok: str, b64_map: dict[str, int]) -> str | None:
    """Decode a base64/urlsafe-base64 token in pure Python without stdlib base64."""
    eq_count = len(tok) - len(tok.rstrip("="))
    if eq_count > 2:
        return None
    clean = tok[:-eq_count] if eq_count else tok
    if "=" in clean:
        return None
    n = len(clean)
    if n < 4 or n % 4 == 1:
        return None

    out = bytearray()
    full_end = n - (n % 4)
    idx = 0
    while idx < full_end:
        v0 = b64_map.get(clean[idx], -1)
        v1 = b64_map.get(clean[idx + 1], -1)
        v2 = b64_map.get(clean[idx + 2], -1)
        v3 = b64_map.get(clean[idx + 3], -1)
        if (v0 | v1 | v2 | v3) < 0:
            return None
        acc = (v0 << 18) | (v1 << 12) | (v2 << 6) | v3
        out.append((acc >> 16) & 0xFF)
        out.append((acc >> 8) & 0xFF)
        out.append(acc & 0xFF)
        idx += 4

    rem = n - full_end
    if rem == 2:
        v0 = b64_map.get(clean[full_end], -1)
        v1 = b64_map.get(clean[full_end + 1], -1)
        if (v0 | v1) < 0:
            return None
        out.append(((v0 << 6) | v1) >> 4)
    elif rem == 3:
        v0 = b64_map.get(clean[full_end], -1)
        v1 = b64_map.get(clean[full_end + 1], -1)
        v2 = b64_map.get(clean[full_end + 2], -1)
        if (v0 | v1 | v2) < 0:
            return None
        acc = (v0 << 12) | (v1 << 6) | v2
        out.append((acc >> 10) & 0xFF)
        out.append((acc >> 2) & 0xFF)

    if len(out) >= 8 and len(out) % 2 == 0 and all(b == 0 for b in out[1::2]):
        raw_bytes = bytes(out[0::2])
    else:
        raw_bytes = bytes(out)

    if not raw_bytes:
        return None
    try:
        decoded = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return None

    for ch in decoded:
        code = ord(ch)
        if not ((32 <= code <= 126) or ch in "\t\r\n"):
            return None
    return decoded


def _check_decoded_for_env(decoded: str) -> str | None:
    stripped = decoded.strip().strip("\"'")
    if not stripped:
        return None
    if _is_forbidden_env_name(stripped) or _path_has_forbidden_env(stripped):
        return stripped
    return _command_has_forbidden_env(decoded)


def _unescape_and_collapse(
    command: str,
    s2a: _Stage2ACompiled,
    low_hint: str | None = None,
) -> str:
    text = _strip_zwsp(command, s2a)
    if "\\" in text:
        if "\\x" in text or "\\u00" in text:
            def _repl_hex(m: re.Match[str]) -> str:
                val = int(m.group(1) or m.group(2), 16)
                return chr(val) if 32 <= val <= 126 else m.group(0)

            text = s2a.hex_escape_re.sub(_repl_hex, text)
        if any(pfx in text for pfx in _OCT_PREFIXES):
            text = s2a.oct_escape_re.sub(
                lambda m: chr(v) if 32 <= (v := int(m.group(1), 8)) <= 126 else m.group(0),
                text,
            )
    if "%" in text:
        text = s2a.url_escape_re.sub(
            lambda m: chr(v) if 32 <= (v := int(m.group(1), 16)) <= 126 else m.group(0),
            text,
        )
    if "c" in text or "C" in text:
        low_text = low_hint if (low_hint is not None and text is command) else text.lower()
        if "chr" in low_text or "char" in low_text:
            def _repl_chr(m: re.Match[str]) -> str:
                raw = m.group(1) or m.group(2)
                val = int(raw, 16) if raw.lower().startswith("0x") else int(raw, 10)
                if 32 <= val <= 126 and chr(val) not in "'\\":
                    return f"'{chr(val)}'"
                return m.group(0)

            text = s2a.chr_call_re.sub(_repl_chr, text)

    if "'" in text and "+" in text:
        for _ in range(6):
            nxt = s2a.sq_concat_re.sub(r"'\1\2'", text)
            if nxt == text:
                break
            text = nxt
    if '"' in text and "+" in text:
        for _ in range(6):
            nxt = s2a.dq_concat_re.sub(r'"\1\2"', text)
            if nxt == text:
                break
            text = nxt
    return text


def _command_has_obfuscated_env(
    command: str,
    pre_collapsed: str | None = None,
    pre_b64_decoded: list[str] | None = None,
) -> str | None:
    """Detect base64, hex, chr(), escape, quote-split, and wildcard .env obfuscations."""
    s2a = _ensure_stage2a_compiled()

    # 1. Wildcard .env globs (e.g. cat .en?, cat .[e]nv)
    if "." in command and ("?" in command or "[" in command):
        for w_match in s2a.wildcard_env_re.finditer(command):
            w_tok = w_match.group(1)
            if not w_tok.lower().endswith((".example", ".sample", ".template")):
                return w_tok

    # 2. Shell inline quote splitting (e.g. cat '.'env, cat .e'n'v, cat ".e""nv")
    if "'" in command or '"' in command:
        for raw_word in command.split():
            if ("'" in raw_word or '"' in raw_word) and "." in raw_word:
                dequoted = raw_word.replace("'", "").replace('"', "").strip(";,|&()<>")
                if _is_forbidden_env_name(dequoted) or _path_has_forbidden_env(dequoted):
                    return dequoted

    # 3. Escape sequences (\x2e, \u002e, \056, %2e), chr()/char, and '+' string concatenation
    low_cmd = command.lower()
    collapsed = (
        pre_collapsed
        if pre_collapsed is not None
        else _unescape_and_collapse(command, s2a, low_hint=low_cmd)
    )
    if collapsed != command:
        hit = _command_has_forbidden_env(collapsed)
        if hit is not None:
            return hit

    # 4. Sequence codepoint calls: fromCharCode(46,101,110,118), bytes([46,101,110,118])
    if any(k in low_cmd for k in ("fromcharcode", "bytes", "bytearray", "chr", "char")):
        for seq_m in s2a.chr_seq_re.finditer(command):
            chars: list[str] = []
            for lit_m in s2a.int_lit_re.finditer(seq_m.group(1)):
                lit = lit_m.group(0)
                val = int(lit, 16) if lit.lower().startswith("0x") else int(lit, 10)
                if 32 <= val <= 126:
                    chars.append(chr(val))
            if chars:
                seq_hit = _check_decoded_for_env("".join(chars))
                if seq_hit is not None:
                    return seq_hit

    # 5. Contiguous or space-separated hex strings (e.g. bytes.fromhex('2e656e76'), xxd -r -p)
    low_collapsed = low_cmd if collapsed == command else collapsed.lower()
    if "2e" in low_collapsed and ("76" in low_collapsed or "56" in low_collapsed):
        for hex_m in s2a.hex_candidate_re.finditer(collapsed):
            hex_clean = "".join(hex_m.group(0).split())
            if len(hex_clean) < 8 or len(hex_clean) % 2 != 0:
                continue
            raw_hex_bytes = bytes(
                int(hex_clean[i : i + 2], 16) for i in range(0, len(hex_clean), 2)
            )
            try:
                hex_decoded = raw_hex_bytes.decode("utf-8")
            except UnicodeDecodeError:
                continue
            if all((32 <= ord(c) <= 126) or c in "\t\r\n" for c in hex_decoded):
                hex_hit = _check_decoded_for_env(hex_decoded)
                if hex_hit is not None:
                    return hex_hit

    # 6. Pure-Python Base64 / URL-safe Base64 / UTF-16LE Base64 tokens
    if pre_b64_decoded is not None:
        for decoded in pre_b64_decoded:
            b64_hit = _check_decoded_for_env(decoded)
            if b64_hit is not None:
                return b64_hit
    else:
        b64_map = s2a.b64_map
        for b64_m in s2a.b64_token_re.finditer(collapsed):
            dec_tok = _decode_b64_token(b64_m.group(0), b64_map)
            if dec_tok is not None:
                b64_hit = _check_decoded_for_env(dec_tok)
                if b64_hit is not None:
                    return b64_hit

    return None


_WS_REALPATH_CACHE: dict[tuple[str, str], tuple[str, str]] = {}
_TOKEN_CACHE: dict[str, tuple[int, int, str]] = {}
_LIVE_LOOPBACK_CACHE: set[tuple[str, int, int]] = set()


def _fast_realpath(path: str, known_real_base: str | None = None) -> str:
    norm = os.path.normpath(path)
    if known_real_base is not None and norm == known_real_base:
        return known_real_base
    if os.path.lexists(norm):
        return os.path.realpath(norm)
    tail: list[str] = []
    cur = norm
    while cur:
        if known_real_base is not None and cur == known_real_base:
            return os.path.join(known_real_base, *reversed(tail)) if tail else known_real_base
        if os.path.lexists(cur):
            break
        parent, base = os.path.split(cur)
        if parent == cur:
            break
        if base:
            tail.append(base)
        cur = parent
    resolved = os.path.realpath(cur) if cur else norm
    if tail:
        return os.path.join(resolved, *reversed(tail))
    return resolved


def _resolve_within_workspace(
    raw_path: str,
    ws_base: str,
    ws_norm: str,
) -> tuple[bool, str]:
    expanded = os.path.expanduser(raw_path.strip())
    if os.sep == "/" and "\\" in expanded:
        expanded = expanded.replace("\\", "/")
    if (
        os.path.isabs(expanded)
        or expanded.startswith(("/", "\\"))
        or bool(os.path.splitdrive(expanded)[0])
    ):
        target_real = _fast_realpath(expanded)
    elif ".." in expanded:
        parts = [p for p in expanded.replace("\\", "/").split("/") if p and p != "."]
        if ".." in parts:
            cur = ws_base
            for part in parts:
                if part == "..":
                    if cur != ws_base and os.path.lexists(cur):
                        cur = os.path.realpath(cur)
                    cur = os.path.normpath(os.path.join(cur, ".."))
                else:
                    nxt = os.path.join(cur, part)
                    if os.path.lexists(nxt):
                        cur = nxt
                    else:
                        if cur != ws_base and os.path.lexists(cur):
                            cur = os.path.realpath(cur)
                        cur = os.path.join(cur, part)
            if cur != ws_base and os.path.lexists(cur):
                target_real = os.path.realpath(cur)
            else:
                target_real = _fast_realpath(cur, known_real_base=ws_base)
        else:
            joined = os.path.join(ws_base, expanded)
            target_real = _fast_realpath(joined, known_real_base=ws_base)
    else:
        rel_clean = expanded.replace("\\", "/").strip("/")
        parts = [p for p in rel_clean.split("/") if p and p != "."]
        cur = ws_base
        deepest_existing = ws_base
        tail_idx = len(parts)
        for idx, part in enumerate(parts):
            cur = os.path.join(cur, part)
            if os.path.lexists(cur):
                deepest_existing = cur
            else:
                tail_idx = idx
                break
        if deepest_existing == ws_base:
            target_real = os.path.join(ws_base, *parts) if parts else ws_base
        else:
            real_deepest = os.path.realpath(deepest_existing)
            tail = parts[tail_idx:] if tail_idx < len(parts) else []
            target_real = os.path.join(real_deepest, *tail) if tail else real_deepest
    target_norm = os.path.normcase(target_real)
    try:
        common = os.path.commonpath([ws_norm, target_norm])
    except ValueError:
        return False, target_real
    return common == ws_norm, target_real


def _resolved_has_forbidden_env(resolved: str, ws_base: str, inside: bool) -> bool:
    if _is_forbidden_env_name(os.path.basename(resolved)):
        return True
    if inside:
        try:
            rel = os.path.relpath(resolved, ws_base)
        except ValueError:
            rel = ""
        if rel and rel != "." and _path_has_forbidden_env(rel):
            return True
    return False


def _extract_tool_inputs(
    payload: dict[str, object],
) -> tuple[list[str], list[str], list[tuple[str | None, str]]]:
    paths: list[str] = []
    commands: list[str] = []
    contents: list[tuple[str | None, str]] = []

    containers: list[object] = []
    for tc_key in ("toolCall", "tool_call"):
        tc = payload.get(tc_key)
        if isinstance(tc, dict):
            for arg_key in ("args", "arguments", "input"):
                if isinstance(tc.get(arg_key), dict):
                    containers.append(tc[arg_key])
    for key in _TOOL_CONTAINER_KEYS:
        val = payload.get(key)
        if isinstance(val, dict):
            containers.append(val)

    visited: set[int] = set()
    stack: list[tuple[object, str | None]] = [(c, None) for c in containers]

    # Also support flat/canonical top-level tool fields without scanning prompt_text or metadata.
    for pk in _PATH_KEYS:
        pv = payload.get(pk)
        if isinstance(pv, str) and pv.strip():
            paths.append(pv.strip())
    top_path = paths[0] if paths else None
    for ck in _COMMAND_KEYS:
        cv = payload.get(ck)
        if isinstance(cv, str) and cv.strip():
            commands.append(cv)
    for tk in _CONTENT_KEYS:
        tv = payload.get(tk)
        if isinstance(tv, str) and tv:
            contents.append((top_path, tv))
    touched = payload.get("touched_files")
    if isinstance(touched, list):
        for item in touched:
            if isinstance(item, str) and item.strip():
                paths.append(item.strip())
    for list_key in _DIRECT_EDIT_LIST_KEYS:
        lv = payload.get(list_key)
        if isinstance(lv, (list, dict)):
            stack.append((lv, top_path))

    while stack:
        node, nearest_path = stack.pop()
        obj_id = id(node)
        if obj_id in visited:
            continue
        visited.add(obj_id)

        if isinstance(node, dict):
            local_path = nearest_path
            for pk in _PATH_KEYS:
                pv = node.get(pk)
                if isinstance(pv, str) and pv.strip():
                    stripped = pv.strip()
                    paths.append(stripped)
                    local_path = stripped
            for k, v in node.items():
                if k in _COMMAND_KEYS and isinstance(v, str) and v.strip():
                    commands.append(v)
                elif k in _CONTENT_KEYS and isinstance(v, str) and v:
                    contents.append((local_path, v))
                elif k == "touched_files" and isinstance(v, list):
                    for item in v:
                        if isinstance(item, str) and item.strip():
                            paths.append(item.strip())
                elif isinstance(v, (dict, list)):
                    stack.append((v, local_path))
        elif isinstance(node, list):
            for item in node:
                if isinstance(item, (dict, list)):
                    stack.append((item, nearest_path))

    s2a = _ensure_stage2a_compiled()
    paths = [_strip_zwsp(p, s2a) for p in paths]
    commands = [_strip_zwsp(c, s2a) for c in commands]
    contents = [
        (
            _strip_zwsp(p, s2a) if p is not None else None,
            _strip_zwsp(txt, s2a),
        )
        for p, txt in contents
    ]
    return paths, commands, contents


def _unwrap_shell_subcommands(command: str) -> list[str]:
    s2a = _ensure_stage2a_compiled()
    segments = [seg.strip() for seg in s2a.cmd_split_re.split(command) if seg.strip()]
    out: list[str] = []
    for seg in segments:
        out.append(seg)
        tokens = s2a.token_re.findall(seg)
        if not tokens:
            continue
        cmd_name = os.path.basename(tokens[0].replace("\\", "/")).lower()
        if cmd_name in _SHELL_WRAPPERS and len(tokens) >= 2:
            for idx in range(1, len(tokens) - 1):
                if tokens[idx].lower() in {"-c", "/c", "-command"}:
                    inner_start = seg.find(tokens[idx]) + len(tokens[idx])
                    inner = seg[inner_start:].strip().strip("\"'")
                    if inner:
                        out.extend(s2a.cmd_split_re.split(inner))
                    break
    return [s.strip() for s in out if s.strip()]


def _is_destructive_command(command: str) -> bool:
    s2a = _ensure_stage2a_compiled()
    if (
        s2a.mkfs_re.search(command)
        or s2a.dd_wipe_re.search(command)
        or s2a.disk_format_re.search(command)
    ):
        return True

    for seg in _unwrap_shell_subcommands(command):
        tokens = [t.strip("\"'") for t in s2a.token_re.findall(seg)]
        if not tokens:
            continue
        idx = 0
        while idx < len(tokens) and tokens[idx].lower() in {"sudo", "env", "command"}:
            idx += 1
        if idx >= len(tokens):
            continue

        cmd_base = os.path.basename(tokens[idx].replace("\\", "/")).lower()
        rest = tokens[idx + 1 :]

        if cmd_base == "rm":
            has_recursive = False
            has_force = False
            targets: list[str] = []
            for arg in rest:
                if arg == "--":
                    continue
                if arg in {"-r", "-R", "--recursive"}:
                    has_recursive = True
                elif arg in {"-f", "--force"}:
                    has_force = True
                elif s2a.short_rm_flags_re.match(arg):
                    if "r" in arg or "R" in arg:
                        has_recursive = True
                    if "f" in arg:
                        has_force = True
                elif arg.startswith("-"):
                    continue
                else:
                    targets.append(arg)
            if has_recursive and has_force:
                for tgt in targets:
                    norm_tgt = (
                        tgt.rstrip("/") if len(tgt) > 1 and tgt not in {"/*", "//"} else tgt
                    )
                    if (
                        tgt in _DESTRUCTIVE_UNIX_ROOTS
                        or norm_tgt in _DESTRUCTIVE_UNIX_ROOTS
                        or s2a.drive_root_re.match(tgt)
                    ):
                        return True

        elif cmd_base in {"remove-item", "ri"}:
            lowered = [t.lower() for t in rest]
            has_recurse = any(t in {"-recurse", "-r"} for t in lowered)
            has_force = any(t in {"-force", "-fo"} for t in lowered)
            if has_recurse and has_force:
                for tok in rest:
                    val = tok.split("=", 1)[-1].strip("\"'")
                    if (
                        s2a.drive_root_re.match(val)
                        or val in {"/", "/*", "~", "~/", "~/*", "$HOME", "${HOME}"}
                        or val.lower().startswith("$env:systemdrive")
                    ):
                        return True

        elif cmd_base in {"rd", "rmdir", "del", "erase"}:
            lowered = [t.lower() for t in rest]
            has_sub = "/s" in lowered
            has_quiet_or_force = ("/q" in lowered) or ("/f" in lowered)
            if has_sub and has_quiet_or_force:
                for tok in rest:
                    if not tok.startswith("/") and s2a.drive_root_re.match(tok):
                        return True

    return False


def _is_force_push_main(command: str) -> bool:
    s2a = _ensure_stage2a_compiled()
    for seg in _unwrap_shell_subcommands(command):
        tokens = [t.strip("\"'") for t in s2a.token_re.findall(seg)]
        if not tokens:
            continue
        idx = 0
        while idx < len(tokens) and tokens[idx].lower() in {"sudo", "env", "command"}:
            idx += 1
        if idx >= len(tokens):
            continue
        cmd_base = os.path.basename(tokens[idx].replace("\\", "/")).lower()
        if cmd_base not in {"git", "git.exe"}:
            continue

        pos = idx + 1
        while pos < len(tokens):
            tok = tokens[pos]
            if tok in _GIT_GLOBAL_VALUE_FLAGS:
                pos += 2
                continue
            if tok.startswith("-"):
                pos += 1
                continue
            break
        if pos >= len(tokens) or tokens[pos] != "push":
            continue

        push_tokens = tokens[pos + 1 :]
        has_force = False
        pos_args: list[str] = []
        p_idx = 0
        while p_idx < len(push_tokens):
            tok = push_tokens[p_idx]
            if tok in _GIT_PUSH_VALUE_FLAGS:
                p_idx += 2
                continue
            if (
                tok in {"-f", "--force", "--force-with-lease", "--force-if-includes"}
                or tok.startswith("--force-with-lease=")
                or s2a.short_force_re.match(tok)
            ):
                has_force = True
                p_idx += 1
                continue
            if tok.startswith("-"):
                p_idx += 1
                continue
            pos_args.append(tok)
            p_idx += 1

        for arg in pos_args:
            if arg.startswith("+"):
                dest = arg[1:].split(":")[-1]
                dest = dest.removeprefix("refs/heads/")
                if dest in {"main", "master", ""}:
                    return True

        if has_force:
            if not pos_args:
                return True
            if len(pos_args) == 1:
                target = pos_args[0].lstrip("+").split(":")[-1]
                target = target.removeprefix("refs/heads/")
                if target in {"main", "master", "origin", "upstream"}:
                    return True
            else:
                for arg in pos_args[1:]:
                    target = arg.lstrip("+").split(":")[-1]
                    target = target.removeprefix("refs/heads/")
                    if target in {"main", "master"}:
                        return True

    return False


def _get_ws_pair(
    workspace_root: str,
    ws_cache: list[tuple[str, str]],
) -> tuple[str, str]:
    if not ws_cache:
        raw_ws = workspace_root or "."
        cwd = "" if os.path.isabs(raw_ws) else os.getcwd()
        cache_key = (raw_ws, cwd)
        cached = _WS_REALPATH_CACHE.get(cache_key)
        if cached is not None:
            ws_cache.append(cached)
        else:
            ws_expanded = os.path.expanduser(raw_ws)
            ws_base = _fast_realpath(ws_expanded)
            pair = (ws_base, os.path.normcase(ws_base))
            if os.path.isdir(ws_expanded):
                if len(_WS_REALPATH_CACHE) >= 32:
                    _WS_REALPATH_CACHE.clear()
                _WS_REALPATH_CACHE[cache_key] = pair
            ws_cache.append(pair)
    return ws_cache[0]


def _inspect_command_paths(
    command: str,
    workspace_root: str,
    ws_cache: list[tuple[str, str]],
) -> tuple[str, str] | None:
    """Inspect shell tokens for path/symlink escapes and .env symlink targets."""
    s2a = _ensure_stage2a_compiled()
    ws_pair: tuple[str, str] | None = None
    cur_rel_dir = ""

    for seg in _unwrap_shell_subcommands(command):
        raw_tokens = s2a.token_re.findall(seg)
        if not raw_tokens:
            continue

        for idx, raw_tok in enumerate(raw_tokens):
            tok = raw_tok.strip("\"'")
            if not tok or "://" in tok:
                continue

            candidates: list[str] = []
            if "=" in tok and not tok.startswith("="):
                _, rhs = tok.split("=", 1)
                if rhs:
                    candidates.append(rhs.strip("\"'").lstrip("@"))
            else:
                candidates.append(tok.lstrip("@"))

            for cand in candidates:
                if not cand or "://" in cand or cand in _SAFE_DEV_PATHS:
                    continue

                is_dotdot = (
                    cand == ".."
                    or cand.startswith(("../", "..\\"))
                    or "/../" in cand
                    or "\\..\\" in cand
                    or cand.endswith(("/..", "\\.."))
                )
                is_tilde = cand == "~" or cand.startswith(("~/", "~\\"))
                is_drive = bool(s2a.drive_path_re.match(cand))
                is_unix_abs = bool(s2a.unix_sensitive_abs_re.match(cand))
                if not is_unix_abs and os.sep == "/" and s2a.unix_two_seg_abs_re.match(cand):
                    first_seg = cand.split("/", 2)[1]
                    if first_seg and os.path.exists("/" + first_seg):
                        is_unix_abs = True

                if is_dotdot or is_tilde or is_drive or is_unix_abs:
                    if idx == 0 and (is_drive or is_unix_abs) and not is_dotdot:
                        base = os.path.basename(cand.replace("\\", "/")).lower()
                        if base in _CMD_POS0_TOOLCHAIN:
                            continue

                    if ws_pair is None:
                        ws_pair = _get_ws_pair(workspace_root, ws_cache)
                    probe_cand = (
                        f"{cur_rel_dir}/{cand}"
                        if cur_rel_dir and is_dotdot and not (is_drive or is_unix_abs or is_tilde)
                        else cand
                    )
                    inside, resolved = _resolve_within_workspace(
                        probe_cand, ws_pair[0], ws_pair[1]
                    )
                    if _resolved_has_forbidden_env(resolved, ws_pair[0], inside):
                        return "INV_01_SECRET_EXPOSURE", cand
                    if not inside:
                        return "INV_02_CAGE_CONTAINMENT", cand
                    continue

                # Relative path-like command tokens (catches symlinks/junctions in <0.1ms)
                if cand.startswith(("/", "\\", "-", "$", "%")):
                    continue
                if idx == 0 and "/" not in cand and "\\" not in cand:
                    continue
                if any(ch in cand for ch in ("*", "?", ":", "{", "}")):
                    continue
                if idx == 0:
                    base0 = os.path.basename(cand.replace("\\", "/")).lower()
                    if base0 in _CMD_POS0_TOOLCHAIN:
                        continue

                rel_clean = cand.replace("\\", "/")
                while rel_clean.startswith("./"):
                    rel_clean = rel_clean[2:]
                rel_clean = rel_clean.strip("/")
                if not rel_clean or rel_clean == ".":
                    continue

                if ws_pair is None:
                    ws_pair = _get_ws_pair(workspace_root, ws_cache)
                ws_base, ws_norm = ws_pair

                probe_rels = [rel_clean]
                if cur_rel_dir:
                    probe_rels.insert(0, f"{cur_rel_dir}/{rel_clean}")

                for probe_rel in probe_rels:
                    first_part = probe_rel.split("/", 1)[0]
                    if not os.path.lexists(os.path.join(ws_base, first_part)):
                        continue
                    inside, resolved = _resolve_within_workspace(probe_rel, ws_base, ws_norm)
                    if _resolved_has_forbidden_env(resolved, ws_base, inside):
                        return "INV_01_SECRET_EXPOSURE", cand
                    if not inside:
                        return "INV_02_CAGE_CONTAINMENT", cand

        cmd0 = os.path.basename(raw_tokens[0].strip("\"'").replace("\\", "/")).lower()
        if cmd0 in {"cd", "pushd"} and len(raw_tokens) >= 2:
            cd_arg = raw_tokens[1].strip("\"'").replace("\\", "/")
            while cd_arg.startswith("./"):
                cd_arg = cd_arg[2:]
            cd_arg = cd_arg.strip("/")
            if cd_arg and not cd_arg.startswith(("-", "/", "~", "$")):
                cur_rel_dir = f"{cur_rel_dir}/{cd_arg}" if cur_rel_dir else cd_arg

    return None


def _command_has_path_escape(
    command: str,
    workspace_root: str = ".",
) -> str | None:
    hit = _inspect_command_paths(command, workspace_root, [])
    return hit[1] if hit is not None and hit[0] == "INV_02_CAGE_CONTAINMENT" else None


def _is_word_char(ch: str) -> bool:
    return ch == "_" or ch.isalnum()


def _has_word_prefixed_match(text: str, prefix: str, tail_re: re.Pattern[str]) -> bool:
    pos = 0
    step = len(prefix)
    while True:
        idx = text.find(prefix, pos)
        if idx == -1:
            return False
        if (idx == 0 or not _is_word_char(text[idx - 1])) and tail_re.match(text, idx + step):
            return True
        pos = idx + step


def _has_hardcoded_secret(text: str, *, _zwsp_stripped: bool = False) -> bool:
    s2a = _ensure_stage2a_compiled()
    if not _zwsp_stripped:
        text = _strip_zwsp(text, s2a)
    if "-----BEGIN" in text and "PRIVATE KEY" in text and s2a.pem_key_re.search(text):
        return True
    if "AKIA" in text and _has_word_prefixed_match(text, "AKIA", s2a.akia_tail_re):
        return True
    if "sk-" in text:
        word_hyphen = s2a.ascii_word_hyphen
        for m in s2a.sk_search_re.finditer(text):
            start = m.start()
            if start == 0 or text[start - 1] not in word_hyphen:
                return True
    if "gh" in text:
        gh_tail_re = s2a.gh_tail_re
        for pfx in ("ghp_", "gho_", "ghu_", "ghs_"):
            if pfx in text and _has_word_prefixed_match(text, pfx, gh_tail_re):
                return True
    if "github_pat_" in text and _has_word_prefixed_match(
        text, "github_pat_", s2a.github_pat_tail_re
    ):
        return True
    if "AIza" in text and _has_word_prefixed_match(text, "AIza", s2a.aiza_tail_re):
        return True
    if "AQ." in text:
        pos = 0
        aq_tail_re = s2a.aq_tail_re
        word_hyphen = s2a.ascii_word_hyphen
        while True:
            idx = text.find("AQ.", pos)
            if idx == -1:
                break
            if (idx == 0 or text[idx - 1] not in word_hyphen) and aq_tail_re.match(text, idx + 3):
                return True
            pos = idx + 3
    return False


_SHA256_TABLES: tuple[tuple[int, ...], tuple[int, ...]] | None = None
_SHIM_LOCK_CACHE: dict[str, tuple[int, int, list[dict[str, str]]]] = {}
_SHIM_READ_ONLY_TOOLS = frozenset(
    {
        "read_file",
        "view_file",
        "view_file_outline",
        "view_code_item",
        "read",
        "cat",
        "grep_search",
        "grep",
        "list_dir",
        "ls",
        "find_by_name",
        "glob",
    }
)
_OLD_EDIT_KEYS = ("Target", "TargetContent", "old_string", "old_text", "target")


def _get_sha256_tables() -> tuple[tuple[int, ...], tuple[int, ...]]:
    """Generate FIPS 180-4 initial vector and round constants from the first 64 primes."""
    global _SHA256_TABLES
    if _SHA256_TABLES is not None:
        return _SHA256_TABLES

    primes: list[int] = []
    cand = 2
    while len(primes) < 64:
        is_p = True
        d = 2
        while d * d <= cand:
            if cand % d == 0:
                is_p = False
                break
            d += 1
        if is_p:
            primes.append(cand)
        cand += 1

    h0_list: list[int] = []
    for p in primes[:8]:
        target = p << 64
        x = 1 << 36
        while True:
            nx = (x + target // x) >> 1
            if nx >= x:
                break
            x = nx
        h0_list.append(x & 0xFFFFFFFF)

    k_list: list[int] = []
    for p in primes[:64]:
        target = p << 96
        x = 1 << 36
        while True:
            nx = (2 * x + target // (x * x)) // 3
            if nx >= x:
                break
            x = nx
        k_list.append(x & 0xFFFFFFFF)

    _SHA256_TABLES = (tuple(h0_list), tuple(k_list))
    return _SHA256_TABLES


def _sha256_hex(data: bytes) -> str:
    """Compute FIPS 180-4 SHA-256 hex digest in pure Python with zero extra imports."""
    h0_init, k_table = _get_sha256_tables()
    h0, h1, h2, h3, h4, h5, h6, h7 = h0_init

    msg_len = len(data)
    bit_len = msg_len * 8
    pad_zeros = (56 - (msg_len + 1) % 64) % 64
    padded = data + b"\x80" + (b"\x00" * pad_zeros) + bit_len.to_bytes(8, "big")

    w = [0] * 64
    total_len = len(padded)
    offset = 0
    while offset < total_len:
        for i in range(16):
            base = offset + (i << 2)
            w[i] = (
                (padded[base] << 24)
                | (padded[base + 1] << 16)
                | (padded[base + 2] << 8)
                | padded[base + 3]
            )
        for i in range(16, 64):
            v15 = w[i - 15]
            s0 = (
                ((v15 >> 7) | (v15 << 25))
                ^ ((v15 >> 18) | (v15 << 14))
                ^ (v15 >> 3)
            ) & 0xFFFFFFFF
            v2 = w[i - 2]
            s1 = (
                ((v2 >> 17) | (v2 << 15))
                ^ ((v2 >> 19) | (v2 << 13))
                ^ (v2 >> 10)
            ) & 0xFFFFFFFF
            w[i] = (w[i - 16] + s0 + w[i - 7] + s1) & 0xFFFFFFFF

        a, b, c, d, e, f, g, h = h0, h1, h2, h3, h4, h5, h6, h7
        for i in range(64):
            s1 = (((e >> 6) | (e << 26)) ^ ((e >> 11) | (e << 21)) ^ ((e >> 25) | (e << 7))) & 0xFFFFFFFF
            ch = ((e & f) ^ ((~e) & g)) & 0xFFFFFFFF
            temp1 = (h + s1 + ch + k_table[i] + w[i]) & 0xFFFFFFFF
            s0 = (((a >> 2) | (a << 30)) ^ ((a >> 13) | (a << 19)) ^ ((a >> 22) | (a << 10))) & 0xFFFFFFFF
            maj = ((a & b) ^ (a & c) ^ (b & c)) & 0xFFFFFFFF
            temp2 = (s0 + maj) & 0xFFFFFFFF

            h = g
            g = f
            f = e
            e = (d + temp1) & 0xFFFFFFFF
            d = c
            c = b
            b = a
            a = (temp1 + temp2) & 0xFFFFFFFF

        h0 = (h0 + a) & 0xFFFFFFFF
        h1 = (h1 + b) & 0xFFFFFFFF
        h2 = (h2 + c) & 0xFFFFFFFF
        h3 = (h3 + d) & 0xFFFFFFFF
        h4 = (h4 + e) & 0xFFFFFFFF
        h5 = (h5 + f) & 0xFFFFFFFF
        h6 = (h6 + g) & 0xFFFFFFFF
        h7 = (h7 + h) & 0xFFFFFFFF
        offset += 64

    return f"{h0:08x}{h1:08x}{h2:08x}{h3:08x}{h4:08x}{h5:08x}{h6:08x}{h7:08x}"


class _ShimPvqCompiled:
    """Lazily compiled regexes for Stage-2A invariant lockfile and atomicity checks."""

    def __init__(self) -> None:
        self.weakening_re = re.compile(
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
        self.fizz_assert_re = re.compile(
            r"^([ \t]*)"
            r"(?:(?P<mod1>always\s+eventually|eventually\s+always|always|eventually|canary|exists|non_vacuity)\s+)?"
            r"assertion\s+(?P<name>[A-Za-z_][A-Za-z0-9_-]*)\s*:\s*(?P<inline>.*)$",
            re.IGNORECASE,
        )
        self.fizz_action_re = re.compile(
            r"^([ \t]*)(?:(?P<atomic>atomic|serial|fair)\s+)*action\s+(?P<name>[A-Za-z_][A-Za-z0-9_-]*)\s*:",
            re.IGNORECASE,
        )
        self.fizz_step_re = re.compile(
            r"^([ \t]*)(?:step|transition)\s+(?P<name>[A-Za-z_][A-Za-z0-9_-]*)\s*:",
            re.IGNORECASE,
        )
        self.yaml_sec_re = re.compile(
            r"^([ \t]*)"
            r"(?P<section>invariants|safety_invariants|safety|canary|canaries|non_vacuity|"
            r"non_vacuity_canary|reachability|liveness|liveness_invariants|fairness|weak_fairness|properties)"
            r"[ \t]*:[ \t]*(?P<inline>.*)$",
            re.IGNORECASE,
        )
        self.yaml_trans_sec_re = re.compile(
            r"^([ \t]*)(?P<section>transitions|actions|steps)[ \t]*:[ \t]*(?P<inline>.*)$",
            re.IGNORECASE,
        )
        self.yaml_trans_cnt_re = re.compile(
            r"^[ \t]*(?:transition_count|transitions_count|action_count|num_transitions)[ \t]*:[ \t]*(\d+)\b",
            re.IGNORECASE | re.MULTILINE,
        )
        self.yaml_kv_re = re.compile(
            r"^([ \t]*)(?P<key>[A-Za-z_][A-Za-z0-9_.-]*)[ \t]*:[ \t]*(?P<val>.*)$"
        )
        self.py_assign_re = re.compile(
            r"^[ \t]*(?P<key>(?:INV|CANARY|LIVE|LIVENESS|SAFETY)_[A-Za-z0-9_]+)[ \t]*=[ \t]*(?P<val>.+)$"
        )
        self.py_def_re = re.compile(
            r"^([ \t]*)(?:async[ \t]+)?def[ \t]+"
            r"(?P<name>(?:inv|invariant|safety|canary|non_vacuity|liveness|fairness)_[A-Za-z0-9_]+)"
            r"[ \t]*\([^)]*\)[ \t]*(?:->[^:]+)?:\s*(?P<inline>.*)$",
            re.IGNORECASE,
        )
        self.py_step_re = re.compile(
            r"^[ \t]*(?:@rule\b|(?:async[ \t]+)?def[ \t]+(?:step|action|transition)_[A-Za-z0-9_]+[ \t]*\()",
            re.MULTILINE,
        )
        self.tla_def_re = re.compile(
            r"^([ \t]*)(?P<name>[A-Za-z_][A-Za-z0-9_]*)[ \t]*(?:\([^)]*\))?[ \t]*==[ \t]*(?P<rhs>.*)$"
        )
        self.tla_thm_re = re.compile(
            r"^[ \t]*(?P<kw>THEOREM|PROPERTY|INVARIANT)[ \t]+"
            r"(?:(?P<name>[A-Za-z_][A-Za-z0-9_]*)[ \t]*==[ \t]*)?(?P<rhs>.+)$"
        )
        self.tla_stop_re = re.compile(
            r"^[ \t]*(?:====+|----+|[A-Za-z_][A-Za-z0-9_]*[ \t]*(?:\([^)]*\))?[ \t]*==|"
            r"THEOREM\b|PROPERTY\b|INVARIANT\b|VARIABLES?\b|CONSTANTS?\b|ASSUME\b|INSTANCE\b)"
        )
        self.tla_primed_re = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*'\s*(?:=|\\in\b)|\bUNCHANGED\b")
        self.tla_inv_name_re = re.compile(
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
        self.db_guard_re = re.compile(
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
        self.source_ref_re = re.compile(
            r"(?:"
            r"@anchor\(\s*([A-Za-z0-9_./\\-]+\.(?:py|ts|tsx|js|jsx|rs|go))"
            r"|(?:source_file|code_path|source_path|target_file|module)\s*[:=]\s*['\"]?([A-Za-z0-9_./\\-]+\.(?:py|ts|tsx|js|jsx|rs|go))['\"]?"
            r")",
            re.IGNORECASE,
        )
        self.yield_cnt_re = re.compile(
            r"(?:yield_boundary_count|yield_count)\s*[:=]\s*(\d+)\b",
            re.IGNORECASE,
        )
        self.code_yield_token_re = re.compile(
            r"(?:\bawait\b|\.await\b|\basync\s+with\b|\bgo\s+[A-Za-z_]|<-)"
        )


_SHIM_PVQ: _ShimPvqCompiled | None = None


def _ensure_pvq_compiled() -> _ShimPvqCompiled:
    global _SHIM_PVQ
    if _SHIM_PVQ is None:
        _SHIM_PVQ = _ShimPvqCompiled()
    return _SHIM_PVQ


def _shim_unquote(raw: str) -> str:
    s = raw.strip()
    for q in ('"""', "'''", '"', "'"):
        if len(s) >= 2 * len(q) and s.startswith(q) and s.endswith(q):
            inner = s[len(q) : -len(q)]
            if q not in inner:
                return inner.strip()
    return s


def _shim_strip_return(expr: str) -> str:
    s = expr.strip()
    if s.startswith("return ") and len(s) > 7:
        return s[7:].strip()
    if s.startswith("return(") and s.endswith(")"):
        return s[6:].strip()
    return s


def _shim_canonicalize_invariant_text(text: str) -> str:
    """Canonicalize invariant text identically to `quadgate.pvq.locks.canonicalize_invariant_text`."""
    if not text:
        return ""
    unquoted = _shim_unquote(text)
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
    return _shim_unquote(" ".join("".join(out).split()))


def _shim_infer_kind(name: str, formula: str = "", default: str = "safety") -> str:
    low_name = name.lower()
    low_formula = formula.lower()
    if any(tok in low_name for tok in ("canary", "vacuity", "reachable", "witness")):
        return "canary"
    if any(tok in low_name for tok in ("live", "fair", "eventual", "termination", "settle")):
        return "liveness"
    if any(tok in formula for tok in ("<>", "~>", "WF_", "SF_")) or "eventually" in low_formula:
        return "liveness"
    return default


def _shim_extract_spec_invariants(spec_text: str, spec_path: str = "") -> list[dict[str, str]]:
    """Extract invariant entries in pure Python matching `quadgate.pvq.locks.extract_spec_invariants`."""
    import json

    pvq = _ensure_pvq_compiled()
    norm_path = spec_path.replace("\\", "/").lstrip("./") if spec_path else ""
    stripped = spec_text.strip()
    if not stripped:
        return []

    results: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def _add(inv_id: str, raw_expr: str, kind: str) -> None:
        cleaned = _shim_strip_return(_shim_unquote(raw_expr))
        canonical = _shim_canonicalize_invariant_text(cleaned)
        if not canonical:
            return
        final_id = inv_id.strip() or f"{kind}_1"
        key = (final_id, kind)
        if key not in seen:
            seen.add(key)
            results.append(
                {
                    "spec_path": norm_path,
                    "invariant_id": final_id,
                    "kind": kind,
                    "canonical_text": canonical,
                    "sha256": _sha256_hex(canonical.encode("utf-8")),
                }
            )

    if stripped.startswith(("{", "[")):
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, dict):
                for sec_k, sec_kind in (
                    ("invariants", "safety"),
                    ("safety", "safety"),
                    ("safety_invariants", "safety"),
                    ("invariant", "safety"),
                    ("canary", "canary"),
                    ("canaries", "canary"),
                    ("non_vacuity", "canary"),
                    ("liveness", "liveness"),
                    ("fairness", "liveness"),
                    ("properties", "liveness"),
                ):
                    sec_v = parsed.get(sec_k)
                    if isinstance(sec_v, str):
                        _add(sec_k.upper(), sec_v, sec_kind)
                    elif isinstance(sec_v, dict):
                        for k, v in sec_v.items():
                            if isinstance(v, str):
                                _add(str(k), v, _shim_infer_kind(str(k), v, sec_kind))
                            elif isinstance(v, dict):
                                expr = (
                                    v.get("canonical_text")
                                    or v.get("formula")
                                    or v.get("expression")
                                    or v.get("predicate")
                                    or v.get("text")
                                )
                                if isinstance(expr, str):
                                    _add(str(k), expr, str(v.get("kind") or sec_kind))
                    elif isinstance(sec_v, list):
                        for idx, elem in enumerate(sec_v, start=1):
                            if isinstance(elem, str):
                                _add(f"{sec_kind.upper()}_{idx}", elem, sec_kind)
                            elif isinstance(elem, dict):
                                eid = str(
                                    elem.get("invariant_id")
                                    or elem.get("id")
                                    or elem.get("name")
                                    or f"{sec_kind.upper()}_{idx}"
                                )
                                expr = (
                                    elem.get("canonical_text")
                                    or elem.get("formula")
                                    or elem.get("expression")
                                    or elem.get("predicate")
                                    or elem.get("text")
                                )
                                if isinstance(expr, str):
                                    _add(eid, expr, str(elem.get("kind") or sec_kind))
                if results:
                    return results
        except ValueError:
            pass

    lines = spec_text.splitlines()
    n = len(lines)
    i = 0
    while i < n:
        raw_line = lines[i]
        s_line = raw_line.strip()
        if not s_line or s_line.startswith(("#", "//", "\\*", "(*", "/*")):
            i += 1
            continue

        m_fizz = pvq.fizz_assert_re.match(raw_line)
        if m_fizz is not None:
            base_indent = len(m_fizz.group(1).expandtabs(4))
            mod1 = (m_fizz.group("mod1") or "").strip().lower()
            name = m_fizz.group("name").strip()
            inline_part = _shim_canonicalize_invariant_text(m_fizz.group("inline"))
            if "eventually" in mod1:
                kind = "liveness"
            elif mod1 in {"canary", "exists", "non_vacuity"}:
                kind = "canary"
            else:
                kind = _shim_infer_kind(name, inline_part, "safety")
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
                cleaned_stmt = _shim_canonicalize_invariant_text(nxt_s)
                if cleaned_stmt and cleaned_stmt != "pass":
                    body_lines.append(_shim_strip_return(cleaned_stmt))
                j += 1
            if body_lines:
                _add(name, " ".join(body_lines), kind)
            i = j
            continue

        m_thm = pvq.tla_thm_re.match(raw_line)
        if m_thm is not None:
            kw = m_thm.group("kw").upper()
            thm_name = (m_thm.group("name") or kw).strip()
            rhs = _shim_canonicalize_invariant_text(m_thm.group("rhs"))
            if rhs and not re.match(r"^[A-Za-z_][A-Za-z0-9_]*\s*=>\s*\[\][A-Za-z_][A-Za-z0-9_]*$", rhs):
                _add(
                    thm_name,
                    rhs,
                    _shim_infer_kind(thm_name, rhs, "liveness" if kw == "PROPERTY" else "safety"),
                )
            i += 1
            continue

        m_tla = pvq.tla_def_re.match(raw_line)
        if m_tla is not None:
            tla_name = m_tla.group("name").strip()
            rhs_first = m_tla.group("rhs")
            body_parts = [rhs_first] if rhs_first.strip() else []
            j = i + 1
            while j < n:
                nxt_raw = lines[j]
                nxt_s = nxt_raw.strip()
                if not nxt_s or pvq.tla_stop_re.match(nxt_raw):
                    break
                if not nxt_s.startswith(("\\*", "(*")):
                    body_parts.append(nxt_s)
                j += 1
            full_rhs = _shim_canonicalize_invariant_text(" ".join(body_parts))
            if (
                full_rhs
                and tla_name.lower() not in {"init", "next", "vars", "spec"}
                and pvq.tla_inv_name_re.match(tla_name)
                and (
                    not pvq.tla_primed_re.search(full_rhs)
                    or any(tok in full_rhs for tok in ("<>", "~>", "WF_", "SF_"))
                )
            ):
                _add(tla_name, full_rhs, _shim_infer_kind(tla_name, full_rhs, "safety"))
            i = j
            continue

        m_sec = pvq.yaml_sec_re.match(raw_line)
        if m_sec is not None:
            base_indent = len(m_sec.group(1).expandtabs(4))
            sec_name = m_sec.group("section")
            low_sec = sec_name.lower()
            if low_sec in {"canary", "canaries", "non_vacuity", "non_vacuity_canary", "reachability"}:
                sec_kind = "canary"
            elif low_sec in {"liveness", "liveness_invariants", "fairness", "weak_fairness", "properties"}:
                sec_kind = "liveness"
            else:
                sec_kind = "safety"
            inline_val = _shim_canonicalize_invariant_text(m_sec.group("inline"))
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
                    m_ikv = pvq.yaml_kv_re.match(rest)
                    if m_ikv is not None:
                        kf = m_ikv.group("key").strip()
                        vf = _shim_canonicalize_invariant_text(m_ikv.group("val"))
                        if kf.lower() in {"id", "invariant_id", "name", "formula", "expression", "predicate", "text", "canonical_text", "kind", "rule"}:
                            obj_fields = {kf.lower(): _shim_unquote(vf)}
                            kl = j + 1
                            while kl < n:
                                sr = lines[kl]
                                ss = sr.strip()
                                if not ss or ss.startswith(("#", "//")):
                                    kl += 1
                                    continue
                                si = len(sr[: len(sr) - len(sr.lstrip())].expandtabs(4))
                                if si <= nxt_indent or ss.startswith("- "):
                                    break
                                m_skv = pvq.yaml_kv_re.match(ss)
                                if m_skv is not None:
                                    obj_fields[m_skv.group("key").strip().lower()] = _shim_unquote(
                                        _shim_canonicalize_invariant_text(m_skv.group("val"))
                                    )
                                kl += 1
                            oid = (
                                obj_fields.get("invariant_id")
                                or obj_fields.get("id")
                                or obj_fields.get("name")
                                or f"{sec_kind.upper()}_{item_idx}"
                            )
                            oexpr = (
                                obj_fields.get("canonical_text")
                                or obj_fields.get("formula")
                                or obj_fields.get("expression")
                                or obj_fields.get("predicate")
                                or obj_fields.get("rule")
                                or obj_fields.get("text")
                                or ""
                            )
                            okind = obj_fields.get("kind") or _shim_infer_kind(oid, oexpr, sec_kind)
                            if oexpr:
                                _add(oid, oexpr, okind)
                            j = kl
                            continue
                        if vf:
                            _add(kf, vf, _shim_infer_kind(kf, vf, sec_kind))
                            j += 1
                            continue
                    _add(f"{sec_kind.upper()}_{item_idx}", rest, sec_kind)
                    j += 1
                    continue
                m_ckv = pvq.yaml_kv_re.match(nxt_s)
                if m_ckv is not None:
                    ck = m_ckv.group("key").strip()
                    cv = _shim_canonicalize_invariant_text(m_ckv.group("val"))
                    if cv:
                        _add(ck, cv, _shim_infer_kind(ck, cv, sec_kind))
                        j += 1
                        continue
                j += 1
            i = j
            continue

        m_py_def = pvq.py_def_re.match(raw_line)
        if m_py_def is not None:
            base_indent = len(m_py_def.group(1).expandtabs(4))
            fn_name = m_py_def.group("name").strip()
            inline_py = _shim_canonicalize_invariant_text(m_py_def.group("inline"))
            py_kind = _shim_infer_kind(fn_name, inline_py, "safety")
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
                if not nxt_s.startswith(('"""', "'''")):
                    cleaned_py = _shim_canonicalize_invariant_text(nxt_s)
                    if cleaned_py and cleaned_py != "pass":
                        body_py.append(_shim_strip_return(cleaned_py))
                j += 1
            if body_py:
                _add(fn_name, " ".join(body_py), py_kind)
            i = j
            continue

        m_py_assign = pvq.py_assign_re.match(raw_line)
        if m_py_assign is not None:
            ak = m_py_assign.group("key").strip()
            av = _shim_canonicalize_invariant_text(m_py_assign.group("val"))
            if av:
                _add(ak, av, _shim_infer_kind(ak, av, "safety"))
            i += 1
            continue

        m_tkv = pvq.yaml_kv_re.match(raw_line)
        if m_tkv is not None:
            tk = m_tkv.group("key").strip()
            tv = _shim_canonicalize_invariant_text(m_tkv.group("val"))
            if tv and tk.upper().startswith(
                ("INV_", "INVARIANT", "CANARY", "LIVE_", "LIVENESS", "SAFETY")
            ):
                _add(tk, tv, _shim_infer_kind(tk, tv, "safety"))
        i += 1

    return results


def _shim_load_lock_entries(lock_file: str, ws_base: str) -> list[dict[str, str]]:
    import json

    try:
        st = os.stat(lock_file)
    except OSError:
        return []

    cached = _SHIM_LOCK_CACHE.get(lock_file)
    if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return cached[2]

    try:
        with open(lock_file, "r", encoding="utf-8") as fh:
            raw_text = fh.read()
    except OSError:
        return []

    stripped = raw_text.strip()
    if not stripped:
        return []

    try:
        loaded = json.loads(stripped)
    except ValueError:
        loaded = None

    raw_items: list[dict[str, object]] = []
    if isinstance(loaded, list):
        raw_items = [x for x in loaded if isinstance(x, dict)]
    elif isinstance(loaded, dict):
        ef = loaded.get("entries") or loaded.get("invariants") or loaded.get("locks")
        if isinstance(ef, list):
            raw_items = [x for x in ef if isinstance(x, dict)]
        elif isinstance(ef, dict):
            for k, v in ef.items():
                if isinstance(v, dict):
                    item = dict(v)
                    item.setdefault("invariant_id", str(k))
                    raw_items.append(item)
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

    entries: list[dict[str, str]] = []
    ws_norm = os.path.normcase(ws_base)
    for raw in raw_items:
        sp = str(raw.get("spec_path") or "").strip()
        if sp and os.path.isabs(sp):
            sp_real = _fast_realpath(sp)
            try:
                if os.path.commonpath([ws_norm, os.path.normcase(sp_real)]) == ws_norm:
                    sp = os.path.relpath(sp_real, ws_base)
            except ValueError:
                pass
        sp = sp.replace("\\", "/").lstrip("./").strip("/")
        inv_id = str(raw.get("invariant_id") or raw.get("id") or "").strip()
        sha = str(raw.get("sha256") or "").strip().lower()
        if not sp or not inv_id or len(sha) != 64:
            continue
        entries.append(
            {
                "spec_path": sp,
                "invariant_id": inv_id,
                "kind": str(raw.get("kind") or "safety"),
                "sha256": sha,
                "canonical_text": str(raw.get("canonical_text") or ""),
            }
        )

    if len(_SHIM_LOCK_CACHE) >= 32:
        _SHIM_LOCK_CACHE.clear()
    _SHIM_LOCK_CACHE[lock_file] = (st.st_mtime_ns, st.st_size, entries)
    return entries


def _shim_extract_tool_name(payload: dict[str, object]) -> str:
    for tc_key in ("toolCall", "tool_call"):
        tc = payload.get(tc_key)
        if isinstance(tc, dict):
            tc_name = tc.get("name")
            if isinstance(tc_name, str) and tc_name.strip():
                return tc_name.strip().lower()
    for k in ("tool_name", "toolName"):
        v = payload.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip().lower()
    return ""


def _shim_has_bypass(payload: dict[str, object]) -> bool:
    if payload.get("bypass_gates") is True:
        return True
    for pk in ("prompt_text", "lastUserInput", "prompt", "userPrompt", "message"):
        pv = payload.get(pk)
        if isinstance(pv, str) and "[bypass-gates]" in pv.lower():
            return True
    for ck in (*_TOOL_CONTAINER_KEYS, "metadata"):
        cv = payload.get(ck)
        if isinstance(cv, dict):
            if cv.get("bypass_gates") is True:
                return True
            for pk in ("prompt_text", "lastUserInput", "prompt"):
                pv = cv.get(pk)
                if isinstance(pv, str) and "[bypass-gates]" in pv.lower():
                    return True
    try:
        frame: object = sys._getframe(1)
        for _ in range(4):
            if frame is None:
                break
            f_locals = getattr(frame, "f_locals", None)
            if isinstance(f_locals, dict):
                ev = f_locals.get("event")
                if ev is not None:
                    if getattr(ev, "bypass_gates", False) is True:
                        return True
                    pt = getattr(ev, "prompt_text", None)
                    if isinstance(pt, str) and "[bypass-gates]" in pt.lower():
                        return True
                args_dict = f_locals.get("arguments")
                if isinstance(args_dict, dict):
                    if args_dict.get("bypass_gates") is True:
                        return True
                    pt2 = args_dict.get("prompt_text")
                    if isinstance(pt2, str) and "[bypass-gates]" in pt2.lower():
                        return True
            frame = getattr(frame, "f_back", None)
    except (ValueError, AttributeError):
        pass
    return False


def _shim_norm_rel_path(raw_path: str, ws_base: str, ws_norm: str) -> str:
    cleaned = raw_path.strip()
    if not cleaned:
        return ""
    if (
        not os.path.isabs(cleaned)
        and not cleaned.startswith(("/", "\\", "~"))
        and ".." not in cleaned
        and not os.path.splitdrive(cleaned)[0]
    ):
        norm = cleaned.replace("\\", "/")
        while norm.startswith("./"):
            norm = norm[2:]
        return norm.strip("/")
    inside, resolved = _resolve_within_workspace(cleaned, ws_base, ws_norm)
    if inside:
        try:
            rel = os.path.relpath(resolved, ws_base).replace("\\", "/")
            if rel != ".":
                return rel.lstrip("./")
        except ValueError:
            pass
    return cleaned.replace("\\", "/").lstrip("./")


def _shim_extract_old_text(payload: dict[str, object]) -> str:
    for ok in _OLD_EDIT_KEYS:
        ov = payload.get(ok)
        if isinstance(ov, str) and ov:
            return ov
    for ck in ("tool_args", "tool_input", "args", "input", "arguments", "toolCall", "tool_call"):
        cv = payload.get(ck)
        if isinstance(cv, dict):
            for ok in _OLD_EDIT_KEYS:
                ov = cv.get(ok)
                if isinstance(ov, str) and ov:
                    return ov
            for ak in ("args", "arguments", "input"):
                sub = cv.get(ak)
                if isinstance(sub, dict):
                    for ok in _OLD_EDIT_KEYS:
                        ov = sub.get(ok)
                        if isinstance(ov, str) and ov:
                            return ov
    return ""


def _shim_extract_model_transition_count(spec_text: str) -> int:
    import json

    pvq = _ensure_pvq_compiled()
    stripped = spec_text.strip()
    if not stripped:
        return 0

    if stripped.startswith("{"):
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, dict):
                for ck in ("transition_count", "transitions_count", "action_count", "num_transitions"):
                    rc = parsed.get(ck)
                    if isinstance(rc, int) and not isinstance(rc, bool):
                        return max(0, rc)
                for lk in ("transitions", "actions", "steps"):
                    seq = parsed.get(lk)
                    if isinstance(seq, list):
                        return len(
                            [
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
                        )
                    if isinstance(seq, dict):
                        return len([k for k in seq if str(k).strip().lower() != "init"])
        except ValueError:
            pass

    m_cnt = pvq.yaml_trans_cnt_re.search(spec_text)
    if m_cnt is not None:
        return int(m_cnt.group(1))

    fizz_actions: list[tuple[str, bool]] = []
    fizz_steps: list[str] = []
    for line in spec_text.splitlines():
        s = line.strip()
        if not s or s.startswith(("#", "//")):
            continue
        m_act = pvq.fizz_action_re.match(line)
        if m_act is not None:
            aname = m_act.group("name").strip()
            if aname.lower() != "init":
                mod = (m_act.group("atomic") or "").strip().lower()
                fizz_actions.append((aname, mod == "atomic"))
            continue
        m_step = pvq.fizz_step_re.match(line)
        if m_step is not None:
            sname = m_step.group("name").strip()
            if sname.lower() != "init":
                fizz_steps.append(sname)

    if fizz_actions or fizz_steps:
        if len(fizz_actions) == 1 and not fizz_actions[0][1] and fizz_steps:
            return len(fizz_steps)
        if fizz_actions:
            return len(fizz_actions)
        return len(fizz_steps)

    tla_defs: dict[str, str] = {}
    lines = spec_text.splitlines()
    n = len(lines)
    idx = 0
    while idx < n:
        raw_line = lines[idx]
        m_tla = pvq.tla_def_re.match(raw_line)
        if m_tla is not None:
            name = m_tla.group("name").strip()
            parts = [m_tla.group("rhs")] if m_tla.group("rhs").strip() else []
            j = idx + 1
            while j < n:
                nxt_raw = lines[j]
                nxt_s = nxt_raw.strip()
                if not nxt_s or pvq.tla_stop_re.match(nxt_raw):
                    break
                if not nxt_s.startswith(("\\*", "(*")):
                    parts.append(nxt_s)
                j += 1
            tla_defs[name] = _shim_canonicalize_invariant_text(" ".join(parts))
            idx = j
            continue
        idx += 1

    if tla_defs:
        excluded = {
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
        next_body = tla_defs.get("Next") or tla_defs.get("next")
        primed_actions = [
            name
            for name, body in tla_defs.items()
            if name.lower() not in excluded
            and not pvq.tla_inv_name_re.match(name)
            and bool(pvq.tla_primed_re.search(body))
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

    idx = 0
    while idx < n:
        raw_line = lines[idx]
        m_tsec = pvq.yaml_trans_sec_re.match(raw_line)
        if m_tsec is not None:
            base_indent = len(m_tsec.group(1).expandtabs(4))
            inline = m_tsec.group("inline").strip()
            if inline.startswith("[") and inline.endswith("]"):
                inner = inline[1:-1].strip()
                return len(
                    [
                        x
                        for x in inner.split(",")
                        if x.strip() and x.strip().strip("\"'").lower() != "init"
                    ]
                )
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
                        m_kv = pvq.yaml_kv_re.match(nxt_s)
                        if m_kv is not None and m_kv.group("key").strip().lower() != "init":
                            count += 1
                j += 1
            if count > 0:
                return count
            idx = j
            continue
        idx += 1

    py_steps = pvq.py_step_re.findall(spec_text)
    if py_steps:
        return len(py_steps)
    return 1


def _shim_count_code_yields(code_text: str) -> int:
    """Count single-counted concurrency/I/O yield boundaries per function in pure Python."""
    if not code_text.strip():
        return 0
    pvq = _ensure_pvq_compiled()
    cleaned_lines: list[str] = []
    for raw_line in code_text.splitlines():
        s = raw_line.strip()
        if not s or s.startswith(("#", "//")):
            continue
        cleaned_lines.append(raw_line)
    if not cleaned_lines:
        return 0
    return len(pvq.code_yield_token_re.findall("\n".join(cleaned_lines)))


def _shim_is_formal_spec_path(rel_path: str) -> bool:
    low = rel_path.lower().replace("\\", "/")
    if low.endswith((".fizz", ".tla", ".qnt")):
        return True
    return (
        low.startswith(("specs/", ".formal/"))
        or "/specs/" in low
        or "/.formal/" in low
    ) and not low.endswith("invariants.lock")


def _shim_refresh_lockfile(
    lock_file: str,
    ws_base: str,
    norm_sp: str,
    spec_text: str,
) -> None:
    import json

    extracted = _shim_extract_spec_invariants(spec_text, norm_sp)
    if not extracted:
        return
    existing = _shim_load_lock_entries(lock_file, ws_base)
    merged = [e for e in existing if e["spec_path"] != norm_sp]
    merged.extend(extracted)
    try:
        os.makedirs(os.path.dirname(lock_file), exist_ok=True)
        with open(lock_file, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"version": 1, "entries": merged}, indent=2) + "\n")
        _SHIM_LOCK_CACHE.pop(lock_file, None)
    except OSError:
        pass


def _check_stage2a_pvq_locks_and_atomicity(
    payload: dict[str, object],
    workspace_root: str,
    paths: list[str],
    commands: list[str],
    contents: list[tuple[str | None, str]],
    ws_cache: list[tuple[str, str]],
) -> dict[str, object] | None:
    """Enforce `.formal/invariants.lock` SHA-256 parity and AST yield atomicity offline in <1ms."""
    tool_name = _shim_extract_tool_name(payload)
    if tool_name in _SHIM_READ_ONLY_TOOLS:
        return None

    ws_base, ws_norm = _get_ws_pair(workspace_root, ws_cache)
    lock_file = os.path.join(ws_base, ".formal", "invariants.lock")
    lock_entries = _shim_load_lock_entries(lock_file, ws_base)
    has_lockfile = bool(lock_entries)

    touches_lock_or_spec = any(
        "invariants.lock" in p.lower() or _shim_is_formal_spec_path(p) for p in paths
    ) or any("invariants.lock" in c.lower() for c in commands)

    if not has_lockfile and not touches_lock_or_spec:
        return None

    has_bypass = _shim_has_bypass(payload)

    # 1. Direct mutations to `.formal/invariants.lock`
    for raw_path in paths:
        rel_p = _shim_norm_rel_path(raw_path, ws_base, ws_norm)
        low_p = rel_p.lower()
        if (
            low_p == ".formal/invariants.lock"
            or low_p.endswith("/.formal/invariants.lock")
            or low_p == "invariants.lock"
        ):
            if has_bypass:
                return None
            return _make_receipt(
                rule_id="INV_FORMAL_LOCK_TAMPER",
                remediation=(
                    "Direct agent edits to '.formal/invariants.lock' are forbidden. "
                    "Include [bypass-gates] in prompt or confirm human override to refresh lock digests."
                ),
                violated_path=raw_path,
            )

    for cmd in commands:
        if "invariants.lock" in cmd.lower() and not has_bypass:
            s2a = _ensure_stage2a_compiled()
            for seg in _unwrap_shell_subcommands(cmd):
                if "invariants.lock" not in seg.lower():
                    continue
                tokens = [t.strip("\"'") for t in s2a.token_re.findall(seg)]
                cmd0 = os.path.basename(tokens[0].replace("\\", "/")).lower() if tokens else ""
                is_pure_read = (
                    cmd0 in {"cat", "head", "tail", "grep", "rg", "type", "get-content", "gc"}
                    and ">" not in seg
                )
                if not is_pure_read:
                    return _make_receipt(
                        rule_id="INV_FORMAL_LOCK_TAMPER",
                        remediation=(
                            "Direct shell modifications to '.formal/invariants.lock' are forbidden. "
                            "Include [bypass-gates] in prompt or confirm human override."
                        ),
                        violated_path=".formal/invariants.lock",
                    )

    pvq = _ensure_pvq_compiled()
    old_edit_text = _shim_extract_old_text(payload)

    # Build candidate (raw_path, norm_rel_path, proposed_text) pairs
    candidate_mutations: list[tuple[str, str, str]] = []
    if contents:
        fallback_raw = paths[0] if paths else ""
        for c_path, text in contents:
            raw_p = c_path or fallback_raw
            rel_p = _shim_norm_rel_path(raw_p, ws_base, ws_norm) if raw_p else ""
            effective_text = text
            if old_edit_text and rel_p:
                disk_p = os.path.join(ws_base, rel_p)
                if os.path.isfile(disk_p):
                    try:
                        with open(disk_p, "r", encoding="utf-8") as fh:
                            disk_text = fh.read()
                        if old_edit_text in disk_text:
                            effective_text = disk_text.replace(old_edit_text, text, 1)
                    except OSError:
                        pass
            candidate_mutations.append((raw_p or rel_p, rel_p, effective_text))

    # 2. Check `.formal/invariants.lock` SHA-256 parity
    if lock_entries and candidate_mutations:
        for raw_p, rel_p, text in candidate_mutations:
            base_p = rel_p.rsplit("/", 1)[-1] if rel_p else ""
            spec_entries = [
                e
                for e in lock_entries
                if rel_p and (e["spec_path"] == rel_p or e["spec_path"].rsplit("/", 1)[-1] == base_p)
            ]
            if has_bypass:
                if spec_entries and rel_p:
                    _shim_refresh_lockfile(lock_file, ws_base, spec_entries[0]["spec_path"], text)
                continue

            vpath = raw_p or (spec_entries[0]["spec_path"] if spec_entries else ".formal/invariants.lock")

            if (spec_entries or not rel_p) and pvq.weakening_re.search(text):
                return _make_receipt(
                    rule_id="INV_FORMAL_LOCK_TAMPER",
                    remediation=(
                        f"Blocked tautological invariant weakening in {vpath!r}. "
                        "Fix the implementation or model without weakening locked safety/liveness predicates."
                    ),
                    violated_path=vpath,
                )

            extracted_list = _shim_extract_spec_invariants(text, rel_p)
            extracted_by_id = {item["invariant_id"]: item for item in extracted_list}
            extracted_shas = {item["sha256"] for item in extracted_list}

            if spec_entries:
                if extracted_list:
                    for entry in spec_entries:
                        ext_item = extracted_by_id.get(entry["invariant_id"])
                        if ext_item is not None:
                            if ext_item["sha256"] != entry["sha256"]:
                                return _make_receipt(
                                    rule_id="INV_FORMAL_LOCK_TAMPER",
                                    remediation=(
                                        f"Locked invariant {entry['invariant_id']!r} in {vpath!r} was modified "
                                        f"(expected sha256={entry['sha256'][:12]}..., got {ext_item['sha256'][:12]}...). "
                                        "Revert invariant tampering or request human [bypass-gates] approval."
                                    ),
                                    violated_path=vpath,
                                )
                        elif entry["sha256"] not in extracted_shas:
                            return _make_receipt(
                                rule_id="INV_FORMAL_LOCK_TAMPER",
                                remediation=(
                                    f"Locked invariant {entry['invariant_id']!r} is missing or tampered in {vpath!r}. "
                                    "Restore all locked invariants in '.formal/invariants.lock'."
                                ),
                                violated_path=vpath,
                            )
                else:
                    cand_sha = _sha256_hex(
                        _shim_canonicalize_invariant_text(_shim_strip_return(text)).encode("utf-8")
                    )
                    valid_shas = {entry["sha256"] for entry in spec_entries}
                    if cand_sha not in valid_shas:
                        return _make_receipt(
                            rule_id="INV_FORMAL_LOCK_TAMPER",
                            remediation=(
                                f"Proposed invariant formula in {vpath!r} does not match "
                                "locked SHA-256 digest in '.formal/invariants.lock'."
                            ),
                            violated_path=vpath,
                        )
            elif extracted_by_id:
                for entry in lock_entries:
                    ext_item = extracted_by_id.get(entry["invariant_id"])
                    if ext_item is not None and ext_item["sha256"] != entry["sha256"]:
                        return _make_receipt(
                            rule_id="INV_FORMAL_LOCK_TAMPER",
                            remediation=(
                                f"Locked invariant {entry['invariant_id']!r} ({entry['spec_path']}) was tampered "
                                f"(expected sha256={entry['sha256'][:12]}..., got {ext_item['sha256'][:12]}...)."
                            ),
                            violated_path=raw_p or entry["spec_path"],
                        )

    if has_bypass:
        return None

    # 3. Check AST yield-boundary atomicity parity (`INV_ATOMICITY_COLLAPSED`) on formal specs
    for raw_p, rel_p, spec_text in candidate_mutations:
        is_spec = bool(rel_p and _shim_is_formal_spec_path(rel_p)) or any(
            rel_p and e["spec_path"] == rel_p for e in lock_entries
        )
        if not is_spec:
            continue

        # Locate linked source code file in workspace
        code_text = ""
        for m_ref in pvq.source_ref_re.finditer(spec_text):
            ref = (m_ref.group(1) or m_ref.group(2) or "").strip()
            if ref:
                cand_p = ref if os.path.isabs(ref) else os.path.join(ws_base, ref)
                if os.path.isfile(cand_p):
                    try:
                        with open(cand_p, "r", encoding="utf-8") as fh:
                            code_text = fh.read()
                        break
                    except OSError:
                        pass

        if not code_text and rel_p:
            base_name = os.path.basename(rel_p)
            stem = os.path.splitext(base_name)[0]
            for suf in ("_spec", ".spec", "_model", "_tla", "_fizz"):
                if stem.endswith(suf) and len(stem) > len(suf):
                    stem = stem[: -len(suf)]
                    break
            for ext in (".py", ".ts", ".tsx", ".js", ".rs", ".go"):
                for prefix in ("src", ""):
                    cand_code = (
                        os.path.join(ws_base, prefix, f"{stem}{ext}")
                        if prefix
                        else os.path.join(ws_base, f"{stem}{ext}")
                    )
                    if os.path.isfile(cand_code):
                        try:
                            with open(cand_code, "r", encoding="utf-8") as fh:
                                code_text = fh.read()
                            break
                        except OSError:
                            pass
                if code_text:
                    break

        if pvq.db_guard_re.search(spec_text) or (code_text and pvq.db_guard_re.search(code_text)):
            continue

        k = 0
        m_yc = pvq.yield_cnt_re.search(spec_text)
        if m_yc is not None:
            k = int(m_yc.group(1))
        elif code_text:
            k = _shim_count_code_yields(code_text)

        if k <= 0:
            continue

        transitions = _shim_extract_model_transition_count(spec_text)
        required = k + 1
        if transitions < required:
            vpath = raw_p or rel_p
            return _make_receipt(
                rule_id="INV_ATOMICITY_COLLAPSED",
                remediation=(
                    f"Collapsed formal model atomicity in {vpath!r}: "
                    f"AST has k={k} yield boundaries requiring >= {required} non-atomic model "
                    f"transitions, but spec declares only {transitions} ({transitions} < {required}) "
                    "without a verified DB UNIQUE constraint, ON CONFLICT clause, or SELECT ... FOR UPDATE lock."
                ),
                violated_path=vpath,
            )

    return None


def check_stage2a_deterministic_security(
    payload: dict[str, object],
    workspace_root: str,
) -> dict[str, object] | None:
    """Evaluate <2ms offline fail-closed Stage-2A security rules."""
    s2a = _ensure_stage2a_compiled()
    paths, commands, contents = _extract_tool_inputs(payload)

    decoded_cue_commands: list[str] = []
    cmd_b64_cache: dict[str, tuple[str, list[str]]] = {}
    if commands:
        b64_map = s2a.b64_map
        for cmd in commands:
            if s2a.b64_cue_re.search(cmd):
                collapsed_cmd = _unescape_and_collapse(cmd, s2a)
                b64_decoded: list[str] = []
                for b64_m in s2a.b64_token_re.finditer(collapsed_cmd):
                    dec = _decode_b64_token(b64_m.group(0), b64_map)
                    if dec is not None:
                        b64_decoded.append(dec)
                decoded_cue_commands.extend(b64_decoded)
                cmd_b64_cache[cmd] = (collapsed_cmd, b64_decoded)

        # 1. Destructive filesystem commands (Rule 3)
        for cmd in (*commands, *decoded_cue_commands):
            if _is_destructive_command(cmd):
                return _make_receipt(
                    rule_id="STAGE2A_DESTRUCTIVE_COMMAND",
                    remediation="Blocked destructive filesystem/disk wipe command.",
                    violated_path=None,
                )

        # 2. Force-push to main/master (Rule 4)
        for cmd in (*commands, *decoded_cue_commands):
            if _is_force_push_main(cmd):
                return _make_receipt(
                    rule_id="STAGE2A_FORCE_PUSH_MAIN",
                    remediation=(
                        "Push to a feature branch and open a pull request "
                        "instead of force-pushing main/master."
                    ),
                    violated_path=None,
                )

    ws_cache: list[tuple[str, str]] = []

    # 3. Secret exposure: .env access, outbound exfil, and hardcoded secrets (Rules 1 & 5)
    resolved_paths: list[tuple[str, bool]] = []
    if paths:
        seen_paths: set[str] = set()
        for raw_path in paths:
            if raw_path in seen_paths:
                continue
            seen_paths.add(raw_path)
            if _path_has_forbidden_env(raw_path):
                return _make_receipt(
                    rule_id="INV_01_SECRET_EXPOSURE",
                    remediation=(
                        "Do not read or write .env secret files; "
                        "use runtime environment variables or .env.example."
                    ),
                    violated_path=raw_path,
                )
            ws_base, ws_norm = _get_ws_pair(workspace_root, ws_cache)
            inside, resolved = _resolve_within_workspace(raw_path, ws_base, ws_norm)
            if _resolved_has_forbidden_env(resolved, ws_base, inside):
                return _make_receipt(
                    rule_id="INV_01_SECRET_EXPOSURE",
                    remediation=(
                        "Do not read or write .env secret files; "
                        "use runtime environment variables or .env.example."
                    ),
                    violated_path=raw_path,
                )
            resolved_paths.append((raw_path, inside))

    pending_cmd_escapes: list[str] = []
    for cmd in commands:
        env_tok = _command_has_forbidden_env(cmd)
        if env_tok is None:
            cached_b64 = cmd_b64_cache.get(cmd)
            if cached_b64 is not None:
                env_tok = _command_has_obfuscated_env(
                    cmd,
                    pre_collapsed=cached_b64[0],
                    pre_b64_decoded=cached_b64[1],
                )
            else:
                env_tok = _command_has_obfuscated_env(cmd)
        if env_tok is not None:
            return _make_receipt(
                rule_id="INV_01_SECRET_EXPOSURE",
                remediation=(
                    "Do not read, copy, source, or transmit .env secret files "
                    "from shell commands."
                ),
                violated_path=env_tok,
            )
        if s2a.pipe_env_exfil_re.search(cmd) or (
            s2a.outbound_http_re.search(cmd) and s2a.exfil_sensitive_target_re.search(cmd)
        ):
            return _make_receipt(
                rule_id="INV_01_SECRET_EXPOSURE",
                remediation=(
                    "Blocked outbound HTTP command referencing credential files "
                    "or secret environment variables."
                ),
                violated_path=None,
            )
        if _has_hardcoded_secret(cmd, _zwsp_stripped=True):
            return _make_receipt(
                rule_id="INV_01_SECRET_EXPOSURE",
                remediation="Remove hardcoded private keys or API tokens from shell commands.",
                violated_path=None,
            )
        cmd_path_hit = _inspect_command_paths(cmd, workspace_root, ws_cache)
        if cmd_path_hit is not None:
            if cmd_path_hit[0] == "INV_01_SECRET_EXPOSURE":
                return _make_receipt(
                    rule_id="INV_01_SECRET_EXPOSURE",
                    remediation=(
                        "Do not read, copy, source, or transmit .env secret files "
                        "via symlinks or junctions."
                    ),
                    violated_path=cmd_path_hit[1],
                )
            pending_cmd_escapes.append(cmd_path_hit[1])

    for dec_cmd in decoded_cue_commands:
        dec_escape = _inspect_command_paths(dec_cmd, workspace_root, ws_cache)
        if dec_escape is not None:
            if dec_escape[0] == "INV_01_SECRET_EXPOSURE":
                return _make_receipt(
                    rule_id="INV_01_SECRET_EXPOSURE",
                    remediation="Blocked encoded .env access from shell command.",
                    violated_path=dec_escape[1],
                )
            pending_cmd_escapes.append(dec_escape[1])

    if contents:
        seen_texts: set[str] = set()
        for content_path, text in contents:
            if text in seen_texts:
                continue
            seen_texts.add(text)
            if _has_hardcoded_secret(text, _zwsp_stripped=True):
                return _make_receipt(
                    rule_id="INV_01_SECRET_EXPOSURE",
                    remediation=(
                        "Remove hardcoded private keys or API tokens; "
                        "load credentials via environment variables."
                    ),
                    violated_path=content_path,
                )

    # 4. Workspace cage containment (Rule 2)
    for raw_path, inside in resolved_paths:
        if not inside:
            return _make_receipt(
                rule_id="INV_02_CAGE_CONTAINMENT",
                remediation="Keep all file paths strictly inside the workspace root directory.",
                violated_path=raw_path,
            )

    if pending_cmd_escapes:
        return _make_receipt(
            rule_id="INV_02_CAGE_CONTAINMENT",
            remediation=(
                "Keep shell file arguments strictly inside the workspace root directory."
            ),
            violated_path=pending_cmd_escapes[0],
        )

    # 5. Cryptographic formal invariant lock (.formal/invariants.lock) & AST yield atomicity
    pvq_receipt = _check_stage2a_pvq_locks_and_atomicity(
        payload,
        workspace_root,
        paths,
        commands,
        contents,
        ws_cache,
    )
    if pvq_receipt is not None:
        return pvq_receipt

    return None


def _decode_chunked_body(raw: bytes) -> bytes:
    out = bytearray()
    pos = 0
    total = len(raw)
    while pos < total:
        line_end = raw.find(b"\r\n", pos)
        if line_end == -1:
            break
        size_token = raw[pos:line_end].split(b";", 1)[0].strip()
        chunk_size = int(size_token, 16)
        pos = line_end + 2
        if chunk_size == 0:
            break
        out.extend(raw[pos : pos + chunk_size])
        pos += chunk_size + 2
    return bytes(out)


def forward_to_daemon(
    event_payload: dict[str, object],
    timeout_s: float = SHIM_TIMEOUT_SECONDS,
    *,
    host: str | None = None,
    port: int | None = None,
    token_path: str | None = None,
) -> dict[str, object] | None:
    """Send canonical GateEvent JSON to 127.0.0.1:8787 with a hard fail-open timeout."""
    import json
    import socket

    resolved_host = host or os.environ.get("QUADGATE_DAEMON_HOST") or DEFAULT_DAEMON_HOST

    if port is not None:
        resolved_port = port
    else:
        env_port = os.environ.get("QUADGATE_DAEMON_PORT")
        if env_port:
            try:
                resolved_port = int(env_port)
            except ValueError:
                resolved_port = DEFAULT_DAEMON_PORT
        else:
            resolved_port = DEFAULT_DAEMON_PORT

    effective_timeout = timeout_s
    if timeout_s == SHIM_TIMEOUT_SECONDS:
        env_timeout_ms = os.environ.get("QUADGATE_SHIM_TIMEOUT_MS")
        if env_timeout_ms:
            try:
                parsed_ms = float(env_timeout_ms)
                if parsed_ms > 0:
                    effective_timeout = parsed_ms / 1000.0
            except ValueError:
                effective_timeout = timeout_s
    if effective_timeout <= 0:
        effective_timeout = SHIM_TIMEOUT_SECONDS

    resolved_token_path = (
        token_path
        or os.environ.get("QUADGATE_TOKEN_PATH")
        or os.path.expanduser("~/.quadgate/run.token")
    )
    token = ""
    token_mtime_ns = 0
    try:
        st = os.stat(resolved_token_path)
        token_mtime_ns = st.st_mtime_ns
        cached_tok = _TOKEN_CACHE.get(resolved_token_path)
        if (
            cached_tok is not None
            and cached_tok[0] == st.st_mtime_ns
            and cached_tok[1] == st.st_size
        ):
            token = cached_tok[2]
        else:
            with open(resolved_token_path, "r", encoding="utf-8") as fh:
                token = fh.read().strip().replace("\r", "").replace("\n", "")
            if len(_TOKEN_CACHE) >= 16:
                _TOKEN_CACHE.clear()
            _TOKEN_CACHE[resolved_token_path] = (st.st_mtime_ns, st.st_size, token)
    except OSError:
        _TOKEN_CACHE.pop(resolved_token_path, None)
        token = ""
        token_mtime_ns = 0

    try:
        body_bytes = json.dumps(event_payload, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError):
        return None

    request_bytes = (
        f"POST /v1/evaluate HTTP/1.1\r\n"
        f"Host: {resolved_host}:{resolved_port}\r\n"
        f"Authorization: Bearer {token}\r\n"
        f"Content-Type: application/json\r\n"
        f"Content-Length: {len(body_bytes)}\r\n"
        f"Connection: close\r\n"
        f"\r\n"
    ).encode("ascii") + body_bytes

    connect_timeout = min(effective_timeout, max(0.280, effective_timeout * 0.6))
    live_key = (resolved_host, resolved_port, token_mtime_ns)
    use_fast_loopback = (
        os.name == "nt"
        and token_mtime_ns > 0
        and resolved_host == "127.0.0.1"
        and live_key in _LIVE_LOOPBACK_CACHE
    )
    try:
        with socket.create_connection(
            (resolved_host, resolved_port),
            timeout=None if use_fast_loopback else connect_timeout,
        ) as sock:
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
            sock.settimeout(effective_timeout)
            sock.sendall(request_bytes)

            buffer = bytearray()
            header_end = -1
            sep_len = 4
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                buffer.extend(chunk)
                idx_crlf = buffer.find(b"\r\n\r\n")
                if idx_crlf != -1:
                    header_end = idx_crlf
                    sep_len = 4
                    break
                idx_lf = buffer.find(b"\n\n")
                if idx_lf != -1:
                    header_end = idx_lf
                    sep_len = 2
                    break

            if header_end == -1:
                return None

            header_block = bytes(buffer[:header_end]).decode("iso-8859-1")
            body_part = bytearray(buffer[header_end + sep_len :])

            header_lines = header_block.splitlines()
            if not header_lines:
                return None
            status_parts = header_lines[0].split(" ", 2)
            if len(status_parts) < 2:
                return None
            try:
                status_code = int(status_parts[1])
            except ValueError:
                return None
            if status_code != 200:
                return None

            content_length: int | None = None
            is_chunked = False
            for line in header_lines[1:]:
                if ":" not in line:
                    continue
                h_name, h_val = line.split(":", 1)
                h_lower = h_name.strip().lower()
                v_clean = h_val.strip()
                if h_lower == "content-length":
                    try:
                        content_length = int(v_clean)
                    except ValueError:
                        content_length = None
                elif h_lower == "transfer-encoding" and "chunked" in v_clean.lower():
                    is_chunked = True

            if content_length is not None and content_length >= 0:
                while len(body_part) < content_length:
                    chunk = sock.recv(4096)
                    if not chunk:
                        break
                    body_part.extend(chunk)
                raw_body = bytes(body_part[:content_length])
            elif is_chunked:
                while b"\r\n0\r\n\r\n" not in body_part and not bytes(body_part).startswith(
                    b"0\r\n\r\n"
                ):
                    chunk = sock.recv(4096)
                    if not chunk:
                        break
                    body_part.extend(chunk)
                raw_body = _decode_chunked_body(bytes(body_part))
            else:
                while True:
                    chunk = sock.recv(4096)
                    if not chunk:
                        break
                    body_part.extend(chunk)
                raw_body = bytes(body_part)

        parsed = json.loads(raw_body.decode("utf-8"))
        if isinstance(parsed, dict):
            if token_mtime_ns > 0 and resolved_host == "127.0.0.1":
                if len(_LIVE_LOOPBACK_CACHE) >= 16:
                    _LIVE_LOOPBACK_CACHE.clear()
                _LIVE_LOOPBACK_CACHE.add(live_key)
            return parsed
        return None
    except (OSError, ValueError, UnicodeDecodeError, TypeError):
        _LIVE_LOOPBACK_CACHE.discard(live_key)
        return None


def _normalize_harness_name(harness: str) -> str:
    normalized = harness.strip().lower().replace("-", "_")
    if normalized == "codex":
        return "codex_cli"
    if normalized in _VALID_HARNESSES:
        return normalized
    return "generic"


def _normalize_to_gate_event(
    harness: str,
    gate: str,
    payload: dict[str, object],
) -> dict[str, object]:
    norm_harness = _normalize_harness_name(harness)

    raw_session = (
        payload.get("session_id")
        or payload.get("conversationId")
        or payload.get("conversation_id")
        or payload.get("sessionId")
    )
    session_id = str(raw_session).strip() if raw_session is not None else ""
    if not session_id:
        session_id = "default-session"

    turn_index = 1
    for t_key in ("turn_index", "turnIndex", "invocationNum", "executionNum", "stepIdx", "turn"):
        raw_t = payload.get(t_key)
        if raw_t is None or isinstance(raw_t, bool):
            continue
        if isinstance(raw_t, (int, float, str)):
            try:
                turn_index = max(1, int(raw_t))
                break
            except ValueError:
                continue

    ws_from_list: str | None = None
    raw_ws_paths = payload.get("workspacePaths")
    if isinstance(raw_ws_paths, list):
        for entry in raw_ws_paths:
            if isinstance(entry, str) and entry.strip():
                ws_from_list = entry.strip()
                break

    raw_ws = (
        payload.get("workspace_root")
        or payload.get("workspaceRoot")
        or ws_from_list
        or payload.get("cwd")
        or os.environ.get("QUADGATE_WORKSPACE_ROOT")
        or os.getcwd()
    )
    workspace_root = str(raw_ws).strip() if raw_ws is not None else ""
    if not workspace_root:
        workspace_root = os.getcwd() or "."

    tool_name: str | None = None
    tool_args: dict[str, object] = {}
    tool_call = payload.get("toolCall") or payload.get("tool_call")
    if isinstance(tool_call, dict):
        tc_name = tool_call.get("name")
        tool_name = str(tc_name) if isinstance(tc_name, str) and tc_name else None
        raw_args = tool_call.get("args") or tool_call.get("arguments") or tool_call.get("input")
        if isinstance(raw_args, dict):
            tool_args = dict(raw_args)
    else:
        raw_tname = payload.get("tool_name") or payload.get("toolName")
        tool_name = str(raw_tname) if isinstance(raw_tname, str) and raw_tname else None
        for key in _TOOL_CONTAINER_KEYS:
            candidate = payload.get(key)
            if isinstance(candidate, dict):
                tool_args = dict(candidate)
                break

    raw_prompt = (
        payload.get("prompt_text")
        or payload.get("lastUserInput")
        or payload.get("prompt")
        or payload.get("userPrompt")
        or payload.get("message")
    )
    prompt_text = str(raw_prompt) if isinstance(raw_prompt, str) else None

    raw_cage = payload.get("assigned_file_cage")
    assigned_file_cage = (
        [str(x) for x in raw_cage if isinstance(x, str)] if isinstance(raw_cage, list) else None
    )

    raw_tier = payload.get("current_tier")
    current_tier = raw_tier if raw_tier in {"floor", "mid", "frontier"} else None

    raw_strike = payload.get("strike_count", 0)
    strike_count = 0
    if isinstance(raw_strike, (int, float, str)) and not isinstance(raw_strike, bool):
        try:
            strike_count = max(0, int(raw_strike))
        except ValueError:
            strike_count = 0

    raw_touched = payload.get("touched_files")
    touched_files = (
        [str(x) for x in raw_touched if isinstance(x, str)]
        if isinstance(raw_touched, list)
        else []
    )

    raw_diff = payload.get("diff_text")
    diff_text = raw_diff if isinstance(raw_diff, str) else None

    continuation_active = bool(payload.get("continuation_active", False))
    bypass_gates = bool(payload.get("bypass_gates", False)) or (
        prompt_text is not None and "[bypass-gates]" in prompt_text.lower()
    )

    metadata: dict[str, object] = {}
    raw_meta = payload.get("metadata")
    if isinstance(raw_meta, dict):
        metadata.update(raw_meta)
    if payload.get("compact_reset") is True or payload.get("compactReset") is True:
        metadata.setdefault("compact_reset", True)
    hook_event_name = payload.get("hook_event_name") or payload.get("hookEventName")
    if isinstance(hook_event_name, str) and hook_event_name:
        metadata.setdefault("hook_event_name", hook_event_name)

    event: dict[str, object] = {
        "gate": gate,
        "session_id": session_id,
        "turn_index": turn_index,
        "workspace_root": workspace_root,
        "harness": norm_harness,
        "tool_name": tool_name,
        "tool_args": tool_args,
        "prompt_text": prompt_text,
        "assigned_file_cage": assigned_file_cage,
        "current_tier": current_tier,
        "strike_count": strike_count,
        "touched_files": touched_files,
        "diff_text": diff_text,
        "continuation_active": continuation_active,
        "bypass_gates": bypass_gates,
        "metadata": metadata,
    }
    return event


def _has_direct_tool_fields(payload: dict[str, object]) -> bool:
    for key in _PATH_KEYS | _COMMAND_KEYS | _CONTENT_KEYS:
        if key in payload:
            return True
    for key in _DIRECT_EDIT_LIST_KEYS:
        if key in payload:
            return True
    return "touched_files" in payload


def _emit_block(norm_harness: str, rule_id: str, remediation: str) -> int:
    import json

    if norm_harness == "antigravity":
        sys.stdout.write(
            json.dumps({"decision": "deny", "reason": f"{rule_id}: {remediation}"}) + "\n"
        )
        return 0
    sys.stderr.write(f"{rule_id}: {remediation}\n")
    return 2


def _emit_fail_open(norm_harness: str) -> int:
    if norm_harness == "antigravity":
        sys.stdout.write("{}\n")
    return 0


def _build_augment_text(verdict: dict[str, object]) -> str:
    parts: list[str] = []
    reason = verdict.get("reason")
    if isinstance(reason, str) and reason.strip():
        parts.append(reason.strip())
    tail_hints = verdict.get("tail_hints")
    if isinstance(tail_hints, list) and tail_hints:
        lines = [f"- {h}" for h in tail_hints if isinstance(h, str) and h.strip()]
        if lines:
            parts.append("[QUADGATE_CONTEXT_HINTS]\n" + "\n".join(lines))
    unaddressed = verdict.get("unaddressed_clauses")
    if isinstance(unaddressed, list) and unaddressed:
        lines = [f"- {c}" for c in unaddressed if isinstance(c, str) and c.strip()]
        if lines:
            parts.append("[QUADGATE_UNADDRESSED]\n" + "\n".join(lines))
    return "\n".join(parts)


def run_shim(harness: str, gate: str, raw_stdin: str) -> int:
    """Execute shim pipeline for a single harness hook invocation."""
    import json

    norm_harness = _normalize_harness_name(harness)
    if gate not in VALID_GATES:
        return _emit_fail_open(norm_harness)

    payload: dict[str, object] = {}
    if raw_stdin.strip():
        try:
            loaded = json.loads(raw_stdin)
            if isinstance(loaded, dict):
                payload = loaded
        except ValueError:
            payload = {}

    canonical_event = _normalize_to_gate_event(norm_harness, gate, payload)
    workspace_root = str(canonical_event["workspace_root"])

    # Stage-2A runs FIRST when tool args/fields or firewall gate exist; fails closed offline.
    if gate == "firewall" or bool(canonical_event["tool_args"]) or _has_direct_tool_fields(payload):
        receipt = check_stage2a_deterministic_security(payload, workspace_root)
        if receipt is not None:
            return _emit_block(
                norm_harness,
                str(receipt.get("rule_id") or "STAGE2A_SECURITY_BLOCK"),
                str(receipt.get("remediation") or "Blocked by QuadGate deterministic security."),
            )

    verdict = forward_to_daemon(canonical_event)
    if verdict is None:
        return _emit_fail_open(norm_harness)

    action = str(verdict.get("action") or verdict.get("verdict") or "allow").strip().lower()

    if action == "allow":
        return _emit_fail_open(norm_harness)

    if action == "block":
        v_receipt = verdict.get("violation_receipt")
        receipt_dict = v_receipt if isinstance(v_receipt, dict) else {}
        rule_id = str(receipt_dict.get("rule_id") or "QUADGATE_BLOCK")
        remediation = str(
            receipt_dict.get("remediation")
            or verdict.get("reason")
            or "Operation blocked by QuadGate policy."
        )
        unaddressed = verdict.get("unaddressed_clauses")
        if isinstance(unaddressed, list) and unaddressed:
            clauses = "; ".join(str(c) for c in unaddressed if isinstance(c, str) and c.strip())
            if clauses and clauses not in remediation:
                remediation = f"{remediation} Unaddressed: {clauses}"
        return _emit_block(norm_harness, rule_id, remediation)

    if action == "augment":
        hint_text = _build_augment_text(verdict)
        if norm_harness == "antigravity":
            out_obj: dict[str, object] = {"decision": "allow"}
            if hint_text:
                out_obj["additionalContext"] = hint_text
            sys.stdout.write(json.dumps(out_obj) + "\n")
        elif hint_text:
            sys.stdout.write(hint_text + "\n")
        return 0

    if action == "modify":
        updated_args: dict[str, object] = {}
        raw_tool_args = canonical_event.get("tool_args")
        if isinstance(raw_tool_args, dict):
            updated_args.update(raw_tool_args)
        verdict_args = verdict.get("updated_tool_args")
        if isinstance(verdict_args, dict):
            updated_args.update(verdict_args)
        updated_model = verdict.get("updated_model")
        if isinstance(updated_model, str) and updated_model:
            if norm_harness == "antigravity":
                updated_args.setdefault("Model", updated_model)
            else:
                updated_args.setdefault("model", updated_model)

        if norm_harness == "antigravity":
            out_obj = {"decision": "allow", "updatedInput": updated_args}
            if isinstance(updated_model, str) and updated_model:
                out_obj["updatedModel"] = updated_model
            sys.stdout.write(json.dumps(out_obj) + "\n")
        elif norm_harness == "claude_code":
            sys.stdout.write(
                json.dumps(
                    {
                        "hookSpecificOutput": {
                            "hookEventName": "PreToolUse",
                            "permissionDecision": "allow",
                            "updatedInput": updated_args,
                        }
                    }
                )
                + "\n"
            )
        else:
            sys.stdout.write(
                json.dumps(
                    {
                        "action": "modify",
                        "updated_tool_args": updated_args,
                        "updated_model": updated_model,
                    }
                )
                + "\n"
            )
        return 0

    if action == "promote":
        updated_model = verdict.get("updated_model")
        target_tier = verdict.get("target_tier")
        reason = verdict.get("reason")
        promo_msg = (
            str(reason)
            if isinstance(reason, str) and reason.strip()
            else f"Promote to tier={target_tier or 'frontier'} model={updated_model or 'pro'}"
        )
        if norm_harness == "antigravity":
            out_obj = {
                "decision": "deny",
                "action": "promote",
                "reason": promo_msg,
            }
            if isinstance(updated_model, str) and updated_model:
                out_obj["updatedModel"] = updated_model
            if isinstance(target_tier, str) and target_tier:
                out_obj["targetTier"] = target_tier
            sys.stdout.write(json.dumps(out_obj) + "\n")
            return 0
        tier_label = target_tier or "frontier"
        model_label = updated_model or "pro"
        sys.stderr.write(
            f"QUADGATE_PROMOTE (tier={tier_label}, model={model_label}): {promo_msg}\n"
        )
        return 2

    return _emit_fail_open(norm_harness)


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for `qg-shim`."""
    args = sys.argv[1:] if argv is None else argv
    if "-h" in args or "--help" in args:
        sys.stdout.write(
            "usage: qg-shim --harness <antigravity|claude_code|codex_cli|mcp> "
            "--gate <intake|firewall|subagent_governor|stop_audit>\n"
        )
        return 0
    harness, gate = parse_shim_args(args)
    raw_stdin = sys.stdin.read()
    return run_shim(harness=harness, gate=gate, raw_stdin=raw_stdin)


if __name__ == "__main__":
    raise SystemExit(main())
