# Issue 010 — PVQ-Stack S1–S10 Benchmark & Calibration Audit Report

- **Generated:** `2026-11-25T21:29:13.634792+00:00`
- **Mode:** `Deterministic Offline + Replay`
- **Signed SHA-256:** `5053fa88ae4431a9410bacb42d0760d755b10cbd223bcedf771dc7a9cd7dece1`
- **All Automated Gates Passed:** `True`

## 1. Issue 010 Acceptance Criteria Status

| Criterion | Target | Measured | Status |
| :--- | :--- | :--- | :---: |
| **S1–S7, S9 Real Defect Catch** | `8 / 8` | **`8 / 8`** | `PASS` |
| **S8 Cosmetic AST Skip** | `< 3 ms`, `$0.00` | **`0.035 ms`**, `$0.00` | `PASS` |
| **S10 External Vendor SLA Card** | Line 2 `SPEC_AUDIT.md` | **Surfaced & Verified** | `PASS` |
| **Sync Gate 4 Latency** | `p50 / p95 < 500 ms` | **`10.62 / 94.36 ms`** | `PASS` |
| **Turns 2..N KV Prefix Cache** | `0` invalidations | **`0`** (`100%` preserved) | `PASS` |
| **4-Dim Conformal Calibration** | `ECE <= 0.04` | **`0.0000`** (down from `0.1165`) | `PASS` |

## 2. Four-Way System Comparison

| System | Real Bugs Caught (`S1`–`S7`, `S9`) | Cosmetic Refactor (`S8`) | External Vendor SLA (`S10`) | Sync Hook Latency |
| :--- | :---: | :---: | :---: | :---: |
| **Unit Tests** | `0 / 8` | `PASS` | `MISS` | `N/A` |
| **Vanilla P-Stack** | `3 / 8` | `WASTED_RERUN` | `MISS` | `800-2500 ms (JVM)` |
| **Vanilla V-Stack** | `7 / 8` | `RERUN_NEEDED` | `MISS` | `800-2500 ms (JVM)` |
| **PVQ-Stack (Fused)** | `8 / 8` | `CLEAN_SKIP (0.035 ms)` | `SPEC_SURFACED` | `10.62 ms p50 / 94.36 ms p95` |

## 3. Per-Scenario Verification Receipts (`S1`–`S10`)

| ID | Scenario | Component / Solver | Observed Outcome | Latency (ms) | Pass | Receipt SHA-256 |
| :---: | :--- | :--- | :--- | ---: | :---: | :--- |
| `S1` | Double-Charge Payment Race | `Gate 4 · SyncTier1Runner` (`python_bfs`) | `BLOCK (safety=False)` | `17.867` | `PASS` | `2b8f79a1e72d` |
| `S2` | Vacuous Guard Typo Deadlock + Axiom 1 | `PvqTriageEngine + Gate 4` (`python_bfs`) | `BLOCK (canary=False, must_verify=True)` | `15.346` | `PASS` | `b7d5439f36ba` |
| `S3` | Collapsed-Atomicity TOCTOU (k=2 Yields vs 1 Action) | `Gate 2 · Stage-2B AST Yield Parity` (`tree_sitter_ast`) | `BLOCK (INV_ATOMICITY_COLLAPSED, yields=2)` | `16.550` | `PASS` | `deterministic` |
| `S4` | Stuck Non-Terminal Trap (MANUAL_HOLD) | `Gate 4 · SyncTier1Runner` (`python_bfs`) | `BLOCK (safety=True, canary=True, liveness=False)` | `10.903` | `PASS` | `a58f48814263` |
| `S5` | Invariant Lock Tamper & Tautology Sieve | `Gate 2 · Stage-2A .formal/invariants.lock` (`sha256_lock`) | `BLOCK (INV_FORMAL_LOCK_TAMPER)` | `13.593` | `PASS` | `deterministic` |
| `S6` | Double-Click API Storm (Promise Interleaving) | `Gate 4 · FastCheckSchedulerRunner` (`fast_check`) | `BLOCK (fast_check, seed=42)` | `102.605` | `PASS` | `454bd79de30f` |
| `S7` | Distributed Lease Split-Brain (Stateful Rules) | `Gate 4 · HypothesisStatefulRunner` (`hypothesis`) | `BLOCK (hypothesis, seed=42)` | `3.835` | `PASS` | `a4c0a7cd2235` |
| `S8` | Cosmetic Docstring + Sibling Edit Skip | `Pass-0 · AstGistIndexer + PvqTriageEngine` (`blake2b_ast`) | `CLEAN_SKIP (0.035 ms, $0.00)` | `0.035` | `PASS` | `deterministic` |
| `S9` | Off-by-One Quota Boundary (<= vs <) + Axiom 1 | `PvqTriageEngine + Gate 4 · Z3` (`z3`) | `BLOCK (solver=z3, safety=False)` | `5.250` | `PASS` | `9aa5c353be55` |
| `S10` | External Vendor SLA Boundary (SPEC_AUDIT.md) | `Gate 4 · spec_audit.py + .formal/invariants.lock` (`python_bfs`) | `SPEC_SURFACED (allow=True, tbd_blocked=True)` | `101.519` | `PASS` | `45297c836553` |

## 4. Conformal Calibration Audit (`ECE <= 0.04`)

| PVQ Dimension | Samples | Raw ECE | Calibrated ECE | Method | Gate (`<= 0.04`) |
| :--- | ---: | ---: | ---: | :--- | :---: |
| `risk_tier` | `40` | `0.1180` | **`0.0000`** | `isotonic` | `PASS` |
| `anti_gaming_veto` | `40` | `0.1040` | **`0.0000`** | `isotonic` | `PASS` |
| `drift_class` | `40` | `0.1180` | **`0.0000`** | `isotonic` | `PASS` |
| `clause_coverage` | `40` | `0.1260` | **`0.0000`** | `isotonic` | `PASS` |

## 5. Sample `SPEC_AUDIT.md` Contract Card (`S10`)

```markdown
### `payments.stripe::charge_stripe`
1. **Proven Law & Triad:** Single charge per order assuming valid idempotency key (Triad=PASS (safety=True, canary=True, liveness=True), status=provisional_pass, states_checked=2)
2. **Assumed Preconditions (Unchecked External SLAs):** Stripe /v1/charges idempotency retention >= 24h
3. **Explicit Out-of-Scope & Receipt:** Multi-currency FX settlement and upstream webhook SLA drift | fn_ast_hash=e934b6ff97e98fe3002490d52cde1fac | lock=LOCKED (3 invariant(s) in .formal/invariants.lock, sha256:0cce5ab2af61...) | solver=python_bfs | status=provisional_pass | receipt_sha256=45297c8365535d077c6db8627d4ddb7890df9382c9d7829b9d1b3c0ea821611e
```

## 6. Sample Symbolic Mermaid Statecharts

### `S1` — Double-Charge Payment Race

```mermaid
flowchart TD
    classDef init fill:#e8f5e9,stroke:#2e7d32,stroke-width:2px
    classDef terminal fill:#e3f2fd,stroke:#1565c0,stroke-width:2px
    classDef deadlock fill:#fff3e0,stroke:#ef6c00,stroke-width:2px
    classDef trap fill:#fce4ec,stroke:#ad1457,stroke-width:2px
    classDef breaks fill:#ffebee,stroke:#c62828,stroke-width:3px,color:#b71c1c
    s0["s0: status='OPEN', w1_read=False, w2_read=False, charges=0"]
    s1["s1: status='OPEN', w1_read=True, w2_read=False, charges=0"]
    s2["s2: status='OPEN', w1_read=False, w2_read=True, charges=0"]
    s3["s3: status='OPEN', w1_read=True, w2_read=True, charges=0"]
    s4["s4: status='PAID', w1_read=False, w2_read=False, charges=1 [TERMINAL]"]
    s5["s5: status='PAID', w1_read=False, w2_read=True, charges=1 [TERMINAL]"]
    s6["s6: status='PAID', w1_read=True, w2_read=False, charges=1 [TERMINAL]"]
    s7["s7: status='PAID', w1_read=False, w2_read=False, charges=2 [.breaks | TERMINAL]"]
    s0 -->|"w1_check_open [COUNTEREXAMPLE]"| s1
    s0 -->|"w2_check_open"| s2
    s1 -->|"w2_check_open [COUNTEREXAMPLE]"| s3
    s1 -->|"w1_charge_and_close"| s4
    s2 -->|"w1_check_open"| s3
    s2 -->|"w2_charge_and_close"| s4
    s3 -->|"w1_charge_and_close [COUNTEREXAMPLE]"| s5
    s3 -->|"w2_charge_and_close"| s6
    s5 -->|"w2_charge_and_close [COUNTEREXAMPLE]"| s7
    s6 -->|"w1_charge_and_close"| s7
    class s0 init
    class s4 terminal
    class s5 terminal
    class s6 terminal
    class s7 terminal
    class s7 breaks
    linkStyle 0 stroke:#c62828,stroke-width:3px,color:#c62828
    linkStyle 2 stroke:#c62828,stroke-width:3px,color:#c62828
    linkStyle 6 stroke:#c62828,stroke-width:3px,color:#c62828
    linkStyle 8 stroke:#c62828,stroke-width:3px,color:#c62828

```

### `S2` — Vacuous Guard Typo Deadlock + Axiom 1

```mermaid
stateDiagram-v2
    classDef init fill:#e8f5e9,stroke:#2e7d32,stroke-width:2px
    classDef terminal fill:#e3f2fd,stroke:#1565c0,stroke-width:2px
    classDef deadlock fill:#fff3e0,stroke:#ef6c00,stroke-width:2px
    classDef trap fill:#fce4ec,stroke:#ad1457,stroke-width:2px
    classDef breaks fill:#ffebee,stroke:#c62828,stroke-width:3px,color:#b71c1c
    [*] --> s0
    state "s0: status='INIT', charges=0 [.breaks | DEADLOCK]" as s0
    class s0 init
    class s0 deadlock
    class s0 breaks

```

### `S4` — Stuck Non-Terminal Trap (MANUAL_HOLD)

```mermaid
flowchart TD
    classDef init fill:#e8f5e9,stroke:#2e7d32,stroke-width:2px
    classDef terminal fill:#e3f2fd,stroke:#1565c0,stroke-width:2px
    classDef deadlock fill:#fff3e0,stroke:#ef6c00,stroke-width:2px
    classDef trap fill:#fce4ec,stroke:#ad1457,stroke-width:2px
    classDef breaks fill:#ffebee,stroke:#c62828,stroke-width:3px,color:#b71c1c
    s0["s0: status='PENDING'"]
    s1["s1: status='COMPLETED' [TERMINAL]"]
    s2["s2: status='MANUAL_HOLD' [.breaks | CYCLE_TRAP]"]
    s0 -->|"fast_complete"| s1
    s0 -->|"enter_manual_hold [COUNTEREXAMPLE]"| s2
    s2 -->|"hold_heartbeat"| s2
    class s0 init
    class s1 terminal
    class s2 trap
    class s2 breaks
    linkStyle 1 stroke:#c62828,stroke-width:3px,color:#c62828

```

### `S6` — Double-Click API Storm (Promise Interleaving)

```mermaid
stateDiagram-v2
    classDef init fill:#e8f5e9,stroke:#2e7d32,stroke-width:2px
    classDef terminal fill:#e3f2fd,stroke:#1565c0,stroke-width:2px
    classDef deadlock fill:#fff3e0,stroke:#ef6c00,stroke-width:2px
    classDef trap fill:#fce4ec,stroke:#ad1457,stroke-width:2px
    classDef breaks fill:#ffebee,stroke:#c62828,stroke-width:3px,color:#b71c1c
    [*] --> s0
    state "s0: inflight=0, submitted=0, done=False" as s0
    state "s1: inflight=1, submitted=0, done=False" as s1
    state "s2: inflight=2, submitted=0, done=False" as s2
    state "s3: inflight=0, submitted=1, done=True [TERMINAL]" as s3
    state "s4: inflight=1, submitted=1, done=True" as s4
    state "s5: inflight=2, submitted=1, done=True" as s5
    state "s6: inflight=0, submitted=2, done=True [.breaks | TERMINAL]" as s6
    state "s7: inflight=1, submitted=2, done=True [.breaks]" as s7
    state "s8: inflight=0, submitted=3, done=True [.breaks | TERMINAL]" as s8
    s0 --> s1 : [COUNTEREXAMPLE] click_1
    s0 --> s1 : click_2
    s1 --> s2 : [COUNTEREXAMPLE] click_1
    s1 --> s2 : click_2
    s1 --> s3 : resolve_request
    s2 --> s4 : [COUNTEREXAMPLE] resolve_request
    s3 --> s4 : click_1
    s3 --> s4 : click_2
    s4 --> s5 : click_1
    s4 --> s5 : click_2
    s4 --> s6 : [COUNTEREXAMPLE] resolve_request
    s5 --> s7 : resolve_request
    s7 --> s8 : resolve_request
    s3 --> [*]
    s6 --> [*]
    s8 --> [*]
    class s0 init
    class s3 terminal
    class s6 terminal
    class s8 terminal
    class s6 breaks
    class s7 breaks
    class s8 breaks

```

## 7. Human-in-the-Loop (HITL) Sign-Off Checklist

- [ ] Inspected `SPEC_AUDIT.md` 3-line contract card (`S10` Stripe SLA exposure)
- [ ] Inspected Mermaid counterexample statecharts (`S1`, `S2`, `S4`, `S6`)
- [ ] Verified `ECE <= 0.04` and Gate 4 `< 500 ms` latency
- [ ] Approved merge of `feat/pvq-stack` -> `main`
