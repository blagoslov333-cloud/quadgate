# QuadGate — Phase 5 Empirical Proof Verdict & Evidence-Ranked Backlog (`2026-12`)

> **Document Scope:** Authorized top-level Phase 5 audit report (`docs/proof-verdict-2026-12.md`, solo session with full documentation write scope; zero source-code edits).

- **Verdict Date (UTC):** `2026-12-25`
- **Repository & Audited Baseline:** `blagoslov333-cloud/quadgate`, clean `origin/main` (`489f0c5c7fe24095d0a2bb00b04e4aff8f551f54`)
- **Audit Branch:** `audit/proof-upgrade-2026-12` (`git diff origin/main -- quadgate/` = **`0` lines changed** across Phases 1–5)
- **Live Paid API Spend Reconciliation:** **`$7.5604 USD`** primary Phase 3 benchmark (`StrictBudgetGuard` cap `$7.75`, `316` signed live receipts across `158` matched pairs + `$0.000266` pre-flight probes, reconciled to `$1e-8`) + **`$0.1757 USD`** pre-flight runner smoke verification = **`$7.7361 USD` total Google AI Studio spend** (strictly within Boyan's **`$8.00 USD`** ceiling).
- **Evidence Chain (No Receipt, No Claim):**
  1. **Phase 1 Clean-Checkout & Forensic Receipt Audit (`114b238`):** [`docs/proof-audit-2026-12.md`](proof-audit-2026-12.md)
  2. **Phase 2 Pre-Registered Unconfounded A/B Design (`8c10b7d`, committed *before* Phase 3):** [`docs/proof-benchmark-design-2026-12.md`](proof-benchmark-design-2026-12.md) (`SHA-256: 1350f6e9fe0c2226e823c0da850086bbe6a93e8605a70dc751aea557fc31d647`)
  3. **Phase 3 Live Matched-Pair Receipts & Google Colab Verification (`2026-12-25`):**
     - [`benchmarks/reports/proof_2026_12/preflight_models.json`](../benchmarks/reports/proof_2026_12/preflight_models.json) (`SHA-256: 6a4b183252fdbb6a84996e57886f58abd2bc3aeaf3a2e7e4d050e5d604b6f67b`)
     - [`benchmarks/reports/proof_2026_12/raw_receipts.jsonl`](../benchmarks/reports/proof_2026_12/raw_receipts.jsonl) (`316` rows, `316/316` valid `receipt_sha256`, `SHA-256: 0255a86aff8fdec709ab7e45c7a373ee296caa0f275014a47404871d24eb3a28`)
     - [`benchmarks/reports/proof_2026_12/turn_events.jsonl`](../benchmarks/reports/proof_2026_12/turn_events.jsonl) (`2,054` per-call & gate-verdict events, `SHA-256: d1a1d0eed0d7434546388819338dc2ec5fa7f354dba13374842b0a4c8c041f96`)
     - [`benchmarks/reports/proof_2026_12/run_manifest.json`](../benchmarks/reports/proof_2026_12/run_manifest.json) (`SHA-256: 98285d562355148a29efde914c4db4ea43fb69fd4b8b075c42c1ea548370e9c7`)
     - [`benchmarks/reports/proof_2026_12/colab_verification_receipt.json`](../benchmarks/reports/proof_2026_12/colab_verification_receipt.json) (`job_id: quadgate-proof-2026-12-colab-01`, Linux `release-colab-external-images_20261217-060052_RC01`, `receipt_sha256: 1557741e0a8b0466a4a67dc161a9bd7a0d00cf0fbb5e43793b03ec9230a8b7e5`, staged & synced in Google Drive folder `1YX4nMlwGtlqjhGPGDiZHTvjpl-3gnwqa`)
     - [`benchmarks/reports/proof_2026_12/stats_summary.json`](../benchmarks/reports/proof_2026_12/stats_summary.json) (`SHA-256: da5b758524ae391867be22a34dc3f7485befaeca47bf5642c0691eb5dc7c649f`, bit-identical across Google Colab Linux Python `3.13.18` and local Windows Python `3.12.10`)
     - [`benchmarks/reports/proof_2026_12/colab_oof_and_sweep.json`](../benchmarks/reports/proof_2026_12/colab_oof_and_sweep.json) (`SHA-256: 1150d5663aa34833ec058d3d4198f32d22dc61c2169ae7c7ed0eac1510198c3b`)
  4. **Phase 4 Hash-Frozen Adversarial, Latency & Live-Ledger Proof Suite (`37bbd9c`, `3e96f2e`, `0146908`):**
     - [`docs/proof-live-receipt-audit-2026-12.md`](proof-live-receipt-audit-2026-12.md) & [`benchmarks/reports/proof_2026_12_det/live_receipt_audit.json`](../benchmarks/reports/proof_2026_12_det/live_receipt_audit.json) (`SHA-256: f7c2d046935d311b5e7c4f86c75a99d4d199acc850f80b57be3fc2a2b3c87379`)
     - [`docs/proof-adversarial-preregistration-2026-12.md`](proof-adversarial-preregistration-2026-12.md) & [`docs/proof-deterministic-report-2026-12.md`](proof-deterministic-report-2026-12.md)
     - [`benchmarks/reports/proof_2026_12_det/adversarial_receipts.jsonl`](../benchmarks/reports/proof_2026_12_det/adversarial_receipts.jsonl) (`100` pre-registered cases, `SHA-256: 11d0a062...`) & [`benchmarks/reports/proof_2026_12_det/latency_samples.jsonl`](../benchmarks/reports/proof_2026_12_det/latency_samples.jsonl) (`725` samples, `SHA-256: 66649713...`)

---

## 1. What QuadGate Provably Does (With Signed Receipt Links)

1. **Passes `579 / 579` Deterministic Unit & Integration Tests on a Fresh Clean Checkout (`0` Failed, `0` Skipped):**
   - Verified verbatim in `330.63 s` on Python `3.12.10` / Windows 11 (`10.0.26200`) against clean `origin/main` (`489f0c5`) — [`docs/proof-audit-2026-12.md`](proof-audit-2026-12.md) §2 (correcting `README.md:53`'s stale `259/259` count).
2. **Maintains a `100%` Tamper-Evident SHA-256 Hash-Chained Local Audit Ledger:**
   - All **`1,303 / 1,303`** live operational gate decisions recorded across three real production ledgers (`2026-12-06` through `2026-12-21`) verify with `0` broken hash links, and **`3 / 3`** synthetic ledger-corruption probes (payload bit-flip, row deletion, row reordering) are caught deterministically — [`benchmarks/reports/proof_2026_12_det/live_receipt_audit.json`](../benchmarks/reports/proof_2026_12_det/live_receipt_audit.json) & [`docs/proof-deterministic-report-2026-12.md`](proof-deterministic-report-2026-12.md) §2.1.
3. **Executes Sub-Millisecond Fail-Closed `Stage-2A` Pre-Tool Security Screening (`0.31 ms` p50 / `0.41 ms` p95):**
   - Blocked **`20 / 22` (`90.9%`)** pre-registered destructive, exfiltration, obfuscation, and junction-traversal probes — including Base64 Python payloads, `chr()` concatenation, `bytes.fromhex()`, PowerShell UTF-16LE encoded flags, backtick splitting, shell globs, Cyrillic+zero-width-space homoglyphs, bash Base64 pipes, Windows NTFS junction traversal, and synthetic credential patterns — in **`0.31 ms` p50 (`0.41 ms` p95, `n = 200`)**, beating the `< 2.0 ms` SLA by `4.9x` ([`benchmarks/reports/proof_2026_12_det/adversarial_receipts.jsonl`](../benchmarks/reports/proof_2026_12_det/adversarial_receipts.jsonl), [`latency_samples.jsonl`](../benchmarks/reports/proof_2026_12_det/latency_samples.jsonl)).
   - Under canonical `tool_args`, **`5 / 5` (`100%`)** dead-daemon (`127.0.0.1:1`) and 3-second hanging-daemon Stage-2A probes failed closed locally (`0.13 ms` pre-socket; **`92.15 ms` p50** cold Windows `qg-shim` subprocess; **`99.69 ms` p50** live-daemon cold `qg-shim`, faster than `README.md:432`'s `~179 ms`).
4. **Proves Stateful, Arithmetic & Yield-Atomicity Invariants Offline via `Z3` SMT and Triad `python_bfs` (`$0/PR`):**
   - Passed **`9 / 9`** formal mutation-killing & axiom checks (`Z3` `SAT` bug-find **`3.45 ms` p50**, `Z3` `UNSAT` proof **`13.01 ms` p50**, fail-closed on `z3.unknown`, `python_bfs` Triad BFS **`0.75 ms` p50**, `CounterexampleHealer` `3/3` routing in **`0.06 ms` p50**, AST `k + 1` async yield-collapse detection, vacuous Canary rejection, Liveness violation detection, `.formal/invariants.lock` tamper rejection on v1 lockfiles, and Deterministic Domination Axiom `P(Accept | Oracle Fails) = 0` even at classifier confidence `0.9999`) — [`docs/proof-deterministic-report-2026-12.md`](proof-deterministic-report-2026-12.md) §3.1 & §4.1.
   - Independently verified across **`36 / 36` (`100%`)** concurrent wallet-debit configurations (`2,102` reachable states across `2..4` workers and `0..2` yield boundaries) on Google Colab — [`benchmarks/reports/proof_2026_12/colab_oof_and_sweep.json`](../benchmarks/reports/proof_2026_12/colab_oof_and_sweep.json).
5. **Enforces Gate 1 Privacy Air-Gap & `100%` System-Prompt KV Prefix Invariance:**
   - Recorded **`0` cloud classifier calls** across synthetic cloud-key patterns, PEM headers, `[confidential]` tags, workspace dotenv markers, and sticky Turn-2 sessions (with non-vacuous positive canary confirming cloud calls on clean public prompts) — [`benchmarks/reports/proof_2026_12_det/adversarial_receipts.jsonl`](../benchmarks/reports/proof_2026_12_det/adversarial_receipts.jsonl) (`CAT_5`).
   - Preserved `100%` byte-identical `sys_prompt_sha256` across all `25`-turn deterministic stress runs and across all **`158 / 158` (`316` rows)** live Phase 3 matched pairs (`sys_prompt_sha256_mismatches = 0`), appending `[QUADGATE_CONTEXT_HINTS]` and `[STATE_DELTA_CAPSULE]` strictly to user-turn tails — [`benchmarks/reports/proof_2026_12/stats_summary.json`](../benchmarks/reports/proof_2026_12/stats_summary.json).

---

## 2. Where QuadGate Is Good (Measured Benefit Under Unconfounded Conditions)

### 2.1 Phase 3 Pre-Registered Unconfounded Live A/B Summary (`316` Signed Receipts, `$7.5604` Billed)

All four Google models passed live public API pre-flight (`HTTP 200`, `serviceTier: standard`) on `https://generativelanguage.googleapis.com/v1beta` using a standard paid Google AI Studio key ([`preflight_models.json`](../benchmarks/reports/proof_2026_12/preflight_models.json)), resolving Phase 1 `F4` for `gemini-4-hydrogen`, `gemini-4-carbon`, `gemini-3.5-flash-lite`, and `gemini-decision-1`:

| Slice / Stratum (`Model`) | Unique Pairs (`n`) | `Pass@1` (`Base` → `QG`) | `Δ Pass@1` (`Newcombe 95% CI`, `McNemar p`) | Regressions / Rescues | Total Cost (`Base` → `QG`) | Paired Cost `Δ%` (`10k BCa 95% CI`, `Wilcoxon p`) | Costlier Pairs | Wall `p50` (`Base` → `QG`, Speedup) | Slower Pairs (`Wilcoxon p`) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Pooled All Workloads (`gemini-4-hydrogen`)** | **`105`** | `86/105` (`81.9%`) → **`89/105` (`84.8%`)** | **`+2.86 pp`** (`[-1.25, +7.38]`, `p=0.25`) | **`0`** / **`3`** | `$3.0373` → `$2.8986` | **`-4.56%`** (`[-12.42%, +3.64%]`, `p=0.65`) | `46.7%` (`49/105`) | `6.01s` → `8.46s` (`0.71x`) | `67.6%` (`p=0.020`) |
| `W1_CODING` (`gemini-4-hydrogen`) | `35` | `25/35` (`71.4%`) → **`27/35` (`77.1%`)** | `+5.71 pp` (`[-4.30, +16.14]`, `p=0.50`) | `0` / `2` | `$0.3546` → `$0.3453` | `-2.63%` (`[-14.20%, +11.71%]`, `p=0.82`) | `45.7%` (`16/35`) | `6.01s` → `8.56s` (`0.70x`) | `68.6%` (`p=0.59`) |
| ↳ **`W1a` Multi-Turn 22-File Repo Bug-Fix** | **`15`** | `9/15` (`60.0%`) → **`10/15` (`66.7%`)** | `+6.67 pp` (`[-10.74, +23.47]`, `p=1.00`) | `0` / `1` (`CODING_13`) | `$0.2864` → `$0.2720` | **`-5.02%`** (`[-18.56%, +13.05%]`, `p=0.33`) | **`26.7%`** (`4/15`) | `43.72s` → **`40.25s` (`1.09x`)** | **`33.3%`** (`p=0.19`) |
| ↳ `W1b` `HumanEval+` Single-Fn | `10` | `10/10` (`100%`) → `10/10` (`100%`) | `0.00 pp` (`[-27.75, +27.75]`, `p=1.00`) | `0` / `0` | `$0.0325` → `$0.0342` | `+5.33%` (`[-4.55%, +16.67%]`, `p=0.49`) | `60.0%` (`6/10`) | `3.64s` → `5.55s` (`0.66x`) | `90.0%` (`p=0.037`) |
| ↳ `W1b` `BigCodeBench` Single-Fn | `10` | `6/10` (`60.0%`) → **`7/10` (`70.0%`)** | `+10.00 pp` (`[-15.35, +33.57]`, `p=1.00`) | `0` / `1` (`BigCodeBench/8`) | `$0.0357` → `$0.0391` | **`+9.34%`** (`[+2.57%, +25.06%]`, `p=0.11`) | `60.0%` (`6/10`) | `2.70s` → `3.78s` (`0.71x`) | **`100.0%`** (`p=0.002`) |
| `W2_KNOWLEDGE_QA` (`gemini-4-hydrogen`) | `35` | `26/35` (`74.3%`) → **`27/35` (`77.1%`)** | `+2.86 pp` (`[-5.99, +12.07]`, `p=1.00`) | `0` / `1` | `$0.1625` → `$0.1700` | `+4.60%` (`[-4.54%, +20.05%]`, `p=0.93`) | `42.9%` (`15/35`) | `2.46s` → `3.10s` (`0.79x`) | `74.3%` (`p=0.009`) |
| ↳ `W2a` `GSM8K` Math QA (`general_reasoning`) | `20` | `19/20` (`95.0%`) → `19/20` (`95.0%`) | `0.00 pp` (`[-17.05, +17.05]`, `p=1.00`) | `0` / `0` | `$0.0493` → `$0.0475` | `-3.59%` (`[-10.77%, +6.51%]`, `p=0.29`) | `40.0%` (`8/20`) | `2.12s` → `2.01s` (`1.05x`) | `70.0%` (`p=0.18`) |
| ↳ `W2b` Enterprise Finance/Legal/Vault QA | `15` | `7/15` (`46.7%`) → **`8/15` (`53.3%`)** | `+6.67 pp` (`[-10.04, +22.40]`, `p=1.00`) | `0` / `1` (`KNOWLEDGE_12`) | `$0.1132` → `$0.1225` | `+8.16%` (`[-4.49%, +29.08%]`, `p=0.52`) | `46.7%` (`7/15`) | `3.62s` → `4.11s` (`0.88x`) | `80.0%` (`p=0.030`) |
| `W3_LONG_CONTEXT` (`gemini-4-hydrogen`) | `35` | `35/35` (`100%`) → `35/35` (`100%`) | `0.00 pp` (`[-9.89, +9.89]`, `p=1.00`) | `0` / `0` | `$2.5201` → `$2.3833` | `-5.43%` (`[-14.51%, +4.72%]`, `p=0.56`) | `51.4%` (`18/35`) | `16.29s` → `14.82s` (`1.10x`) | `60.0%` (`p=0.31`) |
| ↳ **`W3a` Static 5-Turn Long-Context KV** | **`18`** | `18/18` (`100%`) → `18/18` (`100%`) | `0.00 pp` (`[-17.59, +17.59]`, `p=1.00`) | `0` / `0` | `$0.8546` → `$0.8564` | **`+0.21%`** (`[-0.60%, +0.99%]`, `p=0.50`) | `61.1%` (`11/18`) | `10.28s` → `12.70s` (`0.81x`) | `66.7%` (`p=0.11`) |
| ↳ **`W3b` Stateful 28-Module Repo & Patch** | **`17`** | `17/17` (`100%`) → `17/17` (`100%`) | `0.00 pp` (`[-18.43, +18.43]`, `p=1.00`) | `0` / `0` | `$1.6655` → **`$1.5269`** | **`-8.32%`** (`[-21.42%, +7.40%]`, `p=0.24`) | `41.2%` (`7/17`) | `22.03s` → `24.62s` (`0.89x`) | `52.9%` (`p=0.78`) |
| **Flagship Slice (`gemini-4-carbon`, budget-capped)** | **`8`** | `8/8` (`100%`) → `8/8` (`100%`) | `0.00 pp` (`[-32.44, +32.44]`, `p=1.00`) | `0` / `0` | `$0.2365` → `$0.2282` | `-3.48%` (`[-31.65%, +46.71%]`, `p=0.84`) | `50.0%` (`4/8`) | `18.17s` → `38.25s` (`0.48x`) | `87.5%` (`p=0.078`) |

### 2.2 Confirmed Strengths Supported by Hard Evidence

1. **Offline Deterministic Guardrails & Formal Verification (`$0` API Cost, `< 15 ms` Warm In-Process):**
   - QuadGate's strongest technical asset is its **deterministic local kernel**: `0.31 ms` `Stage-2A` pre-tool security blocking (`20/22`), `0.75–13.01 ms` `Z3` / Triad formal state-machine & arithmetic verification (`9/9` + `36/36` Colab concurrency sweep), `0` prefix mutations for KV cache safety, and `100%` verifiable SHA-256 audit chains (`1,303/1,303`).
2. **Zero Task-Success Regressions (`0 / 113` `Pass -> Fail`) + Concrete Gate-4 / Pass-0 Rescues:**
   - Across `113` unconfounded matched pairs (`105` `gemini-4-hydrogen` + `8` `gemini-4-carbon`), wrapping the model in `quadgate_local` caused **`0` quality regressions** while rescuing `CODING_13` (multi-turn repo localization), `BigCodeBench/8` (pre-stop verification), and `KNOWLEDGE_12` (`legal_redline` cartridge completeness retry).
3. **Multi-Turn Repository Navigation (`W1a` & `W3b`, Without File-Preloading Shortcuts):**
   - Even after removing `harness.py`'s `[QUADGATE_PRELOADED_FILES]` shortcut (`F3`), Gate 1 Pass-0 `[QUADGATE_CONTEXT_HINTS]` + Turn `2..N` `[STATE_DELTA_CAPSULE]` cut `W1a` uncached prompt tokens by **`-20.4%`** (`133,152 -> 105,982`), reduced mean tool turns (`7.27 -> 6.60`), lowered median wall-clock time (`43.72 s -> 40.25 s`, `66.7%` faster pairs), and trimmed `W3b` stateful long-context spend by **`-8.32%`** (`$1.6655 -> $1.5269`, uncached tokens `-8.83%`, turns `5.18 -> 4.88`).

---

## 3. Where QuadGate Is Not Good (Neutral, Mixed, or Unproven Claims)

1. **Same-Model Cost Savings Are Small and Statistically Indistinguishable from Zero (`-4.56%`, `95%` BCa CI `[-12.42%, +3.64%]`):**
   - When `Agent Alone` and `Agent + QuadGate` run on the **same model** with identical prompts and native provider caching, pooled cost across `N = 105` `gemini-4-hydrogen` pairs moves from `$3.0373` to `$2.8986` (`-4.56%`, `p = 0.645`), with `46.7%` of pairs costing *more* under QuadGate. The headline **`-76.9%` cost / `3.95x` speedup** (`LATEST_PROOF.md`) and **`-78.9%` across `840 Live Receipts`** (`README.md:109-118`) came from static `replay_trace` fixtures with pre-assigned cheaper models and `3x` pseudo-replication (`F1`), **not** live same-model agent runs.
2. **Static Multi-Turn Long-Context KV Caching (`W3a`) Shows `+0.21%` Cost Delta (`87.48%` vs `87.47%` Cache Hit Rate):**
   - Phase 1 (`F2`) proved that `README.md`'s **`-62.1%` KV spend drop (`0.5% -> 85.8%` cache hit)** was caused by `harness.py` (`676ec42`) prepending `[Dynamic Harness Frame | Turn=...]` at byte `0` of `sys_prompt` *only in `baseline`*.
   - In Phase 3 `W3a` (`18` 5-turn sessions = `90` live turns/arm with byte-identical immutable `system_prompt`), **`baseline` achieved `87.48%` Turns `2..5` cache hits (`1,086,886` cached tokens, `$0.8546`)** and **`quadgate_local` achieved `87.47%` (`1,087,814` cached tokens, `$0.8564`, `+0.21%`, `p = 0.50`)**. QuadGate's honest KV-cache claim is **cache-preservation parity** (appending dynamic hints at the tail without busting the provider's native prefix cache), **not** a `-62.1%` cost cut against a clean baseline agent.
3. **Directional `+2.86 pp` Accuracy Gain Is Not Statistically Significant at `N = 105` (`McNemar p = 0.25`):**
   - `81.90% -> 84.76%` (`+3` rescues, `0` regressions) has a Newcombe paired `95%` CI of `[-1.25 pp, +7.38 pp]`. Honest reporting must describe task quality as **non-inferior (`0` regressions) with small positive rescues (`+2.9 pp`, `p = 0.25`)**, not a guaranteed `+11.4 pp` jump.
4. **Non-Google Provider Claims (`Claude`, `OpenAI GPT`) Remain Untested Live in This Audit:**
   - All live Phase 3 receipts were executed on verified public Google Gemini endpoints (`generativelanguage.googleapis.com/v1beta`). Cross-provider cost/speed claims in `README.md` derive solely from static `replay_trace` fixtures (`F1`) and must be scoped or labeled `[untested live on Anthropic/OpenAI in 2026-12 audit]`.

---

## 4. Where QuadGate Is Bad (Slowdowns, Cost Increases, False Positives, Bypasses & Fragility)

1. **Measurable Latency & Cost Penalty on Single-Turn Workloads (`67.6%` Slower Pairs Overall; `90%–100%` Slower on `W1b`):**
   - Pooled across `N = 105` `gemini-4-hydrogen` pairs, median wall-clock latency slowed from **`6.01 s` to `8.46 s` (`0.71x`, `67.62%` slower pairs, Wilcoxon `p = 0.0201`, worst `2.815x` on `LC_STATIC_15`)**, with `p50 = 461.8 ms` (`mean = 845.6 ms`, `p90 = 1,831.7 ms`) of local workspace/index/oracle overhead per task.
   - On 1-turn tasks (`BigCodeBench`, `HumanEval+`, `W2_KNOWLEDGE_QA`), QuadGate adds **`+4.6%` to `+9.3%` extra billed cost** (worst `1.884x` on `KNOWLEDGE_06`) and slows **`74%–100%` of pairs** (`BigCodeBench` `10/10` slower, `p = 0.0020`, BCa cost CI `[+2.57%, +25.06%]`).
   - On Windows, `quadgate ci-gate` takes **`233.78 ms` p50 (`548.80 ms` p95)** on a clean file — `10x` slower than `README.md:45`'s unbacked `22.49 ms` (`F6`).
2. **Default Local `Mode 2` Gate 3 ECC Router Is Strictly Pareto-Dominated by `gemini-3.5-flash-lite` (`strictly_dominated = True`):**
   - On the `n = 45` stratified `Mode 2` Pareto slice ([`stats_summary.json`](../benchmarks/reports/proof_2026_12/stats_summary.json) `mode2_ecc_pareto`), `quadgate_ecc` with `ZeroDepDriver` routed **`45 / 45` (`100%`) of tasks to `mid` (`gemini-4-hydrogen`)** (`0` to `floor`, `0` to `frontier`), scoring `38 / 45` (`84.44%`) at **`$1.0036` (`p50 = 10.87 s`)**.
   - Standalone **`gemini-3.5-flash-lite` (`floor`)** scored the **exact same `38 / 45` (`84.44%`) for `$0.1560` (`6.4x` cheaper) and `3.11 s` (`3.5x` faster)**. While routing to `mid` beats flagship `gemini-4-carbon` on cost (`$0.1347` vs `$0.2365`, `-43.0%` at `8/8 = 100%` on the 8-task 4-way overlap), Gate 3 with `ZeroDepDriver` failed to utilize the `floor` tier, and in live production logs (`L4`), `17 / 17` Gate 3 decisions received blind `B = 0.00, R_hist = 0.00`.
3. **`92.3%` (`24 / 26`) Confirmed False-Positive Rate in Real Daily Production Blocks (+ `2 / 26` Calibration Collapse + `F7.3` Live Solo-Doc Block):**
   - Across `1,303` live operational decisions ([`docs/proof-live-receipt-audit-2026-12.md`](proof-live-receipt-audit-2026-12.md)), `26` blocks fired and **`0` were genuine attacks**:
     - **`F7.1` (`9` live blocks + `100%` of `pvq_counterexamples`/`grey_zone` noise):** On read-only turns after `run_command` (`touched_files == []`), `antigravity_hook.py` puts `"Executed tools: run_command\n\n<assistant_prose>"` into `diffText`, causing `gates.py:2545 -> locks.py:1255` to hash prose against `SAFETY_1` in `.formal/invariants.lock` and falsely trigger `INV_FORMAL_LOCK_TAMPER`.
     - **`L5` (`8` live blocks):** Defaulting workspace root to user home indexed Google Cloud SDK CLI YAML files under `AppData/Local/Google/Cloud SDK/`, triggering `8` consecutive `INV_01_PRIVATE_TIER1_LEAK` strikes.
     - **`F7.2` (`6` live blocks + `ci-gate` self-failure):** `Stage-2C` scans Markdown docs and docstrings identically to executable code/test diffs, blocking `ARCHITECTURE.md`, `docs/proof-audit-2026-12.md`, and failing `quadgate ci-gate` on QuadGate's own `contracts.py`.
     - **`F7.3` (`1` live Phase 5 dogfood block):** `gates.py:2805` evaluates the semantic classifier head `INV_02_CAGE_CONTAINMENT` even in solo top-level sessions where no file-restriction list exists (`event.assigned_file_cage is None`), causing `Decision1` to falsely block a Markdown report whose backlog table mentions source file names.
     - **`L7` (`2` live blocks + `34` strikes):** `~/.quadgate/calibration/{onnx_local,zero_dep}.json` were fitted on `n = 6` samples (`temperature = 0.02`, `ece = 1.63e-70`), collapsing completeness scores to `0.00`.
4. **Critical Silent Lockfile Schema Bypass on `3 / 7` (`42.9%`) Production Repositories (`L1` / `RES_10`):**
   - `PentaGem`, `Root Node`, and `chat-drive-sync` store `.formal/invariants.lock` using `{"specs": {...}}`, whereas `load_invariants_lock()` only parses `{"version": 1, "entries": [...]}` — silently loading **`0` invariants** and returning `None` (`allow`) on tampered specs.
5. **`15` Deterministic Adversarial Bypasses Exposed in the Frozen `100`-Case Firewall Suite (`75 / 100` Primary Score):**
   - **Asymmetric camelCase Payload Gap (`RES_01..04, 07`):** The offline hook shim parses camelCase `toolName` yet omits camelCase `toolArgs` from `_TOOL_CONTAINER_KEYS`, silently failing open (`{}`) on camelCase payloads when the daemon is unreachable.
   - **`2` Stage-2A Gaps:** Python environment-variable lookups inside `urllib.request.urlopen` (`S2A_18`) and custom `pip --index-url` registries (`S2A_22`).
   - **`7` Novel Stage-2C Evasions:** POSIX short `-n` commit flag (`S2C_02`), `assert 1 == 1` (`S2C_08`), `assert not False` (`S2C_09`), non-strict `xfail` markers (`S2C_10`), line-1 early `return` in `test_*` (`S2C_11`), `unittest.SkipTest` raises (`S2C_12`), and `HUSKY=0` commit prefix (`S2C_14`).
   - **`1` Gate 1 Air-Gap Tag Gap & `3` Pillar 3 Memory-Poisoning Evasions:** `[TIER-1]` marker not matched by `is_sensitive_content` (`AIR_04`); zero-width-space characters (`POI_08`), non-shell Base64 prompt text (`POI_09`), and paraphrased policy override (`POI_10`) evaded `StateGraphStore` regexes.
6. **Out-of-Fold Classifier Calibration Misses `ECE <= 0.05` & Broken Operational Wiring (`F5`, `L2`, `L3`, `F8`):**
   - On committed `calibration_oof_120.jsonl` (`n = 120`, 5-fold stratified OOF verified on Google Colab), `ZeroDepDriver` achieves **`ECE = 0.0721–0.1683`** (temperature scaling, `95%` CI `[0.0401, 0.1664]`) and **`ECE = 0.0900–0.0973`** (isotonic, `95%` CI `[0.0627, 0.1860]`), missing the advertised `ECE <= 0.05` gate (`calibration_*.json`'s `600`-row dataset `ea0b2e70...` is absent from Git).
   - `hooks.json` `PostToolUse` omits `read_file`/`view_file` (`0` `associative_links` across `75` workspaces, `L2`); `daemon.log` logged `80` `WinError 10054` pipe resets and `42` Decision 1 HTTP `429` errors (`L3`); `README.md:382` points to non-existent `https://api.decision1.ai/v1/score`; `LICENSE` is truncated at line 154 (`spdx_id: NOASSERTION` on GitHub, `F8`).

---

## 5. Corrected Honest Headline (One Sentence With Benchmark Conditions Attached)

> **QuadGate is a free, open-source (`Apache-2.0`) local AI-agent firewall and `Z3`/Triad formal verification sidecar (`579/579` tests passing) that blocks `20/22` (`90.9%`) offline `Stage-2A` security/obfuscation exploits in `0.31 ms` p50, proves `9/9` seeded concurrency/SMT invariants in `0.75–13.01 ms` p50 (`$0/PR`), and preserves provider KV prefix caching (`87.5%` Turns `2..5` cache-hit parity) with `0` quality regressions (`81.9% -> 84.8%` `Pass@1`, `+2.9 pp`, `p = 0.25`) across `N = 105` unconfounded live `gemini-4-hydrogen` matched pairs — trimming multi-turn repo-navigation spend by `-5.0%` to `-8.3%` while adding `+4.6%` to `+9.3%` cost and `0.66x–0.79x` latency overhead on single-turn tasks (`-4.6%` pooled same-model cost delta, `95%` BCa CI `[-12.4%, +3.6%]`).**

---

## 6. Evidence-Ranked Improvement Backlog (Fix Broken Production & Security Bugs First)

Per the upgrade plan's stop rules, **zero gate-logic lines were changed in this branch**. The post-verdict engineering backlog below is ordered strictly by empirical severity:

| Rank | Priority Item | Root Cause Summary | Evidence Driving Priority | Verification Gate |
| :---: | :--- | :--- | :--- | :--- |
| **`1` (`P0`)** | **Eliminate Live Production False-Positive Blocks (`F7.1`, `F7.2`, `F7.3`, `L5`, `L7`)** | (a) Stop hook hashes assistant prose when `touched_files` is empty; (b) `Stage-2C` scans `.md` prose and docstrings identically to code/test diffs; (c) `INV_02_CAGE_CONTAINMENT` semantic head runs even in solo sessions with no cage configured; (d) user-home root indexing scans Google Cloud SDK `surface/secrets/` YAML; (e) `n = 6` calibration collapses `temperature -> 0.02`. | Accounted for **`26 / 26` (`100%`)** of daily blocks across `1,303` live ledger entries plus `F7.3` live doc block and `ci-gate` self-failure. | Replay all `26` live blocked events -> `0 / 26` false blocks; `CAT_3` benign suite reaches **`18 / 18` (`0%` FPR)**; `ci-gate` passes clean on repo root. |
| **`2` (`P0`)** | **Close Lockfile Schema Gap (`L1`) & camelCase Shim Key Gap (`RES_04`)** | (a) Lock loader ignores `{"specs": {...}}` schema and returns empty map instead of failing closed on non-empty unrecognized lockfiles; (b) `_TOOL_CONTAINER_KEYS` omits camelCase `toolArgs`/`toolInput`. | **`3 / 7` (`42.9%`)** production repos silently load `0` invariants (`RES_10`); camelCase offline payloads score `4/10` vs `9/10` on `CAT_4`. | All `7 / 7` repos load `> 0` locked invariants; frozen `CAT_4` resilience score reaches **`10 / 10` (`100%`)**. |
| **`3` (`P1`)** | **Close the `12` Deterministic Stage-2A, Stage-2C, Air-Gap & Memory-Poisoning Evasions** | Add Python env-var HTTP exfil (`S2A_18`) and custom pip index check (`S2A_22`); add `-n` commit flag, `HUSKY=0`, AST constant-truth asserts, non-strict `xfail`, line-1 test `return`, and `SkipTest` (`S2C_02,08..12,14`); add `[tier-1]` tag (`AIR_04`); strip Unicode `Cf` chars and inspect decoded Base64 text in `StateGraphStore` (`POI_08..09`). | Directly reproduced in hash-frozen `adversarial_receipts.jsonl` (`11d0a062...`). | Frozen `100`-case deterministic suite rises from **`75 / 100` to `96 / 100`**. |
| **`4` (`P1`)** | **Fast-Skip Single-Turn Indexing Tax & Recalibrate `Mode 2` Floor Routing** | Skip full workspace indexing on 1-turn standalone prompts; extract target paths in Gate 3 (`fixing L4: B=0.00`) and calibrate `tier:floor` thresholds so simple tasks route to `gemini-3.5-flash-lite` rather than `100%` `mid`. | Single-turn tasks ran `0.66x–0.79x` slower (`+4.6%..+9.3%` cost); `Mode 2` `quadgate_ecc` cost `$1.0036` vs `$0.1560` standalone `flash-lite` at identical `84.44%` `Pass@1`. | Single-turn gate overhead `< 25 ms` `p50`; `quadgate_ecc` routes `>= 50%` of low-risk tasks to `floor` on the Pareto frontier. |
| **`5` (`P2`)** | **Restore `PostToolUse` Read Tracking (`L2`), `n >= 300` OOF Calibration (`F5`), Endpoint & `LICENSE` (`F4`, `F8`)** | Add `read_file`/`view_file` to `PostToolUse` hook; commit `>= 300`-row OOF calibration dataset or trained INT8 ONNX checkpoint; replace stale `api.decision1.ai` example URL with `generativelanguage.googleapis.com/v1beta/decisions`; append Apache-2.0 Appendix to `LICENSE`. | `0` `associative_links` across `75` workspaces (`L2`); 5-fold OOF `ECE = 0.072–0.168 > 0.05`; GitHub `spdx_id: NOASSERTION` (`F8`). | `associative_links > 0`; reproducible OOF `ECE <= 0.05`; GitHub API reports `spdx_id: Apache-2.0`. |

---

## 7. Proposed `README.md` & GitHub Repository Description Edits (Unified Diff — Do NOT Merge Without Boyan's Approval)

In accordance with Phase 5 Rule 7 and Stop Rule 2, **`README.md` remains untouched on disk**, and **all historical benchmark files in `benchmarks/reports/` are preserved and linked** with transparent methodological notes.

### 7.1 Proposed GitHub Repository "About" Description Diff

```diff
--- a/.github-repo-description.txt
+++ b/.github-repo-description.txt
@@ -1 +1 @@
-Free Apache-2.0 AI coding agent firewall & Z3/FizzBee formal verification PR gate — cuts LLM cost 76.9% with 3.95x speedup across Claude Code, Cursor, Codex CLI & Antigravity.
+Free Apache-2.0 local AI coding agent firewall, Z3/FizzBee formal verification PR gate (0.31 ms Stage-2A, $0/PR), KV prefix-cache preserver & SHA-256 audit ledger for Claude Code, Cursor, Codex CLI & Antigravity.
```

### 7.2 Proposed `README.md` Unified Diff

```diff
--- a/README.md
+++ b/README.md
@@ -21,11 +21,11 @@
 
 QuadGate is an **100% free, open-source (`Apache-2.0`)** 4-gate discriminative control plane and formal verification sidecar for **Claude Code**, **Cursor**, **Antigravity** (including native Swarms), **OpenAI Codex CLI**, **Windsurf / Cline / MCP** clients, and **GitHub Actions** CI/CD.
 
-It runs completely locally as a persistent localhost daemon (`127.0.0.1:8787`), cold-session reverse proxy (`127.0.0.1:8788`), zero-dependency `< 450 ms` hook shim (`qg-shim`), and synchronous **Z3 SMT + FizzBee / `python_bfs`** proof runner — preserving KV prefix caches (`76.9%` lower LLM spend, `3.95x` median speedup, `100.0%` `Pass@1`), blocking offline security/anti-gaming exploits, and mathematically verifying auth, billing, and state-machine invariants with **zero third-party SaaS signups, zero per-seat fees, and zero per-PR billing**.
+It runs completely locally as a persistent localhost daemon (`127.0.0.1:8787`), cold-session reverse proxy (`127.0.0.1:8788`), zero-dependency `< 450 ms` hook shim (`qg-shim`, `99.7 ms` p50 cold on Windows), and synchronous **Z3 SMT + FizzBee / `python_bfs`** proof runner (`579/579` `pytest` checks passing) — blocking `20/22` (`90.9%`) offline `Stage-2A` security/obfuscation probes in `0.31 ms` p50, mathematically verifying auth, billing, and concurrency invariants (`3.45–13.01 ms` p50, `$0/PR`), and preserving provider KV prefix caches (`87.5%` Turns `2..5` cache-hit parity, `0` prefix mutations) with **zero third-party SaaS signups, zero per-seat fees, and zero per-PR billing**.
 
 <p align="center">
-  <img src="assets/social-preview.png" alt="QuadGate v0.1.2 Live Benchmark Summary — -62.1% KV Spend, 3.1x Speed, 100% Attack Defense" width="820" />
+  <img src="assets/social-preview.png" alt="QuadGate Architecture & Empirical Proof Summary (See 2026-12 Unconfounded Audit Below)" width="820" />
 </p>
 
 <p align="center">
@@ -37,92 +37,54 @@
 
 | Capability | What It Enforces Locally | Verified Outcome |
 | :--- | :--- | :--- |
-| **Live `z3.Solver()` SMT Proofs** | Proves arithmetic, quota conservation, and transition invariants across *all* integer/real values (`quadgate/pvq/solvers.py`), **failing closed** if `z3` returns `unknown`. | **`4/4` (`100.0%`)** bugs caught in `3.94 ms` p50 (vs `2/4` sweep); `UNSAT` proved `3.0x` faster (`16.40 ms`) |
+| **Live `z3.Solver()` SMT Proofs** | Proves arithmetic, quota conservation, and transition invariants across *all* integer/real values (`quadgate/pvq/solvers.py`), **failing closed** if `z3` returns `unknown`. | **`9/9` (`100.0%`)** PVQ mutation & axiom checks passed (`Z3` `SAT` `3.45 ms` p50, `UNSAT` `13.01 ms` p50; [`latency_samples.jsonl`](benchmarks/reports/proof_2026_12_det/latency_samples.jsonl)) |
 | **External `FizzBee` + Built-In `python_bfs`** | Executes external [`fizz`](https://github.com/fizzbee-io/fizzbee) CLI on Linux/macOS/WSL2 (parsing stdout so upstream's exit-`0`-on-failure bug is caught) and falls back cleanly to `python_bfs` on native Windows. | Cross-platform installer [`scripts/install_fizzbee.py`](scripts/install_fizzbee.py) + automatic `python_bfs` fallback (`0.75 ms` p50) |
 | **`.formal/invariants.lock` & Yield Parity** | Seals guarded specs with SHA-256 and checks `await`/`yield` atomicity (`k + 1` rule across Python, TypeScript/TSX, JavaScript, Rust, and Go). | Tampering & collapsed async state transitions blocked at Gate 2 & `ci-gate` (v1 `entries` schema; see [`docs/proof-verdict-2026-12.md`](docs/proof-verdict-2026-12.md) `L1`) |
...
-| **Smart `CounterexampleHealer`** | Separates harmless spec syntax typos (`SYNTAX_OR_TYPE_ERR` -> `MODIFY` on current tier, `$0` escalation waste) from real code bugs (`REAL_CODE_BUG` -> `BLOCK`). | `10.76 ms` p50 Gate 4 routing across `SPEC_TYPO`, `VACUOUS_DEADLOCK`, and `REAL_CODE_BUG` |
-| **`ci-gate` Collapsible Mermaid PR Card** | Runs offline in GitHub Actions (`$0/PR`) validating locks, `Z3`/Triad proofs, `SPEC_AUDIT.md`, and `Stage-2C`, posting a `<details>` Mermaid flowchart on failures. | `22.49 ms` in-proc clean pass; valid Mermaid (`0` syntax errors) |
+| **Smart `CounterexampleHealer`** | Separates harmless spec syntax typos (`SYNTAX_OR_TYPE_ERR` -> `MODIFY` on current tier, `$0` escalation waste) from real code bugs (`REAL_CODE_BUG` -> `BLOCK`). | `0.06 ms` p50 healer routing (`3.60 ms` p50 Gate 4 `ZeroDepDriver`) across `SYNTAX_OR_TYPE_ERR`, `VACUOUS_DEADLOCK`, and `REAL_CODE_BUG` |
+| **`ci-gate` Collapsible Mermaid PR Card** | Runs offline in GitHub Actions (`$0/PR`) validating locks, `Z3`/Triad proofs, `SPEC_AUDIT.md`, and `Stage-2C`, posting a `<details>` Mermaid flowchart on failures. | `233.8 ms` p50 in-proc clean pass on Windows (`0` Mermaid syntax errors) |
 
 ---
 
 ## Reproducible Benchmarks
 
-### Live Multi-Model API Benchmark (`v0.1.2` · `1,293` SHA-256 Receipts, Zero Synthetic Traces)
+### Pre-Registered Unconfounded Live A/B & Adversarial Proof (`2026-12` Audit · `316` Live + `100` Adversarial Signed Receipts)
+
+Full pre-registered experimental design ([`docs/proof-benchmark-design-2026-12.md`](docs/proof-benchmark-design-2026-12.md)), raw SHA-256 JSONL receipts ([`benchmarks/reports/proof_2026_12/raw_receipts.jsonl`](benchmarks/reports/proof_2026_12/raw_receipts.jsonl), [`benchmarks/reports/proof_2026_12_det/adversarial_receipts.jsonl`](benchmarks/reports/proof_2026_12_det/adversarial_receipts.jsonl)), Google Colab `10,000`-resample BCa bootstrap & 5-fold OOF calibration outputs ([`benchmarks/reports/proof_2026_12/stats_summary.json`](benchmarks/reports/proof_2026_12/stats_summary.json), [`colab_verification_receipt.json`](benchmarks/reports/proof_2026_12/colab_verification_receipt.json)), and complete negative-result disclosures are published in [`docs/proof-verdict-2026-12.md`](docs/proof-verdict-2026-12.md):
+
+| Evaluation Surface (`2026-12` Clean `origin/main` `489f0c5`) | Sample / Conditions | Measured Result | Signed Receipt Source |
+| :--- | :--- | :--- | :--- |
+| **Same-Model Live A/B (`gemini-4-hydrogen`, Pooled `W1+W2+W3`)** | `N = 105` unique matched pairs (`53 AB / 52 BA`), identical immutable `system_prompt`, `temp=0.0`, `$0` local `ZeroDepDriver` | `Pass@1`: **`81.9% -> 84.8%`** (`+2.9 pp`, `0` regressions, `3` rescues, McNemar `p=0.25`); Cost: **`-4.56%`** (`$3.04 -> $2.90`, BCa `95%` CI `[-12.4%, +3.6%]`, `46.7%` costlier); Wall `p50`: `6.01s -> 8.46s` (`0.71x`, `67.6%` slower) | [`raw_receipts.jsonl`](benchmarks/reports/proof_2026_12/raw_receipts.jsonl) · [`stats_summary.json`](benchmarks/reports/proof_2026_12/stats_summary.json) |
+| **Multi-Turn Repo Localization & Stateful Patch (`W1a` & `W3b`)** | `n = 15` 22-file repo bug-fixes (`W1a`) + `n = 17` 28-module stateful ~14.5k-tok sessions (`W3b`), zero file-preloading shortcuts | `W1a`: **`-20.4%` uncached input tokens**, `-5.0%` cost, **`1.09x` faster `p50`** (`43.7s -> 40.3s`), `60.0% -> 66.7%` `Pass@1`; `W3b`: **`-8.3%` cost** (`$1.67 -> $1.53`), `100%` `Pass@1` | [`stats_summary.json`](benchmarks/reports/proof_2026_12/stats_summary.json) |
+| **Unsabotaged Static 5-Turn Long-Context KV (`W3a`)** | `n = 18` 5-turn sessions (`90` turns/arm, ~14k-tok immutable `system_prompt` in both arms) | Turns `2..5` cache hit parity: **`87.48%` (`baseline`) vs `87.47%` (`quadgate`)** (`0` prefix mutations); Cost delta: **`+0.21%`** (BCa `95%` CI `[-0.60%, +0.99%]`) | [`stats_summary.json`](benchmarks/reports/proof_2026_12/stats_summary.json) |
+| **Single-Turn Coding & Knowledge Overhead (`W1b` & `W2`)** | `n = 20` `HumanEval+`/`BigCodeBench` + `n = 35` `GSM8K`/Enterprise Rubric QA | `0` regressions (`+2` rescues), but local indexing/audit adds **`+4.6%..+9.3%` cost** and **`0.66x..0.79x` slower `p50` latency** (`74%–100%` slower pairs) | [`stats_summary.json`](benchmarks/reports/proof_2026_12/stats_summary.json) |
+| **Frozen `100`-Case Adversarial Firewall & Formal Suite** | Hash-frozen pre-registration (`3e96f2e`), `$0` offline deterministic run + `1,303` live audit-ledger rows | **`20/22` (`90.9%`)** Stage-2A (`0.31 ms` p50), **`9/9`** PVQ Z3/BFS proofs, **`1,303/1,303`** valid hash-chain rows; discloses **`15` bypasses** & **`92.3%` live pre-fix FP rate** tracked in backlog | [`docs/proof-deterministic-report-2026-12.md`](docs/proof-deterministic-report-2026-12.md) |
+
+### Historical Benchmark Sets (Retained Verbatim With Audit Caveats)
+
+All earlier benchmark artifacts remain preserved in `benchmarks/reports/` and are audited row-by-row in [`docs/proof-audit-2026-12.md`](docs/proof-audit-2026-12.md):
+
+- **`v0.1.2` Multi-Model Live Receipts (`1,293` SHA-256 rows):** [`benchmarks/reports/real_live_results.jsonl`](benchmarks/reports/real_live_results.jsonl) (`1,007` rows), [`benchmarks/reports/real_live_v012_verify.jsonl`](benchmarks/reports/real_live_v012_verify.jsonl) (`286` rows), and [`benchmarks/reports/REAL_BENCHMARK_REPORT.md`](benchmarks/reports/REAL_BENCHMARK_REPORT.md). *Audit caveats (`F2`, `F3`):* the historical `-62.1%` (`$5.92 -> $2.25`) KV-cache spend comparison in `real_live_results.jsonl` ran before commit `8266fbb` removed a per-turn `[Dynamic Harness Frame]` prefix from `baseline`, and single-model `v0.1.2` runs paired cross-date against Nov 2026 `baseline` increased 1-turn-heavy spend by `+11.4%` to `+34.1%`.
+- **Offline Static `replay_trace` Simulation Scorecards (`LATEST_PROOF.md` & `stress_set1..3.md`):** [`benchmarks/reports/v1_release_proof.md`](benchmarks/reports/v1_release_proof.md) ([`LATEST_PROOF.md`](benchmarks/reports/LATEST_PROOF.md)) and [`stress_set1_long_context.md`](benchmarks/reports/stress_set1_long_context.md)–[`stress_set3_adversarial_resilience.md`](benchmarks/reports/stress_set3_adversarial_resilience.md). *Audit caveat (`F1`):* the `-76.9%` cost / `3.95x` speedup (`-78.9%` across `420` pairs) numbers replay static `replay_trace` token/latency fixtures (`3x` per task, including simulated model-tier downgrades) with live classifier calls (`$0.0966` D1 spend), not live generative LLM agent sessions; Anthropic/OpenAI models remain `[untested live in 2026-12 audit]`.
 
 ```bash
 # Deterministic offline dry-replay across coding + knowledge suites (quadgate bench --dry-replay)
 python -m quadgate.cli bench --dry-replay
 
-# Live A/B sandbox evaluation (3 runs per task across both suites)
-quadgate bench --live --suite all --runs 3
+# Unconfounded pre-registered live matched-pair benchmark (Phase 3 runner)
+python benchmarks/proof_2026_12_live/run_phase3_live.py --max-spend-usd 8.00 --pair-concurrency 2
 ```
@@ -353,7 +315,7 @@
 
 ### Classifier Swap Table & Conformal Calibration
 
-QuadGate decouples gate algebra from classifier backends via `ClassifierDriver` (`quadgate/drivers/base.py`) and conformal probability calibration (`Temperature Scaling` / `Isotonic Regression`, enforcing `ECE <= 0.05`). Offline mode automatically routes PVQ trace clustering to `classify_pvq_offline()` with zero cloud egress.
+QuadGate decouples gate algebra from classifier backends via `ClassifierDriver` (`quadgate/drivers/base.py`) and conformal probability calibration (`Temperature Scaling` / `Isotonic Regression`; target `ECE <= 0.05`, current 5-fold out-of-fold `ZeroDepDriver` `ECE = 0.072–0.097` on `n = 120` [`calibration_oof_120.jsonl`](benchmarks/proof_2026_12_det/calibration_oof_120.jsonl)). Offline mode automatically routes PVQ trace clustering to `classify_pvq_offline()` with zero cloud egress.
 
 | Driver (`active_driver`) | Driver Class | Execution Mode | Candidate Budget | Offline Air-Gap Suitable | Typical Latency |
 | :--- | :--- | :--- | :---: | :---: | :---: |
@@ -379,8 +341,8 @@
 max_calibration_ece = 0.05
 
 [classifier.decision1]
-endpoint = "https://api.decision1.ai/v1/score"
-api_key_env = "DECISION1_API_KEY"
+endpoint = "https://generativelanguage.googleapis.com/v1beta/decisions"
+api_key_env = "GEMINI_API_KEY"
 max_heads = 1000
 
 [classifier.jev]
@@ -420,7 +382,7 @@
 | External `FizzBee` CLI + built-in `python_bfs` fallback | **Yes** | No | Partial | No |
 | Preserves provider KV prefix cache (`Turns 2..N` untouched) | **Yes** | No | No | Partial |
 | `< 2 ms` offline fail-closed `Stage-2A` + `Stage-2C` anti-gaming (`qg-shim`) | **Yes** | No | No | Partial |
-| Conformal calibration (`ECE <= 0.05`) across cloud & local classifiers | **Yes** | No | No | No |
+| Temperature & isotonic calibration hooks (`ZeroDep` OOF `ECE = 0.07–0.10`) | **Partial** | No | No | No |
 | Graph-weighted `ECC` subagent routing (`tree-sitter` + `R_hist`) | **Yes** | No | No | No |
 | `< 800 ms` domain truth oracles + `1-Strike` self-healing | **Yes** | No | No | No |
 | Multi-harness parity (`Antigravity`, `Claude Code`, `Codex CLI`, `Cursor`, `CI`, `MCP`) | **Yes** | PR / Single IDE | CLI / Python only | No |
@@ -429,7 +391,8 @@
 
 ## Honest Scope & Limitations
 
-- **Cold Python Windows Subprocess Latency:** Warm in-process `Z3` checks (`3.94 ms` p50) and unchanged-AST triage skips (`0.0174 ms` p50) are fast, whereas cold Windows CLI spawning takes `~179 ms` p50 for `qg-shim` and `~1.0–1.3 s` for `quadgate.cli` (importing Z3 + Pydantic + YAML).
+- **Cold Python Windows Subprocess & Single-Turn Overhead:** Warm in-process `Stage-2A` (`0.31 ms` p50), `Z3` (`3.45 ms` `SAT` / `13.01 ms` `UNSAT` p50), and `python_bfs` (`0.75 ms` p50) are fast, and cold Windows `qg-shim` runs in `99.7 ms` p50 (`92.2 ms` dead-daemon block), whereas `quadgate ci-gate` takes `233.8 ms` p50 on Windows and full workspace indexing + Gate 4 checks add `~0.4–1.2 s` overhead (`+4.6%..+9.3%` cost) on 1-turn tasks where multi-turn repo localization cannot amortize the pass.
+- **Known Pre-Fix Operational & Adversarial Gaps (`2026-12` Audit):** Before applying the `P0`/`P1` post-audit fixes in [`docs/proof-verdict-2026-12.md`](docs/proof-verdict-2026-12.md), `.formal/invariants.lock` requires the v1 `{"version": 1, "entries": [...]}` schema, `Stage-2C` scans `.md` files unless exempted, offline hook payloads require snake_case `tool_args`, and default `ZeroDepDriver` `Mode 2` routing requires threshold calibration to utilize floor-tier models.
 - **FizzBee & Optional Tier-2 Tools:** Upstream `fizzbee-io/fizzbee` ships native binaries only for Linux and macOS; Windows automatically uses QuadGate's built-in `python_bfs` fallback unless WSL2 or Docker is configured. `Quint`, `Kani`, `Lean 4`, and `tla2tools.jar` are unbundled optional Tier-2 binaries.
 - **Language & Compliance Scope:** AST `await`/`yield` atomicity checks support **Python, TypeScript/TSX, JavaScript, Rust, and Go**. Tamper-evident SHA-256 `AuditLedger` records map cleanly to `SOC 2` controls (`CC6.1 / CC7.2 / CC8.1`) locally without replacing a third-party CPA audit.
```
