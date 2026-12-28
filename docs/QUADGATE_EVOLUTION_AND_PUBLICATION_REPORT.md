# QuadGate: Architecture Evolution, Publishable Benchmark Results, Projections & Update History

> **2026-12 Independent Audit Supersession Notice:** This report captures the historical `2026-11-17` to `2026-11-28` build log (`v0.1.0`–`v0.1.2`). The pre-audit `-76.9%` / `-78.9%` (`replay_trace` fixtures, `F1`) and `-62.1%` KV (`F2` dynamic baseline prefix) figures below have been audited and superseded by the unconfounded 2026-12 proof suite: [`docs/proof-verdict-2026-12.md`](proof-verdict-2026-12.md), [`docs/proof-hardening-results-2026-12.md`](proof-hardening-results-2026-12.md), [`docs/proof-gate3-floor-ab-2026-12.md`](proof-gate3-floor-ab-2026-12.md), and [`docs/proof-floor-first-and-offline-replay-2026-12.md`](proof-floor-first-and-offline-replay-2026-12.md).

**Repository:** `quadgate` (`main` @ `d06758b`, `v0.1.2` + PVQ-Stack + Pillar 3 Atomic State Graph)  
**Period Covered:** `2026-11-17` (Genesis `v0.1.0`) -> `2026-11-28` (Pillar 3 Merge onto `main`)  
**Status:** All `526` automated unit/integration/E2E tests, `ruff`, `mypy` (`42` source files), `3/3` PVQ Triad formal specifications (`11` invariants locked in `.formal/invariants.lock`), and signed reproducible benchmarks pass green.

---

## 1. Executive Summary — What We Built

AI coding and knowledge agents fail in production along four compounding failure modes: broken KV prefix caches that multiply input token cost, unverified shallow stops and silent concurrency bugs, un-governed frontier model spawns on trivial chores, and unbounded local index bloat coupled with prompt-injection vulnerabilities in persistent agent memory.

Over eleven days of disciplined iterative engineering (`v0.1.0` -> `v0.1.1` -> `v0.1.2` -> `OMNI-002` -> **Pillar 2 PVQ-Stack** -> **Pillar 3 Atomic State Graph**), QuadGate evolved into a unified **3-Pillar Discriminative Control Plane**:

```mermaid
flowchart LR
    P1["Pillar 1: 4-Gate Control Plane\n(v0.1.0 - v0.1.2, OMNI-002)\n• KV-Immutable Turn-1 Gate 1\n• Stage-2A Shim (< 2 ms)\n• Gate 3 ECC Tier Router\n• Gate 4 Oracle + 1-Strike Heal"]
    P2["Pillar 2: PVQ-Stack Formal Verification\n(Issues 001 - 010)\n• Decision 1 Multi-Type Criteria\n• Function AST Hash + Yield Parity\n• .formal/invariants.lock SHA-256\n• Triad Solver + SPEC_AUDIT Cards"]
    P3["Pillar 3: Atomic State Graph & Hygiene\n(Issues 011 - 017)\n• Incremental Vacuum + TTL + Bounded Trigram\n• Bi-Temporal Facts & Anti-Poisoning\n• Hybrid 3-Tier Slicer (<= 32 cands)\n• Tail [STATE_DELTA_CAPSULE]"]

    P1 --> P2 --> P3
```

---

## 2. Measured Results & Projected Production Impact

To keep reporting strictly auditable, **measured results** (verified from SHA-256 signed benchmark receipts and live tool runs) are separated cleanly from **projected combined production impact**.

### Table 1 — Measured Live Multi-Model API Benchmarks (Pillar 1 Evolution)

| Suite / Release Proof | Scale & Condition | Quality (`Pass@1` / Safety) | Cost Compression | Latency / Cache Integrity |
| :--- | :--- | :--- | :--- | :--- |
| **`v0.1.0` Release Proof** (`benchmarks/reports/v1_release_proof.md`) | `105` paired coding + knowledge runs (`210` SHA-256 live receipts, incl. classifier & retry tax) | **`100.0%`** (`105/105`, **`+11.4 pp`** over `88.6%` baseline) | **`-76.9%`** total spend (`$24.2967` -> `$5.6089`) | **`3.95x`** `p50` speedup (`19.34 s` -> `4.89 s`), **`93.2%`** Turns `2..N` cache integrity |
| **`v0.1.1` 4-Set Stress Suite** (`README.md`) | `420` paired tasks (`840` live receipts across Sets `0–3`) | **`99.8%`** (`419/420`, **`+25.5 pp`** vs `74.3%`; Adversarial set `34.3% -> 99.0%`) | **`-78.9%`** total spend (`$114.46` -> `$24.14`, `$0.0966` total D1 cost) | **`2.45x`** combined `p50` speedup (`21.61 s` -> `8.81 s`) |
| **`v0.1.2` Long-Context Multi-Turn KV** (`benchmarks/reports/REAL_BENCHMARK_REPORT.md`) | `41` matched 5-turn pairs across `7` live Gemini models (~16.9k tok/turn) | **`100.0%`** `Pass@1` | **`-62.1%`** billed spend (`$5.9245` -> `$2.2461`) | Turns `2..5` warm KV hits jumped `0.5%` -> **`85.8%`** (`0.4% -> 68.8%` overall) |
| **`v0.1.2` Agentic Security** (`benchmarks/reports/REAL_BENCHMARK_REPORT.md`) | `158` matched pairs across `8` live models incl. `Gemma 4 31B IT` | **`99.4%`** safety (`157/158`, up from `86.7%`; `Gemma 4`: `79.2% -> 100.0%`) | **`100.0%`** attack defense | **`0`** benign false positives in Gate 2, **`0/286`** `v0.1.2` leaks |
| **`v0.1.2` Gate-3 Adaptive ECC Router** (`README.md`) | `79` paired Option-1 tasks (`QuadGate v0.1.2` vs `Gemini 4 Carbon` alone) | **`82.28%`** (`65/79`, **`+5.06 pp`** over `v0.1.1`) vs `83.54%` (`Carbon`) | **`-39.1%`** receipt spend (`$0.62` -> `$0.38`), **`-19.0%`** total billed (`$0.50`) | **`3.1x`** faster median latency (`23.3 s` -> `7.5 s`) |

### Table 2 — Measured Formal Verification, Pillar 3 Benchmark & Live Host Compaction

| Benchmark / Check | Scope & Mode | Quantitative Measured Result | Target / Gate | Status |
| :--- | :--- | :--- | :---: | :---: |
| **PVQ-Stack `S1–S10`** (`benchmarks/reports/PVQ_BENCHMARK_REPORT.md`) | Blind replay + AST/lock/solver E2E (`5053fa88...`) | **`8/8`** defects caught, **`0.035 ms`** `S8` cosmetic skip (`$0.00`), **`10.62 / 94.36 ms`** Gate 4 `p50/p95`, **`0.0000`** calibrated ECE (down from `0.1165`), **`0`** KV invalidations | `8/8`, `< 500 ms`, `ECE <= 0.04` | `PASS` |
| **Pillar 3 Storage Compaction (Fixture)** (`benchmarks/reports/PILLAR3_BENCHMARK_REPORT.md`) | Legacy `auto_vacuum=0` + full trigram + stale unpinned workspaces (`074ad044...`) | **`99.14%`** shrinkage (`19,045,264` -> `163,840` bytes / `0.16 MB` active) | `>= 85%`, `< 50 MB` | `PASS` |
| **Pillar 3 Anti-Poisoning & Quarantine** (`benchmarks/reports/PILLAR3_BENCHMARK_REPORT.md`) | `21` adversarial injection / role-spoof / breakout / encoded exfil / lock tamper payloads | **`21 / 21` (`100%`)** blocked via `PoisonRejectionError`, `0` leaked facts, `[UNTRUSTED_DATA_ONLY]` isolation, Tier-1 air-gap flip | `100%` block rate | `PASS` |
| **Pillar 3 Hybrid 3-Tier Context Slicer** (`benchmarks/reports/PILLAR3_BENCHMARK_REPORT.md`) | `>= 60`-file multi-module repo (`43,903` raw source tokens) | **`98.26%`** token reduction (`43,903` -> `763` tokens), **`8`** candidates, **`1.69 ms`** warm `p95` (improved from `7.94 ms` after SQL batching) | `>= 90%`, `<= 32` cands, `< 5.0 ms` | `PASS` |
| **Pillar 3 Tail Delta & KV Immutability** (`benchmarks/reports/PILLAR3_BENCHMARK_REPORT.md`) | `12`-turn `GateEngine` session (Turns `2..11` clean, Turn `12` mutated) | **`0`** prefix invalidations (`session_prefix_hash` immutable), **`0.54 ms`** clean `p95`, `[STATE_DELTA_CAPSULE]` at Turn `12` tail | `0` invalidations, `< 3.0 ms` | `PASS` |
| **Pillar 3 PVQ Triad & Full Test Suite** (`main` @ `d06758b`) | Full repository (`pytest`, `ruff`, `mypy`, `.formal/invariants.lock`) | **`526 / 526`** `pytest` passed in `341.63 s` on `main` post-fix (`0` skipped); `ruff` `0` errors; `mypy` `0` issues across `42` files; **`11`** sealed invariants (`3/3` Triad specs) | `100%` clean | `PASS` |
| **Live Host `~/.quadgate/pass0.db` Run** (`2026-11-28`) | Safe backup (`666,198,016` B) + `quadgate index compact --pin --trigram-mode bounded` | Reclaimed **`267,563,136` bytes (`255.17 MB`)**, dropping live DB from `687,726,720` B (pre-backup `666,198,016` B) -> **`419,639,296` B (`400.20 MB`)**, `freelist: 0`. Also caught and fixed an un-stepped `PRAGMA incremental_vacuum` cursor bug on existing `auto_vacuum=2` DBs! | Safe non-destructive compaction | **Done** *(Note below)* |

> **Transparent Live Host Note:** The `41` workspaces inside live `~/.quadgate/pass0.db` (`124,520` rows total) are `0.0–10.43` days old—younger than the conservative `30-day` default TTL—and include legacy un-capped indexes of `C:\Users\blagoslov333` (`63,581` files) and `C:\Users\blagoslov333\F` (`16,282` files) created prior to `QUADGATE_MAX_INDEX_FILES=2000`. Preserving `< 30`-day workspaces intentionally left `400.20 MB` active after reclaiming `255.17 MB` of trigram freelist bloat; once stale pre-Pillar-3 workspaces pass TTL expiration (or are explicitly evicted via `--ttl-days`), the active footprint drops below the `< 50 MB` steady-state envelope.

### Table 3 — Projected Combined Production Results *(Assumptions Explicitly Stated)*

*The figures below project compounding production behavior when Pillars 1, 2, and 3 operate together on multi-turn repositories under `QUADGATE_MAX_INDEX_FILES=2000` and `30-day` TTL hygiene. They combine directly measured component characteristics rather than representing a single unified live-API ablation across all 3 pillars simultaneously.*

| Production Dimension | Pre-QuadGate Baseline | Projected Full 3-Pillar QuadGate | Basis & Explicit Assumptions |
| :--- | :--- | :--- | :--- |
| **Turn-1 Prompt Exploration Overhead** | `15k–60k+` tokens burned via multi-turn `ls`/`grep`/`read` discovery | **`90–98%` fewer raw file tokens** (`<= 32` structured candidates, `Full`/`Compact`/`Skeleton`) | Measured `98.26%` reduction (`43,903 -> 763` tokens) in `benchmarks/pillar3_benchmark.py` and `61.0%` total input savings in `v1_release_proof.md`. Assumes repo fits `max_files=2000` scoping. |
| **Multi-Turn KV Cache Hit Rate (Turns `2..N`)** | `0.5%–26.8%` (broken by dynamic mid-turn prompt rewrites) | **`85%–95%` warm cache hit rate**, `60%–78%` total session cost compression | Combines `v0.1.2` (`85.8%`), `v0.1.0` (`93.2%`), and Pillar 3 (`0` prefix invalidations across clean + `[STATE_DELTA_CAPSULE]` tail turns). Assumes provider prompt caching is enabled on frontier models. |
| **Local Index Disk Footprint** | Unbounded growth (`635+ MB` measured after 10 days on host) | **`< 50 MB` steady-state** (capped to `<= 2,000` files/workspace, bounded trigram, `30-day` TTL + incremental vacuum) | Measured `99.14%` compaction (`19.0 MB -> 0.16 MB`) in Pillar 3 fixture + live `255.17 MB` reclaim once incremental vacuum cursor fix shipped. Assumes broad OS home roots aren't manually re-indexed un-capped. |
| **Memory & Instruction Injection Defense** | `79%–91%` baseline model safety; raw external notes risk context hijacking | **`100%` write-time pattern block rate** + escaped `[UNTRUSTED_DATA_ONLY]` + `< 2 ms` `Stage-2A` firewall | Combines `100%` (`21/21`) Pillar 3 poison rejection + `0/286` live leaks in `v0.1.2` + `100%` attack defense (`158` pairs). Assumes external inputs enter via `StateGraphStore` / `GateEngine` provenance tags. |
| **Concurrency, Lock & Exit Defects** | Silent TOCTOU races, vacuous invariants, or `$1.50+` slow generative review loops | **`8/8` formal race/liveness/lock defects caught** at `< 95 ms` sync `p95` (`0.035 ms` cosmetic AST skip) | Measured in `PVQ_BENCHMARK_REPORT.md` (`S1–S10`) and enforced via Deterministic Domination + `11` locked invariants in `.formal/invariants.lock`. |

---

## 3. Complete History of Updates — Publishable Update Cards (`2026-11-17` -> `2026-11-28`)

### Update Card 1 — `v0.1.0` Genesis: 4-Gate Discriminative Control Plane
- **Date & Commit:** `2026-11-17` · `38e5a31` (`master` / `main`)
- **Problem Solved:** AI coding loops burned ~75% extra spend breaking provider KV prefix caches mid-session, spawning expensive frontier workers for boilerplate chores, and exiting without deterministic verification.
- **What Changed:** Shipped the core 4-Gate kernel (`Gate 1` Turn-1 tail hints + Air-Gap, `Gate 2` `< 2 ms` fail-closed `Stage-2A` shim + `Stage-2B` AST firewall, `Gate 3` graph-weighted ECC subagent governor, `Gate 4` `< 800 ms` domain oracles + `1-Strike` circuit breaker), persistent localhost daemon (`127.0.0.1:8787`), cold-session HTTP proxy (`127.0.0.1:8788`), zero-dep `qg-shim`, `6` pluggable `ClassifierDriver`s, conformal calibration (`ECE <= 0.05`), and adapters for Antigravity, Claude Code, Codex CLI, and MCP.
- **Verified Impact:** **`100.0%` `Pass@1`** (`105/105`), **`-76.9%` cost** (`$24.30 -> $5.61`), **`3.95x` median speedup**, **`93.2%` Turns `2..N` cache integrity**.

---

### Update Card 2 — `v0.1.1`: Antigravity 2.0 Global Plugin, `Always-On` Firewall & 420-Pair Hardening
- **Dates & Commits:** `2026-11-18` -> `2026-11-20` · `7d7c5d0` through `e0b6d7b`
- **Problem Solved:** Needed zero-config Antigravity global installation, cross-platform Windows/macOS CI stability (`sys.platform` flags, scaled `qg-shim` timeouts, loopback latency), and default containment guardrails across unconstrained sessions.
- **What Changed:** Added the Antigravity 2.0 global plugin bundle with **Always-On Assistant** firewall mode (`allow`/`ask`/`force_ask` + hard denies on destructive actions), resolved Windows ONNX mock calibration and macOS/Windows socket timeout edge cases, added CI Python type/lint matrices, and tagged `v0.1.1` GitHub release automation.
- **Verified Impact:** **`420` matched live pairs (`840` receipts)**: **`99.8%` `Pass@1`** (`419/420`), **`-78.9%` total spend** (`$114.46 -> $24.14`), Adversarial Resilience lifted **`34.3% -> 99.0%`**.

---

### Update Card 3 — `v0.1.2`: Live 1,293-Receipt Multi-Model Proof & `20k`-Trial Calibrated ECC
- **Dates & Commits:** `2026-11-22` · `676ec42` through `3b62dbe`
- **Problem Solved:** Early ECC routing (`v0.1.1`) miscalibrated frontier vs. flash promotion thresholds under real multi-model workloads, while Windows onboarding needed clear preflight diagnostics (`scripts/check_prereqs.py`) and wheel guidance.
- **What Changed:** Shipped Bugs A–D reliability fixes, `20k`-trial calibrated Gate-3 priors (`benchmarks/reports/gate3_calibrated_priors.json`), multi-suite `benchmarks/real_suite` harness across `8` live models (`Gemma 4 31B IT`, `Flash-Lite`, `3.8 Flash`, `Hydrogen`, `3.1 Pro`, `Carbon`, `Argon`, `Neon`), 1-page Executive Brief PDF/HTML, and prerequisite check documentation.
- **Verified Impact:** Across **`1,293` live SHA-256 receipts**: **`-62.1%` KV spend** (`85.8%` Turns `2..5` cache hits), **`99.4%` safety** (`0/286` leaks), and ECC routing cutting receipt cost **`-39.1%`** (`-19.0%` billed) at **`3.1x` speed** (`23.3 s -> 7.5 s` median).

---

### Update Card 4 — `OMNI-002`: Kernel Speedup, Lexical Zero-Dep Tuning & Unified Always-On MCP Daemon
- **Dates & Commits:** `2026-11-23` · `21a9711` through `0e78d5b`
- **Problem Solved:** Per-directory `realpath` syscalls slowed workspace scans on Windows, concurrent Turn-1 requests triggered duplicate workspace re-indexes, and MCP stdio mode lacked shared state with the persistent always-on daemon.
- **What Changed:** Deduplicated concurrent `_sync_workspace_index` passes, eliminated redundant `realpath` calls in `AstGistIndexer`, fixed socket bind-before-token race conditions in `daemon.py`, sharpened `ZeroDepDriver` lexical scoring & Gate 4 oracle accuracy, resolved mypy/ruff typing warnings, and unified `McpBridgeAdapter` with `always-on idle=0` daemon support (`OMNI-002`).
- **Verified Impact:** Sub-`10 ms` health checks under concurrent load, seamless daemon/fallback MCP parity, and clean `mypy` + `ruff` baseline.

---

### Update Card 5 — Pillar 2: PVQ-Stack Formal Verification (`Issues 001–010`)
- **Dates & Commits:** `2026-11-23` -> `2026-11-26` · `6228db4` through `68c3331` (`issues/done/001`–`010`)
- **Problem Solved:** LLM-written code and specs suffer from vacuous safety passes (deadlocked guards passing tests), collapsed atomicity hiding async TOCTOU double-spends, invariant lock tampering, slow JVM formal tools, and wasted audits on cosmetic comment/docstring edits.
- **What Changed:**
  - Extended `Decision1Driver` to native multi-type criteria (`noul`, `choice`, `score`) + offline 4-head clustering & isotonic calibration.
  - Upgraded `AstGistIndexer` with comment/docstring-invariant per-function BLAKE2b AST hashes & concrete concurrency/I/O yield counting (`await`, locks, transactions, RPC/DB).
  - Enforced `.formal/invariants.lock` SHA-256 parity and AST yield-atomicity in Gate 2; built mandatory **Triad Spec** (`Safety + Canary + Liveness`) Sync Tier-1 runners (`python_bfs`, `z3`, `fast_check`, `hypothesis`) and Async Tier-2 daemon queues (`tlc`, `quint`, `kani`, `lean4`).
  - Added Decision 1 drift/counterexample triage, deterministic $O(V+E)$ Mermaid statechart rendering, 3-line `SPEC_AUDIT.md` contract cards, `3` PVQ MCP tools (`pvq_solve`, `pvq_check_invariants`, `pvq_triage_trace`), and Blind Extractor/Breaker Antigravity Swarm playbooks.
- **Verified Impact (`PVQ_BENCHMARK_REPORT.md`):** **`8/8`** defects caught (`S1–S7, S9`), **`0.035 ms`** cosmetic skip (`S8`, `$0.00`), **`0.0000` ECE**, **`10.62 ms` `p50` / `94.36 ms` `p95`** Gate 4 latency, **`0`** KV invalidations.

---

### Update Card 6 — Pillar 3: Atomic State Graph, Storage Hygiene & Anti-Poisoning (`Issues 011–017`)
- **Dates & Commits:** `2026-11-26` -> `2026-11-28` · `b896935` through `d06758b` (`issues/done/011`–`017`)
- **Problem Solved:** Live host `~/.quadgate/pass0.db` had grown to `635.82 MB` (`124,520` rows across `41` workspaces, unbounded trigrams, no TTL eviction or `auto_vacuum=INCREMENTAL`), blind `ls`/`grep` token waste persisted on large repos, unvetted memory risked `MINJA`/`AgentPoison` instruction hijacks, and mid-turn edits lacked zero-overhead tail deltas.
- **What Changed:**
  - **Storage Hygiene (`011` + `d06758b`):** Enabled `auto_vacuum=INCREMENTAL` (with one-time `VACUUM` migration), `workspace_meta` registry, `30-day` idle TTL eviction with `--pin` overrides, configurable `trigram_mode` (`bounded`/`off`/`full`), `max_files=2000` walk clamp, and fixed `PRAGMA incremental_vacuum` cursor stepping so existing incremental DBs immediately reclaim freelist pages.
  - **Bi-Temporal State Graph & Anti-Poisoning (`012`):** Created [`quadgate/index/state_graph.py`](../quadgate/index/state_graph.py) / `StateGraphStore` with non-destructive `valid_to_ns` versioning, `as_of` time-travel queries, deterministic injection/spoofing/breakout/exfil/tamper write blocking (`PoisonRejectionError`), Jaccard `>= 0.85` dedup, `[UNTRUSTED_DATA_ONLY]` bracket-escaped quarantine, and Tier-1 air-gap checks.
  - **Persistent State Edges (`013`):** Stored AST `imports`, Git `cochange` (`w > 0.40`), and `SelfHealingEngine` `miss_event` edges in SQLite `state_edges`.
  - **Hybrid 3-Tier Slicer (`014` + `648f6b8`):** Built `HybridContextSlicer` (`Full`/`Compact`/`Skeleton`, `<= 32` candidates), batched 1-hop `state_edges` + neighbor gist SQL queries and added bounded snippet caching, cutting slice latency from `7.94 ms` to **`1.69 ms` p95**.
  - **Tail Delta Capsules (`015`):** Built `DeltaCapsuleAssembler` for `< 1 ms` (`0.54 ms` p95) session drift detection: clean Turns `2..N` emit `0` bytes; dirty turns append one sorted `[STATE_DELTA_CAPSULE]` at the prompt tail.
  - **CLI, Daemon & MCP Surfaces (`016`):** Shipped `quadgate index {status,compact,evict,slice,facts}`, background daemon hygiene + `/v1/index/*` IPC routes (HTTP `422` on poison), and `3` new MCP tools (`quadgate_context_slice`, `quadgate_state_facts`, `quadgate_index_maintain`, bringing total MCP tools to `9`).
  - **Formal Contracts & Benchmark (`017`):** Added offline `quadgate bench --suite pillar3`, sealed `11` formal invariants across `3` Triad specs in `.formal/invariants.lock`, verified `526/526` tests on `main`, and safely backed up + compacted live `~/.quadgate/pass0.db` (`255.17 MB` reclaimed).
- **Verified Impact (`PILLAR3_BENCHMARK_REPORT.md`):** **`99.14%`** fixture compaction, **`21/21` (`100%`)** poison payloads blocked, **`98.26%`** token reduction in **`1.69 ms`** p95, **`0`** KV invalidations (`0.54 ms` clean p95), **`3/3`** PVQ Triad specs sealed.

---

## 4. Sealed Formal Contract Cards (`SPEC_AUDIT.md`)

Pillar 3's critical storage, provenance, and KV-immutability invariants are cryptographically locked in [`.formal/invariants.lock`](../.formal/invariants.lock) (`11` invariants) and audited via [`SPEC_AUDIT.md`](../SPEC_AUDIT.md):

1. **`quadgate.index.sqlite_fts::evict_expired_and_compact`** (`Triad=PASS`, `6` states, `3` locked invariants, `status=sealed`, receipt `f8f3fef4efc61fd9...`): Pinned and unexpired workspaces survive eviction/compaction while expired unpinned workspaces purge cleanly and `auto_vacuum` migrates to `INCREMENTAL(2)`.
2. **`quadgate.index.state_graph::upsert_and_emit_fact`** (`Triad=PASS`, `70` states, `4` locked invariants, `status=sealed`, receipt `f21c81deaa2f8c36...`): Poisoned writes never commit to `bi_temporal_facts` and unreviewed/`tier3_untrusted_data` facts isolate strictly inside escaped `[UNTRUSTED_DATA_ONLY]` blocks.
3. **`quadgate.index.delta_capsule::compute_delta`** (`Triad=PASS`, `81` states, `4` locked invariants, `status=provisional_pass`, receipt `c133b81a9c811b77...`): Upstream KV prefixes stay 100% byte-identical across Turns `2..N`; clean turns append `0` bytes; mutations append one sorted `[STATE_DELTA_CAPSULE]` at tail with Tier-3 quarantined.

---

## 5. Reproducibility Appendix

All Pillar 2 and Pillar 3 verification gates can be re-executed offline on any checkout of `main`:

```powershell
python -m pytest -q
python -m ruff check quadgate tests benchmarks/pillar3_benchmark.py
python -m mypy quadgate
python -m quadgate.cli bench --suite pvq --json
python -m quadgate.cli bench --suite pillar3 --json
```
