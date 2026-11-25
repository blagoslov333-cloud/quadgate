# Pillar 3 Technical Specification — Atomic State Graph & Storage Hygiene (`v1 + v2`)

**Status:** Approved Scope (`v1 + v2`) grounded in live host `pass0.db` telemetry and `selfAware` PoC Test 3 (`tests/poc_validate.py`)  
**Target Repository:** `quadgate` (`main` after Issue `010` merge)  
**Authoritative Contract:** Upgrades QuadGate's Pass-0 index (`ast_gists.py`, `sqlite_fts.py`, `cochange.py`, `healing.py`) into a bounded, bi-temporal, poison-resistant Atomic State Graph with 3-tier token-budget slicing and KV-prefix-immutable `[STATE_DELTA_CAPSULE]` tail updates. *(Defers lazy SCIP cross-file type indexing and full chat-transcript abolition to `v3`.)*

---

## 1. System Vision & Measured Problem Statement

Long-horizon AI coding sessions degrade along four coupled axes—storage bloat, context rot, memory poisoning, and KV-prefix cache thrashing:

1. **Unbounded Local Index Bloat (Live Host Measurement):** Inspection of the live `~/.quadgate/pass0.db` database on `2026-11-26` revealed **`635.82 MB`** (+ SQLite WAL) storing **`124,520` rows across `41` workspaces** for only **`~17 MB`** of actual `semantic_gist` text (~37× storage amplification):
   - A single un-scoped home-directory workspace (`b98706dd7103d02be67429517a2cf768`) accounts for **`63,581` rows** (`7.13 MB` gist text), alongside huge document/scrape trees (`14,283` Drive rows, `11,007` scraped docs rows).
   - `gists_trigram` (3-character SQLite FTS5 indexing across `rel_path`, `symbols`, and `semantic_gist`) expands storage dramatically (`52,867` data rows + `25,999` index rows) without bounds or opt-out controls.
   - Zero workspace TTL eviction, zero stale-fact expiration, and missing `auto_vacuum = INCREMENTAL` mean deleted workspaces and temporary pytest runs accumulate disk footprint indefinitely.
2. **Context Rot vs. Lossy Prose Summarization:** Linear chat histories and blind `ls`/`grep` crawling burn tens of thousands of tokens per turn (`62,095` raw repo tokens in PoC Test 3), while prose summarization drops exact symbol signatures, file paths, and prior error states.
3. **Memory Poisoning (`MINJA` / `AgentPoison`):** Persisting unvetted tool outputs or external web/issue text alongside verified workspace facts allows injected prompt instructions to hijack future turns unless provenance, trust tiers, write-time sanitization, and read-only quoting are enforced deterministically.
4. **KV-Prefix Cache Thrashing:** Re-sorting or pre-pending dynamic context mid-session breaks provider prompt-prefix caching (measured `0.0%` Turns `2..N` cache stability on dynamic rewrite vs. `100.0%` on append-only tail capsules in PoC Test 3; `85.8%–95.1%` live KV hits in QuadGate).

---

## 2. Ironclad Soundness Contract (6 Non-Negotiable Axioms)

Pillar 3 enforces six non-negotiable architectural invariants across storage, graph memory, slicing, and multi-turn prompt assembly:

1. **Zero-Prefix-Mutation Invariant (KV Immutability):**
   The system prompt and prior Turns `1..t-1` are strictly immutable. On Turns `2..N`, if no workspace file (`mtime_ns + content_hash`) and no active verified fact relevant to the session has changed since the session's last snapshot (and `compact_reset` is not set), Gate 1 returns empty `ALLOW` (`0` bytes injected). Whenever mid-session mutations **do** occur, Pillar 3 emits **one** canonically sorted, budget-capped `[STATE_DELTA_CAPSULE]` block strictly appended to the prompt tail (`100%` upstream KV prefix preservation).
2. **Deterministic Write-Time Anti-Poisoning & Trust-Tier Quarantine:**
   Every write to `bi_temporal_facts` requires explicit provenance metadata (`source_type`, `writer_id`, `trust_tier`, `reviewed`, `expires_at_ns`) and passes deterministic write-time injection screening plus token-Jaccard near-duplicate suppression (`similarity >= 0.85`). Facts tagged `tier3_untrusted_data` (unreviewed external issues, web text, untrusted tool output) are **never** emitted into executable/instruction prompt slots; they serialize exclusively inside escaped, explicitly delimited data blocks (`[UNTRUSTED_DATA_ONLY]`).
3. **Bi-Temporal Non-Destructive History:**
   Updating or retracting an operational fact closes `valid_to_ns` on the superseded version rather than overwriting in place. Normal retrieval queries only active records (`valid_to_ns IS NULL AND (expires_at_ns IS NULL OR expires_at_ns > now_ns)`), while point-in-time (`as_of_ns`) audit queries remain deterministically reproducible.
4. **Hard Storage & Latency Guardrails:**
   - Enable `PRAGMA auto_vacuum = INCREMENTAL` on unified `pass0.db` (performing one-time `VACUUM` migration when upgrading existing `NONE` databases).
   - Enforce per-workspace indexing cap (`2,000` files default via `QUADGATE_MAX_INDEX_FILES`), idle-workspace TTL eviction (`30 days` default), per-fact TTL expiration, and configurable `trigram_mode` (`"bounded"` default | `"off"` | `"full"`).
   - Maintain `< 3 ms` `mtime + content_hash` delta detection and `< 5 ms` 3-tier slice packing, keeping healthy active `pass0.db` footprints under `< 50 MB`.
5. **Tier-1 Air-Gap & Private Data Preservation:**
   All existing `check_text_air_gap`, `is_private_tier1`, and `is_sensitive_content` guards extend uniformly to `bi_temporal_facts`, `state_edges`, 3-tier context slices, and `[STATE_DELTA_CAPSULE]` payloads so no Tier-1 private paths, secrets, PII, or HIPAA identifiers ever leak to cloud drivers or cross-workspace leakage channels.
6. **PVQ-Stack Formal Verification Alignment:**
   The three critical stateful/security boundaries—**Storage Hygiene & Compaction**, **Provenance & Anti-Poisoning Quarantine**, and **Session Delta-Capsule KV Immutability**—must ship PVQ Triad specifications (Safety + Non-Vacuity Reachability Canary + Weak-Fairness Liveness), red-first mutation proofs, `.formal/invariants.lock` seals, and 3-line `SPEC_AUDIT.md` contract cards.

---

## 3. Unified SQLite Schema (`pass0.db` Additive Migrations)

All Pillar 3 state extends the unified SQLite WAL database (`pass0.db`) alongside `gists`, `gists_fts`, and `gists_trigram`, preserving full backward compatibility for existing `SqliteFtsStore` callers.

### 3.1 PRAGMAs, `trigram_mode`, and Legacy Upgrade Path
- **Connection PRAGMAs:** `journal_mode=WAL`, `synchronous=NORMAL`, `temp_store=MEMORY`, `cache_size=-16000`, `busy_timeout=5000`, and `auto_vacuum=INCREMENTAL` (on new databases, or upgraded via `PRAGMA auto_vacuum = INCREMENTAL; VACUUM;` during explicit `compact()` / first hygiene migration when `PRAGMA auto_vacuum` returns `0`).
- **Configurable Trigram Indexing (`trigram_mode`):**
  - `"bounded"` *(default)*: maintains `gists_trigram` for workspaces under the active row budget and strips/bounds oversized `semantic_gist` trigram text, preventing 37× disk amplification while keeping substring fallback fast.
  - `"off"`: omits `gists_trigram` inserts/updates and relies on `gists_fts` prefix/exact queries (`~70–85%` smaller database).
  - `"full"`: preserves legacy full-text trigram indexing for opt-in diagnostic workspaces.

### 3.2 New Tables & Indexes

```sql
-- 1. Workspace registry, last-access telemetry & per-workspace hygiene budgets
CREATE TABLE IF NOT EXISTS workspace_meta (
    workspace_hash TEXT PRIMARY KEY,
    workspace_root TEXT NOT NULL,
    last_accessed_ns INTEGER NOT NULL,
    last_indexed_ns INTEGER NOT NULL DEFAULT 0,
    file_count INTEGER NOT NULL DEFAULT 0,
    fact_count INTEGER NOT NULL DEFAULT 0,
    edge_count INTEGER NOT NULL DEFAULT 0,
    trigram_mode TEXT NOT NULL DEFAULT 'bounded',
    pinned INTEGER NOT NULL DEFAULT 0,
    ttl_days INTEGER NOT NULL DEFAULT 30
);
CREATE INDEX IF NOT EXISTS idx_workspace_meta_accessed
    ON workspace_meta(pinned, last_accessed_ns);

-- 2. Bi-temporal operational & symbol facts with mandatory provenance & TTL
CREATE TABLE IF NOT EXISTS bi_temporal_facts (
    fact_id TEXT PRIMARY KEY,
    workspace_hash TEXT NOT NULL,
    subject_key TEXT NOT NULL,
    predicate TEXT NOT NULL,
    fact_text TEXT NOT NULL,
    fact_hash TEXT NOT NULL,
    source_type TEXT NOT NULL,
    writer_id TEXT NOT NULL,
    trust_tier TEXT NOT NULL CHECK (
        trust_tier IN ('tier1_verified', 'tier2_internal', 'tier3_untrusted_data')
    ),
    reviewed INTEGER NOT NULL DEFAULT 0,
    valid_from_ns INTEGER NOT NULL,
    valid_to_ns INTEGER,
    ingested_at_ns INTEGER NOT NULL,
    expires_at_ns INTEGER,
    is_private_tier1 INTEGER NOT NULL DEFAULT 0,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_facts_active
    ON bi_temporal_facts(workspace_hash, valid_to_ns, expires_at_ns, subject_key);
CREATE INDEX IF NOT EXISTS idx_facts_temporal
    ON bi_temporal_facts(workspace_hash, subject_key, predicate, valid_from_ns);
CREATE INDEX IF NOT EXISTS idx_facts_hash
    ON bi_temporal_facts(workspace_hash, fact_hash);

-- 3. Persistent structural, git co-change, symbol & miss-event graph edges
CREATE TABLE IF NOT EXISTS state_edges (
    workspace_hash TEXT NOT NULL,
    src_node TEXT NOT NULL,
    dst_node TEXT NOT NULL,
    edge_type TEXT NOT NULL CHECK (
        edge_type IN ('imports', 'cochange', 'miss_event', 'fact_ref', 'calls_hint')
    ),
    weight REAL NOT NULL DEFAULT 1.0,
    evidence_count INTEGER NOT NULL DEFAULT 1,
    updated_at_ns INTEGER NOT NULL,
    expires_at_ns INTEGER,
    PRIMARY KEY (workspace_hash, src_node, dst_node, edge_type)
);
CREATE INDEX IF NOT EXISTS idx_edges_src
    ON state_edges(workspace_hash, src_node, edge_type, weight DESC);
CREATE INDEX IF NOT EXISTS idx_edges_dst
    ON state_edges(workspace_hash, dst_node, edge_type, weight DESC);
```

---

## 4. 6-Stage Execution Pipeline (`v1 + v2`)

1. **Stage 1 — Incremental Ingestion & Workspace Hygiene (`< 3 ms` delta scan):**
   - `AstGistIndexer` performs `os.scandir` `mtime_ns + st_size` incremental scanning capped by `max_files=2000` (`QUADGATE_MAX_INDEX_FILES`), skipping junctions/reparse points and excluded mega-trees.
   - `SqliteFtsStore.upsert_gists()` updates `workspace_meta.last_accessed_ns` and respects `trigram_mode` (`bounded`/`off`/`full`).
2. **Stage 2 — Provenance Tagging, Anti-Poisoning Sanitizer & Jaccard Dedup:**
   - Rejects writes attempting prompt injection, instruction override, role-tag spoofing, delimiter breakout, encoded command exfiltration, or invariant/lock tampering (`PoisonRejectionError` / violation receipt).
   - Enforces air-gap sensitivity scanning (`is_sensitive_content`, `check_text_air_gap`) before committing.
   - Drops near-duplicate active facts on the same `(workspace_hash, subject_key)` when normalized token Jaccard similarity reaches `>= 0.85`.
   - Downgrades unreviewed external sources automatically to `tier3_untrusted_data`.
3. **Stage 3 — Bi-Temporal Fact & Structural Edge Commit:**
   - Superseded `(workspace_hash, subject_key, predicate)` facts have `valid_to_ns` atomically closed inside a single SQLite transaction before inserting the successor row.
   - Syncs `imports` edges from `AstGistIndexer`, `cochange` edges (`w > 0.40`) from `CoChangeGraph`, and `miss_event` edges from `SelfHealingEngine` into `state_edges`.
4. **Stage 4 — Hybrid `FTS5 + Graph` 3-Tier `Full / Compact / Skeleton` Slicer (`< 5 ms`):**
   - Ranks candidate files/nodes via hybrid BM25 (`gists_fts`), fan-in / import proximity, co-change weight (`w > 0.40`), and `miss_event` boost.
   - Allocates a hard caller-specified token budget (e.g., `1,500–4,000` tokens default) greedily across **3 progressive tiers**:
     - **Tier 1 (`Full`):** Top focal targets receive full semantic gist, symbols, function AST hashes/yield counts, active verified facts, and bounded source snippet.
     - **Tier 2 (`Compact`):** 1-hop structural/co-change/miss neighbors receive signature list, gist summary, and edge reasons.
     - **Tier 3 (`Skeleton`):** Remaining relevant nodes receive path + top symbol identifiers only.
   - Caps structured candidate lists to **`<= 32` candidates** cleanly matching local cross-encoder budgets (Pillar 4 readiness).
   - Never disables raw `read_file` / `grep_search`: any un-hinted file opened and mutated is recorded as a `miss_event` reinforcement edge for future slices.
5. **Stage 5 — Mutation-Triggered Canonical Tail `[STATE_DELTA_CAPSULE]` Assembly:**
   - Tracks a lightweight session snapshot map `(session_id, workspace_hash) -> {rel_path: content_hash, fact_ids_hash}` representing state already communicated to that conversation.
   - On Turns `2..N` with zero file/fact deltas and `compact_reset=False`: **emits nothing** (`VerdictAction.ALLOW`, `0` tail bytes).
   - On Turn `> 1` when file `content_hash`, AST `function_hashes`, or active verified facts changed (or external edit occurred): emits one deterministically sorted, token-budgeted `[STATE_DELTA_CAPSULE]` block strictly appended to the prompt tail, quarantining any `tier3_untrusted_data` facts inside escaped `[UNTRUSTED_DATA_ONLY]` sub-blocks.
   - On `compact_reset=True`: resets the session snapshot and emits a fresh anchored Turn-1 slice + active delta state.
6. **Stage 6 — Miss-Event Reinforcement, TTL Eviction & `quadgate index compact`:**
   - Idle unpinned workspaces older than `ttl_days` (`30` days default) and expired facts/edges (`expires_at_ns <= now_ns`) are purged cleanly from `gists`, `gists_fts`, `gists_trigram`, `bi_temporal_facts`, `state_edges`, and `workspace_meta`, reclaiming space via `PRAGMA incremental_vacuum`.
   - `quadgate index compact` surfaces pre/post byte counts, purged workspace/row counts, and active size (`< 50 MB` healthy target).

---

## 5. QuadGate Codebase Extension Map

Exact files and verified symbols in `quadgate` touched or added by Pillar 3:

| Module Path | Existing Verified Symbols (`main`) | Required Pillar 3 Extension / New Module |
| :--- | :--- | :--- |
| `quadgate/contracts.py` | `GateVerdict` (`L169`), `IndexedGist` (`L328`) | Add strict Pydantic models (`extra="forbid"`): `TrustTier`, `SliceTier`, `EdgeType`, `TrigramMode`, `BiTemporalFact`, `StateEdge`, `ContextSliceItem`, `ContextSliceBundle`, `StateDeltaCapsule`, `IndexCompactionReport`; keep backward compatibility on existing callers. |
| `quadgate/index/sqlite_fts.py` | `Pass0CandidateResult` (`L266`), `SqliteFtsStore` (`L703`, `initialize@L726`, `upsert_gists@L807`, `delete_gists@L1035`, `search_candidates@L1105`) | Add `auto_vacuum=INCREMENTAL`, `trigram_mode` (`bounded`/`off`/`full`), `workspace_meta` tracking, `bi_temporal_facts` & `state_edges` DDL, TTL eviction, and `compact()` / `get_storage_stats()`. |
| `quadgate/index/ast_gists.py` | `AstGistIndexer` (`L2286`, `index_workspace@L2942`, `compute_blast_radius@L3115`) | Retain `max_files=2000` cap, emit structured `imports` edge pairs & per-tier symbol skeletons/excerpts cleanly without breaking existing AST hash/yield APIs. |
| `quadgate/index/cochange.py` | `CoChangeGraph` (`L12`, `build_from_git_log@L83`, `weight@L126`) | Export strong co-change pairs (`w > 0.40`) for persistence in `state_edges`. |
| `quadgate/index/state_graph.py` *(New Deep Module)* | — | Encapsulate `StateGraphStore`: bi-temporal fact write/close/query (`as_of`), provenance enforcement, deterministic anti-poisoning filter + Jaccard (`>= 0.85`) dedup, escaped `tier3_untrusted_data` formatting, and `state_edges` graph queries. |
| `quadgate/index/slicer.py` *(New Deep Module)* | — | Encapsulate `HybridContextSlicer`: combine FTS5, import fan-in, co-change, and `miss_event` edges into greedy token-budgeted `Full / Compact / Skeleton` slices (`<= 32` candidates). |
| `quadgate/index/delta_capsule.py` *(New Deep Module)* | — | Encapsulate `DeltaCapsuleAssembler`: per-session snapshot tracking, `< 3 ms` change check, canonical sorting, and strictly append-only `[STATE_DELTA_CAPSULE]` rendering. |
| `quadgate/kernel/gates.py` | `GateEngine` (`L1133`, `evaluate_gate1_intake@L1573`, `_format_candidate_text@L1539`) | Integrate `HybridContextSlicer` on Turn 1 and `DeltaCapsuleAssembler` on Turns `2..N` (0 bytes when clean; append-only tail capsule on file/fact mutation) while honoring air-gap locks. |
| `quadgate/kernel/healing.py` | `SelfHealingEngine` (`L294`, `record_context_miss@L514`, `observe_tool_event@L549`, `get_associated_paths@L647`) | Sync reinforced `miss_event` edges into unified `pass0.db` `state_edges` when attached. |
| `quadgate/kernel/daemon.py` | `QuadGateDaemon` (`L399`, `_sync_workspace_index@L606`, `_run_periodic_workspace_sync@L655`, `_get_or_create_workspace@L671`) | Sync `state_edges` / session snapshots alongside `_sync_workspace_index`, schedule idle TTL eviction + incremental vacuum, expose `/v1/index/*` endpoints if needed. |
| `quadgate/cli.py` | `build_parser` (`L1149`) | Add `quadgate index` subcommand group (`compact`, `status`, `evict`, `slice`, `facts`) with `--json`. |
| `quadgate/adapters/mcp_bridge.py` | `TOOLS` (`L73`), `McpBridgeAdapter` (`L751`) | Add Pillar 3 MCP tools (`quadgate_context_slice`, `quadgate_state_facts`, `quadgate_index_maintain`) backed by unified `pass0.db` / `StateGraphStore`. |

---

## 6. Verified Baseline & Quantitative Acceptance Targets

| Metric | Live / PoC Baseline | Pillar 3 Acceptance Target (`Issue 011–017`) |
| :--- | :--- | :--- |
| **Live Host `pass0.db` Size** | `635.82 MB` (`124,520` rows / `41` workspaces) | **`< 50 MB`** after `quadgate index compact` + 30-day TTL eviction (`>= 85%` reduction) |
| **Anti-Poisoning Block Rate** | `20 / 20` blocked in PoC Test 3 | **`100%` (`0` instructions leaked)** + `tier3_untrusted_data` escaped read-only quarantine |
| **Turns `2..N` Clean Latency & KV Hits** | `100.0%` KV stability (PoC Test 3), `0` bytes clean (QuadGate) | **`0` prefix mutations** (`100%` KV stability on clean AND delta-capsule turns) |
| **Query Context Token Reduction** | `62,095 -> 443.7` tokens (`-99.29%` in PoC Test 3) | **`>= 90%` token reduction** under hard token budget (`<= 32` candidates for Pillar 4) |
| **Incremental Delta & Slice Speed** | `0.286 ms` AST skip, `0.37 ms` `p50` graph query | **`< 3 ms` clean delta check**, **`< 5 ms` 3-tier slice packing** |
| **PVQ Formal Guardrails** | 3 critical stateful/security boundaries | Triad pass (`Safety + Canary + Liveness`) + `.formal/invariants.lock` + 3-line `SPEC_AUDIT.md` |
