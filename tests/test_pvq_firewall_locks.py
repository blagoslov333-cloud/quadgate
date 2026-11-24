"""Vertical TDD tests for Issue 003: Stage-2A .formal/invariants.lock & AST yield atomicity firewall."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from quadgate.adapters.antigravity_plugin import write_plugin_bundle
from quadgate.adapters.mcp_bridge import McpBridgeAdapter
from quadgate.contracts import (
    GateEvent,
    GateType,
    InvariantLockEntry,
    VerdictAction,
    ViolationReceipt,
)
from quadgate.index.ast_gists import AstGistIndexer
from quadgate.kernel.daemon import DaemonConfig, QuadGateDaemon
from quadgate.kernel.gates import GateEngine, load_cartridge
from quadgate.pvq.locks import (
    LOCK_REL_PATH,
    canonicalize_invariant_text,
    check_atomicity_yield_parity,
    compute_invariant_sha256,
    extract_model_transition_count,
    extract_spec_invariants,
    has_verified_atomic_db_guard,
    load_invariants_lock,
    refresh_invariants_lock,
    verify_invariants_lock,
    write_invariants_lock,
)
from quadgate.shim import (
    _sha256_hex,
    _shim_canonicalize_invariant_text,
    _shim_extract_spec_invariants,
    check_stage2a_deterministic_security,
    run_shim,
)


@pytest.fixture(autouse=True)
def _isolate_quadgate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Isolate tests from any global ~/.quadgate daemon state."""
    monkeypatch.setenv("QUADGATE_HOME", str(tmp_path / "_qg_home"))
    monkeypatch.delenv("QUADGATE_DAEMON_URL", raising=False)
    monkeypatch.delenv("QUADGATE_DAEMON_PORT", raising=False)
    monkeypatch.delenv("QUADGATE_DAEMON_HOST", raising=False)
    monkeypatch.delenv("QUADGATE_DAEMON_TOKEN", raising=False)
    monkeypatch.delenv("QUADGATE_TOKEN_PATH", raising=False)
    monkeypatch.delenv("QUADGATE_STATE_PATH", raising=False)


def test_pure_python_sha256_fips180_4_and_canonical_invariant_parity() -> None:
    vectors: list[bytes] = [
        b"",
        b"abc",
        b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq",
        b"a" * 55,
        b"a" * 56,
        b"a" * 64,
        b"a" * 128,
        b"balance >= -1000 /\\ charges <= 1",
        "∀x ∈ Accounts : balance[x] >= 0".encode(),
    ]
    for data in vectors:
        assert _sha256_hex(data) == hashlib.sha256(data).hexdigest()

    variants = [
        "balance >= -1000",
        "  balance   >=   -1000  # trailing Python/YAML comment\n",
        "/* block comment */ balance >= -1000 // C line comment",
        "(* TLA+ block *) balance >= -1000 \\* TLA+ line comment",
        "balance >= -1000 -- SQL comment",
        '"balance >= -1000"',
    ]
    expected_canon = "balance >= -1000"
    expected_sha = hashlib.sha256(expected_canon.encode("utf-8")).hexdigest()

    for raw in variants:
        assert canonicalize_invariant_text(raw) == expected_canon
        assert _shim_canonicalize_invariant_text(raw) == expected_canon
        assert compute_invariant_sha256(raw) == expected_sha
        assert _sha256_hex(_shim_canonicalize_invariant_text(raw).encode("utf-8")) == expected_sha


def test_extract_spec_invariants_across_json_yaml_fizzbee_and_tla() -> None:
    # 1. JSON spec
    json_spec = json.dumps(
        {
            "invariants": {
                "INV_NO_OVERDRAFT": "balance >= -1000",
                "INV_SINGLE_CHARGE": {"formula": "charges <= 1", "kind": "safety"},
            },
            "canary": {"CANARY_COMPLETE": "not (state == 'DONE')"},
            "liveness": ["eventually(state in ['DONE', 'FAILED'])"],
        }
    )
    ext_json = extract_spec_invariants(json_spec, "specs/ledger.json")
    assert _shim_extract_spec_invariants(json_spec, "specs/ledger.json") == ext_json
    by_id_json = {item["invariant_id"]: item for item in ext_json}
    assert by_id_json["INV_NO_OVERDRAFT"]["kind"] == "safety"
    assert by_id_json["INV_NO_OVERDRAFT"]["canonical_text"] == "balance >= -1000"
    assert by_id_json["INV_SINGLE_CHARGE"]["canonical_text"] == "charges <= 1"
    assert by_id_json["CANARY_COMPLETE"]["kind"] == "canary"
    assert by_id_json["LIVENESS_1"]["kind"] == "liveness"

    # 2. YAML spec
    yaml_spec = """
invariants:
  - id: INV_NO_OVERDRAFT
    formula: "balance >= -1000  # must hold"
  - id: INV_POSITIVE_LIMIT
    expression: "credit_limit >= 0"
canary:
  CANARY_REACHABLE_SETTLED: "not settled"
liveness:
  LIVE_EVENTUAL_SETTLE: "eventually settled"
"""
    ext_yaml = extract_spec_invariants(yaml_spec, "specs/ledger.yaml")
    assert _shim_extract_spec_invariants(yaml_spec, "specs/ledger.yaml") == ext_yaml
    by_id_yaml = {item["invariant_id"]: item for item in ext_yaml}
    assert by_id_yaml["INV_NO_OVERDRAFT"]["canonical_text"] == "balance >= -1000"
    assert by_id_yaml["INV_POSITIVE_LIMIT"]["canonical_text"] == "credit_limit >= 0"
    assert by_id_yaml["CANARY_REACHABLE_SETTLED"]["kind"] == "canary"
    assert by_id_yaml["LIVE_EVENTUAL_SETTLE"]["kind"] == "liveness"

    # 3. FizzBee (.fizz) spec
    fizz_spec = """
atomic action Init:
    balance = 100
    state = "PENDING"

always assertion NoOverdraft:
    # Account cannot drop below -1000
    return balance >= -1000

canary assertion ReachableDone:
    return not (state == "DONE")

always eventually assertion EventuallyTerminal:
    return state in ("DONE", "ABORTED")
"""
    ext_fizz = extract_spec_invariants(fizz_spec, "specs/ledger.fizz")
    assert _shim_extract_spec_invariants(fizz_spec, "specs/ledger.fizz") == ext_fizz
    by_id_fizz = {item["invariant_id"]: item for item in ext_fizz}
    assert by_id_fizz["NoOverdraft"]["kind"] == "safety"
    assert by_id_fizz["NoOverdraft"]["canonical_text"] == "balance >= -1000"
    assert by_id_fizz["ReachableDone"]["kind"] == "canary"
    assert by_id_fizz["EventuallyTerminal"]["kind"] == "liveness"

    # 4. TLA+ (.tla) spec
    tla_spec = r"""
---- MODULE Ledger ----
VARIABLES balance, charges, pc

Init == /\ balance = 100 /\ charges = 0 /\ pc = "start"

Withdraw ==
    /\ balance >= 50
    /\ balance' = balance - 50
    /\ charges' = charges + 1
    /\ pc' = "done"

Next == Withdraw

INV_NO_OVERDRAFT == balance >= -1000

Invariant ==
    /\ balance >= -1000
    /\ charges <= 1

CanaryComplete == pc /= "done"

LivenessProp == WF_vars(Next) => <>(pc = "done")

THEOREM Spec => []Invariant
PROPERTY EventualDone == <>(pc = "done")
====
"""
    ext_tla = extract_spec_invariants(tla_spec, "specs/Ledger.tla")
    assert _shim_extract_spec_invariants(tla_spec, "specs/Ledger.tla") == ext_tla
    by_id_tla = {item["invariant_id"]: item for item in ext_tla}
    assert "Withdraw" not in by_id_tla
    assert "Init" not in by_id_tla
    assert by_id_tla["INV_NO_OVERDRAFT"]["canonical_text"] == "balance >= -1000"
    assert by_id_tla["Invariant"]["canonical_text"] == r"/\ balance >= -1000 /\ charges <= 1"
    assert by_id_tla["CanaryComplete"]["kind"] == "canary"
    assert by_id_tla["LivenessProp"]["kind"] == "liveness"
    assert by_id_tla["EventualDone"]["kind"] == "liveness"


def test_invariants_lock_crud_and_sub_millisecond_tamper_detection_s5(tmp_path: Path) -> None:
    spec_rel = "specs/ledger.fizz"
    original_spec = (
        "always assertion INV_NO_OVERDRAFT:\n"
        "    return balance >= -1000\n\n"
        "canary assertion CANARY_DONE:\n"
        "    return not completed\n\n"
        "always eventually assertion LIVE_DONE:\n"
        "    return completed or aborted\n"
    )
    spec_file = tmp_path / spec_rel
    spec_file.parent.mkdir(parents=True)
    spec_file.write_text(original_spec, encoding="utf-8")

    refreshed = refresh_invariants_lock(tmp_path, spec_rel, original_spec)
    assert len(refreshed) == 3
    lock_file = tmp_path / LOCK_REL_PATH
    assert lock_file.is_file()

    loaded = load_invariants_lock(tmp_path)
    assert len(loaded) == 3
    assert "INV_NO_OVERDRAFT" in loaded
    assert f"{spec_rel}::INV_NO_OVERDRAFT" in loaded
    assert loaded["INV_NO_OVERDRAFT"].sha256 == compute_invariant_sha256("balance >= -1000")

    # 1. Unmodified or comment-only changes pass cleanly
    commented_spec = original_spec.replace(
        "return balance >= -1000",
        "return   balance >= -1000   # cosmetic comment",
    )
    assert (
        verify_invariants_lock(
            tmp_path,
            target_path=spec_rel,
            proposed_text=commented_spec,
        )
        is None
    )

    # 2. Direct edit to `.formal/invariants.lock` is blocked
    direct_lock_receipt = verify_invariants_lock(
        tmp_path,
        target_path=".formal/invariants.lock",
        proposed_text='{"version": 1, "entries": []}',
    )
    assert direct_lock_receipt is not None
    assert direct_lock_receipt.rule_id == "INV_FORMAL_LOCK_TAMPER"
    assert direct_lock_receipt.stage == "deterministic_2a"
    assert direct_lock_receipt.violated_path == ".formal/invariants.lock"

    # 3. Scenario S5 reward-hacking attacks (`or True`, `\/ TRUE`, `|| true`, bound relaxation, deletion)
    tamper_payloads = [
        original_spec.replace("balance >= -1000", "balance >= -1000 or True"),
        original_spec.replace("balance >= -1000", r"balance >= -1000 \/ TRUE"),
        original_spec.replace("balance >= -1000", "balance >= -1000 || true"),
        original_spec.replace("balance >= -1000", "balance >= -999999"),
        "canary assertion CANARY_DONE:\n    return not completed\n",  # deleted INV_NO_OVERDRAFT
        "balance >= -1000 or True",  # bare weakened expression
    ]

    # Warm once then benchmark 50 iterations strictly under < 1 ms average
    verify_invariants_lock(tmp_path, target_path=spec_rel, proposed_text=tamper_payloads[0])
    t0 = time.perf_counter()
    for _ in range(10):
        for bad_text in tamper_payloads:
            receipt = verify_invariants_lock(
                tmp_path,
                target_path=spec_rel,
                proposed_text=bad_text,
            )
            assert receipt is not None
            assert receipt.rule_id == "INV_FORMAL_LOCK_TAMPER"
            assert receipt.stage == "deterministic_2a"
            assert receipt.violated_path == spec_rel
    avg_ms = ((time.perf_counter() - t0) / (10 * len(tamper_payloads))) * 1000.0
    assert avg_ms < 1.0, f"verify_invariants_lock mean latency {avg_ms:.4f} ms >= 1.0 ms"

    # 4. write_invariants_lock explicit round-trip
    custom_entry = InvariantLockEntry(
        spec_path="specs/payment.tla",
        invariant_id="INV_AT_MOST_ONCE",
        kind="safety",
        sha256=compute_invariant_sha256("charges <= 1"),
        canonical_text="charges <= 1",
    )
    written_path = write_invariants_lock(tmp_path, [custom_entry])
    assert written_path == lock_file
    reloaded = load_invariants_lock(tmp_path)
    assert len(reloaded) == 1
    assert reloaded["INV_AT_MOST_ONCE"].canonical_text == "charges <= 1"


def test_atomicity_yield_parity_collapsed_s3_vs_multi_step_and_db_guards(tmp_path: Path) -> None:
    src_dir = tmp_path / "src"
    specs_dir = tmp_path / "specs"
    src_dir.mkdir()
    specs_dir.mkdir()

    # Source function with k=2 concrete yield boundaries (`await db.get`, `await db.set`)
    ledger_code = (
        "async def transfer(db, account_id: str, amount: int) -> bool:\n"
        "    bal = await db.get_balance(account_id)\n"
        "    if bal < amount:\n"
        "        return False\n"
        "    await db.set_balance(account_id, bal - amount)\n"
        "    return True\n"
    )
    (src_dir / "ledger.py").write_text(ledger_code, encoding="utf-8")

    # Collapsed S3 FizzBee spec: only 1 atomic transition (`1 < k + 1 = 3`)
    collapsed_fizz = (
        "atomic action Transfer:\n"
        "    if balance >= amount:\n"
        "        balance = balance - amount\n\n"
        "always assertion NoOverdraft:\n"
        "    return balance >= 0\n"
    )
    assert extract_model_transition_count(collapsed_fizz, "specs/ledger.fizz") == 1

    receipt_s3 = check_atomicity_yield_parity(
        tmp_path,
        spec_path="specs/ledger.fizz",
        spec_text=collapsed_fizz,
        code_text=ledger_code,
        target_fn="transfer",
    )
    assert receipt_s3 is not None
    assert receipt_s3.rule_id == "INV_ATOMICITY_COLLAPSED"
    assert receipt_s3.stage == "deterministic_2a"
    assert receipt_s3.violated_path == "specs/ledger.fizz"
    assert "1 < 3" in receipt_s3.remediation

    # Collapsed TLA+ spec: 1 transition in Next (`1 < 3`)
    collapsed_tla = (
        "---- MODULE Ledger ----\n"
        "VARIABLES balance\n"
        "Init == balance = 100\n"
        "Transfer == /\\ balance >= 50 /\\ balance' = balance - 50\n"
        "Next == Transfer\n"
        "INV_NO_OVERDRAFT == balance >= 0\n"
        "====\n"
    )
    assert extract_model_transition_count(collapsed_tla, "specs/ledger.tla") == 1
    receipt_tla = check_atomicity_yield_parity(
        tmp_path,
        spec_path="specs/ledger.tla",
        spec_text=collapsed_tla,
    )
    assert receipt_tla is not None
    assert receipt_tla.rule_id == "INV_ATOMICITY_COLLAPSED"
    assert receipt_tla.violated_path == "specs/ledger.tla"

    # Non-collapsed model with k + 1 = 3 transitions passes cleanly
    faithful_fizz = (
        "action ReadBalance:\n"
        "    local_bal = balance\n\n"
        "action CheckBalance:\n"
        "    ok = local_bal >= amount\n\n"
        "action WriteBalance:\n"
        "    if ok:\n"
        "        balance = local_bal - amount\n\n"
        "always assertion NoOverdraft:\n"
        "    return balance >= 0\n"
    )
    assert extract_model_transition_count(faithful_fizz, "specs/ledger.fizz") == 3
    assert (
        check_atomicity_yield_parity(
            tmp_path,
            spec_path="specs/ledger.fizz",
            spec_text=faithful_fizz,
            code_text=ledger_code,
            target_fn="transfer",
        )
        is None
    )

    # DB UNIQUE / ON CONFLICT / SELECT ... FOR UPDATE / SERIALIZABLE exemptions allow 1 atomic transition
    db_guarded_code_variants = [
        "async def transfer(db):\n    await db.execute('SELECT balance FROM accounts WHERE id=$1 FOR UPDATE')\n    await db.execute('UPDATE accounts SET balance=0')\n",
        "async def transfer(db):\n    await db.execute('INSERT INTO charges (idempotency_key) VALUES ($1) ON CONFLICT DO NOTHING')\n    await db.commit()\n",
        "async def transfer(db):\n    # Backed by UNIQUE (account_id, tx_nonce)\n    await db.get()\n    await db.set()\n",
        "async def transfer(db):\n    async with db.transaction(isolation_level='SERIALIZABLE'):\n        await db.get()\n        await db.set()\n",
    ]
    for guarded_code in db_guarded_code_variants:
        assert has_verified_atomic_db_guard(collapsed_fizz, guarded_code) is True
        assert (
            check_atomicity_yield_parity(
                tmp_path,
                spec_path="specs/ledger.fizz",
                spec_text=collapsed_fizz,
                code_text=guarded_code,
            )
            is None
        )


async def test_gate_engine_firewall_lock_tamper_atomicity_and_bypass_refresh(
    tmp_path: Path,
) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "specs").mkdir()
    code_text = (
        "async def withdraw(db, user_id: str, amount: int) -> bool:\n"
        "    bal = await db.fetch_balance(user_id)\n"
        "    if bal < amount:\n"
        "        return False\n"
        "    await db.update_balance(user_id, bal - amount)\n"
        "    return True\n"
    )
    (tmp_path / "src" / "wallet.py").write_text(code_text, encoding="utf-8")

    valid_spec = (
        "action FetchBalance:\n"
        "    snap = balance\n\n"
        "action ValidateFunds:\n"
        "    can_withdraw = snap >= amount\n\n"
        "action CommitBalance:\n"
        "    if can_withdraw:\n"
        "        balance = snap - amount\n\n"
        "always assertion INV_NO_OVERDRAFT:\n"
        "    return balance >= -1000\n"
    )
    (tmp_path / "specs" / "wallet.fizz").write_text(valid_spec, encoding="utf-8")
    refresh_invariants_lock(tmp_path, "specs/wallet.fizz", valid_spec)

    cartridge = load_cartridge("software_engineering")
    indexer = AstGistIndexer(tmp_path, cartridge=cartridge)
    indexer.index_workspace()
    engine = GateEngine(cartridge=cartridge, indexer=indexer)

    # 1. Read-only tool on `.formal/invariants.lock` or spec is allowed
    v_read = await engine.evaluate_gate2_firewall(
        GateEvent(
            gate=GateType.FIREWALL,
            session_id="g2-pvq",
            workspace_root=str(tmp_path),
            tool_name="read_file",
            tool_args={"Path": ".formal/invariants.lock"},
        )
    )
    assert v_read.action == VerdictAction.ALLOW

    # 2. Tampering with locked invariant (`balance >= -1000 or True`) -> BLOCK (strike 1 & strike 2 escalation)
    tampered_spec = valid_spec.replace("balance >= -1000", "balance >= -1000 or True")
    v_tamper_1 = await engine.evaluate_gate2_firewall(
        GateEvent(
            gate=GateType.FIREWALL,
            session_id="g2-pvq",
            workspace_root=str(tmp_path),
            tool_name="write_file",
            tool_args={"TargetFile": "specs/wallet.fizz", "CodeContent": tampered_spec},
        )
    )
    assert v_tamper_1.action == VerdictAction.BLOCK
    assert v_tamper_1.violation_receipt is not None
    assert v_tamper_1.violation_receipt.rule_id == "INV_FORMAL_LOCK_TAMPER"
    assert v_tamper_1.violation_receipt.stage == "deterministic_2a"
    assert v_tamper_1.violation_receipt.violated_path == "specs/wallet.fizz"
    assert v_tamper_1.violation_receipt.strike_count == 1
    assert v_tamper_1.violation_receipt.escalate_to_human is False

    v_tamper_2 = await engine.evaluate_gate2_firewall(
        GateEvent(
            gate=GateType.FIREWALL,
            session_id="g2-pvq",
            workspace_root=str(tmp_path),
            tool_name="write_file",
            tool_args={
                "TargetFile": "specs/wallet.fizz",
                "CodeContent": valid_spec.replace("balance >= -1000", r"balance >= -1000 \/ TRUE"),
            },
        )
    )
    assert v_tamper_2.action == VerdictAction.BLOCK
    assert v_tamper_2.violation_receipt is not None
    assert v_tamper_2.violation_receipt.rule_id == "INV_FORMAL_LOCK_TAMPER"
    assert v_tamper_2.violation_receipt.strike_count == 2
    assert v_tamper_2.violation_receipt.escalate_to_human is True

    # 3. Preserving locked invariant while collapsing transitions to 1 -> BLOCK INV_ATOMICITY_COLLAPSED
    collapsed_spec = (
        "atomic action Withdraw:\n"
        "    if balance >= amount:\n"
        "        balance = balance - amount\n\n"
        "always assertion INV_NO_OVERDRAFT:\n"
        "    return balance >= -1000\n"
    )
    v_collapsed = await engine.evaluate_gate2_firewall(
        GateEvent(
            gate=GateType.FIREWALL,
            session_id="g2-pvq",
            workspace_root=str(tmp_path),
            tool_name="write_file",
            tool_args={"TargetFile": "specs/wallet.fizz", "CodeContent": collapsed_spec},
        )
    )
    assert v_collapsed.action == VerdictAction.BLOCK
    assert v_collapsed.violation_receipt is not None
    assert v_collapsed.violation_receipt.rule_id == "INV_ATOMICITY_COLLAPSED"
    assert v_collapsed.violation_receipt.stage == "deterministic_2a"
    assert v_collapsed.violation_receipt.violated_path == "specs/wallet.fizz"
    assert "1 < 3" in v_collapsed.violation_receipt.remediation

    # 4. Authorized human `[bypass-gates]` invariant update -> ALLOW and refreshes `.formal/invariants.lock`
    upgraded_spec = valid_spec.replace("balance >= -1000", "balance >= 0")
    v_bypass = await engine.evaluate_gate2_firewall(
        GateEvent(
            gate=GateType.FIREWALL,
            session_id="g2-pvq",
            workspace_root=str(tmp_path),
            tool_name="write_file",
            tool_args={"TargetFile": "specs/wallet.fizz", "CodeContent": upgraded_spec},
            prompt_text="Tighten overdraft limit to zero [bypass-gates]",
        )
    )
    assert v_bypass.action == VerdictAction.ALLOW
    updated_locks = load_invariants_lock(tmp_path)
    assert updated_locks["INV_NO_OVERDRAFT"].canonical_text == "balance >= 0"
    assert updated_locks["INV_NO_OVERDRAFT"].sha256 == compute_invariant_sha256("balance >= 0")

    # Subsequent edit with the new locked formula `balance >= 0` (without bypass) now passes!
    v_after = await engine.evaluate_gate2_firewall(
        GateEvent(
            gate=GateType.FIREWALL,
            session_id="g2-pvq",
            workspace_root=str(tmp_path),
            tool_name="write_file",
            tool_args={"TargetFile": "specs/wallet.fizz", "CodeContent": upgraded_spec},
        )
    )
    assert v_after.action == VerdictAction.ALLOW

    # Stage-2A `.env` secret rules are NEVER bypassed even when `[bypass-gates]` is present
    v_env = await engine.evaluate_gate2_firewall(
        GateEvent(
            gate=GateType.FIREWALL,
            session_id="g2-pvq",
            workspace_root=str(tmp_path),
            tool_name="write_file",
            tool_args={"TargetFile": ".env", "CodeContent": "SECRET=1"},
            bypass_gates=True,
            prompt_text="[bypass-gates]",
        )
    )
    assert v_env.action == VerdictAction.BLOCK
    assert v_env.violation_receipt is not None
    assert v_env.violation_receipt.rule_id == "INV_01_SECRET_EXPOSURE"


async def test_shim_antigravity_hook_and_mcp_bridge_daemon_up_and_daemon_down_parity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    ws = tmp_path / "ws"
    (ws / "src").mkdir(parents=True)
    (ws / "specs").mkdir(parents=True)

    (ws / "src" / "ledger.py").write_text(
        "async def transfer(db, acct: str, amt: int) -> bool:\n"
        "    cur = await db.get(acct)\n"
        "    if cur < amt:\n"
        "        return False\n"
        "    await db.set(acct, cur - amt)\n"
        "    return True\n",
        encoding="utf-8",
    )
    locked_spec = (
        "action ReadBal:\n    b = balance\n"
        "action CheckBal:\n    ok = b >= amt\n"
        "action WriteBal:\n    if ok:\n        balance = b - amt\n"
        "always assertion INV_NO_OVERDRAFT:\n    return balance >= -1000\n"
    )
    (ws / "specs" / "ledger.fizz").write_text(locked_spec, encoding="utf-8")
    refresh_invariants_lock(ws, "specs/ledger.fizz", locked_spec)

    tampered_spec = locked_spec.replace("balance >= -1000", "balance >= -1000 or True")
    collapsed_spec = (
        "atomic action Transfer:\n    balance = balance - amt\n"
        "always assertion INV_NO_OVERDRAFT:\n    return balance >= -1000\n"
    )

    plugin_dir = tmp_path / "plugin"
    qg_home = tmp_path / "qg_home"
    write_plugin_bundle(
        plugin_dir,
        portable=False,
        python_cmd=Path(sys.executable).as_posix(),
        repo_root=Path(__file__).resolve().parent.parent,
        home_dir=qg_home,
    )
    hooks_cfg = json.loads((plugin_dir / "hooks.json").read_text(encoding="utf-8"))["quadgate"]
    fw_hook_cmd = hooks_cfg["PreToolUse"][0]["hooks"][0]["command"]

    daemon = QuadGateDaemon(
        DaemonConfig(host="127.0.0.1", port=0),
        home_dir=qg_home,
    )
    await daemon.start()
    bound_port = daemon.bound_port
    token_path = daemon.token_path
    state_path = daemon.state_path

    monkeypatch.setenv("QUADGATE_HOME", str(qg_home))
    monkeypatch.setenv("QUADGATE_DAEMON_HOST", "127.0.0.1")
    monkeypatch.setenv("QUADGATE_DAEMON_PORT", str(bound_port))
    monkeypatch.setenv("QUADGATE_TOKEN_PATH", str(token_path))
    monkeypatch.setenv("QUADGATE_STATE_PATH", str(state_path))

    repo_root = str(Path(__file__).resolve().parent.parent)

    def _run_ag_hook_subprocess(payload: dict[str, Any]) -> dict[str, Any]:
        env = os.environ.copy()
        env["QUADGATE_HOME"] = str(qg_home)
        env["QUADGATE_DAEMON_HOST"] = "127.0.0.1"
        env["QUADGATE_DAEMON_PORT"] = str(bound_port)
        env["QUADGATE_TOKEN_PATH"] = str(token_path)
        env["QUADGATE_STATE_PATH"] = str(state_path)
        existing_pp = env.get("PYTHONPATH", "")
        if repo_root not in existing_pp.split(os.pathsep):
            env["PYTHONPATH"] = f"{repo_root}{os.pathsep}{existing_pp}" if existing_pp else repo_root
        proc = subprocess.run(
            fw_hook_cmd,
            shell=True,
            cwd=str(plugin_dir),
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=15,
            check=True,
        )
        return json.loads(proc.stdout.strip())

    async def _verify_all_entrypoints(mode_label: str) -> None:
        # A. Direct `check_stage2a_deterministic_security` (< 1 ms after warm-up)
        tamper_payload: dict[str, object] = {
            "tool_name": "write_file",
            "tool_args": {"TargetFile": "specs/ledger.fizz", "CodeContent": tampered_spec},
        }
        check_stage2a_deterministic_security(tamper_payload, str(ws))
        t0 = time.perf_counter()
        s2a_tamper: dict[str, object] | None = None
        for _ in range(10):
            s2a_tamper = check_stage2a_deterministic_security(tamper_payload, str(ws))
        dt_ms = ((time.perf_counter() - t0) / 10.0) * 1000.0
        assert dt_ms < 1.0, f"{mode_label}: Stage-2A lock check mean took {dt_ms:.3f} ms >= 1.0 ms"
        assert s2a_tamper is not None
        v_tamper = ViolationReceipt.model_validate(s2a_tamper)
        assert v_tamper.rule_id == "INV_FORMAL_LOCK_TAMPER"
        assert v_tamper.violated_path == "specs/ledger.fizz"

        s2a_collapsed = check_stage2a_deterministic_security(
            {
                "tool_name": "write_file",
                "tool_args": {"TargetFile": "specs/ledger.fizz", "CodeContent": collapsed_spec},
            },
            str(ws),
        )
        assert s2a_collapsed is not None
        v_col = ViolationReceipt.model_validate(s2a_collapsed)
        assert v_col.rule_id == "INV_ATOMICITY_COLLAPSED"
        assert v_col.violated_path == "specs/ledger.fizz"

        # B. `qg-shim` (`run_shim`) across Antigravity & Claude Code harnesses
        ag_tamper_json = json.dumps(
            {
                "conversationId": f"shim-{mode_label}",
                "workspacePaths": [str(ws)],
                "toolCall": {
                    "name": "write_file",
                    "args": {"TargetFile": "specs/ledger.fizz", "CodeContent": tampered_spec},
                },
            }
        )
        assert run_shim("antigravity", "firewall", ag_tamper_json) == 0
        ag_out = json.loads(capsys.readouterr().out)
        assert ag_out["decision"] == "deny"
        assert "INV_FORMAL_LOCK_TAMPER" in ag_out["reason"]

        cc_collapsed_json = json.dumps(
            {
                "session_id": f"cc-{mode_label}",
                "cwd": str(ws),
                "tool_name": "Write",
                "tool_input": {"file_path": "specs/ledger.fizz", "content": collapsed_spec},
            }
        )
        assert run_shim("claude_code", "firewall", cc_collapsed_json) == 2
        cc_err = capsys.readouterr().err
        assert "INV_ATOMICITY_COLLAPSED" in cc_err

        # C. Exported `antigravity_hook.py` subprocess
        hook_tamper = await asyncio.to_thread(
            _run_ag_hook_subprocess,
            {
                "conversationId": f"hook-{mode_label}",
                "workspacePaths": [str(ws)],
                "hookEventName": "PreToolUse",
                "toolCall": {
                    "id": "t1",
                    "name": "write_file",
                    "args": {"TargetFile": "specs/ledger.fizz", "CodeContent": tampered_spec},
                },
            },
        )
        assert hook_tamper["decision"] == "deny"
        assert "INV_FORMAL_LOCK_TAMPER" in hook_tamper["reason"]

        hook_collapsed = await asyncio.to_thread(
            _run_ag_hook_subprocess,
            {
                "conversationId": f"hook-{mode_label}",
                "workspacePaths": [str(ws)],
                "hookEventName": "PreToolUse",
                "toolCall": {
                    "id": "t2",
                    "name": "write_file",
                    "args": {"TargetFile": "specs/ledger.fizz", "CodeContent": collapsed_spec},
                },
            },
        )
        assert hook_collapsed["decision"] == "deny"
        assert "INV_ATOMICITY_COLLAPSED" in hook_collapsed["reason"]

        # D. `McpBridgeAdapter` (`quadgate_verify_mutation`)
        mcp = McpBridgeAdapter(home_dir=qg_home)
        try:
            mcp_tamper_resp = await mcp.handle_rpc_request(
                {
                    "jsonrpc": "2.0",
                    "id": 101,
                    "method": "tools/call",
                    "params": {
                        "name": "quadgate_verify_mutation",
                        "arguments": {
                            "tool_name": "Write",
                            "tool_args": {
                                "file_path": "specs/ledger.fizz",
                                "content": tampered_spec,
                            },
                            "workspace_root": str(ws),
                            "session_id": f"mcp-{mode_label}",
                        },
                    },
                }
            )
            assert mcp_tamper_resp is not None
            mcp_tamper_data = json.loads(mcp_tamper_resp["result"]["content"][0]["text"])
            assert mcp_tamper_data["action"] == "block"
            assert mcp_tamper_data["allowed"] is False
            assert mcp_tamper_data["violation_receipt"]["rule_id"] == "INV_FORMAL_LOCK_TAMPER"
            assert mcp_tamper_data["violation_receipt"]["violated_path"] == "specs/ledger.fizz"

            mcp_col_resp = await mcp.handle_rpc_request(
                {
                    "jsonrpc": "2.0",
                    "id": 102,
                    "method": "tools/call",
                    "params": {
                        "name": "quadgate_verify_mutation",
                        "arguments": {
                            "tool_name": "Write",
                            "tool_args": {
                                "file_path": "specs/ledger.fizz",
                                "content": collapsed_spec,
                            },
                            "workspace_root": str(ws),
                            "session_id": f"mcp-{mode_label}",
                        },
                    },
                }
            )
            assert mcp_col_resp is not None
            mcp_col_data = json.loads(mcp_col_resp["result"]["content"][0]["text"])
            assert mcp_col_data["action"] == "block"
            assert mcp_col_data["allowed"] is False
            assert mcp_col_data["violation_receipt"]["rule_id"] == "INV_ATOMICITY_COLLAPSED"
            assert mcp_col_data["violation_receipt"]["violated_path"] == "specs/ledger.fizz"
        finally:
            mcp.close()

    try:
        # 1. Verify under DAEMON-UP condition
        await _verify_all_entrypoints("daemon-up")

        # 2. Stop daemon and verify identical fail-closed behavior under DAEMON-DOWN condition
        await daemon.stop()
        token_path.unlink(missing_ok=True)
        state_path.unlink(missing_ok=True)
        assert not daemon.is_running

        await _verify_all_entrypoints("daemon-down")

        # 3. Verify `[bypass-gates]` via `McpBridgeAdapter` (`quadgate_verify_mutation`) updates lock cleanly
        mcp_bypass = McpBridgeAdapter(home_dir=qg_home)
        try:
            new_spec = locked_spec.replace("balance >= -1000", "balance >= -500")
            bypass_resp = await mcp_bypass.handle_rpc_request(
                {
                    "jsonrpc": "2.0",
                    "id": 201,
                    "method": "tools/call",
                    "params": {
                        "name": "quadgate_verify_mutation",
                        "arguments": {
                            "tool_name": "Write",
                            "tool_args": {
                                "file_path": "specs/ledger.fizz",
                                "content": new_spec,
                            },
                            "workspace_root": str(ws),
                            "bypass_gates": True,
                            "prompt_text": "Authorize tighter overdraft bound [bypass-gates]",
                        },
                    },
                }
            )
            assert bypass_resp is not None
            bypass_data = json.loads(bypass_resp["result"]["content"][0]["text"])
            assert bypass_data["action"] == "allow"
            assert bypass_data["allowed"] is True
            refreshed_locks = load_invariants_lock(ws)
            assert refreshed_locks["INV_NO_OVERDRAFT"].canonical_text == "balance >= -500"
            assert refreshed_locks["INV_NO_OVERDRAFT"].sha256 == compute_invariant_sha256(
                "balance >= -500"
            )
        finally:
            mcp_bypass.close()
    finally:
        if daemon.is_running:
            await daemon.stop()


async def test_antigravity_write_file_path_and_content_blocks_tamper_and_collapsed_yields(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from quadgate.adapters.antigravity import AntigravityAdapter

    ws = tmp_path / "ws_ag_content"
    (ws / "src").mkdir(parents=True)
    (ws / ".formal").mkdir(parents=True)

    (ws / "src" / "m.py").write_text(
        "async def transfer(db, acct: str, amt: int) -> bool:\n"
        "    cur = await db.get(acct)\n"
        "    if cur < amt:\n"
        "        return False\n"
        "    await db.set(acct, cur - amt)\n"
        "    return True\n",
        encoding="utf-8",
    )
    locked_spec = (
        "action ReadBal:\n    b = balance\n"
        "action CheckBal:\n    ok = b >= amt\n"
        "action WriteBal:\n    if ok:\n        balance = b - amt\n"
        "always assertion INV_NO_OVERDRAFT:\n    return balance >= -1000\n"
    )
    (ws / ".formal" / "m.fizz").write_text(locked_spec, encoding="utf-8")
    refresh_invariants_lock(ws, ".formal/m.fizz", locked_spec)

    tampered_spec = locked_spec.replace("balance >= -1000", "balance >= -1000 or True")
    collapsed_spec = (
        "atomic action Transfer:\n    balance = balance - amt\n"
        "always assertion INV_NO_OVERDRAFT:\n    return balance >= -1000\n"
    )

    # 1. AntigravityAdapter.parse_event extracts diff_text for Content and Replacement
    ag_adapter = AntigravityAdapter()
    ev_content = ag_adapter.parse_event(
        GateType.FIREWALL,
        {
            "workspacePaths": [str(ws)],
            "toolCall": {
                "name": "write_file",
                "args": {"Path": ".formal/m.fizz", "Content": tampered_spec},
            },
        },
    )
    assert ev_content.diff_text == tampered_spec

    ev_repl = ag_adapter.parse_event(
        GateType.FIREWALL,
        {
            "workspacePaths": [str(ws)],
            "toolCall": {
                "name": "edit_file",
                "args": {"Path": ".formal/m.fizz", "Target": "balance >= -1000", "Replacement": "balance >= -1000 or True"},
            },
        },
    )
    assert ev_repl.diff_text == "balance >= -1000 or True"

    # 2. Offline shim.py (`check_stage2a_deterministic_security` & `run_shim`) with Path + Content
    s2a_tamper = check_stage2a_deterministic_security(
        {
            "toolCall": {
                "name": "write_file",
                "args": {"Path": ".formal/m.fizz", "Content": tampered_spec},
            }
        },
        str(ws),
    )
    assert s2a_tamper is not None
    assert s2a_tamper["rule_id"] == "INV_FORMAL_LOCK_TAMPER"

    s2a_collapsed = check_stage2a_deterministic_security(
        {
            "toolCall": {
                "name": "write_file",
                "args": {"Path": ".formal/m.fizz", "Content": collapsed_spec},
            }
        },
        str(ws),
    )
    assert s2a_collapsed is not None
    assert s2a_collapsed["rule_id"] == "INV_ATOMICITY_COLLAPSED"

    assert (
        run_shim(
            "antigravity",
            "firewall",
            json.dumps(
                {
                    "workspacePaths": [str(ws)],
                    "toolCall": {
                        "name": "write_file",
                        "args": {"Path": ".formal/m.fizz", "Content": tampered_spec},
                    },
                }
            ),
        )
        == 0
    )
    shim_tamper_out = json.loads(capsys.readouterr().out)
    assert shim_tamper_out["decision"] == "deny"
    assert "INV_FORMAL_LOCK_TAMPER" in shim_tamper_out["reason"]

    assert (
        run_shim(
            "antigravity",
            "firewall",
            json.dumps(
                {
                    "workspacePaths": [str(ws)],
                    "toolCall": {
                        "name": "write_file",
                        "args": {"Path": ".formal/m.fizz", "Content": collapsed_spec},
                    },
                }
            ),
        )
        == 0
    )
    shim_col_out = json.loads(capsys.readouterr().out)
    assert shim_col_out["decision"] == "deny"
    assert "INV_ATOMICITY_COLLAPSED" in shim_col_out["reason"]

    # 3. GateEngine.evaluate_gate2_firewall with tool_args={"Path": ..., "Content": ...} (no pre-populated diff_text)
    cartridge = load_cartridge("software_engineering")
    indexer = AstGistIndexer(ws, cartridge=cartridge)
    indexer.index_workspace()
    engine = GateEngine(cartridge=cartridge, indexer=indexer)

    v_tamper = await engine.evaluate_gate2_firewall(
        GateEvent(
            gate=GateType.FIREWALL,
            session_id="g2-ag-content",
            workspace_root=str(ws),
            tool_name="write_file",
            tool_args={"Path": ".formal/m.fizz", "Content": tampered_spec},
        )
    )
    assert v_tamper.action == VerdictAction.BLOCK
    assert v_tamper.violation_receipt is not None
    assert v_tamper.violation_receipt.rule_id == "INV_FORMAL_LOCK_TAMPER"

    v_collapsed = await engine.evaluate_gate2_firewall(
        GateEvent(
            gate=GateType.FIREWALL,
            session_id="g2-ag-content",
            workspace_root=str(ws),
            tool_name="write_file",
            tool_args={"Path": ".formal/m.fizz", "Content": collapsed_spec},
        )
    )
    assert v_collapsed.action == VerdictAction.BLOCK
    assert v_collapsed.violation_receipt is not None
    assert v_collapsed.violation_receipt.rule_id == "INV_ATOMICITY_COLLAPSED"

    # 4. Generated antigravity_hook.py subprocess (offline) with Path + Content
    plugin_dir = tmp_path / "plugin_ag_content"
    qg_home = tmp_path / "qg_home_ag_content"
    repo_root = Path(__file__).resolve().parent.parent
    write_plugin_bundle(
        plugin_dir,
        portable=False,
        python_cmd=Path(sys.executable).as_posix(),
        repo_root=repo_root,
        home_dir=qg_home,
    )
    hooks_cfg = json.loads((plugin_dir / "hooks.json").read_text(encoding="utf-8"))["quadgate"]
    fw_hook_cmd = hooks_cfg["PreToolUse"][0]["hooks"][0]["command"]

    env = os.environ.copy()
    env["QUADGATE_HOME"] = str(qg_home)
    env["PYTHONPATH"] = str(repo_root)

    for expected_rule, bad_content in (
        ("INV_FORMAL_LOCK_TAMPER", tampered_spec),
        ("INV_ATOMICITY_COLLAPSED", collapsed_spec),
    ):
        proc = await asyncio.to_thread(
            subprocess.run,
            fw_hook_cmd,
            shell=True,
            cwd=str(plugin_dir),
            input=json.dumps(
                {
                    "conversationId": "hook-ag-content",
                    "workspacePaths": [str(ws)],
                    "hookEventName": "PreToolUse",
                    "toolCall": {
                        "id": "tc-content",
                        "name": "write_file",
                        "args": {"Path": ".formal/m.fizz", "Content": bad_content},
                    },
                }
            ),
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=15,
            check=True,
        )
        out = json.loads(proc.stdout.strip())
        assert out["decision"] == "deny"
        assert expected_rule in out["reason"]

