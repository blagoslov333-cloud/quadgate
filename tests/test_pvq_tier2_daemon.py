"""Vertical TDD tests for Issue 006: Async Tier-2 Verification Queue and Formal Solver Adapters."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from quadgate.contracts import (
    SolverBackend,
    VerificationReceipt,
    VerificationStatus,
    VerificationTier,
)
from quadgate.pvq.tier2_adapters import (
    CommandOutput,
    KaniAdapter,
    Lean4Adapter,
    QuintAdapter,
    SubprocessCommandRunner,
    Tier2JobSpec,
    TlcAdapter,
    check_tier2_prereqs,
    run_tier2_job,
)
from quadgate.pvq.tier2_queue import (
    Tier2FailureAlert,
    Tier2VerificationQueue,
    VerificationReceiptStore,
)


def test_check_tier2_prereqs_reports_availability_and_guidance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """check_tier2_prereqs reports exact binary availability and actionable missing guidance."""
    monkeypatch.setattr("quadgate.pvq.tier2_adapters.shutil.which", lambda _name: None)
    monkeypatch.delenv("TLA2TOOLS_JAR", raising=False)

    report = check_tier2_prereqs()
    assert report["all_available"] is False
    assert set(report["missing_solvers"]) == {"tlc", "quint", "kani", "lean4"}
    assert report["available_solvers"] == []

    solvers: dict[str, Any] = report["solvers"]
    for name in ("tlc", "quint", "kani", "lean4"):
        entry = solvers[name]
        assert entry["available"] is False
        assert entry["installed"] is False
        assert entry["tier"] == "async_tier2"
        assert entry["missing_binaries"]
        assert isinstance(entry["install_guidance"], str) and len(entry["install_guidance"]) > 10

    assert solvers["tlc"]["python_trace_fallback_available"] is True

    # Simulate partial installation (`quint` and `lean` on PATH)
    fake_bins = {"quint": "/usr/local/bin/quint", "lean": "/usr/local/bin/lean"}
    monkeypatch.setattr("quadgate.pvq.tier2_adapters.shutil.which", lambda name: fake_bins.get(name))

    partial = check_tier2_prereqs()
    assert partial["solvers"]["quint"]["available"] is True
    assert partial["solvers"]["quint"]["path"] == "/usr/local/bin/quint"
    assert partial["solvers"]["lean4"]["available"] is True
    assert partial["solvers"]["lean4"]["path"] == "/usr/local/bin/lean"
    assert "quint" in partial["available_solvers"]
    assert "lean4" in partial["available_solvers"]
    assert set(partial["missing_solvers"]) == {"tlc", "kani"}


class _ReplayRunner:
    """Deterministic replay CommandRunner recording invoked argvs."""

    def __init__(self, outputs: list[CommandOutput]) -> None:
        self._outputs = list(outputs)
        self.calls: list[list[str]] = []

    async def run(
        self,
        argv: Any,
        *,
        cwd: str | Path | None = None,
        timeout_s: float = 60.0,
        env: Any = None,
    ) -> CommandOutput:
        self.calls.append(list(argv))
        if not self._outputs:
            raise AssertionError("Unexpected command invocation in _ReplayRunner")
        return self._outputs.pop(0)


async def test_tlc_adapter_model_check_pass_and_counterexample(tmp_path: Path) -> None:
    """TlcAdapter parses TLC pass and counterexample trace outputs via CommandRunner."""
    spec_file = tmp_path / "Wallet.tla"
    spec_file.write_text("---- MODULE Wallet ----\n====\n", encoding="utf-8")

    pass_runner = _ReplayRunner(
        [
            CommandOutput(
                returncode=0,
                stdout=(
                    "TLC2 Version 2.18\n"
                    "Model checking completed. No error has been found.\n"
                    "4210 states generated, 1200 distinct states found, 0 states left on queue.\n"
                ),
            )
        ]
    )
    adapter = TlcAdapter()
    pass_res = await adapter.check(spec_file, runner=pass_runner)
    assert pass_res.solver == SolverBackend.TLC
    assert pass_res.passed is True
    assert pass_res.status == VerificationStatus.SEALED
    assert pass_res.states_explored == 4210
    assert pass_runner.calls and str(spec_file) in pass_runner.calls[0]

    fail_runner = _ReplayRunner(
        [
            CommandOutput(
                returncode=12,
                stdout=(
                    "Error: Invariant SafetySingleCharge is violated.\n"
                    "Error: The behavior up to this point is:\n"
                    "State 1: <Initial predicate>\n"
                    "/\\ balance = 100\n"
                    "/\\ charges = 0\n"
                    "State 2: <Charge line 14>\n"
                    "/\\ balance = 50\n"
                    "/\\ charges = 2\n"
                    "18 states generated, 9 distinct states found, 0 states left on queue.\n"
                ),
            )
        ]
    )
    fail_res = await adapter.check(spec_file, runner=fail_runner)
    assert fail_res.passed is False
    assert fail_res.status == VerificationStatus.FAILED
    assert fail_res.states_explored == 18
    assert len(fail_res.counterexample_trace) == 2
    assert fail_res.counterexample_trace[1]["state"]["charges"] == 2
    assert "SafetySingleCharge" in (fail_res.error or "")


async def test_tlc_validate_runtime_trace_catches_model_divergence(tmp_path: Path) -> None:
    """TlcAdapter.validate_runtime_trace detects runtime JSON trace divergence from .tla model."""
    tla_spec = """
---- MODULE Checkout ----
EXTENDS Integers
VARIABLES balance, charges, status

Init ==
    /\\ balance = 100
    /\\ charges = 0
    /\\ status = "IDLE"

Charge ==
    /\\ status = "IDLE"
    /\\ balance >= 40
    /\\ balance' = balance - 40
    /\\ charges' = charges + 1
    /\\ status' = "COMPLETED"

Safety == charges <= 1 /\\ balance >= 0
====
"""
    valid_trace_path = tmp_path / "valid_trace.json"
    valid_trace_path.write_text(
        json.dumps(
            [
                {"step": 0, "action": "Init", "state": {"balance": 100, "charges": 0, "status": "IDLE"}},
                {"step": 1, "action": "Charge", "state": {"balance": 60, "charges": 1, "status": "COMPLETED"}},
            ]
        ),
        encoding="utf-8",
    )

    adapter = TlcAdapter()
    valid_res = await adapter.validate_runtime_trace(tla_spec, valid_trace_path)
    assert valid_res.passed is True
    assert valid_res.status == VerificationStatus.SEALED
    assert valid_res.states_explored == 2

    # Divergent trace: implementation charged twice / mutated balance incorrectly
    divergent_trace_path = tmp_path / "divergent_trace.json"
    divergent_trace_path.write_text(
        json.dumps(
            [
                {"step": 0, "action": "Init", "state": {"balance": 100, "charges": 0, "status": "IDLE"}},
                {"step": 1, "action": "Charge", "state": {"balance": 60, "charges": 1, "status": "COMPLETED"}},
                {"step": 2, "action": "Charge", "state": {"balance": 20, "charges": 2, "status": "COMPLETED"}},
            ]
        ),
        encoding="utf-8",
    )
    div_res = await adapter.validate_runtime_trace(tla_spec, divergent_trace_path)
    assert div_res.passed is False
    assert div_res.status == VerificationStatus.FAILED
    assert div_res.counterexample_trace
    assert "diverge" in (div_res.error or "").lower() or "violat" in (div_res.error or "").lower()

    # Also test with an injected CommandRunner returning TLC pass (Python matcher still catches code bug!)
    tlc_pass_runner = _ReplayRunner(
        [
            CommandOutput(
                returncode=0,
                stdout="Model checking completed. No error has been found.\n2 states generated.\n",
            )
        ]
    )
    div_with_runner = await adapter.validate_runtime_trace(
        tla_spec,
        divergent_trace_path,
        command_runner=tlc_pass_runner,
    )
    assert div_with_runner.passed is False
    assert div_with_runner.status == VerificationStatus.FAILED


async def test_quint_kani_lean4_adapters_and_run_tier2_job(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """QuintAdapter, KaniAdapter, and Lean4Adapter parse pass/counterexample outputs and handle missing binaries."""
    qnt_file = tmp_path / "ledger.qnt"
    qnt_file.write_text("module ledger {}\n", encoding="utf-8")

    # Quint verify with --backend=apalache (pass + violation counterexample)
    quint_runner = _ReplayRunner(
        [
            CommandOutput(returncode=0, stdout="[ok] No violation found (150ms).\n"),
            CommandOutput(
                returncode=1,
                stdout=(
                    "[violation] Found an issue (42ms).\n"
                    "An example execution:\n\n"
                    "[State 0] { balance: 10, charges: 0 }\n"
                    "[State 1] { balance: -5, charges: 2 }\n"
                ),
            ),
        ]
    )
    quint = QuintAdapter()
    q_pass = await quint.check(
        qnt_file,
        backend="apalache",
        invariant="noOverdraft",
        runner=quint_runner,
    )
    assert q_pass.passed is True
    assert q_pass.status == VerificationStatus.SEALED
    assert "--backend=apalache" in quint_runner.calls[0]
    assert "--invariant=noOverdraft" in quint_runner.calls[0]

    q_fail = await quint.check(qnt_file, backend="apalache", runner=quint_runner)
    assert q_fail.passed is False
    assert q_fail.status == VerificationStatus.FAILED
    assert len(q_fail.counterexample_trace) == 2

    # Kani cargo harness (pass + failed check counterexample)
    cargo_toml = tmp_path / "Cargo.toml"
    cargo_toml.write_text("[package]\nname = 'demo'\n", encoding="utf-8")
    kani_runner = _ReplayRunner(
        [
            CommandOutput(
                returncode=0,
                stdout="VERIFICATION:- SUCCESSFUL\nComplete - 1 successfully verified harnesses, 0 failures.\n",
            ),
            CommandOutput(
                returncode=1,
                stdout=(
                    "Check 1: verify_transfer.assertion.1\n"
                    "  - Status: FAILURE\n"
                    "  - Description: \"attempt to subtract with overflow\"\n"
                    "Failed Checks: attempt to subtract with overflow\n"
                    "VERIFICATION:- FAILED\n"
                ),
            ),
        ]
    )
    kani = KaniAdapter()
    k_pass = await kani.check(cargo_toml, harness="verify_transfer", runner=kani_runner)
    assert k_pass.passed is True
    assert k_pass.status == VerificationStatus.SEALED
    assert "--harness" in kani_runner.calls[0] and "verify_transfer" in kani_runner.calls[0]

    k_fail = await kani.check(cargo_toml, harness="verify_transfer", runner=kani_runner)
    assert k_fail.passed is False
    assert k_fail.status == VerificationStatus.FAILED
    assert k_fail.counterexample_trace

    # Lean 4 proof checking (pass, unsolved goals, and 'sorry' cheat rejection)
    lean_file = tmp_path / "Proof.lean"
    lean_file.write_text("theorem ok : 1 + 1 = 2 := rfl\n", encoding="utf-8")
    lean_runner = _ReplayRunner(
        [
            CommandOutput(returncode=0, stdout="", stderr=""),
            CommandOutput(
                returncode=1,
                stdout="Proof.lean:1:25: error: unsolved goals\n⊢ False\n",
            ),
            CommandOutput(
                returncode=0,
                stderr="Proof.lean:1:8: warning: declaration uses 'sorry'\n",
            ),
        ]
    )
    lean = Lean4Adapter()
    l_pass = await lean.check(lean_file, runner=lean_runner)
    assert l_pass.passed is True
    assert l_pass.status == VerificationStatus.SEALED

    l_fail = await lean.check(lean_file, runner=lean_runner)
    assert l_fail.passed is False
    assert l_fail.status == VerificationStatus.FAILED

    l_sorry = await lean.check(lean_file, runner=lean_runner)
    assert l_sorry.passed is False
    assert l_sorry.status == VerificationStatus.FAILED
    assert "sorry" in (l_sorry.error or "").lower()

    # run_tier2_job routes properly and cleanly reports missing binaries when runner=None
    monkeypatch.setattr("quadgate.pvq.tier2_adapters.shutil.which", lambda _name: None)
    missing_job = Tier2JobSpec(
        solver=SolverBackend.QUINT,
        workspace_root=str(tmp_path),
        spec_path=str(qnt_file),
    )
    missing_res = await run_tier2_job(missing_job)
    assert missing_res.passed is False
    assert missing_res.status == VerificationStatus.ERROR
    assert "quint" in missing_res.missing_prereqs


def test_verification_receipt_store_wal_and_lifecycle(tmp_path: Path) -> None:
    """VerificationReceiptStore persists WAL-mode SQLite receipts, dirty flags, and summaries."""
    db_file = tmp_path / "pvq_receipts.db"
    with VerificationReceiptStore(db_path=db_file) as store:
        assert store.journal_mode.lower() == "wal"

        queued_receipt = VerificationReceipt(
            receipt_id="rcpt-1",
            workspace_hash="ws-abc",
            fn_name="transfer_funds",
            fn_ast_hash="ast-111",
            commit_sha="deadbeef",
            solver=SolverBackend.TLC,
            tier=VerificationTier.ASYNC_TIER2,
            status=VerificationStatus.QUEUED,
            receipt_sha256="a" * 64,
        )
        saved_q = store.upsert_receipt(queued_receipt)
        assert saved_q.status == VerificationStatus.QUEUED
        assert saved_q.branch_dirty is False

        # Upsert same (workspace_hash, fn_name, fn_ast_hash, commit_sha, solver) to SEALED
        sealed_receipt = queued_receipt.model_copy(
            update={"status": VerificationStatus.SEALED, "latency_ms": 125.0}
        )
        saved_s = store.upsert_receipt(sealed_receipt)
        assert saved_s.status == VerificationStatus.SEALED
        assert saved_s.created_at_iso == saved_q.created_at_iso

        fetched = store.get_receipt(
            workspace_hash="ws-abc",
            fn_name="transfer_funds",
            fn_ast_hash="ast-111",
            commit_sha="deadbeef",
            solver=SolverBackend.TLC,
        )
        assert fetched is not None
        assert fetched.status == VerificationStatus.SEALED
        assert fetched.to_verification_receipt().status == VerificationStatus.SEALED

        # Add a failed counterexample receipt on another function & mark branch dirty
        failed_receipt = VerificationReceipt(
            receipt_id="rcpt-2",
            workspace_hash="ws-abc",
            fn_name="withdraw",
            fn_ast_hash="ast-222",
            commit_sha="deadbeef",
            solver=SolverBackend.QUINT,
            tier=VerificationTier.ASYNC_TIER2,
            status=VerificationStatus.FAILED,
            branch_dirty=True,
            error="Invariant noOverdraft violated",
        )
        store.upsert_receipt(
            failed_receipt,
            counterexample_trace=[{"step": 0, "state": {"balance": -1}}],
        )
        updated = store.mark_branch_dirty("ws-abc", commit_sha="deadbeef")
        assert updated >= 1

        dirty_items = store.list_receipts(workspace_hash="ws-abc", branch_dirty=True)
        assert len(dirty_items) == 2
        failed_items = store.list_receipts(
            workspace_hash="ws-abc",
            status=VerificationStatus.FAILED,
        )
        assert len(failed_items) == 1
        assert json.loads(failed_items[0].counterexample_json) == [{"step": 0, "state": {"balance": -1}}]

        summary = store.summary(workspace_hash="ws-abc")
        assert summary["total"] == 2
        assert summary["sealed"] == 1
        assert summary["failed"] == 1
        assert summary["branch_dirty"] is True
        assert summary["dirty_count"] == 2


class _SlowTier2Runner:
    """Mock async CommandRunner simulating slow 2s-style Tier-2 jobs without blocking enqueue()."""

    def __init__(self, delay_s: float, outputs: dict[str, CommandOutput]) -> None:
        self.delay_s = delay_s
        self.outputs = outputs
        self.calls: list[list[str]] = []

    async def run(
        self,
        argv: Any,
        *,
        cwd: str | Path | None = None,
        timeout_s: float = 60.0,
        env: Any = None,
    ) -> CommandOutput:
        self.calls.append(list(argv))
        await asyncio.sleep(self.delay_s)
        joined = " ".join(str(a) for a in argv)
        for key, output in self.outputs.items():
            if key in joined:
                return output
        raise AssertionError(f"Unexpected argv in _SlowTier2Runner: {argv}")


async def test_tier2_queue_nonblocking_enqueue_seal_and_counterexample_alert(tmp_path: Path) -> None:
    """enqueue() returns < 50 ms while workers seal passes and emit dirty-branch alerts on counterexamples."""
    tla_ok = tmp_path / "Ok.tla"
    tla_ok.write_text("---- MODULE Ok ----\n====\n", encoding="utf-8")
    qnt_bad = tmp_path / "Bad.qnt"
    qnt_bad.write_text("module Bad {}\n", encoding="utf-8")

    runner = _SlowTier2Runner(
        delay_s=0.12,
        outputs={
            "Ok.tla": CommandOutput(
                returncode=0,
                stdout="Model checking completed. No error has been found.\n512 states generated.\n",
            ),
            "Bad.qnt": CommandOutput(
                returncode=1,
                stdout="[violation] Found an issue.\n[State 0] { balance: 10 }\n[State 1] { balance: -1 }\n",
            ),
        },
    )

    alerts_seen: list[Tier2FailureAlert] = []
    db_file = tmp_path / "queue_receipts.db"
    queue = Tier2VerificationQueue(
        db_path=db_file,
        max_workers=2,
        runner=runner,
        alert_callback=alerts_seen.append,
    )
    await queue.start()
    try:
        t0 = time.perf_counter()
        ok_job_id = queue.enqueue(
            Tier2JobSpec(
                solver=SolverBackend.TLC,
                workspace_root=str(tmp_path),
                workspace_hash="ws-q1",
                fn_name="safe_fn",
                fn_ast_hash="ast-ok",
                commit_sha="c1",
                spec_path=str(tla_ok),
            )
        )
        bad_job_id = queue.enqueue(
            Tier2JobSpec(
                solver=SolverBackend.QUINT,
                workspace_root=str(tmp_path),
                workspace_hash="ws-q2",
                fn_name="buggy_fn",
                fn_ast_hash="ast-bad",
                commit_sha="c2",
                spec_path=str(qnt_bad),
            )
        )
        enqueue_elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert enqueue_elapsed_ms < 50.0, f"enqueue took {enqueue_elapsed_ms:.2f} ms"
        assert ok_job_id != bad_job_id

        ok_job = await queue.wait_for_job(ok_job_id, timeout_s=5.0)
        bad_job = await queue.wait_for_job(bad_job_id, timeout_s=5.0)

        assert ok_job.status == VerificationStatus.SEALED
        assert bad_job.status == VerificationStatus.FAILED

        # Verify SQLite persistence
        ok_receipt = queue.store.get_receipt(
            workspace_hash="ws-q1",
            fn_name="safe_fn",
            fn_ast_hash="ast-ok",
            commit_sha="c1",
            solver=SolverBackend.TLC,
        )
        assert ok_receipt is not None
        assert ok_receipt.status == VerificationStatus.SEALED
        assert ok_receipt.branch_dirty is False
        assert len(ok_receipt.receipt_sha256) == 64

        bad_receipt = queue.store.get_receipt(
            workspace_hash="ws-q2",
            fn_name="buggy_fn",
            fn_ast_hash="ast-bad",
            commit_sha="c2",
            solver=SolverBackend.QUINT,
        )
        assert bad_receipt is not None
        assert bad_receipt.status == VerificationStatus.FAILED
        assert bad_receipt.branch_dirty is True
        assert json.loads(bad_receipt.counterexample_json)

        # Verify out-of-band dirty branch alert callback, events queue, and status_summary
        assert len(alerts_seen) == 1
        assert alerts_seen[0].workspace_hash == "ws-q2"
        assert alerts_seen[0].branch_dirty is True
        queued_alert = queue.events.get_nowait()
        assert queued_alert.job_id == bad_job_id

        summary_q2 = queue.status_summary(workspace_hash="ws-q2")
        assert summary_q2["branch_dirty"] is True
        assert summary_q2["failed"] == 1
        assert "ws-q2" in queue.dirty_branches
    finally:
        await queue.stop()


def _is_pid_alive(pid: int) -> bool:
    """Cross-platform check for whether OS process `pid` is still alive."""
    if sys.platform.startswith("win"):
        import ctypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong(0)
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return int(exit_code.value) == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


async def test_tier2_queue_stop_kills_active_subprocess_without_orphans(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """await queue.stop() cancels active long-running subprocess trees with zero orphan PIDs."""
    pid_file = tmp_path / "spawned_pids.json"
    sleeper_script = tmp_path / "slow_solver.py"
    sleeper_script.write_text(
        "\n".join(
            [
                "import json, os, subprocess, sys, time",
                "from pathlib import Path",
                f"pid_path = Path({str(pid_file)!r})",
                "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])",
                "pid_path.write_text(json.dumps([os.getpid(), child.pid]), encoding='utf-8')",
                "time.sleep(60)",
            ]
        ),
        encoding="utf-8",
    )

    # Point shutil.which("lean") to sys.executable and pass script path as extra_arg
    monkeypatch.setattr(
        "quadgate.pvq.tier2_adapters.shutil.which",
        lambda name: sys.executable if name == "lean" else None,
    )

    real_runner = SubprocessCommandRunner()
    queue = Tier2VerificationQueue(
        db_path=tmp_path / "shutdown_receipts.db",
        max_workers=1,
        runner=real_runner,
    )
    await queue.start()
    try:
        queue.enqueue(
            Tier2JobSpec(
                solver=SolverBackend.LEAN4,
                workspace_root=str(tmp_path),
                workspace_hash="ws-shutdown",
                fn_name="long_proof",
                fn_ast_hash="ast-long",
                spec_path=str(sleeper_script),
                timeout_s=60.0,
            )
        )

        # Wait until the real Python child + grandchild have started and written their PIDs
        deadline = time.monotonic() + 5.0
        pids: list[int] = []
        while time.monotonic() < deadline:
            if pid_file.is_file():
                raw_txt = pid_file.read_text(encoding="utf-8").strip()
                if raw_txt:
                    pids = json.loads(raw_txt)
                    break
            await asyncio.sleep(0.02)
        assert len(pids) == 2, "Long-running subprocess fixture failed to start in time"
        assert all(_is_pid_alive(pid) for pid in pids)
    finally:
        t_stop = time.perf_counter()
        await queue.stop()
        stop_ms = (time.perf_counter() - t_stop) * 1000.0

    assert stop_ms < 4000.0
    assert real_runner.active_pids == []
    assert queue.is_running is False
    # Give OS a tiny moment to finish reaping killed process handles if needed
    await asyncio.sleep(0.05)
    for pid in pids:
        assert not _is_pid_alive(pid), f"Orphan PID {pid} remained alive after queue.stop()"





