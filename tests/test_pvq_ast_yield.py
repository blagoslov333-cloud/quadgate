"""PVQ Issue 002 tests: normalized per-function AST hashing and yield boundaries."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest

from quadgate.contracts import IndexedGist
from quadgate.index.ast_gists import (
    AstGistIndexer,
    diff_function_hashes,
    extract_function_ast_and_yields,
    format_index_diagnostics,
)
from quadgate.index.sqlite_fts import SqliteFtsStore


@pytest.mark.parametrize("use_tree_sitter", [True, False])
def test_python_function_ast_hash_s8_invariance_and_semantic_mutations(
    tmp_path: Path, use_tree_sitter: bool
) -> None:
    baseline_src = (
        '"""Module header docstring."""\n'
        "class Ledger:\n"
        "    def _check_limit(self, balance: int, amount: int) -> bool:\n"
        '        """Ensure amount stays within balance."""\n'
        "        # guard check\n"
        "        return amount <= balance\n\n"
        "    async def transfer(self, db, amount: int) -> int:\n"
        '        """Execute transfer."""\n'
        "        if amount <= 0:\n"
        "            return 0\n"
        "        await db.write_state(amount)\n"
        "        return amount\n\n"
        "def top_helper(x: int) -> int:\n"
        "    return x + 1\n"
    )

    cosmetic_src = (
        '"""Completely rewritten module docstring."""\n'
        "# Extra top comment\n"
        "def unrelated_sibling(z: int) -> int:\n"
        '    """New sibling helper added above."""\n'
        "    return z * 2\n\n"
        "class Ledger:\n"
        "    def _check_limit(\n"
        "        self,\n"
        "        balance: int,\n"
        "        amount: int,\n"
        "    ) -> bool:\n"
        '        """Updated docstring for S8 cosmetic invariance test."""\n'
        "        # Inline comment changed\n\n"
        "        return amount <= balance  # trailing comment\n\n"
        "    async def transfer(self, db, amount: int) -> int:\n"
        '        """Different docstring."""\n'
        "        # New comment inside async method\n"
        "        if amount <= 0:\n"
        "            return 0\n\n"
        "        await db.write_state(amount)\n"
        "        return amount\n\n"
        "def top_helper(x: int) -> int:\n"
        '    """Added docstring."""\n'
        "    return x + 1\n"
    )

    hashes_base, _, _ = extract_function_ast_and_yields(
        "python", baseline_src.encode("utf-8"), use_tree_sitter=use_tree_sitter
    )
    hashes_cosmetic, _, _ = extract_function_ast_and_yields(
        "python", cosmetic_src.encode("utf-8"), use_tree_sitter=use_tree_sitter
    )

    expected_keys = {"Ledger._check_limit", "Ledger.transfer", "top_helper"}
    assert expected_keys.issubset(hashes_base.keys())
    for key in expected_keys:
        assert len(hashes_base[key]) == 32  # 16-byte BLAKE2b hex
        assert hashes_base[key] == hashes_cosmetic[key]
    assert "unrelated_sibling" in hashes_cosmetic

    # S9 off-by-one operator mutation: <= vs <
    mutated_op = baseline_src.replace("amount <= balance", "amount < balance")
    hashes_op, _, _ = extract_function_ast_and_yields(
        "python", mutated_op.encode("utf-8"), use_tree_sitter=use_tree_sitter
    )
    assert hashes_op["Ledger._check_limit"] != hashes_base["Ledger._check_limit"]
    assert hashes_op["Ledger.transfer"] == hashes_base["Ledger.transfer"]

    # S2/S3 guard & concurrency mutation: removed await and changed constant
    mutated_concurrency = baseline_src.replace("await db.write_state(amount)", "db.write_state(amount)")
    hashes_conc, _, _ = extract_function_ast_and_yields(
        "python", mutated_concurrency.encode("utf-8"), use_tree_sitter=use_tree_sitter
    )
    assert hashes_conc["Ledger.transfer"] != hashes_base["Ledger.transfer"]
    assert hashes_conc["Ledger._check_limit"] == hashes_base["Ledger._check_limit"]

    mutated_const = baseline_src.replace("return x + 1", "return x + 2")
    hashes_const, _, _ = extract_function_ast_and_yields(
        "python", mutated_const.encode("utf-8"), use_tree_sitter=use_tree_sitter
    )
    assert hashes_const["top_helper"] != hashes_base["top_helper"]

    # Verify index_file populates function_hashes
    py_file = tmp_path / "ledger.py"
    py_file.write_text(baseline_src, encoding="utf-8")
    indexer = AstGistIndexer(tmp_path, use_tree_sitter=use_tree_sitter)
    gist = indexer.index_file(py_file)
    assert gist.function_hashes == hashes_base


@pytest.mark.parametrize("use_tree_sitter", [True, False])
def test_python_single_counted_yield_boundaries(
    tmp_path: Path, use_tree_sitter: bool
) -> None:
    src = (
        "def pure_add(a: int, b: int) -> int:\n"
        "    return a + b\n\n"
        "async def single_await_write(db, payload):\n"
        "    await db.write_state(payload)\n"
        "    return True\n\n"
        "async def nested_awaits(a, b):\n"
        "    return await a(await b())\n\n"
        "async def async_ctx_and_await(lock, db):\n"
        "    async with lock:\n"
        "        await db.write_state(1)\n\n"
        "def sync_io_and_locks(lock, db, cursor, requests, httpx):\n"
        "    with lock:\n"
        "        lock.acquire()\n"
        "        lock.release()\n"
        "    with db.transaction():\n"
        "        db.begin()\n"
        "        cursor.execute('SELECT 1')\n"
        "        db.commit()\n"
        "    requests.get('https://example.com')\n"
        "    httpx.post('https://example.com')\n"
        "    db.query('SELECT 2')\n"
        "    db.write_state('done')\n"
    )

    _, counts, sites = extract_function_ast_and_yields(
        "python", src.encode("utf-8"), use_tree_sitter=use_tree_sitter
    )

    assert counts["pure_add"] == 0
    assert sites["pure_add"] == []

    # CRITICAL SINGLE-COUNTING RULE: await db.write_state(...) == 1 (never 2 or 3)
    assert counts["single_await_write"] == 1
    assert len(sites["single_await_write"]) == 1
    assert sites["single_await_write"][0]["kind"] == "await"
    assert sites["single_await_write"][0]["line"] == 5

    # Nested awaits count 1 per await
    assert counts["nested_awaits"] == 2
    assert len(sites["nested_awaits"]) == 2
    assert all(s["kind"] == "await" for s in sites["nested_awaits"])

    # async with lock + await db.write_state == 2
    assert counts["async_ctx_and_await"] == 2
    assert len(sites["async_ctx_and_await"]) == 2

    # Un-awaited sync I/O, locks, and transactions:
    # with lock (1) + lock.acquire (1) + with db.transaction() (1) + db.begin (1)
    # + cursor.execute (1) + db.commit (1) + requests.get (1) + httpx.post (1)
    # + db.query (1) + db.write_state (1) = 10 (lock.release is not counted)
    assert counts["sync_io_and_locks"] == 10
    assert len(sites["sync_io_and_locks"]) == 10

    py_file = tmp_path / "yields.py"
    py_file.write_text(src, encoding="utf-8")
    gist = AstGistIndexer(tmp_path, use_tree_sitter=use_tree_sitter).index_file(py_file)
    assert gist.yield_boundary_count == counts
    assert gist.yield_sites == sites


@pytest.mark.parametrize("use_tree_sitter", [True, False])
def test_typescript_tsx_js_ast_hash_and_yields(use_tree_sitter: bool) -> None:
    ts_base = (
        "/** Rate limiter module. */\n"
        "export class RateLimiter {\n"
        "  check(count: number, max: number): boolean {\n"
        "    return count <= max;\n"
        "  }\n"
        "  async persist(db: any, payload: string): Promise<void> {\n"
        "    await db.write_state(payload);\n"
        "  }\n"
        "}\n"
        "export const syncAndFetch = async (a: any, b: any): Promise<void> => {\n"
        "  await a(await b());\n"
        "  fetch('/health');\n"
        "};\n"
    )
    ts_cosmetic = (
        "/** Completely edited JSDoc! */\n"
        "// Added sibling helper\n"
        "export function siblingHelper(n: number): number { return n + 10; }\n\n"
        "export class RateLimiter {\n"
        "  check(\n"
        "    count: number,\n"
        "    max: number,\n"
        "  ): boolean {\n"
        "    /* inline block comment */\n"
        "    return count <= max; // trailing comment\n"
        "  }\n\n"
        "  async persist(db: any, payload: string): Promise<void> {\n"
        "    /** method JSDoc */\n"
        "    await db.write_state(payload);\n"
        "  }\n"
        "}\n"
        "export const syncAndFetch = async (a: any, b: any): Promise<void> => {\n"
        "  // double await + sync fetch\n"
        "  await a(await b());\n"
        "  fetch('/health');\n"
        "};\n"
    )

    h_base, y_base, s_base = extract_function_ast_and_yields(
        "typescript", ts_base.encode("utf-8"), use_tree_sitter=use_tree_sitter
    )
    h_cosm, _, _ = extract_function_ast_and_yields(
        "typescript", ts_cosmetic.encode("utf-8"), use_tree_sitter=use_tree_sitter
    )

    assert {"RateLimiter.check", "RateLimiter.persist", "syncAndFetch"}.issubset(h_base.keys())
    for k in ("RateLimiter.check", "RateLimiter.persist", "syncAndFetch"):
        assert len(h_base[k]) == 32
        assert h_base[k] == h_cosm[k]

    assert y_base["RateLimiter.check"] == 0
    assert y_base["RateLimiter.persist"] == 1
    assert s_base["RateLimiter.persist"][0]["kind"] == "await"
    # await a(await b()) -> 2 awaits + un-awaited fetch(...) -> 1 = 3
    assert y_base["syncAndFetch"] == 3

    # Mutation checks
    ts_op = ts_base.replace("count <= max", "count < max")
    h_op, _, _ = extract_function_ast_and_yields(
        "typescript", ts_op.encode("utf-8"), use_tree_sitter=use_tree_sitter
    )
    assert h_op["RateLimiter.check"] != h_base["RateLimiter.check"]
    assert h_op["RateLimiter.persist"] == h_base["RateLimiter.persist"]

    ts_no_await = ts_base.replace("await db.write_state(payload)", "db.write_state(payload)")
    h_na, y_na, _ = extract_function_ast_and_yields(
        "typescript", ts_no_await.encode("utf-8"), use_tree_sitter=use_tree_sitter
    )
    assert h_na["RateLimiter.persist"] != h_base["RateLimiter.persist"]
    assert y_na["RateLimiter.persist"] == 1

    # TSX & JS smoke
    tsx_src = "export function Banner({ title }: { title: string }) { return <div>{title}</div>; }\n"
    h_tsx, y_tsx, _ = extract_function_ast_and_yields(
        "tsx", tsx_src.encode("utf-8"), use_tree_sitter=use_tree_sitter
    )
    assert "Banner" in h_tsx
    assert y_tsx["Banner"] == 0

    js_src = (
        "function createWidget(db, mu) {\n"
        "  mu.acquire();\n"
        "  db.commit();\n"
        "  return 1;\n"
        "}\n"
    )
    h_js, y_js, _ = extract_function_ast_and_yields(
        "javascript", js_src.encode("utf-8"), use_tree_sitter=use_tree_sitter
    )
    assert "createWidget" in h_js
    assert y_js["createWidget"] == 2


@pytest.mark.parametrize("use_tree_sitter", [True, False])
def test_rust_ast_hash_and_yields(use_tree_sitter: bool) -> None:
    rs_base = (
        "//! Guard module.\n"
        "pub struct AuthGuard;\n"
        "impl AuthGuard {\n"
        "    /// Persist state.\n"
        "    pub async fn persist(&self, db: &Db) {\n"
        "        db.write_state().await;\n"
        "    }\n"
        "    fn _check_quota(&self, used: u64, limit: u64) -> bool {\n"
        "        used <= limit\n"
        "    }\n"
        "}\n"
        "pub fn sync_tx(mu: &Mutex, tx: &Tx) {\n"
        "    let _g = mu.lock().unwrap();\n"
        "    tx.commit();\n"
        "}\n"
    )
    rs_cosmetic = (
        "//! Edited module doc.\n"
        "pub fn extra_sibling() -> i32 { 42 }\n"
        "pub struct AuthGuard;\n"
        "impl AuthGuard {\n"
        "    /// Updated rustdoc comment!\n"
        "    pub async fn persist(&self, db: &Db) {\n"
        "        /* block comment */\n"
        "        db.write_state().await;\n"
        "    }\n\n"
        "    // inline comment\n"
        "    fn _check_quota(&self, used: u64, limit: u64) -> bool {\n"
        "        used <= limit\n"
        "    }\n"
        "}\n"
        "pub fn sync_tx(mu: &Mutex, tx: &Tx) {\n"
        "    let _g = mu.lock().unwrap();\n"
        "    tx.commit();\n"
        "}\n"
    )

    h_base, y_base, _ = extract_function_ast_and_yields(
        "rust", rs_base.encode("utf-8"), use_tree_sitter=use_tree_sitter
    )
    h_cosm, _, _ = extract_function_ast_and_yields(
        "rust", rs_cosmetic.encode("utf-8"), use_tree_sitter=use_tree_sitter
    )

    assert {"AuthGuard.persist", "AuthGuard._check_quota", "sync_tx"}.issubset(h_base.keys())
    for k in ("AuthGuard.persist", "AuthGuard._check_quota", "sync_tx"):
        assert len(h_base[k]) == 32
        assert h_base[k] == h_cosm[k]

    assert y_base["AuthGuard.persist"] == 1
    assert y_base["AuthGuard._check_quota"] == 0
    assert y_base["sync_tx"] == 2

    rs_op = rs_base.replace("used <= limit", "used < limit")
    h_op, _, _ = extract_function_ast_and_yields(
        "rust", rs_op.encode("utf-8"), use_tree_sitter=use_tree_sitter
    )
    assert h_op["AuthGuard._check_quota"] != h_base["AuthGuard._check_quota"]
    assert h_op["AuthGuard.persist"] == h_base["AuthGuard.persist"]


@pytest.mark.parametrize("use_tree_sitter", [True, False])
def test_go_ast_hash_and_yields(use_tree_sitter: bool) -> None:
    go_base = (
        "// Package auth handles verification.\n"
        "package auth\n\n"
        "type AuthService struct{}\n\n"
        "// CheckLimit enforces <= quota.\n"
        "func CheckLimit(used int, max int) bool {\n"
        "    return used <= max\n"
        "}\n\n"
        "func (s *AuthService) Dispatch(ch chan int, mu *Mutex, db *DB) {\n"
        "    mu.Lock()\n"
        "    defer mu.Unlock()\n"
        "    go worker()\n"
        "    ch <- 1\n"
        "    v := <-ch\n"
        "    db.Exec(v)\n"
        "    db.Query(\"SELECT 1\")\n"
        "}\n"
    )
    go_cosmetic = (
        "// Rewritten godoc.\n"
        "package auth\n\n"
        "func sibling() int { return 0 }\n\n"
        "type AuthService struct{}\n\n"
        "// Different godoc comment.\n"
        "func CheckLimit(used int, max int) bool {\n"
        "    /* block comment */\n"
        "    return used <= max // trailing\n"
        "}\n\n"
        "func (s *AuthService) Dispatch(ch chan int, mu *Mutex, db *DB) {\n"
        "    // comment\n"
        "    mu.Lock()\n"
        "    defer mu.Unlock()\n"
        "    go worker()\n"
        "    ch <- 1\n"
        "    v := <-ch\n"
        "    db.Exec(v)\n"
        "    db.Query(\"SELECT 1\")\n"
        "}\n"
    )

    h_base, y_base, _ = extract_function_ast_and_yields(
        "go", go_base.encode("utf-8"), use_tree_sitter=use_tree_sitter
    )
    h_cosm, _, _ = extract_function_ast_and_yields(
        "go", go_cosmetic.encode("utf-8"), use_tree_sitter=use_tree_sitter
    )

    assert {"CheckLimit", "AuthService.Dispatch"}.issubset(h_base.keys())
    for k in ("CheckLimit", "AuthService.Dispatch"):
        assert len(h_base[k]) == 32
        assert h_base[k] == h_cosm[k]

    assert y_base["CheckLimit"] == 0
    # mu.Lock (1) + go worker() (1) + ch <- 1 (1) + <-ch (1) + db.Exec (1) + db.Query (1) = 6
    assert y_base["AuthService.Dispatch"] == 6

    go_op = go_base.replace("used <= max", "used < max")
    h_op, _, _ = extract_function_ast_and_yields(
        "go", go_op.encode("utf-8"), use_tree_sitter=use_tree_sitter
    )
    assert h_op["CheckLimit"] != h_base["CheckLimit"]
    assert h_op["AuthService.Dispatch"] == h_base["AuthService.Dispatch"]


def test_diff_function_hashes_and_index_diagnostics(tmp_path: Path) -> None:
    src_file = tmp_path / "service.py"
    src_file.write_text(
        "def stay_same(x: int) -> int:\n"
        "    return x + 1\n\n"
        "async def mutate_me(db, x: int) -> None:\n"
        "    if x <= 10:\n"
        "        await db.write_state(x)\n\n"
        "def to_remove() -> int:\n"
        "    return 0\n",
        encoding="utf-8",
    )

    indexer = AstGistIndexer(tmp_path)
    gists_v1 = indexer.index_workspace(incremental=False)
    assert len(gists_v1) == 1
    old_gist = gists_v1[0]
    assert old_gist.yield_boundary_count["mutate_me"] == 1

    # Edit: keep stay_same cosmetically identical, change mutate_me (<= -> <), remove to_remove, add new_fn
    src_file.write_text(
        "def stay_same(x: int) -> int:\n"
        '    """Cosmetic docstring added."""\n'
        "    # comment\n"
        "    return x + 1\n\n"
        "async def mutate_me(db, x: int) -> None:\n"
        "    if x < 10:\n"
        "        await db.write_state(x)\n\n"
        "def new_fn(lock) -> None:\n"
        "    with lock:\n"
        "        pass\n",
        encoding="utf-8",
    )
    gists_v2 = indexer.index_workspace(incremental=False)
    new_gist = gists_v2[0]

    delta = diff_function_hashes(old_gist, new_gist)
    assert delta == {
        "unchanged": ["stay_same"],
        "changed": ["mutate_me"],
        "added": ["new_fn"],
        "removed": ["to_remove"],
    }

    diag = format_index_diagnostics(gists_v2)
    assert diag["total_files"] == 1
    assert diag["total_functions"] == 3
    assert diag["total_yield_boundaries"] == 2
    assert diag["functions_with_yields"] == 2
    assert diag["languages"] == {"python": 1}
    assert len(diag["files"]) == 1
    assert diag["files"][0]["rel_path"] == "service.py"
    assert diag["files"][0]["yield_boundary_total"] == 2


def test_sqlite_roundtrip_get_gist_migration_and_delta_latency(tmp_path: Path) -> None:
    # 1. Legacy SQLite schema migration via PRAGMA table_info(gists) + ALTER TABLE
    legacy_db = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(legacy_db))
    with conn:
        conn.execute(
            """
            CREATE TABLE gists (
                id INTEGER PRIMARY KEY,
                workspace_hash TEXT NOT NULL,
                rel_path TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                language TEXT NOT NULL,
                semantic_gist TEXT NOT NULL,
                symbols_json TEXT NOT NULL,
                imports_json TEXT NOT NULL,
                fan_in_count INTEGER NOT NULL DEFAULT 0,
                mtime_ns INTEGER NOT NULL DEFAULT 0,
                is_private_tier1 INTEGER NOT NULL DEFAULT 0,
                UNIQUE(workspace_hash, rel_path)
            )
            """
        )
        conn.execute(
            """
            CREATE VIRTUAL TABLE gists_fts USING fts5(
                rel_path, symbols, semantic_gist, expanded_tokens,
                tokenize='unicode61 remove_diacritics 2'
            )
            """
        )
        conn.execute(
            """
            CREATE VIRTUAL TABLE gists_trigram USING fts5(
                rel_path, symbols, semantic_gist, tokenize='trigram'
            )
            """
        )
        conn.execute(
            """
            INSERT INTO gists (
                workspace_hash, rel_path, content_hash, language,
                semantic_gist, symbols_json, imports_json,
                fan_in_count, mtime_ns, is_private_tier1
            ) VALUES ('ws-legacy', 'old.py', 'h0', 'python', 'Legacy mod', '["old_fn"]', '[]', 1, 100, 0)
            """
        )
    conn.close()

    with SqliteFtsStore(legacy_db) as store:
        legacy_gist = store.get_gist("ws-legacy", "old.py")
        assert legacy_gist is not None
        assert legacy_gist.rel_path == "old.py"
        assert legacy_gist.function_hashes == {}
        assert legacy_gist.yield_boundary_count == {}
        assert legacy_gist.yield_sites == {}
        assert store.get_gist("ws-legacy", "missing.py") is None

        # Roundtrip with function_hashes, yield_boundary_count, yield_sites
        v1 = IndexedGist(
            workspace_hash="ws-legacy",
            rel_path="ledger.py",
            content_hash="h1",
            language="python",
            semantic_gist="transfer(db, amount)",
            symbols=["transfer"],
            imports=[],
            function_hashes={"transfer": "0123456789abcdef0123456789abcdef"},
            yield_boundary_count={"transfer": 1},
            yield_sites={"transfer": [{"kind": "await", "line": 4, "text": "await db.write_state(amount)"}]},
        )
        assert store.upsert_gists([v1]) == 1
        assert store.upsert_gists([v1]) == 0  # idempotent

        loaded = store.get_gist("ws-legacy", "ledger.py")
        assert loaded == v1

        search_res = store.search_candidates("transfer", "ws-legacy")
        assert len(search_res.gists) == 1
        assert search_res.gists[0] == v1

        # Updating only function_hashes / yield fields triggers upsert write
        v2 = v1.model_copy(
            update={
                "function_hashes": {"transfer": "fedcba9876543210fedcba9876543210"},
                "yield_boundary_count": {"transfer": 2},
                "yield_sites": {
                    "transfer": [
                        {"kind": "await", "line": 4, "text": "await db.read()"},
                        {"kind": "await", "line": 5, "text": "await db.write_state(amount)"},
                    ]
                },
            }
        )
        assert store.upsert_gists([v2]) == 1
        assert store.get_gist("ws-legacy", "ledger.py") == v2

    # 2. Incremental delta sync & < 5 ms parsing/diffing at $0.00 token cost
    ws_dir = tmp_path / "ws_perf"
    ws_dir.mkdir()
    target = ws_dir / "worker.py"
    base_code = (
        "async def process_order(db, order_id: int) -> bool:\n"
        "    if order_id <= 0:\n"
        "        return False\n"
        "    await db.write_state(order_id)\n"
        "    return True\n"
    )
    target.write_text(base_code, encoding="utf-8")

    indexer = AstGistIndexer(ws_dir)
    initial = indexer.index_workspace(incremental=True)
    assert len(initial) == 1
    old_gist = initial[0]

    # Measure unchanged incremental workspace delta sync (< 5 ms)
    t_noop = time.perf_counter()
    noop_gists = indexer.index_workspace(incremental=True)
    noop_ms = (time.perf_counter() - t_noop) * 1000.0
    assert len(noop_gists) == 1
    assert indexer.last_changed_gists == []
    assert noop_ms < 5.0, f"Incremental no-op workspace scan took {noop_ms:.2f} ms (>= 5 ms)"

    # Measure in-memory AST re-parse + diff_function_hashes + SQLite idempotent check (< 5 ms)
    cosmetic_code = (
        "async def process_order(db, order_id: int) -> bool:\n"
        '    """Updated docstring only."""\n'
        "    # Cosmetic comment\n\n"
        "    if order_id <= 0:\n"
        "        return False\n"
        "    await db.write_state(order_id)\n"
        "    return True\n"
    )
    cosmetic_bytes = cosmetic_code.encode("utf-8")
    target.write_text(cosmetic_code, encoding="utf-8")
    updated = indexer.index_workspace(incremental=False)

    with SqliteFtsStore(":memory:") as perf_store:
        perf_store.upsert_gists([old_gist])
        t_delta = time.perf_counter()
        fn_hashes, y_counts, y_sites = extract_function_ast_and_yields("python", cosmetic_bytes)
        candidate = old_gist.model_copy(
            update={
                "function_hashes": fn_hashes,
                "yield_boundary_count": y_counts,
                "yield_sites": y_sites,
            }
        )
        delta = diff_function_hashes(old_gist, candidate)
        written = perf_store.upsert_gists([candidate])
        elapsed_ms = (time.perf_counter() - t_delta) * 1000.0
        idempotent_written = perf_store.upsert_gists([candidate])

    assert delta["unchanged"] == ["process_order"]
    assert delta["changed"] == []
    assert updated[0].function_hashes == old_gist.function_hashes
    assert written == 1  # yield_sites line numbers shifted on cosmetic edit
    assert idempotent_written == 0
    assert elapsed_ms < 5.0, f"Incremental AST/yield delta check took {elapsed_ms:.2f} ms (>= 5 ms)"
