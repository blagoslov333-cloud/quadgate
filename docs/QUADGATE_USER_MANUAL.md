# QuadGate User & Operator Manual (`v0.1.2` + PVQ-Stack + Pillar 3)

**Applies to:** `quadgate` on `main` (`d06758b`, Python `>= 3.11`)  
**Scope:** End-to-end architecture, installation, daily CLI & daemon workflows, Pillar 3 index/storage hygiene, bi-temporal facts & anti-poisoning, KV-safe context slicing, PVQ formal verification gates, 9 MCP tools, HTTP IPC, and troubleshooting.

---

## 1. How QuadGate Works

QuadGate is a local discriminative control plane (`127.0.0.1:8787` kernel daemon + `127.0.0.1:8788` cold-session reverse proxy + `< 450 ms` `qg-shim` hook client) that sits between AI agent harnesses (**Antigravity**, **Claude Code**, **OpenAI Codex CLI**, **Cursor / Windsurf / Cline / MCP**) and LLM providers.

Instead of spending generative output tokens on slow LLM critics or breaking provider KV prefix caches on every turn, QuadGate separates work across **three integrated pillars**:

```mermaid
flowchart TD
    U["User Prompt / Agent Turn"] --> SHIM["qg-shim (< 2 ms Stage-2A Fail-Closed | 450 ms Deadline)"]
    SHIM -->|IPC + Bearer Auth 127.0.0.1:8787| DAEMON["QuadGateDaemon + Unified pass0.db (SQLite WAL)"]

    DAEMON --> T1{"Turn 1 or compact_reset?"}
    T1 -->|Yes| G1["Gate 1: Hybrid 3-Tier Slicer (Full/Compact/Skeleton, <= 32 cands)"]
    G1 --> TAIL1["Append [QUADGATE_CONTEXT_HINTS] at Prompt Tail (Prefix Frozen)"]

    T1 -->|"Turns 2..N"| DELTA{"DeltaCapsuleAssembler: Any File/AST/Fact Mutation?"}
    DELTA -->|No Change| CLEAN["Verdict: ALLOW (0 bytes injected -> 100% KV Prefix Preserved)"]
    DELTA -->|Changed| TAILN["Append One Sorted [STATE_DELTA_CAPSULE] at Tail (Tier-3 Quarantined)"]

    DAEMON --> G2["Pre-Tool Mutation -> Gate 2 Firewall (Stage-2A Secrets/Locks + Stage-2B AST)"]
    DAEMON --> G3["Subagent Spawn (127.0.0.1:8788 / invoke_subagent) -> Gate 3 ECC Tier Governor"]
    DAEMON --> G4["Agent Exit (Stop) -> Gate 4 <800ms Oracle + Gate 5 PVQ Triad + 1-Strike Heal"]
    DAEMON -.-> HYG["Idle Background Hygiene: Evict TTL + Bounded Trigram + Incremental Vacuum"]
```

### Core Operating Rules

1. **System Prompt & Turns `1..t-1` Stay Immutable:** Dynamic context hints never rewrite the system prompt. Turn 1 appends hints strictly at the tail of user input; clean Turns `2..N` inject `0` bytes; dirty Turns `2..N` append one sorted `[STATE_DELTA_CAPSULE]` at the prompt tail.
2. **Fail-Closed Safety vs. Fail-Open Optimization:** Deterministic `Stage-2A` rules (blocking `.env` reads/writes, symlink escapes, `main`/`master` force-pushes, disk wipes, `assigned_file_cage` escapes, and `.formal/invariants.lock` edits) execute in `< 2 ms` inside `qg-shim` and **always fail-closed**. Optimization gates (Gates 1, 3, and 4) **fail-open** if the daemon is unreachable past `450 ms`.
3. **Deterministic Domination (PVQ Axiom 1):** No classifier probability or confidence score can override a failing compiler, linter, SHA-256 lock check, AST yield check, SMT solver (`z3`), or model checker (`python_bfs`, `fizzbee`, `fast_check`, `hypothesis`).
4. **Tier-1 Privacy Air-Gap:** Any query, file path (`.env*`, `.pem`, `.key`, private tags `[private]`, `[confidential]`, `[airgap]`), fact, or slice containing sensitive material automatically flips `cloud_egress_allowed = False`, keeping evaluation offline on `onnx_local` / `zero_dep`.

---

## 2. Installation & Harness Setup

### Prerequisites

- **Python `3.11` or `3.12`** (pre-built binary wheels avoid C/C++ build steps on Windows)
- **Git `>= 2.25`** (needed for co-change graph history and clean `1-Strike` hunk reverts)

Verify your environment with the built-in zero-dependency preflight script and install QuadGate:

```powershell
python --version
git --version
python scripts/check_prereqs.py

# Standard lightweight install (core + quadgate + qg-shim CLIs)
pip install -e .

# Optional local INT8 ONNX classifier runtime
pip install -e ".[local]"

# Optional contributor / benchmark dev tools (pytest, mypy, ruff, tree-sitter-language-pack)
pip install -e ".[dev]"
```

Or with `uv`:

```powershell
uv venv --python 3.12
uv pip install -e .
```

### Connecting Your Harness

Run `quadgate init` inside the target project workspace:

```powershell
# Antigravity hooks (.agents/hooks.json)
quadgate init --harness antigravity --workspace .

# Claude Code hooks (.claude/settings.json)
quadgate init --harness claude-code --workspace .

# OpenAI Codex CLI (.codex/profile.sh + HTTP proxy 127.0.0.1:8788)
quadgate init --harness codex --workspace .

# Cursor / Windsurf / Cline MCP (.cursor/mcp.json)
quadgate init --harness mcp --workspace .
```

Add `--local` to prepare local ONNX assets and `--cartridge <name>` (`software_engineering` default, `knowledge_vault`, `financial_ops`, `legal_redline`) if switching domains.

### Managing the Persistent Local Daemon

```powershell
# Start detached background daemon (defaults: 127.0.0.1:8787 + proxy 8788)
quadgate daemon start --json

# Run foreground daemon with custom host/port/idle timeout
quadgate daemon start --foreground --port 8787 --idle-minutes 30

# Inspect daemon health, active driver, cartridge, and PVQ queue
quadgate daemon status --json
quadgate daemon verify-status --json

# Graceful stop (flushes SQLite WAL cleanly before shutdown)
quadgate daemon stop --json
```

Diagnostics, calibration, and telemetry commands:

```powershell
quadgate doctor --json
quadgate status --json
quadgate stats --json
quadgate calibrate --driver onnx_local --dataset benchmarks/calibration_gold.jsonl --method temperature_scaling
```

Configure `quadgate.toml` (see [quadgate.example.toml](../quadgate.example.toml)) under `[classifier]` (`active_driver`: `"decision1"`, `"jev"`, `"layaa"`, `"onnx_local"`, `"logprob_fallback"`, `"zero_dep"`; `fallback_driver`; `max_calibration_ece = 0.05`).

---

## 3. Pillar 3: Pass-0 Index & Storage Hygiene (`quadgate index`)

All workspace AST gists (`gists`, `gists_fts`, `gists_trigram`), bi-temporal facts (`bi_temporal_facts`), graph edges (`state_edges`), and workspace policies (`workspace_meta`) share a single SQLite WAL database (`~/.quadgate/pass0.db` by default).

### Subcommands Overview

```text
quadgate index {status, compact, evict, slice, facts} [flags]
```

Common targeting flags:
- `--db <path>`: Override `pass0.db` path (recommended for isolated/testing DBs)
- `--home <dir>`: Override QuadGate home directory (uses `<home>/pass0.db`)
- `--workspace <dir>`: Workspace root directory (defaults to `.`)
- `--json`: Emit machine-readable JSON output

### A. Inspect Storage Health (`status`)

```powershell
quadgate index status --json
```

Reports `db_path`, current `post_bytes`, per-workspace `workspace_hash`, `workspace_root`, `file_count`, `fact_count`, `edge_count`, `trigram_mode` (`bounded` / `off` / `full`), `pinned` state, and `ttl_days`.

### B. Compact Storage & Set Workspace Policy (`compact`)

Rebuilds/optimizes FTS5 tables, enforces `trigram_mode`, evicts expired state (unless `--no-evict`), migrates legacy `auto_vacuum=0` DBs to `INCREMENTAL` via `VACUUM`, steps `PRAGMA incremental_vacuum`, and truncates the WAL:

```powershell
# Pin your active repository, bound trigram size, evict >30d stale repos, and vacuum
quadgate index compact --workspace C:\path\to\repo --pin --trigram-mode bounded --json

# Aggressive footprint reduction (disables gists_trigram; relies on gists_fts prefix/exact search)
quadgate index compact --trigram-mode off --json

# Keep expired workspaces intact, only optimize FTS + vacuum free pages
quadgate index compact --no-evict --json

# Unpin a repository so future TTL passes can evict it after 30 days idle
quadgate index compact --workspace C:\path\to\old-repo --unpin --json
```

### Safe Live Backup & Compaction Runbook (Windows & Linux)

Always stop the daemon before backing up or compacting your live `~/.quadgate/pass0.db` so open SQLite WAL handles flush cleanly:

```powershell
# 1. Stop daemon to release file locks & flush WAL
quadgate daemon stop --json

# 2. Create a timestamped backup
New-Item -ItemType Directory -Force "$HOME\.quadgate\backups" | Out-Null
Copy-Item "$HOME\.quadgate\pass0.db" "$HOME\.quadgate\backups\pass0.db.$(Get-Date -Format yyyyMMdd_HHmmss).bak"

# 3. Pin active workspace(s) and compact
quadgate index compact --workspace . --pin --trigram-mode bounded --json

# 4. Restart daemon
quadgate daemon start --json
```

> **Tip on Legacy Bloated Workspaces:** Workspaces indexed before Pillar 3 retain their existing rows until they exceed their `ttl_days` (`30` days default) without access. If your `pass0.db` still holds stale test or accidentally broad root folders (such as an un-pinned home directory) younger than 30 days, run `quadgate index evict --ttl-days <days> --json` followed by `quadgate index compact --no-evict --json` (ensure active repositories are `--pin`ned first).

### C. Manual TTL Eviction (`evict`)

```powershell
# Evict unpinned workspaces idle longer than default 30 days + expired facts/edges
quadgate index evict --json

# Override TTL window (e.g. evict unpinned workspaces idle > 7 days)
quadgate index evict --ttl-days 7 --json
```

### Environment Guardrails

- `QUADGATE_MAX_INDEX_FILES` (default `2000`): Caps files walked per workspace during `AstGistIndexer` scans so indexing a parent directory cannot silently explode into tens of thousands of rows.

---

## 4. Pillar 3: Bi-Temporal Operational Facts & Anti-Poisoning (`quadgate index facts`)

`StateGraphStore` stores durable project conventions, architecture decisions, and external observations without overwriting history. Superseded or retracted facts close `valid_to_ns` rather than deleting audit history.

### Operations (`--fact-action`)

| Action | Required / Key Flags | Behavior |
| :--- | :--- | :--- |
| `query` *(default)* | `--workspace`, optional `--subject`, `--predicate` | Returns active facts (`valid_to_ns IS NULL` and not TTL-expired), split into `verified_text` and quarantined `untrusted_data_block`. |
| `upsert` | `--subject`, `--predicate`, `--text`, optional `--source-type`, `--writer-id`, `--trust-tier`, `--reviewed`, `--fact-ttl` | Screens payload via deterministic anti-poisoning rules + Jaccard (`>= 0.85`) dedup, closes prior active fact on `(workspace, subject, predicate)`, and inserts successor. |
| `retract` | `--fact-id` (or `--subject` + `--predicate`) | Closes `valid_to_ns` on active fact(s) without destroying history. |
| `as_of` | `--as-of <unix_ns>`, optional `--subject`, `--predicate` | Reproduces exact historical active facts as of `<unix_ns>`. |

Examples:

```powershell
# Record a verified architectural invariant
quadgate index facts --workspace . --fact-action upsert `
  --subject "auth_tokens" --predicate "invariant" `
  --text "JWT refresh tokens rotate once per session inside a DB transaction." `
  --source-type internal --writer-id engineer --trust-tier tier1_verified --reviewed --json

# Query currently active facts
quadgate index facts --workspace . --fact-action query --subject "auth_tokens" --json

# Point-in-time historical lookup
quadgate index facts --workspace . --fact-action as_of --as-of 1795800000000000000 --json

# Retract an obsolete fact
quadgate index facts --workspace . --fact-action retract --fact-id "<uuid>" --json
```

### Anti-Poisoning & Trust-Tier Quarantine

1. **Deterministic Rejection (`PoisonRejectionError`):** Any write matching prompt injection / instruction overrides, role-tag spoofing (`<|im_start|>`, `[SYSTEM]`, `### System:`), delimiter breakout (`[/UNTRUSTED_DATA_ONLY]`, `[/STATE_DELTA_CAPSULE]`), outbound/encoded command exfiltration (`curl`, `wget`, `powershell -enc`, decoded Base64 payloads), or `.formal/invariants.lock` / `[bypass-gates]` / tautology tampering is blocked at write time (CLI exits `1`, daemon HTTP returns `422` + `ViolationReceipt`).
2. **Untrusted Source Demotion & Escaping:** Unreviewed external sources (`external`, `web`, `github_issue`, `pr_comment`, `email`, `scrape`, etc.) automatically serialize as `tier3_untrusted_data` and render strictly inside `[UNTRUSTED_DATA_ONLY]...[/UNTRUSTED_DATA_ONLY]` with `[` and `]` escaped (`\[`, `\]`), never in verified instruction slots.
3. **Jaccard Near-Duplicate Suppression:** Re-writing essentially identical active facts on the same `(workspace_hash, subject_key)` (`>= 0.85` normalized token Jaccard similarity) deduplicates cleanly without inflating history.

---

## 5. Pillar 3: Hybrid 3-Tier Context Slicing & Tail Delta Capsules

### CLI Slicing (`quadgate index slice`)

Combines SQLite FTS5 BM25 relevance, AST `imports` edges, Git `cochange` edges (`weight > 0.40`), `miss_event` associations from self-healing file lookups, and active `bi_temporal_facts` into one deterministic candidate list (`<= 32` items):

```powershell
quadgate index slice --workspace . --query "incremental vacuum and delta capsule" --budget 2000 --max-candidates 32
quadgate index slice --workspace . --query "jwt rotation" --reindex --json
```

Three progressive packing tiers keep context compact while automatically degrading tiers when budget tightens:
- **`Full`:** Top ranked targets get semantic gist, up to `16` symbols, edge reasons, verified facts, function AST hashes/yield counts, and bounded source snippets (or `[REDACTED_TIER1_PRIVATE]` on air-gapped files).
- **`Compact`:** 1-hop structural/co-change/miss neighbors get summary gist (`<= 200` chars), up to `8` symbols, and edge reasons.
- **`Skeleton`:** Remaining relevant candidates get relative path and top `5` symbols only.

### How `GateEngine` Preserves KV Caches Across Multi-Turn Sessions

- **Turn 1 (or `compact_reset=True`):** `HybridContextSlicer` packs `[QUADGATE_CONTEXT_SLICE]` (up to `--max-candidates <= 32`) at the prompt tail and records an in-memory `SessionSnapshot` (file `mtime_ns`, `content_hash`, AST `function_hashes`, and active fact hashes).
- **Clean Turns `2..N`:** `DeltaCapsuleAssembler` checks snapshot drift in memory (`< 1 ms` typical, `< 3 ms` SLA). When unchanged, Gate 1 returns empty `ALLOW` (`0` bytes injected).
- **Mutated Turns `2..N`:** Only changed/added/deleted files or mutated/retracted facts emit one canonically sorted `[STATE_DELTA_CAPSULE]` block appended strictly at the tail of the current turn, quarantining any `tier3_untrusted_data` deltas inside `[UNTRUSTED_DATA_ONLY]`. Upstream KV prefix hashes remain byte-identical.

---

## 6. PVQ-Stack Formal Verification (Gate 5)

For critical concurrent, stateful, lock, auth, billing, or queue logic, QuadGate pairs formal specs under `specs/*.yaml` with cryptographic locks:

1. **Mandatory Triad Spec:** Every spec defines:
   - `safety_invariants` (bad states unreachable)
   - `canary_predicates` (negated healthy completion proves non-vacuity — catches deadlocked/typo guards like `S2`)
   - `liveness_predicates` (every run eventually reaches valid completion — catches non-terminal stalls like `S4`)
2. **Stage-2A Invariant Lock (`.formal/invariants.lock`):** Seals SHA-256 hashes of normalized invariants. Edits attempting to weaken or delete locked invariants without explicit `[bypass-gates]` are blocked immediately with `INV_FORMAL_LOCK_TAMPER`.
3. **Stage-2B AST Yield-Boundary Parity:** `AstGistIndexer` counts distinct non-nested concurrency/I/O yields (`await`, locks, transactions, DB/HTTP calls). Models collapsing `$k$` async yields into a single atomic step fail with `INV_ATOMICITY_COLLAPSED`.
4. **3-Line `SPEC_AUDIT.md` Contract Cards:** Summarizes each verified boundary in three lines: **(1)** Proven Law & Triad Result, **(2)** Assumed External SLAs / Preconditions, and **(3)** Explicit Out-of-Scope & SHA-256 Receipt.
5. **Cosmetic Refactor Fast-Skip:** Pure docstring/comment or sibling-function edits preserve normalized AST hashes and skip re-verification in `< 3 ms` (`$0.00`).

---

## 7. MCP Tools & Local HTTP IPC Reference

### MCP Stdio Server (`quadgate mcp`)

`McpBridgeAdapter` exposes **9** JSON-RPC 2.0 tools over stdio, forwarding via Bearer auth to a running daemon when available or falling back cleanly in-memory with identical Tier-1 air-gap and anti-poisoning parity:

| MCP Tool | Purpose | Key Input Arguments |
| :--- | :--- | :--- |
| `quadgate_context_sieve` | Gate 1 Turn-1 tail hints & KV prefix preservation | `prompt_text` *(req)*, `workspace_root`, `turn_index`, `session_id`, `candidates`, `compact_reset`, `metadata` |
| `quadgate_verify_mutation` | Gate 2 Stage-2A/2B firewall + optional Gate 3 ECC tier routing | `tool_name`, `tool_args`, `diff_text`, `touched_files`, `workspace_root`, `assigned_file_cage`, `bypass_gates`, `subagent_model`, `current_tier` |
| `quadgate_audit_completion` | Gate 4 sub-second oracle + completeness & 1-strike circuit breaker | `prompt_text`, `touched_files`, `diff_text`, `workspace_root`, `current_tier`, `strike_count`, `continuation_active`, `session_id` |
| `pvq_solve` | Run Sync Tier-1 solvers (`z3`, `python_bfs`, `fast_check`, `hypothesis`) or enqueue Tier-2 daemon jobs | `workspace_root`, `spec`/`spec_path`, `fn_name`, `tier` (`sync_tier1`/`async_tier2`), `solver`, `budget_ms` |
| `pvq_check_invariants` | Check `.formal/invariants.lock` SHA-256 parity, AST yield parity, and `SPEC_AUDIT.md` | `workspace_root`, `target_path`/`spec_path`, `proposed_text`, `code_text`/`code_path`, `bypass_gates`, `check_spec_audit` |
| `pvq_triage_trace` | Render deterministic $O(V + E)$ Mermaid statecharts & classify AST drift | `workspace_root`, `triad_result`/`state_graph`/`counterexample_trace`, `diagram_type` (`flowchart`/`stateDiagram-v2`), `run_triage` |
| `quadgate_context_slice` | Pillar 3 3-tier token-budget context slice (`Full`/`Compact`/`Skeleton`) | `query` *(req)*, `workspace_root`, `token_budget` (default `2000`), `max_candidates` (`1..32`, default `32`) |
| `quadgate_state_facts` | Bi-temporal fact CRUD (`query`, `upsert`, `retract`, `as_of`) with anti-poisoning | `action`, `workspace_root`, `subject_key`, `predicate`, `fact_text`, `source_type`, `writer_id`, `trust_tier`, `reviewed`, `fact_id`, `as_of_ns`, `ttl_seconds`, `include_untrusted` |
| `quadgate_index_maintain` | Pass-0 index stats, bounded compaction, and TTL eviction | `action` (`status`/`compact`/`evict`), `workspace_root`, `ttl_days_override`, `trigram_mode`, `pinned`, `evict_ttl` |

### Localhost Daemon HTTP Endpoints (`127.0.0.1:8787`)

All non-health routes enforce Bearer authentication using the `0600`-mode token at `~/.quadgate/run.token`:

- **Core Gates & Lifecycle:** `GET /v1/health`, `GET /v1/stats`, `POST /v1/evaluate`, `POST /v1/shutdown`
- **PVQ Verification Engine:** `GET /v1/pvq/verify-status`, `POST /v1/pvq/enqueue`, `POST /v1/pvq/solve`, `POST /v1/pvq/check-invariants`, `POST /v1/pvq/triage-trace`
- **Pillar 3 State Graph & Hygiene:**
  - `POST /v1/index/slice` -> `{status, bundle, rendered_text, cloud_egress_allowed}`
  - `POST /v1/index/facts` -> `{status, action, ...}` (returns **HTTP `422`** with `violation_receipt` on `PoisonRejectionError`)
  - `POST /v1/index/maintain` -> `{status, action, report, evicted?}`

---

## 8. Reproducible Benchmarks & Troubleshooting

### Running Benchmarks Offline

```powershell
# Reproducible dry-replay Gate 1-4 coding + knowledge benchmark
quadgate bench --dry-replay

# PVQ-Stack S1-S10 + Conformal Calibration benchmark (writes benchmarks/reports/PVQ_BENCHMARK_REPORT.md)
quadgate bench --suite pvq --json

# Pillar 3 End-to-End State Graph & Storage Hygiene benchmark (writes benchmarks/reports/PILLAR3_BENCHMARK_REPORT.md)
quadgate bench --suite pillar3 --json
```

All Pillar 3 and PVQ benchmark suites use isolated `TemporaryDirectory()` / `tmp_path` SQLite fixtures and **never touch live `~/.quadgate/pass0.db`**.

### Troubleshooting Quick Reference

| Symptom | Cause | Fix |
| :--- | :--- | :--- |
| Windows `PermissionError` or `database is locked` on `pass0.db` | Running daemon or agent hook still holds WAL handle | Run `quadgate daemon stop` immediately prior to copying/compacting `pass0.db`, and close `SqliteFtsStore` / `StateGraphStore` cleanly in Python scripts. |
| `pass0.db` keeps large disk size after `compact` | Existing workspaces are still younger than default `ttl_days=30`, or include an accidentally indexed root directory (`C:\Users\...`) | Inspect with `quadgate index status --json`, `--pin` active repos, and run `quadgate index evict --ttl-days <N>` + `quadgate index compact --no-evict`. |
| Gate 2 blocks edit on locked invariant | Attempted modification to locked invariant in `.formal/invariants.lock` | Revert invariant weakening or explicitly apply approved `[bypass-gates]` contract update workflow (`pvq-maintain`). |
| Firewall differences (`assistant` vs `strict`) | `assistant` firewall honors Antigravity `nonWorkspaceFileAccessPolicy` with `ask`/`force_ask`; `strict` hard-denies out-of-workspace and `.env` operations | Verify active firewall mode in plugin config / environment (`QUADGATE_FIREWALL_MODE`) before delegating cross-workspace work. |
