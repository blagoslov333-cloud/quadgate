"""Deterministic O(V + E) symbolic Mermaid statechart generator and syntax validator."""

from __future__ import annotations

import re
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from quadgate.contracts import TriadCheckResult

_HTML_TAG_RE = re.compile(r"</?[A-Za-z][A-Za-z0-9_-]*(?:\s+[^<>]*)?/?>")
_SAFE_ID_CHAR_RE = re.compile(r"[^A-Za-z0-9_]")
_QUOTED_STR_RE = re.compile(r'"[^"]*"')
_HEADER_RE = re.compile(r"^(?:stateDiagram-v2|flowchart(?:\s+(?:TD|TB|BT|RL|LR))?)$")


@dataclass(frozen=True, slots=True)
class _NormalizedGraph:
    nodes: list[dict[str, Any]]
    edges: list[dict[str, Any]]
    initial: str
    terminal: set[str]
    failing: set[str]
    deadlock: set[str]
    cycle_trap: set[str]
    ce_edges: list[dict[str, Any]]


def _sanitize_label_text(raw: Any) -> str:
    """Sanitize a node or edge label for Mermaid without raw HTML tags or unbalanced quotes."""
    text = str(raw) if raw is not None else ""
    text = _HTML_TAG_RE.sub(" ", text)
    text = text.replace("\r", " ").replace("\n", " ")
    text = text.replace('"', "'")
    return " ".join(text.split())


def _safe_node_id(raw_id: Any, used_ids: dict[str, str]) -> str:
    """Map an arbitrary node identifier deterministically to a safe Mermaid identifier."""
    key = str(raw_id) if raw_id is not None else "s0"
    if key in used_ids:
        return used_ids[key]
    cleaned = _SAFE_ID_CHAR_RE.sub("_", key)
    if not cleaned or cleaned[0].isdigit():
        cleaned = f"n_{cleaned}"
    candidate = cleaned
    suffix = 1
    existing_values = set(used_ids.values())
    while candidate in existing_values:
        candidate = f"{cleaned}_{suffix}"
        suffix += 1
    used_ids[key] = candidate
    return candidate


def _extract_edge_endpoints(edge: Mapping[str, Any]) -> tuple[str, str, str]:
    src = str(edge.get("from") or edge.get("source") or "")
    dst = str(edge.get("to") or edge.get("target") or "")
    label = str(edge.get("label") or edge.get("action") or "step")
    return src, dst, label


def _normalize_graph_input(result: TriadCheckResult | Mapping[str, Any]) -> _NormalizedGraph:
    """Normalize a TriadCheckResult or explicit graph dictionary in O(V + E)."""
    if isinstance(result, TriadCheckResult):
        raw_graph: Mapping[str, Any] = result.state_graph
        ce_trace = result.counterexample_trace
    elif "state_graph" in result and "nodes" not in result:
        raw_graph = result.get("state_graph") or {}
        ce_trace = result.get("counterexample_trace") or []
    else:
        raw_graph = result
        ce_trace = result.get("counterexample_trace") or []

    raw_nodes = list(raw_graph.get("nodes") or [])
    raw_edges = list(raw_graph.get("edges") or [])

    # Fall back to synthesizing a linear graph from counterexample_trace when state_graph is empty.
    if not raw_nodes and ce_trace:
        for idx, step in enumerate(ce_trace):
            sid = str(step.get("state_id") or f"s{idx}")
            state_obj = step.get("state")
            is_last = idx == len(ce_trace) - 1
            raw_nodes.append(
                {
                    "id": sid,
                    "label": f"{sid}: {state_obj}" if state_obj is not None else sid,
                    "state": state_obj if isinstance(state_obj, Mapping) else {},
                    "is_initial": idx == 0,
                    "is_terminal": False,
                    "is_failing": is_last,
                }
            )
            if idx > 0:
                prev_sid = str(ce_trace[idx - 1].get("state_id") or f"s{idx - 1}")
                act = str(step.get("action") or "step")
                raw_edges.append(
                    {
                        "from": prev_sid,
                        "to": sid,
                        "source": prev_sid,
                        "target": sid,
                        "action": act,
                        "label": act,
                        "is_counterexample": True,
                    }
                )

    if not raw_nodes:
        raw_nodes = [
            {
                "id": str(raw_graph.get("initial") or "s0"),
                "label": f"{raw_graph.get('initial') or 's0'}: initial",
                "state": {},
                "is_initial": True,
                "is_terminal": False,
                "is_failing": isinstance(result, TriadCheckResult) and not result.all_passed,
            }
        ]

    id_map: dict[str, str] = {}
    nodes_by_id: dict[str, dict[str, Any]] = {}
    ordered_nodes: list[dict[str, Any]] = []

    raw_initial = str(raw_graph.get("initial") or "")
    initial_raw_id = raw_initial
    if not initial_raw_id:
        for n in raw_nodes:
            if n.get("is_initial"):
                initial_raw_id = str(n.get("id") or "s0")
                break
    if not initial_raw_id:
        initial_raw_id = str(raw_nodes[0].get("id") or "s0")

    terminal_set: set[str] = set()
    failing_set: set[str] = set()
    explicit_deadlock: set[str] = set()
    explicit_trap: set[str] = set()

    for n in raw_nodes:
        raw_id = str(n.get("id") or "")
        safe_id = _safe_node_id(raw_id, id_map)
        label = _sanitize_label_text(n.get("label") or safe_id)
        node_copy = {
            "id": safe_id,
            "raw_id": raw_id,
            "label": label,
            "is_initial": bool(n.get("is_initial") or raw_id == initial_raw_id),
            "is_terminal": bool(n.get("is_terminal")),
            "is_failing": bool(n.get("is_failing")),
        }
        if safe_id not in nodes_by_id:
            nodes_by_id[safe_id] = node_copy
            ordered_nodes.append(node_copy)
        if node_copy["is_terminal"]:
            terminal_set.add(safe_id)
        if node_copy["is_failing"]:
            failing_set.add(safe_id)
        if n.get("is_deadlock"):
            explicit_deadlock.add(safe_id)
        if n.get("is_trap") or n.get("is_cycle_trap"):
            explicit_trap.add(safe_id)

    for tid in raw_graph.get("terminal") or []:
        terminal_set.add(_safe_node_id(tid, id_map))
    for fid in raw_graph.get("failing") or []:
        failing_set.add(_safe_node_id(fid, id_map))
    for did in raw_graph.get("deadlocks") or []:
        explicit_deadlock.add(_safe_node_id(did, id_map))
    for cid in raw_graph.get("cycle_traps") or []:
        explicit_trap.add(_safe_node_id(cid, id_map))

    initial_id = _safe_node_id(initial_raw_id, id_map)

    normalized_edges: list[dict[str, Any]] = []
    out_adj: dict[str, list[str]] = {n["id"]: [] for n in ordered_nodes}
    rev_adj: dict[str, list[str]] = {n["id"]: [] for n in ordered_nodes}

    for edge in raw_edges:
        raw_u, raw_v, raw_label = _extract_edge_endpoints(edge)
        if not raw_u or not raw_v:
            continue
        u = _safe_node_id(raw_u, id_map)
        v = _safe_node_id(raw_v, id_map)
        for missing in (u, v):
            if missing not in nodes_by_id:
                placeholder = {
                    "id": missing,
                    "raw_id": missing,
                    "label": missing,
                    "is_initial": missing == initial_id,
                    "is_terminal": missing in terminal_set,
                    "is_failing": missing in failing_set,
                }
                nodes_by_id[missing] = placeholder
                ordered_nodes.append(placeholder)
                out_adj[missing] = []
                rev_adj[missing] = []
        clean_label = _sanitize_label_text(raw_label)
        normalized_edges.append(
            {
                "from": u,
                "to": v,
                "source": u,
                "target": v,
                "action": clean_label,
                "label": clean_label,
                "is_counterexample": bool(edge.get("is_counterexample")),
            }
        )
        out_adj[u].append(v)
        rev_adj[v].append(u)

    # Detect deadlocks (out-degree 0 non-terminal sinks) and non-terminal cycle traps in O(V + E).
    deadlock_set = set(explicit_deadlock)
    trap_set = set(explicit_trap)

    can_reach_terminal: set[str] = set(terminal_set)
    rev_q: deque[str] = deque(terminal_set)
    while rev_q:
        cur = rev_q.popleft()
        for prev_id in rev_adj.get(cur, ()):
            if prev_id not in can_reach_terminal:
                can_reach_terminal.add(prev_id)
                rev_q.append(prev_id)

    for node in ordered_nodes:
        nid = node["id"]
        if nid in terminal_set:
            continue
        outs = out_adj.get(nid, [])
        if not outs:
            if nid in failing_set or not normalized_edges or bool(terminal_set):
                deadlock_set.add(nid)
        elif terminal_set and nid not in can_reach_terminal:
            trap_set.add(nid)

    # Compute shortest counterexample path via O(V + E) BFS on normalized graph.
    ce_edges = _bfs_shortest_counterexample(
        initial_id=initial_id,
        failing_set=failing_set,
        edges=normalized_edges,
        fallback_ce_edges=list(raw_graph.get("counterexample_edges") or []),
        id_map=id_map,
    )

    return _NormalizedGraph(
        nodes=ordered_nodes,
        edges=normalized_edges,
        initial=initial_id,
        terminal=terminal_set,
        failing=failing_set,
        deadlock=deadlock_set,
        cycle_trap=trap_set,
        ce_edges=ce_edges,
    )


def _bfs_shortest_counterexample(
    *,
    initial_id: str,
    failing_set: set[str],
    edges: list[dict[str, Any]],
    fallback_ce_edges: list[dict[str, Any]],
    id_map: dict[str, str],
) -> list[dict[str, Any]]:
    if failing_set:
        if initial_id in failing_set:
            return []
        adj: dict[str, list[dict[str, Any]]] = {}
        for edge in edges:
            adj.setdefault(edge["from"], []).append(edge)

        visited: set[str] = {initial_id}
        parent: dict[str, tuple[str, dict[str, Any]]] = {}
        queue: deque[str] = deque([initial_id])
        target_id: str | None = None

        while queue:
            cur = queue.popleft()
            for edge in adj.get(cur, ()):
                nxt = edge["to"]
                if nxt in visited:
                    continue
                visited.add(nxt)
                parent[nxt] = (cur, edge)
                if nxt in failing_set:
                    target_id = nxt
                    break
                queue.append(nxt)
            if target_id is not None:
                break

        if target_id is not None:
            path: list[dict[str, Any]] = []
            cur = target_id
            while cur != initial_id:
                prev_id, edge = parent[cur]
                path.append(
                    {
                        "from": edge["from"],
                        "to": edge["to"],
                        "source": edge["from"],
                        "target": edge["to"],
                        "action": edge["action"],
                        "label": edge["label"],
                    }
                )
                cur = prev_id
            path.reverse()
            return path

    if fallback_ce_edges:
        out: list[dict[str, Any]] = []
        for edge in fallback_ce_edges:
            u_raw, v_raw, lbl = _extract_edge_endpoints(edge)
            if not u_raw or not v_raw:
                continue
            u = id_map.get(u_raw, _SAFE_ID_CHAR_RE.sub("_", u_raw))
            v = id_map.get(v_raw, _SAFE_ID_CHAR_RE.sub("_", v_raw))
            clean_lbl = _sanitize_label_text(lbl)
            out.append(
                {
                    "from": u,
                    "to": v,
                    "source": u,
                    "target": v,
                    "action": clean_lbl,
                    "label": clean_lbl,
                }
            )
        return out

    return []


def shortest_counterexample_path(state_graph: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return the shortest counterexample transition path via O(V + E) BFS."""
    if not state_graph:
        return []
    graph = _normalize_graph_input(state_graph)
    return list(graph.ce_edges)


def _node_tag_suffix(node_id: str, graph: _NormalizedGraph) -> str:
    tags: list[str] = []
    if node_id in graph.failing:
        tags.append(".breaks")
    if node_id in graph.deadlock:
        tags.append("DEADLOCK")
    elif node_id in graph.cycle_trap:
        tags.append("CYCLE_TRAP")
    if node_id in graph.terminal:
        tags.append("TERMINAL")
    return f" [{' | '.join(tags)}]" if tags else ""


def _render_flowchart(graph: _NormalizedGraph) -> str:
    lines: list[str] = [
        "flowchart TD",
        "    classDef init fill:#e8f5e9,stroke:#2e7d32,stroke-width:2px",
        "    classDef terminal fill:#e3f2fd,stroke:#1565c0,stroke-width:2px",
        "    classDef deadlock fill:#fff3e0,stroke:#ef6c00,stroke-width:2px",
        "    classDef trap fill:#fce4ec,stroke:#ad1457,stroke-width:2px",
        "    classDef breaks fill:#ffebee,stroke:#c62828,stroke-width:3px,color:#b71c1c",
    ]

    for node in graph.nodes:
        nid = node["id"]
        suffix = _node_tag_suffix(nid, graph)
        label = _sanitize_label_text(f"{node['label']}{suffix}")
        lines.append(f'    {nid}["{label}"]')

    ce_keys = {(e["from"], e["to"], e["action"]) for e in graph.ce_edges}
    ce_link_indices: list[int] = []
    for idx, edge in enumerate(graph.edges):
        key = (edge["from"], edge["to"], edge["action"])
        is_ce = key in ce_keys or (not ce_keys and bool(edge.get("is_counterexample")))
        edge_label = (
            f"{edge['label']} [COUNTEREXAMPLE]" if is_ce else edge["label"]
        )
        edge_label = _sanitize_label_text(edge_label)
        lines.append(f'    {edge["from"]} -->|"{edge_label}"| {edge["to"]}')
        if is_ce:
            ce_link_indices.append(idx)

    lines.append(f"    class {graph.initial} init")
    for nid in sorted(graph.terminal):
        lines.append(f"    class {nid} terminal")
    for nid in sorted(graph.deadlock):
        lines.append(f"    class {nid} deadlock")
    for nid in sorted(graph.cycle_trap):
        lines.append(f"    class {nid} trap")
    for nid in sorted(graph.failing):
        lines.append(f"    class {nid} breaks")
    for link_idx in ce_link_indices:
        lines.append(f"    linkStyle {link_idx} stroke:#c62828,stroke-width:3px,color:#c62828")

    return "\n".join(lines) + "\n"


def _render_state_diagram_v2(graph: _NormalizedGraph) -> str:
    lines: list[str] = [
        "stateDiagram-v2",
        "    classDef init fill:#e8f5e9,stroke:#2e7d32,stroke-width:2px",
        "    classDef terminal fill:#e3f2fd,stroke:#1565c0,stroke-width:2px",
        "    classDef deadlock fill:#fff3e0,stroke:#ef6c00,stroke-width:2px",
        "    classDef trap fill:#fce4ec,stroke:#ad1457,stroke-width:2px",
        "    classDef breaks fill:#ffebee,stroke:#c62828,stroke-width:3px,color:#b71c1c",
        f"    [*] --> {graph.initial}",
    ]

    for node in graph.nodes:
        nid = node["id"]
        suffix = _node_tag_suffix(nid, graph)
        label = _sanitize_label_text(f"{node['label']}{suffix}")
        lines.append(f'    state "{label}" as {nid}')

    ce_keys = {(e["from"], e["to"], e["action"]) for e in graph.ce_edges}
    for edge in graph.edges:
        key = (edge["from"], edge["to"], edge["action"])
        is_ce = key in ce_keys or (not ce_keys and bool(edge.get("is_counterexample")))
        edge_label = (
            f"[COUNTEREXAMPLE] {edge['label']}" if is_ce else edge["label"]
        )
        edge_label = _sanitize_label_text(edge_label).replace(":", ";")
        lines.append(f"    {edge['from']} --> {edge['to']} : {edge_label}")

    for nid in sorted(graph.terminal):
        lines.append(f"    {nid} --> [*]")

    lines.append(f"    class {graph.initial} init")
    for nid in sorted(graph.terminal):
        lines.append(f"    class {nid} terminal")
    for nid in sorted(graph.deadlock):
        lines.append(f"    class {nid} deadlock")
    for nid in sorted(graph.cycle_trap):
        lines.append(f"    class {nid} trap")
    for nid in sorted(graph.failing):
        lines.append(f"    class {nid} breaks")

    return "\n".join(lines) + "\n"


def render_mermaid_statechart(
    result: TriadCheckResult | Mapping[str, Any],
    *,
    diagram_type: Literal["stateDiagram-v2", "flowchart"] = "flowchart",
) -> str:
    """Render a deterministic O(V + E) Mermaid statechart from a TriadCheckResult or graph dict."""
    if diagram_type not in ("stateDiagram-v2", "flowchart"):
        raise ValueError(
            f"Unsupported diagram_type {diagram_type!r}; expected 'stateDiagram-v2' or 'flowchart'."
        )
    graph = _normalize_graph_input(result)
    if diagram_type == "stateDiagram-v2":
        return _render_state_diagram_v2(graph)
    return _render_flowchart(graph)


def _check_balanced_brackets(text: str) -> list[str]:
    errors: list[str] = []
    pairs = {"[": "]", "(": ")", "{": "}"}
    closing_to_open = {v: k for k, v in pairs.items()}
    stack: list[str] = []
    for ch in text:
        if ch in pairs:
            stack.append(ch)
        elif ch in closing_to_open:
            expected = closing_to_open[ch]
            if not stack or stack[-1] != expected:
                errors.append(f"Unbalanced bracket {ch!r} in Mermaid output.")
                return errors
            stack.pop()
    if stack:
        errors.append(f"Unclosed bracket {stack[-1]!r} in Mermaid output.")
    return errors


def validate_mermaid_syntax(mermaid_text: str) -> list[str]:
    """Validate generated Mermaid statechart/flowchart text for structural safety."""
    errors: list[str] = []
    if not mermaid_text or not mermaid_text.strip():
        return ["Mermaid text is empty."]

    if _HTML_TAG_RE.search(mermaid_text):
        errors.append("Mermaid output contains raw HTML tags (<...>).")

    lines = [ln.rstrip() for ln in mermaid_text.splitlines()]
    content_lines = [ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("%%")]
    if not content_lines:
        return ["Mermaid output contains no diagram content."]

    header = content_lines[0]
    if not _HEADER_RE.match(header):
        errors.append(
            f"Invalid Mermaid header {header!r}; expected 'stateDiagram-v2' or 'flowchart <DIR>'."
        )

    is_state_diagram = header.startswith("stateDiagram-v2")
    body_lines = content_lines[1:]
    has_node_or_transition = False

    for line_no, raw_line in enumerate(body_lines, start=2):
        if raw_line.count('"') % 2 != 0:
            errors.append(f"Line {line_no} has unbalanced double quotes: {raw_line!r}")
            continue

        unquoted = _QUOTED_STR_RE.sub('""', raw_line)
        if raw_line.startswith(("classDef ", "class ", "linkStyle ", "style ", "direction ")):
            continue

        if (
            "-->" in unquoted
            or "->" in unquoted
            or "---" in unquoted
            or re.match(r"^[A-Za-z_][A-Za-z0-9_]*\s*[\[\(\{]", unquoted)
            or raw_line.startswith("state ")
        ):
            has_node_or_transition = True

        # For stateDiagram-v2, transition descriptions follow ':'; check identifier tokens before ':'.
        ident_region = unquoted.split(":", 1)[0] if is_state_diagram else unquoted
        ident_no_special = ident_region.replace("[*]", "INIT").replace('""', "")
        errors.extend(_check_balanced_brackets(ident_no_special))

        if "(" in ident_no_special or ")" in ident_no_special:
            # Allow empty wrapper parens left after quote stripping such as id([]) or id(()).
            stripped_wrappers = ident_no_special.replace("([])", "").replace("(())", "")
            if "(" in stripped_wrappers or ")" in stripped_wrappers:
                errors.append(
                    f"Line {line_no} contains unquoted parentheses in node identifier/label: {raw_line!r}"
                )

    if not has_node_or_transition:
        errors.append("Mermaid diagram declares zero nodes or transitions.")

    return errors


__all__ = [
    "render_mermaid_statechart",
    "shortest_counterexample_path",
    "validate_mermaid_syntax",
]
