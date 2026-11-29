# 05 — Executive Prognosis, Risks, Structural Conflicts & Governance Rules

**Scope:** Complete pros/cons, failure modes and fixes, cross-pillar structural conflicts, executive Go/No-Go decisions, objective kill-switches, and mandatory operational pitfalls for downstream teams (`[PROGNOSIS: RISK_DECISION]`).

---

## 1. Executive Prognosis & Plain-English Verdict `[PROGNOSIS: RISK_DECISION]`

- **Overall Decision:** **`STRONG GO` on Option PVQ (Option D)** (`45–60 days`, evolving `QuadGate` + `PVQ-Stack` incrementally) | **`NO-GO` on Option C** (`Greenfield 4-Pillar Rewrite`).
- **Real Benefit vs. Over-Engineered Fluke:** Eliminating repeated AI inference on recurring workflows (software ops, healthcare/lab triage, compliance checks, structured ETL) genuinely slashes compute cost, energy consumption, and latency toward zero while preserving offline privacy. It **only** becomes a counterproductive fluke when teams try to compile messy one-off creative tasks (`10.5%` crystallization in Test 5 Workload B) or ship probabilistic automation without deterministic contract guards.

### 1.1 Pillar-by-Pillar Traffic-Light Triage

| Pillar | Verdict | Rationale Grounded in Facts & Probes |
| :--- | :---: | :--- |
| **Pillar 3 · Atomic State Graphs** | **GO NOW** | `-99.29%` query tokens (`0.37 ms` `p50`), `100%` KV stability, `20/20` poison blocks (Test 3); builds directly onto existing `ast_gists.py` (`0.286 ms` warm BLAKE2b skip). |
| **Pillar 4 · Micro-Distillation** | **GO NOW** | `5.896 ms` `p50` at `$0` (`83.54%` acc, `ECE 0.0445`), Shadow Canary rejects bad weights (Test 4); directly consumes `.quadgate/logs/grey_zone.jsonl` (`ECE <= 0.04`). |
| **Pillar 1 · Continuous Crystallization** | **CONDITIONAL GO** | Highest payoff (`$0/run`, `6.465 ms` `p50`, `20/20` mutation heals in Test 1) — fund **only** after telemetry identifies top `10–20%` Pareto workflows and backed by `.formal/invariants.lock` + Triad. |
| **Pillar 2 · Speculative Execution** | **DEFER** | Test 2 proved `<1 ms` local reads suffer `0%` net speedup due to thread overhead (`44%` wasted misses). Defer CoW write speculation; enable read-only `yields == 0` prefetch later **only** on slow `>50 ms` tools (and Gate-4 overlap). |

---

## 2. Complete Pros, Cons, Failure Modes & Fixes (All 4 Pillars)

### 2.1 Pillar 1 — Continuous Crystallization
- **Pros:** Shifts `O(M*N) -> O(1)` (`$0.00/run` Type-1); `<50 ms` local speed; `100%` deterministic control flow; Git/PVQ source auditability; zero cloud lock-in on hot paths.
- **Cons:** Heavy upfront compiler/test infrastructure; negative ROI on one-off tasks (`~500+` runs break-even); shifts work from prompting to software maintenance/code rot; breaks on ambiguity without Discovery fallback.
- **Failure Modes & Fixes:**
  1. **Silent Code Rot (`critical`):** Upstream schema/type drift emits silent garbage → *Fix:* Pydantic pre/post-conditions + PVQ Triad + `.formal/invariants.lock`; auto-de-crystallize immediately on mismatch (`0` silent leaks; `100%` canary catch).
  2. **Brittle DOM / External APIs (`high`):** Rigid selectors break on UI/API updates → *Fix:* Multi-anchor locators + typed I/O adapters with localized Type-2 step fallback (`<5%` demotion rate).
  3. **False Crystallization (`critical`):** Overfitting `1–2` lucky traces or compiling unguarded irreversible writes → *Fix:* Require `>= 5` distinct runs (`0` disagreement), TraceCompiler strict def-use provenance, Pareto gating, and human/red-first approval for irreversible writes (`<2%` rollback rate).
  4. **Non-Deterministic Outputs & TOCTOU Races (`high`):** Timestamps/UUIDs break exact tests; linear traces hide async double-spend → *Fix:* Volatile field masking, idempotency wrappers, and PVQ Stage-2B AST yield parity (`>= k+1` transitions) + `fast_check`/`hypothesis` (`<0.5%` flake rate).

### 2.2 Pillar 2 — Pattern-Aware Speculative Execution
- **Pros:** Attacks `45%–57%` tool-wait critical path (`43.5%–48.5%` E2E cut, `1.8x` throughput in PASTE); lossless commit-or-discard equivalence; degrades gracefully on novel steps; `$0.00` CPU n-gram predictor (no GPU KV contention).
- **Cons:** Saves `0%` LLM tokens directly; high CoW sandbox complexity; Windows lacks native `overlayfs` (must use detached `git worktree` or read-only only); misses on exact CLI flags/args; expands attack surface if Stage-2A runs late.
- **Failure Modes & Fixes:**
  1. **Mutating Side-Effects on Misprediction (`critical`):** Unconfirmed email/DB write/file delete fires before LLM commits → *Fix:* 3-tier manifest (`READ_ONLY`, `COW_SANDBOX` with network off, `EXTERNAL_WRITE` unconditionally forbidden). Verified `0/25` leaks in Test 2.
  2. **Wasted Compute & 429 Throttling (`high`):** Low-confidence/wide fan-out burns CPU & API quotas → *Fix:* EVS scheduler (`P(hit)*saved > cost + P(miss)*waste`), `max_width <= 2`, token buckets, mid-stream cancellation (`<15%` waste).
  3. **Stale Snapshot Races (`high`):** Workspace advances to epoch `E+1` while speculative read runs on `E` → *Fix:* `(workspace_epoch, input_blake3_set)` lease; invalidate on any matching mutation.
  4. **Security / Air-Gap Bypass (`critical`):** Injection steers predictor to read `.env` or external URLs → *Fix:* Run QuadGate Stage-2A (`<2 ms`) **pre-dispatch**, never at commit time.
  5. **Exact-Argument Misses (`medium`):** Right tool predicted, wrong flags → *Fix:* Split exact caching from warm-artifact prefetch (warming Tree-sitter parses/file buffers) and calibrate via Pillar 4 (`>=50%` combined reuse).

### 2.3 Pillar 3 — Atomic State Graphs
- **Pros:** Keeps prompt context bounded (`~166–7,000` tokens) regardless of session age; preserves exact symbols/paths/errors without lossy prose summaries; non-destructive bi-temporal audit (`valid_to`); vendor-independent SQLite persistence; surfaces structural neighbors.
- **Cons:** Parser/migration engineering complexity; Tree-sitter lacks deep cross-file type inference without lazy SCIP; aggressive top-K slicing risks context starvation; dynamic slice re-sorting thrashes provider KV caches; negative ROI on `<2k`-token one-shot prompts.
- **Failure Modes & Fixes:**
  1. **Graph & Semantic Cache Poisoning (`critical`):** `MINJA` (`>95%` injection) / `AgentPoison` smuggle instructions into persistent memory → *Fix:* Mandatory `source_type, writer_id, trust_tier, reviewed, expires_at` schema; quarantine `tier3_untrusted_data` in escaped read-only data slots; write-time injection filter + Jaccard dedup (`20/20` blocked in Test 3).
  2. **Stale Ghost Symbols (`high`):** External IDE edits/git rebases desync graph → *Fix:* `<3 ms` `mtime + blake3` delta check + bi-temporal `valid_to` closing.
  3. **KV-Prefix Cache Thrashing (`critical`):** Re-sorting/prepending dynamic slices invalidates `50%–90%` cached-input discounts → *Fix:* Static-First, Dynamic-Last topology: Turn-1 tail pin + canonically sorted tail-only `[STATE_DELTA_CAPSULE]` blocks (`100%` KV stability in Test 3; `85.8%–93.2%` in QuadGate).
  4. **Cross-File Blindness & Starvation (`high`):** Slicing omits a 4th dependency → *Fix:* 3-tier `Full/Compact/Skeleton` packer + lazy SCIP + keep raw read/grep enabled, logging misses as Miss Events (`<5%` miss rate).

### 2.4 Pillar 4 — Continuous Micro-Distillation
- **Pros:** `$0.00` marginal API cost and `1–15 ms` local inference (`5.896 ms` `p50` in Test 4); strict air-gap privacy; compounds accuracy on operator repos; conformal calibration (`ECE <= 0.05` / `0.04`); CPU-only graceful fallback via LightGBM + INT8 ONNX.
- **Cons:** Cold-start floor (`>= 200` verified traces needed); local MLOps surface area; laptop thermal throttling (`15–25%` drop) & `6–12 GB` VRAM caps; local cross-encoders limited to `<= 32` pre-filtered candidates; zero natural-language rationales.
- **Failure Modes & Fixes:**
  1. **Catastrophic Forgetting (`critical`):** Sequential QLoRA overwrites earlier Domain Cartridges → *Fix:* Stratified + high-surprise replay buffer (`5–10%` historical), KL anchoring to prior adapter, and `O-LoRA` orthogonal projections (`<1.0 pp` regression).
  2. **Bad-Label Self-Poisoning (`critical`):** Fallback wins or injected outputs enter training set → *Fix:* Admit **only** Gate-4 oracle-verified or human-confirmed traces (`fallback_fired=False`) with SHA-256 dataset manifests (`0%` unverified labels).
  3. **OOD Threshold Drift (`high`):** Fine-tuning makes OOD logits overconfident → *Fix:* Post-training Temperature/PAVA refit on mixed ID+OOD holdouts; Shadow Canary block if `ECE > 0.05` (`0.04` PVQ target) or Pass@1 drops (`>=95%` OOD recall).
  4. **Laptop GPU/RAM Contention (`high`):** Concurrent QLoRA spikes IDE latency/OOMs → *Fix:* Run QLoRA only on AC power + idle daemon + `<=60%` free VRAM + `<=1024–2048` seq len; fall back to `<30 s` CPU LightGBM when headroom is absent.
  5. **Model/Profile Skew (`medium`):** Stale calibration JSON paired with new weights → *Fix:* Bind `CalibrationProfile` to `model_sha256 + dataset_sha256` in atomic swap bundles.

---

## 3. The 4 Cross-Pillar Structural Conflicts & Verified Resolutions `[PROGNOSIS: RISK_DECISION]`

| Conflict | Friction Between Pillars | Structural Resolution |
| :--- | :--- | :--- |
| **1. KV-Cache vs. Fast-Path State Mutation** | Silent local steps mutate files, busting System-2 KV caches (`0%` preserved on dynamic rewrite) or causing stale reasoning. | **Append-only delta capsules:** Never rewrite prior history; append a deterministic, canonically sorted state-diff block at the prompt tail (`100%` KV preserved in Test 3). |
| **2. Finite Action Space vs. Open-Ended Tools** | Compilation/System-1 requires finite actions; general coding requires arbitrary code/bash. | **Dual-mode Intake partition:** Route recurring finite/Pareto classes to Type-1/S1; route novel tasks to KV-pinned QuadGate Discovery Mode. |
| **3. Stacked Probabilistic Error vs. Authority** | Chaining `5` probabilistic gates at `95%` accuracy decays joint reliability to `0.95^5 = 77%`. | **Axiom 1 Deterministic Domination:** Decouple semantic judgment from authority; hard invariants, math, locks, and security checks live strictly in deterministic code (`P(Accept | Oracle Fails) === 0`). |
| **4. Speculative Speed vs. Side-Effects & Waste** | Fast speculation risks irreversible writes or negative net speedup on fast local tools (`0%` gain in Test 2). | **Strict Yield-0 / CoW Sandbox + `>50 ms` Gate:** Block all external writes pre-dispatch (`Stage-2A`); only speculate on `>50 ms` read-only or isolated dry-run tools when `P(hit) >= 45%`. |

---

## 4. Three Hard Executive Kill-Switches & 7 Mandatory Downstream Pitfalls

### 4.1 Objective Stop Rules (Kill-Switches)
1. **Kill-Switch 1 — Volume:** If 30-day telemetry shows **`< 20%` of token spend** comes from repeatable workflows, **cancel Pillar 1 compiler work immediately** and stay on Option A (`QuadGate`).
2. **Kill-Switch 2 — Calibration:** Never promote any Pillar 4 distilled model if shadow holdout **`ECE > 0.05`** (`> 0.04` for PVQ-triage) or accuracy drops **`> 1.0%`** vs. incumbent.
3. **Kill-Switch 3 — Speculation:** Disable Pillar 2 prefetch automatically whenever transition hit rate falls **`< 45%`** or target tool latency is **`< 50 ms`**.

### 4.2 Mandatory Downstream Operational Pitfalls (`PVQ_STACK_HANDOFF.md` §8.2)
1. **Editable-Install Branch Lock:** Do **not** switch `C:\Users\blagoslov333\F\quadgate` off `feat/pvq-stack` before merging to `main`, or `quadgate.pvq` imports will vanish.
2. **Gemini `score.criteria` Type:** Always serialize `QuestionType.SCORE` criteria as **`list[str]`** (`2–255` items) and `CHOICE` as `dict[str, str]` (`HTTP 400` otherwise).
3. **Single-Counted `await` Yields:** Never double-count inner `call` nodes nested inside an `await` expression in AST yield analyzers.
4. **Strict Pydantic `extra="forbid"`:** All `quadgate.contracts` and `quadgate.pvq` models reject undocumented keys immediately.
5. **Lockfile Immutability:** Agents must never edit `.formal/invariants.lock` directly or relax invariants during healing (`allow_lock_relaxation=False`); business-rule changes require explicit human `[bypass-gates]`, red-first re-verification, and `refresh_invariants_lock()`.
6. **Windows Process-Group Cleanup:** Spawn Tier-2 solver subprocesses with `CREATE_NEW_PROCESS_GROUP` and tear down with `taskkill /F /T /PID <pid>` so cancelled solvers never leak orphan processes.
7. **External Vendor SLA Boundary:** Third-party SLAs (e.g., payment gateway idempotency TTLs) cannot be formally proven offline — surface them explicitly in Line 2 of `SPEC_AUDIT.md` for human review.

*Index:* [`HANDOFF_INDEX.md`](./HANDOFF_INDEX.md)
