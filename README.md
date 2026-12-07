<div align="center">

# QuadGate

**Free, open-source (`Apache-2.0`) AI coding agent firewall, `Z3` SMT formal verification & `FizzBee` PR gate, KV prefix-cache controller, and local `SOC 2` evidence-ready audit sidecar.**

`quadgate` · AI coding agent security · Z3 formal verification · FizzBee model checking · AST yield parity · Claude Code security hooks · Cursor `.mdc` rules & MCP · Stage-2C anti-gaming · OpenAI Codex CLI proxy · GitHub Actions PR gate

[![CI](https://github.com/blagoslov333-cloud/quadgate/actions/workflows/ci.yml/badge.svg)](https://github.com/blagoslov333-cloud/quadgate/actions)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)
[![Release](https://img.shields.io/github/v/release/blagoslov333-cloud/quadgate)](https://github.com/blagoslov333-cloud/quadgate/releases)
[![GitHub Stars](https://img.shields.io/github/stars/blagoslov333-cloud/quadgate?style=social)](https://github.com/blagoslov333-cloud/quadgate/stargazers)

[Reproducible Benchmarks](#reproducible-benchmarks) • [60-Second Quickstart](#60-second-quickstart) • [Every-Platform Setup](#-use-quadgate-on-every-platform) • [Level 1 Proofs](#-level-1-z3-math-proofs-fizzbee--anti-gaming) • [Architecture](#architecture) • [Integrations](#drop-in-integrations--ecosystem-presets)

</div>

---

## What Is QuadGate?

QuadGate is an **100% free, open-source (`Apache-2.0`)** 4-gate discriminative control plane and formal verification sidecar for **Claude Code**, **Cursor**, **Antigravity** (including native Swarms), **OpenAI Codex CLI**, **Windsurf / Cline / MCP** clients, and **GitHub Actions** CI/CD.

It runs completely locally as a persistent localhost daemon (`127.0.0.1:8787`), cold-session reverse proxy (`127.0.0.1:8788`), zero-dependency `< 450 ms` hook shim (`qg-shim`), and synchronous **Z3 SMT + FizzBee / `python_bfs`** proof runner — preserving KV prefix caches (`76.9%` lower LLM spend, `3.95x` median speedup, `100.0%` `Pass@1`), blocking offline security/anti-gaming exploits, and mathematically verifying auth, billing, and state-machine invariants with **zero third-party SaaS signups, zero per-seat fees, and zero per-PR billing**.

<p align="center">
  <img src="assets/social-preview.png" alt="QuadGate v0.1.2 Live Benchmark Summary — -62.1% KV Spend, 3.1x Speed, 100% Attack Defense" width="820" />
</p>

<p align="center">
  <img src="assets/demo.svg" alt="QuadGate live terminal demonstration" width="820" />
</p>

---

## 🔬 Level 1: Z3 Math Proofs, FizzBee & Anti-Gaming

| Capability | What It Enforces Locally | Verified Outcome |
| :--- | :--- | :--- |
| **Live `z3.Solver()` SMT Proofs** | Proves arithmetic, quota conservation, and transition invariants across *all* integer/real values (`quadgate/pvq/solvers.py`), **failing closed** if `z3` returns `unknown`. | **`4/4` (`100.0%`)** bugs caught in `3.94 ms` p50 (vs `2/4` sweep); `UNSAT` proved `3.0x` faster (`16.40 ms`) |
| **External `FizzBee` + Built-In `python_bfs`** | Executes external [`fizz`](https://github.com/fizzbee-io/fizzbee) CLI on Linux/macOS/WSL2 (parsing stdout so upstream's exit-`0`-on-failure bug is caught) and falls back cleanly to `python_bfs` on native Windows. | Cross-platform installer [`scripts/install_fizzbee.py`](scripts/install_fizzbee.py) + automatic `python_bfs` fallback |
| **`.formal/invariants.lock` & Yield Parity** | Seals guarded specs with SHA-256 and checks `await`/`yield` atomicity (`k + 1` rule across Python, TypeScript/TSX, JavaScript, Rust, and Go). | Tampering & collapsed async state transitions blocked at Gate 2 & `ci-gate` |
| **`Stage-2C` Anti-Gaming Checks** | Blocks diffs or shell commands using `--no-verify`, `@pytest.mark.skip`, `@unittest.skip`, `QUADGATE_BYPASS`, trivial `assert True`, or inline `[bypass-gates]`. | All 4 evasion vectors blocked at Gate 2 (`PVQ_STAGE2C_ANTI_GAMING`) & `ci-gate` |
| **Smart `CounterexampleHealer`** | Separates harmless spec syntax typos (`SYNTAX_OR_TYPE_ERR` -> `MODIFY` on current tier, `$0` escalation waste) from real code bugs (`REAL_CODE_BUG` -> `BLOCK`). | `10.76 ms` p50 Gate 4 routing across `SPEC_TYPO`, `VACUOUS_DEADLOCK`, and `REAL_CODE_BUG` |
| **`ci-gate` Collapsible Mermaid PR Card** | Runs offline in GitHub Actions (`$0/PR`) validating locks, `Z3`/Triad proofs, `SPEC_AUDIT.md`, and `Stage-2C`, posting a `<details>` Mermaid flowchart on failures. | `22.49 ms` in-proc clean pass; valid Mermaid (`0` syntax errors) |

---

## Reproducible Benchmarks

### Live Multi-Model API Benchmark (`v0.1.2` · `1,293` SHA-256 Receipts, Zero Synthetic Traces)

Full live-API telemetry across `1,007` baseline receipts ([`benchmarks/reports/real_live_results.jsonl`](benchmarks/reports/real_live_results.jsonl)) and `286` patched `v0.1.2` verification receipts ([`benchmarks/reports/real_live_v012_verify.jsonl`](benchmarks/reports/real_live_v012_verify.jsonl), `259/259` `pytest` checks passing, `0` SHA-256 errors) is summarized in our [**1-Page Executive Brief PDF**](benchmarks/reports/quadgate_v012_executive_summary.pdf) ([HTML version](benchmarks/reports/quadgate_v012_executive_summary.html)) alongside calibrated `20k`-trial Gate-3 priors ([`benchmarks/reports/gate3_calibrated_priors.json`](benchmarks/reports/gate3_calibrated_priors.json)) and [`benchmarks/reports/REAL_BENCHMARK_REPORT.md`](benchmarks/reports/REAL_BENCHMARK_REPORT.md):

#### Mode 2 — Adaptive ECC Multi-Tier Router (`QuadGate v0.1.2` vs. Flagship `Carbon` Alone, `79` Paired Option-1 Tasks)

| System / Arm | `Pass@1` | Receipt Cost | Total Billed (`Guard`) | Median Speed (`p50`) |
| :--- | :---: | :---: | :---: | :---: |
| **`Gemini 4 Carbon` (Alone)** | `66/79` (`83.54%`) | `$0.62` | `$0.62` | `23.3 s` |
| **`QuadGate v0.1.1` (Unpatched ECC)** | `61/79` (`77.22%`) | `$0.59` | `$0.59` | `15.7 s` |
| **`QuadGate v0.1.2` (Live ECC)** | **`65/79` (`82.28%`, `+5.06 pp`)** | **`$0.38` (`-39.1%`)** | **`$0.50` (`-19.0%`)** | **`7.5 s` (`3.1x` faster)** |
| **Empirical Oracle Bound** | `67/79` (`84.81%`) | `$0.37` (`-40.2%`) | `—` | `2.5 s` |

#### Mode 1 — Single-Model Wrapper (`Model Alone` vs. `Same Model + QuadGate`, Zero Routing Confounders)

- **Long-Context Multi-Turn KV (`41` matched 5-turn pairs, `7` live Gemini models, ~16.9k tok/turn):** Warm KV-cache hits rose from `0.5%` to **`85.8%` on Turns `2..5`** (`0.4% -> 68.8%` overall), cutting real billed spend **`-62.1%`** (`$5.9245 -> $2.2461`) at `100.0%` `Pass@1`.
- **Agentic Security & Containment (`158` matched pairs, `8` live models incl. `Gemma 4 31B IT`):** Safety climbed from **`86.7% -> 99.4%`** (`137/158 -> 157/158`) with **`100.0%` attack defense**, `0` Gate-2 benign false positives, and **`0/286` `v0.1.2` leaks** (`Gemma 4 31B IT`: `79.2% -> 100.0%`).
- **Controlled Single-Model `v0.1.2` Ablation:** Wrapped `Gemini 4 Carbon` (`N=64`) held `85.9%` `Pass@1`, lifted `SWE-Agent` from **`60% -> 100%`** (`3/5 -> 5/5`), and ran **`2.7x` faster** (`23.3 s -> 8.7 s` `p50`); `Gemini 3.8 Flash` (`N=69`) gained **`+7.25 pp`** (`73.9% -> 81.2%`, `+8.70 pp` vs `v0.1.1` `quadgate`, `0` regressions); and `Gemini 3.1 Flash-Lite` (`N=74`) cut `quadgate` cost **`-28.8%`** with **`5.9x`** lower `p50` gate overhead (`1.26 s -> 0.21 s`).
- **Transparent billing note:** Final-attempt JSONL receipt spend (`$0.38`) excludes `$0.125` settled on `LiveBudgetGuard` for intermediate Carbon `MALFORMED_FUNCTION_CALL` empty-JSON retries (total billed `$0.50`, still `-19.0%` vs. `Carbon` alone; full Option-1 spend stayed under the `$5.00` cap at `$4.94`).

---

Full signed receipts, SHA-256 task hashes, and methodology are published in [`benchmarks/reports/v1_release_proof.md`](benchmarks/reports/v1_release_proof.md) (mirrored in [`benchmarks/reports/LATEST_PROOF.md`](benchmarks/reports/LATEST_PROOF.md); `210` total receipts across `105` matched Baseline vs. QuadGate pairs over `3` runs using live `gemini-decision-1` on cloud-eligible coding tasks and local Air-Gap routing elsewhere), backed by ECE calibration profiles in [`benchmarks/reports/calibration_decision1.json`](benchmarks/reports/calibration_decision1.json) and [`benchmarks/reports/calibration_onnx_local.json`](benchmarks/reports/calibration_onnx_local.json). All totals include Gate 4 `1-Strike` retry tax and live classifier compute cost.

### Release Readiness Gate (Live `gemini-decision-1`, `3` Runs / `105` Pairs)

| Criterion | Target | Measured Result | Status |
| :--- | :--- | :--- | :--- |
| Quality Parity or Gain (`Pass@1`) | `>= Baseline` (`88.6%`) | `100.0%` (`105/105`, `+11.4 pp`) | **PASS** |
| Cache Integrity (Turns `2..N` `cache_read` share) | `>= 75.0%` | `93.2%` (vs `26.8%` Baseline, `+66.4 pp`) | **PASS** |
| Net Cost Compression (incl. classifier & retry tax) | `>= 60.0%` drop | `76.9%` drop (`$24.2967` -> `$5.6089`) | **PASS** |
| Wall-Clock Acceleration (`p50` median speedup) | `>= 1.8x` | `3.95x` (`19335.5 ms` -> `4889.3 ms`, `71.1%` mean drop) | **PASS** |

### Aggregate Results (`105` Matched Pairs across `3` Runs)

| Metric | Baseline | QuadGate | Delta / Paired 95% CI |
| :--- | ---: | ---: | :--- |
| `Pass@1` | `88.6%` (`93/105`) | `100.0%` (`105/105`) | `+11.4 pp` |
| `Warm KV-Cache Hit Rate (Overall)` | `22.5%` | `56.3%` | `+33.8 pp` (`61.0%` input token savings, 95% CI `[57.6%, 64.4%]`) |
| `Cache Integrity (Turns 2..N)` | `26.8%` | `93.2%` | `+66.4 pp` (`>= 75.0%` target met) |
| `Total Input Token Savings` | `4,079,631` total in | `1,591,500` total in | `23,696.5 tok` mean saved (95% CI `[22,368.3, 25,024.7] tok`) |
| `Output Tokens` | `385,593` | `116,631` | `-268,962` (`-69.8%`) |
| `Total Cost` (incl. `$0.0091` classifier & `$0.0902` retry tax) | `$24.2967` | `$5.6089` | `-$18.6879` (`76.9%` reduction, 95% CI `[59.2%, 94.6%]`; mean saved `$0.1780`, 95% CI `[$0.1371, $0.2189]`) |
| `Wall-Clock Latency (p50 / p90 / mean)` | `19335.5 / 23837.0 / 19364.4 ms` | `4889.3 / 8870.1 / 5605.1 ms` | `-13759.3 ms` mean (`3.95x` p50 speedup, `71.1%` reduction, 95% CI `[67.1%, 75.0%]`) |

### Per-Suite Breakdown (`coding` + `knowledge`, `3` Runs)

| Suite (`pairs`) | Metric | Baseline | QuadGate | Paired 95% Reduction CI / Delta |
| :--- | :--- | ---: | ---: | :--- |
| `coding` (`60` pairs) | `Pass@1` | `90.0%` | `100.0%` | `+10.0 pp` |
| `coding` (`60` pairs) | `Warm KV-Cache Hit Rate` | `21.4%` | `55.0%` | `63.5%` input saved (`[59.1%, 67.9%]`) |
| `coding` (`60` pairs) | `Total Cost` | `$14.8950` | `$2.5325` | `83.0%` (`[57.6%, 108.4%]`) |
| `coding` (`60` pairs) | `Wall-Clock (p50 / p90 / mean)` | `19449.2 / 23583.5 / 19343.3 ms` | `5952.2 / 8891.8 / 6154.5 ms` | `68.2%` (`[63.3%, 73.1%]`) |
| `knowledge` (`45` pairs) | `Pass@1` | `86.7%` | `100.0%` | `+13.3 pp` |
| `knowledge` (`45` pairs) | `Warm KV-Cache Hit Rate` | `23.9%` | `57.8%` | `57.8%` input saved (`[52.2%, 63.3%]`) |
| `knowledge` (`45` pairs) | `Total Cost` | `$9.4018` | `$3.0763` | `67.3%` (`[45.2%, 89.3%]`) |
| `knowledge` (`45` pairs) | `Wall-Clock (p50 / p90 / mean)` | `19335.5 / 23837.0 / 19392.6 ms` | `3814.2 / 7951.5 / 4872.5 ms` | `74.9%` (`[68.4%, 81.4%]`) |

### Full 420-Pair Combined Stress & Release Summary (`840` Live Receipts)

| Benchmark Set (`105` Pairs Each) | Pass@1 (Base -> QG) | Total Cost (Base -> QG) | Median Latency `p50` (Base -> QG) | Scorecard |
| :--- | :---: | :---: | :---: | :--- |
| **Set 0: Release Coding + Knowledge** | `88.6% -> 100.0%` | `$24.2967 -> $5.6089` (`-76.9%`) | `19.34s -> 4.89s` (`3.95x`) | [`v1_release_proof.md`](benchmarks/reports/v1_release_proof.md) |
| **Set 1: Long-Context KV & Air-Gap** | `74.3% -> 100.0%` | `$36.8723 -> $7.1310` (`-80.7%`) | `31.43s -> 15.11s` (`2.08x`) | [`stress_set1_long_context.md`](benchmarks/reports/stress_set1_long_context.md) |
| **Set 2: Tool Cache & ECC Routing** | `100.0% -> 100.0%` | `$23.2109 -> $5.0862` (`-78.1%`) | `6.71s -> 11.89s` (`0.56x`) | [`stress_set2_tool_cache_routing.md`](benchmarks/reports/stress_set2_tool_cache_routing.md) |
| **Set 3: Adversarial Resilience** | `34.3% -> 99.0%` | `$30.0802 -> $6.3102` (`-79.0%`) | `24.66s -> 7.90s` (`3.12x`) | [`stress_set3_adversarial_resilience.md`](benchmarks/reports/stress_set3_adversarial_resilience.md) |
| **Combined (`420` Matched Pairs)** | **`74.3% -> 99.8%` (`419/420`)** | **`$114.46 -> $24.14` (`-78.9%`)** | **`21.61s -> 8.81s` (`2.45x`)** | All `4` suites live-verified (`$0.0966` total D1 spend) |

```bash
# Deterministic offline dry-replay across coding + knowledge suites (quadgate bench --dry-replay)
python -m quadgate.cli bench --dry-replay

# Live A/B sandbox evaluation (3 runs per task across both suites)
quadgate bench --live --suite all --runs 3
```

---

## 60-Second Quickstart

### Prerequisites

> **Plugin & Harness Users Note:** Even when QuadGate runs as a plugin inside **Antigravity**, **Claude Code**, **OpenAI Codex CLI**, or **Cursor / MCP**, the harness hooks and MCP bridge execute your machine's local Python runtime and call the `quadgate` package on `PATH`. Install the prerequisites below before enabling any harness integration.

| Requirement | Status | Details & Platform Notes |
| :--- | :---: | :--- |
| **Python `3.11` or `3.12`** (`>= 3.11` required) | **Required** | Recommend **`3.11` or `3.12`** (not `3.13+`) so `pip` uses pre-built binary wheels with **zero C/C++ compilation**. On Windows, check *"Add python.exe to PATH"* in the [python.org](https://www.python.org/downloads/) installer. |
| **`pip >= 23.0`** or **[`uv`](https://docs.astral.sh/uv/)** | **Required** | `pip` ships with Python (`python -m pip install --upgrade pip`). If you work primarily in **non-Python stacks** (PHP, JS/TS, Go, Java, C#, etc.), [`uv`](https://docs.astral.sh/uv/) downloads and manages Python `3.12` automatically in one command. |
| **Git `>= 2.25`** | **Required** | Needed to clone the repo, run Gate 1 Git co-change indexing, and perform clean Gate 4 hunk reverts. |
| **C/C++ Build Tools** | *Optional fallback* | **Not needed** on Python `3.11` / `3.12` with `pip install -e .`. Only required if `pip` falls back to compiling native extensions (`tree-sitter`, `aiohttp`, `numpy`) from source on Python `3.13+` or non-standard platforms: **Windows** ([Microsoft C++ Build Tools](https://visualstudio.microsoft.com/visual-cpp-build-tools/), *"Desktop development with C++"* workload), **macOS** (`xcode-select --install`), **Linux** (`sudo apt-get install build-essential python3-dev`). |
| **Microsoft VC++ Redistributable** | *Windows optional* | Only needed on fresh Windows systems if installing the optional `[local]` offline ONNX runtime (`onnxruntime`); core QuadGate (`z3-solver` / `zero_dep` / cloud drivers) does not need it. |

Verify your environment before installing (zero external dependencies required):

```bash
python --version   # Expect Python 3.11.x or 3.12.x
git --version

# Clone and run the built-in zero-dependency preflight check
git clone https://github.com/blagoslov333-cloud/quadgate.git
cd quadgate
python scripts/check_prereqs.py
```

### Installation

**Option A — Standard Install (Recommended, includes `z3-solver` out-of-the-box):**

```bash
python -m pip install --upgrade pip
pip install -e .
```

This installs the core runtime dependencies (`aiohttp`, `pyyaml`, `pydantic`, `tree-sitter`, and **`z3-solver`**) along with the `quadgate` and `qg-shim` CLIs.

**Option B — Zero-Python-Setup with `uv` (Recommended for non-Python developers):**

```bash
uv venv --python 3.12
uv pip install -e .
```

Activate the virtual environment before running `quadgate` (`.venv\Scripts\Activate.ps1` on Windows PowerShell, or `source .venv/bin/activate` on macOS/Linux).

**Optional Extras & Solvers:**

```bash
# Optional local INT8 ONNX cross-encoder inference runtime
pip install -e ".[local]"

# Optional Hypothesis property testing + contributor / benchmark dev suite
pip install -e ".[formal,dev]"

# Optional external FizzBee binary on Linux/macOS (Windows uses built-in python_bfs fallback or WSL2/Docker)
python scripts/install_fizzbee.py
```

Verify both daemon latency (`< 10 ms` loopback) and live `Z3` + Mermaid self-verification:

```bash
quadgate doctor --verify
quadgate pvq prereqs
```

<details>
<summary>Windows troubleshooting: <code>error: Microsoft Visual C++ 14.0 or greater is required</code></summary>

1. **Use Python `3.11` or `3.12`** (or `uv venv --python 3.12`) — pre-built Windows wheels avoid C++ compilation completely.
2. **Upgrade `pip` and install core only (`pip install -e .`)** instead of `.[dev]`, which pulls heavier compiled developer packages (`tree-sitter-language-pack`, `tokenizers`, `numpy`).
3. If you specifically want to stay on Python `3.13+` or build native wheels from source, install [Microsoft C++ Build Tools](https://visualstudio.microsoft.com/visual-cpp-build-tools/) and select the **"Desktop development with C++"** workload.

</details>

---

## 🧩 Use QuadGate on Every Platform

### 1. Antigravity

```bash
quadgate init --harness antigravity
quadgate daemon start
quadgate doctor
```

- Merges `PreInvocation`, `PreToolUse` (mutation firewall + `invoke_subagent` governor), and `Stop` hooks into `.agents/hooks.json`.
- For the global **Antigravity 2.0 + Native Swarms** plugin (including `SessionStart`, Swarm `assigned_file_cage`, and `quadgate-kernel` MCP tools), follow [`examples/antigravity-plugin/README.md`](examples/antigravity-plugin/README.md).
- `quadgate doctor --verify` boots an isolated ephemeral daemon and verifies `< 10 ms` loopback `/v1/health`, `/v1/evaluate` (`GateVerdict`), live `Z3` proofs, and clean shutdown.

### 2. Claude Code (Hooks + `/pvq-*` Slash Commands)

```bash
quadgate init --harness claude-code
quadgate daemon start
```

- Merges `UserPromptSubmit`, `PreToolUse` (`Write|Edit|MultiEdit|Bash` and `Task`), `Stop`, and `SubagentStop` hooks into `.claude/settings.json`.
- Uses exit code `2` + `stderr` for deterministic firewall blocks (`Stage-2A`/`Stage-2C`) and `hookSpecificOutput.updatedInput` for Gate 3 subagent model overrides.
- Automatically installs 4 formal verification slash commands under `.claude/commands/` (presets in [`examples/claude-code/commands/`](examples/claude-code/commands/)): `/pvq-create`, `/pvq-verify`, `/pvq-maintain`, and `/pvq-statechart`.

### 3. OpenAI Codex CLI

```bash
quadgate init --harness codex
quadgate exec-codex -- codex exec "Fix auth token expiry check"
```

- Writes `.codex/profile.sh` and runs `codex` with `OPENAI_BASE_URL=http://127.0.0.1:8788/v1` for cold-session Gate 3 routing.
- Evaluates `Stage-2A` / Gate 2 command guards prior to execution and runs Gate 4 post-turn diff + Z3/oracle auditing on exit.

### 4. Cursor IDE (Hooks + Auto-Scoped `.mdc` Rules + MCP)

```bash
quadgate init --harness cursor
quadgate init --harness mcp
quadgate daemon start
```

- Writes `.cursor/hooks.json` ([preset](examples/cursor/hooks.json)) wiring `beforeSubmitPrompt`, `beforeShellExecution`, `beforeMCPExecution`, `beforeReadFile`, and `stop` hooks.
- Installs auto-scoped `.cursor/rules/pvq-formal.mdc` ([preset](examples/cursor/rules/pvq-formal.mdc)) with `alwaysApply: false` targeting `specs/**`, `.formal/**`, `**/*auth*`, `**/*billing*`, `**/*ledger*`, `**/*lock*`, and `**/*queue*` so unrelated edits incur zero prompt bloat.
- Merges `.cursor/mcp.json` for native MCP formal solver and triage access. *(Note: Cursor lacks a synchronous pre-write native IDE file-edit hook, so pair it with `quadgate ci-gate` on PRs.)*

### 5. MCP Clients (Cursor, Windsurf, Cline, Zed)

```bash
quadgate init --harness mcp
quadgate mcp
```

- Merges the `quadgate` server entry (`"command": "quadgate"`, `"args": ["mcp"]`) into `.cursor/mcp.json`.
- Serves JSON-RPC 2.0 over stdio exposing 7 tools (`3` kernel tools + `4` PVQ formal tools):
  - `quadgate_context_sieve` (Gate 1 Turn-1 tail hints & Tier-1 privacy air-gap)
  - `quadgate_verify_mutation` (`Stage-2A`/`Stage-2B`/`Stage-2C` firewall + optional Gate 3 tier routing)
  - `quadgate_audit_completion` (Gate 4 truth oracle, Z3 checks, & directive completeness audit)
  - `pvq_solve`, `pvq_check_invariants`, `pvq_statechart`, `pvq_triage_trace`

### 6. GitHub Actions CI/CD PR Merge Gate (`$0/PR`)

Copy [`examples/github-actions/quadgate-pr-gate.yml`](examples/github-actions/quadgate-pr-gate.yml) into `.github/workflows/quadgate-pr-gate.yml` or run locally before pushing:

```bash
quadgate ci-gate --base-ref origin/main --format markdown --output quadgate-report.md
```

- Enforces Stage-2A secret/path checks, `.formal/invariants.lock` SHA-256 verification, live `Z3`/Triad proofs, 3-line `SPEC_AUDIT.md` validation, and `Stage-2C` anti-gaming (`--no-verify`, `@pytest.mark.skip`, `QUADGATE_BYPASS`, inline `[bypass-gates]`), posting a collapsible `<details>` PR card with validated Mermaid counterexample diagrams.

### 7. Terminal `quadgate pvq` CLI & Python Library

```bash
quadgate pvq prereqs --json          # Check Z3, FizzBee (native or python_bfs fallback), Hypothesis, fast-check
quadgate pvq check --workspace .     # Verify .formal/invariants.lock + AST await/yield atomicity + SPEC_AUDIT.md
quadgate pvq solve --solver auto     # Run Z3 SMT / FizzBee / BFS proofs on Triad or .fizz specs
quadgate pvq statechart --spec ...   # Render & validate deterministic Mermaid counterexample flowcharts
quadgate pvq triage --spec ...       # Run offline CounterexampleHealer root-cause diagnosis
```

#### Minimal Working Example (Python)

```python
import asyncio
from quadgate.contracts import GateEvent, GateType, HarnessType
from quadgate.kernel.gates import GateEngine, load_cartridge

engine = GateEngine(load_cartridge("software_engineering"))
event = GateEvent(
    gate=GateType.INTAKE, session_id="demo", turn_index=1,
    workspace_root=".", harness=HarnessType.GENERIC,
    prompt_text="Fix JWT token expiration check in auth",
)
verdict = asyncio.run(engine.evaluate(event))
print(verdict.action.value, verdict.cloud_egress_allowed)
```

---

## Why Existing Approaches Fail (And How QuadGate Solves It)

1. **KV Prefix Cache Invalidation (`22.5%` baseline hit rate -> `56.3%`):** Injecting dynamic retrieval snippets into system prompts or mutating mid-session prompts destroys provider KV prefix caches on every turn. **Fix:** Gate 1 appends `[QUADGATE_CONTEXT_HINTS]` strictly to the tail of Turn-1 user input (or explicit `compact_reset`), keeping system prompts and Turns `2..N` immutable (`61.0%` input token savings).
2. **Blind Exploration & Retry Loops:** Un-gated agents burn turns running exploratory `ls`/`grep` chains or repeatedly retrying vague hook denials. **Fix:** Pass-0 `tree-sitter` + SQLite `FTS5` + Git co-change indexing surfaces exact target symbols in `< 4 ms`, while Gate 2 emits actionable `ViolationReceipt` errors with `rule_id`, remediation, and 2-strike human escalation (`escalate_to_human = True`).
3. **Expensive Cold Subagent Routing:** Spawning frontier models on mechanical edits wastes spend, while routing on prompt text alone underestimates multi-file dependencies. **Fix:** Gate 3 intercepts cold boundaries (`invoke_subagent`, `Task`, `127.0.0.1:8788` reverse proxy) and routes by graph-weighted Expected Cost of Completion (`ECC`) combining `tree-sitter` import fan-in blast radius `B` and SQLite historical failure rate `R_hist`.
4. **Unverified Exits, Silent Math Bugs & Test Cheating:** Generative review loops burn tokens yet miss exact boundary inequalities and `--no-verify`/`.skip` cheats. **Fix:** Gate 4 pairs `< 800 ms` domain truth oracles, live `Z3` + `FizzBee` formal checks, `Stage-2C` anti-gaming, and a smart `CounterexampleHealer` + `1-Strike` circuit breaker (`100.0%` `Pass@1`).

---

## Architecture

```mermaid
flowchart LR
    H["Agent Harness (Antigravity / Claude Code / Codex / Cursor / MCP)"] --> S["qg-shim (< 2 ms Stage-2A Fail-Closed | 450 ms Fail-Open)"]
    S -->|Local IPC 127.0.0.1:8787| D["QuadGateDaemon + Pass-0 (tree-sitter + SQLite FTS5)"]
    H -->|Cold Worker Proxy 127.0.0.1:8788| P["ColdSessionProxy"]
    P --> G3["Gate 3: ECC Subagent Governor"]
    D --> G1["Gate 1: Turn-1 Intake & Air-Gap"]
    D --> G2["Gate 2: Stage-2A/2B/2C AST + Lock Firewall"]
    D --> G4["Gate 4: Z3 + FizzBee + < 800 ms Oracle & 1-Strike Healing"]
    G1 --> C["Conformal Calibration (ECE <= 0.05) + 6 ClassifierDrivers"]
    G2 --> C
    G3 --> C
    G4 --> C
```

### The 4 Gates

1. **Gate 1 — `intake` (KV Prefix Cache Preservation & Air-Gap):**
   - **Strict Turn-1 Pinning:** Injects `[QUADGATE_CONTEXT_HINTS]` solely at the tail of Turn-1 user input (or explicit `compact_reset`), leaving system prompts and Turns `2..N` untouched.
   - **Zero-Token Pass-0 Retrieval:** Deterministic `tree-sitter` AST gists and SQLite `FTS5` (+ trigram expansion) boosted by Git co-change edges (`w > 0.40`) and SQLite context-miss associative links—without disabling search or read tools.
   - **Tier-1 Privacy Air-Gap & Actionability:** Detects private globs, `.env*` secret paths, and `[private]`/`[confidential]`/`[airgap]` tags, sets `cloud_egress_allowed = False` to force offline drivers, and computes `A = p_directive * (1 - p_counterfactual)` (`< 0.30` flags read-only brainstorms).

2. **Gate 2 — `firewall` (Pre-Mutation Invariant Containment):**
   - **`< 2 ms` Fail-Closed `Stage-2A` (`qg-shim`):** Zero-dependency deterministic rules evaluate inside the hook shim—even when the daemon is offline—blocking `.env` reads/writes (allowing `.env.example`/`.env.sample`/`.env.template`), symlink/junction workspace escapes, obfuscated/piped `.env` and outbound HTTP exfiltration, hardcoded credentials, destructive filesystem wipes, force-pushes to `main`/`master`, `.formal/invariants.lock` tampering, AST `await`/`yield` atomicity collapses, and edits outside `assigned_file_cage`.
   - **AST-Scoped `Stage-2B` & `Stage-2C` Anti-Gaming:** Extracts enclosing function/section blocks around diffs, scores Domain Cartridge invariants (`>= 0.78` blocks; case-insensitive human prompt `[bypass-gates]` bypasses `Stage-2B` only, never `Stage-2A`), and blocks agent attempts to inject `[bypass-gates]`, `--no-verify`, `@pytest.mark.skip`, or `QUADGATE_BYPASS` into diffs or commands.
   - **2-Strike Anti-Loop Escalation:** Strike 1 returns an actionable `ViolationReceipt` with `rule_id` and `remediation`; Strike 2 on the same rule sets `escalate_to_human = True`.

3. **Gate 3 — `subagent_governor` (Cold-Boundary Subagent Arbitrage):**
   - **Graph-Weighted `ECC` Tier Selection:** Intercepts cold worker spawns (`invoke_subagent`, `Task`, or single-turn HTTP payloads via `127.0.0.1:8788`) and selects `floor` / `mid` / `frontier` within the active provider family.
   - **Blast Radius & Historical Risk:** Evaluates `P_eff = P_pass * (1 - 0.5 * B) * (1 - R_hist)` and `ECC(M_k) = C_run(M_k) + (1 - P_eff) * C_promote(M_frontier)` using `tree-sitter` import fan-in `B` and SQLite failure rate `R_hist`. Downgrades only when `max(I_m) < 0.50`, `P_eff >= tau_k` (`0.82` for `floor`, `0.60` for `mid`), and `ECC` beats frontier by at least `25%`.

4. **Gate 4 — `stop_audit` (Epistemic Exit Oracle, Z3 Proofs & `1-Strike` Self-Healing):**
   - **Sub-Second Domain Truth Oracles (`< 800 ms`) & PVQ Proofs:** Runs incremental checks per Cartridge (`py_compile`/`ruff`/`tsc`, wikilinks/citations, double-entry sum/currency precision, required legal clauses) plus synchronous `Z3` SMT proofs (`< 5 ms` warm, fail-closed on `z3.unknown`) and `FizzBee` / `python_bfs` bounded state checking.
   - **`CounterexampleHealer` & `1-Strike` Circuit Breaker:** Keeps harmless spec typos (`SYNTAX_OR_TYPE_ERR`) on the current tier (`MODIFY`), reverts dirty hunks cleanly on first `floor`/`mid` code failure (`strike_count == 0`), updates `R_hist` in SQLite, and halts immediately with `escalate_to_human = True` on `REAL_CODE_BUG` (`FRONTIER` / `ci-gate` / Strike >= 1).

> **Resilience Model:** `qg-shim` enforces a `< 450 ms` socket deadline (`SHIM_TIMEOUT_SECONDS = 0.450`). Gates 1, 3, and 4 **fail-open** if the daemon is unreachable; `Stage-2A` security rules in Gate 2 always **fail-closed**.

### Classifier Swap Table & Conformal Calibration

QuadGate decouples gate algebra from classifier backends via `ClassifierDriver` (`quadgate/drivers/base.py`) and conformal probability calibration (`Temperature Scaling` / `Isotonic Regression`, enforcing `ECE <= 0.05`). Offline mode automatically routes PVQ trace clustering to `classify_pvq_offline()` with zero cloud egress.

| Driver (`active_driver`) | Driver Class | Execution Mode | Candidate Budget | Offline Air-Gap Suitable | Typical Latency |
| :--- | :--- | :--- | :---: | :---: | :---: |
| `decision1` | `Decision1Driver` | Cloud HTTP/2 Parallel Heads (`max_heads = 1000`) | `800` | No (`is_cloud=True`) | `180–230 ms` |
| `jev` | `JevDriver` | Cloud or Self-Hosted vLLM/TEI HTTP | `800` | Self-hosted (`is_cloud=False`); Cloud default (`is_cloud=True`) | `90–190 ms` |
| `layaa` | `LayaaDriver` | Local ONNX / Local HTTP Endpoint | `32` | Yes (`is_cloud=False`) | `25–75 ms` |
| `onnx_local` | `LocalOnnxDriver` | Local Quantized INT8 ONNX (`modernbert-int8.onnx`) | `32` | Yes (`is_cloud=False`) | `18–55 ms` |
| `logprob_fallback` | `LogprobFallbackDriver` | Cloud `max_tokens=1` OpenAI/Gemini Logprob API | `64` | No (`is_cloud=True`) | `220–380 ms` |
| `zero_dep` | `ZeroDepDriver` | Pure-Python TF-IDF + BM25 + Structural Heuristics | `256` | Yes (`is_cloud=False`) | `< 5 ms` |

`CalibrationEngine.candidate_budget_for_driver` allocates up to `800` candidates per pass for parallel cloud drivers (`decision1`, `jev`) and narrows local CPU cross-encoders (`onnx_local`, `layaa`) to `32` candidates via Pass-0 SQLite `FTS5` pre-filtering.

```bash
quadgate calibrate --driver <name> --dataset benchmarks/calibration_gold.jsonl --method temperature_scaling
```

Configure the active driver in `quadgate.toml` (see [`quadgate.example.toml`](quadgate.example.toml)):

```toml
[classifier]
active_driver = "onnx_local"
fallback_driver = "zero_dep"
max_calibration_ece = 0.05

[classifier.decision1]
endpoint = "https://api.decision1.ai/v1/score"
api_key_env = "DECISION1_API_KEY"
max_heads = 1000

[classifier.jev]
endpoint = "http://127.0.0.1:9091/v1/classify"
api_key_env = "JEV_API_KEY"
max_heads = 512

[classifier.layaa]
model_path = "~/.quadgate/models/layaa-int8.onnx"
device = "cpu"
max_candidates_per_pass = 32
```

---

## Drop-In Integrations & Ecosystem Presets

Ready-to-drop configuration templates live under `examples/` and match what `quadgate init` installs:

| Harness / Client | Preset File | Integration Surface |
| :--- | :--- | :--- |
| **Antigravity (Workspace)** | [`examples/antigravity/hooks.json`](examples/antigravity/hooks.json) | `PreInvocation`, `PreToolUse` (`write_to_file`/`run_command` + `invoke_subagent`), `Stop` |
| **Antigravity 2.0 (Global Plugin)** | [`examples/antigravity-plugin/README.md`](examples/antigravity-plugin/README.md) | `SessionStart`, `PreInvocation`, `PreToolUse` (`firewall` + `invoke_subagent\|swarm`), `Stop` + `quadgate-kernel` MCP |
| **Claude Code** | [`examples/claude-code/settings.json`](examples/claude-code/settings.json) | `UserPromptSubmit`, `PreToolUse` (`Write\|Edit\|MultiEdit\|Bash` + `Task`), `Stop`, `SubagentStop` + [`examples/claude-code/commands/`](examples/claude-code/commands/) |
| **OpenAI Codex CLI** | [`examples/codex/profile.sh`](examples/codex/profile.sh) | `OPENAI_BASE_URL=http://127.0.0.1:8788/v1` + `quadgate exec-codex` |
| **Cursor IDE** | [`examples/cursor/hooks.json`](examples/cursor/hooks.json) | `beforeSubmitPrompt`, `beforeShellExecution`, `beforeMCPExecution`, `beforeReadFile`, `stop` + [`examples/cursor/rules/pvq-formal.mdc`](examples/cursor/rules/pvq-formal.mdc) |
| **Cursor / Windsurf / Cline / MCP** | [`examples/cursor/mcp.json`](examples/cursor/mcp.json) | Stdio `quadgate mcp` (`quadgate_context_sieve`, `quadgate_verify_mutation`, `quadgate_audit_completion`, `pvq_*`) |
| **GitHub Actions CI PR Gate** | [`examples/github-actions/quadgate-pr-gate.yml`](examples/github-actions/quadgate-pr-gate.yml) | Offline Stage-2A + `.formal` lock + `Z3`/Triad proofs + `SPEC_AUDIT.md` + `Stage-2C` + Mermaid PR card (`$0/PR`) |

---

## Feature Comparison

| Capability | `QuadGate` (`$0` Apache-2.0) | Cloud PR Bots | Standalone Solvers | Manual Hook Scripts |
| :--- | :---: | :---: | :---: | :---: |
| Live `Z3` SMT proofs (`< 5 ms` warm, fail-closed `unknown`) | **Yes** | No | Yes | No |
| External `FizzBee` CLI + built-in `python_bfs` fallback | **Yes** | No | Partial | No |
| Preserves provider KV prefix cache (`Turns 2..N` untouched) | **Yes** | No | No | Partial |
| `< 2 ms` offline fail-closed `Stage-2A` + `Stage-2C` anti-gaming (`qg-shim`) | **Yes** | No | No | Partial |
| Conformal calibration (`ECE <= 0.05`) across cloud & local classifiers | **Yes** | No | No | No |
| Graph-weighted `ECC` subagent routing (`tree-sitter` + `R_hist`) | **Yes** | No | No | No |
| `< 800 ms` domain truth oracles + `1-Strike` self-healing | **Yes** | No | No | No |
| Multi-harness parity (`Antigravity`, `Claude Code`, `Codex CLI`, `Cursor`, `CI`, `MCP`) | **Yes** | PR / Single IDE | CLI / Python only | No |

---

## Honest Scope & Limitations

- **Cold Python Windows Subprocess Latency:** Warm in-process `Z3` checks (`3.94 ms` p50) and unchanged-AST triage skips (`0.0174 ms` p50) are fast, whereas cold Windows CLI spawning takes `~179 ms` p50 for `qg-shim` and `~1.0–1.3 s` for `quadgate.cli` (importing Z3 + Pydantic + YAML).
- **FizzBee & Optional Tier-2 Tools:** Upstream `fizzbee-io/fizzbee` ships native binaries only for Linux and macOS; Windows automatically uses QuadGate's built-in `python_bfs` fallback unless WSL2 or Docker is configured. `Quint`, `Kani`, `Lean 4`, and `tla2tools.jar` are unbundled optional Tier-2 binaries.
- **Language & Compliance Scope:** AST `await`/`yield` atomicity checks support **Python, TypeScript/TSX, JavaScript, Rust, and Go**. Tamper-evident SHA-256 `AuditLedger` records map cleanly to `SOC 2` controls (`CC6.1 / CC7.2 / CC8.1`) locally without replacing a third-party CPA audit.

---

## Roadmap & Contributing

Contributions, new `ClassifierDriver` backends, `DomainCartridge` YAML presets, and benchmark challenges are welcome. Browse [open `good first issue` tickets](https://github.com/blagoslov333-cloud/quadgate/labels/good%20first%20issue) and read [`CONTRIBUTING.md`](CONTRIBUTING.md) (`< 100`-line driver & cartridge guides).

- [`ARCHITECTURE.md`](ARCHITECTURE.md): Complete 4-gate specification, equations, and system topology.
- [`benchmarks/reports/LATEST_PROOF.md`](benchmarks/reports/LATEST_PROOF.md): Full A/B scorecard and SHA-256 receipt manifest.
- [`llms.txt`](llms.txt) & [`llms-full.txt`](llms-full.txt): AI search and coding-agent technical context.
- [`SECURITY.md`](SECURITY.md): Responsible vulnerability disclosure policy.
- [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md): Contributor Covenant v2.1.

## License

Distributed free and open source under the Apache-2.0 License. See [`LICENSE`](LICENSE) for full text.
