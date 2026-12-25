"""Canonical harness-neutral and model-agnostic QuadGate data contracts."""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)


class GateType(StrEnum):
    """Canonical lifecycle gates evaluated by the QuadGate kernel."""

    INTAKE = "intake"
    FIREWALL = "firewall"
    SUBAGENT_GOVERNOR = "subagent_governor"
    STOP_AUDIT = "stop_audit"


class HarnessType(StrEnum):
    """Supported agent harness integrations."""

    ANTIGRAVITY = "antigravity"
    CLAUDE_CODE = "claude_code"
    CODEX_CLI = "codex_cli"
    CURSOR = "cursor"
    MCP = "mcp"
    GENERIC = "generic"


class VerdictAction(StrEnum):
    """Canonical verdict actions returned by QuadGate gates."""

    ALLOW = "allow"
    BLOCK = "block"
    AUGMENT = "augment"
    MODIFY = "modify"
    PROMOTE = "promote"


class ModelTier(StrEnum):
    """Model cost/capability tiers within the active provider family."""

    FLOOR = "floor"
    MID = "mid"
    FRONTIER = "frontier"


class HeadCategory(StrEnum):
    """Logical classifier slot groups across the 1,000-head budget."""

    INVARIANT = "invariant"
    PRAGMATIC = "pragmatic"
    CANDIDATE = "candidate"


class QuestionType(StrEnum):
    """Supported Gemini Decision 1 question schemas."""

    NOUL = "noul"
    CHOICE = "choice"
    SCORE = "score"


class SolverBackend(StrEnum):
    """Supported synchronous and asynchronous formal verification backends."""

    Z3 = "z3"
    FIZZBEE = "fizzbee"
    FAST_CHECK = "fast_check"
    HYPOTHESIS = "hypothesis"
    TLC = "tlc"
    QUINT = "quint"
    KANI = "kani"
    LEAN4 = "lean4"
    PYTHON_BFS = "python_bfs"


class VerificationTier(StrEnum):
    """Execution budget tier for PVQ formal verification runs."""

    SYNC_TIER1 = "sync_tier1"
    ASYNC_TIER2 = "async_tier2"


class VerificationStatus(StrEnum):
    """Lifecycle status of a PVQ verification receipt."""

    QUEUED = "queued"
    PROVISIONAL_PASS = "provisional_pass"
    SEALED = "sealed"
    FAILED = "failed"
    ERROR = "error"


class CounterexampleRootCause(StrEnum):
    """Decision 1 counterexample triage classifications."""

    SYNTAX_OR_TYPE_ERR = "SYNTAX_OR_TYPE_ERR"
    SPEC_TYPO = "SYNTAX_OR_TYPE_ERR"
    MODEL_FIDELITY_BUG = "MODEL_FIDELITY_BUG"
    REAL_CODE_BUG = "REAL_CODE_BUG"
    VACUOUS_DEADLOCK = "VACUOUS_DEADLOCK"
    STATE_EXPLOSION = "STATE_EXPLOSION"


class DriftClass(StrEnum):
    """AST and specification maintenance drift categories."""

    COSMETIC = "cosmetic"
    LOCAL_REFACTOR = "local_refactor"
    SEMANTIC_CHANGE = "semantic_change"
    INVARIANT_BREAKING = "invariant_breaking"


class TrigramMode(StrEnum):
    """Pass-0 trigram indexing policy for controlling storage bloat."""

    BOUNDED = "bounded"
    OFF = "off"
    FULL = "full"


class TrustTier(StrEnum):
    """Provenance trust tier for bi-temporal facts and ingested memory."""

    TIER1_VERIFIED = "tier1_verified"
    TIER2_INTERNAL = "tier2_internal"
    TIER3_UNTRUSTED_DATA = "tier3_untrusted_data"


class EdgeType(StrEnum):
    """Persistent graph edge classifications in the atomic state graph."""

    IMPORTS = "imports"
    COCHANGE = "cochange"
    MISS_EVENT = "miss_event"
    FACT_REF = "fact_ref"
    CALLS_HINT = "calls_hint"


class SliceTier(StrEnum):
    """Detail level assigned to packed context candidates."""

    FULL = "full"
    COMPACT = "compact"
    SKELETON = "skeleton"


class ViolationReceipt(BaseModel):
    """Actionable receipt returned when Gate 2 blocks a mutation or command."""

    model_config = ConfigDict(extra="forbid")

    rule_id: str = Field(min_length=1)
    score: float = Field(ge=0.0, le=1.0)
    stage: Literal["deterministic_2a", "semantic_2b"] = "deterministic_2a"
    remediation: str = Field(min_length=1)
    bypass_instruction: str = "Include [bypass-gates] in prompt or confirm human override."
    strike_count: int = Field(default=1, ge=1)
    escalate_to_human: bool = False
    violated_path: str | None = None


class GateEvent(BaseModel):
    """Canonical harness-neutral input envelope sent to the QuadGate daemon."""

    model_config = ConfigDict(extra="forbid")

    gate: GateType = GateType.INTAKE
    session_id: str = Field(min_length=1)
    turn_index: int = Field(default=1, ge=1)
    workspace_root: str = Field(min_length=1)
    harness: HarnessType = HarnessType.GENERIC
    tool_name: str | None = None
    tool_args: dict[str, Any] = Field(default_factory=dict)
    prompt_text: str | None = None
    assigned_file_cage: list[str] | None = None
    current_tier: ModelTier | None = None
    strike_count: int = Field(default=0, ge=0)
    touched_files: list[str] = Field(default_factory=list)
    diff_text: str | None = None
    continuation_active: bool = False
    bypass_gates: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("harness", mode="before")
    @classmethod
    def _normalize_harness(cls, value: Any) -> Any:
        if isinstance(value, str):
            normalized = value.strip().lower().replace("-", "_")
            if normalized == "codex":
                return HarnessType.CODEX_CLI.value
            if normalized in {"cursor", "cursor_ide"}:
                return HarnessType.CURSOR.value
            return normalized
        return value


class GateVerdict(BaseModel):
    """Canonical decision envelope emitted by a QuadGate gate evaluation."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    action: VerdictAction = Field(validation_alias=AliasChoices("action", "verdict"))
    gate: GateType | None = None
    tail_hints: list[str] = Field(default_factory=list)
    updated_tool_args: dict[str, Any] | None = None
    updated_model: str | None = None
    target_tier: ModelTier | None = None
    violation_receipt: ViolationReceipt | None = None
    latency_ms: float = Field(default=0.0, ge=0.0)
    reason: str | None = None
    cloud_egress_allowed: bool = True
    unaddressed_clauses: list[str] = Field(default_factory=list)

    @property
    def verdict(self) -> VerdictAction:
        """Return the verdict action alias for downstream consumers."""
        return self.action

    @model_validator(mode="after")
    def _validate_action_requirements(self) -> GateVerdict:
        if self.action == VerdictAction.BLOCK and self.violation_receipt is None:
            raise ValueError("GateVerdict with action='block' requires a violation_receipt.")
        if (
            self.action == VerdictAction.PROMOTE
            and self.updated_model is None
            and self.target_tier is None
        ):
            raise ValueError(
                "GateVerdict with action='promote' requires updated_model or target_tier."
            )
        return self


class ClassifierHead(BaseModel):
    """Single discriminative head candidate scored against a task/query."""

    model_config = ConfigDict(extra="forbid")

    head_id: str = Field(min_length=1)
    candidate_text: str = Field(min_length=1)
    category: HeadCategory = HeadCategory.CANDIDATE
    slot_index: int | None = Field(default=None, ge=1, le=1000)
    question_type: QuestionType = QuestionType.NOUL
    criteria: dict[str, str] | list[str] | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_question_criteria(self) -> ClassifierHead:
        if self.question_type == QuestionType.NOUL:
            if self.criteria is not None:
                raise ValueError("ClassifierHead with question_type='noul' requires criteria=None.")
        elif self.question_type == QuestionType.CHOICE:
            if not isinstance(self.criteria, dict):
                raise ValueError(
                    "ClassifierHead with question_type='choice' requires criteria as dict[str, str]."
                )
            if not 2 <= len(self.criteria) <= 255:
                raise ValueError("choice criteria must contain between 2 and 255 options.")
            for key, val in self.criteria.items():
                if not isinstance(key, str) or not key.strip():
                    raise ValueError("choice criteria keys must be non-empty strings.")
                if not isinstance(val, str) or not val.strip():
                    raise ValueError("choice criteria values must be non-empty strings.")
        elif self.question_type == QuestionType.SCORE:
            if not isinstance(self.criteria, list):
                raise ValueError(
                    "ClassifierHead with question_type='score' requires criteria as list[str]."
                )
            if not 2 <= len(self.criteria) <= 255:
                raise ValueError("score criteria must contain between 2 and 255 ordered levels.")
            for item in self.criteria:
                if not isinstance(item, str) or not item.strip():
                    raise ValueError("score criteria levels must be non-empty strings.")
        return self


class ClassifierRequest(BaseModel):
    """Model-agnostic batch scoring request passed to a ClassifierDriver."""

    model_config = ConfigDict(extra="forbid")

    query_text: str = Field(min_length=1)
    heads: list[ClassifierHead] = Field(min_length=1)
    cloud_egress_allowed: bool = True
    max_candidates: int | None = Field(default=None, ge=1, le=1000)
    timeout_ms: int = Field(default=350, ge=1, le=10000)

    @field_validator("heads")
    @classmethod
    def _validate_unique_head_ids(cls, heads: list[ClassifierHead]) -> list[ClassifierHead]:
        seen: set[str] = set()
        for head in heads:
            if head.head_id in seen:
                raise ValueError(f"Duplicate head_id in ClassifierRequest: {head.head_id!r}")
            seen.add(head.head_id)
        return heads


class ClassifierResponse(BaseModel):
    """Calibrated and raw scores returned by a ClassifierDriver."""

    model_config = ConfigDict(extra="forbid")

    driver_id: str = Field(min_length=1)
    head_ids: list[str] = Field(default_factory=list)
    raw_scores: dict[str, float]
    calibrated_probabilities: dict[str, float]
    confidence: dict[str, float] = Field(default_factory=dict)
    choices: dict[str, str] = Field(default_factory=dict)
    choice_probabilities: dict[str, dict[str, float]] = Field(default_factory=dict)
    legends: dict[str, dict[str, str]] = Field(default_factory=dict)
    driver_latency_ms: float = Field(ge=0.0)
    is_calibrated: bool = False
    tokens_used: int = Field(default=0, ge=0)
    estimated_cost_usd: float = Field(default=0.0, ge=0.0)

    @model_validator(mode="after")
    def _validate_score_alignment(self) -> ClassifierResponse:
        if not self.head_ids and self.calibrated_probabilities:
            self.head_ids = list(self.calibrated_probabilities.keys())
        if len(set(self.head_ids)) != len(self.head_ids):
            raise ValueError("head_ids must not contain duplicates.")
        expected = set(self.head_ids)
        if set(self.raw_scores.keys()) != expected:
            raise ValueError("raw_scores keys must match head_ids exactly.")
        if set(self.calibrated_probabilities.keys()) != expected:
            raise ValueError("calibrated_probabilities keys must match head_ids exactly.")
        for head_id, prob in self.calibrated_probabilities.items():
            if not 0.0 <= prob <= 1.0:
                raise ValueError(
                    f"calibrated_probabilities[{head_id!r}]={prob} must lie in [0.0, 1.0]."
                )
        for field_name, mapping in (
            ("confidence", self.confidence),
            ("choices", self.choices),
            ("choice_probabilities", self.choice_probabilities),
            ("legends", self.legends),
        ):
            if not set(mapping.keys()).issubset(expected):
                raise ValueError(f"{field_name} keys must be a subset of head_ids.")
        for head_id, conf in self.confidence.items():
            if not 0.0 <= conf <= 1.0:
                raise ValueError(
                    f"confidence[{head_id!r}]={conf} must lie in [0.0, 1.0]."
                )
        for head_id, dist in self.choice_probabilities.items():
            for opt_key, prob in dist.items():
                if not 0.0 <= prob <= 1.0:
                    raise ValueError(
                        f"choice_probabilities[{head_id!r}][{opt_key!r}]={prob} "
                        "must lie in [0.0, 1.0]."
                    )
        return self


class IndexedGist(BaseModel):
    """Pass-0 AST/document gist record stored in SQLite FTS5."""

    model_config = ConfigDict(extra="forbid")

    workspace_hash: str = Field(min_length=1)
    rel_path: str = Field(min_length=1)
    content_hash: str = Field(min_length=1)
    language: str = Field(min_length=1)
    semantic_gist: str
    symbols: list[str] = Field(default_factory=list)
    imports: list[str] = Field(default_factory=list)
    fan_in_count: int = Field(default=0, ge=0)
    mtime_ns: int = Field(default=0, ge=0)
    is_private_tier1: bool = False
    function_hashes: dict[str, str] = Field(default_factory=dict)
    yield_boundary_count: dict[str, int] = Field(default_factory=dict)
    yield_sites: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)


class ContextUnitSpec(BaseModel):
    """Indexing and privacy air-gap rules for a declarative Domain Cartridge."""

    model_config = ConfigDict(extra="forbid")

    indexer: str = Field(min_length=1)
    include_globs: list[str] = Field(min_length=1)
    exclude_globs: list[str] = Field(default_factory=list)
    private_tier1_globs: list[str] = Field(default_factory=list)


class InvariantSpec(BaseModel):
    """Single declarative safety or policy invariant head in a Domain Cartridge."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    gist: str = Field(min_length=1)
    remediation: str = Field(min_length=1)
    scope_globs: list[str] = Field(default_factory=list)


class TruthOracleSpec(BaseModel):
    """Sub-second verification specification executed by Gate 4."""

    model_config = ConfigDict(extra="forbid")

    timeout_ms: int = Field(default=800, ge=50, le=10000)
    commands_by_extension: dict[str, list[str]] = Field(default_factory=dict)
    checks: list[str] = Field(default_factory=list)
    check_clause_completeness: bool = True
    pvq_enabled: bool = False
    pvq_sync_budget_ms: int = Field(default=500, ge=50, le=5000)
    pvq_async_enabled: bool = True
    require_spec_audit_card: bool = False


class CartridgeSpec(BaseModel):
    """Complete declarative Domain Cartridge schema."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    version: str = "1.0"
    context_unit: ContextUnitSpec
    mutation_tools: list[str]
    invariants: list[InvariantSpec]
    truth_oracle: TruthOracleSpec


class TriadCheckResult(BaseModel):
    """Mandatory Triad (Safety + Non-Vacuity Canary + Weak-Fairness Liveness) result."""

    model_config = ConfigDict(extra="forbid")

    spec_id: str = Field(min_length=1)
    safety_passed: bool
    non_vacuity_passed: bool
    liveness_passed: bool
    states_explored: int = Field(default=0, ge=0)
    latency_ms: float = Field(default=0.0, ge=0.0)
    counterexample_trace: list[dict[str, Any]] = Field(default_factory=list)
    failure_reason: str | None = None
    state_graph: dict[str, Any] = Field(default_factory=dict)

    @property
    def all_passed(self) -> bool:
        """Return True iff safety, non-vacuity canary, and liveness all passed."""
        return self.safety_passed and self.non_vacuity_passed and self.liveness_passed


class InvariantLockEntry(BaseModel):
    """Cryptographic SHA-256 invariant lock entry stored in .formal/invariants.lock."""

    model_config = ConfigDict(extra="forbid")

    spec_path: str = Field(min_length=1)
    invariant_id: str = Field(min_length=1)
    kind: Literal["safety", "canary", "liveness"] = "safety"
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    canonical_text: str = ""
    updated_at_iso: str | None = None


class VerificationReceipt(BaseModel):
    """Sealed or provisional formal verification receipt stored by the QuadGate daemon."""

    model_config = ConfigDict(extra="forbid")

    receipt_id: str = Field(min_length=1)
    workspace_hash: str = Field(min_length=1)
    fn_name: str = Field(min_length=1)
    fn_ast_hash: str = Field(min_length=1)
    commit_sha: str = ""
    solver: SolverBackend
    tier: VerificationTier
    status: VerificationStatus
    triad: TriadCheckResult | None = None
    latency_ms: float = Field(default=0.0, ge=0.0)
    seed: int | None = None
    receipt_sha256: str = ""
    branch_dirty: bool = False
    error: str | None = None
    created_at_iso: str | None = None


class SpecAuditCard(BaseModel):
    """Compact 3-line human review card emitted into SPEC_AUDIT.md."""

    model_config = ConfigDict(extra="forbid")

    module_name: str = Field(min_length=1)
    fn_name: str = Field(min_length=1)
    fn_ast_hash: str = Field(min_length=1)
    lock_status: str = Field(min_length=1)
    proven_law: str = Field(min_length=1)
    assumed_preconditions: str = Field(min_length=1)
    out_of_scope_and_receipt: str = Field(min_length=1)
    states_checked: int = Field(default=0, ge=0)
    external_vendor_assumptions: list[str] = Field(default_factory=list)


class WorkspaceStorageStats(BaseModel):
    """Per-workspace storage telemetry and retention budget."""

    model_config = ConfigDict(extra="forbid")

    workspace_hash: str = Field(min_length=1)
    workspace_root: str = Field(default="")
    last_accessed_ns: int = Field(default=0, ge=0)
    last_indexed_ns: int = Field(default=0, ge=0)
    file_count: int = Field(default=0, ge=0)
    fact_count: int = Field(default=0, ge=0)
    edge_count: int = Field(default=0, ge=0)
    trigram_mode: TrigramMode = TrigramMode.BOUNDED
    pinned: bool = False
    ttl_days: int = Field(default=30, ge=1)
    bytes_estimate: int = Field(default=0, ge=0)


class IndexCompactionReport(BaseModel):
    """Storage compaction, vacuum, and TTL eviction audit report."""

    model_config = ConfigDict(extra="forbid")

    db_path: str = Field(default="")
    pre_bytes: int = Field(default=0, ge=0)
    post_bytes: int = Field(default=0, ge=0)
    reclaimed_bytes: int = Field(default=0)
    purged_workspaces: int = Field(default=0, ge=0)
    purged_rows: int = Field(default=0, ge=0)
    purged_facts: int = Field(default=0, ge=0)
    purged_edges: int = Field(default=0, ge=0)
    migrated_auto_vacuum: bool = False
    duration_ms: float = Field(default=0.0, ge=0.0)
    workspaces: list[WorkspaceStorageStats] = Field(default_factory=list)


class BiTemporalFact(BaseModel):
    """Bi-temporal operational fact with mandatory provenance and TTL."""

    model_config = ConfigDict(extra="forbid")

    fact_id: str = Field(min_length=1)
    workspace_hash: str = Field(min_length=1)
    subject_key: str = Field(min_length=1)
    predicate: str = Field(min_length=1)
    fact_text: str = Field(min_length=1)
    fact_hash: str = Field(default="")
    source_type: str = Field(default="user")
    writer_id: str = Field(default="session")
    trust_tier: TrustTier = TrustTier.TIER2_INTERNAL
    reviewed: bool = False
    valid_from_ns: int = Field(default=0, ge=0)
    valid_to_ns: int | None = None
    ingested_at_ns: int = Field(default=0, ge=0)
    expires_at_ns: int | None = None
    is_private_tier1: bool = False
    metadata_json: str = "{}"
    metadata: dict[str, Any] = Field(default_factory=dict)


class StateEdge(BaseModel):
    """Persistent structural, co-change, or miss-event state graph edge."""

    model_config = ConfigDict(extra="forbid")

    workspace_hash: str = Field(min_length=1)
    src_node: str = Field(min_length=1)
    dst_node: str = Field(min_length=1)
    edge_type: EdgeType = EdgeType.IMPORTS
    weight: float = Field(default=1.0, ge=0.0)
    evidence_count: int = Field(default=1, ge=1)
    updated_at_ns: int = Field(default=0, ge=0)
    expires_at_ns: int | None = None


class ContextSliceItem(BaseModel):
    """Single ranked context candidate packed under a slice tier."""

    model_config = ConfigDict(extra="forbid")

    rel_path: str = Field(min_length=1)
    tier: SliceTier = SliceTier.COMPACT
    score: float = Field(default=0.0)
    gist: str = Field(default="")
    symbols: list[str] = Field(default_factory=list)
    edge_reasons: list[str] = Field(default_factory=list)
    facts: list[BiTemporalFact] = Field(default_factory=list)
    snippet: str | None = None
    token_count: int = Field(default=0, ge=0)
    is_private_tier1: bool = False
    function_hashes: dict[str, str] = Field(default_factory=dict)
    yield_boundary_count: dict[str, int] = Field(default_factory=dict)


class ContextSliceBundle(BaseModel):
    """Packaged 3-tier context slice bundle capped at <= 32 candidates."""

    model_config = ConfigDict(extra="forbid")

    workspace_hash: str = Field(min_length=1)
    query: str = Field(default="")
    candidate_count: int = Field(default=0, ge=0, le=32)
    items: list[ContextSliceItem] = Field(default_factory=list, max_length=32)
    total_tokens: int = Field(default=0, ge=0)
    token_budget: int = Field(default=2000, ge=0)
    cloud_egress_allowed: bool = True
    slice_latency_ms: float = Field(default=0.0, ge=0.0)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _sync_candidate_count(cls, data: Any) -> Any:
        if isinstance(data, dict):
            items = data.get("items")
            if isinstance(items, list) and "candidate_count" not in data:
                data["candidate_count"] = len(items)
        return data

    @model_validator(mode="after")
    def _validate_bundle_counts(self) -> ContextSliceBundle:
        if len(self.items) > 32:
            raise ValueError("items length must not exceed 32")
        if self.candidate_count != len(self.items):
            self.candidate_count = len(self.items)
        return self


class StateDeltaCapsule(BaseModel):
    """Mutation-triggered append-only delta capsule for Turn > 1 KV preservation."""

    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1)
    workspace_hash: str = Field(min_length=1)
    turn_index: int = Field(default=1, ge=1)
    has_deltas: bool = False
    changed_files: list[str] = Field(default_factory=list)
    changed_facts: list[BiTemporalFact] = Field(default_factory=list)
    capsule_text: str = Field(default="")
    cloud_egress_allowed: bool = True
    token_count: int = Field(default=0, ge=0)
    delta_latency_ms: float = Field(default=0.0, ge=0.0)
    metadata: dict[str, Any] = Field(default_factory=dict)


def deterministic_domination_allows(
    oracle_passed: bool,
    classifier_accept_prob: float = 1.0,
    *,
    min_accept_prob: float = 0.0,
) -> bool:
    """Enforce the Deterministic Domination Axiom: P(Accept | Oracle Fails) == 0."""
    if not oracle_passed:
        return False
    return float(classifier_accept_prob) >= float(min_accept_prob)


__all__ = [
    "BiTemporalFact",
    "CartridgeSpec",
    "ClassifierHead",
    "ClassifierRequest",
    "ClassifierResponse",
    "ContextSliceBundle",
    "ContextSliceItem",
    "ContextUnitSpec",
    "CounterexampleRootCause",
    "DriftClass",
    "EdgeType",
    "GateEvent",
    "GateType",
    "GateVerdict",
    "HarnessType",
    "HeadCategory",
    "IndexCompactionReport",
    "IndexedGist",
    "InvariantLockEntry",
    "InvariantSpec",
    "ModelTier",
    "QuestionType",
    "SliceTier",
    "SolverBackend",
    "SpecAuditCard",
    "StateDeltaCapsule",
    "StateEdge",
    "TriadCheckResult",
    "TrigramMode",
    "TrustTier",
    "TruthOracleSpec",
    "VerdictAction",
    "VerificationReceipt",
    "VerificationStatus",
    "VerificationTier",
    "ViolationReceipt",
    "WorkspaceStorageStats",
    "deterministic_domination_allows",
]
