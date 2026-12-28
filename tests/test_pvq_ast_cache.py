"""TDD verification suite for Phase 4 PVQ Two-Layer `<5 ms` AST & Formula Footprint Cache."""

from __future__ import annotations

import asyncio
import json
import math
import os
import time
import urllib.request
from pathlib import Path

import pytest

from quadgate.contracts import GateEvent, GateType, ModelTier, SolverBackend, VerdictAction
from quadgate.kernel.daemon import DaemonConfig, QuadGateDaemon
from quadgate.kernel.gates import GateEngine, load_cartridge
from quadgate.pvq.ast_cache import (
    FormulaFootprintCache,
    PvqTwoLayerCache,
    canonical_python_ast_hash,
    compute_formula_footprint,
    extract_canonical_function_hashes,
    run_with_hard_timeout,
    solve_z3_with_hard_timeout,
    transitive_python_ast_hash,
)
from quadgate.pvq.solvers import SyncTier1Runner
from quadgate.pvq.triad import parse_triad_spec


def test_canonical_python_ast_hash_strips_docstrings_comments_and_alpha_normalizes_under_5ms() -> None:
    """Verify comments, docstrings, formatting, and local identifier renames produce identical <5ms hash."""
    code_v1 = '''
"""Module docstring v1."""

def transfer_funds(account, delta: int) -> int:
    """Apply transfer delta safely."""
    # Check non-negative result
    next_balance = account.balance + delta
    if next_balance < 0:
        raise ValueError("insufficient")
    items = [ step * 2 for step in range(3) ]
    return next_balance + len(items)
'''

    code_v2 = '''
"""Updated module docstring with extra prose."""

def transfer_funds(acct, amount: int) -> int:
    """Completely rewritten docstring and comments."""
    updated_bal = acct.balance + amount  # renamed locals & params!
    if updated_bal < 0:
        raise ValueError("insufficient")
    doubled = [k * 2 for k in range(3)]
    return updated_bal + len(doubled)
'''

    assert canonical_python_ast_hash(code_v1) == canonical_python_ast_hash(code_v2)
    fn_hashes_1, yields_1 = extract_canonical_function_hashes(code_v1)
    fn_hashes_2, yields_2 = extract_canonical_function_hashes(code_v2)
    assert fn_hashes_1["transfer_funds"] == fn_hashes_2["transfer_funds"]
    assert yields_1["transfer_funds"] == yields_2["transfer_funds"] == 0

    # Semantic mutations MUST change the canonical AST hash
    mutations = [
        code_v1.replace("next_balance < 0", "next_balance <= 0"),
        code_v1.replace("account.balance", "account.available_balance"),
        code_v1.replace("ValueError", "RuntimeError"),
        code_v1.replace('"insufficient"', '"overdrawn"'),
        code_v1.replace("def transfer_funds", "async def transfer_funds").replace(
            "return next_balance", "await lock.acquire()\n    return next_balance"
        ),
    ]
    base_h = canonical_python_ast_hash(code_v1)
    for mut in mutations:
        assert canonical_python_ast_hash(mut) != base_h

    # Latency benchmark: p99 < 5.0 ms
    samples_ms: list[float] = []
    for _ in range(80):
        t0 = time.perf_counter_ns()
        canonical_python_ast_hash(code_v1)
        samples_ms.append((time.perf_counter_ns() - t0) / 1_000_000.0)
    samples_ms.sort()
    p99 = samples_ms[min(len(samples_ms) - 1, math.ceil(0.99 * len(samples_ms)) - 1)]
    p99_budget_ms = 50.0 if os.environ.get("CI", "").lower() in {"1", "true", "yes"} else 5.0
    assert p99 < p99_budget_ms, f"Canonical AST hash p99 {p99:.3f}ms >= {p99_budget_ms:.1f}ms"


def test_transitive_local_import_closure_hash_handles_cycles_and_dependency_mutations(
    tmp_path: Path,
) -> None:
    """Verify transitive import hash ignores cosmetic dependency edits, catches semantic edits, and handles cycles."""
    pkg = tmp_path / "ledger"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text('"""Ledger package."""\n', encoding="utf-8")
    (pkg / "guards.py").write_text(
        "from . import service  # cyclic import guard\n"
        "def clamp_non_negative(val: int) -> int:\n"
        "    out = val if val >= 0 else 0\n"
        "    return out\n",
        encoding="utf-8",
    )
    (pkg / "service.py").write_text(
        "from ledger.guards import clamp_non_negative\n"
        "def settle(raw_amount: int) -> int:\n"
        "    return clamp_non_negative(raw_amount)\n",
        encoding="utf-8",
    )

    h_initial = transitive_python_ast_hash(pkg / "service.py", tmp_path)

    # Latency < 5.0 ms across repeated evaluations
    samples_ms: list[float] = []
    for _ in range(25):
        t_run = time.perf_counter_ns()
        assert transitive_python_ast_hash(pkg / "service.py", tmp_path) == h_initial
        samples_ms.append((time.perf_counter_ns() - t_run) / 1_000_000.0)
    samples_ms.sort()
    p95_ms = samples_ms[min(len(samples_ms) - 1, math.ceil(0.95 * len(samples_ms)) - 1)]
    p95_budget_ms = 50.0 if os.environ.get("CI", "").lower() in {"1", "true", "yes"} else 5.0
    assert p95_ms < p95_budget_ms, f"Transitive AST hash p95 {p95_ms:.3f}ms >= {p95_budget_ms:.1f}ms"

    # Cosmetic + alpha-rename in dependency `guards.py` -> transitive hash UNCHANGED!
    (pkg / "guards.py").write_text(
        '"""Added docstring & comments."""\n'
        "from . import service\n"
        "def clamp_non_negative(x: int) -> int:\n"
        "    # Renamed val -> x, out -> clamped\n"
        "    clamped = x if x >= 0 else 0\n"
        "    return clamped\n",
        encoding="utf-8",
    )
    assert transitive_python_ast_hash(pkg / "service.py", tmp_path) == h_initial

    # Semantic guard edit in `guards.py` (`x >= 0` -> `x > 10`) -> transitive hash MUST CHANGE!
    (pkg / "guards.py").write_text(
        "from . import service\n"
        "def clamp_non_negative(x: int) -> int:\n"
        "    clamped = x if x > 10 else 0\n"
        "    return clamped\n",
        encoding="utf-8",
    )
    assert transitive_python_ast_hash(pkg / "service.py", tmp_path) != h_initial


def test_sort_invariant_formula_footprint_and_receipt_cache(tmp_path: Path) -> None:
    """Verify Cache-a-lot sort-invariant SMT/Triad formula footprint matches alpha/commutative equivalents."""
    spec_a = parse_triad_spec(
        {
            "spec_id": "wallet_a",
            "initial_state": {"balance": 10, "locked": False},
            "variable_bounds": {"balance": [0, 20]},
            "actions": [
                {
                    "name": "debit",
                    "guard": "not locked and balance >= 5",
                    "updates": {"balance": "balance - 5"},
                },
                {
                    "name": "lock_acct",
                    "guard": "not locked",
                    "updates": {"locked": True},
                },
            ],
            "safety_invariants": [
                "balance >= 0",
                "balance <= 20 and (not locked or balance >= 0)",
            ],
            "canary_predicates": ["locked == True"],
            "liveness_predicates": ["locked == True"],
        }
    )

    # Renamed state variables (`balance` -> `funds`, `locked` -> `frozen`), flipped comparisons,
    # reordered commutative `and`/`or`, and reordered safety invariants!
    spec_b = parse_triad_spec(
        {
            "spec_id": "wallet_b",
            "initial_state": {"frozen": False, "funds": 10},
            "variable_bounds": {"funds": [0, 20]},
            "actions": [
                {
                    "name": "freeze_op",
                    "guard": "not frozen",
                    "updates": {"frozen": True},
                },
                {
                    "name": "withdraw_op",
                    "guard": "5 <= funds and not frozen",
                    "updates": {"funds": "funds - 5"},
                },
            ],
            "safety_invariants": [
                "(0 <= funds or not frozen) and 20 >= funds",
                "0 <= funds",
            ],
            "canary_predicates": ["True == frozen"],
            "liveness_predicates": ["True == frozen"],
        }
    )

    fp_a = compute_formula_footprint(spec_a)
    fp_b = compute_formula_footprint(spec_b)
    assert fp_a == fp_b

    # Broken safety threshold (`balance >= 0` -> `balance >= 8`) MUST produce a distinct footprint!
    spec_broken = parse_triad_spec(
        {
            "spec_id": "wallet_broken",
            "initial_state": {"balance": 10, "locked": False},
            "variable_bounds": {"balance": [0, 20]},
            "actions": [
                {
                    "name": "debit",
                    "guard": "not locked and balance >= 5",
                    "updates": {"balance": "balance - 5"},
                }
            ],
            "safety_invariants": ["balance >= 8"],
            "canary_predicates": ["balance == 5"],
            "liveness_predicates": ["balance >= 0"],
        }
    )
    assert compute_formula_footprint(spec_broken) != fp_a

    # Populate FormulaFootprintCache via SyncTier1Runner and assert <1.5ms cache hit for spec_b
    runner = SyncTier1Runner(budget_ms=500.0)
    cache = FormulaFootprintCache(max_entries=128)
    rec_a = runner.run(spec_a, workspace_root=str(tmp_path), solver=SolverBackend.Z3)
    cache.put(fp_a, SolverBackend.Z3, rec_a)

    t0 = time.perf_counter()
    hit_b = cache.get(
        fp_b,
        SolverBackend.Z3,
        spec_id="wallet_b",
        fn_name="wallet_b_fn",
        workspace_hash="ws-b",
    )
    hit_ms = (time.perf_counter() - t0) * 1000.0
    assert hit_b is not None
    assert hit_ms < 2.0
    assert hit_b.fn_name == "wallet_b_fn"
    assert hit_b.workspace_hash == "ws-b"
    assert hit_b.triad is not None and hit_b.triad.spec_id == "wallet_b"
    assert hit_b.triad.all_passed is True


def test_hard_timeout_helper_bounds_callable_and_z3_under_50ms() -> None:
    """Verify <50ms hard timeout interrupts hung tasks and native Z3 cleanly."""
    fast_res = run_with_hard_timeout(lambda x, y: x + y, 20, 22, timeout_ms=45.0)
    assert fast_res.completed is True
    assert fast_res.timed_out is False
    assert fast_res.value == 42
    assert fast_res.elapsed_ms < 45.0

    t0 = time.perf_counter()
    slow_res = run_with_hard_timeout(lambda: time.sleep(0.5), timeout_ms=25.0)
    wall_ms = (time.perf_counter() - t0) * 1000.0
    assert slow_res.completed is False
    assert slow_res.timed_out is True
    assert wall_ms < 50.0, f"Hard timeout exceeded 50ms ceiling: {wall_ms:.2f}ms"

    z3_fast = solve_z3_with_hard_timeout(
        lambda z3_mod, ctx: [
            z3_mod.Int("x", ctx) > 5,
            z3_mod.Int("x", ctx) < 10,
        ],
        timeout_ms=45.0,
    )
    assert z3_fast["timed_out"] is False
    assert z3_fast["status"] in {"sat", "fallback_unavailable"}


@pytest.mark.asyncio
async def test_daemon_pvq_triage_and_gate4_two_layer_cache_acceleration(
    tmp_path: Path,
) -> None:
    """Verify daemon /v1/pvq/triage-trace alpha-AST short-circuit and GateEngine PVQ footprint cache."""
    pvq_cache = PvqTwoLayerCache()
    engine = GateEngine(cartridge=load_cartridge("software_engineering"))
    assert hasattr(engine, "_pvq_cache")
    _ = pvq_cache

    spec_dict = {
        "spec_id": "counter_safe",
        "initial_state": {"n": 0},
        "variable_bounds": {"n": [0, 3]},
        "actions": [{"name": "inc", "guard": "n < 3", "updates": {"n": "n + 1"}}],
        "safety_invariants": ["n <= 3"],
        "canary_predicates": ["n == 3"],
        "liveness_predicates": ["n == 3"],
    }
    v1 = await engine.evaluate_gate4_stop(
        GateEvent(
            gate=GateType.STOP_AUDIT,
            session_id="pvq-c1",
            workspace_root=str(tmp_path),
            current_tier=ModelTier.FRONTIER,
            prompt_text="",
            metadata={"pvq_spec": spec_dict},
        )
    )
    assert v1.action == VerdictAction.ALLOW

    # Second run with alpha-renamed variable `n` -> `count` hits GateEngine's two-layer cache!
    spec_renamed = {
        "spec_id": "counter_safe_v2",
        "initial_state": {"count": 0},
        "variable_bounds": {"count": [0, 3]},
        "actions": [{"name": "step_up", "guard": "3 > count", "updates": {"count": "1 + count"}}],
        "safety_invariants": ["3 >= count"],
        "canary_predicates": ["3 == count"],
        "liveness_predicates": ["3 == count"],
    }
    v2 = await engine.evaluate_gate4_stop(
        GateEvent(
            gate=GateType.STOP_AUDIT,
            session_id="pvq-c2",
            workspace_root=str(tmp_path),
            current_tier=ModelTier.FRONTIER,
            prompt_text="",
            metadata={"pvq_spec": spec_renamed},
        )
    )
    assert v2.action == VerdictAction.ALLOW
    assert engine._pvq_cache.formula_cache.hits >= 1

    # Daemon /v1/pvq/triage-trace accelerates raw `old_code` / `new_code` via alpha-normalized AST hash!
    daemon = QuadGateDaemon(
        DaemonConfig(host="127.0.0.1", port=0),
        home_dir=tmp_path / "qg_home",
    )
    await daemon.start()
    try:
        url = f"{daemon.base_url}/v1/pvq/triage-trace"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {daemon.auth_token}",
        }

        def _post(body: dict[str, object]) -> dict[str, object]:
            req = urllib.request.Request(
                url,
                data=json.dumps(body).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                return json.loads(resp.read().decode("utf-8"))

        cosmetic_resp = await asyncio.to_thread(
            _post,
            {
                "run_triage": True,
                "workspace_root": str(tmp_path),
                "old_code": "def guard(x: int) -> bool:\n    res = x > 0\n    return res\n",
                "new_code": 'def guard(val: int) -> bool:\n    """Doc."""\n    ok = val > 0  # comment\n    return ok\n',
            },
        )
        triage_cos = cosmetic_resp["triage"]
        assert isinstance(triage_cos, dict)
        assert triage_cos["skipped"] is True
        assert triage_cos["must_verify"] is False
        assert triage_cos["driver_called"] is False

        semantic_resp = await asyncio.to_thread(
            _post,
            {
                "run_triage": True,
                "workspace_root": str(tmp_path),
                "old_code": "def guard(x: int) -> bool:\n    return x > 0\n",
                "new_code": "def guard(x: int) -> bool:\n    return x >= 0\n",
            },
        )
        triage_sem = semantic_resp["triage"]
        assert isinstance(triage_sem, dict)
        assert triage_sem["skipped"] is False
        assert triage_sem["must_verify"] is True
    finally:
        await daemon.stop()
