# QuadGate — Post-Hardening Gate 3 Floor Router Live 3-Arm A/B Proof (`2026-12`)

- **Date (UTC):** `2026-12-25`
- **Tested Code Commit:** `main` @ `317a68a7d7a3e9cddb4477451b008fcc3916b239`
- **Runner:** [`benchmarks/proof_2026_12_live/run_gate3_floor_ab.py`](../benchmarks/proof_2026_12_live/run_gate3_floor_ab.py)
- **Design:** Deterministic non-cherry-picked `k = 3` tasks from every one of the `7` pre-registered strata (`21` unique tasks × `3` simultaneous counterbalanced arms = **`63` live signed receipts**), byte-identical `sys_prompt_sha256` across all 3 arms on every task (`0` mismatches), hard `StrictBudgetGuard` ceiling `$1.25 USD`.
- **Actual Paid API Spend:** **`$0.9312 USD`** (`$0.9308` billed receipts + `$0.0003` preflight probes; `halted_by_budget_cap: false`; `63/63` valid `receipt_sha256`).
- **Signed Artifacts:**
  - [`benchmarks/reports/proof_2026_12_gate3_live/raw_receipts.jsonl`](../benchmarks/reports/proof_2026_12_gate3_live/raw_receipts.jsonl) (`SHA-256: a97c2946636fbb6747d77ff24a8d8460806222eab881552cf4d73d3b5a7aaedd`)
  - [`benchmarks/reports/proof_2026_12_gate3_live/gate3_ab_summary.json`](../benchmarks/reports/proof_2026_12_gate3_live/gate3_ab_summary.json) (`SHA-256: a38eead6250058b7c2eb1906b0430ca2edf89853e47b8894753c2ad8912cdc44`)
  - [`benchmarks/reports/proof_2026_12_gate3_live/run_manifest.json`](../benchmarks/reports/proof_2026_12_gate3_live/run_manifest.json)

---

## 1. Overall 3-Arm Live Results (`N = 21` Stratified Tasks, `63` Signed Receipts)

| Arm | Model(s) Used | `Pass@1` | Total Cost (`USD`) | Cost vs `baseline_mid` | Wall `p50` (`s`) | Wall `mean` (`s`) |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| **`baseline_floor`** | `gemini-3.5-flash-lite` (`21/21`) | **`18/21` (`85.7%`)** | **`$0.0660`** | `-87.8%` | **`2.24 s`** | **`2.85 s`** |
| **`baseline_mid`** | `gemini-4-hydrogen` (`21/21`) | **`18/21` (`85.7%`)** | `$0.5418` | `0.0%` | `4.05 s` | `11.92 s` |
| **`quadgate_ecc` (post-fix)** | `floor`: `10` (`47.6%`), `mid`: `7` (`33.3%`), `frontier`: `4` (`19.0%`) | `17/21` (`81.0%`)\* | **`$0.3231`** | **`-40.37%`** | **`3.52 s`** | **`8.33 s`** (`1.43x` faster) |

> \*The `1`-task gap (`17/21` vs `18/21`) occurred on `GSM8K_002` where both `baseline_floor` and `quadgate_ecc` ran the exact same `gemini-3.5-flash-lite` model (`pred=25000.0 != gold=70000.0`, stochastic single-sample flip). On `W2b_enterprise_rubric` (`KNOWLEDGE_01..03`), all three models (`flash-lite`, `hydrogen`, `carbon`) failed `0/3` on strict `[[wikilink]]` citation formatting.

---

## 2. Per-Stratum Breakdown (`k = 3` per Stratum)

| Stratum | `quadgate_ecc` Routes | `Pass@1` (`fl` / `mid` / `qg`) | Cost (`fl` / `mid` / `qg`) | `qg` vs `mid` Cost & Speed |
| :--- | :--- | :---: | :---: | :--- |
| **`W1a_multi_turn_repo`** | `3` `mid` | `3/3` / `3/3` / `3/3` | `$0.0040` / `$0.0391` / **`$0.0295`** | **`-24.4%` cost**, `1.69x` faster mean (`24.8s -> 14.7s`) |
| **`W1b_single_fn_humaneval`** | `2` `floor`, `1` `mid` | `3/3` / `3/3` / `3/3` | `$0.0011` / `$0.0089` / **`$0.0046`** | **`-48.3%` cost**, `1.09x` faster p50 |
| **`W1b_single_fn_bigcodebench`** | `2` `floor`, `1` `frontier` | `3/3` / `3/3` / `3/3` | `$0.0010` / `$0.0093` / **`$0.0021`** | **`-77.6%` cost**, `1.36x` faster p50 |
| **`W2a_gsm8k_math`** | `3` `floor` | `3/3` / `3/3` / `2/3` | `$0.0012` / `$0.0062` / **`$0.0010`** | **`-83.5%` cost**, `1.23x` faster p50 |
| **`W2b_enterprise_rubric`** | `3` `frontier` | `0/3` / `0/3` / `0/3` | `$0.0015` / `$0.0217` / `$0.0238` | `+9.4%` cost (routed to `carbon`; all models missed `[[wikilink]]`) |
| **`W3a_static_5turn_kv`** | `3` `floor` | `3/3` / `3/3` / `3/3` | `$0.0244` / `$0.1425` / **`$0.0244`** | **`-82.9%` cost**, `3.05x` faster p50 (`10.2s -> 3.35s`) |
| **`W3b_stateful_repo`** | `3` `mid` | `3/3` / `3/3` / `3/3` | `$0.0326` / `$0.3142` / **`$0.2376`** | **`-24.4%` cost**, `1.66x` faster p50 (`34.3s -> 20.7s`) |

---

## 3. Honest Empirical Verdict

1. **Major Fix Verified vs. Pre-Fix Phase 3 & `baseline_mid`:** Pre-fix Gate 3 routed `0/45` (`0%`) tasks to `floor` (`$1.0036`, `6.4x` floor). Post-fix Gate 3 routed **`10/21` (`47.6%`) to `floor`**, **`7/21` (`33.3%`) to `mid`**, and **`4/21` (`19.0%`) to `frontier`**, cutting total spend by **`-40.37%` vs. `baseline_mid`** (`$0.5418 -> $0.3231`) and speeding up mean execution by **`1.43x`** (`11.92 s -> 8.33 s`) — including **`-24.4%` cost and `1.66x–1.69x` speed gains on `W1a`/`W3b`** even when both arms used `gemini-4-hydrogen` (thanks to Pass-0 `[QUADGATE_CONTEXT_HINTS]` + `[STATE_DELTA_CAPSULE]`).
2. **Honest Residual Limitation vs. Standalone `baseline_floor`:** On this `21`-task sample, standalone `gemini-3.5-flash-lite` already achieved `18/21` (`85.7%`) for `$0.0660`, matching `gemini-4-hydrogen` (`18/21`) at `8.2x` lower cost. Consequently, `baseline_floor` still strictly dominates `quadgate_ecc` (`4.9x` cost ratio, improved from `6.4x` pre-fix) because Gate 3 routed `W1a`/`W3b` upfront to `mid` and `W2b` upfront to `frontier` without trying `floor` first (`gate4_promotions = 0`).
3. **Clear Next Engineering Insight:** When the floor model (`gemini-3.5-flash-lite`) is already capable of solving most repo tasks, proactive upfront promotion to `mid`/`frontier` only pays off on **hard tasks where `floor` fails** or **high-blast-radius security/concurrency mutations**. For cost-optimal general routing, switching non-security coding tasks to **Floor-First + Gate-4 ECC Escalation** is the next lever to reach the Pareto frontier against standalone `floor`.
