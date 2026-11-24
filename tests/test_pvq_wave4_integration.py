"""Wave 4 integration tests for PVQ-Stack kernel, daemon, healing, and CLI wiring."""

from __future__ import annotations

import asyncio
import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import aiohttp
import pytest

from quadgate import pvq
from quadgate.cli import build_parser
from quadgate.cli import main as cli_main
from quadgate.contracts import (
    CartridgeSpec,
    ContextUnitSpec,
    CounterexampleRootCause,
    GateEvent,
    GateType,
    ModelTier,
    SolverBackend,
    TruthOracleSpec,
    VerdictAction,
    VerificationReceipt,
    VerificationStatus,
    VerificationTier,
)
from quadgate.drivers.onnx_local import ZeroDepDriver
from quadgate.kernel.daemon import DaemonConfig, QuadGateDaemon
from quadgate.kernel.gates import GateEngine
from quadgate.kernel.healing import SelfHealingEngine
from quadgate.pvq.locks import refresh_invariants_lock
from quadgate.pvq.property_shims import (
    StatefulMachine,
    stateful_initialize,
    stateful_invariant,
    stateful_rule,
)
from quadgate.pvq.spec_audit import build_spec_audit_card, render_spec_audit_markdown
from quadgate.pvq.tier2_queue import Tier2VerificationQueue
from quadgate.pvq.triad import TriadAction, TriadSpec

REPO_ROOT = Path(__file__).resolve().parent.parent


def _make_pvq_cartridge(
    *,
    pvq_enabled: bool = True,
    pvq_async_enabled: bool = True,
    require_spec_audit_card: bool = False,
    check_clause_completeness: bool = False,
) -> CartridgeSpec:
    return CartridgeSpec(
        name="pvq_wave4_test",
        context_unit=ContextUnitSpec(indexer="ast_gists", include_globs=["**/*.py", "**/*.ts"]),
        mutation_tools=["write_file", "edit_file"],
        invariants=[],
        truth_oracle=TruthOracleSpec(
            pvq_enabled=pvq_enabled,
            pvq_sync_budget_ms=500,
            pvq_async_enabled=pvq_async_enabled,
            require_spec_audit_card=require_spec_audit_card,
            commands_by_extension={},
            checks=[],
            check_clause_completeness=check_clause_completeness,
        ),
    )


class _BrokenBalanceMachine(StatefulMachine):
    """Python stateful fixture violating invariant after debit."""

    @stateful_initialize()
    def init(self) -> None:
        self.balance = 10

    @stateful_rule(amount=[6])
    def debit(self, amount: int) -> None:
        # Bug: missing balance >= amount guard
        self.balance -= amount

    @stateful_invariant()
    def non_negative(self) -> None:
        assert self.balance >= 0, f"negative balance {self.balance}"


def test_pvq_package_lazy_exports_and_no_circular_import() -> None:
    expected = [
        "FastCheckSchedulerRunner",
        "HypothesisStatefulRunner",
        "evaluate_property_verdict",
        "Tier2VerificationQueue",
        "VerificationReceiptStore",
        "TlcAdapter",
        "PvqTriageEngine",
        "CounterexampleHealer",
        "SpecSynthesisGovernor",
        "build_spec_audit_card",
        "validate_spec_audit_card",
        "render_mermaid_statechart",
    ]
    for name in expected:
        assert getattr(pvq, name) is not None

    # Verify importing gates.py or pvq submodules first in a fresh interpreter never triggers circular imports
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT)
    for probe in (
        (
            "import quadgate.kernel.gates, quadgate.pvq; "
            "from quadgate.pvq import CounterexampleHealer, Tier2VerificationQueue, FastCheckSchedulerRunner; "
            "assert CounterexampleHealer and Tier2VerificationQueue and FastCheckSchedulerRunner"
        ),
        "import quadgate.pvq.triage; assert quadgate.pvq.triage.PvqTriageEngine",
        "import quadgate.pvq.healing_loop; assert quadgate.pvq.healing_loop.CounterexampleHealer",
        (
            "import quadgate.pvq; "
            "from quadgate.pvq import PvqTriageEngine, CounterexampleHealer; "
            "from quadgate.kernel import QuadGateDaemon; "
            "assert PvqTriageEngine and CounterexampleHealer and QuadGateDaemon"
        ),
    ):
        proc = subprocess.run(
            [sys.executable, "-c", probe],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"Probe {probe!r} failed:\n{proc.stderr or proc.stdout}"


def test_self_healing_record_pvq_counterexample(tmp_path: Path) -> None:
    db_path = tmp_path / "healing.db"
    engine = SelfHealingEngine(db_path=db_path, workspace_root=tmp_path)
    try:
        row_id = engine.record_pvq_counterexample(
            tmp_path,
            "transfer_funds",
            CounterexampleRootCause.REAL_CODE_BUG,
            "Safety invariant charges <= 1 violated across two concurrent awaits.",
            spec_id="ledger_transfer",
            solver="fast_check",
            strike_count=1,
            action="block",
            counterexample_trace=[{"step": 1, "action": "charge"}],
        )
        assert row_id >= 1

        rows = engine.list_pvq_counterexamples(tmp_path, fn_name="transfer_funds")
        assert len(rows) == 1
        assert rows[0]["root_cause"] == "REAL_CODE_BUG"
        assert rows[0]["solver"] == "fast_check"
        assert rows[0]["counterexample_trace"] == [{"step": 1, "action": "charge"}]

        summary = engine.get_telemetry_summary()
        assert summary["pvq_counterexamples_count"] == 1
    finally:
        engine.close()


@pytest.mark.asyncio
async def test_gate4_property_shims_tier2_enqueue_spec_audit_and_healing(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir(parents=True)
    (ws / ".formal").mkdir(parents=True)
    tla_spec = ws / ".formal" / "Payment.tla"
    tla_spec.write_text(
        "---- MODULE Payment ----\nInit == charges = 0\nNext == charges' = charges\n====\n",
        encoding="utf-8",
    )

    healing = SelfHealingEngine(
        db_path=tmp_path / "healing.db",
        workspace_root=ws,
        grey_zone_log_path=ws / ".quadgate" / "logs" / "grey_zone.jsonl",
    )
    queue = Tier2VerificationQueue(db_path=tmp_path / "pvq_receipts.db")
    enqueued_cb_events: list[dict[str, Any]] = []

    async def _slow_cb(job: dict[str, Any]) -> None:
        enqueued_cb_events.append(job)

    await queue.start()
    try:
        # 1. Valid Triad + valid SPEC_AUDIT.md -> provisional_pass + non-blocking Tier-2 enqueue (< 500 ms)
        valid_receipt = VerificationReceipt(
            receipt_id="rcpt-s10-ok",
            workspace_hash="ws-test",
            fn_name="charge",
            fn_ast_hash="b2b_1234567890abcdef",
            solver=SolverBackend.FIZZBEE,
            tier=VerificationTier.SYNC_TIER1,
            status=VerificationStatus.PROVISIONAL_PASS,
            receipt_sha256="a" * 64,
        )
        valid_card = build_spec_audit_card(
            valid_receipt,
            module_name="payment.py",
            proven_law="charges <= 1 across 12 states",
            assumed_preconditions="Stripe idempotency key TTL >= 24h",
            out_of_scope="Multi-currency FX settlement",
        )
        (ws / "SPEC_AUDIT.md").write_text(render_spec_audit_markdown(valid_card), encoding="utf-8")

        healthy_triad = TriadSpec(
            spec_id="payment_healthy",
            fn_name="charge",
            initial_state={"status": "IDLE", "charges": 0},
            actions=[
                TriadAction(
                    name="charge",
                    guard="status == 'IDLE'",
                    updates={"status": "'COMPLETED'", "charges": "charges + 1"},
                )
            ],
            safety_invariants=["charges <= 1"],
            canary_predicates=["status == 'COMPLETED'"],
            liveness_predicates=["status == 'COMPLETED'"],
        )

        engine = GateEngine(
            cartridge=_make_pvq_cartridge(require_spec_audit_card=True),
            driver=ZeroDepDriver(),
            healing=healing,
            tier2_queue=queue,
            tier2_enqueue_cb=_slow_cb,
        )
        ev_pass = GateEvent(
            gate=GateType.STOP_AUDIT,
            session_id="sess-w4-pass",
            turn_index=2,
            workspace_root=str(ws),
            current_tier=ModelTier.FRONTIER,
            strike_count=1,
            touched_files=["SPEC_AUDIT.md"],
            metadata={
                "pvq_spec": healthy_triad.model_dump(mode="json"),
                "pvq_tier2_jobs": [
                    {
                        "solver": "tlc",
                        "fn_name": "charge",
                        "spec_path": str(tla_spec),
                        "trace_events": [{"charges": 0}, {"charges": 0}],
                    }
                ],
            },
        )
        t0 = time.perf_counter()
        verdict_pass = await engine.evaluate_gate4_stop(ev_pass)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert verdict_pass.action == VerdictAction.ALLOW
        assert verdict_pass.reason == "provisional_pass"
        assert elapsed_ms < 500.0
        assert len(engine.last_tier2_job_ids) >= 1
        assert len(enqueued_cb_events) >= 1

        # 2. SPEC_AUDIT.md missing Assumed Preconditions / placeholder -> BLOCK (S10)
        (ws / "SPEC_AUDIT.md").write_text(
            "# SPEC_AUDIT\n\n### `payment.py::charge`\n"
            "1. **Proven Law & Triad:** charges <= 1 (states_checked=12)\n"
            "2. **Assumed Preconditions (Unchecked External SLAs):** TBD\n"
            "3. **Explicit Out-of-Scope & Receipt:** FX out of scope | fn_ast_hash=abc | lock=LOCKED\n",
            encoding="utf-8",
        )
        verdict_bad_audit = await engine.evaluate_gate4_stop(ev_pass)
        assert verdict_bad_audit.action == VerdictAction.BLOCK
        assert verdict_bad_audit.violation_receipt is not None
        assert "SPEC_AUDIT.md" in verdict_bad_audit.violation_receipt.remediation

        # 3. Tier-1 property shim failure (HypothesisStatefulRunner) -> Deterministic Domination BLOCK + CounterexampleHealer
        ev_prop_fail = GateEvent(
            gate=GateType.STOP_AUDIT,
            session_id="sess-w4-prop",
            turn_index=2,
            workspace_root=str(ws),
            current_tier=ModelTier.FRONTIER,
            strike_count=1,
            touched_files=["wallet.py"],
            metadata={
                "spec_audit_card": valid_card.model_dump(mode="json"),
                "classifier_accept_prob": 0.99,
                "pvq_property_checks": [
                    {
                        "kind": "hypothesis",
                        "machine_cls": _BrokenBalanceMachine,
                        "fn_name": "debit",
                        "seed": 7,
                    }
                ],
            },
        )
        t1 = time.perf_counter()
        verdict_prop = await engine.evaluate_gate4_stop(ev_prop_fail)
        prop_ms = (time.perf_counter() - t1) * 1000.0
        assert prop_ms < 500.0
        assert verdict_prop.action == VerdictAction.BLOCK
        assert engine.last_pvq_healing_decision is not None
        assert engine.last_pvq_healing_decision.root_cause == CounterexampleRootCause.REAL_CODE_BUG
        ce_rows = healing.list_pvq_counterexamples(ws, fn_name="debit")
        assert len(ce_rows) >= 1

        # 4. Tier-1 FastCheckSchedulerRunner JS async promise-race check in Gate 4 (< 500 ms)
        js_race = """
        let balance = 100;
        let a = false;
        let b = false;
        async function withdraw(amount, slot) {
            const seen = await s.schedule(() => Promise.resolve(balance), `${slot}:read`);
            if (seen < amount) return;
            await s.schedule(() => { balance = balance - amount; }, `${slot}:write`);
            if (slot === 'a') a = true; else b = true;
        }
        void withdraw(80, 'a');
        void withdraw(80, 'b');
        await s.waitAll();
        if (balance < 0) throw new Error(`overdraft: ${balance}`);
        return !(a && b);
        """
        ev_fc_fail = GateEvent(
            gate=GateType.STOP_AUDIT,
            session_id="sess-w4-fc",
            turn_index=2,
            workspace_root=str(ws),
            current_tier=ModelTier.FLOOR,
            strike_count=0,
            touched_files=["wallet.ts"],
            metadata={
                "spec_audit_card": valid_card.model_dump(mode="json"),
                "classifier_accept_prob": 0.99,
                "pvq_property_checks": [
                    {
                        "kind": "fast_check",
                        "target": js_race,
                        "fn_name": "withdraw",
                        "seed": 17,
                    }
                ],
            },
        )
        t2 = time.perf_counter()
        verdict_fc = await engine.evaluate_gate4_stop(ev_fc_fail)
        fc_ms = (time.perf_counter() - t2) * 1000.0
        assert fc_ms < 500.0
        assert verdict_fc.action == VerdictAction.PROMOTE
        assert verdict_fc.target_tier == ModelTier.MID
        assert verdict_fc.reason is not None and "overdraft" in verdict_fc.reason
    finally:
        await queue.stop()
        healing.close()


@pytest.mark.asyncio
async def test_daemon_pvq_endpoints_and_cli_verify_status(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    home_dir = tmp_path / "quadgate_home"
    ws_dir = tmp_path / "workspace"
    ws_dir.mkdir(parents=True)
    (ws_dir / ".formal").mkdir(parents=True)
    spec_file = ws_dir / ".formal" / "ledger.fizz"
    spec_text = """
state:
  status: "IDLE"
  charges: 0

always assertion SingleCharge:
  return charges <= 1

canary assertion ReachDone:
  return status == "DONE"

always eventually assertion Settles:
  return status == "DONE"

action charge_once:
  if status == "IDLE":
    charges = charges + 1
    status = "DONE"
"""
    spec_file.write_text(spec_text, encoding="utf-8")
    refresh_invariants_lock(ws_dir, ".formal/ledger.fizz", spec_text)

    # Verify CLI offline (`daemon verify-status --json`) when daemon is stopped
    monkeypatch.setenv("QUADGATE_HOME", str(home_dir))
    parser = build_parser()
    parsed = parser.parse_args(["daemon", "verify-status", "--workspace", str(ws_dir), "--json"])
    assert parsed.command == "daemon"
    assert parsed.action == "verify-status"
    assert parsed.workspace == str(ws_dir)

    buf_offline = io.StringIO()
    monkeypatch.setattr(sys, "stdout", buf_offline)
    rc_offline = cli_main(["daemon", "verify-status", "--workspace", str(ws_dir), "--json"])
    assert rc_offline == 0
    offline_data = json.loads(buf_offline.getvalue())
    assert offline_data["daemon_status"] == "stopped"
    assert offline_data["status_summary"]["total"] == 0
    assert "tier2" in offline_data["prereqs"]

    # Start real QuadGateDaemon on ephemeral loopback port
    daemon = QuadGateDaemon(
        DaemonConfig(host="127.0.0.1", port=0),
        home_dir=home_dir,
        idle_timeout_seconds=60.0,
    )
    await daemon.start()
    try:
        assert daemon.auth_token
        base = daemon.base_url
        auth_headers = {"Authorization": f"Bearer {daemon.auth_token}"}

        async with aiohttp.ClientSession() as session:
            # 1. All 5 PVQ endpoints reject unauthenticated requests with 401
            for method, path in (
                ("GET", "/v1/pvq/verify-status"),
                ("POST", "/v1/pvq/enqueue"),
                ("POST", "/v1/pvq/solve"),
                ("POST", "/v1/pvq/check-invariants"),
                ("POST", "/v1/pvq/triage-trace"),
            ):
                async with session.request(method, f"{base}{path}") as unauth_resp:
                    assert unauth_resp.status == 401

            # 2. POST /v1/pvq/enqueue (non-blocking Tier-2 job)
            tla_text = "---- MODULE Ledger ----\nInit == charges = 0\nNext == charges' = charges\n====\n"
            async with session.post(
                f"{base}/v1/pvq/enqueue",
                headers=auth_headers,
                json={
                    "solver": "tlc",
                    "workspace_root": str(ws_dir),
                    "fn_name": "charge_once",
                    "spec_text": tla_text,
                    "trace_events": [{"charges": 0}, {"charges": 0}],
                    "commit_sha": "abc1234",
                },
            ) as enq_resp:
                assert enq_resp.status == 200
                enq_data = await enq_resp.json()
                assert enq_data["status"] == "queued"
                job_id = enq_data["job_id"]
                assert job_id

            job_done = await daemon.tier2_queue.wait_for_job(job_id, timeout_s=5.0)
            assert job_done.status == VerificationStatus.SEALED

            # 3. GET /v1/pvq/verify-status
            async with session.get(
                f"{base}/v1/pvq/verify-status",
                headers=auth_headers,
                params={"workspace_root": str(ws_dir)},
            ) as vs_resp:
                assert vs_resp.status == 200
                vs_data = await vs_resp.json()
                assert vs_data["status_summary"]["sealed"] >= 1
                assert len(vs_data["receipts"]) >= 1
                assert "dirty_branches" in vs_data
                assert "alerts" in vs_data
                assert "prereqs" in vs_data

            # 4. POST /v1/pvq/solve (sync Triad + Tier-2 trace validation)
            async with session.post(
                f"{base}/v1/pvq/solve",
                headers=auth_headers,
                json={
                    "workspace_root": str(ws_dir),
                    "spec": {
                        "spec_id": "daemon_solve_ok",
                        "fn_name": "charge_once",
                        "initial_state": {"status": "IDLE", "charges": 0},
                        "actions": [
                            {
                                "name": "charge_once",
                                "guard": "status == 'IDLE'",
                                "updates": {"status": "'DONE'", "charges": "charges + 1"},
                            }
                        ],
                        "safety_invariants": ["charges <= 1"],
                        "canary_predicates": ["status == 'DONE'"],
                        "liveness_predicates": ["status == 'DONE'"],
                    },
                },
            ) as solve_resp:
                assert solve_resp.status == 200
                solve_data = await solve_resp.json()
                assert solve_data["passed"] is True
                assert solve_data["status"] == "provisional_pass"

            async with session.post(
                f"{base}/v1/pvq/solve",
                headers=auth_headers,
                json={
                    "solver": "tlc",
                    "workspace_root": str(ws_dir),
                    "fn_name": "charge_once",
                    "spec_text": tla_text,
                    "trace_events": [{"charges": 0}, {"charges": 0}],
                },
            ) as trace_solve_resp:
                assert trace_solve_resp.status == 200
                trace_data = await trace_solve_resp.json()
                assert trace_data["passed"] is True
                assert trace_data["status"] == "sealed"

            # 5. POST /v1/pvq/check-invariants (pass + tampered lock rejection)
            async with session.post(
                f"{base}/v1/pvq/check-invariants",
                headers=auth_headers,
                json={
                    "workspace_root": str(ws_dir),
                    "target_path": ".formal/ledger.fizz",
                    "proposed_text": spec_text,
                },
            ) as inv_ok_resp:
                assert inv_ok_resp.status == 200
                inv_ok = await inv_ok_resp.json()
                assert inv_ok["passed"] is True
                assert inv_ok["lock_ok"] is True

            tampered = spec_text.replace("charges <= 1", "charges <= 2")
            async with session.post(
                f"{base}/v1/pvq/check-invariants",
                headers=auth_headers,
                json={
                    "workspace_root": str(ws_dir),
                    "target_path": ".formal/ledger.fizz",
                    "proposed_text": tampered,
                },
            ) as inv_bad_resp:
                assert inv_bad_resp.status == 200
                inv_bad = await inv_bad_resp.json()
                assert inv_bad["passed"] is False
                assert inv_bad["lock_ok"] is False

            # 6. POST /v1/pvq/triage-trace (CounterexampleHealer + Mermaid + PvqTriageEngine)
            async with session.post(
                f"{base}/v1/pvq/triage-trace",
                headers=auth_headers,
                json={
                    "workspace_root": str(ws_dir),
                    "failure_reason": "Safety invariant charges <= 1 violated",
                    "strike_count": 0,
                    "state_graph": {
                        "nodes": [
                            {"id": "s0", "label": "IDLE (charges=0)"},
                            {"id": "s1", "label": "CHARGED (charges=2)"},
                        ],
                        "edges": [{"from": "s0", "to": "s1", "action": "double_charge"}],
                        "initial": "s0",
                        "terminal": [],
                        "failing": ["s1"],
                    },
                    "old_function_hashes": {"charge_once": "h1"},
                    "new_function_hashes": {"charge_once": "h1"},
                },
            ) as triage_resp:
                assert triage_resp.status == 200
                triage_data = await triage_resp.json()
                assert triage_data["root_cause"] == "REAL_CODE_BUG"
                assert triage_data["healing_decision"]["action"] == "block"
                assert "flowchart TD" in triage_data["mermaid"]
                assert triage_data["triage"]["skipped"] is True

        # 7. CLI `quadgate daemon verify-status --json` against live running daemon
        # Run in thread because _http_json_request is synchronous and would block the event loop
        buf_live = io.StringIO()
        monkeypatch.setattr(sys, "stdout", buf_live)
        rc_live = await asyncio.to_thread(
            cli_main,
            ["daemon", "verify-status", "--workspace", str(ws_dir), "--json"],
        )
        assert rc_live == 0
        live_data = json.loads(buf_live.getvalue())
        assert live_data["daemon_status"] == "running"
        assert live_data["status_summary"]["sealed"] >= 1

        # Also verify text mode output of `daemon verify-status`
        buf_text = io.StringIO()
        monkeypatch.setattr(sys, "stdout", buf_text)
        rc_text = await asyncio.to_thread(
            cli_main,
            ["daemon", "verify-status", "--workspace", str(ws_dir)],
        )
        assert rc_text == 0
        assert "daemon running" in buf_text.getvalue()
        assert "sealed:" in buf_text.getvalue()
    finally:
        await daemon.stop()
        assert daemon.tier2_queue.is_running is False
        assert not daemon.is_running
