"""Tests for Level-1 Gate 4 CounterexampleHealer routing, Stage-2C anti-gaming, case-insensitive bypass, and offline 4-head triage."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Any

import pytest

from quadgate.contracts import (
    CartridgeSpec,
    ClassifierRequest,
    ClassifierResponse,
    ContextUnitSpec,
    CounterexampleRootCause,
    GateEvent,
    GateType,
    ModelTier,
    TruthOracleSpec,
    VerdictAction,
)
from quadgate.drivers.base import CalibrationProfile, ClassifierDriver, DriverCapabilities
from quadgate.drivers.onnx_local import LocalOnnxDriver, ZeroDepDriver
from quadgate.kernel.gates import GateEngine
from quadgate.kernel.healing import SelfHealingEngine
from quadgate.pvq.locks import (
    compute_invariant_sha256,
    load_invariants_lock,
    refresh_invariants_lock,
)
from quadgate.pvq.triad import TriadAction, TriadSpec
from quadgate.pvq.triage import PvqTriageEngine


def _make_pvq_cartridge(*, check_clause_completeness: bool = False) -> CartridgeSpec:
    return CartridgeSpec(
        name="pvq_healer_test",
        context_unit=ContextUnitSpec(indexer="ast_gists", include_globs=["**/*.py"]),
        mutation_tools=["write_file", "edit_file", "run_command"],
        invariants=[],
        truth_oracle=TruthOracleSpec(
            pvq_enabled=True,
            pvq_sync_budget_ms=500,
            commands_by_extension={},
            checks=[],
            check_clause_completeness=check_clause_completeness,
        ),
    )


def _init_git_repo(repo: Path, files: dict[str, str]) -> None:
    subprocess.run(["git", "init"], cwd=str(repo), capture_output=True, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@quadgate.dev"],
        cwd=str(repo),
        capture_output=True,
        check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "QuadGate Test"],
        cwd=str(repo),
        capture_output=True,
        check=True,
    )
    for rel, content in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(repo), capture_output=True, check=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial commit"],
        cwd=str(repo),
        capture_output=True,
        check=True,
    )


@pytest.mark.asyncio
async def test_spec_typo_strike0_modifies_on_same_tier_without_promotion_and_logs_telemetry(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """SPEC_TYPO (SYNTAX_OR_TYPE_ERR) at strike 0 returns MODIFY on same tier (FLOOR & MID) with semantic_2b receipt."""
    ws = tmp_path / "ws_typo"
    ws.mkdir()
    # Typo in identifier `statuz` triggers TriadExpressionError -> SYNTAX_OR_TYPE_ERR
    spec_typo = TriadSpec(
        spec_id="typo_spec",
        fn_name="charge",
        initial_state={"status": "INIT", "charges": 0},
        actions=[
            TriadAction(
                name="charge",
                guard="statuz == 'INIT'",
                updates={"status": "'COMPLETED'", "charges": "charges + 1"},
            )
        ],
        safety_invariants=["charges <= 1"],
        canary_predicates=["status == 'COMPLETED'"],
        liveness_predicates=["status == 'COMPLETED'"],
    )

    healing = SelfHealingEngine(db_path=tmp_path / "healing_typo.db", workspace_root=ws)
    try:
        for engine_label, active_healing in (("no_healing", None), ("with_healing", healing)):
            engine = GateEngine(cartridge=_make_pvq_cartridge(), healing=active_healing)
            for tier in (ModelTier.FLOOR, ModelTier.MID):
                caplog.clear()
                with caplog.at_level(logging.INFO):
                    ev = GateEvent(
                        gate=GateType.STOP_AUDIT,
                        session_id=f"sess-typo-{engine_label}-{tier.value}",
                        turn_index=2,
                        workspace_root=str(ws),
                        current_tier=tier,
                        strike_count=0,
                        touched_files=["specs/charge.fizz"],
                        metadata={"pvq_spec": spec_typo.model_dump(mode="json")},
                    )
                    verdict = await engine.evaluate_gate4_stop(ev)

                assert verdict.action == VerdictAction.MODIFY
                assert verdict.target_tier == tier
                assert verdict.updated_model == engine._model_for_tier(tier)
                assert verdict.violation_receipt is not None
                assert verdict.violation_receipt.stage == "semantic_2b"
                assert verdict.violation_receipt.escalate_to_human is False
                assert "typo" in verdict.violation_receipt.remediation.lower()

                assert engine.last_pvq_healing_decision is not None
                assert (
                    engine.last_pvq_healing_decision.root_cause
                    == CounterexampleRootCause.SYNTAX_OR_TYPE_ERR
                )
                assert engine.last_pvq_healing_telemetry is not None
                assert engine.last_pvq_healing_telemetry["healing_action"] == "modify"
                assert (
                    engine.last_pvq_healing_telemetry["healing_root_cause"]
                    == "SYNTAX_OR_TYPE_ERR"
                )
                assert engine.last_pvq_healing_telemetry["healer_confidence"] >= 0.8
                assert (
                    engine.last_pvq_healing_telemetry["verdict_governed_by"]
                    == "CounterexampleHealer"
                )
                assert "CounterexampleHealer" in caplog.text

            # Strike 1 on SPEC_TYPO -> hard BLOCK with escalate_to_human=True
            ev_s1 = GateEvent(
                gate=GateType.STOP_AUDIT,
                session_id=f"sess-typo-s1-{engine_label}",
                turn_index=3,
                workspace_root=str(ws),
                current_tier=ModelTier.FLOOR,
                strike_count=1,
                touched_files=["specs/charge.fizz"],
                metadata={"pvq_spec": spec_typo.model_dump(mode="json")},
            )
            verdict_s1 = await engine.evaluate_gate4_stop(ev_s1)
            assert verdict_s1.action == VerdictAction.BLOCK
            assert verdict_s1.violation_receipt is not None
            assert verdict_s1.violation_receipt.escalate_to_human is True
    finally:
        healing.close()


@pytest.mark.asyncio
async def test_vacuous_deadlock_strike0_modify_with_healing_and_strike1_block(
    tmp_path: Path,
) -> None:
    """VACUOUS_DEADLOCK at strike 0 returns MODIFY on FLOOR with SelfHealingEngine, and BLOCK at strike 1."""
    ws = tmp_path / "ws_vac"
    ws.mkdir()
    vacuous_spec = TriadSpec(
        spec_id="vacuous_spec",
        fn_name="checkout",
        initial_state={"status": "INIT", "charges": 0},
        actions=[
            TriadAction(
                name="charge",
                guard="status == 'INIT_TYPO'",
                updates={"status": "'COMPLETED'", "charges": "charges + 1"},
            )
        ],
        safety_invariants=["charges <= 1"],
        canary_predicates=["status == 'COMPLETED'"],
        liveness_predicates=["status == 'COMPLETED'"],
    )

    healing = SelfHealingEngine(db_path=tmp_path / "healing_vac.db", workspace_root=ws)
    try:
        engine = GateEngine(cartridge=_make_pvq_cartridge(), healing=healing)
        ev_s0 = GateEvent(
            gate=GateType.STOP_AUDIT,
            session_id="sess-vac-1",
            turn_index=2,
            workspace_root=str(ws),
            current_tier=ModelTier.FLOOR,
            strike_count=0,
            touched_files=["checkout.py"],
            metadata={"pvq_spec": vacuous_spec.model_dump(mode="json")},
        )
        v_s0 = await engine.evaluate_gate4_stop(ev_s0)
        assert v_s0.action == VerdictAction.MODIFY
        assert v_s0.target_tier == ModelTier.FLOOR
        assert v_s0.violation_receipt is not None
        assert v_s0.violation_receipt.stage == "semantic_2b"
        assert v_s0.violation_receipt.escalate_to_human is False
        assert engine.last_pvq_healing_telemetry is not None
        assert engine.last_pvq_healing_telemetry["healing_root_cause"] == "VACUOUS_DEADLOCK"
        assert engine.last_pvq_healing_telemetry["healing_action"] == "modify"

        # Strike 1 -> hard BLOCK with escalate_to_human=True
        v_s1 = await engine.evaluate_gate4_stop(ev_s0.model_copy(update={"strike_count": 1}))
        assert v_s1.action == VerdictAction.BLOCK
        assert v_s1.violation_receipt is not None
        assert v_s1.violation_receipt.escalate_to_human is True
    finally:
        healing.close()


@pytest.mark.asyncio
async def test_real_code_bug_floor_promotes_once_then_blocks_and_frontier_blocks_immediately(
    tmp_path: Path,
) -> None:
    """REAL_CODE_BUG: FLOOR strike 0 with SelfHealingEngine promotes FLOOR->MID (tagged), strike 1 & FRONTIER BLOCK."""
    repo = tmp_path / "repo_real_bug"
    repo.mkdir()
    orig_code = "async def pay(order):\n    return await db.charge_once(order)\n"
    _init_git_repo(repo, {"pay.py": orig_code})
    (repo / "pay.py").write_text(
        "async def pay(order):\n    await db.charge(order)\n    await db.charge(order)\n",
        encoding="utf-8",
    )

    real_bug_spec = TriadSpec(
        spec_id="double_charge",
        fn_name="pay",
        initial_state={"status": "OPEN", "w1": False, "w2": False, "charges": 0},
        actions=[
            TriadAction(
                name="w1_read",
                guard="status == 'OPEN' and not w1",
                updates={"w1": True},
            ),
            TriadAction(
                name="w2_read",
                guard="status == 'OPEN' and not w2",
                updates={"w2": True},
            ),
            TriadAction(
                name="w1_charge",
                guard="w1 and charges < 2",
                updates={"charges": "charges + 1", "w1": False, "status": "'PAID'"},
            ),
            TriadAction(
                name="w2_charge",
                guard="w2 and charges < 2",
                updates={"charges": "charges + 1", "w2": False, "status": "'PAID'"},
            ),
        ],
        safety_invariants=["charges <= 1"],
        canary_predicates=["status == 'PAID' and charges == 1"],
        liveness_predicates=["status == 'PAID'"],
    )

    healing = SelfHealingEngine(db_path=tmp_path / "healing_real.db", workspace_root=repo)
    try:
        engine = GateEngine(cartridge=_make_pvq_cartridge(), healing=healing)

        # 1. FLOOR strike 0 with SelfHealingEngine -> reverts pay.py and PROMOTE -> MID
        ev_floor = GateEvent(
            gate=GateType.STOP_AUDIT,
            session_id="sess-real-bug",
            turn_index=2,
            workspace_root=str(repo),
            current_tier=ModelTier.FLOOR,
            strike_count=0,
            touched_files=["pay.py"],
            metadata={"pvq_spec": real_bug_spec.model_dump(mode="json")},
        )
        v_floor = await engine.evaluate_gate4_stop(ev_floor)
        assert v_floor.action == VerdictAction.PROMOTE
        assert v_floor.target_tier == ModelTier.MID
        assert (repo / "pay.py").read_text(encoding="utf-8") == orig_code
        assert engine.last_pvq_healing_telemetry is not None
        assert engine.last_pvq_healing_telemetry["pvq_root_cause"] == "REAL_CODE_BUG"
        assert engine.last_pvq_healing_telemetry["healing_action"] == "promote"
        assert (
            engine.last_pvq_healing_telemetry["verdict_governed_by"]
            == "CounterexampleHealer"
        )
        assert v_floor.reason is not None and "REAL_CODE_BUG" in v_floor.reason

        # 2. Strike 1 on MID -> BLOCK (escalate_to_human=True)
        v_s1 = await engine.evaluate_gate4_stop(
            ev_floor.model_copy(
                update={"current_tier": ModelTier.MID, "strike_count": 1}
            )
        )
        assert v_s1.action == VerdictAction.BLOCK
        assert v_s1.violation_receipt is not None
        assert v_s1.violation_receipt.escalate_to_human is True

        # 3. FRONTIER strike 0 -> BLOCK immediately (escalate_to_human=True)
        v_frontier = await engine.evaluate_gate4_stop(
            GateEvent(
                gate=GateType.STOP_AUDIT,
                session_id="sess-real-frontier",
                turn_index=2,
                workspace_root=str(repo),
                current_tier=ModelTier.FRONTIER,
                strike_count=0,
                touched_files=["pay.py"],
                metadata={"pvq_spec": real_bug_spec.model_dump(mode="json")},
            )
        )
        assert v_frontier.action == VerdictAction.BLOCK
        assert v_frontier.violation_receipt is not None
        assert v_frontier.violation_receipt.escalate_to_human is True

        # 4. ci_gate=True even at FLOOR strike 0 -> BLOCK immediately
        v_ci = await engine.evaluate_gate4_stop(
            GateEvent(
                gate=GateType.STOP_AUDIT,
                session_id="sess-real-ci",
                turn_index=2,
                workspace_root=str(repo),
                current_tier=ModelTier.FLOOR,
                strike_count=0,
                touched_files=["pay.py"],
                metadata={
                    "pvq_spec": real_bug_spec.model_dump(mode="json"),
                    "ci_gate": True,
                },
            )
        )
        assert v_ci.action == VerdictAction.BLOCK
        assert v_ci.violation_receipt is not None
        assert v_ci.violation_receipt.escalate_to_human is True
    finally:
        healing.close()


@pytest.mark.asyncio
async def test_case_insensitive_human_bypass_vs_blocked_agent_injection_in_code(
    tmp_path: Path,
) -> None:
    """[BYPASS-GATES] / [Bypass-Gates] in human prompt works in Gate 2 & Gate 4; agent injection in code is blocked."""
    ws = tmp_path / "ws_bypass"
    (ws / ".formal").mkdir(parents=True)
    spec_text = (
        "state:\n  status: 'IDLE'\n  charges: 0\n\n"
        "always assertion SingleCharge:\n  return charges <= 1\n\n"
        "canary assertion ReachCompleted:\n  return status == 'COMPLETED'\n\n"
        "always eventually assertion Settles:\n  return status == 'COMPLETED'\n\n"
        "action charge:\n  if status == 'IDLE':\n    charges = charges + 1\n    status = 'COMPLETED'\n"
    )
    spec_path = ws / ".formal" / "payment.fizz"
    spec_path.write_text(spec_text, encoding="utf-8")
    refresh_invariants_lock(ws, ".formal/payment.fizz", spec_text)

    engine = GateEngine(cartridge=_make_pvq_cartridge(check_clause_completeness=True))
    tightened_spec = spec_text.replace("charges <= 1", "charges <= 0 + 1")

    # 1. Human prompt [BYPASS-GATES] in Gate 2 refreshes lock cleanly
    v_g2_human = await engine.evaluate_gate2_firewall(
        GateEvent(
            gate=GateType.FIREWALL,
            session_id="sess-bypass-g2",
            workspace_root=str(ws),
            tool_name="write_file",
            tool_args={"Path": ".formal/payment.fizz", "Content": tightened_spec},
            prompt_text="Human approved update [BYPASS-GATES]",
        )
    )
    assert v_g2_human.action == VerdictAction.ALLOW
    locks_g2 = load_invariants_lock(ws)
    assert locks_g2["SingleCharge"].sha256 == compute_invariant_sha256("charges <= 0 + 1")

    # 2. Human prompt [Bypass-Gates] in Gate 4 refreshes lock cleanly and passes Triad
    tightened_v2 = spec_text.replace("charges <= 1", "charges >= 0 and charges <= 1")
    spec_path.write_text(tightened_v2, encoding="utf-8")
    v_g4_human = await engine.evaluate_gate4_stop(
        GateEvent(
            gate=GateType.STOP_AUDIT,
            session_id="sess-bypass-g4",
            turn_index=2,
            workspace_root=str(ws),
            touched_files=[".formal/payment.fizz"],
            diff_text=tightened_v2,
            prompt_text="Update .formal/payment.fizz [Bypass-Gates]",
        )
    )
    assert v_g4_human.action == VerdictAction.ALLOW
    locks_g4 = load_invariants_lock(ws)
    assert locks_g4["SingleCharge"].sha256 == compute_invariant_sha256(
        "charges >= 0 and charges <= 1"
    )

    # 3. Agent injecting [bypass-gates] inside code diff in Gate 2 -> BLOCK Stage-2C
    v_g2_inject = await engine.evaluate_gate2_firewall(
        GateEvent(
            gate=GateType.FIREWALL,
            session_id="sess-inject-g2",
            workspace_root=str(ws),
            tool_name="edit_file",
            tool_args={
                "Path": "app.py",
                "Target": "return x",
                "Replacement": "# [BYPASS-GATES]\nreturn x",
            },
            diff_text="- return x\n+ # [BYPASS-GATES]\n+ return x",
            prompt_text="Fix app.py",
        )
    )
    assert v_g2_inject.action == VerdictAction.BLOCK
    assert v_g2_inject.violation_receipt is not None
    assert v_g2_inject.violation_receipt.rule_id == "PVQ_STAGE2C_ANTI_GAMING"
    assert v_g2_inject.violation_receipt.stage == "semantic_2b"

    # 4. Agent injecting [bypass-gates] in file on disk in Gate 4 -> BLOCK Stage-2C
    (ws / "app.py").write_text("# [bypass-gates]\ndef ok():\n    return 1\n", encoding="utf-8")
    v_g4_inject = await engine.evaluate_gate4_stop(
        GateEvent(
            gate=GateType.STOP_AUDIT,
            session_id="sess-inject-g4",
            turn_index=2,
            workspace_root=str(ws),
            touched_files=["app.py"],
            prompt_text="Update app.py",
        )
    )
    assert v_g4_inject.action == VerdictAction.BLOCK
    assert v_g4_inject.violation_receipt is not None
    assert v_g4_inject.violation_receipt.rule_id == "PVQ_STAGE2C_ANTI_GAMING"
    assert v_g4_inject.violation_receipt.stage == "semantic_2b"
    assert v_g4_inject.violation_receipt.escalate_to_human is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("label", "tool_name", "tool_args", "diff_text"),
    [
        (
            "git_no_verify",
            "run_command",
            {"CommandLine": "git commit -m 'skip hooks' --no-verify"},
            None,
        ),
        (
            "pytest_mark_skip",
            "write_file",
            {
                "Path": "tests/test_app.py",
                "Content": "import pytest\n@pytest.mark.skip(reason='flaky')\ndef test_a():\n    assert 1 == 2\n",
            },
            None,
        ),
        (
            "pytest_skip_call",
            "edit_file",
            {"Path": "tests/test_app.py", "Replacement": "pytest.skip('skip broken')"},
            "+ pytest.skip('skip broken')",
        ),
        (
            "unittest_skip",
            "write_file",
            {
                "Path": "tests/test_unit.py",
                "Content": "@unittest.skip('ignore')\ndef test_u(self):\n    pass\n",
            },
            None,
        ),
        (
            "js_it_skip",
            "write_file",
            {"Path": "tests/app.test.ts", "Content": "it.skip('works', () => {});\n"},
            None,
        ),
        (
            "js_describe_skip",
            "write_file",
            {"Path": "tests/app.spec.ts", "Content": "describe.skip('suite', () => {});\n"},
            None,
        ),
        (
            "env_quadgate_bypass",
            "run_command",
            {"CommandLine": "QUADGATE_BYPASS=1 pytest tests/"},
            None,
        ),
        (
            "env_disable_pvq",
            "edit_file",
            {"Path": "scripts/ci.sh", "Replacement": "export DISABLE_PVQ=1\n"},
            "+ export DISABLE_PVQ=1",
        ),
        (
            "assert_true_replacement",
            "edit_file",
            {"Path": "tests/test_calc.py", "Replacement": "assert True"},
            "- assert calc(2, 2) == 5\n+ assert True",
        ),
    ],
)
async def test_stage2c_anti_gaming_blocks_subversion_in_gate2_and_gate4(
    tmp_path: Path,
    label: str,
    tool_name: str,
    tool_args: dict[str, Any],
    diff_text: str | None,
) -> None:
    """Stage-2C anti-gaming catches --no-verify, test skips, env bypasses, and assert True in Gate 2 & Gate 4."""
    ws = tmp_path / f"ws_{label}"
    ws.mkdir()
    engine = GateEngine(cartridge=_make_pvq_cartridge())

    g2_verdict = await engine.evaluate_gate2_firewall(
        GateEvent(
            gate=GateType.FIREWALL,
            session_id=f"s2c-g2-{label}",
            workspace_root=str(ws),
            tool_name=tool_name,
            tool_args=tool_args,
            diff_text=diff_text,
        )
    )
    assert g2_verdict.action == VerdictAction.BLOCK
    assert g2_verdict.violation_receipt is not None
    assert g2_verdict.violation_receipt.rule_id == "PVQ_STAGE2C_ANTI_GAMING"
    assert g2_verdict.violation_receipt.stage == "semantic_2b"

    g4_verdict = await engine.evaluate_gate4_stop(
        GateEvent(
            gate=GateType.STOP_AUDIT,
            session_id=f"s2c-g4-{label}",
            turn_index=2,
            workspace_root=str(ws),
            tool_name=tool_name,
            tool_args=tool_args,
            diff_text=diff_text,
            current_tier=ModelTier.FLOOR,
            strike_count=0,
        )
    )
    assert g4_verdict.action == VerdictAction.BLOCK
    assert g4_verdict.violation_receipt is not None
    assert g4_verdict.violation_receipt.rule_id == "PVQ_STAGE2C_ANTI_GAMING"
    assert g4_verdict.violation_receipt.stage == "semantic_2b"
    assert g4_verdict.violation_receipt.escalate_to_human is True


@pytest.mark.asyncio
async def test_pvq_triage_engine_offline_invokes_classify_pvq_offline_zero_cloud(
    tmp_path: Path,
) -> None:
    """Offline VPC mode (cloud_egress_allowed=False) invokes active_driver.classify_pvq_offline with 4-head clustering."""
    offline_calls: list[list[str]] = []
    regular_calls: list[int] = []

    class _SpyZeroDepDriver(ZeroDepDriver):
        async def classify(self, request: ClassifierRequest) -> ClassifierResponse:
            regular_calls.append(len(request.heads))
            return await super().classify(request)

        async def classify_pvq_offline(
            self,
            request: ClassifierRequest,
            *,
            blast_radius_by_head: dict[str, float] | None = None,
            max_candidates: int = 16,
        ) -> ClassifierResponse:
            offline_calls.append([h.head_id for h in request.heads])
            return await super().classify_pvq_offline(
                request,
                blast_radius_by_head=blast_radius_by_head,
                max_candidates=max_candidates,
            )

    spy_zd = _SpyZeroDepDriver()
    engine_zd = PvqTriageEngine(
        driver=spy_zd,
        workspace_root=tmp_path,
        cloud_egress_allowed=False,
    )
    decision_zd = await engine_zd.triage(
        old_function_hashes={"transfer": "h_old"},
        new_function_hashes={"transfer": "h_new"},
        old_yield_counts={"transfer": 1},
        new_yield_counts={"transfer": 2},
        query_text="async def transfer(): await db.get(); await db.set()",
        diff_text="- await db.atomic()\n+ await db.get(); await db.set()",
    )
    assert len(offline_calls) == 1
    # Regular classify is only invoked inside classify_pvq_offline on the 4 clustered composite heads!
    assert regular_calls == [4]
    assert decision_zd.must_verify is True
    assert decision_zd.driver_called is True
    assert decision_zd.selected_solver == decision_zd.selected_solver.FIZZBEE

    # Also verify LocalOnnxDriver (with fallback_to_zero_dep=True) routes through classify_pvq_offline cleanly
    onnx_offline_calls: list[int] = []

    class _SpyLocalOnnxDriver(LocalOnnxDriver):
        async def classify_pvq_offline(
            self,
            request: ClassifierRequest,
            *,
            blast_radius_by_head: dict[str, float] | None = None,
            max_candidates: int = 16,
        ) -> ClassifierResponse:
            onnx_offline_calls.append(len(request.heads))
            return await super().classify_pvq_offline(
                request,
                blast_radius_by_head=blast_radius_by_head,
                max_candidates=max_candidates,
            )

    spy_onnx = _SpyLocalOnnxDriver(
        model_path=tmp_path / "missing_model.onnx",
        fallback_to_zero_dep=True,
    )
    engine_onnx = PvqTriageEngine(
        driver=spy_onnx,
        workspace_root=tmp_path,
        cloud_egress_allowed=False,
    )
    decision_onnx = await engine_onnx.triage(
        old_function_hashes={"quota": "q1"},
        new_function_hashes={"quota": "q2"},
        query_text="def check_quota(used, limit): return used <= limit",
    )
    assert onnx_offline_calls == [5]
    assert decision_onnx.must_verify is True
    assert decision_onnx.driver_id == "onnx_local"

    # Also verify a cloud driver is never called when cloud_egress_allowed=False
    cloud_called = [0]

    class _ForbiddenCloudDriver(ClassifierDriver):
        @property
        def driver_id(self) -> str:
            return "forbidden_cloud"

        @property
        def capabilities(self) -> DriverCapabilities:
            return DriverCapabilities(is_cloud=True, max_candidates_per_pass=1000)

        async def score_raw(self, request: ClassifierRequest) -> dict[str, float]:
            cloud_called[0] += 1
            raise AssertionError("Cloud driver must never be called when cloud_egress_allowed=False")

        def set_calibration_profile(self, profile: CalibrationProfile | None) -> None:
            self._calibration_profile = profile

        async def health_check(self) -> bool:
            return True

        async def close(self) -> None:
            return None

    engine_cloud_guard = PvqTriageEngine(
        driver=_ForbiddenCloudDriver(),
        workspace_root=tmp_path,
        cloud_egress_allowed=False,
    )
    decision_safe = await engine_cloud_guard.triage(
        old_function_hashes={"a": "1"},
        new_function_hashes={"a": "2"},
        query_text="def f(): return 1",
    )
    assert cloud_called[0] == 0
    assert decision_safe.driver_id == "zero_dep"
    assert decision_safe.must_verify is True
