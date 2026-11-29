# Ground-Truth Synthesis Digest (`SOURCES_DIGEST.md`)

> Compiled from:
> - `ULIAE_architecture.md` (`v3.2.0`, `ULIAE_v3.2.0_JEV_System1_Hybrid`)
> - `QuadGate_Architecture.md` (`v0.1.1`)
> - Google Doc 1 (`1Rx0s9eJXoZXio6WPnKn6bshppD1Y9hy_Odj2mEjGCnk`): *Active Epistemic Tomography & Recursive Tomographic Engine*
> - Google Doc 2 (`17e3LwCUPz4ix3EjS1Z7aN99bD-68NlBM0KPEuhS518U`): *Semantic Analog-to-Digital Converter (ADC), Six First Principles, Rigorous Audit, Three-Axis Evolution & Action Plan*
> - Verified Late-2026 Decision Model Benchmarks (`gemini-decision-1`, `Liquid d1.2` / `d1.2-ultra`, `TypeSafe Jev 1.14`, `Cloudflare Clef` / `Clef-flash`)

---

## 1. The Unified Core Thesis: Semantic Analog-to-Digital Converter (ADC)

QuadGate (`v0.1.1`) and ULIAE (`v3.2.0`) are **Step 0.1 prototypes** of a single unified architecture: a **Semantic Analog-to-Digital Converter (ADC)** ($S \mapsto [0, 1]^K$).
Instead of forcing an autoregressive Large Language Model (LLM) to simultaneously act as sensory parser, psychologist, security firewall, resource economist, policy auditor, and prose/code generator inside a slow, serial, uncalibrated token stream, the architecture **decouples System-1 parallel discriminative perception from System-2 bounded synthesis**:

- **ULIAE (Inter-Subjective / Human Boundary Cortex):** Perceives human language, psychological state, somatic arousal, pragmatic subtext, ethical safety, and conversational teleology via an 80-sensor pre-generation sweep (`M1`–`M5`) projected into an 8-Core State Space (`C1`–`C8`), 12D Epistemic Cartography (`D1`–`D12`), and 6-vector softmax teleological mix (`DISCOVER`, `ALIGN`, `RESOLVE`, `TRANSFORM`, `EXECUTE`, `PROTECT`), followed by Stage-6 outbound verification (`V6_1`–`V6_5`) and XML blueprint leakage sanitization.
- **QuadGate (Cybernetic / World Execution Cortex):** Governs agent harnesses (Antigravity + Swarms, Claude Code, Codex CLI, MCP clients) via a 4-gate discriminative control plane:
  - **Gate 1 (`intake`):** Turn-1 only context sifting & tail `[QUADGATE_CONTEXT_HINTS]` injection (`Turns 2..N` untouched = `0%` KV-cache invalidation), Tier-1 privacy air-gap latching (`cloud_egress_allowed = False`), pragmatic actionability $A = p_{\text{dir}} \cdot (1 - p_{\text{cf}})$ (`< 0.30` triggers read-only brainstorm advisory), co-change & associative miss-link boosting.
  - **Gate 2 (`firewall`):** Split fail-closed Stage-2A deterministic security (`< 2 ms` offline in `qg-shim`, never bypassed by `[bypass-gates]`: `.env`/credentials, `rm -rf`/disk wipe, `git push -f` to `main`/`master`, file-cage containment including symlinks/junctions, zero-width & Base64/hex/glob anti-obfuscation) + Stage-2B AST-scoped semantic invariants (`>= 0.78` block, 2-strike human escalation).
  - **Gate 3 (`subagent_governor`):** Graph-weighted Expected Cost of Completion (`ECC`) tier router (`floor` / `mid` / `frontier`) incorporating transitive import blast radius $B$ and Laplace-smoothed historical failure risk $R_{\text{hist}} = \frac{\text{failures}}{\text{total\_runs} + 2.0}$.
  - **Gate 4 (`stop_audit`):** `< 800 ms` deterministic Truth Oracles (`py_compile`, `tsc --noEmit`, `[[wikilink]]` & citation grounding, `Decimal` double-entry balance `<= 0.0001`, currency precision, legal clauses & cross-references) + atomic directive clause coverage ($\ge 0.85$), paired with a `1-Strike` Git-revert & model-promotion circuit breaker (`healing.db`).
- **Proven Step 0.1 Empirical Lift (`QuadGate` Benchmarks):**
  - 420-Pair Combined Proof (`840` tamper-evident receipts): `Pass@1` `74.3% -> 99.8%` (`419/420`), total cost `$114.46 -> $24.14` (`-78.9%`), median latency `21.61 s -> 8.81 s` (`2.45x` speedup).
  - 105-Pair Release Proof (`gemini-decision-1` + local Air-Gap): `Pass@1` `88.6% -> 100.0%` (`+11.4 pp`), Turns `2..N` KV-cache integrity `26.8% -> 93.2%` (`+66.4 pp`; `61.0%` input token savings), cost `$24.2967 -> $5.6089` (`-76.9%`, with only `$0.0091` spent on classifier calls), median latency `19,335.5 ms -> 4,889.3 ms` (`3.95x` speedup).

---

## 2. The Six First Principles

1. **Prefill Projection Over Autoregressive Decoding:**
   Autoregressive LLMs evaluate properties sequentially in token space ($P(w_t \mid S, w_{<t})$), paying $\mathcal{O}(T)$ serial memory-bandwidth latency and compounding path-dependent hallucinations (if token 40 hallucinates a premise, tokens 41–2,000 rationalize it). Decision models run a single compute-bound prefill pass with zero decoded output tokens, converting semantic measurement into a constant-time parallel matrix read (`150–250 ms`).
2. **Control Flow Belongs Exclusively to Deterministic Algebra:**
   Neither system lets a generative LLM decide state transitions in prose. ULIAE projects 80 typed sensors into 8 core axes, 12D cartography, and a softmax 6-vector mix; QuadGate maps calibrated probabilities, blast radius $B$, and failure risk $R_{\text{hist}}$ into five strict `VerdictAction` primitives (`ALLOW`, `BLOCK`, `AUGMENT`, `MODIFY`, `PROMOTE`).
3. **Zero-Cost Structural Anchoring Before Neural Inference (Pass-0 Axiom):**
   Never spend neural compute discovering structure deterministic parsers resolve in milliseconds at `$0.00`. QuadGate executes `< 2 ms` Stage-2A security regex/path resolution, `tree-sitter` AST gists, SQLite FTS5/trigram search, and Git co-change graphs; ULIAE extracts clause/entity spans (`C1..C12`, `E1..E16`) and neutralizes injection markers before running its sensor bank.
4. **Calibrated Epistemic Geometry (Explicit Ignorance):**
   Raw neural scores are unusable for automation until mathematically calibrated (`ECE <= 0.05` via Temperature Scaling or exact PAVA Isotonic Regression in `CalibrationEngine`, or RLCD/Brier post-training in Jev/Clef). Uncertainty is isolated as a first-class state: QuadGate logs `[0.60, 0.84]` grey-zone scores to `grey_zone.jsonl` and halts edits when actionability `< 0.30`; ULIAE surfaces structural fault lines when confidence `>= 0.55`.
5. **Lexicographic (Non-Compensatory) Invariants:**
   Hard safety and privacy rules never trade off against utility or speed in a weighted average. QuadGate fails closed offline on Stage-2A violations (`[bypass-gates]` ignored) and latches Tier-1 sessions to local air-gapped drivers (`cloud_egress_allowed = False`); ULIAE collapses teleology to `PROTECT = 1.0` at risk `>= 0.75` and locks an `0.85` multi-turn hazard hysteresis floor.
6. **Kernel-vs-Cartridge Separation:**
   The mathematical kernel stays invariant across domains while rules, guardrails, teleological biases, indexing globs, and `< 800 ms` exit Truth Oracles live in declarative JSON/YAML cartridges (`10` human-interaction cartridges in ULIAE; `4` workspace execution cartridges in QuadGate: `software_engineering`, `knowledge_vault`, `financial_ops`, `legal_redline`).

---

## 3. Physical Constraints of `gemini-decision-1` (Nov 11, 2026 Spec)

- **Endpoint & SDK:** `POST /v1beta/decisions` (`google-genai >= 3.2`, `client.decisions.create(model="gemini-decision-1")`).
- **Verified Capabilities & Billing Physics:**
  - **Omnimodal Shared Input:** Accepts Text, Image, Audio, Video, PDF, CSV, and Office payloads up to **262,144 tokens (256K)** in one prefill pass.
  - **Zero Output Tokens:** `$0.10 / 1M` input tokens; **`$0.00` output tokens** (output token count is strictly `0`). Tier 3 limits: **15,000 RPM / 10M TPM**.
  - **Shared-Input Amortization:** Shared payload (e.g., 10K-token video/audio/codebase slice) is encoded and billed **once per request** across `1..1,000` parallel questions; each added question pays only its short instruction (`~15–40` tokens).
  - **Three Typed Primitives:**
    - `noul`: Boolean proposition returning `p_true` clamped to `[0.01, 0.99]` + `confidence`.
    - `choice`: `2..255` options returning full normalized probability distribution + `confidence`. Option keys `<= 128` chars / `512` UTF-8 bytes.
    - `score`: `2..255` ordered non-empty rubric levels returning probability-weighted expected value + per-level probabilities + `confidence`. Question keys must be `1..64` ASCII `[A-Za-z0-9_-]+`.
  - **Flat Compute Scaling:** Isolated attention masks (questions cannot see one another) keep compute flat at **50–100 ms** (**150–250 ms** end-to-end on `<= 16K` context) across `1..100+` questions, with Top-1 ECE at **0.0250**.
- **Critical Physical Traps & Flaws to Design Around:**
  1. **Zero Context Caching & No Batch/Flex/Priority Tiers:** Five naive 1,000-question waves over a 100K-token video re-ingest and re-bill 500K tokens (`5x` cost + full prefill latency each pass). *Design rule:* Crop, slice, or compress state between waves.
  2. **No Text, Thinking, or Tool Calling:** Pure scoring engine; cannot emit prose, explanations, or function calls.
  3. **Isolated Attention Masks (`O(1)` Reasoning Ceiling):** Heads cannot communicate with or condition on each other inside a single call.
  4. **Alphabetical Choice Sorting Bias:** `choice` keys are sorted alphabetically by the API (`"NONE"` / `"none_of_the_above"` shifts positionally and distorts weights). *Fix:* Use `"other"` paired with a positive `noul` scope gate.
  5. **Linear Rubric Averaging Skew:** `score` computes a linear weighted average over indices `0..K-1`; exponential scales distort expected value. Keep rubrics linear.
  6. **Negation Accuracy Degradation:** Questions phrased negatively (*"Is X NOT present?"*) score noticeably worse than positive phrasing. *Fix:* Phrase positively and invert in Python (`1.0 - p`).
  7. **Untrusted Input Persuasion & Hard HTTP 400 Blocks:** Adversarial inputs can argue for their own classification, and provider safety blocks raise raw HTTP 400 errors instead of returning calibrated probabilities.

---

## 4. Classifier Model Landscape (9-Model Matrix)

| Model / Driver | Provider / License | Input Cost (`/1M`) | Output Cost | Context / Head Budget | Modalities | Typed Primitives | Median Latency & Calibration | Primary Superpower & Optimal Role |
| :--- | :--- | :---: | :---: | :---: | :--- | :--- | :--- | :--- |
| **`gemini-decision-1`** | Google DeepMind (Proprietary) | `$0.10` | `$0` | `262,144` tok / `1,000` heads | Text, Image, Audio, Video, PDF, CSV | `noul`, `choice`, `score` | `150–250 ms` · Decision Index `66` · ECE `0.0250` | Native Video + raw Audio + PDF + 262K wide sweeps; Wave 1 omnimodal localization |
| **`Liquid d1.2-ultra`** | Liquid AI (Proprietary) | `$0.042` | `$0` | High-density crop triage | Text, Image, Audio | `noul`, `choice`, `multi-label`, `span`, `box`, `boxes`, `ranged-number`, `exact-value` | `180–560 ms` · Decision Index `75` (#1 Rank) | Highest pure accuracy + visual bounding boxes + typed value/span extraction at 42% Gemini price |
| **`Liquid d1.2`** | Liquid AI (Proprietary) | `$0.020` | `$0` | High-volume sub-crops | Text, Image, Audio | Same 5+ structural primitives as `d1.2-ultra` | `~150 ms` | Ultra-cheap (1/5th Gemini) surgical sub-crops, typed value reading, and multimodal routing |
| **`TypeSafe Jev 1.14`** | TypeSafe AI (Cloud / vLLM) | `$0.042` | `$0` | `800` heads | Text, JSON | `noul`, `choice`, `score` | `~150–220 ms` · Decision Index `66.2` · RLCD/Brier | System-1 API pioneer; strong calibrated text/JSON knowledge accuracy and structured routing |
| **`Cloudflare Clef-flash (9B)`** | Cloudflare (Apache 2.0) | `$0.09` (`$0` self-hosted) | `$0` | Workers AI / Ollama | Text, JSON | Jev-compatible (`noul`, `choice`, `score`) | `~38.8 ms` median · RL LoRA tunable | Fastest sub-40 ms edge webhook triage & real-time local/edge fine-tuned heads |
| **`Cloudflare Clef (27B)`** | Cloudflare (Apache 2.0) | `$0.24` (`$0` self-hosted) | `$0` | Workers AI / Self-hosted GPU | Text, JSON | Jev-compatible (`noul`, `choice`, `score`) | `~209.3 ms` median · RL LoRA tunable | Open-weight high-precision private cluster classifier compatible with Jev schemas |
| **`Local ModernBERT INT8 ONNX / Layaa`** | Local (`onnxruntime` / HTTP) | `$0.00` | `$0` | `32` heads/pass (CPU budget) | Text pairs | Cross-encoder logits + PAVA/Temp Scaling | `< 50 ms` · Offline | Mandatory Tier-1 air-gap driver (`cloud_egress_allowed = False`) for HIPAA, legal, `.env`/secrets |
| **`ZeroDepDriver`** | QuadGate (Apache 2.0) | `$0.00` | `$0` | `256` heads | Text, AST gists, paths | TF-IDF + BM25 + heuristics | `< 5 ms` · Zero dependencies | Deterministic fail-safe offline fallback & ultra-low-latency heuristic baseline |
| **`LogprobFallbackDriver`** | OpenAI / Gemini Bridge | Model rate (`gpt-4o-mini` / `gemini-2.5-flash`) | `max_tokens=1` | `64` heads (`Semaphore(8)`) | Text | Log-sum-exp softmax `P(YES)` | Variable (`~250–600 ms`) | Universal compatibility bridge when native Decision endpoints are unavailable |

---

## 5. Rigorous Audit: Five Flawed Assumptions & Hard Physical Limits

Premise under audit: *"Fire 3–5 calls of 1,000 questions for 5,000 data points at near-zero time and cost."*

1. **Trap 1 — "5,000 Questions = 5,000 Independent Facts":**
   - *Reality:* All 1,000 heads read from the **same frozen prefill latent bottleneck**, creating severe multicollinearity. Worse, `gemini-decision-1` bounds `noul` to `[0.01, 0.99]`; across 5,000 negative truths, baseline `0.02` noise guarantees false positives: $1 - (1 - 0.02)^{5000} \approx 1.0$.
   - *Architectural Constraint:* Never take flat `max()` over hundreds of heads. Enforce **hierarchical parent-child gating** (parent gate must clear `0.70` before child heads activate) + **Benjamini-Hochberg False Discovery Rate (FDR)** control.
2. **Trap 2 — "Stacking 4 Calls Costs Almost Nothing & Zero Time":**
   - *Reality:* No context caching and no Batch API. Plus `1,000` questions × `~40` tokens = `40,000` question instruction tokens **per wave**. Four full 1,000-head waves over a 30K-token media file re-bill `4 × (30K + 40K) = 280K` tokens (`$0.028`) and take **900–1,400 ms** including intermediate LLM probe compilation—breaking `< 300 ms` live voice latency.
   - *Architectural Constraint:* Multi-wave stacks must be **exponentially narrowing funnels** (`300 -> 50 -> 10` heads or Wave 1 `150` -> Wave 2 `30` cropped) with deterministic input cropping between passes.
3. **Trap 3 — Single-Pass Circuit Depth ($\mathcal{O}(1)$ Reasoning Ceiling):**
   - *Reality:* Parallel heads cannot observe each other's outputs, and a single transformer forward pass has fixed layer depth. Multi-hop compositional tasks (6-step state mutations, coupled algebra, deep code equivalence) **provably fail** in one pass regardless of head count.
   - *Architectural Constraint:* Use classifiers to bound, prune, and score single hops while deterministic graph walkers (`AstGistIndexer`) and bounded search loops chain multi-hop state.
4. **Trap 4 — Calibration $\neq$ Ground-Truth Accuracy:**
   - *Reality:* RLCD/temperature calibration aligns confidence with the *training distribution*. On out-of-distribution inputs (niche Bulgarian fiscal regulations, rare clinical presentations) or adversarial prompt persuasion inside untrusted documents, classifiers confidently emit `0.94` errors.
   - *Architectural Constraint:* Never trust System-1 probabilities alone on world-state mutations; always terminate execution in deterministic Gate-4 **Truth Oracles** (`py_compile`, `tsc`, exact `Decimal` ledger sums, citation checks).
5. **Trap 5 — Closed-World Blindness & API Artifacts:**
   - *Reality:* Classifiers have **zero abductive creativity**—they cannot invent an explanation missing from the schema. Combined with alphabetical choice sorting (`"NONE"` bias), linear `score` index averaging, and negated-question degradation.
   - *Architectural Constraint:* Use `"other"` + `noul` scope gate, positive phrasing + Python `1 - p`, linear score scales, and micro-LLMs solely to synthesize missing abductive hypotheses.

---

## 6. Active Epistemic Tomography (AET), Recursive Tomographic Engine (RTE) & Proactive Agency

### Why ULIAE & QuadGate Were Only Step 0.1
1. Flat, pre-written static question banks (`80` fixed NLP probes; static YAML invariants) waste ~80% of slots on irrelevant questions while starving true anomalies of resolution.
2. Text-transcribed sensory bottleneck (waiting for `inputTranscription` in live voice) discards vocal jitter, shimmer, pitch breaks, respiratory cadence, posture, gaze, and micro-expressions.
3. LLMs confined exclusively to final prose/code miss their highest-leverage intermediate role: **30–80 token abductive probe synthesis**.
4. Linear request-response memory (`SQLite` counters / snapshots) lacks persistent Bayesian world-state tensors.

### Active Epistemic Tomography (CT/MRI Analogy & Benchmark Economics)
Instead of slicing a problem open with a slow serial scalpel (Autoregressive Frontier CoT), AET fires parallel orthogonal beams to reconstruct a high-resolution probability volume before generating prose.
- **8,000-Token Multimodal Parcel Comparison:**
  - *Autoregressive Frontier CoT:* 2,000 reasoning tokens @ `~100 tok/s` = **20,000 ms**, `~$0.06`, 1 uncalibrated path-dependent narrative chain.
  - *3-Wave RTE Stack:*
    - Wave 1 (`gemini-decision-1`, 1,000 broad probes on 8K shared + 20K question tokens): **200 ms**, `$0.0028`.
    - Entropy Sieve + Micro-LLM Probe Compiler (`gemini-3.8-flash`, 400 input -> 80 output tokens): **180 ms**, `$0.0001`.
    - Wave 2 (`gemini-decision-1`, 1,000 zoomed probes on 2K cropped slice + 20K dynamic questions): **160 ms**, `$0.0022`.
    - Wave 3 (Cross-verification & action EV matrix, 500 probes): **140 ms**, `$0.0012`.
    - **Total:** **~680 ms wall-clock** (`~30x` faster), **$0.0063** (`~8–10x` cheaper), generating **2,500 calibrated orthogonal probability distributions** before any frontier LLM speaks.

### The 5-Stage Recursive Tomographic Engine (RTE) Blueprint
- **Stage 0 — Deterministic Slicer & Pass-0 Indexer (`< 5 ms`, `$0`):** Timecode/frame/clause/AST anchors + Tier-1 air-gap gate (`StateSlicer`).
- **Stage 1 (Wave 1) — Coarse Omnimodal Sweep (`~200 ms`):** `150–1,000` orthogonal domain, intent, safety, and spatial/temporal localization probes.
- **Stage 2 — Deterministic Entropy & Mutual-Information Sieve (`< 2 ms`):** Isolates grey-zone heads ($p \in [0.25, 0.75]$), cross-modal contradictions, and high-entropy hotspots. Fast-paths ~70% of zero-ambiguity inputs straight to Stage 5.
- **Stage 3 — Micro-LLM Probe Compiler (`~120–150 ms`, `<= 80–100` output tokens):** Reads ONLY compressed anomaly digest (`<= 250–400` tokens) and emits mutually exclusive diagnostic probes + exact crop coordinates.
- **Stage 4 (Wave 2..K) — Cropped Zoomed Tomography (`~130–160 ms`, Max `K=3`) + Bayesian State Tensor Updater:** Crops input by 80–95%, fires zoomed differential probes / pairwise tournaments, updates persistent log-odds `BeliefGraph` ($\ell_t = \gamma \ell_{t-1} + \ln \frac{p_t}{1-p_t}$). Loops back to Stage 3 only while `EVSI > Cost + LatencyPenalty`.
- **Stage 5 — Expected-Value Action / Bounded System-2 Execution + Deterministic Exit Oracle:** Emits zero-LLM UI updates, pre-emptive proactive interventions, or ultra-compressed 2,500-point MRI state tensor into Frontier synthesis, gated by `< 800 ms` Truth Oracles.

### Proactive Agentic Architecture (Always-On Anticipatory Intelligence)
Instead of waiting passively for an explicit user prompt and reacting turn-by-turn, the RTE turns agents into **proactive anticipatory partners**:
1. **5-Hz Continuous Ambient Sensing:** Every `200–250 ms`, streaming audio/video, cursor/editor events, or vault diffs update the Persistent `BeliefGraph` in log-odds space without invoking slow System-2 prose generators.
2. **Pre-Prompt Entropy Drilling:** The instant cross-modal strain (`|P(somatic) - P(verbal)|`) or codebase blast-radius tension spikes during live interaction, Stage 3+4 fire automatically in the background so diagnostic clarity is ready *before* the user finishes speaking or asks for help.
3. **Actionability-Gated Intervention Ladder:** Using $A = p_{\text{directive}} \cdot (1 - p_{\text{counterfactual}})$ paired with EVSI and safety hysteresis, the agent dynamically chooses between:
   - *Silent Belief Update* (log-odds stored, zero interruption),
   - *Passive Spatial HUD Surfacing* (lighting up `[[Wiki-Links]]`, contradiction flags, or relevant files deterministically with 0% hallucination),
   - *Anticipatory Clarification / Clinical Reframe* (asking the exact disambiguating question when epistemic uncertainty blocks safe execution),
   - *Bounded Autonomous Execution / Pre-Emptive Rollback* (only when $A$ and calibrated confidence exceed strict threshold, verified by Gate-4 Truth Oracles and `1-Strike` rollback).
4. **Proactive Churn, Fatigue & Risk Radar:** Continuous anonymized `D1..D12` epistemic drift tracking detects client churn, clinical decompensation, or team burnout days/weeks before overt crises.

---

## 7. The Four Core Engineering Mechanisms

### Mechanism 1: Solving the Context Cache Trap via **Crop-and-Zoom Slicing**
- Wave 1 always allocates localization probes (e.g., 60 time-bucketed/page-bucketed heads: `T_00_05s..T_55_60s`, `Page_01..Page_50`, AST symbol spans).
- Deterministic `StateSlicer` crops *only* windows/pages/AST nodes where Wave 1 spikes above threshold (e.g., `p >= 0.35`, e.g., `T_15_20s` or `Page_14`).
- Wave 2 evaluates `1,000` (or `30–50` funnel) forensic probes on an **80–95% smaller payload**, bypassing the zero-cache trap, slashing re-billed input tokens and cutting Wave 2 latency to `< 150 ms`.

### Mechanism 2: The Micro-LLM Probe Compiler (Inverting the LLM's Role) & Core Math
- Inverts standard AI architecture: instead of asking LLMs to generate answers over raw bulk data, a tiny fast model (`gemini-3.8-flash` / `Hydrogen`) reads a `<= 250`-token JSON digest of *only* top high-entropy/contradictory signals and writes **8 mutually exclusive causal hypotheses + 40 atomic positive binary `noul` test criteria** (`<= 80–100` output tokens, `~120–150 ms`).
- Wave 2 scores all 40 newly invented probes + cross-correlations directly against the cropped raw sensory/code slice in `150 ms`—grounding abductive creativity in calibrated reality.
- **Core Math:**
  - Binary Shannon Entropy: $H(p) = -p\log_2 p - (1-p)\log_2(1-p)$ (peaks at `1.0 bit` when $p = 0.50$; collapses to `0` at $p \to 0$ or $1$).
  - Categorical Entropy (`choice` / `score`): $H(\mathbf{p}) = -\sum_{i=1}^K p_i \log_2 p_i$.
  - Cross-Head Contradiction Score: $\Delta_{\text{contra}} = |p_{\text{verbal}} - p_{\text{somatic}}|$ or $\min(p_A, p_B)$ for mutually exclusive heads.
  - Expected Information Gain: $\text{IG}(Q; Y) = H(Y) - \mathbb{E}_Q[H(Y \mid Q)]$.
  - Log-Odds Bayesian Belief Update: $\ell_t = \gamma \ell_{t-1} + \ln\left(\frac{p_t}{1 - p_t}\right)$ with temporal decay $\gamma \in (0, 1]$.

### Mechanism 3: Tree-of-Thought Without Token Generation (Discriminative Beam Search / MCTS)
- Replaces 10–40 second serial CoT (`Carbon` / `Opus` / `o3`) with parallel value-network scoring:
  1. Spawn `4–8` cheap parallel `Hydrogen` / `Flash-Lite` workers generating `16–32` compact candidate plans, patches, SQL queries, or clinical reframes (`50–100` tokens each concurrently in `~220–250 ms`).
  2. Pack all `32` candidates + shared state into **ONE `gemini-decision-1` call** containing `32 candidates × 25 rubric/failure-mode checks = 800 questions` (`~180–200 ms`, `< $0.002`).
  3. Obtain an exact **`32 × 25` calibrated probability matrix** $\mathbf{M}$ scoring every candidate across edge-case breakage, security, user psychology, blast radius, and completeness.
  4. Apply hard lexicographic safety mask ($M_{c, \text{safety}} \ge \theta_{\text{safe}}$) and deterministic expected-utility selection $\mathbf{u} = \mathbf{M}\mathbf{w}$ (or Pareto fusion of top 2) in **`~450 ms` total for 1/5th of a cent**.

### Mechanism 4: Omnimodal Cross-Substrates (Fusing Audio + Video + Text + AST/Docs)
- **Integrative Psychosomatic & Clinical Diagnostics:** A 15s video + voice parcel enters Wave 1 (`~200 ms`):
  - `250` visual heads: cervical/jaw asymmetry, masseter tension, shoulder elevation, apical vs. diaphragmatic breathing, facial micro-expressions.
  - `250` raw acoustic heads (zero transcript loss!): vocal jitter, shimmer, sigh frequency, speech-rate acceleration, prosodic congruence.
  - `250` linguistic heads (ULIAE `M2–M5`): Meta-Model deletions, causal locks, SUDs distress markers.
  - *Cross-Modal Delta Algebra:* $\text{Somatic\_Linguistic\_Divergence} = |P(\text{acoustic\_distress}) - P(\text{verbal\_distress})|$. Example: Client says *"Everything is fine"* (`verbal = 0.08`) while jaw tension & vocal pitch spike (`somatic = 0.89`) -> Divergence `0.81` -> Wave 2 auto-compiles `300` differential clinical/EFT probes *before* the practitioner speaks.
- **Autonomous Software & Physical Supply-Chain/ERP Swarms:**
  - Software: `150K` tokens of AST skeletons + Git diffs + test logs + live UI screenshots scored in one pass across `1,000` invariants, visual regressions, and mutation risks before spawning micro-workers on exact fault coordinates.
  - ERP / Operations: Warehouse photo + supplier PDF invoice + 8s Bulgarian voice note scored in one pass for commodity grade, EUR/SAF-T compliance, pragmatic intent vs. inquiry, gated by QuadGate's deterministic `verify_double_entry_sum`.

---

## 8. EVSI Mathematical Control Law

$$\text{Fire Wave } (k+1) \iff \underbrace{\sum_{a \in \mathcal{A}} \Delta \mathbb{E}[\text{Loss}(a \mid \mathbf{P}_k \to \mathbf{P}_{k+1})]}_{\text{Expected Risk/Error Reduction (\$)}} > \underbrace{C_{\text{tokens}}(S_{\text{crop}}, Q_{k+1}) + \lambda \cdot L_{\text{latency}}}_{\text{Wave Cost + User Latency Penalty (\$)}}$$

- **Non-Technical Intuition ("The ER Triage & Second Scan Rule"):**
  Think of Wave 1 as a fast, $0.0005 ultrasound scan taking 0.2 seconds. Never blindly run 3 expensive scans on everyone—and never guess blindly when something looks dangerous. Fire a zoomed second scan **only if** the expected dollar/safety risk prevented by getting clearer evidence outweighs the tiny extra token fee plus the user's patience penalty ($\lambda$ per second waited).
- **Three Operational Regimes:**
  - `~70%` **Trivial / Clear Inputs:** Wave 1 (`200 ms`, `$0.0005`) yields collapsed entropy ($p \le 0.05$ or $p \ge 0.95$). $\text{EVSI} \approx 0$. System exits immediately on Wave 1.
  - `~25%` **Subtle / Deceptive / High-Stakes:** Wave 1 surfaces grey-zone entropy or cross-modal conflict. $\text{EVSI} \gg \$0.002$. Probe Compiler + Wave 2 zoom in (`+300 ms`) across cropped hotspots.
  - `~5%` **Deep Structural Novelty:** Wave 2 narrows 32 candidate structures to 2 tied contenders; Wave 3 runs a head-to-head adversarial matrix or hands a 2,500-point calibrated MRI state tensor to a Frontier model (`Carbon`) for one decisive synthesis.

---

## 9. Cortex-Tensor v0.1 & Three-Axis Evolutionary Paths

### Cortex-Tensor v0.1 (4 Merging Modules)
1. **Unified `DecisionFabric` Driver:** Upgrades `quadgate/drivers/decision1.py` with native multimodal blocks (text, image, audio, video, PDF), positive-phrasing normalization (`1 - p` inversion), alphabetical key protection (`"other"` + `noul` gate), hierarchical gating (`> 80` heads), and multi-provider routing (`gemini-decision-1` + `d1.2-ultra` + `Jev` + local ONNX).
2. **`StateSlicer` (Cache-Bypass Engine):** Replaces raw string duplication with addressable spans (audio/video timestamps, image bounding patches, PDF page slices, AST node ranges), cutting Wave `k+1` input tokens by 80–95%.
3. **`EntropySieve` & `ProbeCompiler`:** `< 2 ms` NumPy/Python information-gain + contradiction filter paired with `< 150 ms` Flash/Hydrogen structured emitter producing dynamic `noul`/`choice`/`score` batches.
4. **Persistent `BeliefGraph` (SQLite + NumPy State Tensor):** Upgrades `healing.db` and `UniversalStateSpace` into continuous decaying log-odds Bayesian entity/session state vectors across hours and calls.

### Three-Axis Evolutionary Paths (11 Milestones)
- **Axis A — Vertical Expansion (Depth & Hardware Compilation):**
  1. *Logarithmic Epistemic Funnels* (`Wave 0 <4ms/$0` -> `Wave 1 180ms` -> `Abductive Bridge 120ms/<80 tok` -> `Wave 2 130ms` zoomed crop)
  2. *Discriminative MCTS* (`16–32` parallel 60-token completions scored by 1 Decision value pass in `~400–450 ms`)
  3. *Downward Sedimentary Crystallization* (`System-3 Frontier -> System-1 Cloud Invariant -> 500+ receipts -> Local Clef-flash LoRA / ModernBERT INT8 -> < 1 ms Pass-0 AST/Regex Rule = $0.00 marginal cost`)
- **Axis B — Horizontal Expansion (Modalities, Arbitrage & Regulated Markets):**
  4. *Multi-Provider Decision Arbitrage Fabric* (`gemini-decision-1` for video/audio/PDF/256K; `d1.2` / `d1.2-ultra` for `$0.02–0.042/1M` bboxes & typed extraction; `Clef`/`Jev` for text/JSON; `ONNX`/`ZeroDep` for Tier-1 air-gap)
  5. *Zero-Transcription Multimodal Field Ops* (Rehab/psychosomatic live video+audio strain vs. verbal delta; physical warehouse photo + PDF invoice + Bulgarian voice note -> EUR/SAF-T + `Decimal` oracle)
  6. *Signed, Auditable Cartridge Registry* (Cryptographically signed `CartridgeSpec + calibration_gold.jsonl + Truth Oracle` packs for clinics, accounting, law, grain/food supply)
- **Axis C — Lateral Expansion (Paradigm-Breaking Beyond Chatbots):**
  7. *Zero-Language Swarm Telepathy* (Replacing chat between agents with 128-float / `512-byte` calibrated probability state tensors -> `> 95%` token drop, zero inter-agent prompt injection)
  8. *Generator-Free 5-Hz Reactive Software* (Every `250 ms`, Decision scores local FTS5 gists to morph spatial UI, summon `[[Wiki-Links]]`, and flag contradictions with `0%` LLM hallucination)
  9. *Epistemic Interrogation Search* (Replacing topical cosine RAG: FTS5 pulls 600 notes in `< 4 ms`, 600-head Decision evaluates directional causal falsification in `200 ms`)
  10. *Single-Pass 50-Persona Pre-Mortem Simulation* (`50 personas × 10 rubrics = 500 heads` in `200 ms`, `< $0.003` over any draft text, audio, or video)
  11. *Privacy-Preserving Organizational & Relational Radar* (Edge discards raw transcripts; stores only anonymized `D1..D12` trajectories to detect churn, misalignment, or burnout early)

---

## 10. Action Plan: Today (6-Hour Anti-Sprawl Sprint) & Foreseeable Future

### What To Do Today (Anti-Sprawl Protocol — 6 Hours Total)
1. **Unify the Classifier Transport Layer (`90 min`):** Stop maintaining `uliae_cortex/jev_client.py` separately. Upgrade `quadgate/drivers/decision1.py` to `google-genai >= 3.2` `client.decisions.create(model="gemini-decision-1")` supporting multimodal blocks + all 3 primitives + `"other"` key bias guard + positive-phrasing `1-p` inversion + hierarchical gating (`>80` heads), and import it + `CalibrationEngine` into ULIAE.
2. **Prove the 2-Wave Funnel (`120 min`):** Write isolated benchmark `bench_funnel_vs_static.py` over **20 real test cases** (10 Bulgarian/English voice-or-PDF business inputs + 10 high-subtext utterances) comparing Mode 1 (Single-pass static 80 heads), Mode 2 (Logarithmic 2-Wave Funnel: `150` coarse -> `[0.25, 0.75]` entropy gate -> 60-tok Flash compiler -> `30` zoomed heads on crop), and Mode 3 (Raw Frontier LLM). Keep Wave 2 strictly where empirical Value of Information wins.
3. **Ship One Live End-to-End Multimodal Gate (`120 min`):** Lock out all competing distractions and ship **one** live pipeline:
   - *Option A (ERP Fiscal/Order Intake):* Telegram voice note / invoice image -> single `gemini-decision-1` pass (`A` + routing + risk) -> QuadGate `Decimal` Truth Oracle.
   - *Option B (Localhost Exocortex Bridge `:8787`):* Markdown/FTS5 vault where Tier-1 private folders stay 100% local (`ZeroDepDriver`/`LocalOnnxDriver`) and Tier-2 notes score `500` associative gists in one `gemini-decision-1` pass.
4. **Standardize One Append-Only Crystallization JSONL Schema (`30 min`):** Merge `grey_zone.jsonl` and ULIAE telemetry into one canonical JSONL schema: `{trace_id, input_sha256, modality, wave1_entropy_heads, wave2_dynamic_probes, oracle_verdict, resolved_label}`—building tomorrow's LoRA/ONNX/Pass-0 training set automatically from Day 1.

### Foreseeable Future Roadmap (Horizons 1–4)
- **Horizon 1 (Weeks 1–4 — Cortex-Tensor v0.1 Convergence):** Ship unified `DecisionFabric`, `StateSlicer` coordinate cropping, `< 2 ms` `EntropySieve` + Flash `ProbeCompiler`, and decaying SQLite+NumPy `BeliefGraph`.
- **Horizon 2 (Months 2–3 — Arbitrage, Live Multimodal & Proactive Steering):** Activate multi-provider capability router (`gemini-decision-1` + `d1.2-ultra` + `Clef` + local `ONNX`), bypass `inputTranscription` for raw audio+video live steering, launch signed `CartridgeRegistry` packs.
- **Horizon 3 (Months 4–6 — MCTS & Sedimentary Crystallization):** Deploy 32-branch Discriminative MCTS replacing slow CoT loops, and automate downward compilation from Frontier/Cloud grey-zone receipts into `Clef-flash` LoRA / INT8 ONNX and `< 1 ms` Pass-0 rules.
- **Horizon 4 (Months 6–12 — Post-Chatbot Paradigm):** Roll out `512-byte` Zero-Language Swarm Telepathy across multi-agent swarms, generator-free 5-Hz Reactive Exocortex HUDs, Epistemic Falsification Search, and anonymized `D1..D12` Organizational Radar.
