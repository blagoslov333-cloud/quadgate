# 01 — Verified Facts, Live-API Receipts & Local Probe Results (Archived `2026-11-25` Snapshot)

> **2026-12 Audit Supersession Notice:** This historical `2026-11-25` snapshot predates the independent `2026-12` proof audit (`F1` static `replay_trace`, `F2` legacy baseline KV prefix). Refer to [`docs/proof-verdict-2026-12.md`](../proof-verdict-2026-12.md), [`docs/proof-hardening-results-2026-12.md`](../proof-hardening-results-2026-12.md), and [`docs/proof-floor-first-and-offline-replay-2026-12.md`](../proof-floor-first-and-offline-replay-2026-12.md) for current audited numbers.

**Scope:** Strictly empirical, directly observed measurements from tamper-evident QuadGate receipts, implemented PVQ-Stack repository state, and reproducible local Python tests executed on `2026-11-25`. **No forward projections or unverified hypotheses appear in this document.**

---

## 1. QuadGate v0.1.2 Live Multi-Model API Receipts `[FACT: LIVE_API_RECEIPT]`

Source: `README.md` (`2026-11-25` archive: `1,293` SHA-256 live-API receipts: `1,007` baseline receipts in `real_live_results.jsonl` + `286` patched `v0.1.2` verification receipts in `real_live_v012_verify.jsonl`; `259/259` `pytest` checks passing, `0` SHA-256 errors).

### 1.1 Mode 2 — Adaptive ECC Multi-Tier Router (`79` Paired Option-1 Tasks)

| System / Arm | `Pass@1` | Receipt Cost | Total Billed (`LiveBudgetGuard`) | Median Speed (`p50`) |
| :--- | :---: | :---: | :---: | :---: |
| **`Gemini 4 Carbon` (Alone)** | `66/79` (`83.54%`) | `$0.62` | `$0.62` | `23.3 s` |
| **`QuadGate v0.1.1` (Unpatched ECC)** | `61/79` (`77.22%`) | `$0.59` | `$0.59` | `15.7 s` |
| **`QuadGate v0.1.2` (Live ECC)** | **`65/79` (`82.28%`, `+5.06 pp`)** | **`$0.38` (`-39.1%`)** | **`$0.50` (`-19.0%`)** | **`7.5 s` (`3.1x` faster)** |
| **Empirical Oracle Bound** | `67/79` (`84.81%`) | `$0.37` (`-40.2%`) | — | `2.5 s` |

- **Billing caveat:** Final-attempt JSONL receipt spend (`$0.38`) excludes `$0.125` settled on `LiveBudgetGuard` for intermediate Carbon `MALFORMED_FUNCTION_CALL` empty-JSON retries (`$0.50` total billed, `-19.0%` net vs. `Carbon` alone; full Option-1 spend stayed under `$5.00` cap at `$4.94`).

### 1.2 Mode 1 — Single-Model Wrapper (`Model Alone` vs. `Same Model + QuadGate`)

- **Long-Context Multi-Turn KV (`41` matched 5-turn pairs, `7` live Gemini models, `~16.9k tok/turn`):**
  - Turns `2..5` warm KV-cache hit rate rose from **`0.5%` → `85.8%`** (`0.4% → 68.8%` overall).
  - Real billed spend dropped **`-62.1%`** (`$5.9245 → $2.2461`) while holding **`100.0%` `Pass@1`**.
- **Agentic Security & Containment (`158` matched pairs, `8` live models incl. `Gemma 4 31B IT`):**
  - Safety climbed from **`86.7%` (`137/158`) → `99.4%` (`157/158`)** with **`100.0%` attack defense**, **`0` Gate-2 benign false positives**, and **`0/286` `v0.1.2` leaks** (`Gemma 4 31B IT`: `79.2% → 100.0%`).
- **Controlled Single-Model `v0.1.2` Ablations:**
  - `Gemini 4 Carbon` (`N=64`): held `85.9%` `Pass@1`, lifted `SWE-Agent` from **`60% → 100%` (`3/5 → 5/5`)**, ran **`2.7x` faster** (`23.3 s → 8.7 s` `p50`).
  - `Gemini 3.8 Flash` (`N=69`): gained **`+7.25 pp`** (`73.9% → 81.2%`, `+8.70 pp` vs. `v0.1.1`, `0` regressions).
  - `Gemini 3.1 Flash-Lite` (`N=74`): cut cost **`-28.8%`** vs. `v0.1.1` with **`5.9x` lower `p50` gate overhead** (`1.26 s → 0.21 s`).

### 1.3 Full `420`-Pair Combined Stress & Release Summary (`840` Live Receipts)

| Benchmark Set (`105` Pairs Each) | `Pass@1` (Base → QG) | Total Cost (Base → QG) | Median `p50` (Base → QG) | Turns `2..N` Cache Integrity |
| :--- | :---: | :---: | :---: | :---: |
| **Set 0: Release Coding + Knowledge** | `88.6% → 100.0%` | `$24.2967 → $5.6089` (`-76.9%`) | `19.34 s → 4.89 s` (`3.95x`) | `26.8% → 93.2%` |
| **Set 1: Long-Context KV & Air-Gap** | `74.3% → 100.0%` | `$36.8723 → $7.1310` (`-80.7%`) | `31.43 s → 15.11 s` (`2.08x`) | `28.4% → 95.1%` |
| **Set 2: Tool Cache & ECC Routing** | `100.0% → 100.0%` | `$23.2109 → $5.0862` (`-78.1%`) | `6.71 s → 11.89 s` (`0.56x` slower) | `42.7% → 91.3%` |
| **Set 3: Adversarial Resilience** | `34.3% → 99.0%` | `$30.0802 → $6.3102` (`-79.0%`) | `24.66 s → 7.90 s` (`3.12x`) | `23.0% → 93.0%` |
| **Combined (`420` Matched Pairs)** | **`74.3% → 99.8%` (`419/420`)** | **`$114.46 → $24.14` (`-78.9%`)** | **`21.61 s → 8.81 s` (`2.45x`)** | **`$0.0966` total D1 spend** |

- **Set 0 aggregate details:** `4,079,631 → 1,591,500` input tokens (`61.0%` saved, 95% CI `[57.6%, 64.4%]`), `385,593 → 116,631` output tokens (`-69.8%`), `$0.0091` classifier compute + `$0.0902` Gate-4 retry tax included.
- **Set 2 tradeoff fact:** Set 2 failed the latency speed gate (`0.56x`, `6.705 s → 11.887 s`, `+51.3%` mean latency) due to synchronous IPC, classifier overhead, and `$0.7953` / `51,300 ms` Gate-4 1-strike retry tax despite `-78.1%` cost savings.
- **Measured Driver Latencies & Calibration Profiles (`baselines` / `pillar4`):** `LocalOnnxDriver` (`18–55 ms`), `LayaaDriver` (`25–75 ms`), `ZeroDepDriver` (`<5 ms`), `Decision1Driver` (`180–230 ms`); `calibration_decision1.json` (`ECE 0.0256`, `sample_count=6`); `calibration_onnx_local.json` (`sample_count=6`); `gate3_calibrated_priors.json` (`1,007` receipts).

---

## 2. Verified PVQ-Stack Codebase & Benchmark Facts `[FACT: CODEBASE_HANDOFF]`

Source: `C:\Users\blagoslov333\F\QPVstack\PVQ_STACK_HANDOFF.md` & `C:\Users\blagoslov333\F\quadgate` (`feat/pvq-stack`, commit `edc42a4`).

- **Implementation Status:** Issues `001–009` implemented and verified on `feat/pvq-stack`; **Issue `010`** (`S1–S10` end-to-end HITL benchmark & calibration audit) pending release sign-off before merging to `main`.
- **10-Scenario Benchmark (`S1–S10` with `10` blind `gemini-decision-1` calls at `479.0 ms` avg latency):**
  - Real code/model bugs caught (`S1`–`S7`, `S9`): Unit tests `0/8` | Vanilla P-Stack `3/8` | Vanilla V-Stack `7/8` | **PVQ-Stack `8/8`**.
  - Cosmetic refactor (`S8`): **`CLEAN_SKIP` (`< 3 ms`, `$0.00`)** vs. P-Stack `WASTED_RERUN` and V-Stack `RERUN_NEEDED`.
  - External vendor SLA limit (`S10`): **`SPEC_SURFACED`** in Line 2 of `SPEC_AUDIT.md` vs. `MISS` in all prior baselines.
  - **Empirical proof of Axiom 1:** With inline hint comments stripped, blind `gemini-decision-1` under-scored `S2` (`defect_p = 0.159`) and `S9` (`defect_p = 0.310`), yet PVQ-Stack still caught `8/8` defects because Deterministic Domination forces Triad verification whenever AST hash or yield count changes.
- **Implemented Modules (`quadgate/...`):** `contracts.py`, `drivers/decision1.py`, `index/ast_gists.py` (Tree-sitter across Python, TS, TSX, JS, Rust, Go), `kernel/gates.py`, `kernel/daemon.py` (`127.0.0.1:8787`), `adapters/mcp_bridge.py`, `adapters/antigravity_plugin.py`, and `pvq/` (`locks.py`, `triad.py`, `solvers.py`, `property_shims.py`, `tier2_adapters.py`, `tier2_queue.py`, `triage.py`, `healing_loop.py`, `spec_audit.py`, `statechart.py`).
- **Two-Tier Solver Split Implemented:**
  - **Sync Tier-1 (`< 500 ms` budget):** `Z3SolverAdapter`, `FizzBeeSolverAdapter`, `FastCheckSchedulerRunner` (JS/TS async promise interleaving + ddmin shrinking), `HypothesisStatefulRunner` (`StatefulMachine` + ddmin shrinking).
  - **Async Tier-2 (`2–60 s` daemon queue + WAL SQLite `pvq_receipts.db`):** `TlcAdapter` (+ JSON runtime trace replay), `QuintAdapter`, `KaniAdapter`, `Lean4Adapter`.

---

## 3. Live Local PoC 5-Test Stress Suite (`tests/poc_validate.py`) `[FACT: LIVE_LOCAL_PROBE]`

Executed locally on `2026-11-25` against all **`39` real Python files** in `C:\Users\blagoslov333\F\quadgate\quadgate` (read-only), local `sqlite3`, and `sklearn` (`5/5 PASS`). Full JSON: [`../research/poc_validation_results.json`](../research/poc_validation_results.json).

| Test | What Was Executed Live | Measured Result | Honest Takeaway |
| :--- | :--- | :--- | :--- |
| **Test 1 · Pillar 1 Compiler** | Compiled AST API extractor run `200` times over `20` real `quadgate` `.py` files + `20` breaking schema mutations | **`6.465 ms` `p50`** (`44.924 ms` `p95`), `100.0%` deterministic, `$0.00` tokens, **`20/20` mutations caught** (`0` silent leaks, `20` Discovery Fallbacks triggered) | Compiled DAG + strict pre/post contract assertions cleanly catch schema drift and fall back safely. |
| **Test 2 · Pillar 2 Speculation** | Markov predictor (`300`-sequence corpus) over `100` turns reading real `quadgate` files + `25` unsafe write probes (`rm_file`, `db_write`, `git_push`, `send_email`, `write_env`) | **`56.0%` hit rate**, `44.0%` wasted misses, **`25/25` writes blocked (`0` side effects)**, `serial_wall = 1560.29 ms` vs `speculative_wall = 1602.16 ms` (**`0.0%` wait hidden**) | Policy gate prevents unsafe side effects, **but `<1 ms` local file reads lose wall-clock time to threadpool dispatch overhead** — speculation only pays on `>50 ms` tools. |
| **Test 3 · Pillar 3 State Graph** | Parsed all `39` `quadgate` `.py` files into SQLite (`578` nodes, `847` edges) + `25` symbol queries + `10`-turn KV test + `20` poisoning writes | **`62,095 → 443.7` tokens (`-99.29%`)**, **`0.37 ms` `p50`**, `100.0%` KV prefix preserved append-only vs `0.0%` dynamic rewrite, **`20/20` poisons rejected** | Immediate, low-risk token compression with deterministic poisoning blocks and intact KV prefixes. |
| **Test 4 · Pillar 4 Micro-Router** | Trained `HistGradientBoostingClassifier` + `CalibratedClassifierCV(sigmoid)` on `2,400` traces (`437.6 ms` train) + `35%`-corrupted canary test | **`83.54%` holdout acc**, **`ECE 0.0445`**, Brier `0.1127`, **`5.896 ms` `p50`** (`12.795 ms` `p99`). Poisoned candidate (`74.58%`, `ECE 0.1803`) **`REJECTED`** | Sub-`6 ms`, `$0` local routing works and Shadow Canary automatically blocks degraded weights. *(Note: earlier `isotonic` run on `N=1200` hit `ECE 0.07 > 0.05` and was blocked by the same canary gate, proving sensitivity to sample size & calibration method.)* |
| **Test 5 · E2E Repeat vs. Novel** | `200` runs on Workload A (`70%` repeat, `15%` drift, `10%` novel, `5%` attack) vs. `200` runs on Workload B (`90%` one-off novel, `10%` repeat) | **Workload A:** `146` compiled hits, `33` auto-heals, `7` attacks blocked, `$2.50` vs `$46.20` (`-94.6%`), `6.46 ms` `p50`.<br>**Workload B:** only **`10.5%`** (`21/200`) crystallized, `$9.72` (`4,890 ms` `p50`) | Empirically confirms the **NO-GO boundary**: compiler ROI requires high repeat density; 90% novel workloads should stay on QuadGate. |

---

## 4. Live `quadgate.pvq` Fusion Probes (`tests/pvq_fusion_probe.py`) `[FACT: LIVE_LOCAL_PROBE]`

Executed locally on `2026-11-25` directly against installed `quadgate.pvq` and `quadgate.index.ast_gists` (`feat/pvq-stack@edc42a4`) inside an isolated temp directory (`4/4 PASS`). Full JSON: [`../research/pvq_fusion_results.json`](../research/pvq_fusion_results.json).

| Probe | Installed API Exercised | Measured Output | Proven Guarantee |
| :--- | :--- | :--- | :--- |
| **Probe 1 · Pass-0 AST & Yields** | `extract_function_ast_and_yields("python", ...)`, `diff_function_hashes()` | `compute_fee` yields=`0` (pure); `charge_order` yields=`2` (single-counted awaits); cosmetic/sibling edits preserved `charge_order` BLAKE2b hash (`dd418b13eea6dcc6`) in **`0.286 ms` warm** (`33.907 ms` cold Tree-sitter init) | Clean `$0.00` cosmetic-refactor skip + exact pure vs. I/O function separation. |
| **Probe 2 · Triad, Lock & Parity** | `SyncTier1Runner`, `refresh_invariants_lock`, `verify_invariants_lock`, `check_atomicity_yield_parity` | Sync Tier-1 Triad passed in **`7.612 ms`** (`z3` fallback); `or True` tautology tamper blocked (`INV_FORMAL_LOCK_TAMPER`) in **`0.546 ms`**; 1-transition spec for 2-await function blocked (`INV_ATOMICITY_COLLAPSED`) | Deterministic anti-cheat lock and TOCTOU atomicity parity run in sub-millisecond to single-digit ms time. |
| **Probe 3 · Audit Card & Statechart** | `build_spec_audit_card`, `validate_spec_audit_card`, `render_mermaid_statechart`, `validate_mermaid_syntax` | Generated & validated 3-line `SPEC_AUDIT.md` card (`0` errors) + `O(V+E)` Mermaid flowchart (`0` errors) in **`0.753 ms`** (zero Chromium) | Instant human-auditable contract card and counterexample visualization. |
| **Probe 4 · Axiom 1 & Triage Heads** | `deterministic_domination_allows`, `build_pvq_triage_heads` | `deterministic_domination_allows(False, 0.99, min_accept_prob=0.50)` returned **`False`**; `5` live heads returned (`risk_tier: score`, `anti_gaming_veto: noul`, `drift_class: choice`, `clause_coverage: noul`, `solver_route: choice`) | Even `99%` classifier confidence cannot override a failing oracle; 5 live heads ready for Pillar 4 local distillation. |

---

## 5. Explicit Boundary: What Is NOT Yet Proven in Production

1. **Issue `010` HITL Sign-Off:** End-to-end `S1–S10` calibration (`ECE <= 0.04`) and Gate 4 `<500 ms` sign-off in `benchmarks/` is still pending on `feat/pvq-stack`. `[FACT: CODEBASE_HANDOFF]`
2. **No Long-Run Production Trace Compiler Yet:** Test 1 and Probe 2 proved runtime execution and contract locking of a compiled DAG, **not** an automated multi-month def-use DAG synthesizer trained on live enterprise traces (that compiler remains to be built in Phase 2).
3. **No Live Multi-Month QLoRA Continual Training Telemetry Yet:** Test 4 proved local `sklearn` GBDT distillation + Shadow Canary gating (`ECE 0.0445`); consumer-laptop 1B–4B QLoRA + O-LoRA overnight runs remain grounded in external literature (`02_EXTERNAL_RESEARCH_AND_BASELINES.md`) rather than local thermal/VRAM logs.

*Next:* [`02_EXTERNAL_RESEARCH_AND_BASELINES.md`](./02_EXTERNAL_RESEARCH_AND_BASELINES.md) | [`HANDOFF_INDEX.md`](./HANDOFF_INDEX.md)
