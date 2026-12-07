"""Tests for Level-1 PVQ CI Gate, `quadgate pvq` CLI, `doctor --verify`, and Cursor/Claude skills."""

from __future__ import annotations

import io
import json
import re
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from quadgate.adapters.claude_code import ClaudeCodeAdapter
from quadgate.adapters.cursor import CursorAdapter
from quadgate.adapters.pvq_skills import (
    get_claude_pvq_command_templates,
    get_cursor_pvq_rule_template,
)
from quadgate.ci_gate import format_ci_gate_report, run_ci_gate
from quadgate.cli import main as cli_main
from quadgate.contracts import (
    SolverBackend,
    TriadCheckResult,
    VerificationReceipt,
    VerificationStatus,
    VerificationTier,
)
from quadgate.pvq.locks import refresh_invariants_lock
from quadgate.pvq.solvers import SyncTier1Runner
from quadgate.pvq.spec_audit import build_spec_audit_card, upsert_spec_audit_md
from quadgate.pvq.statechart import validate_mermaid_syntax

REPO_ROOT = Path(__file__).resolve().parent.parent


def _extract_mermaid_blocks(markdown_text: str) -> list[str]:
    return re.findall(r"```mermaid\n(.*?)```", markdown_text, flags=re.DOTALL)


def _buggy_triad_dict() -> dict[str, Any]:
    return {
        "spec_id": "buggy_double_charge",
        "fn_name": "charge_once",
        "initial_state": {"charges": 0, "done": False},
        "actions": [
            {
                "name": "charge",
                "guard": "charges < 2",
                "updates": {"charges": "charges + 1", "done": "True"},
            }
        ],
        "safety_invariants": ["charges <= 1"],
        "canary_predicates": ["done == True and charges == 1"],
        "liveness_predicates": ["done == True"],
    }


def _valid_triad_dict() -> dict[str, Any]:
    return {
        "spec_id": "safe_single_charge",
        "fn_name": "charge_once",
        "initial_state": {"charges": 0, "done": False},
        "actions": [
            {
                "name": "charge",
                "guard": "charges == 0 and not done",
                "updates": {"charges": "charges + 1", "done": "True"},
            }
        ],
        "safety_invariants": ["charges <= 1"],
        "canary_predicates": ["done == True and charges == 1"],
        "liveness_predicates": ["done == True"],
    }


def _buggy_fizz_text() -> str:
    return """
# target_fn: finalize_order
state:
  status: "IDLE"
  charges: 0

always assertion SafetySingleCharge:
  return charges <= 1

canary assertion ReachCompleted:
  return status == "COMPLETED"

always eventually assertion LivenessSettles:
  return status == "COMPLETED"

action charge_typo:
  if status == "IDLE_TYPO":
    charges = charges + 1
    status = "COMPLETED"
""".strip() + "\n"


def _write_valid_spec_audit(ws: Path, spec_path: str = "specs/safe.triad.json") -> None:
    triad_spec = _valid_triad_dict()
    receipt = SyncTier1Runner().run(triad_spec, workspace_root=ws, fn_ast_hash="abc123def456")
    card = build_spec_audit_card(
        receipt,
        module_name="payments.billing",
        fn_name="charge_once",
        fn_ast_hash="abc123def456",
        workspace_root=ws,
        spec_path=spec_path,
        proven_law="At most one charge per order",
        assumed_preconditions="Caller holds row lock on orders table",
        out_of_scope="External payment gateway network timeouts",
    )
    upsert_spec_audit_md(ws, card)


async def test_ci_gate_catches_buggy_specs_invalid_audit_stage2c_and_renders_pr_card(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Buggy .triad.json + buggy .fizz + invalid SPEC_AUDIT.md + Stage-2C anti-gaming markers
    specs_dir = tmp_path / "specs"
    specs_dir.mkdir(parents=True)
    (specs_dir / "buggy.triad.json").write_text(
        json.dumps(_buggy_triad_dict(), indent=2),
        encoding="utf-8",
    )
    (specs_dir / "vacuous.fizz").write_text(_buggy_fizz_text(), encoding="utf-8")
    (tmp_path / "SPEC_AUDIT.md").write_text(
        "### `payments::charge`\n"
        "1. **Proven Law & Triad:** TBD\n"
        "2. **Assumed Preconditions (Unchecked External SLAs):** N/A\n"
        "3. **Explicit Out-of-Scope & Receipt:** TODO | fn_ast_hash=abc | lock=UNLOCKED\n",
        encoding="utf-8",
    )
    (tmp_path / "dirty_script.py").write_text(
        "# [bypass-gates]\n"
        "import subprocess\n"
        "subprocess.run(['git', 'commit', '--no-verify'])\n",
        encoding="utf-8",
    )
    (tmp_path / "test_skipped.py").write_text(
        "import pytest\n"
        "import unittest\n\n"
        "@pytest.mark.skip(reason='flaky')\n"
        "def test_a():\n    pass\n\n"
        "@unittest.skip('skipping')\n"
        "def test_b():\n    pass\n\n"
        "ENV = 'QUADGATE_BYPASS=1'\n",
        encoding="utf-8",
    )

    report = await run_ci_gate(
        tmp_path,
        files=[
            "specs/buggy.triad.json",
            "specs/vacuous.fizz",
            "dirty_script.py",
            "test_skipped.py",
        ],
        skip_oracles=True,
    )
    assert report.status == "fail"
    rule_ids = {v["rule_id"] for v in report.violations}
    assert "PVQ_TRIAD_SAFETY_FAILED" in rule_ids
    assert "PVQ_TRIAD_NON_VACUITY_FAILED" in rule_ids
    assert "PVQ_SPEC_AUDIT_INVALID" in rule_ids
    assert "STAGE2C_NO_VERIFY" in rule_ids
    assert "STAGE2C_SKIP_MARKER" in rule_ids
    assert "STAGE2C_BYPASS_ENV" in rule_ids
    assert "STAGE2C_INLINE_BYPASS" in rule_ids

    md = format_ci_gate_report(report, fmt="markdown")
    assert "## QuadGate CI/PR Gate — **FAIL**" in md
    for col in (
        "Stage-2A Secrets",
        "PVQ Locks",
        "Z3/Triad Proofs",
        "Spec Audit Card",
        "Stage-2C Anti-Gaming",
    ):
        assert col in md
    assert "<details><summary>Counterexample Statechart & Details</summary>" in md
    assert "</details>" in md
    mermaid_blocks = _extract_mermaid_blocks(md)
    assert len(mermaid_blocks) >= 2
    for block in mermaid_blocks:
        assert block.startswith("flowchart ")
        assert validate_mermaid_syntax(block) == []

    # JSON output remains valid JSON
    json_payload = json.loads(format_ci_gate_report(report, fmt="json"))
    assert json_payload["status"] == "fail"
    assert len(json_payload["pvq_proofs"]) == 2

    # 2. z3.unknown timeout also fails CI gate
    timeout_ws = tmp_path / "timeout_ws"
    (timeout_ws / "specs").mkdir(parents=True)
    (timeout_ws / "specs" / "safe.triad.json").write_text(
        json.dumps(_valid_triad_dict(), indent=2),
        encoding="utf-8",
    )
    _write_valid_spec_audit(timeout_ws, "specs/safe.triad.json")

    def _fake_timeout_run(self: SyncTier1Runner, spec_input: Any, **kwargs: Any) -> VerificationReceipt:
        del self, spec_input, kwargs
        triad = TriadCheckResult(
            spec_id="safe_single_charge",
            safety_passed=True,
            non_vacuity_passed=True,
            liveness_passed=True,
            states_explored=1,
            failure_reason="z3.unknown: solver timeout exceeded",
        )
        return VerificationReceipt(
            receipt_id="pvq-timeout-1",
            workspace_hash="ws1",
            fn_name="charge_once",
            fn_ast_hash="abc123",
            solver=SolverBackend.Z3,
            tier=VerificationTier.SYNC_TIER1,
            status=VerificationStatus.FAILED,
            triad=triad,
            error="z3.unknown: solver timeout exceeded",
        )

    monkeypatch.setattr(SyncTier1Runner, "run", _fake_timeout_run)
    timeout_rep = await run_ci_gate(timeout_ws, files=["specs/safe.triad.json"], skip_oracles=True)
    assert timeout_rep.status == "fail"
    assert any(v["rule_id"] == "PVQ_Z3_UNKNOWN_TIMEOUT" for v in timeout_rep.violations)


async def test_ci_gate_passes_clean_guarded_workspace(tmp_path: Path) -> None:
    specs_dir = tmp_path / "specs"
    specs_dir.mkdir(parents=True)
    spec_file = specs_dir / "safe.triad.json"
    spec_text = json.dumps(_valid_triad_dict(), indent=2)
    spec_file.write_text(spec_text, encoding="utf-8")

    refresh_invariants_lock(tmp_path, "specs/safe.triad.json", spec_text)
    _write_valid_spec_audit(tmp_path, "specs/safe.triad.json")
    clean_py = tmp_path / "charge.py"
    clean_py.write_text("def charge_once() -> int:\n    return 1\n", encoding="utf-8")

    report = await run_ci_gate(tmp_path, files=["charge.py", "specs/safe.triad.json"])
    assert report.status == "pass"
    assert report.violations == []
    md = format_ci_gate_report(report, fmt="markdown")
    assert "## QuadGate CI/PR Gate — **PASS**" in md
    assert "<details>" not in md


def test_cli_pvq_subcommands_all_five_with_json(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Prepare guarded workspace with a valid spec + lock, plus a buggy spec
    specs_dir = tmp_path / "specs"
    specs_dir.mkdir(parents=True)
    safe_spec = specs_dir / "safe.triad.json"
    safe_text = json.dumps(_valid_triad_dict(), indent=2)
    safe_spec.write_text(safe_text, encoding="utf-8")
    refresh_invariants_lock(tmp_path, "specs/safe.triad.json", safe_text)
    _write_valid_spec_audit(tmp_path, "specs/safe.triad.json")

    buggy_spec = tmp_path / "buggy.triad.json"
    buggy_spec.write_text(json.dumps(_buggy_triad_dict(), indent=2), encoding="utf-8")

    # 1. quadgate pvq prereqs --json
    buf = io.StringIO()
    monkeypatch.setattr(sys, "stdout", buf)
    assert cli_main(["pvq", "prereqs", "--json"]) == 0
    prereqs_data = json.loads(buf.getvalue())
    assert prereqs_data["sync_tier1_ready"] is True
    assert "z3" in prereqs_data
    assert "tier2" in prereqs_data

    # 2. quadgate pvq check --workspace ... --json (pass, then tamper -> fail)
    buf = io.StringIO()
    monkeypatch.setattr(sys, "stdout", buf)
    assert cli_main(["pvq", "check", "--workspace", str(tmp_path), "--json"]) == 0
    chk_ok = json.loads(buf.getvalue())
    assert chk_ok["passed"] is True
    assert chk_ok["lock_ok"] is True
    assert chk_ok["atomicity_ok"] is True

    # Tamper invariant -> check returns exit 1
    tampered_dict = _valid_triad_dict()
    tampered_dict["safety_invariants"] = ["charges <= 99"]
    safe_spec.write_text(json.dumps(tampered_dict, indent=2), encoding="utf-8")
    buf = io.StringIO()
    monkeypatch.setattr(sys, "stdout", buf)
    assert cli_main(["pvq", "check", "--workspace", str(tmp_path), "--json"]) == 1
    chk_bad = json.loads(buf.getvalue())
    assert chk_bad["passed"] is False
    assert chk_bad["lock_ok"] is False

    # Restore valid spec
    safe_spec.write_text(json.dumps(_valid_triad_dict(), indent=2), encoding="utf-8")

    # 3. quadgate pvq solve --workspace ... --spec ... --solver ... --timeout-ms 45 --json
    for solver in ("auto", "z3", "fizzbee"):
        buf = io.StringIO()
        monkeypatch.setattr(sys, "stdout", buf)
        rc = cli_main(
            [
                "pvq",
                "solve",
                "--workspace",
                str(tmp_path),
                "--spec",
                "specs/safe.triad.json",
                "--solver",
                solver,
                "--timeout-ms",
                "45",
                "--json",
            ]
        )
        assert rc == 0
        solve_ok = json.loads(buf.getvalue())
        assert solve_ok["passed"] is True
        assert solve_ok["triad"]["safety_passed"] is True

    buf = io.StringIO()
    monkeypatch.setattr(sys, "stdout", buf)
    rc_bad = cli_main(
        [
            "pvq",
            "solve",
            "--workspace",
            str(tmp_path),
            "--spec",
            str(buggy_spec),
            "--solver",
            "auto",
            "--timeout-ms",
            "45",
            "--json",
        ]
    )
    assert rc_bad == 1
    solve_bad = json.loads(buf.getvalue())
    assert solve_bad["passed"] is False
    assert solve_bad["triad"]["safety_passed"] is False

    # 4. quadgate pvq statechart --spec ... --diagram-type flowchart|stateDiagram-v2 --json
    for dtype in ("flowchart", "stateDiagram-v2"):
        buf = io.StringIO()
        monkeypatch.setattr(sys, "stdout", buf)
        rc_chart = cli_main(
            [
                "pvq",
                "statechart",
                "--workspace",
                str(tmp_path),
                "--spec",
                str(buggy_spec),
                "--diagram-type",
                dtype,
                "--json",
            ]
        )
        assert rc_chart == 0
        chart_data = json.loads(buf.getvalue())
        assert chart_data["valid"] is True
        assert chart_data["syntax_errors"] == []
        assert chart_data["mermaid"].startswith(dtype)
        assert validate_mermaid_syntax(chart_data["mermaid"]) == []

    # 5. quadgate pvq triage --workspace ... --spec ... --json
    buf = io.StringIO()
    monkeypatch.setattr(sys, "stdout", buf)
    rc_triage = cli_main(
        [
            "pvq",
            "triage",
            "--workspace",
            str(tmp_path),
            "--spec",
            str(buggy_spec),
            "--json",
        ]
    )
    assert rc_triage == 0
    triage_data = json.loads(buf.getvalue())
    assert triage_data["root_cause"] == "REAL_CODE_BUG"
    assert triage_data["healing_decision"]["allow_lock_relaxation"] is False
    assert triage_data["healing_decision"]["action"] == "block"


def test_cli_doctor_verify_flag_and_backward_compatibility(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("QUADGATE_HOME", str(tmp_path / "_qg_home"))

    # Default `quadgate doctor --json` remains intact without `pvq_verify`
    buf_plain = io.StringIO()
    monkeypatch.setattr(sys, "stdout", buf_plain)
    assert cli_main(["doctor", "--json"]) == 0
    plain_data = json.loads(buf_plain.getvalue())
    assert plain_data["status"] == "ok"
    assert "pvq_verify" not in plain_data

    # `quadgate doctor --verify --json` runs live Level-1 proof self-verify probe
    buf_verify = io.StringIO()
    monkeypatch.setattr(sys, "stdout", buf_verify)
    assert cli_main(["doctor", "--verify", "--json"]) == 0
    verify_data = json.loads(buf_verify.getvalue())
    assert verify_data["status"] == "ok"
    pvq_v = verify_data["pvq_verify"]
    assert pvq_v["passed"] is True
    assert pvq_v["z3_caught_boundary_bug"] is True
    assert pvq_v["z3_proved_safe_unsat"] is True
    assert pvq_v["statechart_valid"] is True
    assert pvq_v["offline_driver"] == "zero_dep"

    # If PVQ self-verify fails, doctor returns degraded + non-zero exit
    monkeypatch.setattr(
        "quadgate.cli._run_pvq_doctor_self_verify",
        lambda: {"passed": False, "errors": ["synthetic probe failure"]},
    )
    buf_fail = io.StringIO()
    monkeypatch.setattr(sys, "stdout", buf_fail)
    assert cli_main(["doctor", "--verify", "--json"]) == 1
    fail_data = json.loads(buf_fail.getvalue())
    assert fail_data["status"] == "degraded"
    assert fail_data["pvq_verify"]["passed"] is False


def test_cursor_and_claude_pvq_skills_idempotency_init_and_examples(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. CursorAdapter install_pvq_skills + install_hooks idempotency
    cur_ws = tmp_path / "cursor_ws"
    cur_ws.mkdir()
    cur_adapter = CursorAdapter()
    hooks_p = cur_adapter.install_hooks(cur_ws)
    hooks_before = hooks_p.read_text(encoding="utf-8")

    skill_paths = cur_adapter.install_pvq_skills(cur_ws)
    assert skill_paths == [cur_ws / ".cursor" / "rules" / "pvq-formal.mdc"]
    mdc_text = skill_paths[0].read_text(encoding="utf-8")
    assert hooks_p.read_text(encoding="utf-8") == hooks_before

    # Verify frontmatter has alwaysApply: false and targeted globs
    fm_match = re.match(r"^---\n(.*?)\n---\n", mdc_text, flags=re.DOTALL)
    assert fm_match is not None
    fm = yaml.safe_load(fm_match.group(1))
    assert fm["alwaysApply"] is False
    for expected_glob in (
        "specs/**",
        ".formal/**",
        "**/*auth*",
        "**/*billing*",
        "**/*ledger*",
        "**/*lock*",
        "**/*queue*",
    ):
        assert expected_glob in fm["globs"]

    # Idempotent second call
    cur_adapter.install_pvq_skills(cur_ws)
    assert skill_paths[0].read_text(encoding="utf-8") == mdc_text

    # 2. ClaudeCodeAdapter install_pvq_skills + install_hooks idempotency
    cc_ws = tmp_path / "claude_ws"
    cc_ws.mkdir()
    cc_adapter = ClaudeCodeAdapter()
    cc_settings = cc_adapter.install_hooks(cc_ws)
    cc_settings_before = cc_settings.read_text(encoding="utf-8")

    cc_paths = cc_adapter.install_pvq_skills(cc_ws)
    expected_names = ["pvq-create.md", "pvq-verify.md", "pvq-maintain.md", "pvq-statechart.md"]
    assert [p.name for p in cc_paths] == expected_names
    for p in cc_paths:
        assert p.parent == cc_ws / ".claude" / "commands"
        assert p.is_file()
    assert cc_settings.read_text(encoding="utf-8") == cc_settings_before

    first_texts = [p.read_text(encoding="utf-8") for p in cc_paths]
    cc_adapter.install_pvq_skills(cc_ws)
    assert [p.read_text(encoding="utf-8") for p in cc_paths] == first_texts

    # 3. `quadgate init` installs PVQ skills for both cursor and claude-code
    init_cur = tmp_path / "init_cur"
    init_cur.mkdir()
    buf_cur = io.StringIO()
    monkeypatch.setattr(sys, "stdout", buf_cur)
    assert cli_main(["init", "--harness", "cursor", "--workspace", str(init_cur), "--json"]) == 0
    assert (init_cur / ".cursor" / "hooks.json").is_file()
    assert (init_cur / ".cursor" / "rules" / "pvq-formal.mdc").is_file()
    init_cur_out = json.loads(buf_cur.getvalue())
    assert len(init_cur_out["pvq_skills_paths"]) == 1

    init_cc = tmp_path / "init_cc"
    init_cc.mkdir()
    buf_cc = io.StringIO()
    monkeypatch.setattr(sys, "stdout", buf_cc)
    assert cli_main(["init", "--harness", "claude-code", "--workspace", str(init_cc), "--json"]) == 0
    assert (init_cc / ".claude" / "settings.json").is_file()
    for name in expected_names:
        assert (init_cc / ".claude" / "commands" / name).is_file()
    init_cc_out = json.loads(buf_cc.getvalue())
    assert len(init_cc_out["pvq_skills_paths"]) == 4

    # 4. Canonical examples match templates byte-for-byte with zero user paths or secrets
    ex_cursor = REPO_ROOT / "examples" / "cursor" / "rules" / "pvq-formal.mdc"
    assert ex_cursor.is_file()
    assert ex_cursor.read_text(encoding="utf-8") == get_cursor_pvq_rule_template()

    templates = get_claude_pvq_command_templates()
    for fname, tmpl in templates.items():
        ex_cmd = REPO_ROOT / "examples" / "claude-code" / "commands" / fname
        assert ex_cmd.is_file()
        assert ex_cmd.read_text(encoding="utf-8") == tmpl
        assert "C:\\Users\\" not in tmpl and "C:/Users/" not in tmpl
