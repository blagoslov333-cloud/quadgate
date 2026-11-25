"""Comprehensive TDD tests for Pillar 3 persistent state_edges and healing bridge."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from quadgate.contracts import (
    EdgeType,
    GateEvent,
    IndexedGist,
    StateEdge,
)
from quadgate.index.cochange import CoChangeGraph
from quadgate.index.state_graph import StateGraphStore
from quadgate.kernel.healing import SelfHealingEngine

# ---------------------------------------------------------------------------
# 1. StateEdge Contract and Enum Invariants
# ---------------------------------------------------------------------------


def test_edge_type_enum_values() -> None:
    """EdgeType enum conforms strictly to frozen contract."""
    assert EdgeType.IMPORTS.value == "imports"
    assert EdgeType.COCHANGE.value == "cochange"
    assert EdgeType.MISS_EVENT.value == "miss_event"
    assert EdgeType.FACT_REF.value == "fact_ref"
    assert EdgeType.CALLS_HINT.value == "calls_hint"


def test_state_edge_contract_validation() -> None:
    """StateEdge model forbids extra fields and enforces bounds."""
    edge = StateEdge(
        workspace_hash="ws1",
        src_node="quadgate/index/state_graph.py",
        dst_node="quadgate/contracts.py",
        edge_type=EdgeType.IMPORTS,
        weight=1.0,
        evidence_count=1,
        updated_at_ns=1_000,
    )
    assert edge.workspace_hash == "ws1"
    assert edge.weight == 1.0
    assert edge.evidence_count == 1
    assert edge.expires_at_ns is None

    # extra='forbid'
    with pytest.raises(ValidationError):
        StateEdge(
            workspace_hash="ws1",
            src_node="a",
            dst_node="b",
            edge_type=EdgeType.IMPORTS,
            unknown_field="invalid",  # type: ignore[call-arg]
        )

    # weight ge=0.0
    with pytest.raises(ValidationError):
        StateEdge(
            workspace_hash="ws1",
            src_node="a",
            dst_node="b",
            weight=-0.1,
        )

    # evidence_count ge=1
    with pytest.raises(ValidationError):
        StateEdge(
            workspace_hash="ws1",
            src_node="a",
            dst_node="b",
            evidence_count=0,
        )


# ---------------------------------------------------------------------------
# 2. Idempotent Upsert and Reinforcement
# ---------------------------------------------------------------------------


def test_upsert_edge_idempotent_and_reinforce(tmp_path: Path) -> None:
    """upsert_edge idempotently creates, updates, and reinforces edges."""
    db_file = tmp_path / "pass0.db"
    store = StateGraphStore(db_file)
    store.fts_store.initialize()

    ws = "test_ws_1"
    now_ns = 1_000_000_000

    # 1. First upsert
    edge1 = store.upsert_edge(
        ws,
        "src/a.py",
        "src/b.py",
        EdgeType.IMPORTS,
        weight=0.8,
        evidence_count=1,
        updated_at_ns=now_ns,
    )
    assert edge1.workspace_hash == ws
    assert edge1.src_node == "src/a.py"
    assert edge1.dst_node == "src/b.py"
    assert edge1.edge_type == EdgeType.IMPORTS
    assert edge1.weight == 0.8
    assert edge1.evidence_count == 1

    # Check workspace_meta synced
    conn = store.fts_store._ensure_initialized()
    meta_row = conn.execute(
        "SELECT edge_count FROM workspace_meta WHERE workspace_hash = ?", (ws,)
    ).fetchone()
    assert meta_row is not None
    assert meta_row[0] == 1

    # 2. Non-reinforcing update overwrites weight/evidence
    edge2 = store.upsert_edge(
        ws,
        "src/a.py",
        "src/b.py",
        EdgeType.IMPORTS,
        weight=0.9,
        reinforce=False,
        evidence_count=2,
        updated_at_ns=now_ns + 100,
    )
    assert edge2.weight == 0.9
    assert edge2.evidence_count == 2
    assert edge2.updated_at_ns == now_ns + 100

    # Meta count remains 1
    meta_row = conn.execute(
        "SELECT edge_count FROM workspace_meta WHERE workspace_hash = ?", (ws,)
    ).fetchone()
    assert meta_row is not None
    assert meta_row[0] == 1

    # 3. Reinforcing update increments evidence_count by 1
    edge3 = store.upsert_edge(
        ws,
        "src/a.py",
        "src/b.py",
        EdgeType.IMPORTS,
        weight=0.95,
        reinforce=True,
        updated_at_ns=now_ns + 200,
    )
    assert edge3.evidence_count == 3
    assert edge3.weight == 0.95
    assert edge3.updated_at_ns == now_ns + 200

    store.close()


def test_upsert_edges_batch_transactional(tmp_path: Path) -> None:
    """upsert_edges batch transactional upsert updates edges and workspace_meta."""
    db_file = tmp_path / "pass0.db"
    store = StateGraphStore(db_file)
    store.fts_store.initialize()

    ws = "ws_batch"
    edges = [
        StateEdge(
            workspace_hash=ws,
            src_node=f"node_{i}.py",
            dst_node=f"node_{i+1}.py",
            edge_type=EdgeType.COCHANGE,
            weight=0.5 + (i * 0.1),
            evidence_count=1,
            updated_at_ns=1_000,
        )
        for i in range(5)
    ]

    count = store.upsert_edges(edges, reinforce=False)
    assert count == 5

    conn = store.fts_store._ensure_initialized()
    meta_row = conn.execute(
        "SELECT edge_count FROM workspace_meta WHERE workspace_hash = ?", (ws,)
    ).fetchone()
    assert meta_row is not None
    assert meta_row[0] == 5

    # Re-upsert with reinforce=True
    count2 = store.upsert_edges(edges, reinforce=True)
    assert count2 == 5

    neighbors = store.get_neighbors(ws, "node_0.py", direction="out")
    assert len(neighbors) == 1
    assert neighbors[0].evidence_count == 2

    store.close()


# ---------------------------------------------------------------------------
# 3. Directional Neighbor Queries and Ordering
# ---------------------------------------------------------------------------


def test_get_neighbors_directional_and_ordering(tmp_path: Path) -> None:
    """get_neighbors supports 'out', 'in', 'both', filters expired, and sorts deterministically."""
    db_file = tmp_path / "pass0.db"
    store = StateGraphStore(db_file)
    store.fts_store.initialize()

    ws = "ws_dir"
    now_ns = 1_000_000_000

    # Setup graph:
    # A -> B (imports, w=0.9, ev=2)
    # A -> C (imports, w=0.9, ev=1)
    # D -> A (cochange, w=0.8, ev=3)
    # A -> E (miss_event, w=0.95, expired at now_ns - 100)
    # A -> F (calls_hint, w=0.7, unexpired at now_ns + 1000)

    store.upsert_edge(
        ws, "A", "B", EdgeType.IMPORTS, weight=0.9, evidence_count=2, updated_at_ns=now_ns
    )
    store.upsert_edge(
        ws, "A", "C", EdgeType.IMPORTS, weight=0.9, evidence_count=1, updated_at_ns=now_ns
    )
    store.upsert_edge(
        ws, "D", "A", EdgeType.COCHANGE, weight=0.8, evidence_count=3, updated_at_ns=now_ns
    )
    store.upsert_edge(
        ws,
        "A",
        "E",
        EdgeType.MISS_EVENT,
        weight=0.95,
        evidence_count=5,
        updated_at_ns=now_ns - 200,
        expires_at_ns=now_ns - 100,  # EXPIRED
    )
    store.upsert_edge(
        ws,
        "A",
        "F",
        EdgeType.CALLS_HINT,
        weight=0.7,
        evidence_count=1,
        updated_at_ns=now_ns,
        expires_at_ns=now_ns + 1000,  # ACTIVE
    )

    # 1. OUT direction for A (excludes expired E, includes B, C, F)
    out_edges = store.get_neighbors(ws, "A", direction="out", now_ns=now_ns)
    assert len(out_edges) == 3
    # Check deterministic order: weight DESC, evidence_count DESC, dst_node ASC, src_node ASC
    # Weights: B(0.9, ev=2), C(0.9, ev=1), F(0.7, ev=1)
    assert [e.dst_node for e in out_edges] == ["B", "C", "F"]

    # 2. IN direction for A (includes D)
    in_edges = store.get_neighbors(ws, "A", direction="in", now_ns=now_ns)
    assert len(in_edges) == 1
    assert in_edges[0].src_node == "D"
    assert in_edges[0].dst_node == "A"

    # 3. BOTH direction for A (B, C, D, F)
    both_edges = store.get_neighbors(ws, "A", direction="both", now_ns=now_ns)
    assert len(both_edges) == 4
    # Weights: B(0.9, ev=2), C(0.9, ev=1), D(0.8, ev=3), F(0.7, ev=1)
    assert [(e.src_node, e.dst_node) for e in both_edges] == [
        ("A", "B"),
        ("A", "C"),
        ("D", "A"),
        ("A", "F"),
    ]

    # 4. Filter min_weight
    high_weight = store.get_neighbors(ws, "A", direction="both", min_weight=0.85, now_ns=now_ns)
    assert len(high_weight) == 2
    assert [e.dst_node for e in high_weight] == ["B", "C"]

    # 5. Filter edge_types
    imports_only = store.get_neighbors(
        ws, "A", direction="both", edge_types=[EdgeType.IMPORTS], now_ns=now_ns
    )
    assert len(imports_only) == 2
    assert [e.dst_node for e in imports_only] == ["B", "C"]

    # 6. Invalid direction raises ValueError
    with pytest.raises(ValueError, match="direction"):
        store.get_neighbors(ws, "A", direction="sideways")

    store.close()


def test_delete_expired_edges(tmp_path: Path) -> None:
    """delete_expired_edges purges expired rows and refreshes workspace_meta."""
    db_file = tmp_path / "pass0.db"
    store = StateGraphStore(db_file)
    store.fts_store.initialize()

    ws = "ws_expire"
    now_ns = 5_000_000

    # 1 active unexpired, 1 active with future expiry, 2 expired
    store.upsert_edge(ws, "A", "B", EdgeType.IMPORTS, expires_at_ns=None)
    store.upsert_edge(ws, "A", "C", EdgeType.IMPORTS, expires_at_ns=now_ns + 1000)
    store.upsert_edge(ws, "A", "D", EdgeType.IMPORTS, expires_at_ns=now_ns - 500)
    store.upsert_edge(ws, "A", "E", EdgeType.IMPORTS, expires_at_ns=now_ns)

    deleted = store.delete_expired_edges(now_ns=now_ns)
    assert deleted == 2

    # Verify only A->B and A->C remain
    active = store.get_neighbors(ws, "A", direction="out", now_ns=now_ns)
    assert len(active) == 2
    assert {e.dst_node for e in active} == {"B", "C"}

    # Verify workspace_meta edge_count updated to 2
    conn = store.fts_store._ensure_initialized()
    meta_row = conn.execute(
        "SELECT edge_count FROM workspace_meta WHERE workspace_hash = ?", (ws,)
    ).fetchone()
    assert meta_row is not None
    assert meta_row[0] == 2

    store.close()


# ---------------------------------------------------------------------------
# 4. AST Import and Git Co-Change Persistence Across Restart
# ---------------------------------------------------------------------------


def test_sync_import_edges_across_db_restart(tmp_path: Path) -> None:
    """sync_import_edges persists AST imports and survives store restart."""
    db_file = tmp_path / "pass0.db"
    store = StateGraphStore(db_file)
    store.fts_store.initialize()

    ws = "ws_ast"
    gists = [
        IndexedGist(
            workspace_hash=ws,
            rel_path="pkg/mod_a.py",
            content_hash="h1",
            language="python",
            semantic_gist="Module A",
            imports=["pkg/mod_b.py", "pkg/mod_c.py", "pkg/mod_a.py"],  # self-loop included
        ),
        IndexedGist(
            workspace_hash=ws,
            rel_path="pkg/mod_b.py",
            content_hash="h2",
            language="python",
            semantic_gist="Module B",
            imports=["pkg/mod_c.py"],
        ),
    ]

    count = store.sync_import_edges(ws, gists, weight=1.0)
    assert count == 3  # (A->B, A->C, B->C), self-loop (A->A) skipped

    # Close and reopen store
    store.close()
    reopened = StateGraphStore(db_file)
    reopened.fts_store.initialize()

    edges_a = reopened.get_neighbors(ws, "pkg/mod_a.py", direction="out")
    assert len(edges_a) == 2
    assert {e.dst_node for e in edges_a} == {"pkg/mod_b.py", "pkg/mod_c.py"}
    assert all(e.edge_type == EdgeType.IMPORTS for e in edges_a)

    reopened.close()


def test_cochange_export_strong_pairs_and_sync(tmp_path: Path) -> None:
    """CoChangeGraph exports strong pairs (w > 0.40) and sync_cochange_edges persists them."""
    # Simulate git log text with 4 files:
    # A and B co-change in 8 of 10 commits -> w(A, B) = 0.80
    # A and C co-change in 4 of 10 commits -> w(A, C) = 0.40 (not strictly > 0.40)
    # A and D co-change in 5 of 10 commits -> w(A, D) = 0.50 (> 0.40)
    # B and D co-change in 1 of 10 commits -> w(B, D) = 0.10

    raw_log = """
__QG_COMMIT__
pkg/a.py
pkg/b.py
pkg/c.py
pkg/d.py
__QG_COMMIT__
pkg/a.py
pkg/b.py
pkg/c.py
pkg/d.py
__QG_COMMIT__
pkg/a.py
pkg/b.py
pkg/c.py
pkg/d.py
__QG_COMMIT__
pkg/a.py
pkg/b.py
pkg/c.py
pkg/d.py
__QG_COMMIT__
pkg/a.py
pkg/b.py
pkg/d.py
__QG_COMMIT__
pkg/a.py
pkg/b.py
__QG_COMMIT__
pkg/a.py
pkg/b.py
__QG_COMMIT__
pkg/a.py
pkg/b.py
__QG_COMMIT__
pkg/a.py
__QG_COMMIT__
pkg/a.py
"""
    graph = CoChangeGraph(tmp_path)
    weights = graph.build_from_log_text(raw_log)
    assert len(weights) > 0

    # Pair weights for A:
    # A commit count = 10
    # shared(A, B) = 8 -> 0.8
    # shared(A, C) = 4 -> 0.4
    # shared(A, D) = 5 -> 0.5
    assert graph.weight("pkg/a.py", "pkg/b.py") == 0.8
    assert graph.weight("pkg/a.py", "pkg/c.py") == 0.4
    assert graph.weight("pkg/a.py", "pkg/d.py") == 0.5

    # Export strong pairs strictly > 0.40
    strong_pairs = graph.export_strong_pairs(min_weight=0.40)
    # Ensure w > 0.40 strictly
    for src, dst, w in strong_pairs:
        assert w > 0.40
        assert src != dst

    # pkg/a.py -> pkg/c.py (weight 0.40) MUST NOT be present
    assert not any(src == "pkg/a.py" and dst == "pkg/c.py" for src, dst, _ in strong_pairs)
    # pkg/a.py -> pkg/b.py (0.80) and pkg/a.py -> pkg/d.py (0.50) MUST be present
    assert any(src == "pkg/a.py" and dst == "pkg/b.py" for src, dst, _ in strong_pairs)
    assert any(src == "pkg/a.py" and dst == "pkg/d.py" for src, dst, _ in strong_pairs)

    # Persist via StateGraphStore
    db_file = tmp_path / "pass0.db"
    store = StateGraphStore(db_file)
    store.fts_store.initialize()

    ws = "ws_cochange"
    persisted = store.sync_cochange_edges(ws, strong_pairs, min_weight=0.40)
    assert persisted == len(strong_pairs)

    # Verify across restart
    store.close()
    reopened = StateGraphStore(db_file)
    reopened.fts_store.initialize()

    a_neighbors = reopened.get_neighbors(
        ws, "pkg/a.py", direction="out", edge_types=[EdgeType.COCHANGE]
    )
    assert len(a_neighbors) >= 2
    assert all(e.weight > 0.40 for e in a_neighbors)

    reopened.close()


# ---------------------------------------------------------------------------
# 5. Miss Event Reinforcement & SelfHealingEngine Bridge
# ---------------------------------------------------------------------------


def test_record_miss_edge_smooth_weight_scaling(tmp_path: Path) -> None:
    """record_miss_edge reinforces weight = min(1.0, 0.4 + 0.2 * count)."""
    db_file = tmp_path / "pass0.db"
    store = StateGraphStore(db_file)
    store.fts_store.initialize()

    ws = "ws_miss"

    # Self-loop returns None
    assert store.record_miss_edge(ws, "src/foo.py", "src/foo.py") is None

    # Strike 1: evidence_count=1 -> weight = min(1.0, 0.4 + 0.2 * 1) = 0.6
    e1 = store.record_miss_edge(ws, "src/a.py", "src/b.py")
    assert e1 is not None
    assert e1.edge_type == EdgeType.MISS_EVENT
    assert e1.evidence_count == 1
    assert pytest.approx(e1.weight, 1e-4) == 0.6

    # Strike 2: evidence_count=2 -> weight = min(1.0, 0.4 + 0.2 * 2) = 0.8
    e2 = store.record_miss_edge(ws, "src/a.py", "src/b.py")
    assert e2 is not None
    assert e2.evidence_count == 2
    assert pytest.approx(e2.weight, 1e-4) == 0.8

    # Strike 3: evidence_count=3 -> weight = min(1.0, 0.4 + 0.2 * 3) = 1.0
    e3 = store.record_miss_edge(ws, "src/a.py", "src/b.py")
    assert e3 is not None
    assert e3.evidence_count == 3
    assert pytest.approx(e3.weight, 1e-4) == 1.0

    # Strike 4: evidence_count=4 -> capped at 1.0
    e4 = store.record_miss_edge(ws, "src/a.py", "src/b.py")
    assert e4 is not None
    assert e4.evidence_count == 4
    assert pytest.approx(e4.weight, 1e-4) == 1.0

    store.close()


@pytest.mark.asyncio
async def test_self_healing_engine_bridges_miss_events_to_state_graph(tmp_path: Path) -> None:
    """SelfHealingEngine records miss_event state_edges while leaving raw read/grep unblocked."""
    db_file = tmp_path / "pass0.db"
    state_graph = StateGraphStore(db_file)
    state_graph.fts_store.initialize()

    ws_root = tmp_path / "workspace"
    ws_root.mkdir()
    (ws_root / "src").mkdir()
    (ws_root / "src" / "alpha.py").write_text("x = 1\n", encoding="utf-8")
    (ws_root / "src" / "beta.py").write_text("y = 2\n", encoding="utf-8")

    healing = SelfHealingEngine(
        db_path=tmp_path / "healing.db",
        workspace_root=ws_root,
        state_graph=state_graph,
    )

    ws_hash = healing._default_ws_hash if hasattr(healing, "_default_ws_hash") else None
    if ws_hash is None:
        _, ws_hash = healing._resolve_workspace(ws_root)

    session_id = "session_test_bridge"

    # 1. record_context_miss directly bridges to state_graph
    await healing.record_context_miss(
        session_id=session_id,
        hinted_paths=["src/alpha.py"],
        opened_path="src/beta.py",
        workspace_root=ws_root,
    )

    miss_edges = state_graph.get_neighbors(
        ws_hash, "src/alpha.py", direction="out", edge_types=[EdgeType.MISS_EVENT]
    )
    assert len(miss_edges) == 1
    assert miss_edges[0].dst_node == "src/beta.py"
    assert miss_edges[0].evidence_count == 1
    assert pytest.approx(miss_edges[0].weight, 1e-4) == 0.6

    # 2. observe_tool_event:
    # First: seed session_hints
    healing.record_turn1_hints(session_id, ws_root, ["src/alpha.py"])

    # Raw read event: unblocked, records session_reads but no new miss link yet
    read_event = GateEvent(
        session_id=session_id,
        tool_name="read_file",
        tool_args={"target_file": "src/beta.py"},
        workspace_root=str(ws_root),
    )
    links_from_read = await healing.observe_tool_event(read_event)
    assert links_from_read == []

    # State graph edge remains evidence_count=1
    miss_edges = state_graph.get_neighbors(
        ws_hash, "src/alpha.py", direction="out", edge_types=[EdgeType.MISS_EVENT]
    )
    assert len(miss_edges) == 1
    assert miss_edges[0].evidence_count == 1

    # Mutation event on previously un-hinted read file -> triggers miss reinforcement!
    mutate_event = GateEvent(
        session_id=session_id,
        tool_name="edit_file",
        tool_args={"target_file": "src/beta.py", "content": "y = 3\n"},
        workspace_root=str(ws_root),
    )
    links_from_mutate = await healing.observe_tool_event(mutate_event)
    assert ("src/alpha.py", "src/beta.py") in links_from_mutate

    # State graph edge reinforced: evidence_count=2, weight=0.8
    miss_edges = state_graph.get_neighbors(
        ws_hash, "src/alpha.py", direction="out", edge_types=[EdgeType.MISS_EVENT]
    )
    assert len(miss_edges) == 1
    assert miss_edges[0].evidence_count == 2
    assert pytest.approx(miss_edges[0].weight, 1e-4) == 0.8

    healing.close()
    state_graph.close()


def test_self_healing_engine_backward_compatible_without_state_graph(tmp_path: Path) -> None:
    """SelfHealingEngine operates without state_graph parameter without error."""
    healing = SelfHealingEngine(db_path=tmp_path / "healing_legacy.db")
    assert healing.state_graph is None
    healing.close()


# ---------------------------------------------------------------------------
# 6. TTL Eviction Cleans Orphaned State Edges
# ---------------------------------------------------------------------------


def test_evict_expired_cleans_state_edges(tmp_path: Path) -> None:
    """SqliteFtsStore.evict_expired removes orphaned state_edges alongside bi_temporal_facts."""
    db_file = tmp_path / "pass0.db"
    store = StateGraphStore(db_file)
    store.fts_store.initialize()

    ws_expired = "ws_to_evict"
    ws_pinned = "ws_pinned"
    now_ns = 1_000_000_000_000_000

    # Add edges to ws_to_evict
    store.upsert_edge(ws_expired, "A.py", "B.py", EdgeType.IMPORTS)
    store.upsert_edge(ws_expired, "B.py", "C.py", EdgeType.COCHANGE)

    # Add edges to ws_pinned
    store.upsert_edge(ws_pinned, "X.py", "Y.py", EdgeType.IMPORTS)

    # Pin ws_pinned
    conn = store.fts_store._ensure_initialized()
    conn.execute("UPDATE workspace_meta SET pinned = 1 WHERE workspace_hash = ?", (ws_pinned,))
    # Set ws_to_evict last_accessed to 60 days ago
    sixty_days_ns = 60 * 86_400_000_000_000
    conn.execute(
        "UPDATE workspace_meta SET last_accessed_ns = ? WHERE workspace_hash = ?",
        (now_ns - sixty_days_ns, ws_expired),
    )

    # Also add an edge with explicit expired TTL in pinned workspace
    store.upsert_edge(
        ws_pinned,
        "X.py",
        "Z.py",
        EdgeType.MISS_EVENT,
        expires_at_ns=now_ns - 1000,
    )

    # Run eviction
    stats = store.fts_store.evict_expired(now_ns=now_ns, ttl_days_override=30)
    assert stats["purged_workspaces"] >= 1
    assert stats["purged_edges"] >= 3  # 2 from expired workspace + 1 expired edge in pinned ws

    # Verify ws_expired has 0 edges
    remaining_expired = store.get_neighbors(ws_expired, "A.py", direction="both")
    assert len(remaining_expired) == 0

    # Verify ws_pinned retained active edge X.py -> Y.py
    pinned_active = store.get_neighbors(ws_pinned, "X.py", direction="out", now_ns=now_ns)
    assert len(pinned_active) == 1
    assert pinned_active[0].dst_node == "Y.py"

    store.close()
