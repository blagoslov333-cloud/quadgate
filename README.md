# QuadGate

> **Free, Open-Source (Apache-2.0)** AI coding agent firewall, **Z3 SMT formal verification** & **FizzBee** state-space PR gate, **KV prefix-cache** controller, and local **SOC 2 evidence-ready** audit sidecar for **Claude Code**, **Cursor**, **Antigravity**, **OpenAI Codex CLI**, **Windsurf / Cline / MCP**, and **GitHub Actions**.

`quadgate` · AI agent guardrails · formal verification CI · Z3 SMT solver · FizzBee model checking · AST yield parity · Claude Code security hooks · Cursor `.mdc` rules & MCP · Stage-2C anti-gaming · zero-egress privacy air-gap

---

<div align="center">

[![CI](https://github.com/blagoslov333-cloud/quadgate/actions/workflows/ci.yml/badge.svg)](https://github.com/blagoslov333-cloud/quadgate/actions)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-green.svg)](LICENSE)
[![Python 3.11 | 3.12](https://img.shields.io/badge/Python-3.11%20%7C%203.12-blue.svg)](pyproject.toml)
[![Zero-Egress Offline](https://img.shields.io/badge/Privacy-100%25%20Local%20Zero--Egress-brightgreen.svg)](#the-4-gates--level-1-verification)
[![GitHub Stars](https://img.shields.io/github/stars/blagoslov333-cloud/quadgate?style=social)](https://github.com/blagoslov333-cloud/quadgate/stargazers)

**100% Free & Open Source under Apache-2.0** — Install in 60 seconds with zero SaaS signups, zero per-seat lock-in, and zero per-PR billing.

[Every-Platform Setup](#-use-quadgate-on-every-platform) • [Level 1 Formal Proofs](#-level-1-z3-math-proofs-fizzbee--anti-gaming) • [60-Second Install](#-60-second-quickstart) • [Benchmarks](#-reproducible-benchmarks) • [Architecture](#-architecture) • [CLI & MCP Reference](#-cli--mcp-reference)

</div>

---

## Why QuadGate Exists

AI coding agents (**Claude Code**, **Cursor**, **Codex CLI**, **Windsurf**, **Antigravity**) write and modify files at machine speed — and routinely create four costly failure modes in production repos:

1. **Secret & Environment Leaks:** Reading or piping `.env`, PEM keys, and API tokens via shell/MCP tools or symlink/junction escapes outside the repo.
2. **Broken Billing, Auth & Concurrency Math:** Passing happy-path unit tests while introducing off-by-one quota overdrafts (`used <= limit` allowing `limit + 1`), multi-variable conservation bugs (`a + b > total`), or collapsed `await`/`yield` race conditions.
3. **"False Green" Anti-Gaming Cheats:** Agents silencing failing suites with `git commit --no-verify`, `@pytest.mark.skip`, `@unittest.skip`, `assert True`, or disabling `.formal/invariants.lock` checks.
4. **KV Cache Destruction & Blind Subagent Spend:** Mutating dynamic context mid-conversation (breaking prompt caching) and spawning expensive frontier models for 1-line typos.

**QuadGate solves all four 100% locally inside your laptop, CI runner, or private VPC** — with **Z3 SMT math proofs bundled out-of-the-box**, optional external **FizzBee** state-space checking + built-in `python_bfs` fallback, tamper-evident **SHA-256 audit logs**, and native adapters for every major coding platform.

---

## 🔬 Level 1: Z3 Math Proofs, FizzBee & Anti-Gaming

| Capability | What It Does | Verified Result |
| :--- | :--- | :--- |
| **Live `z3.Solver()` SMT Proofs** | Proves arithmetic, conservation, and transition invariants across *all* integer/real inputs (not 3 guessed corners), **failing closed** if `z3` returns `unknown`. | **`4/4` (`100%`)** bugs caught in `3.94 ms` p50 (vs `2/4` sweep); UNSAT proved `3.0x` faster (`16.40 ms`) |
| **FizzBee + `python_bfs` Model Checking** | Runs external [`fizz`](https://github.com/fizzbee-io/fizzbee) CLI on Linux/macOS/WSL2 (catching upstream's exit-`0`-on-failure stdout marker) and auto-falls back to bounded `python_bfs` on bare Windows. | Works out-of-the-box on Windows, macOS, and Linux (`scripts/install_fizzbee.py`) |
| **Cryptographic `.formal/invariants.lock` & Yield Parity** | Seals guarded specs with SHA-256 and checks `await`/`yield` atomicity (`k + 1` transitions across Python, TypeScript/TSX, JavaScript, Rust, and Go). | Tamper attempts & collapsed async specs blocked deterministically at Gate 2 & `ci-gate` |
| **Stage-2C Anti-Gaming Enforcement** | Blocks agent diffs or bash commands using `--no-verify`, `@pytest.mark.skip`, `@unittest.skip`, `QUADGATE_BYPASS`, trivial `assert True`, or inline `[bypass-gates]`. | All 4 evasion vectors blocked at both Gate 2 (`PVQ_STAGE2C_ANTI_GAMING`) & `ci-gate` |
| **Smart 1-Strike `CounterexampleHealer`** | Keeps harmless spec syntax typos (`SYNTAX_OR_TYPE_ERR`) on the current tier (`MODIFY`, `$0` frontier waste) while blocking real code logic bugs (`REAL_CODE_BUG`). | `10.76 ms` p50 Gate 4 routing across `SPEC_TYPO`, `VACUOUS_DEADLOCK`, and `REAL_CODE_BUG` |
| **Zero-Egress PR Gate + Collapsible Mermaid Card** | Validates locks, Z3/Triad specs, `SPEC_AUDIT.md`, and Stage-2C in GitHub Actions (`$0/PR`) and outputs a compact PR summary card with validated `<details>` Mermaid flowcharts. | `22.49 ms` in-proc clean `ci-gate`; valid Mermaid (`0` syntax errors) |

---

## ⚡ 60-Second Quickstart

### Prerequisites

- **Python `3.11` or `3.12`** (recommended; pre-built wheels mean zero C++ build tools needed)
- **Git `>= 2.25`** (co-change indexing and Gate 4 hunk reverts)
- **Node.js `>= 18`** *(optional, for `fast-check` JS/TS property probes)*

Verify your machine before installing (zero dependencies):

```bash
git clone https://github.com/blagoslov333-cloud/quadgate.git
cd quadgate
python scripts/check_prereqs.py
```

### Install Free Open-Source Package

```bash
python -m pip install --upgrade pip
pip install -e .
```

This installs QuadGate with core dependencies (`aiohttp`, `pyyaml`, `pydantic`, `tree-sitter`, and **`z3-solver`** pre-included so real SMT math proofs work immediately out-of-the-box) plus the `quadgate` and `qg-shim` CLIs.

**Or install with [`uv`](https://docs.astral.sh/uv/) (recommended if you code in JS/TS, Go, Rust, or Java):**

```bash
uv venv --python 3.12
# Windows PowerShell: .venv\Scripts\Activate.ps1  |  macOS/Linux: source .venv/bin/activate
uv pip install -e .
```

**Optional Extras & Solvers:**

```bash
# Optional local INT8 ONNX semantic classifier (100% air-gapped CPU inference)
pip install -e ".[local]"

# Optional Hypothesis + developer test suite (pytest, ruff, mypy, tree-sitter-language-pack)
pip install -e ".[formal,dev]"

# Optional external FizzBee model checker (native Linux/macOS binary; Windows uses built-in python_bfs or WSL2/Docker)
python scripts/install_fizzbee.py
```

Verify everything works end-to-end (including live Z3 bug catch, UNSAT proof, Mermaid statechart check, and `< 10 ms` loopback daemon latency):

```bash
quadgate doctor --verify
quadgate pvq prereqs
```

---

## 🧩 Use QuadGate on Every Platform

Run **one `quadgate init` command** inside any project repository to configure your AI coding tool:

### 1. Claude Code (Hooks + `/pvq-*` Slash Commands)

```bash
quadgate init --harness claude-code
quadgate daemon start
```

What gets installed automatically:
- **`.claude/settings.json` hooks:** `UserPromptSubmit` (Gate 1 Turn-1 cache pinning & air-gap), `PreToolUse` (`Write|Edit|MultiEdit|Bash` + `Task` firewall & ECC model routing), `Stop`, and `SubagentStop` (exit `2` + `stderr` on deterministic blocks).
- **4 Slash Commands under `.claude/commands/`** (templates in [`examples/claude-code/commands/`](examples/claude-code/commands/)):
  - `/pvq-create` — Author a new Triad/FizzBee spec with red-first mutation verification, `.formal/invariants.lock`, and 3-line `SPEC_AUDIT.md`.
  - `/pvq-verify` — Run full lock + AST yield-boundary atomicity + `Z3` + `FizzBee` verification.
  - `/pvq-maintain` — Triage AST hash drift and perform 1-strike counterexample healing without relaxing locks.
  - `/pvq-statechart` — Generate clean `O(V + E)` Mermaid statecharts highlighting shortest counterexample paths.

---

### 2. Cursor IDE (Hooks + Auto-Scoped `.mdc` Rules + MCP)

```bash
quadgate init --harness cursor
quadgate init --harness mcp
quadgate daemon start
```

What gets installed automatically:
- **`.cursor/hooks.json`** ([template](examples/cursor/hooks.json)): `beforeSubmitPrompt`, `beforeShellExecution`, `beforeMCPExecution`, `beforeReadFile`, and `stop` audit hooks.
- **`.cursor/rules/pvq-formal.mdc`** ([template](examples/cursor/rules/pvq-formal.mdc)): Scoped with `alwaysApply: false` and targeted globs (`specs/**`, `.formal/**`, `**/*auth*`, `**/*billing*`, `**/*ledger*`, `**/*lock*`, `**/*queue*`) so it adds **0 token overhead** on normal UI/docs work.
- **`.cursor/mcp.json`** ([template](examples/cursor/mcp.json)): Registers stdio `quadgate mcp` so Cursor agents can call formal solvers and context slicing directly.

> **Cursor Platform Note:** Cursor does not currently expose a synchronous pre-write IDE file-edit hook (`stop` audits after the turn completes). For critical guarded repos, pair Cursor with **GitHub Actions `quadgate ci-gate`** so unverified edits never merge.

---

### 3. Antigravity IDE 2.0 & Native Swarms

```bash
# Workspace-level hooks (.agents/hooks.json):
quadgate init --harness antigravity
quadgate daemon start
```

Or install the full global plugin under **`examples/antigravity-plugin/`** ([Antigravity setup guide](examples/antigravity-plugin/README.md)):
- **Hooks:** `SessionStart`, `PreInvocation` (`[QUADGATE_CONTEXT_HINTS]` Turn-1 injection), `PreToolUse` (mutation firewall + `invoke_subagent` / `swarm` ECC model governor), and `Stop` oracle audit.
- **Swarm Cage Isolation:** Enforces `assigned_file_cage` across parallel swarm workers and detects `[BYPASS-GATES]` (case-insensitive) only on human prompts, blocking diff injections cleanly.

---

### 4. OpenAI Codex CLI (Cold-Session Reverse Proxy + Exec Wrapper)

```bash
quadgate init --harness codex
quadgate exec-codex -- codex exec "Fix billing ledger overdraft check"
```

What this configures ([`examples/codex/profile.sh`](examples/codex/profile.sh)):
- Routes cold `codex` API sessions through QuadGate's local proxy (`OPENAI_BASE_URL=http://127.0.0.1:8788/v1`) for Gate 3 ECC tier selection.
- Checks shell commands and file writes against offline Stage-2A security rules and runs Gate 4 diff + truth oracle verification on exit.

---

### 5. Windsurf, Cline, Zed & Any Stdio MCP Client

```bash
quadgate init --harness mcp
quadgate mcp
```

Starts a pure JSON-RPC 2.0 stdio MCP server exposing **all 7 tools** (zero API keys needed):
- `quadgate_context_sieve` — Gate 1 `tree-sitter` + `FTS5` context slicing + Tier-1 air-gap
- `quadgate_verify_mutation` — Stage-2A/2B/2C firewall + `.formal/invariants.lock` guard
- `quadgate_audit_completion` — Gate 4 `< 800 ms` truth oracle + `1-Strike` healer
- `pvq_solve` — Live `Z3` / `FizzBee` Triad math verification
- `pvq_check_invariants` — SHA-256 lock + AST `await`/`yield` atomicity audit
- `pvq_statechart` — Deterministic Mermaid counterexample statechart generator
- `pvq_triage_trace` — Counterexample root-cause classifier + offline 4-head triage

---

### 6. GitHub Actions CI/CD PR Merge Gate (`$0/PR`, Zero Cloud SaaS)

Drop [`examples/github-actions/quadgate-pr-gate.yml`](examples/github-actions/quadgate-pr-gate.yml) into `.github/workflows/quadgate-pr-gate.yml` (or run locally in pre-push):

```bash
quadgate ci-gate --base-ref origin/main --format markdown --output quadgate-report.md
```

Checks enforced on every Pull Request (for **`$0` per PR push**, zero third-party SaaS uploads):
1. **Stage-2A Secret & Path Hygiene:** Blocks committed API keys, private PEM blocks, and `.env` leaks.
2. **PVQ `.formal/invariants.lock` Parity:** Fails if locked specs or guarded functions drifted without re-sealing.
3. **Live Z3 / Triad / FizzBee Solver Run:** Executes `SyncTier1Runner` across `.triad.json`, `.json`, `.fizz`, and `specs/*.yaml` specs.
4. **`SPEC_AUDIT.md` 3-Line Contract Card:** Verifies non-placeholder `Invariant`, `Break Trigger`, and `Proof Artifact` entries.
5. **Stage-2C Anti-Gaming Scan:** Flags `--no-verify`, `@pytest.mark.skip`, `@unittest.skip`, `QUADGATE_BYPASS`, and inline `[bypass-gates]` inside diffs.
6. **PR Summary Card Output:** Posts a compact table plus collapsible `<details>` containing validated Mermaid flowcharts for any failing counterexample.

---

### 7. Terminal CLI & Python SDK

#### All `quadgate pvq` CLI Commands

```bash
# Check installed formal solvers (Z3, FizzBee, Hypothesis, fast-check, Tier-2 binaries)
quadgate pvq prereqs --json

# Check .formal/invariants.lock + AST await/yield atomicity + SPEC_AUDIT.md
quadgate pvq check --workspace . --json

# Solve Triad or .fizz specs with Z3 / FizzBee / BFS
quadgate pvq solve --workspace . --solver auto --json

# Render & validate a deterministic Mermaid counterexample diagram
quadgate pvq statechart --spec specs/billing.triad.json --diagram-type flowchart

# Diagnose a failure offline with CounterexampleHealer (0 cloud tokens)
quadgate pvq triage --spec specs/billing.triad.json --failure-reason "Invariant violated"

# Full daemon + Z3 + statechart + offline driver self-verification
quadgate doctor --verify --json
```

#### Minimal Python SDK Example

```python
import asyncio
from quadgate.contracts import GateEvent, GateType, HarnessType
from quadgate.kernel.gates import GateEngine, load_cartridge

engine = GateEngine(load_cartridge("software_engineering"))
event = GateEvent(
    gate=GateType.INTAKE,
    session_id="demo",
    turn_index=1,
    workspace_root=".",
    harness=HarnessType.GENERIC,
    prompt_text="Fix quota check so used never exceeds limit in billing.py",
)
verdict = asyncio.run(engine.evaluate(event))
print(verdict.action.value, verdict.cloud_egress_allowed)
```

#### FizzBee Cross-Platform Notes
- **Linux / macOS:** Run `python scripts/install_fizzbee.py` (installs official `fizzbee-io/fizzbee` `v0.5.4` release binary to `~/.quadgate/tools/fizzbee/fizz`) or `brew install fizzbee-io/fizzbee/fizzbee`. QuadGate automatically executes `fizz` / `fizzbee` and parses its canonical stdout verdict (`"PASSED: Model checker completed successfully"` — avoiding upstream's exit-`0`-on-failure trap).
- **Windows:** Upstream `fizzbee-io/fizzbee` ships Linux and macOS tarballs only (no native `.exe`). QuadGate runs out-of-the-box via **`z3-solver`** + its built-in **`python_bfs`** state-space fallback, or you can attach external FizzBee via **WSL2** or **Docker** (`ghcr.io/fizzbee-io/fizzbee:latest`).

---

## 📊 Reproducible Benchmarks

### Level 1 Verification Suite (`2026-12-07` Offline Proof Audit · `$0.00` Live API Spend)

| Track | Baseline / Stage 0 | **QuadGate Level 1 (Measured)** | Notes |
| :--- | :---: | :---: | :--- |
| **B1. Z3 SMT vs. `{T-1, T, T+1}` Sweep** | `2/4` (`50.0%`) caught; `5.89 ms` p50 | **`4/4` (`100.0%`)** caught; **`3.94 ms` p50** | Catches interior & `a + b > limit` bugs; fails closed on `z3.unknown`; UNSAT `3.0x` faster (`16.40 ms`) |
| **B2. Gate 4 `CounterexampleHealer`** | Blind `PROMOTE` on typos | **`10.76 ms` p50** smart routing | `SPEC_TYPO` -> `MODIFY` same tier; `REAL_CODE_BUG` (Frontier/CI/Strike 1) -> `BLOCK` |
| **B3. `ci-gate` + Stage-2C + Mermaid** | Unwired specs & flat Markdown | **`22.49 ms`** clean / **`42.91 ms`** buggy PR card | Collapsible `<details>` Mermaid (`0` syntax errors); blocks `--no-verify`, `.skip`, `QUADGATE_BYPASS` |
| **B5. Zero-Egress Offline Triage** | Cloud / disconnected | **`0.0174 ms` p50** unchanged AST skip | Changed AST routes via `classify_pvq_offline` (`2.15 ms`, `$0.00`, `0` cloud tokens) |
| **Stage-2A Red-Team (`81` Blind OOD Probes)** | Unhardened `41.38%` OOD | **`50/58` (`86.21%`)**, **`0` P0 open** | `10/11` structural (`40/40` parallel NTFS ledger appends); `8` documented P1 gaps open |

> **Honest Engineering Disclosures:**
> - **Cold Windows Python CLI Latency:** Warm in-process Z3 checks (`3.94 ms` p50) and AST skips (`0.0174 ms` p50) are sub-millisecond/low-ms; spawning fresh Windows Python subprocesses takes `~178.78 ms` p50 (`qg-shim`) and `~1.03–1.28 s` (`quadgate.cli` importing Z3 + Pydantic + YAML).
> - **AST Yield Parity Languages:** Python, TypeScript/TSX, JavaScript, Rust, and Go are supported.
> - **Compliance Scope:** SHA-256 `AuditLedger` records map cleanly to SOC 2 controls (`CC6.1 / CC7.2 / CC8.1`), but QuadGate does not replace a third-party CPA SOC 2 Type II audit report.

### Live Multi-Model API Benchmark (`v0.1.2` · `1,293` SHA-256 Receipts)

Full live-API telemetry across `1,007` baseline receipts ([`benchmarks/reports/real_live_results.jsonl`](benchmarks/reports/real_live_results.jsonl)) and `286` verification receipts ([`benchmarks/reports/real_live_v012_verify.jsonl`](benchmarks/reports/real_live_v012_verify.jsonl)) alongside `420` paired release/stress trials:

| Benchmark Set (`105` Pairs Each) | Pass@1 (`Base -> QG`) | Total Cost (`Base -> QG`) | Median Speed `p50` | Scorecard |
| :--- | :---: | :---: | :---: | :--- |
| **Set 0: Release Coding + Knowledge** | `88.6% -> 100.0%` | `$24.2967 -> $5.6089` (`-76.9%`) | `19.34s -> 4.89s` (`3.95x`) | [`v1_release_proof.md`](benchmarks/reports/v1_release_proof.md) |
| **Set 1: Long-Context KV & Air-Gap** | `74.3% -> 100.0%` | `$36.8723 -> $7.1310` (`-80.7%`) | `31.43s -> 15.11s` (`2.08x`) | [`stress_set1_long_context.md`](benchmarks/reports/stress_set1_long_context.md) |
| **Set 2: Tool Cache & ECC Routing** | `100.0% -> 100.0%` | `$23.2109 -> $5.0862` (`-78.1%`) | `6.71s -> 11.89s` (`0.56x`) | [`stress_set2_tool_cache_routing.md`](benchmarks/reports/stress_set2_tool_cache_routing.md) |
| **Set 3: Adversarial Resilience** | `34.3% -> 99.0%` | `$30.0802 -> $6.3102` (`-79.0%`) | `24.66s -> 7.90s` (`3.12x`) | [`stress_set3_adversarial_resilience.md`](benchmarks/reports/stress_set3_adversarial_resilience.md) |
| **Combined (`420` Matched Pairs)** | **`74.3% -> 99.8%` (`419/420`)** | **`$114.46 -> $24.14` (`-78.9%`)** | **`21.61s -> 8.81s` (`2.45x`)** | [`LATEST_PROOF.md`](benchmarks/reports/LATEST_PROOF.md) |

```bash
# Deterministic offline dry-replay across coding + knowledge suites
python -m quadgate.cli bench --dry-replay
```

---

## 🏗 Architecture

```mermaid
flowchart LR
    H["Agent Harness (Claude Code / Cursor / Codex / Antigravity / MCP)"] --> S["qg-shim (< 2 ms Stage-2A Fail-Closed | 450 ms Fail-Open)"]
    S -->|Local IPC 127.0.0.1:8787| D["QuadGateDaemon + Pass-0 (tree-sitter + SQLite FTS5)"]
    H -->|Cold Worker Proxy 127.0.0.1:8788| P["ColdSessionProxy"]
    P --> G3["Gate 3: ECC Subagent Governor"]
    D --> G1["Gate 1: Turn-1 Intake & Air-Gap"]
    D --> G2["Gate 2: Stage-2A/2B/2C + .formal Lock Firewall"]
    D --> G4["Gate 4: Z3 + FizzBee + CounterexampleHealer"]
    G4 --> CI["quadgate ci-gate ($0/PR Collapsible Mermaid Card)"]
```

### How QuadGate Compares

| Feature / Tool | **QuadGate (Apache-2.0 Free)** | Cloud PR Bots *(CodeRabbit, Cursor Bugbot, Qodo)* | Standalone Solvers *(mcp-solver, CrossHair)* | Runtime Agents *(InnerWarden, NeMo)* |
| :--- | :---: | :---: | :---: | :---: |
| **Pricing** | **`$0` Open Source** | `$24–$72/dev/mo` or `~$1–$1.50/PR` | `$0` OSS | `$0` OSS / `$49/agent/mo` |
| **Live `Z3` SMT Proofs** | **Yes (`3.94 ms` p50, fail-closed)** | No (LLM review) | Yes | No |
| **`.formal` SHA-256 Lock + Yield Parity** | **Yes (Py, TS, JS, Rust, Go)** | No | No | No |
| **Stage-2C Anti-Gaming + 1-Strike Typos** | **Yes** | No | No | No |
| **Offline Zero-Egress IDE Cage** | **Yes** | Cloud SaaS by default | No | Partial / Rust eBPF |
| **Multi-Platform (`Claude`, `Cursor`, `Codex`, `AGY`, `CI`)** | **Yes (all 7 surfaces)** | PR / Single IDE | MCP or Python only | Linux / Chat only |

---

## 🔧 CLI & MCP Reference

<details>
<summary>All CLI Subcommands, Domain Cartridges, Classifier Drivers & Configuration</summary>

### Core CLI Commands
- `quadgate init --harness <antigravity|claude-code|codex|cursor|mcp>` — Install hooks, MCP config, `.cursor/rules/pvq-formal.mdc`, and `.claude/commands/pvq-*.md`.
- `quadgate daemon start|stop|status` — Manage persistent localhost daemon (`127.0.0.1:8787`) & cold proxy (`127.0.0.1:8788`).
- `quadgate pvq prereqs|check|solve|statechart|triage` — Formal verification toolchain CLI.
- `quadgate ci-gate --base-ref origin/main --format markdown|json` — Zero-egress PR gate.
- `quadgate doctor [--verify] [--json]` — Daemon latency, Z3 self-probe, and statechart verification.
- `quadgate mcp` — Start JSON-RPC 2.0 stdio MCP bridge (`7` tools).

### Classifier Drivers (`quadgate/drivers/`)
`zero_dep` (offline BM25 + heuristics, default air-gap), `onnx_local` (INT8 ONNX), `layaa`, `decision1`, `jev`, `logprob_fallback` — all calibrated via conformal `Temperature Scaling` / `Isotonic Regression` (`ECE <= 0.05`).

### Domain Cartridges (`quadgate/cartridges/`)
`software_engineering`, `knowledge_vault`, `financial_ops`, `legal_redline`.

</details>

---

## 🤝 Contributing & Docs

Contributions, `ClassifierDriver` backends, `DomainCartridge` YAML specs, and `.fizz` benchmarks are welcome (`< 100`-line extension guides in [`CONTRIBUTING.md`](CONTRIBUTING.md)).

- [`ARCHITECTURE.md`](ARCHITECTURE.md) — 4-gate equations, Pass-0 `tree-sitter` + FTS5 design, and topology.
- [`examples/`](examples/) — Ready-to-drop configs for Antigravity, Claude Code, Cursor, Codex CLI, MCP, and GitHub Actions.
- [`benchmarks/reports/LATEST_PROOF.md`](benchmarks/reports/LATEST_PROOF.md) — Signed receipts and benchmark breakdowns.
- [`llms.txt`](llms.txt) & [`llms-full.txt`](llms-full.txt) — Machine-readable context for AI coding assistants & LLM search.
- [`SECURITY.md`](SECURITY.md) & [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md).

## 📄 License

Free and open source under the **Apache-2.0 License**. See [`LICENSE`](LICENSE).
