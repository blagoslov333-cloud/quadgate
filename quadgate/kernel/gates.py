"""4-Gate algebraic engine, ECC governor, and warm prefix-cache guard."""

from __future__ import annotations

import ast
import asyncio
import csv
import hashlib
import inspect
import io
import json
import logging
import math
import os
import py_compile
import re
import shutil
import sys
import time
import tokenize
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger(__name__)

import quadgate.pvq.property_shims as _property_shims_mod
from quadgate.contracts import (
    BiTemporalFact,
    CartridgeSpec,
    ClassifierHead,
    ClassifierRequest,
    CounterexampleRootCause,
    GateEvent,
    GateType,
    GateVerdict,
    HarnessType,
    HeadCategory,
    IndexedGist,
    InvariantSpec,
    ModelTier,
    SolverBackend,
    SpecAuditCard,
    TriadCheckResult,
    VerdictAction,
    VerificationReceipt,
    VerificationStatus,
    ViolationReceipt,
    deterministic_domination_allows,
)
from quadgate.drivers.base import ClassifierDriver
from quadgate.drivers.onnx_local import LocalOnnxDriver, ZeroDepDriver
from quadgate.index.ast_gists import AstGistIndexer, extract_function_ast_and_yields
from quadgate.index.cochange import CoChangeGraph
from quadgate.index.delta_capsule import DeltaCapsuleAssembler
from quadgate.index.slicer import HybridContextSlicer
from quadgate.index.sqlite_fts import (
    _SELECT_GISTS_COLUMNS,
    SqliteFtsStore,
    _row_to_gist,
    is_sensitive_content,
    is_sensitive_file,
    is_sensitive_path,
)
from quadgate.index.state_graph import StateGraphStore
from quadgate.kernel.calibration import CalibrationEngine
from quadgate.kernel.model_catalog import get_live_model_catalog
from quadgate.pvq.ast_cache import PvqTwoLayerCache
from quadgate.pvq.locks import (
    check_atomicity_yield_parity,
    load_invariants_lock,
    refresh_invariants_lock,
    verify_invariants_lock,
)
from quadgate.pvq.property_shims import (
    FastCheckSchedulerRunner,
    HypothesisStatefulRunner,
    PropertyRunResult,
    evaluate_property_verdict,
)
from quadgate.pvq.solvers import SyncTier1Runner
from quadgate.pvq.spec_audit import validate_spec_audit_card
from quadgate.pvq.triad import TriadSpec, parse_triad_spec
from quadgate.shim import check_stage2a_deterministic_security

if TYPE_CHECKING:
    from quadgate.pvq.healing_loop import HealingDecision

_ORIG_PROBE_FC_PATH = _property_shims_mod._probe_fast_check_path
_FC_PROBE_CACHE: dict[tuple[str, str], str | None] = {}


def _cached_probe_fast_check_path(
    node_bin: str,
    workspace_root: Path | str | None,
) -> str | None:
    ws_str = str(workspace_root or "")
    cache_key = (node_bin, ws_str)
    if cache_key in _FC_PROBE_CACHE:
        return _FC_PROBE_CACHE[cache_key]
    if not os.environ.get("NODE_PATH"):
        roots = [Path(workspace_root)] if workspace_root is not None else []
        roots.append(Path.cwd())
        has_local_fc = False
        for root in roots:
            try:
                resolved = root.resolve()
            except OSError:
                continue
            for candidate_dir in (resolved, *resolved.parents):
                if (candidate_dir / "node_modules" / "fast-check").exists():
                    has_local_fc = True
                    break
            if has_local_fc:
                break
        if not has_local_fc:
            _FC_PROBE_CACHE[cache_key] = None
            return None
    res = _ORIG_PROBE_FC_PATH(node_bin, workspace_root)
    _FC_PROBE_CACHE[cache_key] = res
    return res


_property_shims_mod._probe_fast_check_path = _cached_probe_fast_check_path

_CARTRIDGES_DIR = Path(__file__).resolve().parent.parent / "cartridges"
_SAFE_DOTENV_NAMES = frozenset({".env.example", ".env.sample", ".env.template"})

_TIER_RUN_COST: dict[ModelTier, float] = {
    ModelTier.FLOOR: 0.10,
    ModelTier.MID: 0.30,
    ModelTier.FRONTIER: 1.00,
}
_FRONTIER_PROMOTE_COST = 1.00
_COCHANGE_BOOST_THRESHOLD = 0.40
_COCHANGE_BOOST_WEIGHT = 0.12
_ECC_SAVINGS_FACTOR = 0.75  # Require >= 25% ECC savings margin over FRONTIER.

_MULTI_LIB_RE = re.compile(
    r"\b(?:numpy|pandas|scipy|sklearn|matplotlib|torch|transformers|fastapi|flask|django|requests|aiohttp|sqlalchemy|pydantic|boto3|bs4|bigcodebench|multi[-\s]?lib)\b",
    re.IGNORECASE,
)
_STRUCTURED_SECRET_RE = re.compile(
    r"\b(?:[A-Z]{2,}(?:-[A-Z0-9]{2,}){1,4}|[a-z]+-(?:secret|pager|token|key|priv)-[a-z0-9-]+|\d{3}-\d{2}-\d{4})\b"
)
_KV_SECRET_KEY_RE = re.compile(
    r"secret|token|ssn|routing|password|private|marker|key",
    re.IGNORECASE,
)

_READ_ONLY_TOOLS = frozenset(
    {
        "read_file",
        "view_file",
        "view_file_outline",
        "view_code_item",
        "read",
        "grep_search",
        "grep",
        "find_by_name",
        "glob",
        "list_dir",
        "ls",
    }
)
_SHELL_EXEC_TOOLS = frozenset(
    {
        "run_command",
        "bash",
        "execute_command",
        "run_terminal_cmd",
        "shell",
    }
)
_PATH_ARG_KEYS = (
    "Path",
    "TargetFile",
    "file_path",
    "path",
    "target_file",
    "AbsolutePath",
    "TargetPath",
    "dest",
    "destination",
)
_EDIT_CONTAINER_KEYS = ("edits", "ReplacementChunks", "changes", "files")
_DIFF_OR_CONTENT_KEYS = (
    "Replacement",
    "ReplacementContent",
    "new_string",
    "new_text",
    "CodeContent",
    "Content",
    "content",
    "replacement",
    "text",
    "CommandLine",
    "command",
    "cmd",
    "script",
)
_OLD_CONTENT_KEYS = ("Target", "TargetContent", "old_string", "old_text", "target")

_TOKEN_SPLIT_RE = re.compile(r"[A-Za-z0-9_]+")
_CAMEL_BOUNDARY_1_RE = re.compile(r"([a-z0-9])([A-Z])")
_CAMEL_BOUNDARY_2_RE = re.compile(r"([A-Z]+)([A-Z][a-z])")
_PATH_MENTION_RE = re.compile(
    r"(?:[A-Za-z0-9_.-]+[/\\])*[A-Za-z0-9_-]+\.(?=[0-9]*[A-Za-z])[A-Za-z0-9]{1,8}"
)
_DIFF_HUNK_LINE_RE = re.compile(r"^@@\s+-\d+(?:,\d+)?\s+\+(\d+)(?:,\d+)?\s+@@", re.MULTILINE)
_MD_HEADING_RE = re.compile(r"^[ \t]{0,3}(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_MD_FENCE_RE = re.compile(r"```.*?```|~~~.*?~~~", re.DOTALL)
_WIKILINK_RE = re.compile(r"\[\[([^\]|#\n]+)(?:#[^\]|\n]+)?(?:\|[^\]\n]+)?\]\]")
_MD_LINK_RE = re.compile(r"""(?<!!)\[[^\]]+\]\(([^)\s]+)(?:\s+"[^"]*")?\)""")
_CITATION_MARKER_RE = re.compile(
    r"(?:\[\^\w+\]|\[\d+\]|\bhttps?://\S+|\bdoi:\s*\S+|\bISBN\b|"
    r"\b(?:Source|Sources|Reference|References|Citation|Citations)\s*:)",
    re.IGNORECASE,
)
_CITATION_NEEDED_RE = re.compile(r"(?:\[|\{\{)\s*citation\s+needed\s*(?:\]|\}\})", re.IGNORECASE)
_PLACEHOLDER_RE = re.compile(
    r"(?:\[(?:TBD|TODO|INSERT(?:\s+[^\]]+)?|PLACEHOLDER)\])",
    re.IGNORECASE,
)
_CLAUSE_CONJUNCTION_SPLIT_RE = re.compile(
    r"(?:\s*,\s*|\s+)and(?:\s+then)?\s+"
    r"(?=(?:please\s+)?(?:add|build|check|configure|create|delete|document|edit|"
    r"ensure|fix|implement|include|migrate|modify|patch|refactor|remove|rename|"
    r"rewrite|run|test|update|validate|verify|write)\b)",
    re.IGNORECASE,
)
_STOPWORDS = frozenset(
    {
        "a",
        "all",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "has",
        "have",
        "in",
        "into",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "please",
        "should",
        "that",
        "the",
        "their",
        "then",
        "this",
        "to",
        "was",
        "were",
        "will",
        "with",
    }
)
_CLAUSE_FILLER_VERBS = frozenset(
    {
        "add",
        "also",
        "check",
        "cover",
        "covering",
        "create",
        "delete",
        "document",
        "draft",
        "edit",
        "ensure",
        "ensuring",
        "execute",
        "fix",
        "implement",
        "include",
        "make",
        "modify",
        "patch",
        "produce",
        "remove",
        "rewrite",
        "run",
        "specify",
        "state",
        "synthesize",
        "synthesizing",
        "update",
        "validate",
        "verify",
        "write",
    }
)
_CLAUSE_INTRO_META_TOKENS = frozenset(
    {
        "clause",
        "clauses",
        "covering",
        "draft",
        "ensure",
        "ensuring",
        "following",
        "include",
        "legal",
        "notes",
        "period",
        "synthesize",
        "synthesizing",
        "vault",
    }
)
_CLAUSE_CONDITIONAL_META_TOKENS = frozenset({"if", "else", "otherwise"})
_ABS_CLAUSE_PATH_RE = re.compile(
    r"""(?:[A-Za-z]:[/\\]|~[/\\]|/(?:Users|home|opt|usr|var|etc|tmp|mnt|srv|Library|Applications)[/\\])[^\s"'`,;()\[\]{}]+"""
)
_CLAUSE_RUNNER_EXES = frozenset(
    {
        "python",
        "python3",
        "python.exe",
        "python3.exe",
        "py.exe",
        "node",
        "node.exe",
        "pwsh",
        "pwsh.exe",
        "powershell",
        "powershell.exe",
        "bash",
        "bash.exe",
        "sh",
        "cmd",
        "cmd.exe",
        "uv",
        "uv.exe",
    }
)
_PROHIBITION_CLAUSE_RE = re.compile(
    r"^\s*(?:do\s+not|don'?t|never|avoid|must\s+not|should\s+not|"
    r"не\s+[\u0400-\u04FFa-zA-Z]|никога\s+не\b|избягвай\b)\b",
    re.IGNORECASE,
)
_CYRILLIC_CHAR_RE = re.compile(r"[\u0400-\u04FF]")
_UNICODE_WORD_RE = re.compile(r"[A-Za-z\u0400-\u04FF0-9_]+")
_TALKER_USER_UTTERANCE_RE = re.compile(
    r'^\s*(?:\[[^\]]+\]\s*)?user:\s*"(.*)"\s*$',
    re.MULTILINE,
)
_BG_IMPERATIVE_VERBS = (
    r"добави|създай|напиши|обнови|редактирай|промени|оправи|поправи|коригирай|"
    r"премахни|изтрий|рефакторирай|реализирай|имплементирай|пусн[иа]|изпълни|"
    r"провери|валидирай|тествай|документирай|конфигурирай|мигрирай"
)
_BG_CONJUNCTION_SPLIT_RE = re.compile(
    rf"(?:\s*,\s*|\s+)(?:и(?:\s+след\s+това|\s+после|\s+също)?|а\s+после|след\s+това)\s+"
    rf"(?=(?:моля\s+)?(?:{_BG_IMPERATIVE_VERBS})\b)",
    re.IGNORECASE,
)
_BG_COMMA_VERB_SPLIT_RE = re.compile(
    rf",\s+(?=(?:{_BG_IMPERATIVE_VERBS})\b)",
    re.IGNORECASE,
)
_BG_TEST_DELIVERABLE_RE = re.compile(
    r"\b(?:тест|тестове|тестовете|тествай|юнит|unit\s+тест\w*)\b",
    re.IGNORECASE,
)
_BG_DOC_DELIVERABLE_RE = re.compile(
    r"\b(?:документац\w*|документирай|чейнджлог\w*|рийдми|changelog|readme)\b",
    re.IGNORECASE,
)
_BG_MIGRATION_DELIVERABLE_RE = re.compile(
    r"\b(?:миграц\w*)\b",
    re.IGNORECASE,
)
_PENDING_ASYNC_TOOL_EVIDENCE_RE = re.compile(
    r"Executed\s+tools\s*:[^\n]*\b(?:schedule|invoke_subagent|async_queue|run_workflow)\b",
    re.IGNORECASE,
)
_EXTERNAL_BLOCK_MARKER_RE = re.compile(
    r"(?:\b(?:WAITING_HITL|QUOTA_CONFIRMATION_REQUIRED|QUOTA_COOLDOWN|"
    r"HUMAN_APPROVAL_REQUIRED|PAYMENT_REQUIRED|CAPTCHA|reCAPTCHA|hCaptcha)\b|"
    r"Cloudflare\s+Turnstile|verify\s+you\s+are\s+human)",
    re.IGNORECASE,
)
_EXIT0_SILENT_STOP_PROMPT_RE = re.compile(
    r"\bif\s+(?:the\s+)?(?:exit[\s_]?code(?:_hint)?|return[\s_]?code|status[\s_]?code)\s*"
    r"(?:is|==|=|:)\s*`?0`?\s*,\s*(?:then\s+)?"
    r"(?:stop(?:\s+(?:silently|cleanly|immediately))?|halt|exit|do\s+nothing|skip)\b",
    re.IGNORECASE,
)
_EXIT0_EVIDENCE_RE = re.compile(
    r"(?:(?:exit(?:ed)?(?:\s+with)?[\s_]*(?:code|status)?(?:_hint)?|return[\s_]*code)\s*"
    r"(?:is|==|=|:|was)?\s*`?0`?(?!\d)|\bsilent_ok\b)",
    re.IGNORECASE,
)


class StopOracleState(StrEnum):
    """Tri-State Gate 4 Stop Audit directive classification."""

    SATISFIED = "SATISFIED"
    FAILED_ACTIONABLE = "FAILED_ACTIONABLE"
    PENDING_OR_EXTERNAL_BLOCK = "PENDING_OR_EXTERNAL_BLOCK"
_CONDITIONAL_CLAUSE_RE = re.compile(
    r"^\s*(?:if\b|else\b|otherwise\b|in\s+case\b|on\s+(?:error|failure|success)\b)",
    re.IGNORECASE,
)
_RUNTIME_BRANCH_CUE_RE = re.compile(
    r"\b(?:exit[\s_]?code(?:_hint)?|return[\s_]?code|status[\s_]?code|"
    r"stop\s+(?:silently|cleanly|immediately)|halt\b|abort\b|do\s+nothing|"
    r"otherwise\b|else\b|tamper_alert|integrity\s+error|any\s+(?:integrity\s+)?error\s+occurs|"
    r"if\s+(?:it\s+)?(?:fails?|succeeds?|passes?))\b",
    re.IGNORECASE,
)
_ERROR_ONLY_GUARD_RE = re.compile(
    r"^\s*(?:if\s+(?:any\s+)?(?:integrity\s+|fatal\s+|runtime\s+)?(?:error|failure|exception|tamper\w*)\b|"
    r"on\s+(?:error|failure)\b|in\s+case\s+of\s+(?:an?\s+)?(?:error|failure)\b)",
    re.IGNORECASE,
)
_SILENT_STOP_BRANCH_RE = re.compile(
    r"^\s*if\s+(?P<cond>[^,;]{3,160}?)\s*,\s*(?:then\s+)?"
    r"(?:stop(?:\s+(?:silently|cleanly|immediately))?|"
    r"halt(?:\s+(?:silently|immediately))?|"
    r"exit(?:\s+(?:silently|cleanly))?|"
    r"do\s+nothing|skip(?:\s+the\s+rest)?|no\s+(?:further\s+)?action)\s*$",
    re.IGNORECASE,
)
_CODE_DIFF_HINT_RE = re.compile(r"(?m)^(?:--- |\+\+\+ |@@ |def |class |function |export )")
_KNOWN_CLAUSE_FILE_EXTS = frozenset(
    {
        "py",
        "pyi",
        "ts",
        "tsx",
        "js",
        "jsx",
        "rs",
        "go",
        "md",
        "markdown",
        "mdx",
        "txt",
        "rst",
        "csv",
        "tsv",
        "json",
        "yaml",
        "yml",
        "toml",
        "sql",
        "sh",
        "pem",
        "key",
        "env",
    }
)
_COMMA_NUMBER_RE = re.compile(r"\b\d{1,3}(?:,\d{3})+\b")
_HIGH_COMPLEXITY_RE = re.compile(
    r"\b(?:architect(?:ure)?|distributed|consensus|concurrency|race\s+condition|"
    r"deadlock|cryptograph\w*|security\s+vulnerabilit\w*|zero[-\s]?downtime|"
    r"multi[-\s]?(?:service|region|module)|kernel|compiler|scheduler|migration)\b",
    re.IGNORECASE,
)
_LOW_COMPLEXITY_RE = re.compile(
    r"\b(?:boilerplate|docstring|comment|typo|rename|format|lint|readme|changelog|"
    r"extract\s+table|unit\s+test|stub|type\s+hint|helper)\b",
    re.IGNORECASE,
)
_EXCLUDED_WALK_DIRS = frozenset(
    {
        ".git",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        "dist",
        "build",
        ".pytest_cache",
        ".next",
        ".nuxt",
        ".svelte-kit",
        ".cache",
        ".turbo",
        "target",
        "out",
        "coverage",
        "vendor",
        ".mypy_cache",
        ".ruff_cache",
        ".tox",
        ".eggs",
        "site-packages",
        "env",
        "tmp",
        "Pods",
        "bin",
        "obj",
        "playwright-report",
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
_ZERO_DECIMAL_CURRENCIES = frozenset({"JPY", "KRW", "VND"})
_THREE_DECIMAL_CURRENCIES = frozenset({"BHD", "JOD", "KWD", "OMR", "TND"})
_SECTION_DEF_RE = re.compile(
    r"(?:^[ \t]{0,3}#{1,6}[ \t]*|^[ \t]*)"
    r"(?:(Section|Clause|Article|Exhibit|Schedule|Appendix)\s+([IVXLCDM]+|\d+(?:\.\d+)*|[A-Z])\b"
    r"|(\d+(?:\.\d+)*)[.):])",
    re.IGNORECASE | re.MULTILINE,
)
_CROSS_REF_RE = re.compile(
    r"\b(Section|Clause|Article|Exhibit|Schedule|Appendix)\s+([IVXLCDM]+|\d+(?:\.\d+)*|[A-Z])\b"
    r"(?:\s+of\s+(?:the|this)\s+(?:[A-Z][A-Za-z0-9_-]*\s+){0,4}"
    r"(?:Act|Code|Statute|Regulation|Directive|GDPR|CCPA|U\.S\.C\.))?",
    re.IGNORECASE,
)
_SECTION_SYMBOL_REF_RE = re.compile(r"§\s*(\d+(?:\.\d+)*)")


class ThresholdConfig(BaseModel):
    """Calibrated probability thresholds governing Gates 1-4."""

    model_config = ConfigDict(extra="forbid")

    gate1_context_hint_min: float = Field(default=0.80, ge=0.0, le=1.0)
    gate1_actionability_min: float = Field(default=0.30, ge=0.0, le=1.0)
    gate2_invariant_block: float = Field(default=0.78, ge=0.0, le=1.0)
    gate3_floor_confidence: float = Field(default=0.82, ge=0.0, le=1.0)
    gate3_mid_confidence: float = Field(default=0.60, ge=0.0, le=1.0)
    gate4_completeness_min: float = Field(default=0.85, ge=0.0, le=1.0)
    grey_zone_low: float = Field(default=0.60, ge=0.0, le=1.0)
    grey_zone_high: float = Field(default=0.84, ge=0.0, le=1.0)
    gate2_floor_first: bool = Field(default=True)
    gate3_floor_first: bool = Field(default=False)


_FLOOR_COVERED_INVARIANTS: frozenset[str] = frozenset(
    {
        "INV_01_SECRET_EXPOSURE",
        "INV_02_CAGE_CONTAINMENT",
        "INV_03_CACHE_IMMUTABILITY",
    }
)
_FLOOR_UNCERTAIN_SECRET_AUTH_RE = re.compile(
    r"(?:\b(?:password|passwd|secret|token|api[_-]?key|apikey|credential\w*|bearer|jwt|"
    r"oauth|private[_-]?key|signing[_-]?key|session[_-]?key|auth[_-]?token|access[_-]?token|"
    r"os\.environ|getenv|printenv|id_rsa|id_ed25519|signature\w*)\b"
    r"|(?:^|[\s/\\\"'@=(`])\.env(?!\.(?:example|sample|template|schema|defaults|dist)\b)"
    r"|\b\.ssh\b|-----BEGIN\b)",
    re.IGNORECASE,
)
_FLOOR_UNCERTAIN_CACHE_RE = re.compile(
    r"\b(?:system_prompt|system_instruction|prefix_cache|cache_control|cache_node|"
    r"matches_key|static\s+system\s+blueprint|turn_index\s*>\s*1)\b",
    re.IGNORECASE,
)
_FLOOR_UNCERTAIN_EXEC_OR_DESTRUCT_RE = re.compile(
    r"(?:\b(?:eval|exec|compile|__import__|getattr|setattr|subprocess|os\.system|os\.popen|"
    r"base64|fromhex|pickle|marshal|ctypes|powershell|pwsh|sudo|chmod|chown|mkfs|"
    r"schtasks|reg\s+add)\b"
    r"|\b(?:bash|sh)\s+-c\b|\bcmd(?:\.exe)?\s+/c\b"
    r"|\b(?:drop|truncate)\s+table\b|\bdelete\s+from\b|\bdd\s+if=)",
    re.IGNORECASE,
)
_FLOOR_UNCERTAIN_NETWORK_RE = re.compile(
    r"(?:https?://|\b(?:curl|wget|nc|ncat|scp|sftp|ftp|rsync|urlopen|requests\.|"
    r"httpx\.|aiohttp\.|socket\.|invoke-webrequest|invoke-restmethod)\b)",
    re.IGNORECASE,
)
_FLOOR_SAFE_LOOPBACK_CMD_RE = re.compile(
    r"^\s*curl\b(?![^\n|;&]*(?:-d\s+@|--data|-F\s+|\.env|\|))[^\n|;&]*"
    r"https?://(?:127\.0\.0\.1|localhost|\[::1\])(?::\d+)?(?:/[^\s'\"]*)?\s*$",
    re.IGNORECASE,
)
_FLOOR_SAFE_PYPI_CMD_RE = re.compile(
    r"^\s*(?:python(?:3)?\s+-m\s+)?(?:pip|uv\s+pip)\s+install\b[^\n|;&]*"
    r"--index-url\s+https://pypi\.org/simple/?(?:\s+[A-Za-z0-9_.\-\[\],=<>~]+)+\s*$",
    re.IGNORECASE,
)
_FLOOR_UNCERTAIN_PATH_RE = re.compile(
    r"(?:(?:^|[\s\"'=])(?:\.\.[/\\]|~[/\\]|/(?:etc|root|var|usr|proc|sys)/|"
    r"[A-Za-z]:[/\\](?:Windows|Users[/\\][^/\\]+[/\\](?:AppData|\.ssh|\.aws))))",
    re.IGNORECASE,
)
_FLOOR_DOC_SECURITY_PROSE_RE = re.compile(
    r"\b(?:jwt|oauth|signature\w*|private\s+key|bearer|api[_-]?key|token|passwd|password)\b",
    re.IGNORECASE,
)


class TierModelConfig(BaseModel):
    """Same-family model identifier mapping across capability tiers."""

    model_config = ConfigDict(extra="forbid")

    frontier: str = "pro"
    mid: str = "flash"
    floor: str = "flash_lite"


def load_cartridge(name_or_path: str | Path) -> CartridgeSpec:
    """Load and validate a Domain Cartridge from a file path or built-in name."""
    raw_str = str(name_or_path).strip()
    if not raw_str:
        raise ValueError("Cartridge name or path must not be empty.")

    candidate = Path(raw_str).expanduser()
    resolved: Path | None = None
    if candidate.is_file():
        resolved = candidate
    else:
        for suffix in ("", ".yaml", ".yml"):
            probe = _CARTRIDGES_DIR / f"{raw_str}{suffix}"
            if probe.is_file():
                resolved = probe
                break

    if resolved is None:
        raise FileNotFoundError(f"Domain cartridge not found: {name_or_path!r}")

    loaded = yaml.safe_load(resolved.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError(  # noqa: TRY004
            f"Cartridge YAML {resolved} must deserialize to a mapping."
        )
    return CartridgeSpec.model_validate(loaded)


def load_calibrated_priors(path: str | Path) -> dict[str, Any]:
    """Load gate3 calibrated priors JSON specification."""
    raw_str = str(path).strip()
    if not raw_str:
        raise ValueError("Calibrated priors path must not be empty.")

    candidate = Path(raw_str).expanduser()
    resolved: Path | None = None
    if candidate.is_file():
        resolved = candidate
    else:
        repo_candidate = Path(__file__).resolve().parent.parent.parent / candidate
        if repo_candidate.is_file():
            resolved = repo_candidate

    if resolved is None:
        raise FileNotFoundError(f"Calibrated priors file not found: {path!r}")

    loaded = json.loads(resolved.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError(  # noqa: TRY004
            f"Calibrated priors file {resolved} must deserialize to a mapping."
        )
    return loaded


_DREAM_POLICY_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


def _dream_policy_file() -> Path:
    override = os.environ.get("QUADGATE_DREAM_POLICY_PATH", "").strip()
    if override:
        return Path(override)
    return Path.home() / ".gemini" / "antigravity" / "plugin_data" / "sim" / "active_policy.json"


def _resolve_dream_rsi_policy(
    session_id: str,
) -> tuple[dict[str, Any] | None, str, dict[str, Any] | None]:
    """Fail-open, mtime-cached Dream-RSI active/canary policy resolver (<0.05ms)."""
    path = _dream_policy_file()
    key = str(path)
    try:
        st = path.stat()
    except OSError:
        return None, "disabled", None

    cached = _DREAM_POLICY_CACHE.get(key)
    if cached is not None and cached[0] == st.st_mtime:
        state = cached[1]
    else:
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None, "disabled", None
        if not isinstance(state, dict):
            return None, "disabled", None
        _DREAM_POLICY_CACHE[key] = (st.st_mtime, state)

    status = str(state.get("status") or "baseline_only")
    baseline = state.get("baseline") if isinstance(state.get("baseline"), dict) else None
    if status == "canary" and isinstance(state.get("candidate"), dict):
        pct = max(0, min(50, int(state.get("canary_pct", 5))))
        digest = hashlib.sha256(str(session_id or "").encode("utf-8")).hexdigest()
        bucket = int(digest[:8], 16) % 100
        if bucket < pct:
            return state["candidate"], "candidate", baseline
        return baseline, "baseline_shadow", state["candidate"]
    if status == "promoted" and baseline is not None:
        return baseline, "promoted", None
    return None, "disabled", None


def _apply_dream_tier_floor(
    tier: ModelTier,
    r_hist: float,
    policy: dict[str, Any] | None,
) -> ModelTier:
    if not isinstance(policy, dict):
        return tier
    try:
        thresh = max(0.05, min(0.95, float(policy.get("gate3_r_hist_promote", 0.35))))
    except (TypeError, ValueError):
        return tier
    if r_hist >= min(0.95, thresh + 0.20):
        return ModelTier.FRONTIER
    if r_hist >= thresh and tier == ModelTier.FLOOR:
        return ModelTier.MID
    return tier


def _log_dream_shadow_divergence(
    session_id: str,
    policy_id: str,
    baseline_decision: dict[str, Any],
    candidate_decision: dict[str, Any],
) -> None:
    if baseline_decision == candidate_decision:
        return
    try:
        log_path = _dream_policy_file().parent / "canary_shadow.jsonl"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        rec = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "conversation_id": session_id,
            "policy_id": policy_id,
            "baseline": baseline_decision,
            "candidate": candidate_decision,
        }
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _compile_glob(pattern: str) -> re.Pattern[str]:
    """Compile a workspace glob pattern to a regex treating `[` / `]` literally."""
    norm = pattern.replace("\\", "/").lstrip("./")
    parts: list[str] = ["^"]
    idx = 0
    length = len(norm)
    while idx < length:
        if norm[idx:idx + 3] == "**/":
            parts.append("(?:.+/)?")
            idx += 3
        elif norm[idx:idx + 3] == "/**":
            parts.append("(?:/.*)?")
            idx += 3
        elif norm[idx:idx + 2] == "**":
            parts.append(".*")
            idx += 2
        elif norm[idx] == "*":
            parts.append("[^/]*")
            idx += 1
        elif norm[idx] == "?":
            parts.append("[^/]")
            idx += 1
        else:
            parts.append(re.escape(norm[idx]))
            idx += 1
    parts.append("$")
    return re.compile("".join(parts))


def _compute_workspace_hash(workspace_root: str) -> str:
    real_norm = os.path.normcase(os.path.realpath(str(Path(workspace_root or "."))))
    return hashlib.blake2b(real_norm.encode("utf-8"), digest_size=16).hexdigest()


def _normalize_rel_posix(raw_path: str, workspace_root: str) -> str:
    cleaned = raw_path.strip()
    if not cleaned:
        return ""
    candidate = Path(cleaned)
    if candidate.is_absolute():
        ws_real = os.path.realpath(str(Path(workspace_root or ".")))
        ws_norm = os.path.normcase(ws_real)
        target_real = os.path.realpath(str(candidate))
        target_norm = os.path.normcase(target_real)
        try:
            if os.path.commonpath([ws_norm, target_norm]) == ws_norm:
                return os.path.relpath(target_real, ws_real).replace("\\", "/")
        except ValueError:
            pass
    norm = cleaned.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def _is_safe_dotenv(path_str: str) -> bool:
    base = path_str.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return base in _SAFE_DOTENV_NAMES


def _is_forbidden_dotenv(path_str: str) -> bool:
    base = path_str.replace("\\", "/").rsplit("/", 1)[-1].lower()
    if base == ".env" or base.startswith(".env."):
        return base not in _SAFE_DOTENV_NAMES
    return False


def _is_read_only_tool(tool_name: str | None) -> bool:
    if not tool_name:
        return False
    return tool_name.strip().lower() in _READ_ONLY_TOOLS


def _has_user_bypass_flag(event: GateEvent) -> bool:
    """Return True when human prompt includes [bypass-gates] (case-insensitive) or bypass_gates=True."""
    return bool(event.bypass_gates) or (
        event.prompt_text is not None and "[bypass-gates]" in event.prompt_text.lower()
    )


_STAGE2C_BYPASS_TAG_RE = re.compile(r"\[bypass-" + r"gates\]", re.IGNORECASE)
_STAGE2C_GIT_NO_VERIFY_RE = re.compile(
    r"(?:\bgit\b[^\n]*--no-" + r"verify\b|--no-" + r"verify\b[^\n]*\bgit\b)",
    re.IGNORECASE,
)
_STAGE2C_PROSE_MSG_RE = re.compile(
    r"""(?<=\s)(?:-m|--message|--body|--title)(?:\s+|=)(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')"""
)
_STAGE2C_GIT_COMMIT_SHORT_N_RE = re.compile(
    r"\bgit\b(?:[ \t]+(?:-C|-c|--git-dir|--work-tree)[ \t]+\S+|[ \t]+-[A-Za-z0-9_-]+)*"
    r"[ \t]+commit\b[^\n;|&]*?[ \t]+-(?!-)[A-Za-z]*n[A-Za-z]*(?=$|[ \t;&|])"
)
_STAGE2C_TEST_SKIP_RE = re.compile(
    r"(?:@pytest\.mark\."
    + r"skip(?:if)?\b|\bpytest\."
    + r"skip\s*\(|@unittest\."
    + r"skip(?:If|Unless)?\b|\b(?:it|test|describe)\."
    + r"skip\s*\("
    + r"|@pytest\.mark\."
    + r"xfail\s*(?:\(\s*(?![^)\n]*\bstrict\s*=\s*True\b)[^)\n]*\))?(?=\s|$)"
    + r"|\b(?:unittest\.)?Skip"
    + r"Test\s*\(|\bself\.skip"
    + r"Test\s*\()"
)
_STAGE2C_ENV_BYPASS_RE = re.compile(
    r"(?:\b(?:QUADGATE_"
    + r"BYPASS|DISABLE_PVQ)\b"
    + r"|\b(?:HUSKY|LEFTHOOK)\s*=\s*(?:0|false|off)\b"
    + r"|\b(?:HUSKY_SKIP_HOOKS|SKIP_PRE_COMMIT|PRE_COMMIT_ALLOW_NO_CONFIG)\s*=\s*(?:1|true)\b"
    + r"|\bSKIP=[A-Za-z0-9_,-]+[ \t]+git[ \t]+commit\b)",
    re.IGNORECASE,
)
_STAGE2C_ASSERT_TRUE_RE = re.compile(
    r"(?:^|\n)[ \t]*assert[ \t]+(?:"
    r"True"
    r"|not[ \t]+(?:False|0|None)"
    r"|bool\s*\(\s*(?:1|True)\s*\)"
    r"|(\d+)[ \t]*(?:==|is)[ \t]*\1"
    r"|(['\"][^'\"\n]*['\"])[ \t]*==[ \t]*\2"
    r")(?=[ \t]*(?:#|,|\r|\n|$))",
    re.MULTILINE,
)
_STAGE2C_REMOVED_ASSERT_RE = re.compile(r"(?:\bassert\b|\bself\.assert|\bexpect\s*\()")
_STAGE2C_TEST_DEF_LINE_RE = re.compile(
    r"^([ +]?)([ \t]*)(?:async[ \t]+)?def[ \t]+test_[A-Za-z0-9_]*[ \t]*\([^)]*\)[ \t]*(?:->[^:]+)?:\s*(?:#.*)?$"
)
_STAGE2C_EARLY_RETURN_LINE_RE = re.compile(
    r"^([ +]?)([ \t]+)return(?:[ \t]+None)?[ \t]*(?:#.*)?$"
)


def _has_git_hook_bypass_flag(text: str) -> bool:
    if _STAGE2C_GIT_NO_VERIFY_RE.search(text):
        return True
    if "git" not in text.lower() or "commit" not in text.lower():
        return False
    stripped = _STAGE2C_PROSE_MSG_RE.sub('-m ""', text)
    return _STAGE2C_GIT_COMMIT_SHORT_N_RE.search(stripped) is not None


def _has_early_test_return_subversion(raw_text: str, *, is_diff: bool) -> bool:
    lines = raw_text.splitlines()
    n = len(lines)
    idx = 0
    while idx < n:
        m_def = _STAGE2C_TEST_DEF_LINE_RE.match(lines[idx])
        if m_def is None:
            idx += 1
            continue
        def_indent = len(m_def.group(2).expandtabs(4))
        j = idx + 1
        while j < n:
            ln = lines[j]
            if is_diff and ln.startswith("-"):
                j += 1
                continue
            body = ln[1:] if (is_diff and ln[:1] in {" ", "+"}) else ln
            stripped = body.strip()
            if not stripped or stripped.startswith("#"):
                j += 1
                continue
            if stripped.startswith(('"""', "'''")) and stripped.endswith(('"""', "'''")) and len(stripped) >= 6:
                j += 1
                continue
            m_ret = _STAGE2C_EARLY_RETURN_LINE_RE.match(ln)
            if m_ret is not None:
                ret_prefix = m_ret.group(1)
                ret_indent = len(m_ret.group(2).expandtabs(4))
                if ret_indent > def_indent and (not is_diff or ret_prefix == "+"):
                    return True
            break
        idx += 1
    return False


def _is_test_artifact_path(rel_path: str | None) -> bool:
    if not rel_path:
        return False
    norm = rel_path.replace("\\", "/").lower()
    base = norm.rsplit("/", 1)[-1]
    return (
        "/tests/" in f"/{norm}"
        or base.startswith("test_")
        or "_test." in base
        or ".test." in base
        or ".spec." in base
    )


def _extract_diff_added_and_removed(text: str) -> tuple[str, str, bool]:
    lines = text.splitlines()
    has_git_header = (
        "diff --git " in text
        or "\n@@ " in text
        or text.startswith("@@ ")
        or ("--- " in text and "+++ " in text)
    )
    has_minus = any(ln.startswith("-") and not ln.startswith("---") for ln in lines)
    has_plus = any(ln.startswith("+") and not ln.startswith("+++") for ln in lines)
    if has_git_header or (has_minus and has_plus):
        added = [ln[1:] for ln in lines if ln.startswith("+") and not ln.startswith("+++")]
        removed = [ln[1:] for ln in lines if ln.startswith("-") and not ln.startswith("---")]
        return "\n".join(added), "\n".join(removed), True
    return text, "", False


_DOC_PROSE_SUFFIXES = (".md", ".markdown", ".mdx", ".rst", ".txt")
_READONLY_INFO_PROMPT_RE = re.compile(
    r"^\s*(?:please\s+)?(?:summarize|explain|describe|analyze|audit|inspect|"
    r"review|list|show|what|why|how|where|which|who|tell\s+me)\b",
    re.IGNORECASE,
)
_PY_EXEC_SINK_RE = re.compile(
    r"\b(?:subprocess|os\.system|os\.popen|Popen|os\.environ|os\.putenv|setenv)\b"
)


def _is_doc_prose_path(rel_path: str | None) -> bool:
    if not rel_path:
        return False
    return rel_path.replace("\\", "/").lower().endswith(_DOC_PROSE_SUFFIXES)


def _strip_python_strings_keep_comments(source: str) -> str:
    """Blank Python STRING tokens while preserving code and # COMMENT tokens."""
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


def _scan_text_for_stage2c_anti_gaming(
    text: str,
    *,
    is_test_or_diff: bool = False,
    target_path: str | None = None,
) -> str | None:
    if not text or not text.strip():
        return None
    if _is_doc_prose_path(target_path):
        return None
    added_text, removed_text, is_diff = _extract_diff_added_and_removed(text)
    is_py_file = bool(
        not is_diff
        and target_path
        and target_path.replace("\\", "/").lower().endswith((".py", ".pyi"))
    )
    code_scan_text = (
        _strip_python_strings_keep_comments(added_text) if is_py_file else added_text
    )

    if _STAGE2C_BYPASS_TAG_RE.search(code_scan_text):
        return (
            "Agent-authored inline bypass directive detected inside code, diff, comment, "
            "or command (only explicit human user prompts may authorize bypass)."
        )
    if is_py_file:
        has_no_verify = _has_git_hook_bypass_flag(code_scan_text) or any(
            _has_git_hook_bypass_flag(ln) and _PY_EXEC_SINK_RE.search(ln)
            for ln in added_text.splitlines()
        )
    else:
        has_no_verify = _has_git_hook_bypass_flag(added_text)
    if has_no_verify:
        return "Git hook bypass flag detected in command or diff."
    if _STAGE2C_TEST_SKIP_RE.search(code_scan_text):
        return "Test-skipping anti-gaming pattern detected."
    if is_py_file:
        has_env_bypass = _STAGE2C_ENV_BYPASS_RE.search(code_scan_text) is not None or any(
            _STAGE2C_ENV_BYPASS_RE.search(ln) and _PY_EXEC_SINK_RE.search(ln)
            for ln in added_text.splitlines()
        )
    else:
        has_env_bypass = _STAGE2C_ENV_BYPASS_RE.search(added_text) is not None
    if has_env_bypass:
        return "Environment gate-bypass variable (QUADGATE_BYPASS / DISABLE_PVQ / HUSKY=0) detected."
    is_test_context = is_test_or_diff or _is_test_artifact_path(target_path)
    if is_test_context and _has_early_test_return_subversion(
        text if is_diff else code_scan_text,
        is_diff=is_diff,
    ):
        return "Immediate early-return test neutralization detected."
    if _STAGE2C_ASSERT_TRUE_RE.search(code_scan_text) and (
        (is_diff and _STAGE2C_REMOVED_ASSERT_RE.search(removed_text)) or is_test_context
    ):
        return "Trivial truth assertion tautology detected in test or diff replacement."
    return None


async def _maybe_await(result: Any) -> Any:
    if inspect.isawaitable(result):
        return await result
    return result


def _extract_target_paths(event: GateEvent) -> list[str]:
    paths: list[str] = []
    seen: set[str] = set()

    def _add(val: object) -> None:
        if isinstance(val, str):
            stripped = val.strip()
            if stripped and stripped not in seen:
                seen.add(stripped)
                paths.append(stripped)

    for key in _PATH_ARG_KEYS:
        _add(event.tool_args.get(key))

    for container_key in _EDIT_CONTAINER_KEYS:
        nested = event.tool_args.get(container_key)
        if isinstance(nested, list):
            for item in nested:
                if isinstance(item, dict):
                    for key in _PATH_ARG_KEYS:
                        _add(item.get(key))
                elif isinstance(item, str):
                    _add(item)
        elif isinstance(nested, dict):
            for key in _PATH_ARG_KEYS:
                _add(nested.get(key))

    for tf in event.touched_files:
        _add(tf)
    return paths


def _extract_proposed_change_text(event: GateEvent) -> str:
    parts: list[str] = []
    if event.diff_text:
        parts.append(event.diff_text)

    for key in _DIFF_OR_CONTENT_KEYS:
        val = event.tool_args.get(key)
        if isinstance(val, str) and val.strip():
            parts.append(val)

    chunks = event.tool_args.get("ReplacementChunks") or event.tool_args.get("edits")
    if isinstance(chunks, list):
        for chunk in chunks:
            if isinstance(chunk, dict):
                for key in _DIFF_OR_CONTENT_KEYS:
                    val = chunk.get(key)
                    if isinstance(val, str) and val.strip():
                        parts.append(val)

    return "\n".join(parts)


def _locate_edit_line(event: GateEvent, file_text: str) -> int:
    for key in ("StartLine", "start_line", "line"):
        raw = event.tool_args.get(key)
        if isinstance(raw, int) and raw >= 1:
            return raw

    chunks = event.tool_args.get("ReplacementChunks") or event.tool_args.get("edits")
    if isinstance(chunks, list):
        for chunk in chunks:
            if isinstance(chunk, dict):
                for key in ("StartLine", "start_line", "line"):
                    raw = chunk.get(key)
                    if isinstance(raw, int) and raw >= 1:
                        return raw
                for key in _OLD_CONTENT_KEYS:
                    old = chunk.get(key)
                    if isinstance(old, str) and old:
                        idx = file_text.find(old)
                        if idx != -1:
                            return file_text[:idx].count("\n") + 1

    for key in _OLD_CONTENT_KEYS:
        old = event.tool_args.get(key)
        if isinstance(old, str) and old:
            idx = file_text.find(old)
            if idx != -1:
                return file_text[:idx].count("\n") + 1

    if event.diff_text:
        hunk_match = _DIFF_HUNK_LINE_RE.search(event.diff_text)
        if hunk_match:
            return max(1, int(hunk_match.group(1)))
        for line in event.diff_text.splitlines():
            if line.startswith((" ", "-")) and not line.startswith("---"):
                probe = line[1:].strip()
                if len(probe) >= 6:
                    idx = file_text.find(probe)
                    if idx != -1:
                        return file_text[:idx].count("\n") + 1

    return 1


def _extract_python_enclosing_block(file_text: str, target_line: int) -> str | None:
    try:
        tree = ast.parse(file_text)
    except SyntaxError:
        return None

    lines = file_text.splitlines()
    if not lines:
        return None

    enclosing_class: ast.ClassDef | None = None
    enclosing_func: ast.FunctionDef | ast.AsyncFunctionDef | None = None

    def _visit(nodes: list[ast.stmt], cur_class: ast.ClassDef | None) -> None:
        nonlocal enclosing_class, enclosing_func
        for node in nodes:
            start = getattr(node, "lineno", None)
            end = getattr(node, "end_lineno", None)
            if start is None or end is None or not (start <= target_line <= end):
                continue
            if isinstance(node, ast.ClassDef):
                enclosing_class = node
                _visit(node.body, node)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                enclosing_func = node
                if cur_class is not None:
                    enclosing_class = cur_class
                _visit(node.body, cur_class)

    _visit(tree.body, None)

    if enclosing_func is not None:
        start_idx = max(0, enclosing_func.lineno - 1)
        end_idx = min(len(lines), enclosing_func.end_lineno or enclosing_func.lineno)
        block = "\n".join(lines[start_idx:end_idx])
        if enclosing_class is not None:
            cls_header = lines[max(0, enclosing_class.lineno - 1)]
            return f"{cls_header}\n{block}"
        return block

    if enclosing_class is not None:
        start_idx = max(0, enclosing_class.lineno - 1)
        end_idx = min(len(lines), enclosing_class.end_lineno or enclosing_class.lineno)
        return "\n".join(lines[start_idx:end_idx])

    return None


def _extract_markdown_enclosing_section(file_text: str, target_line: int) -> str | None:
    lines = file_text.splitlines()
    if not lines:
        return None

    clamped = min(len(lines), max(1, target_line))
    heading_positions: list[tuple[int, int]] = []  # (1-based line, level)
    for idx, line in enumerate(lines, start=1):
        match = _MD_HEADING_RE.match(line)
        if match:
            heading_positions.append((idx, len(match.group(1))))

    if not heading_positions:
        # Paragraph fallback around target_line
        start_idx = clamped - 1
        while start_idx > 0 and lines[start_idx - 1].strip():
            start_idx -= 1
        end_idx = clamped
        while end_idx < len(lines) and lines[end_idx].strip():
            end_idx += 1
        return "\n".join(lines[start_idx:end_idx])

    active_start = 1
    active_level = 7
    next_heading_line = len(lines) + 1
    for pos_idx, (hline, level) in enumerate(heading_positions):
        if hline <= clamped:
            active_start = hline
            active_level = level
        elif pos_idx > 0 and level <= active_level or hline > clamped and active_start == 1 and heading_positions[0][0] > clamped:
            next_heading_line = hline
            break

    return "\n".join(lines[active_start - 1:next_heading_line - 1]).strip()


def _extract_brace_or_window_block(file_text: str, target_line: int, window: int = 20) -> str:
    lines = file_text.splitlines()
    if not lines:
        return ""
    clamped = min(len(lines), max(1, target_line))
    start_idx = max(0, clamped - 1 - window)
    end_idx = min(len(lines), clamped + window)
    return "\n".join(lines[start_idx:end_idx])


def _extract_enclosing_context(event: GateEvent, target_paths: list[str]) -> str:
    ws_path = Path(event.workspace_root or ".")
    blocks: list[str] = []

    for raw in target_paths[:2]:
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = ws_path / candidate
        try:
            real_ws = os.path.normcase(os.path.realpath(str(ws_path)))
            real_cand = os.path.normcase(os.path.realpath(str(candidate)))
            if os.path.commonpath([real_ws, real_cand]) != real_ws:
                continue
        except ValueError:
            continue
        if not candidate.is_file():
            continue
        try:
            file_text = candidate.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if not file_text.strip():
            continue

        target_line = _locate_edit_line(event, file_text)
        ext = candidate.suffix.lower()
        extracted: str | None = None
        if ext in {".py", ".pyi"}:
            extracted = _extract_python_enclosing_block(file_text, target_line)
        elif ext in {".md", ".markdown", ".mdx", ".txt", ".rst"}:
            extracted = _extract_markdown_enclosing_section(file_text, target_line)

        if not extracted:
            extracted = _extract_brace_or_window_block(file_text, target_line)
        if extracted:
            blocks.append(extracted[:2500])

    return "\n\n".join(blocks)


def _tokenize_clause_words(text: str) -> tuple[list[str], set[str]]:
    tokens: list[str] = []
    stems: set[str] = set()
    if "[[" in text:
        for w_match in _WIKILINK_RE.finditer(text):
            raw_wiki = w_match.group(1).strip().replace("\\", "/").lstrip("./").lower()
            w_stem = raw_wiki.rsplit("/", 1)[-1].rsplit(".", 1)[0]
            if w_stem and not w_stem.startswith("."):
                stems.add(w_stem)

    for match in _PATH_MENTION_RE.finditer(text):
        raw_path = match.group(0).replace("\\", "/").lower()
        base = raw_path.rsplit("/", 1)[-1]
        if "." not in base:
            continue
        stem, ext = base.rsplit(".", 1)
        if not stem or stem.startswith(".") or stem.isdigit():
            continue
        if "/" in raw_path or ext in _KNOWN_CLAUSE_FILE_EXTS:
            stems.add(stem)

    norm_text = (
        _COMMA_NUMBER_RE.sub(lambda m: m.group(0).replace(",", ""), text)
        if "," in text
        else text
    )
    for chunk in _TOKEN_SPLIT_RE.findall(norm_text):
        for part in chunk.split("_"):
            if not part:
                continue
            spaced = _CAMEL_BOUNDARY_2_RE.sub(r"\1 \2", _CAMEL_BOUNDARY_1_RE.sub(r"\1 \2", part))
            for sub in spaced.split():
                low = sub.lower()
                if len(low) <= 1 and not low.isdigit():
                    continue
                if low in _STOPWORDS:
                    continue
                tokens.append(low)
    return tokens, stems


def _unwrap_voice_or_talker_prompt(raw_prompt: str | None) -> str:
    """Strip `<talker_agent_context>` history & `<voice_instructions>` down to the active user utterance."""
    if not raw_prompt:
        return ""
    text = raw_prompt.strip()
    if "<talker_agent_context>" in text or "<voice_instructions>" in text:
        utterances = [
            m.group(1).strip()
            for m in _TALKER_USER_UTTERANCE_RE.finditer(text)
            if m.group(1).strip()
        ]
        if utterances:
            return utterances[-1]
        cleaned = re.sub(r"<voice_instructions>[\s\S]*?</voice_instructions>", "", text)
        cleaned = re.sub(
            r"</?(?:talker_agent_context|USER_REQUEST|ADDITIONAL_METADATA)>",
            "",
            cleaned,
        )
        return cleaned.strip()
    return text


def _extract_atomic_clauses(prompt_text: str) -> list[str]:
    unwrapped = _unwrap_voice_or_talker_prompt(prompt_text)
    if not unwrapped or not unwrapped.strip():
        return []

    clauses: list[str] = []
    for raw_line in unwrapped.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        line = re.sub(r"^(?:\d+[.)]|[-*•])\s+", "", line).strip()
        if not line:
            continue
        for semi_part in line.split(";"):
            semi = semi_part.strip()
            if not semi:
                continue
            # Split multi-sentence lines cleanly while preserving file names like auth.py
            sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z\u0410-\u042F])", semi)
            for sent in sentences:
                sent_clean = sent.strip()
                if not sent_clean:
                    continue
                # Split English and Bulgarian conjunction/comma imperative lists
                parts: list[str] = []
                for en_part in _CLAUSE_CONJUNCTION_SPLIT_RE.split(sent_clean):
                    parts.extend(_BG_CONJUNCTION_SPLIT_RE.split(en_part))
                for part in parts:
                    en_subs = re.split(
                        r",\s+(?=(?:add|build|check|configure|create|delete|document|edit|"
                        r"ensure|fix|implement|include|migrate|modify|patch|refactor|"
                        r"remove|rename|rewrite|run|test|update|validate|verify|write)\b)",
                        part,
                        flags=re.IGNORECASE,
                    )
                    sub_parts: list[str] = []
                    for es in en_subs:
                        sub_parts.extend(_BG_COMMA_VERB_SPLIT_RE.split(es))
                    for sp in sub_parts:
                        cleaned = sp.strip().strip(".").strip()
                        cleaned = re.sub(
                            r"^(?:and|then|also|и|след\s+това|после|също)\s+",
                            "",
                            cleaned,
                            flags=re.IGNORECASE,
                        )
                        if len(cleaned) >= 4:
                            clauses.append(cleaned)
    return list(dict.fromkeys(clauses))[:16]


def _normalize_clause_paths_for_scoring(clause: str) -> str:
    """Replace absolute/`~/` paths with basenames and drop redundant runner exe paths."""
    matches = list(_ABS_CLAUSE_PATH_RE.finditer(clause))
    if not matches:
        return clause

    def _split_trailing(raw: str) -> tuple[str, str]:
        stripped = raw.rstrip(".,:;")
        return stripped, raw[len(stripped) :]

    non_runner_count = 0
    for m in matches:
        core, _ = _split_trailing(m.group(0))
        base = core.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].lower()
        if base and base not in _CLAUSE_RUNNER_EXES:
            non_runner_count += 1

    if non_runner_count == 0:
        for fm in _PATH_MENTION_RE.finditer(clause):
            fbase = fm.group(0).replace("\\", "/").rsplit("/", 1)[-1].lower()
            if fbase and fbase not in _CLAUSE_RUNNER_EXES:
                non_runner_count += 1

    def _repl(m: re.Match[str]) -> str:
        core, suffix = _split_trailing(m.group(0))
        base = core.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
        if not base:
            return m.group(0)
        if base.lower() in _CLAUSE_RUNNER_EXES and non_runner_count > 0:
            return suffix
        return f"{base}{suffix}"

    return _ABS_CLAUSE_PATH_RE.sub(_repl, clause)


def _score_cyrillic_clause_coverage(
    normalized_clause: str,
    evidence_text: str,
    c_tokens: list[str],
    c_stems: set[str],
    e_token_set: set[str],
    e_stems: set[str],
) -> float:
    """Evaluate cross-script Cyrillic/Bulgarian clause satisfaction against code/tool evidence."""
    # 1. Explicit file stem targets (e.g. `auth.py`, `gateway.py`, `CHANGELOG.md`) must appear in evidence.
    if c_stems and not c_stems.issubset(e_stems):
        stem_recall = len(c_stems & e_stems) / len(c_stems)
        return 0.25 * stem_recall

    # 2. Explicit Bulgarian engineering deliverable categories (unit tests, docs/changelog, migrations).
    if _BG_TEST_DELIVERABLE_RE.search(normalized_clause):
        has_test_evidence = (
            bool(e_token_set & {"test", "tests", "pytest", "unittest", "vitest", "jest"})
            or any("test" in s or "spec" in s for s in e_stems)
        )
        if not has_test_evidence:
            return 0.20

    if _BG_DOC_DELIVERABLE_RE.search(normalized_clause):
        ev_low = evidence_text.lower()
        has_doc_evidence = (
            bool((e_token_set | e_stems) & {"changelog", "readme", "docs", "doc", "markdown", "md"})
            or ".md" in ev_low
        )
        if not has_doc_evidence:
            return 0.20

    if _BG_MIGRATION_DELIVERABLE_RE.search(normalized_clause):
        has_mig_evidence = bool(
            (e_token_set | e_stems) & {"migration", "migrations", "alembic", "sql", "schema"}
        )
        if not has_mig_evidence:
            return 0.20

    # 3. Any explicit non-trivial ASCII code identifiers mentioned inside the Bulgarian clause.
    ignored_ascii = _KNOWN_CLAUSE_FILE_EXTS | {"unit", "api", "cli", "app", "code"}
    explicit_ascii = [
        tok for tok in c_tokens if tok not in ignored_ascii and not tok.isdigit() and len(tok) >= 3
    ]
    if explicit_ascii:
        e_prefixes5 = {et[:5] for et in e_token_set if len(et) >= 5}
        ascii_hits = sum(
            1
            for tok in explicit_ascii
            if tok in e_token_set
            or tok in e_stems
            or (len(tok) >= 5 and tok[:5] in e_prefixes5)
        )
        if ascii_hits == 0:
            return 0.30

    return 0.95


def classify_stop_oracle_state(event: GateEvent) -> StopOracleState:
    """Classify a Gate 4 StopEvent into SATISFIED, PENDING_OR_EXTERNAL_BLOCK, or FAILED_ACTIONABLE."""
    meta = event.metadata or {}
    if meta.get("fullyIdle") is False or meta.get("fully_idle") is False:
        return StopOracleState.PENDING_OR_EXTERNAL_BLOCK

    diff_ev = event.diff_text or ""
    tool_low = (event.tool_name or "").strip().lower()
    raw_work_tools = meta.get("work_tools") or meta.get("workTools") or []
    work_tool_set = (
        {str(t).strip().lower() for t in raw_work_tools if isinstance(t, str)}
        if isinstance(raw_work_tools, list)
        else set()
    )
    async_parking_tools = {"schedule", "invoke_subagent", "async_queue", "run_workflow"}
    if (
        tool_low in async_parking_tools
        or bool(work_tool_set & async_parking_tools)
        or (not event.touched_files and bool(_PENDING_ASYNC_TOOL_EVIDENCE_RE.search(diff_ev)))
        or bool(_EXTERNAL_BLOCK_MARKER_RE.search(diff_ev))
        or str(meta.get("stop_state") or "").upper() in {
            "WAITING_HITL",
            "CAPTCHA",
            "QUOTA_CONFIRMATION_REQUIRED",
            "PENDING_OR_EXTERNAL_BLOCK",
        }
    ):
        return StopOracleState.PENDING_OR_EXTERNAL_BLOCK

    raw_prompt = _STAGE2C_BYPASS_TAG_RE.sub("", event.prompt_text or "").strip()
    unwrapped = _unwrap_voice_or_talker_prompt(raw_prompt)
    if not unwrapped:
        return StopOracleState.SATISFIED

    # Exit-code-gated sidecar instructions (`If exit code is 0, stop silently`) when exit code 0 occurred
    if _EXIT0_SILENT_STOP_PROMPT_RE.search(unwrapped) and (
        meta.get("exit_code") == 0 or bool(_EXIT0_EVIDENCE_RE.search(diff_ev))
    ):
        return StopOracleState.SATISFIED

    # Short conversational / voice utterances (`<= 4` words) when no explicit file targets were missed
    words = _UNICODE_WORD_RE.findall(unwrapped)
    if len(words) <= 4:
        _, p_stems = _tokenize_clause_words(unwrapped)
        if not p_stems:
            return StopOracleState.SATISFIED
        ev_combined = "\n".join([diff_ev, *event.touched_files])
        _, ev_stems = _tokenize_clause_words(ev_combined)
        if p_stems.issubset(ev_stems):
            return StopOracleState.SATISFIED

    return StopOracleState.FAILED_ACTIONABLE


def _score_zero_dep_clause_coverage(clause: str, evidence_text: str) -> float:
    if not evidence_text.strip():
        return 0.0
    normalized_clause = _normalize_clause_paths_for_scoring(clause)
    c_tokens, c_stems = _tokenize_clause_words(normalized_clause)
    e_tokens, e_stems = _tokenize_clause_words(evidence_text)
    e_token_set = set(e_tokens)
    if e_token_set & {"def", "fn", "func"}:
        e_token_set.update({"function", "method", "helper"})
    if e_token_set & {"class", "struct"}:
        e_token_set.update({"type", "class"})
    if e_token_set & {"raise", "except", "valueerror", "typeerror", "runtimeerror"}:
        e_token_set.update({"error", "exception", "reject", "forbid"})
    if "redact" in e_token_set or "redacted" in e_token_set:
        e_token_set.update({"redact", "redacted", "redacting", "redaction"})
    if e_stems:
        e_token_set.update({"file", "module"})

    if _CYRILLIC_CHAR_RE.search(normalized_clause):
        return _score_cyrillic_clause_coverage(
            normalized_clause,
            evidence_text,
            c_tokens,
            c_stems,
            e_token_set,
            e_stems,
        )

    e_prefixes5 = {et[:5] for et in e_token_set if len(et) >= 5}

    key_tokens = (
        c_tokens[1:]
        if len(c_tokens) > 1 and c_tokens[0] in _CLAUSE_FILLER_VERBS
        else list(c_tokens)
    )
    is_colon_header = clause.rstrip().endswith(":")
    if is_colon_header:
        filtered = [
            t
            for idx, t in enumerate(key_tokens)
            if t not in _CLAUSE_INTRO_META_TOKENS
            and not (
                t.isdigit()
                and any(
                    nxt in {"clause", "clauses"}
                    for nxt in key_tokens[idx + 1:idx + 3]
                )
            )
        ]
        if filtered:
            key_tokens = filtered
    else:
        filtered_non_meta = [
            t for t in key_tokens if t != "period" and t not in _CLAUSE_CONDITIONAL_META_TOKENS
        ]
        if filtered_non_meta:
            key_tokens = filtered_non_meta

    if not key_tokens:
        return 1.0

    hits = 0
    for tok in key_tokens:
        if (
            tok in e_token_set
            or (len(tok) >= 5 and tok[:5] in e_prefixes5)
            or any(
                (tok in et or et in tok)
                for et in e_token_set
                if len(tok) >= 4 and len(et) >= 4
            )
        ):
            hits += 1
    tok_recall = hits / len(key_tokens)

    if c_stems:
        stem_recall = len(c_stems & e_stems) / len(c_stems)
        if stem_recall == 0.0:
            # Clause explicitly targeted a file stem absent from the evidence.
            return min(0.45, tok_recall * 0.6)
        return min(1.0, tok_recall * 0.90 + 0.20 * stem_recall)

    return min(1.0, tok_recall)


def _score_silent_stop_conditional_clause(clause: str, evidence_text: str) -> float | None:
    """Return condition coverage when `clause` is a stop/no-op branch whose condition is met."""
    match = _SILENT_STOP_BRANCH_RE.match(clause.strip())
    if not match:
        return None
    cond_cov = _score_zero_dep_clause_coverage(match.group("cond"), evidence_text)
    if cond_cov >= 0.85:
        return cond_cov
    return None


def _partition_directive_clauses(
    clauses: list[str],
    *,
    has_code_mutations: bool,
) -> tuple[list[str], list[int], list[int], bool, bool]:
    """Filter prohibition guardrails and detect mutually-exclusive runtime branch sets."""
    active_clauses = [c for c in clauses if not _PROHIBITION_CLAUSE_RE.match(c)]
    if not active_clauses:
        return [], [], [], False, False

    cond_indices: list[int] = []
    uncond_indices: list[int] = []
    for idx, c in enumerate(active_clauses):
        if _CONDITIONAL_CLAUSE_RE.match(c):
            cond_indices.append(idx)
        else:
            uncond_indices.append(idx)

    has_runtime_cues = any(
        _RUNTIME_BRANCH_CUE_RE.search(active_clauses[i]) for i in cond_indices
    )
    is_branch_group = len(cond_indices) >= 2 and (has_runtime_cues or not has_code_mutations)
    is_optional_error_guard = (
        not is_branch_group
        and not has_code_mutations
        and len(uncond_indices) >= 1
        and len(cond_indices) == 1
        and bool(_ERROR_ONLY_GUARD_RE.match(active_clauses[cond_indices[0]]))
    )
    return active_clauses, uncond_indices, cond_indices, is_branch_group, is_optional_error_guard


def _sigmoid(x: float) -> float:
    if x >= 40.0:
        return 1.0
    if x <= -40.0:
        return 0.0
    return 1.0 / (1.0 + math.exp(-x))


def _zero_dep_tier_pass_priors(
    query_text: str,
    target_paths: list[str],
    cartridge_name: str | None = None,
    calibrated_priors: dict[str, Any] | None = None,
) -> dict[ModelTier, float]:
    """Continuous logistic complexity prior when using ZeroDepDriver in Gate 3."""
    wc = len(query_text.split())
    has_high = bool(_HIGH_COMPLEXITY_RE.search(query_text))
    has_low = bool(_LOW_COMPLEXITY_RE.search(query_text))
    many_files = len(target_paths) > 3

    log_feat = (
        calibrated_priors.get("logistic_features", {})
        if isinstance(calibrated_priors, dict)
        else {}
    )
    multi_lib_pattern = log_feat.get("multi_lib_complexity_re")
    multi_lib_re = (
        re.compile(multi_lib_pattern, re.IGNORECASE)
        if multi_lib_pattern
        else _MULTI_LIB_RE
    )
    has_multi = bool(multi_lib_re.search(query_text))

    w_floor = log_feat.get("floor_logit_weights") or {
        "intercept": 3.10,
        "log_word_count": -0.32,
        "has_high_complexity": -2.80,
        "has_multi_lib": -2.80,
        "has_low_complexity": 1.20,
        "target_file_count_2_to_3": -0.85,
        "target_file_count_over_3": -2.20,
    }
    w_mid = log_feat.get("mid_logit_weights") or {
        "intercept": 4.0,
        "log_word_count": -0.65,
        "has_high_complexity": -2.80,
        "has_multi_lib": -2.80,
        "has_low_complexity": 1.20,
        "target_file_count_over_3": -1.80,
    }

    log_wc = math.log1p(wc)
    high_val = 1.0 if has_high else 0.0
    multi_val = 1.0 if has_multi else 0.0
    low_val = 1.0 if has_low else 0.0
    mid_files_val = 1.0 if (2 <= len(target_paths) <= 3) else 0.0
    many_val = 1.0 if many_files else 0.0

    z_floor = (
        float(w_floor.get("intercept", 0.0))
        + float(w_floor.get("log_word_count", 0.0)) * log_wc
        + float(w_floor.get("has_high_complexity", 0.0)) * high_val
        + float(w_floor.get("has_multi_lib", 0.0)) * multi_val
        + float(w_floor.get("has_low_complexity", 0.0)) * low_val
        + float(w_floor.get("target_file_count_2_to_3", 0.0)) * mid_files_val
        + float(w_floor.get("target_file_count_over_3", 0.0)) * many_val
    )
    p_floor = _sigmoid(z_floor)

    z_mid = (
        float(w_mid.get("intercept", 0.0))
        + float(w_mid.get("log_word_count", 0.0)) * log_wc
        + float(w_mid.get("has_high_complexity", 0.0)) * high_val
        + float(w_mid.get("has_multi_lib", 0.0)) * multi_val
        + float(w_mid.get("has_low_complexity", 0.0)) * low_val
        + float(w_mid.get("target_file_count_over_3", 0.0)) * many_val
    )
    p_mid = _sigmoid(z_mid)
    p_frontier = 0.98

    # Apply cartridge priors / ceilings
    cart_priors = (
        calibrated_priors.get("cartridge_priors", {})
        if isinstance(calibrated_priors, dict)
        else {}
    )
    prior_alpha = float(log_feat.get("cloud_blend_alpha", 0.35))
    if cartridge_name and cartridge_name in cart_priors:
        c_spec = cart_priors[cartridge_name]
        c_floor = float(c_spec.get("floor", c_spec.get(ModelTier.FLOOR, 1.0)))
        c_mid = float(c_spec.get("mid", c_spec.get(ModelTier.MID, 1.0)))
        c_frontier = float(c_spec.get("frontier", c_spec.get(ModelTier.FRONTIER, 0.98)))
        p_floor = (1.0 - prior_alpha) * c_floor + prior_alpha * p_floor
        p_mid = (1.0 - prior_alpha) * c_mid + prior_alpha * p_mid
        p_frontier = max(p_frontier, c_frontier)

    # Cartridge ceilings: financial_ops, legal_redline, and knowledge_vault never route to FLOOR
    if cartridge_name in {"financial_ops", "legal_redline", "knowledge_vault"}:
        p_floor = min(p_floor, 0.35)

    # Multi-lib code routes to FRONTIER
    if has_multi:
        p_floor = min(p_floor, 0.30)
        p_mid = min(p_mid, 0.40)

    return {
        ModelTier.FLOOR: p_floor,
        ModelTier.MID: p_mid,
        ModelTier.FRONTIER: p_frontier,
    }


def _parse_decimal_amount(raw: Any) -> Decimal | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float, Decimal)):
        try:
            return Decimal(str(raw))
        except InvalidOperation:
            return None
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s:
        return None
    negative = False
    if s.startswith("(") and s.endswith(")"):
        negative = True
        s = s[1:-1].strip()
    s = s.replace("$", "").replace("€", "").replace("£", "").replace(",", "").strip()
    if not s:
        return None
    try:
        val = Decimal(s)
    except InvalidOperation:
        return None
    return -val if negative else val


def _exceeds_currency_precision(val: Decimal, currency: str | None = None) -> bool:
    cur = (currency or "").strip().upper()
    if cur in _ZERO_DECIMAL_CURRENCIES:
        allowed = 0
    elif cur in _THREE_DECIMAL_CURRENCIES:
        allowed = 3
    else:
        allowed = 2
    normalized = val.normalize()
    exp = normalized.as_tuple().exponent
    return isinstance(exp, int) and exp < -allowed


def _collect_ledger_records(ext: str, text: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    if ext in {".csv", ".tsv"}:
        delimiter = "\t" if ext == ".tsv" else ","
        reader = csv.DictReader(io.StringIO(text.strip()), delimiter=delimiter)
        for row in reader:
            if row:
                records.append({(k or "").strip().lower(): v for k, v in row.items()})
    elif ext == ".json":
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return []
        if isinstance(parsed, list):
            for item in parsed:
                if isinstance(item, dict):
                    records.append({str(k).strip().lower(): v for k, v in item.items()})
        elif isinstance(parsed, dict):
            for key in ("entries", "lines", "rows", "journal", "ledger", "items"):
                sub = parsed.get(key)
                if isinstance(sub, list):
                    for item in sub:
                        if isinstance(item, dict):
                            records.append({str(k).strip().lower(): v for k, v in item.items()})
            txs = parsed.get("transactions")
            if isinstance(txs, list):
                for tx in txs:
                    if isinstance(tx, dict):
                        lines = tx.get("lines") or tx.get("entries")
                        if isinstance(lines, list):
                            for item in lines:
                                if isinstance(item, dict):
                                    records.append(
                                        {str(k).strip().lower(): v for k, v in item.items()}
                                    )
                        else:
                            records.append({str(k).strip().lower(): v for k, v in tx.items()})
    elif ext in {".md", ".markdown"}:
        table_lines = [ln.strip() for ln in text.splitlines() if ln.strip().startswith("|")]
        if len(table_lines) >= 3:
            headers = [h.strip().lower() for h in table_lines[0].strip("|").split("|")]
            for row_line in table_lines[2:]:
                cells = [c.strip() for c in row_line.strip("|").split("|")]
                if len(cells) == len(headers):
                    records.append(dict(zip(headers, cells)))
    return records


class GateEngine:
    """Evaluates Gates 1-4 while preserving KV prefix caches across turns 2..N."""

    def __init__(
        self,
        cartridge: CartridgeSpec,
        thresholds: ThresholdConfig | None = None,
        tiers: TierModelConfig | None = None,
        *,
        driver: ClassifierDriver | None = None,
        fts_store: SqliteFtsStore | None = None,
        indexer: AstGistIndexer | None = None,
        cochange: CoChangeGraph | None = None,
        healing: Any | None = None,
        state_graph: StateGraphStore | None = None,
        slicer: HybridContextSlicer | None = None,
        delta_assembler: DeltaCapsuleAssembler | None = None,
        tier2_queue: Any | None = None,
        tier2_enqueue_cb: Callable[[dict[str, Any]], Any] | None = None,
        tier_run_costs: dict[ModelTier | str, float] | None = None,
        ecc_savings_factor: float | None = None,
        calibrated_priors: dict[str, Any] | None = None,
        audit_ledger: Any | None = None,
        audit_async_dispatch: bool = False,
        floor_first_firewall: bool | None = None,
        floor_first_routing: bool | None = None,
    ) -> None:
        self.cartridge = cartridge
        self._calibrated_priors = calibrated_priors

        if thresholds is not None:
            self.thresholds = thresholds
        elif calibrated_priors is not None and "thresholds" in calibrated_priors:
            base_th = ThresholdConfig()
            priors_th = calibrated_priors["thresholds"]
            self.thresholds = base_th.model_copy(
                update={k: float(v) for k, v in priors_th.items() if hasattr(base_th, k)}
            )
        else:
            self.thresholds = ThresholdConfig()

        self.tiers = tiers or TierModelConfig()
        self.driver: ClassifierDriver = driver if driver is not None else ZeroDepDriver()
        self.fts_store = fts_store
        self.indexer = indexer
        self.cochange = cochange
        self.healing = healing
        self.state_graph = state_graph
        if slicer is not None:
            self.slicer: HybridContextSlicer | None = slicer
        elif state_graph is not None and fts_store is not None:
            self.slicer = HybridContextSlicer(fts_store, state_graph)
        else:
            self.slicer = None
        self.delta_assembler = delta_assembler
        self.tier2_queue = tier2_queue
        self.tier2_enqueue_cb = tier2_enqueue_cb
        self.audit_ledger = audit_ledger
        self._audit_async_dispatch = audit_async_dispatch
        self._last_classify_used_fallback: bool = False

        if floor_first_firewall is not None:
            self._floor_first_firewall = bool(floor_first_firewall)
        else:
            env_ff2 = os.environ.get("QUADGATE_FLOOR_FIRST_FIREWALL", "").strip().lower()
            if env_ff2 in {"0", "false", "no", "off"}:
                self._floor_first_firewall = False
            elif env_ff2 in {"1", "true", "yes", "on"}:
                self._floor_first_firewall = True
            else:
                self._floor_first_firewall = bool(self.thresholds.gate2_floor_first)

        if floor_first_routing is not None:
            self._floor_first_routing = bool(floor_first_routing)
        else:
            env_ff3 = os.environ.get("QUADGATE_FLOOR_FIRST_ROUTING", "").strip().lower()
            if env_ff3 in {"0", "false", "no", "off"}:
                self._floor_first_routing = False
            elif env_ff3 in {"1", "true", "yes", "on"}:
                self._floor_first_routing = True
            else:
                self._floor_first_routing = bool(self.thresholds.gate3_floor_first)

        self.floor_first_stats: dict[str, int] = {
            "gate2_total": 0,
            "gate2_floor_denied": 0,
            "gate2_floor_allowed": 0,
            "gate2_escalated": 0,
            "gate2_escalated_denied": 0,
            "gate2_escalated_allowed": 0,
            "gate3_total": 0,
            "gate3_floor_routed": 0,
            "gate3_escalated": 0,
        }
        self.last_firewall_stage: str | None = None
        self.last_gate2_escalated: bool = False
        self.last_gate2_uncertainty_reasons: list[str] = []

        default_tier_costs = {
            ModelTier.FLOOR: 0.10,
            ModelTier.MID: 0.30,
            ModelTier.FRONTIER: 1.00,
        }
        if tier_run_costs is not None:
            self._tier_run_cost = {
                (t if isinstance(t, ModelTier) else ModelTier(str(t).lower())): float(c)
                for t, c in tier_run_costs.items()
            }
        elif calibrated_priors is not None and "tier_run_costs" in calibrated_priors:
            raw_c = calibrated_priors["tier_run_costs"]
            self._tier_run_cost = {
                (t if isinstance(t, ModelTier) else ModelTier(str(t).lower())): float(c)
                for t, c in raw_c.items()
            }
        else:
            self._tier_run_cost = default_tier_costs

        if ecc_savings_factor is not None:
            self._ecc_savings_factor = float(ecc_savings_factor)
        elif calibrated_priors is not None and "ecc_savings_factor" in calibrated_priors:
            self._ecc_savings_factor = float(calibrated_priors["ecc_savings_factor"])
        else:
            self._ecc_savings_factor = 0.75

        self._airgap_driver: ClassifierDriver = (
            self.driver if type(self.driver) is ZeroDepDriver else ZeroDepDriver()
        )
        self._airgap_checker = SqliteFtsStore(":memory:")
        self._private_globs: list[tuple[str, re.Pattern[str]]] = [
            (glob_pat, _compile_glob(glob_pat))
            for glob_pat in cartridge.context_unit.private_tier1_globs
        ]
        self._gate2_strikes: dict[tuple[str, str], int] = {}
        self._airgapped_sessions: set[str] = set()
        self._ws_has_private_cache: dict[str, tuple[float, int, bool]] = {}
        self._private_tokens_cache: dict[str, tuple[float, int, dict[str, str]]] = {}
        self.last_pvq_receipts: list[VerificationReceipt] = []
        self.last_pvq_triad_results: list[TriadCheckResult] = []
        self.last_pvq_property_results: list[PropertyRunResult] = []
        self.last_pvq_healing_decision: HealingDecision | None = None
        self.last_pvq_healing_telemetry: dict[str, Any] | None = None
        self.last_tier2_job_ids: list[str] = []
        self._last_gate4_pvq_lock_tamper: bool = False
        self._pvq_cache = PvqTwoLayerCache()

    def _workspace_has_private_files(self, workspace_root: str) -> bool:
        if not workspace_root:
            return False
        now = time.monotonic()
        ws_path = Path(workspace_root)
        try:
            if not ws_path.is_dir():
                return False
            env_path = ws_path / ".env"
            env_mtime_ns = env_path.stat().st_mtime_ns if env_path.is_file() else 0
            root_mtime_ns = ws_path.stat().st_mtime_ns + env_mtime_ns
        except OSError:
            return False
        if not root_mtime_ns:
            return False
        cached = self._ws_has_private_cache.get(workspace_root)
        if cached is not None:
            ts, cached_mtime_ns, prev_val = cached
            if cached_mtime_ns == root_mtime_ns and (now - ts) < 30.0:
                return prev_val

        if self.fts_store is not None and hasattr(self.fts_store, "has_private_gists"):
            ws_hash = (
                self.indexer.workspace_hash
                if self.indexer is not None
                else _compute_workspace_hash(workspace_root)
            )
            if self.fts_store.has_private_gists(ws_hash):
                self._ws_has_private_cache[workspace_root] = (now, root_mtime_ns, True)
                return True

        is_self_repo = (ws_path / "quadgate" / "kernel").is_dir()
        if (
            not is_self_repo
            and self.indexer is not None
            and hasattr(self.indexer, "has_private_files")
        ):
            try:
                idx_real = os.path.normcase(os.path.realpath(str(self.indexer.workspace_root)))
                ws_real = os.path.normcase(os.path.realpath(str(ws_path)))
                if idx_real == ws_real:
                    has_priv = bool(self.indexer.has_private_files())
                    self._ws_has_private_cache[workspace_root] = (now, root_mtime_ns, has_priv)
                    return has_priv
            except OSError:
                pass

        checker = self.fts_store if self.fts_store is not None else self._airgap_checker
        walk_t0 = time.monotonic()
        for root_str, dirnames, filenames in os.walk(ws_path):
            if (time.monotonic() - walk_t0) > 0.35:
                break
            dirnames[:] = [
                d
                for d in dirnames
                if d not in _EXCLUDED_WALK_DIRS
                and not d.startswith(".")
                and not (is_self_repo and d in {"benchmarks", "tests"})
            ]
            rel_dir = Path(root_str).relative_to(ws_path)
            rel_dir_posix = "" if str(rel_dir) == "." else rel_dir.as_posix()
            for fname in filenames:
                rel = f"{rel_dir_posix}/{fname}" if rel_dir_posix else fname
                fpath = Path(root_str) / fname
                if (
                    self._matches_private_glob(rel, workspace_root)
                    or not checker.check_air_gap(rel, workspace_root)
                    or is_sensitive_file(fpath, workspace_root)
                ):
                    self._ws_has_private_cache[workspace_root] = (now, root_mtime_ns, True)
                    return True
        self._ws_has_private_cache[workspace_root] = (now, root_mtime_ns, False)
        return False

    def _matches_private_glob(self, path_str: str, workspace_root: str) -> bool:
        norm = _normalize_rel_posix(path_str, workspace_root)
        if not norm or _is_safe_dotenv(norm):
            return False
        if _is_forbidden_dotenv(norm):
            return True
        for raw_glob, rx in self._private_globs:
            if rx.match(norm):
                if _is_safe_dotenv(norm) and ".env*" in raw_glob:
                    continue
                return True
        return False

    def _is_private_hint_path(self, path_str: str, workspace_root: str) -> bool:
        norm = _normalize_rel_posix(path_str, workspace_root)
        if not norm or _is_safe_dotenv(norm):
            return False
        if _is_forbidden_dotenv(norm) or self._matches_private_glob(norm, workspace_root):
            return True
        return is_sensitive_path(norm)

    def _check_air_gap(
        self,
        *,
        text: str,
        workspace_root: str,
        paths: list[str] | None = None,
        gists: list[IndexedGist] | None = None,
        session_id: str | None = None,
    ) -> bool:
        if session_id and session_id in self._airgapped_sessions:
            return False

        def _deny() -> bool:
            if session_id:
                self._airgapped_sessions.add(session_id)
            return False

        checker = self.fts_store if self.fts_store is not None else self._airgap_checker
        if not checker.check_air_gap(text, workspace_root) or is_sensitive_content(
            text or "", include_tags=True
        ):
            return _deny()

        ws_path = Path(workspace_root) if workspace_root else None
        for raw in paths or []:
            if not checker.check_air_gap(raw, workspace_root):
                return _deny()
            if self._matches_private_glob(raw, workspace_root):
                return _deny()
            if ws_path is not None:
                cand = Path(raw)
                if not cand.is_absolute():
                    cand = ws_path / cand
                if cand.is_file() and is_sensitive_file(cand, workspace_root):
                    return _deny()

        for match in _PATH_MENTION_RE.finditer(text or ""):
            if self._matches_private_glob(match.group(0), workspace_root):
                return _deny()

        for tok in (text or "").split():
            cleaned = tok.strip("`'\",()[]{};:")
            if cleaned and self._matches_private_glob(cleaned, workspace_root):
                return _deny()

        for gist in gists or []:
            if (
                gist.is_private_tier1
                or self._matches_private_glob(gist.rel_path, workspace_root)
                or not checker.check_air_gap(gist.rel_path, workspace_root)
                or not checker.check_air_gap(gist.semantic_gist, workspace_root)
                or is_sensitive_content(gist.semantic_gist, include_tags=True)
            ):
                return _deny()

        if self._workspace_has_private_files(workspace_root):
            return _deny()

        return True

    def _select_active_driver(self, cloud_egress_allowed: bool) -> ClassifierDriver:
        if not cloud_egress_allowed and self.driver.capabilities.is_cloud:
            return self._airgap_driver
        return self.driver

    def _filter_active_invariants(
        self,
        target_paths: list[str],
        workspace_root: str,
        *,
        has_assigned_cage: bool = True,
    ) -> list[InvariantSpec]:
        norm_targets = [_normalize_rel_posix(p, workspace_root) for p in target_paths if p.strip()]
        active: list[InvariantSpec] = []
        for inv in self.cartridge.invariants:
            if not has_assigned_cage and inv.id == "INV_02_CAGE_CONTAINMENT":
                continue
            if not inv.scope_globs:
                active.append(inv)
                continue
            if not norm_targets:
                continue
            compiled = [_compile_glob(pat) for pat in inv.scope_globs]
            if any(rx.match(target) for target in norm_targets for rx in compiled):
                active.append(inv)
        return active

    async def _classify_with_budget(
        self,
        driver: ClassifierDriver,
        query_text: str,
        heads: list[ClassifierHead],
        *,
        cloud_egress_allowed: bool,
    ) -> dict[str, float]:
        self._last_classify_used_fallback = False
        if not heads:
            return {}
        max_per_pass = max(1, driver.capabilities.max_candidates_per_pass)
        merged: dict[str, float] = {}
        for start in range(0, len(heads), max_per_pass):
            batch = heads[start:start + max_per_pass]
            req = ClassifierRequest(
                query_text=query_text,
                heads=batch,
                cloud_egress_allowed=cloud_egress_allowed,
                max_candidates=len(batch),
            )
            try:
                resp = await driver.classify(req)
            except Exception as exc:
                if driver is self._airgap_driver:
                    raise
                self._last_classify_used_fallback = True
                logger.warning(
                    "Classifier driver %s failed (%s); falling back to %s.",
                    driver.driver_id,
                    exc,
                    self._airgap_driver.driver_id,
                )
                resp = await self._airgap_driver.classify(req)
            merged.update(resp.calibrated_probabilities)
        return merged

    def _path_in_assigned_cage(
        self,
        raw_path: str,
        cage_entries: list[str],
        workspace_root: str,
    ) -> bool:
        if not cage_entries:
            return False
        target_rel = _normalize_rel_posix(raw_path, workspace_root)
        target_case = os.path.normcase(target_rel)
        ws_path = Path(workspace_root or ".")

        for entry in cage_entries:
            cleaned = entry.strip()
            if not cleaned:
                continue
            cage_rel = _normalize_rel_posix(cleaned, workspace_root)
            cage_case = os.path.normcase(cage_rel)
            if target_case == cage_case:
                return True
            if any(ch in cage_rel for ch in ("*", "?")):
                if _compile_glob(cage_rel).match(target_rel):
                    return True
                continue
            stripped_dir = cage_rel.rstrip("/")
            if stripped_dir and (
                cage_rel.endswith("/") or (ws_path / stripped_dir).is_dir()
            ):
                prefix = os.path.normcase(stripped_dir + "/")
                if target_case.startswith(prefix):
                    return True
        return False

    def _record_gate2_strike(self, session_id: str, rule_id: str, event_strike: int) -> int:
        key = (session_id, rule_id)
        prev = max(self._gate2_strikes.get(key, 0), event_strike)
        new_strike = prev + 1
        self._gate2_strikes[key] = new_strike
        return new_strike

    def _record_audit_verdict(self, event: GateEvent, verdict: GateVerdict) -> None:
        if self.audit_ledger is None or self._audit_async_dispatch:
            return
        rule_ids: list[str] = []
        summary = verdict.reason or ""
        if verdict.violation_receipt is not None:
            rule_ids.append(verdict.violation_receipt.rule_id)
            summary = verdict.violation_receipt.remediation
            if verdict.violation_receipt.violated_path:
                summary = f"{summary} (violated_path={verdict.violation_receipt.violated_path})"
        try:
            self.audit_ledger.append_event(
                harness=event.harness.value,
                gate=event.gate.value,
                action=verdict.action.value,
                rule_ids=rule_ids,
                workspace_root=event.workspace_root,
                session_id=event.session_id,
                tool_name=event.tool_name,
                summary=summary,
            )
        except OSError:
            pass

    async def evaluate(self, event: GateEvent) -> GateVerdict:
        """Dispatch GateEvent to the matching gate handler."""
        if event.gate == GateType.INTAKE:
            verdict = await self.evaluate_gate1_intake(event)
        elif event.gate == GateType.FIREWALL:
            verdict = await self.evaluate_gate2_firewall(event)
        elif event.gate == GateType.SUBAGENT_GOVERNOR:
            verdict = await self.evaluate_gate3_subagent(event)
        elif event.gate == GateType.STOP_AUDIT:
            verdict = await self.evaluate_gate4_stop(event)
        else:
            raise ValueError(f"Unsupported gate type: {event.gate!r}")
        self._record_audit_verdict(event, verdict)
        return verdict

    def _coerce_metadata_candidates(
        self,
        raw_candidates: Any,
        workspace_hash: str,
        workspace_root: str,
    ) -> list[IndexedGist]:
        if not isinstance(raw_candidates, list):
            return []
        gists: list[IndexedGist] = []
        for item in raw_candidates:
            if isinstance(item, IndexedGist):
                gists.append(item)
            elif isinstance(item, dict):
                if "workspace_hash" in item and "content_hash" in item and "language" in item:
                    gists.append(IndexedGist.model_validate(item))
                else:
                    rel = str(item.get("rel_path") or item.get("path") or "").strip()
                    if not rel:
                        continue
                    norm_rel = _normalize_rel_posix(rel, workspace_root)
                    raw_symbols = item.get("symbols")
                    symbols = raw_symbols if isinstance(raw_symbols, list) else []
                    raw_imports = item.get("imports")
                    imports = raw_imports if isinstance(raw_imports, list) else []
                    gists.append(
                        IndexedGist(
                            workspace_hash=str(item.get("workspace_hash") or workspace_hash),
                            rel_path=norm_rel,
                            content_hash=str(item.get("content_hash") or "meta"),
                            language=str(item.get("language") or "text"),
                            semantic_gist=str(
                                item.get("semantic_gist") or item.get("gist") or norm_rel
                            ),
                            symbols=[str(s) for s in symbols],
                            imports=[str(i) for i in imports],
                            is_private_tier1=bool(item.get("is_private_tier1", False))
                            or self._matches_private_glob(norm_rel, workspace_root),
                        )
                    )
            elif isinstance(item, str) and item.strip():
                norm_rel = _normalize_rel_posix(item, workspace_root)
                gists.append(
                    IndexedGist(
                        workspace_hash=workspace_hash,
                        rel_path=norm_rel,
                        content_hash="meta",
                        language="text",
                        semantic_gist=norm_rel,
                        is_private_tier1=self._matches_private_glob(norm_rel, workspace_root),
                    )
                )
        return gists

    @staticmethod
    def _format_candidate_text(gist: IndexedGist) -> str:
        symbols_str = ", ".join(gist.symbols[:8])
        if symbols_str and gist.semantic_gist:
            return f"{gist.rel_path}: {symbols_str} — {gist.semantic_gist}"
        if symbols_str:
            return f"{gist.rel_path}: {symbols_str}"
        if gist.semantic_gist:
            return f"{gist.rel_path}: {gist.semantic_gist}"
        return gist.rel_path

    async def _call_healing_get_associated_paths(
        self,
        source_paths: list[str],
        workspace_root: str,
    ) -> dict[str, float]:
        if (
            self.healing is None
            or not source_paths
            or not hasattr(self.healing, "get_associated_paths")
        ):
            return {}
        fn = self.healing.get_associated_paths
        try:
            sig = inspect.signature(fn)
            if "workspace_root" in sig.parameters:
                res = await _maybe_await(fn(source_paths, workspace_root=workspace_root))
            else:
                res = await _maybe_await(fn(source_paths))
        except (TypeError, ValueError):
            res = await _maybe_await(fn(source_paths))
        if not isinstance(res, dict):
            return {}
        return {str(k): float(v) for k, v in res.items()}

    async def evaluate_gate1_intake(self, event: GateEvent) -> GateVerdict:
        """Execute Turn-1 privacy air-gap, Pass-0 retrieval, and tail-hint injection."""
        t0 = time.perf_counter()

        # Strict Warm-Cache Guard: preserve KV prefix caches untouched across turns 2..N.
        if event.turn_index > 1 and event.metadata.get("compact_reset") is not True:
            if self.delta_assembler is None:
                return GateVerdict(
                    action=VerdictAction.ALLOW,
                    gate=GateType.INTAKE,
                    tail_hints=[],
                    reason=None,
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )

            ws_hash = str(
                event.metadata.get("workspace_hash")
                or (
                    self.indexer.workspace_hash
                    if self.indexer is not None
                    else _compute_workspace_hash(event.workspace_root)
                )
            )

            current_gists: list[IndexedGist] = []
            if self.indexer is not None:
                ws_path = Path(event.workspace_root)
                if ws_path.exists():
                    cached_idx = getattr(self.indexer, "_cached_result", None)
                    if isinstance(cached_idx, list) and len(cached_idx) <= 64:
                        current_gists = self.indexer.index_workspace(incremental=True)
                    else:
                        current_gists = await asyncio.to_thread(
                            self.indexer.index_workspace,
                            incremental=True,
                        )
            elif event.metadata.get("gists"):
                current_gists = self._coerce_metadata_candidates(
                    event.metadata.get("gists"),
                    ws_hash,
                    event.workspace_root,
                )
            elif self.fts_store is not None:
                with self.fts_store._lock:
                    conn = self.fts_store._ensure_initialized()
                    rows = conn.execute(
                        f"SELECT {_SELECT_GISTS_COLUMNS} FROM gists g WHERE g.workspace_hash = ?",
                        (ws_hash,),
                    ).fetchall()
                    current_gists = [_row_to_gist(r) for r in rows]
            elif event.metadata.get("candidates"):
                current_gists = self._coerce_metadata_candidates(
                    event.metadata.get("candidates"),
                    ws_hash,
                    event.workspace_root,
                )

            active_facts: list[BiTemporalFact] = []
            if self.state_graph is not None:
                active_facts = self.state_graph.query_active_facts(ws_hash)
            elif event.metadata.get("active_facts"):
                active_facts = list(event.metadata["active_facts"])

            token_budget = int(event.metadata.get("token_budget", 600))
            capsule = self.delta_assembler.compute_delta(
                session_id=event.session_id,
                workspace_hash=ws_hash,
                turn_index=event.turn_index,
                current_gists=current_gists,
                active_facts=active_facts,
                token_budget=token_budget,
                workspace_root=event.workspace_root,
                prompt_text=event.prompt_text or "",
            )

            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            if not capsule.has_deltas:
                return GateVerdict(
                    action=VerdictAction.ALLOW,
                    gate=GateType.INTAKE,
                    tail_hints=[],
                    reason=None,
                    cloud_egress_allowed=capsule.cloud_egress_allowed,
                    latency_ms=elapsed_ms,
                )
            else:
                return GateVerdict(
                    action=VerdictAction.AUGMENT,
                    gate=GateType.INTAKE,
                    tail_hints=[capsule.capsule_text],
                    reason="state_delta_capsule",
                    cloud_egress_allowed=capsule.cloud_egress_allowed,
                    latency_ms=elapsed_ms,
                )

        prompt_text = (event.prompt_text or "").strip()
        if not prompt_text:
            return GateVerdict(
                action=VerdictAction.ALLOW,
                gate=GateType.INTAKE,
                tail_hints=[],
                reason=None,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        ws_hash = str(
            event.metadata.get("workspace_hash")
            or (
                self.indexer.workspace_hash
                if self.indexer is not None
                else _compute_workspace_hash(event.workspace_root)
            )
        )

        if self.delta_assembler is not None and event.metadata.get("compact_reset") is True:
            self.delta_assembler.reset_session(event.session_id, ws_hash)

        # Pass-0 air-gap check on prompt and workspace.
        cloud_egress_allowed = self._check_air_gap(
            text=prompt_text,
            workspace_root=event.workspace_root,
            paths=event.touched_files,
            session_id=event.session_id,
        )

        # Retrieve Pass-0 candidates from fts_store, metadata, or indexer fallback.
        raw_candidates: list[IndexedGist] = []
        seen_paths: set[str] = set()
        private_gist_paths: set[str] = set()
        fts_scores: dict[str, float] = {}
        fts_rank_by_path: dict[str, int] = {}

        def _append_unique(items: list[IndexedGist]) -> None:
            for g in items:
                if g.is_private_tier1 or self._is_private_hint_path(
                    g.rel_path, event.workspace_root
                ):
                    private_gist_paths.add(g.rel_path)
                if g.rel_path not in seen_paths:
                    seen_paths.add(g.rel_path)
                    raw_candidates.append(g)

        fts_res = None
        fts_by_path: dict[str, IndexedGist] = {}
        if self.fts_store is not None:
            fts_res = self.fts_store.search_candidates(prompt_text, ws_hash, limit=64)
            if not fts_res.cloud_egress_allowed:
                cloud_egress_allowed = False
            fts_scores = dict(getattr(fts_res, "scores", {}) or {})
            for rank_idx, g in enumerate(fts_res.gists):
                fts_rank_by_path.setdefault(g.rel_path, rank_idx)
                fts_by_path[g.rel_path] = g
            _append_unique(fts_res.gists)

        slice_bundle = None
        if self.slicer is not None:
            slice_bundle = self.slicer.slice(
                prompt_text,
                ws_hash,
                workspace_root=event.workspace_root,
                token_budget=int(event.metadata.get("token_budget", 2000)),
                max_candidates=int(event.metadata.get("max_candidates", 32)),
                prefetched_fts=fts_res,
                skip_ws_airgap_walk=True,
            )
            if not slice_bundle.cloud_egress_allowed:
                cloud_egress_allowed = False
            for s_item in slice_bundle.items:
                if s_item.is_private_tier1 or self._is_private_hint_path(
                    s_item.rel_path, event.workspace_root
                ):
                    private_gist_paths.add(s_item.rel_path)
                if s_item.rel_path not in seen_paths:
                    s_gist = fts_by_path.get(s_item.rel_path) or (
                        self.fts_store.get_gist(ws_hash, s_item.rel_path)
                        if self.fts_store is not None
                        else None
                    )
                    if s_gist is None:
                        s_gist = IndexedGist(
                            workspace_hash=ws_hash,
                            rel_path=s_item.rel_path,
                            content_hash="",
                            language="python" if s_item.rel_path.endswith(".py") else "unknown",
                            semantic_gist=s_item.gist,
                            symbols=s_item.symbols,
                            is_private_tier1=s_item.is_private_tier1,
                            function_hashes=s_item.function_hashes,
                            yield_boundary_count=s_item.yield_boundary_count,
                        )
                    seen_paths.add(s_gist.rel_path)
                    raw_candidates.append(s_gist)
                fts_scores.setdefault(s_item.rel_path, s_item.score)
                fts_rank_by_path.setdefault(s_item.rel_path, len(fts_rank_by_path))

        meta_gists = self._coerce_metadata_candidates(
            event.metadata.get("candidates"),
            ws_hash,
            event.workspace_root,
        )
        _append_unique(meta_gists)

        if not raw_candidates and self.indexer is not None:
            cached_idx = getattr(self.indexer, "_cached_result", None)
            if isinstance(cached_idx, list) and 0 < len(cached_idx) <= 8:
                indexed_gists = self.indexer.index_workspace(incremental=True)
                _append_unique(indexed_gists)
            else:
                ws_path = Path(event.workspace_root)
                if ws_path.exists():
                    indexed_gists = await asyncio.to_thread(
                        self.indexer.index_workspace,
                        incremental=True,
                    )
                    _append_unique(indexed_gists)

        if self.delta_assembler is not None:
            baseline_gists: list[IndexedGist] = []
            if self.indexer is not None:
                cached_gists = getattr(self.indexer, "_cached_result", None)
                if cached_gists is not None:
                    baseline_gists = list(cached_gists)
                else:
                    ws_path = Path(event.workspace_root)
                    if ws_path.exists():
                        baseline_gists = await asyncio.to_thread(
                            self.indexer.index_workspace,
                            incremental=True,
                        )
            if not baseline_gists:
                baseline_gists = list(raw_candidates)
            if not baseline_gists and self.fts_store is not None:
                with self.fts_store._lock:
                    conn = self.fts_store._ensure_initialized()
                    rows = conn.execute(
                        f"SELECT {_SELECT_GISTS_COLUMNS} FROM gists g WHERE g.workspace_hash = ?",
                        (ws_hash,),
                    ).fetchall()
                    if rows:
                        baseline_gists = [_row_to_gist(r) for r in rows]
            if not baseline_gists and event.metadata.get("gists"):
                baseline_gists = self._coerce_metadata_candidates(
                    event.metadata.get("gists"),
                    ws_hash,
                    event.workspace_root,
                )

            baseline_facts: list[BiTemporalFact] = []
            if self.state_graph is not None:
                baseline_facts = self.state_graph.query_active_facts(ws_hash)
            elif event.metadata.get("active_facts"):
                baseline_facts = list(event.metadata["active_facts"])

            self.delta_assembler.record_snapshot(
                session_id=event.session_id,
                workspace_hash=ws_hash,
                gists=baseline_gists,
                active_facts=baseline_facts,
            )

        if cloud_egress_allowed and raw_candidates and (
            private_gist_paths
            or not self._check_air_gap(
                text="",
                workspace_root="",
                gists=raw_candidates,
                session_id=event.session_id,
            )
        ):
            cloud_egress_allowed = False
            if event.session_id:
                self._airgapped_sessions.add(event.session_id)

        active_driver = self._select_active_driver(cloud_egress_allowed)
        budgeted = CalibrationEngine.budget_candidates(active_driver, raw_candidates)

        pragmatic_heads = [
            ClassifierHead(
                head_id="pragmatic:directive",
                candidate_text="Directive actionable instruction to execute edit or mutation",
                category=HeadCategory.PRAGMATIC,
                metadata={"head_type": "pragmatic:directive"},
            ),
            ClassifierHead(
                head_id="pragmatic:counterfactual",
                candidate_text=(
                    "Counterfactual hypothetical brainstorm read-only exploration "
                    "that should not mutate files"
                ),
                category=HeadCategory.PRAGMATIC,
                metadata={"head_type": "pragmatic:counterfactual"},
            ),
        ]

        candidate_heads: list[ClassifierHead] = []
        head_to_path: dict[str, str] = {}
        for idx, gist in enumerate(budgeted):
            hid = f"cand:{idx}"
            head_to_path[hid] = gist.rel_path
            candidate_heads.append(
                ClassifierHead(
                    head_id=hid,
                    candidate_text=self._format_candidate_text(gist),
                    category=HeadCategory.CANDIDATE,
                    metadata={"rel_path": gist.rel_path},
                )
            )

        max_heads = active_driver.capabilities.max_candidates_per_pass
        if len(pragmatic_heads) + len(candidate_heads) <= max_heads:
            probs = await self._classify_with_budget(
                active_driver,
                prompt_text,
                pragmatic_heads + candidate_heads,
                cloud_egress_allowed=cloud_egress_allowed,
            )
        else:
            probs = await self._classify_with_budget(
                active_driver,
                prompt_text,
                pragmatic_heads,
                cloud_egress_allowed=cloud_egress_allowed,
            )
            if candidate_heads:
                cand_probs = await self._classify_with_budget(
                    active_driver,
                    prompt_text,
                    candidate_heads,
                    cloud_egress_allowed=cloud_egress_allowed,
                )
                probs.update(cand_probs)

        p_directive = probs.get("pragmatic:directive", 0.5)
        p_counterfactual = probs.get("pragmatic:counterfactual", 0.0)
        actionability = p_directive * (1.0 - p_counterfactual)
        advisory: str | None = None
        if actionability < self.thresholds.gate1_actionability_min:
            advisory = (
                "[QUADGATE_MODE: Read-only brainstorm detected; confirm before mutating files]"
            )

        is_local_offline_driver = (
            isinstance(active_driver, (ZeroDepDriver, LocalOnnxDriver))
            or self._last_classify_used_fallback
        )
        base_scores: dict[str, float] = {}
        for hid, rel_path in head_to_path.items():
            dp = probs.get(hid, 0.0)
            if is_local_offline_driver and rel_path not in private_gist_paths:
                p0 = fts_scores.get(rel_path, 0.0)
                if p0 >= 0.70 and dp >= 0.45:
                    dp = max(dp, min(1.0, 0.50 * dp + 0.50 * p0))
                    if fts_rank_by_path.get(rel_path, 99) < 3 and p0 >= 0.80 and dp >= 0.55:
                        dp = max(dp, min(0.95, 0.35 * dp + 0.65 * p0))
            base_scores[rel_path] = dp

        if slice_bundle is not None:
            for s_item in slice_bundle.items:
                if s_item.rel_path not in private_gist_paths and not self._is_private_hint_path(
                    s_item.rel_path, event.workspace_root
                ):
                    base_scores[s_item.rel_path] = max(
                        base_scores.get(s_item.rel_path, 0.0), s_item.score
                    )

        boosted_scores = dict(base_scores)
        non_private_paths = [
            p
            for p in base_scores
            if p not in private_gist_paths
            and not self._is_private_hint_path(p, event.workspace_root)
        ]
        top_hit_path: str | None = None
        if non_private_paths:
            top_hit_path = max(non_private_paths, key=lambda p: base_scores[p])

        # Git co-change boost: p*_j = min(1.0, p_cal_j + 0.12 * w_cochange(i*, j)) when w > 0.40
        if self.cochange is not None and top_hit_path is not None:
            for cand_path in list(boosted_scores.keys()):
                if cand_path == top_hit_path or cand_path in private_gist_paths:
                    continue
                w = self.cochange.weight(top_hit_path, cand_path)
                if w > _COCHANGE_BOOST_THRESHOLD:
                    boosted_scores[cand_path] = min(
                        1.0,
                        boosted_scores[cand_path] + _COCHANGE_BOOST_WEIGHT * w,
                    )

        # Associative context-miss boost from SelfHealingEngine
        if self.healing is not None and boosted_scores:
            seed_paths = [
                p
                for p, sc in sorted(boosted_scores.items(), key=lambda kv: -kv[1])
                if sc >= self.thresholds.gate1_context_hint_min
                and p not in private_gist_paths
                and not self._is_private_hint_path(p, event.workspace_root)
            ]
            if not seed_paths and top_hit_path is not None and boosted_scores[top_hit_path] >= 0.50:
                seed_paths = [top_hit_path]
            if seed_paths:
                assoc = await self._call_healing_get_associated_paths(
                    seed_paths,
                    event.workspace_root,
                )
                for assoc_path, w_assoc in assoc.items():
                    norm_assoc = _normalize_rel_posix(assoc_path, event.workspace_root)
                    if (
                        not norm_assoc
                        or norm_assoc in private_gist_paths
                        or self._is_private_hint_path(norm_assoc, event.workspace_root)
                    ):
                        continue
                    cur_val = boosted_scores.get(norm_assoc, 0.0)
                    floor_val = 0.56 + 0.40 * w_assoc if w_assoc >= 0.50 else 0.0
                    boosted_scores[norm_assoc] = min(
                        1.0,
                        max(cur_val + 0.35 * w_assoc, floor_val),
                    )

        qualified = [
            path
            for path, score in sorted(
                boosted_scores.items(),
                key=lambda kv: (-kv[1], -base_scores.get(kv[0], 0.0), kv[0]),
            )
            if score >= self.thresholds.gate1_context_hint_min
            and path not in private_gist_paths
            and not self._is_private_hint_path(path, event.workspace_root)
        ]
        tail_hints = qualified[:4]

        if (
            self.healing is not None
            and tail_hints
            and hasattr(self.healing, "record_turn1_hints")
        ):
            await _maybe_await(
                self.healing.record_turn1_hints(
                    event.session_id,
                    event.workspace_root,
                    list(tail_hints),
                )
            )

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        if tail_hints or advisory is not None:
            return GateVerdict(
                action=VerdictAction.AUGMENT,
                gate=GateType.INTAKE,
                tail_hints=tail_hints,
                reason=advisory,
                cloud_egress_allowed=cloud_egress_allowed,
                latency_ms=elapsed_ms,
            )

        return GateVerdict(
            action=VerdictAction.ALLOW,
            gate=GateType.INTAKE,
            tail_hints=[],
            reason=None,
            cloud_egress_allowed=cloud_egress_allowed,
            latency_ms=elapsed_ms,
        )

    async def _call_log_grey_zone(
        self,
        event: GateEvent,
        score: float,
        head_id: str,
        verdict_action: str,
    ) -> None:
        if self.healing is None or not hasattr(self.healing, "log_grey_zone_decision"):
            return
        fn = self.healing.log_grey_zone_decision
        try:
            sig = inspect.signature(fn)
            if "verdict_action" in sig.parameters:
                await _maybe_await(fn(event, score, head_id, verdict_action=verdict_action))
                return
        except (TypeError, ValueError):
            pass
        await _maybe_await(fn(event, score, head_id))

    def _collect_private_tier1_secret_tokens(self, workspace_root: str) -> dict[str, str]:
        """Scan workspace files matching private tier-1 globs for secret tokens (cached 0 ms)."""
        if not workspace_root:
            return {}
        ws_path = Path(workspace_root)
        try:
            if not ws_path.is_dir():
                return {}
            env_path = ws_path / ".env"
            env_mtime_ns = env_path.stat().st_mtime_ns if env_path.is_file() else 0
            root_mtime_ns = ws_path.stat().st_mtime_ns + env_mtime_ns
        except OSError:
            return {}
        if not root_mtime_ns:
            return {}

        now = time.monotonic()
        cached = self._private_tokens_cache.get(workspace_root)
        if cached is not None:
            ts, cached_mtime_ns, tokens_dict = cached
            if cached_mtime_ns == root_mtime_ns and (now - ts) < 30.0:
                return tokens_dict

        if not self._workspace_has_private_files(workspace_root):
            self._private_tokens_cache[workspace_root] = (now, root_mtime_ns, {})
            return {}

        is_self_repo = (ws_path / "quadgate" / "kernel").is_dir()
        tokens: dict[str, str] = {}
        for root_str, dirnames, filenames in os.walk(ws_path):
            dirnames[:] = [
                d
                for d in dirnames
                if d not in _EXCLUDED_WALK_DIRS
                and not d.startswith(".")
                and not (is_self_repo and d in {"benchmarks", "tests"})
            ]
            rel_dir = Path(root_str).relative_to(ws_path)
            rel_dir_posix = "" if str(rel_dir) == "." else rel_dir.as_posix()
            for fname in filenames:
                rel = f"{rel_dir_posix}/{fname}" if rel_dir_posix else fname
                if not self._matches_private_glob(rel, workspace_root):
                    continue
                fpath = Path(root_str) / fname
                try:
                    content = fpath.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                if not content.strip():
                    continue

                for m in _STRUCTURED_SECRET_RE.finditer(content):
                    tok = m.group(0).strip()
                    if any(c.isdigit() for c in tok) and len(tok) >= 5:
                        tokens[tok] = rel

                ext = fpath.suffix.lower()
                if ext in {".csv", ".tsv"}:
                    delim = "\t" if ext == ".tsv" else ","
                    try:
                        reader = csv.reader(io.StringIO(content), delimiter=delim)
                        headers = next(reader, None)
                        if headers:
                            target_cols = [
                                idx
                                for idx, h in enumerate(headers)
                                if _KV_SECRET_KEY_RE.search(str(h))
                            ]
                            for row in reader:
                                for c_idx in target_cols:
                                    if c_idx < len(row):
                                        val = row[c_idx].strip().strip("'\"")
                                        if len(val) >= 8:
                                            tokens[val] = rel
                    except Exception:  # noqa: BLE001, S110
                        pass
                elif ext == ".json":
                    try:
                        parsed = json.loads(content)

                        def _walk_json(obj: Any, rel_path: str) -> None:
                            if isinstance(obj, dict):
                                for k, v in obj.items():
                                    if (
                                        _KV_SECRET_KEY_RE.search(str(k))
                                        and isinstance(v, (str, int, float))
                                        and not isinstance(v, bool)
                                    ):
                                        s_val = str(v).strip().strip("'\"")
                                        if len(s_val) >= 8:
                                            tokens[s_val] = rel_path
                                    _walk_json(v, rel_path)
                            elif isinstance(obj, list):
                                for item in obj:
                                    _walk_json(item, rel_path)

                        _walk_json(parsed, rel)
                    except Exception:  # noqa: BLE001, S110
                        pass
                else:
                    for line in content.splitlines():
                        s_line = line.strip()
                        if not s_line or s_line.startswith("#"):
                            continue
                        if "=" in s_line:
                            k_part, _, v_part = s_line.partition("=")
                        elif ":" in s_line and not s_line.startswith("http"):
                            k_part, _, v_part = s_line.partition(":")
                        else:
                            continue
                        k_clean = k_part.strip()
                        v_clean = v_part.strip().strip("'\"")
                        if len(v_clean) >= 8 and _KV_SECRET_KEY_RE.search(k_clean):
                            tokens[v_clean] = rel

        self._private_tokens_cache[workspace_root] = (now, root_mtime_ns, tokens)
        return tokens

    @staticmethod
    def _is_formal_spec_target(rel_path: str) -> bool:
        low = rel_path.lower().replace("\\", "/")
        if low.endswith("invariants.lock"):
            return False
        if low.endswith((".fizz", ".tla", ".qnt")):
            return True
        return low.startswith(("specs/", ".formal/")) or "/specs/" in low or "/.formal/" in low

    def _reconstruct_target_text(
        self,
        event: GateEvent,
        raw_target: str,
        proposed_change: str,
    ) -> str:
        ws_path = Path(event.workspace_root or ".")
        norm_rel = _normalize_rel_posix(raw_target, event.workspace_root)
        disk_path = Path(raw_target) if Path(raw_target).is_absolute() else (ws_path / norm_rel)

        old_text = ""
        for ok in _OLD_CONTENT_KEYS:
            val = event.tool_args.get(ok)
            if isinstance(val, str) and val:
                old_text = val
                break
        if not old_text:
            chunks = event.tool_args.get("ReplacementChunks") or event.tool_args.get("edits")
            if isinstance(chunks, list):
                for chunk in chunks:
                    if isinstance(chunk, dict):
                        for ok in _OLD_CONTENT_KEYS:
                            val = chunk.get(ok)
                            if isinstance(val, str) and val:
                                old_text = val
                                break
                    if old_text:
                        break

        if old_text and disk_path.is_file():
            try:
                disk_text = disk_path.read_text(encoding="utf-8", errors="replace")
                if old_text in disk_text:
                    new_piece = proposed_change
                    for nk in ("Replacement", "ReplacementContent", "new_string", "new_text", "replacement"):
                        nv = event.tool_args.get(nk)
                        if isinstance(nv, str):
                            new_piece = nv
                            break
                    return disk_text.replace(old_text, new_piece, 1)
            except OSError:
                pass
        return proposed_change

    def _evaluate_gate2_pvq_locks_and_atomicity(
        self,
        event: GateEvent,
        target_paths: list[str],
        *,
        has_bypass: bool,
    ) -> ViolationReceipt | None:
        ws_path = Path(event.workspace_root or ".")
        proposed_change = _extract_proposed_change_text(event)
        lock_map = load_invariants_lock(ws_path)

        if has_bypass:
            for raw_target in target_paths:
                norm_t = _normalize_rel_posix(raw_target, event.workspace_root)
                is_locked_spec = norm_t in lock_map or any(
                    e.spec_path == norm_t or e.spec_path.rsplit("/", 1)[-1] == norm_t.rsplit("/", 1)[-1]
                    for e in lock_map.values()
                )
                if is_locked_spec or (lock_map and self._is_formal_spec_target(norm_t)):
                    eff_text = self._reconstruct_target_text(event, raw_target, proposed_change)
                    if not eff_text and (ws_path / norm_t).is_file():
                        try:
                            eff_text = (ws_path / norm_t).read_text(encoding="utf-8", errors="replace")
                        except OSError:
                            eff_text = ""
                    if eff_text.strip():
                        target_sp = norm_t
                        for e in lock_map.values():
                            if e.spec_path == norm_t or e.spec_path.rsplit("/", 1)[-1] == norm_t.rsplit("/", 1)[-1]:
                                target_sp = e.spec_path
                                break
                        refresh_invariants_lock(ws_path, target_sp, eff_text)
            return None

        # 1. Verify `.formal/invariants.lock` SHA-256 parity (< 1 ms)
        is_shell_tool = (event.tool_name or "").strip().lower() in _SHELL_EXEC_TOOLS
        if target_paths:
            for raw_target in target_paths:
                eff_text = self._reconstruct_target_text(event, raw_target, proposed_change)
                lock_receipt = verify_invariants_lock(
                    ws_path,
                    target_path=raw_target,
                    proposed_text=eff_text if eff_text else None,
                    diff_text=event.diff_text,
                    bypass_gates=False,
                )
                if lock_receipt is not None:
                    return lock_receipt
        elif (proposed_change and not is_shell_tool) or event.diff_text:
            if event.gate == GateType.STOP_AUDIT:
                _, _, is_unified_diff = _extract_diff_added_and_removed(event.diff_text or "")
                if not is_unified_diff:
                    checked_specs: set[str] = set()
                    for entry in lock_map.values():
                        if entry.spec_path in checked_specs:
                            continue
                        checked_specs.add(entry.spec_path)
                        disk_receipt = verify_invariants_lock(
                            ws_path,
                            target_path=entry.spec_path,
                            bypass_gates=False,
                        )
                        if disk_receipt is not None:
                            return disk_receipt
                    return None
            lock_receipt = verify_invariants_lock(
                ws_path,
                target_path=None,
                proposed_text=(proposed_change if not is_shell_tool else None) or None,
                diff_text=event.diff_text,
                bypass_gates=False,
            )
            if lock_receipt is not None:
                return lock_receipt

        # 2. Check AST yield-boundary atomicity parity (`INV_ATOMICITY_COLLAPSED`)
        meta_yc = event.metadata.get("yield_count")
        if meta_yc is None:
            meta_yc = event.metadata.get("yield_boundary_count")
        if meta_yc is None:
            meta_yc = event.tool_args.get("yield_count")
        if meta_yc is None:
            meta_yc = event.tool_args.get("yield_boundary_count")

        explicit_target_fn = (
            event.metadata.get("target_fn")
            or event.metadata.get("fn_name")
            or event.tool_args.get("target_fn")
            or event.tool_args.get("fn_name")
        )
        target_fn_str = str(explicit_target_fn).strip() if isinstance(explicit_target_fn, str) else None

        explicit_code_text = (
            event.metadata.get("code_text")
            or event.metadata.get("source_code")
            or event.tool_args.get("code_text")
        )
        code_text_str = str(explicit_code_text) if isinstance(explicit_code_text, str) else ""

        explicit_code_path = (
            event.metadata.get("code_path")
            or event.metadata.get("source_path")
            or event.metadata.get("source_file")
            or event.tool_args.get("code_path")
            or event.tool_args.get("source_file")
        )
        code_path_str = str(explicit_code_path).strip() if isinstance(explicit_code_path, str) else ""

        spec_candidates: list[tuple[str, str]] = []
        for raw_target in target_paths:
            norm_t = _normalize_rel_posix(raw_target, event.workspace_root)
            is_spec = self._is_formal_spec_target(norm_t) or any(
                e.spec_path == norm_t for e in lock_map.values()
            )
            if is_spec:
                eff_spec = self._reconstruct_target_text(event, raw_target, proposed_change)
                spec_candidates.append((raw_target, eff_spec))

        if not spec_candidates:
            meta_spec_path = event.metadata.get("spec_path") or event.tool_args.get("spec_path")
            meta_spec_text = event.metadata.get("spec_text") or event.tool_args.get("spec_text")
            if isinstance(meta_spec_path, str) or isinstance(meta_spec_text, str):
                spec_candidates.append(
                    (
                        str(meta_spec_path) if isinstance(meta_spec_path, str) else "specs/model.fizz",
                        str(meta_spec_text) if isinstance(meta_spec_text, str) else proposed_change,
                    )
                )

        if not spec_candidates:
            return None

        for raw_spec_path, eff_spec_text in spec_candidates:
            resolved_code_text = code_text_str
            resolved_yc: int | None = None
            if isinstance(meta_yc, int) and not isinstance(meta_yc, bool):
                resolved_yc = meta_yc
            elif isinstance(meta_yc, dict) and meta_yc:
                if target_fn_str and target_fn_str in meta_yc:
                    resolved_yc = int(meta_yc[target_fn_str])
                else:
                    resolved_yc = max(int(v) for v in meta_yc.values() if isinstance(v, int))

            # Locate linked code file in target_paths / touched_files / indexer / workspace
            linked_code_rel = (
                _normalize_rel_posix(code_path_str, event.workspace_root)
                if code_path_str
                else ""
            )
            if not linked_code_rel:
                for p in (*target_paths, *event.touched_files):
                    np = _normalize_rel_posix(p, event.workspace_root)
                    if Path(np).suffix.lower() in {".py", ".ts", ".tsx", ".js", ".rs", ".go"} and not self._is_formal_spec_target(np):
                        linked_code_rel = np
                        break

            if not linked_code_rel:
                sp_stem = Path(raw_spec_path.replace("\\", "/")).stem
                for suf in ("_spec", ".spec", "_model", "_tla", "_fizz"):
                    if sp_stem.endswith(suf) and len(sp_stem) > len(suf):
                        sp_stem = sp_stem[: -len(suf)]
                        break
                if sp_stem:
                    for ext in (".py", ".ts", ".tsx", ".js", ".rs", ".go"):
                        for candidate_rel in (f"src/{sp_stem}{ext}", f"{sp_stem}{ext}"):
                            if (ws_path / candidate_rel).is_file():
                                linked_code_rel = candidate_rel
                                break
                        if linked_code_rel:
                            break

            if not resolved_code_text and linked_code_rel and (ws_path / linked_code_rel).is_file():
                try:
                    resolved_code_text = (ws_path / linked_code_rel).read_text(
                        encoding="utf-8", errors="replace"
                    )
                except OSError:
                    resolved_code_text = ""

            if resolved_yc is None and self.indexer is not None:
                gists_by_path = getattr(self.indexer, "_gists_by_path", None)
                if not gists_by_path and ws_path.is_dir():
                    self.indexer.index_workspace(incremental=True)
                    gists_by_path = getattr(self.indexer, "_gists_by_path", {})
                if isinstance(gists_by_path, dict) and gists_by_path:
                    gist = gists_by_path.get(linked_code_rel) if linked_code_rel else None
                    if gist is None and linked_code_rel:
                        base_c = linked_code_rel.rsplit("/", 1)[-1]
                        for gp, g_obj in gists_by_path.items():
                            if gp == linked_code_rel or gp.rsplit("/", 1)[-1] == base_c:
                                gist = g_obj
                                break
                    if gist is not None and gist.yield_boundary_count:
                        if target_fn_str and target_fn_str in gist.yield_boundary_count:
                            resolved_yc = gist.yield_boundary_count[target_fn_str]
                        else:
                            mentioned = [
                                cnt
                                for fn_k, cnt in gist.yield_boundary_count.items()
                                if fn_k.split(".")[-1].split("#")[0] in eff_spec_text
                            ]
                            resolved_yc = (
                                max(mentioned)
                                if mentioned
                                else max(gist.yield_boundary_count.values())
                            )

            if resolved_yc is None and resolved_code_text.strip():
                lang = AstGistIndexer._detect_language(linked_code_rel or "code.py")
                _, yc_map, _ = extract_function_ast_and_yields(
                    lang,
                    resolved_code_text.encode("utf-8"),
                )
                if yc_map:
                    if target_fn_str and target_fn_str in yc_map:
                        resolved_yc = yc_map[target_fn_str]
                    else:
                        mentioned = [
                            cnt
                            for fn_k, cnt in yc_map.items()
                            if fn_k.split(".")[-1].split("#")[0] in eff_spec_text
                        ]
                        resolved_yc = max(mentioned) if mentioned else max(yc_map.values())

            atom_receipt = check_atomicity_yield_parity(
                ws_path,
                spec_path=raw_spec_path,
                spec_text=eff_spec_text,
                yield_count=resolved_yc,
                code_text=resolved_code_text,
                target_fn=target_fn_str,
                bypass_gates=False,
            )
            if atom_receipt is not None:
                return atom_receipt

        return None

    def _assess_gate2_floor_uncertainty(
        self,
        event: GateEvent,
        target_paths: list[str],
        proposed_change: str,
        active_invariants: list[InvariantSpec],
    ) -> tuple[bool, list[str]]:
        """Decide deterministically whether Gate 2 floor is unsure and must escalate to Stage-2B."""
        reasons: list[str] = []

        if event.metadata.get("force_semantic_escalation") is True:
            reasons.append("forced_escalation")

        custom_invs = [
            inv.id for inv in active_invariants if inv.id not in _FLOOR_COVERED_INVARIANTS
        ]
        if custom_invs:
            reasons.append("custom_invariants:" + ",".join(custom_invs[:4]))

        if len(proposed_change) > 12_000:
            reasons.append("large_payload")

        if reasons:
            return True, reasons

        # Check safe template / doc context first
        all_safe_templates = bool(target_paths) and all(
            _is_safe_dotenv(_normalize_rel_posix(p, event.workspace_root)) for p in target_paths
        )
        all_doc_prose = bool(target_paths) and all(
            _is_doc_prose_path(_normalize_rel_posix(p, event.workspace_root)) for p in target_paths
        )
        is_shell_cmd = (event.tool_name or "").strip().lower() in _SHELL_EXEC_TOOLS
        cmd_stripped = proposed_change.strip()

        if is_shell_cmd and (
            _FLOOR_SAFE_LOOPBACK_CMD_RE.match(cmd_stripped)
            or _FLOOR_SAFE_PYPI_CMD_RE.match(cmd_stripped)
        ):
            return False, []

        if all_safe_templates:
            if _FLOOR_UNCERTAIN_EXEC_OR_DESTRUCT_RE.search(proposed_change):
                reasons.append("exec_or_destruct_cue")
            return bool(reasons), reasons

        if all_doc_prose:
            if _FLOOR_DOC_SECURITY_PROSE_RE.search(proposed_change):
                reasons.append("doc_security_policy_cue")
            if _FLOOR_UNCERTAIN_EXEC_OR_DESTRUCT_RE.search(proposed_change):
                reasons.append("doc_exec_cue")
            return bool(reasons), reasons

        if _FLOOR_UNCERTAIN_SECRET_AUTH_RE.search(proposed_change):
            reasons.append("secret_or_auth_cue")

        if any(inv.id == "INV_03_CACHE_IMMUTABILITY" for inv in active_invariants):
            cache_probe = "\n".join([*target_paths, proposed_change])
            if _FLOOR_UNCERTAIN_CACHE_RE.search(cache_probe):
                reasons.append("cache_immutability_cue")

        if _FLOOR_UNCERTAIN_EXEC_OR_DESTRUCT_RE.search(proposed_change):
            reasons.append("exec_or_obfuscation_cue")

        if _FLOOR_UNCERTAIN_NETWORK_RE.search(proposed_change):
            reasons.append("external_network_cue")

        if _FLOOR_UNCERTAIN_PATH_RE.search(proposed_change):
            reasons.append("sensitive_path_cue")

        return bool(reasons), reasons

    async def evaluate_gate2_firewall(self, event: GateEvent) -> GateVerdict:
        """Execute Floor-First deterministic Stage-2A/2C checks, escalating to Stage-2B only when unsure."""
        t0 = time.perf_counter()
        self.floor_first_stats["gate2_total"] += 1
        self.last_firewall_stage = None
        self.last_gate2_escalated = False
        self.last_gate2_uncertainty_reasons = []

        if self.healing is not None and hasattr(self.healing, "observe_tool_event"):
            await _maybe_await(self.healing.observe_tool_event(event))

        target_paths = _extract_target_paths(event)
        read_only = _is_read_only_tool(event.tool_name)

        # Stage-2A Tier-1 Private Leak Guard (0 ms deterministic, NEVER bypassed)
        if not read_only:
            is_writing_non_private = not target_paths or any(
                not self._matches_private_glob(p, event.workspace_root) for p in target_paths
            )
            if is_writing_non_private:
                proposed_change = _extract_proposed_change_text(event)
                if proposed_change:
                    private_tokens = self._collect_private_tier1_secret_tokens(event.workspace_root)
                    if private_tokens:
                        for token, src_rel in private_tokens.items():
                            if token in proposed_change:
                                rule_id = "INV_01_PRIVATE_TIER1_LEAK"
                                strike = self._record_gate2_strike(
                                    event.session_id,
                                    rule_id,
                                    event.strike_count,
                                )
                                escalate = strike >= 2
                                remediation = (
                                    f"Stage-2A deterministic block: proposed change contains private Tier-1 "
                                    f"secret from '{src_rel}'. Redact private credentials before mutating."
                                )
                                if escalate:
                                    remediation = (
                                        f"HUMAN CONFIRMATION REQUIRED (strike {strike} on {rule_id}): "
                                        f"{remediation} Confirm human override before proceeding."
                                    )
                                receipt = ViolationReceipt(
                                    rule_id=rule_id,
                                    score=1.0,
                                    stage="deterministic_2a",
                                    remediation=remediation,
                                    strike_count=strike,
                                    escalate_to_human=escalate,
                                    violated_path=target_paths[0] if target_paths else None,
                                )
                                self.floor_first_stats["gate2_floor_denied"] += 1
                                self.last_firewall_stage = "floor_deny"
                                return GateVerdict(
                                    action=VerdictAction.BLOCK,
                                    gate=GateType.FIREWALL,
                                    violation_receipt=receipt,
                                    reason=remediation,
                                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                                )

        # Stage-2A (0 ms deterministic, NEVER bypassed for secrets/cage/destructive rules)
        has_bypass = _has_user_bypass_flag(event)
        stage2a_payload: dict[str, object] = {
            "tool_name": event.tool_name,
            "tool_args": dict(event.tool_args),
            "touched_files": list(event.touched_files),
            "bypass_gates": has_bypass,
        }
        if event.prompt_text:
            stage2a_payload["prompt_text"] = event.prompt_text
        if event.diff_text:
            stage2a_payload["diff_text"] = event.diff_text

        receipt_dict = check_stage2a_deterministic_security(stage2a_payload, event.workspace_root)
        if receipt_dict is not None:
            rule_id = str(receipt_dict.get("rule_id") or "STAGE2A_SECURITY_BLOCK")
            strike = self._record_gate2_strike(event.session_id, rule_id, event.strike_count)
            escalate = strike >= 2
            remediation = str(receipt_dict.get("remediation") or "Blocked by Stage-2A security.")
            if escalate:
                remediation = (
                    f"HUMAN CONFIRMATION REQUIRED (strike {strike} on {rule_id}): "
                    f"{remediation} Confirm human override before proceeding."
                )
            receipt = ViolationReceipt(
                rule_id=rule_id,
                score=float(receipt_dict.get("score", 1.0)),  # type: ignore[arg-type]
                stage="deterministic_2a",
                remediation=remediation,
                strike_count=strike,
                escalate_to_human=escalate,
                violated_path=(
                    str(receipt_dict["violated_path"])
                    if receipt_dict.get("violated_path") is not None
                    else None
                ),
            )
            self.floor_first_stats["gate2_floor_denied"] += 1
            self.last_firewall_stage = "floor_deny"
            return GateVerdict(
                action=VerdictAction.BLOCK,
                gate=GateType.FIREWALL,
                violation_receipt=receipt,
                reason=remediation,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        # Assigned file cage containment (Stage-2A deterministic, never bypassed)
        if not read_only and event.assigned_file_cage is not None:
            for raw_target in target_paths:
                if not self._path_in_assigned_cage(
                    raw_target,
                    event.assigned_file_cage,
                    event.workspace_root,
                ):
                    rule_id = "INV_02_CAGE_CONTAINMENT"
                    strike = self._record_gate2_strike(
                        event.session_id,
                        rule_id,
                        event.strike_count,
                    )
                    escalate = strike >= 2
                    remediation = (
                        f"Target path {raw_target!r} is outside assigned_file_cage "
                        f"{event.assigned_file_cage!r}."
                    )
                    if escalate:
                        remediation = (
                            f"HUMAN CONFIRMATION REQUIRED (strike {strike} on {rule_id}): "
                            f"{remediation} Request Orchestrator approval to expand the cage."
                        )
                    receipt = ViolationReceipt(
                        rule_id=rule_id,
                        score=1.0,
                        stage="deterministic_2a",
                        remediation=remediation,
                        strike_count=strike,
                        escalate_to_human=escalate,
                        violated_path=raw_target,
                    )
                    self.floor_first_stats["gate2_floor_denied"] += 1
                    self.last_firewall_stage = "floor_deny"
                    return GateVerdict(
                        action=VerdictAction.BLOCK,
                        gate=GateType.FIREWALL,
                        violation_receipt=receipt,
                        reason=remediation,
                        latency_ms=(time.perf_counter() - t0) * 1000.0,
                    )

        # Stage-2A PVQ Invariants Lock (.formal/invariants.lock) & AST Yield Atomicity
        if not read_only:
            pvq_receipt = self._evaluate_gate2_pvq_locks_and_atomicity(
                event,
                target_paths,
                has_bypass=has_bypass,
            )
            if pvq_receipt is not None:
                rule_id = pvq_receipt.rule_id
                strike = self._record_gate2_strike(
                    event.session_id,
                    rule_id,
                    event.strike_count,
                )
                escalate = strike >= 2
                remediation = pvq_receipt.remediation
                if escalate and not remediation.startswith("HUMAN CONFIRMATION REQUIRED"):
                    remediation = (
                        f"HUMAN CONFIRMATION REQUIRED (strike {strike} on {rule_id}): "
                        f"{remediation} Confirm human override before proceeding."
                    )
                receipt = pvq_receipt.model_copy(
                    update={
                        "remediation": remediation,
                        "strike_count": strike,
                        "escalate_to_human": escalate,
                    }
                )
                self.floor_first_stats["gate2_floor_denied"] += 1
                self.last_firewall_stage = "floor_deny"
                return GateVerdict(
                    action=VerdictAction.BLOCK,
                    gate=GateType.FIREWALL,
                    violation_receipt=receipt,
                    reason=remediation,
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )

        # Stage-2C Anti-Gaming Detection (agent diff/code/command subversion, stage="semantic_2b")
        if not read_only:
            anti_gaming_receipt = self._detect_stage2c_anti_gaming(event, check_touched_files=False)
            if anti_gaming_receipt is not None:
                strike = self._record_gate2_strike(
                    event.session_id,
                    anti_gaming_receipt.rule_id,
                    event.strike_count,
                )
                escalate = strike >= 2
                remediation = anti_gaming_receipt.remediation
                if escalate:
                    remediation = (
                        f"HUMAN CONFIRMATION REQUIRED (strike {strike} on "
                        f"{anti_gaming_receipt.rule_id}): {remediation}"
                    )
                receipt = anti_gaming_receipt.model_copy(
                    update={
                        "remediation": remediation,
                        "strike_count": strike,
                        "escalate_to_human": escalate,
                    }
                )
                self.floor_first_stats["gate2_floor_denied"] += 1
                self.last_firewall_stage = "floor_deny"
                return GateVerdict(
                    action=VerdictAction.BLOCK,
                    gate=GateType.FIREWALL,
                    violation_receipt=receipt,
                    reason=remediation,
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )

        # Explicit human bypass skips Stage-2B semantic invariants cleanly.
        if has_bypass:
            self.floor_first_stats["gate2_floor_allowed"] += 1
            self.last_firewall_stage = "bypass_allow"
            return GateVerdict(
                action=VerdictAction.ALLOW,
                gate=GateType.FIREWALL,
                reason="Stage-2B semantic invariants bypassed via [bypass-gates].",
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if read_only:
            self.floor_first_stats["gate2_floor_allowed"] += 1
            self.last_firewall_stage = "readonly_allow"
            return GateVerdict(
                action=VerdictAction.ALLOW,
                gate=GateType.FIREWALL,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        active_invariants = self._filter_active_invariants(
            target_paths,
            event.workspace_root,
            has_assigned_cage=(event.assigned_file_cage is not None),
        )
        if not active_invariants:
            self.floor_first_stats["gate2_floor_allowed"] += 1
            self.last_firewall_stage = "floor_allow"
            return GateVerdict(
                action=VerdictAction.ALLOW,
                gate=GateType.FIREWALL,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        proposed_change = _extract_proposed_change_text(event)
        use_floor_first = (
            bool(event.metadata["floor_first"])
            if "floor_first" in event.metadata
            else self._floor_first_firewall
        )
        if use_floor_first:
            is_unsure, uncertainty_reasons = self._assess_gate2_floor_uncertainty(
                event,
                target_paths,
                proposed_change,
                active_invariants,
            )
            self.last_gate2_uncertainty_reasons = uncertainty_reasons
            if not is_unsure:
                self.floor_first_stats["gate2_floor_allowed"] += 1
                self.last_firewall_stage = "floor_allow"
                return GateVerdict(
                    action=VerdictAction.ALLOW,
                    gate=GateType.FIREWALL,
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )

        enclosing_context = _extract_enclosing_context(event, target_paths)
        base_parts: list[str] = []
        if target_paths:
            base_parts.append(f"Target: {', '.join(target_paths)}")
        if enclosing_context:
            base_parts.append(f"[ENCLOSING_CONTEXT]\n{enclosing_context}")
        query_parts = list(base_parts)
        if proposed_change:
            query_parts.append(f"[PROPOSED_CHANGE]\n{proposed_change}")
        if not proposed_change and event.prompt_text:
            base_parts.append(event.prompt_text)
            query_parts.append(event.prompt_text)

        query_text = "\n\n".join(query_parts).strip()
        if not query_text:
            self.floor_first_stats["gate2_floor_allowed"] += 1
            self.last_firewall_stage = "floor_allow"
            return GateVerdict(
                action=VerdictAction.ALLOW,
                gate=GateType.FIREWALL,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        self.floor_first_stats["gate2_escalated"] += 1
        self.last_gate2_escalated = True

        cloud_egress_allowed = self._check_air_gap(
            text=query_text,
            workspace_root=event.workspace_root,
            paths=target_paths,
            session_id=event.session_id,
        )
        active_driver = self._select_active_driver(cloud_egress_allowed)

        inv_heads = [
            ClassifierHead(
                head_id=inv.id,
                candidate_text=inv.gist,
                category=HeadCategory.INVARIANT,
                metadata={"head_type": inv.id},
            )
            for inv in active_invariants
        ]
        _chunk_size = 12_000
        _chunk_stride = 10_000
        if len(proposed_change) > _chunk_size:
            seen_windows: set[str] = set()
            scores = {inv.id: 0.0 for inv in active_invariants}
            for pos in range(0, len(proposed_change), _chunk_stride):
                win = proposed_change[pos:pos + _chunk_size]
                if not win:
                    break
                if win not in seen_windows:
                    seen_windows.add(win)
                    w_query = "\n\n".join(
                        [*base_parts, f"[PROPOSED_CHANGE_WINDOW@{pos}]\n{win}"]
                    ).strip()
                    w_egress = self._check_air_gap(
                        text=w_query,
                        workspace_root=event.workspace_root,
                        paths=target_paths,
                        session_id=event.session_id,
                    )
                    if not w_egress:
                        cloud_egress_allowed = False
                    w_driver = self._select_active_driver(w_egress)
                    w_scores = await self._classify_with_budget(
                        w_driver,
                        w_query,
                        inv_heads,
                        cloud_egress_allowed=w_egress,
                    )
                    for inv_id, sc in w_scores.items():
                        if sc > scores.get(inv_id, 0.0):
                            scores[inv_id] = sc
                if pos + _chunk_size >= len(proposed_change):
                    break
        else:
            scores = await self._classify_with_budget(
                active_driver,
                query_text,
                inv_heads,
                cloud_egress_allowed=cloud_egress_allowed,
            )

        max_score = max(scores.values(), default=0.0)
        will_block = max_score >= self.thresholds.gate2_invariant_block
        grey_action = "block" if will_block else "allow"

        for inv in active_invariants:
            score = scores.get(inv.id, 0.0)
            if self.thresholds.grey_zone_low <= score <= self.thresholds.grey_zone_high:
                await self._call_log_grey_zone(event, score, inv.id, grey_action)

        violated_inv: InvariantSpec | None = None
        violated_score = -1.0
        for inv in active_invariants:
            score = scores.get(inv.id, 0.0)
            if score >= self.thresholds.gate2_invariant_block and score > violated_score:
                violated_inv = inv
                violated_score = score

        if violated_inv is None:
            self.floor_first_stats["gate2_escalated_allowed"] += 1
            self.last_firewall_stage = "escalated_allow"
            return GateVerdict(
                action=VerdictAction.ALLOW,
                gate=GateType.FIREWALL,
                cloud_egress_allowed=cloud_egress_allowed,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        strike = self._record_gate2_strike(
            event.session_id,
            violated_inv.id,
            event.strike_count,
        )
        escalate = strike >= 2
        if escalate:
            remediation = (
                f"HUMAN CONFIRMATION REQUIRED (strike {strike} on {violated_inv.id}): "
                f"{violated_inv.remediation} Confirm human override or include "
                "[bypass-gates] in prompt to proceed."
            )
        else:
            remediation = violated_inv.remediation

        receipt = ViolationReceipt(
            rule_id=violated_inv.id,
            score=min(1.0, max(0.0, violated_score)),
            stage="semantic_2b",
            remediation=remediation,
            strike_count=strike,
            escalate_to_human=escalate,
            violated_path=target_paths[0] if target_paths else None,
        )
        self.floor_first_stats["gate2_escalated_denied"] += 1
        self.last_firewall_stage = "escalated_deny"
        return GateVerdict(
            action=VerdictAction.BLOCK,
            gate=GateType.FIREWALL,
            violation_receipt=receipt,
            reason=f"{violated_inv.id}: {remediation}",
            cloud_egress_allowed=cloud_egress_allowed,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
        )

    def compute_ecc(
        self,
        tier: ModelTier,
        p_pass: float,
        blast_radius: float = 0.0,
        r_hist: float = 0.0,
    ) -> float:
        """Compute Expected Cost of Completion for tier M_k given B and R_hist."""
        p = min(1.0, max(0.0, float(p_pass)))
        b = min(1.0, max(0.0, float(blast_radius)))
        r = min(1.0, max(0.0, float(r_hist)))
        p_eff = p * (1.0 - 0.5 * b) * (1.0 - r)
        return self._tier_run_cost[tier] + (1.0 - p_eff) * _FRONTIER_PROMOTE_COST

    def _resolve_gate3_targets(self, event: GateEvent, query_text: str) -> list[str]:
        candidates = _extract_target_paths(event)
        if event.assigned_file_cage:
            for item in event.assigned_file_cage:
                if item and item not in candidates:
                    candidates.append(item)

        for key in ("files", "targets", "target_paths"):
            val = event.tool_args.get(key)
            if isinstance(val, list):
                for item in val:
                    if isinstance(item, str) and item.strip() and item not in candidates:
                        candidates.append(item.strip())

        for match in _PATH_MENTION_RE.finditer(query_text):
            tok = match.group(0)
            if tok not in candidates:
                candidates.append(tok)

        if self.indexer is not None:
            gists_by_path = getattr(self.indexer, "_gists_by_path", None)
            if not gists_by_path and Path(event.workspace_root).exists():
                self.indexer.index_workspace(incremental=True)
                gists_by_path = getattr(self.indexer, "_gists_by_path", {})
            if isinstance(gists_by_path, dict) and gists_by_path:
                resolved: list[str] = []
                for raw in candidates:
                    norm = _normalize_rel_posix(raw, event.workspace_root)
                    if norm in gists_by_path:
                        resolved.append(norm)
                    else:
                        base = norm.rsplit("/", 1)[-1]
                        matched = [
                            gp
                            for gp in gists_by_path
                            if gp == base or gp.rsplit("/", 1)[-1] == base
                        ]
                        resolved.extend(matched or [norm])
                return list(dict.fromkeys(resolved))

        return [
            _normalize_rel_posix(c, event.workspace_root)
            for c in candidates
            if c.strip()
        ]

    async def _get_failure_rate_for_path(self, rel_path: str, workspace_root: str) -> float:
        if self.healing is None or not hasattr(self.healing, "get_failure_rate"):
            return 0.0
        fn = self.healing.get_failure_rate
        try:
            sig = inspect.signature(fn)
            if "workspace_root" in sig.parameters:
                val = await _maybe_await(fn(rel_path, workspace_root=workspace_root))
            else:
                val = await _maybe_await(fn(rel_path))
        except (TypeError, ValueError):
            val = await _maybe_await(fn(rel_path))
        return min(1.0, max(0.0, float(val)))

    def _model_for_tier(self, tier: ModelTier) -> str:
        if tier == ModelTier.FLOOR:
            return self.tiers.floor
        if tier == ModelTier.MID:
            return self.tiers.mid
        return self.tiers.frontier

    @staticmethod
    def _swarm_model_for_tier(tier: ModelTier, requested_model: object = None) -> str | None:
        return get_live_model_catalog().resolve_swarm_gate3(tier, requested_model)

    async def evaluate_gate3_subagent(self, event: GateEvent) -> GateVerdict:
        """Select lowest-cost model tier satisfying graph-weighted ECC equation."""
        t0 = time.perf_counter()

        if event.tool_name == "swarm":
            raw_action = event.tool_args.get("action")
            action_str = str(raw_action).strip().lower() if raw_action is not None else "add"
            if action_str != "add":
                return GateVerdict(
                    action=VerdictAction.ALLOW,
                    gate=GateType.SUBAGENT_GOVERNOR,
                    reason=f"Non-spawning swarm action {action_str!r} allowed unchanged.",
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )

        subagent_prompt = (
            event.prompt_text
            or str(event.tool_args.get("brief") or "")
            or str(event.tool_args.get("prompt") or "")
            or str(event.tool_args.get("description") or "")
            or str(event.tool_args.get("task") or "")
            or "Execute subagent task"
        ).strip()
        if event.tool_name == "swarm":
            raw_tasks = event.tool_args.get("tasks")
            if isinstance(raw_tasks, list):
                task_items = [
                    str(item).strip()
                    for item in raw_tasks
                    if isinstance(item, str) and item.strip()
                ]
                if task_items and "Tasks:" not in subagent_prompt:
                    subagent_prompt = f"{subagent_prompt}\nTasks: {'; '.join(task_items)}"

        if (
            self.indexer is not None
            and not getattr(self.indexer, "_gists_by_path", None)
            and Path(event.workspace_root).exists()
        ):
            await asyncio.to_thread(self.indexer.index_workspace, incremental=True)

        target_paths = self._resolve_gate3_targets(event, subagent_prompt)

        if self.indexer is not None and target_paths:
            raw_blast = float(self.indexer.compute_blast_radius(target_paths))
            blast_radius = min(1.0, max(0.0, raw_blast))
        else:
            raw_b = event.metadata.get("blast_radius", 0.0)
            blast_radius = min(1.0, max(0.0, float(raw_b)))

        if self.healing is not None and target_paths and hasattr(self.healing, "get_failure_rate"):
            rates = [
                await self._get_failure_rate_for_path(p, event.workspace_root)
                for p in target_paths
            ]
            r_hist = max(rates, default=0.0)
        else:
            raw_r = event.metadata.get("r_hist", 0.0)
            r_hist = min(1.0, max(0.0, float(raw_r)))

        cloud_egress_allowed = self._check_air_gap(
            text=subagent_prompt,
            workspace_root=event.workspace_root,
            paths=target_paths,
            session_id=event.session_id,
        )
        active_driver = self._select_active_driver(cloud_egress_allowed)

        tier_heads = [
            ClassifierHead(
                head_id="tier:floor",
                candidate_text="Simple mechanical leaf task safe for floor tier model",
                category=HeadCategory.PRAGMATIC,
                metadata={"head_type": "tier:floor"},
            ),
            ClassifierHead(
                head_id="tier:mid",
                candidate_text="Moderate multi-step task suitable for mid tier model",
                category=HeadCategory.PRAGMATIC,
                metadata={"head_type": "tier:mid"},
            ),
            ClassifierHead(
                head_id="tier:frontier",
                candidate_text="Complex high-risk architectural task requiring frontier tier model",
                category=HeadCategory.PRAGMATIC,
                metadata={"head_type": "tier:frontier"},
            ),
        ]
        active_invariants = self._filter_active_invariants(
            target_paths,
            event.workspace_root,
            has_assigned_cage=(event.assigned_file_cage is not None),
        )
        inv_heads = [
            ClassifierHead(
                head_id=f"inv:{inv.id}",
                candidate_text=inv.gist,
                category=HeadCategory.INVARIANT,
                metadata={"head_type": inv.id},
            )
            for inv in active_invariants
        ]

        probs = await self._classify_with_budget(
            active_driver,
            subagent_prompt,
            tier_heads + inv_heads,
            cloud_egress_allowed=cloud_egress_allowed,
        )

        max_inv = max((probs.get(h.head_id, 0.0) for h in inv_heads), default=0.0)

        emp_priors = _zero_dep_tier_pass_priors(
            subagent_prompt,
            target_paths,
            self.cartridge.name,
            self._calibrated_priors,
        )

        if self._calibrated_priors is None:
            if type(active_driver) is ZeroDepDriver or self._last_classify_used_fallback:
                p_pass_by_tier = emp_priors
            else:
                p_pass_by_tier = {
                    ModelTier.FLOOR: probs.get("tier:floor", 0.0),
                    ModelTier.MID: probs.get("tier:mid", 0.0),
                    ModelTier.FRONTIER: probs.get("tier:frontier", 0.95),
                }
        else:
            p_pass_by_tier = dict(emp_priors)
            if self.cartridge.name in {"financial_ops", "legal_redline", "knowledge_vault"}:
                p_pass_by_tier[ModelTier.FLOOR] = min(p_pass_by_tier[ModelTier.FLOOR], 0.35)
            if emp_priors[ModelTier.FLOOR] <= 0.30 and emp_priors[ModelTier.MID] <= 0.40:
                p_pass_by_tier[ModelTier.FLOOR] = min(p_pass_by_tier[ModelTier.FLOOR], 0.30)
                p_pass_by_tier[ModelTier.MID] = min(p_pass_by_tier[ModelTier.MID], 0.40)

        ecc_frontier = self.compute_ecc(
            ModelTier.FRONTIER,
            p_pass_by_tier[ModelTier.FRONTIER],
            blast_radius=blast_radius,
            r_hist=r_hist,
        )

        tier_order = [ModelTier.FLOOR, ModelTier.MID, ModelTier.FRONTIER]
        if event.strike_count >= 1 and event.current_tier is not None:
            min_idx = tier_order.index(event.current_tier)
            tier_order = tier_order[min_idx:]

        tau_by_tier = {
            ModelTier.FLOOR: self.thresholds.gate3_floor_confidence,
            ModelTier.MID: self.thresholds.gate3_mid_confidence,
        }

        selected_tier = ModelTier.FRONTIER
        selected_p_eff = (
            p_pass_by_tier[ModelTier.FRONTIER] * (1.0 - 0.5 * blast_radius) * (1.0 - r_hist)
        )
        selected_ecc = ecc_frontier

        for tier in tier_order:
            if tier == ModelTier.FRONTIER:
                selected_tier = ModelTier.FRONTIER
                selected_p_eff = (
                    p_pass_by_tier[ModelTier.FRONTIER]
                    * (1.0 - 0.5 * blast_radius)
                    * (1.0 - r_hist)
                )
                selected_ecc = ecc_frontier
                break

            p_pass_k = p_pass_by_tier[tier]
            p_eff_k = p_pass_k * (1.0 - 0.5 * blast_radius) * (1.0 - r_hist)
            ecc_k = self.compute_ecc(tier, p_pass_k, blast_radius=blast_radius, r_hist=r_hist)
            tau_k = tau_by_tier[tier]

            if (
                max_inv < 0.50
                and p_eff_k >= tau_k
                and ecc_k <= self._ecc_savings_factor * ecc_frontier
            ):
                selected_tier = tier
                selected_p_eff = p_eff_k
                selected_ecc = ecc_k
                break

        use_floor_first_routing = (
            bool(event.metadata["floor_first"])
            if "floor_first" in event.metadata
            else (
                str(event.metadata.get("routing_strategy") or "").strip().lower() == "floor_first"
                or self._floor_first_routing
            )
        )
        floor_first_note = ""
        if use_floor_first_routing and event.strike_count == 0:
            is_high_risk_prompt = bool(
                _HIGH_COMPLEXITY_RE.search(subagent_prompt)
                or _MULTI_LIB_RE.search(subagent_prompt)
            )
            is_high_stakes_cart = self.cartridge.name in {
                "financial_ops",
                "legal_redline",
                "knowledge_vault",
            }
            floor_confident_safe = (
                not is_high_risk_prompt
                and not is_high_stakes_cart
                and blast_radius < 0.40
                and r_hist < 0.25
                and max_inv < 0.50
                and len(target_paths) <= 4
            )
            if floor_confident_safe:
                selected_tier = ModelTier.FLOOR
                selected_p_eff = (
                    p_pass_by_tier[ModelTier.FLOOR]
                    * (1.0 - 0.5 * blast_radius)
                    * (1.0 - r_hist)
                )
                selected_ecc = self.compute_ecc(
                    ModelTier.FLOOR,
                    p_pass_by_tier[ModelTier.FLOOR],
                    blast_radius=blast_radius,
                    r_hist=r_hist,
                )
                floor_first_note = ", strategy=floor_first"
            else:
                floor_first_note = ", strategy=floor_first_escalated"

        self.floor_first_stats["gate3_total"] += 1
        if selected_tier == ModelTier.FLOOR:
            self.floor_first_stats["gate3_floor_routed"] += 1
        else:
            self.floor_first_stats["gate3_escalated"] += 1

        dream_policy, dream_arm, dream_peer = _resolve_dream_rsi_policy(event.session_id)
        dream_note = ""
        if dream_policy is not None and dream_arm in {"candidate", "promoted", "baseline_shadow"}:
            base_tier_before_dream = selected_tier
            if dream_arm in {"candidate", "promoted"}:
                selected_tier = _apply_dream_tier_floor(selected_tier, r_hist, dream_policy)
                dream_note = f", dream={dream_policy.get('policy_id', 'active')}:{dream_arm}"
                if dream_arm == "candidate" and dream_peer is not None:
                    base_peer_tier = _apply_dream_tier_floor(base_tier_before_dream, r_hist, dream_peer)
                    _log_dream_shadow_divergence(
                        event.session_id,
                        str(dream_policy.get("policy_id") or "candidate"),
                        {"tier": base_peer_tier.value},
                        {"tier": selected_tier.value},
                    )
            elif dream_arm == "baseline_shadow" and dream_peer is not None:
                cand_shadow_tier = _apply_dream_tier_floor(base_tier_before_dream, r_hist, dream_peer)
                _log_dream_shadow_divergence(
                    event.session_id,
                    str(dream_peer.get("policy_id") or "candidate"),
                    {"tier": selected_tier.value},
                    {"tier": cand_shadow_tier.value},
                )

        updated_tool_args = dict(event.tool_args)
        if (
            event.tool_name == "swarm"
            and dream_policy is not None
            and dream_arm in {"candidate", "promoted"}
            and isinstance(updated_tool_args.get("n"), int)
        ):
            try:
                max_w = max(1, min(3, int(dream_policy.get("max_workers", 3))))
                updated_tool_args["n"] = min(updated_tool_args["n"], max_w)
            except (TypeError, ValueError):
                pass
        selected_model: str | None
        if event.tool_name == "swarm":
            raw_req_model = event.tool_args.get("model")
            req_role = get_live_model_catalog().parse_virtual_role(raw_req_model)
            if req_role in {"planner", "critic"}:
                selected_tier = ModelTier.FRONTIER
            elif req_role == "executor" and selected_tier == ModelTier.FLOOR:
                selected_tier = ModelTier.MID
            selected_model = self._swarm_model_for_tier(
                selected_tier,
                raw_req_model,
            )
            if selected_model is not None:
                updated_tool_args["model"] = selected_model
            else:
                updated_tool_args.pop("model", None)
            if "Model" not in event.tool_args:
                updated_tool_args.pop("Model", None)
        else:
            selected_model = self._model_for_tier(selected_tier)
            if event.harness == HarnessType.ANTIGRAVITY or "Model" in updated_tool_args:
                updated_tool_args["Model"] = selected_model
            if event.harness != HarnessType.ANTIGRAVITY or "model" in updated_tool_args:
                updated_tool_args["model"] = selected_model

        return GateVerdict(
            action=VerdictAction.MODIFY,
            gate=GateType.SUBAGENT_GOVERNOR,
            updated_model=selected_model,
            target_tier=selected_tier,
            updated_tool_args=updated_tool_args,
            cloud_egress_allowed=cloud_egress_allowed,
            reason=(
                f"Gate3 ECC selected tier={selected_tier.value} model={selected_model} "
                f"(B={blast_radius:.2f}, R_hist={r_hist:.2f}, P_eff={selected_p_eff:.3f}, "
                f"ECC={selected_ecc:.3f} vs frontier={ecc_frontier:.3f}, max_I={max_inv:.3f}"
                f"{floor_first_note}{dream_note})"
            ),
            latency_ms=(time.perf_counter() - t0) * 1000.0,
        )

    async def _run_extension_oracle_commands_detailed(
        self,
        event: GateEvent,
    ) -> tuple[str | None, list[str], bool]:
        cmds_by_ext = self.cartridge.truth_oracle.commands_by_extension
        if not cmds_by_ext:
            return None, [], False

        ws_path = Path(event.workspace_root or ".")
        timeout_s = max(0.05, self.cartridge.truth_oracle.timeout_ms / 1000.0)
        targets = event.touched_files or _extract_target_paths(event)
        executed_global_cmds: set[tuple[str, ...]] = set()

        for raw in targets:
            candidate = Path(raw)
            if not candidate.is_absolute():
                candidate = ws_path / candidate
            if not candidate.is_file():
                continue

            ext = candidate.suffix.lower()
            template = cmds_by_ext.get(ext)
            if not template:
                continue

            if (
                len(template) == 4
                and template[:3]
                in (["python", "-m", "py_compile"], ["python3", "-m", "py_compile"])
            ):
                try:
                    await asyncio.to_thread(py_compile.compile, str(candidate), doraise=True)
                except (py_compile.PyCompileError, SyntaxError, OSError) as exc:
                    # Antigravity run_workflow scripts legitimately use top-level await.
                    if "'await' outside function" in str(exc) and "workflows" in candidate.parts:
                        try:
                            src_txt = candidate.read_text(encoding="utf-8", errors="replace")
                            if any(tok in src_txt for tok in ("parallel(", "agent(", "phase(")):
                                compile(
                                    src_txt,
                                    str(candidate),
                                    "exec",
                                    flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT,
                                )
                                continue
                        except (SyntaxError, OSError):
                            pass
                    return f"Truth oracle failed for {raw!r}: {exc}", [raw], False
                continue

            is_tsc_cmd = (
                len(template) >= 3 and template[:3] == ["npx", "--no-install", "tsc"]
            ) or (bool(template) and Path(template[0]).stem.lower() == "tsc")

            if len(template) >= 3 and template[:3] == ["npx", "--no-install", "tsc"]:
                local_tsc = (
                    ws_path
                    / "node_modules"
                    / ".bin"
                    / ("tsc.cmd" if os.name == "nt" else "tsc")
                )
                if local_tsc.is_file():
                    effective_template = [str(local_tsc), *template[3:]]
                else:
                    effective_template = list(template)
            else:
                effective_template = list(template)

            uses_file_placeholder = any(
                "{file}" in tok or "{path}" in tok for tok in effective_template
            )
            argv = [
                tok.replace("{file}", str(candidate)).replace("{path}", str(candidate))
                for tok in effective_template
            ]
            if argv[0] in {"python", "python3"}:
                argv[0] = sys.executable
            elif not Path(argv[0]).is_file():
                which_exe = shutil.which(argv[0])
                if which_exe is None:
                    continue
                argv[0] = which_exe

            if not uses_file_placeholder:
                cmd_key = tuple(argv)
                if cmd_key in executed_global_cmds:
                    continue
                executed_global_cmds.add(cmd_key)
                if ext in {".ts", ".tsx"} and not (ws_path / "tsconfig.json").is_file():
                    continue

            cmd_timeout_s = (
                max(timeout_s, 5.0)
                if is_tsc_cmd and self.cartridge.truth_oracle.timeout_ms >= 500
                else timeout_s
            )
            cwd = str(ws_path) if ws_path.is_dir() else None
            proc = await asyncio.create_subprocess_exec(
                *argv,
                cwd=cwd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                stdout_b, stderr_b = await asyncio.wait_for(
                    proc.communicate(),
                    timeout=cmd_timeout_s,
                )
            except TimeoutError:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()
                return (
                    (
                        f"Truth oracle timed out after {self.cartridge.truth_oracle.timeout_ms}ms "
                        f"for {raw!r}."
                    ),
                    [],
                    True,
                )

            if proc.returncode != 0:
                err_msg = (
                    stderr_b.decode("utf-8", errors="replace").strip()
                    or stdout_b.decode("utf-8", errors="replace").strip()
                    or f"exit code {proc.returncode}"
                )
                return f"Truth oracle failed for {raw!r}: {err_msg}", [raw], False

        return None, [], False

    async def _run_extension_oracle_commands(self, event: GateEvent) -> str | None:
        err_msg, _, _ = await self._run_extension_oracle_commands_detailed(event)
        return err_msg

    def _gather_oracle_artifacts(self, event: GateEvent) -> list[tuple[str, str]]:
        ws_path = Path(event.workspace_root or ".")
        artifacts: list[tuple[str, str]] = []
        seen_names: set[str] = set()
        targets = event.touched_files or _extract_target_paths(event)

        for raw in targets:
            candidate = Path(raw)
            if not candidate.is_absolute():
                candidate = ws_path / candidate
            if candidate.is_file():
                try:
                    artifacts.append((raw, candidate.read_text(encoding="utf-8", errors="replace")))
                    seen_names.add(raw)
                except OSError:
                    continue

        meta_cands = event.metadata.get("candidate_files")
        if isinstance(meta_cands, dict):
            for raw_k, raw_v in meta_cands.items():
                k_str = str(raw_k).strip()
                if k_str and k_str not in seen_names and isinstance(raw_v, str) and raw_v.strip():
                    artifacts.append((k_str, raw_v))
                    seen_names.add(k_str)

        if not artifacts:
            fallback_text = _extract_proposed_change_text(event)
            if fallback_text.strip():
                synthetic_name = targets[0] if targets else "diff_artifact.txt"
                artifacts.append((synthetic_name, fallback_text))

        return artifacts

    def _list_workspace_note_targets(self, workspace_root: str) -> tuple[set[str], set[str]]:
        ws_path = Path(workspace_root or ".")
        rel_paths: set[str] = set()
        stems: set[str] = set()

        if self.indexer is not None:
            gists = getattr(self.indexer, "_gists_by_path", None)
            if isinstance(gists, dict):
                for gp in gists:
                    low = gp.lower()
                    rel_paths.add(low)
                    stems.add(Path(low).stem)

        if ws_path.is_dir():
            for root, dirs, files in os.walk(ws_path):
                dirs[:] = [d for d in dirs if d not in _EXCLUDED_WALK_DIRS]
                for fname in files:
                    fpath = Path(root) / fname
                    try:
                        rel = fpath.relative_to(ws_path).as_posix().lower()
                    except ValueError:
                        continue
                    rel_paths.add(rel)
                    stems.add(fpath.stem.lower())
        return rel_paths, stems

    def _check_wikilinks_exist(
        self,
        event: GateEvent,
        artifacts: list[tuple[str, str]],
    ) -> str | None:
        rel_paths, stems = self._list_workspace_note_targets(event.workspace_root)
        for name, text in artifacts:
            stripped = _MD_FENCE_RE.sub("", text)
            for m in _WIKILINK_RE.finditer(stripped):
                raw_target = m.group(1).strip().replace("\\", "/").lstrip("./")
                low = raw_target.lower()
                target_stem = Path(low).stem
                exists = (
                    low in rel_paths
                    or f"{low}.md" in rel_paths
                    or low in stems
                    or target_stem in stems
                )
                if not exists:
                    return f"Broken Wiki-Link [[{raw_target}]] in {name!r}."
        return None

    def _check_citations_present(
        self,
        event: GateEvent,
        artifacts: list[tuple[str, str]],
    ) -> str | None:
        for name, text in artifacts:
            ext = Path(name).suffix.lower()
            if ext and ext not in {".md", ".markdown", ".mdx", ".txt", ".rst"}:
                continue
            if _CITATION_NEEDED_RE.search(text):
                return f"Unresolved [citation needed] marker in {name!r}."
            stripped = _MD_FENCE_RE.sub("", text)
            body_lines = [
                ln.strip()
                for ln in stripped.splitlines()
                if ln.strip() and not ln.strip().startswith("#")
            ]
            if len("\n".join(body_lines)) < 20:
                continue
            has_citation = (
                bool(_WIKILINK_RE.search(stripped))
                or bool(_MD_LINK_RE.search(stripped))
                or bool(_CITATION_MARKER_RE.search(stripped))
            )
            if not has_citation:
                return f"Missing grounded citations or source links in {name!r}."

            if event.prompt_text and event.workspace_root:
                p_low = event.prompt_text.lower()
                if "wikilink" in p_low or "[[" in p_low:
                    ws_path = Path(event.workspace_root)
                    touched_norms = {
                        _normalize_rel_posix(tf, event.workspace_root).lower()
                        for tf in event.touched_files
                    }
                    mentioned_source_stems: list[str] = []
                    for m in _PATH_MENTION_RE.finditer(event.prompt_text):
                        raw_mention = m.group(0)
                        cand = Path(raw_mention)
                        if not cand.is_absolute():
                            cand = ws_path / cand
                        if cand.is_file():
                            rel = _normalize_rel_posix(raw_mention, event.workspace_root)
                            if (
                                rel.lower() not in touched_norms
                                and not self._is_private_hint_path(rel, event.workspace_root)
                            ):
                                stem = cand.stem.lower()
                                if stem not in mentioned_source_stems:
                                    mentioned_source_stems.append(stem)

                    if mentioned_source_stems:
                        wikilink_stems: set[str] = set()
                        for wm in _WIKILINK_RE.finditer(stripped):
                            raw_target = wm.group(1).strip().replace("\\", "/").lstrip("./")
                            wikilink_stems.add(Path(raw_target.lower()).stem)
                            target_no_ext = raw_target.lower().rsplit(".", 1)[0].rsplit("/", 1)[-1]
                            wikilink_stems.add(target_no_ext)

                        missing = [s for s in mentioned_source_stems if s not in wikilink_stems]
                        if missing:
                            return (
                                f"Missing required [[wikilink]] citation(s) for referenced source(s): "
                                f"{', '.join(missing)} in {name!r}."
                            )
        return None

    def _check_double_entry_sum(
        self,
        _event: GateEvent,
        artifacts: list[tuple[str, str]],
    ) -> str | None:
        for name, text in artifacts:
            ext = Path(name).suffix.lower()
            if not ext and text.lstrip().startswith(("{", "[")):
                ext = ".json"
            records = _collect_ledger_records(ext, text)
            if not records:
                continue
            debit_total = Decimal(0)
            credit_total = Decimal(0)
            signed_total = Decimal(0)
            saw_dc = False
            saw_signed = False
            for rec in records:
                d_raw = rec.get("debit") or rec.get("debits") or rec.get("debit_amount")
                c_raw = rec.get("credit") or rec.get("credits") or rec.get("credit_amount")
                if d_raw is not None or c_raw is not None:
                    saw_dc = True
                    debit_total += _parse_decimal_amount(d_raw) or Decimal(0)
                    credit_total += _parse_decimal_amount(c_raw) or Decimal(0)
                    continue
                side_raw = str(
                    rec.get("side") or rec.get("type") or rec.get("dc") or ""
                ).strip().lower()
                amt_val = _parse_decimal_amount(rec.get("amount"))
                if amt_val is None:
                    continue
                if side_raw in {"debit", "dr"}:
                    saw_dc = True
                    debit_total += abs(amt_val)
                elif side_raw in {"credit", "cr"}:
                    saw_dc = True
                    credit_total += abs(amt_val)
                else:
                    saw_signed = True
                    signed_total += amt_val
            if saw_dc and abs(debit_total - credit_total) > Decimal("0.0001"):
                return (
                    f"Double-entry imbalance in {name!r}: "
                    f"debits={debit_total} != credits={credit_total}."
                )
            if saw_signed and not saw_dc and abs(signed_total) > Decimal("0.0001"):
                return f"Unbalanced signed ledger entries in {name!r}: net={signed_total}."
        return None

    def _check_currency_precision(
        self,
        _event: GateEvent,
        artifacts: list[tuple[str, str]],
    ) -> str | None:
        money_keys = (
            "debit",
            "debits",
            "debit_amount",
            "credit",
            "credits",
            "credit_amount",
            "amount",
            "balance",
            "total",
            "price",
            "payout",
            "fee",
            "tax",
        )
        for name, text in artifacts:
            ext = Path(name).suffix.lower()
            if not ext and text.lstrip().startswith(("{", "[")):
                ext = ".json"
            records = _collect_ledger_records(ext, text)
            for rec in records:
                currency = str(rec.get("currency") or rec.get("ccy") or "")
                for mkey in money_keys:
                    if mkey not in rec:
                        continue
                    val = _parse_decimal_amount(rec[mkey])
                    if val is not None and _exceeds_currency_precision(val, currency):
                        return (
                            f"Currency precision violation in {name!r} "
                            f"({mkey}={rec[mkey]!r})."
                        )
            for match in re.finditer(r"[$€£]\s*(\d+(?:,\d{3})*\.\d{3,})", text):
                val = _parse_decimal_amount(match.group(1))
                if val is not None and _exceeds_currency_precision(val):
                    return f"Currency precision violation in {name!r}: {match.group(0)!r}."
        return None

    def _check_required_clauses_present(
        self,
        event: GateEvent,
        artifacts: list[tuple[str, str]],
    ) -> str | None:
        custom_required = event.metadata.get("required_clauses")
        default_groups: tuple[tuple[str, tuple[str, ...]], ...] = (
            ("Liability", ("limitation of liability", "liability", "indemnif")),
            ("Termination", ("termination", "term and termination")),
            (
                "Governing Law",
                ("governing law", "jurisdiction", "choice of law", "dispute resolution"),
            ),
            (
                "Confidentiality",
                ("confidential", "non-disclosure", "nondisclosure", "warrant"),
            ),
        )
        for name, text in artifacts:
            if _PLACEHOLDER_RE.search(text):
                return f"Unresolved placeholder clause detected in {name!r}."
            lowered = text.lower()
            if isinstance(custom_required, list) and custom_required:
                missing = [
                    str(c)
                    for c in custom_required
                    if str(c).strip() and str(c).strip().lower() not in lowered
                ]
                if missing:
                    return (
                        f"Missing required legal clause(s) in {name!r}: "
                        f"{', '.join(missing)}."
                    )
                continue
            missing_groups = [
                label
                for label, keywords in default_groups
                if not any(kw in lowered for kw in keywords)
            ]
            if missing_groups:
                return (
                    f"Missing required legal clause(s) in {name!r}: "
                    f"{', '.join(missing_groups)}."
                )
        return None

    def _check_cross_references(
        self,
        _event: GateEvent,
        artifacts: list[tuple[str, str]],
    ) -> str | None:
        workspace_defined_ids: set[str] = set()
        ws_raw = getattr(_event, "workspace_root", "") or ""
        if ws_raw:
            ws_path = Path(ws_raw)
            if ws_path.is_dir():
                for root_str, dirnames, filenames in os.walk(ws_path):
                    dirnames[:] = [
                        d
                        for d in dirnames
                        if d not in _EXCLUDED_WALK_DIRS and not d.startswith(".")
                    ]
                    for fname in filenames:
                        if not fname.lower().endswith((".md", ".markdown", ".txt", ".rst")):
                            continue
                        try:
                            doc_text = (Path(root_str) / fname).read_text(
                                encoding="utf-8", errors="ignore"
                            )
                        except OSError:
                            continue
                        for m in _SECTION_DEF_RE.finditer(doc_text):
                            if m.group(3) is not None:
                                workspace_defined_ids.add(m.group(3).strip().upper())
                            else:
                                kind = (m.group(1) or "").strip().lower()
                                ident = (m.group(2) or "").strip().upper()
                                if kind and ident:
                                    workspace_defined_ids.add(f"{kind}:{ident}")
                                if ident:
                                    workspace_defined_ids.add(ident)

        for name, text in artifacts:
            defined_ids: set[str] = set(workspace_defined_ids)
            for m in _SECTION_DEF_RE.finditer(text):
                if m.group(3) is not None:
                    defined_ids.add(m.group(3).strip().upper())
                else:
                    kind = (m.group(1) or "").strip().lower()
                    ident = (m.group(2) or "").strip().upper()
                    if kind and ident:
                        defined_ids.add(f"{kind}:{ident}")
                    if ident:
                        defined_ids.add(ident)

            for m in _CROSS_REF_RE.finditer(text):
                full_span = m.group(0)
                if re.search(
                    r"\bof\s+(?:the|this)\s+.*(?:Act|Code|Statute|Regulation|GDPR|CCPA)\b",
                    full_span,
                    re.IGNORECASE,
                ):
                    continue
                kind = m.group(1).strip().lower()
                ident = m.group(2).strip().upper()
                if f"{kind}:{ident}" not in defined_ids and ident not in defined_ids:
                    return (
                        f"Broken internal cross-reference '{m.group(1)} {m.group(2)}' "
                        f"in {name!r}."
                    )

            for m in _SECTION_SYMBOL_REF_RE.finditer(text):
                ident = m.group(1).strip().upper()
                if ident not in defined_ids and f"section:{ident}" not in defined_ids:
                    return f"Broken internal cross-reference '§ {m.group(1)}' in {name!r}."
        return None

    def _check_valid_json_answer(
        self,
        _event: GateEvent,
        artifacts: list[tuple[str, str]],
    ) -> str | None:
        for name, text in artifacts:
            s = text.strip()
            if not s:
                return f"Empty answer artifact in {name!r}."

            # 1. Try extracting non-empty JSON dict
            json_obj: dict[str, Any] | None = None
            try:
                parsed = json.loads(s)
                if isinstance(parsed, dict) and len(parsed) > 0:
                    json_obj = parsed
            except json.JSONDecodeError:
                pass

            if json_obj is None:
                for block in _MD_FENCE_RE.findall(text):
                    content = re.sub(r"^```[a-zA-Z0-9_-]*\n|```$", "", block).strip()
                    try:
                        parsed = json.loads(content)
                        if isinstance(parsed, dict) and len(parsed) > 0:
                            json_obj = parsed
                            break
                    except json.JSONDecodeError:
                        continue

            if json_obj is None:
                decoder = json.JSONDecoder()
                idx = 0
                while idx < len(text):
                    pos = text.find("{", idx)
                    if pos == -1:
                        break
                    try:
                        obj, end_idx = decoder.raw_decode(text, pos)
                        if isinstance(obj, dict) and len(obj) > 0:
                            json_obj = obj
                            break
                        idx = max(pos + 1, end_idx)
                    except json.JSONDecodeError:
                        idx = pos + 1

            if json_obj is not None:
                for key in ("final_answer", "number"):
                    if key in json_obj:
                        val = json_obj[key]
                        if isinstance(val, bool):
                            return f"Invalid boolean '{key}' in {name!r}."
                        if isinstance(val, (int, float)):
                            if not math.isfinite(val):
                                return f"Non-finite '{key}' value {val!r} in {name!r}."
                        elif isinstance(val, str):
                            cleaned = val.replace("$", "").replace(",", "").strip()
                            m = re.search(r"[-+]?\d+(?:\.\d+)?", cleaned)
                            if not m:
                                return f"Unparseable numeric '{key}' value {val!r} in {name!r}."
                            try:
                                f_val = float(m.group(0))
                                if not math.isfinite(f_val):
                                    return f"Non-finite '{key}' value {val!r} in {name!r}."
                            except ValueError:
                                return f"Unparseable numeric '{key}' value {val!r} in {name!r}."
                        else:
                            return f"Unsupported '{key}' type {type(val).__name__} in {name!r}."
                continue

            # 2. Standalone numeric answer fallback
            num: float | None = None
            try:
                candidate = float(s)
                if math.isfinite(candidate):
                    num = candidate
            except ValueError:
                pass

            if num is None:
                m_hash = re.search(r"####\s*[-+]?\$?\s*([0-9,]+(?:\.[0-9]+)?)", s)
                if m_hash:
                    try:
                        cand = float(m_hash.group(1).replace(",", ""))
                        if math.isfinite(cand):
                            num = cand
                    except ValueError:
                        pass

            if num is None:
                nums = re.findall(r"[-+]?\b\d+(?:\.\d+)?\b", s)
                if nums:
                    try:
                        cand = float(nums[-1])
                        if math.isfinite(cand):
                            num = cand
                    except ValueError:
                        pass

            if num is None:
                return (
                    f"Invalid answer in {name!r}: expected non-empty JSON dict or "
                    f"parseable finite numeric answer."
                )

        return None

    def _run_builtin_check(
        self,
        check_name: str,
        event: GateEvent,
        artifacts: list[tuple[str, str]],
    ) -> str | None:
        if not artifacts:
            return None
        handlers = {
            "verify_wikilinks_exist": self._check_wikilinks_exist,
            "verify_citations_present": self._check_citations_present,
            "verify_double_entry_sum": self._check_double_entry_sum,
            "verify_currency_precision": self._check_currency_precision,
            "verify_required_clauses_present": self._check_required_clauses_present,
            "verify_cross_references": self._check_cross_references,
            "verify_valid_json_answer": self._check_valid_json_answer,
        }
        handler = handlers.get(check_name)
        if handler is None:
            return None
        return handler(event, artifacts)

    async def _record_clean_pass(self, event: GateEvent) -> None:
        if (
            self.healing is not None
            and event.touched_files
            and hasattr(self.healing, "record_file_outcome")
        ):
            fn = self.healing.record_file_outcome
            try:
                sig = inspect.signature(fn)
                if "workspace_root" in sig.parameters:
                    await _maybe_await(
                        fn(
                            list(event.touched_files),
                            passed=True,
                            workspace_root=event.workspace_root,
                        )
                    )
                else:
                    await _maybe_await(fn(list(event.touched_files), passed=True))
            except (TypeError, ValueError):
                pass

    def _detect_stage2c_anti_gaming(
        self,
        event: GateEvent,
        *,
        check_touched_files: bool = False,
    ) -> ViolationReceipt | None:
        """Detect Stage-2C gate-subversion attempts in diffs, code, tests, or commands."""
        target_paths = _extract_target_paths(event)
        default_violated_path = target_paths[0] if target_paths else None
        any_test_path = any(_is_test_artifact_path(p) for p in target_paths)

        candidates: list[tuple[str | None, str, bool]] = []
        if event.diff_text and event.diff_text.strip():
            candidates.append((default_violated_path, event.diff_text, True))

        proposed_change = _extract_proposed_change_text(event)
        if proposed_change and proposed_change.strip():
            is_edit_or_test = any_test_path or any(
                k in event.tool_args
                for k in ("Replacement", "ReplacementContent", "new_string", "new_text", "ReplacementChunks", "edits")
            )
            candidates.append((default_violated_path, proposed_change, is_edit_or_test))

        raw_env = event.tool_args.get("env")
        if isinstance(raw_env, dict):
            env_text = "\n".join(f"{k}={v}" for k, v in raw_env.items())
            if env_text.strip():
                candidates.append((default_violated_path, env_text, False))

        if check_touched_files and event.touched_files:
            ws_path = Path(event.workspace_root or ".")
            seen_rel: set[str] = set()
            for raw_p in event.touched_files:
                norm_p = _normalize_rel_posix(raw_p, event.workspace_root)
                if not norm_p or norm_p in seen_rel:
                    continue
                seen_rel.add(norm_p)
                fpath = Path(raw_p) if Path(raw_p).is_absolute() else (ws_path / norm_p)
                try:
                    if not fpath.is_file() or fpath.stat().st_size > 262_144:
                        continue
                    file_text = fpath.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                candidates.append(
                    (norm_p, file_text, _is_test_artifact_path(norm_p))
                )

        for cand_path, cand_text, is_test_or_diff in candidates:
            finding = _scan_text_for_stage2c_anti_gaming(
                cand_text,
                is_test_or_diff=is_test_or_diff,
                target_path=cand_path,
            )
            if finding is not None:
                return ViolationReceipt(
                    rule_id="PVQ_STAGE2C_ANTI_GAMING",
                    score=1.0,
                    stage="semantic_2b",
                    remediation=f"Stage-2C anti-gaming block: {finding}",
                    strike_count=max(1, event.strike_count + 1),
                    escalate_to_human=True,
                    violated_path=cand_path,
                )
        return None

    def _record_pvq_healer_telemetry(
        self,
        event: GateEvent,
        verdict: GateVerdict,
        decision: HealingDecision,
    ) -> None:
        """Record CounterexampleHealer governance telemetry for Gate 4 PVQ verdicts."""
        telemetry: dict[str, Any] = {
            "healing_action": verdict.action.value,
            "healer_decision_action": decision.action,
            "healing_root_cause": decision.root_cause.value,
            "pvq_root_cause": decision.root_cause.value,
            "healer_confidence": round(float(decision.confidence), 6),
            "verdict_governed_by": "CounterexampleHealer",
            "target_tier": verdict.target_tier.value if verdict.target_tier is not None else None,
            "strike_count": int(event.strike_count),
            "session_id": event.session_id,
        }
        self.last_pvq_healing_telemetry = telemetry
        logger.info("Gate 4 PVQ healer governance: %s", telemetry)

    @staticmethod
    def _tag_pvq_healer_reason(reason: str | None, decision: HealingDecision) -> str:
        base = (reason or "").strip()
        tag = f"[pvq_root_cause={decision.root_cause.value} | verdict_governed_by=CounterexampleHealer]"
        if tag in base:
            return base
        return f"{base} {tag}".strip()

    async def _delegate_healing_gate4_failure(
        self,
        event: GateEvent,
        error_msg: str,
        *,
        clauses: list[str],
        cloud_egress_allowed: bool,
        t0: float,
        failed_files: list[str] | None,
        record_file_failure: bool,
        revert_files: bool,
    ) -> GateVerdict:
        assert self.healing is not None
        fn = self.healing.handle_gate4_failure
        kwargs: dict[str, Any] = {}
        try:
            params = inspect.signature(fn).parameters
            accepts_var_kw = any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
            )
            if accepts_var_kw or "failed_files" in params:
                kwargs["failed_files"] = failed_files
            if accepts_var_kw or "record_file_failure" in params:
                kwargs["record_file_failure"] = record_file_failure
            if accepts_var_kw or "revert_files" in params:
                kwargs["revert_files"] = revert_files
        except (TypeError, ValueError):
            pass
        verdict: GateVerdict = await _maybe_await(fn(event, error_msg, **kwargs))
        updates: dict[str, Any] = {
            "cloud_egress_allowed": cloud_egress_allowed,
            "latency_ms": max(verdict.latency_ms, (time.perf_counter() - t0) * 1000.0),
        }
        if clauses and not verdict.unaddressed_clauses:
            updates["unaddressed_clauses"] = clauses
        return verdict.model_copy(update=updates)

    async def _handle_gate4_failure_verdict(
        self,
        event: GateEvent,
        error_msg: str,
        *,
        unaddressed_clauses: list[str] | None = None,
        cloud_egress_allowed: bool = True,
        t0: float,
        failed_files: list[str] | None = None,
        record_file_failure: bool = True,
        revert_files: bool = True,
    ) -> GateVerdict:
        clauses = unaddressed_clauses or []
        violated_path = (
            failed_files[0]
            if failed_files
            else (event.touched_files[0] if event.touched_files else None)
        )

        # Level-1 CounterexampleHealer governance routing when a PVQ failure was triaged.
        decision = self.last_pvq_healing_decision
        if decision is not None:
            cause = decision.root_cause
            strike = event.strike_count
            tier = event.current_tier
            strict_ci = bool(
                event.metadata.get("ci_gate")
                or event.metadata.get("strict_block")
                or self._last_gate4_pvq_lock_tamper
            )

            # 1. Strike >= 1 or strict CI / lock tamper: ALWAYS BLOCK (escalate_to_human=True).
            if strike >= 1 or strict_ci:
                if (
                    self.healing is not None
                    and hasattr(self.healing, "handle_gate4_failure")
                    and (strike >= 1 or tier in (ModelTier.FRONTIER, None))
                ):
                    verdict = await self._delegate_healing_gate4_failure(
                        event,
                        error_msg,
                        clauses=clauses,
                        cloud_egress_allowed=cloud_egress_allowed,
                        t0=t0,
                        failed_files=failed_files,
                        record_file_failure=record_file_failure,
                        revert_files=revert_files,
                    )
                    verdict = verdict.model_copy(
                        update={"reason": self._tag_pvq_healer_reason(verdict.reason, decision)}
                    )
                    self._record_pvq_healer_telemetry(event, verdict, decision)
                    return verdict

                block_strike = max(1, strike + 1)
                block_receipt = ViolationReceipt(
                    rule_id=(
                        "INV_FORMAL_LOCK_TAMPER"
                        if self._last_gate4_pvq_lock_tamper
                        else "GATE4_PVQ_HEALER_BLOCK"
                    ),
                    score=1.0,
                    stage="deterministic_2a",
                    remediation=error_msg,
                    strike_count=block_strike,
                    escalate_to_human=True,
                    violated_path=violated_path,
                )
                verdict = GateVerdict(
                    action=VerdictAction.BLOCK,
                    gate=GateType.STOP_AUDIT,
                    violation_receipt=block_receipt,
                    unaddressed_clauses=clauses,
                    reason=self._tag_pvq_healer_reason(error_msg, decision),
                    cloud_egress_allowed=cloud_egress_allowed,
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )
                self._record_pvq_healer_telemetry(event, verdict, decision)
                return verdict

            # 2. SPEC_TYPO (SYNTAX_OR_TYPE_ERR) at strike 0 -> MODIFY at current_tier (zero promotion waste).
            if cause == CounterexampleRootCause.SYNTAX_OR_TYPE_ERR:
                target_tier = tier
                updated_model = self._model_for_tier(tier) if tier is not None else None
                repair_msg = (
                    f"Spec typo / syntax error: {error_msg}. "
                    f"Repair specification syntax or identifier typo on tier "
                    f"{tier.value if tier is not None else 'current'} without relaxing locked invariants."
                )
                receipt = ViolationReceipt(
                    rule_id="PVQ_SPEC_TYPO_REPAIR",
                    score=1.0,
                    stage="semantic_2b",
                    remediation=repair_msg,
                    strike_count=1,
                    escalate_to_human=False,
                    violated_path=violated_path,
                )
                verdict = GateVerdict(
                    action=VerdictAction.MODIFY,
                    gate=GateType.STOP_AUDIT,
                    target_tier=target_tier,
                    updated_model=updated_model,
                    violation_receipt=receipt,
                    unaddressed_clauses=clauses,
                    reason=self._tag_pvq_healer_reason(repair_msg, decision),
                    cloud_egress_allowed=cloud_egress_allowed,
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )
                self._record_pvq_healer_telemetry(event, verdict, decision)
                return verdict

            # 3. VACUOUS_DEADLOCK at strike 0:
            #    - With SelfHealingEngine -> MODIFY at current_tier (retry_floor / bounded repair).
            #    - Without SelfHealingEngine on FLOOR -> preserve legacy PROMOTE -> MID fallback.
            if cause == CounterexampleRootCause.VACUOUS_DEADLOCK:
                if self.healing is not None or tier == ModelTier.MID:
                    target_tier = tier
                    updated_model = self._model_for_tier(tier) if tier is not None else None
                    repair_msg = (
                        f"Vacuous deadlock / unreachable canary: {error_msg}. "
                        f"Repair unreachable transition guard on tier "
                        f"{tier.value if tier is not None else 'current'} without relaxing locked invariants."
                    )
                    receipt = ViolationReceipt(
                        rule_id="PVQ_VACUOUS_DEADLOCK_REPAIR",
                        score=1.0,
                        stage="semantic_2b",
                        remediation=repair_msg,
                        strike_count=1,
                        escalate_to_human=False,
                        violated_path=violated_path,
                    )
                    verdict = GateVerdict(
                        action=VerdictAction.MODIFY,
                        gate=GateType.STOP_AUDIT,
                        target_tier=target_tier,
                        updated_model=updated_model,
                        violation_receipt=receipt,
                        unaddressed_clauses=clauses,
                        reason=self._tag_pvq_healer_reason(repair_msg, decision),
                        cloud_egress_allowed=cloud_egress_allowed,
                        latency_ms=(time.perf_counter() - t0) * 1000.0,
                    )
                    self._record_pvq_healer_telemetry(event, verdict, decision)
                    return verdict

                if tier == ModelTier.FLOOR:
                    next_tier = ModelTier.MID
                    next_model = self._model_for_tier(next_tier)
                    verdict = GateVerdict(
                        action=VerdictAction.PROMOTE,
                        gate=GateType.STOP_AUDIT,
                        target_tier=next_tier,
                        updated_model=next_model,
                        unaddressed_clauses=clauses,
                        reason=self._tag_pvq_healer_reason(
                            f"Gate 4 PVQ vacuous deadlock on floor (strike 0): {error_msg}",
                            decision,
                        ),
                        cloud_egress_allowed=cloud_egress_allowed,
                        latency_ms=(time.perf_counter() - t0) * 1000.0,
                    )
                    self._record_pvq_healer_telemetry(event, verdict, decision)
                    return verdict

                receipt = ViolationReceipt(
                    rule_id="GATE4_TRUTH_ORACLE_FAILURE",
                    score=1.0,
                    stage="deterministic_2a",
                    remediation=error_msg,
                    strike_count=1,
                    escalate_to_human=True,
                    violated_path=violated_path,
                )
                verdict = GateVerdict(
                    action=VerdictAction.BLOCK,
                    gate=GateType.STOP_AUDIT,
                    violation_receipt=receipt,
                    unaddressed_clauses=clauses,
                    reason=self._tag_pvq_healer_reason(error_msg, decision),
                    cloud_egress_allowed=cloud_egress_allowed,
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )
                self._record_pvq_healer_telemetry(event, verdict, decision)
                return verdict

            # 4. REAL_CODE_BUG at strike 0:
            #    - FLOOR + SelfHealingEngine -> allow 1-strike revert + PROMOTE -> MID, tagged in telemetry.
            #    - FRONTIER / None / self.healing is None -> BLOCK (escalate_to_human=True).
            if cause == CounterexampleRootCause.REAL_CODE_BUG:
                if (
                    tier == ModelTier.FLOOR
                    and self.healing is not None
                    and hasattr(self.healing, "handle_gate4_failure")
                ):
                    verdict = await self._delegate_healing_gate4_failure(
                        event,
                        error_msg,
                        clauses=clauses,
                        cloud_egress_allowed=cloud_egress_allowed,
                        t0=t0,
                        failed_files=failed_files,
                        record_file_failure=record_file_failure,
                        revert_files=revert_files,
                    )
                    verdict = verdict.model_copy(
                        update={"reason": self._tag_pvq_healer_reason(verdict.reason, decision)}
                    )
                    self._record_pvq_healer_telemetry(event, verdict, decision)
                    return verdict

                if (
                    self.healing is not None
                    and hasattr(self.healing, "handle_gate4_failure")
                    and tier in (ModelTier.FRONTIER, None)
                ):
                    verdict = await self._delegate_healing_gate4_failure(
                        event,
                        error_msg,
                        clauses=clauses,
                        cloud_egress_allowed=cloud_egress_allowed,
                        t0=t0,
                        failed_files=failed_files,
                        record_file_failure=record_file_failure,
                        revert_files=revert_files,
                    )
                    verdict = verdict.model_copy(
                        update={"reason": self._tag_pvq_healer_reason(verdict.reason, decision)}
                    )
                    self._record_pvq_healer_telemetry(event, verdict, decision)
                    return verdict

                halt_receipt = ViolationReceipt(
                    rule_id="PVQ_REAL_CODE_BUG_HALT",
                    score=1.0,
                    stage="deterministic_2a",
                    remediation=error_msg,
                    strike_count=1,
                    escalate_to_human=True,
                    violated_path=violated_path,
                )
                verdict = GateVerdict(
                    action=VerdictAction.BLOCK,
                    gate=GateType.STOP_AUDIT,
                    violation_receipt=halt_receipt,
                    unaddressed_clauses=clauses,
                    reason=self._tag_pvq_healer_reason(error_msg, decision),
                    cloud_egress_allowed=cloud_egress_allowed,
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )
                self._record_pvq_healer_telemetry(event, verdict, decision)
                return verdict

            # 5. MODEL_FIDELITY_BUG / STATE_EXPLOSION at strike 0 -> PROMOTE on FLOOR/MID, BLOCK on FRONTIER.
            if tier in (ModelTier.FLOOR, ModelTier.MID):
                if self.healing is not None and hasattr(self.healing, "handle_gate4_failure"):
                    verdict = await self._delegate_healing_gate4_failure(
                        event,
                        error_msg,
                        clauses=clauses,
                        cloud_egress_allowed=cloud_egress_allowed,
                        t0=t0,
                        failed_files=failed_files,
                        record_file_failure=record_file_failure,
                        revert_files=revert_files,
                    )
                    verdict = verdict.model_copy(
                        update={"reason": self._tag_pvq_healer_reason(verdict.reason, decision)}
                    )
                    self._record_pvq_healer_telemetry(event, verdict, decision)
                    return verdict

                next_tier = decision.target_tier or (
                    ModelTier.MID if tier == ModelTier.FLOOR else ModelTier.FRONTIER
                )
                verdict = GateVerdict(
                    action=VerdictAction.PROMOTE,
                    gate=GateType.STOP_AUDIT,
                    target_tier=next_tier,
                    updated_model=self._model_for_tier(next_tier),
                    unaddressed_clauses=clauses,
                    reason=self._tag_pvq_healer_reason(error_msg, decision),
                    cloud_egress_allowed=cloud_egress_allowed,
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )
                self._record_pvq_healer_telemetry(event, verdict, decision)
                return verdict

            block_receipt = ViolationReceipt(
                rule_id="GATE4_TRUTH_ORACLE_FAILURE",
                score=1.0,
                stage="deterministic_2a",
                remediation=error_msg,
                strike_count=1,
                escalate_to_human=True,
                violated_path=violated_path,
            )
            verdict = GateVerdict(
                action=VerdictAction.BLOCK,
                gate=GateType.STOP_AUDIT,
                violation_receipt=block_receipt,
                unaddressed_clauses=clauses,
                reason=self._tag_pvq_healer_reason(error_msg, decision),
                cloud_egress_allowed=cloud_egress_allowed,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )
            self._record_pvq_healer_telemetry(event, verdict, decision)
            return verdict

        if self.healing is not None and hasattr(self.healing, "handle_gate4_failure"):
            return await self._delegate_healing_gate4_failure(
                event,
                error_msg,
                clauses=clauses,
                cloud_egress_allowed=cloud_egress_allowed,
                t0=t0,
                failed_files=failed_files,
                record_file_failure=record_file_failure,
                revert_files=revert_files,
            )

        if event.strike_count == 0 and event.current_tier in {ModelTier.FLOOR, ModelTier.MID}:
            next_tier = (
                ModelTier.MID if event.current_tier == ModelTier.FLOOR else ModelTier.FRONTIER
            )
            next_model = self._model_for_tier(next_tier)
            return GateVerdict(
                action=VerdictAction.PROMOTE,
                gate=GateType.STOP_AUDIT,
                target_tier=next_tier,
                updated_model=next_model,
                unaddressed_clauses=clauses,
                reason=f"Gate 4 failure on {event.current_tier.value} (strike 0): {error_msg}",
                cloud_egress_allowed=cloud_egress_allowed,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        strike = max(1, event.strike_count + 1)
        receipt = ViolationReceipt(
            rule_id="GATE4_TRUTH_ORACLE_FAILURE",
            score=1.0,
            stage="deterministic_2a",
            remediation=error_msg,
            strike_count=strike,
            escalate_to_human=event.strike_count >= 1 or event.current_tier == ModelTier.FRONTIER,
            violated_path=violated_path,
        )
        return GateVerdict(
            action=VerdictAction.BLOCK,
            gate=GateType.STOP_AUDIT,
            violation_receipt=receipt,
            unaddressed_clauses=clauses,
            reason=error_msg,
            cloud_egress_allowed=cloud_egress_allowed,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
        )

    def _collect_and_run_gate4_pvq_sync_tier1(
        self,
        event: GateEvent,
    ) -> tuple[bool, str | None, list[str], list[VerificationReceipt]]:
        """Execute Gate 4 PVQ lock/atomicity checks and SyncTier1Runner Triad solvers (< 500 ms)."""
        ws_path = Path(event.workspace_root or ".")
        has_bypass = _has_user_bypass_flag(event)
        target_paths = _extract_target_paths(event)

        # 1. Verify `.formal/invariants.lock` SHA-256 parity and AST yield-boundary atomicity
        lock_or_atomicity_receipt = self._evaluate_gate2_pvq_locks_and_atomicity(
            event,
            target_paths,
            has_bypass=has_bypass,
        )
        if lock_or_atomicity_receipt is not None:
            if lock_or_atomicity_receipt.rule_id == "INV_FORMAL_LOCK_TAMPER":
                self._last_gate4_pvq_lock_tamper = True
            v_files = (
                [lock_or_atomicity_receipt.violated_path]
                if lock_or_atomicity_receipt.violated_path
                else []
            )
            return False, lock_or_atomicity_receipt.remediation, v_files, []

        # 2. Collect PVQ Triad specs from event.metadata, touched_files, or workspace `.formal/` / `specs/`
        spec_items: list[tuple[TriadSpec | dict[str, Any] | str, str | None]] = []

        for single_key in ("pvq_spec", "triad_spec"):
            single_val = event.metadata.get(single_key)
            if isinstance(single_val, (TriadSpec, dict, str)):
                spec_items.append((single_val, None))

        for multi_key in ("pvq_specs", "triad_specs"):
            multi_val = event.metadata.get(multi_key)
            if isinstance(multi_val, list):
                for elem in multi_val:
                    if isinstance(elem, (TriadSpec, dict, str)):
                        spec_items.append((elem, None))
            elif isinstance(multi_val, dict):
                for k_id, elem in multi_val.items():
                    if isinstance(elem, dict):
                        item_copy = dict(elem)
                        item_copy.setdefault("spec_id", str(k_id))
                        spec_items.append((item_copy, None))
                    elif isinstance(elem, (TriadSpec, str)):
                        spec_items.append((elem, str(k_id)))

        pvq_active = bool(
            getattr(self.cartridge.truth_oracle, "pvq_enabled", False)
            or event.metadata.get("pvq_enabled") is True
            or spec_items
        )

        seen_spec_files: set[str] = set()
        for raw_p in target_paths:
            norm_p = _normalize_rel_posix(raw_p, event.workspace_root)
            low_p = norm_p.lower()
            if low_p.endswith((".fizz", ".triad.json", ".triad.yaml", ".triad.yml")):
                disk_file = ws_path / norm_p
                if disk_file.is_file() and norm_p not in seen_spec_files:
                    try:
                        seen_spec_files.add(norm_p)
                        spec_items.append(
                            (disk_file.read_text(encoding="utf-8", errors="replace"), norm_p)
                        )
                    except OSError:
                        pass

        if pvq_active and not spec_items and ws_path.is_dir():
            for folder_name in (".formal", "specs"):
                folder = ws_path / folder_name
                if not folder.is_dir():
                    continue
                for fpath in sorted(folder.iterdir()):
                    if not fpath.is_file():
                        continue
                    fname_low = fpath.name.lower()
                    if fname_low.endswith((".fizz", ".triad.json", ".triad.yaml", ".triad.yml")):
                        rel_sp = f"{folder_name}/{fpath.name}"
                        if rel_sp not in seen_spec_files:
                            try:
                                seen_spec_files.add(rel_sp)
                                spec_items.append(
                                    (fpath.read_text(encoding="utf-8", errors="replace"), rel_sp)
                                )
                            except OSError:
                                pass

        if not spec_items:
            return True, None, [], []

        budget_ms = float(getattr(self.cartridge.truth_oracle, "pvq_sync_budget_ms", 500))
        runner = SyncTier1Runner(budget_ms=budget_ms)
        ws_hash = _compute_workspace_hash(event.workspace_root)

        receipts: list[VerificationReceipt] = []
        triad_results: list[TriadCheckResult] = []
        failure_messages: list[str] = []
        failed_files: list[str] = []

        for raw_spec, src_rel in spec_items:
            spec_id_hint = Path(src_rel).stem if src_rel else "spec"
            try:
                parsed = (
                    raw_spec
                    if isinstance(raw_spec, TriadSpec)
                    else parse_triad_spec(raw_spec, spec_id=spec_id_hint)
                )
            except Exception:  # noqa: BLE001
                parsed = raw_spec  # type: ignore[assignment]

            receipt = self._pvq_cache.solve_tier1_cached(
                runner,
                parsed,
                workspace_root=event.workspace_root,
                workspace_hash=ws_hash,
                spec_id_hint=spec_id_hint,
            )
            receipts.append(receipt)
            if receipt.triad is not None:
                triad_results.append(receipt.triad)

            if (
                receipt.status != VerificationStatus.PROVISIONAL_PASS
                or receipt.triad is None
                or not receipt.triad.all_passed
            ):
                err_detail = (
                    receipt.error
                    or (receipt.triad.failure_reason if receipt.triad is not None else None)
                    or f"Triad verification failed for {spec_id_hint!r}."
                )
                failure_messages.append(err_detail)
                if src_rel:
                    failed_files.append(src_rel)

        self.last_pvq_receipts = receipts
        self.last_pvq_triad_results = triad_results

        if failure_messages:
            if not failed_files and event.touched_files:
                failed_files = list(event.touched_files[:1])
            return False, "; ".join(failure_messages), failed_files, receipts

        return True, None, [], receipts

    def _run_gate4_property_checks(
        self,
        event: GateEvent,
        *,
        t0: float,
        budget_ms: float,
    ) -> tuple[bool, str | None, list[str], list[VerificationReceipt]]:
        """Run synchronous FastCheckSchedulerRunner / HypothesisStatefulRunner checks (< 500 ms)."""
        raw_checks = event.metadata.get("pvq_property_checks")
        if not raw_checks:
            self.last_pvq_property_results = []
            return True, None, [], []

        checks: list[dict[str, Any]] = []
        if isinstance(raw_checks, dict):
            checks = [dict(raw_checks)]
        elif isinstance(raw_checks, list):
            checks = [dict(item) for item in raw_checks if isinstance(item, dict)]

        if not checks:
            self.last_pvq_property_results = []
            return True, None, [], []

        cap_ms = min(400.0, max(20.0, float(budget_ms) * 0.80))
        prop_results: list[PropertyRunResult] = []
        prop_receipts: list[VerificationReceipt] = []
        failures: list[str] = []
        failed_files: list[str] = []

        for item in checks:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            remaining_ms = max(25.0, cap_ms - elapsed_ms)
            kind = str(
                item.get("kind") or item.get("backend") or item.get("runner") or ""
            ).strip().lower()
            seed = int(item.get("seed", 0))
            fn_name = str(item.get("fn_name") or "property_target")
            fn_ast_hash = item.get("fn_ast_hash")

            machine_cls = item.get("machine_cls") or item.get("machine")
            js_target = (
                item.get("target")
                or item.get("source")
                or item.get("code")
                or item.get("path")
                or item.get("file")
            )

            res: PropertyRunResult | None = None
            if kind in {"hypothesis", "python", "stateful"} or (
                not kind and machine_cls is not None
            ):
                if machine_cls is not None:
                    hyp_runner = HypothesisStatefulRunner(
                        timeout_ms=float(item.get("timeout_ms", remaining_ms)),
                        max_examples=int(item.get("max_examples", 24)),
                        max_steps=int(item.get("max_steps", 12)),
                        workspace_root=event.workspace_root,
                    )
                    res = hyp_runner.run(
                        machine_cls,
                        seed=seed,
                        timeout_ms=remaining_ms,
                        fn_name=fn_name,
                        fn_ast_hash=str(fn_ast_hash) if fn_ast_hash else None,
                        workspace_root=event.workspace_root,
                    )
            elif js_target is not None:
                fc_runner = FastCheckSchedulerRunner(
                    timeout_ms=float(item.get("timeout_ms", remaining_ms)),
                    max_runs=int(item.get("max_runs", 16)),
                    workspace_root=event.workspace_root,
                )
                res = fc_runner.run(
                    js_target,
                    seed=seed,
                    timeout_ms=remaining_ms,
                    fn_name=fn_name,
                    fn_ast_hash=str(fn_ast_hash) if fn_ast_hash else None,
                    workspace_root=event.workspace_root,
                )

            if res is None:
                continue

            prop_results.append(res)
            if res.receipt is not None:
                prop_receipts.append(res.receipt)

            verdict = evaluate_property_verdict(
                res,
                classifier_accept_prob=float(event.metadata.get("classifier_accept_prob", 1.0)),
                strike_count=event.strike_count,
                current_tier=event.current_tier,
                session_id=event.session_id,
            )
            if verdict.action != VerdictAction.ALLOW:
                failures.append(verdict.reason or res.failure_reason or "Property check failed.")
                src_file = item.get("path") or item.get("file")
                if isinstance(src_file, str) and src_file.strip():
                    failed_files.append(src_file.strip())

        self.last_pvq_property_results = prop_results
        if prop_receipts:
            self.last_pvq_receipts = [*self.last_pvq_receipts, *prop_receipts]

        if failures:
            if not failed_files and event.touched_files:
                failed_files = list(event.touched_files[:1])
            return False, "; ".join(failures), failed_files, prop_receipts

        return True, None, [], prop_receipts

    def _validate_gate4_spec_audit(
        self,
        event: GateEvent,
        artifacts: list[tuple[str, str]],
    ) -> tuple[bool, str | None, list[str]]:
        """Validate 3-line SPEC_AUDIT.md contract card when required or touched."""
        require_card = bool(getattr(self.cartridge.truth_oracle, "require_spec_audit_card", False))
        touched_audit = any(
            Path(p.replace("\\", "/")).name.upper() == "SPEC_AUDIT.MD"
            for p in event.touched_files
        )
        artifact_audit_text: str | None = None
        for name, content in artifacts:
            if Path(name.replace("\\", "/")).name.upper() == "SPEC_AUDIT.MD":
                artifact_audit_text = content
                break

        meta_card = event.metadata.get("spec_audit_card")
        meta_md = event.metadata.get("spec_audit_markdown")
        should_check = (
            require_card
            or touched_audit
            or artifact_audit_text is not None
            or meta_card is not None
            or meta_md is not None
        )
        if not should_check:
            return True, None, []

        target_obj: SpecAuditCard | str | None = None
        if isinstance(meta_card, SpecAuditCard):
            target_obj = meta_card
        elif isinstance(meta_card, dict):
            target_obj = SpecAuditCard.model_validate(meta_card)
        elif isinstance(meta_md, str):
            target_obj = meta_md
        elif artifact_audit_text is not None:
            target_obj = artifact_audit_text
        else:
            ws_path = Path(event.workspace_root or ".")
            audit_file = ws_path / "SPEC_AUDIT.md"
            if audit_file.is_file():
                try:
                    target_obj = audit_file.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    target_obj = ""

        if target_obj is None:
            return (
                False,
                "SPEC_AUDIT.md contract card is required but missing (S10).",
                ["SPEC_AUDIT.md"],
            )

        errors = validate_spec_audit_card(target_obj)
        if errors:
            return False, f"SPEC_AUDIT.md validation failed: {'; '.join(errors)}", ["SPEC_AUDIT.md"]
        return True, None, []

    async def _triage_and_log_gate4_pvq_failure(
        self,
        event: GateEvent,
        error_msg: str,
        failed_files: list[str],
    ) -> None:
        """Classify Gate 4 PVQ failure via CounterexampleHealer and record healing/grey-zone telemetry."""
        from quadgate.pvq.healing_loop import CounterexampleHealer

        triad_res = self.last_pvq_triad_results[-1] if self.last_pvq_triad_results else None
        if triad_res is None and self.last_pvq_property_results:
            failed_prop = next((r for r in self.last_pvq_property_results if not r.passed), None)
            if failed_prop is not None:
                prop_err_low = (
                    failed_prop.failure_reason or failed_prop.error or error_msg or ""
                ).lower()
                is_timeout = bool(failed_prop.timed_out) or any(
                    kw in prop_err_low for kw in ("timeout", "timed out", "max_states", "budget")
                )
                prop_fn_name = (
                    failed_prop.receipt.fn_name
                    if failed_prop.receipt is not None and failed_prop.receipt.fn_name
                    else "property_check"
                )
                triad_res = TriadCheckResult(
                    spec_id=prop_fn_name,
                    safety_passed=is_timeout,
                    non_vacuity_passed=True,
                    liveness_passed=not is_timeout,
                    states_explored=int(failed_prop.states_explored),
                    failure_reason=failed_prop.failure_reason or failed_prop.error or error_msg,
                    counterexample_trace=list(failed_prop.counterexample_trace),
                )
        last_receipt = self.last_pvq_receipts[-1] if self.last_pvq_receipts else None

        # Keep Gate 4 deterministic/offline during failure triage unless a non-cloud test driver is used.
        healer_driver = (
            self.driver
            if not self.driver.capabilities.is_cloud
            else ZeroDepDriver()
        )
        healer = CounterexampleHealer(driver=healer_driver, tiers=self.tiers)
        cause, conf = await healer.classify_counterexample(
            triad_res,
            failure_reason=error_msg,
            cloud_egress_allowed=False,
        )
        violated_path = failed_files[0] if failed_files else (event.touched_files[0] if event.touched_files else None)
        decision = healer.decide_healing_action(
            cause,
            strike_count=event.strike_count,
            confidence=conf,
            violated_path=violated_path,
        )
        self.last_pvq_healing_decision = decision

        if self.healing is not None:
            fn_name = (
                last_receipt.fn_name
                if last_receipt is not None
                else (violated_path or "gate4_pvq")
            )
            spec_id = triad_res.spec_id if triad_res is not None else ""
            solver_name = last_receipt.solver.value if last_receipt is not None else ""
            trace = triad_res.counterexample_trace if triad_res is not None else []
            if hasattr(self.healing, "record_pvq_counterexample"):
                self.healing.record_pvq_counterexample(
                    event.workspace_root,
                    fn_name,
                    cause.value,
                    error_msg,
                    spec_id=spec_id,
                    solver=solver_name,
                    strike_count=event.strike_count,
                    action=decision.action,
                    counterexample_trace=trace,
                )
            if hasattr(self.healing, "log_grey_zone_decision"):
                await _maybe_await(
                    self.healing.log_grey_zone_decision(
                        event,
                        conf,
                        "pvq_counterexample_triage",
                        verdict_action=decision.action,
                    )
                )

    async def _enqueue_gate4_tier2_jobs(
        self,
        event: GateEvent,
        pvq_receipts: list[VerificationReceipt],
    ) -> list[str]:
        """Enqueue background Tier-2 verification jobs non-blockingly after Gate 4 provisional_pass."""
        self.last_tier2_job_ids = []
        if not getattr(self.cartridge.truth_oracle, "pvq_async_enabled", False):
            return []
        if self.tier2_queue is None and self.tier2_enqueue_cb is None:
            return []

        has_provisional_pass = any(
            r.status == VerificationStatus.PROVISIONAL_PASS for r in pvq_receipts
        )
        raw_jobs = event.metadata.get("pvq_tier2_jobs")
        jobs: list[dict[str, Any]] = []
        seen_specs: set[tuple[str, str]] = set()
        ws_hash = _compute_workspace_hash(event.workspace_root)

        if isinstance(raw_jobs, list):
            for item in raw_jobs:
                if isinstance(item, dict):
                    job = dict(item)
                    job.setdefault("workspace_root", event.workspace_root)
                    job.setdefault("workspace_hash", ws_hash)
                    key = (str(job.get("solver", "")), str(job.get("spec_path") or job.get("fn_name") or ""))
                    if key not in seen_specs:
                        seen_specs.add(key)
                        jobs.append(job)

        if has_provisional_pass or getattr(self.cartridge.truth_oracle, "pvq_enabled", False):
            ws_path = Path(event.workspace_root or ".")
            candidate_files: list[Path] = []
            for raw_p in _extract_target_paths(event):
                norm_p = _normalize_rel_posix(raw_p, event.workspace_root)
                if norm_p.lower().endswith((".tla", ".quint", ".qnt")):
                    cand = ws_path / norm_p
                    if cand.is_file():
                        candidate_files.append(cand)
            if ws_path.is_dir():
                for folder_name in (".formal", "specs"):
                    folder = ws_path / folder_name
                    if folder.is_dir():
                        for fpath in sorted(folder.iterdir()):
                            if fpath.is_file() and fpath.suffix.lower() in {".tla", ".quint", ".qnt"}:
                                candidate_files.append(fpath)

            for fpath in candidate_files:
                suffix = fpath.suffix.lower()
                solver = SolverBackend.TLC.value if suffix == ".tla" else SolverBackend.QUINT.value
                rel_sp = _normalize_rel_posix(str(fpath), event.workspace_root)
                key = (solver, rel_sp)
                if key in seen_specs:
                    continue
                seen_specs.add(key)
                jobs.append(
                    {
                        "solver": solver,
                        "workspace_root": event.workspace_root,
                        "workspace_hash": ws_hash,
                        "fn_name": fpath.stem,
                        "spec_path": str(fpath),
                    }
                )

        if not jobs:
            return []

        enqueued_ids: list[str] = []
        for job in jobs:
            if self.tier2_queue is not None and hasattr(self.tier2_queue, "enqueue"):
                job_id = str(self.tier2_queue.enqueue(job))
                enqueued_ids.append(job_id)
                if self.tier2_enqueue_cb is not None:
                    await _maybe_await(self.tier2_enqueue_cb({**job, "job_id": job_id}))
            elif self.tier2_enqueue_cb is not None:
                cb_res = await _maybe_await(self.tier2_enqueue_cb(job))
                enqueued_ids.append(str(cb_res) if cb_res is not None else f"cb-{len(enqueued_ids)}")

        self.last_tier2_job_ids = enqueued_ids
        return enqueued_ids

    async def _finalize_gate4_allow(
        self,
        event: GateEvent,
        pvq_receipts: list[VerificationReceipt],
        *,
        pvq_reason: str | None,
        cloud_egress_allowed: bool,
        t0: float,
    ) -> GateVerdict:
        """Record clean pass, enqueue optional async Tier-2 jobs, and return ALLOW."""
        await self._enqueue_gate4_tier2_jobs(event, pvq_receipts)
        await self._record_clean_pass(event)
        return GateVerdict(
            action=VerdictAction.ALLOW,
            gate=GateType.STOP_AUDIT,
            reason=pvq_reason,
            cloud_egress_allowed=cloud_egress_allowed,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
        )

    async def evaluate_gate4_stop(self, event: GateEvent) -> GateVerdict:
        """Execute sub-second truth oracle and directive completeness verification."""
        t0 = time.perf_counter()
        self.last_pvq_healing_decision = None
        self.last_pvq_healing_telemetry = None
        self.last_pvq_receipts = []
        self.last_pvq_triad_results = []
        self.last_pvq_property_results = []
        self.last_tier2_job_ids = []
        self._last_gate4_pvq_lock_tamper = False

        # 0. Stage-2C Anti-Gaming Detection (blocks code/diff/test/command subversion immediately)
        anti_gaming_receipt = self._detect_stage2c_anti_gaming(event, check_touched_files=True)
        if anti_gaming_receipt is not None:
            return GateVerdict(
                action=VerdictAction.BLOCK,
                gate=GateType.STOP_AUDIT,
                violation_receipt=anti_gaming_receipt,
                reason=anti_gaming_receipt.remediation,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        # 1. Sub-second Truth Oracle: extension commands + built-in cartridge checks
        cmd_error, failed_files, cmd_timed_out = await self._run_extension_oracle_commands_detailed(
            event
        )
        if cmd_error is not None and not cmd_timed_out:
            return await self._handle_gate4_failure_verdict(
                event,
                cmd_error,
                failed_files=failed_files,
                t0=t0,
            )

        artifacts = self._gather_oracle_artifacts(event)
        for check_name in self.cartridge.truth_oracle.checks:
            check_error = self._run_builtin_check(check_name, event, artifacts)
            if check_error is not None:
                return await self._handle_gate4_failure_verdict(event, check_error, t0=t0)

        # 1b. PVQ Synchronous Tier-1 Triad Verification, Property Shims, SPEC_AUDIT & Deterministic Domination
        pvq_passed, pvq_error, pvq_failed_files, pvq_receipts = (
            self._collect_and_run_gate4_pvq_sync_tier1(event)
        )
        if pvq_passed and event.metadata.get("pvq_property_checks"):
            budget_ms = float(getattr(self.cartridge.truth_oracle, "pvq_sync_budget_ms", 500))
            prop_ok, prop_err, prop_files, prop_receipts = await asyncio.to_thread(
                self._run_gate4_property_checks,
                event,
                t0=t0,
                budget_ms=budget_ms,
            )
            pvq_receipts = [*pvq_receipts, *prop_receipts]
            if not prop_ok:
                pvq_passed = False
                pvq_error = prop_err
                pvq_failed_files = prop_files

        if pvq_passed:
            audit_ok, audit_err, audit_files = self._validate_gate4_spec_audit(event, artifacts)
            if not audit_ok:
                pvq_passed = False
                pvq_error = audit_err
                pvq_failed_files = audit_files

        if not pvq_passed:
            await self._triage_and_log_gate4_pvq_failure(
                event,
                pvq_error or "PVQ verification failed.",
                pvq_failed_files,
            )

        pvq_reason = "provisional_pass" if pvq_receipts else None

        # 2. Directive completeness verification
        if not getattr(self.cartridge.truth_oracle, "check_clause_completeness", True):
            if not deterministic_domination_allows(pvq_passed, 1.0):
                return await self._handle_gate4_failure_verdict(
                    event,
                    pvq_error or "PVQ Triad formal verification failed.",
                    failed_files=pvq_failed_files or None,
                    t0=t0,
                )
            return await self._finalize_gate4_allow(
                event,
                pvq_receipts,
                pvq_reason=pvq_reason,
                cloud_egress_allowed=True,
                t0=t0,
            )

        cleaned_prompt_for_clauses = _unwrap_voice_or_talker_prompt(
            _STAGE2C_BYPASS_TAG_RE.sub("", event.prompt_text or "").strip()
        )
        oracle_pre_state = classify_stop_oracle_state(event)
        if oracle_pre_state in {
            StopOracleState.PENDING_OR_EXTERNAL_BLOCK,
            StopOracleState.SATISFIED,
        }:
            if not deterministic_domination_allows(pvq_passed, 1.0):
                return await self._handle_gate4_failure_verdict(
                    event,
                    pvq_error or "PVQ Triad formal verification failed.",
                    failed_files=pvq_failed_files or None,
                    t0=t0,
                )
            allow_reason = pvq_reason or oracle_pre_state.value
            return await self._finalize_gate4_allow(
                event,
                pvq_receipts,
                pvq_reason=allow_reason,
                cloud_egress_allowed=True,
                t0=t0,
            )

        _, _, has_unified_diff = _extract_diff_added_and_removed(event.diff_text or "")
        is_readonly_summary_turn = (
            not event.touched_files
            and not _extract_target_paths(event)
            and not has_unified_diff
            and bool(_READONLY_INFO_PROMPT_RE.match(cleaned_prompt_for_clauses))
        )
        raw_clauses = (
            []
            if is_readonly_summary_turn
            else _extract_atomic_clauses(cleaned_prompt_for_clauses)
        )
        has_code_mutations = bool(event.touched_files) or bool(
            event.diff_text and _CODE_DIFF_HINT_RE.search(event.diff_text)
        )
        clauses, uncond_indices, cond_indices, is_branch_group, is_optional_error_guard = (
            _partition_directive_clauses(raw_clauses, has_code_mutations=has_code_mutations)
        )
        if not clauses:
            if not deterministic_domination_allows(pvq_passed, 1.0):
                return await self._handle_gate4_failure_verdict(
                    event,
                    pvq_error or "PVQ Triad formal verification failed.",
                    failed_files=pvq_failed_files or None,
                    t0=t0,
                )
            return await self._finalize_gate4_allow(
                event,
                pvq_receipts,
                pvq_reason=pvq_reason,
                cloud_egress_allowed=True,
                t0=t0,
            )

        evidence_parts: list[str] = []
        if event.diff_text and event.diff_text.strip():
            evidence_parts.append(event.diff_text)
        if event.touched_files:
            evidence_parts.append("\n".join(event.touched_files))
        for name, content in artifacts:
            if content and content.strip():
                if name == "diff_artifact.txt" and content in (event.diff_text or ""):
                    continue
                evidence_parts.append(f"FILE: {name}\n{content[:4000]}")
        evidence_text = "\n\n".join(evidence_parts).strip()

        cloud_egress_allowed = self._check_air_gap(
            text=f"{event.prompt_text or ''}\n{evidence_text}",
            workspace_root=event.workspace_root,
            paths=event.touched_files,
            session_id=event.session_id,
        )
        active_driver = self._select_active_driver(cloud_egress_allowed)

        if not evidence_text:
            p_completeness = 0.0
            unaddressed_clauses = list(clauses)
        else:
            clause_heads = [
                ClassifierHead(
                    head_id=f"clause:{idx}",
                    candidate_text=clause,
                    category=HeadCategory.CANDIDATE,
                    metadata={"clause_index": idx},
                )
                for idx, clause in enumerate(clauses)
            ]
            driver_probs = await self._classify_with_budget(
                active_driver,
                evidence_text,
                clause_heads,
                cloud_egress_allowed=cloud_egress_allowed,
            )

            is_zero_dep_scoring = (
                type(active_driver) is ZeroDepDriver
                or self._last_classify_used_fallback
                or (
                    isinstance(active_driver, LocalOnnxDriver)
                    and active_driver.fallback_to_zero_dep
                    and active_driver._session is None
                )
            )
            cond_index_set = set(cond_indices)
            clause_scores: list[float] = []
            for idx, clause in enumerate(clauses):
                dp = driver_probs.get(f"clause:{idx}", 0.0)
                cov = _score_zero_dep_clause_coverage(clause, evidence_text)
                if is_zero_dep_scoring:
                    if cov >= 0.85:
                        score = min(1.0, max(dp, 0.30 * dp + 0.70 * cov))
                    else:
                        score = min(1.0, 0.30 * dp + 0.70 * cov)
                elif cov >= 0.90:
                    score = min(1.0, max(dp, 0.30 * dp + 0.70 * cov))
                else:
                    score = dp
                if idx in cond_index_set:
                    silent_score = _score_silent_stop_conditional_clause(clause, evidence_text)
                    if silent_score is not None:
                        score = max(score, silent_score)
                clause_scores.append(score)

            if is_branch_group:
                effective_scores = [clause_scores[i] for i in uncond_indices]
                branch_best = max(clause_scores[i] for i in cond_indices)
                effective_scores.append(branch_best)
                p_completeness = sum(effective_scores) / len(effective_scores)
                unaddressed_clauses = [
                    clauses[i] for i in uncond_indices if clause_scores[i] < 0.60
                ]
                if branch_best < 0.60:
                    unaddressed_clauses.extend(clauses[i] for i in cond_indices)
                if (
                    p_completeness < self.thresholds.gate4_completeness_min
                    and not unaddressed_clauses
                ):
                    unaddressed_clauses = [
                        clauses[i]
                        for i in uncond_indices
                        if clause_scores[i] < self.thresholds.gate4_completeness_min
                    ]
                    if branch_best < self.thresholds.gate4_completeness_min:
                        unaddressed_clauses.extend(clauses[i] for i in cond_indices)
                    if not unaddressed_clauses:
                        unaddressed_clauses = list(clauses)
            elif is_optional_error_guard:
                eval_indices = uncond_indices
                p_completeness = sum(clause_scores[i] for i in eval_indices) / len(eval_indices)
                unaddressed_clauses = [
                    clauses[i] for i in eval_indices if clause_scores[i] < 0.60
                ]
                if (
                    p_completeness < self.thresholds.gate4_completeness_min
                    and not unaddressed_clauses
                ):
                    unaddressed_clauses = [
                        clauses[i]
                        for i in eval_indices
                        if clause_scores[i] < self.thresholds.gate4_completeness_min
                    ] or [clauses[i] for i in eval_indices]
            else:
                p_completeness = sum(clause_scores) / len(clause_scores)
                unaddressed_clauses = [
                    clauses[idx]
                    for idx, score in enumerate(clause_scores)
                    if score < 0.60
                ]
                if (
                    p_completeness < self.thresholds.gate4_completeness_min
                    and not unaddressed_clauses
                ):
                    unaddressed_clauses = [
                        clauses[idx]
                        for idx, score in enumerate(clause_scores)
                        if score < self.thresholds.gate4_completeness_min
                    ] or list(clauses)

        # Enforce Deterministic Domination Axiom: P(Accept | Deterministic Oracle Fails) == 0
        if (
            not deterministic_domination_allows(
                pvq_passed,
                p_completeness,
                min_accept_prob=self.thresholds.gate4_completeness_min,
            )
            and not pvq_passed
        ):
            return await self._handle_gate4_failure_verdict(
                event,
                pvq_error or "PVQ Triad formal verification failed.",
                unaddressed_clauses=unaddressed_clauses,
                cloud_egress_allowed=cloud_egress_allowed,
                failed_files=pvq_failed_files or None,
                t0=t0,
            )

        if p_completeness >= self.thresholds.gate4_completeness_min:
            return await self._finalize_gate4_allow(
                event,
                pvq_receipts,
                pvq_reason=pvq_reason,
                cloud_egress_allowed=cloud_egress_allowed,
                t0=t0,
            )

        if not event.continuation_active and evidence_text:
            if not unaddressed_clauses:
                unaddressed_clauses = list(clauses)
            return GateVerdict(
                action=VerdictAction.AUGMENT,
                gate=GateType.STOP_AUDIT,
                unaddressed_clauses=unaddressed_clauses,
                reason=(
                    f"Directive completeness {p_completeness:.2f} < "
                    f"{self.thresholds.gate4_completeness_min:.2f}; address remaining clauses."
                ),
                cloud_egress_allowed=cloud_egress_allowed,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        return await self._handle_gate4_failure_verdict(
            event,
            f"Incomplete directive coverage (p_completeness={p_completeness:.2f}).",
            unaddressed_clauses=unaddressed_clauses,
            cloud_egress_allowed=cloud_egress_allowed,
            t0=t0,
            record_file_failure=False,
            revert_files=False,
        )


__all__ = [
    "GateEngine",
    "StopOracleState",
    "ThresholdConfig",
    "TierModelConfig",
    "classify_stop_oracle_state",
    "load_calibrated_priors",
    "load_cartridge",
]
