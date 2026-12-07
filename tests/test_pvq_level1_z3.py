"""Level-1 real Z3 SMT solver tests and adversarial edge cases for PVQ-Stack."""

from __future__ import annotations

import sys
from typing import Any

import pytest

from quadgate.contracts import SolverBackend, VerificationStatus, VerificationTier
from quadgate.pvq.solvers import SyncTier1Runner, Z3SolverAdapter
from quadgate.pvq.statechart import render_mermaid_statechart, validate_mermaid_syntax
from quadgate.pvq.triad import TriadAction, TriadSpec


def test_z3_native_available_and_catches_non_threshold_interior_bug() -> None:
    """Real z3.Solver() finds non-boundary counterexample (x = 500_000) missed by {T-1, T, T+1} sweep."""
    assert Z3SolverAdapter.is_native_available() is True

    # Formula literals are {0, 1, 2, 1_000_000, 1_000_002}; naive {T-1, T, T+1} never hits x = 500_000.
    interior_spec = TriadSpec(
        spec_id="interior_500k_bug",
        fn_name="halving_guard",
        initial_state={"x": 0, "step_taken": False},
        variable_bounds={"x": (0, 1_000_000)},
        actions=[
            TriadAction(
                name="trigger_midpoint",
                guard="x * 2 == 1_000_000",
                updates={"x": "x + 1", "step_taken": True},
            ),
        ],
        safety_invariants=["x * 2 != 1_000_002"],
        canary_predicates=["step_taken == True"],
        liveness_predicates=["step_taken == True or x >= 0"],
    )

    adapter = Z3SolverAdapter()
    res = adapter.check(interior_spec)
    assert adapter.last_backend == SolverBackend.Z3
    assert res.safety_passed is False
    assert res.all_passed is False
    assert res.latency_ms < 50.0
    assert res.counterexample_trace[-2]["state"]["x"] == 500_000
    assert res.counterexample_trace[-1]["state"]["x"] == 500_001

    diagram = render_mermaid_statechart(res)
    assert validate_mermaid_syntax(diagram) == []


def test_z3_catches_multi_var_coupling_overflow_missed_by_boundary_sweep() -> None:
    """Real z3.Solver() catches multi-variable linear coupling (a + b > limit) off-grid from {T-1, T, T+1}."""
    # Naive sweep only checks corners {0,1,2, 99,100,101, 999_999, 1_000_000}^2:
    # at a=100, b=100 sum=200; at a=100, b=999_999 sum=1_000_099 (guard disabled).
    # Z3 symbolically solves a >= 100, b >= 100, a + b <= 1_000_000, (a+1)+(b+1) > 1_000_000.
    coupled_spec = TriadSpec(
        spec_id="multi_var_coupled_overflow",
        fn_name="allocate_pair",
        initial_state={"a": 100, "b": 100, "limit": 1_000_000},
        variable_bounds={"a": (0, 1_000_000), "b": (0, 1_000_000)},
        actions=[
            TriadAction(
                name="allocate_both",
                guard="a >= 100 and b >= 100 and a + b <= limit",
                updates={"a": "a + 1", "b": "b + 1"},
            ),
        ],
        safety_invariants=["a + b <= limit"],
        canary_predicates=["a > 100 and b > 100"],
        liveness_predicates=["a + b >= 200"],
    )

    adapter = Z3SolverAdapter()
    res = adapter.check(coupled_spec)
    assert adapter.last_backend == SolverBackend.Z3
    assert res.safety_passed is False
    assert res.all_passed is False
    assert res.latency_ms < 50.0

    pre_state = res.counterexample_trace[-2]["state"]
    post_state = res.counterexample_trace[-1]["state"]
    assert pre_state["limit"] == 1_000_000
    assert pre_state["a"] >= 100
    assert pre_state["b"] >= 100
    assert pre_state["a"] + pre_state["b"] <= 1_000_000
    assert post_state["a"] + post_state["b"] > 1_000_000


def test_z3_s9_buggy_constant_pinning_contract_under_50ms() -> None:
    """Unmutated, unbounded initial_state vars (limit=10_000) stay pinned rather than becoming free Z3 vars."""
    s9_buggy = TriadSpec(
        spec_id="s9_constant_pinning",
        fn_name="consume_api_quota",
        initial_state={"used": 0, "limit": 10_000, "completed": False},
        variable_bounds={"used": (0, 10_000)},
        actions=[
            TriadAction(
                name="consume_unit",
                guard="used <= limit",
                updates={"used": "used + 1", "completed": True},
            ),
        ],
        safety_invariants=["used <= limit"],
        canary_predicates=["completed == True"],
        liveness_predicates=["completed == True or used == limit"],
    )

    adapter = Z3SolverAdapter()
    res = adapter.check(s9_buggy)
    assert adapter.last_backend == SolverBackend.Z3
    assert res.safety_passed is False
    assert res.all_passed is False
    assert res.latency_ms < 50.0
    assert res.counterexample_trace[-2]["state"]["used"] == 10_000
    assert res.counterexample_trace[-2]["state"]["limit"] == 10_000
    assert res.counterexample_trace[-1]["state"]["used"] == 10_001
    assert res.counterexample_trace[-1]["state"]["limit"] == 10_000


def test_z3_safe_multi_variable_conservation_unsat_proof() -> None:
    """Safe multi-variable conservation invariant passes Z3 UNSAT proof and emits PROVISIONAL_PASS."""
    safe_conservation = TriadSpec(
        spec_id="safe_ledger_conservation",
        fn_name="transfer_funds",
        initial_state={"alice": 500_000, "bob": 500_000, "total": 1_000_000},
        variable_bounds={"alice": (0, 1_000_000), "bob": (0, 1_000_000)},
        actions=[
            TriadAction(
                name="transfer_alice_to_bob",
                guard="alice >= 1000",
                updates={"alice": "alice - 1000", "bob": "bob + 1000"},
            ),
            TriadAction(
                name="transfer_bob_to_alice",
                guard="bob >= 500",
                updates={"alice": "alice + 500", "bob": "bob - 500"},
            ),
        ],
        safety_invariants=["alice + bob == total and alice >= 0 and bob >= 0"],
        canary_predicates=["bob > 500_000"],
        liveness_predicates=["alice + bob == total"],
    )

    adapter = Z3SolverAdapter()
    res = adapter.check(safe_conservation)
    assert adapter.last_backend == SolverBackend.Z3
    assert res.safety_passed is True
    assert res.non_vacuity_passed is True
    assert res.liveness_passed is True
    assert res.all_passed is True
    assert res.latency_ms < 50.0

    runner = SyncTier1Runner(budget_ms=500.0)
    receipt = runner.run(safe_conservation, fn_name="transfer_funds", fn_ast_hash="hash_ledger_ok")
    assert receipt.tier == VerificationTier.SYNC_TIER1
    assert receipt.solver == SolverBackend.Z3
    assert receipt.status == VerificationStatus.PROVISIONAL_PASS
    assert receipt.triad is not None
    assert receipt.triad.all_passed is True


def test_z3_unknown_fails_closed_never_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    """Enhancement E3: z3.unknown (timeout or undecidable state) MUST fail closed as unsafe."""
    import z3  # type: ignore[import-untyped]

    class _UnknownSolver:
        def set(self, key: str, value: Any) -> None:
            del key, value

        def add(self, *args: Any) -> None:
            del args

        def push(self) -> None:
            pass

        def pop(self) -> None:
            pass

        def check(self) -> Any:
            return z3.unknown

        def reason_unknown(self) -> str:
            return "timeout"

    monkeypatch.setattr(z3, "Solver", _UnknownSolver)

    spec = TriadSpec(
        spec_id="unknown_timeout_spec",
        fn_name="check_nonlinear",
        initial_state={"x": 1, "done": False},
        variable_bounds={"x": (1, 100)},
        actions=[
            TriadAction(
                name="step",
                guard="x < 100",
                updates={"x": "x + 1", "done": True},
            ),
        ],
        safety_invariants=["x <= 100"],
        canary_predicates=["done == True"],
        liveness_predicates=["done == True"],
    )

    adapter = Z3SolverAdapter()
    res = adapter.check(spec, timeout_ms=5.0)
    assert adapter.last_backend == SolverBackend.Z3
    assert res.safety_passed is False
    assert res.all_passed is False
    assert res.failure_reason is not None
    assert "unknown" in res.failure_reason.lower()
    assert res.state_graph.get("solver_status") == "unknown"
    assert res.state_graph.get("reason_unknown") == "timeout"

    runner = SyncTier1Runner(budget_ms=200.0)
    receipt = runner.run(spec, solver=SolverBackend.Z3)
    assert receipt.status == VerificationStatus.FAILED
    assert receipt.triad is not None
    assert receipt.triad.safety_passed is False
    assert receipt.triad.all_passed is False


def test_z3_ast_fallback_on_strings_dicts_and_lists() -> None:
    """Non-SMT types (strings, dicts, lists, len()) trigger clean fallback to _sweep_check / BFS."""
    string_dict_spec = TriadSpec(
        spec_id="non_smt_fallback_spec",
        fn_name="process_items",
        initial_state={"status": "IDLE", "items": [1, 2], "meta": {"ok": True}, "count": 0},
        actions=[
            TriadAction(
                name="process_buggy",
                guard="status == 'IDLE' and meta['ok'] and len(items) == 2",
                updates={"status": "'DONE'", "count": "count + 2"},
            ),
        ],
        safety_invariants=["count <= 1"],
        canary_predicates=["status == 'DONE'"],
        liveness_predicates=["status == 'DONE'"],
    )

    adapter = Z3SolverAdapter()
    res = adapter.check(string_dict_spec)
    assert adapter.last_backend == SolverBackend.PYTHON_BFS
    assert res.safety_passed is False
    assert res.all_passed is False
    assert res.counterexample_trace[-1]["state"]["count"] == 2
    assert res.counterexample_trace[-1]["state"]["status"] == "DONE"


def test_z3_unavailable_falls_back_cleanly_to_sweep_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """When z3 package is unavailable, Z3SolverAdapter falls back cleanly to _sweep_check."""
    monkeypatch.setitem(sys.modules, "z3", None)

    s9_buggy = TriadSpec(
        spec_id="s9_no_z3_fallback",
        fn_name="consume_api_quota",
        initial_state={"used": 0, "limit": 10_000, "completed": False},
        variable_bounds={"used": (0, 10_000)},
        actions=[
            TriadAction(
                name="consume_unit",
                guard="used <= limit",
                updates={"used": "used + 1", "completed": True},
            ),
        ],
        safety_invariants=["used <= limit"],
        canary_predicates=["completed == True"],
        liveness_predicates=["completed == True or used == limit"],
    )

    adapter = Z3SolverAdapter()
    res = adapter.check(s9_buggy)
    assert adapter.last_backend == SolverBackend.PYTHON_BFS
    assert res.safety_passed is False
    assert res.all_passed is False
    assert res.counterexample_trace[-1]["state"]["used"] == 10_001


def test_z3_supports_real_arithmetic_constraints_and_choices() -> None:
    """Z3 handles Real bounds, arithmetic_constraints, and finite numeric choice domains."""
    real_choice_spec = TriadSpec(
        spec_id="real_and_choice_spec",
        fn_name="adjust_rate",
        initial_state={"rate": 0.5, "cap": 1.0},
        variable_bounds={"rate": (0.0, 1.0)},
        actions=[
            TriadAction(
                name="bump_rate",
                guard="rate <= 0.8",
                updates={"rate": "rate + delta"},
                choices={"delta": [0.1, 0.25]},
            ),
        ],
        arithmetic_constraints=["rate >= 0.0"],
        safety_invariants=["rate <= cap"],
        canary_predicates=["rate > 0.5"],
        liveness_predicates=["rate <= cap"],
    )

    adapter = Z3SolverAdapter()
    res = adapter.check(real_choice_spec)
    assert adapter.last_backend == SolverBackend.Z3
    assert res.safety_passed is False
    assert res.all_passed is False
    assert res.latency_ms < 50.0
    assert res.counterexample_trace[-1]["state"]["rate"] > 1.0
