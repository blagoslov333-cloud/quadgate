# PVQ-Stack Technical Specification (Option B: QuadGate + Decision 1 Native Fusion)

**Status:** Drafted from verified research (`pvq_stack_research_report.md`) and executed 10-scenario blind benchmark (`simulation_results.json`)  
**Target Repository:** `quadgate` (Deeply Fused Native Extension + Antigravity 2.0 Plugin)  
**Authoritative Contract:** Supersedes naive hook wrapping (`Mode C`) by embedding discriminative classification, AST yield-boundary analysis, invariant lockfiles, and two-tier formal solvers inside QuadGate's 4-gate control plane.

---

## 1. System Vision & Problem Statement

Standard AI-assisted coding workflows rely on happy-path unit tests ("green build" illusions) or expensive frontier LLM reviews. Existing formal verification skill suites address parts of this gap but break down under production engineering constraints:

1. **Vanilla P-Stack (`cursor/plugins/pstack`, `backnotprop/pstack`):**
   - **Vacuous Safety Passes:** Checks one safety rule at a time without mandatory reachability witnesses or weak-fairness liveness, allowing deadlocked or typo-blocked state machines to pass vacuously.
   - **Model-to-Code Chasm (Collapsed Atomicity):** LLMs routinely collapse multi-step async code (`await db.get()` followed by `await db.set()`) into a single atomic TLA+ transition, hiding real TOCTOU double-spend races.
   - **Self-Grading Confirmation Bias:** The same generative session writes code, authors `.tla`, and audits maintenance drift.
   - **File-SHA Drift & JVM Friction:** File-level commit SHA tracking forces expensive generative re-audits on cosmetic/unrelated edits, while `tla2tools.jar` JVM spin-up (`800–2,500 ms`) breaks sub-second interactive stop hooks.
2. **Vanilla V-Stack (`hao-ai-lab/vstack`):**
   - Solves agent reward-hacking via SHA-256 invariant pinning (`.vstack/invariants.lock`), `@anchor(file:line@commit)` links, and TLC trace validation, **but** still relies on Frontier LLMs for spec authoring/triage and lacks static Tree-sitter yield-boundary enforcement when runtime traces are absent, while line anchors churn on benign upstream edits.

**PVQ-Stack** resolves both sets of failures by fusing **P-Stack's** red-first mutation discipline and plain-English reviewability, **V-Stack's** cryptographic anti-reward-hacking locks and Triad properties, and **QuadGate's** Pass-0 AST index, conformal calibration (`ECE <= 0.04`), ECC model routing, 1-strike circuit breaker, and **Gemini Decision 1** (`gemini-decision-1`) inside one unified verification loop.

---

## 2. Ironclad Soundness Contract (Non-Negotiable Axioms)

Probabilistic classifiers (`ECE <= 0.04`) make mistakes on adversarial or out-of-distribution inputs—verified directly in our live blind benchmark (`S2` vacuous typo scored `0.159` and `S9` off-by-one `<=` scored `0.310` on `gemini-decision-1`). Therefore, PVQ-Stack enforces six strict architectural boundaries:

1. **Deterministic Domination Axiom:**
   $$P(\text{Accept} \mid \text{Deterministic Oracle Fails}) \equiv 0$$
   No Decision 1 probability, `score`, or `confidence` may ever override, soften, or approve past a failing compiler, linter, SHA-256 lock check, AST yield check, SMT solver (`z3-solver`), or model checker (`fizzbee`, `tlc`, `fast-check`, `hypothesis`, `kani`).
2. **Asymmetric Rejection Sieve Role:** Decision 1 may **prioritize**, **route**, **veto obvious slop**, and **diagnose counterexamples**, but it **never certifies** correctness and **never skips** formal verification when a verified function's normalized AST hash has changed.
3. **Stage-2A Cryptographic Invariant Lock (`.formal/invariants.lock`):** Canonical whitespace-normalized safety invariants, reachability canaries, and liveness predicates are hashed via SHA-256 upon approval. Any agent mutation modifying locked invariant text without explicit human `[bypass-gates]` / contract update is blocked deterministically in `< 1 ms` (`VerdictAction.BLOCK`) at Gate 2.
4. **Stage-2B Mechanical AST Yield-Boundary Enforcement:** Tree-sitter counts distinct concrete concurrency/I/O yield boundaries ($k$: `await` expressions without double-counting inner calls, mutex locks, DB transactions, and external RPC/DB calls) inside each target function. Any generated formal model must expose at least $k + 1$ non-atomic transitions unless backed by a verified database `UNIQUE` constraint or transaction lock primitive; collapsed models fail deterministically before solver dispatch.
5. **Mandatory Triad Specification Structure:** Every formal model must include and execute all three checks together:
   - **Safety Invariant:** Bad states are unreachable (e.g., `charges <= 1`, `balance >= 0`).
   - **Non-Vacuity Reachability Witness (Canary):** Negate valid terminal completion (`NOT CompletedPurchase`) and require the solver to emit a valid witness counterexample proving healthy progress states are reachable.
   - **Weak-Fairness Liveness:** Every initiated workflow eventually reaches a valid terminal state (catching silent `STUCK_PENDING` traps).
6. **Two-Tier Solver Split & Air-Gap Offline Fallback:**
   - **Sync Tier-1 (`< 500 ms` interactive `Stop` hook budget):** `z3-solver`, bounded `fizzbee`, `fast-check` (`fc.scheduler()`), and `hypothesis` execute synchronously in Gate 4, emitting `provisional_pass` or immediate 1-strike halt.
   - **Async Tier-2 (`2 s – 60 s` background daemon queue on `127.0.0.1:8787`):** Full `TLC` (plus trace validation), `Quint` + `Apalache`, `Kani`, and `Lean 4` run asynchronously and seal SQLite verification receipts or raise out-of-band `GateEvent` alerts.
   - **Offline CPU Fallback (`cloud_egress_allowed = False` or unset API key):** Disables 1,000-head sweeps; collapses to **4 composite heads** (`risk_tier`, `anti_gaming_veto`, `drift_class`, `clause_coverage`) across top $N \le 16$ candidates ranked by structural blast radius $B$ (`< 350 ms` local CPU budget).

---

## 3. 5-Stage Fused Pipeline & Live `gemini-decision-1` Contract

### 3.1 Live Verified Gemini Decisions API Schema (`v1beta/decisions`)

Verified live (`10/10` HTTP 200, `479.0 ms` un-pooled average latency over public REST, `\$0.10/1M` input tokens, `\$0.00` output tokens, max `262,144` input tokens, max `1,000` parallel questions):

| Question Type | Live Request Shape | Live Response Fields | PVQ-Stack Usage |
| :--- | :--- | :--- | :--- |
| **`noul`** | `{"type": "noul", "instructions": "<binary check>"}` | `noul` (`0.01–0.99`), `confidence` | Defect suspicion, anti-gaming flags, Gate 4 clause completeness |
| **`choice`** | `{"type": "choice", "instructions": "...", "criteria": {"opt_id": "desc"}}` (**dict**, 2–255 keys) | `choice` (`opt_id`), `probabilities` (`dict`), `confidence` | Solver routing, drift category, counterexample root-cause triage |
| **`score`** | `{"type": "score", "instructions": "...", "criteria": ["0: ...", "1: ..."]}` (**list**, 2–255 ordered strings) | `score` (expected float), `probabilities` (`0..N-1`), `legend`, `confidence` | Risk priority ranking, state-space complexity budgeting |

> **Live Empirical Schema Catch:** Passing a JSON object `{"0": "..."}` to `score.criteria` returns `HTTP 400 invalid_request ("Expected string")`. `score.criteria` strictly requires a `list[str]` of 2–255 ordered levels, whereas `choice.criteria` strictly requires a `dict[str, str]`.

### 3.2 Rate-Limit & TPM Guardrails
- Free tier enforces `50,000 TPM` (`200 RPM`); Tier 1 enforces `1,000,000 TPM` (`1,500 RPM`).
- Pass-0 `AstGistIndexer` compresses context payloads strictly under `35,000` tokens when Free-tier or compact mode is active, preventing `HTTP 429` cooldown stalls (`_set_gemini_cooldown` in `quadgate/drivers/decision1.py`).

### 3.3 Calibration Discipline (Zero 18K-Sample Bottleneck)
- Hard safety checks (lock hashes, AST yield counts, compiler/solver exits) are **100% deterministic** and require zero calibration samples.
- Learned classification routing uses **4 core calibrated head families** calibrated via `quadgate/kernel/calibration.py` (`ECE <= 0.04`) and continuous logging to `.quadgate/logs/grey_zone.jsonl` with Learn-then-Test (LTT) risk bounds.

### 3.4 Stage-by-Stage Execution Flow

1. **Stage 0 — Pass-0 Function AST/Yield Index + Triage:**
   - Tree-sitter computes per-function normalized BLAKE2b hashes (stripping `comment` nodes and block-level docstrings) plus single-counted I/O/concurrency yield count $k$.
   - Unchanged functions (`hash_old == hash_new` and `yield_old == yield_new`) skip re-modeling in `< 3 ms` at `\$0.00` even when sibling helpers or docstrings in the same file changed (`S8`).
   - Changed/new functions with blast radius $B$ and co-change weight $w(i, j)$ are triaged by Decision 1 (`score` risk, `noul` hazard, `choice` solver backend).
2. **Stage 1 — Blind Swarm Spec Synthesis (`Extractor` vs. `Breaker`):**
   - `pvq-spec-extractor` (`WRITE: specs/**`) drafts Triad specs (cheap-first on Flash/Mid under QuadGate ECC; $K=3$ parallel drafts filtered by syntax + canary + Decision 1 fidelity, escalating to Frontier on 1-strike failure).
   - `pvq-adversarial-breaker` (`WRITE: tests/.repro/**`) mutates code (removes locks/idempotency keys) to enforce P-Stack's red-first failure proof before accepting green.
3. **Stage 2 — Mechanical Locks & Anti-Gaming Sieve:**
   - Gate 2 Stage-2A checks `.formal/invariants.lock` SHA-256 parity (`0 ms`).
   - Stage-2B checks model action count $\ge k + 1$ yields (`0 ms`).
   - Decision 1 audits `[SOURCE_AST + SPEC + DIFF]` for missing error paths, magic bounds, or missing environmental assumptions.
4. **Stage 3 — Tiered Solver Execution & ECC 1-Strike Healing:**
   - Sync Tier-1 (`< 500 ms`): `z3-solver` (arithmetic/bounds/guards), bounded `fizzbee` (`< 10^4` states), `fast-check fc.scheduler()` (TS/JS promises), `hypothesis` (Python stateful rules).
   - Async Tier-2 (`2–60 s`): `TLC` (+ trace validation), `Quint`/`Apalache`, `Kani` (Linux/WSL), `Lean 4`.
   - On counterexample, Decision 1 `choice` classifies (`SYNTAX_OR_TYPE_ERR`, `MODEL_FIDELITY_BUG`, `REAL_CODE_BUG`, `VACUOUS_DEADLOCK`, `STATE_EXPLOSION`) to guide at most 1 Floor retry or immediate `SelfHealingEngine` escalation (`ViolationReceipt`). Decision 1 **never** authorizes relaxing locked invariants without human sign-off.
5. **Stage 4 — Symbolic Statecharts & 3-Line `SPEC_AUDIT.md`:**
   - Deterministic $O(V + E)$ graph traversal (`< 0.1 ms`) emits Mermaid statecharts highlighting shortest counterexample paths (no Chromium PNG rendering overhead; vision remains restricted to UI DOM audits).
   - Generates a compact 3-line PR review card in `SPEC_AUDIT.md` exposing:
     1. **Proven Law & Triad Status**
     2. **Assumed Preconditions (Unchecked External Environment / Vendor SLAs)**
     3. **Explicit Out-of-Scope & Cryptographic Verification Receipt**

---

## 4. QuadGate Codebase Extension Map

Exact files and verified symbols touched by Option B:

| Module Path | Existing Verified Symbols | Required Extension |
| :--- | :--- | :--- |
| `quadgate/contracts.py` | `HeadCategory` (L55), `ClassifierHead` (L148), `ClassifierResponse` (L182), `IndexedGist` (L215), `TruthOracleSpec` (L254) | Add `QuestionType` (`noul`/`choice`/`score`), `criteria`, `confidence`, `function_hashes`, `yield_boundary_count`, lock/solver oracle fields. |
| `quadgate/drivers/decision1.py` | `_SLOT_BANDS` (L84), `_allocate_slots` (L240), `_parse_scores` (L451), `score_raw` (L535) | Support `choice` (`dict` `criteria`) & `score` (`list[str]` `criteria`), dynamic bands, `confidence` extraction, `<35K` token AST compression. |
| `quadgate/index/ast_gists.py` | `_ts_extract_python` (L414), `_ts_extract_js_ts` (L585), `_ts_extract_rust` (L695), `_ts_extract_go` (L752), `AstGistIndexer` (L1073), `_parse_data` (L1317), `compute_blast_radius` (L1855) | Normalized per-function BLAKE2b AST hashes (docstring/comment invariant) + single-counted concurrency/I/O yield boundaries (`await`, locks, TX, DB/HTTP). |
| `quadgate/kernel/gates.py` | `evaluate_gate1_intake` (L1483), `evaluate_gate2_firewall` (L1887), `compute_ecc` (L2189), `evaluate_gate3_subagent` (L2293), `evaluate_gate4_stop` (L3212) | Gate 2 `.formal/invariants.lock` SHA-256 check + yield-count check; Gate 4 Sync `<500 ms` vs Async daemon queue dispatch. |
| `quadgate/kernel/daemon.py` | Persistent localhost HTTP/IPC daemon (`127.0.0.1:8787`) | Detached background worker queue + SQLite verification receipt table + async counterexample events. |
| `quadgate/adapters/antigravity_plugin.py` & `mcp_bridge.py` | `_handle_event` (L1252), `_build_hooks_json` (L1557), `_build_mcp_config_json` (L1596), `write_plugin_bundle` (L1618) | Bundle `/pvq-create`, `/pvq-verify`, `/pvq-maintain`, `/pvq-statechart` skills, Swarm playbooks, and `pvq_*` MCP tools. |

---

## 5. Verified Live Benchmark Baseline (`simulation_results.json`)

Executed head-to-head across 10 real PR scenarios (Tree-sitter Python AST parser, SHA-256 lock check, pure-Python Triad BFS explorer, and 10 blind `gemini-decision-1` API calls at `479.0 ms` average latency):

| Benchmark Dimension | Unit Tests | Vanilla P-Stack | Vanilla V-Stack | PVQ-Stack (Fused) |
| :--- | :---: | :---: | :---: | :---: |
| **Real Code/Model Bugs Caught (`S1`–`S7`, `S9`)** | `0 / 8` | `3 / 8` | `7 / 8` | **`8 / 8`** |
| **Cosmetic Refactor Precision (`S8`)** | `PASS` | `WASTED_RERUN` | `RERUN_NEEDED` | **`CLEAN_SKIP` (`<3 ms`)** |
| **External Vendor SLA Limit (`S10`)** | `MISS` | `MISS` | `MISS` | **`SPEC_SURFACED` (`SPEC_AUDIT.md`)** |

**Key Proof Point:** When inline hint comments were stripped from PR snippets, blind `gemini-decision-1` under-scored `S2` (`defect_p = 0.159`, `skip_cosmetic`) and `S9` (`defect_p = 0.310`), yet **PVQ-Stack still caught 8/8 defects** because the Deterministic Domination Axiom forced Triad verification on every changed function AST.
