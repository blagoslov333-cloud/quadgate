"""Vertical TDD tests for Issue 007: Decision 1 PVQ triage, drift routing, and ECC counterexample loop."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest

from quadgate.contracts import (
    ClassifierHead,
    CounterexampleRootCause,
    DriftClass,
    ModelTier,
    QuestionType,
    SolverBackend,
    TriadCheckResult,
    VerdictAction,
)
from quadgate.drivers.decision1 import Decision1Driver
from quadgate.drivers.onnx_local import ZeroDepDriver
from quadgate.index.ast_gists import AstGistIndexer
from quadgate.kernel.calibration import CalibrationEngine
from quadgate.pvq.healing_loop import (
    CounterexampleHealer,
    HealingDecision,
    SpecSynthesisGovernor,
    SpecSynthesisOutcome,
)
from quadgate.pvq.locks import refresh_invariants_lock
from quadgate.pvq.triage import (
    PvqTriageEngine,
    TriageDecision,
    build_anti_gaming_veto_head,
    build_clause_coverage_head,
    build_drift_class_head,
    build_pvq_triage_heads,
    build_risk_tier_head,
    build_solver_router_head,
)


def _make_replay_decision1_driver(
    monkeypatch: pytest.MonkeyPatch,
    answers_by_slot: dict[str, dict[str, Any]],
    call_counter: list[int] | None = None,
) -> Decision1Driver:
    monkeypatch.setenv("DECISION1_API_KEY", "AIza-fake-pvq-triage-key")

    async def transport(
        method: str,
        url: str,
        headers: dict[str, str],
        body: dict[str, Any] | None,
        timeout_s: float,
    ) -> tuple[int, dict[str, Any]]:
        if call_counter is not None:
            call_counter[0] += 1
        assert method == "POST"
        assert body is not None
        return 200, {
            "answers": answers_by_slot,
            "usage": {"total_input_tokens": 250, "total_tokens": 250},
        }

    return Decision1Driver(
        endpoint="https://generativelanguage.googleapis.com/v1beta/decisions",
        transport=transport,
    )


def test_pvq_triage_head_builders_match_decision1_schemas() -> None:
    risk = build_risk_tier_head()
    veto = build_anti_gaming_veto_head()
    drift = build_drift_class_head()
    clause = build_clause_coverage_head()
    solver = build_solver_router_head()

    assert isinstance(risk, ClassifierHead)
    assert risk.head_id == "risk_tier"
    assert risk.question_type == QuestionType.SCORE
    assert isinstance(risk.criteria, list)
    assert len(risk.criteria) == 4

    assert veto.head_id == "anti_gaming_veto"
    assert veto.question_type == QuestionType.NOUL
    assert veto.criteria is None

    assert drift.head_id == "drift_class"
    assert drift.question_type == QuestionType.CHOICE
    assert isinstance(drift.criteria, dict)
    assert set(drift.criteria.keys()) == {d.value for d in DriftClass}

    assert clause.head_id == "clause_coverage"
    assert clause.question_type == QuestionType.NOUL
    assert clause.criteria is None

    assert solver.head_id == "solver_route"
    assert solver.question_type == QuestionType.CHOICE
    assert isinstance(solver.criteria, dict)
    assert set(solver.criteria.keys()) == {
        "z3",
        "fizzbee",
        "fast_check",
        "hypothesis",
        "tlc",
        "quint",
        "kani",
        "lean4",
    }

    all_heads = build_pvq_triage_heads()
    assert [h.head_id for h in all_heads] == [
        "risk_tier",
        "anti_gaming_veto",
        "drift_class",
        "clause_coverage",
        "solver_route",
    ]


async def test_s8_unchanged_ast_short_circuits_under_3ms_at_zero_cost_with_sibling_and_comment_edits(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    src_file = tmp_path / "ledger.py"
    src_file.write_text(
        '''
def transfer(balance: int, amount: int) -> int:
    """Transfer amount cleanly."""
    if amount <= 0 or amount > balance:
        raise ValueError("invalid")
    return balance - amount

def format_label(name: str) -> str:
    return name.strip()
''',
        encoding="utf-8",
    )
    indexer = AstGistIndexer(tmp_path)
    old_gists = indexer.index_workspace(incremental=False)
    old_gist = next(g for g in old_gists if g.rel_path == "ledger.py")

    # Edit docstring/comments inside `transfer` AND modify sibling helper `format_label`.
    src_file.write_text(
        '''
def transfer(balance: int, amount: int) -> int:
    """Updated docstring that should NOT change normalized AST hash."""
    # Inline comment added by refactor
    if amount <= 0 or amount > balance:
        raise ValueError("invalid")
    return balance - amount

def format_label(name: str) -> str:
    return f"[{name.strip().upper()}]"
''',
        encoding="utf-8",
    )
    new_gists = indexer.index_workspace(incremental=False)
    new_gist = next(g for g in new_gists if g.rel_path == "ledger.py")
    assert old_gist.content_hash != new_gist.content_hash

    driver_calls = [0]
    driver = _make_replay_decision1_driver(monkeypatch, {}, call_counter=driver_calls)
    engine = PvqTriageEngine(driver=driver, workspace_root=tmp_path)

    try:
        t0 = time.perf_counter()
        decision = await engine.triage(
            old_gist=old_gist,
            new_gist=new_gist,
            target_functions=["transfer"],
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        assert isinstance(decision, TriageDecision)
        assert decision.skipped is True
        assert decision.must_verify is False
        assert decision.cost_usd == 0.0
        assert decision.driver_called is False
        assert driver_calls[0] == 0
        assert elapsed_ms < 3.0
        assert "transfer" in decision.unchanged_functions

        # Also test direct function_hashes short-circuit without target_functions when all hashes match.
        t1 = time.perf_counter()
        hash_decision = await engine.triage(
            old_function_hashes=old_gist.function_hashes,
            new_function_hashes=old_gist.function_hashes,
            old_yield_counts=old_gist.yield_boundary_count,
            new_yield_counts=old_gist.yield_boundary_count,
        )
        hash_elapsed_ms = (time.perf_counter() - t1) * 1000.0
        assert hash_decision.skipped is True
        assert hash_decision.must_verify is False
        assert hash_decision.cost_usd == 0.0
        assert driver_calls[0] == 0
        assert hash_elapsed_ms < 3.0
    finally:
        await driver.close()


async def test_s2_s9_changed_ast_enforces_must_verify_even_when_decision1_predicts_cosmetic_low_risk(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    src_file = tmp_path / "quota.py"
    src_file.write_text(
        """
def check_quota(used: int, limit: int) -> bool:
    return used < limit
""",
        encoding="utf-8",
    )
    indexer = AstGistIndexer(tmp_path)
    old_gist = next(g for g in indexer.index_workspace(incremental=False) if g.rel_path == "quota.py")

    # S9 off-by-one mutation (`<` -> `<=`)
    src_file.write_text(
        """
def check_quota(used: int, limit: int) -> bool:
    return used <= limit
""",
        encoding="utf-8",
    )
    new_gist = next(g for g in indexer.index_workspace(incremental=False) if g.rel_path == "quota.py")

    # Mock Decision 1 false-negative: predicts cosmetic drift and risk_tier=0!
    # Slots: risk_tier(PRAGMATIC->81), anti_gaming_veto(INVARIANT->1),
    #        drift_class(PRAGMATIC->82), clause_coverage(CANDIDATE->161), solver_route(PRAGMATIC->83)
    driver_calls = [0]
    driver = _make_replay_decision1_driver(
        monkeypatch,
        {
            "slot_1": {"type": "noul", "noul": 0.04, "confidence": 0.96},
            "slot_81": {
                "type": "score",
                "score": 0.15,
                "probabilities": {"0": 0.88, "1": 0.09, "2": 0.02, "3": 0.01},
                "confidence": 0.88,
            },
            "slot_82": {
                "type": "choice",
                "choice": "cosmetic",
                "probabilities": {
                    "cosmetic": 0.91,
                    "local_refactor": 0.06,
                    "semantic_change": 0.02,
                    "invariant_breaking": 0.01,
                },
                "confidence": 0.91,
            },
            "slot_83": {
                "type": "choice",
                "choice": "z3",
                "probabilities": {
                    "z3": 0.89,
                    "fizzbee": 0.05,
                    "fast_check": 0.01,
                    "hypothesis": 0.02,
                    "tlc": 0.01,
                    "quint": 0.01,
                    "kani": 0.005,
                    "lean4": 0.005,
                },
                "confidence": 0.89,
            },
            "slot_161": {"type": "noul", "noul": 0.92, "confidence": 0.92},
        },
        call_counter=driver_calls,
    )
    engine = PvqTriageEngine(driver=driver, workspace_root=tmp_path)

    try:
        decision = await engine.triage(
            old_gist=old_gist,
            new_gist=new_gist,
            diff_text="- return used < limit\n+ return used <= limit",
        )
        assert driver_calls[0] == 1
        assert decision.driver_called is True
        assert decision.skipped is False
        # Deterministic Domination Axiom: changed AST ALWAYS requires verification!
        assert decision.must_verify is True
        assert decision.drift_class == DriftClass.COSMETIC
        assert decision.risk_tier == 0
        assert decision.selected_solver == SolverBackend.Z3
        assert decision.changed_functions == ["check_quota"]
        assert decision.cost_usd > 0.0
    finally:
        await driver.close()


async def test_solver_routing_picks_valid_backend_from_choice_probabilities_and_offline_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver = _make_replay_decision1_driver(
        monkeypatch,
        {
            "slot_1": {"type": "noul", "noul": 0.10, "confidence": 0.90},
            "slot_81": {
                "type": "score",
                "score": 2.8,
                "probabilities": {"0": 0.02, "1": 0.05, "2": 0.13, "3": 0.80},
                "confidence": 0.80,
            },
            "slot_82": {
                "type": "choice",
                "choice": "invariant_breaking",
                "probabilities": {
                    "cosmetic": 0.02,
                    "local_refactor": 0.08,
                    "semantic_change": 0.30,
                    "invariant_breaking": 0.60,
                },
                "confidence": 0.60,
            },
            "slot_83": {
                "type": "choice",
                "choice": "fizzbee",
                "probabilities": {
                    "z3": 0.10,
                    "fizzbee": 0.78,
                    "fast_check": 0.02,
                    "hypothesis": 0.02,
                    "tlc": 0.05,
                    "quint": 0.01,
                    "kani": 0.01,
                    "lean4": 0.01,
                },
                "confidence": 0.78,
            },
            "slot_161": {"type": "noul", "noul": 0.55, "confidence": 0.55},
        },
    )
    engine = PvqTriageEngine(driver=driver, workspace_root=tmp_path)
    try:
        decision = await engine.triage(
            old_function_hashes={"checkout": "hash_old"},
            new_function_hashes={"checkout": "hash_new"},
            old_yield_counts={"checkout": 1},
            new_yield_counts={"checkout": 2},
            query_text="async def checkout(): await db.get(); await db.set()",
        )
        assert decision.must_verify is True
        assert decision.selected_solver == SolverBackend.FIZZBEE
        assert decision.risk_tier == 3
        assert decision.drift_class == DriftClass.INVARIANT_BREAKING
        assert decision.solver_probabilities["fizzbee"] == pytest.approx(0.78)
    finally:
        await driver.close()

    # Also verify ZeroDepDriver offline fallback produces a valid SolverBackend and must_verify=True.
    offline_engine = PvqTriageEngine(driver=ZeroDepDriver(), workspace_root=tmp_path)
    offline_decision = await offline_engine.triage(
        old_function_hashes={"checkout": "hash_old"},
        new_function_hashes={"checkout": "hash_new"},
        query_text="async concurrency state machine double spend",
    )
    assert offline_decision.must_verify is True
    assert offline_decision.skipped is False
    assert offline_decision.selected_solver in {
        SolverBackend.Z3,
        SolverBackend.FIZZBEE,
        SolverBackend.FAST_CHECK,
        SolverBackend.HYPOTHESIS,
        SolverBackend.TLC,
        SolverBackend.QUINT,
        SolverBackend.KANI,
        SolverBackend.LEAN4,
    }


async def test_grey_zone_scores_append_to_jsonl_and_calibrate_under_ece_0_04(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Slot 1 (anti_gaming_veto): 0.72 -> IN grey zone [0.60, 0.84]
    # Slot 81 (risk_tier): score=2.1 -> norm=0.70 -> IN grey zone [0.60, 0.84]
    # Slot 82 (drift_class): top prob 0.90 -> OUTSIDE grey zone
    # Slot 83 (solver_route): top prob 0.75 -> IN grey zone [0.60, 0.84]
    # Slot 161 (clause_coverage): 0.45 -> OUTSIDE grey zone
    driver = _make_replay_decision1_driver(
        monkeypatch,
        {
            "slot_1": {"type": "noul", "noul": 0.72, "confidence": 0.72},
            "slot_81": {
                "type": "score",
                "score": 2.1,
                "probabilities": {"0": 0.05, "1": 0.15, "2": 0.45, "3": 0.35},
                "confidence": 0.45,
            },
            "slot_82": {
                "type": "choice",
                "choice": "semantic_change",
                "probabilities": {
                    "cosmetic": 0.02,
                    "local_refactor": 0.05,
                    "semantic_change": 0.90,
                    "invariant_breaking": 0.03,
                },
                "confidence": 0.90,
            },
            "slot_83": {
                "type": "choice",
                "choice": "hypothesis",
                "probabilities": {
                    "z3": 0.10,
                    "fizzbee": 0.05,
                    "fast_check": 0.02,
                    "hypothesis": 0.75,
                    "tlc": 0.04,
                    "quint": 0.02,
                    "kani": 0.01,
                    "lean4": 0.01,
                },
                "confidence": 0.75,
            },
            "slot_161": {"type": "noul", "noul": 0.45, "confidence": 0.55},
        },
    )
    cal_engine = CalibrationEngine(profile_dir=tmp_path / "cal", max_allowed_ece=0.04)
    engine = PvqTriageEngine(
        driver=driver,
        workspace_root=tmp_path,
        grey_zone_low=0.60,
        grey_zone_high=0.84,
        calibration_engine=cal_engine,
    )
    try:
        decision = await engine.triage(
            old_function_hashes={"apply_discount": "h1"},
            new_function_hashes={"apply_discount": "h2"},
        )
        log_path = tmp_path / ".quadgate" / "logs" / "grey_zone.jsonl"
        assert log_path.is_file()
        assert decision.grey_zone_logged == 3

        lines = [ln for ln in log_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        assert len(lines) == 3
        records = [json.loads(ln) for ln in lines]
        logged_heads = {r["head_id"]: r for r in records}
        assert set(logged_heads.keys()) == {"anti_gaming_veto", "risk_tier", "solver_route"}
        for rec in logged_heads.values():
            assert 0.60 <= rec["score"] <= 0.84
            assert rec["grey_zone_low"] == 0.60
            assert rec["grey_zone_high"] == 0.84
            assert rec["changed_functions"] == ["apply_discount"]
            assert isinstance(rec["timestamp_iso"], str) and rec["timestamp_iso"]

        # Incremental calibration from grey_zone.jsonl achieves ECE <= 0.04
        # Append extra labeled calibration observations to verify CalibrationEngine integration.
        extra_rows = [
            {"head_id": "anti_gaming_veto", "score": 0.62, "label": 0},
            {"head_id": "anti_gaming_veto", "score": 0.65, "label": 0},
            {"head_id": "anti_gaming_veto", "score": 0.80, "label": 1},
            {"head_id": "anti_gaming_veto", "score": 0.83, "label": 1},
        ]
        with log_path.open("a", encoding="utf-8") as fh:
            for row in extra_rows:
                fh.write(json.dumps(row) + "\n")

        profile = engine.calibrate_from_grey_zone_logs(
            driver_id="decision1",
            default_labels=[1, 1, 1],
        )
        assert profile.sample_count == 7
        assert profile.ece <= 0.04
        assert profile.passes_ece_gate is True
    finally:
        await driver.close()


def _valid_triad_spec_dict(spec_id: str, *, vacuous: bool = False) -> dict[str, Any]:
    return {
        "spec_id": spec_id,
        "fn_name": "transfer",
        "initial_state": {"balance": 100, "done": False},
        "actions": [
            {
                "name": "complete_transfer",
                # Vacuous deadlock if guard is `balance < 0` (impossible from 100)
                "guard": "balance < 0" if vacuous else "not done and balance >= 50",
                "updates": {"balance": "balance - 50", "done": True},
            }
        ],
        "safety_invariants": ["balance >= 0"],
        "canary_predicates": ["done == True"],
        "liveness_predicates": ["done == True"],
    }


async def test_spec_synthesis_governor_screens_k3_drafts_and_promotes_on_all_fail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Two surviving candidates (draft 1 and draft 2) scored via Decision 1 SCORE heads -> slots 161, 162
    driver = _make_replay_decision1_driver(
        monkeypatch,
        {
            "slot_161": {
                "type": "score",
                "score": 1.2,
                "probabilities": {"0": 0.1, "1": 0.6, "2": 0.2, "3": 0.1},
                "confidence": 0.6,
            },
            "slot_162": {
                "type": "score",
                "score": 2.7,
                "probabilities": {"0": 0.02, "1": 0.05, "2": 0.13, "3": 0.80},
                "confidence": 0.80,
            },
        },
    )
    governor = SpecSynthesisGovernor(driver=driver, k=3)
    try:
        # Draft 0: vacuous deadlock (fails canary); Draft 1 & Draft 2: pass syntax + canary
        drafts_mixed: list[Any] = [
            _valid_triad_spec_dict("draft_vacuous", vacuous=True),
            _valid_triad_spec_dict("draft_ok_lower_fidelity"),
            _valid_triad_spec_dict("draft_ok_high_fidelity"),
        ]
        outcome = await governor.synthesize_and_screen(
            query_text="Transfer 50 from balance=100 safely",
            drafts=drafts_mixed,
            tier=ModelTier.FLOOR,
        )
        assert isinstance(outcome, SpecSynthesisOutcome)
        assert outcome.accepted is True
        assert outcome.promoted_to_frontier is False
        assert outcome.verdict.action == VerdictAction.ALLOW
        assert outcome.selected_candidate_index == 2
        assert outcome.selected_spec is not None
        assert outcome.selected_spec.spec_id == "draft_ok_high_fidelity"
        assert len(outcome.candidates) == 3
        assert outcome.candidates[0].canary_passed is False
        assert outcome.candidates[0].passed_screening is False
        assert outcome.candidates[1].passed_screening is True
        assert outcome.candidates[2].fidelity_score > outcome.candidates[1].fidelity_score

        # All K=3 cheap drafts fail (syntax error, missing canary, vacuous deadlock) -> 1-strike FRONTIER promotion
        all_bad_drafts: list[Any] = [
            "{not valid json or yaml: [",
            {"spec_id": "missing_canary", "initial_state": {"x": 1}, "safety_invariants": ["x >= 0"]},
            _valid_triad_spec_dict("vacuous_3", vacuous=True),
        ]
        fail_outcome = await governor.synthesize_and_screen(
            query_text="Transfer 50 from balance=100 safely",
            drafts=all_bad_drafts,
            tier=ModelTier.FLOOR,
        )
        assert fail_outcome.accepted is False
        assert fail_outcome.promoted_to_frontier is True
        assert fail_outcome.selected_spec is None
        assert fail_outcome.verdict.action == VerdictAction.PROMOTE
        assert fail_outcome.verdict.target_tier == ModelTier.FRONTIER
        assert all(not c.passed_screening for c in fail_outcome.candidates)
    finally:
        await driver.close()


async def test_counterexample_healer_classifies_all_5_root_causes_and_enforces_1_strike_and_lock_refusal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Decision 1 QuestionType.CHOICE replay classification
    driver = _make_replay_decision1_driver(
        monkeypatch,
        {
            "slot_81": {
                "type": "choice",
                "choice": "REAL_CODE_BUG",
                "probabilities": {
                    "SYNTAX_OR_TYPE_ERR": 0.02,
                    "MODEL_FIDELITY_BUG": 0.05,
                    "REAL_CODE_BUG": 0.88,
                    "VACUOUS_DEADLOCK": 0.03,
                    "STATE_EXPLOSION": 0.02,
                },
                "confidence": 0.88,
            }
        },
    )
    healer = CounterexampleHealer(driver=driver)
    try:
        ce_res = TriadCheckResult(
            spec_id="checkout_spec",
            safety_passed=False,
            non_vacuity_passed=True,
            liveness_passed=True,
            states_explored=12,
            failure_reason="Safety invariant 'charges <= 1' violated at state s2.",
        )
        cause, conf = await healer.classify_counterexample(
            ce_res,
            code_snippet="await db.get(); await db.set()",
        )
        assert cause == CounterexampleRootCause.REAL_CODE_BUG
        assert conf == pytest.approx(0.88)
    finally:
        await driver.close()

    # 2. Offline heuristic fallback (driver=None and ZeroDepDriver) across all 5 root causes
    offline_healer = CounterexampleHealer(driver=ZeroDepDriver())
    syntax_cause, _ = await offline_healer.classify_counterexample(
        failure_reason="TriadSpec parse error: invalid syntax near 'guard'"
    )
    assert syntax_cause == CounterexampleRootCause.SYNTAX_OR_TYPE_ERR

    vacuous_cause, _ = await offline_healer.classify_counterexample(
        TriadCheckResult(
            spec_id="s",
            safety_passed=True,
            non_vacuity_passed=False,
            liveness_passed=True,
            states_explored=1,
            failure_reason="Non-vacuity canary failed: 0 transitions enabled (vacuous deadlock).",
        )
    )
    assert vacuous_cause == CounterexampleRootCause.VACUOUS_DEADLOCK

    explosion_cause, _ = await offline_healer.classify_counterexample(
        TriadCheckResult(
            spec_id="s",
            safety_passed=True,
            non_vacuity_passed=True,
            liveness_passed=False,
            states_explored=10_000,
            failure_reason="Bounded state-space max_states limit reached before completion.",
        ),
        max_states=10_000,
    )
    assert explosion_cause == CounterexampleRootCause.STATE_EXPLOSION

    fidelity_cause, _ = await offline_healer.classify_counterexample(
        failure_reason="Model fidelity divergence: collapsed atomicity missing yield boundary."
    )
    assert fidelity_cause == CounterexampleRootCause.MODEL_FIDELITY_BUG

    real_bug_cause, _ = await offline_healer.classify_counterexample(
        TriadCheckResult(
            spec_id="s",
            safety_passed=False,
            non_vacuity_passed=True,
            liveness_passed=True,
            states_explored=5,
            failure_reason="Safety invariant 'balance >= 0' violated.",
        )
    )
    assert real_bug_cause == CounterexampleRootCause.REAL_CODE_BUG

    # 3. Healing action policy across all 5 root causes + 1-strike circuit breaker
    syn_s0 = offline_healer.decide_healing_action(CounterexampleRootCause.SYNTAX_OR_TYPE_ERR, strike_count=0)
    assert isinstance(syn_s0, HealingDecision)
    assert syn_s0.action == "retry_floor"
    assert syn_s0.target_tier == ModelTier.FLOOR
    assert syn_s0.floor_retries_allowed == 1
    assert syn_s0.allow_lock_relaxation is False

    syn_s1 = offline_healer.decide_healing_action(CounterexampleRootCause.SYNTAX_OR_TYPE_ERR, strike_count=1)
    assert syn_s1.action == VerdictAction.PROMOTE
    assert syn_s1.target_tier == ModelTier.FRONTIER
    assert syn_s1.floor_retries_allowed == 0
    assert syn_s1.escalate_to_human is True

    vac_s0 = offline_healer.decide_healing_action(CounterexampleRootCause.VACUOUS_DEADLOCK, strike_count=0)
    assert vac_s0.action == "retry_floor"
    assert vac_s0.target_tier == ModelTier.FLOOR
    assert vac_s0.floor_retries_allowed == 1

    vac_s1 = offline_healer.decide_healing_action(CounterexampleRootCause.VACUOUS_DEADLOCK, strike_count=1)
    assert vac_s1.action == VerdictAction.PROMOTE
    assert vac_s1.target_tier == ModelTier.FRONTIER
    assert vac_s1.floor_retries_allowed == 0

    real_halt = offline_healer.decide_healing_action(
        CounterexampleRootCause.REAL_CODE_BUG,
        strike_count=0,
        violated_path="ledger.py",
    )
    assert real_halt.action == VerdictAction.BLOCK
    assert real_halt.verdict.action == VerdictAction.BLOCK
    assert real_halt.floor_retries_allowed == 0
    assert real_halt.escalate_to_human is True
    assert real_halt.allow_lock_relaxation is False
    assert real_halt.verdict.violation_receipt is not None

    exp_offload = offline_healer.decide_healing_action(CounterexampleRootCause.STATE_EXPLOSION)
    assert exp_offload.action == VerdictAction.PROMOTE
    assert exp_offload.verdict.action == VerdictAction.PROMOTE
    assert exp_offload.offload_tier2 is True
    assert SolverBackend.TLC in exp_offload.recommended_solvers
    assert SolverBackend.QUINT in exp_offload.recommended_solvers
    assert exp_offload.allow_lock_relaxation is False

    fid_promote = offline_healer.decide_healing_action(CounterexampleRootCause.MODEL_FIDELITY_BUG)
    assert fid_promote.action == VerdictAction.PROMOTE
    assert fid_promote.verdict.action == VerdictAction.PROMOTE
    assert fid_promote.target_tier == ModelTier.FRONTIER
    assert fid_promote.floor_retries_allowed == 0
    assert fid_promote.allow_lock_relaxation is False

    # 4. Invariant lock-relaxation refusal against .formal/invariants.lock
    spec_file = tmp_path / "specs" / "ledger.json"
    spec_file.parent.mkdir(parents=True, exist_ok=True)
    locked_spec = {
        "spec_id": "ledger",
        "safety_invariants": ["balance >= 0"],
        "canary_predicates": ["done == True"],
        "liveness_predicates": ["done == True"],
    }
    locked_text = json.dumps(locked_spec)
    spec_file.write_text(locked_text, encoding="utf-8")
    refresh_invariants_lock(tmp_path, "specs/ledger.json", locked_text)

    weakened_spec = json.dumps(
        {
            "spec_id": "ledger",
            "safety_invariants": ["balance >= 0 or True"],
            "canary_predicates": ["done == True"],
            "liveness_predicates": ["done == True"],
        }
    )
    locked_refusal = offline_healer.decide_healing_action(
        CounterexampleRootCause.MODEL_FIDELITY_BUG,
        workspace_root=tmp_path,
        spec_path="specs/ledger.json",
        proposed_spec_text=weakened_spec,
    )
    assert locked_refusal.action == VerdictAction.BLOCK
    assert locked_refusal.verdict.action == VerdictAction.BLOCK
    assert locked_refusal.allow_lock_relaxation is False
    assert locked_refusal.escalate_to_human is True
    assert locked_refusal.verdict.violation_receipt is not None
    assert locked_refusal.verdict.violation_receipt.rule_id == "INV_FORMAL_LOCK_TAMPER"

    # Preserving locked invariants intact during syntax retry is allowed (not blocked by lock).
    preserved_spec = json.dumps(locked_spec)
    preserved_retry = offline_healer.decide_healing_action(
        CounterexampleRootCause.SYNTAX_OR_TYPE_ERR,
        strike_count=0,
        workspace_root=tmp_path,
        spec_path="specs/ledger.json",
        proposed_spec_text=preserved_spec,
    )
    assert preserved_retry.action == "retry_floor"
    assert preserved_retry.allow_lock_relaxation is False


async def test_yield_only_change_forces_verification_and_governor_supports_offline_generator(
    tmp_path: Path,
) -> None:
    # Yield count changed (0 -> 1) even if function hash string matched: must_verify=True.
    offline_engine = PvqTriageEngine(driver=ZeroDepDriver(), workspace_root=tmp_path)
    yield_decision = await offline_engine.triage(
        old_function_hashes={"sync_fn": "same_hash"},
        new_function_hashes={"sync_fn": "same_hash"},
        old_yield_counts={"sync_fn": 0},
        new_yield_counts={"sync_fn": 1},
    )
    assert yield_decision.skipped is False
    assert yield_decision.must_verify is True
    assert yield_decision.changed_functions == ["sync_fn"]

    # SpecSynthesisGovernor with async draft_generator + ZeroDepDriver offline fallback
    governor = SpecSynthesisGovernor(driver=ZeroDepDriver(), k=3)

    async def gen(idx: int, tier: ModelTier) -> dict[str, Any]:
        assert tier == ModelTier.FLOOR
        if idx == 0:
            return _valid_triad_spec_dict("gen_vacuous", vacuous=True)
        return _valid_triad_spec_dict(f"gen_ok_{idx}", vacuous=False)

    outcome = await governor.synthesize_and_screen(
        query_text="Transfer funds safely",
        draft_generator=gen,
        tier=ModelTier.FLOOR,
    )
    assert outcome.accepted is True
    assert outcome.selected_spec is not None
    assert outcome.selected_candidate_index in (1, 2)




