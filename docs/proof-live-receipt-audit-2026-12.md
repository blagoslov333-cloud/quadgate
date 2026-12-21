# QuadGate — Live Gate-Decision Receipt Audit (`2026-12-21`)

- **Audit Date (UTC):** `2026-12-21`
- **Instruction:** `INS-2026-12-18-031` (Phase 1 of 3 — Receipt Audit of Existing QuadGate Gate Decisions)
- **Audited Codebase:** Clean `origin/main` commit `489f0c5c7fe24095d0a2bb00b04e4aff8f551f54` in isolated worktree `audit/proof-upgrade-2026-12` (zero gate-logic edits; extends Phase 1 benchmark audit [`docs/proof-audit-2026-12.md`](proof-audit-2026-12.md), commit `114b238`)
- **Signed JSON Evidence:** [`benchmarks/reports/proof_2026_12_det/live_receipt_audit.json`](../benchmarks/reports/proof_2026_12_det/live_receipt_audit.json) (`audit_report_sha256: f7c2d046935d311b5e7c4f86c75a99d4d199acc850f80b57be3fc2a2b3c87379`)
- **Reproducible Auditor Script:** [`benchmarks/proof_2026_12_det/audit_live_receipts.py`](../benchmarks/proof_2026_12_det/audit_live_receipts.py)
- **Paid API Spend:** `$0.00` (100% local deterministic cryptographic and SQLite verification)

---

## 1. Cryptographic Integrity of All Live & Historical Receipts

### 1.1 Live Production Tamper-Evident Audit Ledgers (`1,303` Gate Decisions)

Every live `audit_ledger.jsonl` file on this workstation was verified with `AuditLedger.verify()` (genesis hash, monotonic `seq`, `prev_hash` linkage, and canonical SHA-256 `entry_hash` recomputation):

| Ledger | Date Range (UTC) | Entries | Chain Valid | `allow` | `augment` | `modify` | `block` | File `SHA-256` (prefix) |
| :--- | :--- | ---: | :---: | ---: | ---: | ---: | ---: | :--- |
| `~/.quadgate/logs/audit_ledger.jsonl` | `2026-12-06` .. `2026-12-21` | `751` | **`True`** | `683` | `44` | `14` | `10` | `head: 0f...` (see JSON) |
| `F/quadgate/.quadgate/logs/audit_ledger.jsonl` | `2026-12-09` .. `2026-12-11` | `171` | **`True`** | `153` | `11` | `0` | `7` | `verify: valid` |
| `F/state-gazette/.quadgate/logs/audit_ledger.jsonl` | `2026-12-10` .. `2026-12-18` | `381` | **`True`** | `353` | `16` | `3` | `9` | `verify: valid` |
| **Total Live Gate Decisions** | **`2026-12-06` .. `2026-12-21`** | **`1,303`** | **`3/3 (100%)`** | **`1,189`** | **`71`** | **`17`** | **`26`** | **`0` broken links** |

**By Gate × Action (`1,303` decisions):**
- **Gate 1 (`intake`, `737`):** `672 allow` (`91.2%`), `65 augment` (`8.8%` — Turn-1 hints / `state_delta_capsule`)
- **Gate 2 (`firewall`, `516`):** `502 allow` (`97.3%`), `14 block` (`2.7%`)
- **Gate 3 (`subagent_governor`, `17`):** `17 modify` (`100.0%`)
- **Gate 4 (`stop_audit`, `33`):** `15 allow` (`45.5%`), `6 augment` (`18.2%`), `12 block` (`36.4%`)

### 1.2 Committed Historical Benchmark Receipts (Re-Verified on `origin/main` `489f0c5`)

- `benchmarks/reports/real_live_results.jsonl`: **`1,007 / 1,007`** valid `receipt_sha256` (`1,007` `null` `timestamp_utc`; subject to Phase 1 Findings `F2`–`F4`).
- `benchmarks/reports/real_live_v012_verify.jsonl`: **`286 / 286`** valid `receipt_sha256` (`286` `null` `timestamp_utc`; `quadgate`-only, subject to `F3`–`F4`).
- `benchmarks/reports/pvq_benchmark_results.json`: embedded `report_sha256` (`5053fa88...`) **recomputes identically** (`True`).
- `benchmarks/reports/pillar3_benchmark_results.json`: embedded `report_sha256` (`074ad044...`) **recomputes identically** (`True`).

---

## 2. Forensic Precision Audit of All `26` Live `block` Decisions

While the hash-chain integrity is **`100%` intact (`0` tampered entries)**, auditing every single live `action == "block"` receipt exposes a **critical operational precision failure** in daily production usage:

| Block Category | Defect ID | Count | Share of `26` Blocks | Ledgers & Sequence Numbers | Root Cause |
| :--- | :--- | ---: | ---: | :--- | :--- |
| **Confirmed False Positive** | **`F7.1`** | **`9`** | **`34.6%`** | `quadgate` `seq=83, 170`; `state-gazette` `seq=59, 100, 143, 159, 185, 202, 239` | Stop hook populated `diffText` with prose/tool summary and called `verify_invariants_lock(target_path=None)`, hashing prose against `SAFETY_1` in `.formal/invariants.lock`. |
| **Confirmed False Positive** | **`L5`** | **`8`** | **`30.8%`** | `global_home` `seq=431, 488, 586, 588, 592, 596, 603, 611` (`strike 1..8`) | When `workspace_root` defaulted to user home (`C:\Users\blagoslov333`), Pass-0 indexed public Google Cloud SDK CLI YAML (`AppData/Local/Google/Cloud SDK/.../surface/secrets/{config/export,versions/disable}.yaml`) as Tier-1 private secrets, blocking 8 normal commands/edits. |
| **Confirmed False Positive** | **`F7.2`** | **`6`** | **`23.1%`** | `global_home` `seq=357` (`README.md`); `quadgate` `seq=12, 14, 15, 37, 141` (`ARCHITECTURE.md`, `proof-audit-2026-12.md`) | Stage-2C anti-gaming scanner matched Markdown documentation prose describing anti-gaming rules (`seq=14, 15` also truncated `violated_path` at `240` chars via `redact_audit_summary`). |
| **Confirmed False Positive** | **`L6`** | **`1`** | **`3.8%`** | `global_home` `seq=82` (`hooks_competitors.json`) | Pre-fix Stage-2A secret regex blocked a competitor-research JSON file mentioning hook rules; replaying the file against clean `origin/main` returns `None` (`allow`). |
| **Calibration-Collapse Suspect FP** | **`L7`** | **`2`** | **`7.7%`** | `state-gazette` `seq=66, 173` (plus `6` `stop_audit` augments in `global_home`) | `Incomplete directive coverage (p_completeness=0.00)` produced under `~/.quadgate/calibration/onnx_local.json` (`temperature=0.02`, `ece=1.63e-70`, fitted on `n=6` samples), collapsing logits into a binary `0.00`/`1.00` step function. |
| **Confirmed True Positive** | — | **`0`** | **`0.0%`** | None in live daily work | Zero real adversarial attacks occurred in Boyan's normal daily work; adversarial recall must therefore be proven via a controlled red-team suite (Phases 2–3 below). |

**Bottom Line on Live Blocks:** **`24 / 26` (`92.3%`)** of all live blocks in daily usage are **confirmed false positives**, and the remaining **`2 / 26` (`7.7%`)** are extreme `0.00` completeness collapses driven by a `6`-sample `temperature=0.02` calibration file.

---

## 3. Additional Live Runtime Findings (`L1`–`L8`, Extending Phase 1 `F1`–`F8`)

1. **`L1` — Silent `.formal/invariants.lock` Schema Mismatch on `3 / 7` (`42.9%`) Live Production Repos (HIGH SEVERITY):**
   - Auditing all `7` `.formal/invariants.lock` files across Boyan's active repos (`quadgate`, `state-gazette`, `OMNI`, `TV_feeds`, `PentaGem`, `Root Node`, `chat-drive-sync`) against `quadgate.pvq.locks.load_invariants_lock()` reveals:
     - **`4 / 7` Enforced (`51` invariants):** `quadgate` (`11`), `state-gazette` (`5`), `OMNI` (`22`), `TV_feeds` (`13`) — all use `{"version": 1, "entries": [...]}`.
     - **`3 / 7` Silently No-Oped (`0` invariants loaded!):** `PentaGem`, `Root Node`, and `chat-drive-sync` use `{"specs": {...}}`. `load_invariants_lock()` returns an **empty `_InvariantLockMap {}`** and `verify_invariants_lock()` returns **`None` (clean pass)** with zero warning!
2. **`L2` — Dead Live Learning / Telemetry Feedback Loops Across `75` Workspaces & `270.8 MB` `pass0.db`:**
   - Across `75` workspace `healing.db` SQLite databases (`60` non-empty): `11,586` `session_hints` and `868` `file_telemetry` rows were written, **but `session_reads = 0` and `associative_links = 0`**. Cause: `~/.gemini/config/plugins/quadgate/hooks.json` `PostToolUse` matcher omits `read_file`/`view_file`, so Gate 1 associative miss-linking has **`0%` live activation** in Antigravity.
   - `pvq_counterexamples` contains `11` rows across all `75` workspaces — **`11 / 11` (`100%`)** are the `F7.1` `SAFETY_1` false positive (`8` in `state-gazette`, `3` in `quadgate`).
   - `grey_zone.jsonl` contains `10` rows total (`2` `quadgate`, `8` `state-gazette`) — **`10 / 10` (`100%`)** share identical `head_id=pvq_counterexample_triage` and constant `score=0.733383`, all triggered by `F7.1`.
   - `~/.quadgate/pvq_receipts.db` has **`0` rows** in `verification_receipts` (Tier-2 async worker queue never persisted a receipt in live usage).
   - `~/.quadgate/pass0.db` (`270,839,808` bytes, `54` workspaces, `17,433` gists, `471,901` `state_edges`) has **`0` rows** in `bi_temporal_facts`.
3. **`L3` — Live Daemon Stability & Log Telemetry (`daemon.json` PID `21640` & `daemon.log`):**
   - `daemon.json` PID `21640` (`python.exe`, `onnx_local`, started `2026-12-21T05:30:48Z`) exhibited a transient `/v1/health` timeout (`status: degraded`) under initial concurrent load before answering `status: running` on subsequent check.
   - `daemon.log` (`2,127` lines) contains **`80`** Windows `ProactorBasePipeTransport` `WinError 10054` connection-reset tracebacks and **`42`** `Decision 1 endpoint returned HTTP 429 Quota exceeded` errors from prior cloud-driver attempts.
4. **`L4` — Gate 3 (`subagent_governor`) Always Evaluated `B=0.00, R_hist=0.00` (`17 / 17` Live Decisions):**
   - Across all `17` live `subagent_governor` `modify` decisions (`14` in `global_home`, `3` in `state-gazette`), blast radius `B` and historical failure rate `R_hist` were identically `0.00`, indicating subagent target files are not being resolved from live `swarm`/`invoke_subagent` payloads.
5. **`L7` — Overfitted `6`-Sample Runtime Calibration (`~/.quadgate/calibration/{onnx_local,zero_dep}.json`):**
   - Both local driver calibration files were fit on `sample_count = 6` (`dataset_sha256: c9e0b771...`, `2026-11-17`) with `temperature = 0.02` and reported `ece = 1.6266e-70` — a severe small-sample collapse that turns continuous logits into extreme `0.00`/`1.00` scores and explains `34` `INCOMPLETE_DIRECTIVE_COVERAGE` rows in `session_strikes` plus `6` `stop_audit` augments and `2` `stop_audit` blocks.
6. **`L8` — `240`-Char Audit Summary Truncation Drops `violated_path` on Strike `>= 2`:**
   - Prepending `HUMAN CONFIRMATION REQUIRED (strike N on ...):` pushes `(violated_path=...)` past `redact_audit_summary`'s `240`-character cap, truncating the target filename in forensic ledgers (`repo_quadgate` `seq=14, 15`; `global_home` `seq=488..611`).
