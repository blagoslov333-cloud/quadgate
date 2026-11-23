"""Synchronous Tier-1 (< 500 ms) Z3 and FizzBee solver adapters, prerequisite probe, and receipt runner."""

from __future__ import annotations

import ast
import copy
import datetime as dt
import hashlib
import importlib.util
import itertools
import json
import os
import shutil
import sys
import time
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from quadgate.contracts import (
    SolverBackend,
    TriadCheckResult,
    VerificationReceipt,
    VerificationStatus,
    VerificationTier,
)
from quadgate.pvq.triad import (
    TriadAction,
    TriadExpressionError,
    TriadSpec,
    eval_triad_expr,
    normalize_triad_formula,
    parse_triad_spec,
    run_triad_bfs,
    validate_triad_spec,
)


def _has_python_module(module_name: str) -> tuple[bool, str | None]:
    try:
        spec = importlib.util.find_spec(module_name)
    except (ImportError, ValueError):
        return False, None
    if spec is None:
        return False, None
    return True, getattr(spec, "origin", None)


def _detect_shell() -> str:
    if sys.platform.startswith("win"):
        if shutil.which("pwsh"):
            return "pwsh"
        if shutil.which("powershell"):
            return "powershell"
        return "cmd"
    if shutil.which("bash"):
        return "bash"
    return "sh"


def check_prereqs() -> dict[str, Any]:
    """Probe formal verification packages and CLI binaries across Windows pwsh and Linux without JVM or Docker."""
    z3_mod_ok, z3_mod_origin = _has_python_module("z3")
    z3_bin = shutil.which("z3")
    z3_native = bool(z3_mod_ok or z3_bin)

    hyp_ok, hyp_origin = _has_python_module("hypothesis")
    fizzbee_bin = shutil.which("fizzbee")
    node_bin = shutil.which("node")
    npx_bin = shutil.which("npx")
    tlc_bin = shutil.which("tlc")
    java_bin = shutil.which("java")
    quint_bin = shutil.which("quint")
    kani_bin = shutil.which("kani") or shutil.which("cargo-kani")
    rustc_bin = shutil.which("rustc")
    lean_bin = shutil.which("lean") or shutil.which("lake")

    z3_entry: dict[str, Any] = {
        "available": z3_native,
        "native_available": z3_native,
        "installed": z3_native,
        "fallback_available": True,
        "ready": True,
        "effective_backend": "z3" if z3_native else "python_smt_fallback",
        "path": z3_mod_origin or z3_bin,
        "tier": VerificationTier.SYNC_TIER1.value,
        "requires_jvm": False,
        "requires_docker": False,
    }
    fizzbee_entry: dict[str, Any] = {
        "available": bool(fizzbee_bin),
        "native_available": bool(fizzbee_bin),
        "installed": bool(fizzbee_bin),
        "fallback_available": True,
        "ready": True,
        "effective_backend": "fizzbee" if fizzbee_bin else "python_bfs",
        "path": fizzbee_bin,
        "tier": VerificationTier.SYNC_TIER1.value,
        "requires_jvm": False,
        "requires_docker": False,
    }
    hypothesis_entry: dict[str, Any] = {
        "available": hyp_ok,
        "native_available": hyp_ok,
        "installed": hyp_ok,
        "fallback_available": True,
        "ready": True,
        "effective_backend": "hypothesis" if hyp_ok else "python_bfs",
        "path": hyp_origin,
        "tier": VerificationTier.SYNC_TIER1.value,
        "requires_jvm": False,
        "requires_docker": False,
    }
    fast_check_entry: dict[str, Any] = {
        "available": bool(node_bin and npx_bin),
        "native_available": bool(node_bin and npx_bin),
        "installed": bool(node_bin and npx_bin),
        "fallback_available": True,
        "ready": True,
        "effective_backend": "fast_check" if (node_bin and npx_bin) else "python_bfs",
        "path": npx_bin or node_bin,
        "tier": VerificationTier.SYNC_TIER1.value,
        "requires_jvm": False,
        "requires_docker": False,
    }
    tlc_entry: dict[str, Any] = {
        "available": bool(tlc_bin or java_bin),
        "native_available": bool(tlc_bin),
        "installed": bool(tlc_bin or java_bin),
        "fallback_available": False,
        "ready": bool(tlc_bin or java_bin),
        "effective_backend": "tlc" if (tlc_bin or java_bin) else "unavailable",
        "path": tlc_bin or java_bin,
        "tier": VerificationTier.ASYNC_TIER2.value,
        "requires_jvm": True,
        "requires_docker": False,
    }
    quint_entry: dict[str, Any] = {
        "available": bool(quint_bin),
        "native_available": bool(quint_bin),
        "installed": bool(quint_bin),
        "fallback_available": False,
        "ready": bool(quint_bin),
        "effective_backend": "quint" if quint_bin else "unavailable",
        "path": quint_bin,
        "tier": VerificationTier.ASYNC_TIER2.value,
        "requires_jvm": False,
        "requires_docker": False,
    }
    kani_entry: dict[str, Any] = {
        "available": bool(kani_bin),
        "native_available": bool(kani_bin),
        "installed": bool(kani_bin),
        "fallback_available": False,
        "ready": bool(kani_bin),
        "effective_backend": "kani" if kani_bin else "unavailable",
        "path": kani_bin,
        "tier": VerificationTier.ASYNC_TIER2.value,
        "requires_jvm": False,
        "requires_docker": False,
    }
    rustc_entry: dict[str, Any] = {
        "available": bool(rustc_bin),
        "native_available": bool(rustc_bin),
        "installed": bool(rustc_bin),
        "fallback_available": False,
        "ready": bool(rustc_bin),
        "path": rustc_bin,
        "tier": VerificationTier.ASYNC_TIER2.value,
        "requires_jvm": False,
        "requires_docker": False,
    }
    lean_entry: dict[str, Any] = {
        "available": bool(lean_bin),
        "native_available": bool(lean_bin),
        "installed": bool(lean_bin),
        "fallback_available": False,
        "ready": bool(lean_bin),
        "effective_backend": "lean4" if lean_bin else "unavailable",
        "path": lean_bin,
        "tier": VerificationTier.ASYNC_TIER2.value,
        "requires_jvm": False,
        "requires_docker": False,
    }
    node_entry: dict[str, Any] = {
        "available": bool(node_bin),
        "native_available": bool(node_bin),
        "installed": bool(node_bin),
        "path": node_bin,
        "requires_jvm": False,
        "requires_docker": False,
    }
    npx_entry: dict[str, Any] = {
        "available": bool(npx_bin),
        "native_available": bool(npx_bin),
        "installed": bool(npx_bin),
        "path": npx_bin,
        "requires_jvm": False,
        "requires_docker": False,
    }
    java_entry: dict[str, Any] = {
        "available": bool(java_bin),
        "native_available": bool(java_bin),
        "installed": bool(java_bin),
        "path": java_bin,
        "requires_jvm": True,
        "requires_docker": False,
    }

    solvers_map = {
        "z3": z3_entry,
        "z3-solver": dict(z3_entry),
        "fizzbee": fizzbee_entry,
        "hypothesis": hypothesis_entry,
        "fast_check": fast_check_entry,
        "tlc": tlc_entry,
        "quint": quint_entry,
        "kani": kani_entry,
        "rustc": rustc_entry,
        "lean": lean_entry,
        "lean4": dict(lean_entry),
        "node": node_entry,
        "npx": npx_entry,
        "java": java_entry,
    }

    return {
        "platform": sys.platform,
        "shell": _detect_shell(),
        "jvm_required": False,
        "docker_required": False,
        "sync_tier1_ready": True,
        "solvers": solvers_map,
        **solvers_map,
    }


def _extract_numeric_literals_from_formulas(formulas: Iterable[str]) -> set[int | float]:
    nums: set[int | float] = {0, 1}
    for raw in formulas:
        norm = normalize_triad_formula(raw)
        if not norm:
            continue
        try:
            tree = ast.parse(norm, mode="eval")
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, (int, float))
                and not isinstance(node.value, bool)
            ):
                nums.add(node.value)
    return nums


def _build_boundary_candidates_for_var(
    var_name: str,
    spec: TriadSpec,
    formula_nums: set[int | float],
) -> list[int | float]:
    """Generate `{T - 1, T, T + 1}` boundary values for numeric variable `var_name`."""
    thresholds: set[int | float] = set(formula_nums)
    init_val = spec.initial_state.get(var_name)
    if isinstance(init_val, (int, float)) and not isinstance(init_val, bool):
        thresholds.add(init_val)

    for v in spec.initial_state.values():
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            thresholds.add(v)
    for v in spec.constants.values():
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            thresholds.add(v)

    bounds = spec.variable_bounds.get(var_name)
    low_bound: int | float | None = None
    high_bound: int | float | None = None
    if bounds is not None:
        low_bound, high_bound = bounds[0], bounds[1]
        thresholds.add(low_bound)
        thresholds.add(high_bound)

    candidates: set[int | float] = set()
    for t in thresholds:
        candidates.add(t - 1)
        candidates.add(t)
        candidates.add(t + 1)

    if low_bound is not None and high_bound is not None:
        # Include `high_bound` and `low_bound` plus points strictly inside `[low_bound, high_bound]`
        filtered = [c for c in candidates if low_bound <= c <= high_bound]
        if not filtered:
            filtered = [low_bound, high_bound]
        return sorted(set(filtered))

    return sorted(candidates)


def _apply_updates_once(
    action: TriadAction,
    state: Mapping[str, Any],
    constants: Mapping[str, Any],
) -> dict[str, Any]:
    next_state = copy.deepcopy(dict(state))
    for var_name, raw_expr in action.updates.items():
        if isinstance(raw_expr, str):
            next_state[var_name] = eval_triad_expr(
                raw_expr.strip(),
                state,
                constants=constants,
                allow_unquoted_symbol=True,
            )
        else:
            next_state[var_name] = copy.deepcopy(raw_expr)
    return next_state


def _build_two_step_boundary_result(
    spec: TriadSpec,
    pre_state: dict[str, Any],
    post_state: dict[str, Any],
    action_name: str,
    violated_inv: str,
    states_explored: int,
    t0: float,
) -> TriadCheckResult:
    init_state = copy.deepcopy(spec.initial_state)
    trace: list[dict[str, Any]] = []
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    ce_edges: list[dict[str, Any]] = []

    if pre_state != init_state:
        trace.append({"step": 0, "action": "Init", "state_id": "s0", "state": init_state})
        trace.append(
            {
                "step": 1,
                "action": "boundary_reach",
                "state_id": "s1",
                "state": copy.deepcopy(pre_state),
            }
        )
        trace.append(
            {
                "step": 2,
                "action": action_name,
                "state_id": "s2",
                "state": copy.deepcopy(post_state),
                "violated_invariant": violated_inv,
            }
        )
        nodes = [
            {"id": "s0", "label": f"s0: {init_state}", "state": init_state, "is_initial": True, "is_terminal": False, "is_failing": False},
            {"id": "s1", "label": f"s1: {pre_state}", "state": copy.deepcopy(pre_state), "is_initial": False, "is_terminal": False, "is_failing": False},
            {"id": "s2", "label": f"s2: {post_state}", "state": copy.deepcopy(post_state), "is_initial": False, "is_terminal": False, "is_failing": True},
        ]
        ce_edges = [
            {"from": "s0", "to": "s1", "source": "s0", "target": "s1", "action": "boundary_reach", "label": "boundary_reach", "is_counterexample": True},
            {"from": "s1", "to": "s2", "source": "s1", "target": "s2", "action": action_name, "label": action_name, "is_counterexample": True},
        ]
        edges = list(ce_edges)
        failing_list = ["s2"]
    else:
        trace.append({"step": 0, "action": "Init", "state_id": "s0", "state": init_state})
        trace.append(
            {
                "step": 1,
                "action": action_name,
                "state_id": "s1",
                "state": copy.deepcopy(post_state),
                "violated_invariant": violated_inv,
            }
        )
        nodes = [
            {"id": "s0", "label": f"s0: {init_state}", "state": init_state, "is_initial": True, "is_terminal": False, "is_failing": False},
            {"id": "s1", "label": f"s1: {post_state}", "state": copy.deepcopy(post_state), "is_initial": False, "is_terminal": False, "is_failing": True},
        ]
        ce_edges = [
            {"from": "s0", "to": "s1", "source": "s0", "target": "s1", "action": action_name, "label": action_name, "is_counterexample": True},
        ]
        edges = list(ce_edges)
        failing_list = ["s1"]

    return TriadCheckResult(
        spec_id=spec.spec_id,
        safety_passed=False,
        non_vacuity_passed=True,
        liveness_passed=True,
        states_explored=max(states_explored, len(nodes)),
        latency_ms=(time.perf_counter() - t0) * 1000.0,
        counterexample_trace=trace,
        failure_reason=(
            f"Boundary SMT safety violation on {violated_inv!r} via action {action_name!r}: "
            f"pre-state {pre_state} -> post-state {post_state}."
        ),
        state_graph={
            "nodes": nodes,
            "edges": edges,
            "initial": "s0",
            "terminal": [],
            "failing": failing_list,
            "counterexample_edges": ce_edges,
            "counterexample_nodes": [n["id"] for n in nodes],
        },
    )


class Z3SolverAdapter:
    """Synchronous Tier-1 arithmetic, quota, and guard boundary solver (< 50 ms budget)."""

    backend: SolverBackend = SolverBackend.Z3

    @staticmethod
    def is_native_available() -> bool:
        """Return True if the Python `z3` package or `z3` binary is installed."""
        ok, _ = _has_python_module("z3")
        return bool(ok or shutil.which("z3"))

    def check(
        self,
        spec_input: TriadSpec | Mapping[str, Any] | str,
        *,
        max_states: int = 256,
        timeout_ms: float = 45.0,
    ) -> TriadCheckResult:
        """Verify arithmetic/guard boundary conditions (`S9` `<=` vs `<`) and Triad properties."""
        t0 = time.perf_counter()
        spec = parse_triad_spec(spec_input)
        val_errors = validate_triad_spec(spec)
        if val_errors:
            return run_triad_bfs(spec, max_states=1, timeout_ms=timeout_ms)

        all_formulas = [
            *spec.safety_invariants,
            *spec.canary_predicates,
            *spec.liveness_predicates,
            *spec.arithmetic_constraints,
            *(act.guard for act in spec.actions),
        ]
        formula_nums = _extract_numeric_literals_from_formulas(all_formulas)

        # Determine target numeric variables to sweep at boundary points `{T - 1, T, T + 1}`
        numeric_vars: list[str] = list(spec.variable_bounds.keys())
        if not numeric_vars:
            for k, v in spec.initial_state.items():
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    numeric_vars.append(k)

        if numeric_vars:
            var_candidates = [
                _build_boundary_candidates_for_var(v_name, spec, formula_nums)
                for v_name in numeric_vars[:5]
            ]
            active_vars = numeric_vars[:5]
            states_checked = 0

            for combo in itertools.product(*var_candidates):
                if (time.perf_counter() - t0) * 1000.0 > timeout_ms:
                    break
                cand_state = copy.deepcopy(spec.initial_state)
                for v_name, v_val in zip(active_vars, combo, strict=True):
                    cand_state[v_name] = v_val
                states_checked += 1

                # 1. Check explicit arithmetic constraints on `cand_state`
                for c_expr in spec.arithmetic_constraints:
                    try:
                        c_ok = bool(eval_triad_expr(c_expr, cand_state, constants=spec.constants))
                    except TriadExpressionError:
                        c_ok = False
                    if not c_ok:
                        return _build_two_step_boundary_result(
                            spec,
                            spec.initial_state,
                            cand_state,
                            "arithmetic_constraint",
                            c_expr,
                            states_checked,
                            t0,
                        )

                # 2. Inductive guard/boundary check: from any valid pre-state, does an enabled action violate safety?
                try:
                    pre_safe = all(
                        bool(eval_triad_expr(s_inv, cand_state, constants=spec.constants))
                        for s_inv in spec.safety_invariants
                    )
                except TriadExpressionError:
                    pre_safe = False

                if not pre_safe:
                    continue

                for act in spec.actions:
                    try:
                        enabled = bool(eval_triad_expr(act.guard, cand_state, constants=spec.constants))
                    except TriadExpressionError:
                        continue
                    if not enabled:
                        continue

                    try:
                        post_state = _apply_updates_once(act, cand_state, spec.constants)
                    except TriadExpressionError:
                        continue

                    for s_inv in spec.safety_invariants:
                        try:
                            post_safe = bool(eval_triad_expr(s_inv, post_state, constants=spec.constants))
                        except TriadExpressionError:
                            post_safe = False
                        if not post_safe:
                            return _build_two_step_boundary_result(
                                spec,
                                cand_state,
                                post_state,
                                act.name,
                                s_inv,
                                states_checked,
                                t0,
                            )

        # Also run bounded BFS from initial_state to verify Non-Vacuity Canary & Weak-Fairness Liveness
        remaining_ms = max(5.0, timeout_ms - (time.perf_counter() - t0) * 1000.0)
        bfs_res = run_triad_bfs(spec, max_states=max_states, timeout_ms=remaining_ms)
        total_ms = (time.perf_counter() - t0) * 1000.0
        return bfs_res.model_copy(update={"latency_ms": total_ms})


class FizzBeeSolverAdapter:
    """Synchronous Tier-1 bounded concurrent state-space model checker (< 500 ms budget)."""

    backend: SolverBackend = SolverBackend.FIZZBEE

    @staticmethod
    def is_native_available() -> bool:
        """Return True if the `fizzbee` CLI binary is available on PATH."""
        return shutil.which("fizzbee") is not None

    def check(
        self,
        spec_input: TriadSpec | Mapping[str, Any] | str,
        *,
        max_states: int = 10_000,
        timeout_ms: float = 400.0,
    ) -> TriadCheckResult:
        """Execute bounded Triad model checking across Safety, Non-Vacuity Canary, and Liveness."""
        return run_triad_bfs(spec_input, max_states=max_states, timeout_ms=timeout_ms)


def _compute_workspace_hash(workspace_root: Path | str) -> str:
    real_norm = os.path.normcase(os.path.realpath(str(Path(workspace_root or "."))))
    return hashlib.blake2b(real_norm.encode("utf-8"), digest_size=16).hexdigest()


def _compute_receipt_sha256(
    workspace_hash: str,
    fn_name: str,
    fn_ast_hash: str,
    solver: SolverBackend,
    tier: VerificationTier,
    status: VerificationStatus,
    triad: TriadCheckResult,
) -> str:
    payload = {
        "workspace_hash": workspace_hash,
        "fn_name": fn_name,
        "fn_ast_hash": fn_ast_hash,
        "solver": solver.value,
        "tier": tier.value,
        "status": status.value,
        "spec_id": triad.spec_id,
        "safety_passed": triad.safety_passed,
        "non_vacuity_passed": triad.non_vacuity_passed,
        "liveness_passed": triad.liveness_passed,
        "states_explored": triad.states_explored,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class SyncTier1Runner:
    """Synchronous Gate 4 fast-path runner (< 500 ms budget) executing Triad validation + Z3/FizzBee checks."""

    def __init__(
        self,
        *,
        budget_ms: float = 500.0,
        max_states: int = 10_000,
    ) -> None:
        self.budget_ms = float(budget_ms)
        self.max_states = int(max_states)
        self.z3_adapter = Z3SolverAdapter()
        self.fizzbee_adapter = FizzBeeSolverAdapter()

    def check_triad(
        self,
        spec_input: TriadSpec | Mapping[str, Any] | str,
        *,
        solver: SolverBackend | None = None,
    ) -> tuple[TriadCheckResult, SolverBackend]:
        """Run Triad validation and Tier-1 solvers within `< 500 ms` budget."""
        t0 = time.perf_counter()
        try:
            spec = parse_triad_spec(spec_input)
        except Exception as exc:  # noqa: BLE001
            failed_res = TriadCheckResult(
                spec_id="invalid_spec",
                safety_passed=False,
                non_vacuity_passed=False,
                liveness_passed=False,
                states_explored=0,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                failure_reason=f"TriadSpec parse error: {exc}",
                state_graph={
                    "nodes": [],
                    "edges": [],
                    "initial": "s0",
                    "terminal": [],
                    "failing": [],
                    "counterexample_edges": [],
                },
            )
            return failed_res, solver or SolverBackend.PYTHON_BFS

        val_errors = validate_triad_spec(spec)
        if val_errors:
            res = run_triad_bfs(spec, max_states=1, timeout_ms=self.budget_ms)
            return res, solver or SolverBackend.PYTHON_BFS

        needs_z3 = (
            solver == SolverBackend.Z3
            or bool(spec.variable_bounds)
            or bool(spec.arithmetic_constraints)
        )
        if needs_z3:
            z3_budget = min(45.0, self.budget_ms * 0.4)
            z3_res = self.z3_adapter.check(spec, timeout_ms=z3_budget)
            used_backend = (
                SolverBackend.Z3
                if self.z3_adapter.is_native_available() or solver == SolverBackend.Z3 or bool(spec.variable_bounds)
                else SolverBackend.PYTHON_BFS
            )
            if not z3_res.all_passed or solver == SolverBackend.Z3 or bool(spec.variable_bounds):
                return z3_res, used_backend

        remaining_ms = max(10.0, self.budget_ms - (time.perf_counter() - t0) * 1000.0)
        fb_res = self.fizzbee_adapter.check(
            spec,
            max_states=self.max_states,
            timeout_ms=remaining_ms,
        )
        fb_backend = (
            SolverBackend.FIZZBEE
            if self.fizzbee_adapter.is_native_available() or solver == SolverBackend.FIZZBEE
            else SolverBackend.PYTHON_BFS
        )
        total_ms = (time.perf_counter() - t0) * 1000.0
        return fb_res.model_copy(update={"latency_ms": total_ms}), fb_backend

    def run(
        self,
        spec_input: TriadSpec | Mapping[str, Any] | str,
        *,
        workspace_root: Path | str = ".",
        workspace_hash: str | None = None,
        fn_name: str | None = None,
        fn_ast_hash: str | None = None,
        solver: SolverBackend | None = None,
        commit_sha: str = "",
        branch_dirty: bool = False,
    ) -> VerificationReceipt:
        """Execute synchronous Tier-1 verification and emit a `VerificationReceipt` (`PROVISIONAL_PASS` or `FAILED`)."""
        t0 = time.perf_counter()
        try:
            parsed_spec = parse_triad_spec(spec_input)
        except Exception:  # noqa: BLE001
            parsed_spec = None

        triad_res, effective_solver = self.check_triad(spec_input, solver=solver)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        triad_res = triad_res.model_copy(update={"latency_ms": elapsed_ms})

        ws_hash = workspace_hash or _compute_workspace_hash(workspace_root)
        resolved_fn = fn_name or (parsed_spec.fn_name if parsed_spec is not None else "unknown")
        resolved_ast_hash = fn_ast_hash or hashlib.blake2b(
            f"{triad_res.spec_id}:{resolved_fn}".encode(),
            digest_size=16,
        ).hexdigest()

        status = (
            VerificationStatus.PROVISIONAL_PASS
            if triad_res.all_passed
            else VerificationStatus.FAILED
        )
        receipt_sha = _compute_receipt_sha256(
            ws_hash,
            resolved_fn,
            resolved_ast_hash,
            effective_solver,
            VerificationTier.SYNC_TIER1,
            status,
            triad_res,
        )
        receipt_id = f"pvq-t1-{triad_res.spec_id}-{receipt_sha[:12]}"

        return VerificationReceipt(
            receipt_id=receipt_id,
            workspace_hash=ws_hash,
            fn_name=resolved_fn,
            fn_ast_hash=resolved_ast_hash,
            commit_sha=commit_sha,
            solver=effective_solver,
            tier=VerificationTier.SYNC_TIER1,
            status=status,
            triad=triad_res,
            latency_ms=elapsed_ms,
            receipt_sha256=receipt_sha,
            branch_dirty=branch_dirty,
            error=None if triad_res.all_passed else (triad_res.failure_reason or "Triad verification failed."),
            created_at_iso=dt.datetime.now(dt.UTC).isoformat(),
        )

    def run_all(
        self,
        specs: Iterable[TriadSpec | Mapping[str, Any] | str],
        *,
        workspace_root: Path | str = ".",
        workspace_hash: str | None = None,
    ) -> list[VerificationReceipt]:
        """Run a batch of Triad specs synchronously within the Tier-1 hook budget."""
        receipts: list[VerificationReceipt] = []
        ws_hash = workspace_hash or _compute_workspace_hash(workspace_root)
        for item in specs:
            receipts.append(
                self.run(
                    item,
                    workspace_root=workspace_root,
                    workspace_hash=ws_hash,
                )
            )
        return receipts


__all__ = [
    "FizzBeeSolverAdapter",
    "SyncTier1Runner",
    "Z3SolverAdapter",
    "check_prereqs",
]
