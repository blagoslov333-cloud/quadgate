# 03 — Architectural Concepts, 4-Pillar Mechanics & Option PVQ Fusion

**Scope:** Strictly architectural designs, mechanisms, executable contract patterns, Option PVQ fusion topology, and cross-system structural comparisons (`[CONCEPT: ARCHITECTURE]`). Empirical metrics cited here come strictly from `01` and `02`.

---

## 1. Core Paradigm Shift: From Cheaper Inference to Inference Elimination `[CONCEPT: ARCHITECTURE]`

Both **QuadGate** and **Jev / System One Harnesses** operate inside the **runtime inference paradigm**: they optimize how cheaply a system rents intelligence per turn (`O(M * N)` scaling with `M` runs and `N` steps). The **Self-Compiling Cognitive Runtime** treats every stochastic LLM call as a **temporary compiler miss** that should only happen during novel discovery, shifting recurring task classes toward **`O(1)` amortized marginal cost** via four cooperating pillars.

---

## 2. Detailed Architecture of Each Pillar Separately

### 2.1 Pillar 1 — Continuous Crystallization (Inference-to-Code Compiler)

- **Replaces:** Per-run Type-3 generative planning loops and per-turn runtime classifier routing on recurring workflows.
- **Core Mechanism:** Records verified Type-3 discovery traces → extracts a parameterized DAG via argument-level def-use provenance → synthesizes typed Python/SQL/API code + regression acceptance tests + Pydantic/PVQ contract assertions → progressively promotes `Type-3 -> Type-2 -> Type-1` and **auto-de-crystallizes** back to Discovery Mode on any contract mismatch.
- **6-Stage Pipeline:**
  1. *Instrumented Type-3 Discovery* (wrapped in QuadGate Gates 1–4).
  2. *Noise Pruning & Def-Use DAG Extraction* (strip retries; bind `a -> b` edges only on producer-consumer dataflow; vectorize independent fan-out).
  3. *Pareto Gate & Side-Effect Triage* (require `>= 5` runs across distinct inputs + Pareto top `10–20%` burn; refuse auto-compilation on under-determined irreversible writes).
  4. *Code + Contract + PVQ Triad Synthesis* (Type-1 pure code or Type-2 narrow semantic hybrid).
  5. *Sync/Async Formal & Mutation Gate* (Tree-sitter Stage-2B yields `>= k+1`, Sync Tier-1 `<500 ms` `z3`/`hypothesis`/`fast_check`, red-first mutation proof, Async Tier-2 `TLC`/`Quint`/`Kani`/`Lean 4`).
  6. *Contract-Guarded Runtime & Auto-Demotion* (`<50 ms`, `$0.00/run` hot path; abort + counterexample receipt + Discovery repair on failure).
- **Executable Contract Pattern (Python + PVQ Lock):**

```python
from pydantic import BaseModel, Field, ValidationError
import hashlib

class DeCrystallizeError(RuntimeError):
    def __init__(self, step_id: str, reason: str, payload: dict):
        super().__init__(f"[{step_id}] {reason}")
        self.step_id, self.reason, self.payload = step_id, reason, payload

def verify_pvq_lock(invariant_text: str, expected_sha256: str) -> None:
    digest = hashlib.sha256(" ".join(invariant_text.split()).encode("utf-8")).hexdigest()
    if digest != expected_sha256:
        raise DeCrystallizeError("pvq_lock", "Invariant lock mismatch; Stage-2A halt", {"digest": digest})
```

- **QuadGate + PVQ Bridge:** QuadGate preserves KV caches (`-62.1%` to `-76.9%`) during Type-3 discovery; PVQ-Stack enforces `<1 ms` `.formal/invariants.lock`, Stage-2B yield parity, and Gate-4 Sync Tier-1 / Async Tier-2 truth oracles as the promotion & auto-demotion gatekeeper.

---

### 2.2 Pillar 2 — Pattern-Aware Speculative Execution

- **Replaces:** Serial `Observe -> Decide -> Execute -> Wait` agent loops where `45%–57%` of E2E latency is spent waiting on tools.
- **Core Mechanism:** A CPU-resident Markov / `n-gram` transition predictor (`<1 ms`) + symbolic argument binder taps the LLM stream/trace, runs QuadGate Stage-2A admissibility (`<2 ms`) + Expected Value of Speculation (EVS) gating, executes eligible `READ_ONLY` or `COW_SANDBOX` (`overlayfs` / detached `git worktree`) operations behind LLM think time, and reconciles via an epoch-and-BLAKE3 commit barrier.
- **6-Stage Pipeline:** (1) Think-Stream & Trace Tap → (2) Markov & Symbolic Predictor (`max_width <= 2`) → (3) Stage-2A Security & EVS Admission Gate → (4) Read-Only / CoW Sandbox Dispatcher → (5) Epoch-Tagged In-Memory Buffer → (6) Lossless Commit-or-Discard Barrier.
- **Policy Manifest Contract (`YAML`):**
  - `READ_ONLY` (`grep_search`, `view_file`, `git_diff`, `sqlite_select`) → allowed in read-only mounts.
  - `COW_SANDBOX` (`pytest`, `ruff`, `tsc`) → isolated `overlayfs` or detached `git worktree`, network disabled, `timeout_ms: 8000`.
  - `EXTERNAL_WRITE` (`write_file`, `db_insert`, `git_push`, `http_post`, `send_email`) → **`allow_speculation: false`** unconditionally.
- **QuadGate + PVQ Bridge:** QuadGate's `<2 ms` Stage-2A shim acts as Pillar 2's mandatory pre-dispatch firewall, while PVQ's `extract_function_ast_and_yields()` mechanically separates pure (`yields == 0`) from I/O (`yields > 0`) functions. Speculatively overlapping slow Gate-4 truth oracles (`<800 ms`) cures QuadGate Set 2's `0.56x` latency regression, **strictly deferred for `<50 ms` local tools** (proven negative net gain in Test 2).

---

### 2.3 Pillar 3 — Atomic State Graphs

- **Replaces:** Linear chat transcripts, sliding context windows, lossy LLM prose summarization, and blind `ls`/`grep` crawling.
- **Core Mechanism:** Stores codebase AST/SCIP symbol nodes, Git co-change edges (`w > 0.40`), and bi-temporal operational facts (`valid_from`, `valid_to`, ingestion timestamp) in local SQLite/embedded graph storage; enforces write-time provenance & TTL sanitization; packs surgical `Full / Compact / Skeleton` slices under hard token budgets; and appends mid-session changes strictly as **canonically sorted tail delta capsules** (`[STATE_DELTA_CAPSULE]`) to preserve upstream KV prefix caches.
- **6-Stage Pipeline:** (1) Incremental Ingestion (`<3 ms` `mtime + blake3`) → (2) Provenance Tagging & Sanitization Gate (`tier1_verified` vs. `tier3_untrusted_data` escaped literal slots) → (3) Bi-Temporal & Structural Graph Commit → (4) Hybrid `FTS5 + Trigram + Graph` Multi-Tier Slicer → (5) Cache-Aligned Tail Delta Capsule Assembly → (6) Miss-Event Edge Reinforcement & TTL Eviction.
- **QuadGate + PVQ Bridge:** QuadGate v0.1.2 already ships `ast_gists.py` (Tree-sitter across 6 languages, normalized BLAKE2b function hashes, single-counted yields), SQLite `FTS5` (`<4 ms`), Git co-change edges, and Turn-1 `[QUADGATE_CONTEXT_HINTS]` tail pinning (`85.8%–93.2%` Turns `2..N` KV hits). Upgrading to full Pillar 3 requires only adding a `bi_temporal_facts` table with provenance/TTL columns, 3-tier Full/Compact/Skeleton packing, and tail-appended delta capsules.

---

### 2.4 Pillar 4 — Continuous Micro-Distillation (Local Weight Evolution)

- **Replaces:** Recurring cloud System-One fees (`~$0.0004/decision`, `70–500 ms`), static calibration profiles (`sample_count=6`), and frozen routing priors (`1,007` receipts).
- **Core Mechanism:** Admits **only** deterministic-oracle-verified or human-confirmed traces (`fallback_fired=False`) into a surprise-weighted stratified replay buffer (`5–10%` historical retention) → asynchronously trains CPU LightGBM GBDTs (`1–5 ms`), INT8 ONNX cross-encoders (`<= 32` pre-filtered candidates, `2–5 ms/pair` batched), or AC-idle `1B–4B` NF4 QLoRA + O-LoRA adapters (`<= 60%` free VRAM) → calibrates with Temperature Scaling / PAVA Isotonic → verifies in **shadow mode (`>= 200` samples, `ECE <= 0.05` / `<= 0.04` PVQ target)** before atomic `model_sha256 + dataset_sha256` canary swap.
- **QuadGate + PVQ Bridge:** Drops behind `ClassifierDriver` and `CalibrationEngine`, consuming `.quadgate/logs/grey_zone.jsonl` (`0.60 <= score <= 0.84`) and Gate-4 receipts to continuously upgrade `LocalOnnxDriver`, `LayaaDriver`, and Gate-3 ECC estimators while remaining strictly subordinated to **Axiom 1** (`P(Accept | Oracle Fails) === 0`).

---

## 3. Unified Option PVQ Fusion Architecture `[CONCEPT: ARCHITECTURE]`

Combining **QuadGate + PVQ-Stack (`feat/pvq-stack@edc42a4`)** with the 4 pillars creates a 5-stage **Proof-Carrying Self-Compiling Runtime**:

```mermaid
flowchart TD
    IN["Task / Code Change"] --> P3["1. Pillar 3 + PVQ Pass-0: BLAKE2b AST/Yield & SQLite Graph (<3 ms)"]
    P3 -->|"Cosmetic edit (unchanged fn_ast_hash & yields)"| SKIP["Clean Skip ($0.00, <1 ms warm)"]
    P3 -->|"Changed AST or Graph Query"| P4["2. Pillar 4 + PVQ Triage: Local Distilled Router (5 heads, ECE<=0.04, <6 ms)"]
    P4 -->|"Recurring Pareto Pattern (Type-1)"| P1["3. Pillar 1 + PVQ Lock: Proof-Carrying Playbook ($0.00, <10 ms)"]
    P4 -->|"Novel / Discovery Mode (Type-3)"| DISC["Discovery Mode (QuadGate KV-Pinned + Pillar 3 Slice)"]
    DISC -->|"Slow >50ms & yields==0"| P2["4. Pillar 2 (Safe): Yield-0 Read-Only Prefetch"]
    P1 -->|"Contract / Triad Violation"| HEAL["1-Strike ECC Healer (No Lock Relaxation) -> Discovery & Recompile"]
    P1 -->|"Pass Sync Tier-1 (<500ms)"| T2["5. Async Tier-2 Daemon (TLC/Quint/Kani/Lean4) + 3-Line SPEC_AUDIT.md"]
```

### 6 Emergent Capabilities Unlocked Only by Fusing PVQ + Option B
1. **Proof-Carrying Compiled Playbooks:** Type-1 scripts inherit `.formal/invariants.lock` SHA-256 tamper protection and Triad verification.
2. **Cosmetic-Refactor Immunity:** Comments, formatting, docstrings, and sibling edits never invalidate working compiled playbooks (`0.286 ms` warm BLAKE2b skip).
3. **Blind Extractor vs. Adversarial Breaker Compiler Loop:** `pvq-spec-extractor` (`WRITE: specs/**`) and `pvq-adversarial-breaker` (`WRITE: tests/.repro/**`) prevent a compiler from grading its own work.
4. **Zero-Stall Two-Tier Proofs:** Playbooks run in `<10 ms`, Sync Tier-1 checks in `<500 ms`, while `TLC`/`Quint`/`Kani`/`Lean 4` run asynchronously in `pvq_receipts.db`.
5. **Mechanical Yield-Gated Speculation:** `yields == 0` AST proof decides safety before Pillar 2 ever speculates.
6. **Air-Gapped Private Self-Improvement:** Compiled code + local `sklearn`/ONNX weights + local SQLite graph + offline solvers run with zero cloud egress.

---

## 4. Cross-System Conceptual Comparisons & Radar Profiles

### 4.1 6-Axis Capability Radar Scores (`0–100` Scale from `research/*.json`)

| System / Pillar | Cost Efficiency | Speed | Determinism | Novelty Handling | Security & Auditability | Eng. Simplicity |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Standard LLM Agent** | `18` | `25` | `30` | `95` | `42` | `95` |
| **QuadGate v0.1.2** | `78` | `65` | `84` | `92` | `96` | `72` |
| **Jev / System One Harness** | `88` | `85` | `74` | `22` | `48` | `65` |
| **Whole Self-Compiling System** | `98` | `96` | `95` | `90` | `90` | `20` |
| *Pillar 1 (Standalone)* | `94` | `92` | `96` | `38` | `88` | `32` |
| *Pillar 2 (Standalone)* | `42` | `88` | `65` | `82` | `58` | `35` |
| *Pillar 3 (Standalone)* | `82` | `84` | `86` | `88` | `85` | `42` |
| *Pillar 4 (Standalone)* | `94` | `93` | `74` | `62` | `86` | `42` |

### 4.2 Pillar-by-Pillar Synthesis vs. Jev Harness, QuadGate, and Whole System

- **Pillar 1:** Beats Jev on mature cost (`$0` vs `~$0.0004/dec`), latency (`<50 ms` vs `70–500 ms`), arithmetic/date exactness, and auditability; partners sequentially with QuadGate (QuadGate governs Type-3 discovery, Pillar 1 retires repeats).
- **Pillar 2:** Orthogonal to Jev (`jev-ultrafast` predicts targets in 1 cloud call; Pillar 2 pre-executes safe tools behind decode); directly cures QuadGate Set 2's `0.56x` hook latency while relying on QuadGate Stage-2A for safety.
- **Pillar 3:** Replaces `fast-jev-compaction`'s linear-log truncation and `32k` cap with `<4 ms` surgical slices; directly evolves QuadGate Pass-0 (`ast_gists.py` + `FTS5` + Turn-1 pinning) into a transcript-abolishing shared state bus.
- **Pillar 4:** Replaces Jev cloud calls (`70–500 ms`) with `<15 ms`, `$0` local weights after `~200–500` verified traces; turns QuadGate's static `sample_count=6` calibration and `1,007`-receipt priors into a shadow-gated self-improving cortex.

*Next:* [`04_PROJECTIONS_AND_ROI_MODELS.md`](./04_PROJECTIONS_AND_ROI_MODELS.md) | [`HANDOFF_INDEX.md`](./HANDOFF_INDEX.md)
