"""Generic stdio MCP server bridge (`quadgate mcp`) and `.cursor/mcp.json` installer."""

from __future__ import annotations

import asyncio
import copy
import importlib
import importlib.util
import io
import json
import logging
import os
import sys
import tempfile
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Final, Literal, TextIO

import aiohttp
from pydantic import ValidationError

from quadgate import __version__
from quadgate.adapters.base import HarnessAdapter
from quadgate.contracts import (
    CartridgeSpec,
    GateEvent,
    GateType,
    GateVerdict,
    HarnessType,
    IndexedGist,
    ModelTier,
    SolverBackend,
    SpecAuditCard,
    TriadCheckResult,
    TrigramMode,
    TrustTier,
    VerdictAction,
    VerificationStatus,
    ViolationReceipt,
)
from quadgate.drivers.onnx_local import ZeroDepDriver
from quadgate.index.ast_gists import AstGistIndexer
from quadgate.index.slicer import HybridContextSlicer, render_slice
from quadgate.index.sqlite_fts import SqliteFtsStore
from quadgate.index.state_graph import (
    PoisonRejectionError,
    StateGraphStore,
    check_facts_air_gap,
    format_untrusted_facts,
    format_verified_facts,
)
from quadgate.kernel.daemon import (
    _read_contained_spec_path,
    resolve_quadgate_home,
    resolve_state_path,
    resolve_token_path,
)
from quadgate.kernel.gates import GateEngine, TierModelConfig, load_cartridge
from quadgate.pvq.healing_loop import CounterexampleHealer
from quadgate.pvq.locks import check_atomicity_yield_parity, verify_invariants_lock
from quadgate.pvq.property_shims import (
    FastCheckSchedulerRunner,
    HypothesisStatefulRunner,
    StatefulMachine,
    evaluate_property_verdict,
)
from quadgate.pvq.solvers import SyncTier1Runner
from quadgate.pvq.spec_audit import validate_spec_audit_card
from quadgate.pvq.statechart import render_mermaid_statechart
from quadgate.pvq.tier2_adapters import Tier2JobSpec, run_tier2_job
from quadgate.pvq.triage import PvqTriageEngine
from quadgate.shim import check_stage2a_deterministic_security

logger = logging.getLogger(__name__)

MCP_PROTOCOL_VERSION: Final[str] = "2024-11-05"
MCP_SERVER_NAME: Final[str] = "quadgate-mcp"
MCP_SERVER_VERSION: Final[str] = __version__

_SUBAGENT_TOOL_NAMES: Final[frozenset[str]] = frozenset({"invoke_subagent", "Task"})

TOOLS: list[dict[str, Any]] = [
    {
        "name": "quadgate_context_sieve",
        "description": (
            "Evaluate Gate 1 (intake) context sieve, Tier-1 privacy air-gap, and Turn-1 "
            "tail-hint retrieval while preserving KV prefix caches on turns > 1."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt_text": {
                    "type": "string",
                    "description": "User prompt or task text to evaluate at intake.",
                },
                "workspace_root": {
                    "type": "string",
                    "description": "Workspace root directory path.",
                },
                "turn_index": {
                    "type": "integer",
                    "minimum": 1,
                    "default": 1,
                    "description": "1-based turn index (tail hints inject only on turn 1).",
                },
                "session_id": {
                    "type": "string",
                    "default": "mcp-session",
                    "description": "Session identifier.",
                },
                "candidates": {
                    "type": "array",
                    "description": "Optional explicit candidate file paths or gist dicts.",
                },
                "compact_reset": {
                    "type": "boolean",
                    "default": False,
                    "description": "True if conversation context was just compacted.",
                },
                "metadata": {
                    "type": "object",
                    "description": "Optional additional GateEvent metadata.",
                },
            },
            "required": ["prompt_text"],
        },
    },
    {
        "name": "quadgate_verify_mutation",
        "description": (
            "Run Stage-2A deterministic security checks and Gate 2 pre-mutation firewall "
            "verification, plus optional Gate 3 subagent tier recommendation."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "tool_name": {
                    "type": "string",
                    "description": "Name of the mutation, command, or subagent tool.",
                },
                "tool_args": {
                    "type": "object",
                    "description": "Tool argument payload.",
                },
                "diff_text": {
                    "type": "string",
                    "description": "Proposed diff or content mutation text.",
                },
                "touched_files": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "File paths touched by the proposed operation.",
                },
                "workspace_root": {
                    "type": "string",
                    "description": "Workspace root directory path.",
                },
                "prompt_text": {
                    "type": "string",
                    "description": "Active user or subagent prompt text.",
                },
                "assigned_file_cage": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Allowed file paths or directory globs for subagent edits.",
                },
                "bypass_gates": {
                    "type": "boolean",
                    "default": False,
                    "description": "Bypass Stage-2B semantic invariants (never bypasses Stage-2A).",
                },
                "subagent_model": {
                    "type": "string",
                    "description": "Requested subagent model; triggers Gate 3 tier evaluation.",
                },
                "current_tier": {
                    "type": "string",
                    "enum": ["floor", "mid", "frontier"],
                    "description": "Current execution tier; triggers Gate 3 tier evaluation.",
                },
                "session_id": {
                    "type": "string",
                    "default": "mcp-session",
                    "description": "Session identifier.",
                },
                "turn_index": {
                    "type": "integer",
                    "minimum": 1,
                    "default": 1,
                    "description": "1-based turn index.",
                },
                "strike_count": {
                    "type": "integer",
                    "minimum": 0,
                    "default": 0,
                    "description": "Prior strike count for escalation tracking.",
                },
            },
        },
    },
    {
        "name": "quadgate_audit_completion",
        "description": (
            "Run Gate 4 completion audit combining sub-second domain truth oracles and "
            "directive completeness verification."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt_text": {
                    "type": "string",
                    "description": "Original prompt whose clauses must be completed.",
                },
                "touched_files": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Modified or generated workspace file paths.",
                },
                "diff_text": {
                    "type": "string",
                    "description": "Combined diff or output text.",
                },
                "workspace_root": {
                    "type": "string",
                    "description": "Workspace root directory path.",
                },
                "current_tier": {
                    "type": "string",
                    "enum": ["floor", "mid", "frontier"],
                    "description": "Current model tier for 1-strike auto-promotion.",
                },
                "strike_count": {
                    "type": "integer",
                    "minimum": 0,
                    "default": 0,
                    "description": "Prior Gate 4 failure strike count.",
                },
                "continuation_active": {
                    "type": "boolean",
                    "default": False,
                    "description": "True if a continuation pass was already requested.",
                },
                "session_id": {
                    "type": "string",
                    "default": "mcp-session",
                    "description": "Session identifier.",
                },
            },
        },
    },
    {
        "name": "pvq_solve",
        "description": (
            "Execute PVQ Sync Tier-1 solvers (Z3, FizzBee/Triad BFS, fast-check scheduler, "
            "Hypothesis stateful runner) or Tier-2 trace validation / async daemon enqueue."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace_root": {
                    "type": "string",
                    "description": "Workspace root directory path.",
                },
                "solver": {
                    "type": "string",
                    "enum": [
                        "z3",
                        "fizzbee",
                        "fast_check",
                        "hypothesis",
                        "tlc",
                        "quint",
                        "kani",
                        "lean4",
                    ],
                    "description": "Optional explicit solver backend.",
                },
                "tier": {
                    "type": "string",
                    "enum": ["tier1", "tier2"],
                    "description": "Optional verification tier override.",
                },
                "enqueue": {
                    "type": "boolean",
                    "default": False,
                    "description": "Enqueue an asynchronous Tier-2 daemon job (/v1/pvq/enqueue).",
                },
                "spec": {
                    "type": "object",
                    "description": "Structured TriadSpec dictionary.",
                },
                "triad_spec": {
                    "type": "object",
                    "description": "Alias for structured TriadSpec dictionary.",
                },
                "spec_text": {
                    "type": "string",
                    "description": "Inline Triad, TLA+, Quint, Rust, or Lean specification text.",
                },
                "spec_path": {
                    "type": "string",
                    "description": "Optional specification file path.",
                },
                "target": {
                    "type": "string",
                    "description": "JS/TS async handler path or inline code for fast_check.",
                },
                "js_target": {
                    "type": "string",
                    "description": "Alias for JS/TS target.",
                },
                "python_target": {
                    "type": "string",
                    "description": "Python module/file path defining a StatefulMachine subclass.",
                },
                "machine_class": {
                    "type": "string",
                    "description": "Optional StatefulMachine subclass name inside python_target.",
                },
                "fn_name": {
                    "type": "string",
                    "description": "Target function or rule-machine name.",
                },
                "commit_sha": {
                    "type": "string",
                    "description": "Optional commit SHA.",
                },
                "budget_ms": {
                    "type": "number",
                    "default": 500.0,
                    "description": "Sync Tier-1 time budget in milliseconds.",
                },
                "timeout_ms": {
                    "type": "number",
                    "default": 450.0,
                    "description": "Property shim timeout in milliseconds.",
                },
                "max_runs": {
                    "type": "integer",
                    "minimum": 1,
                    "default": 16,
                    "description": "Maximum fast-check scheduler runs.",
                },
                "max_examples": {
                    "type": "integer",
                    "minimum": 1,
                    "default": 60,
                    "description": "Maximum Hypothesis stateful examples.",
                },
                "max_steps": {
                    "type": "integer",
                    "minimum": 1,
                    "default": 16,
                    "description": "Maximum Hypothesis steps per example.",
                },
                "seed": {
                    "type": "integer",
                    "default": 0,
                    "description": "Deterministic PRNG seed.",
                },
                "trace_events": {
                    "type": "array",
                    "description": "Optional runtime execution trace events for Tier-2 replay.",
                },
                "trace_path": {
                    "type": "string",
                    "description": "Optional runtime trace file path.",
                },
                "code_path": {
                    "type": "string",
                    "description": "Optional target code path for Tier-2 adapters.",
                },
                "fn_ast_hash": {
                    "type": "string",
                    "description": "Optional normalized function AST hash.",
                },
            },
        },
    },
    {
        "name": "pvq_check_invariants",
        "description": (
            "Verify .formal/invariants.lock SHA-256 parity, AST yield-boundary atomicity, "
            "and optional 3-line SPEC_AUDIT.md contract validation."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace_root": {
                    "type": "string",
                    "description": "Workspace root directory path.",
                },
                "target_path": {
                    "type": "string",
                    "description": "Spec or target file path being edited or checked.",
                },
                "spec_path": {
                    "type": "string",
                    "description": "Alias for target_path.",
                },
                "proposed_text": {
                    "type": "string",
                    "description": "Proposed specification file contents.",
                },
                "spec_text": {
                    "type": "string",
                    "description": "Formal specification text for atomicity parity checking.",
                },
                "diff_text": {
                    "type": "string",
                    "description": "Proposed unified diff text.",
                },
                "code_text": {
                    "type": "string",
                    "description": "Concrete implementation source code for yield counting.",
                },
                "code_path": {
                    "type": "string",
                    "description": "Relative or absolute path to concrete target code.",
                },
                "target_fn": {
                    "type": "string",
                    "description": "Target function name inside code_text/code_path.",
                },
                "yield_count": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "Explicit concrete yield count override.",
                },
                "bypass_gates": {
                    "type": "boolean",
                    "default": False,
                    "description": "True only when human [bypass-gates] approval is active.",
                },
                "spec_audit_card": {
                    "type": "object",
                    "description": "Optional SpecAuditCard JSON object to validate.",
                },
                "spec_audit_markdown": {
                    "type": "string",
                    "description": "Optional SPEC_AUDIT.md markdown text to validate.",
                },
                "check_spec_audit": {
                    "type": "boolean",
                    "default": False,
                    "description": "Validate workspace SPEC_AUDIT.md on disk when True.",
                },
            },
        },
    },
    {
        "name": "pvq_triage_trace",
        "description": (
            "Classify counterexample traces, render deterministic O(V + E) Mermaid statecharts, "
            "and optionally run AST-drift triage."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace_root": {
                    "type": "string",
                    "description": "Workspace root directory path.",
                },
                "triad_result": {
                    "type": "object",
                    "description": "TriadCheckResult JSON payload.",
                },
                "state_graph": {
                    "type": "object",
                    "description": "Optional state graph dictionary with nodes/edges.",
                },
                "counterexample_trace": {
                    "type": "array",
                    "description": "Optional counterexample trace steps when state_graph is omitted.",
                },
                "spec_id": {
                    "type": "string",
                    "description": "Specification identifier.",
                },
                "failure_reason": {
                    "type": "string",
                    "description": "Counterexample or solver failure description.",
                },
                "code_snippet": {
                    "type": "string",
                    "description": "Target code snippet under triage.",
                },
                "spec_text": {
                    "type": "string",
                    "description": "Formal specification text under triage.",
                },
                "spec_path": {
                    "type": "string",
                    "description": "Optional spec path for lockfile protection checks.",
                },
                "proposed_spec_text": {
                    "type": "string",
                    "description": "Optional proposed spec edit to check against lockfile.",
                },
                "violated_path": {
                    "type": "string",
                    "description": "Optional violated path context.",
                },
                "strike_count": {
                    "type": "integer",
                    "minimum": 0,
                    "default": 0,
                    "description": "Current 1-strike circuit-breaker count.",
                },
                "diagram_type": {
                    "type": "string",
                    "enum": ["flowchart", "stateDiagram-v2"],
                    "default": "flowchart",
                    "description": "Mermaid diagram format.",
                },
                "cloud_egress_allowed": {
                    "type": "boolean",
                    "default": False,
                    "description": "Whether cloud classifier egress is permitted.",
                },
                "run_triage": {
                    "type": "boolean",
                    "default": False,
                    "description": "Explicitly run PvqTriageEngine AST drift triage.",
                },
                "old_function_hashes": {
                    "type": "object",
                    "description": "Mapping of function keys to prior normalized AST hashes.",
                },
                "new_function_hashes": {
                    "type": "object",
                    "description": "Mapping of function keys to updated normalized AST hashes.",
                },
                "old_yield_counts": {
                    "type": "object",
                    "description": "Optional mapping of function keys to prior yield counts.",
                },
                "new_yield_counts": {
                    "type": "object",
                    "description": "Optional mapping of function keys to updated yield counts.",
                },
                "query_text": {
                    "type": "string",
                    "description": "Optional triage query text.",
                },
                "diff_text": {
                    "type": "string",
                    "description": "Optional diff text for AST-drift triage.",
                },
            },
        },
    },
    {
        "name": "quadgate_context_slice",
        "description": (
            "Slice ranked workspace context candidates into 3 progressive tiers (Full, "
            "Compact, Skeleton) under a token budget, enforcing Tier-1 air-gap and fact quarantine."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Context slice query text for semantic and lexical matching.",
                },
                "workspace_root": {
                    "type": "string",
                    "description": "Workspace root directory path.",
                },
                "token_budget": {
                    "type": "integer",
                    "minimum": 1,
                    "default": 2000,
                    "description": "Token budget cap across all 3 progressive tiers.",
                },
                "max_candidates": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 32,
                    "default": 32,
                    "description": "Maximum candidate files to rank and pack (hard cap <= 32).",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "quadgate_state_facts",
        "description": (
            "Query, upsert, retract, or time-travel query bi-temporal operational facts "
            "in the unified StateGraphStore with deterministic anti-poisoning screening."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["query", "upsert", "retract", "as_of"],
                    "default": "query",
                    "description": "Bi-temporal fact operation to execute.",
                },
                "workspace_root": {
                    "type": "string",
                    "description": "Workspace root directory path.",
                },
                "subject_key": {
                    "type": "string",
                    "description": "Primary subject identifier for the fact.",
                },
                "predicate": {
                    "type": "string",
                    "description": "Predicate or relationship name.",
                },
                "fact_text": {
                    "type": "string",
                    "description": "Fact statement text (screened against prompt injection/poisoning).",
                },
                "source_type": {
                    "type": "string",
                    "description": "Fact origin source type (e.g. user, external, agent).",
                },
                "writer_id": {
                    "type": "string",
                    "description": "Agent or session writer identifier.",
                },
                "trust_tier": {
                    "type": "string",
                    "enum": ["tier1_verified", "tier2_internal", "tier3_untrusted_data"],
                    "description": "Trust tier classification.",
                },
                "reviewed": {
                    "type": "boolean",
                    "default": False,
                    "description": "Whether the fact has been human-reviewed.",
                },
                "fact_id": {
                    "type": "string",
                    "description": "Specific fact ID (for targeted retraction).",
                },
                "as_of_ns": {
                    "type": "integer",
                    "description": "Point-in-time nanosecond timestamp for historical fact query.",
                },
                "ttl_seconds": {
                    "type": "number",
                    "description": "Optional time-to-live duration in seconds.",
                },
                "include_untrusted": {
                    "type": "boolean",
                    "default": True,
                    "description": "Whether to include Tier-3 untrusted data in query results.",
                },
                "metadata": {
                    "type": "object",
                    "description": "Optional additional metadata JSON dictionary.",
                },
            },
        },
    },
    {
        "name": "quadgate_index_maintain",
        "description": (
            "Run Pass-0 / StateGraphStore index maintenance: status inspection, storage compaction, "
            "incremental vacuuming, and TTL eviction."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["status", "compact", "evict"],
                    "default": "status",
                    "description": "Index maintenance operation to execute.",
                },
                "workspace_root": {
                    "type": "string",
                    "description": "Workspace root directory path.",
                },
                "ttl_days_override": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Optional workspace TTL eviction override in days.",
                },
                "trigram_mode": {
                    "type": "string",
                    "enum": ["bounded", "off", "full"],
                    "description": "Trigram index indexing mode.",
                },
                "pinned": {
                    "type": "boolean",
                    "description": "Whether to pin the workspace against TTL eviction.",
                },
                "evict_ttl": {
                    "type": "boolean",
                    "default": True,
                    "description": "Whether to run TTL eviction during compaction.",
                },
            },
        },
    },
]

_TOOL_NAMES: Final[frozenset[str]] = frozenset(tool["name"] for tool in TOOLS)


def _canonical_workspace_key(workspace_root: str | Path) -> str:
    """Return canonical case-normalized realpath string for engine caching."""
    raw = str(workspace_root or ".").strip() or "."
    return os.path.normcase(os.path.realpath(os.path.expanduser(raw)))


def _infer_tier_from_model(model_name: str | None) -> ModelTier | None:
    """Best-effort mapping from a model identifier string to a canonical ModelTier."""
    if not model_name or not isinstance(model_name, str):
        return None
    low = model_name.strip().lower()
    if not low:
        return None
    if low in {"floor", "flash_lite", "flash-lite"} or any(
        tok in low for tok in ("flash_lite", "flash-lite", "haiku", "mini", "nano", "lite", "hydrogen-low")
    ):
        return ModelTier.FLOOR
    if low in {"mid", "flash"} or any(tok in low for tok in ("flash", "sonnet", "hydrogen")):
        return ModelTier.MID
    if low in {"frontier", "pro"} or any(tok in low for tok in ("pro", "opus", "argon", "neon", "carbon")):
        return ModelTier.FRONTIER
    return None


class DaemonAuthError(PermissionError):
    """Raised when the persistent QuadGate daemon rejects authentication (HTTP 401/403)."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


class DaemonUnavailableError(ConnectionError):
    """Raised when the persistent QuadGate daemon is unreachable or returns HTTP 5xx."""


class DaemonProtocolError(RuntimeError):
    """Raised when the persistent QuadGate daemon returns HTTP 4xx (non-auth) or malformed JSON."""


def _normalize_loopback_host(host: str) -> str:
    cleaned = host.strip()
    if cleaned in {"", "0.0.0.0"}:
        return "127.0.0.1"
    if cleaned == "::":
        return "[::1]"
    if ":" in cleaned and not cleaned.startswith("["):
        return f"[{cleaned}]"
    return cleaned


def resolve_daemon_url(
    daemon_url: str | None = None,
    *,
    home_dir: Path | str | None = None,
    state_path: Path | str | None = None,
) -> str:
    """Resolve the target QuadGate persistent daemon HTTP endpoint."""
    if daemon_url is not None and daemon_url.strip():
        return daemon_url.strip().rstrip("/")
    env_url = os.environ.get("QUADGATE_DAEMON_URL")
    if env_url and env_url.strip():
        return env_url.strip().rstrip("/")
    env_host = os.environ.get("QUADGATE_DAEMON_HOST")
    env_port = os.environ.get("QUADGATE_DAEMON_PORT")
    if (env_host and env_host.strip()) or (env_port and env_port.strip()):
        host = _normalize_loopback_host(env_host or "127.0.0.1")
        port = (env_port or "8787").strip()
        return f"http://{host}:{port}".rstrip("/")

    st_path = resolve_state_path(home_dir=home_dir, state_path=state_path)
    try:
        if st_path.is_file():
            raw_state = json.loads(st_path.read_text(encoding="utf-8"))
            if isinstance(raw_state, dict) and raw_state.get("port"):
                port_num = int(raw_state["port"])
                if 0 < port_num <= 65535:
                    host_str = _normalize_loopback_host(str(raw_state.get("host", "127.0.0.1")))
                    return f"http://{host_str}:{port_num}"
    except (OSError, ValueError, TypeError):
        pass

    return "http://127.0.0.1:8787"


def resolve_daemon_token(
    daemon_token: str | None = None,
    *,
    token_path: Path | str | None = None,
    home_dir: Path | str | None = None,
) -> str | None:
    """Resolve the Bearer token for QuadGate persistent daemon authentication."""
    if daemon_token is not None:
        stripped = daemon_token.strip()
        return stripped or None
    env_token = os.environ.get("QUADGATE_DAEMON_TOKEN")
    if env_token is not None and env_token.strip():
        return env_token.strip()
    path = resolve_token_path(home_dir=home_dir, token_path=token_path)
    try:
        if path.is_file():
            disk_tok = path.read_text(encoding="utf-8").strip()
            return disk_tok or None
    except OSError:
        pass
    return None


def _coerce_optional_str(value: Any, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"Field {field_name!r} must be a string.")  # noqa: TRY004
    return value


def _coerce_int(value: Any, field_name: str, default: int) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"Field {field_name!r} must be an integer.")  # noqa: TRY004
    return value


def _coerce_bool(value: Any, field_name: str, default: bool = False) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ValueError(f"Field {field_name!r} must be a boolean.")  # noqa: TRY004
    return value


def _coerce_str_list(value: Any, field_name: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"Field {field_name!r} must be a list of strings.")  # noqa: TRY004
    items: list[str] = []
    for elem in value:
        if not isinstance(elem, str):
            raise ValueError(f"Elements of {field_name!r} must be strings.")  # noqa: TRY004
        items.append(elem)
    return items


def _atomic_write_text(path: Path, content: str) -> None:
    """Write UTF-8 text atomically using a sibling temporary file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _classify_http_status_error(status: int, url: str, detail: str = "") -> Exception:
    suffix = f": {detail}" if detail else ""
    if status in {401, 403}:
        return DaemonAuthError(
            status,
            f"QuadGate daemon at {url} rejected authentication (HTTP {status}){suffix}",
        )
    if status >= 500:
        return DaemonUnavailableError(
            f"QuadGate daemon at {url} unavailable (HTTP {status}){suffix}"
        )
    return DaemonProtocolError(f"QuadGate daemon at {url} returned HTTP {status}{suffix}")


async def _extract_response_payload(resp_obj: Any, url: str) -> Any:
    if isinstance(resp_obj, tuple) and len(resp_obj) == 2 and isinstance(resp_obj[0], int):
        status, body = resp_obj
        if status == 422:
            if isinstance(body, dict):
                return body
            if isinstance(body, str):
                try:
                    parsed_body = json.loads(body)
                    if isinstance(parsed_body, dict):
                        return parsed_body
                except json.JSONDecodeError:
                    pass
        if status != 200:
            raise _classify_http_status_error(status, url, str(body)[:200])
        return body
    if isinstance(resp_obj, dict):
        return resp_obj

    status = int(getattr(resp_obj, "status", getattr(resp_obj, "status_code", 200)))
    if status == 422:
        json_attr = getattr(resp_obj, "json", None)
        if callable(json_attr):
            parsed = json_attr()
            data = await parsed if asyncio.iscoroutine(parsed) else parsed
            if isinstance(data, dict):
                return data
        elif isinstance(json_attr, dict):
            return json_attr
        text_attr = getattr(resp_obj, "text", None)
        if callable(text_attr):
            maybe_txt = text_attr()
            raw_text = str(await maybe_txt if asyncio.iscoroutine(maybe_txt) else maybe_txt)
        else:
            raw_text = str(text_attr or "")
        try:
            parsed_text = json.loads(raw_text)
            if isinstance(parsed_text, dict):
                return parsed_text
        except json.JSONDecodeError:
            pass

    if status != 200:
        detail = ""
        text_attr = getattr(resp_obj, "text", None)
        if callable(text_attr):
            maybe_txt = text_attr()
            detail = str(await maybe_txt if asyncio.iscoroutine(maybe_txt) else maybe_txt)
        elif isinstance(text_attr, str):
            detail = text_attr
        raise _classify_http_status_error(status, url, detail[:200])

    json_attr = getattr(resp_obj, "json", None)
    if callable(json_attr):
        parsed = json_attr()
        return await parsed if asyncio.iscoroutine(parsed) else parsed
    if json_attr is not None:
        return json_attr
    return resp_obj


class McpBridgeAdapter(HarnessAdapter):
    """MCP bridge exposing `quadgate_context_sieve`, `quadgate_verify_mutation`, and audit tools."""

    TOOLS: list[dict[str, Any]] = TOOLS

    def __init__(
        self,
        *,
        cartridge: str | CartridgeSpec = "software_engineering",
        gate_engine: GateEngine | None = None,
        daemon_url: str | None = None,
        daemon_token: str | None = None,
        token_path: Path | str | None = None,
        state_path: Path | str | None = None,
        home_dir: Path | str | None = None,
        http_client: Any | None = None,
        fallback_mode: bool = True,
        fallback_to_local: bool | None = None,
    ) -> None:
        self._default_gate_engine: GateEngine | None = gate_engine
        if gate_engine is not None:
            self._cartridge_input: str | Path = gate_engine.cartridge.name
            self._cartridge_spec: CartridgeSpec | None = gate_engine.cartridge
            self._cartridge_name: str = gate_engine.cartridge.name
        elif isinstance(cartridge, CartridgeSpec):
            self._cartridge_input = cartridge.name
            self._cartridge_spec = cartridge
            self._cartridge_name = cartridge.name
        else:
            self._cartridge_input = cartridge
            self._cartridge_spec = None
            self._cartridge_name = str(cartridge)

        self._daemon_url_arg: str | None = daemon_url
        self._daemon_token_arg: str | None = daemon_token
        self._token_path_arg: Path | str | None = token_path
        self._state_path_arg: Path | str | None = state_path
        self._home_dir_arg: Path | str | None = home_dir
        self._http_client: Any | None = http_client

        if fallback_to_local is not None:
            self._fallback_mode: bool = fallback_to_local
        else:
            self._fallback_mode = fallback_mode

        self._engine_cache: dict[tuple[str, str], GateEngine] = {}
        self._pass0_cache: dict[str, tuple[AstGistIndexer, SqliteFtsStore]] = {}
        self._fallback_index_cache: dict[
            str, tuple[AstGistIndexer, SqliteFtsStore, StateGraphStore, HybridContextSlicer]
        ] = {}
        self._fallback_strikes: dict[tuple[str, str], int] = {}

    @property
    def harness(self) -> HarnessType:
        return HarnessType.MCP

    @property
    def daemon_url(self) -> str:
        return resolve_daemon_url(
            self._daemon_url_arg,
            home_dir=self._home_dir_arg,
            state_path=self._state_path_arg,
        )

    @property
    def daemon_token(self) -> str | None:
        return resolve_daemon_token(
            self._daemon_token_arg,
            token_path=self._token_path_arg,
            home_dir=self._home_dir_arg,
        )

    @property
    def fallback_mode(self) -> bool:
        return self._fallback_mode

    def _has_configured_daemon_target(self) -> bool:
        if (
            self._http_client is not None
            or self._daemon_url_arg is not None
            or self._daemon_token_arg is not None
            or bool(os.environ.get("QUADGATE_DAEMON_URL", "").strip())
            or bool(os.environ.get("QUADGATE_DAEMON_PORT", "").strip())
            or bool(os.environ.get("QUADGATE_DAEMON_HOST", "").strip())
            or bool(os.environ.get("QUADGATE_DAEMON_TOKEN", "").strip())
        ):
            return True
        tok_path = resolve_token_path(home_dir=self._home_dir_arg, token_path=self._token_path_arg)
        st_path = resolve_state_path(home_dir=self._home_dir_arg, state_path=self._state_path_arg)
        return tok_path.is_file() or st_path.is_file()

    def _get_cartridge(self) -> CartridgeSpec:
        if self._cartridge_spec is None:
            self._cartridge_spec = load_cartridge(self._cartridge_input)
            self._cartridge_name = self._cartridge_spec.name
        return self._cartridge_spec

    def _get_fallback_index_suite(
        self,
        workspace_root: str,
        cartridge: CartridgeSpec | None = None,
    ) -> tuple[AstGistIndexer, SqliteFtsStore, StateGraphStore, HybridContextSlicer]:
        ws_key = _canonical_workspace_key(workspace_root)
        cached = self._fallback_index_cache.get(ws_key)
        if cached is not None:
            return cached
        ws_path = Path(os.path.realpath(os.path.expanduser(workspace_root or ".")))
        active_cartridge = cartridge or self._get_cartridge()
        indexer = AstGistIndexer(ws_path, cartridge=active_cartridge)
        fts_store = SqliteFtsStore(":memory:")
        fts_store.initialize()
        state_graph = StateGraphStore(fts_store)
        slicer = HybridContextSlicer(fts_store, state_graph)
        suite = (indexer, fts_store, state_graph, slicer)
        self._fallback_index_cache[ws_key] = suite
        return suite

    def _get_engine(self, workspace_root: str) -> GateEngine:
        if self._default_gate_engine is not None:
            return self._default_gate_engine

        ws_key = _canonical_workspace_key(workspace_root)
        cartridge = self._get_cartridge()
        cache_key = (ws_key, cartridge.name)
        engine = self._engine_cache.get(cache_key)
        if engine is not None:
            return engine

        indexer, fts_store, state_graph, slicer = self._get_fallback_index_suite(
            workspace_root, cartridge
        )
        engine = GateEngine(
            cartridge=cartridge,
            fts_store=fts_store,
            indexer=indexer,
            state_graph=state_graph,
            slicer=slicer,
        )
        self._engine_cache[cache_key] = engine
        return engine

    def _get_pass0_pair(
        self,
        workspace_root: str,
        cartridge: CartridgeSpec,
    ) -> tuple[AstGistIndexer, SqliteFtsStore]:
        indexer, fts_store, _, _ = self._get_fallback_index_suite(workspace_root, cartridge)
        return indexer, fts_store

    async def aclose(self) -> None:
        """Asynchronously close any cached local stores."""
        self.close()

    def close(self) -> None:
        """Close any cached fallback in-memory SQLite FTS and StateGraph stores."""
        for engine in self._engine_cache.values():
            if engine.fts_store is not None:
                engine.fts_store.close()
            state_graph_store = getattr(engine, "state_graph", None)
            if state_graph_store is not None:
                state_graph_store.close()
        self._engine_cache.clear()
        for _, fts_store in self._pass0_cache.values():
            fts_store.close()
        self._pass0_cache.clear()
        for _, fts_store, state_graph, _ in self._fallback_index_cache.values():
            state_graph.close()
            fts_store.close()
        self._fallback_index_cache.clear()

    def parse_event(self, gate: GateType, raw_payload: dict[str, Any]) -> GateEvent:
        """Translate MCP tool arguments or call envelopes into a canonical GateEvent."""
        if not isinstance(raw_payload, dict):
            raise ValueError("MCP payload must be a JSON object.")  # noqa: TRY004

        canonical_gate = GateType(gate)
        payload = raw_payload
        if isinstance(payload.get("params"), dict) and "arguments" in payload["params"]:
            payload = payload["params"]

        if (
            isinstance(payload.get("arguments"), dict)
            and isinstance(payload.get("name"), str)
            and payload["name"] in _TOOL_NAMES
        ):
            merged: dict[str, Any] = dict(payload["arguments"])
            for k, v in payload.items():
                if k not in {"name", "arguments", "params"} and k not in merged:
                    merged[k] = v
            payload = merged

        session_raw = _coerce_optional_str(payload.get("session_id"), "session_id")
        session_id = (session_raw or "").strip() or "mcp-session"

        turn_index = _coerce_int(payload.get("turn_index"), "turn_index", 1)
        strike_count = _coerce_int(payload.get("strike_count"), "strike_count", 0)

        ws_raw = _coerce_optional_str(payload.get("workspace_root"), "workspace_root")
        workspace_root = (ws_raw or "").strip() or "."

        tool_name = _coerce_optional_str(payload.get("tool_name"), "tool_name")

        raw_tool_args = payload.get("tool_args")
        if raw_tool_args is None:
            for alt_key in ("tool_input", "arguments"):
                if isinstance(payload.get(alt_key), dict):
                    raw_tool_args = payload[alt_key]
                    break
        if raw_tool_args is None:
            tool_args: dict[str, Any] = {}
        elif isinstance(raw_tool_args, dict):
            tool_args = dict(raw_tool_args)
        else:
            raise ValueError("Field 'tool_args' must be a dict.")

        prompt_text = _coerce_optional_str(payload.get("prompt_text"), "prompt_text")
        diff_text = _coerce_optional_str(payload.get("diff_text"), "diff_text")

        touched_files = _coerce_str_list(payload.get("touched_files"), "touched_files")

        raw_cage = payload.get("assigned_file_cage")
        if raw_cage is None:
            assigned_file_cage: list[str] | None = None
        elif isinstance(raw_cage, str):
            assigned_file_cage = [raw_cage]
        else:
            assigned_file_cage = _coerce_str_list(raw_cage, "assigned_file_cage")

        raw_tier = payload.get("current_tier")
        subagent_model = _coerce_optional_str(payload.get("subagent_model"), "subagent_model")
        if raw_tier is not None:
            if isinstance(raw_tier, ModelTier):
                current_tier: ModelTier | None = raw_tier
            elif isinstance(raw_tier, str):
                current_tier = ModelTier(raw_tier.strip().lower())
            else:
                raise ValueError("Field 'current_tier' must be a valid tier string.")
        else:
            current_tier = _infer_tier_from_model(subagent_model)

        continuation_active = _coerce_bool(
            payload.get("continuation_active"),
            "continuation_active",
            False,
        )
        bypass_gates = _coerce_bool(payload.get("bypass_gates"), "bypass_gates", False)

        raw_meta = payload.get("metadata")
        if raw_meta is None:
            metadata: dict[str, Any] = {}
        elif isinstance(raw_meta, dict):
            metadata = dict(raw_meta)
        else:
            raise ValueError("Field 'metadata' must be a dict.")

        if "candidates" in payload and payload["candidates"] is not None:
            raw_candidates = payload["candidates"]
            if not isinstance(raw_candidates, (list, tuple)):
                raise ValueError("Field 'candidates' must be a list.")
            metadata["candidates"] = list(raw_candidates)
        if "compact_reset" in payload and payload["compact_reset"] is not None:
            metadata["compact_reset"] = _coerce_bool(
                payload["compact_reset"],
                "compact_reset",
                False,
            )
        if subagent_model is not None:
            metadata.setdefault("subagent_model", subagent_model)
        for extra_meta_key in ("required_clauses", "blast_radius", "r_hist"):
            if extra_meta_key in payload and payload[extra_meta_key] is not None:
                metadata.setdefault(extra_meta_key, payload[extra_meta_key])

        return GateEvent(
            gate=canonical_gate,
            session_id=session_id,
            turn_index=turn_index,
            workspace_root=workspace_root,
            harness=HarnessType.MCP,
            tool_name=tool_name,
            tool_args=tool_args,
            prompt_text=prompt_text,
            assigned_file_cage=assigned_file_cage,
            current_tier=current_tier,
            strike_count=strike_count,
            touched_files=touched_files,
            diff_text=diff_text,
            continuation_active=continuation_active,
            bypass_gates=bypass_gates,
            metadata=metadata,
        )

    def format_verdict(
        self,
        gate: GateType,
        verdict: GateVerdict,
    ) -> tuple[int, dict[str, Any] | str, str]:
        """Serialize GateVerdict into `(exit_code, payload_dict, stderr_text)`."""
        canonical_gate = GateType(gate)
        payload_dict = verdict.model_dump(mode="json")
        payload_dict["gate"] = (verdict.gate or canonical_gate).value

        if verdict.action in {VerdictAction.BLOCK, VerdictAction.PROMOTE}:
            exit_code = 2
            if verdict.violation_receipt is not None:
                vr = verdict.violation_receipt
                stderr_text = f"[{vr.rule_id}] {vr.remediation} ({vr.bypass_instruction})"
            elif verdict.action == VerdictAction.PROMOTE:
                stderr_text = (
                    verdict.reason
                    or (
                        f"Gate {canonical_gate.value} requires promotion to "
                        f"tier={verdict.target_tier} model={verdict.updated_model}."
                    )
                )
            else:
                stderr_text = verdict.reason or f"Blocked by QuadGate {canonical_gate.value}."
            return exit_code, payload_dict, stderr_text

        return 0, payload_dict, ""

    def install_hooks(self, workspace_root: Path) -> Path:
        """Create or merge `<workspace_root>/.cursor/mcp.json` idempotently."""
        ws_path = Path(workspace_root)
        mcp_path = ws_path / ".cursor" / "mcp.json"

        data: dict[str, Any] = {}
        if mcp_path.exists():
            raw = mcp_path.read_text(encoding="utf-8")
            if raw.strip():
                loaded = json.loads(raw)
                if not isinstance(loaded, dict):
                    raise ValueError(f"{mcp_path} must contain a JSON object.")
                data = loaded

        servers_raw = data.get("mcpServers")
        if servers_raw is None:
            servers: dict[str, Any] = {}
        elif isinstance(servers_raw, dict):
            servers = dict(servers_raw)
        else:
            raise ValueError(f"{mcp_path} field 'mcpServers' must be a JSON object.")

        target_entry = {"command": "quadgate", "args": ["mcp"]}
        if servers.get("quadgate") == target_entry and "mcpServers" in data:
            return mcp_path

        servers["quadgate"] = target_entry
        data["mcpServers"] = servers
        serialized = json.dumps(data, indent=2) + "\n"
        _atomic_write_text(mcp_path, serialized)
        return mcp_path

    def _record_stage2a_strike(
        self,
        engine: GateEngine | None,
        session_id: str,
        rule_id: str,
        event_strike: int,
    ) -> int:
        if engine is not None:
            recorder = getattr(engine, "_record_gate2_strike", None)
            if callable(recorder):
                return int(recorder(session_id, rule_id, event_strike))
        key = (session_id, rule_id)
        prev = max(self._fallback_strikes.get(key, 0), event_strike)
        new_strike = prev + 1
        self._fallback_strikes[key] = new_strike
        return new_strike

    @staticmethod
    def _serialize_mutation_verdict(
        verdict: GateVerdict,
        elapsed_ms: float,
        *,
        reason_override: str | None = None,
    ) -> dict[str, Any]:
        allowed = verdict.action in {
            VerdictAction.ALLOW,
            VerdictAction.AUGMENT,
            VerdictAction.MODIFY,
        }
        return {
            "action": verdict.action.value,
            "allowed": allowed,
            "violation_receipt": (
                verdict.violation_receipt.model_dump(mode="json")
                if verdict.violation_receipt is not None
                else None
            ),
            "updated_model": verdict.updated_model,
            "target_tier": (
                verdict.target_tier.value if verdict.target_tier is not None else None
            ),
            "updated_tool_args": verdict.updated_tool_args,
            "reason": reason_override if reason_override is not None else verdict.reason,
            "latency_ms": elapsed_ms,
        }

    async def _invoke_injected_http_client(
        self,
        url: str,
        payload: dict[str, Any],
        headers: dict[str, str],
    ) -> Any:
        client = self._http_client
        post_fn = getattr(client, "post", None)
        try:
            if callable(post_fn):
                resp = post_fn(url, json=payload, headers=headers)
                if hasattr(resp, "__aenter__"):
                    async with resp as r:
                        return await _extract_response_payload(r, url)
                if asyncio.iscoroutine(resp):
                    r = await resp
                    return await _extract_response_payload(r, url)
                return await _extract_response_payload(resp, url)
            if callable(client):
                try:
                    res = client("POST", url, headers=headers, json=payload)
                except TypeError:
                    res = client(url=url, headers=headers, json=payload)
                if asyncio.iscoroutine(res):
                    res = await res
                return await _extract_response_payload(res, url)
        except (DaemonAuthError, DaemonUnavailableError, DaemonProtocolError):
            raise
        except (aiohttp.ClientError, TimeoutError, OSError) as exc:
            raise DaemonUnavailableError(
                f"QuadGate daemon connection failed at {url}: {exc}"
            ) from exc

        raise TypeError(f"Unsupported http_client type: {type(client)!r}")

    async def _post_daemon_json(self, endpoint_path: str, payload: dict[str, Any]) -> dict[str, Any]:
        """POST JSON to a daemon endpoint via injected client or aiohttp with unified error mapping."""
        norm_path = endpoint_path if endpoint_path.startswith("/") else f"/{endpoint_path}"
        url = f"{self.daemon_url}{norm_path}"
        headers: dict[str, str] = {"Content-Type": "application/json"}
        token = self.daemon_token
        if token:
            headers["Authorization"] = f"Bearer {token}"

        if self._http_client is not None:
            data = await self._invoke_injected_http_client(url, payload, headers)
        else:
            connector = aiohttp.TCPConnector(force_close=True)
            timeout = aiohttp.ClientTimeout(total=5.0, connect=0.5)
            try:
                async with (
                    aiohttp.ClientSession(connector=connector, timeout=timeout) as session,
                    session.post(url, json=payload, headers=headers) as resp,
                ):
                    raw_text = await resp.text()
                    if resp.status == 422:
                        try:
                            parsed_422 = json.loads(raw_text)
                            if isinstance(parsed_422, dict):
                                return parsed_422
                        except json.JSONDecodeError:
                            pass
                    if resp.status != 200:
                        raise _classify_http_status_error(resp.status, url, raw_text[:200])
                    data = json.loads(raw_text) if raw_text else None
            except (DaemonAuthError, DaemonUnavailableError, DaemonProtocolError):
                raise
            except (aiohttp.ClientError, TimeoutError, OSError) as exc:
                raise DaemonUnavailableError(
                    f"QuadGate daemon connection failed at {url}: {exc}"
                ) from exc
            except json.JSONDecodeError as exc:
                raise DaemonProtocolError(
                    f"QuadGate daemon at {url} returned invalid JSON: {exc}"
                ) from exc

        if isinstance(data, str):
            try:
                data = json.loads(data)
            except json.JSONDecodeError as exc:
                raise DaemonProtocolError(
                    f"QuadGate daemon at {url} returned invalid JSON string: {exc}"
                ) from exc
        if not isinstance(data, dict):
            raise DaemonProtocolError(f"Expected JSON object from daemon, got: {type(data)!r}")
        return data

    async def _call_daemon(self, event: GateEvent) -> GateVerdict:
        url = f"{self.daemon_url}/v1/evaluate"
        data = await self._post_daemon_json("/v1/evaluate", event.model_dump(mode="json"))
        try:
            return GateVerdict.model_validate(data)
        except ValidationError as exc:
            raise DaemonProtocolError(
                f"Invalid GateVerdict returned by daemon at {url}: {exc}"
            ) from exc

    async def _call_daemon_pvq(
        self, endpoint_path: str, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        """Delegate a PVQ MCP tool request to the persistent QuadGate daemon."""
        return await self._post_daemon_json(endpoint_path, dict(arguments))

    async def _call_pvq_via_daemon_or_fallback(
        self,
        endpoint_path: str,
        arguments: dict[str, Any],
        fallback_fn: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]],
    ) -> dict[str, Any]:
        if not self._has_configured_daemon_target():
            home = resolve_quadgate_home(self._home_dir_arg)
            if not self._fallback_mode:
                raise DaemonUnavailableError(
                    f"No active QuadGate daemon state or token found in {home} "
                    f"(target {self.daemon_url}) and fallback_mode is disabled."
                )
            logger.warning(
                "No active QuadGate daemon state or token in %s; falling back to local PVQ engine.",
                home,
            )
            return await fallback_fn(arguments)

        try:
            data = await self._call_daemon_pvq(endpoint_path, arguments)
            data.setdefault("fallback_mode", False)
            return data
        except DaemonUnavailableError as exc:
            if not self._fallback_mode:
                raise
            logger.warning(
                "QuadGate daemon unreachable at %s (%s); falling back to local PVQ engine.",
                self.daemon_url,
                exc,
            )
            return await fallback_fn(arguments)

    async def _evaluate_local(self, event: GateEvent, engine: GateEngine) -> GateVerdict:
        is_intake_turn = event.gate == GateType.INTAKE and (
            event.turn_index == 1 or event.metadata.get("compact_reset") is True
        )
        if is_intake_turn:
            ws_path = Path(event.workspace_root)
            if engine.indexer is not None and ws_path.is_dir():
                indexer_key = _canonical_workspace_key(engine.indexer.workspace_root)
                event_key = _canonical_workspace_key(event.workspace_root)
                if indexer_key == event_key:
                    gists = engine.indexer.index_workspace(incremental=True)
                    if engine.fts_store is not None and gists:
                        engine.fts_store.upsert_gists(gists)
            elif (
                engine.indexer is None
                and engine.fts_store is None
                and not event.metadata.get("candidates")
                and ws_path.is_dir()
            ):
                indexer, fts_store = self._get_pass0_pair(event.workspace_root, engine.cartridge)
                gists = indexer.index_workspace(incremental=True)
                if gists:
                    fts_store.upsert_gists(gists)
                query = (event.prompt_text or "").strip()
                selected_gists: list[IndexedGist] = []
                if query:
                    res = fts_store.search_candidates(query, indexer.workspace_hash, limit=64)
                    selected_gists = res.gists
                if not selected_gists:
                    selected_gists = gists
                if selected_gists:
                    new_meta = dict(event.metadata)
                    new_meta["candidates"] = selected_gists
                    event = event.model_copy(update={"metadata": new_meta})

        return await engine.evaluate(event)

    async def _evaluate_via_daemon_or_local(self, event: GateEvent) -> GateVerdict:
        if self._default_gate_engine is not None:
            return await self._evaluate_local(event, self._default_gate_engine)

        if not self._has_configured_daemon_target():
            home = resolve_quadgate_home(self._home_dir_arg)
            if not self._fallback_mode:
                raise DaemonUnavailableError(
                    f"No active QuadGate daemon state or token found in {home} "
                    f"(target {self.daemon_url}) and fallback_mode is disabled."
                )
            logger.warning(
                "No active QuadGate daemon state or token in %s; falling back to local GateEngine.",
                home,
            )
            engine = self._get_engine(event.workspace_root)
            return await self._evaluate_local(event, engine)

        try:
            return await self._call_daemon(event)
        except DaemonUnavailableError as exc:
            if not self._fallback_mode:
                raise
            logger.warning(
                "QuadGate daemon unreachable at %s (%s); falling back to local GateEngine.",
                self.daemon_url,
                exc,
            )
            engine = self._get_engine(event.workspace_root)
            return await self._evaluate_local(event, engine)

    async def _run_context_sieve(self, arguments: dict[str, Any]) -> dict[str, Any]:
        event = self.parse_event(GateType.INTAKE, arguments)
        verdict = await self._evaluate_via_daemon_or_local(event)
        return {
            "action": verdict.action.value,
            "tail_hints": list(verdict.tail_hints),
            "reason": verdict.reason,
            "cloud_egress_allowed": verdict.cloud_egress_allowed,
            "latency_ms": verdict.latency_ms,
        }

    async def _run_verify_mutation(self, arguments: dict[str, Any]) -> dict[str, Any]:
        t0 = time.perf_counter()
        event = self.parse_event(GateType.FIREWALL, arguments)

        # Stage-2A deterministic security ALWAYS runs first and never fails open or bypasses.
        stage2a_payload: dict[str, object] = {
            "tool_name": event.tool_name,
            "tool_args": dict(event.tool_args),
            "touched_files": list(event.touched_files),
        }
        if event.diff_text:
            stage2a_payload["diff_text"] = event.diff_text

        receipt_dict = check_stage2a_deterministic_security(stage2a_payload, event.workspace_root)
        if receipt_dict is not None:
            rule_id = str(receipt_dict.get("rule_id") or "STAGE2A_SECURITY_BLOCK")
            strike = self._record_stage2a_strike(
                self._default_gate_engine, event.session_id, rule_id, event.strike_count
            )
            escalate = strike >= 2
            remediation = str(receipt_dict.get("remediation") or "Blocked by Stage-2A security.")
            if escalate:
                remediation = (
                    f"HUMAN CONFIRMATION REQUIRED (strike {strike} on {rule_id}): "
                    f"{remediation} Confirm human override before proceeding."
                )
            raw_score = receipt_dict.get("score", 1.0)
            score = float(raw_score) if isinstance(raw_score, (int, float)) else 1.0
            raw_vpath = receipt_dict.get("violated_path")
            receipt = ViolationReceipt(
                rule_id=rule_id,
                score=score,
                stage="deterministic_2a",
                remediation=remediation,
                strike_count=strike,
                escalate_to_human=escalate,
                violated_path=str(raw_vpath) if raw_vpath is not None else None,
            )
            verdict = GateVerdict(
                action=VerdictAction.BLOCK,
                gate=GateType.FIREWALL,
                violation_receipt=receipt,
                reason=remediation,
            )
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            return self._serialize_mutation_verdict(verdict, elapsed_ms)

        gate2_verdict = await self._evaluate_via_daemon_or_local(event)
        if gate2_verdict.action == VerdictAction.BLOCK:
            elapsed_ms = max(gate2_verdict.latency_ms, (time.perf_counter() - t0) * 1000.0)
            return self._serialize_mutation_verdict(gate2_verdict, elapsed_ms)

        has_subagent_model = bool(
            isinstance(arguments.get("subagent_model"), str)
            and arguments["subagent_model"].strip()
        )
        has_current_tier = arguments.get("current_tier") is not None
        should_eval_gate3 = (
            has_subagent_model
            or has_current_tier
            or (event.tool_name in _SUBAGENT_TOOL_NAMES)
        )

        if should_eval_gate3:
            gate3_event = event.model_copy(update={"gate": GateType.SUBAGENT_GOVERNOR})
            gate3_verdict = await self._evaluate_via_daemon_or_local(gate3_event)
            elapsed_ms = max(
                gate2_verdict.latency_ms + gate3_verdict.latency_ms,
                (time.perf_counter() - t0) * 1000.0,
            )
            if gate2_verdict.reason and gate3_verdict.reason:
                combined_reason: str | None = f"{gate2_verdict.reason} | {gate3_verdict.reason}"
            else:
                combined_reason = gate3_verdict.reason or gate2_verdict.reason
            return self._serialize_mutation_verdict(
                gate3_verdict,
                elapsed_ms,
                reason_override=combined_reason,
            )

        elapsed_ms = max(gate2_verdict.latency_ms, (time.perf_counter() - t0) * 1000.0)
        return self._serialize_mutation_verdict(gate2_verdict, elapsed_ms)

    async def _run_audit_completion(self, arguments: dict[str, Any]) -> dict[str, Any]:
        event = self.parse_event(GateType.STOP_AUDIT, arguments)
        verdict = await self._evaluate_via_daemon_or_local(event)
        return {
            "action": verdict.action.value,
            "passed": verdict.action == VerdictAction.ALLOW,
            "unaddressed_clauses": list(verdict.unaddressed_clauses),
            "updated_model": verdict.updated_model,
            "target_tier": (
                verdict.target_tier.value if verdict.target_tier is not None else None
            ),
            "violation_receipt": (
                verdict.violation_receipt.model_dump(mode="json")
                if verdict.violation_receipt is not None
                else None
            ),
            "reason": verdict.reason,
            "latency_ms": verdict.latency_ms,
        }

    @staticmethod
    def _resolve_hypothesis_machine_class(
        python_target: str,
        machine_class: str | None,
        workspace_root: str,
    ) -> type[Any]:
        target_str = python_target.strip()
        if not target_str:
            raise ValueError("Field 'python_target' must be a non-empty file or module path.")

        mod: Any
        candidate_path = Path(target_str)
        if not candidate_path.is_absolute():
            ws_candidate = Path(workspace_root or ".") / candidate_path
            if ws_candidate.is_file():
                candidate_path = ws_candidate

        if candidate_path.is_file():
            spec = importlib.util.spec_from_file_location(
                f"_quadgate_pvq_hyp_{abs(hash(str(candidate_path)))}", candidate_path
            )
            if spec is None or spec.loader is None:
                raise ValueError(f"Unable to load Python target {candidate_path!s}.")
            mod = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = mod
            spec.loader.exec_module(mod)
        elif ":" in target_str:
            mod_name, cls_name = target_str.split(":", 1)
            mod = importlib.import_module(mod_name)
            machine_class = machine_class or cls_name
        else:
            mod = importlib.import_module(target_str)

        if machine_class:
            cls_obj = getattr(mod, machine_class, None)
            if not isinstance(cls_obj, type):
                raise ValueError(
                    f"StatefulMachine class {machine_class!r} not found in {target_str!r}."
                )
            return cls_obj

        for attr in vars(mod).values():
            if (
                isinstance(attr, type)
                and attr is not StatefulMachine
                and issubclass(attr, StatefulMachine)
            ):
                return attr
        raise ValueError(f"No StatefulMachine subclass found in {target_str!r}.")

    async def _fallback_pvq_solve(self, arguments: dict[str, Any]) -> dict[str, Any]:
        solver_raw = _coerce_optional_str(arguments.get("solver"), "solver")
        solver_norm = (solver_raw or "").strip().lower()
        enqueue = _coerce_bool(arguments.get("enqueue"), "enqueue", False)
        ws_root = _coerce_optional_str(arguments.get("workspace_root"), "workspace_root") or "."

        is_tier2 = (
            enqueue
            or arguments.get("trace_events") is not None
            or arguments.get("trace_path") is not None
            or arguments.get("tier") == "tier2"
            or solver_norm in {"tlc", "quint", "kani", "lean4"}
        )
        if is_tier2:
            job_dict = dict(arguments)
            job_dict.pop("enqueue", None)
            job_dict.pop("tier", None)
            job_dict.setdefault("solver", solver_norm or SolverBackend.TLC.value)
            job_dict.setdefault("fn_name", "solve_target")
            job_spec = Tier2JobSpec.model_validate(job_dict)
            t2_res = await run_tier2_job(job_spec)
            return {
                "passed": t2_res.passed,
                "status": t2_res.status.value,
                "result": t2_res.model_dump(mode="json"),
                "fallback_mode": True,
            }

        if solver_norm == "hypothesis" or (
            arguments.get("python_target") is not None
            or arguments.get("machine_class") is not None
        ):
            py_target = (
                _coerce_optional_str(arguments.get("python_target"), "python_target")
                or _coerce_optional_str(arguments.get("target"), "target")
                or ""
            )
            cls_name = _coerce_optional_str(arguments.get("machine_class"), "machine_class")
            machine_cls = self._resolve_hypothesis_machine_class(py_target, cls_name, ws_root)
            hyp_runner = HypothesisStatefulRunner(
                timeout_ms=float(arguments.get("timeout_ms", 450.0)),
                max_examples=_coerce_int(arguments.get("max_examples"), "max_examples", 60),
                max_steps=_coerce_int(arguments.get("max_steps"), "max_steps", 16),
                workspace_root=ws_root,
            )
            prop_res = await asyncio.to_thread(
                hyp_runner.run,
                machine_cls,
                seed=_coerce_int(arguments.get("seed"), "seed", 0),
                fn_name=_coerce_optional_str(arguments.get("fn_name"), "fn_name"),
            )
            verdict = evaluate_property_verdict(prop_res)
            status_val = (
                prop_res.receipt.status.value
                if prop_res.receipt is not None
                else ("provisional_pass" if prop_res.passed else "failed")
            )
            return {
                "passed": prop_res.passed,
                "status": status_val,
                "result": prop_res.model_dump(mode="json"),
                "verdict": verdict.model_dump(mode="json"),
                "fallback_mode": True,
            }

        if solver_norm == "fast_check" or "target" in arguments or "js_target" in arguments:
            target = arguments.get("target") or arguments.get("js_target")
            if not isinstance(target, str) or not target.strip():
                raise ValueError("Missing JS/TS 'target' source or path for fast_check.")
            fc_runner = FastCheckSchedulerRunner(
                timeout_ms=float(arguments.get("timeout_ms", 450.0)),
                max_runs=_coerce_int(arguments.get("max_runs"), "max_runs", 16),
                workspace_root=ws_root,
            )
            prop_res = await asyncio.to_thread(
                fc_runner.run,
                target,
                seed=_coerce_int(arguments.get("seed"), "seed", 0),
                fn_name=_coerce_optional_str(arguments.get("fn_name"), "fn_name")
                or "async_target",
            )
            verdict = evaluate_property_verdict(prop_res)
            status_val = (
                prop_res.receipt.status.value
                if prop_res.receipt is not None
                else ("provisional_pass" if prop_res.passed else "failed")
            )
            return {
                "passed": prop_res.passed,
                "status": status_val,
                "result": prop_res.model_dump(mode="json"),
                "verdict": verdict.model_dump(mode="json"),
                "fallback_mode": True,
            }

        spec_input: Any = (
            arguments.get("spec")
            or arguments.get("triad_spec")
            or arguments.get("spec_text")
        )
        if spec_input is None and arguments.get("spec_path") is not None:
            spec_input = _read_contained_spec_path(arguments.get("spec_path"), ws_root)
        if spec_input is None:
            spec_input = arguments
        solver_enum: SolverBackend | None = None
        if solver_norm:
            solver_enum = SolverBackend(solver_norm)
        runner = SyncTier1Runner(budget_ms=float(arguments.get("budget_ms", 500.0)))
        receipt = await asyncio.to_thread(
            runner.run,
            spec_input,
            workspace_root=ws_root,
            fn_name=_coerce_optional_str(arguments.get("fn_name"), "fn_name"),
            solver=solver_enum,
            commit_sha=_coerce_optional_str(arguments.get("commit_sha"), "commit_sha") or "",
        )
        return {
            "passed": receipt.status == VerificationStatus.PROVISIONAL_PASS,
            "status": receipt.status.value,
            "receipt": receipt.model_dump(mode="json"),
            "triad": receipt.triad.model_dump(mode="json") if receipt.triad is not None else None,
            "fallback_mode": True,
        }

    async def _run_pvq_solve(self, arguments: dict[str, Any]) -> dict[str, Any]:
        enqueue = _coerce_bool(arguments.get("enqueue"), "enqueue", False)
        endpoint = "/v1/pvq/enqueue" if enqueue else "/v1/pvq/solve"
        payload = dict(arguments)
        if enqueue:
            payload.pop("enqueue", None)
        return await self._call_pvq_via_daemon_or_fallback(
            endpoint,
            payload,
            self._fallback_pvq_solve,
        )

    async def _fallback_pvq_check_invariants(self, arguments: dict[str, Any]) -> dict[str, Any]:
        ws_root = _coerce_optional_str(arguments.get("workspace_root"), "workspace_root") or "."
        target_path = _coerce_optional_str(
            arguments.get("target_path") or arguments.get("spec_path"),
            "target_path",
        )
        proposed_text = _coerce_optional_str(arguments.get("proposed_text"), "proposed_text")
        diff_text = _coerce_optional_str(arguments.get("diff_text"), "diff_text")
        bypass_gates = _coerce_bool(arguments.get("bypass_gates"), "bypass_gates", False)

        lock_receipt = verify_invariants_lock(
            ws_root,
            target_path=target_path,
            proposed_text=proposed_text,
            diff_text=diff_text,
            bypass_gates=bypass_gates,
        )

        spec_text_val = _coerce_optional_str(arguments.get("spec_text"), "spec_text")
        if spec_text_val is None:
            spec_text_val = proposed_text
        code_text_val = _coerce_optional_str(arguments.get("code_text"), "code_text") or ""
        code_path_val = _coerce_optional_str(arguments.get("code_path"), "code_path")
        if not code_text_val and code_path_val is not None:
            cp = Path(code_path_val)
            if not cp.is_absolute():
                cp = Path(ws_root) / cp
            if cp.is_file():
                code_text_val = cp.read_text(encoding="utf-8", errors="replace")

        raw_yield = arguments.get("yield_count")
        yield_count_val = _coerce_int(raw_yield, "yield_count", 0) if raw_yield is not None else None
        atomicity_receipt = None
        if target_path is not None or spec_text_val is not None or code_text_val:
            atomicity_receipt = check_atomicity_yield_parity(
                ws_root,
                spec_path=target_path,
                spec_text=spec_text_val,
                yield_count=yield_count_val,
                code_text=code_text_val,
                target_fn=_coerce_optional_str(arguments.get("target_fn"), "target_fn"),
                bypass_gates=bypass_gates,
            )

        spec_audit_errors: list[str] = []
        if arguments.get("spec_audit_card") is not None:
            card = SpecAuditCard.model_validate(arguments["spec_audit_card"])
            spec_audit_errors = validate_spec_audit_card(card)
        elif arguments.get("spec_audit_markdown") is not None:
            spec_audit_errors = validate_spec_audit_card(
                _coerce_optional_str(arguments.get("spec_audit_markdown"), "spec_audit_markdown")
                or ""
            )
        elif _coerce_bool(arguments.get("check_spec_audit"), "check_spec_audit", False):
            audit_path = Path(ws_root) / "SPEC_AUDIT.md"
            if audit_path.is_file():
                spec_audit_errors = validate_spec_audit_card(
                    audit_path.read_text(encoding="utf-8", errors="replace")
                )
            else:
                spec_audit_errors = ["SPEC_AUDIT.md not found."]

        passed = (
            lock_receipt is None
            and atomicity_receipt is None
            and not spec_audit_errors
        )
        return {
            "passed": passed,
            "lock_ok": lock_receipt is None,
            "atomicity_ok": atomicity_receipt is None,
            "lock_receipt": lock_receipt.model_dump(mode="json") if lock_receipt is not None else None,
            "atomicity_receipt": (
                atomicity_receipt.model_dump(mode="json") if atomicity_receipt is not None else None
            ),
            "spec_audit_errors": spec_audit_errors,
            "fallback_mode": True,
        }

    async def _run_pvq_check_invariants(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return await self._call_pvq_via_daemon_or_fallback(
            "/v1/pvq/check-invariants",
            arguments,
            self._fallback_pvq_check_invariants,
        )

    async def _fallback_pvq_triage_trace(self, arguments: dict[str, Any]) -> dict[str, Any]:
        triad_res: TriadCheckResult | None = None
        if arguments.get("triad_result") is not None:
            triad_res = TriadCheckResult.model_validate(arguments["triad_result"])
        else:
            state_graph = arguments.get("state_graph")
            ce_trace = arguments.get("counterexample_trace")
            if isinstance(state_graph, dict) or isinstance(ce_trace, list):
                sg = dict(state_graph) if isinstance(state_graph, dict) else {}
                ce = list(ce_trace) if isinstance(ce_trace, list) else []
                triad_res = TriadCheckResult(
                    spec_id=_coerce_optional_str(arguments.get("spec_id"), "spec_id") or "trace",
                    safety_passed=not bool(sg.get("failing") or ce),
                    non_vacuity_passed=True,
                    liveness_passed=True,
                    state_graph=sg,
                    counterexample_trace=ce,
                )

        healer_driver = ZeroDepDriver()
        healer = CounterexampleHealer(driver=healer_driver, tiers=TierModelConfig())
        failure_reason = _coerce_optional_str(arguments.get("failure_reason"), "failure_reason") or ""
        ws_root = _coerce_optional_str(arguments.get("workspace_root"), "workspace_root") or "."
        cloud_egress = _coerce_bool(
            arguments.get("cloud_egress_allowed"), "cloud_egress_allowed", False
        )

        cause, conf = await healer.classify_counterexample(
            triad_res,
            failure_reason=failure_reason,
            code_snippet=_coerce_optional_str(arguments.get("code_snippet"), "code_snippet") or "",
            spec_text=_coerce_optional_str(arguments.get("spec_text"), "spec_text") or "",
            cloud_egress_allowed=cloud_egress,
        )
        decision = healer.decide_healing_action(
            cause,
            strike_count=_coerce_int(arguments.get("strike_count"), "strike_count", 0),
            confidence=conf,
            workspace_root=ws_root,
            spec_path=_coerce_optional_str(arguments.get("spec_path"), "spec_path"),
            proposed_spec_text=_coerce_optional_str(
                arguments.get("proposed_spec_text"), "proposed_spec_text"
            ),
            violated_path=_coerce_optional_str(arguments.get("violated_path"), "violated_path"),
        )

        mermaid_str: str | None = None
        if triad_res is not None:
            raw_dtype = _coerce_optional_str(arguments.get("diagram_type"), "diagram_type") or "flowchart"
            dtype: Literal["stateDiagram-v2", "flowchart"] = (
                "stateDiagram-v2" if raw_dtype == "stateDiagram-v2" else "flowchart"
            )
            mermaid_str = render_mermaid_statechart(triad_res, diagram_type=dtype)

        triage_payload: dict[str, Any] | None = None
        if (
            _coerce_bool(arguments.get("run_triage"), "run_triage", False)
            or arguments.get("old_function_hashes") is not None
            or arguments.get("new_function_hashes") is not None
        ):
            triage_engine = PvqTriageEngine(
                driver=healer_driver,
                workspace_root=ws_root,
                cloud_egress_allowed=cloud_egress,
            )
            triage_decision = await triage_engine.triage(
                old_function_hashes=arguments.get("old_function_hashes"),
                new_function_hashes=arguments.get("new_function_hashes"),
                old_yield_counts=arguments.get("old_yield_counts"),
                new_yield_counts=arguments.get("new_yield_counts"),
                query_text=(
                    _coerce_optional_str(arguments.get("query_text"), "query_text")
                    or failure_reason
                ),
                diff_text=_coerce_optional_str(arguments.get("diff_text"), "diff_text") or "",
            )
            triage_payload = triage_decision.model_dump(mode="json")

        return {
            "root_cause": cause.value,
            "confidence": conf,
            "healing_decision": decision.model_dump(mode="json"),
            "mermaid": mermaid_str,
            "triage": triage_payload,
            "fallback_mode": True,
        }

    async def _run_pvq_triage_trace(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return await self._call_pvq_via_daemon_or_fallback(
            "/v1/pvq/triage-trace",
            arguments,
            self._fallback_pvq_triage_trace,
        )

    async def _fallback_context_slice(self, arguments: dict[str, Any]) -> dict[str, Any]:
        query = _coerce_optional_str(arguments.get("query"), "query")
        if not query or not query.strip():
            raise ValueError("Field 'query' must be a non-empty string.")

        ws_root = _coerce_optional_str(arguments.get("workspace_root"), "workspace_root") or "."
        token_budget = _coerce_int(arguments.get("token_budget"), "token_budget", 2000)
        max_candidates = min(32, max(1, _coerce_int(arguments.get("max_candidates"), "max_candidates", 32)))

        indexer, fts_store, state_graph, slicer = self._get_fallback_index_suite(ws_root)
        ws_path = Path(os.path.realpath(os.path.expanduser(ws_root)))
        if ws_path.is_dir():
            gists = await asyncio.to_thread(indexer.index_workspace, incremental=True)
            if gists:
                await asyncio.to_thread(fts_store.upsert_gists, gists)
                await asyncio.to_thread(state_graph.sync_import_edges, indexer.workspace_hash, gists)

        bundle = await asyncio.to_thread(
            slicer.slice,
            query.strip(),
            indexer.workspace_hash,
            workspace_root=str(ws_path),
            token_budget=token_budget,
            max_candidates=max_candidates,
        )
        rendered_text = render_slice(bundle)
        return {
            "bundle": bundle.model_dump(mode="json"),
            "rendered_text": rendered_text,
            "cloud_egress_allowed": bundle.cloud_egress_allowed,
            "fallback_mode": True,
        }

    async def _run_context_slice(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return await self._call_pvq_via_daemon_or_fallback(
            "/v1/index/slice",
            arguments,
            self._fallback_context_slice,
        )

    async def _fallback_state_facts(self, arguments: dict[str, Any]) -> dict[str, Any]:
        action_raw = _coerce_optional_str(arguments.get("action"), "action") or "query"
        action = action_raw.strip().lower()
        ws_root = _coerce_optional_str(arguments.get("workspace_root"), "workspace_root") or "."
        indexer, _, state_graph, _ = self._get_fallback_index_suite(ws_root)
        ws_hash = indexer.workspace_hash

        if action == "query":
            subject_key = _coerce_optional_str(arguments.get("subject_key"), "subject_key")
            predicate = _coerce_optional_str(arguments.get("predicate"), "predicate")
            include_untrusted = _coerce_bool(arguments.get("include_untrusted"), "include_untrusted", True)
            facts = await asyncio.to_thread(
                state_graph.query_active_facts,
                ws_hash,
                subject_key=subject_key,
                predicate=predicate,
                include_untrusted=include_untrusted,
            )
            cloud_egress = check_facts_air_gap(facts, workspace_root=ws_root)
            verified_facts = [f for f in facts if f.trust_tier != TrustTier.TIER3_UNTRUSTED_DATA]
            untrusted_facts = [f for f in facts if f.trust_tier == TrustTier.TIER3_UNTRUSTED_DATA]
            return {
                "status": "ok",
                "action": "query",
                "facts": [f.model_dump(mode="json") for f in facts],
                "verified_text": format_verified_facts(verified_facts),
                "untrusted_data_block": format_untrusted_facts(untrusted_facts) if untrusted_facts else "",
                "cloud_egress_allowed": cloud_egress,
                "fallback_mode": True,
            }

        if action == "upsert":
            subject_key = _coerce_optional_str(arguments.get("subject_key"), "subject_key")
            predicate = _coerce_optional_str(arguments.get("predicate"), "predicate")
            fact_text = _coerce_optional_str(arguments.get("fact_text"), "fact_text")
            if not subject_key or not predicate or fact_text is None:
                raise ValueError("Fields 'subject_key', 'predicate', and 'fact_text' are required for action='upsert'.")

            source_type = _coerce_optional_str(arguments.get("source_type"), "source_type") or "user"
            writer_id = _coerce_optional_str(arguments.get("writer_id"), "writer_id") or "session"
            raw_tier = _coerce_optional_str(arguments.get("trust_tier"), "trust_tier")
            trust_tier = TrustTier(raw_tier.strip().lower()) if raw_tier else TrustTier.TIER2_INTERNAL
            reviewed = _coerce_bool(arguments.get("reviewed"), "reviewed", False)

            ttl_sec = arguments.get("ttl_seconds")
            ttl_seconds = float(ttl_sec) if ttl_sec is not None else None

            raw_meta = arguments.get("metadata")
            metadata = dict(raw_meta) if isinstance(raw_meta, dict) else None

            try:
                fact = await asyncio.to_thread(
                    state_graph.upsert_fact,
                    ws_hash,
                    subject_key,
                    predicate,
                    fact_text,
                    source_type=source_type,
                    writer_id=writer_id,
                    trust_tier=trust_tier,
                    reviewed=reviewed,
                    ttl_seconds=ttl_seconds,
                    metadata=metadata,
                )
                cloud_egress = check_facts_air_gap([fact], workspace_root=ws_root)
                return {
                    "status": "ok",
                    "action": "upsert",
                    "fact": fact.model_dump(mode="json"),
                    "cloud_egress_allowed": cloud_egress,
                    "fallback_mode": True,
                }
            except PoisonRejectionError as exc:
                return {
                    "status": "rejected",
                    "action": "upsert",
                    "cloud_egress_allowed": False,
                    "violation_receipt": exc.receipt.model_dump(mode="json"),
                    "error": str(exc),
                    "fallback_mode": True,
                }

        if action == "retract":
            subject_key = _coerce_optional_str(arguments.get("subject_key"), "subject_key")
            if not subject_key:
                raise ValueError("Field 'subject_key' is required for action='retract'.")
            predicate = _coerce_optional_str(arguments.get("predicate"), "predicate")
            fact_id = _coerce_optional_str(arguments.get("fact_id"), "fact_id")
            retracted = await asyncio.to_thread(
                state_graph.retract_fact,
                ws_hash,
                subject_key,
                predicate=predicate,
                fact_id=fact_id,
            )
            return {
                "status": "ok",
                "action": "retract",
                "retracted_count": retracted,
                "cloud_egress_allowed": True,
                "fallback_mode": True,
            }

        if action == "as_of":
            raw_as_of = arguments.get("as_of_ns")
            if raw_as_of is None:
                raise ValueError("Field 'as_of_ns' is required for action='as_of'.")
            as_of_ns = int(raw_as_of)
            subject_key = _coerce_optional_str(arguments.get("subject_key"), "subject_key")
            predicate = _coerce_optional_str(arguments.get("predicate"), "predicate")
            facts = await asyncio.to_thread(
                state_graph.query_facts_as_of,
                ws_hash,
                as_of_ns=as_of_ns,
                subject_key=subject_key,
                predicate=predicate,
            )
            cloud_egress = check_facts_air_gap(facts, workspace_root=ws_root)
            verified_facts = [f for f in facts if f.trust_tier != TrustTier.TIER3_UNTRUSTED_DATA]
            untrusted_facts = [f for f in facts if f.trust_tier == TrustTier.TIER3_UNTRUSTED_DATA]
            return {
                "status": "ok",
                "action": "as_of",
                "facts": [f.model_dump(mode="json") for f in facts],
                "verified_text": format_verified_facts(verified_facts),
                "untrusted_data_block": format_untrusted_facts(untrusted_facts) if untrusted_facts else "",
                "cloud_egress_allowed": cloud_egress,
                "fallback_mode": True,
            }

        raise ValueError(f"Unknown action {action!r} for quadgate_state_facts.")

    async def _run_state_facts(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return await self._call_pvq_via_daemon_or_fallback(
            "/v1/index/facts",
            arguments,
            self._fallback_state_facts,
        )

    async def _fallback_index_maintain(self, arguments: dict[str, Any]) -> dict[str, Any]:
        action_raw = _coerce_optional_str(arguments.get("action"), "action") or "status"
        action = action_raw.strip().lower()
        ws_root = _coerce_optional_str(arguments.get("workspace_root"), "workspace_root")
        ttl_days_override = (
            _coerce_int(arguments.get("ttl_days_override"), "ttl_days_override", 0)
            if arguments.get("ttl_days_override") is not None
            else None
        )
        raw_trigram = _coerce_optional_str(arguments.get("trigram_mode"), "trigram_mode")
        trigram_mode = TrigramMode(raw_trigram.strip().lower()) if raw_trigram else None
        pinned = (
            _coerce_bool(arguments.get("pinned"), "pinned")
            if arguments.get("pinned") is not None
            else None
        )
        evict_ttl = _coerce_bool(arguments.get("evict_ttl"), "evict_ttl", True)

        ws_target = ws_root or "."
        indexer, fts_store, _, _ = self._get_fallback_index_suite(ws_target)
        ws_hash = indexer.workspace_hash

        if ws_root:
            if pinned is not None:
                await asyncio.to_thread(fts_store.set_workspace_pinned, ws_hash, pinned)
            if trigram_mode is not None:
                await asyncio.to_thread(fts_store.set_workspace_trigram_mode, ws_hash, trigram_mode)

        if action == "status":
            report = await asyncio.to_thread(fts_store.get_storage_stats)
            return {
                "status": "ok",
                "action": "status",
                "report": report.model_dump(mode="json"),
                "fallback_mode": True,
            }

        if action == "compact":
            report = await asyncio.to_thread(
                fts_store.compact,
                evict_ttl=evict_ttl,
                trigram_mode=trigram_mode,
            )
            return {
                "status": "ok",
                "action": "compact",
                "report": report.model_dump(mode="json"),
                "fallback_mode": True,
            }

        if action == "evict":
            evicted = await asyncio.to_thread(
                fts_store.evict_expired,
                ttl_days_override=ttl_days_override,
            )
            report = await asyncio.to_thread(fts_store.get_storage_stats)
            return {
                "status": "ok",
                "action": "evict",
                "evicted": evicted,
                "report": report.model_dump(mode="json"),
                "fallback_mode": True,
            }

        raise ValueError(f"Unknown action {action!r} for quadgate_index_maintain.")

    async def _run_index_maintain(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return await self._call_pvq_via_daemon_or_fallback(
            "/v1/index/maintain",
            arguments,
            self._fallback_index_maintain,
        )

    @staticmethod
    def _rpc_result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    @staticmethod
    def _rpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": code, "message": message},
        }

    async def handle_rpc_request(self, request: dict[str, Any]) -> dict[str, Any] | None:
        """Process a single JSON-RPC 2.0 MCP request dict."""
        if not isinstance(request, dict):
            return self._rpc_error(None, -32600, "Invalid Request: expected JSON object.")

        has_id = "id" in request
        req_id = request.get("id")

        if "jsonrpc" in request and request["jsonrpc"] != "2.0":
            return self._rpc_error(
                req_id if has_id else None,
                -32600,
                "Invalid Request: 'jsonrpc' must be '2.0'.",
            )

        method = request.get("method")
        if not isinstance(method, str) or not method:
            if not has_id:
                return None
            return self._rpc_error(req_id, -32600, "Invalid Request: 'method' must be a string.")

        if method == "notifications/initialized" or not has_id:
            return None

        if method == "initialize":
            return self._rpc_result(
                req_id,
                {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": {
                        "name": MCP_SERVER_NAME,
                        "version": MCP_SERVER_VERSION,
                    },
                },
            )

        if method == "ping":
            return self._rpc_result(req_id, {})

        if method == "tools/list":
            return self._rpc_result(req_id, {"tools": copy.deepcopy(self.TOOLS)})

        if method == "tools/call":
            params = request.get("params")
            if not isinstance(params, dict):
                return self._rpc_error(
                    req_id,
                    -32602,
                    "Invalid params: 'params' must be an object.",
                )

            tool_name = params.get("name")
            if not isinstance(tool_name, str) or tool_name not in _TOOL_NAMES:
                return self._rpc_error(
                    req_id,
                    -32602,
                    f"Invalid params: unknown tool {tool_name!r}.",
                )

            raw_args = params.get("arguments")
            if raw_args is None:
                arguments: dict[str, Any] = {}
            elif isinstance(raw_args, dict):
                arguments = raw_args
            else:
                return self._rpc_error(
                    req_id,
                    -32602,
                    "Invalid params: 'arguments' must be a JSON object.",
                )

            try:
                if tool_name == "quadgate_context_sieve":
                    result = await self._run_context_sieve(arguments)
                elif tool_name == "quadgate_verify_mutation":
                    result = await self._run_verify_mutation(arguments)
                elif tool_name == "quadgate_audit_completion":
                    result = await self._run_audit_completion(arguments)
                elif tool_name == "pvq_solve":
                    result = await self._run_pvq_solve(arguments)
                elif tool_name == "pvq_check_invariants":
                    result = await self._run_pvq_check_invariants(arguments)
                elif tool_name == "pvq_triage_trace":
                    result = await self._run_pvq_triage_trace(arguments)
                elif tool_name == "quadgate_context_slice":
                    result = await self._run_context_slice(arguments)
                elif tool_name == "quadgate_state_facts":
                    result = await self._run_state_facts(arguments)
                elif tool_name == "quadgate_index_maintain":
                    result = await self._run_index_maintain(arguments)
                else:
                    return self._rpc_error(
                        req_id,
                        -32602,
                        f"Invalid params: unknown tool {tool_name!r}.",
                    )
            except (ValueError, TypeError, ValidationError) as exc:
                return self._rpc_error(req_id, -32602, f"Invalid params: {exc}")
            except Exception as exc:  # noqa: BLE001
                return self._rpc_result(
                    req_id,
                    {
                        "content": [{"type": "text", "text": json.dumps({"error": str(exc)})}],
                        "isError": True,
                    },
                )

            return self._rpc_result(
                req_id,
                {
                    "content": [{"type": "text", "text": json.dumps(result)}],
                    "isError": False,
                },
            )

        return self._rpc_error(req_id, -32601, f"Method not found: {method}")

    async def serve_stdio(
        self,
        stdin: TextIO | None = None,
        stdout: TextIO | None = None,
    ) -> int:
        """Run newline-delimited JSON-RPC 2.0 MCP loop over stdio until EOF."""
        in_stream = sys.stdin if stdin is None else stdin
        out_stream = sys.stdout if stdout is None else stdout
        is_memory_stream = isinstance(in_stream, io.StringIO)

        while True:
            if is_memory_stream:
                line = in_stream.readline()
            else:
                line = await asyncio.to_thread(in_stream.readline)

            if line == "":
                break

            stripped = line.strip()
            if not stripped:
                continue

            try:
                parsed = json.loads(stripped)
            except json.JSONDecodeError as exc:
                err_resp = self._rpc_error(None, -32700, f"Parse error: {exc}")
                out_stream.write(json.dumps(err_resp, separators=(",", ":")) + "\n")
                out_stream.flush()
                continue

            response = await self.handle_rpc_request(parsed)
            if response is not None:
                out_stream.write(json.dumps(response, separators=(",", ":")) + "\n")
                out_stream.flush()

        return 0

    def run_stdio(
        self,
        stdin: TextIO | None = None,
        stdout: TextIO | None = None,
    ) -> int:
        """Synchronous convenience wrapper running `serve_stdio`."""
        return asyncio.run(self.serve_stdio(stdin=stdin, stdout=stdout))


__all__ = [
    "MCP_PROTOCOL_VERSION",
    "MCP_SERVER_NAME",
    "MCP_SERVER_VERSION",
    "TOOLS",
    "DaemonAuthError",
    "DaemonProtocolError",
    "DaemonUnavailableError",
    "McpBridgeAdapter",
    "resolve_daemon_token",
    "resolve_daemon_url",
]
