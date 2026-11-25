# SPEC_AUDIT

Standardized 3-line human verification contract cards.

### `quadgate.index.sqlite_fts::evict_expired_and_compact`
1. **Proven Law & Triad:** Pinned and unexpired workspaces are never evicted across evict_expired/compact; expired unpinned workspaces purge cleanly and auto_vacuum migrates to INCREMENTAL(2) (Triad=PASS (safety=True, canary=True, liveness=True), status=sealed, states_checked=6)
2. **Assumed Preconditions (Unchecked External SLAs):** SQLite connection holds self._lock and transactional with conn: guard across gists, FTS5, trigram, and workspace_meta; filesystem allows WAL truncation and VACUUM temp files
3. **Explicit Out-of-Scope & Receipt:** OS disk-full errors during legacy VACUUM or external processes mutating pass0.db outside SqliteFtsStore locking | fn_ast_hash=40fab320dcc6ab467342595419748f76 | lock=LOCKED (3 invariant(s) in .formal/invariants.lock, sha256:86433d28794a...) | solver=python_bfs | status=sealed | receipt_sha256=f8f3fef4efc61fd9a0e215ea7f51c99d037fc00a3676691f8203c8cb75a915ec

### `quadgate.index.state_graph::upsert_and_emit_fact`
1. **Proven Law & Triad:** Poisoned writes never commit to bi_temporal_facts and unreviewed/tier3_untrusted_data facts never enter verified instruction slots, isolating exclusively inside bracket-escaped [UNTRUSTED_DATA_ONLY] blocks (Triad=PASS (safety=True, canary=True, liveness=True), status=sealed, states_checked=70)
2. **Assumed Preconditions (Unchecked External SLAs):** SQLite connection holds self._lock and transactional with conn: guard across bi_temporal_facts and workspace_meta; deterministic regex sanitizer runs synchronously before DB writes
3. **Explicit Out-of-Scope & Receipt:** Underlying SQLite corruption/I/O failure or external processes mutating pass0.db outside StateGraphStore locking | fn_ast_hash=6b984358b223e4ebda30dd72bd485863 | lock=LOCKED (4 invariant(s) in .formal/invariants.lock, sha256:1cb392a39031...) | solver=python_bfs | status=sealed | receipt_sha256=f21c81deaa2f8c36e4d1836a5e6e4a0e1cb74f0c13f6a0783f8f4240e5e9baa8
