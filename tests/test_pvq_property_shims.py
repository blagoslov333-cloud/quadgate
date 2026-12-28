"""Vertical TDD tests for Issue 005: Code-level Async Property Shims (fast-check & hypothesis)."""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
from typing import Any

_IS_CI = os.environ.get("CI", "").lower() in {"1", "true", "yes"}

import pytest

from quadgate.contracts import (
    ModelTier,
    SolverBackend,
    VerdictAction,
    VerificationStatus,
    VerificationTier,
)
from quadgate.pvq.property_shims import (
    FastCheckSchedulerRunner,
    HypothesisStatefulRunner,
    PropertyRunResult,
    StatefulMachine,
    evaluate_property_verdict,
    probe_property_runtimes,
    stateful_invariant,
    stateful_precondition,
    stateful_rule,
)


def test_probe_property_runtimes_reports_actionable_diagnostics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """probe_property_runtimes reports node, fast_check, and hypothesis cleanly even when deps are missing."""
    report = probe_property_runtimes()
    assert "node" in report
    assert "fast_check" in report
    assert "hypothesis" in report
    assert isinstance(report["node"]["available"], bool)
    assert isinstance(report["node"]["diagnostic"], str) and report["node"]["diagnostic"]
    assert isinstance(report["fast_check"]["diagnostic"], str) and report["fast_check"]["diagnostic"]
    assert isinstance(report["hypothesis"]["diagnostic"], str) and report["hypothesis"]["diagnostic"]

    # When node and hypothesis are missing, probing never crashes and emits actionable diagnostics.
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    real_find_spec = importlib.util.find_spec

    def _fake_find_spec(name: str, package: str | None = None) -> Any:
        if name == "hypothesis":
            return None
        return real_find_spec(name, package)

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)

    missing_report = probe_property_runtimes()
    assert missing_report["node"]["available"] is False
    assert "node" in missing_report["node"]["diagnostic"].lower()
    assert missing_report["fast_check"]["native_available"] is False
    assert missing_report["fast_check"]["effective_backend"] == "unavailable"
    assert missing_report["hypothesis"]["native_available"] is False
    assert missing_report["hypothesis"]["fallback_available"] is True
    assert missing_report["hypothesis"]["effective_backend"] == "embedded_python_stateful"
    assert "hypothesis" in missing_report["hypothesis"]["diagnostic"].lower()


def test_fast_check_scheduler_catches_ts_toctou_double_spend_and_replays_seed() -> None:
    """Real Node.js v26 TS async promise-race fixture (S3/S6 TOCTOU) is caught < 500 ms, shrunk, and replayed."""
    # TypeScript async handler with two await yield boundaries: read balance -> write balance (no lock)
    buggy_ts_property = """
interface Ledger {
  balance: number;
  charges: number;
}

export async function property(s: any): Promise<void> {
  const ledger: Ledger = { balance: 100, charges: 0 };

  async function checkout(reqId: string, amount: number): Promise<void> {
    const observed: number = await s.schedule(
      () => Promise.resolve(ledger.balance),
      `${reqId}:read_balance`,
    );
    if (observed >= amount) {
      await s.schedule(() => {
        ledger.balance = observed - amount;
        ledger.charges += 1;
        return Promise.resolve();
      }, `${reqId}:commit_charge`);
    }
  }

  // Also exercise scheduleSequence for noise/background steps to verify shrinking minimizes trace
  s.scheduleSequence([
    { label: "bg:audit_1", builder: () => Promise.resolve("ok") },
    { label: "bg:audit_2", builder: () => Promise.resolve("ok") },
  ]);

  void checkout("req1", 80);
  void checkout("req2", 80);
  await s.waitAll();

  if (ledger.charges > 1 || ledger.balance < 0) {
    throw new Error(`TOCTOU double-spend: charges=${ledger.charges}, balance=${ledger.balance}`);
  }
}
"""
    # Warm node binary in OS page cache so cold-start AV/disk latency on CI does not
    # distort the synchronous 450 ms Gate 4 fast-check budget measurement.
    node_bin = shutil.which("node")
    if node_bin:
        subprocess.run([node_bin, "-e", ""], capture_output=True, timeout=5, check=False)

    runner = FastCheckSchedulerRunner(timeout_ms=1500.0 if _IS_CI else 450.0, max_runs=24)
    result = runner.run(buggy_ts_property, seed=17, fn_name="checkout")

    assert isinstance(result, PropertyRunResult)
    assert result.passed is False
    assert result.backend == SolverBackend.FAST_CHECK
    assert result.latency_ms < (2000.0 if _IS_CI else 500.0)
    assert result.timed_out is False
    assert result.failure_reason is not None
    assert "TOCTOU double-spend" in result.failure_reason
    assert len(result.counterexample_trace) >= 2
    assert len(result.shrunk_steps) >= 2
    assert result.replay_command is not None and str(result.seed) in result.replay_command
    assert result.receipt is not None
    assert result.receipt.solver == SolverBackend.FAST_CHECK
    assert result.receipt.tier == VerificationTier.SYNC_TIER1
    assert result.receipt.status == VerificationStatus.FAILED
    assert result.receipt.seed == result.seed

    # Deterministic replay with the exact logged seed reproduces the identical shrunk trace
    replay_result = runner.run(buggy_ts_property, seed=result.seed, fn_name="checkout", max_runs=1)
    assert replay_result.passed is False
    assert replay_result.seed == result.seed
    assert replay_result.counterexample_trace == result.counterexample_trace
    assert replay_result.shrunk_steps == result.shrunk_steps


def test_fast_check_scheduler_passes_locked_handler_and_handles_timeout_and_missing_node(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FastCheckSchedulerRunner passes mutex-guarded TS code, kills hung subprocesses, and degrades cleanly if node is missing."""
    safe_ts_property = """
export async function property(s: any): Promise<void> {
  let inflight = false;
  let charges = 0;
  let balance = 100;

  async function clickPay(amount: number): Promise<void> {
    const acquired = await s.schedule(() => {
      if (inflight) return false;
      inflight = true;
      return true;
    }, "acquire_lock");
    if (!acquired) return;
    const observed = await s.schedule(() => Promise.resolve(balance), "read_balance");
    if (observed >= amount) {
      await s.schedule(() => {
        balance = observed - amount;
        charges += 1;
        inflight = false;
        return Promise.resolve();
      }, "commit_charge");
    }
  }

  void clickPay(80);
  void clickPay(80);
  await s.waitAll();

  if (charges > 1 || balance < 0) {
    throw new Error(`Invariant violated: charges=${charges}, balance=${balance}`);
  }
}
"""
    runner = FastCheckSchedulerRunner(timeout_ms=1500.0 if _IS_CI else 450.0, max_runs=16)
    ok_res = runner.run(safe_ts_property, seed=7, fn_name="clickPay")
    assert ok_res.passed is True
    assert ok_res.latency_ms < (2000.0 if _IS_CI else 500.0)
    assert ok_res.receipt is not None
    assert ok_res.receipt.status == VerificationStatus.PROVISIONAL_PASS

    # Hung subprocess exceeding Gate 4 budget is killed cleanly
    hung_js = """
export async function property(_s: any): Promise<void> {
  await new Promise((_resolve) => setTimeout(() => {}, 10000));
}
"""
    timeout_res = FastCheckSchedulerRunner(timeout_ms=90.0, max_runs=1).run(hung_js, seed=1)
    assert timeout_res.passed is False
    assert timeout_res.timed_out is True
    assert timeout_res.latency_ms < 500.0
    assert timeout_res.error is not None and "timed out" in timeout_res.error.lower()

    # Missing node binary returns structured diagnostic receipt without crashing
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    missing_res = runner.run(safe_ts_property, seed=3)
    assert missing_res.passed is False
    assert missing_res.mode == "unavailable"
    assert missing_res.error is not None and "node" in missing_res.error.lower()
    assert missing_res.diagnostic is not None
    assert missing_res.receipt is not None
    assert missing_res.receipt.status == VerificationStatus.ERROR


def test_hypothesis_stateful_runner_catches_shrinks_and_replays_invariant_violation() -> None:
    """Python stateful workflow invariant violation is caught < 500 ms, shrunk to minimal steps, and replayed."""

    class RefundWorkflow(StatefulMachine):
        def __init__(self) -> None:
            self.paid = 0
            self.refunded = 0
            self.status = "IDLE"
            self.audit_pings = 0

        @stateful_rule()
        def ping_audit(self) -> None:
            self.audit_pings += 1

        @stateful_precondition(lambda self: self.status == "IDLE")
        @stateful_rule(amount=(50, 100))
        def pay_order(self, amount: int) -> None:
            self.paid += amount
            self.status = "PAID"

        @stateful_precondition(lambda self: self.status in {"PAID", "PARTIAL_REFUND"})
        @stateful_rule(amount=(30, 60))
        def refund(self, amount: int) -> None:
            # Bug: allows cumulative refunds to exceed self.paid and never blocks double partial refund
            self.refunded += amount
            self.status = "PARTIAL_REFUND"

        @stateful_invariant()
        def refund_never_exceeds_paid(self) -> None:
            assert self.refunded <= self.paid, (
                f"Over-refunded: refunded={self.refunded} > paid={self.paid}"
            )

    runner = HypothesisStatefulRunner(timeout_ms=450.0, max_examples=60, max_steps=16)
    result = runner.run(RefundWorkflow, seed=11, fn_name="RefundWorkflow")

    assert result.passed is False
    assert result.backend == SolverBackend.HYPOTHESIS
    assert result.latency_ms < 500.0
    assert result.failure_reason is not None and "Over-refunded" in result.failure_reason
    # Shrinking must strip irrelevant ping_audit noise steps
    assert len(result.shrunk_steps) >= 2
    assert all("ping_audit" not in str(step) for step in result.shrunk_steps)
    assert len(result.counterexample_trace) >= 3
    assert result.replay_command is not None and str(result.seed) in result.replay_command
    assert result.receipt is not None
    assert result.receipt.solver == SolverBackend.HYPOTHESIS
    assert result.receipt.tier == VerificationTier.SYNC_TIER1
    assert result.receipt.status == VerificationStatus.FAILED
    assert result.receipt.seed == result.seed

    # Deterministic replay with the exact logged seed reproduces the identical shrunk trace
    replay_result = runner.run(RefundWorkflow, seed=result.seed, fn_name="RefundWorkflow", max_examples=1)
    assert replay_result.passed is False
    assert replay_result.seed == result.seed
    assert replay_result.shrunk_steps == result.shrunk_steps
    assert replay_result.counterexample_trace == result.counterexample_trace

    # Fixed workflow passes cleanly within < 500 ms
    class SafeRefundWorkflow(RefundWorkflow):
        @stateful_precondition(lambda self: self.status in {"PAID", "PARTIAL_REFUND"})
        @stateful_rule(amount=(30, 60))
        def refund(self, amount: int) -> None:
            capped = min(amount, self.paid - self.refunded)
            self.refunded += capped
            self.status = "REFUNDED" if self.refunded == self.paid else "PARTIAL_REFUND"

    ok_res = runner.run(SafeRefundWorkflow, seed=11, fn_name="SafeRefundWorkflow")
    assert ok_res.passed is True
    assert ok_res.latency_ms < 500.0
    assert ok_res.receipt is not None
    assert ok_res.receipt.status == VerificationStatus.PROVISIONAL_PASS


def test_evaluate_property_verdict_enforces_deterministic_domination_and_one_strike_breaker() -> None:
    """evaluate_property_verdict enforces Deterministic Domination (even at p=0.99) and 1-strike circuit breaker."""
    failing_res = PropertyRunResult(
        passed=False,
        backend=SolverBackend.FAST_CHECK,
        mode="embedded_shim",
        seed=42,
        runs_executed=3,
        states_explored=8,
        latency_ms=37.5,
        counterexample_trace=[
            {"step": 0, "label": "req1:read_balance", "preempted": False},
            {"step": 1, "label": "req2:read_balance", "preempted": True},
        ],
        shrunk_steps=["req1:read_balance", "req2:read_balance"],
        failure_reason="TOCTOU double-spend: charges=2, balance=-60",
        replay_command="FastCheckSchedulerRunner().run(target, seed=42, max_runs=1)",
    )

    # 1. FLOOR at strike 0 -> PROMOTE to MID (never ALLOW even with classifier_accept_prob=0.99)
    floor_verdict = evaluate_property_verdict(
        failing_res,
        classifier_accept_prob=0.99,
        strike_count=0,
        current_tier=ModelTier.FLOOR,
        session_id="sess-prop-1",
    )
    assert floor_verdict.action == VerdictAction.PROMOTE
    assert floor_verdict.target_tier == ModelTier.MID
    assert floor_verdict.reason is not None
    assert "42" in floor_verdict.reason
    assert "req2:read_balance" in floor_verdict.reason

    # 2. MID at strike 0 -> PROMOTE to FRONTIER
    mid_verdict = evaluate_property_verdict(
        failing_res,
        classifier_accept_prob=0.99,
        strike_count=0,
        current_tier=ModelTier.MID,
        session_id="sess-prop-1",
    )
    assert mid_verdict.action == VerdictAction.PROMOTE
    assert mid_verdict.target_tier == ModelTier.FRONTIER

    # 3. FLOOR at strike >= 1 -> hard BLOCK with ViolationReceipt + counterexample + seed replay
    strike1_verdict = evaluate_property_verdict(
        failing_res,
        classifier_accept_prob=0.99,
        strike_count=1,
        current_tier=ModelTier.FLOOR,
        session_id="sess-prop-1",
    )
    assert strike1_verdict.action == VerdictAction.BLOCK
    assert strike1_verdict.violation_receipt is not None
    assert strike1_verdict.violation_receipt.escalate_to_human is True
    assert "42" in strike1_verdict.violation_receipt.remediation
    assert "req2:read_balance" in strike1_verdict.violation_receipt.remediation
    assert "FastCheckSchedulerRunner().run(target, seed=42" in strike1_verdict.violation_receipt.remediation

    # 4. FRONTIER at strike 0 -> hard BLOCK with ViolationReceipt
    frontier_verdict = evaluate_property_verdict(
        failing_res,
        classifier_accept_prob=0.99,
        strike_count=0,
        current_tier=ModelTier.FRONTIER,
        session_id="sess-prop-1",
    )
    assert frontier_verdict.action == VerdictAction.BLOCK
    assert frontier_verdict.violation_receipt is not None
    assert frontier_verdict.violation_receipt.escalate_to_human is True

    # 5. Passing property run -> ALLOW
    passing_res = PropertyRunResult(
        passed=True,
        backend=SolverBackend.HYPOTHESIS,
        mode="embedded_shim",
        seed=11,
        runs_executed=10,
        states_explored=50,
        latency_ms=12.0,
    )
    pass_verdict = evaluate_property_verdict(
        passing_res,
        classifier_accept_prob=0.99,
        strike_count=0,
        current_tier=ModelTier.FLOOR,
    )
    assert pass_verdict.action == VerdictAction.ALLOW


def test_fast_check_scheduler_catches_on_disk_ts_double_click_and_emits_block_verdict(
    tmp_path: Any,
) -> None:
    """On-disk .ts S6 double-click handler executes natively under Node v26 and produces BLOCK verdict."""
    from pathlib import Path

    ts_file = Path(str(tmp_path)) / "submit_button.ts"
    ts_file.write_text(
        """
interface ClickState {
  submitted: number;
  done: boolean;
}

export async function property(s: any): Promise<void> {
  const state: ClickState = { submitted: 0, done: false };

  async function onDoubleClick(clickId: string): Promise<void> {
    const alreadyDone: boolean = await s.schedule(() => Promise.resolve(state.done), `${clickId}:check`);
    if (!alreadyDone) {
      await s.schedule(() => {
        state.submitted += 1;
        state.done = true;
        return Promise.resolve();
      }, `${clickId}:submit`);
    }
  }

  void onDoubleClick("click1");
  void onDoubleClick("click2");
  await s.waitAll();

  if (state.submitted > 1) {
    throw new Error(`S6 double-click race: submitted=${state.submitted}`);
  }
}
""",
        encoding="utf-8",
    )

    res = FastCheckSchedulerRunner(
        timeout_ms=1500.0 if _IS_CI else 450.0,
        max_runs=24,
        workspace_root=tmp_path,
    ).run(
        ts_file,
        seed=5,
        fn_name="onDoubleClick",
    )
    assert res.passed is False
    assert res.latency_ms < (2000.0 if _IS_CI else 500.0)
    assert res.failure_reason is not None and "S6 double-click race" in res.failure_reason
    verdict = evaluate_property_verdict(
        res,
        classifier_accept_prob=0.99,
        strike_count=1,
        current_tier=ModelTier.MID,
        session_id="sess-s6",
    )
    assert verdict.action == VerdictAction.BLOCK
    assert verdict.violation_receipt is not None
    assert "S6 double-click race" in verdict.violation_receipt.remediation
    assert str(res.seed) in verdict.violation_receipt.remediation
