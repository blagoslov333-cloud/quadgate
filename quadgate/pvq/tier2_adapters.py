"""Asynchronous Tier-2 formal verification solver adapters (TLC, Quint, Kani, Lean 4)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from quadgate.contracts import (
    SolverBackend,
    TriadCheckResult,
    VerificationStatus,
    VerificationTier,
)
from quadgate.pvq.triad import (
    TriadExpressionError,
    TriadSpec,
    eval_triad_expr,
    parse_triad_spec,
)


class CommandOutput(BaseModel):
    """Result captured from an async command runner execution."""

    model_config = ConfigDict(extra="forbid")

    returncode: int
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    cancelled: bool = False
    pid: int | None = None
    duration_ms: float = Field(default=0.0, ge=0.0)


@runtime_checkable
class AsyncCommandRunner(Protocol):
    """Injectable async command runner protocol for real subprocesses or test replay."""

    async def run(
        self,
        argv: Sequence[str],
        *,
        cwd: str | Path | None = None,
        timeout_s: float = 60.0,
        env: Mapping[str, str] | None = None,
    ) -> CommandOutput:
        """Execute `argv` asynchronously and return `CommandOutput`."""
        ...


def _kill_process_tree(proc: asyncio.subprocess.Process) -> None:
    """Terminate a subprocess and its entire child process group across Windows and POSIX."""
    pid = proc.pid
    if pid is None:
        return
    if sys.platform.startswith("win"):
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                capture_output=True,
                timeout=3.0,
                creationflags=creationflags,
                check=False,
            )
        with contextlib.suppress(ProcessLookupError, OSError):
            proc.kill()
        return

    with contextlib.suppress(ProcessLookupError, OSError):
        pgid = os.getpgid(pid)
        os.killpg(pgid, signal.SIGKILL)
    with contextlib.suppress(ProcessLookupError, OSError):
        proc.kill()


def _close_process_transports(proc: asyncio.subprocess.Process) -> None:
    """Close subprocess pipe transports to prevent unclosed transport warnings on shutdown."""
    transport = getattr(proc, "_transport", None)
    if transport is not None:
        with contextlib.suppress(Exception):
            transport.close()


class SubprocessCommandRunner:
    """Default async subprocess runner with process-group isolation and kill-on-cancel hygiene."""

    def __init__(self) -> None:
        self._active_procs: set[asyncio.subprocess.Process] = set()

    @property
    def active_pids(self) -> list[int]:
        """Return PIDs of subprocesses currently tracked as active."""
        return [p.pid for p in self._active_procs if p.pid is not None and p.returncode is None]

    async def terminate_all(self) -> None:
        """Kill all tracked active subprocess trees and reap handles cleanly."""
        procs = list(self._active_procs)
        for proc in procs:
            if proc.returncode is None:
                _kill_process_tree(proc)
            with contextlib.suppress(Exception):
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            _close_process_transports(proc)
            self._active_procs.discard(proc)

    async def run(
        self,
        argv: Sequence[str],
        *,
        cwd: str | Path | None = None,
        timeout_s: float = 60.0,
        env: Mapping[str, str] | None = None,
    ) -> CommandOutput:
        """Spawn `argv` in an isolated process group, killing the entire tree on timeout/cancel."""
        if not argv:
            raise ValueError("argv must contain at least one executable argument.")

        t0 = time.perf_counter()
        merged_env: dict[str, str] | None = None
        if env is not None:
            merged_env = dict(os.environ)
            merged_env.update(env)

        spawn_kwargs: dict[str, Any] = {
            "stdout": asyncio.subprocess.PIPE,
            "stderr": asyncio.subprocess.PIPE,
            "cwd": str(cwd) if cwd is not None else None,
            "env": merged_env,
        }
        if sys.platform.startswith("win"):
            spawn_kwargs["creationflags"] = getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            ) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        else:
            spawn_kwargs["start_new_session"] = True

        proc = await asyncio.create_subprocess_exec(*argv, **spawn_kwargs)
        self._active_procs.add(proc)
        try:
            try:
                stdout_bytes, stderr_bytes = await asyncio.wait_for(
                    proc.communicate(),
                    timeout=timeout_s,
                )
            except TimeoutError:
                _kill_process_tree(proc)
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(proc.wait(), timeout=2.0)
                return CommandOutput(
                    returncode=-1,
                    stdout="",
                    stderr=f"Process timed out after {timeout_s:.2f}s.",
                    timed_out=True,
                    pid=proc.pid,
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                )
            except asyncio.CancelledError:
                _kill_process_tree(proc)
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(proc.wait(), timeout=2.0)
                raise

            return CommandOutput(
                returncode=int(proc.returncode or 0),
                stdout=stdout_bytes.decode("utf-8", errors="replace"),
                stderr=stderr_bytes.decode("utf-8", errors="replace"),
                pid=proc.pid,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
            )
        finally:
            _close_process_transports(proc)
            self._active_procs.discard(proc)


class Tier2JobSpec(BaseModel):
    """Canonical specification for an asynchronous Tier-2 formal verification job."""

    model_config = ConfigDict(extra="forbid")

    job_id: str = ""
    solver: SolverBackend
    workspace_root: str = "."
    workspace_hash: str = ""
    fn_name: str = "unknown"
    fn_ast_hash: str = ""
    commit_sha: str = ""
    spec_path: str | None = None
    spec_text: str | None = None
    config_path: str | None = None
    trace_path: str | None = None
    trace_events: list[dict[str, Any]] | None = None
    harness: str | None = None
    backend: str | None = None
    invariant: str | None = None
    mode: str | None = None
    timeout_s: float = Field(default=60.0, gt=0.0, le=600.0)
    extra_args: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class Tier2AdapterResult(BaseModel):
    """Structured result emitted by any Tier-2 formal solver adapter."""

    model_config = ConfigDict(extra="forbid")

    solver: SolverBackend
    status: VerificationStatus
    passed: bool
    exit_code: int = 0
    command: list[str] = Field(default_factory=list)
    states_explored: int = Field(default=0, ge=0)
    latency_ms: float = Field(default=0.0, ge=0.0)
    counterexample_trace: list[dict[str, Any]] = Field(default_factory=list)
    triad: TriadCheckResult | None = None
    stdout: str = ""
    stderr: str = ""
    error: str | None = None
    missing_prereqs: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


def _find_tla2tools_jar(workspace_root: str | Path | None = None) -> str | None:
    """Locate `tla2tools.jar` via `TLA2TOOLS_JAR` env or standard local paths."""
    env_jar = os.environ.get("TLA2TOOLS_JAR")
    if env_jar and Path(env_jar).expanduser().is_file():
        return str(Path(env_jar).expanduser())

    candidates: list[Path] = []
    if workspace_root is not None:
        ws = Path(workspace_root)
        candidates.extend([ws / "tla2tools.jar", ws / "tools" / "tla2tools.jar"])
    home_qg = Path(os.environ.get("QUADGATE_HOME", "~/.quadgate")).expanduser()
    candidates.extend([home_qg / "tla2tools.jar", Path("~/.tla/tla2tools.jar").expanduser()])
    for cand in candidates:
        if cand.is_file():
            return str(cand)
    return None


def check_tier2_prereqs(*, workspace_root: str | Path | None = None) -> dict[str, Any]:
    """Probe Tier-2 formal solver binaries (`tlc`, `quint`, `kani`, `lean4`) and return install guidance."""
    tlc_bin = shutil.which("tlc")
    java_bin = shutil.which("java")
    tla_jar = _find_tla2tools_jar(workspace_root)
    tlc_available = bool(tlc_bin or (java_bin and tla_jar))
    tlc_missing: list[str] = []
    if not tlc_available:
        if not tlc_bin:
            tlc_missing.append("tlc")
        if not java_bin:
            tlc_missing.append("java")
        if not tla_jar:
            tlc_missing.append("tla2tools.jar")

    quint_bin = shutil.which("quint")
    apalache_bin = shutil.which("apalache-mc")
    quint_missing = [] if quint_bin else ["quint"]

    cargo_bin = shutil.which("cargo")
    kani_bin = shutil.which("cargo-kani") or shutil.which("kani")
    rustc_bin = shutil.which("rustc")
    kani_available = bool(kani_bin and (rustc_bin or shutil.which("kani")))
    kani_missing: list[str] = []
    if not kani_bin:
        kani_missing.append("cargo-kani")
    if not rustc_bin:
        kani_missing.append("rustc")
    if not cargo_bin and not shutil.which("kani"):
        kani_missing.append("cargo")

    lake_bin = shutil.which("lake")
    lean_bin = shutil.which("lean")
    lean_available = bool(lean_bin or lake_bin)
    lean_missing: list[str] = []
    if not lean_available:
        lean_missing.extend(["lean", "lake"])

    solvers: dict[str, dict[str, Any]] = {
        "tlc": {
            "available": tlc_available,
            "installed": tlc_available,
            "path": tlc_bin or tla_jar or java_bin,
            "tier": VerificationTier.ASYNC_TIER2.value,
            "command_hint": (
                ["tlc", "<Spec.tla>"]
                if tlc_bin
                else ["java", "-cp", tla_jar or "tla2tools.jar", "tlc2.TLC", "<Spec.tla>"]
            ),
            "missing_binaries": tlc_missing,
            "python_trace_fallback_available": True,
            "install_guidance": (
                "Install OpenJDK 17+ (`winget install EclipseAdoptium.Temurin.21.JDK` or `apt install default-jre`) "
                "and download `tla2tools.jar` (set `TLA2TOOLS_JAR` or place `tlc` on PATH). "
                "Built-in Python TLA+/Triad runtime trace validation remains available without JVM."
            ),
        },
        "quint": {
            "available": bool(quint_bin),
            "installed": bool(quint_bin),
            "path": quint_bin,
            "apalache_available": bool(apalache_bin),
            "apalache_path": apalache_bin,
            "tier": VerificationTier.ASYNC_TIER2.value,
            "command_hint": ["quint", "verify", "--backend=apalache", "<spec.qnt>"],
            "missing_binaries": quint_missing,
            "install_guidance": (
                "Install Quint via `npm install -g @informalsystems/quint` (requires Node.js 18+)."
            ),
        },
        "kani": {
            "available": kani_available,
            "installed": kani_available,
            "path": kani_bin or rustc_bin,
            "cargo_path": cargo_bin,
            "rustc_path": rustc_bin,
            "tier": VerificationTier.ASYNC_TIER2.value,
            "command_hint": ["cargo", "kani", "--harness", "<harness_name>"],
            "missing_binaries": kani_missing,
            "install_guidance": (
                "Install Rust via `rustup` and Kani via `cargo install --locked kani-verifier && cargo kani setup` "
                "(recommended under WSL2/Linux when targeting Windows)."
            ),
        },
        "lean4": {
            "available": lean_available,
            "installed": lean_available,
            "path": lake_bin or lean_bin,
            "lean_path": lean_bin,
            "lake_path": lake_bin,
            "tier": VerificationTier.ASYNC_TIER2.value,
            "command_hint": ["lake", "env", "lean", "<Spec.lean>"],
            "missing_binaries": lean_missing,
            "install_guidance": (
                "Install Lean 4 toolchain via elan (`https://lean-lang.org/lean4/doc/setup.html`) "
                "so `elan`, `lake`, and `lean` are on PATH."
            ),
        },
    }

    available_solvers = [name for name, info in solvers.items() if info["available"]]
    missing_solvers = [name for name, info in solvers.items() if not info["available"]]
    return {
        "platform": sys.platform,
        "tier": VerificationTier.ASYNC_TIER2.value,
        "all_available": len(missing_solvers) == 0,
        "available_solvers": available_solvers,
        "missing_solvers": missing_solvers,
        "solvers": solvers,
    }


def _parse_scalar_literal(raw: str) -> Any:
    """Parse a TLA+/Quint/CLI scalar value literal into Python."""
    text = raw.strip()
    if text in ("TRUE", "true", "True"):
        return True
    if text in ("FALSE", "false", "False"):
        return False
    if text in ("None", "NULL", "null"):
        return None
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        return text[1:-1]
    if text.startswith("<<") and text.endswith(">>"):
        inner = text[2:-2].strip()
        if not inner:
            return []
        return [_parse_scalar_literal(part) for part in inner.split(",")]
    if text.startswith("{") and text.endswith("}"):
        inner = text[1:-1].strip()
        if not inner:
            return set()
        return [_parse_scalar_literal(part) for part in inner.split(",")]
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        pass
    return text


_TLC_STATES_RE = re.compile(r"(\d+)\s+states?\s+generated", re.IGNORECASE)
_TLC_STATE_HDR_RE = re.compile(r"^State\s+(\d+)\s*:\s*<?([^>\n]+)>?", re.MULTILINE)
_TLC_VAR_ASSIGN_RE = re.compile(r"^(?:/\\)?\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+)$")


def _parse_tlc_counterexample(text: str) -> list[dict[str, Any]]:
    """Extract structured `State N:` counterexample trace entries from TLC stdout."""
    headers = list(_TLC_STATE_HDR_RE.finditer(text))
    if not headers:
        return []
    trace: list[dict[str, Any]] = []
    for idx, hdr in enumerate(headers):
        start = hdr.end()
        end = headers[idx + 1].start() if idx + 1 < len(headers) else len(text)
        block = text[start:end]
        state: dict[str, Any] = {}
        for line in block.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if _TLC_STATES_RE.search(stripped) or stripped.startswith("Error:"):
                break
            m_var = _TLC_VAR_ASSIGN_RE.match(stripped)
            if m_var is not None:
                state[m_var.group(1)] = _parse_scalar_literal(m_var.group(2))
        trace.append(
            {
                "step": int(hdr.group(1)) - 1,
                "action": hdr.group(2).strip(),
                "state": state,
            }
        )
    return trace


def _normalize_tla_outside_strings(expr: str) -> str:
    """Convert TLA+ expression operators (`=`, `/=`, `#`, `\\in`, `\\div`, `<< >>`) to Python syntax."""
    parts: list[str] = []
    buf: list[str] = []
    i = 0
    n = len(expr)

    def _xform(seg: str) -> str:
        s = seg
        s = s.replace("\\notin", " not in ")
        s = s.replace("\\in", " in ")
        s = s.replace("\\div", " // ")
        s = s.replace("/=", " != ")
        s = s.replace("#", " != ")
        s = re.sub(r"<<(.*?)>>", r"[\1]", s)
        # Convert standalone `=` (not `==`, `!=`, `<=`, `>=`, `=>`) to `==`
        s = re.sub(r"(?<![!<>=/])=(?![=>])", "==", s)
        return s

    while i < n:
        ch = expr[i]
        if ch == '"':
            if buf:
                parts.append(_xform("".join(buf)))
                buf.clear()
            lit = [ch]
            i += 1
            while i < n:
                c = expr[i]
                lit.append(c)
                if c == "\\" and i + 1 < n:
                    i += 1
                    lit.append(expr[i])
                elif c == '"':
                    i += 1
                    break
                i += 1
            parts.append("".join(lit))
            continue
        buf.append(ch)
        i += 1
    if buf:
        parts.append(_xform("".join(buf)))
    return "".join(parts)


def _split_top_level_conjuncts(expr: str) -> list[str]:
    """Split top-level TLA+ `/\\` conjuncts while preserving nested expressions."""
    cleaned_lines: list[str] = []
    for raw_line in expr.splitlines():
        line = re.sub(r"\\\*.*$", "", raw_line).strip()
        if not line:
            continue
        cleaned_lines.append(line)
    joined = " ".join(cleaned_lines)
    # Split on `/\` tokens outside strings/brackets
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    i = 0
    n = len(joined)
    while i < n:
        ch = joined[i]
        if ch == '"':
            buf.append(ch)
            i += 1
            while i < n:
                buf.append(joined[i])
                if joined[i] == "\\" and i + 1 < n:
                    i += 1
                    buf.append(joined[i])
                elif joined[i] == '"':
                    i += 1
                    break
                i += 1
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        elif depth == 0 and joined[i : i + 2] == "/\\":
            seg = "".join(buf).strip()
            if seg:
                parts.append(seg)
            buf.clear()
            i += 2
            continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


class _ParsedTlaModule(BaseModel):
    """Parsed subset of a TLA+ specification for deterministic runtime trace validation."""

    model_config = ConfigDict(extra="forbid")

    variables: list[str] = Field(default_factory=list)
    init_clauses: list[str] = Field(default_factory=list)
    actions: dict[str, list[str]] = Field(default_factory=dict)
    invariants: dict[str, str] = Field(default_factory=dict)


_TLA_DEF_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*(?:\([^)]*\))?\s*==\s*(.*)$")


def _parse_tla_module(tla_text: str) -> _ParsedTlaModule:
    """Extract VARIABLES, Init, primed actions, and safety invariants from `.tla` source."""
    variables: list[str] = []
    defs: dict[str, str] = {}
    current_name: str | None = None
    current_lines: list[str] = []

    def _flush() -> None:
        nonlocal current_name, current_lines
        if current_name is not None:
            defs[current_name] = "\n".join(current_lines).strip()
            current_name = None
            current_lines = []

    for raw_line in tla_text.splitlines():
        no_comment = re.sub(r"\\\*.*$", "", raw_line)
        stripped = no_comment.strip()
        if not stripped or stripped.startswith(("----", "====")):
            if stripped.startswith("===="):
                _flush()
            continue
        if stripped.startswith(("EXTENDS ", "INSTANCE ", "LOCAL ")):
            _flush()
            continue
        if stripped.startswith(("VARIABLES ", "VARIABLE ")):
            _flush()
            _, _, rest = stripped.partition(" ")
            for v in rest.split(","):
                name = v.strip()
                if name:
                    variables.append(name)
            continue
        if stripped.startswith(("CONSTANTS ", "CONSTANT ")):
            _flush()
            continue
        if not raw_line[0].isspace():
            m_def = _TLA_DEF_RE.match(stripped)
            if m_def is not None:
                _flush()
                current_name = m_def.group(1)
                rhs = m_def.group(2).strip()
                if rhs:
                    current_lines.append(rhs)
                continue
        if current_name is not None:
            current_lines.append(stripped)

    _flush()

    init_clauses = _split_top_level_conjuncts(defs.get("Init", ""))
    actions: dict[str, list[str]] = {}
    invariants: dict[str, str] = {}
    skip_names = {"Init", "Next", "Spec", "Vars", "vars"}
    for name, body in defs.items():
        if name in skip_names:
            continue
        if "'" in body or "UNCHANGED" in body:
            actions[name] = _split_top_level_conjuncts(body)
        else:
            invariants[name] = body

    return _ParsedTlaModule(
        variables=variables,
        init_clauses=init_clauses,
        actions=actions,
        invariants=invariants,
    )


def _eval_tla_predicate(expr: str, state: Mapping[str, Any]) -> bool:
    """Evaluate a TLA+ boolean predicate against `state` using safe AST evaluation."""
    py_expr = _normalize_tla_outside_strings(expr)
    return bool(eval_triad_expr(py_expr, state, allow_unquoted_symbol=False))


def _check_tla_action_transition(
    action_name: str,
    clauses: list[str],
    prev_state: Mapping[str, Any],
    next_state: Mapping[str, Any],
    all_vars: list[str],
) -> str | None:
    """Validate `(prev_state, next_state)` against a TLA+ action's guards, primes, and UNCHANGED."""
    updated_vars: set[str] = set()
    unchanged_vars: set[str] = set()

    for clause in clauses:
        s = clause.strip()
        if not s:
            continue
        if s.startswith("UNCHANGED"):
            rest = s[len("UNCHANGED") :].strip()
            if rest.startswith("<<") and rest.endswith(">>"):
                rest = rest[2:-2]
            for item in rest.split(","):
                var = item.strip()
                if var:
                    unchanged_vars.add(var)
            continue

        m_prime = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)'\s*=\s*(.+)$", s)
        if m_prime is not None:
            var = m_prime.group(1)
            rhs = _normalize_tla_outside_strings(m_prime.group(2).strip())
            try:
                expected_val = eval_triad_expr(rhs, prev_state, allow_unquoted_symbol=False)
            except TriadExpressionError as exc:
                return f"Action {action_name!r} primed expression error for {var!r}: {exc}"
            actual_val = next_state.get(var)
            if actual_val != expected_val:
                return (
                    f"Action {action_name!r} diverged on {var!r}: "
                    f"model expected {expected_val!r}, runtime trace had {actual_val!r}."
                )
            updated_vars.add(var)
            continue

        if "'" in s:
            # Generic primed relational constraint where `var'` can be substituted by `var__next`
            scoped: dict[str, Any] = dict(prev_state)
            sub_expr = s
            for var, val in next_state.items():
                prime_key = f"{var}__next"
                scoped[prime_key] = val
                sub_expr = re.sub(rf"\b{re.escape(var)}'", prime_key, sub_expr)
            try:
                ok = _eval_tla_predicate(sub_expr, scoped)
            except TriadExpressionError as exc:
                return f"Action {action_name!r} transition constraint error on {s!r}: {exc}"
            if not ok:
                return f"Action {action_name!r} transition constraint {s!r} failed between {prev_state} -> {next_state}."
            continue

        # Unprimed guard predicate evaluated on `prev_state`
        try:
            guard_ok = _eval_tla_predicate(s, prev_state)
        except TriadExpressionError as exc:
            return f"Action {action_name!r} guard evaluation error on {s!r}: {exc}"
        if not guard_ok:
            return f"Action {action_name!r} guard {s!r} unsatisfied in pre-state {dict(prev_state)}."

    for var in unchanged_vars:
        if var in prev_state and var in next_state and prev_state[var] != next_state[var]:
            return (
                f"Action {action_name!r} UNCHANGED {var!r} violated: "
                f"{prev_state[var]!r} -> {next_state[var]!r}."
            )

    # Also verify declared variables not assigned by any prime didn't silently drift when UNCHANGED isn't used
    if all_vars and updated_vars:
        for var in all_vars:
            if (
                var not in updated_vars
                and var not in unchanged_vars
                and var in prev_state
                and var in next_state
                and prev_state[var] != next_state[var]
            ):
                return (
                    f"Action {action_name!r} unexpectedly mutated {var!r}: "
                    f"{prev_state[var]!r} -> {next_state[var]!r}."
                )
    return None


def _load_trace_events(
    trace_json_path_or_events: str | Path | Sequence[Mapping[str, Any]] | Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Normalize runtime trace inputs from JSON/JSONL paths, dicts, or event lists."""
    raw_obj: Any
    if isinstance(trace_json_path_or_events, (str, Path)):
        text_or_path = str(trace_json_path_or_events).strip()
        if text_or_path.startswith(("[", "{")):
            raw_obj = json.loads(text_or_path)
        else:
            path = Path(text_or_path)
            content = path.read_text(encoding="utf-8")
            if path.suffix.lower() == ".jsonl":
                raw_obj = [json.loads(line) for line in content.splitlines() if line.strip()]
            else:
                raw_obj = json.loads(content)
    else:
        raw_obj = trace_json_path_or_events

    if isinstance(raw_obj, Mapping):
        for key in ("events", "trace", "steps"):
            if isinstance(raw_obj.get(key), Sequence):
                raw_obj = raw_obj[key]
                break
        else:
            raw_obj = [raw_obj]

    if not isinstance(raw_obj, Sequence) or isinstance(raw_obj, (str, bytes)):
        raise TypeError("Runtime trace must be a JSON array, JSONL file, or object with 'events'/'trace'.")

    normalized: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_obj):
        if not isinstance(item, Mapping):
            raise TypeError(f"Trace event at index {idx} must be a mapping.")
        action = str(item.get("action") or item.get("event") or ("Init" if idx == 0 else ""))
        raw_state = item.get("state") or item.get("variables") or item.get("after")
        if isinstance(raw_state, Mapping):
            state = dict(raw_state)
        else:
            state = {
                k: v
                for k, v in item.items()
                if k not in ("step", "action", "event", "state_id", "timestamp", "before", "after")
            }
        normalized.append(
            {
                "step": int(item.get("step", idx)),
                "action": action,
                "state": state,
            }
        )
    return normalized


def _validate_trace_against_tla(
    tla_spec_text: str,
    events: list[dict[str, Any]],
) -> tuple[bool, list[dict[str, Any]], str | None]:
    """Deterministically replay `events` against parsed TLA+ or Triad transition semantics."""
    if not events:
        return False, [], "Runtime trace contains zero events."

    is_tla = (
        "---- MODULE" in tla_spec_text
        or "VARIABLES" in tla_spec_text
        or "VARIABLE " in tla_spec_text
        or "Init ==" in tla_spec_text
    )
    if not is_tla:
        spec: TriadSpec = parse_triad_spec(tla_spec_text)
        return _validate_trace_against_triad(spec, events)

    mod = _parse_tla_module(tla_spec_text)
    trace_log: list[dict[str, Any]] = []

    # Step 0: Check Init + Invariants
    first = events[0]
    first_state = first["state"]
    trace_log.append(first)
    for clause in mod.init_clauses:
        try:
            ok = _eval_tla_predicate(clause, first_state)
        except TriadExpressionError as exc:
            return False, trace_log, f"Init clause {clause!r} evaluation error: {exc}"
        if not ok:
            return (
                False,
                trace_log,
                f"Model-to-code divergence at step 0 (Init): predicate {clause!r} failed for {first_state}.",
            )
    for inv_name, inv_expr in mod.invariants.items():
        try:
            inv_ok = _eval_tla_predicate(inv_expr, first_state)
        except TriadExpressionError as exc:
            return False, trace_log, f"Invariant {inv_name!r} error at step 0: {exc}"
        if not inv_ok:
            return (
                False,
                trace_log,
                f"Invariant {inv_name!r} violated at step 0 for state {first_state}.",
            )

    # Subsequent steps: Check transition action + Invariants
    for idx in range(1, len(events)):
        prev_state = events[idx - 1]["state"]
        curr = events[idx]
        curr_state = curr["state"]
        act_name = curr["action"]
        trace_log.append(curr)

        if act_name and act_name in mod.actions:
            err = _check_tla_action_transition(
                act_name,
                mod.actions[act_name],
                prev_state,
                curr_state,
                mod.variables,
            )
            if err is not None:
                return False, trace_log, f"Model-to-code divergence at step {curr['step']}: {err}"
        elif act_name:
            return (
                False,
                trace_log,
                f"Model-to-code divergence at step {curr['step']}: unknown TLA+ action {act_name!r}.",
            )
        elif mod.actions:
            matched = False
            reasons: list[str] = []
            for cand_name, cand_clauses in mod.actions.items():
                err = _check_tla_action_transition(
                    cand_name,
                    cand_clauses,
                    prev_state,
                    curr_state,
                    mod.variables,
                )
                if err is None:
                    matched = True
                    break
                reasons.append(err)
            if not matched:
                return (
                    False,
                    trace_log,
                    f"Model-to-code divergence at step {curr['step']}: no TLA+ action matches transition ({'; '.join(reasons[:2])}).",
                )

        for inv_name, inv_expr in mod.invariants.items():
            try:
                inv_ok = _eval_tla_predicate(inv_expr, curr_state)
            except TriadExpressionError as exc:
                return False, trace_log, f"Invariant {inv_name!r} error at step {curr['step']}: {exc}"
            if not inv_ok:
                return (
                    False,
                    trace_log,
                    f"Invariant {inv_name!r} violated at step {curr['step']}: state {curr_state}.",
                )

    return True, trace_log, None


def _validate_trace_against_triad(
    spec: TriadSpec,
    events: list[dict[str, Any]],
) -> tuple[bool, list[dict[str, Any]], str | None]:
    """Validate runtime JSON trace events against a TriadSpec's Init, actions, and safety invariants."""
    trace_log: list[dict[str, Any]] = [events[0]]
    s0 = events[0]["state"]
    for k, v in spec.initial_state.items():
        if s0.get(k) != v:
            return (
                False,
                trace_log,
                f"Model-to-code divergence at step 0 (Init): {k!r} expected {v!r}, got {s0.get(k)!r}.",
            )
    for inv in spec.safety_invariants:
        if not bool(eval_triad_expr(inv, s0, constants=spec.constants)):
            return False, trace_log, f"Safety invariant {inv!r} violated at step 0."

    actions_by_name = {act.name: act for act in spec.actions}
    for idx in range(1, len(events)):
        prev_state = events[idx - 1]["state"]
        curr = events[idx]
        curr_state = curr["state"]
        trace_log.append(curr)
        act_name = curr["action"]
        if act_name not in actions_by_name:
            return (
                False,
                trace_log,
                f"Model-to-code divergence at step {curr['step']}: unknown action {act_name!r}.",
            )
        act = actions_by_name[act_name]
        if not bool(eval_triad_expr(act.guard, prev_state, constants=spec.constants)):
            return (
                False,
                trace_log,
                f"Model-to-code divergence at step {curr['step']}: guard {act.guard!r} failed for {act_name!r}.",
            )
        for var, rhs in act.updates.items():
            expected = (
                eval_triad_expr(rhs, prev_state, constants=spec.constants, allow_unquoted_symbol=True)
                if isinstance(rhs, str)
                else rhs
            )
            if curr_state.get(var) != expected:
                return (
                    False,
                    trace_log,
                    f"Model-to-code divergence at step {curr['step']}: {var!r} expected {expected!r}, got {curr_state.get(var)!r}.",
                )
        for inv in spec.safety_invariants:
            if not bool(eval_triad_expr(inv, curr_state, constants=spec.constants)):
                return False, trace_log, f"Safety invariant {inv!r} violated at step {curr['step']}."
    return True, trace_log, None


class TlcAdapter:
    """Asynchronous Tier-2 TLC model checker and runtime JSON trace-validation adapter."""

    solver: SolverBackend = SolverBackend.TLC

    @staticmethod
    def build_command(
        spec_path: str | Path,
        *,
        config_path: str | Path | None = None,
        workspace_root: str | Path | None = None,
        extra_args: Sequence[str] = (),
        for_injected_runner: bool = False,
    ) -> tuple[list[str] | None, list[str]]:
        """Build TLC CLI argv, or return `(None, missing_prereqs)` when native binaries are absent."""
        tlc_bin = shutil.which("tlc")
        java_bin = shutil.which("java")
        tla_jar = _find_tla2tools_jar(workspace_root)

        base_cmd: list[str] | None = None
        missing: list[str] = []
        if tlc_bin:
            base_cmd = [tlc_bin]
        elif java_bin and tla_jar:
            base_cmd = [java_bin, "-cp", tla_jar, "tlc2.TLC"]
        elif for_injected_runner:
            base_cmd = ["tlc"]
        else:
            if not java_bin:
                missing.append("java")
            if not tla_jar:
                missing.append("tla2tools.jar")
            missing.append("tlc")
            return None, missing

        argv = [*base_cmd]
        if config_path is not None:
            argv.extend(["-config", str(config_path)])
        argv.extend(extra_args)
        argv.append(str(spec_path))
        return argv, []

    async def check(
        self,
        spec_path: str | Path,
        *,
        config_path: str | Path | None = None,
        workspace_root: str | Path = ".",
        timeout_s: float = 60.0,
        extra_args: Sequence[str] = (),
        runner: AsyncCommandRunner | None = None,
    ) -> Tier2AdapterResult:
        """Execute TLC model checking on `spec_path` via `runner` or subprocess."""
        t0 = time.perf_counter()
        argv, missing = self.build_command(
            spec_path,
            config_path=config_path,
            workspace_root=workspace_root,
            extra_args=extra_args,
            for_injected_runner=runner is not None,
        )
        if argv is None:
            return Tier2AdapterResult(
                solver=self.solver,
                status=VerificationStatus.ERROR,
                passed=False,
                exit_code=-1,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                missing_prereqs=missing,
                error=(
                    "TLC / JVM not available on host "
                    f"(missing: {', '.join(missing)}). Run check_tier2_prereqs() for install guidance."
                ),
            )

        active_runner = runner or SubprocessCommandRunner()
        out = await active_runner.run(argv, cwd=workspace_root, timeout_s=timeout_s)
        combined = f"{out.stdout}\n{out.stderr}"
        m_states = _TLC_STATES_RE.search(combined)
        states = int(m_states.group(1)) if m_states else 0
        ce_trace = _parse_tlc_counterexample(combined)

        if out.timed_out:
            return Tier2AdapterResult(
                solver=self.solver,
                status=VerificationStatus.ERROR,
                passed=False,
                exit_code=out.returncode,
                command=argv,
                states_explored=states,
                latency_ms=out.duration_ms or (time.perf_counter() - t0) * 1000.0,
                stdout=out.stdout,
                stderr=out.stderr,
                error=out.stderr or "TLC timed out.",
            )

        has_violation = bool(ce_trace) or bool(
            re.search(
                r"Error:\s*(?:Invariant|Temporal|Deadlock|Assertion|Property).*violated|"
                r"Error:\s*Deadlock reached",
                combined,
                re.IGNORECASE,
            )
        )
        if out.returncode == 0 and not has_violation and "Error:" not in combined:
            return Tier2AdapterResult(
                solver=self.solver,
                status=VerificationStatus.SEALED,
                passed=True,
                exit_code=0,
                command=argv,
                states_explored=states,
                latency_ms=out.duration_ms or (time.perf_counter() - t0) * 1000.0,
                stdout=out.stdout,
                stderr=out.stderr,
            )

        err_lines = [ln.strip() for ln in combined.splitlines() if ln.strip().startswith("Error:")]
        err_msg = err_lines[0] if err_lines else (out.stderr.strip() or "TLC verification failed.")
        status = VerificationStatus.FAILED if has_violation else VerificationStatus.ERROR
        return Tier2AdapterResult(
            solver=self.solver,
            status=status,
            passed=False,
            exit_code=out.returncode,
            command=argv,
            states_explored=states,
            latency_ms=out.duration_ms or (time.perf_counter() - t0) * 1000.0,
            counterexample_trace=ce_trace,
            stdout=out.stdout,
            stderr=out.stderr,
            error=err_msg,
        )

    async def validate_runtime_trace(
        self,
        tla_spec_text: str,
        trace_json_path_or_events: str | Path | Sequence[Mapping[str, Any]] | Mapping[str, Any],
        *,
        command_runner: AsyncCommandRunner | None = None,
        spec_path: str | Path | None = None,
        workspace_root: str | Path = ".",
        timeout_s: float = 60.0,
    ) -> Tier2AdapterResult:
        """Replay runtime JSON trace events against a `.tla` / Triad spec via TLC and Python matcher."""
        t0 = time.perf_counter()
        try:
            events = _load_trace_events(trace_json_path_or_events)
        except Exception as exc:  # noqa: BLE001
            return Tier2AdapterResult(
                solver=self.solver,
                status=VerificationStatus.ERROR,
                passed=False,
                exit_code=-1,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                error=f"Failed to load runtime trace: {exc}",
            )

        tlc_stdout = ""
        tlc_stderr = ""
        tlc_cmd: list[str] = []
        if command_runner is not None:
            target = str(spec_path or "TraceSpec.tla")
            argv, _ = self.build_command(
                target,
                workspace_root=workspace_root,
                extra_args=("-tool",),
                for_injected_runner=not isinstance(command_runner, SubprocessCommandRunner),
            )
            if argv is not None:
                tlc_cmd = argv
                out = await command_runner.run(argv, cwd=workspace_root, timeout_s=timeout_s)
                tlc_stdout = out.stdout
                tlc_stderr = out.stderr
                combined = f"{tlc_stdout}\n{tlc_stderr}"
                ce = _parse_tlc_counterexample(combined)
                if out.returncode != 0 or ce or "Error:" in combined:
                    return Tier2AdapterResult(
                        solver=self.solver,
                        status=VerificationStatus.FAILED,
                        passed=False,
                        exit_code=out.returncode,
                        command=tlc_cmd,
                        states_explored=len(events),
                        latency_ms=(time.perf_counter() - t0) * 1000.0,
                        counterexample_trace=ce or events,
                        stdout=tlc_stdout,
                        stderr=tlc_stderr,
                        error=tlc_stderr.strip() or "TLC trace validation failed.",
                    )

        ok, replayed, div_err = _validate_trace_against_tla(tla_spec_text, events)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        if ok:
            return Tier2AdapterResult(
                solver=self.solver,
                status=VerificationStatus.SEALED,
                passed=True,
                exit_code=0,
                command=tlc_cmd,
                states_explored=len(replayed),
                latency_ms=elapsed_ms,
                stdout=tlc_stdout,
                stderr=tlc_stderr,
                metadata={"trace_validation_mode": "tlc+python" if tlc_cmd else "python_tla_matcher"},
            )

        return Tier2AdapterResult(
            solver=self.solver,
            status=VerificationStatus.FAILED,
            passed=False,
            exit_code=1,
            command=tlc_cmd,
            states_explored=len(replayed),
            latency_ms=elapsed_ms,
            counterexample_trace=replayed,
            stdout=tlc_stdout,
            stderr=tlc_stderr,
            error=div_err or "Runtime trace diverged from formal specification.",
            metadata={"trace_validation_mode": "tlc+python" if tlc_cmd else "python_tla_matcher"},
        )


def _missing_prereqs_result(
    solver: SolverBackend,
    missing: list[str],
    t0: float,
    message: str,
) -> Tier2AdapterResult:
    return Tier2AdapterResult(
        solver=solver,
        status=VerificationStatus.ERROR,
        passed=False,
        exit_code=-1,
        latency_ms=(time.perf_counter() - t0) * 1000.0,
        missing_prereqs=missing,
        error=f"{message} (missing: {', '.join(missing)}). Run check_tier2_prereqs() for install guidance.",
    )


def _timed_out_result(
    solver: SolverBackend,
    argv: list[str],
    out: CommandOutput,
    t0: float,
    label: str,
) -> Tier2AdapterResult:
    return Tier2AdapterResult(
        solver=solver,
        status=VerificationStatus.ERROR,
        passed=False,
        exit_code=out.returncode,
        command=argv,
        latency_ms=out.duration_ms or (time.perf_counter() - t0) * 1000.0,
        stdout=out.stdout,
        stderr=out.stderr,
        error=out.stderr or f"{label} timed out.",
    )


_QUINT_STATE_RE = re.compile(r"^\[State\s+(\d+)\]\s*(.+)$", re.MULTILINE)


def _parse_quint_counterexample(text: str) -> list[dict[str, Any]]:
    trace: list[dict[str, Any]] = []
    for match in _QUINT_STATE_RE.finditer(text):
        step_num = int(match.group(1))
        raw_state = match.group(2).strip()
        state: dict[str, Any] = {}
        inner = raw_state.strip()
        if inner.startswith("{") and inner.endswith("}"):
            inner = inner[1:-1]
        for pair in inner.split(","):
            if ":" in pair:
                k, _, v = pair.partition(":")
                key = k.strip()
                if key:
                    state[key] = _parse_scalar_literal(v)
        trace.append({"step": step_num, "state": state if state else {"raw": raw_state}})
    return trace


class QuintAdapter:
    """Asynchronous Tier-2 Quint / Apalache model-checking adapter."""

    solver: SolverBackend = SolverBackend.QUINT

    @staticmethod
    def build_command(
        spec_path: str | Path,
        *,
        mode: str = "verify",
        backend: str | None = "apalache",
        invariant: str | None = None,
        extra_args: Sequence[str] = (),
        for_injected_runner: bool = False,
    ) -> tuple[list[str] | None, list[str]]:
        quint_bin = shutil.which("quint")
        if not quint_bin and not for_injected_runner:
            return None, ["quint"]
        exe = quint_bin or "quint"
        subcmd = "run" if mode == "run" else "verify"
        argv = [exe, subcmd]
        if subcmd == "verify" and backend:
            argv.append(f"--backend={backend}")
        if invariant:
            argv.append(f"--invariant={invariant}")
        argv.extend(extra_args)
        argv.append(str(spec_path))
        return argv, []

    async def check(
        self,
        spec_path: str | Path,
        *,
        mode: str = "verify",
        backend: str | None = "apalache",
        invariant: str | None = None,
        workspace_root: str | Path = ".",
        timeout_s: float = 60.0,
        extra_args: Sequence[str] = (),
        runner: AsyncCommandRunner | None = None,
    ) -> Tier2AdapterResult:
        """Execute `quint verify` or `quint run` and parse pass/counterexample output."""
        t0 = time.perf_counter()
        argv, missing = self.build_command(
            spec_path,
            mode=mode,
            backend=backend,
            invariant=invariant,
            extra_args=extra_args,
            for_injected_runner=runner is not None,
        )
        if argv is None:
            return _missing_prereqs_result(self.solver, missing, t0, "Quint CLI not available on host")

        active_runner = runner or SubprocessCommandRunner()
        out = await active_runner.run(argv, cwd=workspace_root, timeout_s=timeout_s)
        if out.timed_out:
            return _timed_out_result(self.solver, argv, out, t0, "Quint")

        combined = f"{out.stdout}\n{out.stderr}"
        ce = _parse_quint_counterexample(combined)
        has_violation = bool(ce) or bool(
            re.search(r"\[violation\]|invariant\b.*\bviolated", combined, re.IGNORECASE)
        )
        if out.returncode == 0 and not has_violation:
            return Tier2AdapterResult(
                solver=self.solver,
                status=VerificationStatus.SEALED,
                passed=True,
                exit_code=0,
                command=argv,
                states_explored=0,
                latency_ms=out.duration_ms or (time.perf_counter() - t0) * 1000.0,
                stdout=out.stdout,
                stderr=out.stderr,
            )

        status = VerificationStatus.FAILED if has_violation else VerificationStatus.ERROR
        err_msg = (
            "Quint invariant violation discovered."
            if has_violation
            else (out.stderr.strip() or out.stdout.strip() or "Quint execution failed.")
        )
        return Tier2AdapterResult(
            solver=self.solver,
            status=status,
            passed=False,
            exit_code=out.returncode,
            command=argv,
            states_explored=len(ce),
            latency_ms=out.duration_ms or (time.perf_counter() - t0) * 1000.0,
            counterexample_trace=ce,
            stdout=out.stdout,
            stderr=out.stderr,
            error=err_msg,
        )


_KANI_CHECK_RE = re.compile(
    r"Check\s+\d+:\s*(?P<name>[^\n]+)\n(?:\s*-\s*Status:\s*(?P<status>[A-Z]+)\n)?"
    r"(?:\s*-\s*Description:\s*\"?(?P<desc>[^\"\n]+)\"?)?",
    re.MULTILINE,
)


def _parse_kani_counterexamples(text: str) -> list[dict[str, Any]]:
    trace: list[dict[str, Any]] = []
    for idx, match in enumerate(_KANI_CHECK_RE.finditer(text)):
        status_str = (match.group("status") or "").upper()
        if status_str in ("FAILURE", "FAILED", "UNREACHABLE"):
            trace.append(
                {
                    "step": idx,
                    "check": match.group("name").strip(),
                    "status": status_str,
                    "description": (match.group("desc") or "").strip(),
                }
            )
    if not trace and "Failed Checks:" in text:
        for line in text.splitlines():
            if line.strip().startswith("Failed Checks:"):
                trace.append({"step": 0, "check": "kani_failed_check", "description": line.strip()})
                break
    return trace


class KaniAdapter:
    """Asynchronous Tier-2 Kani Rust bounded model checker adapter."""

    solver: SolverBackend = SolverBackend.KANI

    @staticmethod
    def build_command(
        target_path: str | Path | None = None,
        *,
        harness: str | None = None,
        extra_args: Sequence[str] = (),
        for_injected_runner: bool = False,
    ) -> tuple[list[str] | None, list[str]]:
        cargo_bin = shutil.which("cargo")
        cargo_kani_bin = shutil.which("cargo-kani")
        kani_bin = shutil.which("kani")

        target_str = str(target_path) if target_path is not None else ""
        is_cargo_project = target_str.endswith("Cargo.toml") or (
            target_path is not None and Path(target_path).is_dir()
        )

        if cargo_bin and cargo_kani_bin:
            argv = [cargo_bin, "kani"]
        elif kani_bin and not is_cargo_project:
            argv = [kani_bin]
        elif for_injected_runner:
            argv = ["cargo", "kani"] if (is_cargo_project or harness) else ["kani"]
        else:
            missing: list[str] = []
            if not cargo_kani_bin and not kani_bin:
                missing.append("cargo-kani")
            if not cargo_bin:
                missing.append("cargo")
            if not shutil.which("rustc"):
                missing.append("rustc")
            return None, missing

        if is_cargo_project and target_path is not None:
            manifest = (
                Path(target_path) / "Cargo.toml"
                if Path(target_path).is_dir()
                else Path(target_path)
            )
            argv.extend(["--manifest-path", str(manifest)])
        elif target_path is not None and argv[0] != "cargo":
            argv.append(str(target_path))

        if harness:
            argv.extend(["--harness", harness])
        argv.extend(extra_args)
        return argv, []

    async def check(
        self,
        target_path: str | Path | None = None,
        *,
        harness: str | None = None,
        workspace_root: str | Path = ".",
        timeout_s: float = 60.0,
        extra_args: Sequence[str] = (),
        runner: AsyncCommandRunner | None = None,
    ) -> Tier2AdapterResult:
        """Execute `cargo kani` / `kani` and parse verification harness output."""
        t0 = time.perf_counter()
        argv, missing = self.build_command(
            target_path,
            harness=harness,
            extra_args=extra_args,
            for_injected_runner=runner is not None,
        )
        if argv is None:
            return _missing_prereqs_result(self.solver, missing, t0, "Kani / Rust toolchain not available on host")

        active_runner = runner or SubprocessCommandRunner()
        out = await active_runner.run(argv, cwd=workspace_root, timeout_s=timeout_s)
        if out.timed_out:
            return _timed_out_result(self.solver, argv, out, t0, "Kani")

        combined = f"{out.stdout}\n{out.stderr}"
        ce = _parse_kani_counterexamples(combined)
        failed_marker = "VERIFICATION:- FAILED" in combined or bool(ce)
        passed_marker = "VERIFICATION:- SUCCESSFUL" in combined and not failed_marker

        if out.returncode == 0 and (passed_marker or not failed_marker):
            return Tier2AdapterResult(
                solver=self.solver,
                status=VerificationStatus.SEALED,
                passed=True,
                exit_code=0,
                command=argv,
                latency_ms=out.duration_ms or (time.perf_counter() - t0) * 1000.0,
                stdout=out.stdout,
                stderr=out.stderr,
            )

        status = VerificationStatus.FAILED if failed_marker else VerificationStatus.ERROR
        err_msg = (
            ce[0]["description"] or f"Kani verification failed on {ce[0]['check']}."
            if ce
            else (out.stderr.strip() or "Kani verification failed.")
        )
        return Tier2AdapterResult(
            solver=self.solver,
            status=status,
            passed=False,
            exit_code=out.returncode,
            command=argv,
            counterexample_trace=ce,
            latency_ms=out.duration_ms or (time.perf_counter() - t0) * 1000.0,
            stdout=out.stdout,
            stderr=out.stderr,
            error=err_msg,
        )


class Lean4Adapter:
    """Asynchronous Tier-2 Lean 4 (`lake env lean` / `lean`) theorem-proving adapter."""

    solver: SolverBackend = SolverBackend.LEAN4

    @staticmethod
    def build_command(
        spec_path: str | Path,
        *,
        extra_args: Sequence[str] = (),
        for_injected_runner: bool = False,
    ) -> tuple[list[str] | None, list[str]]:
        lake_bin = shutil.which("lake")
        lean_bin = shutil.which("lean")
        spec = Path(spec_path)
        has_lakefile = (spec.parent / "lakefile.lean").is_file() or (
            spec.parent / "lakefile.toml"
        ).is_file()

        if lake_bin and (has_lakefile or not lean_bin):
            argv = [lake_bin, "env", "lean"]
        elif lean_bin:
            argv = [lean_bin]
        elif for_injected_runner:
            argv = ["lake", "env", "lean"] if has_lakefile else ["lean"]
        else:
            return None, ["lean", "lake"]

        argv.extend(extra_args)
        argv.append(str(spec_path))
        return argv, []

    async def check(
        self,
        spec_path: str | Path,
        *,
        workspace_root: str | Path = ".",
        timeout_s: float = 60.0,
        extra_args: Sequence[str] = (),
        runner: AsyncCommandRunner | None = None,
    ) -> Tier2AdapterResult:
        """Execute `lake env lean` / `lean` and reject `sorry` or unsolved goal diagnostics."""
        t0 = time.perf_counter()
        argv, missing = self.build_command(
            spec_path,
            extra_args=extra_args,
            for_injected_runner=runner is not None,
        )
        if argv is None:
            return _missing_prereqs_result(self.solver, missing, t0, "Lean 4 toolchain not available on host")

        active_runner = runner or SubprocessCommandRunner()
        out = await active_runner.run(argv, cwd=workspace_root, timeout_s=timeout_s)
        if out.timed_out:
            return _timed_out_result(self.solver, argv, out, t0, "Lean 4")

        combined = f"{out.stdout}\n{out.stderr}"
        uses_sorry = "uses 'sorry'" in combined or "uses `sorry`" in combined
        has_proof_err = bool(
            re.search(r"error:\s*(?:unsolved goals|type mismatch|tactic|unknown identifier)|error:", combined, re.IGNORECASE)
        )
        if out.returncode == 0 and not uses_sorry and not has_proof_err:
            return Tier2AdapterResult(
                solver=self.solver,
                status=VerificationStatus.SEALED,
                passed=True,
                exit_code=0,
                command=argv,
                latency_ms=out.duration_ms or (time.perf_counter() - t0) * 1000.0,
                stdout=out.stdout,
                stderr=out.stderr,
            )

        diagnostics: list[dict[str, Any]] = [
            {"step": idx, "diagnostic": line.strip()}
            for idx, line in enumerate(combined.splitlines())
            if line.strip() and ("error:" in line.lower() or "sorry" in line.lower() or "⊢" in line)
        ]
        if uses_sorry:
            err_msg = "Lean 4 proof rejected: declaration uses 'sorry'."
            status = VerificationStatus.FAILED
        elif has_proof_err:
            err_msg = (
                str(diagnostics[0]["diagnostic"])
                if diagnostics
                else "Lean 4 proof checking failed."
            )
            status = VerificationStatus.FAILED
        else:
            err_msg = out.stderr.strip() or "Lean 4 execution failed."
            status = VerificationStatus.ERROR

        return Tier2AdapterResult(
            solver=self.solver,
            status=status,
            passed=False,
            exit_code=out.returncode if out.returncode != 0 else 1,
            command=argv,
            counterexample_trace=diagnostics,
            latency_ms=out.duration_ms or (time.perf_counter() - t0) * 1000.0,
            stdout=out.stdout,
            stderr=out.stderr,
            error=err_msg,
        )


async def run_tier2_job(
    job_spec: Tier2JobSpec | Mapping[str, Any],
    *,
    runner: AsyncCommandRunner | None = None,
) -> Tier2AdapterResult:
    """Dispatch a `Tier2JobSpec` to the appropriate Tier-2 formal verification adapter."""
    spec = (
        job_spec
        if isinstance(job_spec, Tier2JobSpec)
        else Tier2JobSpec.model_validate(dict(job_spec))
    )

    if spec.solver == SolverBackend.TLC:
        tlc = TlcAdapter()
        if spec.trace_path is not None or spec.trace_events is not None or spec.mode == "trace":
            trace_input: Any = (
                spec.trace_events if spec.trace_events is not None else spec.trace_path
            )
            tla_text = spec.spec_text
            if tla_text is None and spec.spec_path is not None:
                tla_text = Path(spec.spec_path).read_text(encoding="utf-8")
            if tla_text is None or trace_input is None:
                return Tier2AdapterResult(
                    solver=SolverBackend.TLC,
                    status=VerificationStatus.ERROR,
                    passed=False,
                    exit_code=-1,
                    error="TLC trace validation requires both `spec_text`/`spec_path` and `trace_path`/`trace_events`.",
                )
            return await tlc.validate_runtime_trace(
                tla_text,
                trace_input,
                command_runner=runner,
                spec_path=spec.spec_path,
                workspace_root=spec.workspace_root,
                timeout_s=spec.timeout_s,
            )
        if spec.spec_path is None:
            return Tier2AdapterResult(
                solver=SolverBackend.TLC,
                status=VerificationStatus.ERROR,
                passed=False,
                exit_code=-1,
                error="TLC job requires `spec_path`.",
            )
        return await tlc.check(
            spec.spec_path,
            config_path=spec.config_path,
            workspace_root=spec.workspace_root,
            timeout_s=spec.timeout_s,
            extra_args=spec.extra_args,
            runner=runner,
        )

    if spec.solver == SolverBackend.QUINT:
        if spec.spec_path is None:
            return Tier2AdapterResult(
                solver=SolverBackend.QUINT,
                status=VerificationStatus.ERROR,
                passed=False,
                exit_code=-1,
                error="Quint job requires `spec_path`.",
            )
        return await QuintAdapter().check(
            spec.spec_path,
            mode=spec.mode or "verify",
            backend=spec.backend or "apalache",
            invariant=spec.invariant,
            workspace_root=spec.workspace_root,
            timeout_s=spec.timeout_s,
            extra_args=spec.extra_args,
            runner=runner,
        )

    if spec.solver == SolverBackend.KANI:
        return await KaniAdapter().check(
            spec.spec_path,
            harness=spec.harness,
            workspace_root=spec.workspace_root,
            timeout_s=spec.timeout_s,
            extra_args=spec.extra_args,
            runner=runner,
        )

    if spec.solver == SolverBackend.LEAN4:
        if spec.spec_path is None:
            return Tier2AdapterResult(
                solver=SolverBackend.LEAN4,
                status=VerificationStatus.ERROR,
                passed=False,
                exit_code=-1,
                error="Lean 4 job requires `spec_path`.",
            )
        return await Lean4Adapter().check(
            spec.spec_path,
            workspace_root=spec.workspace_root,
            timeout_s=spec.timeout_s,
            extra_args=spec.extra_args,
            runner=runner,
        )

    return Tier2AdapterResult(
        solver=spec.solver,
        status=VerificationStatus.ERROR,
        passed=False,
        exit_code=-1,
        error=f"Unsupported Tier-2 solver backend: {spec.solver.value!r}.",
    )


__all__ = [
    "AsyncCommandRunner",
    "CommandOutput",
    "KaniAdapter",
    "Lean4Adapter",
    "QuintAdapter",
    "SubprocessCommandRunner",
    "Tier2AdapterResult",
    "Tier2JobSpec",
    "TlcAdapter",
    "check_tier2_prereqs",
    "run_tier2_job",
]
