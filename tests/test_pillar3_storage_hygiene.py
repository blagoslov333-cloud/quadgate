"""Comprehensive unit and TDD tests for Pillar 3 Pass-0 Storage Hygiene and Stage 0 Contracts."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest
from pydantic import ValidationError

from quadgate.contracts import (
    BiTemporalFact,
    ContextSliceBundle,
    ContextSliceItem,
    EdgeType,
    IndexCompactionReport,
    IndexedGist,
    SliceTier,
    StateDeltaCapsule,
    StateEdge,
    TrigramMode,
    TrustTier,
    WorkspaceStorageStats,
)
from quadgate.index.ast_gists import AstGistIndexer, extract_import_edges
from quadgate.index.sqlite_fts import SqliteFtsStore

# ---------------------------------------------------------------------------
# Stage 0 Contract Freeze Tests
# ---------------------------------------------------------------------------


def test_stage0_enum_values() -> None:
    """Verify StrEnum values for all Stage 0 enums."""
    assert [m.value for m in TrigramMode] == ["bounded", "off", "full"]
    assert [t.value for t in TrustTier] == [
        "tier1_verified",
        "tier2_internal",
        "tier3_untrusted_data",
    ]
    assert [e.value for e in EdgeType] == [
        "imports",
        "cochange",
        "miss_event",
        "fact_ref",
        "calls_hint",
    ]
    assert [s.value for s in SliceTier] == ["full", "compact", "skeleton"]
    assert isinstance(TrigramMode.BOUNDED, str)
    assert isinstance(TrustTier.TIER1_VERIFIED, str)
    assert isinstance(EdgeType.IMPORTS, str)
    assert isinstance(SliceTier.FULL, str)


def test_stage0_models_extra_forbid() -> None:
    """Ensure all Stage 0 models enforce extra='forbid'."""
    with pytest.raises(ValidationError):
        WorkspaceStorageStats(
            workspace_hash="ws1",
            forbidden_extra_field="disallowed",  # type: ignore[call-arg]
        )

    with pytest.raises(ValidationError):
        IndexCompactionReport(
            forbidden_field=123,  # type: ignore[call-arg]
        )

    with pytest.raises(ValidationError):
        BiTemporalFact(
            fact_id="f1",
            workspace_hash="ws1",
            subject_key="s1",
            predicate="p1",
            fact_text="text",
            illegal_extra=True,  # type: ignore[call-arg]
        )

    with pytest.raises(ValidationError):
        StateEdge(
            workspace_hash="ws1",
            src_node="a",
            dst_node="b",
            edge_type=EdgeType.IMPORTS,
            unknown_attr="fail",  # type: ignore[call-arg]
        )

    with pytest.raises(ValidationError):
        ContextSliceItem(
            rel_path="a.py",
            unknown=999,  # type: ignore[call-arg]
        )

    with pytest.raises(ValidationError):
        ContextSliceBundle(
            workspace_hash="ws1",
            extra_payload="rejected",  # type: ignore[call-arg]
        )

    with pytest.raises(ValidationError):
        StateDeltaCapsule(
            session_id="s1",
            workspace_hash="ws1",
            unknown="blocked",  # type: ignore[call-arg]
        )


def test_context_slice_bundle_bounds() -> None:
    """Verify ContextSliceBundle caps items at <= 32 and synchronizes candidate_count."""
    items = [ContextSliceItem(rel_path=f"file_{i}.py") for i in range(32)]
    bundle = ContextSliceBundle(workspace_hash="ws1", items=items)
    assert bundle.candidate_count == 32
    assert len(bundle.items) == 32

    # Reject > 32 items
    excess = [ContextSliceItem(rel_path=f"file_{i}.py") for i in range(33)]
    with pytest.raises(ValidationError):
        ContextSliceBundle(workspace_hash="ws1", items=excess)


# ---------------------------------------------------------------------------
# SQLite FTS Store Hygiene Tests
# ---------------------------------------------------------------------------


def test_sqlite_fts_initialize_incremental_vacuum_and_tables(tmp_path: Path) -> None:
    """Verify fresh DB initializes with auto_vacuum = INCREMENTAL and additive tables."""
    db_file = tmp_path / "fresh_pass0.db"
    store = SqliteFtsStore(db_file)
    store.initialize()

    conn = sqlite3.connect(db_file)
    auto_vac = conn.execute("PRAGMA auto_vacuum;").fetchone()[0]
    assert auto_vac == 2  # 2 == INCREMENTAL

    tables = {
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    assert "workspace_meta" in tables
    assert "bi_temporal_facts" in tables
    assert "state_edges" in tables
    assert "gists" in tables
    assert "gists_fts" in tables
    assert "gists_trigram" in tables

    indexes = {
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index'"
        ).fetchall()
    }
    assert "idx_workspace_meta_accessed" in indexes
    assert "idx_facts_active" in indexes
    assert "idx_facts_temporal" in indexes
    assert "idx_facts_hash" in indexes
    assert "idx_edges_src" in indexes
    assert "idx_edges_dst" in indexes

    conn.close()
    store.close()


def test_workspace_meta_registration_touch_and_pinning(tmp_path: Path) -> None:
    """Verify workspace_meta tracking, touch, pinning, and trigram mode setting."""
    db_file = tmp_path / "meta_test.db"
    with SqliteFtsStore(db_file) as store:
        store.register_workspace(
            "ws_alpha",
            workspace_root="/repos/alpha",
            trigram_mode=TrigramMode.BOUNDED,
            pinned=False,
            ttl_days=14,
        )

        stats = store.get_storage_stats()
        ws_stat = next(s for s in stats.workspaces if s.workspace_hash == "ws_alpha")
        assert ws_stat.workspace_root == "/repos/alpha"
        assert ws_stat.trigram_mode == TrigramMode.BOUNDED
        assert not ws_stat.pinned
        assert ws_stat.ttl_days == 14

        # Touch workspace
        future_ns = time.time_ns() + 1_000_000_000
        store.touch_workspace("ws_alpha", now_ns=future_ns)
        stats2 = store.get_storage_stats()
        ws_stat2 = next(s for s in stats2.workspaces if s.workspace_hash == "ws_alpha")
        assert ws_stat2.last_accessed_ns == future_ns

        # Set pinned
        store.set_workspace_pinned("ws_alpha", True)
        stats3 = store.get_storage_stats()
        ws_stat3 = next(s for s in stats3.workspaces if s.workspace_hash == "ws_alpha")
        assert ws_stat3.pinned

        # Switch trigram mode
        store.set_workspace_trigram_mode("ws_alpha", TrigramMode.OFF)
        stats4 = store.get_storage_stats()
        ws_stat4 = next(s for s in stats4.workspaces if s.workspace_hash == "ws_alpha")
        assert ws_stat4.trigram_mode == TrigramMode.OFF


def test_trigram_modes_off_bounded_full(tmp_path: Path) -> None:
    """Verify trigram_mode honoring: off omits rows, bounded truncates and caps, full indexes all."""
    db_file = tmp_path / "trigram_modes.db"
    with SqliteFtsStore(db_file) as store:
        conn = store._ensure_initialized()

        long_gist = "A" * 500
        long_symbols = [f"sym_{i}" for i in range(50)]

        # 1. Mode: OFF
        store.register_workspace("ws_off", trigram_mode=TrigramMode.OFF)
        store.upsert_gists(
            [
                IndexedGist(
                    workspace_hash="ws_off",
                    rel_path="mod.py",
                    content_hash="h1",
                    language="python",
                    semantic_gist=long_gist,
                    symbols=long_symbols,
                )
            ]
        )
        trigram_rows = conn.execute(
            "SELECT count(*) FROM gists_trigram t JOIN gists g ON g.id = t.rowid WHERE g.workspace_hash = 'ws_off'"
        ).fetchone()[0]
        assert trigram_rows == 0
        # FTS still works
        res = store.search_candidates("sym_1", "ws_off")
        assert len(res.gists) == 1

        # 2. Mode: BOUNDED
        store.register_workspace("ws_bounded", trigram_mode=TrigramMode.BOUNDED)
        store.upsert_gists(
            [
                IndexedGist(
                    workspace_hash="ws_bounded",
                    rel_path="bounded.py",
                    content_hash="h2",
                    language="python",
                    semantic_gist=long_gist,
                    symbols=long_symbols,
                )
            ]
        )
        trigram_data = conn.execute(
            "SELECT t.semantic_gist, t.symbols FROM gists_trigram t JOIN gists g ON g.id = t.rowid WHERE g.workspace_hash = 'ws_bounded'"
        ).fetchone()
        assert trigram_data is not None
        assert len(trigram_data[0]) <= 240
        assert len(trigram_data[1].split()) <= 32

        # 3. Mode: FULL
        store.register_workspace("ws_full", trigram_mode=TrigramMode.FULL)
        store.upsert_gists(
            [
                IndexedGist(
                    workspace_hash="ws_full",
                    rel_path="full.py",
                    content_hash="h3",
                    language="python",
                    semantic_gist=long_gist,
                    symbols=long_symbols,
                )
            ]
        )
        full_data = conn.execute(
            "SELECT t.semantic_gist, t.symbols FROM gists_trigram t JOIN gists g ON g.id = t.rowid WHERE g.workspace_hash = 'ws_full'"
        ).fetchone()
        assert full_data is not None
        assert len(full_data[0]) == 500
        assert len(full_data[1].split()) == 50

        # 4. Switching ws_full to OFF deletes its trigram rows
        store.set_workspace_trigram_mode("ws_full", TrigramMode.OFF)
        full_cnt = conn.execute(
            "SELECT count(*) FROM gists_trigram t JOIN gists g ON g.id = t.rowid WHERE g.workspace_hash = 'ws_full'"
        ).fetchone()[0]
        assert full_cnt == 0


def test_evict_expired_purges_idle_unpinned_workspaces_and_temporal_items(
    tmp_path: Path,
) -> None:
    """Verify TTL eviction purges idle unpinned workspaces and expired facts/edges while never touching pinned or active state."""
    db_file = tmp_path / "evict_test.db"
    with SqliteFtsStore(db_file) as store:
        conn = store._ensure_initialized()
        now_ns = time.time_ns()
        ns_day = 86_400_000_000_000

        # ws_idle_unpinned: accessed 40 days ago, pinned=0 -> MUST BE PURGED
        store.register_workspace(
            "ws_idle_unpinned",
            pinned=False,
            ttl_days=30,
        )
        store.upsert_gists(
            [
                IndexedGist(
                    workspace_hash="ws_idle_unpinned",
                    rel_path="old.py",
                    content_hash="h_old",
                    language="python",
                    semantic_gist="old gist",
                )
            ]
        )
        store.touch_workspace("ws_idle_unpinned", now_ns=now_ns - 40 * ns_day)

        # ws_idle_pinned: accessed 40 days ago, pinned=1 -> MUST BE PRESERVED
        store.register_workspace(
            "ws_idle_pinned",
            pinned=True,
            ttl_days=30,
        )
        store.upsert_gists(
            [
                IndexedGist(
                    workspace_hash="ws_idle_pinned",
                    rel_path="pinned.py",
                    content_hash="h_pinned",
                    language="python",
                    semantic_gist="pinned gist",
                )
            ]
        )
        store.touch_workspace("ws_idle_pinned", now_ns=now_ns - 40 * ns_day)

        # ws_recent: accessed 5 days ago, pinned=0 -> MUST BE PRESERVED
        store.register_workspace(
            "ws_recent",
            pinned=False,
            ttl_days=30,
        )
        store.upsert_gists(
            [
                IndexedGist(
                    workspace_hash="ws_recent",
                    rel_path="recent.py",
                    content_hash="h_recent",
                    language="python",
                    semantic_gist="recent gist",
                )
            ]
        )
        store.touch_workspace("ws_recent", now_ns=now_ns - 5 * ns_day)

        # Insert bi_temporal_facts and state_edges: some expired, some active
        with conn:
            conn.execute(
                """
                INSERT INTO bi_temporal_facts (
                    fact_id, workspace_hash, subject_key, predicate, fact_text,
                    fact_hash, source_type, writer_id, trust_tier, valid_from_ns,
                    ingested_at_ns, expires_at_ns
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "fact_expired",
                    "ws_recent",
                    "sub1",
                    "pred1",
                    "expired text",
                    "fh1",
                    "test",
                    "user",
                    TrustTier.TIER2_INTERNAL.value,
                    now_ns - 10 * ns_day,
                    now_ns - 10 * ns_day,
                    now_ns - 1 * ns_day,  # Expired
                ),
            )
            conn.execute(
                """
                INSERT INTO bi_temporal_facts (
                    fact_id, workspace_hash, subject_key, predicate, fact_text,
                    fact_hash, source_type, writer_id, trust_tier, valid_from_ns,
                    ingested_at_ns, expires_at_ns
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "fact_active",
                    "ws_recent",
                    "sub2",
                    "pred2",
                    "active text",
                    "fh2",
                    "test",
                    "user",
                    TrustTier.TIER1_VERIFIED.value,
                    now_ns,
                    now_ns,
                    now_ns + 10 * ns_day,  # Active
                ),
            )
            conn.execute(
                """
                INSERT INTO state_edges (
                    workspace_hash, src_node, dst_node, edge_type, updated_at_ns, expires_at_ns
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    "ws_recent",
                    "a.py",
                    "b.py",
                    EdgeType.IMPORTS.value,
                    now_ns,
                    now_ns - 1 * ns_day,  # Expired edge
                ),
            )
            conn.execute(
                """
                INSERT INTO state_edges (
                    workspace_hash, src_node, dst_node, edge_type, updated_at_ns, expires_at_ns
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    "ws_recent",
                    "a.py",
                    "c.py",
                    EdgeType.IMPORTS.value,
                    now_ns,
                    None,  # Never expires
                ),
            )

        report = store.evict_expired(now_ns=now_ns)
        assert report["purged_workspaces"] == 1
        assert report["purged_gists"] == 1
        assert report["purged_facts"] >= 1
        assert report["purged_edges"] >= 1

        # Check tables:
        # ws_idle_unpinned must be completely gone
        assert (
            conn.execute(
                "SELECT count(*) FROM gists WHERE workspace_hash = 'ws_idle_unpinned'"
            ).fetchone()[0]
            == 0
        )
        assert (
            conn.execute(
                "SELECT count(*) FROM workspace_meta WHERE workspace_hash = 'ws_idle_unpinned'"
            ).fetchone()[0]
            == 0
        )

        # ws_idle_pinned and ws_recent must be preserved
        assert (
            conn.execute(
                "SELECT count(*) FROM gists WHERE workspace_hash = 'ws_idle_pinned'"
            ).fetchone()[0]
            == 1
        )
        assert (
            conn.execute(
                "SELECT count(*) FROM gists WHERE workspace_hash = 'ws_recent'"
            ).fetchone()[0]
            == 1
        )

        # Expired fact must be gone, active fact preserved
        assert (
            conn.execute(
                "SELECT count(*) FROM bi_temporal_facts WHERE fact_id = 'fact_expired'"
            ).fetchone()[0]
            == 0
        )
        assert (
            conn.execute(
                "SELECT count(*) FROM bi_temporal_facts WHERE fact_id = 'fact_active'"
            ).fetchone()[0]
            == 1
        )

        # Expired edge must be gone, permanent edge preserved
        assert (
            conn.execute(
                "SELECT count(*) FROM state_edges WHERE dst_node = 'b.py'"
            ).fetchone()[0]
            == 0
        )
        assert (
            conn.execute(
                "SELECT count(*) FROM state_edges WHERE dst_node = 'c.py'"
            ).fetchone()[0]
            == 1
        )


def test_compact_legacy_auto_vacuum_migration(tmp_path: Path) -> None:
    """Verify legacy databases with auto_vacuum=0 migrate to INCREMENTAL during compact()."""
    db_file = tmp_path / "legacy_auto_vacuum.db"

    # Create a legacy DB with auto_vacuum = 0 (NONE)
    raw_conn = sqlite3.connect(db_file)
    raw_conn.execute("PRAGMA auto_vacuum = 0;")
    raw_conn.execute("CREATE TABLE legacy_t (id INTEGER PRIMARY KEY, data TEXT);")
    for i in range(100):
        raw_conn.execute("INSERT INTO legacy_t (data) VALUES (?);", (f"data_{i}",))
    raw_conn.commit()
    raw_conn.close()

    # Open with SqliteFtsStore and compact
    with SqliteFtsStore(db_file) as store:
        # Check initial auto_vacuum is 0
        initial_av = store._ensure_initialized().execute("PRAGMA auto_vacuum;").fetchone()[0]
        assert initial_av == 0

        report = store.compact()
        assert report.migrated_auto_vacuum is True

        migrated_av = store._ensure_initialized().execute("PRAGMA auto_vacuum;").fetchone()[0]
        assert migrated_av == 2  # 2 == INCREMENTAL


def test_compact_incremental_vacuum_and_reclaimed_bytes(tmp_path: Path) -> None:
    """Verify compact() executes incremental_vacuum, checkpoints WAL, and returns report."""
    db_file = tmp_path / "compact_vacuum.db"
    with SqliteFtsStore(db_file) as store:
        # Insert substantial gists
        gists = [
            IndexedGist(
                workspace_hash="ws_temp",
                rel_path=f"file_{i}.py",
                content_hash=f"hash_{i}",
                language="python",
                semantic_gist="large semantic gist block " * 30,
                symbols=[f"sym_{i}_{j}" for j in range(10)],
            )
            for i in range(150)
        ]
        store.upsert_gists(gists)
        store.delete_gists("ws_temp", [f"file_{i}.py" for i in range(100)])

        report = store.compact(vacuum_pages=0)
        assert isinstance(report, IndexCompactionReport)
        assert report.pre_bytes > 0
        assert report.post_bytes > 0
        assert report.reclaimed_bytes >= 0
        assert report.duration_ms >= 0.0


def test_compact_bloated_legacy_db_shrinks_over_85_percent(tmp_path: Path) -> None:
    """Verify compact(trigram_mode=OFF) and compact(trigram_mode=BOUNDED) shrink bloated legacy DB by >= 85%."""
    now_ns = time.time_ns()
    ns_day = 86_400_000_000_000

    idle_gists = [
        IndexedGist(
            workspace_hash="ws_idle_bloated",
            rel_path=f"scraped/doc_{i}.txt",
            content_hash=f"h_idle_{i}",
            language="markdown",
            semantic_gist="massive bloated repetitive text " * 80,
            symbols=[f"sym_idle_{i}_{k}" for k in range(30)],
        )
        for i in range(250)
    ]
    active_gists = [
        IndexedGist(
            workspace_hash="ws_active_small",
            rel_path="main.py",
            content_hash="h_act",
            language="python",
            semantic_gist="def main(): pass",
            symbols=["main"],
        )
    ]

    # 1. Test TrigramMode.OFF
    db_file_off = tmp_path / "bloated_off.db"
    with SqliteFtsStore(db_file_off, trigram_mode=TrigramMode.FULL) as store:
        store.upsert_gists(idle_gists)
        store.touch_workspace("ws_idle_bloated", now_ns=now_ns - 45 * ns_day)
        store.upsert_gists(active_gists)
        store.touch_workspace("ws_active_small", now_ns=now_ns)

    raw_conn = sqlite3.connect(db_file_off)
    raw_conn.execute("PRAGMA auto_vacuum = 0;")
    raw_conn.execute("VACUUM;")
    raw_conn.commit()
    raw_conn.close()

    assert db_file_off.stat().st_size > 100_000

    with SqliteFtsStore(db_file_off) as store:
        report_off = store.compact(now_ns=now_ns, trigram_mode=TrigramMode.OFF)
        assert report_off.migrated_auto_vacuum is True
        assert report_off.purged_workspaces == 1
        shrinkage_off = (report_off.pre_bytes - report_off.post_bytes) / report_off.pre_bytes
        assert shrinkage_off >= 0.85

    # 2. Test TrigramMode.BOUNDED
    db_file_bounded = tmp_path / "bloated_bounded.db"
    with SqliteFtsStore(db_file_bounded, trigram_mode=TrigramMode.FULL) as store:
        store.upsert_gists(idle_gists)
        store.touch_workspace("ws_idle_bloated", now_ns=now_ns - 45 * ns_day)
        store.upsert_gists(active_gists)
        store.touch_workspace("ws_active_small", now_ns=now_ns)

    raw_conn = sqlite3.connect(db_file_bounded)
    raw_conn.execute("PRAGMA auto_vacuum = 0;")
    raw_conn.execute("VACUUM;")
    raw_conn.commit()
    raw_conn.close()

    assert db_file_bounded.stat().st_size > 100_000

    with SqliteFtsStore(db_file_bounded) as store:
        report_bounded = store.compact(now_ns=now_ns, trigram_mode=TrigramMode.BOUNDED)
        assert report_bounded.migrated_auto_vacuum is True
        assert report_bounded.purged_workspaces == 1
        shrinkage_bounded = (report_bounded.pre_bytes - report_bounded.post_bytes) / report_bounded.pre_bytes
        assert shrinkage_bounded >= 0.85


def test_get_storage_stats_non_destructive(tmp_path: Path) -> None:
    """Verify get_storage_stats() inspects store without altering data."""
    db_file = tmp_path / "stats_test.db"
    with SqliteFtsStore(db_file) as store:
        store.register_workspace("ws_one", workspace_root="/repo/one")
        store.upsert_gists(
            [
                IndexedGist(
                    workspace_hash="ws_one",
                    rel_path="a.py",
                    content_hash="h1",
                    language="python",
                    semantic_gist="gist a",
                )
            ]
        )
        stats = store.get_storage_stats()
        assert stats.db_path == str(db_file)
        assert len(stats.workspaces) == 1
        assert stats.workspaces[0].workspace_hash == "ws_one"
        assert stats.workspaces[0].file_count == 1
        assert stats.reclaimed_bytes == 0


# ---------------------------------------------------------------------------
# AST Gists Indexer & Helper Tests
# ---------------------------------------------------------------------------


def test_ast_gists_max_files_cap_and_safe_bounds(tmp_path: Path) -> None:
    """Verify max_files cap clamps properly and max_files<=0 returns empty list safely."""
    # Create 5 files
    for i in range(5):
        (tmp_path / f"test_{i}.py").write_text(f"x_{i} = {i}\n", encoding="utf-8")

    # max_files = 2
    indexer_capped = AstGistIndexer(tmp_path, max_files=2)
    res_capped = indexer_capped.index_workspace(incremental=False)
    assert len(res_capped) == 2

    # max_files <= 0
    indexer_zero = AstGistIndexer(tmp_path, max_files=0)
    res_zero = indexer_zero.index_workspace(incremental=False)
    assert res_zero == []

    indexer_neg = AstGistIndexer(tmp_path, max_files=-1)
    res_neg = indexer_neg.index_workspace(incremental=False)
    assert res_neg == []


def test_extract_import_edges() -> None:
    """Verify extract_import_edges normalizes paths, filters self-loops and empty targets."""
    gists = [
        IndexedGist(
            workspace_hash="ws1",
            rel_path="pkg/alpha.py",
            content_hash="h1",
            language="python",
            semantic_gist="gist alpha",
            imports=["pkg/beta.py", "pkg/gamma.py", "pkg/alpha.py", ""],
        ),
        IndexedGist(
            workspace_hash="ws1",
            rel_path="pkg/beta.py",
            content_hash="h2",
            language="python",
            semantic_gist="gist beta",
            imports=["pkg\\gamma.py"],  # Windows path separator normalized
        ),
    ]

    edges = extract_import_edges(gists)
    assert ("pkg/alpha.py", "pkg/beta.py") in edges
    assert ("pkg/alpha.py", "pkg/gamma.py") in edges
    assert ("pkg/beta.py", "pkg/gamma.py") in edges
    # Self loops and empty targets excluded
    assert ("pkg/alpha.py", "pkg/alpha.py") not in edges
    assert len(edges) == 3


def test_compact_incremental_vacuum_reclaims_already_incremental_db(tmp_path: Path) -> None:
    """Verify compact() steps PRAGMA incremental_vacuum and shrinks auto_vacuum=2 DBs."""
    db_file = tmp_path / "inc_vac_already.db"
    now_ns = time.time_ns()
    expired_ns = now_ns - (35 * 86_400 * 1_000_000_000)

    with SqliteFtsStore(db_file) as store:
        store.initialize()
        store.register_workspace("ws_stale", workspace_root="/tmp/stale")
        stale_gists = [
            IndexedGist(
                workspace_hash="ws_stale",
                rel_path=f"stale_{i:03d}.py",
                content_hash=f"h_{i}",
                language="python",
                semantic_gist=("Large duplicated module summary text " * 20),
                symbols=[f"fn_{i}_{j}" for j in range(12)],
                mtime_ns=expired_ns,
            )
            for i in range(180)
        ]
        store.upsert_gists(stale_gists)
        with store._lock:
            c = store._ensure_initialized()
            c.execute(
                "UPDATE workspace_meta SET last_accessed_ns = ?, pinned = 0 WHERE workspace_hash = ?",
                (expired_ns, "ws_stale"),
            )
            c.commit()
            c.execute("PRAGMA wal_checkpoint(TRUNCATE);").fetchall()

        report = store.compact(now_ns=now_ns, trigram_mode=TrigramMode.BOUNDED)
        assert report.migrated_auto_vacuum is False
        assert report.purged_workspaces == 1
        assert report.reclaimed_bytes > 0
        assert report.post_bytes < report.pre_bytes * 0.5

        with store._lock:
            freelist = int(store._ensure_initialized().execute("PRAGMA freelist_count;").fetchone()[0])
        assert freelist == 0
