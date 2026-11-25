"""Blind Adversarial Red-First Reproducer & Breaker for Issue 011: Storage Hygiene.

Verifies the storage hygiene invariant contracts on SqliteFtsStore:
1. Pinned workspaces (pinned=True) must NEVER be evicted by evict_expired or compact,
   regardless of idle age (e.g. >365 days) or ttl_days_override.
2. Unexpired workspaces (now_ns - last_accessed_ns <= ttl_days * 86_400_000_000_000)
   must NEVER be evicted (exact boundary check).
3. Expired unpinned workspaces (now_ns - last_accessed_ns > ttl_days * 86_400_000_000_000)
   MUST be purged across gists, gists_fts, gists_trigram, bi_temporal_facts,
   state_edges, and workspace_meta, leaving zero orphaned FTS rows.
4. compact() must convert legacy auto_vacuum = 0 databases to INCREMENTAL (2),
   honor trigram_mode transitions, and preserve active/pinned search accuracy.
5. Concrete Red-First mutation testing injecting bugs into dynamic copies of sqlite_fts.py
   in tmp_path (dropping pinned check, changing > to >=, and inverting TTL check).
"""

from __future__ import annotations

import importlib.util
import sqlite3
import sys
from pathlib import Path
from typing import Final

import pytest

from quadgate.contracts import IndexedGist, TrigramMode
from quadgate.index.sqlite_fts import SqliteFtsStore

DAY_NS: Final[int] = 86_400_000_000_000


def make_gist(
    ws_hash: str,
    rel_path: str,
    gist_text: str = "example semantic gist",
    symbols: list[str] | None = None,
    fan_in: int = 1,
    is_private: bool = False,
    mtime_ns: int = 1_000_000_000,
) -> IndexedGist:
    """Helper to construct a valid IndexedGist."""
    return IndexedGist.model_construct(
        workspace_hash=ws_hash,
        rel_path=rel_path,
        content_hash=f"hash_{ws_hash}_{rel_path}",
        language="python",
        semantic_gist=gist_text,
        symbols=symbols or ["test_func"],
        imports=["os", "sys"],
        fan_in_count=fan_in,
        mtime_ns=mtime_ns,
        is_private_tier1=is_private,
        function_hashes={},
        yield_boundary_count={},
        yield_sites={},
    )


def insert_fact(
    conn: sqlite3.Connection,
    fact_id: str,
    ws_hash: str,
    subject: str = "subj",
    predicate: str = "pred",
    text: str = "fact text",
    expires_at_ns: int | None = None,
) -> None:
    """Helper to insert a bi-temporal fact into sqlite_fts backing tables."""
    conn.execute(
        """
        INSERT INTO bi_temporal_facts (
            fact_id, workspace_hash, subject_key, predicate, fact_text, fact_hash,
            source_type, writer_id, trust_tier, reviewed, valid_from_ns, valid_to_ns,
            ingested_at_ns, expires_at_ns, is_private_tier1, metadata_json
        ) VALUES (?, ?, ?, ?, ?, ?, 'code', 'writer1', 'tier1_verified', 1, 0, NULL, 0, ?, 0, '{}')
        """,
        (fact_id, ws_hash, subject, predicate, text, f"hash_{fact_id}", expires_at_ns),
    )


def insert_edge(
    conn: sqlite3.Connection,
    ws_hash: str,
    src: str,
    dst: str,
    edge_type: str = "imports",
    expires_at_ns: int | None = None,
) -> None:
    """Helper to insert a state edge into sqlite_fts backing tables."""
    conn.execute(
        """
        INSERT INTO state_edges (
            workspace_hash, src_node, dst_node, edge_type, weight, evidence_count, updated_at_ns, expires_at_ns
        ) VALUES (?, ?, ?, ?, 1.0, 1, 0, ?)
        """,
        (ws_hash, src, dst, edge_type, expires_at_ns),
    )


def _load_mutated_store_cls(
    tmp_path: Path,
    mutation_id: str,
    target_str: str,
    replacement_str: str,
) -> type[SqliteFtsStore]:
    """Dynamically compile and load a mutated copy of SqliteFtsStore in tmp_path."""
    orig_code = Path("quadgate/index/sqlite_fts.py").read_text(encoding="utf-8")
    assert target_str in orig_code, f"Target string {target_str!r} not found in sqlite_fts.py"
    mutated_code = orig_code.replace(target_str, replacement_str, 1)

    mod_name = f"_mutated_sqlite_fts_{mutation_id}"
    target_file = tmp_path / f"{mod_name}.py"
    target_file.write_text(mutated_code, encoding="utf-8")

    spec = importlib.util.spec_from_file_location(mod_name, target_file)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod.SqliteFtsStore


def _run_pinned_immunity_check(store_cls: type[SqliteFtsStore], db_path: Path) -> None:
    """Invariant: Pinned workspace must NEVER be evicted regardless of age or override."""
    t0 = 1_000_000_000_000_000
    store = store_cls(db_path=db_path)
    store.initialize()
    try:
        ws_pinned = "ws_pinned_check"
        store.register_workspace(ws_pinned, pinned=True, ttl_days=30)
        store.upsert_gists([
            make_gist(ws_pinned, "secure_vault.py", "secret vault keys", ["VaultKey"])
        ])
        store.touch_workspace(ws_pinned, now_ns=t0)

        # Evict with now 500 days in the future and aggressive ttl_days_override=1
        evict_res = store.evict_expired(now_ns=t0 + 500 * DAY_NS, ttl_days_override=1)
        if evict_res["purged_workspaces"] > 0:
            raise AssertionError(f"Pinned workspace was evicted: {evict_res}")

        with store._lock:
            assert store._conn is not None
            meta_cnt = store._conn.execute(
                "SELECT count(*) FROM workspace_meta WHERE workspace_hash = ?",
                (ws_pinned,),
            ).fetchone()[0]
            if meta_cnt != 1:
                raise AssertionError(f"Pinned workspace meta was deleted! count={meta_cnt}")
            gists_cnt = store._conn.execute(
                "SELECT count(*) FROM gists WHERE workspace_hash = ?",
                (ws_pinned,),
            ).fetchone()[0]
            if gists_cnt != 1:
                raise AssertionError(f"Pinned workspace gists were deleted! count={gists_cnt}")
    finally:
        store.close()


def _run_ttl_exact_boundary_check(store_cls: type[SqliteFtsStore], db_path: Path) -> None:
    """Invariant: At exact boundary (now - last_accessed == cutoff_ns), do NOT evict."""
    t0 = 1_000_000_000_000_000
    ttl_days = 10
    cutoff_ns = ttl_days * DAY_NS
    store = store_cls(db_path=db_path)
    store.initialize()
    try:
        ws_test = "ws_boundary_test"
        store.register_workspace(ws_test, pinned=False, ttl_days=ttl_days)
        store.upsert_gists([
            make_gist(ws_test, "boundary.py", "boundary check", ["BoundaryCheck"])
        ])
        store.touch_workspace(ws_test, now_ns=t0)

        # Exact boundary: now_ns = t0 + cutoff_ns
        exact_now = t0 + cutoff_ns
        evict_res = store.evict_expired(now_ns=exact_now)
        if evict_res["purged_workspaces"] > 0:
            raise AssertionError(f"Workspace evicted prematurely at exact boundary: {evict_res}")

        with store._lock:
            assert store._conn is not None
            cnt = store._conn.execute(
                "SELECT count(*) FROM workspace_meta WHERE workspace_hash = ?",
                (ws_test,),
            ).fetchone()[0]
            if cnt != 1:
                raise AssertionError("Workspace was deleted at exact boundary!")
    finally:
        store.close()


def _run_fresh_workspace_immunity_check(store_cls: type[SqliteFtsStore], db_path: Path) -> None:
    """Invariant: A brand new workspace (0 ns idle time) must not be evicted."""
    t0 = 1_000_000_000_000_000
    store = store_cls(db_path=db_path)
    store.initialize()
    try:
        ws_fresh = "ws_fresh_check"
        store.register_workspace(ws_fresh, pinned=False, ttl_days=30)
        store.upsert_gists([
            make_gist(ws_fresh, "fresh.py", "fresh gist", ["FreshFunc"])
        ])
        store.touch_workspace(ws_fresh, now_ns=t0)

        evict_res = store.evict_expired(now_ns=t0)
        if evict_res["purged_workspaces"] > 0:
            raise AssertionError(f"Fresh workspace was evicted with 0 ns idle: {evict_res}")
    finally:
        store.close()


# ==============================================================================
# INVARIANT 1: Pinned Workspace Immunity
# ==============================================================================


def test_pinned_workspace_immunity_from_eviction_and_compaction(tmp_path: Path) -> None:
    """Pinned workspaces (pinned=True) must NEVER be evicted by evict_expired or compact."""
    db_path = tmp_path / "pinned_immunity.db"
    store = SqliteFtsStore(db_path=db_path)
    store.initialize()
    try:
        ws_pinned = "ws_pinned_core"
        store.register_workspace(ws_pinned, pinned=True, ttl_days=30)
        store.upsert_gists([
            make_gist(ws_pinned, "core/auth.py", "JWT token authenticator", ["verify_jwt"]),
            make_gist(ws_pinned, "core/models.py", "User account entity models", ["UserModel"]),
        ])
        t0 = 1_000_000_000_000_000
        store.touch_workspace(ws_pinned, now_ns=t0)

        with store._lock:
            assert store._conn is not None
            insert_fact(store._conn, "fact_1", ws_pinned, "User", "hasRole", "Admin")
            insert_edge(store._conn, ws_pinned, "core/auth.py", "core/models.py", "imports")

        # Test 1: Even after 400 days and with aggressive ttl_days_override=1, eviction must not touch it
        now_400d = t0 + 400 * DAY_NS
        res_evict = store.evict_expired(now_ns=now_400d, ttl_days_override=1)
        assert res_evict["purged_workspaces"] == 0
        assert res_evict["purged_gists"] == 0

        # Test 2: compact(evict_ttl=True) must also not touch pinned workspace
        report = store.compact(now_ns=now_400d, evict_ttl=True)
        assert report.purged_workspaces == 0
        assert report.purged_rows == 0

        # Test 3: Search accuracy must remain 100% functional
        search_res = store.search_candidates("verify_jwt", ws_pinned)
        assert len(search_res.gists) > 0
        assert search_res.gists[0].rel_path == "core/auth.py"
        assert search_res.scores.get("core/auth.py", 0.0) > 0.0

        # Test 4: Verify unpinning allows it to be evicted once expired
        store.set_workspace_pinned(ws_pinned, False)
        store.touch_workspace(ws_pinned, now_ns=t0)
        res_after_unpin = store.evict_expired(now_ns=now_400d)
        assert res_after_unpin["purged_workspaces"] == 1
        assert res_after_unpin["purged_gists"] == 2
        assert res_after_unpin["purged_facts"] >= 1
        assert res_after_unpin["purged_edges"] >= 1

        # Search should now return empty
        post_search = store.search_candidates("verify_jwt", ws_pinned)
        assert len(post_search.gists) == 0
    finally:
        store.close()


# ==============================================================================
# INVARIANT 2: Exact TTL Boundary Contract (Nanosecond Precision)
# ==============================================================================


def test_ttl_boundary_exact_nanosecond_contract(tmp_path: Path) -> None:
    """Exact TTL boundary: now_ns - last_accessed_ns <= cutoff_ns is NOT evicted.

    Strict inequality > cutoff_ns is required for eviction.
    """
    db_path = tmp_path / "ttl_boundary.db"
    store = SqliteFtsStore(db_path=db_path)
    store.initialize()
    try:
        t0 = 1_000_000_000_000_000
        ttl_days = 15
        cutoff_ns = ttl_days * DAY_NS

        ws_exact = "ws_boundary_exact"
        ws_past = "ws_boundary_past"
        ws_before = "ws_boundary_before"

        store.register_workspace(ws_exact, pinned=False, ttl_days=ttl_days)
        store.register_workspace(ws_past, pinned=False, ttl_days=ttl_days)
        store.register_workspace(ws_before, pinned=False, ttl_days=ttl_days)

        store.upsert_gists([make_gist(ws_exact, "exact.py", "exact file")])
        store.upsert_gists([make_gist(ws_past, "past.py", "past file")])
        store.upsert_gists([make_gist(ws_before, "before.py", "before file")])

        store.touch_workspace(ws_exact, now_ns=t0)
        store.touch_workspace(ws_past, now_ns=t0)
        store.touch_workspace(ws_before, now_ns=t0)

        # 1. Check 1 nanosecond BEFORE TTL expiration: ws_before must survive
        now_before = t0 + cutoff_ns - 1
        res1 = store.evict_expired(now_ns=now_before)
        assert res1["purged_workspaces"] == 0

        # 2. Check EXACT nanosecond boundary: ws_exact must survive!
        now_exact = t0 + cutoff_ns
        res2 = store.evict_expired(now_ns=now_exact)
        assert res2["purged_workspaces"] == 0

        # 3. Check 1 nanosecond PAST TTL expiration: now it MUST be evicted
        now_past = t0 + cutoff_ns + 1
        res3 = store.evict_expired(now_ns=now_past)
        # All three had last_accessed = t0, so all three are now cutoff_ns + 1 old
        assert res3["purged_workspaces"] == 3
        assert res3["purged_gists"] == 3
    finally:
        store.close()


def test_ttl_boundary_with_ttl_override(tmp_path: Path) -> None:
    """ttl_days_override takes precedence over workspace ttl_days at exact boundaries."""
    db_path = tmp_path / "ttl_override.db"
    store = SqliteFtsStore(db_path=db_path)
    store.initialize()
    try:
        t0 = 1_000_000_000_000_000
        store.register_workspace("ws_override", pinned=False, ttl_days=60)
        store.upsert_gists([make_gist("ws_override", "file.py")])
        store.touch_workspace("ws_override", now_ns=t0)

        override_days = 5
        override_cutoff = override_days * DAY_NS

        # Exact boundary of override: not evicted
        res_exact = store.evict_expired(now_ns=t0 + override_cutoff, ttl_days_override=override_days)
        assert res_exact["purged_workspaces"] == 0

        # 1 ns past override: evicted!
        res_past = store.evict_expired(now_ns=t0 + override_cutoff + 1, ttl_days_override=override_days)
        assert res_past["purged_workspaces"] == 1
    finally:
        store.close()


# ==============================================================================
# INVARIANT 3: Purge Hygiene & Zero FTS/Trigram Orphans
# ==============================================================================


def test_purge_integrity_leaves_zero_orphaned_fts_and_trigram_rows(tmp_path: Path) -> None:
    """Eviction of expired unpinned workspace purges all rows across all tables without orphans."""
    db_path = tmp_path / "purge_integrity.db"
    store = SqliteFtsStore(db_path=db_path, trigram_mode=TrigramMode.BOUNDED)
    store.initialize()
    try:
        ws_expired = "ws_purge_target"
        ws_active = "ws_keep_alive"

        t0 = 1_000_000_000_000_000
        # Register both
        store.register_workspace(ws_expired, pinned=False, ttl_days=10)
        store.register_workspace(ws_active, pinned=False, ttl_days=10)

        # Upsert gists
        store.upsert_gists([
            make_gist(ws_expired, "src/parser.py", "AST parser logic", ["parse_tree", "Token"]),
            make_gist(ws_expired, "src/emitter.py", "Bytecode emitter", ["emit_code"]),
        ])
        store.upsert_gists([
            make_gist(ws_active, "src/parser.py", "AST parser logic in active", ["parse_tree"]),
            make_gist(ws_active, "src/runner.py", "Execution runtime", ["run_task"]),
        ])

        with store._lock:
            assert store._conn is not None
            insert_fact(store._conn, "fact_exp", ws_expired, "parser", "type", "ast")
            insert_fact(store._conn, "fact_act", ws_active, "runner", "type", "async")
            insert_edge(store._conn, ws_expired, "src/parser.py", "src/emitter.py", "imports")
            insert_edge(store._conn, ws_active, "src/parser.py", "src/runner.py", "calls_hint")

        # Set last_accessed_ns
        store.touch_workspace(ws_expired, now_ns=t0)
        store.touch_workspace(ws_active, now_ns=t0 + 9 * DAY_NS)

        # Evict at t0 + 11 days (ws_expired is 11 days old > 10; ws_active is 2 days old <= 10)
        evict_res = store.evict_expired(now_ns=t0 + 11 * DAY_NS)
        assert evict_res["purged_workspaces"] == 1
        assert evict_res["purged_gists"] == 2
        assert evict_res["purged_facts"] >= 1
        assert evict_res["purged_edges"] >= 1

        # Check DB directly for complete hygiene
        with store._lock:
            assert store._conn is not None
            conn = store._conn

            # 1. No traces of ws_expired in any table
            assert conn.execute("SELECT count(*) FROM gists WHERE workspace_hash = ?", (ws_expired,)).fetchone()[0] == 0
            assert conn.execute("SELECT count(*) FROM workspace_meta WHERE workspace_hash = ?", (ws_expired,)).fetchone()[0] == 0
            assert conn.execute("SELECT count(*) FROM bi_temporal_facts WHERE workspace_hash = ?", (ws_expired,)).fetchone()[0] == 0
            assert conn.execute("SELECT count(*) FROM state_edges WHERE workspace_hash = ?", (ws_expired,)).fetchone()[0] == 0

            # 2. Invariant: ZERO orphaned virtual FTS / Trigram rows
            orphan_fts = conn.execute(
                "SELECT count(*) FROM gists_fts WHERE rowid NOT IN (SELECT id FROM gists)"
            ).fetchone()[0]
            assert orphan_fts == 0, f"Found {orphan_fts} orphaned rows in gists_fts!"

            orphan_tri = conn.execute(
                "SELECT count(*) FROM gists_trigram WHERE rowid NOT IN (SELECT id FROM gists)"
            ).fetchone()[0]
            assert orphan_tri == 0, f"Found {orphan_tri} orphaned rows in gists_trigram!"

            # 3. Active workspace remains intact
            assert conn.execute("SELECT count(*) FROM gists WHERE workspace_hash = ?", (ws_active,)).fetchone()[0] == 2
            assert conn.execute("SELECT count(*) FROM workspace_meta WHERE workspace_hash = ?", (ws_active,)).fetchone()[0] == 1
            assert conn.execute("SELECT count(*) FROM bi_temporal_facts WHERE workspace_hash = ?", (ws_active,)).fetchone()[0] == 1
            assert conn.execute("SELECT count(*) FROM state_edges WHERE workspace_hash = ?", (ws_active,)).fetchone()[0] == 1

        # 4. Search checks
        assert len(store.search_candidates("parse_tree", ws_expired).gists) == 0
        active_search = store.search_candidates("parse_tree", ws_active)
        assert len(active_search.gists) == 1
        assert active_search.gists[0].rel_path == "src/parser.py"
    finally:
        store.close()


def test_temporal_facts_and_edges_sub_expiry_preserves_workspace(tmp_path: Path) -> None:
    """Individual facts and edges with expires_at_ns <= now are purged while workspace lives."""
    db_path = tmp_path / "fact_edge_expiry.db"
    store = SqliteFtsStore(db_path=db_path)
    store.initialize()
    try:
        ws = "ws_temporal"
        store.register_workspace(ws, pinned=True, ttl_days=30)
        store.upsert_gists([make_gist(ws, "main.py")])

        now = 1_000_000_000
        with store._lock:
            assert store._conn is not None
            conn = store._conn
            # Fact 1: expired
            insert_fact(conn, "f_exp", ws, expires_at_ns=now - 100)
            # Fact 2: unexpired
            insert_fact(conn, "f_act", ws, expires_at_ns=now + 5000)
            # Fact 3: immortal (None)
            insert_fact(conn, "f_none", ws, expires_at_ns=None)

            # Edge 1: expired
            insert_edge(conn, ws, "a", "b", expires_at_ns=now - 50)
            # Edge 2: unexpired
            insert_edge(conn, ws, "b", "c", expires_at_ns=now + 10_000)
            # Edge 3: immortal (None)
            insert_edge(conn, ws, "c", "d", expires_at_ns=None)

        evict_res = store.evict_expired(now_ns=now)
        assert evict_res["purged_workspaces"] == 0
        assert evict_res["purged_facts"] == 1
        assert evict_res["purged_edges"] == 1

        with store._lock:
            assert store._conn is not None
            conn = store._conn
            facts = {r[0] for r in conn.execute("SELECT fact_id FROM bi_temporal_facts WHERE workspace_hash = ?", (ws,)).fetchall()}
            assert facts == {"f_act", "f_none"}

            edges = {r[0] for r in conn.execute("SELECT src_node FROM state_edges WHERE workspace_hash = ?", (ws,)).fetchall()}
            assert edges == {"b", "c"}
    finally:
        store.close()


# ==============================================================================
# INVARIANT 4: Legacy auto_vacuum = 0 Migration & Trigram Mode in compact()
# ==============================================================================


def test_compact_converts_legacy_auto_vacuum_0_to_incremental_2(tmp_path: Path) -> None:
    """compact() converts auto_vacuum = 0 to INCREMENTAL (2) and preserves search accuracy."""
    db_file = tmp_path / "legacy_auto_vac.db"

    # 1. Create a legacy database file with PRAGMA auto_vacuum = 0
    raw_conn = sqlite3.connect(str(db_file))
    raw_conn.execute("PRAGMA auto_vacuum = 0;")
    raw_conn.execute("CREATE TABLE legacy_init (id INTEGER PRIMARY KEY);")
    raw_conn.execute("INSERT INTO legacy_init VALUES (42);")
    raw_conn.commit()
    init_vac = raw_conn.execute("PRAGMA auto_vacuum;").fetchone()[0]
    assert init_vac == 0, f"Expected auto_vacuum 0, got {init_vac}"
    raw_conn.close()

    # 2. Open with SqliteFtsStore
    store = SqliteFtsStore(db_path=db_file)
    store.initialize()
    try:
        ws_pinned = "ws_legacy_pinned"
        ws_active = "ws_legacy_active"

        store.register_workspace(ws_pinned, pinned=True, ttl_days=30)
        store.register_workspace(ws_active, pinned=False, ttl_days=30)

        store.upsert_gists([
            make_gist(ws_pinned, "core/crypto.py", "cryptographic hashing routines", ["sha256", "keccak"]),
        ])
        store.upsert_gists([
            make_gist(ws_active, "core/network.py", "HTTP client connector pool", ["fetch_url", "ConnectionPool"]),
        ])

        # Baseline search candidates
        pre_search_crypto = store.search_candidates("sha256", ws_pinned)
        pre_search_net = store.search_candidates("fetch_url", ws_active)
        assert len(pre_search_crypto.gists) == 1
        assert len(pre_search_net.gists) == 1

        # 3. Execute compact()
        report1 = store.compact()
        assert report1.migrated_auto_vacuum is True
        assert report1.reclaimed_bytes >= 0

        # Check raw sqlite pragma
        with store._lock:
            assert store._conn is not None
            current_vac = store._conn.execute("PRAGMA auto_vacuum;").fetchone()[0]
            assert current_vac == 2, f"Expected INCREMENTAL (2), got {current_vac}"

        # 4. Search accuracy must be strictly preserved after compaction
        post_search_crypto = store.search_candidates("sha256", ws_pinned)
        post_search_net = store.search_candidates("fetch_url", ws_active)
        assert [g.rel_path for g in post_search_crypto.gists] == [g.rel_path for g in pre_search_crypto.gists]
        assert [g.rel_path for g in post_search_net.gists] == [g.rel_path for g in pre_search_net.gists]
        assert post_search_crypto.scores["core/crypto.py"] == pre_search_crypto.scores["core/crypto.py"]

        # 5. Subsequent compact() call must report migrated_auto_vacuum=False
        report2 = store.compact()
        assert report2.migrated_auto_vacuum is False
    finally:
        store.close()


def test_compact_trigram_mode_transitions(tmp_path: Path) -> None:
    """compact(trigram_mode=...) transitions between OFF, FULL, and BOUNDED cleanly."""
    db_path = tmp_path / "trigram_compact.db"
    store = SqliteFtsStore(db_path=db_path, trigram_mode=TrigramMode.BOUNDED)
    store.initialize()
    try:
        ws = "ws_tri"
        long_gist = "A" * 500
        many_symbols = [f"sym_{i}" for i in range(100)]
        store.register_workspace(ws, pinned=True)
        store.upsert_gists([make_gist(ws, "big.py", gist_text=long_gist, symbols=many_symbols)])

        with store._lock:
            assert store._conn is not None
            conn = store._conn

            # 1. Switch to OFF
            store.compact(trigram_mode=TrigramMode.OFF)
            assert conn.execute("SELECT count(*) FROM gists_trigram").fetchone()[0] == 0
            assert conn.execute("SELECT trigram_mode FROM workspace_meta WHERE workspace_hash = ?", (ws,)).fetchone()[0] == "off"

            # 2. Switch to FULL
            store.compact(trigram_mode=TrigramMode.FULL)
            full_row = conn.execute("SELECT symbols, semantic_gist FROM gists_trigram LIMIT 1").fetchone()
            assert len(full_row[0].split()) == 100
            assert len(full_row[1]) == 500
            assert conn.execute("SELECT trigram_mode FROM workspace_meta WHERE workspace_hash = ?", (ws,)).fetchone()[0] == "full"

            # 3. Switch to BOUNDED
            store.compact(trigram_mode=TrigramMode.BOUNDED)
            bounded_row = conn.execute("SELECT symbols, semantic_gist FROM gists_trigram LIMIT 1").fetchone()
            assert len(bounded_row[0].split()) == 32
            assert len(bounded_row[1]) == 240
            assert conn.execute("SELECT trigram_mode FROM workspace_meta WHERE workspace_hash = ?", (ws,)).fetchone()[0] == "bounded"
    finally:
        store.close()


# ==============================================================================
# INVARIANT 5: Invalid & Extreme Edge Cases
# ==============================================================================


def test_invalid_and_extreme_edge_cases(tmp_path: Path) -> None:
    """Test extreme boundaries, empty queries, invalid inputs, and unindexed workspaces."""
    db_path = tmp_path / "extreme_cases.db"
    store = SqliteFtsStore(db_path=db_path)
    store.initialize()
    try:
        # Empty string workspace hash calls should be no-ops
        store.register_workspace("")
        store.touch_workspace("")
        store.set_workspace_pinned("", True)
        store.set_workspace_trigram_mode("", TrigramMode.BOUNDED)
        assert store.delete_gists("", ["foo.py"]) == 0
        assert store.get_gist("", "foo.py") is None

        # Negative / zero limit search
        res_zero = store.search_candidates("test", "non_existent", limit=0)
        assert res_zero.gists == []
        assert res_zero.scores == {}
        assert res_zero.query_latency_ms >= 0.0

        # Empty query
        res_empty = store.search_candidates("   ", "non_existent")
        assert res_empty.gists == []

        # Compact with vacuum_pages
        report = store.compact(vacuum_pages=10)
        assert report.post_bytes >= 0

        # get_storage_stats on store
        stats = store.get_storage_stats()
        assert stats.post_bytes > 0

        # Legacy gists with missing workspace_meta are auto-registered before eviction
        with store._lock:
            assert store._conn is not None
            # Directly insert into gists without workspace_meta
            make_gist("ws_unregistered", "orphan.py")
            store._conn.execute(
                """
                INSERT INTO gists (workspace_hash, rel_path, content_hash, language, semantic_gist, symbols_json, imports_json, mtime_ns)
                VALUES ('ws_unregistered', 'orphan.py', 'ch1', 'py', 'sem', '[]', '[]', 1000)
                """
            )
        # evict_expired auto-populates workspace_meta
        evict_res = store.evict_expired(now_ns=1000 + 40 * DAY_NS)
        assert evict_res["purged_workspaces"] >= 1
    finally:
        store.close()


# ==============================================================================
# INVARIANT 6: Concrete Red-First Mutation Tests
# ==============================================================================


def test_mutation_red_first_dropped_pinned_filter_fails(tmp_path: Path) -> None:
    """Proves red-first that dropping 'WHERE pinned = 0' fails the pinned invariant."""
    # 1. Real SqliteFtsStore passes
    real_db = tmp_path / "real_pinned.db"
    _run_pinned_immunity_check(SqliteFtsStore, real_db)

    # 2. Mutated SqliteFtsStore where 'WHERE pinned = 0' was dropped
    mutated_cls = _load_mutated_store_cls(
        tmp_path,
        mutation_id="drop_pinned",
        target_str="WHERE pinned = 0",
        replacement_str="/* dropped pinned filter */",
    )
    mutated_db = tmp_path / "mutated_pinned.db"
    with pytest.raises(AssertionError, match="Pinned workspace was evicted"):
        _run_pinned_immunity_check(mutated_cls, mutated_db)


def test_mutation_red_first_exact_boundary_inequality_fails(tmp_path: Path) -> None:
    """Proves red-first that changing '>' to '>=' at exact TTL boundary fails the invariant."""
    # 1. Real SqliteFtsStore passes
    real_db = tmp_path / "real_bnd.db"
    _run_ttl_exact_boundary_check(SqliteFtsStore, real_db)

    # 2. Mutated SqliteFtsStore where '>' was replaced with '>='
    mutated_cls = _load_mutated_store_cls(
        tmp_path,
        mutation_id="boundary_ge",
        target_str="if (now - last_accessed) > cutoff_ns:",
        replacement_str="if (now - last_accessed) >= cutoff_ns:",
    )
    mutated_db = tmp_path / "mutated_bnd.db"
    with pytest.raises(AssertionError, match="Workspace evicted prematurely at exact boundary"):
        _run_ttl_exact_boundary_check(mutated_cls, mutated_db)


def test_mutation_red_first_ttl_inversion_fails(tmp_path: Path) -> None:
    """Proves red-first that changing '>' to '<' (TTL inversion) fails the invariant."""
    # 1. Real SqliteFtsStore passes
    real_db = tmp_path / "real_fresh.db"
    _run_fresh_workspace_immunity_check(SqliteFtsStore, real_db)

    # 2. Mutated SqliteFtsStore where '>' was replaced with '<'
    mutated_cls = _load_mutated_store_cls(
        tmp_path,
        mutation_id="ttl_inversion",
        target_str="if (now - last_accessed) > cutoff_ns:",
        replacement_str="if (now - last_accessed) < cutoff_ns:",
    )
    mutated_db = tmp_path / "mutated_fresh.db"
    with pytest.raises(AssertionError, match="Fresh workspace was evicted"):
        _run_fresh_workspace_immunity_check(mutated_cls, mutated_db)
