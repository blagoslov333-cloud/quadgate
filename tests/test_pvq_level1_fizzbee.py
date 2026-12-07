"""Tests for external FizzBee CLI integration, transpiler, prerequisite detection, and fallback."""

from __future__ import annotations

import stat
import sys
from pathlib import Path
from typing import Any

from quadgate.contracts import SolverBackend, VerificationStatus
from quadgate.pvq.solvers import (
    FizzBeeSolverAdapter,
    SyncTier1Runner,
    check_prereqs,
    triad_spec_to_fizz,
)
from quadgate.pvq.triad import TriadAction, TriadSpec


def _make_counter_spec(*, safe: bool = True) -> TriadSpec:
    return TriadSpec(
        spec_id="counter_safe" if safe else "counter_buggy",
        fn_name="step",
        initial_state={"count": 0, "limit": 2},
        constants={"MAX": 2},
        safety_invariants=["count <= limit" if safe else "count <= 1"],
        canary_predicates=["count >= 1"],
        liveness_predicates=["count >= 1"],
        actions=[
            TriadAction(
                name="inc",
                guard="count < limit",
                updates={"count": "count + 1"},
            )
        ],
    )


def _write_fake_fizz_cli(tmp_path: Path, *, mode: str) -> Path:
    """Create a cross-platform mock `fizz` CLI binary returning realistic upstream output."""
    py_script = tmp_path / f"fake_fizz_{mode}.py"
    if mode == "pass":
        body = (
            "import pathlib, sys\n"
            "spec = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')\n"
            "assert 'always assertion Safety_0' in spec\n"
            "print('StateSpace: Valid States: 3')\n"
            "print('PASSED: Model checker completed successfully')\n"
            "sys.exit(0)\n"
        )
    elif mode == "fail_exit0":
        # Upstream fizz exits 0 even when model checker reports FAILED!
        body = (
            "import sys\n"
            "print('States: 4')\n"
            "print('FAILED: Invariant Safety_0 failed at step 2')\n"
            "sys.exit(0)\n"
        )
    else:
        body = "import time, sys\ntime.sleep(2.0)\nsys.exit(0)\n"
    py_script.write_text(body, encoding="utf-8")

    if sys.platform.startswith("win"):
        launcher = tmp_path / "fizz.cmd"
        launcher.write_text(f'@echo off\r\n"{sys.executable}" "{py_script}" %*\r\n', encoding="utf-8")
        return launcher

    launcher = tmp_path / "fizz"
    launcher.write_text(f'#!/usr/bin/env sh\nexec "{sys.executable}" "{py_script}" "$@"\n', encoding="utf-8")
    launcher.chmod(launcher.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP)
    return launcher


def test_triad_spec_to_fizz_generates_valid_starlark_structure() -> None:
    src = triad_spec_to_fizz(_make_counter_spec(safe=True), max_actions=12)
    assert "max_actions: 12" in src
    assert "always assertion Safety_0:" in src
    assert "atomic action Init:" in src
    assert "atomic action inc:" in src
    assert "MAX = 2" in src


def test_fizzbee_adapter_executes_external_cli_pass_and_catches_exit0_failure(
    tmp_path: Path,
) -> None:
    pass_dir = tmp_path / "p_dir"
    fail_dir = tmp_path / "f_dir"
    pass_dir.mkdir()
    fail_dir.mkdir()
    pass_cli = _write_fake_fizz_cli(pass_dir, mode="pass")
    fail_cli = _write_fake_fizz_cli(fail_dir, mode="fail_exit0")

    adapter_ok = FizzBeeSolverAdapter(binary_path=pass_cli)
    res_ok = adapter_ok.check(_make_counter_spec(safe=True), timeout_ms=2000.0)
    assert adapter_ok.used_native_binary is True
    assert adapter_ok.last_backend == SolverBackend.FIZZBEE
    assert res_ok.all_passed is True
    assert res_ok.states_explored == 3

    adapter_fail = FizzBeeSolverAdapter(binary_path=fail_cli)
    res_fail = adapter_fail.check(_make_counter_spec(safe=False), timeout_ms=2000.0)
    assert adapter_fail.used_native_binary is True
    assert adapter_fail.last_backend == SolverBackend.FIZZBEE
    assert res_fail.safety_passed is False
    assert res_fail.all_passed is False
    assert res_fail.failure_reason is not None
    assert "FAILED" in res_fail.failure_reason


def test_fizzbee_check_prereqs_and_env_override_detection(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    fake_dir = tmp_path / "bin"
    fake_dir.mkdir()
    cli = _write_fake_fizz_cli(fake_dir, mode="pass")
    monkeypatch.setenv("QUADGATE_FIZZBEE_BIN", str(cli))

    prereqs = check_prereqs()
    fb = prereqs["fizzbee"]
    assert fb["available"] is True
    assert fb["native_available"] is True
    assert fb["effective_backend"] == "fizzbee"
    assert str(cli) == fb["path"]

    runner = SyncTier1Runner()
    receipt = runner.run(_make_counter_spec(safe=True))
    assert receipt.status == VerificationStatus.PROVISIONAL_PASS
    assert receipt.solver == SolverBackend.FIZZBEE


def test_fizzbee_falls_back_cleanly_to_python_bfs_when_absent(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    monkeypatch.delenv("QUADGATE_FIZZBEE_BIN", raising=False)
    monkeypatch.setattr("shutil.which", lambda _name: None)
    monkeypatch.setattr("pathlib.Path.home", classmethod(lambda cls: tmp_path))

    adapter = FizzBeeSolverAdapter()
    assert adapter.is_native_available() is False
    res = adapter.check(_make_counter_spec(safe=True))
    assert adapter.used_native_binary is False
    assert adapter.last_backend == SolverBackend.PYTHON_BFS
    assert res.all_passed is True
