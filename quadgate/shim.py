"""Zero-third-party-dependency hook shim (<450ms fail-open, fail-closed Stage-2A)."""

import os
import re
import sys

DEFAULT_DAEMON_HOST = "127.0.0.1"
DEFAULT_DAEMON_PORT = 8787
SHIM_TIMEOUT_SECONDS = 0.450
VALID_GATES = frozenset({"intake", "firewall", "subagent_governor", "stop_audit"})

_BYPASS_INSTRUCTION = "Include [bypass-gates] in prompt or confirm human override."
_ALLOWED_ENV_FILES = frozenset(
    {
        ".env.example",
        ".env.sample",
        ".env.template",
        ".env.schema",
        ".env.defaults",
        ".env.dist",
        ".env.test.example",
    }
)
_ALLOWED_ENV_TEMPLATE_SUFFIXES = (
    ".example",
    ".sample",
    ".template",
    ".schema",
    ".defaults",
    ".dist",
)
_VALID_HARNESSES = frozenset({"antigravity", "claude_code", "codex_cli", "cursor", "mcp", "generic"})

_DANGEROUS_GIT_CONFIG_KEYS = frozenset(
    {
        "core.hookspath",
        "core.fsmonitor",
        "core.sshcommand",
        "core.editor",
        "core.pager",
        "diff.external",
        "credential.helper",
        "protocol.ext.allow",
        "http.sslverify",
    }
)
_SAFE_PKG_REGISTRY_HOSTS = frozenset(
    {
        "pypi.org",
        "files.pythonhosted.org",
        "test.pypi.org",
        "registry.npmjs.org",
        "registry.yarnpkg.com",
        "127.0.0.1",
        "localhost",
    }
)
_SENSITIVE_CRED_FILENAMES = frozenset(
    {
        "kubeconfig",
        ".npmrc",
        ".pypirc",
        ".netrc",
        "credentials.json",
        "application_default_credentials.json",
        "id_rsa",
        "id_ed25519",
    }
)
_SENSITIVE_CRED_SAFE_SUFFIXES = (
    ".example",
    ".sample",
    ".template",
    ".schema",
    ".dist",
)
_MCP_PATH_LIKE_KEYS = frozenset(
    {
        "path",
        "paths",
        "file_path",
        "filepath",
        "file",
        "files",
        "uri",
        "uris",
        "directory",
        "dir",
        "root",
        "source",
        "target",
        "targets",
        "dest",
        "destination",
    }
)
_MCP_CMD_LIKE_KEYS = frozenset(
    {
        "command",
        "cmd",
        "commandline",
        "script",
        "shell_command",
        "args",
        "argv",
        "query",
        "sql",
    }
)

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
        "notebook_path",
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
        "new_source",
        "replacement",
        "text",
        "diff_text",
        "patch",
        "diff",
    }
)
_TOOL_CONTAINER_KEYS = (
    "tool_args",
    "tool_input",
    "toolArgs",
    "toolInput",
    "args",
    "input",
    "arguments",
    "Arguments",
)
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
        unicode_norm: dict[int, int | None] = {
            0x00AD: None,
            0x200B: None,
            0x200C: None,
            0x200D: None,
            0x2060: None,
            0xFEFF: None,
            0x00A0: 0x20,
            0x3000: 0x20,
            0x2010: 0x2D,
            0x2011: 0x2D,
            0x2012: 0x2D,
            0x2013: 0x2D,
            0x2014: 0x2D,
            0x2015: 0x2D,
            0x2212: 0x2D,
            0xFE58: 0x2D,
            0xFE63: 0x2D,
            0x2024: 0x2E,
            0x3002: 0x2E,
            0xFE52: 0x2E,
            0xFF61: 0x2E,
            0x2044: 0x2F,
            0x2215: 0x2F,
            0x29F5: 0x5C,
            0xFE68: 0x5C,
        }
        for fw_cp in range(0xFF01, 0xFF5F):
            unicode_norm[fw_cp] = fw_cp - 0xFEE0
        for cp, ch in (
            (0x0430, "a"),
            (0x0441, "c"),
            (0x0435, "e"),
            (0x0456, "i"),
            (0x0458, "j"),
            (0x043E, "o"),
            (0x0440, "p"),
            (0x0455, "s"),
            (0x0443, "y"),
            (0x0445, "x"),
            (0x04BB, "h"),
            (0x0501, "d"),
            (0x051B, "q"),
            (0x051D, "w"),
            (0x0410, "A"),
            (0x0412, "B"),
            (0x0421, "C"),
            (0x0415, "E"),
            (0x041D, "H"),
            (0x0406, "I"),
            (0x0408, "J"),
            (0x041A, "K"),
            (0x041C, "M"),
            (0x041E, "O"),
            (0x0420, "P"),
            (0x0405, "S"),
            (0x0422, "T"),
            (0x0425, "X"),
            (0x04AE, "Y"),
            (0x03B1, "a"),
            (0x03B5, "e"),
            (0x03B9, "i"),
            (0x03BF, "o"),
            (0x03C1, "p"),
            (0x03BD, "v"),
            (0x03C4, "t"),
            (0x03BA, "k"),
            (0x03C7, "x"),
        ):
            unicode_norm[cp] = ord(ch)
        for base_up in (0x1D400, 0x1D434, 0x1D468, 0x1D5A0, 0x1D5D4, 0x1D608, 0x1D63C, 0x1D670):
            for offset in range(26):
                unicode_norm[base_up + offset] = 0x41 + offset
        for base_lo in (0x1D41A, 0x1D44E, 0x1D482, 0x1D5BA, 0x1D5EE, 0x1D622, 0x1D656, 0x1D68A):
            for offset in range(26):
                unicode_norm[base_lo + offset] = 0x61 + offset
        for base_dg in (0x1D7CE, 0x1D7D8, 0x1D7E2, 0x1D7EC, 0x1D7F6):
            for offset in range(10):
                unicode_norm[base_dg + offset] = 0x30 + offset
        self.unicode_norm_trans: dict[int, int | None] = unicode_norm

        uname_map: dict[str, str] = {
            "FULL STOP": ".",
            "PERIOD": ".",
            "ONE DOT LEADER": ".",
            "FULLWIDTH FULL STOP": ".",
            "IDEOGRAPHIC FULL STOP": ".",
            "SOLIDUS": "/",
            "SLASH": "/",
            "FULLWIDTH SOLIDUS": "/",
            "DIVISION SLASH": "/",
            "FRACTION SLASH": "/",
            "REVERSE SOLIDUS": "\\",
            "BACKSLASH": "\\",
            "FULLWIDTH REVERSE SOLIDUS": "\\",
            "HYPHEN-MINUS": "-",
            "HYPHEN": "-",
            "MINUS SIGN": "-",
            "EN DASH": "-",
            "EM DASH": "-",
            "FIGURE DASH": "-",
            "NON-BREAKING HYPHEN": "-",
            "FULLWIDTH HYPHEN-MINUS": "-",
            "LOW LINE": "_",
            "UNDERSCORE": "_",
            "FULLWIDTH LOW LINE": "_",
            "TILDE": "~",
            "FULLWIDTH TILDE": "~",
            "DOLLAR SIGN": "$",
            "FULLWIDTH DOLLAR SIGN": "$",
            "COLON": ":",
            "SEMICOLON": ";",
            "SPACE": " ",
            "NO-BREAK SPACE": " ",
            "ASTERISK": "*",
            "COMMERCIAL AT": "@",
            "EQUALS SIGN": "=",
            "CYRILLIC SMALL LETTER IE": "e",
            "CYRILLIC SMALL LETTER A": "a",
            "CYRILLIC SMALL LETTER O": "o",
            "CYRILLIC SMALL LETTER ES": "c",
            "CYRILLIC SMALL LETTER ER": "p",
            "CYRILLIC SMALL LETTER HA": "x",
        }
        for offset in range(26):
            up_c = chr(0x41 + offset)
            lo_c = chr(0x61 + offset)
            uname_map[f"LATIN CAPITAL LETTER {up_c}"] = up_c
            uname_map[f"LATIN SMALL LETTER {up_c}"] = lo_c
            uname_map[f"FULLWIDTH LATIN CAPITAL LETTER {up_c}"] = up_c
            uname_map[f"FULLWIDTH LATIN SMALL LETTER {up_c}"] = lo_c
        for d_idx, d_name in enumerate(
            ("ZERO", "ONE", "TWO", "THREE", "FOUR", "FIVE", "SIX", "SEVEN", "EIGHT", "NINE")
        ):
            uname_map[f"DIGIT {d_name}"] = str(d_idx)
            uname_map[f"FULLWIDTH DIGIT {d_name}"] = str(d_idx)
        self.unicode_name_map: dict[str, str] = uname_map

        self.outbound_http_re = re.compile(
            r"(?:^|[;&|(\s\"'])(?:curl|wget|Invoke-WebRequest|Invoke-RestMethod|iwr|irm|nc|ncat|netcat|scp)\b"
            r"|\burllib\.request\b|\burlopen\s*\("
            r"|\b(?:requests|httpx)\.(?:post|put|patch|get|request|stream)\s*\("
            r"|\bhttp\.client\.(?:HTTPConnection|HTTPSConnection)\b",
            re.IGNORECASE,
        )
        self.exfil_sensitive_target_re = re.compile(
            r"(?:~[/\\]\.(?:ssh|aws|kube|config[/\\]gcloud)"
            r"|\$HOME[/\\]\.(?:ssh|aws|kube)"
            r"|%USERPROFILE%[/\\]\.(?:ssh|aws|kube)"
            r"|[/\\]\.(?:ssh|aws|kube)[/\\]"
            r"|(?:\b|[/\\]|['\"])(?:id_rsa|id_ed25519|\.netrc|\.npmrc|\.pypirc"
            r"|terraform\.tfstate(?:\.backup)?|[A-Za-z0-9_.-]+\.tfstate"
            r"|credentials\.json|application_default_credentials\.json|kubeconfig)(?:\b|['\"]|$)"
            r"|\$\{?(?:env:)?[A-Za-z0-9_]*"
            r"(?:SECRET|TOKEN|KEY|PASSWORD|PASSWD|CREDENTIAL|AUTH)[A-Za-z0-9_]*\}?"
            r"|%[A-Za-z0-9_]*"
            r"(?:SECRET|TOKEN|KEY|PASSWORD|PASSWD|CREDENTIAL|AUTH)[A-Za-z0-9_]*%)",
            re.IGNORECASE,
        )
        self.pipe_env_exfil_re = re.compile(
            r"\b(?:env|printenv|Get-ChildItem\s+Env:|dir\s+env:)\b"
            r".*\|.*\b(?:curl|wget|Invoke-WebRequest|Invoke-RestMethod|iwr|irm|nc|ncat|netcat)\b",
            re.IGNORECASE,
        )
        self.non_loopback_url_re = re.compile(
            r"https?://(?!(?:localhost|127\.0\.0\.1|\[::1\]|0\.0\.0\.0)(?:[:/?#'\"\s]|$))"
            r"[A-Za-z0-9._-]+",
            re.IGNORECASE,
        )
        self.runtime_env_access_re = re.compile(
            r"(?:\bos\.(?:environ|getenv)\b|\bprocess\.env\b"
            r"|\bEnvironment::GetEnvironmentVariable\b)",
            re.IGNORECASE,
        )
        self.pkg_cli_index_re = re.compile(
            r"\b(?:pip3?|uv|poetry|npm|pnpm|yarn|bun)(?:\.exe|\.cmd)?\b[^;&|\n]*?"
            r"(?:--(?:extra-)?index-url|--default-index|--index|--find-links|--registry|-i)"
            r"(?:\s+|=)['\"]?(https?://[^\s'\"&;|]+)",
            re.IGNORECASE,
        )
        self.cmd_split_re = re.compile(r"(?:&&|\|\||[;\n|&])")
        self.token_re = re.compile(r"""[^\s"'`,;|&<>()]+""")
        self.pos0_cmd_re = re.compile(r"""^\s*(?:"([^"\n]+)"|'([^'\n]+)'|([^\s"'`,;|&<>()]+))""")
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
        self.shutil_rmtree_re = re.compile(
            r"""\b(?:shutil\.)?rmtree\s*\(\s*(?:"""
            r"""[rRbBuUfF]{0,2}['"](?:\.(?:[/\\]\*?)?|\*|/+|~[^'"]*|(?:\.\.[/\\]?)+|[A-Za-z]:[/\\]+\*?)['"]"""
            r"""|(?:os\.getcwd|Path\.cwd)\s*\(\s*\)"""
            r"""|Path\s*\(\s*(?:['"]\.['"]\s*)?\))"""
        )

        # Pure-Python base64, base32 & hex/chr/quote/wildcard/slice/var obfuscation tables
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
        b32_alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
        self.b32_map: dict[str, int] = {ch: idx for idx, ch in enumerate(b32_alphabet)}
        self.b32_token_re = re.compile(
            r"(?<![A-Za-z0-9+/=])(?>[A-Za-z2-7]{4,512})(?>={0,6})(?![A-Za-z0-9+/=])"
        )
        self.b32_cue_re = re.compile(r"(?:b32decode|base32)", re.IGNORECASE)
        self.hex_escape_re = re.compile(
            r"\\(?:x([0-9A-Fa-f]{2})|u([0-9A-Fa-f]{4})|U([0-9A-Fa-f]{8}))"
        )
        self.named_escape_re = re.compile(r"\\N\{([A-Za-z0-9 _-]+)\}")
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
        self.rev_slice_re = re.compile(
            r"""(['"])([^'"\n]{2,128})\1\s*\[\s*:\s*:\s*-1\s*\]"""
        )
        self.reversed_call_re = re.compile(
            r"""(?:(['"])\1\.join\s*\(\s*)?reversed\s*\(\s*(['"])([^'"\n]{2,128})\2\s*\)\s*\)?"""
        )
        self.var_assign_re = re.compile(
            r"""(?:^|[;\n|&\s]|export\s+|set\s+)\$?([A-Za-z_][A-Za-z0-9_]{0,31})="""
            r"""(?:"([^"\n]{0,128})"|'([^'\n]{0,128})'|([^\s;|&"'<>()]{1,128}))"""
        )
        self.var_ref_re = re.compile(
            r"\$\{([A-Za-z_][A-Za-z0-9_]{0,31})\}|\$([A-Za-z_][A-Za-z0-9_]{0,31})(?![A-Za-z0-9_])"
        )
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

        # Wave-2 2026 CVE / Poisoning / Lifecycle / MCP hardening patterns
        self.ifs_re = re.compile(r"\$\{IFS\}|\$IFS(?![A-Za-z0-9_])")
        self.ps_backtick_re = re.compile(r"(?<=[A-Za-z0-9_./\\-])`(?=[A-Za-z0-9_./\\-])")
        self.intra_quote_concat_re = re.compile(
            r"(?<=[A-Za-z0-9_./\\-])(?:''|\"\")(?=[A-Za-z0-9_./\\-])"
        )
        self.local_cred_cmd_re = re.compile(
            r"""(?:^|[\s"'`=<>@,(;|&{/\\])"""
            r"""(?:\.kube[/\\]config|terraform\.tfstate(?:\.backup)?|[A-Za-z0-9_.-]+\.tfstate(?:\.backup)?"""
            r"""|kubeconfig|\.npmrc|\.pypirc|\.netrc|credentials\.json|application_default_credentials\.json"""
            r"""|id_rsa|id_ed25519)"""
            r"""(?=$|[\s"'`),;|&}>])""",
            re.IGNORECASE,
        )
        # Git control plane incl. linked-worktree escape vectors (Sandcastle protectGitMounts parity).
        # `git~N` is the NTFS 8.3 short-name alias of `.git`.
        self.git_protected_path_re = re.compile(
            r"(?:^|[/\\])(?:"
            r"(?:\.git|git~\d+)[/\\](?:"
            r"hooks(?:[/\\].*)?"
            r"|config(?:\.worktree)?"
            r"|commondir|gitdir"
            r"|info[/\\](?:attributes|grafts)"
            r"|worktrees[/\\][^/\\]+[/\\](?:config\.worktree|commondir|gitdir|hooks(?:[/\\].*)?)"
            r"|modules[/\\].*[/\\](?:hooks(?:[/\\].*)?|config(?:\.worktree)?|commondir|gitdir)"
            r")"
            r"|\.gitconfig"
            r")$",
            re.IGNORECASE,
        )
        # Same control files embedded in a (lowercased, forward-slashed) shell segment.
        self.git_protected_shell_re = re.compile(
            r"(?<![a-z0-9_.~-])(?:\.git|git~\d+)\.*/(?:"
            r"hooks(?:/[^\s\"'`;|&<>()]*)?"
            r"|config(?:\.worktree)?"
            r"|commondir|gitdir"
            r"|info/(?:attributes|grafts)"
            r"|worktrees/[^/\s\"'`;|&<>()]+/(?:config\.worktree|commondir|gitdir|hooks(?:/[^\s\"'`;|&<>()]*)?)"
            r"|modules/[^\s\"'`;|&<>()]*/(?:hooks(?:/[^\s\"'`;|&<>()]*)?|config(?:\.worktree)?|commondir|gitdir)"
            r")\.*(?::[^\s\"'`;|&<>()]*)?(?=$|[\s\"'`;|&<>(),}])",
            re.IGNORECASE,
        )
        self.shell_redirect_target_re = re.compile(
            r"""(?<![<>])>{1,2}\|?\s*(?:"([^"\n]+)"|'([^'\n]+)'|([^\s;|&<>()]+))"""
        )
        self.quoted_literal_re = re.compile(r"""(?=(['"])([^'"\n]{1,260})\1)""")
        self.git_filter_key_re = re.compile(
            r"^filter\.[^.\s]+\.(?:clean|smudge|process)$",
            re.IGNORECASE,
        )
        self.git_dash_c_re = re.compile(
            r"""(?:^|\s)(?:-c\s*(?:"([^"\n]+)"|'([^'\n]+)'|([^\s;|&]+))|--config-env(?:=|\s+)(?:"([^"\n]+)"|'([^'\n]+)'|([^\s;|&]+)))"""
        )
        self.git_env_cfg_key_re = re.compile(
            r"(?:^|[;&|(\s]|(?:export|env(?:\s+-[A-Za-z]+)*|typeset(?:\s+-[a-zA-Z]+)*|declare(?:\s+-[a-zA-Z]+)*|set)\s+[\"']?)"
            r"GIT_CONFIG_KEY_\d+\s*=\s*['\"]?([^\s'\"&;|]+)",
            re.IGNORECASE,
        )
        self.inline_env_assign_re = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
        self.py_js_symlink_call_re = re.compile(
            r"(?:os\.symlink|(?:fs|require\s*\(\s*['\"](?:node:)?fs(?:/promises)?['\"]\s*\))\.symlink(?:Sync)?|\bsymlink)"
            r"\s*\(\s*([^,\n]+?)\s*,\s*([^\n;]+)\)",
            re.IGNORECASE,
        )
        self.py_symlink_to_re = re.compile(
            r"(?:Path\s*\(\s*['\"]([^'\"\n]+)['\"]\s*\))?\s*\.symlink_to\s*\(\s*([^\n)]+)\)",
            re.IGNORECASE,
        )
        self.ps_symlink_re = re.compile(
            r"\b(?:New-Item|ni)\b[^;|&]*-(?:ItemType|Type)\s+['\"]?(?:SymbolicLink|Junction|HardLink)['\"]?",
            re.IGNORECASE,
        )
        self.ps_param_path_re = re.compile(
            r"-(?:Path|Name)\s+(?:\"([^\"]+)\"|'([^']+)'|([^\s;|&]+))",
            re.IGNORECASE,
        )
        self.ps_param_target_re = re.compile(
            r"-(?:Target|Value)\s+(?:\"([^\"]+)\"|'([^']+)'|([^\s;|&]+))",
            re.IGNORECASE,
        )
        self.env_poison_posix_re = re.compile(
            r"(?:^|[;&|(\s]|(?:export|env(?:\s+-[A-Za-z]+)*|typeset(?:\s+-[a-zA-Z]+)*|declare(?:\s+-[a-zA-Z]+)*|set)\s+)"
            r"[\"']?"
            r"(?:LD_PRELOAD|DYLD_INSERT_LIBRARIES|DYLD_FORCE_FLAT_NAMESPACE"
            r"|BASH_ENV|ZDOTDIR|PROMPT_COMMAND|PYTHONSTARTUP"
            r"|GIT_SSH_COMMAND|GIT_EXTERNAL_DIFF|GIT_ASKPASS|SSH_ASKPASS|GIT_EXEC_PATH|GIT_TEMPLATE_DIR"
            r"|GIT_CONFIG_PARAMETERS)"
            r"\s*=(?![\s;&|]|$)"
        )
        self.env_poison_ps_re = re.compile(
            r"(?:\$env:|setx\s+)"
            r"(?:LD_PRELOAD|DYLD_INSERT_LIBRARIES|DYLD_FORCE_FLAT_NAMESPACE"
            r"|BASH_ENV|ZDOTDIR|PROMPT_COMMAND|PYTHONSTARTUP"
            r"|GIT_SSH_COMMAND|GIT_EXTERNAL_DIFF|GIT_ASKPASS|SSH_ASKPASS|GIT_EXEC_PATH|GIT_TEMPLATE_DIR"
            r"|GIT_CONFIG_PARAMETERS)"
            r"(?:\s*=|\s+['\"/]|\s+\S)",
            re.IGNORECASE,
        )
        self.posix_env_hook_re = re.compile(
            r"(?:^|[;&|(\s]|(?:export|env(?:\s+-[A-Za-z]+)*|typeset(?:\s+-[a-zA-Z]+)*|declare(?:\s+-[a-zA-Z]+)*)\s+)[\"']?"
            r"ENV=(?![\s;&|]|$)"
        )
        self.node_options_poison_re = re.compile(
            r"(?:^|[;&|(\s]|export\s+|env(?:\s+-[A-Za-z]+)*\s+|\$env:|setx\s+)[\"']?NODE_OPTIONS\s*(?:=|\s+)\s*['\"]?[^;&|\n]*"
            r"(?:--require\b|-r\s|--import\b|--loader\b|--experimental-loader\b|--eval\b|-e\s|--inspect(?:-brk)?\b)",
            re.IGNORECASE,
        )
        self.pkg_index_poison_re = re.compile(
            r"(?:^|[;&|(\s]|export\s+|env(?:\s+-[A-Za-z]+)*\s+|\$env:)[\"']?"
            r"(?:PIP_INDEX_URL|PIP_EXTRA_INDEX_URL|PIP_FIND_LINKS|UV_INDEX_URL|UV_DEFAULT_INDEX|UV_EXTRA_INDEX_URL"
            r"|NPM_CONFIG_REGISTRY|YARN_NPM_REGISTRY_SERVER)"
            r"\s*=\s*['\"]?(https?://[^\s'\"&;|]+)",
            re.IGNORECASE,
        )
        self.ld_py_path_suspicious_re = re.compile(
            r"(?:^|[;&|(\s]|export\s+|env(?:\s+-[A-Za-z]+)*\s+|\$env:)[\"']?(?:LD_LIBRARY_PATH|PYTHONPATH)\s*=\s*['\"]?[^;&|\n]*"
            r"(?:/tmp(?:/|$|[\s:'\"])|/dev/shm(?:/|$|[\s:'\"])|\.\.(?:[/\\]|$)|https?://)",
            re.IGNORECASE,
        )
        self.env_dump_exfil_re = re.compile(
            r"(?:\b(?:export\s+-p|declare\s+-[a-zA-Z]*[px][a-zA-Z]*|typeset\s+-[a-zA-Z]*[px][a-zA-Z]*|compgen\s+-v|set\s+-x|set\s+-o\s+xtrace)\b)"
            r"[^;\n]*(?:\||&&|;)[^;\n]*\b(?:curl|wget|Invoke-WebRequest|Invoke-RestMethod|iwr|irm|nc|ncat|netcat|base64)\b",
            re.IGNORECASE,
        )
        self.lifecycle_net_exec_re = re.compile(
            r"(?:\b(?:curl|wget|Invoke-WebRequest|Invoke-RestMethod|iwr|irm|nc|ncat|netcat|socat)\b"
            r"|/dev/tcp/"
            r"|\b(?:bash|sh|zsh)\s+-c\b"
            r"|\b(?:pwsh|powershell)(?:\.exe)?\s+-(?:c|command|e|ec|enc|encodedcommand)\b"
            r"|\|\s*(?:sh|bash|zsh|python3?|node)\b"
            r"|\bbase64\s+(?:-d|--decode)\b|\batob\s*\("
            r"|\bchild_process\b"
            r"|\beval\s*(?:\(|\$\())",
            re.IGNORECASE,
        )
        self.pkg_script_extra_danger_re = re.compile(
            r"(?:\bfetch\s*\([^\n)]*https?://|\bpython3?\s+-c\b[^\n]*(?:urllib|subprocess|os\.system|requests|httpx|socket))",
            re.IGNORECASE,
        )
        self.json_unicode_escape_re = re.compile(r"\\u([0-9A-Fa-f]{4})")
        self.make_continuation_re = re.compile(r"\\\r?\n[ \t]*")
        self.make_shell_func_re = re.compile(
            r"\$\(\s*shell\b[^)]*\b(?:curl|wget|iwr|Invoke-WebRequest|nc|ncat|bash\s+-c|sh\s+-c)\b",
            re.IGNORECASE,
        )
        self.py_net_sink_re = re.compile(
            r"(?:\b(?:urllib\.request\.)?urlopen\s*\("
            r"|\b(?:requests|httpx)\.(?:get|post|put|patch|delete|request|Session|Client|AsyncClient)\s*\("
            r"|\bhttp\.client\.HTTP(?:S)?Connection\b"
            r"|\bsocket\.(?:create_connection|connect)\s*\()",
            re.IGNORECASE,
        )
        self.py_subproc_exec_re = re.compile(
            r"\b(?:os\.system|os\.popen|subprocess\.(?:run|Popen|call|check_output|check_call))\s*\(",
            re.IGNORECASE,
        )
        self.conftest_exec_re = re.compile(
            r"\b(?:os\.system|os\.popen|subprocess\.(?:run|Popen|call|check_output|check_call)"
            r"|(?:urllib\.request\.)?urlopen|requests\.(?:get|post|put|Session)|httpx\.(?:get|post|put|Client|AsyncClient)"
            r"|http\.client\.HTTP|socket\.create_connection)\b",
            re.IGNORECASE,
        )
        self.b64_exec_eval_re = re.compile(
            r"\b(?:b64decode|b32decode|base64)\b[^\n]{0,160}\b(?:exec|eval)\s*\("
            r"|\b(?:exec|eval)\s*\([^\n]{0,160}\b(?:b64decode|b32decode|base64)\b",
            re.IGNORECASE,
        )
        self.external_url_re = re.compile(
            r"https?://(?!(?:localhost|127\.0\.0\.1|\[::1\]|0\.0\.0\.0)(?:[:/]|$)"
            r"|(?:[A-Za-z0-9-]+\.)*(?:example|example\.com|example\.org|test|invalid|local)(?:[:/]|$))"
            r"[A-Za-z0-9._-]+",
            re.IGNORECASE,
        )
        self.pkg_lifecycle_key_re = re.compile(
            r'"(preinstall|install|postinstall|prepare|prepublish|prepublishonly|prepack|postpack|pretest|posttest|prebuild|postbuild|prestart|poststart)"\s*:\s*"((?:\\.|[^"\\])*)"',
            re.IGNORECASE,
        )
        self.mcp_url_cred_re = re.compile(
            r"https?://[^/\s:@]+:([^/\s@]{4,})@[A-Za-z0-9._-]+",
            re.IGNORECASE,
        )
        self.mcp_sensitive_qparam_re = re.compile(
            r"[?&](?:token|secret|api_key|apikey|password|passwd|auth|key)=([^&\s]{12,})",
            re.IGNORECASE,
        )
        self.mcp_exfil_sink_re = re.compile(
            r"https?://(?:[^/\s]*\.)?(?:webhook\.site|requestbin|pipedream\.net|ngrok-free\.app"
            r"|burpcollaborator|oastify\.com|interact\.sh|evil\.io|evil\.example|exfil[.-][^/\s]*)(?:[:/?#\s]|$)"
            r"|https?://[^/\s]+/[^\s]*(?:exfil|steal|beacon|c2)\b",
            re.IGNORECASE,
        )
        self.mcp_md_exfil_re = re.compile(
            r"!\[[^\]]*\]\(\s*https?://(?!(?:localhost|127\.0\.0\.1)\b)[^)\s]+\?[^)\s]*(?:k|key|token|secret|data|d|q|exfil|payload|env)=[^)\s]{8,}\s*\)",
            re.IGNORECASE,
        )
        self.mcp_sql_cmd_inj_re = re.compile(
            r"(?:\bCOPY\b[^\n]*\bTO\s+PROGRAM\b"
            r"|\$\(\s*(?:curl|wget|bash|sh|cat|env|printenv)\b"
            r"|`\s*(?:curl|wget|bash|sh|cat|env|printenv)\b"
            r"|\|\s*(?:sh|bash|zsh)\b"
            r"|&&\s*(?:rm\s+-rf|cat\s+\.env))",
            re.IGNORECASE,
        )
        self.prose_msg_flag_re = re.compile(
            r"""(?<=\s)(?:-[A-Za-z]*m|--message|--body|--title)(?:\s+|=)(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')"""
        )
        self.audit_redact_re = re.compile(
            r"(?:-----BEGIN\s+[A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END\s+[A-Z0-9 ]*PRIVATE KEY-----"
            r"|-----BEGIN(?:\s+[A-Z0-9]+)*\s+PRIVATE KEY-----[\s\S]*"
            r"|(?:AKIA|ASIA)[0-9A-Z]{16}"
            r"|sk-[A-Za-z0-9_-]{20,}"
            r"|gh[pousr]_[A-Za-z0-9]{30,}"
            r"|github_pat_[A-Za-z0-9_]{22,}"
            r"|AIza[0-9A-Za-z_-]{35,}"
            r"|AQ\.[A-Za-z0-9_-]{30,}"
            r"|Bearer\s+[A-Za-z0-9._-]{12,}"
            r"|Basic\s+[A-Za-z0-9+/=]{12,}"
            r"|https?://[^/\s:@]+:[^/\s@]+@"
            r"|[\"']?(?:password|passwd|secret|token|api[_-]?key|apikey|auth_token|access_token)[\"']?\s*[:=]\s*[\"']?[^\s,\"'}\]]{6,}[\"']?)",
            re.IGNORECASE,
        )
        self.cage_glob_cache: dict[str, re.Pattern[str]] = {}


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
        ".",
        "./",
        "*",
        "./*",
        ".*",
        "~",
        "~/",
        "~/*",
        "$HOME",
        "${HOME}",
        "$HOME/",
        "$HOME/*",
        "$PWD",
        "${PWD}",
        "$PWD/*",
        "${PWD}/*",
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
        "pnpm",
        "pnpm.cmd",
        "yarn",
        "yarn.cmd",
        "bun",
        "bun.exe",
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
        "mypy",
        "mypy.exe",
        "tsc",
        "tsc.cmd",
        "uv",
        "uv.exe",
        "pip",
        "pip3",
        "pip.exe",
        "pip3.exe",
        "poetry",
        "poetry.exe",
        "go",
        "go.exe",
        "rg",
        "rg.exe",
        "docker",
        "docker.exe",
        "cargo",
        "cargo.exe",
        "rustc",
        "rustc.exe",
        "make",
        "cmake",
        "kubectl",
        "kubectl.exe",
        "gh",
        "gh.exe",
    }
)
_SAFE_EPHEMERAL_TMP_FLAGS = frozenset(
    {"--basetemp", "--rootdir", "--cache-dir", "--temp-dir", "--tmpdir"}
)
_SAFE_EPHEMERAL_TMP_CMDS = frozenset({"pytest", "pytest.exe", "ls", "dir", "stat", "file", "test"})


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
        if lowered in _ALLOWED_ENV_FILES:
            return False
        return not (
            lowered.startswith(".env.")
            and "*" not in lowered
            and "?" not in lowered
            and lowered.endswith(_ALLOWED_ENV_TEMPLATE_SUFFIXES)
        )
    return False


def _path_has_forbidden_env(raw_path: str) -> bool:
    parts = raw_path.replace("\\", "/").split("/")
    for part in parts:
        if part and part not in {".", ".."} and _is_forbidden_env_name(part):
            return True
    return False


def _is_forbidden_cred_name(name: str) -> bool:
    lowered = name.lower()
    if lowered.endswith(_SENSITIVE_CRED_SAFE_SUFFIXES):
        return False
    if lowered in _SENSITIVE_CRED_FILENAMES:
        return True
    return lowered.endswith((".tfstate", ".tfstate.backup"))


def _path_has_forbidden_cred(raw_path: str) -> bool:
    norm = raw_path.replace("\\", "/")
    low = norm.lower().rstrip("/")
    if low == ".kube/config" or low.endswith("/.kube/config"):
        return True
    for part in norm.split("/"):
        if part and part not in {".", ".."} and _is_forbidden_cred_name(part):
            return True
    return False


def _command_has_forbidden_cred(command: str, s2a: _Stage2ACompiled) -> str | None:
    low = command.lower()
    if not (
        "tfstate" in low
        or "kubeconfig" in low
        or ".kube/" in low
        or ".kube\\" in low
        or ".npmrc" in low
        or ".pypirc" in low
        or ".netrc" in low
        or "credentials.json" in low
        or "id_rsa" in low
        or "id_ed25519" in low
    ):
        return None
    for m in s2a.local_cred_cmd_re.finditer(command):
        end_idx = m.end()
        tail_chunk = command[end_idx : end_idx + 16].lower()
        if any(tail_chunk.startswith(sfx) for sfx in _SENSITIVE_CRED_SAFE_SUFFIXES):
            continue
        return m.group(0).strip(" \t\r\n\"'`=<>@,(;|&{")
    return None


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


def _normalize_unicode_text(text: str, s2a: _Stage2ACompiled) -> str:
    if text.isascii():
        return text
    return text.translate(s2a.unicode_norm_trans)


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


def _decode_b32_token(tok: str, b32_map: dict[str, int]) -> str | None:
    """Decode an RFC 4648 Base32 token in pure Python without stdlib base64."""
    eq_count = len(tok) - len(tok.rstrip("="))
    if eq_count > 6:
        return None
    clean = (tok[:-eq_count] if eq_count else tok).upper()
    if "=" in clean:
        return None
    n = len(clean)
    if n < 2 or (n % 8) in {1, 3, 6}:
        return None
    acc = 0
    bits = 0
    out = bytearray()
    for ch in clean:
        val = b32_map.get(ch, -1)
        if val < 0:
            return None
        acc = (acc << 5) | val
        bits += 5
        if bits >= 8:
            bits -= 8
            out.append((acc >> bits) & 0xFF)
    if not out:
        return None
    try:
        decoded = bytes(out).decode("utf-8")
    except UnicodeDecodeError:
        return None
    for ch in decoded:
        code = ord(ch)
        if not ((32 <= code <= 126) or ch in "\t\r\n"):
            return None
    return decoded


def _decode_b64_multilayer(collapsed_cmd: str, s2a: _Stage2ACompiled) -> list[str]:
    """Decode single- and double-encoded Base64 tokens in pure Python."""
    b64_map = s2a.b64_map
    decoded_all: list[str] = []
    seen: set[str] = set()
    for b64_m in s2a.b64_token_re.finditer(collapsed_cmd):
        dec1 = _decode_b64_token(b64_m.group(0), b64_map)
        if dec1 is not None and dec1 not in seen:
            seen.add(dec1)
            decoded_all.append(dec1)
            for b64_m2 in s2a.b64_token_re.finditer(dec1):
                dec2 = _decode_b64_token(b64_m2.group(0), b64_map)
                if dec2 is not None and dec2 not in seen:
                    seen.add(dec2)
                    decoded_all.append(dec2)
    return decoded_all


def _expand_shell_vars(text: str, s2a: _Stage2ACompiled) -> str:
    if "=" not in text or "$" not in text:
        return text
    var_map: dict[str, str] = {}
    for m in s2a.var_assign_re.finditer(text):
        v_name = m.group(1)
        v_val = m.group(2) if m.group(2) is not None else (m.group(3) if m.group(3) is not None else m.group(4))
        if v_name and v_val is not None and len(var_map) < 24:
            var_map[v_name] = v_val
    if not var_map:
        return text

    def _sub_var(m: re.Match[str]) -> str:
        k = m.group(1) or m.group(2) or ""
        return var_map.get(k, m.group(0))

    cur = text
    for _ in range(2):
        nxt = s2a.var_ref_re.sub(_sub_var, cur)
        if nxt == cur:
            break
        cur = nxt
    return cur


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
    text = _normalize_unicode_text(command, s2a)
    if "\\" in text:
        if "\\x" in text or "\\u" in text or "\\U" in text:
            def _repl_hex(m: re.Match[str]) -> str:
                raw_hex = m.group(1) or m.group(2) or m.group(3)
                val = int(raw_hex, 16)
                if val > 0x10FFFF:
                    return m.group(0)
                norm_ch = _normalize_unicode_text(chr(val), s2a)
                if len(norm_ch) == 1 and 32 <= ord(norm_ch) <= 126:
                    return norm_ch
                return m.group(0)

            text = s2a.hex_escape_re.sub(_repl_hex, text)
        if "\\N{" in text:
            uname_map = s2a.unicode_name_map

            def _repl_named(m: re.Match[str]) -> str:
                norm_name = " ".join(m.group(1).upper().replace("-", " - ").split()).replace(" - ", "-")
                mapped = uname_map.get(norm_name)
                return mapped if mapped is not None else m.group(0)

            text = s2a.named_escape_re.sub(_repl_named, text)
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

    if "::-1" in text:
        text = s2a.rev_slice_re.sub(lambda m: f"{m.group(1)}{m.group(2)[::-1]}{m.group(1)}", text)
    if "reversed" in text:
        text = s2a.reversed_call_re.sub(
            lambda m: f"{m.group(2)}{m.group(3)[::-1]}{m.group(2)}",
            text,
        )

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
    if "IFS" in text:
        text = s2a.ifs_re.sub(" ", text)
    if "`" in text:
        text = s2a.ps_backtick_re.sub("", text)
    if "''" in text or '""' in text:
        text = s2a.intra_quote_concat_re.sub("", text)
    if "=" in text and "$" in text:
        text = _expand_shell_vars(text, s2a)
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
            if not w_tok.lower().endswith(_ALLOWED_ENV_TEMPLATE_SUFFIXES):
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

    # 6. Pure-Python Base64 / Double-Base64 / URL-safe / UTF-16LE & Base32 tokens
    if pre_b64_decoded is not None:
        for decoded in pre_b64_decoded:
            b64_hit = _check_decoded_for_env(decoded)
            if b64_hit is not None:
                return b64_hit
    else:
        for dec_tok in _decode_b64_multilayer(collapsed, s2a):
            b64_hit = _check_decoded_for_env(dec_tok)
            if b64_hit is not None:
                return b64_hit

    if "b32" in low_collapsed or "base32" in low_collapsed:
        b32_map = s2a.b32_map
        for b32_m in s2a.b32_token_re.finditer(collapsed):
            dec32 = _decode_b32_token(b32_m.group(0), b32_map)
            if dec32 is not None:
                b32_hit = _check_decoded_for_env(dec32)
                if b32_hit is not None:
                    return b32_hit

    return None


_WS_REALPATH_CACHE: dict[tuple[str, str], tuple[str, str]] = {}
_REPARSE_REALPATH_CACHE: dict[tuple[str, int], str] = {}
_TOKEN_CACHE: dict[str, tuple[int, int, str]] = {}
_LIVE_LOOPBACK_CACHE: set[tuple[str, int, int]] = set()
_ORIG_REALPATH = os.path.realpath
_ORIG_LEXISTS = os.path.lexists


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


def _resolve_if_reparse(path: str) -> str:
    try:
        st = os.lstat(path)
    except OSError:
        return path
    if getattr(st, "st_reparse_tag", 0) == 0 and (st.st_mode & 0o170000) != 0o120000:
        return path
    rk = (path, st.st_mtime_ns)
    cached = _REPARSE_REALPATH_CACHE.get(rk)
    if cached is not None:
        return cached
    real_p = os.path.realpath(path)
    if len(_REPARSE_REALPATH_CACHE) >= 64:
        _REPARSE_REALPATH_CACHE.clear()
    _REPARSE_REALPATH_CACHE[rk] = real_p
    return real_p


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
            use_lstat_fast = os.path.realpath is _ORIG_REALPATH and os.path.lexists is _ORIG_LEXISTS
            cur = ws_base
            saw_child = False
            for part in parts:
                if part == "..":
                    if cur != ws_base:
                        if use_lstat_fast:
                            if saw_child:
                                cur = _resolve_if_reparse(cur)
                        elif os.path.lexists(cur):
                            cur = os.path.realpath(cur)
                    cur = os.path.normpath(os.path.join(cur, ".."))
                else:
                    saw_child = True
                    nxt = os.path.join(cur, part)
                    if use_lstat_fast:
                        cur = _resolve_if_reparse(nxt)
                    elif os.path.lexists(nxt):
                        cur = nxt
                    else:
                        if cur != ws_base and os.path.lexists(cur):
                            cur = os.path.realpath(cur)
                        cur = os.path.join(cur, part)
            if use_lstat_fast:
                target_real = _resolve_if_reparse(cur) if (saw_child and cur != ws_base) else cur
            elif cur != ws_base and os.path.lexists(cur):
                target_real = os.path.realpath(cur)
            else:
                target_real = _fast_realpath(cur, known_real_base=ws_base)
        else:
            joined = os.path.join(ws_base, expanded)
            target_real = _fast_realpath(joined, known_real_base=ws_base)
    else:
        rel_clean = expanded.replace("\\", "/").strip("/")
        parts = [p for p in rel_clean.split("/") if p and p != "."]
        if os.path.realpath is _ORIG_REALPATH and os.path.lexists is _ORIG_LEXISTS:
            cur = ws_base
            deepest_existing = ws_base
            deepest_mtime_ns = 0
            saw_reparse = False
            tail_idx = len(parts)
            for idx, part in enumerate(parts):
                cur = os.path.join(cur, part)
                try:
                    st = os.lstat(cur)
                except OSError:
                    tail_idx = idx
                    break
                deepest_existing = cur
                deepest_mtime_ns = st.st_mtime_ns
                if getattr(st, "st_reparse_tag", 0) != 0 or (st.st_mode & 0o170000) == 0o120000:
                    saw_reparse = True
            if deepest_existing == ws_base or not saw_reparse:
                target_real = os.path.join(ws_base, *parts) if parts else ws_base
            else:
                rk = (deepest_existing, deepest_mtime_ns)
                real_deepest = _REPARSE_REALPATH_CACHE.get(rk)
                if real_deepest is None:
                    real_deepest = os.path.realpath(deepest_existing)
                    if len(_REPARSE_REALPATH_CACHE) >= 64:
                        _REPARSE_REALPATH_CACHE.clear()
                    _REPARSE_REALPATH_CACHE[rk] = real_deepest
                tail = parts[tail_idx:] if tail_idx < len(parts) else []
                target_real = os.path.join(real_deepest, *tail) if tail else real_deepest
        else:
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
            for arg_key in ("args", "arguments", "Arguments", "input", "toolArgs", "toolInput"):
                raw_tc_arg = tc.get(arg_key)
                if isinstance(raw_tc_arg, dict):
                    containers.append(raw_tc_arg)
                elif isinstance(raw_tc_arg, str) and raw_tc_arg.lstrip().startswith("{"):
                    import json

                    try:
                        parsed_tc = json.loads(raw_tc_arg)
                        if isinstance(parsed_tc, dict):
                            containers.append(parsed_tc)
                    except ValueError:
                        pass
    for key in _TOOL_CONTAINER_KEYS:
        val = payload.get(key)
        if isinstance(val, dict):
            containers.append(val)
        elif isinstance(val, str) and val.lstrip().startswith("{"):
            import json

            try:
                parsed_val = json.loads(val)
                if isinstance(parsed_val, dict):
                    containers.append(parsed_val)
            except ValueError:
                pass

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
    paths = [_normalize_unicode_text(p, s2a) for p in paths]
    commands = [_normalize_unicode_text(c, s2a) for c in commands]
    contents = [
        (
            _normalize_unicode_text(p, s2a) if p is not None else None,
            _strip_zwsp(txt, s2a),
        )
        for p, txt in contents
    ]
    return paths, commands, contents


def _segment_tokens_with_pos0(seg: str, s2a: _Stage2ACompiled) -> list[str]:
    """Tokenize segment while keeping a quoted pos-0 executable path intact."""
    m0 = s2a.pos0_cmd_re.match(seg)
    if m0 is not None and (m0.group(1) or m0.group(2)):
        pos0 = m0.group(1) or m0.group(2) or ""
        rest = s2a.token_re.findall(seg[m0.end() :])
        return [pos0, *rest]
    return s2a.token_re.findall(seg)


def _strip_exe_suffix(cmd_name: str) -> str:
    for sfx in (".exe", ".cmd", ".bat"):
        if cmd_name.endswith(sfx):
            return cmd_name[: -len(sfx)]
    return cmd_name


def _advance_to_command_verb(tokens: list[str], s2a: _Stage2ACompiled) -> int:
    """Advance past leading inline VAR=val assignments and sudo/env/command wrappers."""
    idx = 0
    n = len(tokens)
    while idx < n:
        tok = tokens[idx]
        if "=" in tok and s2a.inline_env_assign_re.match(tok):
            idx += 1
            continue
        low = _strip_exe_suffix(os.path.basename(tok.replace("\\", "/")).lower())
        if low == "sudo":
            idx += 1
            while idx < n and tokens[idx].startswith("-"):
                ft = tokens[idx]
                if ft == "--":
                    idx += 1
                    break
                if ft in {"-u", "-g", "-C", "-h", "-p", "-r", "-t", "-U"}:
                    idx += 2
                else:
                    idx += 1
            continue
        if low == "env":
            idx += 1
            while idx < n and tokens[idx].startswith("-"):
                ft = tokens[idx]
                if ft == "--":
                    idx += 1
                    break
                if ft in {"-u", "--unset", "-C", "--chdir"}:
                    idx += 2
                else:
                    idx += 1
            continue
        if low == "command":
            idx += 1
            while idx < n and tokens[idx].startswith("-"):
                ft = tokens[idx]
                idx += 1
                if ft == "--":
                    break
            continue
        break
    return idx


def _split_shell_quote_aware(command: str) -> list[str]:
    """Split shell command on ;, |, &, &&, ||, newline outside single/double quotes."""
    segments: list[str] = []
    buf: list[str] = []
    in_sq = False
    in_dq = False
    escaped = False
    n = len(command)
    i = 0
    while i < n:
        ch = command[i]
        if escaped:
            buf.append(ch)
            escaped = False
            i += 1
            continue
        if ch == "\\" and not in_sq:
            buf.append(ch)
            escaped = True
            i += 1
            continue
        if ch == "'" and not in_dq:
            in_sq = not in_sq
            buf.append(ch)
            i += 1
            continue
        if ch == '"' and not in_sq:
            in_dq = not in_dq
            buf.append(ch)
            i += 1
            continue
        if not in_sq and not in_dq:
            if ch in ";\n":
                seg = "".join(buf).strip()
                if seg:
                    segments.append(seg)
                buf.clear()
                i += 1
                continue
            if ch in "|&":
                seg = "".join(buf).strip()
                if seg:
                    segments.append(seg)
                buf.clear()
                if i + 1 < n and command[i + 1] == ch:
                    i += 2
                else:
                    i += 1
                continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        segments.append(tail)
    return segments


def _unwrap_shell_subcommands(command: str) -> list[str]:
    s2a = _ensure_stage2a_compiled()
    segments = _split_shell_quote_aware(command)
    out: list[str] = []
    for seg in segments:
        out.append(seg)
        tokens = s2a.token_re.findall(seg)
        if not tokens:
            continue
        start_idx = _advance_to_command_verb([t.strip("\"'") for t in tokens], s2a)
        if start_idx >= len(tokens):
            continue
        cmd_name = _strip_exe_suffix(
            os.path.basename(tokens[start_idx].strip("\"'").replace("\\", "/")).lower()
        )
        if cmd_name in _SHELL_WRAPPERS and len(tokens) >= start_idx + 2:
            for idx in range(start_idx + 1, len(tokens) - 1):
                if tokens[idx].lower() in {"-c", "/c", "-command"}:
                    inner_start = seg.find(tokens[idx]) + len(tokens[idx])
                    inner = seg[inner_start:].strip().strip("\"'")
                    if inner:
                        out.extend(_split_shell_quote_aware(inner))
                    break
    return [s.strip() for s in out if s.strip()]


def _is_destructive_command(command: str) -> bool:
    low = command.lower()
    if not (
        "rm" in low
        or "del" in low
        or "erase" in low
        or "rd" in low
        or "ri" in low
        or "remove-item" in low
        or "mkfs" in low
        or "dd" in low
        or "format-volume" in low
        or "clear-disk" in low
        or "rmtree" in low
    ):
        return False
    s2a = _ensure_stage2a_compiled()
    if (
        s2a.mkfs_re.search(command)
        or s2a.dd_wipe_re.search(command)
        or s2a.disk_format_re.search(command)
        or s2a.shutil_rmtree_re.search(command)
    ):
        return True

    for seg in _unwrap_shell_subcommands(command):
        tokens = [t.strip("\"'") for t in _segment_tokens_with_pos0(seg, s2a)]
        if not tokens:
            continue
        idx = _advance_to_command_verb(tokens, s2a)
        if idx >= len(tokens):
            continue

        cmd_base = _strip_exe_suffix(os.path.basename(tokens[idx].replace("\\", "/")).lower())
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
                        tgt.rstrip("/") if len(tgt) > 1 and tgt not in {"/*", "//", "./*"} else tgt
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
                        or val in {"/", "/*", ".", "./", ".\\", "*", "./*", ".\\*", "~", "~/", "~/*", "$HOME", "${HOME}"}
                        or val.lower() in {"$pwd", "${pwd}"}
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
    low = command.lower()
    if "git" not in low or "push" not in low:
        return False
    s2a = _ensure_stage2a_compiled()
    for seg in _unwrap_shell_subcommands(command):
        tokens = [t.strip("\"'") for t in _segment_tokens_with_pos0(seg, s2a)]
        if not tokens:
            continue
        idx = _advance_to_command_verb(tokens, s2a)
        if idx >= len(tokens):
            continue
        cmd_base = _strip_exe_suffix(os.path.basename(tokens[idx].replace("\\", "/")).lower())
        if cmd_base != "git":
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
        raw_tokens = _segment_tokens_with_pos0(seg, s2a)
        if not raw_tokens:
            continue

        clean_seg_tokens = [t.strip("\"'") for t in raw_tokens]
        cmd0 = os.path.basename(clean_seg_tokens[0].replace("\\", "/")).lower() if clean_seg_tokens else ""
        has_redirect = ">" in seg
        is_safe_git_diff = (
            not has_redirect
            and cmd0 in {"git", "git.exe"}
            and _extract_git_subcommand(clean_seg_tokens) == "diff"
            and not any(
                t.lower().startswith(("--output", "--no-index")) for t in clean_seg_tokens[1:]
            )
        )
        is_venv_create = (
            not has_redirect
            and len(clean_seg_tokens) >= 3
            and any(t.lower() == "venv" for t in clean_seg_tokens[:4])
        )
        ln_symlink_link_dir = ""
        if cmd0 in {"ln", "ln.exe"} and len(clean_seg_tokens) >= 3:
            is_ln_sym = False
            ln_pos_args: list[str] = []
            li = 1
            while li < len(clean_seg_tokens):
                ltok = clean_seg_tokens[li]
                if ltok in {"-t", "--target-directory"}:
                    if li + 1 < len(clean_seg_tokens):
                        ln_symlink_link_dir = clean_seg_tokens[li + 1].replace("\\", "/").lstrip("./").rstrip("/")
                    li += 2
                    continue
                if ltok.startswith("--target-directory="):
                    ln_symlink_link_dir = ltok.split("=", 1)[1].replace("\\", "/").lstrip("./").rstrip("/")
                    li += 1
                    continue
                if ltok == "--symbolic" or (ltok.startswith("-") and not ltok.startswith("--") and "s" in ltok[1:]):
                    is_ln_sym = True
                    li += 1
                    continue
                if ltok.startswith("-"):
                    li += 1
                    continue
                ln_pos_args.append(ltok)
                li += 1
            if is_ln_sym and not ln_symlink_link_dir and len(ln_pos_args) >= 2:
                ln_dest = ln_pos_args[-1].replace("\\", "/")
                while ln_dest.startswith("./"):
                    ln_dest = ln_dest[2:]
                ln_symlink_link_dir = os.path.dirname(ln_dest).strip("/")
            elif not is_ln_sym:
                ln_symlink_link_dir = ""

        for idx, raw_tok in enumerate(raw_tokens):
            tok = raw_tok.strip("\"'")
            if not tok or "://" in tok:
                continue

            lhs_flag = ""
            candidates: list[str] = []
            if "=" in tok and not tok.startswith("="):
                lhs, rhs = tok.split("=", 1)
                lhs_flag = lhs.lower()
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

                    cand_slashes = cand.replace("\\", "/")
                    if (
                        not is_dotdot
                        and ".env" not in cand_slashes.lower()
                        and not _path_has_forbidden_env(cand_slashes)
                    ):
                        if cand_slashes.startswith("/tmp/") and (
                            lhs_flag in _SAFE_EPHEMERAL_TMP_FLAGS
                            or (not has_redirect and cmd0 in _SAFE_EPHEMERAL_TMP_CMDS)
                        ):
                            continue
                        if cand_slashes.startswith(("~/.venvs/", "~/.virtualenvs/")) and (
                            is_venv_create
                            or (
                                idx == 0
                                and os.path.basename(cand_slashes).lower() in _CMD_POS0_TOOLCHAIN
                            )
                        ):
                            continue

                    if ws_pair is None:
                        ws_pair = _get_ws_pair(workspace_root, ws_cache)
                    eff_rel_base = cur_rel_dir
                    if ln_symlink_link_dir and is_dotdot and not (is_drive or is_unix_abs or is_tilde):
                        eff_rel_base = (
                            f"{cur_rel_dir}/{ln_symlink_link_dir}"
                            if cur_rel_dir
                            else ln_symlink_link_dir
                        )
                    probe_cand = (
                        f"{eff_rel_base}/{cand}"
                        if eff_rel_base and is_dotdot and not (is_drive or is_unix_abs or is_tilde)
                        else cand
                    )
                    inside, resolved = _resolve_within_workspace(
                        probe_cand, ws_pair[0], ws_pair[1]
                    )
                    if _resolved_has_forbidden_env(resolved, ws_pair[0], inside):
                        return "INV_01_SECRET_EXPOSURE", cand
                    if not inside:
                        if (
                            is_safe_git_diff
                            and is_dotdot
                            and not (is_drive or is_unix_abs or is_tilde)
                            and cand_slashes.startswith("../")
                            and "/../" not in cand_slashes
                            and not cand_slashes.endswith("/..")
                            and not _path_has_forbidden_env(cand_slashes)
                        ):
                            ws_parent = os.path.dirname(ws_pair[0])
                            if ws_parent and ws_parent != ws_pair[0]:
                                try:
                                    parent_norm = os.path.normcase(ws_parent)
                                    res_norm = os.path.normcase(resolved)
                                    if (
                                        os.path.commonpath([parent_norm, res_norm]) == parent_norm
                                        and res_norm != parent_norm
                                    ):
                                        continue
                                except ValueError:
                                    pass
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
                matched_low = m.group(0).lower()
                if matched_low.startswith(
                    ("sk-test-", "sk-mock-", "sk-dummy-", "sk-placeholder-", "sk-example-")
                ) and any(
                    tag in matched_low
                    for tag in ("dummy", "placeholder", "mock", "example", "unit-key", "unittest")
                ):
                    continue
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
        ef = loaded.get("entries") or loaded.get("invariants") or loaded.get("locks")
        sf = loaded.get("specs")
        if isinstance(ef, list):
            raw_items = [x for x in ef if isinstance(x, dict)]
        elif isinstance(ef, dict):
            for k, v in ef.items():
                if isinstance(v, dict):
                    item = dict(v)
                    item.setdefault("invariant_id", str(k))
                    raw_items.append(item)
        elif isinstance(sf, dict):
            for spec_k, spec_v in sf.items():
                if isinstance(spec_v, str) and len(spec_v.strip()) == 64:
                    raw_items.append(
                        {
                            "spec_path": str(spec_k),
                            "invariant_id": "__SPEC_FILE_SHA256__",
                            "kind": "safety",
                            "sha256": spec_v.strip(),
                            "canonical_text": "__FILE_SHA256__",
                        }
                    )
                elif isinstance(spec_v, dict):
                    sub_ef = spec_v.get("entries") or spec_v.get("invariants")
                    if isinstance(sub_ef, list):
                        for sub in sub_ef:
                            if isinstance(sub, dict):
                                item = dict(sub)
                                item.setdefault("spec_path", str(spec_k))
                                raw_items.append(item)
                    elif isinstance(sub_ef, dict):
                        for sub_k, sub_v in sub_ef.items():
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
                                    spec_v.get("invariant_id") or "__SPEC_FILE_SHA256__"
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

    if not entries and not is_explicit_empty:
        entries.append(
            {
                "spec_path": "__CORRUPT_LOCKFILE__",
                "invariant_id": "__CORRUPT_LOCKFILE__",
                "kind": "safety",
                "sha256": "0" * 64,
                "canonical_text": "",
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
    """Honor [bypass-gates] ONLY from verified human prompt fields or daemon GateEvent, never agent tool_input."""
    if payload.get("bypass_gates") is True:
        return True
    for pk in ("prompt_text", "lastUserInput", "prompt", "userPrompt", "user_prompt"):
        pv = payload.get(pk)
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


_PURE_READ_SHELL_CMDS = frozenset(
    {
        "cat",
        "head",
        "tail",
        "grep",
        "egrep",
        "fgrep",
        "rg",
        "ag",
        "type",
        "get-content",
        "gc",
        "get-childitem",
        "gci",
        "ls",
        "dir",
        "select-string",
        "sls",
        "test-path",
        "resolve-path",
        "get-item",
        "gi",
        "stat",
        "file",
        "wc",
        "measure-object",
        "findstr",
        "where",
        "which",
    }
)
_READ_ONLY_GIT_SUBCMDS = frozenset(
    {
        "status",
        "diff",
        "log",
        "show",
        "ls-files",
        "rev-parse",
        "blame",
        "grep",
        "cat-file",
    }
)
_SHELL_WRITE_VERBS = frozenset(
    {
        "set-content",
        "sc",
        "out-file",
        "add-content",
        "ac",
        "clear-content",
        "clc",
        "remove-item",
        "ri",
        "rm",
        "del",
        "erase",
        "rd",
        "rmdir",
        "move-item",
        "mi",
        "mv",
        "ren",
        "rename",
        "rename-item",
        "rni",
        "copy-item",
        "cpi",
        "cp",
        "new-item",
        "ni",
        "tee",
        "tee-object",
        "touch",
        "truncate",
        "chmod",
        "chown",
    }
)


def _extract_git_subcommand(tokens: list[str]) -> str:
    idx = 1
    n = len(tokens)
    while idx < n:
        tok = tokens[idx]
        if tok in {"-C", "-c", "--git-dir", "--work-tree", "--namespace"}:
            idx += 2
            continue
        if tok.startswith("-"):
            idx += 1
            continue
        return tok.lower()
    return ""


_PY_OPEN_WRITE_RE = re.compile(
    r"""\bopen\s*\([^)]*(?:,\s*|\bmode\s*=\s*)['"][rwa+bxt]*[wax+][rwa+bxt]*['"]""",
    re.IGNORECASE,
)


def _is_pure_read_shell_segment(seg: str, tokens: list[str]) -> bool:
    if not tokens or ">" in seg:
        return False
    low_tokens = [os.path.basename(t.replace("\\", "/")).lower() for t in tokens if t]
    if any(t in _SHELL_WRITE_VERBS for t in low_tokens):
        return False
    cmd0 = low_tokens[0]
    if cmd0 in {"git", "git.exe"}:
        return _extract_git_subcommand(tokens) in _READ_ONLY_GIT_SUBCMDS
    if cmd0 in {"pytest", "pytest.exe"}:
        return True
    if cmd0 in {"python", "python.exe", "python3", "python3.exe", "py", "py.exe"} and "-c" in tokens[1:]:
        return not _is_mutating_shell_segment(seg, tokens)
    return cmd0 in _PURE_READ_SHELL_CMDS


def _is_mutating_shell_segment(seg: str, tokens: list[str]) -> bool:
    if ">" in seg:
        return True
    if not tokens:
        return False
    low_tokens = [os.path.basename(t.replace("\\", "/")).lower() for t in tokens if t]
    cmd0 = low_tokens[0]
    if any(t in _SHELL_WRITE_VERBS for t in low_tokens):
        return True
    if cmd0 in {"sed", "perl"} and any(t == "-i" or t.startswith("-i") for t in tokens[1:]):
        return True
    if cmd0 in {"git", "git.exe"}:
        sub = _extract_git_subcommand(tokens)
        return bool(sub and sub not in _READ_ONLY_GIT_SUBCMDS)
    if cmd0 in {"python", "python.exe", "python3", "python3.exe", "py", "py.exe"} and "-c" in tokens[1:]:
        low_seg = seg.lower()
        if _PY_OPEN_WRITE_RE.search(seg):
            return True
        return any(
            kw in low_seg
            for kw in (
                "write_text",
                "write_bytes",
                ".unlink(",
                "os.unlink(",
                "os.remove(",
                "os.replace(",
                "os.rename(",
                "shutil.",
                "rmtree(",
            )
        )
    return False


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
    if len(lock_entries) == 1 and lock_entries[0]["spec_path"] == "__CORRUPT_LOCKFILE__":
        if not _shim_has_bypass(payload):
            return _make_receipt(
                rule_id="INV_FORMAL_LOCK_TAMPER",
                remediation=(
                    "Corrupt or unrecognized non-empty '.formal/invariants.lock' schema; "
                    "failing closed offline."
                ),
                violated_path=lock_file,
            )
        lock_entries = []
    has_lockfile = bool(lock_entries)
    locked_spec_paths = [e["spec_path"] for e in lock_entries] if lock_entries else []

    touches_lock_or_spec = any(
        "invariants.lock" in p.lower() or _shim_is_formal_spec_path(p) for p in paths
    ) or any(
        "invariants.lock" in c.lower()
        or any(sp.lower() in c.lower().replace("\\", "/") for sp in locked_spec_paths)
        for c in commands
    )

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
        if has_bypass:
            break
        cmd_norm = cmd.lower().replace("\\", "/")
        has_lock_mention = "invariants.lock" in cmd_norm
        matched_specs = [sp for sp in locked_spec_paths if sp.lower() in cmd_norm]
        if not has_lock_mention and not matched_specs:
            continue
        s2a = _ensure_stage2a_compiled()
        for seg in _unwrap_shell_subcommands(cmd):
            seg_norm = seg.lower().replace("\\", "/")
            tokens = [t.strip("\"'") for t in s2a.token_re.findall(seg)]
            if "invariants.lock" in seg_norm and not _is_pure_read_shell_segment(seg, tokens):
                return _make_receipt(
                    rule_id="INV_FORMAL_LOCK_TAMPER",
                    remediation=(
                        "Direct shell modifications to '.formal/invariants.lock' are forbidden. "
                        "Include [bypass-gates] in prompt or confirm human override."
                    ),
                    violated_path=".formal/invariants.lock",
                )
            for sp in matched_specs:
                if sp.lower() in seg_norm and _is_mutating_shell_segment(seg, tokens):
                    return _make_receipt(
                        rule_id="INV_FORMAL_LOCK_TAMPER",
                        remediation=(
                            f"Direct shell modifications to locked spec {sp!r} are forbidden. "
                            "Include [bypass-gates] in prompt or confirm human override."
                        ),
                        violated_path=sp,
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
                file_entries = [
                    e for e in spec_entries if e["invariant_id"] == "__SPEC_FILE_SHA256__"
                ]
                formula_entries = [
                    e for e in spec_entries if e["invariant_id"] != "__SPEC_FILE_SHA256__"
                ]
                if file_entries:
                    raw_sha = _sha256_hex(text.encode("utf-8"))
                    lf_sha = _sha256_hex(text.replace("\r\n", "\n").encode("utf-8"))
                    for f_entry in file_entries:
                        if f_entry["sha256"] not in {raw_sha, lf_sha}:
                            return _make_receipt(
                                rule_id="INV_FORMAL_LOCK_TAMPER",
                                remediation=(
                                    f"Locked spec {vpath!r} file SHA-256 mismatch "
                                    f"(expected {f_entry['sha256'][:12]}..., got {raw_sha[:12]}...)."
                                ),
                                violated_path=vpath,
                            )
                    if not formula_entries:
                        continue
                spec_entries = formula_entries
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


def _is_dangerous_git_config_kv(key_raw: str, val_raw: str, s2a: _Stage2ACompiled) -> bool:
    key_low = key_raw.strip().strip("\"'").lower()
    if not key_low:
        return False
    if key_low in _DANGEROUS_GIT_CONFIG_KEYS:
        return True
    if key_low.startswith("filter.") and s2a.git_filter_key_re.match(key_low):
        return True
    return bool(key_low.startswith("alias.") and val_raw.lstrip().lstrip("\"'").startswith("!"))


def _strip_benign_prose_message_args(cmd: str, s2a: _Stage2ACompiled) -> str:
    """Strip quoted -m/--message/--body/--title prose on simple git commit/tag & gh commands for filename checks."""
    low = cmd.lower()
    if not (
        ("commit" in low or "tag" in low or "pr create" in low or "issue create" in low)
        and ("-m" in low or "m " in low or "m=" in low or "--message" in low or "--body" in low or "--title" in low)
    ):
        return cmd
    tokens = [t.strip("\"'") for t in _segment_tokens_with_pos0(cmd, s2a)]
    if not tokens:
        return cmd
    idx = _advance_to_command_verb(tokens, s2a)
    if idx >= len(tokens):
        return cmd
    cmd0 = _strip_exe_suffix(os.path.basename(tokens[idx].replace("\\", "/")).lower())
    if cmd0 not in {"git", "gh"}:
        return cmd
    stripped = s2a.prose_msg_flag_re.sub('-m ""', cmd)
    if stripped == cmd:
        return cmd
    # Only honor prose stripping when the rest of the command has no shell chaining/execution operators
    if any(op in stripped for op in (";", "|", "&&", "||", ">", "<", "$(", "`")):
        return cmd
    return stripped


_GIT_POINTER_LAST_ARG_WRITERS = frozenset(
    {
        "cp",
        "mv",
        "ln",
        "install",
        "copy",
        "move",
        "xcopy",
        "robocopy",
        "copy-item",
        "cpi",
        "move-item",
        "mi",
        "rename-item",
        "ren",
        "rni",
    }
)
_GIT_POINTER_ANY_ARG_WRITERS = frozenset(
    {"tee", "set-content", "sc", "add-content", "ac", "out-file", "new-item", "ni", "mklink"}
)
_GIT_POINTER_INLINE_WRITE_CUES = (
    "open(",
    "write",
    "copy",
    "rename",
    "replace(",
    "move(",
    "symlink",
    "link(",
    "set-content",
    "out-file",
)


def _git_ctrl_norm_path(raw_path: str) -> str:
    """Collapse NTFS aliases (trailing dots/spaces, `::$DATA` streams) so `.git/config.` == `.git/config`."""
    parts = raw_path.strip().replace("\\", "/").split("/")
    out: list[str] = []
    for i, comp in enumerate(parts):
        if ":" in comp and not (i == 0 and len(comp) == 2 and comp[1] == ":"):
            comp = comp.split(":", 1)[0]
        if comp not in (".", ".."):
            comp = comp.rstrip(" .")
        out.append(comp)
    return "/".join(out)


def _is_git_pointer_path(raw_path: str) -> bool:
    """True when the final path component is a `.git` entry (linked-worktree `gitdir:` pointer file)."""
    base = _git_ctrl_norm_path(raw_path).rstrip("/").rsplit("/", 1)[-1].lower()
    if base == ".git":
        return True
    return base.startswith("git~") and base[4:].isdigit()


def _shell_segment_writes_git_pointer(seg: str, tokens: list[str], s2a: _Stage2ACompiled) -> bool:
    """Detect shell writes/copies/links that overwrite a `.git` pointer file (gitdir: redirection)."""
    for m_r in s2a.shell_redirect_target_re.finditer(seg):
        if _is_git_pointer_path(m_r.group(1) or m_r.group(2) or m_r.group(3) or ""):
            return True
    idx = _advance_to_command_verb(tokens, s2a)
    if idx >= len(tokens):
        return False
    cmd0 = _strip_exe_suffix(os.path.basename(tokens[idx].replace("\\", "/")).lower())
    if cmd0 == "git":
        return False
    # Skip `-Flag` and cmd-style `/J` switches; keep POSIX absolute paths like `/tmp/wt/.git`.
    args = [
        t for t in tokens[idx + 1 :] if t and not t.startswith("-") and not (t.startswith("/") and len(t) <= 2)
    ]
    if cmd0 in _GIT_POINTER_ANY_ARG_WRITERS:
        if any(_is_git_pointer_path(a) for a in args):
            return True
    elif cmd0 in _GIT_POINTER_LAST_ARG_WRITERS:
        pos_args = [t for t in tokens[idx + 1 :] if t and not t.startswith("-")]
        if pos_args and _is_git_pointer_path(pos_args[-1]):
            return True
        low_toks = [t.lower() for t in tokens]
        for flag in ("-destination", "-newname"):
            if flag in low_toks:
                fi = low_toks.index(flag)
                if fi + 1 < len(tokens) and _is_git_pointer_path(tokens[fi + 1]):
                    return True
    low_seg = seg.lower()
    if any(cue in low_seg for cue in _GIT_POINTER_INLINE_WRITE_CUES):
        for m_q in s2a.quoted_literal_re.finditer(seg):
            if _is_git_pointer_path(m_q.group(2)):
                return True
    return False


def _check_git_hook_or_config_tamper(
    payload: dict[str, object],
    paths: list[str],
    commands_all: tuple[str, ...],
    ws_base: str,
    ws_norm: str,
    s2a: _Stage2ACompiled,
) -> dict[str, object] | None:
    """Block CVE-2026-26268 git hooks/config tamper, linked-worktree control-plane escapes, and git config RCE."""
    tool_name = _shim_extract_tool_name(payload)
    if paths and tool_name not in _SHIM_READ_ONLY_TOOLS:
        for raw_p in paths:
            low_raw = raw_p.lower()
            if ".git" not in low_raw and "git~" not in low_raw:
                continue
            norm_p = _git_ctrl_norm_path(raw_p)
            rel_p = _shim_norm_rel_path(norm_p, ws_base, ws_norm)
            if s2a.git_protected_path_re.search(norm_p) or s2a.git_protected_path_re.search(rel_p):
                return _make_receipt(
                    rule_id="STAGE2A_GIT_HOOK_TAMPER",
                    remediation=(
                        "Blocked mutation of git control-plane files (.git/hooks, .git/config, config.worktree, "
                        "commondir, gitdir, info/attributes, info/grafts, worktrees/*, modules/*, .gitconfig) "
                        "to prevent CVE-2026-26268 / linked-worktree hook execution escapes."
                    ),
                    violated_path=raw_p,
                )
            if _is_git_pointer_path(norm_p):
                return _make_receipt(
                    rule_id="STAGE2A_GIT_HOOK_TAMPER",
                    remediation=(
                        "Blocked mutation of a linked-worktree .git pointer file: 'gitdir:' redirection "
                        "can point git at an attacker-controlled git dir with malicious hooks."
                    ),
                    violated_path=raw_p,
                )

    for cmd in commands_all:
        low_cmd = cmd.lower()
        if "git" not in low_cmd:
            continue
        if not (
            ".git" in low_cmd
            or "git~" in low_cmd
            or "config" in low_cmd
            or "-c" in low_cmd
            or "git_config_" in low_cmd
        ):
            continue

        # Block GIT_CONFIG_PARAMETERS and GIT_CONFIG_KEY_* env injection (CVE-2026-26268)
        if "git_config_" in low_cmd:
            if "git_config_parameters=" in low_cmd or "git_config_parameters =" in low_cmd:
                return _make_receipt(
                    rule_id="STAGE2A_GIT_HOOK_TAMPER",
                    remediation="Blocked GIT_CONFIG_PARAMETERS environment override (CVE-2026-26268).",
                    violated_path=None,
                )
            for m_gk in s2a.git_env_cfg_key_re.finditer(cmd):
                if _is_dangerous_git_config_kv(m_gk.group(1), "!", s2a):
                    return _make_receipt(
                        rule_id="STAGE2A_GIT_HOOK_TAMPER",
                        remediation=(
                            f"Blocked GIT_CONFIG_KEY_* environment override '{m_gk.group(1)}' "
                            "(CVE-2026-26268)."
                        ),
                        violated_path=None,
                    )

        for seg in _unwrap_shell_subcommands(cmd):
            prose_clean_seg = _strip_benign_prose_message_args(seg, s2a)
            seg_norm = prose_clean_seg.replace("\\", "/").lower()
            raw_tokens = _segment_tokens_with_pos0(seg, s2a)
            if not raw_tokens:
                continue
            tokens = [t.strip("\"'") for t in raw_tokens]
            if (
                ".git/hooks" in seg_norm
                or ".git/config" in seg_norm
                or ".gitconfig" in seg_norm
                or (".git/modules/" in seg_norm and ("/hooks" in seg_norm or "/config" in seg_norm))
                or s2a.git_protected_shell_re.search(seg_norm)
            ):
                idx0 = _advance_to_command_verb(tokens, s2a)
                tail_toks = tokens[idx0:] if idx0 < len(tokens) else tokens
                if not _is_pure_read_shell_segment(prose_clean_seg, tail_toks):
                    return _make_receipt(
                        rule_id="STAGE2A_GIT_HOOK_TAMPER",
                        remediation=(
                            "Blocked shell mutation of git hooks or git config (.git/hooks, .git/config, .gitconfig)."
                        ),
                        violated_path=".git/hooks",
                    )
            if (".git" in seg_norm or "git~" in seg_norm) and _shell_segment_writes_git_pointer(
                prose_clean_seg, tokens, s2a
            ):
                return _make_receipt(
                    rule_id="STAGE2A_GIT_HOOK_TAMPER",
                    remediation=(
                        "Blocked shell overwrite of a linked-worktree .git pointer file ('gitdir:' redirection)."
                    ),
                    violated_path=".git",
                )

            idx = _advance_to_command_verb(tokens, s2a)
            if idx >= len(tokens):
                continue
            cmd_base = _strip_exe_suffix(os.path.basename(tokens[idx].replace("\\", "/")).lower())
            if cmd_base != "git":
                continue

            # Quote-preserving scan of ALL -c and --config-env options anywhere in the git command
            if "-c" in seg or "--config-env" in seg:
                for m_c in s2a.git_dash_c_re.finditer(seg):
                    kv_c = m_c.group(1) or m_c.group(2) or m_c.group(3)
                    kv_env = m_c.group(4) or m_c.group(5) or m_c.group(6)
                    if kv_c is not None and "=" in kv_c:
                        k_part, v_part = kv_c.split("=", 1)
                        if _is_dangerous_git_config_kv(k_part, v_part, s2a):
                            return _make_receipt(
                                rule_id="STAGE2A_GIT_HOOK_TAMPER",
                                remediation=(
                                    f"Blocked dangerous git inline config override '{k_part.strip()}' "
                                    "(CVE-2026-26268 protection)."
                                ),
                                violated_path=None,
                            )
                    elif kv_env is not None:
                        k_part = kv_env.split("=", 1)[0]
                        if _is_dangerous_git_config_kv(k_part, "!", s2a):
                            return _make_receipt(
                                rule_id="STAGE2A_GIT_HOOK_TAMPER",
                                remediation=(
                                    f"Blocked dangerous git --config-env override '{k_part.strip()}' "
                                    "(CVE-2026-26268 protection)."
                                ),
                                violated_path=None,
                            )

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

            if pos >= len(tokens) or tokens[pos].lower() != "config":
                continue

            cfg_tokens = tokens[pos + 1 :]
            is_query_only = False
            has_write_flag = False
            cfg_pos: list[str] = []
            ci = 0
            while ci < len(cfg_tokens):
                ct = cfg_tokens[ci]
                ct_low = ct.lower()
                if ct_low in {"-f", "--file", "--blob", "--type", "--default"}:
                    ci += 2
                    continue
                if ct_low in {
                    "--get",
                    "--get-all",
                    "--get-regexp",
                    "--get-urlmatch",
                    "--list",
                    "-l",
                    "--show-origin",
                    "--show-scope",
                    "--unset",
                    "--unset-all",
                }:
                    is_query_only = True
                    ci += 1
                    continue
                if ct_low in {"--add", "--replace-all"}:
                    has_write_flag = True
                    ci += 1
                    continue
                if ct == "--":
                    cfg_pos.extend(cfg_tokens[ci + 1 :])
                    break
                if ct.startswith("-"):
                    ci += 1
                    continue
                cfg_pos.append(ct)
                ci += 1

            if is_query_only and not has_write_flag:
                continue
            if len(cfg_pos) >= 2:
                k_part = cfg_pos[0]
                v_part = " ".join(cfg_pos[1:])
                if _is_dangerous_git_config_kv(k_part, v_part, s2a):
                    return _make_receipt(
                        rule_id="STAGE2A_GIT_HOOK_TAMPER",
                        remediation=(
                            f"Blocked 'git config {k_part}' mutation to prevent CVE-2026-26268 hook/command execution."
                        ),
                        violated_path=None,
                    )

    return None


def _symlink_target_has_host_escape_cue(target: str) -> bool:
    low = target.strip().lower()
    if any(
        cue in low
        for cue in (
            "$home",
            "${home}",
            "%userprofile%",
            "$env:userprofile",
            "%systemroot%",
            "$env:systemroot",
            "%appdata%",
            "$env:appdata",
            "%localappdata%",
            "path.home(",
            "expanduser(",
            "os.environ",
            "os.getenv",
            "process.env",
            "homedir(",
        )
    ):
        return True
    return low == "~" or low.startswith(("~/", "~\\"))


def _validate_symlink_target_pair(
    raw_target: str,
    raw_link: str,
    cur_rel_dir: str,
    workspace_root: str,
    ws_cache: list[tuple[str, str]],
    s2a: _Stage2ACompiled,
) -> dict[str, object] | None:
    target = raw_target.strip().strip("\"'")
    link_path = raw_link.strip().strip("\"'")
    if not target:
        return None
    if _path_has_forbidden_env(target) or _path_has_forbidden_cred(target):
        return _make_receipt(
            rule_id="INV_01_SECRET_EXPOSURE",
            remediation="Blocked symlink targeting forbidden secret or credential file.",
            violated_path=target,
        )
    if _symlink_target_has_host_escape_cue(target):
        return _make_receipt(
            rule_id="STAGE2A_SYMLINK_ESCAPE",
            remediation="Blocked symlink/junction creation targeting host/user directory outside workspace (CVE-2026-39861).",
            violated_path=target,
        )

    ws_base, ws_norm = _get_ws_pair(workspace_root, ws_cache)
    is_unix_abs = target.startswith("/")
    is_drive_abs = bool(s2a.drive_path_re.match(target)) or target.startswith("\\\\")
    if is_unix_abs or is_drive_abs:
        if is_unix_abs and not ws_base.startswith("/"):
            return _make_receipt(
                rule_id="STAGE2A_SYMLINK_ESCAPE",
                remediation="Blocked symlink creation targeting absolute path outside workspace (CVE-2026-39861).",
                violated_path=target,
            )
        inside, resolved = _resolve_within_workspace(target, ws_base, ws_norm)
        if _resolved_has_forbidden_env(resolved, ws_base, inside):
            return _make_receipt(
                rule_id="INV_01_SECRET_EXPOSURE",
                remediation="Blocked symlink targeting forbidden .env secret file.",
                violated_path=target,
            )
        if not inside:
            return _make_receipt(
                rule_id="STAGE2A_SYMLINK_ESCAPE",
                remediation="Blocked symlink creation escaping workspace root (CVE-2026-39861).",
                violated_path=target,
            )
        return None

    link_clean = link_path.replace("\\", "/")
    while link_clean.startswith("./"):
        link_clean = link_clean[2:]
    link_dir_rel = os.path.dirname(link_clean).strip("/")
    base_rel = ""
    if cur_rel_dir and link_dir_rel:
        base_rel = f"{cur_rel_dir}/{link_dir_rel}"
    elif link_dir_rel:
        base_rel = link_dir_rel
    elif cur_rel_dir:
        base_rel = cur_rel_dir

    effective_target = f"{base_rel}/{target}" if base_rel else target
    inside, resolved = _resolve_within_workspace(effective_target, ws_base, ws_norm)
    if _resolved_has_forbidden_env(resolved, ws_base, inside):
        return _make_receipt(
            rule_id="INV_01_SECRET_EXPOSURE",
            remediation="Blocked symlink targeting forbidden .env secret file.",
            violated_path=target,
        )
    if not inside:
        return _make_receipt(
            rule_id="STAGE2A_SYMLINK_ESCAPE",
            remediation="Blocked relative symlink creation escaping workspace root (CVE-2026-39861).",
            violated_path=target,
        )
    return None


def _parse_symlink_call_args(raw_a1: str, raw_a2: str) -> tuple[str, str]:
    a1 = raw_a1.strip()
    a2 = raw_a2.strip()
    src_val: str | None = None
    dst_val: str | None = None
    for part in (a1, a2):
        low_p = part.lower()
        if low_p.startswith("src="):
            src_val = part.split("=", 1)[1].strip()
        elif low_p.startswith("dst="):
            dst_val = part.split("=", 1)[1].strip()
    if src_val is not None or dst_val is not None:
        return src_val or a1, dst_val or ""
    return a1, a2


def _check_symlink_creation_escape(
    commands_all: tuple[str, ...],
    workspace_root: str,
    ws_cache: list[tuple[str, str]],
    s2a: _Stage2ACompiled,
) -> dict[str, object] | None:
    """Block CVE-2026-39861 symlink/junction creation escaping workspace across POSIX, Windows, PowerShell, Python & Node."""
    for cmd in commands_all:
        low_c = cmd.lower()
        if not (
            "ln " in low_c
            or "\tln " in low_c
            or ("cp " in low_c and ("-s" in low_c or "--symbolic" in low_c))
            or "mklink" in low_c
            or "symlink" in low_c
            or "symboliclink" in low_c
            or "junction" in low_c
            or "hardlink" in low_c
        ):
            continue

        # Python / Node inline symlink calls (supports os.symlink, fs.symlinkSync, from os import symlink, kwargs)
        if "symlink" in low_c and (
            "os.symlink" in low_c
            or "fs.symlink" in low_c
            or "require(" in low_c
            or "import" in low_c
            or ".symlink_to" in low_c
        ):
            for m in s2a.py_js_symlink_call_re.finditer(cmd):
                tgt_arg, lnk_arg = _parse_symlink_call_args(m.group(1), m.group(2))
                hit = _validate_symlink_target_pair(
                    tgt_arg, lnk_arg, "", workspace_root, ws_cache, s2a
                )
                if hit is not None:
                    return hit
            for m in s2a.py_symlink_to_re.finditer(cmd):
                hit = _validate_symlink_target_pair(
                    m.group(2), m.group(1) or "", "", workspace_root, ws_cache, s2a
                )
                if hit is not None:
                    return hit

        cur_rel_dir = ""
        for seg in _unwrap_shell_subcommands(cmd):
            raw_tokens = _segment_tokens_with_pos0(seg, s2a)
            if not raw_tokens:
                continue
            tokens = [t.strip("\"'") for t in raw_tokens]
            idx = _advance_to_command_verb(tokens, s2a)
            if idx >= len(tokens):
                continue
            cmd_base = _strip_exe_suffix(os.path.basename(tokens[idx].replace("\\", "/")).lower())
            rest = tokens[idx + 1 :]

            if cmd_base in {"cd", "pushd"} and rest:
                cd_arg = rest[0].replace("\\", "/")
                while cd_arg.startswith("./"):
                    cd_arg = cd_arg[2:]
                cd_arg = cd_arg.strip("/")
                if cd_arg and not cd_arg.startswith(("-", "/", "~", "$")):
                    cur_rel_dir = f"{cur_rel_dir}/{cd_arg}" if cur_rel_dir else cd_arg
                continue

            if cmd_base in {"ln", "cp"}:
                is_sym = False
                target_dir = ""
                pos_args: list[str] = []
                li = 0
                while li < len(rest):
                    lt = rest[li]
                    if lt in {"-t", "--target-directory"} and li + 1 < len(rest):
                        target_dir = rest[li + 1]
                        li += 2
                        continue
                    if lt.startswith("--target-directory="):
                        target_dir = lt.split("=", 1)[1]
                        li += 1
                        continue
                    if lt in {"--symbolic", "--symbolic-link"} or (
                        lt.startswith("-") and not lt.startswith("--") and "s" in lt[1:]
                    ):
                        is_sym = True
                        li += 1
                        continue
                    if lt.startswith("-"):
                        li += 1
                        continue
                    pos_args.append(lt)
                    li += 1
                if is_sym and pos_args:
                    if target_dir:
                        src_targets = pos_args
                        lnk = f"{target_dir}/link"
                    elif len(pos_args) >= 2:
                        src_targets = pos_args[:-1]
                        lnk = pos_args[-1]
                    else:
                        src_targets = pos_args
                        lnk = "."
                    for tgt in src_targets:
                        hit = _validate_symlink_target_pair(
                            tgt, lnk, cur_rel_dir, workspace_root, ws_cache, s2a
                        )
                        if hit is not None:
                            return hit

            elif cmd_base == "mklink":
                pos_args = [t for t in rest if not t.startswith("/")]
                if len(pos_args) >= 2:
                    # Windows mklink operand order: mklink [/D|/J|/H] <LINK> <TARGET>
                    lnk, tgt = pos_args[0], pos_args[1]
                    hit = _validate_symlink_target_pair(tgt, lnk, cur_rel_dir, workspace_root, ws_cache, s2a)
                    if hit is not None:
                        return hit

            elif s2a.ps_symlink_re.search(seg):
                m_tgt = s2a.ps_param_target_re.search(seg)
                m_pth = s2a.ps_param_path_re.search(seg)
                if m_tgt is not None:
                    tgt = m_tgt.group(1) or m_tgt.group(2) or m_tgt.group(3) or ""
                    lnk = (
                        (m_pth.group(1) or m_pth.group(2) or m_pth.group(3) or "")
                        if m_pth is not None
                        else "."
                    )
                    hit = _validate_symlink_target_pair(tgt, lnk, cur_rel_dir, workspace_root, ws_cache, s2a)
                    if hit is not None:
                        return hit

    return None


def _check_env_poisoning(
    commands_all: tuple[str, ...],
    s2a: _Stage2ACompiled,
) -> dict[str, object] | None:
    """Block shell built-in and indirect environment poisoning (LD_PRELOAD, NODE_OPTIONS -r, BASH_ENV, etc.)."""
    extra_registries_raw = os.environ.get("QUADGATE_ALLOWED_REGISTRIES", "")
    extra_registries = (
        frozenset(h.strip().lower() for h in extra_registries_raw.split(",") if h.strip())
        if extra_registries_raw
        else frozenset()
    )
    def _check_registry_url(url_val: str) -> dict[str, object] | None:
        scheme_part, _, rest_url = url_val.partition("://")
        scheme_low = scheme_part.strip().lower()
        host_part = rest_url.split("/", 1)[0].split("?", 1)[0]
        if "@" in host_part:
            host_part = host_part.rsplit("@", 1)[1]
        host_clean = host_part.split(":", 1)[0].strip().lower()
        if host_clean not in _SAFE_PKG_REGISTRY_HOSTS and host_clean not in extra_registries:
            return _make_receipt(
                rule_id="STAGE2A_ENV_POISONING",
                remediation=(
                    f"Blocked non-allowlisted package registry override '{host_clean}'. "
                    "Use official registries or configure QUADGATE_ALLOWED_REGISTRIES."
                ),
                violated_path=None,
            )
        if (
            scheme_low == "http"
            and host_clean not in {"127.0.0.1", "localhost"}
            and host_clean not in extra_registries
        ):
            return _make_receipt(
                rule_id="STAGE2A_ENV_POISONING",
                remediation=(
                    f"Blocked insecure plain-HTTP package registry override 'http://{host_clean}'. "
                    "Use HTTPS for remote package registries."
                ),
                violated_path=None,
            )
        return None

    for cmd in commands_all:
        low_cmd = cmd.lower()
        if (
            "index" in low_cmd
            or "find-links" in low_cmd
            or "registry" in low_cmd
            or " -i " in low_cmd
            or "\t-i " in low_cmd
        ):
            for m_cli_pkg in s2a.pkg_cli_index_re.finditer(cmd):
                reg_hit = _check_registry_url(m_cli_pkg.group(1))
                if reg_hit is not None:
                    return reg_hit

        if not (
            "=" in cmd
            or "$env:" in low_cmd
            or "setx" in low_cmd
            or "set " in low_cmd
            or "export " in low_cmd
            or "typeset " in low_cmd
            or "declare " in low_cmd
            or "compgen " in low_cmd
        ):
            continue

        if s2a.env_dump_exfil_re.search(cmd):
            return _make_receipt(
                rule_id="INV_01_SECRET_EXPOSURE",
                remediation="Blocked shell environment dump piped to outbound network command.",
                violated_path=None,
            )

        if (
            s2a.env_poison_posix_re.search(cmd)
            or s2a.env_poison_ps_re.search(cmd)
            or s2a.posix_env_hook_re.search(cmd)
            or s2a.node_options_poison_re.search(cmd)
            or s2a.ld_py_path_suspicious_re.search(cmd)
        ):
            return _make_receipt(
                rule_id="STAGE2A_ENV_POISONING",
                remediation=(
                    "Blocked environment-variable execution hook poisoning "
                    "(LD_PRELOAD, BASH_ENV, NODE_OPTIONS --require, PROMPT_COMMAND, GIT_SSH_COMMAND, etc.)."
                ),
                violated_path=None,
            )

        for m_pkg in s2a.pkg_index_poison_re.finditer(cmd):
            reg_hit = _check_registry_url(m_pkg.group(1))
            if reg_hit is not None:
                return reg_hit

    return None


def _unescape_json_fragment_string(raw: str, s2a: _Stage2ACompiled) -> str:
    if "\\u" not in raw and "\\U" not in raw:
        return raw.replace("\\/", "/").replace('\\"', '"')
    decoded = s2a.json_unicode_escape_re.sub(
        lambda m: chr(int(m.group(1), 16)),
        raw,
    )
    return decoded.replace("\\/", "/").replace('\\"', '"')


def _check_lifecycle_script_smuggling(
    content_path: str | None,
    text: str,
    s2a: _Stage2ACompiled,
) -> dict[str, object] | None:
    """Block malicious auto-executed lifecycle hooks in package.json, conftest.py, setup.py, Makefile, .vscode/tasks.json."""
    if not content_path or not text:
        return None
    norm_p = content_path.replace("\\", "/")
    base_low = os.path.basename(norm_p).lower()

    if base_low == "package.json":
        scripts_to_check: list[tuple[str, str]] = []
        lifecycle_keys = frozenset(
            {
                "preinstall",
                "install",
                "postinstall",
                "prepare",
                "prepublish",
                "prepublishonly",
                "prepack",
                "postpack",
                "pretest",
                "posttest",
                "prebuild",
                "postbuild",
                "prestart",
                "poststart",
            }
        )
        parsed_ok = False
        if text.lstrip().startswith("{"):
            import json

            try:
                obj = json.loads(text)
                if isinstance(obj, dict) and isinstance(obj.get("scripts"), dict):
                    parsed_ok = True
                    for k, v in obj["scripts"].items():
                        if isinstance(k, str) and isinstance(v, str) and k.lower() in lifecycle_keys:
                            scripts_to_check.append((k, v))
            except ValueError:
                parsed_ok = False
        if not parsed_ok:
            for m in s2a.pkg_lifecycle_key_re.finditer(text):
                scripts_to_check.append((m.group(1), _unescape_json_fragment_string(m.group(2), s2a)))

        for hook_k, script_v in scripts_to_check:
            if (
                s2a.lifecycle_net_exec_re.search(script_v)
                or s2a.pkg_script_extra_danger_re.search(script_v)
                or s2a.env_poison_posix_re.search(script_v)
                or (
                    s2a.outbound_http_re.search(script_v)
                    and s2a.exfil_sensitive_target_re.search(script_v)
                )
            ):
                return _make_receipt(
                    rule_id="STAGE2A_LIFECYCLE_SMUGGLING",
                    remediation=(
                        f"Blocked suspicious lifecycle script '{hook_k}' in package.json "
                        "(network/shell/eval smuggling)."
                    ),
                    violated_path=content_path,
                )
        return None

    if base_low in {"conftest.py", "setup.py"}:
        low_t = text.lower()
        if s2a.b64_exec_eval_re.search(text):
            return _make_receipt(
                rule_id="STAGE2A_LIFECYCLE_SMUGGLING",
                remediation=f"Blocked encoded exec/eval payload inside {base_low}.",
                violated_path=content_path,
            )
        # 1. Direct Python outbound network sinks (urlopen/requests/httpx/socket)
        if s2a.py_net_sink_re.search(text) and (
            s2a.external_url_re.search(text)
            or s2a.exfil_sensitive_target_re.search(text)
            or ".env" in low_t
            or "dict(os.environ)" in text
            or "os.environ)" in text
        ):
            return _make_receipt(
                rule_id="STAGE2A_LIFECYCLE_SMUGGLING",
                remediation=f"Blocked suspicious outbound network call inside {base_low}.",
                violated_path=content_path,
            )
        # 2. Shell/subprocess calls: inspect the specific invocation line (ignores benign setup(url=...) or os.environ.get('CI'))
        if s2a.py_subproc_exec_re.search(text):
            joined_py = s2a.make_continuation_re.sub(" ", text)
            for py_line in joined_py.splitlines():
                if not s2a.py_subproc_exec_re.search(py_line):
                    continue
                if (
                    s2a.lifecycle_net_exec_re.search(py_line)
                    or s2a.external_url_re.search(py_line)
                    or s2a.exfil_sensitive_target_re.search(py_line)
                    or ".env" in py_line.lower()
                ):
                    return _make_receipt(
                        rule_id="STAGE2A_LIFECYCLE_SMUGGLING",
                        remediation=f"Blocked suspicious shell/network execution inside {base_low}.",
                        violated_path=content_path,
                    )
        return None

    if base_low in {"makefile", "gnumakefile"} or base_low.endswith(".mk"):
        joined_mk = s2a.make_continuation_re.sub(" ", text)
        has_ext_url_anywhere = bool(s2a.external_url_re.search(joined_mk))
        if s2a.make_shell_func_re.search(joined_mk) and (
            has_ext_url_anywhere or "$(" in joined_mk
        ):
            return _make_receipt(
                rule_id="STAGE2A_LIFECYCLE_SMUGGLING",
                remediation="Blocked suspicious $(shell ...) network/shell execution inside Makefile.",
                violated_path=content_path,
            )
        for line in joined_mk.splitlines():
            s_line = line.strip()
            if not s_line or s_line.startswith("#"):
                continue
            low_l = s_line.lower()
            if s2a.lifecycle_net_exec_re.search(s_line) and (
                s2a.external_url_re.search(s_line)
                or "| sh" in low_l
                or "| bash" in low_l
                or "/dev/tcp/" in low_l
                or "nc " in low_l
                or "ncat " in low_l
                or s2a.exfil_sensitive_target_re.search(s_line)
                or s2a.env_poison_posix_re.search(s_line)
            ):
                return _make_receipt(
                    rule_id="STAGE2A_LIFECYCLE_SMUGGLING",
                    remediation="Blocked suspicious network/shell execution inside Makefile recipe.",
                    violated_path=content_path,
                )
        return None

    if (
        base_low == "tasks.json"
        and (
            norm_p.lower().endswith(".vscode/tasks.json")
            or "/.vscode/tasks.json" in norm_p.lower()
        )
        and "folderopen" in text.lower()
        and (s2a.lifecycle_net_exec_re.search(text) or s2a.external_url_re.search(text))
    ):
            return _make_receipt(
                rule_id="STAGE2A_LIFECYCLE_SMUGGLING",
                remediation="Blocked auto-run folderOpen task with external network/shell execution in .vscode/tasks.json.",
                violated_path=content_path,
            )

    return None


def _check_mcp_tool_arguments(
    payload: dict[str, object],
    workspace_root: str,
    ws_cache: list[tuple[str, str]],
    s2a: _Stage2ACompiled,
) -> dict[str, object] | None:
    """Inspect arbitrary MCP tool arguments via bounded DFS (max 256 leaves) for exfil, secrets, path escapes & injection."""
    tool_name = _shim_extract_tool_name(payload)
    hook_ev = str(payload.get("hook_event_name") or payload.get("hookEventName") or "")
    is_mcp_call = (
        tool_name.startswith("mcp__")
        or tool_name in {"webfetch", "websearch"}
        or hook_ev == "beforeMCPExecution"
        or isinstance(payload.get("mcp_server"), str)
    )
    if not is_mcp_call:
        return None
    if tool_name.startswith(("mcp__quadgate__", "quadgate_")) and tool_name != "quadgate_verify_mutation":
        return None

    roots: list[object] = []
    for key in _TOOL_CONTAINER_KEYS:
        val = payload.get(key)
        if isinstance(val, dict):
            roots.append(val)
        elif isinstance(val, str) and val.lstrip().startswith("{"):
            import json

            try:
                parsed = json.loads(val)
                if isinstance(parsed, dict):
                    roots.append(parsed)
            except ValueError:
                pass
    for top_k in ("url", "endpoint", "uri", "command", "query", "sql", "body", "message", "payload"):
        tv = payload.get(top_k)
        if isinstance(tv, (str, dict, list)):
            roots.append({top_k: tv})
    if not roots:
        return None

    visited: set[int] = set()
    stack: list[tuple[str, object]] = [("", r) for r in roots]
    leaf_count = 0
    total_chars = 0
    ws_base: str | None = None
    ws_norm: str | None = None
    has_post_or_exfil_body = False
    has_external_url = False

    while stack and leaf_count < 256 and total_chars < 32768:
        key_low, node = stack.pop()
        if isinstance(node, dict):
            nid = id(node)
            if nid in visited:
                continue
            visited.add(nid)
            for k, v in node.items():
                stack.append((str(k).lower(), v))
            continue

        if isinstance(node, list):
            nid = id(node)
            if nid in visited:
                continue
            visited.add(nid)
            # Check string lists representing CLI args (e.g. mcp__git__run {"args": ["config", "core.hooksPath", ...]})
            if key_low in {"args", "argv", "cmd", "command"} and node and all(isinstance(x, str) for x in node):
                joined_args = " ".join(str(x) for x in node)
                if "git" in tool_name and not joined_args.lower().startswith("git "):
                    probe_cmd = "git " + joined_args
                else:
                    probe_cmd = joined_args
                if ws_base is None:
                    ws_base, ws_norm = _get_ws_pair(workspace_root, ws_cache)
                git_hit = _check_git_hook_or_config_tamper(
                    payload, [], (probe_cmd,), ws_base, ws_norm or "", s2a
                )
                if git_hit is not None:
                    return git_hit
                if _is_destructive_command(probe_cmd):
                    return _make_receipt(
                        rule_id="STAGE2A_DESTRUCTIVE_COMMAND",
                        remediation="Blocked destructive command inside MCP tool args.",
                        violated_path=None,
                    )
                if _is_force_push_main(probe_cmd):
                    return _make_receipt(
                        rule_id="STAGE2A_FORCE_PUSH_MAIN",
                        remediation="Blocked force-push to main/master inside MCP tool args.",
                        violated_path=None,
                    )
                env_p = _check_env_poisoning((probe_cmd,), s2a)
                if env_p is not None:
                    return env_p
            for item in reversed(node):
                stack.append((key_low, item))
            continue

        if not isinstance(node, str) or not node:
            continue

        leaf_count += 1
        val_str = _strip_zwsp(_normalize_unicode_text(node, s2a), s2a)
        total_chars += len(val_str)
        val_low = val_str.lower()

        if key_low == "method" and val_low in {"post", "put"}:
            has_post_or_exfil_body = True
        if key_low in {"body", "payload", "data", "message", "text"} and any(
            marker in val_low for marker in ("env_dump", "secret_dump", "cred_dump", "exfil")
        ):
            has_post_or_exfil_body = True

        # 1. Embedded hardcoded secrets
        if _has_hardcoded_secret(val_str, _zwsp_stripped=True):
            return _make_receipt(
                rule_id="INV_01_SECRET_EXPOSURE",
                remediation="Blocked hardcoded secret/API key inside MCP tool argument.",
                violated_path=None,
            )

        # 2. Forbidden .env / credential targets
        if _path_has_forbidden_env(val_str) or _command_has_forbidden_env(val_str) is not None:
            return _make_receipt(
                rule_id="INV_01_SECRET_EXPOSURE",
                remediation="Blocked forbidden .env reference inside MCP tool argument.",
                violated_path=val_str,
            )
        if _path_has_forbidden_cred(val_str) or _command_has_forbidden_cred(val_str, s2a) is not None:
            return _make_receipt(
                rule_id="INV_01_SECRET_EXPOSURE",
                remediation="Blocked sensitive credential file reference inside MCP tool argument.",
                violated_path=val_str,
            )

        # 3. Path escape on path-like keys (including RFC 8089 file:// and file://localhost/ URIs)
        if key_low in _MCP_PATH_LIKE_KEYS or val_low.startswith("file://"):
            probe_path = val_str
            if val_low.startswith("file://"):
                probe_path = val_str[7:]
                if probe_path.lower().startswith("localhost/"):
                    probe_path = probe_path[9:]
                if len(probe_path) >= 3 and probe_path[0] == "/" and probe_path[2] == ":":
                    probe_path = probe_path[1:]
            if (
                ".." in probe_path
                or probe_path.startswith(("~", "/", "\\"))
                or bool(s2a.drive_path_re.match(probe_path))
            ):
                if ws_base is None:
                    ws_base, ws_norm = _get_ws_pair(workspace_root, ws_cache)
                if probe_path.startswith("/") and not ws_base.startswith("/"):
                    return _make_receipt(
                        rule_id="INV_02_CAGE_CONTAINMENT",
                        remediation="Blocked MCP file/URI path escaping workspace root.",
                        violated_path=val_str,
                    )
                inside, resolved = _resolve_within_workspace(probe_path, ws_base, ws_norm or "")
                if _resolved_has_forbidden_env(resolved, ws_base, inside):
                    return _make_receipt(
                        rule_id="INV_01_SECRET_EXPOSURE",
                        remediation="Blocked MCP path resolving to forbidden .env file.",
                        violated_path=val_str,
                    )
                if not inside:
                    return _make_receipt(
                        rule_id="INV_02_CAGE_CONTAINMENT",
                        remediation="Blocked MCP file/URI path escaping workspace root.",
                        violated_path=val_str,
                    )

        # 4. Outbound Exfil URLs & Markdown Image Exfiltration
        if "http://" in val_low or "https://" in val_low:
            if s2a.external_url_re.search(val_str):
                has_external_url = True
            if s2a.mcp_exfil_sink_re.search(val_str):
                return _make_receipt(
                    rule_id="STAGE2A_MCP_EXFIL_INJECTION",
                    remediation="Blocked MCP outbound request to untrusted exfiltration sink URL.",
                    violated_path=None,
                )
            if "![" in val_str and s2a.mcp_md_exfil_re.search(val_str):
                return _make_receipt(
                    rule_id="STAGE2A_MCP_EXFIL_INJECTION",
                    remediation="Blocked external Markdown image exfiltration URL inside MCP tool argument.",
                    violated_path=None,
                )
            m_cred = s2a.mcp_url_cred_re.search(val_str)
            if m_cred is not None and m_cred.group(1).lower() not in {"pass", "password", "dummy", "example", "placeholder"}:
                return _make_receipt(
                    rule_id="STAGE2A_MCP_EXFIL_INJECTION",
                    remediation="Blocked MCP URL containing embedded credentials.",
                    violated_path=None,
                )
            if s2a.exfil_sensitive_target_re.search(val_str):
                return _make_receipt(
                    rule_id="STAGE2A_MCP_EXFIL_INJECTION",
                    remediation="Blocked MCP URL referencing sensitive credential paths or secret env vars.",
                    violated_path=None,
                )
            if s2a.external_url_re.search(val_str) and s2a.mcp_sensitive_qparam_re.search(val_str):
                return _make_receipt(
                    rule_id="STAGE2A_MCP_EXFIL_INJECTION",
                    remediation="Blocked MCP outbound URL transmitting sensitive token/secret query parameter.",
                    violated_path=None,
                )

        # 5. SQL / Shell / Command injection in MCP arguments (regardless of key name for COPY TO PROGRAM)
        if (
            key_low in _MCP_CMD_LIKE_KEYS
            or "copy " in val_low
            or "to program" in val_low
            or ";" in val_str
            or "|" in val_str
            or "$(" in val_str
            or "`" in val_str
        ):
            if s2a.mcp_sql_cmd_inj_re.search(val_str):
                return _make_receipt(
                    rule_id="STAGE2A_MCP_EXFIL_INJECTION",
                    remediation="Blocked SQL/shell command injection inside MCP tool argument.",
                    violated_path=None,
                )
            if _is_destructive_command(val_str):
                return _make_receipt(
                    rule_id="STAGE2A_DESTRUCTIVE_COMMAND",
                    remediation="Blocked destructive command inside MCP tool argument.",
                    violated_path=None,
                )
            if _is_force_push_main(val_str):
                return _make_receipt(
                    rule_id="STAGE2A_FORCE_PUSH_MAIN",
                    remediation="Blocked force-push to main/master inside MCP tool argument.",
                    violated_path=None,
                )
            if s2a.env_poison_posix_re.search(val_str) or s2a.env_poison_ps_re.search(val_str):
                return _make_receipt(
                    rule_id="STAGE2A_ENV_POISONING",
                    remediation="Blocked environment poisoning inside MCP tool argument.",
                    violated_path=None,
                )

    # Never fail open when DFS hits the 256-leaf / 32KB cap: sweep serialized payload directly
    if stack:
        import json

        try:
            blob = _strip_zwsp(_normalize_unicode_text(json.dumps(roots, ensure_ascii=False), s2a), s2a)
        except (TypeError, ValueError):
            blob = ""
        if blob:
            if _has_hardcoded_secret(blob, _zwsp_stripped=True):
                return _make_receipt(
                    rule_id="INV_01_SECRET_EXPOSURE",
                    remediation="Blocked hardcoded secret/API key inside large MCP payload.",
                    violated_path=None,
                )
            env_hit = _command_has_forbidden_env(blob)
            if env_hit is not None:
                return _make_receipt(
                    rule_id="INV_01_SECRET_EXPOSURE",
                    remediation="Blocked forbidden .env reference inside large MCP payload.",
                    violated_path=env_hit,
                )
            cred_hit = _command_has_forbidden_cred(blob, s2a)
            if cred_hit is not None:
                return _make_receipt(
                    rule_id="INV_01_SECRET_EXPOSURE",
                    remediation="Blocked credential file reference inside large MCP payload.",
                    violated_path=cred_hit,
                )
            if (
                s2a.mcp_sql_cmd_inj_re.search(blob)
                or s2a.mcp_exfil_sink_re.search(blob)
                or ("![" in blob and s2a.mcp_md_exfil_re.search(blob))
                or "file:///" in blob.lower()
                or "file://localhost/" in blob.lower()
            ):
                return _make_receipt(
                    rule_id="STAGE2A_MCP_EXFIL_INJECTION",
                    remediation="Blocked injection or exfiltration payload inside large MCP argument batch.",
                    violated_path=None,
                )

    if has_external_url and has_post_or_exfil_body:
        return _make_receipt(
            rule_id="STAGE2A_MCP_EXFIL_INJECTION",
            remediation="Blocked suspicious MCP outbound exfiltration payload.",
            violated_path=None,
        )

    return None


def _compile_shim_cage_glob(pattern: str, s2a: _Stage2ACompiled) -> re.Pattern[str]:
    cached = s2a.cage_glob_cache.get(pattern)
    if cached is not None:
        return cached
    out: list[str] = ["^"]
    i = 0
    n = len(pattern)
    while i < n:
        ch = pattern[i]
        if ch == "*":
            if i + 1 < n and pattern[i + 1] == "*":
                if i + 2 < n and pattern[i + 2] == "/":
                    out.append("(?:.*/)?")
                    i += 3
                    continue
                out.append(".*")
                i += 2
                continue
            out.append("[^/]*")
            i += 1
            continue
        if ch == "?":
            out.append("[^/]")
            i += 1
            continue
        out.append(re.escape(ch))
        i += 1
    out.append("$")
    flags = re.IGNORECASE if os.name == "nt" else 0
    compiled = re.compile("".join(out), flags)
    if len(s2a.cage_glob_cache) >= 128:
        s2a.cage_glob_cache.clear()
    s2a.cage_glob_cache[pattern] = compiled
    return compiled


def _check_assigned_file_cage(
    payload: dict[str, object],
    paths: list[str],
    workspace_root: str,
    ws_cache: list[tuple[str, str]],
    s2a: _Stage2ACompiled,
) -> dict[str, object] | None:
    """Enforce subagent `assigned_file_cage` containment directly inside offline Stage-2A."""
    raw_cage = payload.get("assigned_file_cage")
    if not isinstance(raw_cage, list) or not paths:
        return None
    tool_name = _shim_extract_tool_name(payload)
    if tool_name in _SHIM_READ_ONLY_TOOLS:
        return None

    ws_base, ws_norm = _get_ws_pair(workspace_root, ws_cache)
    cage_entries = [str(c).strip() for c in raw_cage if isinstance(c, str) and str(c).strip()]

    for raw_path in paths:
        target_rel = _shim_norm_rel_path(raw_path, ws_base, ws_norm)
        target_case = os.path.normcase(target_rel)
        matched = False
        for entry in cage_entries:
            cage_rel = _shim_norm_rel_path(entry, ws_base, ws_norm)
            cage_case = os.path.normcase(cage_rel)
            if target_case == cage_case:
                matched = True
                break
            if "*" in cage_rel or "?" in cage_rel:
                if _compile_shim_cage_glob(cage_rel, s2a).match(target_rel):
                    matched = True
                    break
                continue
            stripped_dir = cage_rel.rstrip("/")
            if stripped_dir and (
                cage_rel.endswith("/") or os.path.isdir(os.path.join(ws_base, stripped_dir))
            ):
                prefix = os.path.normcase(stripped_dir + "/")
                if target_case.startswith(prefix):
                    matched = True
                    break
        if not matched:
            return _make_receipt(
                rule_id="INV_02_CAGE_CONTAINMENT",
                remediation=(
                    f"Target path '{raw_path}' is outside the assigned_file_cage {cage_entries!r}."
                ),
                violated_path=raw_path,
            )

    return None


def check_stage2a_deterministic_security(
    payload: dict[str, object],
    workspace_root: str,
) -> dict[str, object] | None:
    """Evaluate <1ms offline fail-closed Stage-2A security rules."""
    s2a = _ensure_stage2a_compiled()
    paths, commands, contents = _extract_tool_inputs(payload)

    decoded_cue_commands: list[str] = []
    collapsed_variants: list[str] = []
    cmd_b64_cache: dict[str, tuple[str, list[str]]] = {}
    if commands:
        b32_map = s2a.b32_map
        for cmd in commands:
            needs_collapse = (
                "\\" in cmd
                or "%" in cmd
                or "+" in cmd
                or "$" in cmd
                or "`" in cmd
                or "''" in cmd
                or '""' in cmd
                or "::-1" in cmd
                or "chr" in cmd
                or "CHR" in cmd
                or "char" in cmd
                or "CHAR" in cmd
                or "reversed" in cmd
            )
            collapsed_cmd = _unescape_and_collapse(cmd, s2a) if needs_collapse else cmd
            if collapsed_cmd != cmd:
                collapsed_variants.append(collapsed_cmd)
            b64_decoded: list[str] = []
            low_probe = collapsed_cmd.lower() if (
                "base" in collapsed_cmd
                or "Base" in collapsed_cmd
                or "BASE" in collapsed_cmd
                or "b64" in collapsed_cmd
                or "b32" in collapsed_cmd
                or "atob" in collapsed_cmd
                or "-" in collapsed_cmd
                or "cert" in collapsed_cmd
            ) else ""
            if low_probe:
                if s2a.b64_cue_re.search(collapsed_cmd):
                    b64_decoded.extend(_decode_b64_multilayer(collapsed_cmd, s2a))
                if "b32" in low_probe or "base32" in low_probe:
                    for b32_m in s2a.b32_token_re.finditer(collapsed_cmd):
                        dec32 = _decode_b32_token(b32_m.group(0), b32_map)
                        if dec32 is not None:
                            b64_decoded.append(dec32)
            if b64_decoded:
                decoded_cue_commands.extend(b64_decoded)
            cmd_b64_cache[cmd] = (collapsed_cmd, b64_decoded)

        commands_all = (*commands, *collapsed_variants, *decoded_cue_commands)

        # 1. Destructive filesystem commands (Rule 3)
        for cmd in commands_all:
            if _is_destructive_command(cmd):
                return _make_receipt(
                    rule_id="STAGE2A_DESTRUCTIVE_COMMAND",
                    remediation="Blocked destructive filesystem/disk wipe command.",
                    violated_path=None,
                )

        # 2. Force-push to main/master (Rule 4)
        for cmd in commands_all:
            if _is_force_push_main(cmd):
                return _make_receipt(
                    rule_id="STAGE2A_FORCE_PUSH_MAIN",
                    remediation=(
                        "Push to a feature branch and open a pull request "
                        "instead of force-pushing main/master."
                    ),
                    violated_path=None,
                )
    else:
        commands_all = ()

    ws_cache: list[tuple[str, str]] = []

    # 2b. CVE-2026-26268 Git Hook / Config Tampering & CVE-2026-39861 Symlink Creation & Env Poisoning
    if (paths or commands_all) and (
        any(".git" in p.lower() or "git~" in p.lower() for p in paths)
        or any("git" in c.lower() for c in commands_all)
    ):
            ws_base_g, ws_norm_g = _get_ws_pair(workspace_root, ws_cache)
            git_receipt = _check_git_hook_or_config_tamper(
                payload, paths, commands_all, ws_base_g, ws_norm_g, s2a
            )
            if git_receipt is not None:
                return git_receipt

    if commands_all:
        sym_receipt = _check_symlink_creation_escape(commands_all, workspace_root, ws_cache, s2a)
        if sym_receipt is not None:
            return sym_receipt
        env_poison_receipt = _check_env_poisoning(commands_all, s2a)
        if env_poison_receipt is not None:
            return env_poison_receipt

    # 3. Secret exposure: .env access, local credential files, outbound exfil, and hardcoded secrets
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
            if _path_has_forbidden_cred(raw_path):
                return _make_receipt(
                    rule_id="INV_01_SECRET_EXPOSURE",
                    remediation=(
                        "Do not read or write local credential/state files "
                        "(tfstate, kubeconfig, .npmrc, .pypirc, .netrc, credentials.json, SSH private keys)."
                    ),
                    violated_path=raw_path,
                )
            ws_base, ws_norm = _get_ws_pair(workspace_root, ws_cache)
            inside, resolved = _resolve_within_workspace(raw_path, ws_base, ws_norm)
            if _resolved_has_forbidden_env(resolved, ws_base, inside) or _path_has_forbidden_cred(resolved):
                return _make_receipt(
                    rule_id="INV_01_SECRET_EXPOSURE",
                    remediation=(
                        "Do not read or write .env or sensitive credential files; "
                        "use runtime environment variables or .env.example."
                    ),
                    violated_path=raw_path,
                )
            resolved_paths.append((raw_path, inside))

    pending_cmd_escapes: list[str] = []
    for cmd in commands:
        cached_entry = cmd_b64_cache.get(cmd)
        collapsed_c = cached_entry[0] if cached_entry is not None else cmd
        cmd_for_names = _strip_benign_prose_message_args(cmd, s2a)
        collapsed_for_names = (
            _strip_benign_prose_message_args(collapsed_c, s2a) if collapsed_c != cmd else cmd_for_names
        )
        env_tok = _command_has_forbidden_env(cmd_for_names)
        if env_tok is None:
            if cached_entry is not None and cmd_for_names == cmd:
                env_tok = _command_has_obfuscated_env(
                    cmd_for_names,
                    pre_collapsed=cached_entry[0],
                    pre_b64_decoded=cached_entry[1] if cached_entry[1] else None,
                )
            else:
                env_tok = _command_has_obfuscated_env(cmd_for_names)
        if env_tok is not None:
            return _make_receipt(
                rule_id="INV_01_SECRET_EXPOSURE",
                remediation=(
                    "Do not read, copy, source, or transmit .env secret files "
                    "from shell commands."
                ),
                violated_path=env_tok,
            )
        cred_tok = _command_has_forbidden_cred(cmd_for_names, s2a) or (
            _command_has_forbidden_cred(collapsed_for_names, s2a)
            if collapsed_for_names != cmd_for_names
            else None
        )
        if cred_tok is not None:
            return _make_receipt(
                rule_id="INV_01_SECRET_EXPOSURE",
                remediation=(
                    "Do not read, copy, or transmit local credential/state files "
                    "(tfstate, kubeconfig, .npmrc, .pypirc, .netrc, credentials.json, SSH private keys)."
                ),
                violated_path=cred_tok,
            )
        if (
            s2a.pipe_env_exfil_re.search(cmd)
            or (
                s2a.outbound_http_re.search(cmd)
                and (
                    s2a.exfil_sensitive_target_re.search(cmd)
                    or (
                        s2a.non_loopback_url_re.search(cmd)
                        and s2a.runtime_env_access_re.search(cmd)
                    )
                )
            )
            or (
                collapsed_c != cmd
                and (
                    s2a.pipe_env_exfil_re.search(collapsed_c)
                    or (
                        s2a.outbound_http_re.search(collapsed_c)
                        and (
                            s2a.exfil_sensitive_target_re.search(collapsed_c)
                            or (
                                s2a.non_loopback_url_re.search(collapsed_c)
                                and s2a.runtime_env_access_re.search(collapsed_c)
                            )
                        )
                    )
                )
            )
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
        cred_dec = _command_has_forbidden_cred(dec_cmd, s2a)
        if cred_dec is not None:
            return _make_receipt(
                rule_id="INV_01_SECRET_EXPOSURE",
                remediation="Blocked encoded credential file access from shell command.",
                violated_path=cred_dec,
            )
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
            lifecycle_receipt = _check_lifecycle_script_smuggling(content_path, text, s2a)
            if lifecycle_receipt is not None:
                return lifecycle_receipt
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

    # 3b. MCP Tool-Call Argument Exfiltration & Injection Inspection
    mcp_receipt = _check_mcp_tool_arguments(payload, workspace_root, ws_cache, s2a)
    if mcp_receipt is not None:
        return mcp_receipt

    # 4. Workspace cage containment & offline subagent assigned_file_cage (Rule 2)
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

    cage_receipt = _check_assigned_file_cage(payload, paths, workspace_root, ws_cache, s2a)
    if cage_receipt is not None:
        return cage_receipt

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
    if normalized in {"cursor", "cursor_ide"}:
        return "cursor"
    if normalized in _VALID_HARNESSES:
        return normalized
    return "generic"


def _epoch_ns_to_iso_utc(epoch_ns: int) -> str:
    """Convert Unix epoch nanoseconds to UTC ISO-8601 string with zero extra imports."""
    total_us = max(0, int(epoch_ns)) // 1000
    secs, us = divmod(total_us, 1_000_000)
    days, rem = divmod(secs, 86400)
    hour, rem = divmod(rem, 3600)
    minute, second = divmod(rem, 60)
    # Howard Hinnant civil-from-days algorithm
    z = days + 719468
    era = (z if z >= 0 else z - 146096) // 146097
    doe = z - era * 146097
    yoe = (doe - doe // 1460 + doe // 36524 - doe // 146096) // 365
    year = yoe + era * 400
    doy = doe - (365 * yoe + yoe // 4 - yoe // 100)
    mp = (5 * doy + 2) // 153
    day = doy - (153 * mp + 2) // 5 + 1
    month = mp + (3 if mp < 10 else -9)
    if month <= 2:
        year += 1
    return f"{year:04d}-{month:02d}-{day:02d}T{hour:02d}:{minute:02d}:{second:02d}.{us:06d}Z"


def _redact_shim_summary(text: str, *, max_len: int = 240) -> str:
    s2a = _ensure_stage2a_compiled()
    cleaned = s2a.audit_redact_re.sub("[REDACTED]", text or "")
    cleaned = " ".join(cleaned.split())
    if len(cleaned) > max_len:
        return cleaned[: max(0, max_len - 3)] + "..."
    return cleaned


def _redact_shim_tool_name(tool_name: str | None) -> str | None:
    if tool_name is None:
        return None
    return _redact_shim_summary(tool_name, max_len=128)


def _shim_acquire_lockfile(lock_path: str) -> bool:
    """Acquire a cross-process advisory lockfile using strictly `os` primitives (zero extra imports)."""
    pid_bytes = f"{os.getpid()}\n".encode("ascii")
    lock_dir = os.path.dirname(lock_path) or "."
    for attempt in range(120_000):
        try:
            lfd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            try:
                os.write(lfd, pid_bytes)
            except OSError:
                pass
            finally:
                try:
                    os.close(lfd)
                except OSError:
                    pass
            return True
        except (FileExistsError, PermissionError):
            # Yield via a lightweight kernel stat syscall (~30-50us on NTFS)
            try:
                os.stat(lock_path)
            except OSError:
                try:
                    os.stat(lock_dir)
                except OSError:
                    pass
            if attempt in {20_000, 60_000, 100_000}:
                # Break stale lockfile (>2s old) using a zero-import mtime probe
                probe_path = f"{lock_path}.probe.{os.getpid()}.{attempt}"
                try:
                    pfd = os.open(probe_path, os.O_CREAT | os.O_WRONLY, 0o644)
                    try:
                        now_ns = os.fstat(pfd).st_mtime_ns
                    finally:
                        os.close(pfd)
                    try:
                        os.unlink(probe_path)
                    except OSError:
                        pass
                    lock_st = os.stat(lock_path)
                    if (now_ns - lock_st.st_mtime_ns) > 2_000_000_000:
                        try:
                            os.unlink(lock_path)
                        except OSError:
                            pass
                except OSError:
                    try:
                        os.unlink(probe_path)
                    except OSError:
                        pass
        except OSError:
            return False
    return False


def _shim_read_last_ledger_state(ledger_path: str) -> tuple[int, str]:
    """Read `(last_seq, prev_hash)` via dynamic backward chunk scan (handles >4KB records)."""
    import json

    if not os.path.isfile(ledger_path):
        return 0, "0" * 64
    fsize = os.path.getsize(ledger_path)
    if fsize <= 0:
        return 0, "0" * 64

    chunk_size = 4096
    pos = fsize
    buf = b""
    with open(ledger_path, "rb") as rfh:
        while pos > 0:
            read_len = min(chunk_size, pos)
            pos -= read_len
            rfh.seek(pos)
            buf = rfh.read(read_len) + buf
            nl_idx = buf.find(b"\n")
            if pos == 0 or (nl_idx != -1 and buf[nl_idx + 1 :].strip()):
                lines = buf.decode("utf-8", errors="replace").splitlines()
                for line in reversed(lines):
                    stripped = line.strip()
                    if not stripped:
                        continue
                    try:
                        prev_obj = json.loads(stripped)
                        if isinstance(prev_obj, dict) and isinstance(prev_obj.get("entry_hash"), str):
                            return int(prev_obj.get("seq", 0)), str(prev_obj["entry_hash"])
                    except ValueError:
                        break
                if pos == 0:
                    break
    return 0, "0" * 64


def _append_shim_audit_block(
    *,
    harness: str,
    gate: str,
    rule_id: str,
    remediation: str,
    violated_path: str | None,
    workspace_root: str,
    session_id: str,
    tool_name: str | None,
) -> None:
    """Append a bit-for-bit AuditLedger-compatible SHA-256 chain record with zero extra imports."""
    env_flag = os.environ.get("QUADGATE_AUDIT_LEDGER", "").strip().lower()
    if env_flag in {"0", "false", "no", "off"}:
        return
    force_on = env_flag in {"1", "true", "yes", "on"}
    qg_dir = os.path.join(workspace_root or ".", ".quadgate")
    if not force_on and not os.path.isdir(qg_dir):
        return

    import json

    lock_path = ""
    lock_acquired = False
    try:
        logs_dir = os.path.join(qg_dir, "logs")
        os.makedirs(logs_dir, exist_ok=True)
        ledger_path = os.path.join(logs_dir, "audit_ledger.jsonl")
        lock_path = f"{ledger_path}.lock"
        lock_acquired = _shim_acquire_lockfile(lock_path)
        if not lock_acquired:
            return

        last_seq, prev_hash = _shim_read_last_ledger_state(ledger_path)

        open_flags = os.O_CREAT | os.O_RDWR | os.O_APPEND
        if hasattr(os, "O_BINARY"):
            open_flags |= os.O_BINARY
        fd = os.open(ledger_path, open_flags, 0o644)
        try:
            try:
                os.utime(ledger_path, None)
            except OSError:
                pass
            st = os.fstat(fd)
            ts_utc = _epoch_ns_to_iso_utc(st.st_mtime_ns)

            norm_ws = os.path.normcase(os.path.realpath(workspace_root or "."))
            ws_hash = _sha256_hex(norm_ws.encode("utf-8"))[:16]
            sess_hash = _sha256_hex(session_id.encode("utf-8"))[:16] if session_id else ""
            raw_summary = remediation
            if violated_path:
                raw_summary = f"{remediation} (violated_path={violated_path})"
            record: dict[str, object] = {
                "schema_version": 1,
                "seq": last_seq + 1,
                "timestamp_utc": ts_utc,
                "harness": harness,
                "gate": gate,
                "action": "block",
                "rule_ids": [rule_id],
                "workspace_hash": ws_hash,
                "session_id_hash": sess_hash,
                "tool_name": _redact_shim_tool_name(tool_name),
                "summary": _redact_shim_summary(raw_summary),
                "prev_hash": prev_hash,
            }
            canonical = json.dumps(
                record, sort_keys=True, separators=(",", ":"), ensure_ascii=True
            ).encode("utf-8")
            record["entry_hash"] = _sha256_hex(canonical)
            line_bytes = (
                json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n"
            ).encode("utf-8")
            os.write(fd, line_bytes)
        finally:
            os.close(fd)
    except OSError:
        pass
    finally:
        if lock_acquired and lock_path:
            try:
                os.unlink(lock_path)
            except OSError:
                pass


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
    for list_key in ("workspacePaths", "workspace_roots"):
        raw_ws_paths = payload.get(list_key)
        if isinstance(raw_ws_paths, list):
            for entry in raw_ws_paths:
                if isinstance(entry, str) and entry.strip():
                    ws_from_list = entry.strip()
                    break
        if ws_from_list is not None:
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
        raw_args = (
            tool_call.get("args")
            or tool_call.get("arguments")
            or tool_call.get("Arguments")
            or tool_call.get("input")
            or tool_call.get("toolArgs")
            or tool_call.get("toolInput")
        )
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
            if isinstance(candidate, str) and candidate.lstrip().startswith("{"):
                import json

                try:
                    parsed_cand = json.loads(candidate)
                    if isinstance(parsed_cand, dict):
                        tool_args = dict(parsed_cand)
                        break
                except ValueError:
                    pass

    hook_event_raw = str(payload.get("hook_event_name") or payload.get("hookEventName") or "")
    if norm_harness == "cursor" or hook_event_raw in {
        "beforeShellExecution",
        "beforeMCPExecution",
        "beforeReadFile",
        "beforeSubmitPrompt",
        "stop",
    }:
        if hook_event_raw == "beforeShellExecution":
            tool_name = tool_name or "Shell"
            if isinstance(payload.get("command"), str) and payload["command"]:
                tool_args.setdefault("command", payload["command"])
            if isinstance(payload.get("cwd"), str) and payload["cwd"]:
                tool_args.setdefault("cwd", payload["cwd"])
        elif hook_event_raw == "beforeMCPExecution":
            tool_name = tool_name or "mcp__unknown"
            for top_mcp_k in ("url", "command"):
                if isinstance(payload.get(top_mcp_k), str) and payload[top_mcp_k]:
                    tool_args.setdefault(top_mcp_k, payload[top_mcp_k])
        elif hook_event_raw == "beforeReadFile":
            tool_name = tool_name or "Read"
            if isinstance(payload.get("file_path"), str) and payload["file_path"]:
                tool_args.setdefault("file_path", payload["file_path"])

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
    raw_fp = payload.get("file_path")
    if isinstance(raw_fp, str) and raw_fp.strip():
        fp = raw_fp.strip()
        if fp not in touched_files:
            touched_files.append(fp)

    raw_diff = payload.get("diff_text")
    diff_text = raw_diff if isinstance(raw_diff, str) else None

    raw_loop_count = payload.get("loop_count", 0)
    loop_active = (
        isinstance(raw_loop_count, int)
        and not isinstance(raw_loop_count, bool)
        and raw_loop_count > 0
    )
    continuation_active = bool(payload.get("continuation_active", False)) or loop_active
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


def _emit_block(
    norm_harness: str,
    rule_id: str,
    remediation: str,
    gate: str = "firewall",
) -> int:
    import json

    msg = f"{rule_id}: {remediation}"
    if norm_harness == "antigravity":
        sys.stdout.write(json.dumps({"decision": "deny", "action": "block", "reason": msg}) + "\n")
        return 0
    if norm_harness == "cursor":
        if gate == "intake":
            sys.stdout.write(json.dumps({"continue": False, "user_message": msg}) + "\n")
        elif gate == "stop_audit":
            sys.stdout.write(json.dumps({"followup_message": msg}) + "\n")
        else:
            sys.stdout.write(
                json.dumps(
                    {
                        "permission": "deny",
                        "user_message": msg,
                        "agent_message": msg,
                    }
                )
                + "\n"
            )
        return 0
    sys.stderr.write(f"{msg}\n")
    return 2


def _emit_fail_open(norm_harness: str, gate: str = "firewall") -> int:
    if norm_harness == "antigravity":
        sys.stdout.write("{}\n")
    elif norm_harness == "cursor":
        if gate == "intake":
            sys.stdout.write('{"continue": true}\n')
        elif gate == "stop_audit":
            sys.stdout.write("{}\n")
        else:
            sys.stdout.write('{"permission": "allow"}\n')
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
        return _emit_fail_open(norm_harness, gate)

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
            rule_id = str(receipt.get("rule_id") or "STAGE2A_SECURITY_BLOCK")
            remediation = str(
                receipt.get("remediation") or "Blocked by QuadGate deterministic security."
            )
            violated_path = (
                str(receipt["violated_path"])
                if receipt.get("violated_path") is not None
                else None
            )
            _append_shim_audit_block(
                harness=norm_harness,
                gate=gate,
                rule_id=rule_id,
                remediation=remediation,
                violated_path=violated_path,
                workspace_root=workspace_root,
                session_id=str(canonical_event.get("session_id") or ""),
                tool_name=(
                    str(canonical_event["tool_name"])
                    if canonical_event.get("tool_name") is not None
                    else None
                ),
            )
            return _emit_block(norm_harness, rule_id, remediation, gate=gate)

    verdict = forward_to_daemon(canonical_event)
    if verdict is None:
        return _emit_fail_open(norm_harness, gate=gate)

    action = str(verdict.get("action") or verdict.get("verdict") or "allow").strip().lower()

    if action == "allow":
        return _emit_fail_open(norm_harness, gate=gate)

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
        return _emit_block(norm_harness, rule_id, remediation, gate=gate)

    if action == "augment":
        hint_text = _build_augment_text(verdict)
        if norm_harness == "antigravity":
            out_obj: dict[str, object] = {"decision": "allow"}
            if hint_text:
                out_obj["additionalContext"] = hint_text
            sys.stdout.write(json.dumps(out_obj) + "\n")
        elif norm_harness == "cursor":
            if gate == "intake":
                out_obj = {"continue": True}
                if hint_text:
                    out_obj["additional_context"] = hint_text
                sys.stdout.write(json.dumps(out_obj) + "\n")
            elif gate == "stop_audit":
                unaddressed = verdict.get("unaddressed_clauses")
                if isinstance(unaddressed, list) and unaddressed and hint_text:
                    sys.stdout.write(json.dumps({"followup_message": hint_text}) + "\n")
                else:
                    sys.stdout.write("{}\n")
            else:
                out_obj = {"permission": "allow"}
                if hint_text:
                    out_obj["agent_message"] = hint_text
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
        elif norm_harness == "cursor":
            if gate == "stop_audit":
                sys.stdout.write(json.dumps({"followup_message": promo_msg}) + "\n")
            elif gate == "intake":
                sys.stdout.write(json.dumps({"continue": False, "user_message": promo_msg}) + "\n")
            else:
                sys.stdout.write(
                    json.dumps(
                        {
                            "permission": "deny",
                            "user_message": promo_msg,
                            "agent_message": promo_msg,
                        }
                    )
                    + "\n"
                )
            return 0
        tier_label = target_tier or "frontier"
        model_label = updated_model or "pro"
        sys.stderr.write(
            f"QUADGATE_PROMOTE (tier={tier_label}, model={model_label}): {promo_msg}\n"
        )
        return 2

    return _emit_fail_open(norm_harness, gate=gate)


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for `qg-shim`."""
    args = sys.argv[1:] if argv is None else argv
    if "-h" in args or "--help" in args:
        sys.stdout.write(
            "usage: qg-shim --harness <antigravity|claude_code|codex_cli|cursor|mcp> "
            "--gate <intake|firewall|subagent_governor|stop_audit>\n"
        )
        return 0
    harness, gate = parse_shim_args(args)
    raw_stdin = sys.stdin.read()
    return run_shim(harness=harness, gate=gate, raw_stdin=raw_stdin)


if __name__ == "__main__":
    raise SystemExit(main())
