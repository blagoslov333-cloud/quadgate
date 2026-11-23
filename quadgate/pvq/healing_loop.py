"""Cheap-first K=3 Triad spec synthesis governor and Decision 1 counterexample healing loop."""

from __future__ import annotations

import inspect
import json
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from quadgate.contracts import (
    ClassifierHead,
    ClassifierRequest,
    CounterexampleRootCause,
    GateType,
    GateVerdict,
    HeadCategory,
    ModelTier,
    QuestionType,
    SolverBackend,
    TriadCheckResult,
    VerdictAction,
    ViolationReceipt,
)
from quadgate.drivers.base import ClassifierDriver
from quadgate.drivers.onnx_local import ZeroDepDriver
from quadgate.kernel.gates import TierModelConfig
from quadgate.pvq.locks import verify_invariants_lock
from quadgate.pvq.triad import (
    TriadSpec,
    parse_triad_spec,
    run_triad_bfs,
    validate_triad_spec,
)

_FIDELITY_CRITERIA: list[str] = [
    "0: invalid, vacuous, or unfaithful formal model",
    "1: partial formal model missing critical branches or yield steps",
    "2: sound Triad spec covering core safety, canary, and liveness",
    "3: high-fidelity Triad spec accurately modeling code guards and yields",
]

_ROOT_CAUSE_CRITERIA: dict[str, str] = {
    CounterexampleRootCause.SYNTAX_OR_TYPE_ERR.value: (
        "Triad specification syntax, parse, identifier, or type error"
    ),
    CounterexampleRootCause.MODEL_FIDELITY_BUG.value: (
        "Formal model diverges from code yield boundaries, transitions, or preconditions"
    ),
    CounterexampleRootCause.REAL_CODE_BUG.value: (
        "Genuine safety invariant violation, race, off-by-one, or liveness defect in code"
    ),
    CounterexampleRootCause.VACUOUS_DEADLOCK.value: (
        "Vacuous deadlock or unreachable non-vacuity canary where no transitions execute"
    ),
    CounterexampleRootCause.STATE_EXPLOSION.value: (
        "State-space or timeout bound exceeded requiring Tier-2 TLC or Quint offload"
    ),
}

_TIER_COST_WEIGHT: dict[ModelTier, float] = {
    ModelTier.FLOOR: 1.0,
    ModelTier.MID: 4.0,
    ModelTier.FRONTIER: 25.0,
}


class SpecCandidateResult(BaseModel):
    """Deterministic screening and fidelity score for one candidate Triad spec draft."""

    model_config = ConfigDict(extra="forbid")

    candidate_index: int = Field(ge=0)
    tier: ModelTier
    spec_id: str = ""
    parsed: bool = False
    validation_errors: list[str] = Field(default_factory=list)
    canary_passed: bool = False
    triad_result: TriadCheckResult | None = None
    fidelity_score: float = Field(default=0.0, ge=0.0, le=1.0)
    passed_screening: bool = False
    latency_ms: float = Field(default=0.0, ge=0.0)


class SpecSynthesisOutcome(BaseModel):
    """Outcome of cheap-first K=3 Triad spec synthesis and Gate 3 ECC promotion check."""

    model_config = ConfigDict(extra="forbid")

    accepted: bool
    selected_spec: TriadSpec | None = None
    selected_candidate_index: int | None = None
    selected_tier: ModelTier
    promoted_to_frontier: bool = False
    verdict: GateVerdict
    candidates: list[SpecCandidateResult] = Field(default_factory=list)
    ecc_cost: float = Field(default=0.0, ge=0.0)
    reason: str = ""


class HealingDecision(BaseModel):
    """1-strike counterexample healing decision with strict lock-relaxation prohibition."""

    model_config = ConfigDict(extra="forbid")

    root_cause: CounterexampleRootCause
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    action: Literal["retry_floor", "promote", "block"]
    verdict: GateVerdict
    target_tier: ModelTier | None = None
    offload_tier2: bool = False
    recommended_solvers: list[SolverBackend] = Field(default_factory=list)
    allow_lock_relaxation: bool = False
    floor_retries_allowed: int = Field(default=0, ge=0, le=1)
    strike_count: int = Field(default=0, ge=0)
    next_strike_count: int = Field(default=1, ge=1)
    escalate_to_human: bool = False
    reason: str = ""


def _summarize_spec_for_fidelity(spec: TriadSpec) -> str:
    action_names = ", ".join(act.name for act in spec.actions[:8]) or "none"
    return (
        f"spec_id={spec.spec_id}; fn={spec.fn_name}; "
        f"actions=[{action_names}]; "
        f"safety={spec.safety_invariants[:3]}; "
        f"canary={spec.canary_predicates[:2]}; "
        f"liveness={spec.liveness_predicates[:2]}"
    )


async def _maybe_await(val: Any) -> Any:
    if inspect.isawaitable(val):
        return await val
    return val


class SpecSynthesisGovernor:
    """Cheap-first K=3 Triad spec drafter with deterministic syntax/canary + Decision 1 fidelity."""

    def __init__(
        self,
        *,
        driver: ClassifierDriver | None = None,
        k: int = 3,
        max_states: int = 1000,
        timeout_ms: float = 400.0,
        min_fidelity_score: float = 0.0,
        require_all_triad_pass: bool = False,
        tiers: TierModelConfig | None = None,
    ) -> None:
        if k < 1:
            raise ValueError(f"k must be >= 1; got {k}.")
        self.driver = driver
        self.k = int(k)
        self.max_states = int(max_states)
        self.timeout_ms = float(timeout_ms)
        self.min_fidelity_score = float(min_fidelity_score)
        self.require_all_triad_pass = bool(require_all_triad_pass)
        self.tiers = tiers or TierModelConfig()

    def _select_driver(self, cloud_egress_allowed: bool) -> ClassifierDriver:
        if self.driver is not None:
            if self.driver.capabilities.is_cloud and not cloud_egress_allowed:
                return ZeroDepDriver()
            return self.driver
        return ZeroDepDriver()

    async def synthesize_and_screen(
        self,
        *,
        query_text: str = "",
        code_context: str = "",
        drafts: Sequence[TriadSpec | dict[str, Any] | str] | None = None,
        draft_generator: Callable[[int, ModelTier], Any] | None = None,
        tier: ModelTier = ModelTier.FLOOR,
        cloud_egress_allowed: bool = True,
    ) -> SpecSynthesisOutcome:
        """Screen up to K cheap-first drafts and promote to Frontier on 1-strike all-fail."""
        t0 = time.perf_counter()
        raw_drafts: list[Any] = []
        if drafts is not None:
            raw_drafts = list(drafts[: self.k])
        elif draft_generator is not None:
            for idx in range(self.k):
                raw_drafts.append(await _maybe_await(draft_generator(idx, tier)))
        else:
            raise ValueError("Either drafts or draft_generator must be provided.")

        candidates: list[SpecCandidateResult] = []
        surviving_specs: dict[int, TriadSpec] = {}

        # Stage 1: Deterministic Triad syntax parse + validate_triad_spec + non-vacuity canary BFS
        for idx, raw in enumerate(raw_drafts):
            c_t0 = time.perf_counter()
            try:
                spec = parse_triad_spec(raw, spec_id=f"draft_{idx}")
            except Exception as exc:  # noqa: BLE001
                candidates.append(
                    SpecCandidateResult(
                        candidate_index=idx,
                        tier=tier,
                        spec_id=f"draft_{idx}",
                        parsed=False,
                        validation_errors=[f"Parse error: {exc}"],
                        canary_passed=False,
                        passed_screening=False,
                        latency_ms=(time.perf_counter() - c_t0) * 1000.0,
                    )
                )
                continue

            val_errors = validate_triad_spec(spec)
            if val_errors:
                candidates.append(
                    SpecCandidateResult(
                        candidate_index=idx,
                        tier=tier,
                        spec_id=spec.spec_id,
                        parsed=True,
                        validation_errors=val_errors,
                        canary_passed=False,
                        passed_screening=False,
                        latency_ms=(time.perf_counter() - c_t0) * 1000.0,
                    )
                )
                continue

            triad_res = run_triad_bfs(
                spec,
                max_states=self.max_states,
                timeout_ms=self.timeout_ms,
            )
            passed_det = triad_res.all_passed if self.require_all_triad_pass else triad_res.non_vacuity_passed
            candidates.append(
                SpecCandidateResult(
                    candidate_index=idx,
                    tier=tier,
                    spec_id=spec.spec_id,
                    parsed=True,
                    validation_errors=[],
                    canary_passed=bool(triad_res.non_vacuity_passed),
                    triad_result=triad_res,
                    passed_screening=passed_det,
                    latency_ms=(time.perf_counter() - c_t0) * 1000.0,
                )
            )
            if passed_det:
                surviving_specs[idx] = spec

        # Stage 2: Score surviving drafts via Decision 1 fidelity (QuestionType.SCORE)
        if surviving_specs:
            active_driver = self._select_driver(cloud_egress_allowed)
            fidelity_heads = [
                ClassifierHead(
                    head_id=f"spec_fidelity_{idx}",
                    candidate_text=_summarize_spec_for_fidelity(spec),
                    category=HeadCategory.CANDIDATE,
                    question_type=QuestionType.SCORE,
                    criteria=list(_FIDELITY_CRITERIA),
                    metadata={"candidate_index": idx, "spec_id": spec.spec_id},
                )
                for idx, spec in surviving_specs.items()
            ]
            req_query = "\n".join(p for p in (query_text.strip(), code_context.strip()) if p) or (
                "Evaluate Triad formal specification fidelity against target code behavior."
            )
            resp = await active_driver.classify(
                ClassifierRequest(
                    query_text=req_query,
                    heads=fidelity_heads,
                    cloud_egress_allowed=cloud_egress_allowed,
                )
            )
            for cand in candidates:
                if not cand.passed_screening:
                    continue
                hid = f"spec_fidelity_{cand.candidate_index}"
                cand.fidelity_score = float(resp.calibrated_probabilities.get(hid, 0.0))
                if cand.fidelity_score < self.min_fidelity_score:
                    cand.passed_screening = False

        passing = [c for c in candidates if c.passed_screening]
        cheap_cost = len(raw_drafts) * _TIER_COST_WEIGHT.get(tier, 1.0)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        if not passing:
            # 1-strike ECC promotion to Frontier when all K cheap drafts fail
            total_ecc_cost = cheap_cost + _TIER_COST_WEIGHT[ModelTier.FRONTIER]
            verdict = GateVerdict(
                action=VerdictAction.PROMOTE,
                gate=GateType.SUBAGENT_GOVERNOR,
                target_tier=ModelTier.FRONTIER,
                updated_model=self.tiers.frontier,
                latency_ms=elapsed_ms,
                reason=(
                    f"All {len(raw_drafts)} {tier.value} Triad spec drafts failed deterministic "
                    "syntax/canary or fidelity screening; 1-strike ECC promoted to frontier."
                ),
            )
            return SpecSynthesisOutcome(
                accepted=False,
                selected_spec=None,
                selected_candidate_index=None,
                selected_tier=ModelTier.FRONTIER,
                promoted_to_frontier=True,
                verdict=verdict,
                candidates=candidates,
                ecc_cost=total_ecc_cost,
                reason=verdict.reason or "",
            )

        best = max(
            passing,
            key=lambda c: (
                c.fidelity_score,
                bool(c.triad_result and c.triad_result.all_passed),
                c.triad_result.states_explored if c.triad_result else 0,
                -c.candidate_index,
            ),
        )
        chosen_spec = surviving_specs[best.candidate_index]
        verdict = GateVerdict(
            action=VerdictAction.ALLOW,
            gate=GateType.SUBAGENT_GOVERNOR,
            target_tier=tier,
            latency_ms=elapsed_ms,
            reason=(
                f"Selected cheap-first {tier.value} candidate #{best.candidate_index} "
                f"({chosen_spec.spec_id}) with fidelity={best.fidelity_score:.3f}."
            ),
        )
        return SpecSynthesisOutcome(
            accepted=True,
            selected_spec=chosen_spec,
            selected_candidate_index=best.candidate_index,
            selected_tier=tier,
            promoted_to_frontier=False,
            verdict=verdict,
            candidates=candidates,
            ecc_cost=cheap_cost,
            reason=verdict.reason or "",
        )


class CounterexampleHealer:
    """Decision 1 counterexample classifier and 1-strike ECC healing governor."""

    def __init__(
        self,
        *,
        driver: ClassifierDriver | None = None,
        tiers: TierModelConfig | None = None,
    ) -> None:
        self.driver = driver
        self.tiers = tiers or TierModelConfig()

    @staticmethod
    def _build_ce_query(
        triad_result: TriadCheckResult | None,
        failure_reason: str,
        code_snippet: str,
        spec_text: str,
    ) -> str:
        parts: list[str] = []
        if triad_result is not None:
            parts.append(
                f"spec_id={triad_result.spec_id} safety={triad_result.safety_passed} "
                f"non_vacuity={triad_result.non_vacuity_passed} liveness={triad_result.liveness_passed} "
                f"states_explored={triad_result.states_explored}"
            )
            if triad_result.failure_reason:
                parts.append(f"triad_failure={triad_result.failure_reason}")
            if triad_result.counterexample_trace:
                parts.append(f"trace={json.dumps(triad_result.counterexample_trace[:5], default=str)}")
        if failure_reason.strip():
            parts.append(f"failure_reason={failure_reason.strip()}")
        if code_snippet.strip():
            parts.append(f"code:\n{code_snippet.strip()}")
        if spec_text.strip():
            parts.append(f"spec:\n{spec_text.strip()}")
        return "\n".join(parts) or "Classify Triad counterexample root cause."

    @staticmethod
    def _heuristic_classify(
        triad_result: TriadCheckResult | None,
        failure_reason: str,
        max_states: int,
    ) -> tuple[CounterexampleRootCause, float] | None:
        combined = " ".join(
            p
            for p in (
                failure_reason,
                triad_result.failure_reason if triad_result and triad_result.failure_reason else "",
            )
            if p
        ).lower()

        if any(
            kw in combined
            for kw in (
                "syntax",
                "parse error",
                "failed to parse",
                "triadexpressionerror",
                "type error",
                "unknown or forbidden identifier",
                "evaluation error",
            )
        ):
            return CounterexampleRootCause.SYNTAX_OR_TYPE_ERR, 0.92

        if (triad_result is not None and not triad_result.non_vacuity_passed) or any(
            kw in combined for kw in ("vacuous", "0 transitions enabled", "canary")
        ):
            return CounterexampleRootCause.VACUOUS_DEADLOCK, 0.92

        if (triad_result is not None and triad_result.states_explored >= max_states) or any(
            kw in combined for kw in ("state explosion", "max_states", "state-space", "timeout")
        ):
            return CounterexampleRootCause.STATE_EXPLOSION, 0.90

        if any(
            kw in combined
            for kw in (
                "fidelity",
                "collapsed",
                "atomicity",
                "yield boundary",
                "model diverges",
                "missing transition",
            )
        ):
            return CounterexampleRootCause.MODEL_FIDELITY_BUG, 0.88

        if (
            triad_result is not None
            and (not triad_result.safety_passed or not triad_result.liveness_passed)
        ) or any(
            kw in combined
            for kw in (
                "safety invariant",
                "violated",
                "liveness violation",
                "real_code_bug",
                "double-spend",
                "off-by-one",
            )
        ):
            return CounterexampleRootCause.REAL_CODE_BUG, 0.90

        return None

    async def classify_counterexample(
        self,
        triad_result: TriadCheckResult | None = None,
        *,
        failure_reason: str = "",
        code_snippet: str = "",
        spec_text: str = "",
        max_states: int = 10_000,
        cloud_egress_allowed: bool = True,
    ) -> tuple[CounterexampleRootCause, float]:
        """Classify a counterexample into one of 5 root causes using Decision 1 choice + fallback."""
        query = self._build_ce_query(triad_result, failure_reason, code_snippet, spec_text)
        head = ClassifierHead(
            head_id="counterexample_root_cause",
            candidate_text="Classify the Triad formal verification counterexample root cause.",
            category=HeadCategory.PRAGMATIC,
            question_type=QuestionType.CHOICE,
            criteria=dict(_ROOT_CAUSE_CRITERIA),
        )

        use_cloud_or_custom = (
            self.driver is not None
            and not isinstance(self.driver, ZeroDepDriver)
            and (cloud_egress_allowed or not self.driver.capabilities.is_cloud)
        )
        if use_cloud_or_custom and self.driver is not None:
            try:
                resp = await self.driver.classify(
                    ClassifierRequest(
                        query_text=query,
                        heads=[head],
                        cloud_egress_allowed=cloud_egress_allowed,
                    )
                )
                raw_choice = resp.choices.get("counterexample_root_cause")
                dist = resp.choice_probabilities.get("counterexample_root_cause", {})
                if raw_choice:
                    cause = CounterexampleRootCause(raw_choice)
                    conf = float(
                        resp.confidence.get(
                            "counterexample_root_cause",
                            dist.get(raw_choice, 0.85),
                        )
                    )
                    return cause, min(1.0, max(0.0, conf))
                if dist:
                    best_key = max(dist, key=dist.__getitem__)
                    return CounterexampleRootCause(best_key), min(1.0, max(0.0, float(dist[best_key])))
            except Exception as exc:  # noqa: BLE001
                # Fall back deterministically to offline heuristics when cloud/custom driver fails.
                _ = exc

        heuristic = self._heuristic_classify(triad_result, failure_reason, max_states)
        if heuristic is not None:
            return heuristic

        fallback_driver = self.driver if isinstance(self.driver, ZeroDepDriver) else ZeroDepDriver()
        resp = await fallback_driver.classify(
            ClassifierRequest(query_text=query, heads=[head], cloud_egress_allowed=False)
        )
        raw_choice = resp.choices.get("counterexample_root_cause")
        dist = resp.choice_probabilities.get("counterexample_root_cause", {})
        if raw_choice:
            return CounterexampleRootCause(raw_choice), float(dist.get(raw_choice, 0.5))
        return CounterexampleRootCause.REAL_CODE_BUG, 0.5

    def _promote_decision(
        self,
        *,
        t0: float,
        root_cause: CounterexampleRootCause,
        confidence: float,
        strike_count: int,
        reason: str,
        offload_tier2: bool = False,
        recommended_solvers: list[SolverBackend] | None = None,
        escalate_to_human: bool = False,
    ) -> HealingDecision:
        verdict = GateVerdict(
            action=VerdictAction.PROMOTE,
            gate=GateType.STOP_AUDIT,
            target_tier=ModelTier.FRONTIER,
            updated_model=self.tiers.frontier,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
            reason=reason,
        )
        return HealingDecision(
            root_cause=root_cause,
            confidence=confidence,
            action=VerdictAction.PROMOTE.value,
            verdict=verdict,
            target_tier=ModelTier.FRONTIER,
            offload_tier2=offload_tier2,
            recommended_solvers=recommended_solvers or [],
            allow_lock_relaxation=False,
            floor_retries_allowed=0,
            strike_count=strike_count,
            next_strike_count=strike_count + 1,
            escalate_to_human=escalate_to_human,
            reason=reason,
        )

    def decide_healing_action(
        self,
        root_cause: CounterexampleRootCause,
        *,
        strike_count: int = 0,
        confidence: float = 1.0,
        workspace_root: Path | str | None = None,
        spec_path: str | None = None,
        proposed_spec_text: str | None = None,
        violated_path: str | None = None,
    ) -> HealingDecision:
        """Apply 1-strike ECC healing policy and refuse any locked invariant relaxation."""
        t0 = time.perf_counter()
        safe_strike = max(0, int(strike_count))
        safe_conf = min(1.0, max(0.0, float(confidence)))

        # Deterministic Domination: NEVER allow relaxing or weakening .formal/invariants.lock
        if workspace_root is not None and (proposed_spec_text is not None or spec_path is not None):
            lock_receipt = verify_invariants_lock(
                workspace_root,
                target_path=spec_path,
                proposed_text=proposed_spec_text,
                bypass_gates=False,
            )
            if lock_receipt is not None:
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                verdict = GateVerdict(
                    action=VerdictAction.BLOCK,
                    gate=GateType.FIREWALL,
                    violation_receipt=lock_receipt,
                    latency_ms=elapsed_ms,
                    reason=lock_receipt.remediation,
                )
                return HealingDecision(
                    root_cause=root_cause,
                    confidence=safe_conf,
                    action=VerdictAction.BLOCK.value,
                    verdict=verdict,
                    target_tier=None,
                    allow_lock_relaxation=False,
                    floor_retries_allowed=0,
                    strike_count=safe_strike,
                    next_strike_count=max(1, safe_strike + 1),
                    escalate_to_human=True,
                    reason=lock_receipt.remediation,
                )

        if root_cause in (
            CounterexampleRootCause.SYNTAX_OR_TYPE_ERR,
            CounterexampleRootCause.VACUOUS_DEADLOCK,
        ):
            if safe_strike == 0:
                reason = (
                    f"{root_cause.value} on strike 0: allowing 1 bounded Floor repair retry "
                    "(locked invariants remain immutable)."
                )
                verdict = GateVerdict(
                    action=VerdictAction.MODIFY,
                    gate=GateType.STOP_AUDIT,
                    target_tier=ModelTier.FLOOR,
                    updated_model=self.tiers.floor,
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                    reason=reason,
                )
                return HealingDecision(
                    root_cause=root_cause,
                    confidence=safe_conf,
                    action="retry_floor",
                    verdict=verdict,
                    target_tier=ModelTier.FLOOR,
                    allow_lock_relaxation=False,
                    floor_retries_allowed=1,
                    strike_count=safe_strike,
                    next_strike_count=1,
                    escalate_to_human=False,
                    reason=reason,
                )

            return self._promote_decision(
                t0=t0,
                root_cause=root_cause,
                confidence=safe_conf,
                strike_count=safe_strike,
                escalate_to_human=True,
                reason=(
                    f"{root_cause.value} at strike {safe_strike} >= 1: 1-strike circuit breaker "
                    "promotes to Frontier and escalates."
                ),
            )

        if root_cause == CounterexampleRootCause.STATE_EXPLOSION:
            return self._promote_decision(
                t0=t0,
                root_cause=root_cause,
                confidence=safe_conf,
                strike_count=safe_strike,
                offload_tier2=True,
                recommended_solvers=[SolverBackend.TLC, SolverBackend.QUINT],
                reason=(
                    "State-space bound exceeded: promoting and offloading to Async Tier-2 solvers "
                    "(TLC / Quint)."
                ),
            )

        if root_cause == CounterexampleRootCause.MODEL_FIDELITY_BUG:
            return self._promote_decision(
                t0=t0,
                root_cause=root_cause,
                confidence=safe_conf,
                strike_count=safe_strike,
                reason=(
                    "Model fidelity divergence detected: promoting directly to Frontier without "
                    "weakening locked invariants."
                ),
            )

        # REAL_CODE_BUG: immediate halt, zero Floor retries, never relax locked invariants.
        next_strike = max(1, safe_strike + 1)
        reason = (
            "REAL_CODE_BUG counterexample detected: halting immediately with zero Floor retries "
            "and refusing invariant lock relaxation."
        )
        receipt = ViolationReceipt(
            rule_id="PVQ_REAL_CODE_BUG_HALT",
            score=1.0,
            stage="deterministic_2a",
            remediation=reason,
            strike_count=next_strike,
            escalate_to_human=True,
            violated_path=violated_path or spec_path,
        )
        verdict = GateVerdict(
            action=VerdictAction.BLOCK,
            gate=GateType.STOP_AUDIT,
            violation_receipt=receipt,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
            reason=reason,
        )
        return HealingDecision(
            root_cause=root_cause,
            confidence=safe_conf,
            action=VerdictAction.BLOCK.value,
            verdict=verdict,
            target_tier=None,
            allow_lock_relaxation=False,
            floor_retries_allowed=0,
            strike_count=safe_strike,
            next_strike_count=next_strike,
            escalate_to_human=True,
            reason=reason,
        )


__all__ = [
    "CounterexampleHealer",
    "HealingDecision",
    "SpecCandidateResult",
    "SpecSynthesisGovernor",
    "SpecSynthesisOutcome",
]
