"""Vertical TDD tests for Issue 004: Triad Spec Validator and Sync Z3 / FizzBee Runner."""

from __future__ import annotations

import pytest

from quadgate.pvq.triad import (
    TriadAction,
    TriadExpressionError,
    TriadSpec,
    eval_triad_expr,
    parse_triad_spec,
    run_triad_bfs,
    validate_triad_spec,
)


def test_validate_triad_spec_rejects_missing_safety_canary_or_liveness() -> None:
    """Triad validator rejects any spec missing Safety, Non-Vacuity Canary, or Liveness."""
    base_actions = [
        TriadAction(
            name="complete",
            guard="status == 'IDLE'",
            updates={"status": "'COMPLETED'", "charges": "charges + 1"},
        )
    ]

    # 1. Missing Safety Invariant
    missing_safety = TriadSpec(
        spec_id="no_safety",
        initial_state={"status": "IDLE", "charges": 0},
        actions=base_actions,
        safety_invariants=[],
        canary_predicates=["status == 'COMPLETED'"],
        liveness_predicates=["status == 'COMPLETED'"],
    )
    errors_safety = validate_triad_spec(missing_safety)
    assert any("safety" in err.lower() for err in errors_safety)

    # 2. Missing Non-Vacuity Reachability Canary (S2 hazard)
    missing_canary = TriadSpec(
        spec_id="no_canary",
        initial_state={"status": "IDLE", "charges": 0},
        actions=base_actions,
        safety_invariants=["charges <= 1"],
        canary_predicates=[],
        liveness_predicates=["status == 'COMPLETED'"],
    )
    errors_canary = validate_triad_spec(missing_canary)
    assert any("canary" in err.lower() or "non-vacuity" in err.lower() for err in errors_canary)

    # 3. Missing Weak-Fairness Liveness (S4 hazard)
    missing_liveness = TriadSpec(
        spec_id="no_liveness",
        initial_state={"status": "IDLE", "charges": 0},
        actions=base_actions,
        safety_invariants=["charges <= 1"],
        canary_predicates=["status == 'COMPLETED'"],
        liveness_predicates=[],
    )
    errors_liveness = validate_triad_spec(missing_liveness)
    assert any("liveness" in err.lower() for err in errors_liveness)

    # 4. Complete valid Triad passes validation with zero errors
    valid_spec = TriadSpec(
        spec_id="valid_checkout",
        initial_state={"status": "IDLE", "charges": 0},
        actions=base_actions,
        safety_invariants=["charges <= 1"],
        canary_predicates=["status == 'COMPLETED'"],
        liveness_predicates=["status == 'COMPLETED'"],
    )
    assert validate_triad_spec(valid_spec) == []


def test_parse_triad_spec_supports_dict_yaml_json_and_fizz() -> None:
    """parse_triad_spec normalizes YAML, JSON, dict, and .fizz specs into TriadSpec."""
    fizz_text = """
# Checkout workflow spec
state:
  status: "IDLE"
  charges: 0

always assertion SafetySingleCharge:
  return charges <= 1

canary assertion ReachCompleted:
  return status == "COMPLETED"

always eventually assertion LivenessSettles:
  return status in ("COMPLETED", "FAILED")

action charge:
  if status == "IDLE":
    charges = charges + 1
    status = "COMPLETED"
"""
    spec = parse_triad_spec(fizz_text, spec_id="checkout_fizz")
    assert spec.spec_id == "checkout_fizz"
    assert spec.initial_state == {"status": "IDLE", "charges": 0}
    assert len(spec.actions) == 1
    assert spec.actions[0].name == "charge"
    assert validate_triad_spec(spec) == []


def test_safe_restricted_ast_evaluator_blocks_builtins_and_dunders() -> None:
    """Restricted AST evaluator supports bounded pure expressions and blocks unsafe AST nodes."""
    state = {"charges": 1, "items": [10, 20, 30], "meta": {"ok": True}}
    assert eval_triad_expr("charges <= 1 and len(items) == 3", state) is True
    assert eval_triad_expr("min(items) == 10 and max(items) == 30", state) is True
    assert eval_triad_expr("all(x > 0 for x in items) and any(x == 20 for x in items)", state) is True
    assert eval_triad_expr("meta['ok'] == True", state) is True

    with pytest.raises(TriadExpressionError):
        eval_triad_expr("__import__('os').system('echo pwn')", state)

    with pytest.raises(TriadExpressionError):
        eval_triad_expr("items.__class__.__bases__", state)


def test_run_triad_bfs_catches_s1_double_charge_and_emits_shortest_trace_and_state_graph() -> None:
    """S1: Concurrent checkout TOCTOU double-charge violates safety and emits shortest trace + state_graph."""
    s1_spec = TriadSpec(
        spec_id="s1_double_charge",
        fn_name="process_payment",
        initial_state={
            "status": "OPEN",
            "w1_read": False,
            "w2_read": False,
            "charges": 0,
        },
        actions=[
            TriadAction(
                name="w1_check_open",
                guard="status == 'OPEN' and not w1_read",
                updates={"w1_read": True},
            ),
            TriadAction(
                name="w2_check_open",
                guard="status == 'OPEN' and not w2_read",
                updates={"w2_read": True},
            ),
            TriadAction(
                name="w1_charge_and_close",
                guard="w1_read and charges < 2",
                updates={"charges": "charges + 1", "w1_read": False, "status": "'PAID'"},
            ),
            TriadAction(
                name="w2_charge_and_close",
                guard="w2_read and charges < 2",
                updates={"charges": "charges + 1", "w2_read": False, "status": "'PAID'"},
            ),
        ],
        safety_invariants=["charges <= 1"],
        canary_predicates=["status == 'PAID' and charges == 1"],
        liveness_predicates=["status == 'PAID'"],
    )
    res = run_triad_bfs(s1_spec)
    assert res.safety_passed is False
    assert res.all_passed is False
    assert res.latency_ms < 500.0
    assert len(res.counterexample_trace) >= 3
    assert res.counterexample_trace[-1]["state"]["charges"] == 2
    assert "nodes" in res.state_graph
    assert "edges" in res.state_graph
    assert "initial" in res.state_graph
    assert "terminal" in res.state_graph
    assert "failing" in res.state_graph
    assert "counterexample_edges" in res.state_graph
    assert len(res.state_graph["failing"]) >= 1
    assert len(res.state_graph["counterexample_edges"]) >= 2


def test_run_triad_bfs_catches_s2_vacuous_guard_typo() -> None:
    """S2: Typo in transition guard ('INIT_TYPO' vs 'INIT') passes safety vacuously but fails Non-Vacuity Canary."""
    s2_spec = TriadSpec(
        spec_id="s2_vacuous_typo",
        fn_name="finalize_order",
        initial_state={"status": "INIT", "charges": 0},
        actions=[
            TriadAction(
                name="charge_order",
                guard="status == 'INITIALIZING_TYPO'",
                updates={"status": "'COMPLETED'", "charges": "charges + 1"},
            ),
        ],
        safety_invariants=["charges <= 1"],
        canary_predicates=["status == 'COMPLETED'"],
        liveness_predicates=["status == 'COMPLETED'"],
    )
    res = run_triad_bfs(s2_spec)
    assert res.safety_passed is True
    assert res.non_vacuity_passed is False
    assert res.all_passed is False
    assert res.failure_reason is not None
    assert "canary" in res.failure_reason.lower() or "vacu" in res.failure_reason.lower()


def test_run_triad_bfs_catches_s4_stuck_pending_liveness_deadlock() -> None:
    """S4: Dropped webhook leaves workflow trapped in non-terminal 'PENDING' state, failing Weak-Fairness Liveness."""
    s4_spec = TriadSpec(
        spec_id="s4_stuck_pending",
        fn_name="handle_async_checkout",
        initial_state={"status": "IDLE", "charges": 0},
        actions=[
            TriadAction(
                name="start_payment",
                guard="status == 'IDLE'",
                updates={"status": "'PENDING'"},
            ),
            TriadAction(
                name="webhook_success",
                guard="status == 'PENDING'",
                updates={"status": "'COMPLETED'", "charges": 1},
            ),
            TriadAction(
                name="webhook_dropped_timeout",
                guard="status == 'PENDING'",
                updates={"status": "'STUCK_PENDING'"},
            ),
        ],
        safety_invariants=["charges <= 1"],
        canary_predicates=["status == 'COMPLETED'"],
        liveness_predicates=["status in ('COMPLETED', 'FAILED')"],
    )
    res = run_triad_bfs(s4_spec)
    assert res.safety_passed is True
    assert res.non_vacuity_passed is True
    assert res.liveness_passed is False
    assert res.all_passed is False
    assert any(step["state"]["status"] == "STUCK_PENDING" for step in res.counterexample_trace)


def test_run_triad_bfs_catches_s6_double_click_and_s7_lease_split_brain() -> None:
    """S6 (double-click storm without inflight lock) and S7 (lease split-brain on clock skew) fail safety."""
    # S6: Double-click UI submit without inflight mutex
    s6_spec = TriadSpec(
        spec_id="s6_double_click",
        fn_name="submit_button_click",
        initial_state={"inflight": 0, "submitted": 0, "done": False},
        actions=[
            TriadAction(
                name="click_1",
                guard="submitted < 2 and inflight < 2",
                updates={"inflight": "inflight + 1"},
            ),
            TriadAction(
                name="resolve_request",
                guard="inflight > 0",
                updates={
                    "inflight": "inflight - 1",
                    "submitted": "submitted + 1",
                    "done": True,
                },
            ),
        ],
        safety_invariants=["submitted <= 1"],
        canary_predicates=["done == True and submitted == 1"],
        liveness_predicates=["done == True and inflight == 0"],
    )
    res_s6 = run_triad_bfs(s6_spec)
    assert res_s6.safety_passed is False
    assert res_s6.counterexample_trace[-1]["state"]["submitted"] == 2

    # S7: Distributed lease split-brain without fencing token
    s7_spec = TriadSpec(
        spec_id="s7_lease_split_brain",
        fn_name="acquire_distributed_lease",
        initial_state={
            "node_a_leader": False,
            "node_b_leader": False,
            "lease_expired_on_store": False,
            "writes_committed": 0,
        },
        actions=[
            TriadAction(
                name="node_a_acquire",
                guard="not node_a_leader and not node_b_leader",
                updates={"node_a_leader": True},
            ),
            TriadAction(
                name="gc_pause_lease_expires",
                guard="node_a_leader and not lease_expired_on_store",
                updates={"lease_expired_on_store": True},
            ),
            TriadAction(
                name="node_b_steal_lease",
                guard="lease_expired_on_store and not node_b_leader",
                updates={"node_b_leader": True, "writes_committed": "writes_committed + 1"},
            ),
        ],
        safety_invariants=["not (node_a_leader and node_b_leader)"],
        canary_predicates=["writes_committed >= 1"],
        liveness_predicates=["node_a_leader or node_b_leader"],
    )
    res_s7 = run_triad_bfs(s7_spec)
    assert res_s7.safety_passed is False
    assert res_s7.counterexample_trace[-1]["state"]["node_a_leader"] is True
    assert res_s7.counterexample_trace[-1]["state"]["node_b_leader"] is True


def test_check_prereqs_reports_windows_and_linux_status_without_jvm_or_docker() -> None:
    """check_prereqs reports structured status for z3-solver and fizzbee without requiring JVM or Docker."""
    from quadgate.pvq.solvers import check_prereqs

    prereqs = check_prereqs()
    assert prereqs["jvm_required"] is False
    assert prereqs["docker_required"] is False
    assert prereqs["sync_tier1_ready"] is True
    assert "z3" in prereqs
    assert "z3-solver" in prereqs
    assert "fizzbee" in prereqs
    assert isinstance(prereqs["z3"]["available"], bool)
    assert prereqs["z3"]["fallback_available"] is True
    assert prereqs["z3"]["requires_jvm"] is False
    assert prereqs["z3"]["requires_docker"] is False
    assert isinstance(prereqs["fizzbee"]["available"], bool)
    assert prereqs["fizzbee"]["fallback_available"] is True
    assert prereqs["fizzbee"]["requires_jvm"] is False
    assert prereqs["fizzbee"]["requires_docker"] is False


def test_z3_solver_adapter_catches_s9_off_by_one_boundary_and_sync_runner_emits_receipts() -> None:
    """S9: Off-by-one '<=' vs '<' quota guard is caught in < 50 ms; fixed '<' guard yields PROVISIONAL_PASS."""
    from quadgate.contracts import VerificationStatus, VerificationTier
    from quadgate.pvq.solvers import SyncTier1Runner, Z3SolverAdapter

    # Buggy S9 spec: guard uses `used <= limit` instead of `used < limit` on large limit
    s9_buggy = TriadSpec(
        spec_id="s9_quota_off_by_one",
        fn_name="consume_api_quota",
        initial_state={"used": 0, "limit": 10_000, "completed": False},
        variable_bounds={"used": (0, 10_000)},
        actions=[
            TriadAction(
                name="consume_unit",
                guard="used <= limit",  # BUG: off-by-one when used == 10_000
                updates={"used": "used + 1", "completed": True},
            ),
        ],
        safety_invariants=["used <= limit"],
        canary_predicates=["completed == True"],
        liveness_predicates=["completed == True or used == limit"],
    )

    z3_adapter = Z3SolverAdapter()
    z3_res = z3_adapter.check(s9_buggy)
    assert z3_res.safety_passed is False
    assert z3_res.all_passed is False
    assert z3_res.latency_ms < 50.0
    assert z3_res.counterexample_trace[-1]["state"]["used"] == 10_001

    runner = SyncTier1Runner(budget_ms=500.0)
    failed_receipt = runner.run(s9_buggy, fn_name="consume_api_quota", fn_ast_hash="hash_s9_buggy")
    assert failed_receipt.tier == VerificationTier.SYNC_TIER1
    assert failed_receipt.status == VerificationStatus.FAILED
    assert failed_receipt.triad is not None
    assert failed_receipt.triad.all_passed is False
    assert failed_receipt.latency_ms < 500.0

    # Fixed S9 spec: guard uses strict `used < limit`
    s9_fixed = s9_buggy.model_copy(
        update={
            "spec_id": "s9_quota_fixed",
            "actions": [
                TriadAction(
                    name="consume_unit",
                    guard="used < limit",
                    updates={"used": "used + 1", "completed": True},
                )
            ],
        }
    )
    pass_receipt = runner.run(s9_fixed, fn_name="consume_api_quota", fn_ast_hash="hash_s9_fixed")
    assert pass_receipt.tier == VerificationTier.SYNC_TIER1
    assert pass_receipt.status == VerificationStatus.PROVISIONAL_PASS
    assert pass_receipt.triad is not None
    assert pass_receipt.triad.all_passed is True
    assert len(pass_receipt.receipt_sha256) == 64



class _AlwaysApproveClassifierDriver:
    """Mock classifier driver that always predicts 0.99 completeness / low defect probability."""

    driver_id = "mock_always_approve"

    class _Caps:
        max_candidates_per_pass = 1000
        supports_batch = True
        is_cloud = False

    capabilities = _Caps()

    async def classify(self, request: object) -> object:
        from quadgate.contracts import ClassifierRequest, ClassifierResponse

        assert isinstance(request, ClassifierRequest)
        head_ids = [h.head_id for h in request.heads]
        scores = {hid: 0.99 for hid in head_ids}
        return ClassifierResponse(
            driver_id=self.driver_id,
            head_ids=head_ids,
            raw_scores=scores,
            calibrated_probabilities=scores,
            confidence={hid: 0.99 for hid in head_ids},
            driver_latency_ms=1.0,
            is_calibrated=True,
        )


@pytest.mark.asyncio
async def test_gate4_deterministic_domination_axiom_blocks_or_promotes_despite_099_classifier(
    tmp_path: object,
) -> None:
    """Deterministic Domination Axiom: Gate 4 NEVER allows when Triad solver fails, even if classifier scores 0.99."""
    from pathlib import Path

    from quadgate.contracts import (
        CartridgeSpec,
        ContextUnitSpec,
        GateEvent,
        GateType,
        ModelTier,
        TruthOracleSpec,
        VerdictAction,
        VerificationStatus,
    )
    from quadgate.kernel.gates import GateEngine

    ws = Path(str(tmp_path))
    (ws / "checkout.py").write_text(
        "async def checkout(order):\n    await db.charge(order)\n",
        encoding="utf-8",
    )

    cartridge = CartridgeSpec(
        name="pvq_test",
        context_unit=ContextUnitSpec(indexer="ast_gists", include_globs=["**/*.py"]),
        mutation_tools=["write_file", "edit_file"],
        invariants=[],
        truth_oracle=TruthOracleSpec(
            pvq_enabled=True,
            pvq_sync_budget_ms=500,
            commands_by_extension={},
            checks=[],
            check_clause_completeness=True,
        ),
    )

    engine = GateEngine(cartridge=cartridge, driver=_AlwaysApproveClassifierDriver())  # type: ignore[arg-type]

    # S2 vacuous guard typo spec (Decision 1 blind benchmark scored 0.159 defect risk / 0.99 completeness)
    s2_vacuous_spec = TriadSpec(
        spec_id="s2_vacuous",
        fn_name="checkout",
        initial_state={"status": "INIT", "charges": 0},
        actions=[
            TriadAction(
                name="charge",
                guard="status == 'INIT_TYPO'",
                updates={"status": "'COMPLETED'", "charges": "charges + 1"},
            )
        ],
        safety_invariants=["charges <= 1"],
        canary_predicates=["status == 'COMPLETED'"],
        liveness_predicates=["status == 'COMPLETED'"],
    )

    # 1. Floor tier (strike 0) -> 1-strike circuit breaker PROMOTE (never ALLOW!)
    floor_event = GateEvent(
        gate=GateType.STOP_AUDIT,
        session_id="sess-domination-1",
        turn_index=2,
        workspace_root=str(ws),
        prompt_text="Implement checkout function in checkout.py",
        current_tier=ModelTier.FLOOR,
        strike_count=0,
        touched_files=["checkout.py"],
        diff_text="+ async def checkout(order): await db.charge(order)",
        metadata={
            "pvq_spec": s2_vacuous_spec.model_dump(mode="json"),
            "classifier_accept_prob": 0.99,
        },
    )
    verdict_floor = await engine.evaluate_gate4_stop(floor_event)
    assert verdict_floor.action == VerdictAction.PROMOTE
    assert verdict_floor.target_tier == ModelTier.MID
    assert engine.last_pvq_receipts[-1].status == VerificationStatus.FAILED

    # 2. Frontier tier (or strike >= 1) -> hard BLOCK with ViolationReceipt (never ALLOW!)
    frontier_event = floor_event.model_copy(
        update={
            "current_tier": ModelTier.FRONTIER,
            "strike_count": 1,
        }
    )
    verdict_frontier = await engine.evaluate_gate4_stop(frontier_event)
    assert verdict_frontier.action == VerdictAction.BLOCK
    assert verdict_frontier.violation_receipt is not None
    assert "canary" in verdict_frontier.violation_receipt.remediation.lower()

    # 3. Healthy Triad spec -> ALLOW with provisional_pass receipt under < 500 ms
    healthy_spec = s2_vacuous_spec.model_copy(
        update={
            "spec_id": "checkout_healthy",
            "actions": [
                TriadAction(
                    name="charge",
                    guard="status == 'INIT'",
                    updates={"status": "'COMPLETED'", "charges": "charges + 1"},
                )
            ],
        }
    )
    healthy_event = frontier_event.model_copy(
        update={
            "metadata": {"pvq_spec": healthy_spec.model_dump(mode="json")},
        }
    )
    verdict_pass = await engine.evaluate_gate4_stop(healthy_event)
    assert verdict_pass.action == VerdictAction.ALLOW
    assert verdict_pass.reason == "provisional_pass"
    assert engine.last_pvq_receipts[-1].status == VerificationStatus.PROVISIONAL_PASS



@pytest.mark.asyncio
async def test_gate4_discovers_on_disk_formal_fizz_specs_and_enforces_lock_integrity(
    tmp_path: object,
) -> None:
    """Gate 4 discovers on-disk .formal/*.fizz specs, checks .formal/invariants.lock, and catches tampering."""
    from pathlib import Path

    from quadgate.contracts import (
        CartridgeSpec,
        ContextUnitSpec,
        GateEvent,
        GateType,
        ModelTier,
        TruthOracleSpec,
        VerdictAction,
    )
    from quadgate.kernel.gates import GateEngine
    from quadgate.pvq.locks import refresh_invariants_lock

    ws = Path(str(tmp_path))
    formal_dir = ws / ".formal"
    formal_dir.mkdir(parents=True, exist_ok=True)
    spec_file = formal_dir / "payment.fizz"

    healthy_fizz = """
state:
  status: "IDLE"
  charges: 0

always assertion SingleCharge:
  return charges <= 1

canary assertion ReachCompleted:
  return status == "COMPLETED"

always eventually assertion Settles:
  return status == "COMPLETED"

action charge_once:
  if status == "IDLE":
    charges = charges + 1
    status = "COMPLETED"
"""
    spec_file.write_text(healthy_fizz, encoding="utf-8")
    refresh_invariants_lock(ws, ".formal/payment.fizz", healthy_fizz)

    cartridge = CartridgeSpec(
        name="pvq_disk_test",
        context_unit=ContextUnitSpec(indexer="ast_gists", include_globs=["**/*.py"]),
        mutation_tools=["write_file", "edit_file"],
        invariants=[],
        truth_oracle=TruthOracleSpec(
            pvq_enabled=True,
            pvq_sync_budget_ms=500,
            commands_by_extension={},
            checks=[],
            check_clause_completeness=False,
        ),
    )
    engine = GateEngine(cartridge=cartridge, driver=_AlwaysApproveClassifierDriver())  # type: ignore[arg-type]

    # 1. Healthy on-disk .fizz spec -> ALLOW with provisional_pass
    ev_ok = GateEvent(
        gate=GateType.STOP_AUDIT,
        session_id="sess-disk-1",
        turn_index=2,
        workspace_root=str(ws),
        current_tier=ModelTier.FRONTIER,
        strike_count=1,
        touched_files=[".formal/payment.fizz"],
    )
    verdict_ok = await engine.evaluate_gate4_stop(ev_ok)
    assert verdict_ok.action == VerdictAction.ALLOW
    assert verdict_ok.reason == "provisional_pass"

    # 2. Tamper with locked invariant on disk (`charges <= 2`) without [bypass-gates] -> BLOCK
    tampered_fizz = healthy_fizz.replace("charges <= 1", "charges <= 2")
    spec_file.write_text(tampered_fizz, encoding="utf-8")
    verdict_tampered = await engine.evaluate_gate4_stop(ev_ok)
    assert verdict_tampered.action == VerdictAction.BLOCK
    assert verdict_tampered.violation_receipt is not None
    assert "SingleCharge" in verdict_tampered.violation_receipt.remediation
