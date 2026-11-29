# 02 — External Research, Vendor Specifications & Literature

**Scope:** Strictly external vendor documentation, open-source harness ecosystems, and academic/industry research informing the baseline comparisons and the four pillars. Provenance is explicitly separated into `[RESEARCH: PUBLISHED_SPEC]` and `[RESEARCH: LITERATURE]`.

---

## 1. Jev & System One Harness Ecosystem `[RESEARCH: PUBLISHED_SPEC]`

Source digest: `C:\Users\blagoslov333\.gemini\antigravity\brain\ccc9a461-fa25-4783-a6fb-c4ef5feb2ab6\.system_generated\steps\6\output.txt` and `research/baselines.json`.

### 1.1 TypeSafe AI `Jev` (`jev-1.13.0`) Model Specifications

| Specification | Published Detail | Caveat / Uncertainty |
| :--- | :--- | :--- |
| **Vendor & Release** | **TypeSafe AI** (founded by ex-OpenAI researcher Diogo Almeida); `jev-1.13.0` early access (released Sept 15, 2026; requires sales registration) | Model weights and training paper unpublished. |
| **Model Type & Training** | Proprietary discriminative (non-generative) transformer trained exclusively on synthetic data via **RLCD** (Reinforcement Learning for Calibrated Decisions) | Closed weights; zero natural-language rationales. |
| **Input Limits** | `64,000` tokens total per request; `32,000` tokens for `state` (string, JSON object, or string array) + longest question. Text/JSON only. | No vision, audio, or video; accuracy degrades under padded irrelevant context ("context rot"). |
| **Output Primitives** | 1. **Choice** (categorical pick, `<= 255` options)<br>2. **Score** (numeric rating `2–10` levels, probability-weighted expected value $\sum i p_i$)<br>3. **Noul** (boolean probability `0..1`) | `cyanheads/jev-harness` found **Choice** probabilities tightly calibrated, whereas **Noul** magnitudes work best as screens/rankings rather than uncalibrated hard thresholds. |
| **Sampling & Format** | Single-pass parallel query (no autoregressive token streaming); **0% structured-output & tool-call format error rate** by construction | Parallel heads cannot cross-check joint coherence across simultaneous questions without code-side invariants. |
| **Latency & Pricing** | **`70–500 ms`** end-to-end (`~0.2 s` median in Almeida's working note); **`~$0.0004/decision`** (`$42/billion` input tokens, output tokens free) | TypeSafe notes it **cannot yet prove** `$42/billion` pricing is unsubsidized long-term. |
| **Benchmark Ceiling** | **`67.8%`** mean accuracy on TypeSafe's 4-workflow benchmark (roughly tied with `GPT-5.6 Terra` `67.9%`; behind `GPT-5.6 Sol` `74.1%` and `Opus 5` `73.1%`) | Known "jaggedness": weak on arithmetic, date ordering, distractors, and adversarial inputs. |

### 1.2 Diogo Almeida Working Note & Ecosystem Patterns

- **Working Note (*Jev Engineering: The 10-Step Guide to Giving Your Agent a Real Decision Layer*):** Unofficial independent note advising harnesses to offload **5 decision boundaries** without rewriting the loop: **Files**, **Model**, **Safety**, **Done**, and **Context**, gated by confidence thresholds (`auto-execute` above threshold, escalate uncertain cases to System 2). Its `~$605` vs `$0.17` per `1,000` decisions (`~400x`) comparison relies on comparing *cold uncached* frontier calls against Jev.
- **5 Ecosystem Harness Patterns Referenced:**
  1. **`langchain-typesafe` & Pi SDK:** `ModelRouterMiddleware` (tier routing) + `AutoModeMiddleware` (pre-execution safety interception).
  2. **`tamaratran/fast-jev-compaction`:** Claude Code hook & npm plugin enforcing lossless compaction within `25k maxStateTokens` (`32k` ceiling) using `keepThreshold = 0.5` and `truncateHeadChars = 300` while keeping user/assistant prose verbatim.
  3. **`browser-use/jev-ultrafast`:** Single-round-trip speculative target fan-out over `8` fixed browser ops (`click`, `type`, `select`, etc.), finishing Google Flights flows in `~7 s`.
  4. **`typesafe-computer-use` / `RomanSlack/jev-drone` / `typesafe-mario`:** Classical CV/OCR/RAM compresses environment to minimal JSON; in `jev-drone`, deterministic flight controller runs at `500 Hz`, safety reflexes at `50 Hz`, CV at `15 Hz`, and Jev strictly as advisory tactical layer at `~2.5 Hz`.
  5. **`harnessrouter/systemoneharness` & `cyanheads/jev-harness`:** Pure closed 6-step execution loop (`Observe -> Compile -> Encode -> Decide -> Gate -> Execute`) paired with offline JSONL calibration (`calibrate`, `stability`, `compare`) separating `state` from `derive` policy code.

---

## 2. Academic & Engineering Literature Backing the 4 Pillars `[RESEARCH: LITERATURE]`

### 2.1 Pillar 1 — Continuous Crystallization Literature
- **Progressive Crystallization (`arXiv:2607.07052v1`, Arun Malik, Microsoft Azure Networking):**
  - Defines the 3-tier trajectory taxonomy: **Type-3** (`10k–50k` tokens/run stochastic agent) → **Type-2** (`1k–5k` tokens/run hybrid with bounded LLM classification/parsing) → **Type-1** (`0` runtime tokens, deterministic compiled code).
  - Production AIOps validation over `8 months` shifted **`0% → 45%`** of incidents to deterministic execution and delivered **`>70%` per-incident cost reduction**.
- **TraceCompiler & Skill-DisCo (`arxiv.org` agent workflow DAG compilation):**
  - **TraceCompiler:** Argument-level def-use provenance analysis emits edge `a -> b` only when `b` consumes data produced by `a`, compresses retry jitter, vectorizes independent branches, and explicitly refuses auto-compilation on under-determined irreversible side effects.
  - **Skill-DisCo:** Probabilistic finite-state machine (PFSM) subgraph distillation for reusable procedural skills. Runtime planning accounts for `35%–45%` of agent execution time in uncompiled loops.

### 2.2 Pillar 2 — Pattern-Aware Speculative Execution Literature
- **PASTE — *Parallelizing Tool Execution and LLM Generation* (`arXiv:2603.18897v1`, Sui et al., SJTU & Microsoft Research, Mar 2026):**
  - Tool latency represents **`45%–57%`** of end-to-end task time (`35%–61%` across broader agent literature).
  - Empirical micro-transition predictability: **`55%`** of `file_editor` actions precede terminal test/execution; **`38%`** of `grep` calls precede `file_editor`; **`51%`** of web searches precede visiting top-ranked URLs.
  - Overlapping tool execution with LLM decode cuts E2E task completion time **`43.5%–48.5%`** and boosts throughput **`1.8x`**.
- **Speculative Actions (`arXiv:2510.04371`, Ye et al., Columbia University, Oct 2025):** Lossless commit-or-rollback barrier achieving up to **`55%`** next-action prediction accuracy and up to **`20%`** E2E latency reduction.
- **SPAN (`openreview.net`, Aug 2026):** Replaces GPU draft models with microsecond CPU variable-order Markov (`n-gram`) predictors + adaptive Expected Value of Speculation (EVS) width/depth throttling.
- **Joint Agent-Speculator RL (`aclanthology.org`, Oct 2026):** Joint RL self-speculation sharing KV caches to close the speculator-agent parameter gap.

### 2.3 Pillar 3 — Atomic State Graphs Literature
- **Mem0 2026 Token Optimization Playbook:**
  - Naive context injection scales from `~146` tokens (`7` entries) to `~8,000` tokens (`500` entries).
  - Retrieval slicing cuts `24`-entry store prompts by **`72%`** (`594 → 166` tokens at `100%` accuracy); stacking token budgeting (`75%`), summarization/eviction (`59%`), and RAM hot/cold tiering (`83%`) yields **`3–4x` (`75%–80%`) memory cost savings**.
- **Zep / Graphiti (`arXiv:2501.13956`):** Bi-temporal episodic/semantic/community knowledge graph (`valid_from`, `valid_to`, ingestion timestamp) achieving **`94.8%`** recall on Deep Memory Retrieval (vs. `93.4%` MemGPT) and up to **`+18.5%` accuracy / `~90%` lower latency** on LongMemEval.
- **Memory Poisoning Attacks (`MINJA`, `arXiv:2503.03704`; `AgentPoison`, `arXiv:2407.12784` NeurIPS 2024):** Query-only `MINJA` achieves **`>95%` injection rate and `>70%` attack success** via bridging steps and progressive shortening against unguarded agent memories — proving provenance & trust-tier isolation are mandatory.
- **SCIP & Tree-sitter (`github.com/sourcegraph/scip`, `tree-sitter.github.io`):** Combines millisecond file-incremental CST parsing with protobuf compiler-accurate cross-file symbol resolution.

### 2.4 Pillar 4 — Continuous Micro-Distillation Literature
- **QLoRA (`arXiv:2305.14314`, Dettmers et al., 2023):** 4-bit NormalFloat (NF4), double quantization, and paged optimizers enable `1B–4B` fine-tuning within `4–10 GB` VRAM (`1B`: `4–6 GB`, `3B`: `6–8 GB`, `4B`: `8–10 GB`) at `~400–2,500 tok/s` on consumer GPUs.
- **O-LoRA (`arXiv:2310.14152`):** Orthogonal subspace gradient constraints prevent sequential LoRA updates from causing catastrophic forgetting on prior domains.
- **RLCD (`arXiv:2307.12950`, Yang et al., 2023):** Contrastive distillation framing paired with proper scoring rules (Brier/ECE) for calibrated preference learning.
- **Qdrant / ONNX Runtime CPU Benchmarks & Calibration (`qdrant.tech`, `lightning.ai`):** Cascaded CPU routing latencies: `1–5 ms` LightGBM GBDT pre-filtering, `2–8 ms` Rust tokenization, and `10–30 ms` unbatched / `2–5 ms` per pair batched INT8 ONNX cross-encoder inference (pre-filtered to `<= 32` candidates); post-training Temperature Scaling / PAVA Isotonic calibration to keep `ECE <= 0.05`.

---

## 3. Consolidated Grounded Source Registry

| Source | Domain / Path | Scope |
| :--- | :--- | :--- |
| QuadGate v0.1.2 README & Benchmarks | `C:\Users\blagoslov333\F\quadgate\README.md` (`v1_release_proof.md`, `REAL_BENCHMARK_REPORT.md`, `stress_set1..3`) | Live receipts (`1,293` + `840`) |
| PVQ-Stack Handoff & Spec | `C:\Users\blagoslov333\F\QPVstack\PVQ_STACK_HANDOFF.md` & `docs/PVQ_STACK_SPEC.md` | `feat/pvq-stack@edc42a4`, Axioms `1–6`, `S1–S10` |
| Jev / System One Session Digest | `steps/6/output.txt` (report transcript) + Wikipedia / DataCamp / Vanja Petreski / `HarnessRouter` / `fast-jev-compaction` / `cyanheads/jev-harness` | `jev-1.13.0` & System-1 harnesses |
| Progressive Crystallization | `https://arxiv.org/html/2607.07052v1` | Pillar 1 |
| PASTE & Speculative Actions | `https://arxiv.org/html/2603.18897v1`, `https://arxiv.org/abs/2510.04371` | Pillar 2 |
| Mem0, Graphiti, MINJA, AgentPoison, SCIP | `mem0.ai/blog/...`, `arxiv.org/abs/2501.13956`, `2503.03704`, `2407.12784`, `github.com/sourcegraph/scip` | Pillar 3 |
| QLoRA, O-LoRA, RLCD, Qdrant ONNX | `arxiv.org/abs/2305.14314`, `2310.14152`, `2307.12950`, `qdrant.tech`, `lightning.ai` | Pillar 4 |

*Next:* [`03_CONCEPTS_AND_4PILLAR_ARCHITECTURE.md`](./03_CONCEPTS_AND_4PILLAR_ARCHITECTURE.md) | [`HANDOFF_INDEX.md`](./HANDOFF_INDEX.md)
