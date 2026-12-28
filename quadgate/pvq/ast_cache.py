"""Two-layer `<5 ms` canonical Python AST + transitive import hash & sort-invariant SMT formula cache."""

from __future__ import annotations

import ast
import collections
import copy
import hashlib
import os
import sys
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Generic, TypeVar

from quadgate.contracts import (
    SolverBackend,
    TriadCheckResult,
    VerificationReceipt,
    VerificationStatus,
)
from quadgate.pvq.solvers import SyncTier1Runner
from quadgate.pvq.triad import TriadSpec, normalize_triad_formula, parse_triad_spec

_T = TypeVar("_T")
_ORIG_SYNC_TIER1_RUN = SyncTier1Runner.run


# ---------------------------------------------------------------------------
# Layer 1: `<5 ms` Canonical Python AST Hash ($\alpha$-normalized + docstrings stripped)
# ---------------------------------------------------------------------------


def _strip_leading_docstring(body: list[ast.stmt]) -> list[ast.stmt]:
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        rest = body[1:]
        return rest if rest else [ast.Pass()]
    return body


def _collect_local_bindings_in_function(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda,
) -> tuple[list[str], list[str], set[str]]:
    """Collect parameter names, assigned local names, and explicit global/nonlocal escapes."""
    params: list[str] = []
    seen_params: set[str] = set()
    args = fn_node.args
    for arg_list in (args.posonlyargs, args.args, args.kwonlyargs):
        for a in arg_list:
            if a.arg not in seen_params:
                seen_params.add(a.arg)
                params.append(a.arg)
    for var_a in (args.vararg, args.kwarg):
        if var_a is not None and var_a.arg not in seen_params:
            seen_params.add(var_a.arg)
            params.append(var_a.arg)

    escaped: set[str] = set()
    locals_ordered: list[str] = []
    seen_locals: set[str] = set(seen_params)

    def _add_local(name: str) -> None:
        if name and name not in seen_locals and name not in escaped:
            seen_locals.add(name)
            locals_ordered.append(name)

    def _walk_scope(node: ast.AST, *, is_root: bool = False) -> None:
        for child in ast.iter_child_nodes(node):
            if not is_root and isinstance(
                child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
            ):
                # Nested def/class name itself is bound in enclosing function scope
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    _add_local(child.name)
                continue
            if isinstance(child, (ast.Global, ast.Nonlocal)):
                escaped.update(child.names)
                continue
            if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store):
                _add_local(child.id)
            elif isinstance(child, ast.ExceptHandler) and isinstance(child.name, str):
                _add_local(child.name)
            _walk_scope(child, is_root=False)

    # First pass for global/nonlocal declarations
    for sub in ast.walk(fn_node):
        if isinstance(sub, (ast.Global, ast.Nonlocal)):
            escaped.update(sub.names)

    _walk_scope(fn_node, is_root=True)
    locals_clean = [n for n in locals_ordered if n not in escaped]
    return params, locals_clean, escaped


class _AlphaAstNormalizer(ast.NodeTransformer):
    """Strip docstrings and $\alpha$-normalize local identifiers & parameters deterministically."""

    def __init__(self, scope_stack: list[dict[str, str]] | None = None) -> None:
        super().__init__()
        self._scopes: list[dict[str, str]] = list(scope_stack or [])

    def _lookup(self, ident: str) -> str | None:
        for mapping in reversed(self._scopes):
            if ident in mapping:
                return mapping[ident]
        return None

    def visit_Module(self, node: ast.Module) -> ast.Module:
        node = copy.copy(node)
        node.body = [self.visit(stmt) for stmt in _strip_leading_docstring(node.body)]
        return node

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.ClassDef:
        node = copy.copy(node)
        node.decorator_list = [self.visit(d) for d in node.decorator_list]
        node.bases = [self.visit(b) for b in node.bases]
        node.keywords = [self.visit(k) for k in node.keywords]
        node.body = [self.visit(stmt) for stmt in _strip_leading_docstring(node.body)]
        return node

    def _visit_function_like(
        self,
        node: ast.FunctionDef | ast.AsyncFunctionDef,
    ) -> ast.FunctionDef | ast.AsyncFunctionDef:
        params, locals_list, _ = _collect_local_bindings_in_function(node)
        scope_map: dict[str, str] = {}
        for idx, p_name in enumerate(params):
            scope_map[p_name] = f"_p{idx}"
        for idx, l_name in enumerate(locals_list):
            scope_map[l_name] = f"_v{idx}"

        out = copy.copy(node)
        out.decorator_list = [self.visit(d) for d in node.decorator_list]
        if out.returns is not None:
            out.returns = self.visit(out.returns)

        # Visit defaults in enclosing scope, parameter names in new scope
        orig_args = node.args
        new_args = copy.copy(orig_args)
        new_args.defaults = [self.visit(d) for d in orig_args.defaults]
        new_args.kw_defaults = [
            self.visit(d) if d is not None else None for d in orig_args.kw_defaults
        ]

        self._scopes.append(scope_map)
        try:
            new_args.posonlyargs = [self._remap_arg(a, scope_map) for a in orig_args.posonlyargs]
            new_args.args = [self._remap_arg(a, scope_map) for a in orig_args.args]
            new_args.kwonlyargs = [self._remap_arg(a, scope_map) for a in orig_args.kwonlyargs]
            new_args.vararg = (
                self._remap_arg(orig_args.vararg, scope_map)
                if orig_args.vararg is not None
                else None
            )
            new_args.kwarg = (
                self._remap_arg(orig_args.kwarg, scope_map)
                if orig_args.kwarg is not None
                else None
            )
            out.args = new_args
            stripped_body = _strip_leading_docstring(node.body)
            out.body = [self.visit(stmt) for stmt in stripped_body]
        finally:
            self._scopes.pop()
        return out

    def _remap_arg(self, arg_node: ast.arg, scope_map: Mapping[str, str]) -> ast.arg:
        new_a = copy.copy(arg_node)
        new_a.arg = scope_map.get(arg_node.arg, arg_node.arg)
        if new_a.annotation is not None:
            new_a.annotation = self.visit(new_a.annotation)
        return new_a

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        res = self._visit_function_like(node)
        mapped_name = self._lookup(node.name) if len(self._scopes) >= 1 else None
        if mapped_name is not None:
            res.name = mapped_name
        return res

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
        res = self._visit_function_like(node)
        mapped_name = self._lookup(node.name) if len(self._scopes) >= 1 else None
        if mapped_name is not None:
            res.name = mapped_name
        return res

    def visit_Lambda(self, node: ast.Lambda) -> ast.Lambda:
        params, locals_list, _ = _collect_local_bindings_in_function(node)
        scope_map = {p: f"_lp{i}" for i, p in enumerate(params)}
        for i, loc in enumerate(locals_list):
            scope_map[loc] = f"_lv{i}"

        out = copy.copy(node)
        orig_args = node.args
        new_args = copy.copy(orig_args)
        new_args.defaults = [self.visit(d) for d in orig_args.defaults]
        new_args.kw_defaults = [
            self.visit(d) if d is not None else None for d in orig_args.kw_defaults
        ]
        self._scopes.append(scope_map)
        try:
            new_args.posonlyargs = [self._remap_arg(a, scope_map) for a in orig_args.posonlyargs]
            new_args.args = [self._remap_arg(a, scope_map) for a in orig_args.args]
            new_args.kwonlyargs = [self._remap_arg(a, scope_map) for a in orig_args.kwonlyargs]
            new_args.vararg = (
                self._remap_arg(orig_args.vararg, scope_map)
                if orig_args.vararg is not None
                else None
            )
            new_args.kwarg = (
                self._remap_arg(orig_args.kwarg, scope_map)
                if orig_args.kwarg is not None
                else None
            )
            out.args = new_args
            out.body = self.visit(node.body)
        finally:
            self._scopes.pop()
        return out

    def _visit_comprehension_like(self, node: Any) -> Any:
        comp_map: dict[str, str] = {}
        idx = 0
        for gen in node.generators:
            for sub in ast.walk(gen.target):
                if (
                    isinstance(sub, ast.Name)
                    and isinstance(sub.ctx, ast.Store)
                    and sub.id not in comp_map
                ):
                    comp_map[sub.id] = f"_c{idx}"
                    idx += 1

        out = copy.copy(node)
        new_gens: list[ast.comprehension] = []
        self._scopes.append(comp_map)
        try:
            for gen_idx, gen in enumerate(node.generators):
                g_copy = copy.copy(gen)
                if gen_idx == 0:
                    self._scopes.pop()
                    g_copy.iter = self.visit(gen.iter)
                    self._scopes.append(comp_map)
                else:
                    g_copy.iter = self.visit(gen.iter)
                g_copy.target = self.visit(gen.target)
                g_copy.ifs = [self.visit(cond) for cond in gen.ifs]
                new_gens.append(g_copy)
            out.generators = new_gens
            if hasattr(out, "elt"):
                out.elt = self.visit(node.elt)
            if hasattr(out, "key"):
                out.key = self.visit(node.key)
            if hasattr(out, "value"):
                out.value = self.visit(node.value)
        finally:
            self._scopes.pop()
        return out

    def visit_ListComp(self, node: ast.ListComp) -> Any:
        return self._visit_comprehension_like(node)

    def visit_SetComp(self, node: ast.SetComp) -> Any:
        return self._visit_comprehension_like(node)

    def visit_GeneratorExp(self, node: ast.GeneratorExp) -> Any:
        return self._visit_comprehension_like(node)

    def visit_DictComp(self, node: ast.DictComp) -> Any:
        return self._visit_comprehension_like(node)

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> ast.ExceptHandler:
        out = copy.copy(node)
        if out.type is not None:
            out.type = self.visit(out.type)
        if isinstance(out.name, str):
            mapped = self._lookup(out.name)
            if mapped is not None:
                out.name = mapped
        out.body = [self.visit(s) for s in out.body]
        return out

    def visit_Name(self, node: ast.Name) -> ast.Name:
        mapped = self._lookup(node.id)
        if mapped is None:
            return node
        out = copy.copy(node)
        out.id = mapped
        return out


def _count_yield_boundaries(fn_node: ast.AST) -> int:
    count = 0
    stack = list(ast.iter_child_nodes(fn_node))
    while stack:
        cur = stack.pop()
        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(cur, (ast.Await, ast.Yield, ast.YieldFrom, ast.AsyncFor, ast.AsyncWith)):
            count += 1
        stack.extend(ast.iter_child_nodes(cur))
    return count


def canonical_python_ast_hash(source: str | bytes) -> str:
    """Compute `<5 ms` $\alpha$-normalized, docstring/comment-free SHA-256 digest of Python code."""
    text = source.decode("utf-8", errors="replace") if isinstance(source, bytes) else source
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return hashlib.sha256(b"SYNTAX_ERROR:" + text.encode("utf-8", errors="replace")).hexdigest()
    normalized = _AlphaAstNormalizer().visit(tree)
    dumped = ast.dump(normalized, annotate_fields=True, include_attributes=False)
    return hashlib.sha256(dumped.encode("utf-8")).hexdigest()


def extract_canonical_function_hashes(
    source: str | bytes,
) -> tuple[dict[str, str], dict[str, int]]:
    """Return `(fn_name -> alpha_normalized_ast_hash, fn_name -> yield_boundary_count)`."""
    text = source.decode("utf-8", errors="replace") if isinstance(source, bytes) else source
    try:
        tree = ast.parse(text)
    except SyntaxError:
        h = hashlib.sha256(b"SYNTAX_ERROR:" + text.encode("utf-8", errors="replace")).hexdigest()
        return {"<syntax_error>": h}, {"<syntax_error>": 0}

    fn_hashes: dict[str, str] = {}
    yield_counts: dict[str, int] = {}

    def _visit_block(stmts: list[ast.stmt], prefix: str = "") -> None:
        for stmt in stmts:
            if isinstance(stmt, ast.ClassDef):
                cls_prefix = f"{prefix}{stmt.name}." if prefix else f"{stmt.name}."
                _visit_block(stmt.body, cls_prefix)
            elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qual_name = f"{prefix}{stmt.name}"
                yc = _count_yield_boundaries(stmt)
                norm_fn = _AlphaAstNormalizer().visit(copy.deepcopy(stmt))
                dumped = ast.dump(norm_fn, annotate_fields=True, include_attributes=False)
                fn_hashes[qual_name] = hashlib.sha256(dumped.encode("utf-8")).hexdigest()
                yield_counts[qual_name] = yc

    _visit_block(tree.body)
    return fn_hashes, yield_counts


# ---------------------------------------------------------------------------
# Transitive Local Import Closure Hash (mtime-cached, cycle-safe)
# ---------------------------------------------------------------------------

_FILE_AST_CACHE_LOCK = threading.Lock()
_FILE_AST_CACHE: dict[str, tuple[int, int, str, tuple[tuple[int, str, tuple[str, ...]], ...]]] = {}


def _extract_import_specs(tree: ast.Module) -> tuple[tuple[int, str, tuple[str, ...]], ...]:
    specs: list[tuple[int, str, tuple[str, ...]]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name:
                    specs.append((0, alias.name, ()))
        elif isinstance(node, ast.ImportFrom):
            level = int(node.level or 0)
            mod = node.module or ""
            names = tuple(a.name for a in node.names if a.name and a.name != "*")
            specs.append((level, mod, names))
    return tuple(specs)


def _inspect_python_file_cached(
    abs_path: str,
) -> tuple[str, tuple[tuple[int, str, tuple[str, ...]], ...]]:
    norm_key = os.path.normcase(abs_path)
    try:
        st = os.stat(abs_path)
        mtime_ns, size = st.st_mtime_ns, st.st_size
    except OSError:
        return "MISSING", ()

    with _FILE_AST_CACHE_LOCK:
        cached = _FILE_AST_CACHE.get(norm_key)
        if cached is not None and cached[0] == mtime_ns and cached[1] == size:
            return cached[2], cached[3]

    try:
        with open(abs_path, "rb") as fh:
            raw_bytes = fh.read()
    except OSError:
        return "UNREADABLE", ()

    try:
        tree = ast.parse(raw_bytes)
        imports = _extract_import_specs(tree)
        norm_tree = _AlphaAstNormalizer().visit(tree)
        dumped = ast.dump(norm_tree, annotate_fields=True, include_attributes=False)
        self_hash = hashlib.sha256(dumped.encode("utf-8")).hexdigest()
    except SyntaxError:
        imports = ()
        self_hash = hashlib.sha256(b"SYNTAX_ERROR:" + raw_bytes).hexdigest()

    with _FILE_AST_CACHE_LOCK:
        if len(_FILE_AST_CACHE) >= 2048:
            _FILE_AST_CACHE.clear()
        _FILE_AST_CACHE[norm_key] = (mtime_ns, size, self_hash, imports)
    return self_hash, imports


def _resolve_local_module_candidates(
    current_file_abs: str,
    search_roots: tuple[str, ...],
    ws_norm: str,
    level: int,
    module_name: str,
    imported_names: tuple[str, ...],
) -> list[str]:
    resolved_files: list[str] = []

    def _try_module_base(base_dir: str, dotted: str) -> str | None:
        rel_parts = [p for p in dotted.split(".") if p]
        target = os.path.abspath(os.path.join(base_dir, *rel_parts)) if rel_parts else os.path.abspath(base_dir)
        if rel_parts:
            py_cand = target + ".py"
            if os.path.isfile(py_cand) and _is_within(os.path.normcase(py_cand), ws_norm):
                return py_cand
        init_cand = os.path.join(target, "__init__.py")
        if os.path.isfile(init_cand) and _is_within(os.path.normcase(init_cand), ws_norm):
            return init_cand
        return None

    if level > 0:
        anchor = os.path.dirname(current_file_abs)
        for _ in range(level - 1):
            anchor = os.path.dirname(anchor)
        hit = _try_module_base(anchor, module_name)
        if hit is not None:
            resolved_files.append(hit)
        if hit is None or hit.endswith("__init__.py"):
            for sub_name in imported_names:
                sub_dotted = f"{module_name}.{sub_name}" if module_name else sub_name
                sub_hit = _try_module_base(anchor, sub_dotted)
                if sub_hit is not None:
                    resolved_files.append(sub_hit)
    else:
        for search_root in search_roots:
            hit = _try_module_base(search_root, module_name)
            if hit is not None:
                resolved_files.append(hit)
            if hit is None or hit.endswith("__init__.py"):
                for sub_name in imported_names:
                    sub_dotted = f"{module_name}.{sub_name}" if module_name else sub_name
                    sub_hit = _try_module_base(search_root, sub_dotted)
                    if sub_hit is not None:
                        resolved_files.append(sub_hit)
            if resolved_files:
                break

    return resolved_files


def _is_within(cand_norm: str, root_norm: str) -> bool:
    if cand_norm == root_norm:
        return True
    prefix = root_norm if root_norm.endswith(os.sep) else root_norm + os.sep
    return cand_norm.startswith(prefix)


def transitive_python_ast_hash(
    entry_path: Path | str,
    workspace_root: Path | str = ".",
) -> str:
    """Compute `<5 ms` cycle-safe transitive $\alpha$-normalized AST digest over local imports."""
    ws_abs = os.path.abspath(os.path.expanduser(str(workspace_root)))
    ws_norm = os.path.normcase(ws_abs)
    ws_src = os.path.join(ws_abs, "src")
    search_roots: tuple[str, ...] = (ws_abs, ws_src) if os.path.isdir(ws_src) else (ws_abs,)

    cand_str = os.path.expanduser(str(entry_path))
    if not os.path.isabs(cand_str):
        cand_str = os.path.join(ws_abs, cand_str)
    start_abs = os.path.abspath(cand_str)

    visited: dict[str, tuple[str, str]] = {}
    queue: collections.deque[str] = collections.deque([start_abs])

    while queue:
        cur_abs = queue.popleft()
        cur_norm = os.path.normcase(cur_abs)
        if cur_norm in visited:
            continue
        self_hash, import_specs = _inspect_python_file_cached(cur_abs)
        try:
            rel_posix = os.path.relpath(cur_abs, ws_abs).replace("\\", "/")
        except ValueError:
            rel_posix = os.path.basename(cur_abs)
        visited[cur_norm] = (rel_posix, self_hash)

        for level, mod_name, names in import_specs:
            for dep_abs in _resolve_local_module_candidates(
                cur_abs, search_roots, ws_norm, level, mod_name, names
            ):
                dep_norm = os.path.normcase(dep_abs)
                if dep_norm not in visited:
                    queue.append(dep_abs)

    hasher = hashlib.sha256()
    for rel_posix, f_hash in sorted(visited.values(), key=lambda pair: pair[0]):
        hasher.update(f"{rel_posix}:{f_hash}\n".encode())
    return hasher.hexdigest()


# ---------------------------------------------------------------------------
# Layer 2: `Cache-a-lot` Sort-Invariant SMT / Triad Formula Footprint Cache
# ---------------------------------------------------------------------------


def _infer_triad_var_sorts(spec: TriadSpec) -> dict[str, str]:
    sorts: dict[str, str] = {}
    for k, val in spec.initial_state.items():
        if isinstance(val, bool):
            sorts[k] = "bool"
        elif isinstance(val, float):
            sorts[k] = "real"
        elif isinstance(val, int):
            sorts[k] = "int"
        elif isinstance(val, str):
            sorts[k] = "str"
        else:
            sorts[k] = "any"
    for k in spec.variable_bounds:
        sorts.setdefault(k, "int")
    for act in spec.actions:
        for k, raw_u in act.updates.items():
            if k not in sorts:
                if isinstance(raw_u, bool):
                    sorts[k] = "bool"
                elif isinstance(raw_u, float):
                    sorts[k] = "real"
                else:
                    sorts[k] = "int"
    return sorts


def _canonicalize_expr_tree(
    raw_expr: Any,
    symbol_map: Mapping[str, str],
    constants: Mapping[str, Any],
) -> str:
    if isinstance(raw_expr, bool):
        return f"B({raw_expr})"
    if isinstance(raw_expr, int):
        return f"I({raw_expr})"
    if isinstance(raw_expr, float):
        return f"R({raw_expr!r})"
    if not isinstance(raw_expr, str):
        return f"LIT({raw_expr!r})"

    norm = normalize_triad_formula(raw_expr)
    if not norm:
        return "EMPTY"
    try:
        tree = ast.parse(norm, mode="eval").body
    except SyntaxError:
        return f"RAW({norm})"

    def _ser(node: ast.AST) -> str:
        if isinstance(node, ast.Constant):
            v = node.value
            if isinstance(v, bool):
                return f"B({v})"
            if isinstance(v, int):
                return f"I({v})"
            if isinstance(v, float):
                return f"R({v!r})"
            return f"S({v!r})"

        if isinstance(node, ast.Name):
            ident = node.id
            if ident in {"True", "False"}:
                return f"B({ident})"
            if ident in constants:
                return _canonicalize_expr_tree(constants[ident], symbol_map, {})
            return f"V({symbol_map.get(ident, ident)})"

        if isinstance(node, ast.UnaryOp):
            inner = _ser(node.operand)
            if isinstance(node.op, ast.Not):
                return f"Not({inner})"
            if isinstance(node.op, ast.USub):
                return f"Neg({inner})"
            if isinstance(node.op, ast.UAdd):
                return inner
            return f"U({type(node.op).__name__},{inner})"

        if isinstance(node, ast.BoolOp):
            op_name = "And" if isinstance(node.op, ast.And) else "Or"
            flat_parts: list[str] = []

            def _collect_bool(n: ast.AST) -> None:
                if isinstance(n, ast.BoolOp) and type(n.op) is type(node.op):
                    for sub_v in n.values:
                        _collect_bool(sub_v)
                else:
                    flat_parts.append(_ser(n))

            for bool_val in node.values:
                _collect_bool(bool_val)
            dedup_sorted = sorted(set(flat_parts))
            return f"{op_name}({','.join(dedup_sorted)})"

        if isinstance(node, ast.BinOp):
            if isinstance(node.op, (ast.Add, ast.Mult)):
                op_name = "Add" if isinstance(node.op, ast.Add) else "Mul"
                flat_arith: list[str] = []

                def _collect_arith(n: ast.AST) -> None:
                    if isinstance(n, ast.BinOp) and type(n.op) is type(node.op):
                        _collect_arith(n.left)
                        _collect_arith(n.right)
                    else:
                        flat_arith.append(_ser(n))

                _collect_arith(node)
                flat_arith.sort()
                return f"{op_name}({','.join(flat_arith)})"

            return f"Bin({type(node.op).__name__},{_ser(node.left)},{_ser(node.right)})"

        if isinstance(node, ast.Compare) and len(node.ops) == 1 and len(node.comparators) == 1:
            op = node.ops[0]
            lhs = _ser(node.left)
            rhs = _ser(node.comparators[0])
            if isinstance(op, (ast.Eq, ast.Is)):
                pair = sorted((lhs, rhs))
                return f"Eq({pair[0]},{pair[1]})"
            if isinstance(op, (ast.NotEq, ast.IsNot)):
                pair = sorted((lhs, rhs))
                return f"Ne({pair[0]},{pair[1]})"
            if isinstance(op, ast.Lt):
                # Normalize `a < b` -> `Gt(b, a)`
                return f"Gt({rhs},{lhs})"
            if isinstance(op, ast.LtE):
                # Normalize `a <= b` -> `Ge(b, a)`
                return f"Ge({rhs},{lhs})"
            if isinstance(op, ast.Gt):
                return f"Gt({lhs},{rhs})"
            if isinstance(op, ast.GtE):
                return f"Ge({lhs},{rhs})"
            return f"Cmp({type(op).__name__},{lhs},{rhs})"

        if isinstance(node, ast.IfExp):
            return f"If({_ser(node.test)},{_ser(node.body)},{_ser(node.orelse)})"

        return ast.dump(node, annotate_fields=True, include_attributes=False)

    return _ser(tree)


def compute_formula_footprint(spec_input: TriadSpec | Mapping[str, Any] | str) -> str:
    """Compute sort-invariant, $\alpha$-invariant, commutative-canonical SHA-256 footprint of a TriadSpec."""
    spec = (
        spec_input
        if isinstance(spec_input, TriadSpec)
        else parse_triad_spec(dict(spec_input) if isinstance(spec_input, Mapping) else spec_input)
    )
    var_sorts = _infer_triad_var_sorts(spec)
    all_vars = sorted(
        set(var_sorts.keys())
        | set(spec.initial_state.keys())
        | set(spec.variable_bounds.keys())
    )

    # Pass 1: Build name-independent structural role signatures for each variable
    sort_tag_map = {
        v: f"@{var_sorts.get(v, 'int')}:{spec.initial_state.get(v)!r}:{spec.variable_bounds.get(v)!r}"
        for v in all_vars
    }
    var_role_sigs: dict[str, str] = {}
    for target_v in all_vars:
        focus_map = dict(sort_tag_map)
        focus_map[target_v] = "$SELF"
        occ: list[str] = []
        for f in spec.safety_invariants:
            occ.append("S:" + _canonicalize_expr_tree(f, focus_map, spec.constants))
        for f in spec.canary_predicates:
            occ.append("C:" + _canonicalize_expr_tree(f, focus_map, spec.constants))
        for f in spec.liveness_predicates:
            occ.append("L:" + _canonicalize_expr_tree(f, focus_map, spec.constants))
        for f in spec.arithmetic_constraints:
            occ.append("Z:" + _canonicalize_expr_tree(f, focus_map, spec.constants))
        for f in spec.assumed_preconditions:
            occ.append("P:" + _canonicalize_expr_tree(f, focus_map, spec.constants))
        for act in spec.actions:
            g_s = _canonicalize_expr_tree(act.guard, focus_map, spec.constants)
            u_s = sorted(
                f"{focus_map.get(uk, uk)}={_canonicalize_expr_tree(uv, focus_map, spec.constants)}"
                for uk, uv in act.updates.items()
            )
            occ.append(f"A:{act.atomic}:{act.fair}:{g_s}->[{';'.join(u_s)}]")
        occ.sort()
        var_role_sigs[target_v] = hashlib.blake2b(
            "|".join(occ).encode("utf-8"), digest_size=12
        ).hexdigest()

    # Pass 2: Deterministically assign canonical sort-typed variable symbols (b0, i0, r0, s0...)
    ordered_vars = sorted(
        all_vars,
        key=lambda v: (
            var_sorts.get(v, "int"),
            repr(spec.initial_state.get(v)),
            repr(spec.variable_bounds.get(v)),
            var_role_sigs[v],
        ),
    )
    counters: dict[str, int] = collections.defaultdict(int)
    prefix_by_sort = {"bool": "b", "int": "i", "real": "r", "str": "s"}
    canon_var_map: dict[str, str] = {}
    var_decls: list[str] = []
    for v in ordered_vars:
        srt = var_sorts.get(v, "int")
        pref = prefix_by_sort.get(srt, "x")
        c_name = f"{pref}{counters[pref]}"
        counters[pref] += 1
        canon_var_map[v] = c_name
        var_decls.append(
            f"{c_name}:{srt}:init={spec.initial_state.get(v)!r}:bounds={spec.variable_bounds.get(v)!r}"
        )

    canon_actions = sorted(
        f"atomic={act.atomic};fair={act.fair};"
        f"choices={sorted((canon_var_map.get(ck, ck), tuple(cv)) for ck, cv in act.choices.items())!r};"
        f"guard={_canonicalize_expr_tree(act.guard, canon_var_map, spec.constants)};"
        f"updates={sorted((canon_var_map.get(uk, uk), _canonicalize_expr_tree(uv, canon_var_map, spec.constants)) for uk, uv in act.updates.items())!r}"
        for act in spec.actions
    )
    canon_safety = sorted(
        {_canonicalize_expr_tree(f, canon_var_map, spec.constants) for f in spec.safety_invariants}
    )
    canon_canaries = sorted(
        {
            _canonicalize_expr_tree(f, canon_var_map, spec.constants)
            for f in spec.canary_predicates
        }
    )
    canon_liveness = sorted(
        {
            _canonicalize_expr_tree(f, canon_var_map, spec.constants)
            for f in spec.liveness_predicates
        }
    )
    canon_arith = sorted(
        {
            _canonicalize_expr_tree(f, canon_var_map, spec.constants)
            for f in spec.arithmetic_constraints
        }
    )
    canon_preconds = sorted(
        {
            _canonicalize_expr_tree(f, canon_var_map, spec.constants)
            for f in spec.assumed_preconditions
        }
    )

    payload = (
        f"META=yields:{spec.yield_boundary_count}:atomic_db:{spec.verified_atomic_db_guard}\n"
        f"VARS={var_decls!r}\n"
        f"ACTIONS={canon_actions!r}\n"
        f"SAFETY={canon_safety!r}\n"
        f"CANARIES={canon_canaries!r}\n"
        f"LIVENESS={canon_liveness!r}\n"
        f"ARITH={canon_arith!r}\n"
        f"PRECONDS={canon_preconds!r}"
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class FormulaFootprintCache:
    """Thread-safe bounded LRU cache mapping `(footprint_sha256, solver)` -> `VerificationReceipt`."""

    def __init__(self, *, max_entries: int = 256) -> None:
        self.max_entries = max(8, int(max_entries))
        self._lock = threading.Lock()
        self._entries: collections.OrderedDict[tuple[str, str], VerificationReceipt] = (
            collections.OrderedDict()
        )
        self.hits: int = 0
        self.misses: int = 0

    def get(
        self,
        footprint: str,
        solver: SolverBackend | str | None,
        *,
        spec_id: str | None = None,
        fn_name: str | None = None,
        workspace_hash: str | None = None,
        commit_sha: str | None = None,
    ) -> VerificationReceipt | None:
        t0 = time.perf_counter()
        solver_key = (
            solver.value
            if isinstance(solver, SolverBackend)
            else (str(solver).strip().lower() if solver else "auto")
        )
        key = (footprint, solver_key)
        with self._lock:
            cached = self._entries.get(key)
            if cached is None:
                self.misses += 1
                return None
            self._entries.move_to_end(key)
            self.hits += 1

        triad_copy: TriadCheckResult | None = None
        if cached.triad is not None:
            triad_updates: dict[str, Any] = {
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 4),
            }
            if spec_id:
                triad_updates["spec_id"] = spec_id
            triad_copy = cached.triad.model_copy(update=triad_updates)

        rec_updates: dict[str, Any] = {
            "triad": triad_copy,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 4),
        }
        if fn_name:
            rec_updates["fn_name"] = fn_name
        if workspace_hash:
            rec_updates["workspace_hash"] = workspace_hash
        if commit_sha is not None:
            rec_updates["commit_sha"] = commit_sha
        return cached.model_copy(update=rec_updates)

    def put(
        self,
        footprint: str,
        solver: SolverBackend | str | None,
        receipt: VerificationReceipt,
    ) -> None:
        if receipt.status == VerificationStatus.ERROR:
            return
        solver_key = (
            solver.value
            if isinstance(solver, SolverBackend)
            else (str(solver).strip().lower() if solver else "auto")
        )
        key = (footprint, solver_key)
        with self._lock:
            self._entries[key] = receipt.model_copy(deep=True)
            self._entries.move_to_end(key)
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)


# ---------------------------------------------------------------------------
# `<50 ms` Hard Timeout Helper (Native Z3 context interrupt + bounded worker)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class HardTimeoutResult(Generic[_T]):
    """Outcome of a hard-bounded `<50 ms` execution."""

    completed: bool
    timed_out: bool
    value: _T | None
    elapsed_ms: float
    error: str | None = None


def run_with_hard_timeout(
    fn: Callable[..., _T],
    *args: Any,
    timeout_ms: float = 50.0,
    on_timeout_cancel: Callable[[], None] | None = None,
    **kwargs: Any,
) -> HardTimeoutResult[_T]:
    """Execute `fn(*args, **kwargs)` returning strictly within `timeout_ms` (`<50 ms` default)."""
    budget_s = max(0.001, float(timeout_ms) / 1000.0)
    done = threading.Event()
    box: dict[str, Any] = {}

    def _target() -> None:
        try:
            box["value"] = fn(*args, **kwargs)
        except BaseException as exc:  # noqa: BLE001
            box["error"] = str(exc)
        finally:
            done.set()

    t0 = time.perf_counter()
    worker = threading.Thread(target=_target, name="pvq-hard-timeout", daemon=True)
    worker.start()
    finished = done.wait(timeout=budget_s)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    if not finished:
        if on_timeout_cancel is not None:
            try:
                on_timeout_cancel()
            except Exception:  # noqa: BLE001, S110
                pass
        return HardTimeoutResult(
            completed=False,
            timed_out=True,
            value=None,
            elapsed_ms=elapsed_ms,
            error=f"Hard timeout exceeded ({timeout_ms:.1f} ms).",
        )

    if "error" in box:
        return HardTimeoutResult(
            completed=False,
            timed_out=False,
            value=None,
            elapsed_ms=elapsed_ms,
            error=str(box["error"]),
        )
    return HardTimeoutResult(
        completed=True,
        timed_out=False,
        value=box.get("value"),
        elapsed_ms=elapsed_ms,
    )


def solve_z3_with_hard_timeout(
    build_assertions: Callable[[Any, Any], list[Any]],
    *,
    timeout_ms: float = 50.0,
) -> dict[str, Any]:
    """Run native Z3 in an isolated `z3.Context` with C++ millisecond timeout & `ctx.interrupt()`."""
    z3_mod: Any = sys.modules.get("z3")
    if z3_mod is None:
        try:
            import z3 as _z3  # type: ignore[import-untyped]

            z3_mod = _z3
        except ImportError:
            return {
                "status": "fallback_unavailable",
                "timed_out": False,
                "elapsed_ms": 0.0,
            }

    ctx = z3_mod.Context()

    def _check() -> str:
        solver = z3_mod.Solver(ctx=ctx)
        solver.set("timeout", max(1, int(timeout_ms)))
        for assertion in build_assertions(z3_mod, ctx):
            solver.add(assertion)
        res = solver.check()
        if res == z3_mod.sat:
            return "sat"
        if res == z3_mod.unsat:
            return "unsat"
        return "unknown"

    outcome = run_with_hard_timeout(
        _check,
        timeout_ms=timeout_ms,
        on_timeout_cancel=ctx.interrupt,
    )
    if outcome.timed_out or outcome.value == "unknown":
        return {
            "status": "unknown",
            "timed_out": bool(outcome.timed_out),
            "elapsed_ms": outcome.elapsed_ms,
        }
    return {
        "status": outcome.value or "error",
        "timed_out": False,
        "elapsed_ms": outcome.elapsed_ms,
        "error": outcome.error,
    }


class PvqTwoLayerCache:
    """Combines Layer-1 `<5 ms` $\alpha$-normalized AST hashing with Layer-2 sort-invariant SMT cache."""

    def __init__(self, *, max_formula_entries: int = 256) -> None:
        self.formula_cache = FormulaFootprintCache(max_entries=max_formula_entries)

    def extract_triage_hashes(
        self,
        old_code: str | bytes,
        new_code: str | bytes,
    ) -> tuple[dict[str, str], dict[str, str], dict[str, int], dict[str, int]]:
        """Extract `(old_fn_hashes, new_fn_hashes, old_yields, new_yields)` in `<5 ms`."""
        old_h, old_y = extract_canonical_function_hashes(old_code)
        new_h, new_y = extract_canonical_function_hashes(new_code)
        return old_h, new_h, old_y, new_y

    def solve_tier1_cached(
        self,
        runner: SyncTier1Runner,
        spec_input: Any,
        *,
        workspace_root: str = ".",
        workspace_hash: str | None = None,
        fn_name: str | None = None,
        solver: SolverBackend | None = None,
        commit_sha: str = "",
        spec_id_hint: str = "spec",
    ) -> VerificationReceipt:
        """Solve via Layer-2 `FormulaFootprintCache` when `SyncTier1Runner.run` is unpatched."""
        if SyncTier1Runner.run is not _ORIG_SYNC_TIER1_RUN:
            return runner.run(
                spec_input,
                workspace_root=workspace_root,
                workspace_hash=workspace_hash,
                fn_name=fn_name,
                solver=solver,
                commit_sha=commit_sha,
            )

        footprint: str | None = None
        eff_spec_id = spec_id_hint
        try:
            parsed = (
                spec_input
                if isinstance(spec_input, TriadSpec)
                else parse_triad_spec(spec_input, spec_id=spec_id_hint)
            )
            eff_spec_id = parsed.spec_id
            footprint = compute_formula_footprint(parsed)
        except Exception:  # noqa: BLE001
            parsed = spec_input

        if footprint is not None:
            hit = self.formula_cache.get(
                footprint,
                solver,
                spec_id=eff_spec_id,
                fn_name=fn_name or eff_spec_id,
                workspace_hash=workspace_hash,
                commit_sha=commit_sha,
            )
            if hit is not None:
                return hit

        receipt = runner.run(
            parsed,
            workspace_root=workspace_root,
            workspace_hash=workspace_hash,
            fn_name=fn_name,
            solver=solver,
            commit_sha=commit_sha,
        )
        if footprint is not None:
            self.formula_cache.put(footprint, solver, receipt)
        return receipt


__all__ = [
    "FormulaFootprintCache",
    "HardTimeoutResult",
    "PvqTwoLayerCache",
    "canonical_python_ast_hash",
    "compute_formula_footprint",
    "extract_canonical_function_hashes",
    "run_with_hard_timeout",
    "solve_z3_with_hard_timeout",
    "transitive_python_ast_hash",
]
