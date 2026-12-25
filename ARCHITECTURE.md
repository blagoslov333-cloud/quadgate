# QuadGate (`quadgate`) — Architecture Specification (`v0.1.2` + PVQ-Stack Level 1 + Pillar 3)

> **License:** `Apache-2.0` (`$0` local-first, zero per-seat or per-PR fees) · **Python:** `>= 3.11` (`3.11` / `3.12` recommended) · **Version:** `0.1.2`

QuadGate is a model-agnostic, harness-agnostic **3-Pillar Discriminative Control Plane** for AI coding and knowledge agents (**Antigravity** & Swarms, **Claude Code**, **Cursor**, **OpenAI Codex CLI**, **Windsurf / Cline / Stdio MCP**, and **GitHub Actions**). It separates low-latency deterministic enforcement, algebraic gate decisions, formal math/state-machine verification, and KV-cache-safe context management from expensive generative frontier reasoning.

---

## 1. Core Architectural Principles

1. **KV Prefix Cache Immutability (`Turns 1..N`):** System prompts and prior conversation turns (`1..t-1`) are never rewritten mid-session. Turn 1 injects Pass-0 context strictly at the prompt tail (`[QUADGATE_CONTEXT_HINTS]` / `[QUADGATE_CONTEXT_SLICE]`). Clean Turns `2..N` inject `0` bytes; mutated Turns `2..N` append a single canonically sorted `[STATE_DELTA_CAPSULE]` at the prompt tail.
2. **Fail-Closed Safety vs. Fail-Open Optimization:** Deterministic `Stage-2A` security and formal-lock rules execute in `< 2 ms` inside the zero-dependency `qg-shim` and **always fail-closed** (even if the daemon is offline). Optimization and scoring gates (Gates 1, 3, and 4 heuristics) **fail-open** past `qg-shim`'s `< 450 ms` IPC deadline (`SHIM_TIMEOUT_SECONDS = 0.450`).
3. **Deterministic Domination Axiom (PVQ Axiom 1):** `P(Accept | Deterministic Oracle Fails) = 0`. No classifier probability (`Decision1Driver`, `LocalOnnxDriver`, `ZeroDepDriver`, etc.) can override a failing syntax/type check, `.formal/invariants.lock` SHA-256 mismatch, AST yield-atomicity collapse, `Z3` counterexample (`sat` or fail-closed `unknown`), `FizzBee`/`python_bfs` trace, or `fast-check`/`Hypothesis` failure.
4. **Tier-1 Privacy Air-Gap:** Any query, file path (`.env*`, `.pem`, `.key`, private vault globs), `[private]`/`[confidential]`/`[airgap]` tag, or `StateGraphStore` fact containing sensitive markers flips `cloud_egress_allowed = False`, routing classification strictly to offline drivers (`onnx_local`, `layaa`, `zero_dep`) and redacting sensitive snippets (`[REDACTED_TIER1_PRIVATE]`).
5. **Dual-Profile Containment (`assistant` vs. `strict`):** Supports Antigravity's `nonWorkspaceFileAccessPolicy` in `assistant` mode (`allow` localhost, `ask` `.env`/AI APIs, `force_ask` untrusted outbound secret egress, hard `deny` for wipes, force-pushes, and `assigned_file_cage` escapes) and hard-denies out-of-workspace/`.env` access in `strict` mode.

---

## 2. End-to-End System Topology

```mermaid
flowchart TD
    H["AI Harness (Antigravity / Claude Code / Cursor / Codex / MCP / CI)"] --> SHIM["qg-shim (&lt; 2 ms Stage-2A Fail-Closed | 450 ms IPC Deadline)"]
    H -.->|"Cold Subagent / Codex Proxy (127.0.0.1:8788/v1)"| PROXY["ColdSessionProxy"]
    SHIM -->|"Local HTTP IPC + 0600 Bearer Token (127.0.0.1:8787)"| DAEMON["QuadGateDaemon + GateEngine"]

    subgraph Storage["Unified Local State (~/.quadgate/)"]
        DB[("pass0.db (SQLite WAL, auto_vacuum=INCREMENTAL)")]
        LEDGER[("audit_ledger.jsonl (SHA-256 Hash-Chained)")]
        LOCK[(".formal/invariants.lock + SPEC_AUDIT.md")]
    end

    DAEMON --> DB
    DAEMON --> LEDGER
    SHIM -.-> LEDGER

    DAEMON --> G1["Gate 1: Intake (Hybrid 3-Tier Slicer + DeltaCapsuleAssembler + Air-Gap)"]
    DAEMON --> G2["Gate 2: Firewall (Stage-2A/2B/2C + AST Yield Parity + .formal Lock)"]
    PROXY --> G3["Gate 3: Subagent Governor (Graph-Weighted ECC Tier Router)"]
    DAEMON --> G3
    DAEMON --> G4["Gate 4: Stop Audit (&lt; 800 ms Oracles + PVQ Sync Tier-1 + 1-Strike Healer)"]

    G1 --> DRV["6 Pluggable ClassifierDrivers + Conformal Calibration (ECE &lt;= 0.05)"]
    G2 --> DRV
    G3 --> DRV
    G4 --> PVQ["PVQ-Stack: Z3 SMT + FizzBee/python_bfs + fast-check/Hypothesis + Async Tier-2"]
```

---

## 3. The Three Integrated Pillars

### Pillar 1 — 4-Gate Discriminative Control Plane (`quadgate/kernel/`)

Implemented across [`quadgate/kernel/gates.py`](quadgate/kernel/gates.py), [`quadgate/kernel/daemon.py`](quadgate/kernel/daemon.py), [`quadgate/kernel/healing.py`](quadgate/kernel/healing.py), [`quadgate/kernel/proxy.py`](quadgate/kernel/proxy.py), [`quadgate/kernel/audit_ledger.py`](quadgate/kernel/audit_ledger.py), and [`quadgate/shim.py`](quadgate/shim.py):

| Gate | Hook Phase | Core Responsibilities & Equations | Latency SLA / Resilience |
| :--- | :--- | :--- | :--- |
| **Gate 1 (`intake`)** | `PreInvocation` / `UserPromptSubmit` / `beforeSubmitPrompt` | Runs Pass-0 AST/FTS5/StateGraph slicing (`<= 32` candidates on Turn 1 or `compact_reset`), preserves byte-identical prefix on Turns `2..N` (`0` bytes on clean turns, sorted `[STATE_DELTA_CAPSULE]` at tail on mutated turns), enforces Tier-1 air-gap, and scores actionability `A = p_directive * (1 - p_counterfactual)` (`< 0.30` marks read-only brainstorms). | `< 5 ms` warm slice / fail-open past `450 ms` |
| **Gate 2 (`firewall`)** | `PreToolUse` / `beforeShellExecution` / `beforeReadFile` | **Stage-2A (`qg-shim` + `locks.py`):** blocks `.env` access (allowing `.env.example`/`.sample`/`.template`), symlink/junction escapes, piped/encoded exfil, hardcoded secrets, destructive wipes, `main`/`master` force-pushes, `assigned_file_cage` escapes, `.formal/invariants.lock` edits, and AST `await`/`yield` atomicity collapses (`k + 1` rule). **Stage-2B:** AST-scoped cartridge invariant scoring (`>= 0.78` blocks). **Stage-2C:** anti-gaming veto blocking git hook bypass flags (`no-verify`), test-skipping markers (`pytest`/`unittest`/`it`/`describe` skip annotations), bypass env/inline directives, and trivial assertions. **2-Strike** anti-loop escalation. | `< 2 ms` offline / **fail-closed** (`Stage-2A`/`2C` & lock checks) |
| **Gate 3 (`subagent_governor`)** | `PreToolUse (Task / invoke_subagent)` / `:8788` Proxy | Computes graph-weighted Expected Cost of Completion `ECC(M_k) = C_run(M_k) + (1 - P_eff) * C_promote(M_frontier)` where `P_eff = P_pass * (1 - 0.5 * B) * (1 - R_hist)`, `B` is `tree-sitter` import fan-in blast radius, and `R_hist` is SQLite historical failure rate. Calibrated with `20k`-trial priors (`gate3_calibrated_priors.json`). Routes mechanical leaf work to `floor`/`mid` (`gemini-4-hydrogen-low`/`high`) and high-risk work to `frontier` (`gemini-4-neon-high`/`gemini-4-carbon-high`), rewriting payloads via `updatedInput`/`overwrite`. | `< 15 ms` / fail-open |
| **Gate 4 (`stop_audit`)** | `Stop` / `SubagentStop` / `stop` | Runs `< 800 ms` incremental domain truth oracles (`py_compile`, `ruff`, `tsc`, wikilinks/citations, double-entry balance, legal clauses), multi-clause completeness scoring (with path normalization, stemming, conditional-branch & optional-error-guard awareness), synchronous PVQ proofs (`Z3` + `FizzBee`/`python_bfs` + property shims), `CounterexampleHealer` root-cause routing, and `SelfHealingEngine` **1-Strike** hunk revert + `R_hist` update + circuit breaker (`strike >= 1` or `REAL_CODE_BUG` halts with `escalate_to_human = True`). | `< 800 ms` oracle budget + `< 500 ms` Tier-1 solver budget |

---

### Pillar 2 — PVQ-Stack Formal Verification Level 1 (`quadgate/pvq/`, `quadgate/ci_gate.py`)

Protects critical stateful, concurrent, lock, auth, billing, and queue code without expensive generative critic loops:

1. **Mandatory Triad Specs (`quadgate/pvq/triad.py`):** Every formal spec (`specs/*.yaml`, `.fizz`, or `.triad.json`) enforces three coupled obligations:
   - `safety_invariants`: prohibited states remain unreachable.
   - `canary_predicates`: negated healthy completion reachability proves non-vacuity (catches deadlocked typo guards where `safety` alone passes vacuously).
   - `liveness_predicates`: weak-fairness check proving runs reach valid terminal states without non-terminal traps.
2. **Cryptographic Invariant Lock (`.formal/invariants.lock` via `quadgate/pvq/locks.py`):** Stores canonical normalized invariant formulas + SHA-256 digests (`11` sealed invariants across `3` Triad specs in this repo). Blocks invariant weakening, tautology injection (`or True`), or unauthorized lock edits unless explicitly authorized by a human bypass directive in the user prompt.
3. **Comment-Invariant AST Hashing & Yield-Boundary Parity (`quadgate/index/ast_gists.py`, `quadgate/pvq/locks.py`, `triage.py`):**
   - Computes comment/docstring-stripped per-function `BLAKE2b` AST hashes across **Python, TypeScript/TSX, JavaScript, Rust, and Go**. Pure docstring/comment or sibling-function edits trigger a `< 3 ms` (`0.035 ms` benchmarked) clean skip (`$0.00`).
   - Counts distinct non-nested concurrency/I/O yields (`await`, locks, transactions, DB/HTTP/subprocess calls); models collapsing `$k$` async yields into a single atomic step fail with `INV_ATOMICITY_COLLAPSED`.
4. **Synchronous Tier-1 & Asynchronous Tier-2 Solvers (`quadgate/pvq/solvers.py`, `property_shims.py`, `tier2_adapters.py`, `tier2_queue.py`):**
   - **Sync Tier-1 (`< 500 ms`):** Live `z3.Solver()` SMT arithmetic/relational proofs (fail-closed on `z3.unknown`), external `fizz`/`fizzbee` CLI (parsing stdout to catch upstream exit-`0`-on-failure bugs) with native pure-Python `python_bfs` fallback (used automatically on Windows), plus `FastCheckSchedulerRunner` (JS/TS Promise interleavings) and `HypothesisStatefulRunner` (Python stateful rule machines).
   - **Async Tier-2 Daemon Queue:** Background WAL-persisted SQLite worker queue (`VerificationReceiptStore`) supporting `TlcAdapter` (TLA+), `QuintAdapter`, `KaniAdapter` (Rust), and `Lean4Adapter`, surfacing failure alerts on subsequent turns.
5. **`CounterexampleHealer`, 3-Line `SPEC_AUDIT.md`, & Statecharts (`healing_loop.py`, `spec_audit.py`, `statechart.py`):**
   - Classifies failing traces into `SYNTAX_OR_TYPE_ERR` (keeps on current tier with `MODIFY`), `VACUOUS_DEADLOCK`, `COLLAPSED_ATOMICITY`, or `REAL_CODE_BUG` (`BLOCK` + `1-Strike` halt).
   - Renders deterministic `O(V + E)` Mermaid statecharts (`flowchart TD` / `stateDiagram-v2`) highlighting `.breaks` states and shortest counterexample edges, and validates/upserts 3-line `SPEC_AUDIT.md` contract cards (`Proven Law & Triad`, `Assumed Preconditions`, `Out-of-Scope & SHA-256 Receipt`).
6. **Offline PR Gate (`quadgate/ci_gate.py`):** Executes Stage-2A, Stage-2C anti-gaming, `.formal/invariants.lock`, AST yield parity, Triad/Z3 proofs, `SPEC_AUDIT.md` validation, and domain truth oracles offline (`$0/PR`), emitting collapsible `<details>` Mermaid failure cards for GitHub Actions.

---

### Pillar 3 — Atomic State Graph & Storage Hygiene (`quadgate/index/`)

Implemented across [`quadgate/index/sqlite_fts.py`](quadgate/index/sqlite_fts.py), [`quadgate/index/state_graph.py`](quadgate/index/state_graph.py), [`quadgate/index/ast_gists.py`](quadgate/index/ast_gists.py), [`quadgate/index/cochange.py`](quadgate/index/cochange.py), [`quadgate/index/slicer.py`](quadgate/index/slicer.py), and [`quadgate/index/delta_capsule.py`](quadgate/index/delta_capsule.py):

1. **Unified `pass0.db` SQLite WAL Schema:** Six coordinated tables in `~/.quadgate/pass0.db`:
   - `gists`, `gists_fts` (FTS5 BM25), `gists_trigram` (configurable `bounded` / `off` / `full`), `workspace_meta` (TTL + `--pin` registry), `bi_temporal_facts`, and `state_edges` (AST `imports`, Git `cochange` `w > 0.40`, and healer `miss_event` links).
   - Enforces `auto_vacuum = INCREMENTAL` (`2`), stepped `PRAGMA incremental_vacuum`, `30-day` idle TTL eviction, and `QUADGATE_MAX_INDEX_FILES = 2000` walk clamping to prevent unbounded DB growth.
2. **Bi-Temporal Operational Facts & Anti-Poisoning (`StateGraphStore`):**
   - Non-destructive `valid_to_ns` versioning supports `query`, `upsert`, `retract`, and `as_of` point-in-time historical queries plus Jaccard `>= 0.85` near-duplicate suppression.
   - Deterministic write-time screening raises `PoisonRejectionError` (CLI exit `1`, daemon HTTP `422` + `ViolationReceipt`) on prompt injection, role-tag spoofing (`<|im_start|>`, `[SYSTEM]`), delimiter breakout (`[/UNTRUSTED_DATA_ONLY]`, `[/STATE_DELTA_CAPSULE]`), command/encoded exfiltration, or lock/tautology tampering.
   - Unreviewed or external sources (`external`, `web`, `github_issue`, `pr_comment`, `email`, `scrape`) demote to `tier3_untrusted_data` and render strictly inside bracket-escaped `[UNTRUSTED_DATA_ONLY]...[/UNTRUSTED_DATA_ONLY]` blocks.
3. **Hybrid 3-Tier Context Slicer & Tail Delta Capsules:**
   - `HybridContextSlicer` fuses FTS5 BM25, AST `imports`, Git `cochange`, `miss_event` edges, and `bi_temporal_facts` using batched 1-hop SQL queries into `<= 32` candidates packed progressively across **`Full`** -> **`Compact`** -> **`Skeleton`** tiers (`[QUADGATE_CONTEXT_SLICE]`).
   - `DeltaCapsuleAssembler` tracks in-memory `SessionSnapshot` (`mtime_ns`, `content_hash`, AST `function_hashes`, active fact hashes). Clean Turns `2..N` emit `0` bytes; mutated turns append one canonically sorted `[STATE_DELTA_CAPSULE]` at the prompt tail with untrusted deltas quarantined.

---

## 4. Pluggable Classifier Drivers & Conformal Calibration

`ClassifierDriver` (`quadgate/drivers/base.py`) decouples gate algebra from classifier backends, while `CalibrationEngine` (`quadgate/kernel/calibration.py`) enforces `ECE <= 0.05` via `Temperature Scaling` and `Isotonic Regression` (PAVA). Offline PVQ trace triage runs through `classify_pvq_offline()`.

| Driver (`active_driver`) | Class (`quadgate/drivers/`) | Mode | Max Candidates | Air-Gap Safe | Typical Latency |
| :--- | :--- | :--- | :---: | :---: | :---: |
| `decision1` | `Decision1Driver` | Cloud HTTP/2 parallel heads (`max_heads = 1000`) | `800` | No (`is_cloud=True`) | `180–230 ms` |
| `jev` | `JevDriver` | Cloud or self-hosted vLLM/TEI HTTP | `800` | Self-hosted (`is_cloud=False`) | `90–190 ms` |
| `layaa` | `LayaaDriver` | Local ONNX or local HTTP endpoint | `32` | Yes (`is_cloud=False`) | `25–75 ms` |
| `onnx_local` | `LocalOnnxDriver` | Local INT8 ONNX (`modernbert-int8.onnx`) | `32` | Yes (`is_cloud=False`) | `18–55 ms` |
| `logprob_fallback` | `LogprobFallbackDriver` | Cloud `max_tokens=1` logprob API | `64` | No (`is_cloud=True`) | `220–380 ms` |
| `zero_dep` | `ZeroDepDriver` | Pure-Python TF-IDF + BM25 + lexical/structural | `256` | Yes (`is_cloud=False`) | `< 5 ms` |

---

## 5. Domain Cartridges, Harnesses, Interfaces & Audit Ledger

### Domain Cartridges (`quadgate/cartridges/*.yaml`)

| Cartridge | Indexer | Primary Invariants & Truth Oracles |
| :--- | :--- | :--- |
| `software_engineering` *(default)* | `tree_sitter_ast` | `INV_01_SECRET_EXPOSURE`, `INV_02_CAGE_CONTAINMENT`, `INV_03_CACHE_IMMUTABILITY`; `py_compile`, `tsc --noEmit` |
| `knowledge_vault` | `markdown_sections` | `INV_KV_01_PII_AIRGAP`, `INV_KV_02_CITATION_GROUNDING`; `verify_wikilinks_exist`, `verify_citations_present` |
| `financial_ops` | `ledger_schema` | `INV_FIN_01_PAYOUT_THRESHOLD`, `INV_FIN_02_DOUBLE_ENTRY_BALANCE`; `verify_double_entry_sum`, `verify_currency_precision` |
| `legal_redline` | `clause_boundaries` | `INV_LEG_01_UNLIMITED_LIABILITY`, `INV_LEG_02_GREY_ZONE_ESCALATION`; `verify_required_clauses_present`, `verify_cross_references` |
| `general_reasoning` | `markdown_sections` | `INV_GEN_01_SECRET_EXPOSURE`; `verify_valid_json_answer` |

### Cross-Harness Adapters (`quadgate/adapters/`)

| Harness / Integration | Adapter Module | Config / Integration Surface |
| :--- | :--- | :--- |
| **Antigravity + Global Plugin** | `antigravity.py`, `antigravity_plugin.py` | `.agents/hooks.json` (`PreInvocation`, `PreToolUse`, `Stop`), plugin skills (`quadgate`, `pvq-create`, `pvq-verify`, `pvq-maintain`, `pvq-statechart`), Blind Extractor/Breaker Swarm playbooks |
| **Claude Code** | `claude_code.py`, `pvq_skills.py` | `.claude/settings.json` (`UserPromptSubmit`, `PreToolUse` w/ `updatedInput`, `Stop`, `SubagentStop`) + `/pvq-*` slash commands |
| **Cursor IDE** | `cursor.py`, `pvq_skills.py` | `.cursor/hooks.json` (`beforeSubmitPrompt`, `beforeShellExecution`, `beforeMCPExecution`, `beforeReadFile`, `stop`), `.cursor/rules/pvq-formal.mdc`, `.cursor/mcp.json` |
| **OpenAI Codex CLI** | `codex_cli.py` | `.codex/profile.sh` + `OPENAI_BASE_URL=http://127.0.0.1:8788/v1` + `quadgate exec-codex` |
| **Stdio MCP Server** | `mcp_bridge.py` | `quadgate mcp` JSON-RPC 2.0 server with daemon Bearer forwarding + identical in-memory fallback |
| **GitHub Actions CI/CD** | `ci_gate.py` | `examples/github-actions/quadgate-pr-gate.yml` (`quadgate ci-gate`) |

### Control Surfaces (CLI, MCP, HTTP IPC & Audit Ledger)

- **CLI (`quadgate` — `13` top-level commands + `5` `pvq` subcommands):** `init`, `daemon` (`start`/`stop`/`status`/`verify-status`), `calibrate`, `status`, `stats`, `doctor`, `bench`, `exec-codex`, `mcp`, `index` (`status`/`compact`/`evict`/`slice`/`facts`), `audit` (`verify`/`export` in `json`/`csv`/`soc2`), `ci-gate`, and `pvq` (`prereqs`, `check`, `solve`, `statechart`, `triage`).
- **MCP Tools (`9` tools via `quadgate mcp`):** `quadgate_context_sieve`, `quadgate_verify_mutation`, `quadgate_audit_completion`, `pvq_solve`, `pvq_check_invariants`, `pvq_triage_trace`, `quadgate_context_slice`, `quadgate_state_facts`, `quadgate_index_maintain`.
- **Localhost HTTP IPC (`12` routes on `127.0.0.1:8787`, Bearer token at `~/.quadgate/run.token`):**
  - Core: `GET /v1/health`, `GET /v1/stats`, `POST /v1/evaluate`, `POST /v1/shutdown`
  - PVQ: `GET /v1/pvq/verify-status`, `POST /v1/pvq/enqueue`, `POST /v1/pvq/solve`, `POST /v1/pvq/check-invariants`, `POST /v1/pvq/triage-trace`
  - Pillar 3 Index: `POST /v1/index/slice`, `POST /v1/index/facts` (returns HTTP `422` on poison), `POST /v1/index/maintain`
- **Tamper-Evident `AuditLedger` (`quadgate/kernel/audit_ledger.py`):** Append-only SHA-256 hash-chained JSONL log (`.quadgate/logs/audit_ledger.jsonl`) with automatic credential/token/key redaction, SHA-256 hashed workspace/session identifiers, chain verification (`quadgate audit verify`), and local `SOC 2` (`CC6.1 / CC7.2 / CC8.1`) export.

---

## 6. Package Module Map

```text
quadgate/
├── __init__.py              # Zero-third-party-import package root
├── contracts.py             # Canonical GateEvent, GateVerdict, CartridgeSpec, PVQ contracts
├── shim.py                  # < 450 ms zero-dep hook client + < 2 ms fail-closed Stage-2A
├── cli.py                   # Unified CLI (13 commands + 5 pvq subcommands)
├── ci_gate.py               # Offline PR formal/security/oracle CI gate & Mermaid card renderer
├── kernel/                  # Daemon (:8787), Proxy (:8788), GateEngine, Calibration, Healing, AuditLedger
├── pvq/                     # Triad specs, Z3/FizzBee/BFS, fast-check/Hypothesis, Tier-2 queue, locks, statecharts, triage
├── index/                   # AstGistIndexer, CoChangeGraph, SqliteFtsStore, StateGraphStore, HybridContextSlicer, DeltaCapsuleAssembler
├── drivers/                 # ClassifierDriver protocol + 6 backends (decision1, jev, layaa, onnx_local, logprob_fallback, zero_dep)
├── adapters/                # Antigravity (+ global plugin), Claude Code, Cursor, Codex CLI, MCP bridge, PVQ skills
└── cartridges/              # 5 YAML domain policy cartridges
```

---

## 7. Verified Empirical Benchmarks

| Benchmark / Proof Suite | Measured Result | Reference Report |
| :--- | :--- | :--- |
| **Live A/B Release Proof (`105` matched pairs / `210` receipts)** | **`100.0%`** `Pass@1` (`+11.4 pp`), **`-76.9%`** total spend (`$24.2967` -> `$5.6089`), **`3.95x`** `p50` speedup, **`93.2%`** Turns `2..N` warm KV cache | [`benchmarks/reports/LATEST_PROOF.md`](benchmarks/reports/LATEST_PROOF.md) |
| **`v0.1.1` 4-Set Stress Suite (`420` pairs / `840` receipts)** | **`99.8%`** `Pass@1` (`419/420`), **`-78.9%`** spend (`$114.46` -> `$24.14`), Adversarial Resilience **`34.3% -> 99.0%`**, **`2.45x`** `p50` speedup | [`README.md`](README.md) |
| **`v0.1.2` Live Multi-Model (`1,293` SHA-256 receipts, `8` models)** | Long-context KV hits `0.5% -> 85.8%` (`-62.1%` spend); Safety `86.7% -> 99.4%` (`0/286` leaks); Gate-3 ECC **`-39.1%`** receipt spend (`-19.0%` billed) at **`3.1x`** speed | [`benchmarks/reports/REAL_BENCHMARK_REPORT.md`](benchmarks/reports/REAL_BENCHMARK_REPORT.md) |
| **PVQ-Stack `S1–S10` + Calibration Audit** | **`8/8`** defects caught (`Z3` + `python_bfs` + `fast-check` + `Hypothesis`), **`0.035 ms`** cosmetic skip, **`10.62 / 94.36 ms`** Gate 4 `p50/p95`, **`0.0000`** calibrated ECE | [`benchmarks/reports/PVQ_BENCHMARK_REPORT.md`](benchmarks/reports/PVQ_BENCHMARK_REPORT.md) |
| **Pillar 3 State Graph & Hygiene Suite** | **`99.14%`** DB compaction (`19.0 MB -> 0.16 MB`), **`21/21` (`100%`)** poison payloads blocked, **`98.26%`** token cut in **`1.69 ms`** `p95`, **`0`** KV invalidations (`0.54 ms` clean `p95`) | [`benchmarks/reports/PILLAR3_BENCHMARK_REPORT.md`](benchmarks/reports/PILLAR3_BENCHMARK_REPORT.md) |
