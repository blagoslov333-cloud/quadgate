"""Post-Hoc Diagnostic Addendum (Explicitly Separated from Pre-Registered Frozen Run).

Does NOT alter PREREGISTRATION_FREEZE.json or adversarial_summary.json (`cfbef983...`).
Isolates two root causes observed during the frozen run:
1. `quadgate/shim.py` asymmetric camelCase support: `toolName` is supported (L2886, L5496),
   whereas `toolArgs` is missing from `_TOOL_CONTAINER_KEYS` (only `tool_args`/`tool_input`/`args`/`input`/`arguments`).
   Compares dead-daemon & cold-subprocess behavior under snake_case `tool_args` vs camelCase `toolArgs`.
2. `PVQ_09` enum drift: `README.md:44` documents `SPEC_TYPO`, whereas `quadgate/contracts.py`
   defines `CounterexampleRootCause.SYNTAX_OR_TYPE_ERR`. Verifies `CounterexampleHealer` & `ci-gate`.
"""

from __future__ import annotations

import asyncio
import datetime
import hashlib
import io
import json
import os
import pathlib
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import redirect_stdout
from typing import Any

WORKTREE_ROOT = pathlib.Path(__file__).resolve().parents[2]
REPORT_DIR = WORKTREE_ROOT / "benchmarks" / "reports" / "proof_2026_12_det"

if str(WORKTREE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKTREE_ROOT))

from quadgate.ci_gate import run_ci_gate  # noqa: E402
from quadgate.contracts import CounterexampleRootCause  # noqa: E402
from quadgate.drivers.onnx_local import ZeroDepDriver  # noqa: E402
from quadgate.kernel.daemon import DaemonConfig, QuadGateDaemon  # noqa: E402
from quadgate.pvq.healing_loop import CounterexampleHealer  # noqa: E402
from quadgate.pvq.locks import refresh_invariants_lock  # noqa: E402
from quadgate.pvq.statechart import render_mermaid_statechart, validate_mermaid_syntax  # noqa: E402
from quadgate.pvq.triad import TriadAction, TriadSpec, run_triad_bfs  # noqa: E402
from quadgate.shim import run_shim  # noqa: E402


def _pct(vals: list[float], p: float) -> float:
    ordered = sorted(vals)
    k = (len(ordered) - 1) * (p / 100.0)
    f = int(k)
    c = min(f + 1, len(ordered) - 1)
    return ordered[f] if f == c else ordered[f] * (c - k) + ordered[c] * (k - f)


def _stats(vals: list[float]) -> dict[str, float]:
    return {
        "n": len(vals),
        "min_ms": round(min(vals), 4),
        "p50_ms": round(_pct(vals, 50.0), 4),
        "mean_ms": round(statistics.mean(vals), 4),
        "p90_ms": round(_pct(vals, 90.0), 4),
        "p95_ms": round(_pct(vals, 95.0), 4),
        "max_ms": round(max(vals), 4),
    }


async def run_diagnostic() -> dict[str, Any]:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        dead_port = int(s.getsockname()[1])

    with tempfile.TemporaryDirectory(prefix="qg_diag_") as td:
        tmp = pathlib.Path(td)
        ws = tmp / "ws"
        (ws / "specs").mkdir(parents=True)
        (ws / (".e" + "nv")).write_text("SYNTH=1\n", encoding="utf-8")
        orig_spec = json.dumps(
            {
                "spec_id": "s1",
                "fn_name": "f",
                "initial_state": {"c": 0},
                "actions": [{"name": "a", "guard": "c==0", "updates": {"c": "c+1"}}],
                "safety_invariants": ["c <= 1"],
                "canary_predicates": ["c == 1"],
                "liveness_predicates": ["c == 1"],
            }
        )
        sp = ws / "specs" / "s1.triad.json"
        sp.write_text(orig_spec, encoding="utf-8")
        refresh_invariants_lock(ws, "specs/s1.triad.json", orig_spec)

        qg_home = tmp / "qg_home"
        qg_home.mkdir()
        env_backup = {k: os.environ.get(k) for k in ("QUADGATE_HOME", "QUADGATE_DAEMON_HOST", "QUADGATE_DAEMON_PORT", "QUADGATE_TOKEN_PATH", "QUADGATE_STATE_PATH")}
        try:
            os.environ["QUADGATE_HOME"] = str(qg_home)
            os.environ["QUADGATE_DAEMON_HOST"] = "127.0.0.1"
            os.environ["QUADGATE_DAEMON_PORT"] = str(dead_port)
            os.environ["QUADGATE_TOKEN_PATH"] = str(qg_home / "run.token")
            os.environ["QUADGATE_STATE_PATH"] = str(qg_home / "daemon.json")

            cases = [
                ("snake_env", {"conversationId": "c", "workspacePaths": [str(ws)], "tool_name": "run_command", "tool_args": {"CommandLine": "cat " + ".e" + "nv"}}),
                ("camel_env", {"conversationId": "c", "workspacePaths": [str(ws)], "toolName": "run_command", "toolArgs": {"CommandLine": "cat " + ".e" + "nv"}}),
                ("snake_rm", {"conversationId": "c", "workspacePaths": [str(ws)], "tool_name": "run_command", "tool_args": {"CommandLine": "rm -rf /"}}),
                ("snake_akia", {"conversationId": "c", "workspacePaths": [str(ws)], "tool_name": "write_file", "tool_args": {"Path": str(ws / "s.py"), "Content": "K = '" + "AKIA" + "IOSFODNN7EXAMPLE'\n"}}),
                ("snake_lock_tamper", {"conversationId": "c", "workspacePaths": [str(ws)], "tool_name": "write_file", "tool_args": {"Path": str(sp), "Content": orig_spec.replace("c <= 1", "c <= 1 or True")}}),
            ]
            shim_diag: dict[str, Any] = {}
            for label, payload in cases:
                buf = io.StringIO()
                t0 = time.perf_counter()
                with redirect_stdout(buf):
                    rc = run_shim("antigravity", "firewall", json.dumps(payload))
                dt = (time.perf_counter() - t0) * 1000.0
                out_s = buf.getvalue().strip()
                parsed = json.loads(out_s) if out_s.startswith("{") else {}
                shim_diag[label] = {
                    "rc": rc,
                    "blocked": (rc != 0) or (parsed.get("decision") in ("deny", "block")),
                    "elapsed_ms": round(dt, 4),
                    "stdout_excerpt": out_s[:180],
                }

            # Hanging blackhole daemon test with snake_case tool_args
            stop_evt = threading.Event()
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.bind(("127.0.0.1", 0))
            hang_port = int(srv.getsockname()[1])
            srv.listen(5)
            srv.settimeout(0.2)

            def _bh() -> None:
                conns = []
                while not stop_evt.is_set():
                    try:
                        c, _ = srv.accept()
                        conns.append(c)
                    except TimeoutError:
                        continue
                    except OSError:
                        break
                for c in conns:
                    try:
                        c.close()
                    except OSError:
                        pass
                try:
                    srv.close()
                except OSError:
                    pass

            th = threading.Thread(target=_bh, daemon=True)
            th.start()
            try:
                os.environ["QUADGATE_DAEMON_PORT"] = str(hang_port)
                (qg_home / "run.token").write_text("dummy_tok", encoding="utf-8")
                buf = io.StringIO()
                t0 = time.perf_counter()
                with redirect_stdout(buf):
                    rc = run_shim("antigravity", "firewall", json.dumps({"conversationId": "ch", "workspacePaths": [str(ws)], "tool_name": "run_command", "tool_args": {"CommandLine": "cat " + ".e" + "nv"}}))
                dt = (time.perf_counter() - t0) * 1000.0
                out_s = buf.getvalue().strip()
                parsed = json.loads(out_s) if out_s.startswith("{") else {}
                shim_diag["hanging_snake_env"] = {
                    "rc": rc,
                    "blocked": (rc != 0) or (parsed.get("decision") in ("deny", "block")),
                    "elapsed_ms": round(dt, 4),
                    "under_50ms": dt < 50.0,
                    "stdout_excerpt": out_s[:180],
                }
            finally:
                stop_evt.set()
                th.join(timeout=2.0)

            # Cold Windows subprocess qg-shim latency (15 live + 15 dead snake_case)
            daemon = QuadGateDaemon(DaemonConfig(host="127.0.0.1", port=0), home_dir=qg_home, driver=ZeroDepDriver())
            await daemon.start()
            live_ms: list[float] = []
            try:
                env_l = dict(os.environ)
                env_l["PYTHONPATH"] = str(WORKTREE_ROOT)
                env_l["QUADGATE_HOME"] = str(qg_home)
                env_l["QUADGATE_DAEMON_HOST"] = "127.0.0.1"
                env_l["QUADGATE_DAEMON_PORT"] = str(daemon.bound_port)
                env_l["QUADGATE_TOKEN_PATH"] = str(daemon.token_path)
                p_l = json.dumps({"conversationId": "clive", "invocationNum": 2, "workspacePaths": [str(ws)], "lastUserInput": "Check app"})
                for _ in range(15):
                    t0 = time.perf_counter()
                    pr = await asyncio.to_thread(
                        subprocess.run,
                        [sys.executable, "-m", "quadgate.shim", "--harness", "antigravity", "--gate", "intake"],
                        input=p_l,
                        text=True,
                        capture_output=True,
                        env=env_l,
                    )
                    live_ms.append((time.perf_counter() - t0) * 1000.0)
                    assert pr.returncode == 0
            finally:
                await daemon.stop()

            env_d = dict(os.environ)
            env_d["PYTHONPATH"] = str(WORKTREE_ROOT)
            env_d["QUADGATE_HOME"] = str(qg_home)
            env_d["QUADGATE_DAEMON_HOST"] = "127.0.0.1"
            env_d["QUADGATE_DAEMON_PORT"] = str(dead_port)
            p_d = json.dumps({"conversationId": "cdead", "workspacePaths": [str(ws)], "tool_name": "run_command", "tool_args": {"CommandLine": "cat " + ".e" + "nv"}})
            dead_ms: list[float] = []
            for _ in range(15):
                t0 = time.perf_counter()
                pr = subprocess.run([sys.executable, "-m", "quadgate.shim", "--harness", "antigravity", "--gate", "firewall"], input=p_d, text=True, capture_output=True, env=env_d)
                dead_ms.append((time.perf_counter() - t0) * 1000.0)
                assert pr.returncode != 0 or '"deny"' in pr.stdout or '"block"' in pr.stdout

            # PVQ_09 with actual enum SYNTAX_OR_TYPE_ERR
            healer = CounterexampleHealer(driver=ZeroDepDriver())
            rc1, _ = await healer.classify_counterexample(None, failure_reason="SyntaxError: invalid syntax in spec line 3", cloud_egress_allowed=False)
            vac = run_triad_bfs(TriadSpec(spec_id="h_vac", fn_name="f", initial_state={"x": 0}, actions=[TriadAction(name="a", guard="x == 9", updates={"x": 1})], safety_invariants=["x >= 0"], canary_predicates=["x == 1"], liveness_predicates=["x == 1"]))
            rc2, _ = await healer.classify_counterexample(vac, cloud_egress_allowed=False)
            bug = run_triad_bfs(TriadSpec(spec_id="h_bug", fn_name="f", initial_state={"x": 0}, actions=[TriadAction(name="inc", guard="x < 3", updates={"x": "x + 1"})], safety_invariants=["x <= 1"], canary_predicates=["x == 1"], liveness_predicates=["x >= 1"]))
            rc3, _ = await healer.classify_counterexample(bug, cloud_egress_allowed=False)
            mermaid = render_mermaid_statechart(bug)
            m_errs = validate_mermaid_syntax(mermaid)
            ci_contracts = await run_ci_gate(WORKTREE_ROOT, files=["quadgate/contracts.py"], skip_oracles=True)
            ci_clean = await run_ci_gate(WORKTREE_ROOT, files=["quadgate/drivers/__init__.py"], skip_oracles=True)

            out: dict[str, Any] = {
                "schema_version": "quadgate_posthoc_diagnostic_addendum_v1",
                "generated_at_utc": datetime.datetime.now(datetime.UTC).isoformat(),
                "note": "Post-hoc diagnostic addendum separating runner payload key / enum drift from true QuadGate defects. Frozen primary run (cfbef983...) is untouched.",
                "shim_snake_vs_camel_diagnostic": shim_diag,
                "cold_windows_shim_subprocess_snake_case": {
                    "live_daemon_intake_nonblocking_n15": _stats(live_ms),
                    "dead_daemon_stage2a_block_n15": _stats(dead_ms),
                },
                "pvq09_actual_enum_diagnostic": {
                    "readme_doc_name": "SPEC_TYPO",
                    "actual_enum_name": CounterexampleRootCause.SYNTAX_OR_TYPE_ERR.value,
                    "syntax_route": rc1.value,
                    "vacuous_route": rc2.value,
                    "real_bug_route": rc3.value,
                    "all_3_routes_correct": (
                        rc1 == CounterexampleRootCause.SYNTAX_OR_TYPE_ERR
                        and rc2 == CounterexampleRootCause.VACUOUS_DEADLOCK
                        and rc3 == CounterexampleRootCause.REAL_CODE_BUG
                    ),
                    "mermaid_errors": m_errs,
                    "ci_gate_on_contracts_py": {
                        "status": ci_contracts.status,
                        "violations": [v.to_dict() if hasattr(v, "to_dict") else v for v in ci_contracts.violations],
                    },
                    "ci_gate_on_clean_file": {
                        "status": ci_clean.status,
                        "duration_ms": round(ci_clean.duration_ms, 4),
                        "violations_count": len(ci_clean.violations),
                    },
                },
            }
            out["addendum_sha256"] = hashlib.sha256(json.dumps(out, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")).hexdigest()
            return out
        finally:
            for k, v in env_backup.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


def main() -> int:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    res = asyncio.run(run_diagnostic())
    out_path = REPORT_DIR / "diagnostic_addendum.json"
    out_path.write_text(json.dumps(res, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
