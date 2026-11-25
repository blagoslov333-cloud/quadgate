# Product Requirements Document: Pillar 3 — Atomic State Graph & Storage Hygiene

## Problem Statement

Long-horizon AI coding workflows in QuadGate lose reliability, tokens, and local disk health for four connected reasons:

1. **Unbounded Local Index Bloat:** Pass-0 indexing has no workspace retention TTL, no file-tree scope guardrails on oversized user home or scratch folders, no bounded full-text trigram policy, and no incremental SQLite vacuuming. Over weeks of usage across temporary and multi-project workspaces, the local candidate database swells from tens of megabytes to hundreds of megabytes with zero self-cleanup.
2. **Context Rot vs. Lossy Prose Compression:** Linear conversation logs accumulate stale errors and unranked file dumps (`>60k` raw tokens on small repositories), while prose compaction strips exact symbol names, error lines, and caller dependencies needed to edit code safely.
3. **Persistent Memory Poisoning Risk:** Storing unvetted observations or external text alongside verified codebase facts creates a durable prompt-injection vector unless writes carry strict provenance, trust-tier quarantine, deduplication, and air-gap enforcement.
4. **Mid-Session KV-Prefix Cache Thrashing vs. Stale Reasoning:** Keeping Turns `2..N` unconditionally silent prevents KV-cache invalidation when files are static, yet leaves agents blind when background files, external edits, or verified facts change mid-session—whereas naively rewriting or sorting earlier context destroys `50%–90%` provider prefix-cache discounts.

## Solution

Upgrade QuadGate's Pass-0 layer into **Pillar 3 — Atomic State Graph & Storage Hygiene** (`v1 + v2`), unifying bounded SQLite storage management, provenance-guarded bi-temporal graph memory, progressive multi-tier context slicing, and append-only cache-aligned delta capsules:

1. **Self-Cleaning Storage & Hygiene:** Add incremental auto-vacuuming, workspace access tracking, idle-workspace TTL eviction, bounded trigram indexing modes, and explicit compaction commands so the local database stays fast and compact (`< 50 MB` target on normal developer hosts).
2. **Provenance-Guarded Bi-Temporal Fact Store:** Persist time-versioned operational facts (`valid_from`, `valid_to`, ingestion time, expiration TTL) with mandatory writer provenance, deterministic write-time injection filtering, near-duplicate suppression, and strict read-only escaping for untrusted data.
3. **Structural, Co-Change & Miss-Event Edge Graph:** Unify AST import edges, strong Git co-change affinities, and historical context-miss links inside one persistent SQLite graph so multi-hop codebase neighbors surface without blind crawling.
4. **3-Tier (`Full / Compact / Skeleton`) Token-Budget Slicer:** Pack ranked files, dependencies, and active facts under an explicit token budget (`<= 32` structured candidates for downstream local router compatibility) while leaving raw file read/search tools enabled to capture misses.
5. **Mutation-Triggered Append-Only `[STATE_DELTA_CAPSULE]`:** Keep clean Turns `2..N` at zero extra bytes and zero prefix mutation, while appending one canonically sorted, quarantined tail capsule exclusively when verified workspace files or active facts change mid-session.

## User Stories

1. As a local developer running QuadGate daily, I want the Pass-0 database configured with incremental auto-vacuuming and safe compaction commands, so that reclaimed rows shrink disk usage immediately without blocking active sessions.
2. As an operator whose home directory or large scratch folders were once indexed, I want per-workspace file caps and safe default bounds enforced consistently across indexing and storage, so that non-project trees cannot bloat local state to hundreds of megabytes.
3. As a maintainer accumulating temporary test and feature-branch workspaces, I want idle unpinned workspaces automatically expired after a configurable TTL (defaulting to 30 days) with pin overrides for core repos, so that dead project indices disappear automatically.
4. As a storage-conscious user, I want trigram indexing configurable across bounded, disabled, and full modes, so that I avoid 30×+ substring index storage bloat while preserving fast exact and prefix search.
5. As an engineer inspecting local health, I want clear CLI diagnostics showing total size, reclaimable pages, per-workspace row counts, oldest idle workspace, and compaction savings in human and JSON formats, so that storage health is observable in seconds.
6. As an agent maintainer tracking operational state across sessions, I want facts stored bi-temporally with explicit validity start and close timestamps instead of destructive in-place overwrites, so that current state queries stay clean while historical point-in-time debugging remains exact.
7. As a session orchestrator storing transient findings (such as failing test commands or active port bindings), I want per-fact expiration TTLs supported natively, so that expired operational facts automatically drop out of active context retrieval.
8. As a security engineer defending against persistent memory poisoning, I want every stored fact tagged with source type, writer identity, review flag, and one of three trust tiers, so that unverified inputs can never impersonate verified codebase truth.
9. As a security lead, I want deterministic write-time screening to reject prompt-injection phrases, role-tag overrides, delimiter breakout sequences, encoded secret exfiltration attempts, and lock-tamper text before a fact ever commits to SQLite.
10. As an AI prompt architect, I want untrusted-tier facts strictly segregated from instructional context and rendered solely inside escaped read-only data delimiters, so that passive observations cannot hijack model control flow.
11. As a knowledge engineer preventing memory bloat from repetitive retries, I want write-time near-duplicate detection using normalized token similarity, so that redundant rephrasings of the same observation do not crowd out diverse context.
12. As a developer navigating unfamiliar modules, I want AST import links, strong Git co-change pairs, and historical miss-event links persisted in one queryable edge table, so that structurally coupled files surface together immediately.
13. As a skeptical engineer who still relies on direct search tools, I want normal file read and grep tools left enabled alongside graph slicing and every un-hinted mutation logged automatically as a reinforced miss edge, so that missing edges heal organically over time.
14. As a context-window budgeter, I want a hybrid retriever combining keyword ranking, graph neighbor traversal, and bi-temporal facts to pack context into Full, Compact, and Skeleton tiers strictly within a caller-defined token ceiling, so that prompt size stays bounded regardless of repo scale.
15. As a downstream machine-learning router consumer, I want structured slice candidates cleanly capped at 32 items or fewer with normalized relevance and tier metadata, so that local CPU cross-encoders run in single-digit milliseconds without overflow.
16. As an engineer working in high-stakes privacy repositories, I want every Tier-1 private marker, path glob, and secret/PII detector applied uniformly across stored facts, graph edges, 3-tier slices, and delta capsules, so that air-gapped secrets never cross into cloud context.
17. As a user optimizing API prompt-cache discounts, I want Turns 2 through N to emit zero extra bytes whenever workspace files and active facts remain unchanged since the previous session snapshot, so that upstream KV prefixes stay 100% intact.
18. As an engineer whose background watcher, linter, test runner, or parallel subagent edits a file mid-conversation, I want Turn `> 1` to detect the content change in under 3 milliseconds and append one canonically sorted delta capsule strictly at the prompt tail, so that the assistant sees fresh state without busting upstream KV prefixes.
19. As a user triggering manual conversation compaction, I want a compact reset signal to clear the session snapshot cleanly and emit a fresh Turn-1 Full/Compact/Skeleton anchor slice, so that post-compaction sessions rebuild exact working state immediately.
20. As a CLI user, I want native subcommands under the index namespace to check graph statistics, list or prune facts, preview token-budgeted slices, evict expired state, and compact storage, so that all Pillar 3 features work directly from the terminal.
21. As an MCP tool consumer inside Antigravity or external harnesses, I want dedicated MCP tools for hybrid token-budget slicing, bi-temporal fact inspection/recording, and index hygiene maintenance sharing one kernel database with daemon/in-memory parity.
22. As a formal methods maintainer, I want stateful compaction/TTL eviction, provenance quarantine, and session KV delta-capsule transitions verified with PVQ Triad specs and cryptographic invariant locks, so that bugs in graph state transitions cannot silently corrupt security or caches.
23. As a performance engineer, I want incremental workspace delta checks to finish under 3 milliseconds and 3-tier slice assembly to finish under 5 milliseconds locally with zero network dependency, so that interactivity never stalls behind local memory management.
24. As a skeptical stakeholder verifying production readiness before rollout, I want an end-to-end Pillar 3 benchmark proving real local database shrinkage from `>600 MB` down below `50 MB`, `100%` poisoning rejection, `>90%` token reduction, and `100%` KV-prefix stability across clean and delta turns.

## Implementation Decisions

Pillar 3 will evolve QuadGate's existing Pass-0 indexing and kernel control plane through five modular subsystems designed around clean, isolated interfaces and additive backward-compatible storage upgrades:

1. **Storage & Hygiene Engine:**
   - Extend the unified Pass-0 SQLite store rather than introducing a second database file, keeping file gists, FTS indices, workspace metadata, bi-temporal facts, and graph edges transactionally consistent inside one WAL database.
   - Configure SQLite incremental auto-vacuuming on initialization and perform safe one-time reorganization migration when upgrading legacy non-vacuuming databases, accompanied by explicit incremental vacuuming and space-reclaim telemetry.
   - Add a persistent workspace metadata registry tracking last access time, last indexed time, entity counts, pinned status, workspace TTL in days (defaulting to 30), and per-workspace trigram policy across bounded, disabled, and full modes.
   - Enforce deterministic file caps during workspace traversal and exclude mega-trees safely so oversized root folders cannot exhaust disk or query latency.

2. **Bi-Temporal Fact Store & Provenance Gate:**
   - Build a standalone deep module encapsulating transactional bi-temporal fact writes, point-in-time queries, valid-window closures (`valid_to` stamped rather than overwriting prior truth), and TTL expiration filtering.
   - Enforce a mandatory provenance envelope on every write capturing source category, writer identifier, review flag, expiration timestamp, and three-level trust classification (verified first-party truth, internal telemetry, and untrusted external data).
   - Run every candidate fact through a deterministic write-time security sanitizer blocking prompt-injection directives, role breakout markers, delimiter smuggling, encoded exfiltration payloads, invariant lock tampering, and Tier-1 private secret exposure, followed by normalized token-Jaccard near-duplicate suppression.
   - Isolate untrusted-tier facts behind dedicated formatting helpers that escape delimiter patterns and wrap content strictly inside read-only quoted data blocks.

3. **Persistent State Edge Graph:**
   - Extend the unified database with a typed, weighted directed edge store unifying AST import relationships, historical version-control co-change weights exceeding relevance thresholds, verified miss-event associations learned from tool traces, and fact-to-symbol anchors.
   - Bridge existing in-session miss-event tracking and Git co-change calculation seamlessly into the persistent edge store so structural neighborhoods compound across daemon restarts and multi-session workflows.

4. **Hybrid Multi-Tier Token-Budget Slicer:**
   - Build a standalone deep module ranking workspace nodes via unified hybrid scoring across FTS5 keyword relevance, AST fan-in and import proximity, co-change affinity, miss-event boosts, and active bi-temporal facts.
   - Pack selected nodes greedily within the caller's token ceiling across three progressive detail tiers: Full detail (complete gist, AST function hashes and yield counts, verified facts, and bounded snippet) for primary targets, Compact detail (signature outline, gist, and edge rationale) for immediate neighbors, and Skeleton detail (path and top identifiers) for peripheral context.
   - Cap structured slice candidate output at 32 entries to remain directly compatible with fast local cross-encoder routing, while preserving raw agent search and read tools outside the graph so unpredicted mutations reinforce miss edges automatically.

5. **Cache-Aligned Tail Delta Capsule Assembler & Surface Integration:**
   - Build a standalone deep module tracking canonical session content snapshots across turns and workspaces; keep Turns 2 and beyond completely silent with zero prompt modification when no indexed file hash, function AST hash, or active fact has changed.
   - Upon mid-session file or verified-fact mutation (outside explicit compaction resets), deterministically assemble one canonically sorted, token-capped delta capsule strictly appended to the prompt tail so prior prefix bytes remain unchanged.
   - Wire Turn-1 slicing and Turn-2+ delta capsules cleanly into the intake gate, schedule periodic TTL and hygiene maintenance in the local daemon, add explicit index management subcommands to the CLI, and expose structured slicing, fact management, and compaction tools over the stdio MCP bridge under unified air-gap rules.

## Testing Decisions

Tests will exercise strictly observable contracts, transactional invariants, security rejection guarantees, token/size bounds, and byte-level KV-prefix immutability using temporary workspaces and isolated SQLite databases rather than peeking into private helpers:

1. **Storage Hygiene & Compaction Tests:** Construct bloated multi-workspace fixtures (including expired idle workspaces, stale TTL facts, and legacy non-vacuumed databases), run automated eviction and explicit compaction, and assert reclaimed disk space drops substantially while pinned workspaces remain untouched and FTS searches stay accurate.
2. **Bi-Temporal, Provenance & Anti-Poisoning Tests:** Verify closed-window point-in-time queries alongside active queries, near-duplicate suppression above the similarity threshold, `100%` rejection of adversarial prompt-injection/tamper payloads, escaped read-only containment for untrusted-tier facts, and air-gap enforcement across Tier-1 private content.
3. **Graph Edge & 3-Tier Slicing Tests:** Populate multi-module fixtures with AST imports, Git co-change history, and runtime miss events; assert `Full`, `Compact`, and `Skeleton` tier assignment strictly obeys the configured token budget, candidate counts never exceed 32, and missing edges reinforce after un-hinted mutations.
4. **KV-Prefix Immutability & Tail Delta Tests:** Replay multi-turn session transcripts verifying zero extra bytes on clean Turns `2..N`, deterministic canonically sorted tail-only delta capsules on simulated background file/fact mutations, zero mutation of prior system or historical turn prefixes, and clean reset behavior on compaction flags.
5. **PVQ Formal Verification (Mandatory Triad Specs):** Require full Triad specs (Safety, Non-Vacuity Canary, Weak-Fairness Liveness), red-first mutation proofs, cryptographic invariant locks, and 3-line audit cards for the three high-risk stateful/security components:
   - Storage compaction and TTL/pin workspace eviction state machine (ensuring pinned or active data is never lost).
   - Provenance and anti-poisoning quarantine state machine (ensuring untrusted or injected payloads can never reach instruction-slot emission).
   - Multi-turn session snapshot and tail delta capsule state machine (ensuring prefix immutability holds across interleavings and compaction resets).
6. **Prior Art:** Follow existing contract validation (`extra="forbid"`), sub-millisecond timing assertions under idle load, fail-closed security tests, and end-to-end signed benchmark harnesses established in the repository test suite.

## Out of Scope

- **Lazy SCIP Cross-File Type Indexing (`v3`):** Full compiler-grade SCIP indexer integration and type-hierarchy call graphs are deferred to Horizon `v3`.
- **Full Chat-Transcript Abolition (`v3`):** Replacing linear conversation logs entirely with a pure event-sourced state bus is deferred to Horizon `v3`.
- **Multi-Host / Distributed Graph Sync:** Replication of `bi_temporal_facts` or `state_edges` across networked developer machines is outside single-host local daemon scope.
- **Unobservable External Watcher Guarantees:** OS-specific filesystem watcher notification gaps or editor lock delays remain bounded by synchronous `mtime + content_hash` checks and will be surfaced explicitly as an external assumption in the 3-line `SPEC_AUDIT.md` contract card.
- **Remote Issue Tracking Integration:** Pushing local PRD or issue files to external GitHub issue APIs remains excluded.

## Further Notes

- Companion architectural specification: [`docs/PILLAR3_ATOMIC_STATE_GRAPH_SPEC.md`](../docs/PILLAR3_ATOMIC_STATE_GRAPH_SPEC.md).
- Grounded empirical motivation: Live measurement on the development host recorded a `635.82 MB` local Pass-0 SQLite index holding `124,520` rows across `41` workspaces (`~17 MB` gist text), alongside local PoC validation demonstrating `-99.29%` token reduction, `20/20` poison rejections, and `100%` KV-prefix preservation with append-only tail delta capsules.
