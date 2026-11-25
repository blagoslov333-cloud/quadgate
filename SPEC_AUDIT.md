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

### `quadgate.index.delta_capsule::compute_delta`
1. **Proven Law & Triad:** Upstream KV prefixes remain 100% byte-identical across Turns 2..N; clean turns append 0 bytes, mid-session mutations append one canonically sorted [STATE_DELTA_CAPSULE] at tail with tier3 quarantined inside [UNTRUSTED_DATA_ONLY], and compact_reset resets session snapshots cleanly (Triad=PASS (safety=True, canary=True, liveness=True), status=provisional_pass, states_checked=81)
2. **Assumed Preconditions (Unchecked External SLAs):** Callers supply current indexed gists and active bi-temporal facts synchronously; DeltaCapsuleAssembler holds in-memory session snapshot lock across multi-turn evaluations
3. **Explicit Out-of-Scope & Receipt:** OS filesystem watcher notification drops between synchronous mtime_ns/content_hash scans or provider-side KV cache eviction policies | fn_ast_hash=c841c4612c526530e10e2f7ee668285d | lock=LOCKED (4 invariant(s) in .formal/invariants.lock, sha256:2d5be4e9014f...) | solver=python_bfs | status=provisional_pass | receipt_sha256=c133b81a9c811b77040d88e7391304fec15d1c838c4aa3d0e23c0cf49495fde7
