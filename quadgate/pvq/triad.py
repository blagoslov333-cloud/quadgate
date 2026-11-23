"""Mandatory Triad (Safety + Non-Vacuity Canary + Weak-Fairness Liveness) validator and pure-Python BFS model checker."""

from __future__ import annotations

import ast
import copy
import json
import re
import time
from collections import deque
from collections.abc import Callable, Mapping
from typing import Any

import yaml  # type: ignore[import-untyped]
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator

from quadgate.contracts import TriadCheckResult
from quadgate.pvq.locks import canonicalize_invariant_text

_MAX_COMPREHENSION_ITEMS = 1000
_MAX_POW_EXPONENT = 64

_TAUTOLOGY_RE = re.compile(
    r"(?:"
    r"^(?:true|1|1\s*==\s*1|0\s*==\s*0)$"
    r"|\bor\s+True\b"
    r"|\bTrue\s+or\b"
    r"|\\/\s*TRUE\b"
    r"|\bTRUE\s*\\/"
    r"|\|\|\s*true\b"
    r"|\btrue\s*\|\|"
    r")",
    re.IGNORECASE,
)

_TEMPORAL_PREFIX_RE = re.compile(
    r"^(?:always\s+eventually|eventually\s+always|always|eventually|\[\]<>|<>\[\]|\[\]|<>)\s+",
    re.IGNORECASE,
)

_NEGATED_PREFIX_RE = re.compile(
    r"^(?:not\b|NOT\b|!|~)\s*",
)

_FIZZBEE_ASSERT_HEADER_RE = re.compile(
    r"^([ \t]*)"
    r"(?:(?P<mod>always\s+eventually|eventually\s+always|always|eventually|canary|exists|non_vacuity)\s+)?"
    r"assertion\s+(?P<name>[A-Za-z_][A-Za-z0-9_-]*)\s*:\s*(?P<inline>.*)$",
    re.IGNORECASE,
)

_FIZZBEE_ACTION_HEADER_RE = re.compile(
    r"^([ \t]*)(?:(?P<mod>atomic|serial|fair|unfair)\s+)*"
    r"(?:action|step|transition)\s+(?P<name>[A-Za-z_][A-Za-z0-9_-]*)\s*:\s*(?P<inline>.*)$",
    re.IGNORECASE,
)

_FIZZBEE_INIT_HEADER_RE = re.compile(
    r"^([ \t]*)(?:atomic\s+)?(?:action\s+Init|Init|init|state|initial_state|variables)\s*:\s*$",
    re.IGNORECASE,
)

_ASSIGN_STMT_RE = re.compile(
    r"^(?P<var>[A-Za-z_][A-Za-z0-9_]*)\s*(?P<op>\+=|-=|\*=|=)\s*(?P<rhs>.+)$"
)

_ANY_CHOICE_RE = re.compile(
    r"^any\s+(?P<var>[A-Za-z_][A-Za-z0-9_]*)\s+in\s+(?P<iter>.+?)\s*:\s*$"
)


class TriadExpressionError(ValueError):
    """Raised when a Triad formula or state update contains unsafe or invalid syntax."""


def _bounded_range(*args: int) -> range:
    if not 1 <= len(args) <= 3:
        raise TriadExpressionError("range() expects 1 to 3 integer arguments.")
    if any(not isinstance(a, int) or isinstance(a, bool) for a in args):
        raise TriadExpressionError("range() arguments must be integers.")
    r = range(*args)
    if len(r) > _MAX_COMPREHENSION_ITEMS:
        raise TriadExpressionError(f"range() size {len(r)} exceeds bound {_MAX_COMPREHENSION_ITEMS}.")
    return r


_SAFE_CALLABLES: dict[str, Callable[..., Any]] = {
    "abs": abs,
    "all": all,
    "any": any,
    "bool": bool,
    "dict": dict,
    "float": float,
    "int": int,
    "len": len,
    "list": list,
    "max": max,
    "min": min,
    "range": _bounded_range,
    "round": round,
    "set": set,
    "sorted": sorted,
    "str": str,
    "sum": sum,
    "tuple": tuple,
}

_SAFE_DICT_METHODS = frozenset({"get", "keys", "values", "items"})
_SAFE_SEQ_METHODS = frozenset({"count", "index"})
_SAFE_SET_METHODS = frozenset({"issubset", "issuperset", "union", "intersection", "difference"})
_SAFE_STR_METHODS = frozenset({"lower", "upper", "strip", "startswith", "endswith"})


def _replace_outside_strings(expr: str, transform: Callable[[str], str]) -> str:
    """Apply `transform` only to segments outside single/double quoted string literals."""
    parts: list[str] = []
    buf: list[str] = []
    i = 0
    n = len(expr)
    while i < n:
        ch = expr[i]
        if ch in ("'", '"'):
            if buf:
                parts.append(transform("".join(buf)))
                buf.clear()
            quote = ch
            lit = [ch]
            i += 1
            while i < n:
                c = expr[i]
                lit.append(c)
                if c == "\\" and i + 1 < n:
                    i += 1
                    lit.append(expr[i])
                elif c == quote:
                    i += 1
                    break
                i += 1
            parts.append("".join(lit))
            continue
        buf.append(ch)
        i += 1
    if buf:
        parts.append(transform("".join(buf)))
    return "".join(parts)


def _normalize_segment(seg: str) -> str:
    s = seg.replace("/\\", " and ").replace("\\/", " or ")
    s = s.replace("&&", " and ").replace("||", " or ")
    s = s.replace("===", " == ").replace("!==", " != ")
    s = re.sub(r"\btrue\b", "True", s, flags=re.IGNORECASE)
    s = re.sub(r"\bfalse\b", "False", s, flags=re.IGNORECASE)
    s = re.sub(r"\b(?:null|nil|none)\b", "None", s, flags=re.IGNORECASE)
    s = re.sub(r"\bNOT\b", "not", s)
    s = re.sub(r"\bAND\b", "and", s)
    s = re.sub(r"\bOR\b", "or", s)
    s = re.sub(r"\bIN\b", "in", s)
    s = re.sub(r"(?<![!<>~])!(?!=)", " not ", s)
    return re.sub(r"~(?!=|>)", " not ", s)


def _split_top_level_implication(expr: str) -> tuple[str, str] | None:
    """Split top-level `LHS => RHS` or `LHS ~> RHS` or `LHS -> RHS` outside parentheses/strings."""
    depth = 0
    i = 0
    n = len(expr)
    while i < n:
        ch = expr[i]
        if ch in ("'", '"'):
            quote = ch
            i += 1
            while i < n:
                if expr[i] == "\\" and i + 1 < n:
                    i += 2
                    continue
                if expr[i] == quote:
                    i += 1
                    break
                i += 1
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        elif depth == 0 and expr[i : i + 2] in ("=>", "~>", "->"):
            lhs = expr[:i].strip()
            rhs = expr[i + 2 :].strip()
            if lhs and rhs:
                return lhs, rhs
        i += 1
    return None


def normalize_triad_formula(expr: str) -> str:
    """Normalize a Triad predicate or update expression into valid Python AST expression syntax."""
    s = expr.strip()
    if s.startswith("return ") and len(s) > 7:
        s = s[7:].strip()
    elif s.startswith("return(") and s.endswith(")"):
        s = s[6:].strip()

    while True:
        m = _TEMPORAL_PREFIX_RE.match(s)
        if m is None:
            break
        s = s[m.end() :].strip()

    imp = _split_top_level_implication(s)
    if imp is not None:
        lhs_norm = normalize_triad_formula(imp[0])
        rhs_norm = normalize_triad_formula(imp[1])
        return f"(not ({lhs_norm})) or ({rhs_norm})"

    s = _replace_outside_strings(s, _normalize_segment)
    return " ".join(s.split())


def _bind_comprehension_target(
    target: ast.AST,
    item: Any,
    local_scope: dict[str, Any],
) -> None:
    if isinstance(target, ast.Name):
        local_scope[target.id] = item
        return
    if isinstance(target, (ast.Tuple, ast.List)):
        if not isinstance(item, (tuple, list)) or len(item) != len(target.elts):
            raise TriadExpressionError("Cannot unpack comprehension target.")
        for sub_target, sub_val in zip(target.elts, item, strict=True):
            _bind_comprehension_target(sub_target, sub_val, local_scope)
        return
    raise TriadExpressionError(f"Unsupported comprehension target: {type(target).__name__}")


def _eval_comprehension_generators(
    generators: list[ast.comprehension],
    gen_idx: int,
    scope: dict[str, Any],
    emit: Callable[[dict[str, Any]], None],
) -> None:
    if gen_idx >= len(generators):
        emit(scope)
        return
    gen = generators[gen_idx]
    if gen.is_async:
        raise TriadExpressionError("Async comprehensions are not supported in Triad formulas.")
    raw_iter = _eval_ast_node(gen.iter, scope, allow_unquoted_symbol=False)
    if not isinstance(raw_iter, (list, tuple, set, dict, range, str)):
        raise TriadExpressionError(f"Object of type {type(raw_iter).__name__} is not iterable.")
    items = list(raw_iter)
    if len(items) > _MAX_COMPREHENSION_ITEMS:
        raise TriadExpressionError(
            f"Comprehension iterable length {len(items)} exceeds bound {_MAX_COMPREHENSION_ITEMS}."
        )
    for item in items:
        child_scope = dict(scope)
        _bind_comprehension_target(gen.target, item, child_scope)
        if all(bool(_eval_ast_node(cond, child_scope, allow_unquoted_symbol=False)) for cond in gen.ifs):
            _eval_comprehension_generators(generators, gen_idx + 1, child_scope, emit)


def _eval_ast_node(
    node: ast.AST,
    scope: dict[str, Any],
    *,
    allow_unquoted_symbol: bool = False,
) -> Any:
    if isinstance(node, ast.Expression):
        return _eval_ast_node(node.body, scope, allow_unquoted_symbol=allow_unquoted_symbol)

    if isinstance(node, ast.Constant):
        return node.value

    if isinstance(node, ast.Name):
        ident = node.id
        if ident == "True":
            return True
        if ident == "False":
            return False
        if ident == "None":
            return None
        if ident in scope:
            return scope[ident]
        if allow_unquoted_symbol and ident not in _SAFE_CALLABLES and not ident.startswith("_"):
            return ident
        raise TriadExpressionError(f"Unknown or forbidden identifier {ident!r} in Triad expression.")

    if isinstance(node, ast.UnaryOp):
        operand = _eval_ast_node(node.operand, scope, allow_unquoted_symbol=False)
        if isinstance(node.op, ast.Not):
            return not bool(operand)
        if isinstance(node.op, ast.UAdd):
            return +operand
        if isinstance(node.op, ast.USub):
            return -operand
        if isinstance(node.op, ast.Invert):
            return ~operand
        raise TriadExpressionError(f"Unsupported unary operator: {type(node.op).__name__}")

    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            result: Any = True
            for val_node in node.values:
                result = _eval_ast_node(val_node, scope, allow_unquoted_symbol=False)
                if not result:
                    return result
            return result
        if isinstance(node.op, ast.Or):
            result = False
            for val_node in node.values:
                result = _eval_ast_node(val_node, scope, allow_unquoted_symbol=False)
                if result:
                    return result
            return result
        raise TriadExpressionError(f"Unsupported boolean operator: {type(node.op).__name__}")

    if isinstance(node, ast.BinOp):
        left = _eval_ast_node(node.left, scope, allow_unquoted_symbol=False)
        right = _eval_ast_node(node.right, scope, allow_unquoted_symbol=False)
        op = node.op
        if isinstance(op, ast.Add):
            return left + right
        if isinstance(op, ast.Sub):
            return left - right
        if isinstance(op, ast.Mult):
            if isinstance(left, (str, list, tuple)) and isinstance(right, int) and right > _MAX_COMPREHENSION_ITEMS:
                raise TriadExpressionError("Sequence repetition exceeds safety bound.")
            return left * right
        if isinstance(op, ast.Div):
            return left / right
        if isinstance(op, ast.FloorDiv):
            return left // right
        if isinstance(op, ast.Mod):
            return left % right
        if isinstance(op, ast.Pow):
            if isinstance(right, (int, float)) and right > _MAX_POW_EXPONENT:
                raise TriadExpressionError(f"Exponent {right} exceeds maximum {_MAX_POW_EXPONENT}.")
            return left**right
        if isinstance(op, ast.BitAnd):
            return left & right
        if isinstance(op, ast.BitOr):
            return left | right
        if isinstance(op, ast.BitXor):
            return left ^ right
        if isinstance(op, ast.LShift):
            if isinstance(right, int) and right > _MAX_POW_EXPONENT:
                raise TriadExpressionError("Bit shift exceeds maximum bound.")
            return left << right
        if isinstance(op, ast.RShift):
            return left >> right
        raise TriadExpressionError(f"Unsupported binary operator: {type(op).__name__}")

    if isinstance(node, ast.Compare):
        left_val = _eval_ast_node(node.left, scope, allow_unquoted_symbol=False)
        for cmp_op, comparator in zip(node.ops, node.comparators, strict=True):
            right_val = _eval_ast_node(comparator, scope, allow_unquoted_symbol=False)
            if isinstance(cmp_op, ast.Eq):
                ok = left_val == right_val
            elif isinstance(cmp_op, ast.NotEq):
                ok = left_val != right_val
            elif isinstance(cmp_op, ast.Lt):
                ok = left_val < right_val
            elif isinstance(cmp_op, ast.LtE):
                ok = left_val <= right_val
            elif isinstance(cmp_op, ast.Gt):
                ok = left_val > right_val
            elif isinstance(cmp_op, ast.GtE):
                ok = left_val >= right_val
            elif isinstance(cmp_op, ast.In):
                ok = left_val in right_val
            elif isinstance(cmp_op, ast.NotIn):
                ok = left_val not in right_val
            elif isinstance(cmp_op, ast.Is):
                ok = left_val is right_val
            elif isinstance(cmp_op, ast.IsNot):
                ok = left_val is not right_val
            else:
                raise TriadExpressionError(f"Unsupported comparison operator: {type(cmp_op).__name__}")
            if not ok:
                return False
            left_val = right_val
        return True

    if isinstance(node, ast.IfExp):
        cond_val = _eval_ast_node(node.test, scope, allow_unquoted_symbol=False)
        branch = node.body if cond_val else node.orelse
        return _eval_ast_node(branch, scope, allow_unquoted_symbol=allow_unquoted_symbol)

    if isinstance(node, ast.List):
        return [_eval_ast_node(elt, scope, allow_unquoted_symbol=allow_unquoted_symbol) for elt in node.elts]

    if isinstance(node, ast.Tuple):
        return tuple(_eval_ast_node(elt, scope, allow_unquoted_symbol=allow_unquoted_symbol) for elt in node.elts)

    if isinstance(node, ast.Set):
        return {_eval_ast_node(elt, scope, allow_unquoted_symbol=allow_unquoted_symbol) for elt in node.elts}

    if isinstance(node, ast.Dict):
        out_dict: dict[Any, Any] = {}
        for k_node, v_node in zip(node.keys, node.values, strict=True):
            if k_node is None:
                raise TriadExpressionError("Dict unpacking is not supported in Triad expressions.")
            k_val = _eval_ast_node(k_node, scope, allow_unquoted_symbol=True)
            v_val = _eval_ast_node(v_node, scope, allow_unquoted_symbol=allow_unquoted_symbol)
            out_dict[k_val] = v_val
        return out_dict

    if isinstance(node, ast.Subscript):
        target_val = _eval_ast_node(node.value, scope, allow_unquoted_symbol=False)
        if isinstance(node.slice, ast.Slice):
            low = (
                _eval_ast_node(node.slice.lower, scope, allow_unquoted_symbol=False)
                if node.slice.lower is not None
                else None
            )
            high = (
                _eval_ast_node(node.slice.upper, scope, allow_unquoted_symbol=False)
                if node.slice.upper is not None
                else None
            )
            step = (
                _eval_ast_node(node.slice.step, scope, allow_unquoted_symbol=False)
                if node.slice.step is not None
                else None
            )
            return target_val[slice(low, high, step)]
        idx_val = _eval_ast_node(node.slice, scope, allow_unquoted_symbol=False)
        return target_val[idx_val]

    if isinstance(node, ast.Attribute):
        if node.attr.startswith("_"):
            raise TriadExpressionError(f"Access to private/dunder attribute {node.attr!r} is forbidden.")
        owner = _eval_ast_node(node.value, scope, allow_unquoted_symbol=False)
        if isinstance(owner, Mapping) and node.attr in owner:
            return owner[node.attr]
        raise TriadExpressionError(f"Unsupported attribute access '.{node.attr}' on {type(owner).__name__}.")

    if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
        collected: list[Any] = []

        def _collect_one(inner_scope: dict[str, Any]) -> None:
            collected.append(_eval_ast_node(node.elt, inner_scope, allow_unquoted_symbol=False))

        _eval_comprehension_generators(node.generators, 0, scope, _collect_one)
        if isinstance(node, ast.SetComp):
            return set(collected)
        return collected

    if isinstance(node, ast.Call):
        if any( isinstance(arg, ast.Starred) for arg in node.args) or node.keywords:
            raise TriadExpressionError("Starred args and keyword args are not allowed in Triad calls.")

        if isinstance(node.func, ast.Name):
            fn_name = node.func.id
            fn = _SAFE_CALLABLES.get(fn_name)
            if fn is None:
                raise TriadExpressionError(f"Call to non-whitelisted function {fn_name!r} is forbidden.")
            eval_args = [_eval_ast_node(arg, scope, allow_unquoted_symbol=False) for arg in node.args]
            return fn(*eval_args)

        if isinstance(node.func, ast.Attribute):
            attr_name = node.func.attr
            if attr_name.startswith("_"):
                raise TriadExpressionError(f"Call to private/dunder method {attr_name!r} is forbidden.")
            receiver = _eval_ast_node(node.func.value, scope, allow_unquoted_symbol=False)
            eval_args = [_eval_ast_node(arg, scope, allow_unquoted_symbol=False) for arg in node.args]
            if isinstance(receiver, dict) and attr_name in _SAFE_DICT_METHODS:
                return getattr(receiver, attr_name)(*eval_args)
            if isinstance(receiver, (list, tuple)) and attr_name in _SAFE_SEQ_METHODS:
                return getattr(receiver, attr_name)(*eval_args)
            if isinstance(receiver, set) and attr_name in _SAFE_SET_METHODS:
                return getattr(receiver, attr_name)(*eval_args)
            if isinstance(receiver, str) and attr_name in _SAFE_STR_METHODS:
                return getattr(receiver, attr_name)(*eval_args)
            raise TriadExpressionError(
                f"Method call '{type(receiver).__name__}.{attr_name}()' is not permitted."
            )

        raise TriadExpressionError("Arbitrary callable expressions are forbidden in Triad formulas.")

    raise TriadExpressionError(f"Unsupported AST node {type(node).__name__} in Triad formula.")


def eval_triad_expr(
    expr: str,
    state: Mapping[str, Any],
    *,
    constants: Mapping[str, Any] | None = None,
    allow_unquoted_symbol: bool = False,
) -> Any:
    """Safely evaluate a Triad predicate or update expression against `state` without raw `eval()`."""
    norm = normalize_triad_formula(expr)
    if not norm:
        raise TriadExpressionError("Empty Triad expression.")
    try:
        parsed = ast.parse(norm, mode="eval")
    except SyntaxError as exc:
        raise TriadExpressionError(f"Invalid syntax in Triad expression {expr!r}: {exc.msg}") from exc

    scope: dict[str, Any] = {}
    if constants:
        scope.update(constants)
    scope.update(state)
    scope.setdefault("state", dict(state))
    try:
        return _eval_ast_node(
            parsed,
            scope,
            allow_unquoted_symbol=allow_unquoted_symbol,
        )
    except TriadExpressionError:
        raise
    except Exception as exc:
        raise TriadExpressionError(f"Error evaluating Triad expression {expr!r}: {exc}") from exc


def _parse_statements_to_guard_and_updates(
    lines: list[str],
) -> tuple[str, dict[str, Any], dict[str, list[Any]]]:
    """Parse `.fizz` or Python-like action body lines into `(guard, updates, choices)`."""
    guards: list[str] = []
    updates: dict[str, Any] = {}
    choices: dict[str, list[Any]] = {}

    for raw in lines:
        s = raw.strip()
        if not s or s == "pass" or s.startswith(("#", "//")):
            continue
        if s.startswith(("require ", "guard ", "when ")):
            _, _, cond = s.partition(" ")
            cond_clean = cond.strip().rstrip(":")
            if cond_clean:
                guards.append(cond_clean)
            continue
        m_any = _ANY_CHOICE_RE.match(s)
        if m_any is not None:
            c_var = m_any.group("var").strip()
            c_iter = m_any.group("iter").strip()
            try:
                val = eval_triad_expr(c_iter, {}, allow_unquoted_symbol=True)
                if isinstance(val, (list, tuple, set, range)):
                    choices[c_var] = list(val)
            except TriadExpressionError:
                pass
            continue
        if s.startswith("if ") and s.endswith(":"):
            cond_clean = s[3:-1].strip()
            if cond_clean:
                guards.append(cond_clean)
            continue
        if s.startswith("if ") and ":" in s:
            cond_part, _, rest_part = s[3:].partition(":")
            if cond_part.strip():
                guards.append(cond_part.strip())
            s = rest_part.strip()
            if not s or s == "pass":
                continue

        for sub_stmt in s.split(";"):
            sub = sub_stmt.strip()
            if not sub or sub == "pass":
                continue
            m_assign = _ASSIGN_STMT_RE.match(sub)
            if m_assign is not None:
                var = m_assign.group("var").strip()
                op = m_assign.group("op")
                rhs = m_assign.group("rhs").strip()
                if op == "+=":
                    updates[var] = f"({var}) + ({rhs})"
                elif op == "-=":
                    updates[var] = f"({var}) - ({rhs})"
                elif op == "*=":
                    updates[var] = f"({var}) * ({rhs})"
                else:
                    updates[var] = rhs

    guard_str = " and ".join(f"({g})" for g in guards) if len(guards) > 1 else (guards[0] if guards else "True")
    return guard_str, updates, choices


class TriadAction(BaseModel):
    """Single guarded non-atomic or atomic state transition in a Triad formal specification."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    name: str = Field(min_length=1, validation_alias=AliasChoices("name", "id", "action"))
    guard: str = Field(
        default="True",
        validation_alias=AliasChoices("guard", "precondition", "when", "requires"),
    )
    updates: dict[str, Any] = Field(
        default_factory=dict,
        validation_alias=AliasChoices("updates", "effects", "assign", "mutations", "post"),
    )
    choices: dict[str, list[Any]] = Field(default_factory=dict)
    atomic: bool = True
    fair: bool = True

    @model_validator(mode="before")
    @classmethod
    def _coerce_action_input(cls, data: Any) -> Any:
        if isinstance(data, str):
            return {"name": data.strip() or "step", "guard": "True", "updates": {}}
        if not isinstance(data, dict):
            return data
        raw = dict(data)
        for effect_key in ("effects", "updates", "assign", "mutations", "post", "statements", "body"):
            if effect_key in raw and isinstance(raw[effect_key], (list, str)):
                raw_body = raw.pop(effect_key)
                lines = raw_body if isinstance(raw_body, list) else str(raw_body).splitlines()
                parsed_guard, parsed_updates, parsed_choices = _parse_statements_to_guard_and_updates(
                    [str(x) for x in lines]
                )
                if parsed_guard != "True" and "guard" not in raw and "precondition" not in raw and "when" not in raw:
                    raw["guard"] = parsed_guard
                existing_updates = raw.get("updates")
                if isinstance(existing_updates, dict):
                    merged = dict(parsed_updates)
                    merged.update(existing_updates)
                    raw["updates"] = merged
                else:
                    raw["updates"] = parsed_updates
                if parsed_choices and "choices" not in raw:
                    raw["choices"] = parsed_choices
                break
        if "guard" in raw and isinstance(raw["guard"], bool):
            raw["guard"] = "True" if raw["guard"] else "False"
        return raw


def _coerce_predicate_list(val: Any) -> list[str]:
    if val is None:
        return []
    if isinstance(val, str):
        s = val.strip()
        return [s] if s else []
    if isinstance(val, list):
        out: list[str] = []
        for item in val:
            if isinstance(item, str) and item.strip():
                out.append(item.strip())
            elif isinstance(item, dict):
                expr = (
                    item.get("formula")
                    or item.get("expression")
                    or item.get("predicate")
                    or item.get("canonical_text")
                    or item.get("rule")
                    or item.get("text")
                )
                if isinstance(expr, str) and expr.strip():
                    out.append(expr.strip())
        return out
    if isinstance(val, dict):
        if any(k in val for k in ("formula", "expression", "predicate", "canonical_text", "rule", "text")):
            return _coerce_predicate_list([val])
        out = []
        for sub_v in val.values():
            out.extend(_coerce_predicate_list(sub_v))
        return out
    return []


class TriadSpec(BaseModel):
    """Complete Triad formal model specification (Safety + Non-Vacuity Canary + Weak-Fairness Liveness)."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    spec_id: str = Field(
        default="spec",
        min_length=1,
        validation_alias=AliasChoices("spec_id", "id", "name", "module"),
    )
    fn_name: str = Field(
        default="unknown",
        min_length=1,
        validation_alias=AliasChoices("fn_name", "target_fn", "function_name", "function"),
    )
    initial_state: dict[str, Any] = Field(
        default_factory=dict,
        validation_alias=AliasChoices("initial_state", "init", "initial", "state", "variables", "vars"),
    )
    constants: dict[str, Any] = Field(default_factory=dict)
    actions: list[TriadAction] = Field(
        default_factory=list,
        validation_alias=AliasChoices("actions", "transitions", "steps"),
    )
    safety_invariants: list[str] = Field(
        default_factory=list,
        validation_alias=AliasChoices("safety_invariants", "safety", "invariants", "invariant"),
    )
    canary_predicates: list[str] = Field(
        default_factory=list,
        validation_alias=AliasChoices(
            "canary_predicates",
            "canary",
            "canaries",
            "non_vacuity",
            "non_vacuity_canary",
            "completion_predicate",
            "reachability",
        ),
    )
    liveness_predicates: list[str] = Field(
        default_factory=list,
        validation_alias=AliasChoices(
            "liveness_predicates",
            "liveness",
            "liveness_invariants",
            "terminal",
            "terminal_predicate",
            "weak_fairness",
            "fairness",
        ),
    )
    arithmetic_constraints: list[str] = Field(
        default_factory=list,
        validation_alias=AliasChoices(
            "arithmetic_constraints",
            "z3_constraints",
            "smt_constraints",
            "constraints",
            "bounds",
        ),
    )
    variable_bounds: dict[str, tuple[int | float, int | float]] = Field(
        default_factory=dict,
        validation_alias=AliasChoices("variable_bounds", "domains", "ranges"),
    )
    yield_boundary_count: int = Field(
        default=0,
        ge=0,
        validation_alias=AliasChoices("yield_boundary_count", "yield_count"),
    )
    verified_atomic_db_guard: bool = Field(
        default=False,
        validation_alias=AliasChoices("verified_atomic_db_guard", "atomic_db_guard"),
    )
    assumed_preconditions: list[str] = Field(default_factory=list)
    out_of_scope: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _normalize_raw_spec(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        raw = dict(data)

        for key in ("safety_invariants", "safety", "invariants", "invariant"):
            if key in raw:
                raw[key] = _coerce_predicate_list(raw[key])

        for key in (
            "canary_predicates",
            "canary",
            "canaries",
            "non_vacuity",
            "non_vacuity_canary",
            "completion_predicate",
            "reachability",
        ):
            if key in raw:
                raw[key] = _coerce_predicate_list(raw[key])

        for key in (
            "liveness_predicates",
            "liveness",
            "liveness_invariants",
            "terminal",
            "terminal_predicate",
            "weak_fairness",
            "fairness",
        ):
            if key in raw:
                raw[key] = _coerce_predicate_list(raw[key])

        for key in ("arithmetic_constraints", "z3_constraints", "smt_constraints", "constraints", "bounds"):
            if key in raw:
                raw[key] = _coerce_predicate_list(raw[key])

        for act_key in ("actions", "transitions", "steps"):
            if act_key in raw and isinstance(raw[act_key], dict):
                act_dict = raw[act_key]
                converted: list[dict[str, Any]] = []
                for name, body in act_dict.items():
                    if isinstance(body, dict):
                        item = dict(body)
                        item.setdefault("name", str(name))
                        converted.append(item)
                    elif isinstance(body, (list, str)):
                        converted.append({"name": str(name), "effects": body})
                raw[act_key] = converted
        return raw

    @property
    def safety(self) -> list[str]:
        """Return safety invariant formulas."""
        return self.safety_invariants

    @property
    def canary(self) -> list[str]:
        """Return non-vacuity reachability canary predicates."""
        return self.canary_predicates

    @property
    def liveness(self) -> list[str]:
        """Return weak-fairness liveness / terminal completion predicates."""
        return self.liveness_predicates


def _parse_scalar_literal(raw_val: str) -> Any:
    s = raw_val.strip()
    if not s:
        return ""
    try:
        return eval_triad_expr(s, {}, allow_unquoted_symbol=True)
    except TriadExpressionError:
        return s.strip("\"'")


def _parse_fizz_text_to_dict(text: str, spec_id: str) -> dict[str, Any]:
    """Parse a `.fizz`-style or hybrid FizzBee specification into a `TriadSpec` dictionary."""
    initial_state: dict[str, Any] = {}
    safety: list[str] = []
    canary: list[str] = []
    liveness: list[str] = []
    actions: list[dict[str, Any]] = []
    fn_name = "unknown"
    yield_count = 0
    atomic_db = False

    lines = text.splitlines()
    n = len(lines)
    i = 0
    while i < n:
        raw_line = lines[i]
        s_line = raw_line.strip()
        if not s_line or s_line.startswith(("#", "//")):
            if s_line.startswith("#"):
                m_fn = re.search(r"(?:target_fn|fn_name|function)\s*[:=]\s*([A-Za-z_][A-Za-z0-9_]*)", s_line)
                if m_fn:
                    fn_name = m_fn.group(1)
            i += 1
            continue

        # 1. Init / state block
        m_init = _FIZZBEE_INIT_HEADER_RE.match(raw_line)
        if m_init is not None:
            base_indent = len(m_init.group(1).expandtabs(4))
            j = i + 1
            while j < n:
                nxt_raw = lines[j]
                nxt_s = nxt_raw.strip()
                if not nxt_s or nxt_s.startswith(("#", "//")):
                    j += 1
                    continue
                nxt_indent = len(nxt_raw[: len(nxt_raw) - len(nxt_raw.lstrip())].expandtabs(4))
                if nxt_indent <= base_indent:
                    break
                if "=" in nxt_s and not nxt_s.startswith("if "):
                    k_part, _, v_part = nxt_s.partition("=")
                    initial_state[k_part.strip()] = _parse_scalar_literal(v_part)
                elif ":" in nxt_s:
                    k_part, _, v_part = nxt_s.partition(":")
                    initial_state[k_part.strip()] = _parse_scalar_literal(v_part)
                j += 1
            i = j
            continue

        # 2. FizzBee assertion block
        m_assert = _FIZZBEE_ASSERT_HEADER_RE.match(raw_line)
        if m_assert is not None:
            base_indent = len(m_assert.group(1).expandtabs(4))
            mod = (m_assert.group("mod") or "").strip().lower()
            name = m_assert.group("name").strip()
            inline = m_assert.group("inline").strip()
            low_name = name.lower()

            if mod in {"canary", "exists", "non_vacuity"} or any(
                tok in low_name for tok in ("canary", "vacuity", "reach", "witness")
            ):
                target_list = canary
            elif "eventually" in mod or any(
                tok in low_name for tok in ("live", "fair", "eventual", "settle", "termin")
            ):
                target_list = liveness
            else:
                target_list = safety

            if inline:
                target_list.append(canonicalize_invariant_text(inline))
                i += 1
                continue

            body_parts: list[str] = []
            j = i + 1
            while j < n:
                nxt_raw = lines[j]
                nxt_s = nxt_raw.strip()
                if not nxt_s or nxt_s.startswith(("#", "//")):
                    j += 1
                    continue
                nxt_indent = len(nxt_raw[: len(nxt_raw) - len(nxt_raw.lstrip())].expandtabs(4))
                if nxt_indent <= base_indent:
                    break
                if nxt_s != "pass":
                    body_parts.append(nxt_s)
                j += 1
            if body_parts:
                target_list.append(canonicalize_invariant_text(" ".join(body_parts)))
            i = j
            continue

        # 3. FizzBee action / step block
        m_act = _FIZZBEE_ACTION_HEADER_RE.match(raw_line)
        if m_act is not None:
            base_indent = len(m_act.group(1).expandtabs(4))
            mod = (m_act.group("mod") or "").strip().lower()
            act_name = m_act.group("name").strip()
            inline = m_act.group("inline").strip()

            body_lines: list[str] = [inline] if inline else []
            j = i + 1
            while j < n:
                nxt_raw = lines[j]
                nxt_s = nxt_raw.strip()
                if not nxt_s or nxt_s.startswith(("#", "//")):
                    j += 1
                    continue
                nxt_indent = len(nxt_raw[: len(nxt_raw) - len(nxt_raw.lstrip())].expandtabs(4))
                if nxt_indent <= base_indent:
                    break
                body_lines.append(nxt_s)
                j += 1

            if act_name.lower() == "init":
                for bl in body_lines:
                    if "=" in bl:
                        k_p, _, v_p = bl.partition("=")
                        initial_state[k_p.strip()] = _parse_scalar_literal(v_p)
            else:
                guard, updates, choices = _parse_statements_to_guard_and_updates(body_lines)
                actions.append(
                    {
                        "name": act_name,
                        "guard": guard,
                        "updates": updates,
                        "choices": choices,
                        "atomic": mod != "serial",
                        "fair": mod != "unfair",
                    }
                )
            i = j
            continue

        # 4. Top-level variable assignments (`charges = 0` or `target_fn: ...`)
        m_assign = _ASSIGN_STMT_RE.match(s_line)
        if m_assign is not None and m_assign.group("op") == "=":
            var_name = m_assign.group("var").strip()
            rhs_val = m_assign.group("rhs").strip()
            if var_name.upper().startswith(("INV_", "SAFETY_")):
                safety.append(canonicalize_invariant_text(rhs_val))
            elif var_name.upper().startswith("CANARY_"):
                canary.append(canonicalize_invariant_text(rhs_val))
            elif var_name.upper().startswith(("LIVE_", "LIVENESS_")):
                liveness.append(canonicalize_invariant_text(rhs_val))
            else:
                initial_state[var_name] = _parse_scalar_literal(rhs_val)
            i += 1
            continue

        if ":" in s_line:
            k_top, _, v_top = s_line.partition(":")
            k_clean = k_top.strip().lower()
            v_clean = v_top.strip().strip("\"'")
            if k_clean in {"fn_name", "target_fn", "function"} and v_clean:
                fn_name = v_clean
            elif k_clean in {"yield_boundary_count", "yield_count"} and v_clean.isdigit():
                yield_count = int(v_clean)
            elif k_clean in {"verified_atomic_db_guard", "atomic_db_guard"}:
                atomic_db = v_clean.lower() in {"true", "1", "yes"}

        i += 1

    return {
        "spec_id": spec_id,
        "fn_name": fn_name,
        "initial_state": initial_state,
        "actions": actions,
        "safety_invariants": safety,
        "canary_predicates": canary,
        "liveness_predicates": liveness,
        "yield_boundary_count": yield_count,
        "verified_atomic_db_guard": atomic_db,
    }


def parse_triad_spec(
    spec_input: TriadSpec | Mapping[str, Any] | str,
    *,
    spec_id: str = "spec",
) -> TriadSpec:
    """Parse a `TriadSpec` from a model instance, dict, JSON string, YAML string, or `.fizz` text."""
    if isinstance(spec_input, TriadSpec):
        return spec_input

    if isinstance(spec_input, Mapping):
        raw_dict = dict(spec_input)
        raw_dict.setdefault("spec_id", spec_id)
        return TriadSpec.model_validate(raw_dict)

    if not isinstance(spec_input, str):
        raise TypeError(f"Unsupported spec_input type: {type(spec_input).__name__}")

    stripped = spec_input.strip()
    if not stripped:
        return TriadSpec(spec_id=spec_id)

    # 1. Try JSON
    if stripped.startswith("{"):
        try:
            loaded_json = json.loads(stripped)
            if isinstance(loaded_json, dict):
                loaded_json.setdefault("spec_id", spec_id)
                return TriadSpec.model_validate(loaded_json)
        except ValueError:
            pass

    # 2. If it contains `.fizz` assertion/action headers, use `.fizz` parser
    if re.search(r"^[ \t]*(?:(?:always|eventually|canary|exists|atomic|serial|fair)\s+)*(?:assertion|action|step)\s+[A-Za-z_]", stripped, re.MULTILINE | re.IGNORECASE):
        fizz_dict = _parse_fizz_text_to_dict(stripped, spec_id=spec_id)
        return TriadSpec.model_validate(fizz_dict)

    # 3. Try YAML
    try:
        loaded_yaml = yaml.safe_load(stripped)
        if isinstance(loaded_yaml, dict):
            loaded_yaml.setdefault("spec_id", spec_id)
            return TriadSpec.model_validate(loaded_yaml)
    except Exception:  # noqa: BLE001, S110
        pass

    # 4. Fallback to `.fizz` line parser
    fizz_dict = _parse_fizz_text_to_dict(stripped, spec_id=spec_id)
    return TriadSpec.model_validate(fizz_dict)


def _is_constant_true_node(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant):
        return node.value is True or node.value == 1
    if (
        isinstance(node, ast.Compare)
        and len(node.ops) == 1
        and isinstance(node.ops[0], ast.Eq)
        and isinstance(node.left, ast.Constant)
        and isinstance(node.comparators[0], ast.Constant)
    ):
        return bool(node.left.value == node.comparators[0].value)
    return False


def _is_tautological_formula(expr: str) -> bool:
    norm = normalize_triad_formula(expr)
    if not norm:
        return False
    try:
        tree = ast.parse(norm, mode="eval")
    except SyntaxError:
        return bool(_TAUTOLOGY_RE.search(norm))

    body = tree.body
    if _is_constant_true_node(body):
        return True
    for node in ast.walk(body):
        if (
            isinstance(node, ast.BoolOp)
            and isinstance(node.op, ast.Or)
            and any(_is_constant_true_node(v) for v in node.values)
        ):
            return True
    return False


def _check_formula_syntax(expr: str, label: str) -> str | None:
    norm = normalize_triad_formula(expr)
    if not norm:
        return f"{label} formula must not be empty."
    try:
        ast.parse(norm, mode="eval")
    except SyntaxError as exc:
        return f"{label} formula {expr!r} has invalid syntax: {exc.msg}."
    return None


def validate_triad_spec(spec_input: TriadSpec | Mapping[str, Any] | str) -> list[str]:
    """Validate that a formal specification declares all three mandatory Triad components."""
    try:
        spec = parse_triad_spec(spec_input)
    except Exception as exc:  # noqa: BLE001
        return [f"Failed to parse TriadSpec: {exc}"]

    errors: list[str] = []

    # 1. Mandatory Safety Invariant
    valid_safety = [s.strip() for s in spec.safety_invariants if s and s.strip()]
    if not valid_safety:
        errors.append(
            f"Spec {spec.spec_id!r} is missing mandatory Safety Invariant (safety_invariants)."
        )
    else:
        for idx, s_expr in enumerate(valid_safety, start=1):
            if _is_tautological_formula(s_expr):
                errors.append(
                    f"Safety Invariant #{idx} ({s_expr!r}) in {spec.spec_id!r} is trivially tautological."
                )
            syntax_err = _check_formula_syntax(s_expr, f"Safety Invariant #{idx}")
            if syntax_err:
                errors.append(syntax_err)

    # 2. Mandatory Non-Vacuity Reachability Canary (S2 guard)
    valid_canary = [c.strip() for c in spec.canary_predicates if c and c.strip()]
    if not valid_canary:
        errors.append(
            f"Spec {spec.spec_id!r} is missing mandatory Non-Vacuity Reachability Canary (canary_predicates)."
        )
    else:
        for idx, c_expr in enumerate(valid_canary, start=1):
            if _is_tautological_formula(c_expr):
                errors.append(
                    f"Non-Vacuity Canary #{idx} ({c_expr!r}) in {spec.spec_id!r} is tautological and cannot witness reachability."
                )
            syntax_err = _check_formula_syntax(c_expr, f"Non-Vacuity Canary #{idx}")
            if syntax_err:
                errors.append(syntax_err)

    # 3. Mandatory Weak-Fairness Liveness (S4 guard)
    valid_liveness = [lv.strip() for lv in spec.liveness_predicates if lv and lv.strip()]
    if not valid_liveness:
        errors.append(
            f"Spec {spec.spec_id!r} is missing mandatory Weak-Fairness Liveness predicate (liveness_predicates)."
        )
    else:
        for idx, l_expr in enumerate(valid_liveness, start=1):
            if _is_tautological_formula(l_expr):
                errors.append(
                    f"Weak-Fairness Liveness #{idx} ({l_expr!r}) in {spec.spec_id!r} is trivially tautological."
                )
            syntax_err = _check_formula_syntax(l_expr, f"Weak-Fairness Liveness #{idx}")
            if syntax_err:
                errors.append(syntax_err)

    # 4. Actions / constraints validation
    if not spec.actions and not spec.arithmetic_constraints:
        errors.append(
            f"Spec {spec.spec_id!r} declares neither state-machine actions nor arithmetic constraints."
        )

    for act in spec.actions:
        g_err = _check_formula_syntax(act.guard, f"Action {act.name!r} guard")
        if g_err:
            errors.append(g_err)

    return errors


def _canonical_state_key(state: Mapping[str, Any]) -> str:
    return json.dumps(state, sort_keys=True, separators=(",", ":"), default=str)


def _format_state_label(sid: str, state: Mapping[str, Any]) -> str:
    parts = [f"{k}={v!r}" for k, v in state.items()]
    summary = ", ".join(parts)
    if len(summary) > 72:
        summary = summary[:69] + "..."
    return f"{sid}: {summary}" if summary else sid


def _expand_choice_bindings(choices: Mapping[str, list[Any]]) -> list[dict[str, Any]]:
    if not choices:
        return [{}]
    bindings: list[dict[str, Any]] = [{}]
    for var_name, domain in choices.items():
        if not domain:
            continue
        next_bindings: list[dict[str, Any]] = []
        for b in bindings:
            for val in domain[:_MAX_COMPREHENSION_ITEMS]:
                nb = dict(b)
                nb[var_name] = val
                next_bindings.append(nb)
        bindings = next_bindings
    return bindings


def _apply_action_updates(
    action: TriadAction,
    state: Mapping[str, Any],
    choice_binding: Mapping[str, Any],
    constants: Mapping[str, Any],
) -> dict[str, Any]:
    next_state = copy.deepcopy(dict(state))
    eval_env = dict(state)
    eval_env.update(choice_binding)
    for var_name, raw_expr in action.updates.items():
        if isinstance(raw_expr, str):
            s_expr = raw_expr.strip()
            next_state[var_name] = eval_triad_expr(
                s_expr,
                eval_env,
                constants=constants,
                allow_unquoted_symbol=True,
            )
        else:
            next_state[var_name] = copy.deepcopy(raw_expr)
    return next_state


def _reconstruct_trace(
    target_sid: str,
    states_by_id: Mapping[str, dict[str, Any]],
    parent_by_id: Mapping[str, tuple[str, str] | None],
    *,
    violated_invariant: str | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    chain: list[tuple[str, str]] = []
    cur: str | None = target_sid
    while cur is not None:
        parent_info = parent_by_id.get(cur)
        if parent_info is None:
            chain.append((cur, "Init"))
            break
        prev_sid, act_name = parent_info
        chain.append((cur, act_name))
        cur = prev_sid
    chain.reverse()

    trace: list[dict[str, Any]] = []
    ce_edges: list[dict[str, Any]] = []
    for step_idx, (sid, act_name) in enumerate(chain):
        entry: dict[str, Any] = {
            "step": step_idx,
            "action": act_name,
            "state_id": sid,
            "state": copy.deepcopy(states_by_id[sid]),
        }
        if step_idx == len(chain) - 1 and violated_invariant is not None:
            entry["violated_invariant"] = violated_invariant
        trace.append(entry)
        if step_idx > 0:
            prev_sid = chain[step_idx - 1][0]
            ce_edges.append(
                {
                    "from": prev_sid,
                    "to": sid,
                    "source": prev_sid,
                    "target": sid,
                    "action": act_name,
                    "label": act_name,
                }
            )
    return trace, ce_edges


def run_triad_bfs(
    spec_input: TriadSpec | Mapping[str, Any] | str,
    *,
    max_states: int = 10_000,
    timeout_ms: float = 400.0,
) -> TriadCheckResult:
    """Explore reachable state space via BFS and verify Safety, Non-Vacuity Canary, and Weak-Fairness Liveness."""
    t0 = time.perf_counter()
    try:
        spec = parse_triad_spec(spec_input)
    except Exception as exc:  # noqa: BLE001
        return TriadCheckResult(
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

    val_errors = validate_triad_spec(spec)
    if val_errors:
        low_joined = " ".join(val_errors).lower()
        safety_ok = "safety" not in low_joined
        canary_ok = "canary" not in low_joined and "vacuity" not in low_joined
        liveness_ok = "liveness" not in low_joined
        if safety_ok and canary_ok and liveness_ok:
            safety_ok = False
        return TriadCheckResult(
            spec_id=spec.spec_id,
            safety_passed=safety_ok,
            non_vacuity_passed=canary_ok,
            liveness_passed=liveness_ok,
            states_explored=0,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
            failure_reason="; ".join(val_errors),
            state_graph={
                "nodes": [],
                "edges": [],
                "initial": "s0",
                "terminal": [],
                "failing": [],
                "counterexample_edges": [],
            },
        )

    init_state = copy.deepcopy(spec.initial_state)
    init_key = _canonical_state_key(init_state)

    key_to_sid: dict[str, str] = {init_key: "s0"}
    states_by_id: dict[str, dict[str, Any]] = {"s0": init_state}
    parent_by_id: dict[str, tuple[str, str] | None] = {"s0": None}
    adj: dict[str, list[str]] = {"s0": []}
    rev_adj: dict[str, list[str]] = {"s0": []}
    raw_edges: list[tuple[str, str, str]] = []
    seen_edges: set[tuple[str, str, str]] = set()

    queue: deque[str] = deque(["s0"])
    first_safety_failure: tuple[str, str] | None = None
    failing_sids: set[str] = set()
    failure_reasons: list[str] = []

    while queue and len(states_by_id) <= max_states:
        if (time.perf_counter() - t0) * 1000.0 > timeout_ms:
            break
        cur_sid = queue.popleft()
        cur_state = states_by_id[cur_sid]

        # Check all Safety Invariants on `cur_state`
        for s_expr in spec.safety_invariants:
            try:
                ok = bool(eval_triad_expr(s_expr, cur_state, constants=spec.constants))
            except TriadExpressionError as exc:
                ok = False
                if first_safety_failure is None:
                    first_safety_failure = (cur_sid, f"{s_expr} ({exc})")
                failing_sids.add(cur_sid)
                continue
            if not ok:
                failing_sids.add(cur_sid)
                if first_safety_failure is None:
                    first_safety_failure = (cur_sid, s_expr)

        # Expand enabled actions from `cur_state`
        for act in spec.actions:
            for binding in _expand_choice_bindings(act.choices):
                guard_env = dict(cur_state)
                guard_env.update(binding)
                try:
                    enabled = bool(eval_triad_expr(act.guard, guard_env, constants=spec.constants))
                except TriadExpressionError as exc:
                    failing_sids.add(cur_sid)
                    if first_safety_failure is None:
                        first_safety_failure = (cur_sid, f"guard {act.guard!r} error: {exc}")
                    continue

                if not enabled:
                    continue

                try:
                    nxt_state = _apply_action_updates(act, cur_state, binding, spec.constants)
                except TriadExpressionError as exc:
                    failing_sids.add(cur_sid)
                    if first_safety_failure is None:
                        first_safety_failure = (cur_sid, f"action {act.name!r} update error: {exc}")
                    continue

                nxt_key = _canonical_state_key(nxt_state)
                nxt_sid = key_to_sid.get(nxt_key)
                if nxt_sid is None:
                    if len(states_by_id) >= max_states:
                        continue
                    nxt_sid = f"s{len(states_by_id)}"
                    key_to_sid[nxt_key] = nxt_sid
                    states_by_id[nxt_sid] = nxt_state
                    parent_by_id[nxt_sid] = (cur_sid, act.name)
                    adj[nxt_sid] = []
                    rev_adj[nxt_sid] = []
                    queue.append(nxt_sid)

                act_label = (
                    f"{act.name}({', '.join(f'{k}={v!r}' for k, v in binding.items())})"
                    if binding
                    else act.name
                )
                edge_triple = (cur_sid, nxt_sid, act_label)
                if edge_triple not in seen_edges:
                    seen_edges.add(edge_triple)
                    raw_edges.append(edge_triple)
                    adj[cur_sid].append(nxt_sid)
                    rev_adj[nxt_sid].append(cur_sid)

    safety_passed = first_safety_failure is None
    ce_trace: list[dict[str, Any]] = []
    ce_edges: list[dict[str, Any]] = []

    if first_safety_failure is not None:
        bad_sid, bad_inv = first_safety_failure
        ce_trace, ce_edges = _reconstruct_trace(
            bad_sid,
            states_by_id,
            parent_by_id,
            violated_invariant=bad_inv,
        )
        failure_reasons.append(
            f"Safety invariant {bad_inv!r} violated at state {bad_sid} ({states_by_id[bad_sid]})."
        )

    # 2. Check Non-Vacuity Reachability Canary
    non_vacuity_passed = True
    if spec.actions and not raw_edges:
        non_vacuity_passed = False
        failing_sids.add("s0")
        failure_reasons.append(
            "Non-vacuity canary failed: 0 transitions enabled from initial_state (vacuous deadlock)."
        )
    else:
        for c_expr in spec.canary_predicates:
            is_negated_canary = bool(_NEGATED_PREFIX_RE.match(c_expr.strip()))
            try:
                init_c_val = bool(eval_triad_expr(c_expr, states_by_id["s0"], constants=spec.constants))
            except TriadExpressionError as exc:
                non_vacuity_passed = False
                failure_reasons.append(f"Non-vacuity canary {c_expr!r} evaluation error: {exc}")
                continue

            if is_negated_canary and init_c_val:
                # Negated canary style (`NOT Completed`): must be falsified (False) at some reachable state
                witness_found = any(
                    not bool(eval_triad_expr(c_expr, st, constants=spec.constants))
                    for st in states_by_id.values()
                )
            else:
                # Positive witness style (`status == 'COMPLETED'`): must be True at some reachable state
                witness_found = any(
                    bool(eval_triad_expr(c_expr, st, constants=spec.constants))
                    and (sid != "s0" or not spec.actions)
                    for sid, st in states_by_id.items()
                )

            if not witness_found:
                non_vacuity_passed = False
                failing_sids.add("s0")
                failure_reasons.append(
                    f"Non-vacuity reachability canary {c_expr!r} is unreachable across {len(states_by_id)} state(s)."
                )

    # 3. Check Weak-Fairness Liveness (every reachable state can reach a terminal / liveness-satisfying state)
    terminal_sids: set[str] = set()
    for sid, st in states_by_id.items():
        try:
            if all(
                bool(eval_triad_expr(l_expr, st, constants=spec.constants))
                for l_expr in spec.liveness_predicates
            ):
                terminal_sids.add(sid)
        except TriadExpressionError as exc:
            failure_reasons.append(f"Liveness predicate evaluation error at {sid}: {exc}")

    can_reach_terminal: set[str] = set(terminal_sids)
    rev_queue: deque[str] = deque(terminal_sids)
    while rev_queue:
        t_sid = rev_queue.popleft()
        for prev_sid in rev_adj.get(t_sid, ()):
            if prev_sid not in can_reach_terminal:
                can_reach_terminal.add(prev_sid)
                rev_queue.append(prev_sid)

    trapped_sids = [sid for sid in states_by_id if sid not in can_reach_terminal]
    liveness_passed = len(trapped_sids) == 0 and len(terminal_sids) > 0

    if not liveness_passed:
        # Prefer a dead-end sink state (out-degree 0 or only self-loop) for the counterexample trace
        dead_end_trapped = [
            sid
            for sid in trapped_sids
            if all(nxt == sid for nxt in adj.get(sid, ()))
        ]
        trap_target = dead_end_trapped[0] if dead_end_trapped else (trapped_sids[0] if trapped_sids else "s0")
        failing_sids.add(trap_target)
        liveness_expr_str = " and ".join(spec.liveness_predicates)
        failure_reasons.append(
            f"Weak-fairness liveness violation: state {trap_target} ({states_by_id[trap_target]}) "
            f"is trapped and cannot reach terminal condition {liveness_expr_str!r}."
        )
        if not ce_trace:
            ce_trace, ce_edges = _reconstruct_trace(
                trap_target,
                states_by_id,
                parent_by_id,
                violated_invariant=f"liveness: {liveness_expr_str}",
            )

    if not non_vacuity_passed and not ce_trace:
        ce_trace, ce_edges = _reconstruct_trace(
            "s0",
            states_by_id,
            parent_by_id,
            violated_invariant=f"canary: {' and '.join(spec.canary_predicates)}",
        )

    ce_edge_keys = {(e["from"], e["to"], e["action"]) for e in ce_edges}
    ce_node_ids = [step["state_id"] for step in ce_trace]

    graph_nodes = [
        {
            "id": sid,
            "label": _format_state_label(sid, st),
            "state": copy.deepcopy(st),
            "is_initial": sid == "s0",
            "is_terminal": sid in terminal_sids,
            "is_failing": sid in failing_sids,
        }
        for sid, st in states_by_id.items()
    ]
    graph_edges = [
        {
            "from": u,
            "to": v,
            "source": u,
            "target": v,
            "action": act_label,
            "label": act_label,
            "is_counterexample": (u, v, act_label) in ce_edge_keys,
        }
        for u, v, act_label in raw_edges
    ]

    sorted_terminal = sorted(terminal_sids, key=lambda x: int(x[1:]))
    sorted_failing = sorted(failing_sids, key=lambda x: int(x[1:]))

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return TriadCheckResult(
        spec_id=spec.spec_id,
        safety_passed=safety_passed,
        non_vacuity_passed=non_vacuity_passed,
        liveness_passed=liveness_passed,
        states_explored=len(states_by_id),
        latency_ms=elapsed_ms,
        counterexample_trace=ce_trace,
        failure_reason="; ".join(failure_reasons) if failure_reasons else None,
        state_graph={
            "nodes": graph_nodes,
            "edges": graph_edges,
            "initial": "s0",
            "terminal": sorted_terminal,
            "failing": sorted_failing,
            "counterexample_edges": ce_edges,
            "counterexample_nodes": ce_node_ids,
        },
    )


__all__ = [
    "TriadAction",
    "TriadExpressionError",
    "TriadSpec",
    "eval_triad_expr",
    "normalize_triad_formula",
    "parse_triad_spec",
    "run_triad_bfs",
    "validate_triad_spec",
]
