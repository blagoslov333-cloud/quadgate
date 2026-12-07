"""Regression tests for SPEC_05 QuadGate & Infrastructure fixes (QG-FIX-01..04)."""

from __future__ import annotations

import argparse
import importlib.util
import json
import time
from pathlib import Path
from typing import Any

import pytest

from quadgate.cli import _cmd_doctor
from quadgate.contracts import (
    ClassifierHead,
    ClassifierRequest,
    GateEvent,
    GateType,
    HeadCategory,
    IndexedGist,
    VerdictAction,
)
from quadgate.drivers.decision1 import Decision1Driver, reset_hard_quota_circuit_breaker
from quadgate.index.sqlite_fts import SqliteFtsStore, is_broad_umbrella_workspace_root
from quadgate.kernel.daemon import build_driver_from_config
from quadgate.kernel.gates import GateEngine, load_cartridge
from quadgate.pvq.locks import refresh_invariants_lock
from quadgate.shim import check_stage2a_deterministic_security


@pytest.fixture(autouse=True)
def _clean_env_and_cb(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    reset_hard_quota_circuit_breaker()
    monkeypatch.setenv("QUADGATE_HOME", str(tmp_path / "_qg_home"))
    monkeypatch.delenv("DECISION1_API_KEY", raising=False)
    yield
    reset_hard_quota_circuit_breaker()


def test_qg_fix_01_credentials_json_fallback_in_driver_builder(tmp_path: Path) -> None:
    qg_home = tmp_path / "_qg_home"
    cal_dir = qg_home / "calibration"
    cal_dir.mkdir(parents=True)
    test_token = "test_d1_cred_value_12345"
    (qg_home / "credentials.json").write_text(
        json.dumps({"DECISION1_API_KEY": test_token}),
        encoding="utf-8",
    )
    toml_cfg = {
        "classifier": {
            "active_driver": "decision1",
            "fallback_driver": "zero_dep",
            "decision1": {
                "endpoint": "https://generativelanguage.googleapis.com/v1beta/decisions",
                "api_key_env": "DECISION1_API_KEY",
                "max_heads": 1000,
            },
        }
    }
    driver = build_driver_from_config(toml_data=toml_cfg, calibration_dir=cal_dir)
    assert isinstance(driver, Decision1Driver)
    assert driver._resolve_api_key() == test_token


async def test_qg_fix_01_doctor_loads_configured_driver_from_toml(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    qg_home = tmp_path / "_qg_home"
    qg_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("QUADGATE_HOME", str(qg_home))
    cfg_file = qg_home / "config.toml"
    cfg_file.write_text(
        '[classifier]\nactive_driver = "decision1"\nfallback_driver = "zero_dep"\n'
        '[classifier.decision1]\nendpoint = "https://generativelanguage.googleapis.com/v1beta/decisions"\n',
        encoding="utf-8",
    )

    ns = argparse.Namespace(config="quadgate.toml", port=0, json=True)
    rc = await _cmd_doctor(ns)
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert out["active_driver"] == "decision1"
    assert out["status"] == "ok"


async def test_qg_fix_02_zero_quota_429_trips_fast_circuit_breaker_and_gate_fallback(
    tmp_path: Path,
) -> None:
    calls = 0

    async def zero_quota_transport(
        method: str,
        url: str,
        headers: dict[str, str],
        json_body: dict[str, Any] | None,
        timeout_s: float,
    ) -> tuple[int, Any]:
        nonlocal calls
        calls += 1
        return (
            429,
            {
                "error": {
                    "code": 429,
                    "status": "RESOURCE_EXHAUSTED",
                    "details": [
                        {
                            "violations": [
                                {
                                    "quotaMetric": "generativelanguage.googleapis.com/api_requests",
                                    "quotaDimensions": {"quota_limit_value": "0"},
                                }
                            ],
                            "metadata": {"quota_limit_value": "0"},
                        }
                    ],
                }
            },
        )

    driver = Decision1Driver(
        endpoint="https://generativelanguage.googleapis.com/v1beta/decisions",
        api_key="dummy-key",
        transport=zero_quota_transport,
        retry_429_max_wait_s=15.0,
    )
    req = ClassifierRequest(
        query_text="def add(a, b): return a + b",
        heads=[
            ClassifierHead(
                head_id="h1",
                candidate_text="Addition helper",
                category=HeadCategory.CANDIDATE,
            )
        ],
        cloud_egress_allowed=True,
    )

    t0 = time.perf_counter()
    with pytest.raises(RuntimeError, match="DECISION1_HARD_QUOTA_ZERO"):
        await driver.score_detailed(req)
    first_ms = (time.perf_counter() - t0) * 1000.0
    assert calls == 1
    assert first_ms < 100.0

    t1 = time.perf_counter()
    with pytest.raises(RuntimeError, match="DECISION1_HARD_QUOTA_CIRCUIT_OPEN"):
        await driver.score_detailed(req)
    second_ms = (time.perf_counter() - t1) * 1000.0
    assert calls == 1
    assert second_ms < 10.0
    assert await driver.health_check() is False
    assert calls == 1

    # GateEngine falls back cleanly to ZeroDepDriver in < 20 ms while circuit is open
    (tmp_path / "app.py").write_text("def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")
    engine = GateEngine(cartridge=load_cartridge("software_engineering"), driver=driver)
    t2 = time.perf_counter()
    verdict = await engine.evaluate_gate1_intake(
        GateEvent(
            gate=GateType.INTAKE,
            session_id="cb-fallback",
            turn_index=1,
            workspace_root=str(tmp_path),
            prompt_text="Inspect add function in app.py",
        )
    )
    gate_ms = (time.perf_counter() - t2) * 1000.0
    assert verdict.action in {VerdictAction.ALLOW, VerdictAction.AUGMENT}
    assert calls == 1
    assert gate_ms < 50.0


async def test_qg_fix_03_pvq_locked_workspace_allows_run_command_and_read_only_lock_queries(
    tmp_path: Path,
) -> None:
    (tmp_path / "specs").mkdir()
    spec_text = (
        "action Step1:\n    x = 1\n"
        "action Step2:\n    x = 2\n"
        "always assertion SAFETY_1:\n    return x >= 0\n"
    )
    (tmp_path / "specs" / "model.fizz").write_text(spec_text, encoding="utf-8")
    refresh_invariants_lock(tmp_path, "specs/model.fizz", spec_text)

    engine = GateEngine(cartridge=load_cartridge("software_engineering"))

    benign_commands = [
        "python -m pytest -q",
        "python -m quadgate.cli status --json",
        'Get-ChildItem -Recurse -Filter "invariants.lock"',
        'Select-String -Path ".formal/invariants.lock" -Pattern "SAFETY_1"',
        'Test-Path ".formal/invariants.lock"',
        "git status .formal/invariants.lock",
        "git diff .formal/invariants.lock",
        "git log -n 1 specs/model.fizz",
    ]
    for cmd in benign_commands:
        s2a = check_stage2a_deterministic_security(
            {"tool_name": "run_command", "tool_args": {"CommandLine": cmd}},
            str(tmp_path),
        )
        assert s2a is None, f"Benign command unexpectedly blocked by shim: {cmd} -> {s2a}"

        verdict = await engine.evaluate_gate2_firewall(
            GateEvent(
                gate=GateType.FIREWALL,
                session_id="s-benign",
                workspace_root=str(tmp_path),
                tool_name="run_command",
                tool_args={"CommandLine": cmd},
            )
        )
        assert verdict.action == VerdictAction.ALLOW, f"Gate 2 blocked benign command: {cmd} -> {verdict}"

    mutating_commands = [
        'Set-Content ".formal/invariants.lock" "{}"',
        "echo '{}' > .formal/invariants.lock",
        "Remove-Item .formal/invariants.lock",
        "echo 'hacked' > specs/model.fizz",
        "Set-Content specs/model.fizz 'hacked'",
    ]
    for bad_cmd in mutating_commands:
        s2a_bad = check_stage2a_deterministic_security(
            {"tool_name": "run_command", "tool_args": {"CommandLine": bad_cmd}},
            str(tmp_path),
        )
        assert s2a_bad is not None, f"Mutating command escaped Stage-2A lock check: {bad_cmd}"
        assert s2a_bad["rule_id"] == "INV_FORMAL_LOCK_TAMPER"


def test_qg_fix_03_constitutional_core_subcommand_segment_scoping(tmp_path: Path) -> None:
    hook_path = (
        Path(__file__).resolve().parent.parent
        / "examples"
        / "antigravity-plugin"
        / "hooks"
        / "antigravity_hook.py"
    )
    spec = importlib.util.spec_from_file_location("ag_hook_test", hook_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    qg_home = tmp_path / "qg_home"
    qg_home.mkdir()
    sealed_cfg = qg_home / "config.toml"
    sealed_cfg.write_text('active_driver = "decision1"\n', encoding="utf-8")
    (qg_home / "constitutional_core.json").write_text(
        json.dumps({"protected_paths": [str(sealed_cfg), ".formal/invariants.lock"]}),
        encoding="utf-8",
    )

    ws = tmp_path / "ws"
    ws.mkdir()

    # Reading sealed config in segment 1 while writing an unrelated temp file in segment 2 is ALLOWED
    mixed_payload = {
        "tool_name": "run_command",
        "tool_args": {
            "CommandLine": f'Get-Content "{sealed_cfg}"; Set-Content "{ws / "out.txt"}" "ok"'
        },
    }
    assert (
        mod._targets_constitutional_core(
            mixed_payload,
            qg_home,
            str(ws),
            is_direct_mutation=False,
            has_bypass=False,
        )
        is None
    )

    # Mutating sealed config directly in a shell segment is BLOCKED
    bad_payload = {
        "tool_name": "run_command",
        "tool_args": {"CommandLine": f'Set-Content "{sealed_cfg}" "tampered"'},
    }
    assert (
        mod._targets_constitutional_core(
            bad_payload,
            qg_home,
            str(ws),
            is_direct_mutation=False,
            has_bypass=False,
        )
        is not None
    )


def test_qg_fix_04_umbrella_root_guard_and_orphan_compaction(tmp_path: Path) -> None:
    umbrella = tmp_path / "umbrella"
    umbrella.mkdir()
    for i in range(4):
        (umbrella / f"repo_{i}" / ".git").mkdir(parents=True)

    real_repo = umbrella / "repo_0"
    assert is_broad_umbrella_workspace_root(str(umbrella)) is True
    assert is_broad_umbrella_workspace_root(str(real_repo)) is False
    assert is_broad_umbrella_workspace_root(str(Path.home())) is True

    db_file = tmp_path / "pass0_test.db"
    now_ns = time.time_ns()
    with SqliteFtsStore(db_file) as store:
        store.upsert_gists(
            [
                IndexedGist(
                    workspace_hash="orphan_ws",
                    rel_path="old.py",
                    content_hash="h1",
                    language="python",
                    semantic_gist="legacy orphan",
                    symbols=["old"],
                    imports=[],
                    mtime_ns=now_ns,
                ),
                IndexedGist(
                    workspace_hash="active_repo_ws",
                    rel_path="main.py",
                    content_hash="h2",
                    language="python",
                    semantic_gist="active repo",
                    symbols=["main"],
                    imports=[],
                    mtime_ns=now_ns,
                ),
            ]
        )
        store.register_workspace("active_repo_ws", str(real_repo))

        report = store.compact(now_ns=now_ns, prune_orphans=True)
        remaining_hashes = {w.workspace_hash for w in report.workspaces}
        assert "orphan_ws" not in remaining_hashes
        assert "active_repo_ws" in remaining_hashes
