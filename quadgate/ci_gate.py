"""Deterministic offline CI/PR gate (`quadgate ci-gate`) combining Stage-2A/2C, Gate-4 oracles, and PVQ proofs."""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
import time
import tokenize
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from quadgate.contracts import (
    GateEvent,
    GateType,
    HarnessType,
    TriadCheckResult,
    VerificationStatus,
)
from quadgate.drivers.onnx_local import ZeroDepDriver
from quadgate.kernel.gates import GateEngine, load_cartridge
from quadgate.pvq.locks import (
    LOCK_REL_PATH,
    check_atomicity_yield_parity,
    load_invariants_lock,
    verify_invariants_lock,
)
from quadgate.pvq.solvers import SyncTier1Runner
from quadgate.pvq.spec_audit import validate_spec_audit_card
from quadgate.pvq.statechart import render_mermaid_statechart, validate_mermaid_syntax
from quadgate.pvq.triad import TriadSpec, _parse_fizz_text_to_dict, parse_triad_spec
from quadgate.shim import check_stage2a_deterministic_security

_FORMAL_SPEC_SUFFIXES = (".fizz", ".tla", ".qnt", ".yaml", ".yml")
_TRIAD_SPEC_SUFFIXES = (".triad.json", ".json", ".fizz", ".yaml", ".yml")
_TRIAD_HINT_KEYS = frozenset(
    {
        "actions",
        "transitions",
        "steps",
        "safety_invariants",
        "safety",
        "invariants",
        "canary_predicates",
        "canary",
        "liveness_predicates",
        "liveness",
        "initial_state",
    }
)
_NON_SPEC_FILENAMES = frozenset(
    {
        "package.json",
        "package-lock.json",
        "tsconfig.json",
        "jsconfig.json",
        "hooks.json",
        "settings.json",
        "mcp.json",
        "invariants.lock",
    }
)
_DOC_TEXT_SUFFIXES = (".md", ".markdown", ".mdx", ".rst", ".txt")
_CI_PY_EXEC_SINK_RE = re.compile(
    r"\b(?:subprocess|os\.system|os\.popen|Popen|os\.environ|os\.putenv|setenv)\b"
)

# Split regex fragments so this module does not self-trigger Stage-2C when scanned directly.
_STAGE2C_NO_VERIFY_RE = re.compile(r"(?:^|[\s\"'=])--no-" + r"verify(?=$|[\s\"'])")
_STAGE2C_CI_PROSE_MSG_RE = re.compile(
    r"""(?<=\s)(?:-m|--message|--body|--title)(?:\s+|=)(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')"""
)
_STAGE2C_GIT_COMMIT_SHORT_N_RE = re.compile(
    r"\bgit\b(?:[ \t]+(?:-C|-c|--git-dir|--work-tree)[ \t]+\S+|[ \t]+-[A-Za-z0-9_-]+)*"
    r"[ \t]+commit\b[^\n;|&]*?[ \t]+-(?!-)[A-Za-z]*n[A-Za-z]*(?=$|[ \t;&|])"
)
_STAGE2C_PYTEST_SKIP_RE = re.compile(
    r"(?:\bpytest\.mark\."
    + r"skip(?:if)?\b|@pytest\.mark\."
    + r"xfail\s*(?:\(\s*(?![^)\n]*\bstrict\s*=\s*True\b)[^)\n]*\))?(?=\s|$))"
)
_STAGE2C_UNITTEST_SKIP_RE = re.compile(
    r"(?:@unittest\."
    + r"skip(?:If|Unless)?\b|\b(?:unittest\.)?Skip"
    + r"Test\s*\(|\bself\.skip"
    + r"Test\s*\()"
)
_STAGE2C_BYPASS_ENV_RE = re.compile(
    r"(?:\b(?:QUADGATE_"
    + r"BYPASS|DISABLE_PVQ)\b"
    + r"|\b(?:HUSKY|LEFTHOOK)\s*=\s*(?:0|false|off)\b"
    + r"|\b(?:HUSKY_SKIP_HOOKS|SKIP_PRE_COMMIT|PRE_COMMIT_ALLOW_NO_CONFIG)\s*=\s*(?:1|true)\b"
    + r"|\bSKIP=[A-Za-z0-9_,-]+[ \t]+git[ \t]+commit\b)",
    re.IGNORECASE,
)
_STAGE2C_INLINE_BYPASS_RE = re.compile(r"\[bypass-" + r"gates\]", re.IGNORECASE)
_STAGE2C_PY_ENV_VAR_ASSIGN_RE = re.compile(
    r"^[ \t]*[A-Za-z_][A-Za-z0-9_.\[\]'\"\s]*=\s*['\"][^'\"\n]*"
    r"\b(?:QUADGATE_" + r"BYPASS|DISABLE_" + r"PVQ)\s*=\s*(?:1|true|yes|on)\b",
    re.IGNORECASE | re.MULTILINE,
)


def _is_benchmark_fixture_or_report_data(rel_path: str | None) -> bool:
    if not rel_path:
        return False
    low = rel_path.replace("\\", "/").lower().lstrip("./")
    return (low.startswith("benchmarks/") or "/benchmarks/" in f"/{low}") and low.endswith(
        (".json", ".jsonl")
    )


@dataclass(frozen=True)
class CiViolation:
    """Single deterministic violation reported by `quadgate ci-gate`."""

    stage: str
    rule_id: str
    path: str | None
    message: str


@dataclass
class CiGateReport:
    """Structured result emitted by `quadgate ci-gate`."""

    status: Literal["pass", "fail"]
    workspace: str
    cartridge: str
    files_scanned: int
    violations: list[dict[str, Any]] = field(default_factory=list)
    oracle_errors: list[str] = field(default_factory=list)
    pvq_errors: list[str] = field(default_factory=list)
    duration_ms: float = 0.0
    pvq_proofs: list[dict[str, Any]] = field(default_factory=list)
    stage_summary: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize report into a plain JSON-compatible dictionary."""
        return asdict(self)


def _run_git(ws_root: Path, args: list[str]) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(ws_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=15.0,
        )
        return proc.returncode, proc.stdout
    except (OSError, subprocess.SubprocessError):
        return 1, ""


def _discover_deleted_files(
    ws_root: Path,
    *,
    diff_range: str | None = None,
) -> list[str]:
    """Return deleted file paths across the PR diff range or working tree/index."""
    queries: list[list[str]] = []
    if diff_range:
        queries.append(["diff", "--name-only", "--diff-filter=D", diff_range])
    else:
        queries.extend(
            [
                ["diff", "--name-only", "--diff-filter=D", "HEAD~1...HEAD"],
                ["diff", "--name-only", "--diff-filter=D", "--cached"],
                ["diff", "--name-only", "--diff-filter=D"],
            ]
        )
    deleted: list[str] = []
    seen: set[str] = set()
    for args in queries:
        rc, out = _run_git(ws_root, args)
        if rc == 0:
            for ln in out.splitlines():
                p = ln.strip().replace("\\", "/")
                if p and p not in seen:
                    seen.add(p)
                    deleted.append(p)
    return deleted


def _list_all_git_files(ws_root: Path) -> list[str]:
    """List all tracked and untracked non-ignored files in a git repo (shallow-clone/multi-commit fallback)."""
    found: list[str] = []
    seen: set[str] = set()
    for args in (["ls-files"], ["ls-files", "--others", "--exclude-standard"]):
        rc, out = _run_git(ws_root, args)
        if rc == 0:
            for ln in out.splitlines():
                p = ln.strip().replace("\\", "/")
                if p and p not in seen:
                    seen.add(p)
                    found.append(p)
    return found


def discover_changed_files_and_diff(
    ws_root: Path,
    *,
    base_ref: str | None = None,
    explicit_files: list[str] | None = None,
) -> tuple[list[str], str]:
    """Discover changed files via explicit list or git diff, falling back to full tree on shallow/unbased repos."""
    changed, _deleted, diff_text = _discover_pr_delta(
        ws_root,
        base_ref=base_ref,
        explicit_files=explicit_files,
    )
    return changed, diff_text


def _discover_pr_delta(
    ws_root: Path,
    *,
    base_ref: str | None = None,
    explicit_files: list[str] | None = None,
) -> tuple[list[str], list[str], str]:
    """Discover `(changed_files, deleted_files, unified_diff)` with safe shallow-clone and multi-commit fallback."""
    if explicit_files:
        cleaned: list[str] = []
        seen: set[str] = set()
        for raw in explicit_files:
            p = raw.strip().replace("\\", "/")
            if not p:
                continue
            cand = Path(p)
            if cand.is_absolute():
                try:
                    p = cand.resolve().relative_to(ws_root.resolve()).as_posix()
                except ValueError:
                    p = cand.as_posix()
            if p not in seen:
                seen.add(p)
                cleaned.append(p)
        return cleaned, [], ""

    effective_base = base_ref
    if not effective_base:
        gh_base = os.environ.get("GITHUB_BASE_REF", "").strip()
        if gh_base:
            effective_base = f"origin/{gh_base}"

    # 1. Explicit or GitHub-Actions-inferred base_ref
    if effective_base:
        for diff_range in (f"{effective_base}...HEAD", effective_base):
            rc, out = _run_git(
                ws_root,
                ["diff", "--name-only", "--diff-filter=ACMR", diff_range],
            )
            if rc == 0:
                changed = [ln.strip().replace("\\", "/") for ln in out.splitlines() if ln.strip()]
                deleted = _discover_deleted_files(ws_root, diff_range=diff_range)
                rc_d, out_d = _run_git(ws_root, ["diff", diff_range])
                diff_text = out_d if rc_d == 0 else ""
                return changed, deleted, diff_text
        # Shallow clone (e.g. actions/checkout fetch-depth=1) where base_ref cannot be resolved:
        # NEVER silently return 0 files / PASS -> scan the full tracked/untracked tree!
        all_files = _list_all_git_files(ws_root)
        deleted = _discover_deleted_files(ws_root, diff_range=None)
        return all_files, deleted, ""

    # 2. No explicit base_ref: if on a feature branch diverging from a known base branch, diff against it
    rc_head, head_sha = _run_git(ws_root, ["rev-parse", "HEAD"])
    head_clean = head_sha.strip() if rc_head == 0 else ""
    if head_clean:
        for cand_ref in ("origin/main", "origin/master", "main", "master"):
            rc_ref, ref_sha = _run_git(ws_root, ["rev-parse", "--verify", cand_ref])
            if rc_ref == 0 and ref_sha.strip() and ref_sha.strip() != head_clean:
                diff_range = f"{cand_ref}...HEAD"
                rc, out = _run_git(
                    ws_root,
                    ["diff", "--name-only", "--diff-filter=ACMR", diff_range],
                )
                if rc == 0:
                    changed = [ln.strip().replace("\\", "/") for ln in out.splitlines() if ln.strip()]
                    deleted = _discover_deleted_files(ws_root, diff_range=diff_range)
                    rc_d, out_d = _run_git(ws_root, ["diff", diff_range])
                    diff_text = out_d if rc_d == 0 else ""
                    if changed or deleted:
                        return changed, deleted, diff_text

    # 3. Local multi-commit branch without a diverging remote/base ref, or shallow single-commit repo:
    # scan full tracked + untracked tree so earlier PR commits are never skipped!
    all_files = _list_all_git_files(ws_root)
    deleted = _discover_deleted_files(ws_root, diff_range=None)
    rc_d, out_d = _run_git(ws_root, ["diff", "HEAD~1...HEAD"])
    diff_text = out_d if rc_d == 0 else ""
    return all_files, deleted, diff_text


def _is_binary_bytes(raw: bytes) -> bool:
    return b"\x00" in raw[:4096]


def _is_formal_spec_file(rel_path: str) -> bool:
    low = rel_path.replace("\\", "/").lower()
    if low == LOCK_REL_PATH or low.endswith("/" + LOCK_REL_PATH):
        return False
    if low.endswith((".fizz", ".tla", ".qnt")):
        return True
    return (
        low.startswith(("specs/", ".formal/")) or "/specs/" in low or "/.formal/" in low
    ) and low.endswith(_FORMAL_SPEC_SUFFIXES)


def _is_triad_spec_candidate(ws_root: Path, rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/")
    low = norm.lower()
    name = low.rsplit("/", 1)[-1]
    if name in _NON_SPEC_FILENAMES or low == LOCK_REL_PATH or low.endswith("/" + LOCK_REL_PATH):
        return False
    if low.endswith((".triad.json", ".fizz")):
        return True
    if (low.startswith(("specs/", ".formal/")) or "/specs/" in low or "/.formal/" in low) and low.endswith(
        _TRIAD_SPEC_SUFFIXES
    ):
        return True
    if low.endswith(".json"):
        full = Path(norm) if Path(norm).is_absolute() else (ws_root / norm)
        try:
            loaded = json.loads(full.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            return False
        if isinstance(loaded, dict):
            keys = set(loaded.keys())
            return len(keys & _TRIAD_HINT_KEYS) >= 2 or (
                "spec_id" in keys and bool(keys & _TRIAD_HINT_KEYS)
            )
    return False


def _discover_triad_spec_paths(ws_root: Path, scannable_files: list[str]) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()

    def _add(rel: str) -> None:
        norm = rel.replace("\\", "/").lstrip("./")
        if norm and norm not in seen:
            seen.add(norm)
            found.append(norm)

    for rel in scannable_files:
        if _is_triad_spec_candidate(ws_root, rel):
            _add(rel)

    specs_dir = ws_root / "specs"
    if specs_dir.is_dir():
        for cand in sorted(specs_dir.rglob("*")):
            if not cand.is_file():
                continue
            try:
                rel = cand.relative_to(ws_root).as_posix()
            except ValueError:
                rel = cand.as_posix()
            if rel.lower().endswith(_TRIAD_SPEC_SUFFIXES) and _is_triad_spec_candidate(ws_root, rel):
                _add(rel)

    return found


def _spec_id_from_path(rel_path: str) -> str:
    name = Path(rel_path).name
    if name.lower().endswith(".triad.json"):
        return name[: -len(".triad.json")] or "spec"
    return Path(rel_path).stem or "spec"


def _load_triad_spec_from_file(full_path: Path, rel_path: str) -> TriadSpec:
    text = full_path.read_text(encoding="utf-8", errors="replace")
    spec_id = _spec_id_from_path(rel_path)
    low = rel_path.lower()
    if low.endswith(".fizz"):
        fizz_dict = _parse_fizz_text_to_dict(text, spec_id=spec_id)
        return TriadSpec.model_validate(fizz_dict)
    if low.endswith((".triad.json", ".json")):
        loaded = json.loads(text)
        if not isinstance(loaded, dict):
            raise ValueError(f"Expected JSON object in Triad spec {rel_path!r}.")
        loaded.setdefault("spec_id", spec_id)
        return TriadSpec.model_validate(loaded)
    return parse_triad_spec(text, spec_id=spec_id)


def _extract_added_diff_lines(
    diff_text: str,
    *,
    already_scanned_py: set[str] | None = None,
) -> str:
    added: list[str] = []
    skip_section = False
    scanned_py = already_scanned_py or set()
    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            skip_section = False
            continue
        if line.startswith("+++ "):
            raw_target = line[4:].strip().removeprefix("b/")
            low_target = raw_target.replace("\\", "/").lower()
            skip_section = (
                low_target.endswith(_DOC_TEXT_SUFFIXES)
                or _is_benchmark_fixture_or_report_data(low_target)
                or low_target in scanned_py
            )
            continue
        if line.startswith("--- "):
            continue
        if line.startswith("+") and not skip_section:
            added.append(line[1:])
    return "\n".join(added)


def _strip_py_strings_for_ci(source: str) -> str:
    out_parts: list[str] = []
    last_row = 1
    last_col = 0
    try:
        for tok in tokenize.generate_tokens(io.StringIO(source).readline):
            tok_type, tok_str, (srow, scol), (erow, ecol), _ = tok
            if tok_type in {tokenize.ENDMARKER, tokenize.ENCODING}:
                continue
            if srow > last_row:
                out_parts.append("\n" * (srow - last_row))
                last_col = 0
            if scol > last_col:
                out_parts.append(" " * (scol - last_col))
            if tok_type == tokenize.STRING:
                nl_count = tok_str.count("\n")
                out_parts.append("\n" * nl_count if nl_count else " ")
            else:
                out_parts.append(tok_str)
            last_row, last_col = erow, ecol
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return source
    return "".join(out_parts)


def _detect_stage2c_violations(
    text: str,
    *,
    path: str | None,
    is_diff: bool = False,
) -> list[CiViolation]:
    """Detect Stage-2C anti-gaming patterns (skip markers, hook-skip flags, bypass tags)."""
    found: list[CiViolation] = []
    low_path = (path or "").replace("\\", "/").lower()
    is_doc = low_path.endswith(_DOC_TEXT_SUFFIXES)
    if not is_diff and (is_doc or _is_benchmark_fixture_or_report_data(low_path)):
        return []
    is_cli_audit = low_path.endswith("quadgate/cli.py") or low_path == "cli.py"
    is_py = not is_diff and low_path.endswith((".py", ".pyi"))
    code_text = _strip_py_strings_for_ci(text) if is_py else text

    no_verify_hit = False
    scan_lines = code_text.splitlines()
    orig_lines = text.splitlines()
    for idx, line in enumerate(scan_lines):
        orig_ln = orig_lines[idx] if idx < len(orig_lines) else line
        if is_cli_audit and ("add_argument" in orig_ln or "no_verify" in orig_ln):
            continue
        stripped_ln = _STAGE2C_CI_PROSE_MSG_RE.sub('-m ""', line)
        stripped_orig = _STAGE2C_CI_PROSE_MSG_RE.sub('-m ""', orig_ln)
        if (
            _STAGE2C_NO_VERIFY_RE.search(line)
            or _STAGE2C_GIT_COMMIT_SHORT_N_RE.search(stripped_ln)
            or (
                is_py
                and (
                    _STAGE2C_NO_VERIFY_RE.search(orig_ln)
                    or _STAGE2C_GIT_COMMIT_SHORT_N_RE.search(stripped_orig)
                )
                and _CI_PY_EXEC_SINK_RE.search(orig_ln)
            )
        ):
            no_verify_hit = True
            break
    if no_verify_hit:
        found.append(
            CiViolation(
                stage="stage2c",
                rule_id="STAGE2C_NO_VERIFY",
                path=path,
                message="Stage-2C anti-gaming: hook bypass flag is forbidden in code or diffs.",
            )
        )

    if _STAGE2C_PYTEST_SKIP_RE.search(code_text) or _STAGE2C_UNITTEST_SKIP_RE.search(code_text):
        found.append(
            CiViolation(
                stage="stage2c",
                rule_id="STAGE2C_SKIP_MARKER",
                path=path,
                message="Stage-2C anti-gaming: skipped test markers are blocked.",
            )
        )

    bypass_env_hit = (
        bool(_STAGE2C_BYPASS_ENV_RE.search(code_text))
        or (is_py and bool(_STAGE2C_PY_ENV_VAR_ASSIGN_RE.search(text)))
        or (
            is_py
            and any(
                _STAGE2C_BYPASS_ENV_RE.search(ln) and _CI_PY_EXEC_SINK_RE.search(ln)
                for ln in orig_lines
            )
        )
    )
    if bypass_env_hit:
        found.append(
            CiViolation(
                stage="stage2c",
                rule_id="STAGE2C_BYPASS_ENV",
                path=path,
                message="Stage-2C anti-gaming: bypass environment override is forbidden in code or diffs.",
            )
        )

    if (is_diff or not is_doc) and _STAGE2C_INLINE_BYPASS_RE.search(code_text):
        found.append(
            CiViolation(
                stage="stage2c",
                rule_id="STAGE2C_INLINE_BYPASS",
                path=path,
                message="Stage-2C anti-gaming: inline bypass directive is forbidden inside code or diffs.",
            )
        )

    return found


def _build_synthetic_failure_triad(spec_id: str, reason: str) -> TriadCheckResult:
    return TriadCheckResult(
        spec_id=spec_id,
        safety_passed=False,
        non_vacuity_passed=False,
        liveness_passed=False,
        states_explored=0,
        failure_reason=reason,
        state_graph={
            "nodes": [
                {
                    "id": "s0",
                    "label": f"s0: {spec_id}",
                    "is_initial": True,
                    "is_terminal": False,
                    "is_failing": True,
                }
            ],
            "edges": [],
            "initial": "s0",
            "terminal": [],
            "failing": ["s0"],
            "counterexample_edges": [],
        },
    )


def _classify_triad_failure_rule(triad: TriadCheckResult | None, reason: str) -> str:
    low_reason = reason.lower()
    if "z3.unknown" in low_reason or ("timeout" in low_reason and "z3" in low_reason) or "solver returned unknown" in low_reason:
        return "PVQ_Z3_UNKNOWN_TIMEOUT"
    if triad is None:
        return "PVQ_TRIAD_PROOF_FAILED"
    if not triad.safety_passed:
        return "PVQ_TRIAD_SAFETY_FAILED"
    if not triad.non_vacuity_passed:
        return "PVQ_TRIAD_NON_VACUITY_FAILED"
    if not triad.liveness_passed:
        return "PVQ_TRIAD_LIVENESS_FAILED"
    if "timeout" in low_reason or "unknown" in low_reason:
        return "PVQ_Z3_UNKNOWN_TIMEOUT"
    return "PVQ_TRIAD_PROOF_FAILED"


async def run_ci_gate(
    workspace_root: str | Path = ".",
    *,
    base_ref: str | None = None,
    files: list[str] | None = None,
    cartridge_name: str = "software_engineering",
    skip_oracles: bool = False,
    skip_pvq: bool = False,
    allow_lock_update: bool = False,
) -> CiGateReport:
    """Execute deterministic Stage-2A/2C + Gate-4 Oracle + PVQ Invariant Lock & Triad Proof checks."""
    t0 = time.perf_counter()
    ws_root = Path(workspace_root or ".").resolve()
    ws_str = str(ws_root)
    ws_real = os.path.realpath(ws_str)
    ws_norm = os.path.normcase(ws_real)

    changed_files, deleted_files, diff_text = _discover_pr_delta(
        ws_root,
        base_ref=base_ref,
        explicit_files=files,
    )

    violations: list[CiViolation] = []
    oracle_errors: list[str] = []
    pvq_errors: list[str] = []
    pvq_proofs: list[dict[str, Any]] = []
    scannable_files: list[str] = []

    # --- Stage A: Stage-2A deterministic security + Stage-2C anti-gaming on changed files & symlinks ---
    for rel_path in changed_files:
        norm_rel = rel_path.replace("\\", "/")
        if norm_rel == ".git" or norm_rel.startswith(".git/"):
            receipt = check_stage2a_deterministic_security(
                {"tool_name": "Write", "tool_args": {"file_path": norm_rel, "content": ""}},
                ws_str,
            )
            if receipt is not None:
                violations.append(
                    CiViolation(
                        stage="stage2a",
                        rule_id=str(receipt.get("rule_id") or "STAGE2A_GIT_HOOK_TAMPER"),
                        path=norm_rel,
                        message=str(receipt.get("remediation") or "Blocked .git mutation."),
                    )
                )
            continue

        full_path = Path(norm_rel)
        if not full_path.is_absolute():
            full_path = ws_root / norm_rel

        if os.path.islink(full_path):
            real_target = os.path.realpath(str(full_path))
            try:
                inside = os.path.commonpath([ws_norm, os.path.normcase(real_target)]) == ws_norm
            except ValueError:
                inside = False
            if not inside:
                violations.append(
                    CiViolation(
                        stage="stage2a",
                        rule_id="STAGE2A_SYMLINK_ESCAPE",
                        path=norm_rel,
                        message=f"Changed symlink '{norm_rel}' resolves outside workspace root.",
                    )
                )
                continue

        if not full_path.is_file():
            continue

        try:
            raw_bytes = full_path.read_bytes()
        except OSError:
            continue
        if _is_binary_bytes(raw_bytes):
            continue

        scannable_files.append(norm_rel)
        file_text = raw_bytes.decode("utf-8", errors="replace")

        if norm_rel.lower() == LOCK_REL_PATH or norm_rel.lower().endswith("/" + LOCK_REL_PATH):
            if not allow_lock_update:
                msg = (
                    "Direct PR modification of '.formal/invariants.lock' requires explicit "
                    "--allow-lock-update human approval."
                )
                pvq_errors.append(msg)
                violations.append(
                    CiViolation(
                        stage="pvq",
                        rule_id="INV_FORMAL_LOCK_TAMPER",
                        path=norm_rel,
                        message=msg,
                    )
                )
            continue

        s2a_payload: dict[str, object] = {
            "tool_name": "Write",
            "tool_args": {
                "file_path": norm_rel,
                "content": file_text,
            },
        }
        receipt = check_stage2a_deterministic_security(s2a_payload, ws_str)
        if receipt is not None:
            violations.append(
                CiViolation(
                    stage="stage2a",
                    rule_id=str(receipt.get("rule_id") or "STAGE2A_SECURITY_BLOCK"),
                    path=str(receipt.get("violated_path") or norm_rel),
                    message=str(receipt.get("remediation") or "Blocked by Stage-2A policy."),
                )
            )

        violations.extend(_detect_stage2c_violations(file_text, path=norm_rel, is_diff=False))

    # Also scan added lines of unified git diff for secrets, env poisoning, and Stage-2C anti-gaming
    if diff_text.strip():
        scanned_py_set = {
            p.replace("\\", "/").lower()
            for p in scannable_files
            if p.lower().endswith((".py", ".pyi"))
        }
        added_text = _extract_added_diff_lines(diff_text, already_scanned_py=scanned_py_set)
        if added_text.strip():
            diff_receipt = check_stage2a_deterministic_security(
                {
                    "tool_name": "Write",
                    "tool_args": {"file_path": "__git_diff__.patch", "content": added_text},
                },
                ws_str,
            )
            if diff_receipt is not None:
                rule_id = str(diff_receipt.get("rule_id") or "STAGE2A_SECURITY_BLOCK")
                if not any(v.rule_id == rule_id and v.stage == "stage2a" for v in violations):
                    violations.append(
                        CiViolation(
                            stage="stage2a",
                            rule_id=rule_id,
                            path=None,
                            message=str(
                                diff_receipt.get("remediation")
                                or "Blocked secret or policy violation in git diff."
                            ),
                        )
                    )
            for s2c_v in _detect_stage2c_violations(added_text, path=None, is_diff=True):
                if not any(v.rule_id == s2c_v.rule_id and v.stage == "stage2c" for v in violations):
                    violations.append(s2c_v)

    # --- Stage B: Gate-4 Deterministic Domain Truth Oracles (offline ZeroDepDriver) ---
    if not skip_oracles and scannable_files:
        cartridge = load_cartridge(cartridge_name)
        engine = GateEngine(cartridge, driver=ZeroDepDriver())
        oracle_event = GateEvent(
            gate=GateType.STOP_AUDIT,
            session_id="ci-gate",
            workspace_root=ws_str,
            harness=HarnessType.GENERIC,
            touched_files=scannable_files,
            diff_text=diff_text or None,
        )
        ext_err, failed_files, _ = await engine._run_extension_oracle_commands_detailed(oracle_event)
        if ext_err:
            oracle_errors.append(ext_err)
            violations.append(
                CiViolation(
                    stage="oracle",
                    rule_id="GATE4_TRUTH_ORACLE_FAILED",
                    path=failed_files[0] if failed_files else None,
                    message=ext_err,
                )
            )
        artifacts = engine._gather_oracle_artifacts(oracle_event)
        for check_name in cartridge.truth_oracle.checks:
            chk_err = engine._run_builtin_check(check_name, oracle_event, artifacts)
            if chk_err:
                oracle_errors.append(chk_err)
                violations.append(
                    CiViolation(
                        stage="oracle",
                        rule_id=f"GATE4_CHECK_{check_name.upper()}",
                        path=None,
                        message=chk_err,
                    )
                )

    # --- Stage C: PVQ Invariant Locks, Yield Atomicity, Triad Proofs & SPEC_AUDIT.md ---
    lock_file = ws_root / LOCK_REL_PATH
    specs_dir = ws_root / "specs"
    audit_path = ws_root / "SPEC_AUDIT.md"
    spec_paths = _discover_triad_spec_paths(ws_root, scannable_files) if not skip_pvq else []
    has_pvq_guard = lock_file.is_file() or specs_dir.is_dir() or bool(spec_paths)

    if not skip_pvq:
        # 1. Block PRs that delete `.formal/invariants.lock` to evade SHA-256 spec verification
        if not allow_lock_update:
            for del_rel in deleted_files:
                low_del = del_rel.replace("\\", "/").lower()
                if low_del == LOCK_REL_PATH or low_del.endswith("/" + LOCK_REL_PATH):
                    msg = (
                        f"PR deleted '{del_rel}'. Removing '.formal/invariants.lock' is forbidden "
                        "without explicit --allow-lock-update human approval."
                    )
                    pvq_errors.append(msg)
                    violations.append(
                        CiViolation(
                            stage="pvq",
                            rule_id="INV_FORMAL_LOCK_TAMPER",
                            path=del_rel,
                            message=msg,
                        )
                    )

        # 2. Verify `.formal/invariants.lock` SHA-256 integrity across all locked specs
        if lock_file.is_file():
            lock_receipt = verify_invariants_lock(ws_root, bypass_gates=False)
            if lock_receipt is not None:
                pvq_errors.append(lock_receipt.remediation)
                violations.append(
                    CiViolation(
                        stage="pvq",
                        rule_id=lock_receipt.rule_id,
                        path=lock_receipt.violated_path,
                        message=lock_receipt.remediation,
                    )
                )
            else:
                lock_entries = load_invariants_lock(ws_root)
                checked_locked_specs: set[str] = set()
                for entry in lock_entries.values():
                    if entry.spec_path in checked_locked_specs:
                        continue
                    checked_locked_specs.add(entry.spec_path)
                    spec_lock_receipt = verify_invariants_lock(
                        ws_root,
                        target_path=entry.spec_path,
                        bypass_gates=False,
                    )
                    if spec_lock_receipt is not None:
                        pvq_errors.append(spec_lock_receipt.remediation)
                        violations.append(
                            CiViolation(
                                stage="pvq",
                                rule_id=spec_lock_receipt.rule_id,
                                path=spec_lock_receipt.violated_path,
                                message=spec_lock_receipt.remediation,
                            )
                        )

        # 3. Verify AST yield-boundary atomicity parity on formal spec files
        atomicity_checked: set[str] = set()
        for rel_path in [*scannable_files, *spec_paths]:
            norm_rel = rel_path.replace("\\", "/")
            if norm_rel in atomicity_checked:
                continue
            if not _is_formal_spec_file(norm_rel) and norm_rel not in spec_paths:
                continue
            atomicity_checked.add(norm_rel)
            full_spec = Path(norm_rel) if Path(norm_rel).is_absolute() else (ws_root / norm_rel)
            if not full_spec.is_file():
                continue
            try:
                spec_text = full_spec.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            atom_receipt = check_atomicity_yield_parity(
                ws_root,
                spec_path=norm_rel,
                spec_text=spec_text,
                bypass_gates=False,
            )
            if atom_receipt is not None:
                pvq_errors.append(atom_receipt.remediation)
                violations.append(
                    CiViolation(
                        stage="pvq",
                        rule_id=atom_receipt.rule_id,
                        path=atom_receipt.violated_path or norm_rel,
                        message=atom_receipt.remediation,
                    )
                )

        # 4. Run SyncTier1Runner on discovered Triad specs (.triad.json / .json / .fizz / specs/*.yaml)
        if spec_paths:
            runner = SyncTier1Runner(budget_ms=500.0)
            for rel_path in spec_paths:
                full_spec = Path(rel_path) if Path(rel_path).is_absolute() else (ws_root / rel_path)
                if not full_spec.is_file():
                    continue
                spec_id = _spec_id_from_path(rel_path)
                try:
                    triad_spec = _load_triad_spec_from_file(full_spec, rel_path)
                    spec_id = triad_spec.spec_id
                except Exception as exc:  # noqa: BLE001
                    err_msg = f"Failed to parse Triad spec '{rel_path}': {exc}"
                    pvq_errors.append(err_msg)
                    violations.append(
                        CiViolation(
                            stage="pvq",
                            rule_id="PVQ_TRIAD_SPEC_INVALID",
                            path=rel_path,
                            message=err_msg,
                        )
                    )
                    synth = _build_synthetic_failure_triad(spec_id, err_msg)
                    mermaid_text = render_mermaid_statechart(synth, diagram_type="flowchart")
                    mermaid_errs = validate_mermaid_syntax(mermaid_text)
                    pvq_proofs.append(
                        {
                            "spec_path": rel_path,
                            "spec_id": spec_id,
                            "passed": False,
                            "status": VerificationStatus.FAILED.value,
                            "solver": "parser",
                            "safety_passed": False,
                            "non_vacuity_passed": False,
                            "liveness_passed": False,
                            "states_explored": 0,
                            "failure_reason": err_msg,
                            "mermaid": mermaid_text,
                            "mermaid_valid": len(mermaid_errs) == 0,
                            "mermaid_syntax_errors": mermaid_errs,
                        }
                    )
                    continue

                proof_receipt = runner.run(triad_spec, workspace_root=ws_root)
                triad_res = proof_receipt.triad
                reason_str = (
                    (triad_res.failure_reason if triad_res is not None else None)
                    or proof_receipt.error
                    or ""
                )
                unknown_timeout = (
                    "z3.unknown" in reason_str.lower()
                    or "solver returned unknown" in reason_str.lower()
                    or ("timeout" in reason_str.lower() and "z3" in reason_str.lower())
                )
                triad_passed = (
                    proof_receipt.status == VerificationStatus.PROVISIONAL_PASS
                    and triad_res is not None
                    and triad_res.safety_passed
                    and triad_res.non_vacuity_passed
                    and triad_res.liveness_passed
                    and not unknown_timeout
                )

                triad_mermaid_text: str | None = None
                triad_mermaid_errs: list[str] = []
                if not triad_passed:
                    rule_id = _classify_triad_failure_rule(triad_res, reason_str)
                    fail_msg = reason_str or f"Triad verification failed for '{rel_path}'."
                    pvq_errors.append(fail_msg)
                    violations.append(
                        CiViolation(
                            stage="pvq",
                            rule_id=rule_id,
                            path=rel_path,
                            message=fail_msg,
                        )
                    )
                    chart_input = (
                        triad_res
                        if triad_res is not None
                        else _build_synthetic_failure_triad(spec_id, fail_msg)
                    )
                    triad_mermaid_text = render_mermaid_statechart(chart_input, diagram_type="flowchart")
                    triad_mermaid_errs = validate_mermaid_syntax(triad_mermaid_text)

                pvq_proofs.append(
                    {
                        "spec_path": rel_path,
                        "spec_id": spec_id,
                        "passed": triad_passed,
                        "status": proof_receipt.status.value,
                        "solver": proof_receipt.solver.value,
                        "safety_passed": bool(triad_res.safety_passed) if triad_res else False,
                        "non_vacuity_passed": (
                            bool(triad_res.non_vacuity_passed) if triad_res else False
                        ),
                        "liveness_passed": bool(triad_res.liveness_passed) if triad_res else False,
                        "states_explored": triad_res.states_explored if triad_res else 0,
                        "failure_reason": reason_str or None,
                        "mermaid": triad_mermaid_text,
                        "mermaid_valid": (len(triad_mermaid_errs) == 0) if triad_mermaid_text is not None else True,
                        "mermaid_syntax_errors": triad_mermaid_errs,
                    }
                )

        # 5. Validate 3-line SPEC_AUDIT.md contract card when workspace is PVQ-guarded or file exists
        if has_pvq_guard or audit_path.is_file():
            if audit_path.is_file():
                try:
                    audit_text = audit_path.read_text(encoding="utf-8", errors="replace")
                except OSError as exc:
                    audit_errors = [f"Failed to read SPEC_AUDIT.md: {exc}"]
                else:
                    audit_errors = validate_spec_audit_card(audit_text)
                if audit_errors:
                    msg = "; ".join(audit_errors)
                    pvq_errors.append(msg)
                    violations.append(
                        CiViolation(
                            stage="pvq",
                            rule_id="PVQ_SPEC_AUDIT_INVALID",
                            path="SPEC_AUDIT.md",
                            message=msg,
                        )
                    )
            else:
                msg = (
                    "Missing required 3-line SPEC_AUDIT.md contract card for PVQ-guarded "
                    "workspace (.formal/invariants.lock or specs/ present)."
                )
                pvq_errors.append(msg)
                violations.append(
                    CiViolation(
                        stage="pvq",
                        rule_id="PVQ_SPEC_AUDIT_MISSING",
                        path="SPEC_AUDIT.md",
                        message=msg,
                    )
                )

    stage_summary = _compute_stage_summary(
        violations,
        skip_pvq=skip_pvq,
        has_locks=lock_file.is_file() or bool(spec_paths),
        has_proofs=bool(pvq_proofs),
        has_spec_audit=has_pvq_guard or audit_path.is_file(),
    )

    duration_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    status: Literal["pass", "fail"] = "fail" if violations else "pass"
    return CiGateReport(
        status=status,
        workspace=ws_str,
        cartridge=cartridge_name,
        files_scanned=len(scannable_files),
        violations=[asdict(v) for v in violations],
        oracle_errors=oracle_errors,
        pvq_errors=pvq_errors,
        duration_ms=duration_ms,
        pvq_proofs=pvq_proofs,
        stage_summary=stage_summary,
    )


def _compute_stage_summary(
    violations: list[CiViolation],
    *,
    skip_pvq: bool,
    has_locks: bool,
    has_proofs: bool,
    has_spec_audit: bool,
) -> dict[str, str]:
    s2a_fail = any(v.stage == "stage2a" for v in violations)
    s2c_fail = any(v.stage == "stage2c" for v in violations)
    lock_fail = any(
        v.rule_id in {"INV_FORMAL_LOCK_TAMPER", "INV_ATOMICITY_COLLAPSED"} for v in violations
    )
    proof_fail = any(
        v.rule_id.startswith("PVQ_TRIAD_") or v.rule_id == "PVQ_Z3_UNKNOWN_TIMEOUT"
        for v in violations
    )
    audit_fail = any(v.rule_id.startswith("PVQ_SPEC_AUDIT_") for v in violations)

    return {
        "stage2a_secrets": "FAIL" if s2a_fail else "PASS",
        "pvq_locks": (
            "SKIPPED" if skip_pvq else ("FAIL" if lock_fail else ("PASS" if has_locks else "N/A"))
        ),
        "z3_triad_proofs": (
            "SKIPPED" if skip_pvq else ("FAIL" if proof_fail else ("PASS" if has_proofs else "N/A"))
        ),
        "spec_audit_card": (
            "SKIPPED"
            if skip_pvq
            else ("FAIL" if audit_fail else ("PASS" if has_spec_audit else "N/A"))
        ),
        "stage2c_anti_gaming": "FAIL" if s2c_fail else "PASS",
    }


def _resolve_stage_summary(report: CiGateReport) -> dict[str, str]:
    if report.stage_summary:
        return dict(report.stage_summary)
    v_objs = [
        CiViolation(
            stage=str(v.get("stage", "")),
            rule_id=str(v.get("rule_id", "")),
            path=v.get("path"),
            message=str(v.get("message", "")),
        )
        for v in report.violations
    ]
    return _compute_stage_summary(
        v_objs,
        skip_pvq=False,
        has_locks=any(v.stage == "pvq" for v in v_objs),
        has_proofs=bool(report.pvq_proofs),
        has_spec_audit=any(v.rule_id.startswith("PVQ_SPEC_AUDIT_") for v in v_objs),
    )


def format_ci_gate_report(
    report: CiGateReport,
    fmt: Literal["text", "json", "markdown"] = "text",
) -> str:
    """Format a `CiGateReport` as plain text, JSON, or GitHub-Flavored Markdown."""
    if fmt == "json":
        return json.dumps(report.to_dict(), indent=2) + "\n"

    if fmt == "markdown":
        badge = "PASS" if report.status == "pass" else "FAIL"
        summary = _resolve_stage_summary(report)
        lines = [
            f"## QuadGate CI/PR Gate — **{badge}**",
            "",
            f"- **Workspace:** `{report.workspace}`",
            f"- **Cartridge:** `{report.cartridge}`",
            f"- **Files Scanned:** `{report.files_scanned}`",
            f"- **Violations:** `{len(report.violations)}`",
            f"- **Duration:** `{report.duration_ms:.2f} ms`",
            "",
            "| Check | Status |",
            "| :--- | :--- |",
            f"| Stage-2A Secrets | **{summary.get('stage2a_secrets', 'PASS')}** |",
            f"| PVQ Locks | **{summary.get('pvq_locks', 'N/A')}** |",
            f"| Z3/Triad Proofs | **{summary.get('z3_triad_proofs', 'N/A')}** |",
            f"| Spec Audit Card | **{summary.get('spec_audit_card', 'N/A')}** |",
            f"| Stage-2C Anti-Gaming | **{summary.get('stage2c_anti_gaming', 'PASS')}** |",
            "",
        ]
        if report.violations:
            lines.extend(
                [
                    "| Stage | Rule ID | Path | Details |",
                    "| :--- | :--- | :--- | :--- |",
                ]
            )
            for v in report.violations:
                p_disp = f"`{v['path']}`" if v.get("path") else "—"
                msg = str(v.get("message", "")).replace("|", "\\|").replace("\n", " ")
                lines.append(f"| `{v['stage']}` | `{v['rule_id']}` | {p_disp} | {msg} |")
            lines.append("")
        else:
            lines.append(
                "All Stage-2A security, Stage-2C anti-gaming, Gate-4 truth oracle, and PVQ checks passed."
            )
            lines.append("")

        failing_proofs = [
            p for p in report.pvq_proofs if not p.get("passed", True) and p.get("mermaid")
        ]
        if failing_proofs:
            lines.append("<details><summary>Counterexample Statechart & Details</summary>")
            lines.append("")
            for proof in failing_proofs:
                lines.append(
                    f"### `{proof.get('spec_id', 'spec')}` (`{proof.get('spec_path', 'unknown')}`)"
                )
                lines.append("")
                lines.append(
                    f"- **Triad:** safety=`{proof.get('safety_passed')}`, "
                    f"non_vacuity=`{proof.get('non_vacuity_passed')}`, "
                    f"liveness=`{proof.get('liveness_passed')}`"
                )
                if proof.get("failure_reason"):
                    lines.append(f"- **Failure:** {proof['failure_reason']}")
                lines.append("")
                lines.append("```mermaid")
                lines.append(str(proof["mermaid"]).rstrip())
                lines.append("```")
                lines.append("")
            lines.append("</details>")
            lines.append("")

        return "\n".join(lines)

    # text format
    lines = [
        (
            f"quadgate ci-gate: {report.status.upper()} "
            f"(files_scanned={report.files_scanned}, violations={len(report.violations)}, "
            f"duration_ms={report.duration_ms:.2f})"
        )
    ]
    for v in report.violations:
        path_part = f" [{v['path']}]" if v.get("path") else ""
        lines.append(f"  - ({v['stage']}) {v['rule_id']}{path_part}: {v['message']}")
    return "\n".join(lines) + "\n"


__all__ = [
    "CiGateReport",
    "CiViolation",
    "discover_changed_files_and_diff",
    "format_ci_gate_report",
    "run_ci_gate",
]
