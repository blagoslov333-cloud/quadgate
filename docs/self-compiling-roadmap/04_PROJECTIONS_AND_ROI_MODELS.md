# 04 — Modelled Projections, Amortization Curves & Evolution Roadmaps

**Scope:** Forward-looking economic projections, amortization curves, scenario comparisons, 3-horizon pillar evolution paths, and the compressed `45–60 day` Option PVQ execution plan (`[PROJECTION: MODELLED]`). All baseline unit costs anchor to `01_VERIFIED_FACTS_AND_BENCHMARKS.md` and `02_EXTERNAL_RESEARCH_AND_BASELINES.md`.

---

## 1. Master System Projection Matrix `[PROJECTION: MODELLED]`

| Dimension | Standard LLM Agent | QuadGate v0.1.2 | Jev / System One Harness | Whole 4-Pillar System | **Option PVQ (Option D · Fused)** |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Scaling Law (Cost)** | `O(M * N)` linear explosion | `O(M * N)` with `~62–81%` discount | `O(M * N)` at micro-cents | `O(1)` per task class (amortizes to `$0`) | **`O(1)` per task class** + `<3 ms` cosmetic skips |
| **Mature Cost / Run** | `$0.231` (Set 0) – `$5.00+` | `$0.0534–$0.0575` (bench) / `$0.10–$1.00` | `$0.0002–$0.004` (`~$0.0004/dec`) | **`$0.00`** (Type-1) | **`$0.00`** (Type-1) + `$0` local `<6 ms` router |
| **Median Latency (`p50`)** | `19.34–21.61 s` (`10–120 s+`) | `4.89–8.81 s` (`0.56x` on Set 2) | `0.2–2.0 s` (`70–500 ms`/call) | **`< 50 ms`** (mature compiled) | **`< 10–50 ms`** compiled / `< 500 ms` Sync Tier-1 |
| **Reliability / Bug Catch** | `74.3%` Pass@1 (`420` pairs) | `99.8%` Pass@1 (`100%` attack defense) | `67.8%` workflow ceiling (`0%` format err) | `>= 99.5%` projected | **`8/8` `S1–S10` defects** + SHA-256 lock + Async Tier-2 |
| **Novel / Open-Ended Tasks** | High capability | High capability | Fails / Halts without S2 | High (Discovery fallback) | High (Discovery fallback + Axiom 1 guard) |
| **Engineering Complexity** | Low | Medium (`4` core deps) | Medium | Very High (`~90–120+` days) | **Moderate-High (`45–60` days)** — PVQ already built |
| **Break-Even Volume** | `1` run | `~50` runs | `~100` runs | `~500+` runs/class | **`~250–500` runs/class** (shared PVQ infra) |

---

## 2. Cost Amortization Curve & Scenario Modelling `[PROJECTION: MODELLED]`

### 2.1 Cumulative Spend Across `1 → 2,000` Runs (`research/baselines.json`)

**Model Assumptions:**
- Standard LLM unit cost: `$0.2725/run` (`$114.46 / 420` live receipts).
- QuadGate v0.1.2 unit cost: `$0.0575/run` (`$24.14 / 420` live receipts).
- Jev Harness unit cost: `$0.0020/run` (`~5` bounded decisions at `$0.0004/decision`, assuming zero S2 fallback).
- Self-Compiling Runtime model: `85%` recurring Pareto workflows crystallizing by run `50`; `15%` novel tail routed via Pillar 3 Discovery Mode; plus **`$50.00` illustrative amortized upfront compiler/sandbox engineering allocation** per workflow class.

| Run Count | Standard LLM (`$`) | QuadGate v0.1.2 (`$`) | Jev Harness (`$`) | Whole System API Only (`$`) | Whole System Effective (incl. `$50` Eng.) | Milestone |
| :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `1` | `$0.27` | `$0.06` | `$0.002` | `$0.18` | `$50.18` | Discovery warmup + setup allocation |
| `10` | `$2.73` | `$0.58` | `$0.02` | `$0.90` | `$50.90` | Pillar 3 graph trims discovery tokens `~50%` |
| `50` | `$13.63` | `$2.88` | `$0.10` | `$1.65` | `$51.65` | QuadGate break-even passed; Type-1 compiles begin |
| `100` | `$27.25` | `$5.75` | `$0.20` | `$1.95` | `$51.95` | Jev break-even; compiled API cost flattens |
| `250` | `$68.13` | `$14.38` | `$0.50` | `$2.35` | **`$52.35`** | **Beats Standard LLM incl. upfront build cost** |
| `500` | `$136.25` | `$28.75` | `$1.00` | `$2.60` | `$52.60` | Full break-even zone (`~500+` runs) |
| `1,000` | `$272.50` | `$57.50` | `$2.00` | `$2.85` | **`$52.85`** | **Undercuts cumulative QuadGate (`$57.50`)** |
| `2,000` | `$545.00` | `$115.00` | `$4.00` | `$3.10` | **`$53.10`** | Marginal run cost approaches `$0.00/run` |

### 2.2 Workload Scenario Projections (`4` Representative Regimes)

1. **Repetitive Coding Fixes & CI Triage:** Standard `$0.248` / `19.45 s` → QuadGate `$0.042` / `5.95 s` (`100%` Pass@1) → Jev `$0.002` / `1.50 s` (`~67.8%` routing only) → **Whole System `$0.00` / `45 ms`** (`99.5%+` projected) at `>= 500` runs.
2. **Long-Context Multi-Turn Knowledge (`~16.9k tok/turn`):** Standard `$0.351` / `31.43 s` → QuadGate `$0.068` / `15.11 s` (`85.8%–95.1%` KV hits) → Jev `$0.003` / `350 ms` (capped at `32k` state) → **Whole System `$0.015` / `420 ms`** via Pillar 3 graph slicing.
3. **Bounded Tool Routing & Queue Triage (Set 2 Regime):** Standard `$0.221` / `6.71 s` → QuadGate `$0.048` / `11.89 s` (`0.56x` slower) → Jev `$0.0012` / `200 ms` (`67.8%` acc) → **Whole System `$0.00` / `18 ms`** via Type-1 + `<15 ms` local weights.
4. **Adversarial & 90%+ Novel Architecture (Set 3 Regime):** Standard `$0.286` / `24.66 s` (`34.3%` Pass@1) → **QuadGate `$0.060` / `7.90 s` (`99.0%` Pass@1, `100%` defense)** → Jev halts → Whole System delegates to Discovery Mode (`$0.045` / `4.5 s`), **no compiler ROI**.

### 2.3 Executive ROI & Pareto Rule
- **Pareto Compilation Law:** Instrument token and latency spend for 30 days first; compile **only the top `10–20%` recurring workflows driving `~80%` of token burn**.
- **Interactive Break-Even Check (`decision.html` / `pillars.html`):** For monthly runs $R$ and recurring share $s \in [0, 1]$, staged monthly API spend approaches $R \cdot (1 - s) \cdot \$0.0534$ (Set-0 QuadGate baseline on uncompiled tail) vs. $R \cdot \$0.231$ un-gated baseline. If $s < 0.30$ or $R < 400/\text{mo}$, compiler build/maintenance cost exceeds marginal savings over QuadGate.

---

## 3. Separate 3-Horizon Evolution Roadmaps per Pillar (`v1_near` → `v2_mid` → `v3_frontier`)

| Pillar | `v1_near` (Immediate Win) | `v2_mid` (Scale & Hybridize) | `v3_frontier` (Autonomous Endgame) |
| :--- | :--- | :--- | :--- |
| **Pillar 1 · Crystallization** | **Pareto Trace-to-Skill Compiler Behind Gate 4:** Cluster receipts by AST/tool signature; compile top `10–20%` tasks with Pydantic + `.formal/invariants.lock`. *Impact: `-40–70%` recurring spend.* | **Partial Sub-Graph Crystallization (Type-2):** Compile deterministic sub-DAGs while keeping semantic branches on Pillar 4 / Jev Choice nodes. *Impact: `~45% -> 75%+` effective determinism.* | **Proof-Carrying Self-Healing Compiler:** Pair with Tier-2 Quint/Lean 4 + blind Extractor/Breaker fuzzers to auto-synthesize tests and hot-swap patches via CoW. |
| **Pillar 2 · Speculation** | **Read-Only Prefetch + Gate-4 Oracle Overlap:** Prefetch Git co-change neighbors (`w > 0.40`) and pre-run `<800 ms` Gate-4 checks in detached worktrees behind LLM decode. *Impact: cures Set 2 `0.56x -> >=1.5x`.* | **OverlayFS CoW + Streaming sPTC Pre-Launch:** Launch tests/grep mid-token-stream under SPAN EVS width caps (`<= 2`). *Impact: `43.5%–48.5%` E2E latency drop, `<15%` miss waste.* | **Joint Agent-Speculator Calibration + Sub-DAG Materialization:** Drive speculator from Pillar 4 `<15 ms` weights and pre-run multi-step Pillar 1 sub-DAGs. *Impact: `>75%` hit rate.* |
| **Pillar 3 · State Graphs** | **QuadGate Pass-0 Bi-Temporal + Provenance Upgrade:** Add `trust_tier`, `source_ref`, `ttl_seconds`, `valid_from/valid_to`, and tail `[QUADGATE_DELTA_CAPSULE]` blocks. *Impact: `-30–50%` extra Turn-1 tokens, `0` poisoning.* | **Hybrid Tree-sitter + Lazy SCIP Multi-Tier Slicer:** Full/Compact/Skeleton dependency packing + Miss-Event edge reinforcement feeding `<= 32`-candidate JSON slices to Pillar 4. *Impact: `10x–60x` code compression.* | **Abolished-Transcript State Bus:** Event-sourced graph replaces linear chat history; Pillar 1 compiles directly from canonical node contracts. *Impact: `75%+` token elimination, `~0%` context rot.* |
| **Pillar 4 · Micro-Distillation** | **Automated GBDT + `CalibrationEngine` Nightly Refit:** Replace static `sample_count=6` / `1,007`-receipt priors with nightly CPU LightGBM + PAVA/Temperature refit (`ECE <= 0.05` / `0.04`). *Impact: `<5 ms` routing, `0` GPU needed.* | **Shadow-Gated `1B–4B` QLoRA + O-LoRA → INT8 ONNX:** AC-idle training (`<= 60%` free VRAM) with `200`-sample shadow canary swap. *Impact: removes `70–500 ms` cloud S1 dependency.* | **On-Device Contrastive RLCD & Federated Adapter Deltas:** Proper-scoring Brier/RLCD local training + encrypted PII-scrubbed LoRA delta sharing across team nodes. |

---

## 4. Compressed Option PVQ Execution Roadmap (`45–60 Days`) `[PROJECTION: MODELLED]`

Because Issues `001–009` are already implemented on `feat/pvq-stack` (`edc42a4`), Option PVQ compresses the original `90`-day Option B plan to **`45–60 days`**:

1. **Gate 0 (Week 1 — Mandatory Prerequisite):** Complete **Issue `010`** (`S1–S10` HITL benchmark & calibration audit verifying `ECE <= 0.04`, Gate 4 `<500 ms`, `SPEC_AUDIT.md`, Mermaid statecharts) and merge `feat/pvq-stack` → `main`.
2. **Phase 1 (Days `1–15` — Zero-Regret Foundation):** Upgrade `ast_gists.py` with Pillar 3 bi-temporal/provenance SQLite tables & tail delta capsules + automate Pillar 4 nightly GBDT/calibration refit over `.quadgate/logs/grey_zone.jsonl`.
3. **Phase 2 (Days `16–40` — Pareto Value Unlock):** Ship the Pillar 1 trace-to-playbook compiler strictly on top `10–20%` high-repeat workflows, wired into `SyncTier1Runner`, `.formal/invariants.lock`, `SPEC_AUDIT.md`, and `CounterexampleHealer`.
4. **Phase 3 (Days `41–60` — Optional Speed Layer):** Enable Pillar 2 `yields == 0` read-only prefetch strictly for slow `>50 ms` tools (and Gate-4 oracle overlap) + Async Tier-2 `branch_dirty` quarantine policies.

*Next:* [`05_PROGNOSIS_RISKS_CONFLICTS_AND_DECISIONS.md`](./05_PROGNOSIS_RISKS_CONFLICTS_AND_DECISIONS.md) | [`HANDOFF_INDEX.md`](./HANDOFF_INDEX.md)
