# PVQ-Stack: Complete Technical Specification, Architecture & Handoff Guide

**Version:** `quadgate==0.1.2` (`feat/pvq-stack`, commit `edc42a4`)  
**Scope:** Issues `001`–`009` implemented and verified; Issue `010` (end-to-end `S1`–`S10` HITL benchmark & calibration audit) pending release sign-off.  
**Audience:** Downstream project teams and autonomous coding agents integrating, extending, or building on top of PVQ-Stack.

---

## 1. Executive Overview & Motivation ("What PVQ-Stack Is")

**PVQ-Stack** is a native formal verification suite deeply fused into **QuadGate** (`quadgate` 4-gate discriminative control plane) and the Antigravity 2.0 workflow. It bridges the gap between fast, low-cost AI-assisted development and mathematically sound software assurance without blocking developer iteration behind multi-second JVM cold starts or expensive Frontier LLM verification loops.

### 1.1 Lineage: Why P + V + Q?

PVQ-Stack fuses three complementary layers into one deterministic-dominated verification loop:

1. **P-Stack Discipline (Red-First Mutation & Human Auditability):**
   - Enforces **mandatory red-first concrete code mutation** during spec creation (`/pvq-create`): an agent must break the real implementation (e.g., drop a lock, remove an idempotency key, flip `<` to `<=`), observe a failing counterexample, and restore green before sealing any lockfile.
   - Replaces opaque formal specs with a bounded **3-line `SPEC_AUDIT.md` contract card** exposing proven invariants, unchecked external vendor SLAs, and out-of-scope boundaries in seconds.
2. **V-Stack Anti-Reward-Hacking & Triad Rigor:**
   - Pins approved formal invariants via **cryptographic SHA-256 digests** in `.formal/invariants.lock` so autonomous agents cannot weaken predicates or inject tautologies (`or True`, `\/ TRUE`, `|| true`) to force a green check.
   - Replaces single-rule safety checks with a **mandatory Triad** (**Safety** + **Non-Vacuity Reachability Canary** + **Weak-Fairness Liveness**) plus runtime trace replay against `TLC`.
3. **QuadGate & Gemini Decision 1 (`Q`):**
   - **Pass-0 Tree-sitter AST & Yield-Boundary Index:** Replaces fragile file-level commit SHAs and line anchors with normalized per-function BLAKE2b AST hashes (invariant to comments, whitespace, docstrings, and sibling edits) and single-counted concurrency/I/O yield extraction.
   - **Asymmetric Discriminative Acceleration:** Uses `gemini-decision-1` multi-type heads (`noul`, `choice`, `score`) and calibrated local fallback drivers (`ECE <= 0.04`) for risk triage, solver selection, anti-gaming screening, and counterexample root-cause diagnosis—strictly subordinated to deterministic solvers.
   - **ECC & 1-Strike Circuit Breaker:** Drafts specs cheap-first (`K=3` on Floor/Mid) and enforces a strict 1-strike healing loop without ever relaxing locked invariants.

### 1.2 Defects Closed vs. Prior Approaches

| Failure Mode | Unit Tests | Vanilla P-Stack | Vanilla V-Stack | **PVQ-Stack (Fused)** |
| :--- | :---: | :---: | :---: | :--- |
| **Vacuous Safety Passes** (guard typo deadlocks all transitions) | Misses | Vulnerable | Caught if liveness added | **Blocked** by mandatory Non-Vacuity Canary + Weak-Fairness Liveness |
| **Stuck Non-Terminal States** (`PENDING` trap) | Misses | Misses | Partial | **Caught** by Weak-Fairness Liveness (`can_reach_terminal` check) |
| **Collapsed Atomicity / TOCTOU Races** (`await get()` + `await set()` modeled as 1 atomic step) | Misses | Vulnerable | Vulnerable without runtime traces | **Blocked deterministically** at Stage-2B (`k` yields require `>= k + 1` model transitions) |
| **Agent Reward-Hacking** (weakening invariants to pass) | N/A | Vulnerable | Blocked via `.vstack/invariants.lock` | **Blocked in `< 1 ms`** at Stage-2A (`.formal/invariants.lock` + tautology sieve) |
| **Self-Grading Confirmation Bias** (author grades own spec) | Vulnerable | Vulnerable | Partial | **Isolated** via Blind Swarm (`pvq-spec-extractor` vs `pvq-adversarial-breaker`) |
| **Cosmetic Refactor Churn** (comment/docstring/sibling edit) | Passes | Expensive LLM re-run | Line-anchor churn | **`< 3 ms` `$0.00` clean skip** via per-function normalized BLAKE2b AST hash |
| **IDE Hook Latency** (`tla2tools.jar` JVM spin-up) | Fast | `800–2,500 ms` stall | `800–2,500 ms` stall | **Two-Tier Split:** Sync Tier-1 `< 500 ms`; Async Tier-2 daemon queue (`2–60 s`) |
| **External Vendor SLA Blind Spots** (gateway idempotency TTL) | Misses | Misses | Buried in `.tla` | **Surfaced explicitly** in Line 2 of `SPEC_AUDIT.md` |

### 1.3 Verified 10-Scenario Benchmark Baseline (`docs/PVQ_STACK_SPEC.md`)

Executed across 10 PR scenarios (`S1` double-charge, `S2` vacuous typo, `S3` collapsed-atomicity TOCTOU, `S4` stuck `PENDING`, `S5` invariant lock tamper, `S6` double-click API storm, `S7` lease split-brain, `S8` cosmetic refactor, `S9` `<=` vs `<` off-by-one, `S10` external vendor SLA boundary) with 10 blind `gemini-decision-1` calls (`479.0 ms` avg latency):

| Benchmark Dimension | Unit Tests | Vanilla P-Stack | Vanilla V-Stack | **PVQ-Stack (Fused)** |
| :--- | :---: | :---: | :---: | :---: |
| **Real Code/Model Bugs Caught (`S1`–`S7`, `S9`)** | `0 / 8` | `3 / 8` | `7 / 8` | **`8 / 8`** |
| **Cosmetic Refactor Precision (`S8`)** | `PASS` | `WASTED_RERUN` | `RERUN_NEEDED` | **`CLEAN_SKIP` (`< 3 ms`)** |
| **External Vendor SLA Limit (`S10`)** | `MISS` | `MISS` | `MISS` | **`SPEC_SURFACED` (`SPEC_AUDIT.md`)** |

> **Empirical Proof of Axiom 1:** When inline hint comments were stripped from PR snippets, blind `gemini-decision-1` under-scored `S2` (`defect_p = 0.159`) and `S9` (`defect_p = 0.310`). PVQ-Stack still caught `8/8` defects because **Deterministic Domination** requires Triad verification whenever a function's AST hash or yield count changes.

---

## 2. Ironclad Soundness Contract (The 6 Non-Negotiable Axioms)

Downstream projects building on PVQ-Stack **must preserve all six axioms**:

### Axiom 1 — Deterministic Domination Axiom
$$P(\text{Accept} \mid \text{Deterministic Oracle Fails}) \equiv 0$$
Enforced unconditionally in `quadgate/contracts.py` (`deterministic_domination_allows(oracle_passed, classifier_accept_prob, min_accept_prob)`), `quadgate/kernel/gates.py` (Gate 4), and `quadgate/pvq/property_shims.py` (`evaluate_property_verdict`). No Decision 1 probability, `score`, or `confidence` may ever override or soften a failing compiler, linter, SHA-256 lock check, AST yield-boundary check, SMT solver, property shim, or model checker.

### Axiom 2 — Asymmetric Rejection Sieve
Probabilistic classifiers (`Decision1Driver`, local ONNX, or `ZeroDepDriver`) may **prioritize** blast radius, **route** to an optimal solver backend, **veto** obvious slop/anti-gaming, and **classify** counterexamples. They **never certify** code correctness and **never skip** formal verification when a verified function's normalized AST hash or yield count has changed (`PvqTriageEngine._triage_changed_ast` enforces `must_verify=True`).

### Axiom 3 — Stage-2A Cryptographic Invariant Lock (`.formal/invariants.lock`)
Canonical whitespace- and comment-normalized safety invariants, reachability canaries, and liveness predicates are hashed with **SHA-256** and persisted in `<workspace_root>/.formal/invariants.lock`.
- Executed in `< 1 ms` (mtime-cached via `_LOCK_CACHE`) in Gate 2 (`PreToolUse` / `evaluate_gate2_firewall`) and `quadgate_verify_mutation` / `pvq_check_invariants`.
- Any direct agent edit to `.formal/invariants.lock`, modification/removal of a locked invariant, or tautological weakening (`or True`, `True or`, `\/ TRUE`, `TRUE \/`, `|| true`, `or 1 == 1`, `\/ 1 = 1`, `|| 1 === 1`, `=> TRUE`) returns `VerdictAction.BLOCK` with `ViolationReceipt(rule_id="INV_FORMAL_LOCK_TAMPER", stage="deterministic_2a")` unless explicit human `[bypass-gates]` approval is confirmed.

### Axiom 4 — Stage-2B Mechanical AST Yield-Boundary Enforcement
Tree-sitter counts concrete concurrency and external I/O yield boundaries ($k$) per function (`extract_function_ast_and_yields` in `quadgate/index/ast_gists.py`) across **Python, TypeScript, TSX, JavaScript, Rust, and Go**:
- Single-counted `await` expressions (nested `call` nodes inside an `await` are **not** double-counted, so `await db.write_state(...)` counts as `1` yield, not `2` or `3`).
- Explicit locks, transactions, and external network/database I/O calls.
- Any formal specification covering a function with $k > 0$ concrete yield boundaries must declare **$\ge k + 1$ non-Init, non-atomic model transitions** (`check_atomicity_yield_parity`), **unless** backed by a verified atomic database guard (`UNIQUE`, `ON CONFLICT`, `FOR UPDATE`, `FOR NO KEY UPDATE`, `LOCK IN SHARE MODE`, `with_for_update(`, `select_for_update(`, `ISOLATION LEVEL SERIALIZABLE`, `pg_advisory_xact_lock`, `BEGIN IMMEDIATE|EXCLUSIVE`, `UniqueConstraint(`, `@atomic_db_guard`, `@verified_atomic_db`, or `atomic_db_guard: true`).
- Collapsed models (`transitions < k + 1`) are blocked deterministically with `ViolationReceipt(rule_id="INV_ATOMICITY_COLLAPSED", stage="deterministic_2a")`.

### Axiom 5 — Mandatory Triad Specification Structure
Every formal model (`TriadSpec` validated by `validate_triad_spec`) must declare and pass all three properties together:
1. **Safety Invariants (`safety_invariants`):** Bad states are unreachable across all explored states (e.g., `charges <= 1`, `balance >= 0`).
2. **Non-Vacuity Reachability Canary (`canary_predicates`):** Proves healthy completion/progress states are actually reachable (either a negated predicate like `NOT Completed` that must be falsified at a reachable state, or a positive witness predicate like `status == 'COMPLETED'` reachable from `s0`; also fails if actions exist but `0` transitions fire).
3. **Weak-Fairness Liveness (`liveness_predicates`):** Backward BFS from terminal states (`can_reach_terminal`) proves **every** reachable state can reach a valid terminal/liveness-satisfying state (no silent `STUCK_PENDING` traps or dead-end sinks).

### Axiom 6 — Two-Tier Solver Split & Air-Gap Offline Fallback
- **Sync Tier-1 (`< 500 ms` Gate 4 interactive budget):**
  - `z3` (`Z3SolverAdapter`: boundary sweeping `{T-1, T, T+1}` on `<=` vs `<`, arithmetic/quota constraints + Triad BFS; uses native `z3` if installed or built-in `python_smt_fallback`).
  - `fizzbee` (`FizzBeeSolverAdapter`: bounded concurrent state-space BFS up to `10,000` states via `run_triad_bfs` / native `fizzbee`).
  - `fast_check` (`FastCheckSchedulerRunner`: real TypeScript/JavaScript async promise interleaving with `fc.scheduler()`-compatible embedded Node runner + ddmin shrinking + deterministic seed replay).
  - `hypothesis` (`HypothesisStatefulRunner`: Python `RuleBasedStateMachine` or built-in `StatefulMachine` decorator runner with ddmin shrinking + deterministic seed replay).
  - Emits `VerificationStatus.PROVISIONAL_PASS` or immediate `VerificationStatus.FAILED` halt.
- **Async Tier-2 (`2 s – 60 s` persistent daemon queue on `127.0.0.1:8787`):**
  - `tlc` (`TlcAdapter`: `tlc` / `tla2tools.jar` + `validate_runtime_trace` JSON trace replay against `.tla` models).
  - `quint` (`QuintAdapter`: `quint` / `apalache-mc`).
  - `kani` (`KaniAdapter`: `cargo-kani` / `kani` bounded model checking for Rust).
  - `lean4` (`Lean4Adapter`: `lean` / `lake` theorem verification).
  - Persists sealed receipts in WAL-mode SQLite (`pvq_receipts.db`) or marks `branch_dirty=True` and emits `Tier2FailureAlert` out-of-band.
- **Air-Gap / Offline CPU Fallback (`cloud_egress_allowed=False` or missing `DECISION1_API_KEY`):**
  - Disables cloud calls and wide sweeps; collapses PVQ triage to **4 composite heads** (`risk_tier`, `anti_gaming_veto`, `drift_class`, `clause_coverage`) across top $N \le 16$ blast-radius-ranked candidates within a `< 350 ms` local CPU budget (`ZeroDepDriver` / `OnnxLocalDriver`).

---

## 3. System Architecture & 5-Stage Fused Pipeline

```mermaid
flowchart TD
    S0["Stage 0: Pass-0 AST Hash & Yield Indexer + Decision 1 Triage"]
    SKIP["Clean Skip (< 3 ms, $0.00): Hash & Yield Unchanged"]
    S1["Stage 1: Blind Swarm Synthesis (K=3 Floor/Mid) & Red-First Breaker"]
    S2["Stage 2: Gate 2 Firewall (Stage-2A SHA-256 Lock & Stage-2B >= k+1 Yields)"]
    BLK2["Deterministic BLOCK (< 1 ms): INV_FORMAL_LOCK_TAMPER / INV_ATOMICITY_COLLAPSED"]
    S3A["Stage 3A: Gate 4 Sync Tier-1 (< 500 ms): Z3 / FizzBee / fast-check / Hypothesis"]
    HEAL["1-Strike ECC Counterexample Healing (Max 1 Floor Retry; No Lock Relaxation)"]
    S3B["Stage 3B: Async Tier-2 Daemon Queue (127.0.0.1:8787): TLC / Quint / Kani / Lean4"]
    ALERT["Dirty Branch Flag + Tier2FailureAlert (Out-of-Band Counterexample)"]
    S4["Stage 4: O(V+E) Mermaid Statechart (< 0.1 ms) & 3-Line SPEC_AUDIT.md"]

    S0 -->|"Unchanged fn_ast_hash & yields"| SKIP
    S0 -->|"Changed AST -> must_verify=True"| S1
    S1 -->|"Draft TriadSpec + Red-First Proof"| S2
    S2 -->|"Lock Tamper or Collapsed Yields"| BLK2
    S2 -->|"Pass Stage-2A & Stage-2B"| S3A
    S3A -->|"Triad/Property Fail (Deterministic Domination)"| HEAL
    HEAL -->|"SYNTAX/VACUOUS strike 0 -> 1 Floor Retry"| S3A
    HEAL -->|"Counterexample Visual"| S4
    S3A -->|"PROVISIONAL_PASS -> Enqueue Deep Proof"| S3B
    S3A -->|"Emit Contract Card"| S4
    S3B -->|"SEALED Receipt in pvq_receipts.db"| S4
    S3B -->|"Counterexample Found"| ALERT
    ALERT --> S4
```

### 3.1 Stage-by-Stage Execution Flow

1. **Stage 0 — Pass-0 Function AST/Yield Index & Risk Triage (`ast_gists.py`, `triage.py`):**
   - `extract_function_ast_and_yields(language, data)` parses Python, TS/TSX, JS, Rust, or Go via Tree-sitter (with deterministic regex/AST fallback if Tree-sitter is unavailable for a target), strips comments, formatting whitespace, and block docstrings, and computes a per-function normalized **BLAKE2b** digest plus single-counted `yield_boundary_count` and `yield_sites`.
   - `PvqTriageEngine.triage()` compares `old_gist` vs `new_gist` via `diff_function_hashes()`. If zero target functions changed hash or yield count, it short-circuits in **`< 3 ms` at `$0.00`** (`skipped=True, must_verify=False`).
   - Otherwise, it invokes the active `ClassifierDriver` with the 5 PVQ triage heads (`build_pvq_triage_heads()`):
     - `risk_tier` (`QuestionType.SCORE`, 0–3 ordinal criteria)
     - `anti_gaming_veto` (`QuestionType.NOUL`, threshold `0.70`)
     - `drift_class` (`QuestionType.CHOICE`: `cosmetic`, `local_refactor`, `semantic_change`, `invariant_breaking`)
     - `clause_coverage` (`QuestionType.NOUL`)
     - `solver_route` (`QuestionType.CHOICE` across all 8 `SolverBackend` targets)
   - Grey-zone scores (`0.60 <= score <= 0.84`) are appended to `.quadgate/logs/grey_zone.jsonl` for incremental isotonic/temperature calibration (`ECE <= 0.04`).

2. **Stage 1 — Blind Swarm Spec Synthesis & Red-First Mutation (`healing_loop.py`, `playbooks/pvq_swarm_extractor_breaker.md`):**
   - `SpecSynthesisGovernor.synthesize_and_screen()` drafts up to $K=3$ Triad candidates on `ModelTier.FLOOR` (or `MID`), screens each deterministically with `parse_triad_spec`, `validate_triad_spec`, and `run_triad_bfs` (non-vacuity canary check), scores survivors with Decision 1 `SCORE` fidelity (`_FIDELITY_CRITERIA`), and triggers 1-strike ECC promotion to `ModelTier.FRONTIER` if all $K$ drafts fail.
   - In Swarm mode, `pvq-spec-extractor` (`WRITE: specs/**`) and `pvq-adversarial-breaker` (`WRITE: tests/.repro/**`) run under strict disjoint write cages with zero reasoning leakage so the spec author never grades its own invariants.

3. **Stage 2 — Gate 2 Mechanical Locks & Atomicity Sieve (`locks.py`, `gates.py`):**
   - **Stage-2A:** `verify_invariants_lock()` blocks direct edits to `.formal/invariants.lock`, tautological weakening, or SHA-256 mismatch on any locked invariant (`INV_FORMAL_LOCK_TAMPER`).
   - **Stage-2B:** `check_atomicity_yield_parity()` compares AST `yield_boundary_count` ($k$) against `extract_model_transition_count()` ($T$). If $k > 0$ and $T < k + 1$ without `has_verified_atomic_db_guard()`, blocks with `INV_ATOMICITY_COLLAPSED`.

4. **Stage 3 — Tiered Gate 4 Execution & 1-Strike ECC Healing (`solvers.py`, `property_shims.py`, `tier2_queue.py`, `healing_loop.py`):**
   - **Sync Tier-1 (`< 500 ms`):** Gate 4 (`evaluate_gate4_stop`) runs `SyncTier1Runner`, `FastCheckSchedulerRunner`, and/or `HypothesisStatefulRunner`, plus `validate_spec_audit_card` if required. Any failure sets `deterministic_domination_allows(...) == False`.
   - **Counterexample Healing (`CounterexampleHealer`):** Classifies failures into 5 `CounterexampleRootCause` categories via Decision 1 `CHOICE` + deterministic heuristic fallback:
     - `SYNTAX_OR_TYPE_ERR` / `VACUOUS_DEADLOCK`: Allows **at most 1** bounded `FLOOR` retry (`action="retry_floor"`) on `strike_count == 0`; promotes to `FRONTIER` and escalates on `strike_count >= 1`.
     - `MODEL_FIDELITY_BUG`: Immediate `FRONTIER` promotion (`action="promote"`).
     - `STATE_EXPLOSION`: Immediate `FRONTIER` promotion + `offload_tier2=True` (`TLC` / `Quint`).
     - `REAL_CODE_BUG`: Immediate halt (`VerdictAction.BLOCK`, `rule_id="PVQ_REAL_CODE_BUG_HALT"`, `floor_retries_allowed=0`, `escalate_to_human=True`).
     - In **all** branches, `allow_lock_relaxation` is hardcoded `False`; if a proposed healing edit weakens `.formal/invariants.lock`, `decide_healing_action` immediately returns `VerdictAction.BLOCK`.
   - **Async Tier-2 (`2–60 s`):** Upon `PROVISIONAL_PASS`, Gate 4 enqueues deep verification jobs into `Tier2VerificationQueue` inside the persistent daemon (`127.0.0.1:8787`), which executes external solvers in isolated process groups (`CREATE_NEW_PROCESS_GROUP` + `taskkill /F /T` on Windows; `start_new_session=True` + `os.killpg` on POSIX), sealing receipts or marking `branch_dirty=1` and raising `Tier2FailureAlert`.

5. **Stage 4 — Symbolic Statecharts & 3-Line `SPEC_AUDIT.md` (`statechart.py`, `spec_audit.py`):**
   - `render_mermaid_statechart()` converts `TriadCheckResult.state_graph` or `counterexample_trace` into valid Mermaid `flowchart TD` or `stateDiagram-v2` in $O(V + E)$ time (`< 0.1 ms`, zero Chromium), highlighting `.breaks`, `DEADLOCK`, `CYCLE_TRAP`, `TERMINAL`, and BFS shortest counterexample edges.
   - `build_spec_audit_card()` + `upsert_spec_audit_md()` emit/update deterministic 3-line review cards in `SPEC_AUDIT.md`.

---

## 4. Repository Layout & Codebase Module Map

PVQ-Stack spans two cooperating repositories on disk:

1. **Specification, PRD & Issue Tracker Repo (`C:\Users\blagoslov333\F\QPVstack`):**
   - `issues/prd.md` — Authoritative Product Requirements Document (26 user stories, 6 architectural pillars).
   - `issues/done/001`–`009*.md` — Completed AFK implementation issue specs (`001` Decision 1 multi-type through `009` Antigravity plugin/MCP/Swarm).
   - `issues/010-pvq-e2e-benchmark-suite-and-calibration-audit.md` — Remaining HITL benchmark & calibration audit issue.
   - `INSTALL_AND_ACTIVATE_PVQ.md` — Installation, daemon startup, and Antigravity plugin refresh guide.
   - `skills/` — Project workflow skills (`write-a-prd`, `prd-to-issues`, `ralph`, `tdd`).

2. **Core Implementation Repo (`C:\Users\blagoslov333\F\quadgate`, branch `feat/pvq-stack`, commit `edc42a4`):**
   - Package metadata (`pyproject.toml`): `name = "quadgate"`, `version = "0.1.2"`, `requires-python = ">=3.11"`, license `Apache-2.0`, console scripts `quadgate = "quadgate.cli:main"` and `qg-shim = "quadgate.shim:main"`.
   - Core dependencies: `aiohttp>=3.9.0`, `pyyaml>=6.0.1`, `pydantic>=2.7.0`, `tree-sitter>=0.22.0` (optional `[local]`: `onnxruntime`, `tokenizers`, `numpy`).

### 4.1 Complete Module & Symbol Map

| Module (`quadgate/...`) | Key Public Symbols & Responsibilities |
| :--- | :--- |
| `contracts.py` | `QuestionType`, `SolverBackend`, `VerificationTier`, `VerificationStatus`, `CounterexampleRootCause`, `DriftClass`, `ClassifierHead`, `ClassifierRequest`, `ClassifierResponse`, `IndexedGist`, `TruthOracleSpec`, `TriadCheckResult`, `InvariantLockEntry`, `VerificationReceipt`, `SpecAuditCard`, `ViolationReceipt`, `GateEvent`, `GateVerdict`, `deterministic_domination_allows()` |
| `drivers/decision1.py` | `Decision1Driver` (`max_input_tokens=35_000`, `compact_mode=True`, `slot_bands`, `dynamic_bands`), `_compress_input_via_ast_gist()`, `_build_gemini_question()`, `_set_gemini_cooldown()` |
| `index/ast_gists.py` | `extract_function_ast_and_yields()`, `diff_function_hashes()`, `AstGistIndexer` (`compute_blast_radius()`, Tree-sitter Python/JS/TS/TSX/Rust/Go extractors) |
| `kernel/gates.py` | `GateEngine`, `TierModelConfig`, `evaluate_gate1_intake()`, `evaluate_gate2_firewall()` (calls `verify_invariants_lock` + `check_atomicity_yield_parity`), `compute_ecc()`, `evaluate_gate3_subagent()`, `evaluate_gate4_stop()` (Sync Tier-1 + property shims + `SPEC_AUDIT.md` check + Tier-2 enqueue + Deterministic Domination) |
| `kernel/daemon.py` | Persistent localhost HTTP daemon (`127.0.0.1:8787`) hosting `Tier2VerificationQueue` (`pvq_receipts.db`), `/v1/pvq/*` routes, and core `/v1/evaluate`, `/v1/health`, `/v1/stats`, `/v1/shutdown` |
| `adapters/mcp_bridge.py` | `McpBridgeAdapter` (`quadgate mcp`) exposing `pvq_solve`, `pvq_check_invariants`, `pvq_triage_trace`, `quadgate_context_sieve`, `quadgate_verify_mutation`, `quadgate_audit_completion` with daemon proxy + local in-memory fallback |
| `adapters/antigravity_plugin.py` | `write_plugin_bundle()`, `install_global_plugin()`, bundled `/pvq-create`, `/pvq-verify`, `/pvq-maintain`, `/pvq-statechart` skills, `playbooks/pvq_swarm_extractor_breaker.md`, and Gate 2/4 hook scripts |
| `pvq/__init__.py` | Lazy-loaded unified export surface (`_LAZY_EXPORTS`) re-exporting all `quadgate.pvq.*` APIs and PVQ contracts |
| `pvq/locks.py` | `LOCK_REL_PATH`, `canonicalize_invariant_text()`, `compute_invariant_sha256()`, `extract_spec_invariants()`, `load_invariants_lock()`, `write_invariants_lock()`, `refresh_invariants_lock()`, `verify_invariants_lock()`, `extract_model_transition_count()`, `has_verified_atomic_db_guard()`, `check_atomicity_yield_parity()` |
| `pvq/triad.py` | `TriadSpec`, `TriadAction`, `TriadExpressionError`, `normalize_triad_formula()`, `eval_triad_expr()`, `parse_triad_spec()`, `validate_triad_spec()`, `run_triad_bfs()` |
| `pvq/solvers.py` | `Z3SolverAdapter`, `FizzBeeSolverAdapter`, `SyncTier1Runner`, `check_prereqs()` |
| `pvq/property_shims.py` | `SYNC_GATE4_BUDGET_MS` (`500.0`), `FastCheckSchedulerRunner`, `HypothesisStatefulRunner`, `StatefulMachine`, `@stateful_initialize`, `@stateful_rule`, `@stateful_precondition`, `@stateful_invariant`, `PropertyRunResult`, `evaluate_property_verdict()`, `probe_property_runtimes()` |
| `pvq/tier2_adapters.py` | `Tier2JobSpec`, `Tier2AdapterResult`, `AsyncCommandRunner`, `SubprocessCommandRunner`, `TlcAdapter` (`check()`, `validate_runtime_trace()`), `QuintAdapter`, `KaniAdapter`, `Lean4Adapter`, `check_tier2_prereqs()`, `run_tier2_job()` |
| `pvq/tier2_queue.py` | `VerificationReceiptStore` (WAL SQLite), `StoredVerificationReceipt`, `Tier2FailureAlert`, `Tier2JobStatus`, `Tier2VerificationQueue` |
| `pvq/triage.py` | `PvqTriageEngine`, `TriageDecision`, `build_pvq_triage_heads()`, `build_risk_tier_head()`, `build_anti_gaming_veto_head()`, `build_drift_class_head()`, `build_clause_coverage_head()`, `build_solver_router_head()` |
| `pvq/healing_loop.py` | `SpecSynthesisGovernor`, `SpecCandidateResult`, `SpecSynthesisOutcome`, `CounterexampleHealer`, `HealingDecision` |
| `pvq/spec_audit.py` | `build_spec_audit_card()`, `render_spec_audit_markdown()`, `validate_spec_audit_card()`, `upsert_spec_audit_md()` |
| `pvq/statechart.py` | `render_mermaid_statechart()`, `shortest_counterexample_path()`, `validate_mermaid_syntax()` |

---

## 5. Canonical Data Contracts, File Formats & Wire Schemas

All Pydantic contracts in `quadgate/contracts.py` and `quadgate/pvq/*` set `ConfigDict(extra="forbid")` — unexpected fields fail validation immediately.

### 5.1 Core Enums (`quadgate/contracts.py`)

- `QuestionType`: `"noul"`, `"choice"`, `"score"`
- `SolverBackend`: `"z3"`, `"fizzbee"`, `"fast_check"`, `"hypothesis"`, `"tlc"`, `"quint"`, `"kani"`, `"lean4"`, `"python_bfs"`
- `VerificationTier`: `"sync_tier1"`, `"async_tier2"`
- `VerificationStatus`: `"queued"`, `"provisional_pass"`, `"sealed"`, `"failed"`, `"error"`
- `CounterexampleRootCause`: `"SYNTAX_OR_TYPE_ERR"`, `"MODEL_FIDELITY_BUG"`, `"REAL_CODE_BUG"`, `"VACUOUS_DEADLOCK"`, `"STATE_EXPLOSION"`
- `DriftClass`: `"cosmetic"`, `"local_refactor"`, `"semantic_change"`, `"invariant_breaking"`

### 5.2 `TriadSpec` Schema & Safe Expression Evaluator (`quadgate/pvq/triad.py`)

`parse_triad_spec()` accepts JSON objects, YAML documents, `.fizz`-style specs (`Init:`, `action Name:`, `[always eventually | canary] assertion Name:`), or Python `dict` / `TriadSpec` instances.

**Safe AST Evaluator Guarantees (`eval_triad_expr`):**
- Never calls Python `eval()` or `exec()`. Parses via `ast.parse(..., mode="eval")` and walks an explicit AST node whitelist.
- Normalizes TLA+/JS/SQL operators outside quoted string literals (`/\` -> `and`, `\/` -> `or`, `&&` -> `and`, `||` -> `or`, `===` -> `==`, `!==` -> `!=`, `LHS => RHS` / `LHS ~> RHS` / `LHS -> RHS` -> `(not (LHS)) or (RHS)`, `true`/`false`/`null`/`nil` -> `True`/`False`/`None`).
- Whitelisted callables only (`abs`, `all`, `any`, `bool`, `dict`, `float`, `int`, `len`, `list`, `max`, `min`, `range` capped at `1000`, `round`, `set`, `sorted`, `str`, `sum`, `tuple`) plus safe collection/string methods (`get`, `keys`, `values`, `items`, `count`, `index`, `issubset`, `issuperset`, `union`, `intersection`, `difference`, `lower`, `upper`, `strip`, `startswith`, `endswith`). Rejects private/dunder attributes (`_*`), keyword/starred call args, and exponents `> 64`.

**Example `TriadSpec` JSON (`specs/payment_charge.json`):**

```json
{
  "spec_id": "payment_charge",
  "fn_name": "charge_order",
  "yield_boundary_count": 1,
  "initial_state": {
    "status": "PENDING",
    "charges": 0,
    "balance": 100
  },
  "constants": {
    "PRICE": 40
  },
  "variable_bounds": {
    "balance": [0, 100],
    "charges": [0, 2]
  },
  "actions": [
    {
      "name": "acquire_intent",
      "guard": "status == 'PENDING' and balance >= PRICE",
      "updates": {
        "status": "'RESERVING'"
      }
    },
    {
      "name": "commit_charge",
      "guard": "status == 'RESERVING'",
      "updates": {
        "charges": "charges + 1",
        "balance": "balance - PRICE",
        "status": "'COMPLETED'"
      }
    }
  ],
  "safety_invariants": [
    "charges <= 1 and balance >= 0"
  ],
  "canary_predicates": [
    "NOT (status == 'COMPLETED')"
  ],
  "liveness_predicates": [
    "status == 'COMPLETED'"
  ],
  "assumed_preconditions": [
    "Payment gateway idempotency key TTL >= 24h"
  ],
  "out_of_scope": [
    "Multi-currency FX settlement and webhook signature rotation"
  ]
}
```

> Notice `yield_boundary_count: 1` requires `len(actions) >= 2` (`acquire_intent` + `commit_charge`), satisfying `>= k + 1` non-atomic transitions.

### 5.3 `.formal/invariants.lock` Format (`quadgate/pvq/locks.py`)

Stored at `<workspace_root>/.formal/invariants.lock` in JSON v1 format:

```json
{
  "version": 1,
  "entries": [
    {
      "spec_path": "specs/payment_charge.json",
      "invariant_id": "SAFETY_1",
      "kind": "safety",
      "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
      "canonical_text": "charges <= 1 and balance >= 0",
      "updated_at_iso": "2026-11-25T19:00:00+00:00"
    }
  ]
}
```

`extract_spec_invariants()` extracts and canonicalizes invariants across **JSON**, **YAML** (`safety:`, `canary:`, `liveness:`), **FizzBee** (`[always eventually | canary] assertion Name:`), **TLA+** (`THEOREM`, `PROPERTY`, `INVARIANT`, `<Name> == ...`), and **Python** (`def inv_*(...):`, `INV_* = ...`).

### 5.4 `SPEC_AUDIT.md` 3-Line Contract Card (`quadgate/pvq/spec_audit.py`)

Each verified function gets one deterministic section with **exactly 3 numbered lines** (each capped at `500` characters). `validate_spec_audit_card()` rejects empty fields or placeholders (`TBD`, `TODO`, `N/A`, `NA`, `None`, `Nothing`, `Unknown`, `Unspecified`, `Placeholder`, `-`, `...`, `TBA`) and requires `fn_ast_hash=` plus `.formal/invariants.lock` status on Line 3:

```markdown
### `billing.charges::charge_order`
1. **Proven Law & Triad:** Single-charge & non-negative balance (Triad=PASS (safety=True, canary=True, liveness=True), status=provisional_pass, states_checked=3)
2. **Assumed Preconditions (Unchecked External SLAs):** Vendor SLAs: Payment gateway idempotency key TTL >= 24h
3. **Explicit Out-of-Scope & Receipt:** Multi-currency FX settlement | fn_ast_hash=9f8e7d6c5b4a3210 | lock=LOCKED (3 invariant(s) in .formal/invariants.lock, sha256:a1b2c3d4e5f6...) | solver=fizzbee | status=provisional_pass | receipt_sha256=4b825dc...
```

### 5.5 `pvq_receipts.db` SQLite Schema (`quadgate/pvq/tier2_queue.py`)

Opened in **WAL mode** (`PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA busy_timeout=5000;`) at `~/.quadgate/pvq_receipts.db` (or `$QUADGATE_HOME/pvq_receipts.db`):

```sql
CREATE TABLE IF NOT EXISTS verification_receipts (
    receipt_id TEXT PRIMARY KEY,
    workspace_hash TEXT NOT NULL,
    fn_name TEXT NOT NULL,
    fn_ast_hash TEXT NOT NULL,
    commit_sha TEXT NOT NULL DEFAULT '',
    solver TEXT NOT NULL,
    tier TEXT NOT NULL,
    status TEXT NOT NULL,
    receipt_sha256 TEXT NOT NULL DEFAULT '',
    branch_dirty INTEGER NOT NULL DEFAULT 0,
    counterexample_json TEXT NOT NULL DEFAULT '[]',
    triad_json TEXT,
    latency_ms REAL NOT NULL DEFAULT 0.0,
    seed INTEGER,
    error TEXT,
    created_at_iso TEXT NOT NULL,
    updated_at_iso TEXT NOT NULL,
    UNIQUE(workspace_hash, fn_name, fn_ast_hash, commit_sha, solver)
);
```

### 5.6 Gemini Decision 1 REST Schema (`quadgate/drivers/decision1.py`)

Live `v1beta/decisions` payloads enforce strict per-type `criteria` shapes:

| `QuestionType` | Request `criteria` Field | Live Response Fields |
| :--- | :--- | :--- |
| `noul` | Omitted (`None`) | `noul` (`0.01–0.99`), `confidence` |
| `choice` | `dict[str, str]` (`2`–`255` key->description entries) | `choice` (selected key), `probabilities` (`dict`), `confidence` |
| `score` | `list[str]` (`2`–`255` ordered level strings) | `score` (expected float), `probabilities`, `legend`, `confidence` |

> **Critical Schema Requirement:** `score.criteria` **must** be serialized as `list[str]`. Sending a JSON dict (`{"0": "..."}`) triggers `HTTP 400 invalid_request ("Expected string")`.  
> **TPM Guardrail:** When `compact_mode=True` (default), inputs exceeding `max_input_tokens=35_000` are automatically compressed via `_compress_input_via_ast_gist()` to protect Free-tier `50,000 TPM` limits.

---

## 6. Integration Reference (All 4 Consumption Interfaces)

### 6.1 Interface 1 — Python Library API

```python
import asyncio
from pathlib import Path
from quadgate.index.ast_gists import extract_function_ast_and_yields
from quadgate.pvq import (
    CounterexampleHealer,
    FastCheckSchedulerRunner,
    HypothesisStatefulRunner,
    PvqTriageEngine,
    StatefulMachine,
    SyncTier1Runner,
    build_spec_audit_card,
    check_atomicity_yield_parity,
    refresh_invariants_lock,
    render_mermaid_statechart,
    upsert_spec_audit_md,
    verify_invariants_lock,
)

# 1. Extract normalized BLAKE2b function hashes and single-counted yield boundaries
source = b"""
async def charge_order(db, order_id: str):
    row = await db.get_order(order_id)
    if row["status"] == "PENDING":
        await db.mark_paid(order_id)
"""
fn_hashes, yield_counts, yield_sites = extract_function_ast_and_yields("python", source)
# fn_hashes["charge_order"] -> stable across comments/whitespace/sibling edits
# yield_counts["charge_order"] == 2 (2 awaits, inner calls not double-counted)

# 2. Run Sync Tier-1 Triad verification (< 500 ms budget)
runner = SyncTier1Runner(budget_ms=500.0)
receipt = runner.run(
    "specs/payment_charge.json",  # or dict / TriadSpec / YAML / .fizz string
    workspace_root=".",
    fn_name="charge_order",
    fn_ast_hash=fn_hashes["charge_order"],
)
assert receipt.triad is not None and receipt.triad.all_passed

# 3. Seal & verify .formal/invariants.lock + AST atomicity parity
spec_text = Path("specs/payment_charge.json").read_text(encoding="utf-8")
refresh_invariants_lock(".", "specs/payment_charge.json", spec_text)
assert verify_invariants_lock(".", target_path="specs/payment_charge.json", proposed_text=spec_text) is None
assert check_atomicity_yield_parity(".", spec_path="specs/payment_charge.json", spec_text=spec_text, code_text=source.decode()) is None

# 4. Emit 3-line SPEC_AUDIT.md card + O(V+E) Mermaid statechart
card = build_spec_audit_card(
    receipt,
    module_name="billing.charges",
    workspace_root=".",
    spec_path="specs/payment_charge.json",
    proven_law="Single charge per order and non-negative balance",
    external_vendor_assumptions=["Payment gateway idempotency key TTL >= 24h"],
    out_of_scope="Multi-currency FX settlement",
)
upsert_spec_audit_md(".", card)
mermaid_diagram = render_mermaid_statechart(receipt.triad, diagram_type="flowchart")
```

**Code-Level Async Property Shims (`quadgate/pvq/property_shims.py`):**
- **TypeScript/JS Promises:** `FastCheckSchedulerRunner(timeout_ms=450.0, max_runs=16).run(target_path_or_js, seed=0)` runs an exported `property(scheduler)` / `default(scheduler)` async function under randomized task interleavings with ddmin shrinking and deterministic seed replay (`replay_command`).
- **Python Stateful Rules:** Subclass `StatefulMachine` (or Hypothesis `RuleBasedStateMachine`) with `@stateful_initialize()`, `@stateful_rule(...)`, `@stateful_precondition(...)`, `@stateful_invariant()`, and execute via `HypothesisStatefulRunner(timeout_ms=450.0, max_examples=60, max_steps=16).run(MyMachine, seed=0)`.

**Triage & 1-Strike Healing (`quadgate/pvq/triage.py`, `healing_loop.py`):**
- `await PvqTriageEngine(workspace_root=".").triage(old_function_hashes=..., new_function_hashes=...)` short-circuits unchanged hashes in `< 3 ms`.
- `await CounterexampleHealer().classify_counterexample(triad_result)` + `healer.decide_healing_action(cause, strike_count=0, ...)` routes `SYNTAX_OR_TYPE_ERR`/`VACUOUS_DEADLOCK` to at most 1 Floor retry, `STATE_EXPLOSION` to Tier-2 offload, and `REAL_CODE_BUG` to immediate halt.

---

### 6.2 Interface 2 — MCP Server Tools (`quadgate mcp`)

Start the stdio JSON-RPC server via `quadgate mcp`. Each PVQ tool proxies to the persistent localhost daemon (`http://127.0.0.1:8787`) when running and falls back cleanly to in-memory execution if the daemon is stopped.

| MCP Tool Name | Purpose | Key Input Parameters |
| :--- | :--- | :--- |
| `pvq_solve` | Execute Sync Tier-1 solvers (`z3`, `fizzbee`, `fast_check`, `hypothesis`) or Tier-2 trace replay / async daemon enqueue | `workspace_root`, `solver`, `tier` (`tier1`\|`tier2`), `enqueue` (`bool`), `spec`/`triad_spec`/`spec_text`/`spec_path`, `target`/`js_target`, `python_target`/`machine_class`, `fn_name`, `commit_sha`, `budget_ms`, `timeout_ms`, `max_runs`, `max_examples`, `max_steps`, `seed`, `trace_events`/`trace_path`, `code_path`, `fn_ast_hash` |
| `pvq_check_invariants` | Verify `.formal/invariants.lock` SHA-256 parity, AST yield-boundary atomicity, and `SPEC_AUDIT.md` validity | `workspace_root`, `target_path`/`spec_path`, `proposed_text`, `spec_text`, `diff_text`, `code_text`/`code_path`, `target_fn`, `yield_count`, `bypass_gates`, `spec_audit_card`/`spec_audit_markdown`/`check_spec_audit` |
| `pvq_triage_trace` | Classify counterexample root cause, compute 1-strike ECC healing decision, render Mermaid statechart, and run AST-drift triage | `workspace_root`, `triad_result`, `state_graph`, `counterexample_trace`, `spec_id`, `failure_reason`, `code_snippet`, `spec_text`, `spec_path`, `proposed_spec_text`, `violated_path`, `strike_count`, `diagram_type` (`flowchart`\|`stateDiagram-v2`), `cloud_egress_allowed`, `run_triage`, `old_function_hashes`, `new_function_hashes`, `old_yield_counts`, `new_yield_counts`, `query_text`, `diff_text` |
| `quadgate_context_sieve` | Gate 1 Pass-0 context retrieval, Tier-1 privacy air-gap, Turn-1 tail hints | `prompt_text` (required), `workspace_root`, `turn_index`, `session_id`, `candidates`, `compact_reset`, `metadata` |
| `quadgate_verify_mutation` | Gate 2 Stage-2A/2B pre-mutation firewall (locks, atomicity, file cages) + Gate 3 subagent tier routing | `tool_name`, `tool_args`, `diff_text`, `touched_files`, `workspace_root`, `prompt_text`, `assigned_file_cage`, `bypass_gates`, `subagent_model`, `current_tier`, `session_id`, `turn_index`, `strike_count` |
| `quadgate_audit_completion` | Gate 4 Stop audit combining PVQ Sync Tier-1, property shims, `SPEC_AUDIT.md`, Tier-2 enqueue, and clause completeness | `prompt_text`, `touched_files`, `diff_text`, `workspace_root`, `current_tier`, `strike_count`, `continuation_active`, `session_id` |

---

### 6.3 Interface 3 — Localhost Daemon HTTP API (`http://127.0.0.1:8787`)

All protected routes require `Authorization: Bearer <token>` (read from `QUADGATE_DAEMON_TOKEN` or `~/.quadgate/daemon.token`).

| Method & Route | Purpose |
| :--- | :--- |
| `GET /v1/pvq/verify-status` | Query parameters `workspace_root`, `workspace_hash`. Returns `status_summary`, stored `receipts`, `dirty_branches`, `alerts`, and `prereqs` (`tier1`, `property_runtimes`, `tier2`). |
| `POST /v1/pvq/enqueue` | Validates `Tier2JobSpec`, enqueues into `Tier2VerificationQueue` in `< 1 ms`, returns `{job_id, status: "queued", workspace_hash, receipt_id}`. |
| `POST /v1/pvq/solve` | Runs Sync Tier-1 (`Z3`/`FizzBee`/`fast_check`/`hypothesis`) or synchronous Tier-2 (`tlc`/`quint`/`kani`/`lean4`/trace replay). |
| `POST /v1/pvq/check-invariants` | Runs `verify_invariants_lock`, `check_atomicity_yield_parity`, and optional `validate_spec_audit_card`. |
| `POST /v1/pvq/triage-trace` | Runs `CounterexampleHealer`, `render_mermaid_statechart`, and optional `PvqTriageEngine` AST-drift triage. |
| `POST /v1/evaluate` | Evaluates any `GateEvent` (`intake`, `firewall`, `subagent_governor`, `stop_audit`). |
| `GET /v1/health`, `GET /v1/stats`, `POST /v1/shutdown` | Daemon health, telemetry counters, and clean shutdown (cancels Tier-2 worker tasks and terminates child process trees). |

**Environment Variables:** `QUADGATE_HOME` (default `~/.quadgate`), `QUADGATE_DAEMON_URL` / `QUADGATE_DAEMON_HOST` / `QUADGATE_DAEMON_PORT`, `QUADGATE_DAEMON_TOKEN`, `DECISION1_API_KEY`, `TLA2TOOLS_JAR`.

---

### 6.4 Interface 4 — CLI, Antigravity 2.0 Plugin & Blind Swarm Playbook

**CLI Commands (`quadgate`):**
- `quadgate init --harness <antigravity|claude-code|codex|mcp> [--workspace .] [--cartridge software_engineering] [--local] [--force]`
- `quadgate daemon start|stop|status|verify-status [--workspace <path>] [--json]`
- `quadgate doctor [--config quadgate.toml] [--json]`
- `quadgate mcp` (stdio MCP server)
- `quadgate calibrate --driver <id> --dataset benchmarks/calibration_gold.jsonl --method <temperature_scaling|isotonic>`
- `quadgate status`, `quadgate stats`, `quadgate bench --suite <suite> [--live]`

**Antigravity 2.0 Plugin (`python -m quadgate.adapters.antigravity_plugin --install-global`):**
- Installs `~/.gemini/config/plugins/quadgate/` with `hooks/antigravity_hook.py`, `rules/AGENTS.md` (proactive Gate 5 / PVQ-Stack triggers), `playbooks/pvq_swarm_extractor_breaker.md`, and four skills:
  - `/pvq-create`: Draft Triad spec -> mandatory red-first concrete code mutation -> restore green -> seal `.formal/invariants.lock` + `SPEC_AUDIT.md`.
  - `/pvq-verify`: Run `pvq_check_invariants` + `pvq_solve` + `quadgate daemon verify-status --json` + Deterministic Domination check.
  - `/pvq-maintain`: Triage AST hash drift (`< 3 ms` skip vs semantic re-verify), run `pvq_triage_trace`, 1-strike ECC healing without lock relaxation, `[bypass-gates]` contract updates.
  - `/pvq-statechart`: Render zero-Chromium $O(V + E)$ Mermaid statechart highlighting `.breaks` and shortest counterexample path.

**Blind Swarm Playbook (`pvq_swarm_extractor_breaker.md`):**
- **`pvq-spec-extractor`:** `WRITE: specs/**` | `FORBIDDEN: tests/.repro/**, <target_code_paths>, .formal/invariants.lock, main branch` -> produces Triad spec + passes `pvq_check_invariants` + `pvq_solve`.
- **`pvq-adversarial-breaker`:** `WRITE: tests/.repro/**` | `FORBIDDEN: specs/**, .formal/invariants.lock, main branch` -> receives **only** target code path and intended contract/interface (**never** extractor reasoning or proof assumptions), confirms red-first failure on mutated code and green on restored code -> `@verifier-fast` -> `@coordinator`.

---

## 7. Implementation & Adoption Guide for Downstream Projects

### 7.1 Setup & Verification Checklist

1. **Install `quadgate`** (editable from `C:\Users\blagoslov333\F\quadgate` on branch `feat/pvq-stack`, or via wheel/pip once merged):
   ```powershell
   pip install -e C:\Users\blagoslov333\F\quadgate
   # Optional native Sync Tier-1 packages (pure-Python fallbacks work out of the box):
   pip install z3-solver hypothesis
   # Optional Async Tier-2 toolchains: tla2tools.jar (with Java), quint, cargo-kani/kani, lean
   ```
2. **Start and verify the persistent daemon:**
   ```powershell
   quadgate daemon start
   quadgate daemon verify-status --json
   quadgate doctor --json
   ```
3. **Initialize your target repository & enable PVQ in your cartridge (`TruthOracleSpec`):**
   ```powershell
   quadgate init --harness antigravity --workspace path/to/your-repo
   ```
   In your domain cartridge YAML (or custom `CartridgeSpec`), enable PVQ inside `truth_oracle`:
   ```yaml
   truth_oracle:
     timeout_ms: 800
     pvq_enabled: true
     pvq_sync_budget_ms: 500
     pvq_async_enabled: true
     require_spec_audit_card: true
   ```

### 7.2 Standard End-to-End Integration Loop

When adding or modifying stateful, concurrent, lock, auth, billing, or queue logic in a downstream project:
1. **Before editing:** If `.formal/invariants.lock` or `specs/` exists, call `pvq_triage_trace` with old/new normalized function AST hashes to skip cosmetic/sibling edits at `$0.00` or identify changed targets.
2. **Spec authoring (`/pvq-create`):** Extract concrete yield counts (`extract_function_ast_and_yields`), author a `TriadSpec` with `actions >= yield_count + 1` (or verified DB guard), safety invariants, non-vacuity canary, and weak-fairness liveness.
3. **Mandatory red-first proof:** Mutate the concrete target code (or run via `pvq-adversarial-breaker` in `tests/.repro/**`), confirm `pvq_solve` emits a counterexample, then restore the green implementation and re-confirm green.
4. **Seal & document:** Call `refresh_invariants_lock()` to write `.formal/invariants.lock` and `upsert_spec_audit_md()` to record the 3-line `SPEC_AUDIT.md` contract card (including explicit external vendor SLAs).
5. **Gate & CI audit (`/pvq-verify`):** Run `pvq_check_invariants` + `pvq_solve` + `quadgate daemon verify-status --json`. Treat `branch_dirty: true` or any `failed` receipt as a hard merge blocker under Deterministic Domination.

### 7.3 Extension Points for Building on Top of PVQ-Stack

- **Additional Language Extractors:** Extend `_extract_fn_ast_and_yields_from_ts()` / `_extract_fn_ast_and_yields_fallback()` in `quadgate/index/ast_gists.py` and `_EXT_TO_LANG` in `quadgate/pvq/locks.py`.
- **Custom Tier-2 Solvers:** Add a `SolverBackend` enum entry in `quadgate/contracts.py`, implement an adapter matching `Tier2JobSpec` -> `Tier2AdapterResult` in `quadgate/pvq/tier2_adapters.py`, and register it in `run_tier2_job()`.
- **Custom Discriminative Drivers:** Subclass `ClassifierDriver` (`quadgate/drivers/base.py`) with `supports_multi_type_questions=True` and plug it into `PvqTriageEngine` / `SpecSynthesisGovernor` / `CounterexampleHealer`.
- **Incremental Calibration:** Log grey-zone triage rows to `.quadgate/logs/grey_zone.jsonl` and call `PvqTriageEngine.calibrate_from_grey_zone_logs(method=CalibrationMethod.ISOTONIC, persist=True)` to maintain `ECE <= 0.04`.

---

## 8. Current Status, Known Pitfalls & Out-of-Scope Boundaries

### 8.1 Current Project Status
- **Completed (`Issues 001–009`):** All core PVQ modules (`quadgate/pvq/*`), `Decision1Driver` multi-type schema (`noul`/`choice`/`score`), AST hash & yield indexer, Gate 2 & Gate 4 wiring, `127.0.0.1:8787` daemon Tier-2 queue & SQLite receipt store, MCP tools, Antigravity 2.0 plugin bundle, and Blind Swarm playbook are implemented on `C:\Users\blagoslov333\F\quadgate` (`feat/pvq-stack`, commit `edc42a4`).
- **Pending (`Issue 010` — HITL):** Final reproducible `S1`–`S10` benchmark suite inside `benchmarks/` plus human-in-the-loop sign-off on `ECE <= 0.04`, Gate 4 `< 500 ms` latency, `SPEC_AUDIT.md` cards, and Mermaid statecharts before merging `feat/pvq-stack` into `main`.

### 8.2 Operational Pitfalls for Downstream Agents
1. **Editable Install Branch Discipline:** `quadgate` is editable-installed from `C:\Users\blagoslov333\F\quadgate`. Do **not** switch that checkout back to `main` before `feat/pvq-stack` is merged, or PVQ modules will disappear from imports.
2. **Gemini `score.criteria` Type:** Always pass `list[str]` (2–255 items) for `QuestionType.SCORE` and `dict[str, str]` (2–255 entries) for `QuestionType.CHOICE`; Pydantic enforces this locally in `ClassifierHead._validate_question_criteria` to prevent HTTP 400 errors.
3. **Single-Counted `await` Yields:** When writing custom AST analyzers, never double-count inner `call` nodes nested inside an `await` expression.
4. **Strict Pydantic Schemas (`extra="forbid"`):** Never inject undocumented keys into `GateEvent`, `TriadSpec`, `Tier2JobSpec`, `VerificationReceipt`, or `SpecAuditCard`.
5. **Lockfile Immutability:** Agents must never edit `.formal/invariants.lock` directly or relax locked invariants during healing (`allow_lock_relaxation=False`). Legitimate business-contract changes require explicit human `[bypass-gates]` confirmation followed by red-first re-verification and `refresh_invariants_lock()`.
6. **Windows Process-Group Cleanup:** Custom subprocess runners on Windows must spawn with `CREATE_NEW_PROCESS_GROUP` and tear down with `taskkill /F /T /PID <pid>` (as implemented in `SubprocessCommandRunner`) so cancelled Tier-2 solver trees never leak orphan processes.

### 8.3 Explicit Out-of-Scope Boundaries
- Rewriting production applications in dependent-type proof languages (such as Bend 2).
- Headless browser / Chromium / Playwright PNG rasterization of formal statecharts (use the $O(V + E)$ text Mermaid generator in `quadgate/pvq/statechart.py` instead).
- Automated live verification of unobservable external third-party vendor SLA changes (surfaced explicitly in Line 2 of `SPEC_AUDIT.md` for human review).
- Phase-2 cross-harness packaging for non-Antigravity Linux-only containerized multi-solver sandboxes and remote GitHub issue syncing.
