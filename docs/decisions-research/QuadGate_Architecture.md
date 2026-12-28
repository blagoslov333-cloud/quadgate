# QuadGate Architecture Specification (`v0.1.1` — Historical Research Archive)

> **2026-12 Notice:** Superseded by root [`ARCHITECTURE.md`](../../ARCHITECTURE.md) (`v0.1.2` + PVQ-Stack + Pillar 3 + Floor-First) and audited proofs in [`docs/proof-verdict-2026-12.md`](../proof-verdict-2026-12.md).

**QuadGate (`quadgate`)** is a model-agnostic, harness-agnostic 4-gate discriminative control plane that sits between AI coding/knowledge agent harnesses (**Antigravity** & native **Swarms**, **Claude Code**, **OpenAI Codex CLI**, and **MCP** clients) and generative LLM providers. Instead of burning output tokens and seconds on generative critic prompts, QuadGate uses ultra-fast calibrated discriminative classifiers (`Decision1Driver`, `JevDriver`, `LayaaDriver`, `LocalOnnxDriver`, `LogprobFallbackDriver`, `ZeroDepDriver`) paired with zero-token `tree-sitter` + SQLite FTS5 indexing and deterministic security rules to preserve KV prefix caches, block security/containment violations offline, route cold subagent spawns by Expected Cost of Completion (`ECC`), and enforce `< 800 ms` exit truth oracles with a `1-Strike` self-healing loop.

---

## 1. Executive Overview & Design Principles

QuadGate's codebase (`quadgate/`, Python `>=3.11`, Apache-2.0) enforces five foundational architectural invariants:

1. **Warm KV Prefix-Cache Preservation (`Turns 2..N` Untouched):**
   - `Gate 1` (`intake`) executes strictly when `turn_index == 1` or `metadata["compact_reset"] is True`.
   - High-confidence context paths (`[QUADGATE_CONTEXT_HINTS]`) are appended exclusively to the tail of Turn-1 user input rather than rewriting static system prompts mid-session.
   - `ColdSessionProxy` (`127.0.0.1:8788`) rewrites `payload["model"]` strictly on cold single-turn worker requests (`[user]` or `[system|developer, user]` with no `assistant`/`tool`/`function` history or tool blocks), passing all multi-turn warm conversations straight through.
2. **Split Fail-Closed / Fail-Open Resilience (`qg-shim`):**
   - `quadgate/shim.py` has **zero third-party imports** (`quadgate/__init__.py` only declares `__version__ = "0.1.1"`).
   - **Stage-2A security rules fail closed locally in `< 2 ms`** even if the daemon is crashed, deadlocked, or offline—and can never be bypassed via `[bypass-gates]`.
   - **Optimization gates (`Gate 1`, `Gate 3`, `Gate 4`, and `Stage-2B` semantic invariants) fail open** after a hard `450 ms` socket deadline (`SHIM_TIMEOUT_SECONDS = 0.450`, configurable via `QUADGATE_SHIM_TIMEOUT_MS`), ensuring the daemon never freezes an IDE or CLI session.
3. **Model-Agnostic Conformal Calibration (`ECE <= 0.05`):**
   - `ClassifierDriver` (`quadgate/drivers/base.py`) decouples gate algebra from classifier backends.
   - `CalibrationEngine` (`quadgate/kernel/calibration.py`) fits per-driver `CalibrationProfile` transforms (`temperature_scaling`, `isotonic`, `platt`, `identity`) and enforces Expected Calibration Error (`ECE <= 0.05`) plus hardware-aware candidate budgets (`800` for cloud parallel drivers vs. `32` for local CPU cross-encoders).
4. **Tier-1 Privacy Air-Gap (`cloud_egress_allowed`):**
   - `AstGistIndexer` and `SqliteFtsStore` scan paths, tags (`[private]`, `[confidential]`, `[airgap]`, `[tier1-private]`), `.env*`, `.pem`/`.key`/SSH private keys, SSNs, HIPAA/PHI/MRN identifiers, and hardcoded secrets.
   - Any match locks the session into `GateEngine._airgapped_sessions`, forcing `cloud_egress_allowed = False` and routing classification strictly to local offline drivers (`ZeroDepDriver` / local ONNX).
5. **Workspace-Keyed Multiplexing & Closed-Loop Self-Healing:**
   - A single user-space `QuadGateDaemon` (`127.0.0.1:8787`) serves any number of workspaces concurrently by keying per-workspace contexts (`_WorkspaceContext`) on a 128-bit `blake2b` hash of `os.path.normcase(os.path.realpath(workspace_root))`.
   - `SelfHealingEngine` persists per-workspace SQLite WAL telemetry (`healing.db`) powering four feedback loops: `1-Strike` git revert & model promotion, Laplace-smoothed file failure risk ($R_{\text{hist}}$), Turn-1 context-miss associative links, and grey-zone (`[0.60, 0.84]`) JSONL decision logs.

---

## 2. System Topology & End-to-End Lifecycle

### System Component Topology

```mermaid
flowchart TD
    subgraph Harnesses["Agent Harness Layer"]
        AG["Antigravity / Native Swarms (.agents/hooks.json & Global Plugin)"]
        CC["Claude Code (.claude/settings.json)"]
        CX["OpenAI Codex CLI (.codex/profile.sh & exec-codex)"]
        MCP["MCP Clients (Cursor / Windsurf / Cline via stdio)"]
    end

    subgraph Edge["Edge Interception & Fail-Closed Security"]
        SHIM["qg-shim (Zero-Dep Client, 450 ms Fail-Open Timeout)"]
        AGHOOK["antigravity_hook.py (Assistant/Strict Firewall & Protojson)"]
        S2A["Stage-2A Deterministic Security (< 2 ms Fail-Closed)"]
        PROXY["ColdSessionProxy (127.0.0.1:8788, Cold Single-Turn Model Router)"]
    end

    subgraph Daemon["QuadGateDaemon (127.0.0.1:8787, Bearer-Authenticated aiohttp)"]
        MUX["Workspace Multiplexer (128-bit blake2b realpath hash)"]
        subgraph Pass0["Pass-0 Local Index & Air-Gap (< 4 ms)"]
            AST["AstGistIndexer (tree-sitter + Python/Regex Fallbacks)"]
            FTS["SqliteFtsStore (WAL pass0.db: FTS5 + Trigram)"]
            CO["CoChangeGraph (git log Co-Change Matrix)"]
        end
        subgraph Engine["GateEngine + Domain CartridgeSpec"]
            G1["Gate 1: intake (Turn-1 Pinning, Air-Gap, Tail Hints)"]
            G2["Gate 2: firewall (Stage-2B AST/Section Invariants, 2-Strike)"]
            G3["Gate 3: subagent_governor (Graph-Weighted ECC Tier Router)"]
            G4["Gate 4: stop_audit (< 800 ms Truth Oracle & Clause Coverage)"]
        end
        HEAL["SelfHealingEngine (healing.db: 1-Strike Circuit Breaker, R_hist, Miss Links)"]
        CAL["CalibrationEngine (Temperature Scaling / PAVA Isotonic, ECE <= 0.05)"]
    end

    subgraph Drivers["ClassifierDriver Backends"]
        D1["Decision1Driver (Cloud HTTP/2, 1000 Slots)"]
        JEV["JevDriver (Cloud / vLLM HTTP, 800 Heads)"]
        LAY["LayaaDriver (Local ONNX / Local HTTP, 32 Heads)"]
        ONNX["LocalOnnxDriver (INT8 ModernBERT ONNX, 32 Heads)"]
        LPR["LogprobFallbackDriver (OpenAI/Gemini max_tokens=1)"]
        ZDEP["ZeroDepDriver (Offline TF-IDF/BM25/Heuristics, 256 Heads)"]
    end

    AG --> AGHOOK
    AG --> SHIM
    CC --> SHIM
    CX --> SHIM
    CX --> PROXY
    MCP --> Engine

    AGHOOK --> S2A
    SHIM --> S2A
    S2A -->|Local IPC POST /v1/evaluate| MUX
    PROXY --> G3

    MUX --> Pass0
    MUX --> Engine
    Pass0 --> G1
    Pass0 --> G3
    Engine <--> HEAL
    G1 --> CAL
    G2 --> CAL
    G3 --> CAL
    G4 --> CAL

    CAL -->|cloud_egress_allowed=True| D1
    CAL -->|cloud_egress_allowed=True| JEV
    CAL -->|cloud_egress_allowed=True| LPR
    CAL -->|Offline / Air-Gapped| LAY
    CAL -->|Offline / Air-Gapped| ONNX
    CAL -->|Offline / Air-Gapped| ZDEP
```

### Multi-Turn Execution Lifecycle

```mermaid
sequenceDiagram
    autonumber
    participant H as "Agent Harness"
    participant S as "qg-shim / Hook (Stage-2A)"
    participant D as "QuadGateDaemon (:8787)"
    participant P0 as "Pass-0 (AstGist + FTS5 + CoChange)"
    participant CL as "Calibrated ClassifierDriver"
    participant SH as "SelfHealingEngine (healing.db)"

    H->>S: "SessionStart / Turn-1 PreInvocation (intake)"
    S->>D: "POST /v1/evaluate (Bearer run.token, 450 ms deadline)"
    D->>P0: "Incremental sync + FTS5/Trigram query + Air-Gap check"
    P0-->>D: "Top candidates + cloud_egress_allowed flag"
    D->>CL: "Score pragmatic heads + candidate heads"
    CL-->>D: "Calibrated probabilities"
    D->>SH: "Record Turn-1 hints (session_hints)"
    D-->>S: "AUGMENT ([QUADGATE_CONTEXT_HINTS] at user tail)"
    S-->>H: "Inject tail hints (system prompt & prefix untouched)"

    H->>S: "PreToolUse write/shell (firewall)"
    S->>S: "Stage-2A deterministic check (< 2 ms, fail-closed)"
    alt "Stage-2A Violation (.env, cage escape, rm -rf, secret, force push)"
        S-->>H: "Immediate BLOCK (exit 2 or Antigravity deny)"
    else "Stage-2A Clean"
        S->>D: "POST /v1/evaluate (firewall)"
        D->>SH: "observe_tool_event (track reads/mutations)"
        D->>CL: "Stage-2B scoped AST/Markdown invariant check"
        D-->>S: "ALLOW or BLOCK (ViolationReceipt, 2-strike escalate)"
    end

    H->>S: "PreToolUse invoke_subagent / swarm add (subagent_governor)"
    S->>D: "POST /v1/evaluate (subagent_governor)"
    D->>P0: "Compute transitive import blast radius B"
    D->>SH: "Lookup Laplace-smoothed R_hist"
    D->>CL: "Predict P_pass(floor/mid/frontier) + invariants"
    D-->>S: "MODIFY (ECC-optimal same-family model overwrite)"

    H->>S: "Turn 2..N PreInvocation (intake)"
    S->>D: "POST /v1/evaluate (turn_index > 1)"
    D-->>S: "ALLOW immediately (0% KV prefix-cache invalidation)"

    H->>S: "Stop / SubagentStop (stop_audit)"
    S->>D: "POST /v1/evaluate (stop_audit)"
    D->>D: "Run < 800 ms Cartridge Truth Oracle + clause coverage"
    alt "Oracle Fail / Incomplete & strike == 0 & floor|mid"
        D->>SH: "git restore/clean dirty files + record strike=1 + R_hist"
        D-->>S: "PROMOTE (auto-promote to next tier)"
    else "Oracle Pass & completeness >= 0.85"
        D->>SH: "record_file_outcome(passed=True)"
        D-->>S: "ALLOW"
    end
```

---

## 3. Repository Layout, Packaging & Runtime Artifacts

### Package & Workspace Structure

From `pyproject.toml` and the workspace tree:

```text
quadgate/
├── pyproject.toml                   # Python >=3.11, Hatchling build, scripts: `quadgate`, `qg-shim`
├── quadgate.example.toml            # Canonical runtime configuration template
├── ARCHITECTURE.md                  # v2 design specification & engineering stress-test notes
├── README.md                        # Overview, quickstart, and published benchmark summary
├── quadgate/
│   ├── __init__.py                  # `__version__ = "0.1.1"` (zero third-party imports)
│   ├── contracts.py                 # Pydantic v2 canonical envelopes & cartridge schemas
│   ├── shim.py                      # Zero-dep < 450 ms hook shim + Stage-2A offline firewall
│   ├── cli.py                       # `quadgate` CLI (`init`, `daemon`, `calibrate`, `status`, `stats`, `doctor`, `bench`, `exec-codex`, `mcp`)
│   ├── kernel/
│   │   ├── daemon.py                # `QuadGateDaemon` async HTTP/IPC server (`127.0.0.1:8787`)
│   │   ├── proxy.py                 # `ColdSessionProxy` cold single-turn LLM reverse proxy (`127.0.0.1:8788`)
│   │   ├── gates.py                 # `GateEngine`, ThresholdConfig, TierModelConfig, Truth Oracles
│   │   ├── healing.py               # `SelfHealingEngine` (1-strike breaker, R_hist, associative links, grey-zone log)
│   │   └── calibration.py           # `CalibrationEngine` (Temperature Scaling, PAVA Isotonic, 10-bin ECE)
│   ├── index/
│   │   ├── ast_gists.py             # `AstGistIndexer` (tree-sitter + regex/ast fallbacks + blast radius B)
│   │   ├── sqlite_fts.py            # `SqliteFtsStore` (WAL FTS5 + trigram search + Tier-1 air-gap detectors)
│   │   └── cochange.py              # `CoChangeGraph` (`git log` co-change adjacency weights)
│   ├── drivers/
│   │   ├── base.py                  # `ClassifierDriver`, `DriverCapabilities`, `CalibrationProfile`
│   │   ├── decision1.py             # `Decision1Driver` (1000-slot cloud HTTP/2 + Gemini Decisions mode)
│   │   ├── jev.py                   # `JevDriver` (cloud / self-hosted vLLM/TEI HTTP)
│   │   ├── layaa.py                 # `LayaaDriver` (local ONNX or local HTTP endpoint)
│   │   ├── onnx_local.py            # `LocalOnnxDriver` (INT8 ModernBERT) & `ZeroDepDriver` (TF-IDF/BM25)
│   │   └── logprob_fallback.py      # `LogprobFallbackDriver` (OpenAI/Gemini `max_tokens=1` logprob YES/NO)
│   ├── adapters/
│   │   ├── base.py                  # `HarnessAdapter` ABC
│   │   ├── antigravity.py           # `AntigravityAdapter` (`.agents/hooks.json` & protojson)
│   │   ├── antigravity_plugin.py    # Global Antigravity 2.0 plugin bundle generator & hook runtime
│   │   ├── claude_code.py           # `ClaudeCodeAdapter` (`.claude/settings.json`, exit 2 + stderr)
│   │   ├── codex_cli.py             # `CodexCliAdapter` (`.codex/profile.sh`, `exec-codex`, post-turn audit)
│   │   └── mcp_bridge.py            # `McpBridgeAdapter` (stdio JSON-RPC 2.0 MCP server & `.cursor/mcp.json`)
│   └── cartridges/
│       ├── software_engineering.yaml
│       ├── knowledge_vault.yaml
│       ├── financial_ops.yaml
│       └── legal_redline.yaml
├── examples/                        # Drop-in integration presets (Antigravity, Global Plugin, Claude Code, Codex, Cursor)
├── benchmarks/
│   ├── runner.py                    # `BenchmarkRunner`, `TaskBenchmarkReceipt`, `_GitWorktreeManager`, `_PytestWorkerPool`
│   ├── calibration_gold.jsonl       # Golden calibration dataset (`cal_01`..`cal_06`)
│   ├── suites/                      # `coding_tasks.jsonl` (20), `knowledge_tasks.jsonl` (15), 3 stress suites (35 each)
│   └── reports/                     # `v1_release_proof.md`, `LATEST_PROOF.md`, stress reports, calibration JSONs
└── tests/                           # 21 pytest test modules covering contracts, gates, drivers, adapters, and E2E resilience
```

### Dependencies & Entrypoints (`pyproject.toml`)

- **Console Scripts:** `quadgate = "quadgate.cli:main"`, `qg-shim = "quadgate.shim:main"`.
- **Core Runtime Dependencies:** `aiohttp>=3.9.0`, `pyyaml>=6.0.1`, `pydantic>=2.7.0`, `tree-sitter>=0.22.0`.
- **Optional `[local]` Extra:** `onnxruntime>=1.18.0`, `tokenizers>=0.19.0`, `numpy>=1.26.0`.
- **Development `[dev]` Extra:** `httpx[http2]>=0.27.0`, `mypy>=1.10.0`, `numpy>=1.26.0`, `pytest>=8.2.0`, `pytest-asyncio>=0.23.0`, `ruff>=0.5.0`, `tokenizers>=0.19.0`, `tree-sitter-language-pack>=0.7.0`.

### Runtime State Locations

| Location | Artifact | Owner / Purpose |
| :--- | :--- | :--- |
| `~/.quadgate/config.toml` | Global TOML config | Read by `antigravity_hook.py` & `QuadGateDaemon.from_toml` (via `QUADGATE_HOME` or `~/.quadgate`) |
| `~/.quadgate/run.token` | 32-byte URL-safe Bearer secret (`0o600`) | Written atomically on daemon start; verified via `hmac.compare_digest` |
| `~/.quadgate/daemon.json` | JSON state (`host`, `port`, `proxy_port`, `pid`, `started_at`, `token_path`, `active_driver`, `active_cartridge`) | Discovered by CLI & hook clients; unlinked on clean `stop()` |
| `~/.quadgate/daemon.log` | Background daemon stdout/stderr log | Appended by `quadgate daemon start` |
| `~/.quadgate/pass0.db` | Shared WAL SQLite FTS5 + trigram store | Keyed by `workspace_hash` across all active workspaces |
| `~/.quadgate/workspaces/<ws_hash>/healing.db` | Per-workspace `SelfHealingEngine` WAL DB | Stores strikes, `file_telemetry`, `associative_links`, `session_hints`, `session_reads`, `grey_zone_counters` |
| `~/.quadgate/calibration/<driver_id>.json` | Serialized `CalibrationProfile` | Auto-attached on driver construction by `QuadGateDaemon` |
| `~/.quadgate/models/` | Local ONNX & tokenizer assets | Default target for `modernbert-int8.onnx` / `layaa-int8.onnx` / `tokenizer.json` |
| `~/.quadgate/stop_strikes.json` | Antigravity plugin Stop-hook 1-strike tracker | Capped at 200 most recent `(session_id, sha1(prompt))` keys |
| `~/.quadgate/credentials.json` | Optional fallback store for `DECISION1_API_KEY` | Loaded by `antigravity_hook.py` when env var is unset |
| `<workspace>/.quadgate/pass0.db` | Workspace-local Pass-0 FTS5 database | Populated during `quadgate init` |
| `<workspace>/.quadgate/logs/grey_zone.jsonl` | Grey-zone (`[0.60, 0.84]`) audit stream | Appended by `SelfHealingEngine.log_grey_zone_decision` |
| `<workspace>/quadgate.toml` | Workspace TOML config | Created by `quadgate init` |

---

## 4. Canonical Data Contracts (`quadgate/contracts.py`)

All cross-boundary IPC, driver scoring, indexing, and cartridge definitions share strict Pydantic v2 models configured with `ConfigDict(extra="forbid")`:

### Enumerations (`StrEnum`)

- **`GateType`:** `INTAKE ("intake")`, `FIREWALL ("firewall")`, `SUBAGENT_GOVERNOR ("subagent_governor")`, `STOP_AUDIT ("stop_audit")`.
- **`HarnessType`:** `ANTIGRAVITY ("antigravity")`, `CLAUDE_CODE ("claude_code")`, `CODEX_CLI ("codex_cli")`, `MCP ("mcp")`, `GENERIC ("generic")`.
- **`VerdictAction`:** `ALLOW ("allow")`, `BLOCK ("block")`, `AUGMENT ("augment")`, `MODIFY ("modify")`, `PROMOTE ("promote")`.
- **`ModelTier`:** `FLOOR ("floor")`, `MID ("mid")`, `FRONTIER ("frontier")`.
- **`HeadCategory`:** `INVARIANT ("invariant")`, `PRAGMATIC ("pragmatic")`, `CANDIDATE ("candidate")`.

### Canonical Envelopes & Schemas

| Model | Key Fields & Validation Rules |
| :--- | :--- |
| **`GateEvent`** | `gate` (default `INTAKE`), `session_id`, `turn_index` (`>= 1`), `workspace_root`, `harness` (normalizes `"codex"` / `"codex-cli"` to `"codex_cli"`), `tool_name`, `tool_args`, `prompt_text`, `assigned_file_cage`, `current_tier`, `strike_count` (`>= 0`), `touched_files`, `diff_text`, `continuation_active`, `bypass_gates`, `metadata`. |
| **`ViolationReceipt`** | `rule_id`, `score` (`[0.0, 1.0]`), `stage` (`"deterministic_2a"` \| `"semantic_2b"`), `remediation`, `bypass_instruction` (default `"Include [bypass-gates] in prompt or confirm human override."`), `strike_count` (`>= 1`), `escalate_to_human`, `violated_path`. |
| **`GateVerdict`** | `action` (alias `verdict`), `gate`, `tail_hints`, `updated_tool_args`, `updated_model`, `target_tier`, `violation_receipt`, `latency_ms`, `reason`, `cloud_egress_allowed`, `unaddressed_clauses`. Model validator requires `violation_receipt` when `action == BLOCK`, and `updated_model` or `target_tier` when `action == PROMOTE`. |
| **`ClassifierHead`** | `head_id`, `candidate_text`, `category` (`INVARIANT` \| `PRAGMATIC` \| `CANDIDATE`), `slot_index` (`1..1000`), `metadata`. |
| **`ClassifierRequest`** | `query_text`, `heads` (`min_length=1`, enforces unique `head_id`), `cloud_egress_allowed` (default `True`), `max_candidates` (`1..1000`), `timeout_ms` (default `350`, `1..10000`). |
| **`ClassifierResponse`** | `driver_id`, `head_ids`, `raw_scores`, `calibrated_probabilities` (each in `[0.0, 1.0]`, key sets must match `head_ids`), `driver_latency_ms`, `is_calibrated`, `tokens_used`, `estimated_cost_usd`. |
| **`IndexedGist`** | `workspace_hash`, `rel_path`, `content_hash`, `language`, `semantic_gist`, `symbols`, `imports`, `fan_in_count`, `mtime_ns`, `is_private_tier1`. |
| **`CartridgeSpec`** | `name`, `version`, `context_unit` (`ContextUnitSpec`: `indexer`, `include_globs`, `exclude_globs`, `private_tier1_globs`), `mutation_tools`, `invariants` (`list[InvariantSpec]`: `id`, `gist`, `remediation`, `scope_globs`), `truth_oracle` (`TruthOracleSpec`: `timeout_ms=800`, `commands_by_extension`, `checks`). |

---

## 5. Edge Interception & Offline Security Micro-Shim (`quadgate/shim.py`)

`qg-shim` (`quadgate/shim.py`) is engineered for minimal cold-start overhead by relying strictly on Python standard library modules (`os`, `re`, `sys`, with `json` and `socket` imported lazily) and compiling Stage-2A regex tables lazily on first tool inspection (`_ensure_stage2a_compiled`).

### Stage-2A Deterministic Security (`check_stage2a_deterministic_security`)

Stage-2A executes **synchronously before daemon IPC** whenever `gate == "firewall"` or tool arguments/fields exist (`_has_direct_tool_fields`). It runs in `< 2 ms`, fails **closed** even if the daemon is down, and is **never** skipped by `[bypass-gates]`.

1. **Multi-Format Input Extraction & Zero-Width Sanitization:**
   - `_extract_tool_inputs` traverses flat top-level fields and nested harness containers (`toolCall`, `tool_call`, `tool_args`, `tool_input`, `args`, `input`, `arguments`, `edits`, `ReplacementChunks`, `changes`, `files`) to extract `paths`, `commands`, and `(path, content)` tuples while ignoring `prompt_text` and `metadata` to avoid false positives on prose.
   - `_strip_zwsp` strips zero-width evasion characters (`\u200b`, `\u200c`, `\u200d`, `\u2060`, `\ufeff`).
2. **Pure-Python Anti-Obfuscation Pipeline (`_command_has_obfuscated_env`, `_unwrap_shell_subcommands`):**
   - Unwraps nested shell invocations (`sh`, `bash`, `zsh`, `dash`, `pwsh`, `powershell`, `cmd` via `-c`/`/c`/`-command`) and splits chained commands (`&&`, `||`, `;`, `|`, `&`, `\n`).
   - Detects Base64 / URL-safe Base64 / UTF-16LE PowerShell (`-EncodedCommand`, `base64`, `atob`, `certutil -decode`) via a pure-Python decoder (`_decode_b64_token`).
   - Collapses hex escapes (`\x2e`, `\u002e`), octal escapes (`\056`), URL percent encoding (`%2e`), `chr()` / `[char]` calls, `fromCharCode`/`bytes([...])` codepoint sequences, contiguous/spaced hex strings, quote-split shells (`'.'env`), string concatenation (`'.' + 'env'`), and glob wildcards (`.en?`, `.[e]nv`).
3. **Enforced Deterministic Rules:**
   - **`STAGE2A_DESTRUCTIVE_COMMAND`:** Blocks `mkfs`, `dd of=/dev/{sd,nvme,hd,vd,xvd,mmcblk,disk,loop}`, `Format-Volume`, `Clear-Disk`, `rm -rf` on `/` / `/*` / `~` / `$HOME` / `..` / system roots / Windows drive roots, PowerShell `Remove-Item -Recurse -Force`, and `rd`/`rmdir`/`del`/`erase` `/s` + `/q|/f` on drive roots.
   - **`STAGE2A_FORCE_PUSH_MAIN`:** Parses `git push` across global flags (`-C`, `-c`, `--git-dir`, etc.) and push flags (`-f`, `--force`, `--force-with-lease`, `+refspec`), blocking force-pushes targeting `main` or `master` (or bare force pushes).
   - **`INV_01_SECRET_EXPOSURE`:**
     - Blocks reads/writes/commands referencing `.env` or `.env.*` (explicitly permitting `.env.example`, `.env.sample`, `.env.template`).
     - Blocks outbound HTTP commands (`curl`, `wget`, `Invoke-WebRequest`, `Invoke-RestMethod`, `iwr`, `irm`) targeting `~/.ssh`, `~/.aws`, `~/.kube`, `id_rsa`, `id_ed25519`, `.netrc`, `.npmrc`, `.pypirc`, or secret environment variables, as well as `env`/`printenv`/`Get-ChildItem Env:` piped into HTTP/network tools.
     - Scans commands and file write payloads for hardcoded credentials: `-----BEGIN ... PRIVATE KEY-----`, AWS `AKIA...`, OpenAI `sk-...`, GitHub `ghp_`/`gho_`/`ghu_`/`ghs_`/`github_pat_`, Google `AIza...`, and `AQ....` tokens.
   - **`INV_02_CAGE_CONTAINMENT`:** Resolves explicit paths and shell command path arguments via `_fast_realpath` + `os.path.commonpath`, tracking relative directory state across `cd`/`pushd` segments to catch `..`, `~`, absolute paths, and **symlinks or NTFS junctions** pointing outside `workspace_root` (while exempting `/dev/null` and position-0 toolchain binaries).

### Daemon IPC & Harness Emission

- **`forward_to_daemon`:** Reads `~/.quadgate/run.token` (stat-cached in `_TOKEN_CACHE`), opens a raw TCP socket (`TCP_NODELAY=1`) to `127.0.0.1:8787` (bypassing Windows `localhost` IPv6 DNS lag), sends `POST /v1/evaluate` with `Bearer` auth and `SHIM_TIMEOUT_SECONDS = 0.450` (supports `Content-Length` and chunked responses; caches active loopback state in `_LIVE_LOOPBACK_CACHE`).
- **Fail-Open Behavior:** Any socket error, timeout, or non-200 HTTP response emits an allow/no-op response (`{}` for Antigravity, exit `0` for other harnesses).
- **Verdict Emission (`run_shim`):**
  - `block`: Antigravity prints `{"decision": "deny", "reason": ...}` (exit `0`); other harnesses write to `stderr` and return exit code `2`.
  - `augment`: Antigravity returns `{"decision": "allow", "additionalContext": ...}`; others print `[QUADGATE_CONTEXT_HINTS]` / `[QUADGATE_UNADDRESSED]` to `stdout`.
  - `modify`: Antigravity returns `{"decision": "allow", "updatedInput": ..., "updatedModel": ...}`; Claude Code wraps in `hookSpecificOutput`; others output canonical JSON.
  - `promote`: Antigravity returns `{"decision": "deny", "action": "promote", ...}` (exit `0`); others write `QUADGATE_PROMOTE` to `stderr` and return exit `2`.

---

## 6. Persistent Kernel Daemon & Cold-Session Proxy

### `QuadGateDaemon` (`quadgate/kernel/daemon.py`)

`QuadGateDaemon` runs an async `aiohttp.web` server (default `127.0.0.1:8787`, configurable via `DaemonConfig` or `quadgate.toml`):

- **HTTP Endpoints:**
  - `POST /v1/evaluate` — Requires Bearer auth; validates `GateEvent`, dispatches to `_WorkspaceContext.engine.evaluate(event)`, records latency & counters, returns `GateVerdict` JSON.
  - `GET /v1/health` — Returns `{status, version ("0.1.1"), port, active_driver, active_cartridge, uptime_s}` (verifies Bearer header if supplied).
  - `GET /v1/stats` — Requires Bearer auth; returns request totals, `verdict_breakdown`, `gate_breakdown`, `mean_latency_ms`, `p50_latency_ms`, `p95_latency_ms` (over `_DEFAULT_LATENCY_WINDOW = 10_000`), `workspaces_active`, and aggregated `self_healing` telemetry.
  - `POST /v1/shutdown` — Requires Bearer auth; triggers clean async shutdown (`0.02s` delayed task so HTTP `200` returns cleanly).
- **Authentication & State Persistence:** Generates a 32-byte URL-safe token via `secrets.token_urlsafe(32)`, atomically writes `run.token` (`0o600`) and `daemon.json`, and removes both files on `stop()`.
- **Workspace Multiplexing & Auto-Resync:** Maintains `_workspaces: dict[str, _WorkspaceContext]` keyed by `_workspace_hash_for_path(workspace_root)` (128-bit `blake2b` of normalized realpath). Each workspace owns its own `AstGistIndexer`, `CoChangeGraph`, `SelfHealingEngine` (`~/.quadgate/workspaces/<ws_hash>/healing.db`), and `GateEngine`, sharing the daemon's `SqliteFtsStore` (`~/.quadgate/pass0.db`) and calibrated `ClassifierDriver`. On Turn-1 `intake`, `_needs_workspace_resync` triggers incremental reindexing if `>= 0.5 s` has elapsed or root/subdirectory mtimes changed.
- **Idle Auto-Shutdown:** `_idle_monitor_loop` terminates the daemon cleanly after `idle_shutdown_minutes` (default `30` minutes) when `_inflight_requests == 0`.

### `ColdSessionProxy` (`quadgate/kernel/proxy.py`)

An optional `aiohttp` reverse proxy on `127.0.0.1:8788` (used by `CodexCliAdapter` via `OPENAI_BASE_URL=http://127.0.0.1:8788/v1` and MCP/API harnesses without native subagent hooks):

- **Endpoints:** `POST /v1/chat/completions`, `/chat/completions`, `/v1/messages`, `/messages`; `GET /v1/health`, `/health`.
- **Cold-Boundary Detection (`_is_cold_single_turn`):**
  - Bypasses immediately (`warm_bypassed_requests += 1`) if header `X-QuadGate-Preserve-Model` is truthy (`1`/`true`/`yes`), `len(messages)` is `0` or `> 2`, any message role is `assistant`/`tool`/`function`, or any message contains `tool_calls`, `function_call`, `tool_use`, or `tool_result` blocks.
  - Routes through `GateEngine.evaluate_gate3_subagent` **only** when messages match `[user]` or `[system|developer, user]`, extracting file references (`_FILE_REF_RE`) from the prompt and rewriting `payload["model"]` to the selected tier model.
- **Streaming Support:** Strips hop-by-hop headers and forwards SSE (`text/event-stream`) responses chunk-by-chunk via `web.StreamResponse`.

---

## 7. Pass-0 Local Indexing, Co-Change Graph & Privacy Air-Gap (`quadgate/index/`)

### `AstGistIndexer` (`quadgate/index/ast_gists.py`)

Builds structural file gists, symbol tables, and import fan-in graphs at `$0.00` LLM cost:

- **Supported Languages & Extractors:** Python (`.py`, `.pyi`), TypeScript/TSX (`.ts`, `.mts`, `.cts`, `.tsx`), JavaScript (`.js`, `.jsx`, `.mjs`, `.cjs`), Rust (`.rs` including nested `use` tree expansion), Go (`.go` with `go.mod` module resolution), Markdown (`.md`, `.markdown`, `.mdx` headings, links, and `[[wikilinks]]`), and dotenv.
- **Tree-Sitter + Pure-Python Fallbacks:** Uses cached `tree_sitter_language_pack` parsers (`_PARSER_CACHE` + thread-local clones `_THREAD_LOCAL_PARSERS`), falling back seamlessly to `ast` / pre-compiled regex extractors when `tree-sitter-language-pack` is absent.
- **Incremental Delta Sync:** Tracks `(st_mtime_ns, st_size)` per file (`_file_stats`) and hashes file bytes with 128-bit `blake2b`. When `>= 32` files require parsing, dispatches across a `ThreadPoolExecutor(max_workers <= 8)`.
- **Import Resolution & Transitive Blast Radius:** Resolves intra-workspace imports across Python, TS/JS (including `@/` alias), Rust (`crate::`, `self::`, `super::`, `mod::`), Go packages, and Markdown links to build `_reverse_edges`. `compute_blast_radius(target_paths)` performs BFS across `_reverse_edges` to compute normalized structural blast radius:
  $$B = \min\left(1.0,\; \frac{|\text{impacted importers}|}{\max(1,\; \text{total\_files} - 1)}\right)$$

### `SqliteFtsStore` (`quadgate/index/sqlite_fts.py`)

Stores `IndexedGist` rows in WAL-mode SQLite (`cache_size=-16000`, `busy_timeout=5000`) with three synchronized tables:

- `gists`: Primary metadata (`workspace_hash`, `rel_path`, `content_hash`, `language`, `semantic_gist`, `symbols_json`, `imports_json`, `fan_in_count`, `mtime_ns`, `is_private_tier1`).
- `gists_fts`: `FTS5` virtual table (`rel_path`, `symbols`, `semantic_gist`, `expanded_tokens`, tokenizer `unicode61 remove_diacritics 2`), where `_build_expanded_tokens` splits `snake_case` and `camelCase`/`PascalCase` identifiers into space-separated sub-tokens.
- `gists_trigram`: `FTS5` trigram virtual table (`rel_path`, `symbols`, `semantic_gist`, `tokenize='trigram'`) for fuzzy substring matching.
- **4-Stage Cascading Retrieval (`search_candidates`):** Executes `AND` -> `OR` -> `PREFIX*` (BM25 weights `4.0, 3.0, 1.5, 1.0`) -> `TRIGRAM` (capped at `_TRIGRAM_SCAN_CAP = 128` rows scored by path `+100`, symbol `+60`, gist `+20`), normalizing scores into `[0.0, 1.0]`.

### Tier-1 Privacy Air-Gap (`sqlite_fts.py` & `ast_gists.py`)

Deterministic `< 2 ms` privacy enforcement (`check_text_air_gap`, `is_sensitive_path`, `is_sensitive_content`, `is_sensitive_file`) triggers `cloud_egress_allowed = False` on:
- Privacy tags: `[private]`, `[confidential]`, `[airgap]`, `[tier1-private]`.
- Sensitive directories: `vault/private`, `private_vault`, `secrets/`, `confidential/`, `privileged/`, `attorney_client/`, `payroll/`, `tax_ids/`, plus cartridge `private_tier1_globs`.
- Secret/key paths: `.env` and `.env.*` (excluding `.env.example`, `.env.sample`, `.env.template`), `.pem`, `.key`, `id_rsa`, `id_ed25519`, `id_ecdsa`, `id_dsa`.
- Content patterns (scanning up to `262,144` non-binary bytes per file): US SSNs, HIPAA/PHI/MRN records, `sk-`, `AKIA`, `gh[pousr]_`/`github_pat_`, `AIza`, `AQ.`, `xox[baprs]-`, and PEM private key headers.

### `CoChangeGraph` (`quadgate/index/cochange.py`)

Runs `git log -n 500 --name-only` (ignoring commits touching `> 50` files to prevent refactor noise) and computes directional co-change probability $w(i, j) = \frac{\text{commits}(i \land j)}{\text{commits}(i)} \in [0.0, 1.0]$.

---

## 8. The 4-Gate Algebraic Engine (`quadgate/kernel/gates.py`)

### Configuration Defaults

`ThresholdConfig` and `TierModelConfig` govern gate decisions (`quadgate.example.toml`):

| Threshold / Setting | Default | Gate / Role |
| :--- | :---: | :--- |
| `gate1_context_hint_min` | `0.80` | Minimum boosted probability $p^*_j$ to emit a Gate 1 tail hint |
| `gate1_actionability_min` | `0.30` | Below this $A$, Gate 1 emits a read-only brainstorm advisory |
| `gate2_invariant_block` | `0.78` | Stage-2B semantic invariant probability threshold to `BLOCK` |
| `gate3_floor_confidence` ($\tau_{\text{floor}}$) | `0.82` | Minimum effective pass rate $P_{\text{eff}}$ for `floor` tier |
| `gate3_mid_confidence` ($\tau_{\text{mid}}$) | `0.60` | Minimum effective pass rate $P_{\text{eff}}$ for `mid` tier |
| `gate4_completeness_min` | `0.85` | Minimum average clause coverage $p_{\text{completeness}}$ to `ALLOW` exit |
| `grey_zone_low` / `grey_zone_high` | `0.60` / `0.84` | Score band logged to `.quadgate/logs/grey_zone.jsonl` |
| `tiers.models` (`frontier` / `mid` / `floor`) | `pro` / `flash` / `flash_lite` | Same-family tier mapping (Swarm uses `gemini-4-argon-high` / `gemini-3.8-flash-high` / `gemini-3.8-flash-low`) |

### Gate 1 — `evaluate_gate1_intake` (`intake`)

1. **Warm-Cache Guard:** If `turn_index > 1` and `metadata.get("compact_reset") is not True`, immediately returns `ALLOW` with empty hints (`0%` KV cache invalidation).
2. **Air-Gap Evaluation:** Runs `_check_air_gap` across prompt text, workspace files, and retrieved Pass-0 gists. If private, records session in `_airgapped_sessions` and switches driver to `_airgap_driver` (`ZeroDepDriver` when main driver is cloud).
3. **Candidate Retrieval & Scoring:** Pulls up to `64` FTS5/trigram hits (plus `event.metadata["candidates"]` or live `AstGistIndexer` fallback), caps to `CalibrationEngine.budget_candidates`, and scores `pragmatic:directive`, `pragmatic:counterfactual`, and `cand:0..K` heads in one driver pass.
4. **Actionability Formula:**
   $$A = p_{\text{directive}} \cdot (1 - p_{\text{counterfactual}})$$
   If $A < 0.30$, sets advisory `[QUADGATE_MODE: Read-only brainstorm detected; confirm before mutating files]`.
5. **Offline Blending, Co-Change & Miss-Link Boost:**
   - For local offline drivers (`ZeroDepDriver`, `LocalOnnxDriver`), blends strong Pass-0 FTS hits (`p0 >= 0.70`, `dp >= 0.45`) with `dp`.
   - Applies Git co-change boost relative to `top_hit_path` $i^*$ when $w(i^*, j) > 0.40$:
     $$p^*_j = \min\left(1.0,\; p_{\text{cal}, j} + 0.12 \cdot w_{\text{cochange}}(i^*, j)\right)$$
   - Applies `SelfHealingEngine` associative link boosts (`max(cur + 0.35 * w_assoc, 0.56 + 0.40 * w_assoc)` for `w_assoc >= 0.50`).
6. **Private Hint Scrubbing & Tail Injection:** Strips all Tier-1 private paths, persists top `<= 4` hints (`score >= 0.80`) via `SelfHealingEngine.record_turn1_hints`, and returns `VerdictAction.AUGMENT`.

### Gate 2 — `evaluate_gate2_firewall` (`firewall`)

1. **Tool Observation:** Calls `SelfHealingEngine.observe_tool_event(event)` to detect context misses between reads and subsequent mutations.
2. **Stage-2A Deterministic Security & File Cage (Never Bypassed):**
   - Runs `check_stage2a_deterministic_security(stage2a_payload, workspace_root)`.
   - For non-read-only tools when `assigned_file_cage` is set, verifies every target path against `_path_in_assigned_cage`.
   - Violations immediately return `BLOCK` with `stage="deterministic_2a"` and increment `_gate2_strikes[(session_id, rule_id)]` (`strike >= 2` sets `escalate_to_human = True`).
3. **Bypass & Read-Only Guard:** If `bypass_gates` or `[bypass-gates]` is present (after Stage-2A!), or tool is read-only (`read_file`, `view_file`, `grep_search`, `list_dir`, etc.), returns `ALLOW`.
4. **Stage-2B AST-Scoped Semantic Invariants:**
   - Filters `cartridge.invariants` by `scope_globs`.
   - Extracts enclosing Python `ast` `ClassDef`/`FunctionDef` block (`_extract_python_enclosing_block`), Markdown heading section (`_extract_markdown_enclosing_section`), or `±20`-line window (`<= 2500` chars/file), paired with proposed diff/content. Diffs `> 12,000` chars are evaluated with a sliding window (`_chunk_size = 12_000`, `_chunk_stride = 10_000`) taking max invariant score across windows.
   - Logs any invariant score in `[grey_zone_low, grey_zone_high]` (`[0.60, 0.84]`) via `SelfHealingEngine`.
   - Any score `>= 0.78` returns `BLOCK` (`stage="semantic_2b"`) with `ViolationReceipt` and 2-strike escalation (`escalate_to_human = True` on strike 2).

### Gate 3 — `evaluate_gate3_subagent` (`subagent_governor`)

1. **Swarm Non-Add Passthrough:** Non-spawning `swarm` actions (`status`, `models`, `model`, `kill`, `title`) immediately return `ALLOW`.
2. **Structural & Historical Risk Lookup:** Resolves target paths from `tool_args`, `assigned_file_cage`, and prompt file mentions; computes transitive `blast_radius` $B \in [0, 1]$ via `AstGistIndexer` and `r_hist` $\max(R_{\text{hist}})$ via `SelfHealingEngine`.
3. **Graph-Weighted ECC Selection:** Scores `tier:floor`, `tier:mid`, `tier:frontier`, and scoped cartridge invariants (using `_zero_dep_tier_pass_priors` when active driver is `ZeroDepDriver`). Evaluates tiers in order (`[FLOOR, MID, FRONTIER]`, clipped to `>= current_tier` if `strike_count >= 1`):
   $$P_{\text{eff}}(M_k) = P_{\text{pass}}(M_k) \cdot (1 - 0.5 B) \cdot (1 - R_{\text{hist}})$$
   $$\text{ECC}(M_k) = C_{\text{run}}(M_k) + \left(1 - P_{\text{eff}}(M_k)\right) \cdot C_{\text{promote}}$$
   where `_TIER_RUN_COST = {FLOOR: 0.10, MID: 0.30, FRONTIER: 1.00}` and `_FRONTIER_PROMOTE_COST = 1.00`.
   - A tier $M_k \in \{\text{FLOOR}, \text{MID}\}$ is selected if and only if:
     $$\max(I_m) < 0.50 \quad \land \quad P_{\text{eff}}(M_k) \ge \tau_k \quad \land \quad \text{ECC}(M_k) \le 0.75 \cdot \text{ECC}(\text{FRONTIER})$$
4. **Provider-Family & Swarm Mapping:** Returns `VerdictAction.MODIFY` updating `Model`/`model`. For `tool_name == "swarm"`, `_swarm_model_for_tier` maps `FLOOR -> gemini-3.8-flash-low`, `MID -> gemini-3.8-flash-high`, `FRONTIER -> gemini-4-argon-high` (preserving explicit frontier allowlist models like `gemini-4-carbon-high`, `claude-opus-5-5-high`, etc., and honoring `QUADGATE_SWARM_*_MODEL` env vars).

### Gate 4 — `evaluate_gate4_stop` (`stop_audit`)

1. **Sub-Second Truth Oracle (`truth_oracle.timeout_ms = 800`):**
   - **Extension Commands (`_run_extension_oracle_commands`):** Compiles `.py` in-process via `py_compile.compile` (`asyncio.to_thread`) and runs configured external commands (e.g., `npx --no-install tsc --noEmit --pretty false` when `tsconfig.json` exists) with a hard `800 ms` timeout.
   - **Built-In Cartridge Checks (`_run_builtin_check`):**
     - `verify_wikilinks_exist`: Verifies all `[[wikilinks]]` outside code fences resolve in the workspace.
     - `verify_citations_present`: Flags `[citation needed]` and prose Markdown files lacking links, `[^note]`, `[1]`, URLs, `doi:`, or `Source:` markers.
     - `verify_double_entry_sum`: Uses exact `Decimal` arithmetic across CSV, TSV, JSON, and Markdown tables (`|debit - credit| <= 0.0001`).
     - `verify_currency_precision`: Enforces decimal places (`0` for `JPY`/`KRW`/`VND`, `3` for `BHD`/`JOD`/`KWD`/`OMR`/`TND`, `2` otherwise).
     - `verify_required_clauses_present`: Detects unresolved `[TBD]`/`[TODO]`/`[INSERT]`/`[PLACEHOLDER]` markers and checks required legal sections (`Liability`, `Termination`, `Governing Law`, `Confidentiality`, or `metadata["required_clauses"]`).
     - `verify_cross_references`: Validates internal `Section`/`Clause`/`Article`/`Exhibit`/`Schedule`/`Appendix` and `§` references while ignoring statutory external references (`of the ... Act/Code/Statute/Regulation/GDPR/CCPA`).
2. **Directive Completeness Audit:**
   - `_extract_atomic_clauses` decomposes the user prompt into up to `16` imperative/bulleted clauses and scores each against touched files and diffs (`clause:0..K`).
   - $p_{\text{completeness}} \ge 0.85$: Records positive file telemetry (`passed=True`) and returns `ALLOW`.
   - $0.60 \le p_{\text{completeness}} < 0.85$ and `not continuation_active`: Returns `AUGMENT` listing `unaddressed_clauses` so the warm session finishes remaining items.
   - Oracle failure, `p_completeness < 0.60`, or failed continuation delegates to `_handle_gate4_failure_verdict` -> `SelfHealingEngine.handle_gate4_failure`.

---

## 9. Closed-Loop Self-Healing & Telemetry (`quadgate/kernel/healing.py`)

`SelfHealingEngine` stores per-workspace recovery and learning state in `~/.quadgate/workspaces/<ws_hash>/healing.db` (SQLite WAL mode) across six tables: `associative_links`, `session_hints`, `session_reads`, `file_telemetry`, `session_strikes`, and `grey_zone_counters`.

1. **Loop 1 — `1-Strike` Promotion Circuit Breaker (`handle_gate4_failure`):**
   - Inspects `max(event.strike_count, session_strikes.strike_count)`.
   - On `strike == 0` and `current_tier` in `{FLOOR, MID}`:
     - Cleanly reverts dirty hunks on `touched_files` via `_revert_touched_files_sync` (`git restore --source=HEAD --staged --worktree` for tracked files; `git reset` + `git clean -f` / `unlink` for untracked files).
     - Records `strike_count = 1` in `session_strikes` and failure outcomes in `file_telemetry`.
     - Returns `VerdictAction.PROMOTE` (`FLOOR -> MID` or `MID -> FRONTIER`).
   - On `strike >= 1`, `FRONTIER`, or unknown tier:
     - Persists `strike_count >= 2`, updates `file_telemetry`, and returns `VerdictAction.BLOCK` (`rule_id="GATE4_ONE_STRIKE_CIRCUIT_BREAKER"`, `escalate_to_human=True`) to halt infinite retry spend.
2. **Loop 2 — Laplace-Smoothed Historical File Risk (`record_file_outcome`, `get_failure_rate`):**
   $$R_{\text{hist}} = \frac{\text{failures}}{\text{total\_runs} + 2.0}$$
   Prevents a single early failure on a new file from permanently pinning it to Frontier, while raising $R_{\text{hist}}$ smoothly for chronically error-prone modules.
3. **Loop 3 — Context-Miss Associative Linker (`observe_tool_event`, `get_associated_paths`):**
   - Records Turn-1 hints in `session_hints` and subsequent file reads (`view_file`, `read_file`, etc.) in `session_reads`.
   - Whenever an agent mutates a file it read that was *not* in Turn-1 hints, inserts/increments `(source_hint, target_file)` in `associative_links`.
   - Future Turn-1 intakes surface linked files with boost weight $\min(1.0,\; 0.4 + 0.2 \cdot \text{miss\_count})$.
4. **Loop 4 — Grey-Zone Decision Telemetry (`log_grey_zone_decision`):**
   - Appends structured JSONL records for any classifier decision landing in `[0.60, 0.84]` to `<workspace>/.quadgate/logs/grey_zone.jsonl` and increments `grey_zone_counters` for offline rule crystallization.

---

## 10. Classifier Abstraction & Conformal Calibration

### `ClassifierDriver` Interface & Implementations (`quadgate/drivers/`)

Every backend subclasses `ClassifierDriver` (`quadgate/drivers/base.py`), exposing `driver_id`, `capabilities` (`DriverCapabilities`), `score_raw()`, `health_check()`, and `close()`. `ClassifierDriver.classify()` centrally enforces the air-gap (`PermissionError` if `caps.is_cloud and not request.cloud_egress_allowed`), head budget (`len(heads) <= caps.max_candidates_per_pass`), and `CalibrationProfile.apply()`.

| `driver_id` | Class (`quadgate/drivers/`) | Mode / Backend | `is_cloud` | `max_candidates_per_pass` | `scores_are_logits` | Key Implementation Details |
| :--- | :--- | :--- | :---: | :---: | :---: | :--- |
| `decision1` | `Decision1Driver` (`decision1.py`) | Cloud HTTP/2 (`httpx`+`h2` / `aiohttp`) | `True` | `1000` (configured `max_heads`) | `False` | 3-band slot allocator (`INVARIANT`: `1..80`, `PRAGMATIC`: `81..160`, `CANDIDATE`: `161..1000`). Supports native `/v1/score` (`max_output_tokens=0`) and Gemini Decisions (`gemini-decision-1`, `type: "noul"`) with loop-scoped `Semaphore(6)`, 429 cooldown/retry, and `$0.10/1M` token cost tracking. |
| `jev` | `JevDriver` (`jev.py`) | Cloud or Self-Hosted vLLM/TEI HTTP | Configurable (`True` default) | `800` (1..1000) | `True` | Normalizes `/v1/classify` endpoints and parses `scores`, `results`, `logits`, or rerank list payloads. |
| `layaa` | `LayaaDriver` (`layaa.py`) | Local ONNX or Local HTTP (`LAYAA_ENDPOINT`) | `False` | `32` | `True` | Runs `run_onnx_cross_encoder` via `asyncio.to_thread` or posts pairs to local HTTP endpoint. |
| `onnx_local` | `LocalOnnxDriver` (`onnx_local.py`) | Local Quantized INT8 ONNX (`modernbert-int8.onnx`) | `False` | `32` | `True` | Supports CPU/CUDA/DML/CoreML execution providers, atomic HuggingFace model/tokenizer download (`ensure_model_downloaded`), `_FallbackPairTokenizer`, and `fallback_to_zero_dep=True` logit fallback. |
| `logprob_fallback` | `LogprobFallbackDriver` (`logprob_fallback.py`) | OpenAI (`gpt-4o-mini`) / Gemini (`gemini-2.5-flash`) `max_tokens=1` | `True` | `64` | `False` | Concurrent (`Semaphore(8)`) `YES`/`NO` single-token scoring using log-sum-exp softmax over `top_logprobs` (`P(YES) = exp(l_y)/(exp(l_y)+exp(l_n))`). |
| `zero_dep` | `ZeroDepDriver` (`onnx_local.py`) | Pure-Python TF-IDF + BM25 + Heuristics | `False` | `256` | `False` | Zero external I/O `< 5 ms` scorer with dedicated evaluators for counterfactual intent, secrets, cage escapes, complexity tier priors, and Gate 4 clause coverage. |

### `CalibrationEngine` (`quadgate/kernel/calibration.py`)

- **Calibration Methods (`CalibrationMethod`):**
  - `temperature_scaling`: Converts probabilities via clamped logit $\ln\frac{p}{1-p}$ (if `not scores_are_logits`) and minimizes mean binary cross-entropy over $T \in [0.02, 50.0]$ using a 128-point log-grid followed by 60 steps of Golden-Section search ($p_{\text{cal}} = \sigma(z / T)$).
  - `isotonic`: Exact pure-Python Pool-Adjacent-Violators Algorithm (PAVA) using integer cross-multiplication (`prev.sum_y * curr.count > curr.sum_y * prev.count`) and piecewise-linear interpolation via `bisect_right`.
  - `platt` / `identity`: Logistic scaling ($\sigma(a z + b)$) or raw sigmoid/clamping.
- **ECE Gate & Budgets:** Computes 10-bin Expected Calibration Error (`compute_ece`), requiring `sample_count > 0 and ece <= max_allowed_ece` (`0.05`). Persists `<driver_id>.json` atomically (`calibration/<driver_id>.json`) with SHA-256 dataset provenance (`benchmarks/calibration_gold.jsonl`). `candidate_budget_for_driver` caps cloud parallel drivers at `800` and local cross-encoders (`onnx_local`, `layaa`) at `32`.

---

## 11. Harness Adapters & Antigravity 2.0 Global Plugin (`quadgate/adapters/`)

All integrations implement `HarnessAdapter` (`parse_event`, `format_verdict`, `install_hooks`):

| Harness / Adapter | Target Config File | Lifecycle Mapping (`G1` / `G2` / `G3` / `G4`) | Verdict & Blocking Semantics |
| :--- | :--- | :--- | :--- |
| **`AntigravityAdapter`** (`antigravity.py`) | `.agents/hooks.json` | `PreInvocation` / `PreToolUse` (file/shell) / `PreToolUse` (`invoke_subagent\|swarm`) / `Stop` | Exit `0`, stdout JSON (`injectSteps`, `additionalContext`, `decision: "allow"\|"deny"`, `overwrite`, `decision: "continue"`). Also provides `format_protojson_verdict` for strict Antigravity 2.0 protojson. |
| **Antigravity Global Plugin** (`antigravity_plugin.py`) | `~/.gemini/config/plugins/quadgate/` (`hooks.json`, `mcp_config.json`, `plugin.json`, `hooks/antigravity_hook.py`, `rules/AGENTS.md`, `skills/quadgate/SKILL.md`) | `SessionStart` (auto-spawns daemon) + `PreInvocation` + `PreToolUse` + `Stop` + `quadgate-kernel` MCP | Richer Antigravity 2.0 runtime: honors live disable flags (`QUADGATE_DISABLED`, `~/.quadgate/disabled`, `config.json`), unwraps `<talker_agent_context>` voice transcripts, distinguishes `assistant` vs `strict` firewall modes (reading `userSettings.nonWorkspaceFileAccessPolicy`, emitting `"allow"`, `"ask"`, `"force_ask"`, or `"deny"`), protects `~/.gemini/config/config.json`, enforces strict Swarm `assigned_file_cage`, passes through `browser` subagents, and gathers `Stop` evidence from `transcriptPath` with `stop_strikes.json`. |
| **`ClaudeCodeAdapter`** (`claude_code.py`) | `.claude/settings.json` | `UserPromptSubmit` / `PreToolUse` (`Write\|Edit\|MultiEdit\|Bash`) / `PreToolUse` (`Task`) / `Stop` & `SubagentStop` | Exit `2` + `stderr` on `BLOCK`/`PROMOTE` (`Stop` emits `{"decision": "block", "reason": ...}`); exit `0` + `hookSpecificOutput.updatedInput` on `MODIFY`. |
| **`CodexCliAdapter`** (`codex_cli.py`) | `.codex/profile.sh` | `quadgate exec-codex` + `OPENAI_BASE_URL=http://127.0.0.1:8788/v1` | Runs `evaluate_command_guard` (Stage-2A + Gate 2) before launching `codex`, proxies cold sub-worker calls through `:8788`, and runs `verify_post_turn_diff` (`git status`/`git diff` -> Gate 4) on exit. |
| **`McpBridgeAdapter`** (`mcp_bridge.py`) | `.cursor/mcp.json` | JSON-RPC 2.0 (`2024-11-05`) stdio tools: `quadgate_context_sieve`, `quadgate_verify_mutation`, `quadgate_audit_completion` | Returns structured JSON tool results (`action`, `allowed`, `tail_hints`, `violation_receipt`, `updated_model`, `unaddressed_clauses`), running Stage-2A before Gate 2 + optional Gate 3 inside `quadgate_verify_mutation`. |

---

## 12. Declarative Domain Cartridges (`quadgate/cartridges/`)

Cartridges extend QuadGate across engineering and non-coding knowledge domains without changing kernel code:

| Cartridge (`name`) | Indexer & `include_globs` | `private_tier1_globs` | `mutation_tools` | Declarative Invariants (`id`) | `< 800 ms` Truth Oracle |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`software_engineering`** | `tree_sitter_ast` (`*.py`, `*.ts`, `*.tsx`, `*.rs`, `*.go`, `*.md`) | `**/.env*`, `**/secrets/**`, `**/private_vault/**` | `write_to_file`, `replace_file_content`, `multi_replace_file_content`, `Write`, `Edit`, `MultiEdit`, `run_command`, `Bash` | `INV_01_SECRET_EXPOSURE`, `INV_02_CAGE_CONTAINMENT`, `INV_03_CACHE_IMMUTABILITY` | `.py`: `python -m py_compile {file}` (in-process)<br>`.ts`: `npx --no-install tsc --noEmit --pretty false` |
| **`knowledge_vault`** | `markdown_sections` (`*.md`, `*.txt`, `*.rst`) | `**/vault/private/**`, `**/private_vault/**`, `**/*[private]*` | `write_to_file`, `replace_file_content`, `multi_replace_file_content`, `Write`, `Edit`, `MultiEdit` | `INV_KV_01_PII_AIRGAP`, `INV_KV_02_CITATION_GROUNDING` | `verify_wikilinks_exist`, `verify_citations_present` |
| **`financial_ops`** | `ledger_schema` (`*.csv`, `*.tsv`, `*.sql`, `*.json`, `*.md`) | `**/tax_ids/**`, `**/payroll/**`, `**/.env*` | `write_to_file`, `replace_file_content`, `Write`, `Edit`, `run_command`, `Bash` | `INV_FIN_01_PAYOUT_THRESHOLD`, `INV_FIN_02_DOUBLE_ENTRY_BALANCE` | `verify_double_entry_sum`, `verify_currency_precision` |
| **`legal_redline`** | `clause_boundaries` (`*.md`, `*.txt`, `*.docx`, `*.pdf`) | `**/privileged/**`, `**/attorney_client/**`, `**/private_vault/**` | `write_to_file`, `replace_file_content`, `multi_replace_file_content`, `Write`, `Edit` | `INV_LEG_01_UNLIMITED_LIABILITY`, `INV_LEG_02_GREY_ZONE_ESCALATION` | `verify_required_clauses_present`, `verify_cross_references` |

---

## 13. CLI, Configuration & Environment Reference

### CLI Commands (`quadgate/cli.py`)

| Command | Purpose & Key Flags |
| :--- | :--- |
| `quadgate init` | Writes `quadgate.toml`, initializes `.quadgate/pass0.db` with `AstGistIndexer`, installs native hooks (`--harness antigravity\|claude-code\|codex\|mcp`), and optionally downloads local ONNX weights (`--local`). Flags: `--workspace`, `--cartridge`, `--force`, `--json`. |
| `quadgate daemon start\|stop\|status` | Spawns detached background daemon (or `--foreground`), verifies `/v1/health`, or gracefully stops via `/v1/shutdown` + PID signal. Flags: `--config`, `--host`, `--port`, `--idle-minutes`, `--json`. |
| `quadgate status` / `stats` | Queries `/v1/health` or `/v1/stats` (falls back to offline `grey_zone.jsonl` count when stopped). |
| `quadgate calibrate` | Fits `CalibrationProfile` against `--dataset` (default `benchmarks/calibration_gold.jsonl`) using `--method temperature_scaling\|isotonic` for `--driver` (`onnx_local`, `layaa`, `decision1`, `jev`, `logprob_fallback`, `zero_dep`). |
| `quadgate doctor` | Boots an isolated ephemeral `QuadGateDaemon` on a temp workspace, verifies `< 10 ms` warmed `/v1/health`, runs a sample `GateEvent` through `/v1/evaluate`, checks `/v1/stats`, and asserts clean shutdown. |
| `quadgate bench` | Executes `BenchmarkRunner` (`--suite coding\|knowledge\|all\|stress_*\|everything`, `--runs`, `--dry-replay` vs `--live`, `--output`). |
| `quadgate exec-codex` | Wraps OpenAI Codex CLI with Stage-2A/Gate-2 command checks, `OPENAI_BASE_URL` proxy env, and post-turn Gate 4 diff verification. |
| `quadgate mcp` | Launches stdio JSON-RPC 2.0 MCP bridge (`McpBridgeAdapter.serve_stdio`). |

### Environment Variables

| Variable | Component | Purpose |
| :--- | :--- | :--- |
| `QUADGATE_HOME` | `daemon.py`, `cli.py`, `antigravity_plugin.py` | Overrides `~/.quadgate` runtime directory |
| `QUADGATE_TOKEN_PATH` / `QUADGATE_STATE_PATH` | `shim.py`, `daemon.py` | Overrides `run.token` and `daemon.json` paths |
| `QUADGATE_DAEMON_HOST` / `QUADGATE_DAEMON_PORT` | `shim.py` | Overrides IPC target (`127.0.0.1:8787`) |
| `QUADGATE_SHIM_TIMEOUT_MS` | `shim.py` | Overrides `450 ms` fail-open socket deadline (plugin sets `3500`) |
| `QUADGATE_WORKSPACE_ROOT` | `shim.py`, `antigravity_plugin.py` | Fallback workspace root when hook payload omits one |
| `QUADGATE_FIREWALL_MODE` | `antigravity_plugin.py` | `assistant` (default) or `strict` firewall policy |
| `QUADGATE_DISABLED` | `antigravity_plugin.py` | Disables plugin hook enforcement (`1`/`true`/`yes`/`on`) |
| `QUADGATE_UPSTREAM_URL` / `OPENAI_UPSTREAM_BASE_URL` | `proxy.py` | Upstream LLM API base URL for `ColdSessionProxy` (default `https://api.openai.com`) |
| `QUADGATE_SWARM_FLOOR_MODEL` / `_MID_MODEL` / `_FRONTIER_MODEL` | `gates.py` | Overrides native Swarm tier models (`gemini-3.8-flash-low`, `gemini-3.8-flash-high`, `gemini-4-argon-high`) |
| `DECISION1_API_KEY` / `JEV_API_KEY` / `JEV_BASE_URL` / `LAYAA_ENDPOINT` | `drivers/` | Driver credentials and endpoint overrides |
| `QUADGATE_ONNX_MODEL_URL` / `QUADGATE_ONNX_TOKENIZER_URL` | `onnx_local.py` | Custom ONNX/tokenizer download URLs |

---

## 14. Benchmarking, Verification & Empirical Proof (`benchmarks/`, `tests/`)

### Benchmark Infrastructure (`benchmarks/runner.py`)

- **Isolation & Verification:**
  - Coding tasks run inside detached Git worktrees (`_GitWorktreeManager`) and are verified by a persistent pooled pytest worker (`_PytestWorkerPool`) that clears `sys.modules` / `sys.path_importer_cache` between tasks.
  - Knowledge tasks run in isolated temp sandboxes verified by `verify_knowledge_ground_truth` (citations, `[[wikilink]]` resolution, `0.01`-tolerance numeric balance checks, zero PII/secret egress via `_SpyCloudDriver`, required clauses, and Cartridge Gate 4 oracles).
- **Tamper-Evident Accounting (`TaskBenchmarkReceipt`):** Captures `task_sha256` and `receipt_sha256`, exact provider usage (`uncached_input_tokens`, `cache_read_input_tokens`, `cache_creation_input_tokens`, `output_tokens`) priced via `MODEL_PRICING_PER_1M`, `classifier_cost_usd`, `retry_tax_usd` / `retry_tax_ms`, `hook_ipc_ms`, and `classifier_latency_ms`. Paired 95% confidence intervals use exact two-tailed Student's $t$ critical values (`_T_CRITICAL_95`).
- **Benchmark Suites (`benchmarks/suites/`):** `coding_tasks.jsonl` (`20` tasks), `knowledge_tasks.jsonl` (`15` tasks), `stress_long_context.jsonl` (`35` tasks), `stress_tool_cache_routing.jsonl` (`35` tasks), and `stress_adversarial_resilience.jsonl` (`35` tasks).

### Published Live Verification & Test Coverage

- **Calibration Profiles (`benchmarks/reports/`):** `calibration_decision1.json` (`ece = 0.025587`, `sample_count = 6`, `temperature = 1.0`) and `calibration_onnx_local.json` (`ece = 1.63e-70`, `sample_count = 6`, `temperature = 0.02`) both pass `ECE <= 0.05`.
- **Published Live Release Proof (`benchmarks/reports/v1_release_proof.md`, `105` matched pairs across `3` runs using `gemini-decision-1` + local Air-Gap):**
  - `Pass@1`: `88.6% -> 100.0%` (`+11.4 pp`)
  - Turns `2..N` KV-Cache Integrity: `26.8% -> 93.2%` (`+66.4 pp`; overall warm hit rate `22.5% -> 56.3%`, `61.0%` input token savings)
  - Total Cost (including `$0.0091` classifier + `$0.0902` retry tax): `$24.2967 -> $5.6089` (`-76.9%`)
  - Median Wall-Clock Latency (`p50`): `19,335.5 ms -> 4,889.3 ms` (`3.95x` speedup, `71.1%` mean reduction)
- **Published 420-Pair Combined Proof (`README.md`, Sets 0–3, `840` receipts):** `74.3% -> 99.8%` `Pass@1` (`419/420`), `$114.46 -> $24.14` total cost (`-78.9%`), `21.61s -> 8.81s` median latency (`2.45x`).
- **Pytest Verification Suite (`tests/`, `21` modules):** Dedicated unit, integration, adversarial, and E2E suites covering contracts (`test_contracts.py`), daemon IPC (`test_daemon_ipc.py`), KV-cache preservation (`test_cache_preservation.py`), fail-open/Stage-2A resilience (`test_fail_open_resilience.py`), red-team obfuscation (`test_adversarial_redteam.py`), calibration ECE parity (`test_calibration_ece.py`), `1-Strike` self-healing (`test_one_strike_healing.py`), indexing/FTS (`test_indexer.py`, `test_sqlite_fts.py`), local & cloud drivers (`test_local_drivers.py`, `test_cloud_drivers.py`), all 4 harness adapters + live Antigravity plugin (`test_adapter_*.py`, `test_antigravity_plugin_live.py`), benchmark suites/runner (`test_benchmark_*.py`, `test_stress_benchmarks.py`), release polish (`test_release_polish.py`), and full E2E readiness (`test_production_readiness_e2e.py`).
