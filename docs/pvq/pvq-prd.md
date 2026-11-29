# Product Requirements Document: PVQ-Stack Native Formal Verification Suite

## Problem Statement

Software teams using AI coding agents ship features rapidly, yet subtle concurrency races, deadlocks, off-by-one arithmetic boundaries, and agent reward-hacking still slip into production despite green unit test suites:

1. Standard unit tests execute only the few happy-path inputs an author or agent thought to script, missing exponential thread/network interleavings (such as payment retry double-charges, double-click API storms, and distributed lock lease split-brain).
2. Existing formal verification skill packs (`pstack`) rely on single-rule TLA+ safety models that pass vacuously when a guard typo deadlocks completion, miss stuck non-terminal states (`PENDING` forever), collapse multi-step asynchronous I/O into single atomic model steps (hiding TOCTOU races), burn expensive Frontier LLM tokens on cosmetic file-SHA changes, and block IDE stop hooks behind multi-second JVM startup latency.
3. Stronger anti-cheating packs (`vstack`) add invariant locks and multi-solver backends, yet still depend on expensive Frontier authoring loops, lack static concurrency yield-boundary checks when runtime traces are missing, and invalidate verification caches on benign line-anchor shifts.
4. Even when code and formal specs align internally, external third-party assumptions (such as a payment provider's idempotency retention window) remain buried inside hundreds of lines of specification syntax where human reviewers cannot audit them in seconds.

## Solution

Embed a deeply fused formal verification engine (**PVQ-Stack**) directly inside QuadGate's 4-gate discriminative control plane and Antigravity workflow, uniting mathematical certainty with sub-second developer ergonomics:

1. **Zero-Cost AST Precision:** Replace fragile file-level SHAs and line anchors with normalized per-function AST hashes and static concurrency yield-boundary extraction, skipping cosmetic or sibling edits at zero token cost while blocking collapsed-atomicity specs deterministically.
2. **Cryptographic Anti-Reward-Hacking & Triad Verification:** Lock approved invariants via SHA-256 digests and require every formal spec to pass Safety, a Non-Vacuity Reachability Canary, and Weak-Fairness Liveness together.
3. **Asymmetric Discriminative Acceleration:** Use Decision 1 multi-type heads (`noul`, `choice`, `score`) solely for risk triage, solver selection, anti-gaming veto flagging, and counterexample root-cause hinting—strictly subordinated to the **Deterministic Domination Axiom** so a probabilistic model never certifies code or overrides a failing solver.
4. **Tiered Sub-Second + Background Execution:** Run fast SMT, bounded state-space, and async interleaving checks synchronously inside interactive stop hooks (`< 500 ms`), while offloading heavy model checking and Rust/theorem proofs to an asynchronous background daemon lane.
5. **15-Second Human Auditability:** Produce a 3-line human contract card (`SPEC_AUDIT.md`) and symbolic statechart for every verified component so engineers review guaranteed laws, unchecked external assumptions, and out-of-scope boundaries in seconds.

## User Stories

1. As a platform engineer, I want Decision 1 to evaluate binary (`noul`), discrete multi-option (`choice`), and ordered rubric (`score`) questions in a single request, so that risk ranking, solver selection, and failure classification require only one ~200–500 ms pass.
2. As a developer on a free or low-quota Decision 1 tier, I want oversized inputs compressed automatically via AST structural gists before hitting the cloud endpoint, so that large pull requests do not crash verification with rate-limit quota errors.
3. As an enterprise engineer in an air-gapped environment, I want PVQ-Stack to automatically cluster checks into four composite heads across top blast-radius candidates when cloud access is disabled, so that local CPU inference completes within hook timeouts without hanging my IDE.
4. As a backend developer, I want per-function normalized AST hashes that ignore comments, whitespace, and unrelated helper functions in the same file, so that cosmetic refactors skip expensive re-verification cleanly with zero false alarms.
5. As a concurrency engineer, I want the static AST parser to count every asynchronous `await`, lock, transaction, and external I/O yield boundary inside a function once without double-counting, so that collapsed-atomicity specs are caught before any solver runs.
6. As a security lead, I want approved invariants, canaries, and liveness rules hashed into a cryptographic lockfile, so that an autonomous agent attempting to weaken an invariant or inject tautologies is blocked immediately at zero token cost.
7. As a verification engineer, I want every formal specification to bundle Safety, a Non-Vacuity Reachability Canary, and Weak-Fairness Liveness together, so that guard typos or stuck `PENDING` orders can never produce a false green pass.
8. As a Python or polyglot engineer, I want quantifier-free arithmetic, quota bounds, and small finite state machines verified synchronously via `z3-solver` and `fizzbee` inside the stop hook, so that I get deterministic mathematical feedback without waiting on a JVM cold start.
9. As a TypeScript/Node.js developer, I want code-level promise interleaving verified via `fast-check` scheduling directly against real async handlers, so that event-loop race conditions are caught directly in code without model drift.
10. As a Python service author, I want stateful rule-based property testing via `hypothesis` integrated into the synchronous fast lane, so that shrinking counterexamples expose edge-case state sequences directly in Python.
11. As a distributed systems engineer, I want full `TLC` exploration, trace validation, `Quint`/`Apalache`, `Kani`, and `Lean 4` jobs executed asynchronously in a persistent background daemon lane, so that deep state spaces never freeze interactive editor sessions.
12. As a team lead watching API spend, I want cold spec-drafting tasks routed through QuadGate's Expected Cost of Completion governor using cheap parallel drafts filtered by syntax, canary checks, and Decision 1 fidelity scoring, so that only genuinely hard proofs escalate to Frontier models.
13. As a developer debugging a red verification run, I want Decision 1 to classify counterexample traces into syntax errors, model-fidelity bugs, real code defects, vacuous deadlocks, or state explosions, so that the 1-strike self-healing loop repairs formatting bugs cheaply without ever weakening locked invariants on real code bugs.
14. As a skeptical engineer, I want the Deterministic Domination Axiom enforced unconditionally whenever any compiler, lockfile, AST check, or solver fails, so that a confident or low-risk Decision 1 guess can never mask a real defect.
15. As a PR reviewer, I want every verified component to emit a 3-line human specification audit card stating the proven law, unchecked external assumptions, and explicit out-of-scope boundaries plus solver receipt, so that I can verify business intent in under 30 seconds.
16. As an engineer inspecting a failing race condition, I want deterministic graph traversal to render a clean Mermaid statechart highlighting the shortest counterexample path, so that I understand the bug visually without paying Chromium screenshot overhead.
17. As an Antigravity user, I want dedicated skills to create, verify, maintain, and visualize formal verifications directly from chat or slash workflows, so that formal methods feel like everyday engineering rather than specialized academic tooling.
18. As a user managing parallel AI agents, I want spec extraction and adversarial mutation breaking isolated into separate blind Swarm roles with strict write cages, so that the spec author never grades its own invariants.
19. As a QA architect, I want a mandatory red-first mutation check when creating any new verification skill, so that every green check is proven capable of failing on broken code.
20. As a maintainer of QuadGate, I want all classifier probability thresholds calibrated incrementally using logged grey-zone outcomes (`ECE <= 0.04`) and statistical risk bounds, so that triage thresholds remain accurate across repositories without requiring thousands of manual labels upfront.
21. As a Windows developer using PowerShell, I want the default synchronous verification tier (`z3-solver`, `fizzbee`, `fast-check`, `hypothesis`) to install and execute natively without requiring Docker or manual JDK setup, so that onboarding takes under two minutes.
22. As a reliability engineer, I want trace validation support in the asynchronous tier so that runtime execution logs from integration tests can be replayed against the formal state machine to eliminate model-to-code divergence.
23. As a CI/CD owner, I want verification status seals and cryptographic receipts persisted cleanly per commit and function hash, so that merge gates verify whether background deep proofs passed without re-running clean functions.
24. As an engineer auditing external dependencies, I want third-party SLA assumptions (such as upstream idempotency TTLs or clock skew bounds) explicitly flagged in the human contract card, so that team members never mistake an internal proof for an external vendor guarantee.
25. As a developer working with MCP-compatible agents, I want exposed MCP tools for running fast solvers, checking invariant integrity, and triaging counterexamples over stdio, so that both native hooks and agent tool calls share one verification kernel.
26. As a project owner evaluating adoption risk, I want a reproducible 10-scenario regression benchmark proving higher defect detection and lower false-alarm re-runs than unit tests, P-Stack, and V-Stack before rollout.

## Implementation Decisions

PVQ-Stack will be built as six cohesive, deep modules layered cleanly onto QuadGate's existing kernel and Antigravity integration while strictly preserving backward compatibility for non-formal cartridges and existing local drivers:

1. **Multi-Type Discriminative Driver & Contract Extension:**
   - Extend the classifier request and response contracts with a question-type discriminator supporting binary (`noul`), discrete selection (`choice`), and ordered rubric (`score`) evaluations alongside optional per-head `criteria` and answer `confidence` metadata, defaulting to binary mode so all existing callers and local cross-encoder drivers remain unbroken.
   - Enforce the live Decisions REST schema accurately: discrete `choice` payloads emit `criteria` as a key-to-description string mapping (2 to 255 entries), whereas ordered `score` payloads emit `criteria` as an ordered array of rubric level strings (2 to 255 entries).
   - Remove rigid 80-head invariant slot caps via configurable band allocation, add proactive AST gist compression whenever request inputs approach `35,000` tokens to stay safe under Free-tier `50,000 TPM` limits, and implement automatic 4-composite-head clustering across at most 16 blast-radius-ranked targets when running offline or air-gapped on local CPU drivers.
2. **Function-Level AST & Concurrency Yield Indexer:**
   - Extend the existing multi-language Tree-sitter extraction layer to compute normalized BLAKE2b digests per function/method body after stripping comments, whitespace formatting, and block-level docstrings.
   - Maintain a structural cache indexed by normalized function hash and yield signature so edits to comments, docstrings, or sibling functions inside the same file short-circuit re-modeling in under 3 milliseconds.
   - Count single-occurrence concurrency and I/O yield boundaries (`await` expressions without double-counting nested calls, lock acquisitions/releases, database transactions, and external network/database invocations) inside each function body.
3. **Deterministic Anti-Gaming Firewall & Atomicity Gate:**
   - Introduce a Stage-2A deterministic check inside the pre-mutation firewall that canonicalizes formal invariant blocks, computes SHA-256 digests, and compares them against a project lockfile, immediately blocking unauthorized agent edits unless explicit human bypass intent is confirmed.
   - Introduce a deterministic atomicity check verifying that any formal specification covering a function with $k$ concrete yield points declares at least $k + 1$ discrete non-atomic transitions (unless paired with a verified database uniqueness constraint or transaction lock).
4. **Triad Validation Engine & Two-Tier Solver Dispatcher:**
   - Enforce a unified Triad specification contract combining Safety Invariants, an explicit Non-Vacuity Reachability Canary (which must fail negated completion to prove progress states exist), and Weak-Fairness Temporal Liveness (verifying no reachable state enters an unrecoverable non-terminal trap).
   - Split Gate 4 execution into a **Synchronous Fast Lane** (`< 500 ms` interactive hook budget running `z3-solver`, bounded `fizzbee`, `fast-check` promise scheduling, and `hypothesis` stateful checks, returning provisional pass receipts) and an **Asynchronous Background Daemon Lane** (`2 s – 60 s` managed worker queue executing `TLC` + trace validation, `Quint`/`Apalache`, `Kani`, and `Lean 4`, persisting sealed verification receipts or emitting out-of-band counterexample failure events).
   - Enforce the **Deterministic Domination Axiom** as a hard algebraic rule across both lanes: any compiler, lockfile, yield-count, or solver failure sets acceptance probability to zero regardless of classifier scores.
5. **Discriminative Triage, Drift Router & ECC Counterexample Healing:**
   - Combine AST change detection with calibrated Decision 1 heads across four core dimensions (`risk_tier`, `anti_gaming_veto`, `drift_class`, `clause_coverage`) to prioritize high-risk concurrency/financial functions, route to the optimal solver backend, and distinguish benign code refactors from invariant-breaking drift.
   - Pair QuadGate's Expected Cost of Completion governor with parallel cheap-first spec drafting (`K=3` Floor/Mid candidates screened by syntax compilation, non-vacuity canary, and Decision 1 fidelity scoring) and counterexample root-cause classification (`SYNTAX_OR_TYPE_ERR`, `MODEL_FIDELITY_BUG`, `REAL_CODE_BUG`, `VACUOUS_DEADLOCK`, `STATE_EXPLOSION`), enforcing the strict 1-strike escalation circuit breaker.
6. **Human Contract Emitter, Symbolic Statecharts & Antigravity UX Layer:**
   - Build a deterministic $O(V + E)$ graph analyzer that converts Triad transition traces into readable Mermaid statecharts in under 0.1 milliseconds without headless browser rendering overhead.
   - Emit and update a standardized 3-line human specification audit block (`Proven Law`, `Assumed Preconditions`, `Explicit Out-of-Scope & Cryptographic Receipt`) per verified module.
   - Expose PVQ skills (`/pvq-create`, `/pvq-verify`, `/pvq-maintain`, `/pvq-statechart`), stdio MCP tools, and blind adversarial Swarm extractor-vs-breaker workflow templates through the Antigravity plugin bundle.

## Testing Decisions

Tests will validate strictly external observable behavior, API contracts, security boundaries, and deterministic solver outputs across changing implementations rather than inspecting private internal helpers:

1. **Driver & Contract Behavior:** Replay-transport tests verifying live-conformant `noul`, `choice` (dict `criteria`), and `score` (list `criteria`) serialization, HTTP 400 prevention, token-budget compression triggers, offline 4-head CPU clustering latency budgets, and backward compatibility across existing local drivers.
2. **AST Hash Invariance & Yield Precision:** Multi-language fixture tests verifying identical function hashes across comment/docstring/formatting edits and sibling additions, altered hashes on operator/guard mutations (`<=` vs `<`), and exact single-counted yield extraction without `await`-plus-call double-counting.
3. **Anti-Gaming Firewall & Triad Solvers:** Integration tests validating `0 ms` lockfile tamper rejection, deterministic rejection of collapsed-atomicity specs, detection of vacuous typo deadlocks via non-vacuity canaries, detection of stuck non-terminal states via liveness checks, and async `fc.scheduler` / `hypothesis` race reproduction.
4. **Tiered Gate 4 & Healing:** Daemon IPC and lifecycle tests confirming `< 500 ms` stop-hook completion via synchronous fast solvers, background queue sealing/alerting for slow model checks, strict enforcement of the Deterministic Domination Axiom when a mock classifier emits false-negative low risk scores, and 1-strike circuit-breaker escalation.
5. **Prior Art & End-to-End Regression Suite:** Follow the existing contract, replay-transport, fail-open resilience, conformal ECE calibration, and 1-strike healing test patterns already established in the test suite, anchored by an automated 10-scenario defect-and-precision regression suite (`S1`–`S10`).

## Out of Scope

- Rewriting production applications in dependent-type proof languages such as Bend 2.
- Multimodal vision rasterization (Chromium/Playwright PNG rendering) of formal statecharts.
- Automated runtime verification of unobservable external third-party vendor SLA changes (such as upstream payment gateway idempotency TTL changes, which are surfaced explicitly in the 3-line human review card instead).
- Phase-2 cross-harness packaging for Cursor, Claude Code, Codex CLI, and containerized Linux-only multi-solver sandboxes (tracked separately from Option B).
- Submitting or syncing issues directly to remote GitHub via external APIs or CLI tools.

## Further Notes

- Architectural details, exact module symbols, live `gemini-decision-1` endpoint telemetry (`479.0 ms` avg across 10 blind calls), and 10-scenario baseline evidence are documented in the companion technical specification (`docs/PVQ_STACK_SPEC.md`).
- Live experimentation already proved two subtle requirements baked into this PRD: `score.criteria` must be serialized as a list rather than a dict to avoid HTTP 400 errors, and Tree-sitter Python `await` expressions must not double-count nested call nodes as separate yield boundaries.
