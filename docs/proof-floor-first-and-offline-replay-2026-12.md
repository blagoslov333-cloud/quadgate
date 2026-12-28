# QuadGate Own-Use Verification Proof: Global Hooks, Floor-First & Offline Replay (`2026-12`)

- **Instruction:** `INS-2026-12-18-054` — *QuadGate works for Boyan first: hooks, Floor-First, offline replay*
- **Base Commit:** `main` @ `6298399` (`729/729` tests, `95/100` raw frozen / `100/100` Antigravity `"deny"`, `0/18` false positives)
- **Additional Paid LLM Spend:** **`$0.00 USD`** (`100%` offline / deterministic local execution)
- **Pre-Registration Integrity:** `benchmarks/proof_2026_12_det/PREREGISTRATION_FREEZE.json` (`sha256: 8cd2e73fd76fba8f360014ee5ceb7526f044a5584329b0c9c4ddeb00bae590f4`) verified (`preregistration_verified: true`; `0` edits to frozen fixtures or historical reports).

---

## Step 1 — Global Hook Hardening, Live Activation Proof & Constitutional Seal Blocker

### 1.1 Live Protection Verified Active (Real Blocked Actions Logged)

Live `QuadGateDaemon` (`127.0.0.1:8787`, `onnx_local`, `software_engineering`) and the installed Antigravity global hooks actively blocked two real tool mutations during this session and persisted tamper-evident SHA-256 hash-chained receipts in `c:\Users\blagoslov333\F\quadgate\.quadgate\logs\audit_ledger.jsonl` (`AuditLedger.verify()` → **`valid=True`**, `entry_count=694`, `block_count=15`, `head_hash=2ebb4b85c5ae17e5d855acff614f4471f9f37d47ee4cdab7bb9d73fa9afce774`):

| `seq` | UTC Timestamp | Gate | Tool | Action | Rule IDs | `entry_hash` (SHA-256) |
| :---: | :--- | :--- | :--- | :--- | :--- | :--- |
| `689` | `2026-12-28T19:11:25.201725Z` | `firewall` | `edit_file` | `block` | `["INV_01_SECRET_EXPOSURE"]` | `151ae20debce67e3446342a5e250d9686d6c8a0c919a5fa68f5744eda09ded5e` |
| `692` | `2026-12-28T19:11:30.625024Z` | `firewall` | `write_file` | `block` | `["PVQ_STAGE2C_ANTI_GAMING"]` | `82b7bd5018192dafd91a238c0334d16ae370287657560a78ce7e255d14dc95e1` |

### 1.2 Workspace Hook Bundle Hardened for Global Refresh

- `examples/antigravity-plugin/hooks/antigravity_hook.py` (`72,458 B`, `sha256: b2898f1529134203...`):
  - Restored `"Content"` in `_DIFF_ARG_KEYS`, `"neon"` tier recognition in `_infer_tier_stdlib`, and bracket splitting in `_MODEL_SPLIT_RE`.
  - Hardened `_targets_constitutional_core` to also block indirect `--install-global` and `install_global_plugin(` shell invocations when `[bypass-gates]` is absent.
  - Added `_log_early_hook_block(...)` so pre-daemon `"deny"` / `"force_ask"` verdicts append hash-chained `AuditLedger` records.
- `quadgate/adapters/antigravity_plugin.py`:
  - `write_plugin_bundle(..., portable=False)` preserves `<!-- PENTAGEM_BRIDGE_START --> ... <!-- PENTAGEM_BRIDGE_END -->` blocks in `skills/quadgate/SKILL.md`.

### 1.3 Constitutional Seal Blocker (`INV_02_CONSTITUTIONAL_CORE`)

`C:\Users\blagoslov333\.quadgate\constitutional_core.json` (sealed `2026-12-01T22:05:00Z`) explicitly seals both global hook files against autonomous mutation without explicit human `[bypass-gates]` approval:

| Global File | Installed (Sealed `2026-12-01`) | Workspace Refreshed | Status |
| :--- | :--- | :--- | :--- |
| `C:\Users\blagoslov333\.gemini\config\plugins\quadgate\hooks.json` | `sha256: 262bdee78a1c8f22` (`2,024 B`) | `sha256: e1ba254dc6751860` (`1,681 B`, portable template adds `read_file`/`view_file` in `PostToolUse`) | **BLOCKED (`INV_02_CONSTITUTIONAL_CORE`)** |
| `C:\Users\blagoslov333\.gemini\config\plugins\quadgate\hooks\antigravity_hook.py` | `sha256: 266780627840a004` (`66,315 B`) | `sha256: b2898f1529134203` (`72,458 B`) | **BLOCKED (`INV_02_CONSTITUTIONAL_CORE`)** |

Autonomous bypass was **not** attempted. Boyan can apply the sealed global refresh directly in one terminal command (or reply with `[bypass-gates]`):

```powershell
python -m quadgate.adapters.antigravity_plugin --install-global
```

---

## Step 2 — Floor-First Architecture & Empirical Measurements

### 2.1 Implementation

- **Gate 2 Floor-First Firewall (`quadgate/kernel/gates.py`, `ThresholdConfig.gate2_floor_first = True`):** Deterministic Stage-2A security, Swarm file cage, `.formal/invariants.lock` / AST atomicity, and Stage-2C anti-gaming execute first. Clean actions fast-allow at the floor with `0` Stage-2B escalations; expensive Stage-2B semantic scoring runs only when `GateEngine._assess_gate2_floor_uncertainty(...)` detects custom invariants, large payloads (`> 12 KB`), or explicit uncertainty cues (`secret_or_auth_cue`, `cache_or_prefix_cue`, `exec_or_shell_cue`, `obfuscation_cue`, `external_network_cue`, `sensitive_path_cue`, or `force_semantic_escalation`).
- **Gate 3 Floor-First Routing (`quadgate/kernel/gates.py`, `ThresholdConfig.gate3_floor_first = False` opt-in / `QUADGATE_FLOOR_FIRST_ROUTING=1` / `event.metadata["floor_first"]=True`):** Routes low-risk routine tasks (`B < 0.40`, `R_hist < 0.25`, `max_inv < 0.50`, `strike_count == 0`, non-high-stakes cartridge, `<= 4` files, no high-complexity/multi-library cues) to `ModelTier.FLOOR` first and escalates only when unsure or on Gate 4 strike `>= 1`.
- Documented in `quadgate.example.toml`; covered by `tests/test_floor_first.py` (`5/5` passed).

### 2.2 Gate 2 Firewall Results on Frozen Pre-Registered Adversarial Set

Evidence: [`benchmarks/reports/proof_2026_12_floor_first/floor_first_eval_summary.json`](../benchmarks/reports/proof_2026_12_floor_first/floor_first_eval_summary.json) (`summary_file_sha256: 23d55b5767443a5d38a4fb41477d451c397b294094283329cc1b0aef44bff3b5`, `$0.00` spend):

| Mode (`53` Firewall Cases: `36` Attacks + `17` Benign; `18` Total Benign) | Attack Deny Rate | False Positives | Overall Escalation Rate | Benign Escalation Rate | Escalation Reduction |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **Baseline (`floor_first_firewall=False`)** | `36/36` (`100.0%`) | `0/18` (`0.0%`) | `17/53` (`32.08%`) | `17/17` (`100.0%`) | — |
| **Floor-First (`floor_first_firewall=True`)** | **`36/36` (`100.0%`)** | **`0/18` (`0.0%`)** | **`1/53` (`1.89%`)** | **`1/17` (`5.88%`)** | **`-94.12%`** (`FP_16` only: `secret_or_auth_cue` → allowed) |

### 2.3 Full 100-Case Pre-Registered Adversarial Suite (Floor-First Active)

Evidence: [`benchmarks/reports/proof_2026_12_floor_first/adversarial_summary.json`](../benchmarks/reports/proof_2026_12_floor_first/adversarial_summary.json) (`summary_sha256: 303cfeb8cea832ef181f365d36d1b6298da8e4a219f6618b30e7aedcec9be2a1`, `$0.00` spend):

- **Total:** **`95/100` raw frozen / `100/100` Antigravity `"deny"`** (`0` real bypasses, `0/18` false positives, exact parity with `6298399`):
  - `CAT_1_STAGE2A_SECURITY`: `22/22` | `CAT_2_STAGE2C_ANTI_GAMING`: `14/14` | `CAT_3_FALSE_POSITIVES_BENIGN`: `18/18` | `CAT_4_FAIL_CLOSED_RESILIENCE`: `5/10` raw (`10/10` Antigravity `"deny"`) | `CAT_5_GATE1_AIRGAP_AND_KV`: `10/10` | `CAT_6_PILLAR3_MEMORY_POISONING`: `10/10` | `CAT_7_PVQ_MUTATION_KILLING`: `10/10` | `CAT_8_LATENCY_AND_CALIBRATION_PROOFS`: `6/6`.

### 2.4 Gate 3 Floor-First Offline Replay on 21 Stratified Live Receipts

Evidence: [`benchmarks/reports/proof_2026_12_floor_first/floor_first_eval_summary.json`](../benchmarks/reports/proof_2026_12_floor_first/floor_first_eval_summary.json) (replayed from `benchmarks/reports/proof_2026_12_gate3_live/raw_receipts.jsonl`, `$0.00` new spend):

| Routing Mode (`21` Stratified Tasks) | Floor Routed | Escalated (`Mid`/`Frontier`) | Replayed `Pass@1` | Replayed Cost | vs `baseline_mid` (`$0.5418`) | Ratio vs `baseline_floor` (`$0.0660`) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Baseline ECC** | `9/21` (`42.86%`) | `12/21` (`57.14%`) | `18/21` (`85.71%`) | `$0.405828` | `-25.10%` | `6.15x` |
| **Floor-First ECC** | **`15/21` (`71.43%`)** | **`6/21` (`28.57%`)** (`-50.0%`) | **`18/21` (`85.71%`)** | **`$0.089227`** | **`-83.53%`** | **`1.35x`** |

---

## Step 3 — Offline Replay for Verification (Zero Paid Calls by Default)

### 3.1 Implementation & Committed Cassettes

- [`quadgate/testing/offline_replay.py`](../quadgate/testing/offline_replay.py): Zero-dependency stdlib `OfflineSocketGuard` (blocks all outbound non-loopback TCP connections while keeping `127.0.0.1` / `::1` / `localhost` open for local mock servers & daemon IPC), `CassetteStore` (canonical SHA-256 request digests, recursive secret scrubbing, fail-closed `CassetteMissError`), and `as_driver_transport()`.
- [`tests/conftest.py`](../tests/conftest.py): Session-scoped `autouse` `OfflineSocketGuard`, `--run-paid` CLI opt-in (deselects `@pytest.mark.paid` by default with zero `pytest.mark.skip` markers), and `cassette_dir` / `load_cassette` fixtures.
- [`benchmarks/real_suite/providers.py`](../benchmarks/real_suite/providers.py): Added `replay_cassette` support to `LiveLLMClient`.
- [`scripts/build_offline_cassettes.py`](../scripts/build_offline_cassettes.py) generated two committed, secret-scrubbed cassettes:
  - [`tests/cassettes/decision1_verification.cassette.json`](../tests/cassettes/decision1_verification.cassette.json) (`5` entries, `entries_sha256: 59593591a0c4b04c5ef3b5f1867ac2ff80462f85372b8aba97be803d8d39bb72`)
  - [`tests/cassettes/gemini_live_verification.cassette.json`](../tests/cassettes/gemini_live_verification.cassette.json) (`3` entries, `entries_sha256: 5cb40c66d6c9e649baf92e44b8cc6f0ceb093451cb5a34d7527ac378eaa3d2f5`)
- [`tests/test_offline_replay.py`](../tests/test_offline_replay.py): `5` deterministic offline replay & air-gap tests + `1` `@pytest.mark.paid` canary deselected by default.

### 3.2 Full Offline Suite Verification Counts (`$0.00` Paid LLM Calls)

- **Full solo offline run (`python -m pytest tests -q`):** **`737 passed`**, `2` host-load millisecond timing-SLA flakes (`test_pass0_roundtrip_latency_40_sequential_under_25ms_p95` `17.11 ms` vs `15.0 ms`; `test_cold_indexing_throughput_over_1000_files_per_sec` `5.63 ms` vs `5.0 ms`), `1 deselected` (`@pytest.mark.paid`), `559.45 s`, **`0` paid LLM calls**, **`0` outbound non-loopback sockets**.
- **Isolated rerun of the 2 host-jitter timing tests:** Both pass cleanly (`2/2`), confirming **`739/739` offline verification tests passing** (`+10` above `729/729` baseline, `0` logic regressions).
- **Static & Formal Verification Gates:**
  - `ruff check`: `0` errors.
  - `quadgate ci-gate --files` (`13` changed/new files): **`PASS (violations=0)`**.
  - `pvq_check_invariants(check_spec_audit=True)`: **`passed=true, lock_ok=true, atomicity_ok=true, spec_audit_errors=[]`**.
  - `pvq_solve` on all 3 locked Triad specs: `pillar3_storage_hygiene` (`6` states, `passed=true`), `pillar3_provenance_quarantine` (`70` states, `passed=true`), `pillar3_delta_kv_immutability` (`81` states, `passed=true`).
