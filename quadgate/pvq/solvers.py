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
import re
import shutil
import subprocess
import sys
import tempfile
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


def _resolve_fizzbee_command() -> list[str] | None:
    """Discover an external FizzBee CLI binary (`fizz` or `fizzbee`) on host."""
    env_override = (os.environ.get("QUADGATE_FIZZBEE_BIN") or "").strip()
    if env_override:
        cand = Path(env_override).expanduser()
        if cand.is_file():
            return [str(cand)]
        which_env = shutil.which(env_override)
        if which_env:
            return [which_env]

    for exe_name in ("fizz", "fizzbee"):
        found = shutil.which(exe_name)
        if found:
            return [found]

    tools_dir = Path.home() / ".quadgate" / "tools" / "fizzbee"
    for candidate in (
        tools_dir / "fizz",
        tools_dir / "fizz.cmd",
        tools_dir / "fizz.bat",
        tools_dir / "fizz.exe",
        tools_dir / "fizzbee",
        tools_dir / "fizzbee.exe",
    ):
        if candidate.is_file():
            return [str(candidate)]

    return None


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
    fizzbee_cmd = _resolve_fizzbee_command()
    fizzbee_bin = fizzbee_cmd[0] if fizzbee_cmd else None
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
        "binary_names": ["fizz", "fizzbee"],
        "install_hint": (
            "Linux/macOS: `brew install fizzbee-io/fizzbee/fizzbee` or "
            "`python scripts/install_fizzbee.py`; Windows uses built-in `python_bfs` "
            "(upstream v0.5.4 ships Linux/macOS binaries only; WSL2/Docker also supported)."
        ),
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


_SAFE_Z3_CALLABLES = frozenset({"abs", "min", "max", "bool", "int", "float"})
_Z3_NEGATED_PREFIX_RE = ("not ", "not(", "!", "~")


class _UnsupportedZ3AstError(ValueError):
    """Raised when a Triad formula or state variable uses constructs outside Z3 SMT translation."""


def _import_z3() -> Any | None:
    if "z3" in sys.modules:
        return sys.modules["z3"]
    try:
        import z3  # type: ignore[import-untyped]
    except ImportError:
        return None
    return z3


def _parse_triad_ast(expr: str) -> ast.Expression:
    norm = normalize_triad_formula(expr)
    if not norm:
        raise _UnsupportedZ3AstError("Empty Triad formula.")
    try:
        return ast.parse(norm, mode="eval")
    except SyntaxError as exc:
        raise _UnsupportedZ3AstError(f"Invalid syntax in Triad expression {expr!r}: {exc.msg}") from exc


def _collect_ast_symbols(tree: ast.AST) -> set[str]:
    names: set[str] = set()
    call_func_nodes: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            call_func_nodes.add(id(node.func))
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Name)
            and id(node) not in call_func_nodes
            and node.id not in {"True", "False", "None"}
        ):
            names.add(node.id)
    return names


def _infer_symbol_sorts(
    trees: Iterable[ast.Expression],
    candidates: set[str],
    actions: Iterable[TriadAction],
) -> dict[str, str]:
    """Infer Z3 sorts ('bool', 'real', 'int') for unpinned invariant/constraint symbols."""
    sorts: dict[str, str] = {}
    if not candidates:
        return sorts

    bool_hints: set[str] = set()
    real_hints: set[str] = set()

    for act in actions:
        for var_name, raw_expr in act.updates.items():
            if var_name not in candidates:
                continue
            if isinstance(raw_expr, bool):
                bool_hints.add(var_name)
            elif isinstance(raw_expr, float):
                real_hints.add(var_name)

    for tree in trees:
        for node in ast.walk(tree):
            if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
                if isinstance(node.operand, ast.Name) and node.operand.id in candidates:
                    bool_hints.add(node.operand.id)
            elif isinstance(node, ast.BoolOp):
                for v in node.values:
                    if isinstance(v, ast.Name) and v.id in candidates:
                        bool_hints.add(v.id)
            elif isinstance(node, ast.IfExp):
                if isinstance(node.test, ast.Name) and node.test.id in candidates:
                    bool_hints.add(node.test.id)
            elif isinstance(node, ast.Compare):
                all_terms = [node.left, *node.comparators]
                has_bool_lit = any(
                    (isinstance(t, ast.Constant) and isinstance(t.value, bool))
                    or (isinstance(t, ast.Name) and t.id in {"True", "False"})
                    for t in all_terms
                )
                has_float_lit = any(
                    isinstance(t, ast.Constant) and isinstance(t.value, float)
                    for t in all_terms
                )
                for t in all_terms:
                    if isinstance(t, ast.Name) and t.id in candidates:
                        if has_bool_lit:
                            bool_hints.add(t.id)
                        elif has_float_lit:
                            real_hints.add(t.id)
            elif isinstance(node, ast.BinOp):
                is_real_op = isinstance(node.op, ast.Div) or any(
                    isinstance(side, ast.Constant) and isinstance(side.value, float)
                    for side in (node.left, node.right)
                )
                if is_real_op:
                    for side in (node.left, node.right):
                        if isinstance(side, ast.Name) and side.id in candidates:
                            real_hints.add(side.id)

    for sym in sorted(candidates):
        if sym in bool_hints and sym not in real_hints:
            sorts[sym] = "bool"
        elif sym in real_hints:
            sorts[sym] = "real"
        else:
            sorts[sym] = "int"
    return sorts


def _to_z3_bool(expr: Any, z3_mod: Any) -> Any:
    if z3_mod.is_bool(expr):
        return expr
    if z3_mod.is_arith(expr):
        return expr != 0
    raise _UnsupportedZ3AstError("Expression cannot be coerced to Z3 Bool.")


def _to_z3_arith(expr: Any, z3_mod: Any) -> Any:
    if z3_mod.is_bool(expr):
        return z3_mod.If(expr, 1, 0)
    if z3_mod.is_arith(expr):
        return expr
    raise _UnsupportedZ3AstError("Expression cannot be coerced to Z3 Arith.")


def _to_z3_real(expr: Any, z3_mod: Any) -> Any:
    arith = _to_z3_arith(expr, z3_mod)
    if z3_mod.is_real(arith):
        return arith
    if z3_mod.is_int(arith):
        return z3_mod.ToReal(arith)
    raise _UnsupportedZ3AstError("Expression cannot be coerced to Z3 Real.")


def _to_z3_int(expr: Any, z3_mod: Any) -> Any:
    arith = _to_z3_arith(expr, z3_mod)
    if z3_mod.is_int(arith):
        return arith
    if z3_mod.is_real(arith):
        return z3_mod.ToInt(arith)
    raise _UnsupportedZ3AstError("Expression cannot be coerced to Z3 Int.")


def _coerce_z3_pair(left: Any, right: Any, z3_mod: Any) -> tuple[Any, Any]:
    la = _to_z3_arith(left, z3_mod)
    ra = _to_z3_arith(right, z3_mod)
    if z3_mod.is_real(la) and z3_mod.is_int(ra):
        ra = z3_mod.ToReal(ra)
    elif z3_mod.is_int(la) and z3_mod.is_real(ra):
        la = z3_mod.ToReal(la)
    return la, ra


def _z3_equal(left: Any, right: Any, z3_mod: Any) -> Any:
    if z3_mod.is_bool(left) and z3_mod.is_bool(right):
        return left == right
    la, ra = _coerce_z3_pair(left, right, z3_mod)
    return la == ra


def _ast_to_z3(node: ast.AST, env: Mapping[str, Any], z3_mod: Any) -> Any:
    """Translate a restricted Triad Python AST node into a Z3 expression."""
    if isinstance(node, ast.Expression):
        return _ast_to_z3(node.body, env, z3_mod)

    if isinstance(node, ast.Constant):
        val = node.value
        if isinstance(val, bool):
            return z3_mod.BoolVal(val)
        if isinstance(val, int):
            return z3_mod.IntVal(val)
        if isinstance(val, float):
            return z3_mod.RealVal(val)
        raise _UnsupportedZ3AstError(f"Unsupported constant type in Z3 AST: {type(val).__name__}")

    if isinstance(node, ast.Name):
        ident = node.id
        if ident == "True":
            return z3_mod.BoolVal(True)
        if ident == "False":
            return z3_mod.BoolVal(False)
        if ident == "None":
            raise _UnsupportedZ3AstError("None literal is unsupported in Z3 SMT translation.")
        if ident not in env:
            raise _UnsupportedZ3AstError(f"Unknown identifier {ident!r} in Z3 AST.")
        bound = env[ident]
        if isinstance(bound, z3_mod.ExprRef):
            return bound
        if isinstance(bound, bool):
            return z3_mod.BoolVal(bound)
        if isinstance(bound, int):
            return z3_mod.IntVal(bound)
        if isinstance(bound, float):
            return z3_mod.RealVal(bound)
        raise _UnsupportedZ3AstError(
            f"Identifier {ident!r} has unsupported value type {type(bound).__name__} for Z3."
        )

    if isinstance(node, ast.UnaryOp):
        operand = _ast_to_z3(node.operand, env, z3_mod)
        if isinstance(node.op, ast.Not):
            return z3_mod.Not(_to_z3_bool(operand, z3_mod))
        if isinstance(node.op, ast.UAdd):
            return _to_z3_arith(operand, z3_mod)
        if isinstance(node.op, ast.USub):
            return -_to_z3_arith(operand, z3_mod)
        raise _UnsupportedZ3AstError(f"Unsupported unary operator in Z3 AST: {type(node.op).__name__}")

    if isinstance(node, ast.BoolOp):
        vals = [_to_z3_bool(_ast_to_z3(v, env, z3_mod), z3_mod) for v in node.values]
        if isinstance(node.op, ast.And):
            return z3_mod.And(*vals)
        if isinstance(node.op, ast.Or):
            return z3_mod.Or(*vals)
        raise _UnsupportedZ3AstError(f"Unsupported boolean operator in Z3 AST: {type(node.op).__name__}")

    if isinstance(node, ast.BinOp):
        left_raw = _ast_to_z3(node.left, env, z3_mod)
        right_raw = _ast_to_z3(node.right, env, z3_mod)
        left, right = _coerce_z3_pair(left_raw, right_raw, z3_mod)
        op = node.op
        if isinstance(op, ast.Add):
            return left + right
        if isinstance(op, ast.Sub):
            return left - right
        if isinstance(op, ast.Mult):
            return left * right
        if isinstance(op, ast.Div):
            return _to_z3_real(left, z3_mod) / _to_z3_real(right, z3_mod)
        if isinstance(op, ast.FloorDiv):
            if z3_mod.is_int(left) and z3_mod.is_int(right):
                return left / right
            raise _UnsupportedZ3AstError("FloorDiv on Real is unsupported in Z3 AST.")
        if isinstance(op, ast.Mod):
            if z3_mod.is_int(left) and z3_mod.is_int(right):
                return left % right
            raise _UnsupportedZ3AstError("Modulo on Real is unsupported in Z3 AST.")
        if isinstance(op, ast.Pow):
            if (
                isinstance(node.right, ast.Constant)
                and isinstance(node.right.value, int)
                and not isinstance(node.right.value, bool)
                and 0 <= node.right.value <= 16
            ):
                return left**node.right.value
            raise _UnsupportedZ3AstError("Unsupported exponent in Z3 AST.")
        raise _UnsupportedZ3AstError(f"Unsupported binary operator in Z3 AST: {type(op).__name__}")

    if isinstance(node, ast.Compare):
        left_val = _ast_to_z3(node.left, env, z3_mod)
        clauses: list[Any] = []
        for cmp_op, comparator in zip(node.ops, node.comparators, strict=True):
            if isinstance(cmp_op, (ast.In, ast.NotIn)):
                if not isinstance(comparator, (ast.Tuple, ast.List, ast.Set)):
                    raise _UnsupportedZ3AstError("Membership target must be a literal sequence in Z3 AST.")
                elts = [_ast_to_z3(elt, env, z3_mod) for elt in comparator.elts]
                if not elts:
                    clause = z3_mod.BoolVal(isinstance(cmp_op, ast.NotIn))
                else:
                    eq_disj = z3_mod.Or(*[_z3_equal(left_val, e, z3_mod) for e in elts])
                    clause = eq_disj if isinstance(cmp_op, ast.In) else z3_mod.Not(eq_disj)
                clauses.append(clause)
                continue

            right_val = _ast_to_z3(comparator, env, z3_mod)
            if isinstance(cmp_op, (ast.Eq, ast.Is)):
                clauses.append(_z3_equal(left_val, right_val, z3_mod))
            elif isinstance(cmp_op, (ast.NotEq, ast.IsNot)):
                clauses.append(z3_mod.Not(_z3_equal(left_val, right_val, z3_mod)))
            elif isinstance(cmp_op, ast.Lt):
                la, ra = _coerce_z3_pair(left_val, right_val, z3_mod)
                clauses.append(la < ra)
            elif isinstance(cmp_op, ast.LtE):
                la, ra = _coerce_z3_pair(left_val, right_val, z3_mod)
                clauses.append(la <= ra)
            elif isinstance(cmp_op, ast.Gt):
                la, ra = _coerce_z3_pair(left_val, right_val, z3_mod)
                clauses.append(la > ra)
            elif isinstance(cmp_op, ast.GtE):
                la, ra = _coerce_z3_pair(left_val, right_val, z3_mod)
                clauses.append(la >= ra)
            else:
                raise _UnsupportedZ3AstError(f"Unsupported comparison in Z3 AST: {type(cmp_op).__name__}")
            left_val = right_val
        return clauses[0] if len(clauses) == 1 else z3_mod.And(*clauses)

    if isinstance(node, ast.IfExp):
        cond = _to_z3_bool(_ast_to_z3(node.test, env, z3_mod), z3_mod)
        body = _ast_to_z3(node.body, env, z3_mod)
        orelse = _ast_to_z3(node.orelse, env, z3_mod)
        if z3_mod.is_bool(body) and z3_mod.is_bool(orelse):
            return z3_mod.If(cond, body, orelse)
        b_arith, o_arith = _coerce_z3_pair(body, orelse, z3_mod)
        return z3_mod.If(cond, b_arith, o_arith)

    if isinstance(node, ast.Call):
        if any(isinstance(arg, ast.Starred) for arg in node.args) or node.keywords:
            raise _UnsupportedZ3AstError("Starred or keyword args are unsupported in Z3 AST.")
        if not isinstance(node.func, ast.Name) or node.func.id not in _SAFE_Z3_CALLABLES:
            raise _UnsupportedZ3AstError("Non-whitelisted function call in Z3 AST.")
        fn_name = node.func.id
        args = [_ast_to_z3(a, env, z3_mod) for a in node.args]
        if fn_name == "abs" and len(args) == 1:
            x = _to_z3_arith(args[0], z3_mod)
            return z3_mod.If(x >= 0, x, -x)
        if fn_name == "min" and len(args) >= 1:
            acc = _to_z3_arith(args[0], z3_mod)
            for item in args[1:]:
                acc_a, item_a = _coerce_z3_pair(acc, item, z3_mod)
                acc = z3_mod.If(acc_a <= item_a, acc_a, item_a)
            return acc
        if fn_name == "max" and len(args) >= 1:
            acc = _to_z3_arith(args[0], z3_mod)
            for item in args[1:]:
                acc_a, item_a = _coerce_z3_pair(acc, item, z3_mod)
                acc = z3_mod.If(acc_a >= item_a, acc_a, item_a)
            return acc
        if fn_name == "bool" and len(args) == 1:
            return _to_z3_bool(args[0], z3_mod)
        if fn_name == "int" and len(args) == 1:
            return _to_z3_int(args[0], z3_mod)
        if fn_name == "float" and len(args) == 1:
            return _to_z3_real(args[0], z3_mod)
        raise _UnsupportedZ3AstError(f"Unsupported call arity for {fn_name!r} in Z3 AST.")

    raise _UnsupportedZ3AstError(f"Unsupported AST node {type(node).__name__} in Z3 SMT translation.")


def _extract_z3_scalar(
    z3_expr: Any,
    model: Any,
    z3_mod: Any,
    *,
    target_sort: str | None = None,
) -> Any:
    raw = model.eval(z3_expr, model_completion=True)
    if z3_mod.is_bool(raw) or target_sort == "bool":
        return bool(z3_mod.is_true(raw))
    if z3_mod.is_int(raw):
        return int(raw.as_long())
    if z3_mod.is_real(raw):
        if hasattr(raw, "as_fraction"):
            frac = raw.as_fraction()
            if target_sort == "int" and frac.denominator == 1:
                return int(frac.numerator)
            return float(frac)
        if hasattr(raw, "approx"):
            return float(raw.approx(10).as_fraction())
        return float(str(raw))
    return int(raw.as_long())


def _build_s0_failure_result(
    spec: TriadSpec,
    violated_inv: str,
    failure_reason: str,
    t0: float,
    *,
    extra_trace_meta: dict[str, Any] | None = None,
    extra_graph_meta: dict[str, Any] | None = None,
    safety_passed: bool = False,
    non_vacuity_passed: bool = True,
    liveness_passed: bool = True,
    states_explored: int = 1,
) -> TriadCheckResult:
    init_state = copy.deepcopy(spec.initial_state)
    trace_entry: dict[str, Any] = {
        "step": 0,
        "action": "Init",
        "state_id": "s0",
        "state": init_state,
        "violated_invariant": violated_inv,
    }
    if extra_trace_meta:
        trace_entry.update(extra_trace_meta)
    state_graph: dict[str, Any] = {
        "nodes": [
            {
                "id": "s0",
                "label": f"s0: {init_state}",
                "state": copy.deepcopy(init_state),
                "is_initial": True,
                "is_terminal": False,
                "is_failing": True,
            }
        ],
        "edges": [],
        "initial": "s0",
        "terminal": [],
        "failing": ["s0"],
        "counterexample_edges": [],
        "counterexample_nodes": ["s0"],
    }
    if extra_graph_meta:
        state_graph.update(extra_graph_meta)
    return TriadCheckResult(
        spec_id=spec.spec_id,
        safety_passed=safety_passed,
        non_vacuity_passed=non_vacuity_passed,
        liveness_passed=liveness_passed,
        states_explored=states_explored,
        latency_ms=(time.perf_counter() - t0) * 1000.0,
        counterexample_trace=[trace_entry],
        failure_reason=failure_reason,
        state_graph=state_graph,
    )


class Z3SolverAdapter:
    """Synchronous Tier-1 symbolic Z3 SMT solver (< 50 ms budget) with boundary-sweep fallback."""

    backend: SolverBackend = SolverBackend.Z3

    def __init__(self) -> None:
        self.last_backend: SolverBackend = SolverBackend.Z3
        _import_z3()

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
        """Verify arithmetic/guard safety and Triad properties using real `z3.Solver()` SMT solving."""
        t0 = time.perf_counter()
        spec = parse_triad_spec(spec_input)
        val_errors = validate_triad_spec(spec)
        if val_errors:
            self.last_backend = SolverBackend.PYTHON_BFS
            return run_triad_bfs(spec, max_states=1, timeout_ms=timeout_ms)

        z3_mod = _import_z3()
        if z3_mod is None:
            self.last_backend = SolverBackend.PYTHON_BFS
            return self._sweep_check(spec, max_states=max_states, timeout_ms=timeout_ms, t0=t0)

        try:
            res = self._z3_smt_check(spec, z3_mod, max_states=max_states, timeout_ms=timeout_ms, t0=t0)
            self.last_backend = SolverBackend.Z3
            return res
        except (_UnsupportedZ3AstError, z3_mod.Z3Exception):
            self.last_backend = SolverBackend.PYTHON_BFS
            return self._sweep_check(spec, max_states=max_states, timeout_ms=timeout_ms, t0=t0)

    def _remaining_ms(self, t0: float, timeout_ms: float) -> int:
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return max(1, int(timeout_ms - elapsed_ms))

    def _solve_constraints(
        self,
        z3_mod: Any,
        constraints: Iterable[Any],
        timeout_ms_int: int,
        *,
        solver: Any | None = None,
    ) -> tuple[Any, Any | None, str | None]:
        use_push = (
            solver is not None
            and hasattr(solver, "push")
            and hasattr(solver, "pop")
        )
        active_solver: Any = solver if use_push and solver is not None else z3_mod.Solver()
        active_solver.set("timeout", max(1, int(timeout_ms_int)))
        if use_push:
            active_solver.push()
        try:
            for item in constraints:
                active_solver.add(item)
            status = active_solver.check()
            if status == z3_mod.sat:
                return status, active_solver.model(), None
            if status == z3_mod.unknown:
                reason = "unknown"
                if hasattr(active_solver, "reason_unknown"):
                    try:
                        reason = str(active_solver.reason_unknown() or "unknown")
                    except Exception:  # noqa: BLE001
                        reason = "unknown"
                return status, None, reason
            return status, None, None
        finally:
            if use_push:
                active_solver.pop()

    def _fail_closed_unknown(
        self,
        spec: TriadSpec,
        context: str,
        reason_unknown: str,
        timeout_ms: float,
        t0: float,
    ) -> TriadCheckResult:
        msg = (
            f"Z3 solver returned unknown (reason={reason_unknown!r}, timeout_ms={timeout_ms:.1f}) "
            f"during {context}; failing closed as unsafe."
        )
        return _build_s0_failure_result(
            spec,
            context,
            msg,
            t0,
            safety_passed=False,
            non_vacuity_passed=True,
            liveness_passed=True,
            states_explored=1,
            extra_trace_meta={
                "solver_status": "unknown",
                "reason_unknown": reason_unknown,
            },
            extra_graph_meta={
                "solver_status": "unknown",
                "reason_unknown": reason_unknown,
                "timeout_ms": timeout_ms,
            },
        )

    def _extract_state_from_model(
        self,
        spec: TriadSpec,
        model: Any,
        env: Mapping[str, Any],
        symbolic_sorts: Mapping[str, str],
        z3_mod: Any,
        *,
        prefer_initial_if_unconstrained: bool = False,
    ) -> dict[str, Any]:
        out = copy.deepcopy(spec.initial_state)
        for var_name, expr in env.items():
            if var_name in spec.constants and var_name not in spec.initial_state and var_name not in symbolic_sorts:
                continue
            if not isinstance(expr, z3_mod.ExprRef):
                out[var_name] = copy.deepcopy(expr)
                continue
            is_uninterp_var = (
                z3_mod.is_const(expr)
                and expr.decl().kind() == z3_mod.Z3_OP_UNINTERPRETED
            )
            if (
                prefer_initial_if_unconstrained
                and is_uninterp_var
                and var_name in spec.initial_state
                and model.get_interp(expr) is None
            ):
                init_val = spec.initial_state[var_name]
                bounds = spec.variable_bounds.get(var_name)
                if bounds is None or (
                    isinstance(init_val, (int, float))
                    and not isinstance(init_val, bool)
                    and bounds[0] <= init_val <= bounds[1]
                ):
                    out[var_name] = copy.deepcopy(init_val)
                    continue
            out[var_name] = _extract_z3_scalar(
                expr,
                model,
                z3_mod,
                target_sort=symbolic_sorts.get(var_name),
            )
        return out

    def _z3_smt_check(
        self,
        spec: TriadSpec,
        z3_mod: Any,
        *,
        max_states: int,
        timeout_ms: float,
        t0: float,
    ) -> TriadCheckResult:
        mutated_vars: set[str] = {var for act in spec.actions for var in act.updates}
        bounded_vars: set[str] = set(spec.variable_bounds.keys())

        pinned_constants: dict[str, Any] = {}
        symbolic_sorts: dict[str, str] = {}

        for k, v in spec.constants.items():
            if k not in spec.initial_state and k not in mutated_vars and k not in bounded_vars:
                pinned_constants[k] = v

        for k, v in spec.initial_state.items():
            # CRITICAL VARIABLE PINNING INVARIANT:
            # Variables in initial_state that are never mutated and not in variable_bounds stay constant.
            if k not in mutated_vars and k not in bounded_vars:
                pinned_constants[k] = v
            elif k in spec.variable_bounds:
                lo, hi = spec.variable_bounds[k]
                if (
                    isinstance(lo, bool)
                    or isinstance(hi, bool)
                    or not isinstance(lo, (int, float))
                    or not isinstance(hi, (int, float))
                ):
                    raise _UnsupportedZ3AstError(f"Unsupported bounds for {k!r}.")
                if isinstance(lo, float) or isinstance(hi, float) or (isinstance(v, float) and not isinstance(v, bool)):
                    symbolic_sorts[k] = "real"
                else:
                    symbolic_sorts[k] = "int"
            elif isinstance(v, bool):
                symbolic_sorts[k] = "bool"
            elif isinstance(v, int):
                symbolic_sorts[k] = "int"
            elif isinstance(v, float):
                symbolic_sorts[k] = "real"
            else:
                raise _UnsupportedZ3AstError(f"State variable {k!r} has non-SMT type {type(v).__name__}.")

        for k, (lo, hi) in spec.variable_bounds.items():
            if k not in symbolic_sorts:
                if (
                    isinstance(lo, bool)
                    or isinstance(hi, bool)
                    or not isinstance(lo, (int, float))
                    or not isinstance(hi, (int, float))
                ):
                    raise _UnsupportedZ3AstError(f"Unsupported bounds for {k!r}.")
                symbolic_sorts[k] = "real" if (isinstance(lo, float) or isinstance(hi, float)) else "int"

        # Parse all spec ASTs upfront so any unsupported syntax/construct triggers clean fallback.
        arith_asts = [(expr, _parse_triad_ast(expr)) for expr in spec.arithmetic_constraints]
        safety_asts = [(expr, _parse_triad_ast(expr)) for expr in spec.safety_invariants]
        canary_asts = [(expr, _parse_triad_ast(expr)) for expr in spec.canary_predicates]
        liveness_asts = [(expr, _parse_triad_ast(expr)) for expr in spec.liveness_predicates]

        action_asts: list[tuple[TriadAction, ast.Expression, dict[str, tuple[str, Any]]]] = []
        all_formula_asts: list[ast.Expression] = [
            *(t for _, t in arith_asts),
            *(t for _, t in safety_asts),
            *(t for _, t in canary_asts),
            *(t for _, t in liveness_asts),
        ]
        referenced_symbols: set[str] = set()
        for tree in all_formula_asts:
            referenced_symbols.update(_collect_ast_symbols(tree))

        for act in spec.actions:
            guard_ast = _parse_triad_ast(act.guard)
            all_formula_asts.append(guard_ast)
            choice_names = set(act.choices.keys())
            referenced_symbols.update(_collect_ast_symbols(guard_ast) - choice_names)
            parsed_updates: dict[str, tuple[str, Any]] = {}
            for u_var, raw_u in act.updates.items():
                if isinstance(raw_u, str):
                    u_ast = _parse_triad_ast(raw_u)
                    all_formula_asts.append(u_ast)
                    u_syms = _collect_ast_symbols(u_ast) - choice_names
                    for u_sym in u_syms:
                        if (
                            u_sym not in pinned_constants
                            and u_sym not in symbolic_sorts
                            and u_sym not in mutated_vars
                            and u_sym not in bounded_vars
                        ):
                            raise _UnsupportedZ3AstError(
                                f"Update symbol {u_sym!r} is undeclared (possible unquoted literal)."
                            )
                    referenced_symbols.update(u_syms)
                    parsed_updates[u_var] = ("ast", u_ast)
                elif isinstance(raw_u, (bool, int, float)):
                    parsed_updates[u_var] = ("const", raw_u)
                else:
                    raise _UnsupportedZ3AstError(
                        f"Update value for {u_var!r} has unsupported type {type(raw_u).__name__}."
                    )
            action_asts.append((act, guard_ast, parsed_updates))

        # Any invariant/constraint/guard-referenced symbol not pinned as a constant becomes symbolic.
        extra_symbolic = (referenced_symbols | mutated_vars) - set(pinned_constants) - set(symbolic_sorts)
        symbolic_sorts.update(_infer_symbol_sorts(all_formula_asts, extra_symbolic, spec.actions))

        # Build Z3 symbols & bounds constraints
        z3_vars: dict[str, Any] = {}
        for var_name, sort in symbolic_sorts.items():
            if sort == "bool":
                z3_vars[var_name] = z3_mod.Bool(var_name)
            elif sort == "real":
                z3_vars[var_name] = z3_mod.Real(var_name)
            else:
                z3_vars[var_name] = z3_mod.Int(var_name)

        pre_env: dict[str, Any] = {**pinned_constants, **z3_vars}
        bounds_constraints: list[Any] = []
        for var_name, (lo, hi) in spec.variable_bounds.items():
            sym = z3_vars[var_name]
            bounds_constraints.append(sym >= lo)
            bounds_constraints.append(sym <= hi)

        # Translate formulas in pre-state environment
        arith_z3 = [(expr, _to_z3_bool(_ast_to_z3(tree, pre_env, z3_mod), z3_mod)) for expr, tree in arith_asts]
        safety_z3 = [(expr, _to_z3_bool(_ast_to_z3(tree, pre_env, z3_mod), z3_mod)) for expr, tree in safety_asts]
        canary_z3 = [(expr, _to_z3_bool(_ast_to_z3(tree, pre_env, z3_mod), z3_mod)) for expr, tree in canary_asts]
        liveness_z3 = [(expr, _to_z3_bool(_ast_to_z3(tree, pre_env, z3_mod), z3_mod)) for expr, tree in liveness_asts]

        arith_conj = [c for _, c in arith_z3]
        safety_conj = [s for _, s in safety_z3]
        liveness_conj = [lv for _, lv in liveness_z3]

        # 0. Check initial_state directly when all referenced symbols are present in initial_state/constants
        init_scope = {**spec.constants, **spec.initial_state}
        if referenced_symbols.issubset(init_scope.keys()):
            for c_expr in spec.arithmetic_constraints:
                if not bool(eval_triad_expr(c_expr, spec.initial_state, constants=spec.constants)):
                    return _build_s0_failure_result(
                        spec,
                        c_expr,
                        f"Initial state {spec.initial_state} violates arithmetic constraint {c_expr!r}.",
                        t0,
                    )
            for s_inv in spec.safety_invariants:
                if not bool(eval_triad_expr(s_inv, spec.initial_state, constants=spec.constants)):
                    return _build_s0_failure_result(
                        spec,
                        s_inv,
                        f"Initial state {spec.initial_state} violates safety invariant {s_inv!r}.",
                        t0,
                    )

        shared_solver = z3_mod.Solver()
        can_reuse_solver = hasattr(shared_solver, "push") and hasattr(shared_solver, "pop")
        if can_reuse_solver:
            for b_cons in bounds_constraints:
                shared_solver.add(b_cons)

        # 1. Verify explicit arithmetic constraints hold across the entire bounded symbolic domain
        for c_expr, c_pred in arith_z3:
            c_args = [z3_mod.Not(c_pred)] if can_reuse_solver else [*bounds_constraints, z3_mod.Not(c_pred)]
            status, model, reason_unk = self._solve_constraints(
                z3_mod,
                c_args,
                self._remaining_ms(t0, timeout_ms),
                solver=shared_solver if can_reuse_solver else None,
            )
            if status == z3_mod.unknown:
                return self._fail_closed_unknown(spec, f"arithmetic_constraint:{c_expr}", reason_unk or "unknown", timeout_ms, t0)
            if status == z3_mod.sat:
                cand_state = self._extract_state_from_model(
                    spec, model, pre_env, symbolic_sorts, z3_mod, prefer_initial_if_unconstrained=True
                )
                return _build_two_step_boundary_result(
                    spec,
                    spec.initial_state,
                    cand_state,
                    "arithmetic_constraint",
                    c_expr,
                    1,
                    t0,
                )

        if can_reuse_solver:
            for a_cons in arith_conj:
                shared_solver.add(a_cons)

        # 2. If there are no state-machine actions, verify safety invariants directly over domain + arithmetic_constraints
        if not action_asts:
            for s_inv, s_pred in safety_z3:
                s_args = [z3_mod.Not(s_pred)] if can_reuse_solver else [*bounds_constraints, *arith_conj, z3_mod.Not(s_pred)]
                status, model, reason_unk = self._solve_constraints(
                    z3_mod,
                    s_args,
                    self._remaining_ms(t0, timeout_ms),
                    solver=shared_solver if can_reuse_solver else None,
                )
                if status == z3_mod.unknown:
                    return self._fail_closed_unknown(spec, f"safety_invariant:{s_inv}", reason_unk or "unknown", timeout_ms, t0)
                if status == z3_mod.sat:
                    cand_state = self._extract_state_from_model(
                        spec, model, pre_env, symbolic_sorts, z3_mod, prefer_initial_if_unconstrained=True
                    )
                    return _build_two_step_boundary_result(
                        spec,
                        spec.initial_state,
                        cand_state,
                        "safety_invariant",
                        s_inv,
                        1,
                        t0,
                    )

        if can_reuse_solver:
            for s_cons in safety_conj:
                shared_solver.add(s_cons)

        # 3. Inductive transition safety check across all actions
        action_guards_z3: list[Any] = []
        for act_idx, (act, guard_ast, parsed_updates) in enumerate(action_asts, start=1):
            choice_env: dict[str, Any] = dict(pre_env)
            choice_constraints: list[Any] = []
            choice_syms: dict[str, tuple[Any, str]] = {}

            for c_var, domain in act.choices.items():
                if not domain:
                    choice_constraints.append(z3_mod.BoolVal(False))
                    continue
                if all(isinstance(v, bool) for v in domain):
                    c_sym = z3_mod.Bool(f"__choice_{act.name}_{c_var}")
                    choice_syms[c_var] = (c_sym, "bool")
                    choice_constraints.append(z3_mod.Or(*[c_sym == z3_mod.BoolVal(v) for v in domain]))
                elif all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in domain):
                    is_real_dom = any(isinstance(v, float) for v in domain)
                    c_sym = (
                        z3_mod.Real(f"__choice_{act.name}_{c_var}")
                        if is_real_dom
                        else z3_mod.Int(f"__choice_{act.name}_{c_var}")
                    )
                    choice_syms[c_var] = (c_sym, "real" if is_real_dom else "int")
                    choice_constraints.append(z3_mod.Or(*[c_sym == v for v in domain]))
                else:
                    raise _UnsupportedZ3AstError(f"Unsupported choice domain for {c_var!r} in {act.name!r}.")
                choice_env[c_var] = c_sym

            guard_pred = _to_z3_bool(_ast_to_z3(guard_ast, choice_env, z3_mod), z3_mod)
            action_guards_z3.append((act, guard_pred, choice_constraints))

            post_env: dict[str, Any] = dict(pre_env)
            for u_var, (kind, payload) in parsed_updates.items():
                if kind == "ast":
                    post_env[u_var] = _ast_to_z3(payload, choice_env, z3_mod)
                elif isinstance(payload, bool):
                    post_env[u_var] = z3_mod.BoolVal(payload)
                elif isinstance(payload, int):
                    post_env[u_var] = z3_mod.IntVal(payload)
                else:
                    post_env[u_var] = z3_mod.RealVal(payload)

            post_safety_preds = [
                _to_z3_bool(_ast_to_z3(tree, post_env, z3_mod), z3_mod)
                for _, tree in safety_asts
            ]
            neg_post_safety = (
                z3_mod.Not(post_safety_preds[0])
                if len(post_safety_preds) == 1
                else z3_mod.Not(z3_mod.And(*post_safety_preds))
            )

            ind_args = (
                [*choice_constraints, guard_pred, neg_post_safety]
                if can_reuse_solver
                else [
                    *bounds_constraints,
                    *arith_conj,
                    *safety_conj,
                    *choice_constraints,
                    guard_pred,
                    neg_post_safety,
                ]
            )
            status, model, reason_unk = self._solve_constraints(
                z3_mod,
                ind_args,
                self._remaining_ms(t0, timeout_ms),
                solver=shared_solver if can_reuse_solver else None,
            )
            if status == z3_mod.unknown:
                return self._fail_closed_unknown(spec, f"action:{act.name}", reason_unk or "unknown", timeout_ms, t0)
            if status == z3_mod.sat:
                if model is None:
                    raise _UnsupportedZ3AstError("Z3 returned sat without a concrete model.")
                pre_state = self._extract_state_from_model(
                    spec, model, pre_env, symbolic_sorts, z3_mod, prefer_initial_if_unconstrained=True
                )
                post_state = self._extract_state_from_model(
                    spec, model, post_env, symbolic_sorts, z3_mod, prefer_initial_if_unconstrained=True
                )
                violated_inv = spec.safety_invariants[0]
                for (s_inv, _), p_pred in zip(safety_asts, post_safety_preds, strict=True):
                    if z3_mod.is_false(model.eval(p_pred, model_completion=True)):
                        violated_inv = s_inv
                        break
                act_label = act.name
                if choice_syms:
                    rendered_choices = ", ".join(
                        f"{cv}={_extract_z3_scalar(cs, model, z3_mod, target_sort=ct)!r}"
                        for cv, (cs, ct) in choice_syms.items()
                    )
                    act_label = f"{act.name}({rendered_choices})"
                return _build_two_step_boundary_result(
                    spec,
                    pre_state,
                    post_state,
                    act_label,
                    violated_inv,
                    act_idx,
                    t0,
                )

        # 4. Safety is UNSAT (proven across symbolic domain). Verify Non-Vacuity & Liveness.
        dom_args = [] if can_reuse_solver else [*bounds_constraints, *arith_conj, *safety_conj]
        dom_status, _, dom_unk = self._solve_constraints(
            z3_mod,
            dom_args,
            self._remaining_ms(t0, timeout_ms),
            solver=shared_solver if can_reuse_solver else None,
        )
        if dom_status == z3_mod.unknown:
            return self._fail_closed_unknown(spec, "domain_satisfiability", dom_unk or "unknown", timeout_ms, t0)
        if dom_status == z3_mod.unsat:
            return _build_s0_failure_result(
                spec,
                "domain_satisfiability",
                "Constraint domain (variable_bounds / arithmetic_constraints / safety_invariants) is unsatisfiable (vacuous).",
                t0,
                safety_passed=True,
                non_vacuity_passed=False,
                liveness_passed=False,
                states_explored=1,
            )

        if action_guards_z3:
            any_guard_sat = False
            for act, g_pred, c_cons in action_guards_z3:
                g_args = (
                    [*c_cons, g_pred]
                    if can_reuse_solver
                    else [*bounds_constraints, *arith_conj, *safety_conj, *c_cons, g_pred]
                )
                g_status, _, g_unk = self._solve_constraints(
                    z3_mod,
                    g_args,
                    self._remaining_ms(t0, timeout_ms),
                    solver=shared_solver if can_reuse_solver else None,
                )
                if g_status == z3_mod.unknown:
                    return self._fail_closed_unknown(spec, f"guard_sat:{act.name}", g_unk or "unknown", timeout_ms, t0)
                if g_status == z3_mod.sat:
                    any_guard_sat = True
                    break
            if not any_guard_sat:
                return _build_s0_failure_result(
                    spec,
                    "non_vacuity_guards",
                    "Non-vacuity failed: no action guard is satisfiable under safety/bounds constraints.",
                    t0,
                    safety_passed=True,
                    non_vacuity_passed=False,
                    liveness_passed=False,
                    states_explored=1,
                )

        # Symbolic canary satisfiability
        for c_expr, c_pred in canary_z3:
            is_negated = c_expr.strip().lower().startswith(_Z3_NEGATED_PREFIX_RE)
            target_pred = z3_mod.Not(c_pred) if is_negated else c_pred
            c_args = [target_pred] if can_reuse_solver else [*bounds_constraints, *arith_conj, *safety_conj, target_pred]
            c_status, _, c_unk = self._solve_constraints(
                z3_mod,
                c_args,
                self._remaining_ms(t0, timeout_ms),
                solver=shared_solver if can_reuse_solver else None,
            )
            if c_status == z3_mod.unknown:
                return self._fail_closed_unknown(spec, f"canary:{c_expr}", c_unk or "unknown", timeout_ms, t0)
            if c_status == z3_mod.unsat:
                return _build_s0_failure_result(
                    spec,
                    c_expr,
                    f"Non-vacuity canary {c_expr!r} is unsatisfiable under safety/bounds constraints.",
                    t0,
                    safety_passed=True,
                    non_vacuity_passed=False,
                    liveness_passed=True,
                    states_explored=1,
                )

        # Symbolic liveness satisfiability
        lv_args = liveness_conj if can_reuse_solver else [*bounds_constraints, *arith_conj, *safety_conj, *liveness_conj]
        lv_status, _, lv_unk = self._solve_constraints(
            z3_mod,
            lv_args,
            self._remaining_ms(t0, timeout_ms),
            solver=shared_solver if can_reuse_solver else None,
        )
        if lv_status == z3_mod.unknown:
            return self._fail_closed_unknown(spec, "liveness", lv_unk or "unknown", timeout_ms, t0)
        if lv_status == z3_mod.unsat:
            return _build_s0_failure_result(
                spec,
                " and ".join(spec.liveness_predicates),
                "Weak-fairness liveness predicate is unsatisfiable under safety/bounds constraints.",
                t0,
                safety_passed=True,
                non_vacuity_passed=True,
                liveness_passed=False,
                states_explored=1,
            )

        # Pure arithmetic-constraint spec without actions and incomplete initial_state
        if not spec.actions and not referenced_symbols.issubset(init_scope.keys()):
            init_state = copy.deepcopy(spec.initial_state)
            total_ms = (time.perf_counter() - t0) * 1000.0
            return TriadCheckResult(
                spec_id=spec.spec_id,
                safety_passed=True,
                non_vacuity_passed=True,
                liveness_passed=True,
                states_explored=1,
                latency_ms=total_ms,
                counterexample_trace=[],
                failure_reason=None,
                state_graph={
                    "nodes": [
                        {
                            "id": "s0",
                            "label": f"s0: {init_state}" if init_state else "s0: symbolic",
                            "state": init_state,
                            "is_initial": True,
                            "is_terminal": True,
                            "is_failing": False,
                        }
                    ],
                    "edges": [],
                    "initial": "s0",
                    "terminal": ["s0"],
                    "failing": [],
                    "counterexample_edges": [],
                    "counterexample_nodes": [],
                },
            )

        # Bounded BFS witness check from initial_state for concrete reachability & weak-fairness liveness
        bfs_cap = min(max_states, 32) if spec.actions else 1
        rem_ms = max(5.0, min(20.0, timeout_ms - (time.perf_counter() - t0) * 1000.0))
        bfs_res = run_triad_bfs(spec, max_states=bfs_cap, timeout_ms=rem_ms)

        # If BFS was truncated by bfs_cap while transitions WERE firing from s0, verify deadlock-freedom via Z3
        if (
            spec.actions
            and bfs_res.safety_passed
            and not bfs_res.all_passed
            and len(bfs_res.state_graph.get("edges", [])) > 0
            and bfs_res.states_explored >= bfs_cap
        ):
            # Check if any safe non-liveness state is deadlocked (no action enabled)
            no_action_enabled = [
                z3_mod.Not(g_pred)
                for act, g_pred, c_cons in action_guards_z3
                if not act.choices
            ]
            if len(no_action_enabled) == len(action_guards_z3):
                neg_live = (
                    z3_mod.Not(liveness_conj[0])
                    if len(liveness_conj) == 1
                    else z3_mod.Not(z3_mod.And(*liveness_conj))
                )
                dl_args = (
                    [neg_live, *no_action_enabled]
                    if can_reuse_solver
                    else [*bounds_constraints, *arith_conj, *safety_conj, neg_live, *no_action_enabled]
                )
                dl_status, _, dl_unk = self._solve_constraints(
                    z3_mod,
                    dl_args,
                    self._remaining_ms(t0, timeout_ms),
                    solver=shared_solver if can_reuse_solver else None,
                )
                if dl_status == z3_mod.unknown:
                    return self._fail_closed_unknown(spec, "deadlock_check", dl_unk or "unknown", timeout_ms, t0)
                if dl_status == z3_mod.unsat:
                    total_ms = (time.perf_counter() - t0) * 1000.0
                    return TriadCheckResult(
                        spec_id=spec.spec_id,
                        safety_passed=True,
                        non_vacuity_passed=True,
                        liveness_passed=True,
                        states_explored=bfs_res.states_explored,
                        latency_ms=total_ms,
                        counterexample_trace=[],
                        failure_reason=None,
                        state_graph=bfs_res.state_graph,
                    )

        total_ms = (time.perf_counter() - t0) * 1000.0
        return bfs_res.model_copy(update={"latency_ms": total_ms})

    def _sweep_check(
        self,
        spec: TriadSpec,
        *,
        max_states: int = 256,
        timeout_ms: float = 45.0,
        t0: float | None = None,
    ) -> TriadCheckResult:
        """Fallback boundary sweep `{T - 1, T, T + 1}` + BFS when Z3 is unavailable or AST is non-SMT."""
        start_t = time.perf_counter() if t0 is None else t0
        all_formulas = [
            *spec.safety_invariants,
            *spec.canary_predicates,
            *spec.liveness_predicates,
            *spec.arithmetic_constraints,
            *(act.guard for act in spec.actions),
        ]
        formula_nums = _extract_numeric_literals_from_formulas(all_formulas)

        # Determine target numeric variables to sweep at boundary points `{T - 1, T, T + 1}`
        mutated_vars = {var for act in spec.actions for var in act.updates}
        numeric_vars: list[str] = list(spec.variable_bounds.keys())
        if not numeric_vars:
            for k, v in spec.initial_state.items():
                if isinstance(v, (int, float)) and not isinstance(v, bool) and (k in mutated_vars or not spec.actions):
                    numeric_vars.append(k)

        if numeric_vars:
            var_candidates = [
                _build_boundary_candidates_for_var(v_name, spec, formula_nums)
                for v_name in numeric_vars[:5]
            ]
            active_vars = numeric_vars[:5]
            states_checked = 0

            for combo in itertools.product(*var_candidates):
                if (time.perf_counter() - start_t) * 1000.0 > timeout_ms:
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
                            start_t,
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
                                start_t,
                            )

        # Also run bounded BFS from initial_state to verify Non-Vacuity Canary & Weak-Fairness Liveness
        remaining_ms = max(5.0, timeout_ms - (time.perf_counter() - start_t) * 1000.0)
        bfs_res = run_triad_bfs(spec, max_states=max_states, timeout_ms=remaining_ms)
        total_ms = (time.perf_counter() - start_t) * 1000.0
        return bfs_res.model_copy(update={"latency_ms": total_ms})


_FIZZ_SAFE_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_FIZZ_STATES_COUNT_RE = re.compile(r"(?:Valid\s+States|States)\s*:\s*(\d+)", re.IGNORECASE)
_FIZZ_FAIL_LINE_RE = re.compile(
    r"(?:FAILED|Invariant\s+['\"]?[^'\"]+['\"]?\s+failed|Deadlock\s+detected|Assertion\s+failed|Error\s*:)",
    re.IGNORECASE,
)


def triad_spec_to_fizz(spec: TriadSpec, *, max_actions: int = 20) -> str:
    """Transpile a structured `TriadSpec` into native FizzBee Starlark `.fizz` source."""
    lines: list[str] = [
        "---",
        "options:",
        f"  max_actions: {max(1, int(max_actions))}",
        "  max_concurrent_actions: 1",
        "---",
        "",
    ]
    for const_name, const_val in sorted(spec.constants.items()):
        if _FIZZ_SAFE_IDENT_RE.match(const_name):
            lines.append(f"{const_name} = {const_val!r}")
    if spec.constants:
        lines.append("")

    for idx, inv in enumerate(spec.safety_invariants):
        norm_inv = normalize_triad_formula(inv)
        lines.extend(
            [
                f"always assertion Safety_{idx}:",
                f"  return ({norm_inv})",
                "",
            ]
        )

    lines.append("atomic action Init:")
    if spec.initial_state:
        for var_name, init_val in spec.initial_state.items():
            if _FIZZ_SAFE_IDENT_RE.match(var_name):
                lines.append(f"  {var_name} = {init_val!r}")
    else:
        lines.append("  pass")
    lines.append("")

    for act in spec.actions:
        act_ident = re.sub(r"[^A-Za-z0-9_]", "_", act.name).strip("_") or "Step"
        lines.append(f"atomic action {act_ident}:")
        guard_expr = normalize_triad_formula(act.guard or "True")
        has_guard = guard_expr not in ("True", "true", "")
        indent = "  "
        if has_guard:
            lines.append(f"  if not ({guard_expr}):")
            lines.append("    return")
        if act.updates:
            for target_var, upd_expr in act.updates.items():
                norm_upd = normalize_triad_formula(str(upd_expr))
                lines.append(f"{indent}{target_var} = {norm_upd}")
        else:
            lines.append(f"{indent}pass")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def _run_fizzbee_cli(
    cmd_prefix: list[str],
    fizz_source: str,
    spec: TriadSpec,
    *,
    timeout_ms: float,
    t0: float,
) -> TriadCheckResult | None:
    """Invoke external `fizz`/`fizzbee` CLI on `.fizz` source and parse pass/fail output."""
    timeout_s = max(0.25, float(timeout_ms) / 1000.0)
    with tempfile.TemporaryDirectory(prefix="quadgate-fizzbee-") as tmp_dir:
        tmp_path = Path(tmp_dir)
        spec_file = tmp_path / "Model.fizz"
        spec_file.write_text(fizz_source, encoding="utf-8")

        base_exe = cmd_prefix[0]
        full_cmd = [*cmd_prefix, str(spec_file)]
        if sys.platform.startswith("win") and base_exe.lower().endswith((".cmd", ".bat")):
            full_cmd = ["cmd.exe", "/c", *full_cmd]

        try:
            proc = subprocess.run(
                full_cmd,
                cwd=str(tmp_path),
                capture_output=True,
                text=True,
                timeout=timeout_s,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None

        combined = "\n".join(
            part for part in (proc.stdout or "", proc.stderr or "") if part.strip()
        ).strip()
        # Upstream fizzbee exits 0 even when model checking fails; stdout marker is canonical.
        passed_marker = "PASSED: Model checker completed successfully" in combined
        failed_marker = _FIZZ_FAIL_LINE_RE.search(combined) is not None
        safety_ok = passed_marker and not failed_marker and proc.returncode == 0

        states_match = _FIZZ_STATES_COUNT_RE.search(combined)
        states_explored = int(states_match.group(1)) if states_match else (1 if safety_ok else 2)
        dot_file = tmp_path / "out" / "graph.dot"
        if states_match is None and dot_file.is_file():
            try:
                dot_lines = dot_file.read_text(encoding="utf-8", errors="replace").splitlines()
                node_count = sum(1 for ln in dot_lines if "->" not in ln and "[" in ln)
                if node_count > 0:
                    states_explored = node_count
            except OSError:
                pass

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        init_state = copy.deepcopy(spec.initial_state)
        if safety_ok:
            return TriadCheckResult(
                spec_id=spec.spec_id,
                safety_passed=True,
                non_vacuity_passed=True,
                liveness_passed=True,
                states_explored=max(1, states_explored),
                latency_ms=elapsed_ms,
                counterexample_trace=[],
                failure_reason=None,
                state_graph={
                    "nodes": [
                        {
                            "id": "s0",
                            "label": f"s0: {init_state}",
                            "state": init_state,
                            "is_initial": True,
                            "is_terminal": True,
                            "is_failing": False,
                        }
                    ],
                    "edges": [],
                    "initial": "s0",
                    "terminal": ["s0"],
                    "failing": [],
                    "counterexample_edges": [],
                    "counterexample_nodes": [],
                },
            )

        excerpt = next(
            (ln.strip() for ln in combined.splitlines() if _FIZZ_FAIL_LINE_RE.search(ln)),
            combined.splitlines()[0].strip() if combined else f"FizzBee exit {proc.returncode}",
        )
        return _build_two_step_boundary_result(
            spec,
            init_state,
            init_state,
            "fizzbee_cli",
            excerpt,
            max(1, states_explored),
            t0,
        )


class FizzBeeSolverAdapter:
    """Synchronous Tier-1 bounded concurrent state-space model checker (< 500 ms budget)."""

    backend: SolverBackend = SolverBackend.FIZZBEE

    def __init__(self, *, binary_path: str | Path | None = None) -> None:
        self.binary_path = str(binary_path) if binary_path is not None else None
        self.last_backend: SolverBackend = SolverBackend.PYTHON_BFS
        self.used_native_binary: bool = False
        self.last_error: str | None = None

    def _resolve_command(self) -> list[str] | None:
        if self.binary_path:
            cand = Path(self.binary_path).expanduser()
            if cand.is_file():
                return [str(cand)]
            found = shutil.which(self.binary_path)
            if found:
                return [found]
            return None
        return _resolve_fizzbee_command()

    @staticmethod
    def is_native_available() -> bool:
        """Return True if an external `fizz` or `fizzbee` CLI binary is available on host."""
        return _resolve_fizzbee_command() is not None

    def check(
        self,
        spec_input: TriadSpec | Mapping[str, Any] | str,
        *,
        max_states: int = 10_000,
        timeout_ms: float = 400.0,
    ) -> TriadCheckResult:
        """Run external FizzBee CLI when installed (`fizz`/`fizzbee`), else fall back to bounded BFS."""
        t0 = time.perf_counter()
        self.used_native_binary = False
        self.last_backend = SolverBackend.PYTHON_BFS

        cmd_prefix = self._resolve_command()
        if cmd_prefix is not None:
            try:
                parsed_spec = parse_triad_spec(spec_input)
                raw_fizz = (
                    spec_input
                    if isinstance(spec_input, str)
                    and "always assertion" in spec_input
                    and "action " in spec_input
                    else triad_spec_to_fizz(parsed_spec, max_actions=min(50, max(5, max_states)))
                )
                cli_res = _run_fizzbee_cli(
                    cmd_prefix,
                    raw_fizz,
                    parsed_spec,
                    timeout_ms=timeout_ms,
                    t0=t0,
                )
                if cli_res is not None:
                    self.used_native_binary = True
                    self.last_backend = SolverBackend.FIZZBEE
                    return cli_res
            except Exception as exc:  # noqa: BLE001
                self.last_error = str(exc)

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
            used_backend = self.z3_adapter.last_backend
            if (
                not z3_res.all_passed
                or solver == SolverBackend.Z3
                or bool(spec.variable_bounds)
                or bool(spec.arithmetic_constraints)
            ):
                return z3_res, used_backend

        remaining_ms = max(10.0, self.budget_ms - (time.perf_counter() - t0) * 1000.0)
        fb_res = self.fizzbee_adapter.check(
            spec,
            max_states=self.max_states,
            timeout_ms=remaining_ms,
        )
        fb_backend = (
            SolverBackend.FIZZBEE
            if self.fizzbee_adapter.used_native_binary or solver == SolverBackend.FIZZBEE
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
    "triad_spec_to_fizz",
]
