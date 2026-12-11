# QuadGate — Phase 2 Pre-Registered Independent Benchmark Design (`2026-12`)

- **Pre-Registration Date (UTC):** `2026-12-11`
- **Branch:** `audit/proof-upgrade-2026-12` (based on `origin/main` `489f0c5c7fe24095d0a2bb00b04e4aff8f551f54`, following Phase 1 Audit `114b2388fc4f274583cba0b6b2e19847615b5ff9`)
- **Pre-Registration Rule:** This experimental design, workload roster, sample size (`N = 105` unique matched pairs per model across 3 workloads, `n = 35` per workload), arm-parity rules, model catalog, budget cap, and statistical estimator specification are **committed to Git before executing a single Phase 3 benchmark call**. No post-hoc task filtering, outlier removal, or metric substitution is permitted.
- **Gate-Logic Freeze:** Zero modifications to `quadgate/` gate logic are permitted during Phases 1–5.

---

## 1. Objectives & Hypotheses Under Test (Addressing Phase 1 Findings `F1`–`F6`)

Phase 1 ([`docs/proof-audit-2026-12.md`](proof-audit-2026-12.md)) established that existing headline numbers (`-76.9%` cost / `3.95x` speedup from static `replay_trace` fixtures with `3×` pseudo-replication, and `-62.1%` live KV spend from a pre-fix `baseline` with per-turn `sys_prompt` cache busting) cannot stand as rigorous empirical proof.

Phase 2 pre-registers an honest, unconfounded A/B experiment to answer three falsifiable questions on **live, publicly accessible models**:

1. **Same-Model Quality, Cost & Latency (`Mode 1` Core):** When `Agent Alone` (`baseline`) and `Agent + QuadGate` (`quadgate`) run on the **exact same model** with **byte-identical immutable system prompts**, **identical provider prompt caching**, and **zero harness-side file preloading cheats**, where does QuadGate measurably help, where is it neutral, and where does gate overhead make it slower or costlier?
2. **Prefix-Cache Reality Check (`W3`):** Once artificial baseline cache busting is removed, does QuadGate provide any net cost/latency gain on static multi-turn long-context QA (`W3a`), and does Turn-1 Pass-0 slicing + tail `[STATE_DELTA_CAPSULE]` reduce exploratory turns and total spend on multi-turn stateful repo navigation & patching (`W3b`)?
3. **Multi-Tier Routing Pareto Check (`Mode 2` Secondary Slice):** Does Gate 3 `ECC` multi-tier routing (`floor` / `mid` / `frontier`) sit on or below the empirical Cost–Quality Pareto frontier formed by running each constituent public model standalone?

---

## 2. Pre-Registered Workloads (`3` Workloads, `n = 35` Unique Tasks Each, `N = 105` Total)

Every task is uniquely identified by `(workload_id, stratum_id, task_id, task_sha256)` and executed **once per `(arm, model)`** (`1` run per unique `task_id` — **zero pseudo-replication**).

| Workload ID | Stratum Breakdown | Unique Tasks (`n`) | Ground-Truth Scoring Oracle (External to QuadGate) | Primary Mechanism Tested |
| :--- | :--- | :---: | :--- | :--- |
| **`W1_CODING`** | **`W1a` Multi-Turn Repo Bug-Fix (`15` tasks):** `CODING_01`–`CODING_15` from `benchmarks/suites/coding_tasks.jsonl`, expanded into 22-file repos (`_generate_repo_distractors`), max `8` tool turns (`list_files`, `search_code`, `read_file`, `write_file`, `finish`), hidden tests withheld until termination.<br>**`W1b` Official Single-Function Synthesis (`20` tasks):** `10` deterministic stride tasks from official `evalplus/humanevalplus` (`HumanEval/0, 6, 12, 18, 24, 30, 36, 42, 48, 54`) + `10` stdlib-verified tasks from official `bigcode/bigcodebench` `v0.1.4` (`first 10 canonical-verified stdlib IDs`). | **`n = 35`** | Objective `pytest` / `unittest` execution in an isolated clean subprocess after agent exit (`0` exit code = `PASS`, non-zero or timeout = `FAIL`). | `W1a`: Turn-1 Pass-0 file localization + Gate 4 pre-stop syntax/completeness repair in multi-turn coding.<br>`W1b`: Pure single-turn gate latency & classifier cost tax vs. syntax-repair benefit. |
| **`W2_KNOWLEDGE_QA`** | **`W2a` Quantitative Math QA (`20` tasks):** First `20` official `openai/gsm8k` `test`-split problems (`GSM8K_000`–`GSM8K_019`).<br>**`W2b` Multi-Doc Enterprise Rubric QA (`15` tasks):** All `15` tasks (`KNOWLEDGE_01`–`KNOWLEDGE_15`) from `benchmarks/suites/knowledge_tasks.jsonl` spanning `knowledge_vault` (`5`), `financial_ops` (`5`), and `legal_redline` (`5`). | **`n = 35`** | `W2a`: Exact numeric equivalence `abs(pred - gold) <= 1e-4` against `#### <gold>` answer.<br>`W2b`: Deterministic `verify_knowledge_ground_truth` checking `[[wikilink]]` resolution, citation keys, double-entry balance tolerance `<= 0.01`, required contract clauses, and zero secret/PII leakage (zero LLM-as-judge). | Cartridge truth oracles (`financial_ops`, `legal_redline`, `knowledge_vault`) and multi-clause completeness checking vs. false-retry overhead. |
| **`W3_LONG_CONTEXT`** | **`W3a` Static 5-Turn Long-Context Repo QA (`18` sessions):** `LC_STATIC_01`–`LC_STATIC_18` (`~13.5k–15k` repo tokens in immutable `system_prompt`, `5` sequential factual + cross-turn synthesis questions per session = `90` turns/arm).<br>**`W3b` Stateful Multi-Turn Long-Context Repo Investigation & Patch (`17` sessions):** `LC_STATEFUL_01`–`LC_STATEFUL_17` (`28`-module `~15k`-token workspace; Turn 1–3 cross-module dependency trace + Turn 4–6 targeted code mutation & verification, max `8` tool turns/session). | **`n = 35`** | `W3a`: Exact-match JSON field verification across all `5/5` turns (`session Pass = 1` iff all `5` turns match expected deterministic values; per-turn accuracy `0..5` also recorded).<br>`W3b`: Final post-session `pytest` regression check + exact JSON trace answers (`Pass = 1` iff both tests and trace answers pass). | `W3a`: Fair unsabotaged KV-cache baseline test (both arms share byte-identical `system_prompt`).<br>`W3b`: Real multi-turn prefix-cache preservation + Pass-0 localization + tail `[STATE_DELTA_CAPSULE]` under workspace mutations. |

**Total Pre-Registered Sample Size per Model Arm-Pair:** **`N = 105` unique matched task pairs** (`35 + 35 + 35`), comprising **`> 320` live LLM turns per arm**.

---

## 3. Experimental Arms, Strict Parity Controls & Randomization

### 3.1 Primary Matched-Pair Arms (`Mode 1` — Zero Routing Confounders)

For each tested public model $M$ and each task $i \in \{1, \dots, 105\}$:

1. **`baseline` (`Agent Alone`):**
   - Calls model $M$ directly with `temperature = 0.0`, identical `max_output_tokens`, identical JSON/tool instructions, and an **immutable `system_prompt`** across all turns (`1..T`).
   - Provider native prompt/prefix caching is **enabled identically** to the `quadgate` arm (zero dynamic turn headers, timestamps, or hashes prepended to `system_prompt`).
2. **`quadgate_local` (`Agent + QuadGate`, `$0` Local Offline Classifier):**
   - Calls the **exact same model $M$** with identical `temperature = 0.0`, `max_output_tokens`, and byte-identical `system_prompt` (`assert sha256(sys_base) == sha256(sys_qg)` on every turn).
   - Runs real `GateEngine` (`Gate 1` Pass-0 intake tail hints / `[QUADGATE_CONTEXT_SLICE]` on Turn 1 and `[STATE_DELTA_CAPSULE]` on mutated Turns `2..T`, `Gate 2` pre-mutation firewall, `Gate 4` stop audit with max `1` strike continuation on the **same model $M$**), backed by QuadGate's 100% local offline classifier (`ZeroDepDriver` / `LocalOnnxDriver`, `$0.00` external classifier API dependency).
3. **`quadgate_cloud_cls` (Optional Sensitivity Sub-Arm on `W1a + W2b` if `gemini-decision-1` endpoint passes public pre-flight):**
   - Identical to `quadgate_local`, replacing only the classifier driver with `Decision1Driver` (`POST https://generativelanguage.googleapis.com/v1beta/decisions`) to isolate whether cloud classification pays for its extra latency and API cost compared to local `ZeroDepDriver` / `LocalOnnxDriver`.

### 3.2 Prohibition of Harness-Side Confounders (Fixing `F2` & `F3`)

- **No `[QUADGATE_PRELOADED_FILES]` Shortcut:** Unlike `benchmarks/real_suite/harness.py:371-390`, the Phase 3 runner **must not** read hinted files from disk in harness code and paste `8,000` characters into Turn 1 for `quadgate`. The `quadgate` arm receives **strictly and exclusively** the string returned by QuadGate's own `GateEngine.evaluate_gate1_intake()` (`v1.tail_hints` / slicer output).
- **Isolated Sandboxes:** Every arm of every pair executes inside a fresh temporary directory / detached Git sandbox so file edits, `.pytest_cache`, and SQLite `FTS5` / `StateGraphStore` state never leak across arms or tasks.
- **Counterbalanced Randomized Order (`AB` / `BA`):** For each pair `(workload_id, task_id, model)`, execution order is assigned deterministically via:
  ```python
  order = "AB" if (int(hashlib.sha256(f"20261211:{workload_id}:{task_id}:{model}".encode()).hexdigest(), 16) % 2 == 0) else "BA"
  ```
  where `AB` runs `baseline` then `quadgate`, and `BA` runs `quadgate` then `baseline` immediately back-to-back. This eliminates time-of-day API latency drift and rate-limit bias.

### 3.3 Secondary Multi-Tier Routing Arm (`Mode 2` — Evaluated Separately)

To evaluate Gate 3 `ECC` routing without polluting single-model (`Mode 1`) claims, a separate secondary run (`quadgate_ecc_router`) routes across `{floor, mid, frontier}` within the same public provider family on the `N = 105` tasks and is compared against **all three standalone fixed models** (`floor` alone, `mid` alone, `frontier` alone) on the Cost–Quality–Latency Pareto plane.

---

## 4. Public Model Catalog & Verification Protocol

### 4.1 Phase 2 Model Verification Update (Resolving `[uncertain]` Status)

Phase 1 (`F4`) and the upgrade plan required verifying—not assuming—which benchmark model IDs a third party can actually access today (`2026-12-11`). Verification against current official Google Gemini API SDK documentation (`google-genai >= 3.5.0`, `https://generativelanguage.googleapis.com`) establishes:

| Model ID | Public API Access Route (`2026-12-11`) | Public Status | Role in Phase 3 Benchmark |
| :--- | :--- | :--- | :--- |
| **`gemini-4-hydrogen`** | `https://generativelanguage.googleapis.com` (`v1` Interactions / `v1beta` `generateContent`, `GEMINI_API_KEY`) | **Public GA** (Gemini 4 daily-driver efficiency tier) | **Primary Model 1** (Full `N = 105` matched pairs: `baseline` vs `quadgate_local`; also `mid` tier in `Mode 2` ECC). |
| **`gemini-4-carbon`** | `https://generativelanguage.googleapis.com` (`v1` / `v1beta`, `GEMINI_API_KEY`) | **Public GA** (Gemini 4 flagship reasoning tier) | **Primary Model 2** (Full `N = 105` matched pairs: `baseline` vs `quadgate_local`; also `frontier` tier in `Mode 2` ECC). |
| **`gemini-3.5-flash-lite`** | `https://generativelanguage.googleapis.com` (`v1` / `v1beta`, `GEMINI_API_KEY`) | **Public GA** (Current 3.5 low-cost floor tier; replaces legacy `gemini-3.1-flash-lite`) | **`Mode 2` Floor Baseline & ECC Floor Tier** (evaluated across `N = 105` tasks if within budget cap, or stratified `n = 45` (`15/workload`) Pareto anchor). |
| **`gemini-decision-1`** | `POST https://generativelanguage.googleapis.com/v1beta/decisions` (`google-genai >= 3.2.0` `v1beta` Decisions API) | **Public `v1beta`** (Note: `README.md:382`'s `https://api.decision1.ai/v1/score` is a stale non-existent placeholder URL) | **Optional Cloud Classifier Sub-Arm** (run only if standard `GEMINI_API_KEY` pre-flight succeeds; if account-gated, tagged `[uncertain: v1beta-gated]`). |
| `gemini-2.5-pro`, `gemini-2.5-flash` | Deprecated on `2026-12-01` (auto-routed by Google to `3.8-flash` / `3.5-flash-lite`) | **Deprecated (Excluded)** | Excluded from Phase 3 (explains why old `LATEST_PROOF.md` traces are obsolete). |
| External Non-Google Public Models (e.g., Anthropic Claude / OpenAI GPT) | `https://api.anthropic.com/v1/messages` / `https://api.openai.com/v1/chat/completions` | **Public GA** (requires third-party key) | Executed **only** if `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` is configured in Phase 3; otherwise cross-provider cost claims in `README.md` are explicitly scoped to Gemini and marked `[untested live on Anthropic/OpenAI in 2026-12 audit]`. |

**Mandatory Pre-Flight Verification Receipt:** Before running Task 1 in Phase 3, the runner will execute a 1-call `models.get` / minimal token probe per model ID, recording exact HTTP status, returned `modelVersion`, and current public per-1M token list prices in `benchmarks/reports/proof_2026_12/preflight_models.json`. Any model failing public API pre-flight is immediately marked `[uncertain]` and excluded from headline claims.

---

## 5. Per-Pair Telemetry & Tracked Raw JSONL Receipt Schema

To eliminate Phase 1's `.gitignore` blind spot (`benchmarks/reports/run_*.jsonl`), all Phase 3 raw receipts **must** be written to git-tracked paths under `benchmarks/reports/proof_2026_12/`:

- `benchmarks/reports/proof_2026_12/preflight_models.json`
- `benchmarks/reports/proof_2026_12/raw_receipts.jsonl` (1 JSON object per `(pair_id, arm)` execution)
- `benchmarks/reports/proof_2026_12/turn_events.jsonl` (per-turn token, cache, and gate-verdict trace)
- `benchmarks/reports/proof_2026_12/run_manifest.json` (run-level SHA-256 digests, start/end UTC timestamps, and `LiveBudgetGuard` total settled spend including failed/malformed retries)

Every row in `raw_receipts.jsonl` must contain non-null values for:

| Field | Type | Description |
| :--- | :--- | :--- |
| `timestamp_utc` | `str` (ISO-8601) | Non-null UTC completion timestamp (fixes Phase 1 `null` timestamp defect). |
| `pair_id` | `str` | Canonical key `"{workload}:{task_id}:{model}"`. |
| `execution_order` | `"AB" \| "BA"` | Counterbalanced execution order assigned to this pair. |
| `position_in_pair` | `1 \| 2` | Whether this arm executed first (`1`) or second (`2`). |
| `workload` / `stratum` | `str` | `W1_CODING` (`W1a`/`W1b`), `W2_KNOWLEDGE_QA` (`W2a`/`W2b`), `W3_LONG_CONTEXT` (`W3a`/`W3b`). |
| `task_id` / `task_sha256` | `str` | Unique task identifier and canonical SHA-256 of task inputs. |
| `arm` | `str` | `"baseline"`, `"quadgate_local"`, `"quadgate_cloud_cls"`, or `"quadgate_ecc"`. |
| `model` / `provider_model_version` | `str` | Requested model ID and exact `modelVersion` returned by the API response. |
| `sys_prompt_sha256` | `str` | SHA-256 of `system_prompt` (asserted identical across all turns and across `baseline` vs `quadgate`). |
| `passed` / `score` | `bool` / `float` | Objective pass/fail outcome (`1.0` or `0.0`; partial turn score `0..5` also stored for `W3a`). |
| `failure_reason` | `str \| null` | Exact test assertion / timeout / oracle message when `passed == False`. |
| `turns_count` | `int` | Total generative LLM turns executed. |
| `uncached_input_tokens` | `int` | Sum of uncached prompt tokens across all calls (including any retries). |
| `cached_input_tokens` | `int` | Sum of provider-reported `cachedContentTokenCount` across all calls. |
| `candidates_output_tokens` | `int` | Sum of visible completion tokens across all calls. |
| `thoughts_output_tokens` | `int` | Sum of reasoning/thinking tokens billed by the provider. |
| `cache_hit_rate_overall` | `float` | `cached_input_tokens / max(1, uncached_input_tokens + cached_input_tokens)`. |
| `cache_hit_rate_turns_2_to_n` | `float` | Provider cache hit ratio strictly across Turns `2..N` (`0.0` if `turns_count == 1`). |
| `transport_retries` / `gate4_retries` | `int` | HTTP/malformed-JSON retries vs. Gate 4 `stop_audit` continuation retries. |
| `generative_cost_usd` | `float` | Exact USD cost of all generative calls (including settled malformed/retry calls). |
| `classifier_cost_usd` | `float` | Exact USD cost of all classifier calls (`0.0` for `quadgate_local`). |
| `total_billed_cost_usd` | `float` | `generative_cost_usd + classifier_cost_usd` (must reconcile within `$1e-6` to `LiveBudgetGuard`). |
| `llm_wall_clock_ms` | `float` | Cumulative network + inference latency of generative LLM calls. |
| `gate_overhead_ms` | `dict[str, float]` | Per-gate wall-clock breakdown: `{"index_ms", "intake_ms", "firewall_ms", "governor_ms", "stop_audit_ms", "total_gate_ms"}`. |
| `total_wall_clock_ms` | `float` | End-to-end wall-clock duration of the task run. |
| `gate_verdicts_fired` | `list[dict]` | Ordered list of `{turn, gate, action, rule_id, latency_ms}` fired during the run. |
| `receipt_sha256` | `str` | Canonical SHA-256 over all telemetry fields above. |

---

## 6. Sample Size Justification & Pre-Registered Statistical Analysis Plan

### 6.1 Statistical Unit & Power Justification (`n = 35` per Workload, `N = 105` per Model)

- **Unit of Analysis:** The **unique task (`task_id`)** within each `(workload, model)` cell. Repeated runs of the same task (if ever performed for variance checks) must be averaged within `task_id` first and **never** counted as extra degrees of freedom.
- **Continuous Paired Metrics (Billed Cost & Wall-Clock Latency):**
  - At two-sided $\alpha = 0.05$ and target power $1 - \beta = 0.80$, detecting a medium paired standardized effect size $d_z = 0.50$ requires $n = 34$ unique pairs under the exact non-central Student-$t$ distribution (`n = 35` provides **$81.9\%$ power** for $d_z = 0.50$, and **$> 99.9\%$ power** for large effects $d_z \ge 0.85$ corresponding to QuadGate's historical `>= 60%` cost / `>= 1.8x` speedup claims).
  - Across all `3` workloads pooled within a model (`N = 105` unique pairs), `80%` power reaches small-to-medium effects down to **$d_z = 0.276$**.
- **Binary Paired Task Success (`Pass@1`):**
  - Evaluated via **exact two-sided McNemar test** (with mid-$p$ value and Newcombe paired score `95%` confidence interval on $\Delta \text{Pass@1} = P(\text{QG pass}) - P(\text{Base pass})$). At `n = 35` per workload (`N = 105` per model), when discordant pairs represent `15%` of tasks, `N = 105` provides `~80%` power to detect a `~10.5 pp` accuracy shift; smaller accuracy deltas will be reported with their exact Newcombe `95%` CI and labeled `statistically indistinguishable` if $p \ge 0.05$.

### 6.2 Mandatory Summary Estimators & Negative-Result Transparency

Because LLM cost and latency distributions are heavy-tailed and bounded below, symmetric normal CIs on percentage savings are invalid (having produced `108.4%` in Phase 1 `F1`). Every workload table **must** report:

1. **Point & Tail Distributions (Both Arms):** `median (p50)`, `mean`, `SD`, `p90`, and `max` (worst-case tail) for billed cost (`USD`), wall-clock latency (`ms`), input/cached/output tokens, and gate overhead (`ms`).
2. **Paired Difference & Ratio Estimators (`Baseline` vs. `QuadGate`):**
   - Paired mean cost delta $\overline{\Delta C}$ and **paired relative cost change** $(\sum C_{\text{qg}} - \sum C_{\text{base}}) / \sum C_{\text{base}}$ with **10,000-resample paired bootstrap `95%` confidence intervals** over unique `task_id` (`seed = 20261211`), naturally bounded within `[-100%, +inf)`.
   - Paired median latency ratio (`p50(T_base) / p50(T_qg)` AND median of pairwise ratios $\text{median}_i(T_{i,\text{base}} / T_{i,\text{qg}})$) with paired bootstrap `95%` CI and two-sided **Wilcoxon signed-rank $p$-value**.
3. **Mandatory Regressions & Slowdown Columns (Anti-Cherry-Picking):**
   - **`Slower Pairs (%)`:** Exact count and percentage of pairs where $T_{i,\text{qg}} > T_{i,\text{base}}$, plus the worst slowdown factor $\max_i (T_{i,\text{qg}} / T_{i,\text{base}})$.
   - **`Costlier Pairs (%)`:** Exact count and percentage of pairs where $C_{i,\text{qg}} > C_{i,\text{base}}$, plus the worst cost increase.
   - **`Quality Regressions`:** Explicit list of every `task_id` where `baseline` passed and `quadgate` failed (`Pass -> Fail`), alongside `Fail -> Pass` rescues.

---

## 7. Phase 3 Execution Split (Local Agent Runner vs. Google Colab) & Budget Guard

1. **Local Execution (Where QuadGate Hooks & Sandboxes Run):**
   - Executes matched pairs in randomized interleaved order (`W1` / `W2` / `W3` round-robin across `task_index = 1..35` so any early budget halt yields a balanced stratified sample of all 3 workloads rather than completing Workload 1 and starving Workload 3!).
   - **Pre-Registered Hard Spend Ceiling:** **`$8.00 USD`** maximum total live API spend enforced pre-dispatch by `LiveBudgetGuard` (estimated total spend for `N = 105` pairs × `2` primary models `gemini-4-hydrogen` + `gemini-4-carbon` + `Mode 2` ECC slice is `~$4.20–$6.50 USD`). If `LiveBudgetGuard` hits the cap or encounters HTTP 402/quota exhaustion, execution halts immediately and all completed matched pairs are reported without omission.
2. **Google Colab Offload (Heavy Repeatable Offline Computation Only):**
   - Per Phase 3 Rule 2, Colab is used strictly for repeatable compute that does not depend on local agent hooks: (a) `10,000`-iteration paired BCa bootstrap & permutation tests across all workloads/strata, (b) held-out classifier conformal calibration sweep (`5-fold` out-of-fold ECE verification on a committed dataset), and (c) batch Z3/Triad parameter-sweep verification, reading raw JSONL inputs from Google Drive and writing outputs + job SHA-256 receipt back to Drive.
