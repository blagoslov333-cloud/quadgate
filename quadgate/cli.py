"""QuadGate command-line entrypoint (`quadgate`)."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import http.client
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import urllib.parse
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import aiohttp

from quadgate.adapters.antigravity import AntigravityAdapter
from quadgate.adapters.base import HarnessAdapter
from quadgate.adapters.claude_code import ClaudeCodeAdapter
from quadgate.adapters.codex_cli import CodexCliAdapter
from quadgate.adapters.mcp_bridge import McpBridgeAdapter
from quadgate.contracts import GateEvent, GateType, GateVerdict, HarnessType
from quadgate.drivers.base import CalibrationMethod, ClassifierDriver
from quadgate.drivers.decision1 import Decision1Driver
from quadgate.drivers.jev import JevDriver
from quadgate.drivers.layaa import LayaaDriver
from quadgate.drivers.logprob_fallback import LogprobFallbackDriver
from quadgate.drivers.onnx_local import LocalOnnxDriver, ZeroDepDriver
from quadgate.index.ast_gists import AstGistIndexer, format_index_diagnostics
from quadgate.index.slicer import HybridContextSlicer, render_slice
from quadgate.index.sqlite_fts import SqliteFtsStore
from quadgate.index.state_graph import (
    PoisonRejectionError,
    StateGraphStore,
    check_facts_air_gap,
    format_untrusted_facts,
    format_verified_facts,
)
from quadgate.kernel.calibration import CalibrationEngine
from quadgate.kernel.daemon import (
    DaemonConfig,
    QuadGateDaemon,
    load_cartridge_spec,
    load_toml_config,
    resolve_quadgate_home,
    resolve_state_path,
    resolve_token_path,
)
from quadgate.pvq.property_shims import probe_property_runtimes
from quadgate.pvq.solvers import check_prereqs as check_tier1_prereqs
from quadgate.pvq.tier2_adapters import check_tier2_prereqs
from quadgate.pvq.tier2_queue import VerificationReceiptStore

_REPO_ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_TOML_TEMPLATE = """[daemon]
host = "127.0.0.1"
port = 8787
proxy_port = 8788
shim_timeout_ms = 450
idle_shutdown_minutes = 30

[classifier]
active_driver = "onnx_local"
fallback_driver = "zero_dep"
max_calibration_ece = 0.05

[classifier.decision1]
endpoint = "https://api.decision1.ai/v1/score"
api_key_env = "DECISION1_API_KEY"
max_heads = 1000

[classifier.jev]
endpoint = "http://127.0.0.1:9091/v1/classify"
api_key_env = "JEV_API_KEY"
max_heads = 512

[classifier.layaa]
model_path = "~/.quadgate/models/layaa-int8.onnx"
device = "cpu"
max_candidates_per_pass = 32

[cartridge]
active = "software_engineering"

[thresholds]
gate1_context_hint_min = 0.80
gate1_actionability_min = 0.30
gate2_invariant_block = 0.78
gate3_floor_confidence = 0.82
gate3_mid_confidence = 0.60
gate4_completeness_min = 0.85
grey_zone_low = 0.60
grey_zone_high = 0.84

[tiers.models]
frontier = "pro"
mid = "flash"
floor = "flash_lite"
"""


def _connect_host(host: str | None) -> str:
    """Resolve explicit IPv4 loopback address to prevent Windows IPv6 DNS latency."""
    if not host or host in {"localhost", "0.0.0.0", "::", "::1"}:
        return "127.0.0.1"
    return host


def _read_token(token_path: Path) -> str:
    try:
        return token_path.read_text(encoding="utf-8").strip().replace("\r", "").replace("\n", "")
    except OSError:
        return ""


def _read_state(state_path: Path) -> dict[str, Any] | None:
    if not state_path.is_file():
        return None
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _http_json_request(
    method: str,
    host: str,
    port: int,
    path: str,
    *,
    token: str | None = None,
    payload: dict[str, Any] | None = None,
    timeout_s: float = 2.0,
) -> tuple[int, dict[str, Any] | None]:
    """Perform a synchronous loopback HTTP/1.1 JSON call without DNS resolution."""
    conn_host = _connect_host(host)
    headers: dict[str, str] = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body_bytes: bytes | None = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body_bytes = json.dumps(payload, separators=(",", ":")).encode("utf-8")

    conn = http.client.HTTPConnection(conn_host, int(port), timeout=timeout_s)
    try:
        conn.request(method, path, body=body_bytes, headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", errors="replace")
        parsed: dict[str, Any] | None = None
        if raw.strip():
            try:
                loaded = json.loads(raw)
                if isinstance(loaded, dict):
                    parsed = loaded
            except json.JSONDecodeError:
                parsed = None
        return int(resp.status), parsed
    except OSError:
        return 0, None
    finally:
        conn.close()


def _probe_running_daemon(
    state_path: Path,
    token_path: Path,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Return `(state_dict, health_dict)` if a live daemon responds on `/v1/health`."""
    state = _read_state(state_path)
    if state is None:
        return None, None
    host = _connect_host(str(state.get("host", "127.0.0.1")))
    try:
        port = int(state["port"])
    except (KeyError, TypeError, ValueError):
        return state, None
    tok_file = Path(str(state.get("token_path") or token_path))
    token = _read_token(tok_file)
    status, health = _http_json_request(
        "GET",
        host,
        port,
        "/v1/health",
        token=token or None,
        timeout_s=2.0,
    )
    if status == 200 and health is not None:
        return state, health
    time.sleep(0.1)
    status, health = _http_json_request(
        "GET",
        host,
        port,
        "/v1/health",
        token=token or None,
        timeout_s=1.0,
    )
    if status == 200 and health is not None:
        return state, health
    return state, None


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong(0)
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return int(exit_code.value) == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _render_output(data: dict[str, Any], lines: list[str], *, as_json: bool) -> None:
    if as_json:
        sys.stdout.write(json.dumps(data, indent=2) + "\n")
    else:
        for line in lines:
            sys.stdout.write(line + "\n")


def _default_quadgate_toml_text(cartridge_name: str | None = None) -> str:
    example_path = _REPO_ROOT / "quadgate.example.toml"
    base_text = (
        example_path.read_text(encoding="utf-8")
        if example_path.is_file()
        else _DEFAULT_TOML_TEMPLATE
    )
    if cartridge_name and cartridge_name != "software_engineering":
        base_text = base_text.replace(
            'active = "software_engineering"',
            f'active = "{cartridge_name}"',
            1,
        )
    return base_text


def _get_harness_adapter(harness_name: str) -> HarnessAdapter:
    """Instantiate the HarnessAdapter matching a CLI `--harness` selection."""
    normalized = harness_name.strip().lower().replace("_", "-")
    if normalized == "antigravity":
        return AntigravityAdapter()
    if normalized == "claude-code":
        return ClaudeCodeAdapter()
    if normalized in {"codex", "codex-cli"}:
        return CodexCliAdapter()
    if normalized == "mcp":
        return McpBridgeAdapter()
    raise ValueError(f"Unsupported harness: {harness_name!r}")


async def _cmd_init(ns: argparse.Namespace) -> int:
    workspace = Path(ns.workspace).resolve()
    workspace.mkdir(parents=True, exist_ok=True)

    toml_path = workspace / "quadgate.toml"
    created_toml = False
    if not toml_path.is_file() or getattr(ns, "force", False):
        toml_path.write_text(
            _default_quadgate_toml_text(getattr(ns, "cartridge", None)),
            encoding="utf-8",
        )
        created_toml = True

    logs_dir = workspace / ".quadgate" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)

    toml_data = load_toml_config(toml_path)
    cart_section = toml_data.get("cartridge", {})
    cart_name = (
        str(cart_section.get("active", "software_engineering"))
        if isinstance(cart_section, dict)
        else "software_engineering"
    )
    cartridge = load_cartridge_spec(cart_name)

    indexer = AstGistIndexer(workspace, cartridge=cartridge)
    gists = indexer.index_workspace(incremental=False)
    index_diag = format_index_diagnostics(gists)
    fts_db = workspace / ".quadgate" / "pass0.db"
    store = SqliteFtsStore(fts_db)
    try:
        store.initialize()
        upserted = store.upsert_gists(gists)
    finally:
        store.close()

    adapter = _get_harness_adapter(str(ns.harness))
    hooks_path = adapter.install_hooks(workspace)

    downloaded_model: str | None = None
    if ns.local:
        model_path = resolve_quadgate_home() / "models" / "modernbert-int8.onnx"
        onnx_driver = LocalOnnxDriver(model_path=str(model_path))
        try:
            dest = await onnx_driver.ensure_model_downloaded()
            downloaded_model = str(dest)
        finally:
            await onnx_driver.close()

    summary: dict[str, Any] = {
        "status": "ok",
        "workspace": str(workspace),
        "harness": ns.harness,
        "cartridge": cartridge.name,
        "config_path": str(toml_path),
        "config_created": created_toml,
        "hooks_path": str(hooks_path),
        "logs_dir": str(logs_dir),
        "fts_db_path": str(fts_db),
        "indexed_files": len(gists),
        "upserted_rows": upserted,
        "index_diagnostics": index_diag,
        "local_model_path": downloaded_model,
    }
    lines = [
        f"Initialized QuadGate workspace: {workspace}",
        f"  config: {toml_path} ({'created' if created_toml else 'existing'})",
        f"  hooks:  {hooks_path}",
        f"  logs:   {logs_dir}",
        f"  index:  {fts_db} ({len(gists)} files indexed)",
        (
            f"  ast:    {index_diag['total_functions']} functions | "
            f"{index_diag['total_yield_boundaries']} yield boundaries"
        ),
        f"  harness:{ns.harness} | cartridge: {cartridge.name}",
    ]
    if downloaded_model:
        lines.append(f"  local:  {downloaded_model}")
    _render_output(summary, lines, as_json=bool(getattr(ns, "json", False)))
    return 0


def _resolve_daemon_config_path(raw_config: str, home_dir: Path | None = None) -> Path | None:
    """Resolve explicit --config path, falling back to `~/.quadgate/config.toml` when default."""
    cfg_path = Path(raw_config)
    if cfg_path.is_file():
        return cfg_path
    if raw_config == "quadgate.toml":
        home_cfg = resolve_quadgate_home(home_dir) / "config.toml"
        if home_cfg.is_file():
            return home_cfg
    return None


async def _run_daemon_foreground(ns: argparse.Namespace) -> int:
    config_path = _resolve_daemon_config_path(str(ns.config))
    daemon = QuadGateDaemon.from_toml(
        config_path,
        host=getattr(ns, "host", None),
        port=getattr(ns, "port", None),
        idle_shutdown_minutes=getattr(ns, "idle_minutes", None),
    )
    loop = asyncio.get_running_loop()
    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                loop.add_signal_handler(sig, lambda: asyncio.create_task(daemon.stop()))
            except (NotImplementedError, RuntimeError):
                pass

    await daemon.start()
    try:
        await daemon.wait_until_stopped()
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        await daemon.stop()
    return 0


def _cmd_daemon_start(ns: argparse.Namespace) -> int:
    if bool(getattr(ns, "foreground", False)):
        try:
            return asyncio.run(_run_daemon_foreground(ns))
        except KeyboardInterrupt:
            return 0

    home_dir = resolve_quadgate_home()
    state_path = resolve_state_path()
    token_path = resolve_token_path()
    as_json = bool(getattr(ns, "json", False))

    existing_state, existing_health = _probe_running_daemon(state_path, token_path)
    if existing_state is not None and existing_health is not None:
        payload = {
            "status": "already_running",
            "host": existing_state.get("host", "127.0.0.1"),
            "port": existing_state.get("port"),
            "pid": existing_state.get("pid"),
            "token_path": existing_state.get("token_path", str(token_path)),
            "state_path": str(state_path),
            "health": existing_health,
        }
        _render_output(
            payload,
            [
                (
                    f"QuadGate daemon already running on "
                    f"{payload['host']}:{payload['port']} (pid={payload['pid']})"
                )
            ],
            as_json=as_json,
        )
        return 0

    if existing_state is not None and existing_health is None:
        state_path.unlink(missing_ok=True)

    home_dir.mkdir(parents=True, exist_ok=True)
    log_path = home_dir / "daemon.log"

    cfg_path = _resolve_daemon_config_path(str(ns.config), home_dir)
    resolved_cfg = str(cfg_path.resolve()) if cfg_path is not None else str(ns.config)
    cmd = [
        sys.executable,
        "-m",
        "quadgate.cli",
        "daemon",
        "start",
        "--foreground",
        "--config",
        resolved_cfg,
    ]
    if getattr(ns, "host", None) is not None:
        cmd.extend(["--host", str(ns.host)])
    if getattr(ns, "port", None) is not None:
        cmd.extend(["--port", str(ns.port)])
    if getattr(ns, "idle_minutes", None) is not None:
        cmd.extend(["--idle-minutes", str(ns.idle_minutes)])

    env = os.environ.copy()
    existing_pp = env.get("PYTHONPATH", "")
    repo_str = str(_REPO_ROOT)
    if repo_str not in existing_pp.split(os.pathsep):
        env["PYTHONPATH"] = f"{repo_str}{os.pathsep}{existing_pp}" if existing_pp else repo_str

    popen_kwargs: dict[str, Any] = {
        "env": env,
        "stdin": subprocess.DEVNULL,
        "close_fds": True,
    }
    if sys.platform == "win32":
        popen_kwargs["creationflags"] = (
            subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        )
    else:
        popen_kwargs["start_new_session"] = True

    with log_path.open("a", encoding="utf-8") as log_fh:
        popen_kwargs["stdout"] = log_fh
        popen_kwargs["stderr"] = subprocess.STDOUT
        proc = subprocess.Popen(cmd, **popen_kwargs)

    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            log_tail = ""
            if log_path.is_file():
                log_tail = log_path.read_text(encoding="utf-8", errors="replace")[-1000:]
            sys.stderr.write(
                f"QuadGate daemon exited prematurely (code={proc.returncode}).\n{log_tail}\n"
            )
            return 1
        state, health = _probe_running_daemon(state_path, token_path)
        if state is not None and health is not None and int(state.get("pid", -1)) == proc.pid:
            payload = {
                "status": "started",
                "host": state.get("host", "127.0.0.1"),
                "port": state.get("port"),
                "pid": proc.pid,
                "token_path": state.get("token_path", str(token_path)),
                "state_path": str(state_path),
                "health": health,
            }
            _render_output(
                payload,
                [
                    (
                        f"QuadGate daemon started on {payload['host']}:{payload['port']} "
                        f"(pid={proc.pid})"
                    )
                ],
                as_json=as_json,
            )
            return 0
        time.sleep(0.03)

    sys.stderr.write("Timed out waiting for QuadGate daemon /v1/health readiness.\n")
    return 1


def _cmd_daemon_stop(ns: argparse.Namespace) -> int:
    state_path = resolve_state_path()
    token_path = resolve_token_path()
    as_json = bool(getattr(ns, "json", False))

    state = _read_state(state_path)
    if state is None:
        _render_output(
            {"status": "stopped", "was_running": False, "state_path": str(state_path)},
            ["QuadGate daemon is not running."],
            as_json=as_json,
        )
        return 0

    host = _connect_host(str(state.get("host", "127.0.0.1")))
    port_raw = state.get("port")
    pid_raw = state.get("pid")
    tok_file = Path(str(state.get("token_path") or token_path))
    token = _read_token(tok_file)

    if isinstance(port_raw, int) or (isinstance(port_raw, str) and port_raw.isdigit()):
        port = int(port_raw)
        _http_json_request(
            "POST",
            host,
            port,
            "/v1/shutdown",
            token=token or None,
            timeout_s=2.0,
        )
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if not state_path.is_file():
                break
            status, _ = _http_json_request(
                "GET",
                host,
                port,
                "/v1/health",
                token=token or None,
                timeout_s=0.3,
            )
            if status == 0:
                break
            time.sleep(0.03)

    if isinstance(pid_raw, int) and pid_raw != os.getpid() and _is_pid_alive(pid_raw):
        sig = getattr(signal, "SIGTERM", signal.SIGINT)
        try:
            os.kill(pid_raw, sig)
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline and _is_pid_alive(pid_raw):
                time.sleep(0.03)
        except OSError:
            pass

    state_path.unlink(missing_ok=True)
    _render_output(
        {
            "status": "stopped",
            "was_running": True,
            "pid": pid_raw,
            "state_path": str(state_path),
        },
        [f"QuadGate daemon stopped (pid={pid_raw})."],
        as_json=as_json,
    )
    return 0


def _resolve_status_driver_capabilities(
    ns: argparse.Namespace,
    health: dict[str, Any] | None,
) -> tuple[dict[str, Any], list[str]]:
    """Collect active driver multi-type and offline PVQ clustering capabilities for `status`."""
    driver_name = ""
    if isinstance(health, dict) and isinstance(health.get("active_driver"), str):
        driver_name = health["active_driver"].strip()
    if not driver_name:
        cfg_raw = getattr(ns, "config", "quadgate.toml")
        cfg_path = Path(str(cfg_raw)) if cfg_raw else Path("quadgate.toml")
        if cfg_path.is_file():
            toml_data = load_toml_config(cfg_path)
            cls_sec = toml_data.get("classifier", {})
            if isinstance(cls_sec, dict) and isinstance(cls_sec.get("active_driver"), str):
                driver_name = cls_sec["active_driver"].strip()
    if not driver_name:
        driver_name = "onnx_local"

    home_dir = resolve_quadgate_home()
    try:
        driver = _build_calibration_driver(driver_name, home_dir)
    except ValueError:
        driver = ZeroDepDriver()
    caps = driver.capabilities
    qtypes = list(caps.supported_question_types)
    caps_payload: dict[str, Any] = {
        "driver_id": driver.driver_id,
        "is_cloud": caps.is_cloud,
        "supports_parallel_heads": caps.supports_parallel_heads,
        "max_candidates_per_pass": caps.max_candidates_per_pass,
        "scores_are_logits": caps.scores_are_logits,
        "supports_multi_type_questions": caps.supports_multi_type_questions,
        "supported_question_types": qtypes,
        "offline_pvq_clustering": {
            "supported": True,
            "driver_supports_offline_clustering": caps.supports_offline_pvq_clustering,
            "composite_heads": [
                "risk_tier",
                "anti_gaming_veto",
                "drift_class",
                "clause_coverage",
            ],
            "max_candidates": 16,
            "cpu_budget_ms": 350,
        },
    }
    cap_lines = [
        f"  driver_capabilities: driver={driver.driver_id}, max_heads={caps.max_candidates_per_pass}",
        f"  supports_multi_type_questions: {caps.supports_multi_type_questions} ({'/'.join(qtypes)})",
        "  offline_pvq_clustering: 4 composite heads (risk_tier, anti_gaming_veto, drift_class, clause_coverage), top<=16 (<350ms)",
    ]
    return caps_payload, cap_lines


def _cmd_status(ns: argparse.Namespace) -> int:
    state_path = resolve_state_path()
    token_path = resolve_token_path()
    as_json = bool(getattr(ns, "json", False))

    state, health = _probe_running_daemon(state_path, token_path)
    caps_payload, cap_lines = _resolve_status_driver_capabilities(ns, health)
    if state is not None and health is not None:
        payload = {
            "status": "running",
            "host": state.get("host", "127.0.0.1"),
            "port": state.get("port"),
            "pid": state.get("pid"),
            "started_at": state.get("started_at"),
            "state_path": str(state_path),
            "health": health,
            "driver_capabilities": caps_payload,
        }
        lines = [
            f"QuadGate daemon: running ({payload['host']}:{payload['port']}, pid={payload['pid']})",
            f"  driver:    {health.get('active_driver')}",
            f"  cartridge: {health.get('active_cartridge')}",
            f"  uptime_s:  {health.get('uptime_s')}",
            *cap_lines,
        ]
        _render_output(payload, lines, as_json=as_json)
        return 0

    if state is not None:
        pid_alive = isinstance(state.get("pid"), int) and _is_pid_alive(int(state["pid"]))
        if pid_alive:
            payload = {
                "status": "degraded",
                "stale_state": False,
                "pid": state.get("pid"),
                "host": state.get("host", "127.0.0.1"),
                "port": state.get("port"),
                "state_path": str(state_path),
                "health_error": "Daemon process is alive but /v1/health timed out or refused connection",
                "driver_capabilities": caps_payload,
            }
            _render_output(
                payload,
                [
                    f"QuadGate daemon: degraded (pid={payload['pid']}, /v1/health unresponsive)",
                    *cap_lines,
                ],
                as_json=as_json,
            )
            return 0

    stale = state is not None
    payload = {
        "status": "stopped",
        "stale_state": stale,
        "state_path": str(state_path),
        "home_dir": str(resolve_quadgate_home()),
        "driver_capabilities": caps_payload,
    }
    _render_output(
        payload,
        [
            f"QuadGate daemon: stopped{' (stale state file found)' if stale else ''}",
            *cap_lines,
        ],
        as_json=as_json,
    )
    return 0


def _workspace_hash_cli(workspace_root: str) -> str:
    norm = os.path.normcase(os.path.realpath(workspace_root))
    return hashlib.blake2b(norm.encode("utf-8"), digest_size=16).hexdigest()


def _cmd_daemon_verify_status(ns: argparse.Namespace) -> int:
    state_path = resolve_state_path()
    token_path = resolve_token_path()
    as_json = bool(getattr(ns, "json", False))
    raw_ws = getattr(ns, "workspace", None)
    ws_root = str(raw_ws).strip() if raw_ws else None
    ws_hash = _workspace_hash_cli(ws_root) if ws_root else None

    state, health = _probe_running_daemon(state_path, token_path)
    if state is not None and health is not None:
        host = _connect_host(str(state.get("host", "127.0.0.1")))
        port = int(state["port"])
        tok_file = Path(str(state.get("token_path") or token_path))
        token = _read_token(tok_file)
        query = (
            f"?{urllib.parse.urlencode({'workspace_root': ws_root})}"
            if ws_root
            else ""
        )
        status, live_payload = _http_json_request(
            "GET",
            host,
            port,
            f"/v1/pvq/verify-status{query}",
            token=token or None,
            timeout_s=3.0,
        )
        if status == 200 and live_payload is not None:
            payload = {
                "daemon_status": "running",
                "host": host,
                "port": port,
                "workspace_root": ws_root,
                "workspace_hash": ws_hash,
                **live_payload,
            }
            summary = payload.get("status_summary", {})
            lines = [
                f"QuadGate PVQ verify-status (daemon running at {host}:{port}):",
                f"  total_receipts:   {summary.get('total', 0)}",
                f"  provisional_pass: {summary.get('provisional_pass', 0)}",
                f"  sealed:           {summary.get('sealed', 0)}",
                f"  failed:           {summary.get('failed', 0)}",
                f"  queued:           {summary.get('queued', 0)}",
                f"  branch_dirty:     {summary.get('branch_dirty', False)}",
                f"  alerts:           {len(payload.get('alerts', []))}",
            ]
            _render_output(payload, lines, as_json=as_json)
            return 0

    db_path = resolve_quadgate_home() / "pvq_receipts.db"
    receipts: list[dict[str, Any]] = []
    dirty_branches: dict[str, Any] = {}
    if db_path.is_file():
        store = VerificationReceiptStore(db_path=db_path)
        try:
            store.initialize()
            summary = store.summary(workspace_hash=ws_hash)
            stored_receipts = store.list_receipts(workspace_hash=ws_hash)
            receipts = [r.model_dump() for r in stored_receipts]
            for r in stored_receipts:
                if r.branch_dirty:
                    dirty_branches[r.workspace_hash] = {
                        "workspace_hash": r.workspace_hash,
                        "commit_sha": r.commit_sha,
                        "fn_name": r.fn_name,
                        "solver": r.solver.value,
                        "receipt_id": r.receipt_id,
                    }
        finally:
            store.close()
    else:
        summary = {
            "workspace_hash": ws_hash,
            "total": 0,
            "queued": 0,
            "provisional_pass": 0,
            "sealed": 0,
            "failed": 0,
            "error": 0,
            "dirty_count": 0,
            "branch_dirty": False,
        }

    prereqs = {
        "tier1": check_tier1_prereqs(),
        "property_runtimes": probe_property_runtimes(ws_root),
        "tier2": check_tier2_prereqs(workspace_root=ws_root),
    }
    payload = {
        "daemon_status": "stopped",
        "db_path": str(db_path),
        "workspace_root": ws_root,
        "workspace_hash": ws_hash,
        "status_summary": summary,
        "receipts": receipts,
        "dirty_branches": dirty_branches,
        "alerts": [],
        "prereqs": prereqs,
    }
    lines = [
        f"QuadGate PVQ verify-status (daemon stopped, db={db_path}):",
        f"  total_receipts:   {summary.get('total', 0)}",
        f"  provisional_pass: {summary.get('provisional_pass', 0)}",
        f"  sealed:           {summary.get('sealed', 0)}",
        f"  failed:           {summary.get('failed', 0)}",
        f"  queued:           {summary.get('queued', 0)}",
        f"  branch_dirty:     {summary.get('branch_dirty', False)}",
    ]
    _render_output(payload, lines, as_json=as_json)
    return 0


def _build_calibration_driver(driver_name: str, home_dir: Path) -> ClassifierDriver:
    normalized = driver_name.strip().lower()
    if normalized == "zero_dep":
        return ZeroDepDriver()
    if normalized == "onnx_local":
        model_path = home_dir / "models" / "modernbert-int8.onnx"
        return LocalOnnxDriver(model_path=str(model_path), fallback_to_zero_dep=True)
    if normalized == "layaa":
        model_path = home_dir / "models" / "layaa-int8.onnx"
        return LayaaDriver(model_path=str(model_path))
    if normalized == "decision1":
        return Decision1Driver()
    if normalized == "jev":
        return JevDriver()
    if normalized == "logprob_fallback":
        return LogprobFallbackDriver()
    raise ValueError(f"Unsupported driver for calibration: {driver_name!r}")


async def _cmd_calibrate(ns: argparse.Namespace) -> int:
    home_dir = resolve_quadgate_home()
    profile_dir = (
        Path(ns.profile_dir).expanduser()
        if getattr(ns, "profile_dir", None)
        else home_dir / "calibration"
    )

    dataset_path = Path(ns.dataset)
    if not dataset_path.is_file() and ns.dataset == "benchmarks/calibration_gold.jsonl":
        repo_dataset = _REPO_ROOT / "benchmarks" / "calibration_gold.jsonl"
        if repo_dataset.is_file():
            dataset_path = repo_dataset
    if not dataset_path.is_file():
        raise FileNotFoundError(f"Calibration dataset not found: {dataset_path}")

    method_str = str(getattr(ns, "method", "temperature_scaling"))
    method = CalibrationMethod(method_str)
    driver = _build_calibration_driver(str(ns.driver), home_dir)
    engine = CalibrationEngine(profile_dir=profile_dir)
    try:
        profile = await engine.fit_driver(
            driver,
            method=method,
            dataset_path=dataset_path,
            persist=True,
        )
    finally:
        await driver.close()

    saved_path = profile_dir / f"{profile.driver_id}.json"
    payload = {
        "status": "ok",
        "driver_id": profile.driver_id,
        "method": profile.method.value,
        "sample_count": profile.sample_count,
        "ece": round(profile.ece, 6),
        "passes_ece_gate": profile.passes_ece_gate,
        "profile_path": str(saved_path),
    }
    lines = [
        f"Calibrated driver={profile.driver_id} method={profile.method.value}",
        f"  samples: {profile.sample_count} | ECE: {profile.ece:.4f} | passes_ece_gate: {profile.passes_ece_gate}",
        f"  profile: {saved_path}",
    ]
    _render_output(payload, lines, as_json=bool(getattr(ns, "json", False)))
    return 0


def _cmd_stats(ns: argparse.Namespace) -> int:
    state_path = resolve_state_path()
    token_path = resolve_token_path()
    as_json = bool(getattr(ns, "json", False))

    state = _read_state(state_path)
    if state is not None:
        host = _connect_host(str(state.get("host", "127.0.0.1")))
        try:
            port = int(state["port"])
        except (KeyError, TypeError, ValueError):
            port = 0
        if port > 0:
            tok_file = Path(str(state.get("token_path") or token_path))
            token = _read_token(tok_file)
            status, live_stats = _http_json_request(
                "GET",
                host,
                port,
                "/v1/stats",
                token=token or None,
                timeout_s=1.5,
            )
            if status == 200 and live_stats is not None:
                lines = [
                    f"QuadGate live stats ({host}:{port}):",
                    f"  requests:     {live_stats.get('total_requests', 0)}",
                    f"  mean_ms:      {live_stats.get('mean_latency_ms', 0.0)}",
                    f"  p50_ms:       {live_stats.get('p50_latency_ms', 0.0)}",
                    f"  verdicts:     {live_stats.get('verdict_breakdown', {})}",
                    f"  self_healing: {live_stats.get('self_healing', {})}",
                ]
                _render_output(live_stats, lines, as_json=as_json)
                return 0

    grey_log = Path.cwd() / ".quadgate" / "logs" / "grey_zone.jsonl"
    grey_count = 0
    if grey_log.is_file():
        grey_count = sum(1 for ln in grey_log.read_text(encoding="utf-8").splitlines() if ln.strip())
    offline_payload = {
        "status": "offline",
        "total_requests": 0,
        "verdict_breakdown": {},
        "mean_latency_ms": 0.0,
        "p50_latency_ms": 0.0,
        "grey_zone_logged_offline": grey_count,
    }
    _render_output(
        offline_payload,
        [
            "QuadGate daemon is offline; no live stats available.",
            f"  offline grey-zone entries: {grey_count}",
        ],
        as_json=as_json,
    )
    return 0


async def _cmd_doctor(ns: argparse.Namespace) -> int:
    requested_port = int(getattr(ns, "port", 0) or 0)
    as_json = bool(getattr(ns, "json", False))

    with tempfile.TemporaryDirectory(prefix="quadgate-doctor-") as tmp_dir:
        tmp_home = Path(tmp_dir)
        probe_ws = tmp_home / "doctor_ws"
        probe_ws.mkdir(parents=True, exist_ok=True)
        (probe_ws / "probe.py").write_text(
            "def check_health() -> bool:\n    return True\n",
            encoding="utf-8",
        )
        daemon = QuadGateDaemon(
            DaemonConfig(host="127.0.0.1", port=requested_port),
            home_dir=tmp_home,
            token_path=tmp_home / "run.token",
            state_path=tmp_home / "daemon.json",
        )
        await daemon.start()
        try:
            # Always connect explicitly to 127.0.0.1 (never "localhost") to avoid IPv6 DNS lag on Windows.
            base = f"http://127.0.0.1:{daemon.bound_port}"
            headers = {"Authorization": f"Bearer {daemon.auth_token}"}
            timeout = aiohttp.ClientTimeout(total=10.0)

            async with aiohttp.ClientSession(timeout=timeout) as session:
                # Warm persistent TCP connection before timing health latency.
                async with session.get(f"{base}/v1/health", headers=headers) as warm_resp:
                    if warm_resp.status != 200:
                        raise RuntimeError(f"Doctor warmup /v1/health returned HTTP {warm_resp.status}")
                    await warm_resp.read()

                t0 = time.perf_counter()
                async with session.get(f"{base}/v1/health", headers=headers) as health_resp:
                    health_data = await health_resp.json()
                    if health_resp.status != 200:
                        raise RuntimeError(f"Doctor /v1/health returned HTTP {health_resp.status}")
                health_latency_ms = (time.perf_counter() - t0) * 1000.0

                sample_event = GateEvent(
                    gate=GateType.INTAKE,
                    session_id="quadgate-doctor-sanity",
                    turn_index=1,
                    workspace_root=str(probe_ws),
                    harness=HarnessType.GENERIC,
                    prompt_text="Check health of QuadGate daemon",
                )
                t_eval0 = time.perf_counter()
                async with session.post(
                    f"{base}/v1/evaluate",
                    headers=headers,
                    json=sample_event.model_dump(mode="json"),
                ) as eval_resp:
                    eval_body = await eval_resp.json()
                    if eval_resp.status != 200:
                        raise RuntimeError(f"Doctor /v1/evaluate returned HTTP {eval_resp.status}")
                evaluate_latency_ms = (time.perf_counter() - t_eval0) * 1000.0
                verdict = GateVerdict.model_validate(eval_body)

                async with session.get(f"{base}/v1/stats", headers=headers) as stats_resp:
                    if stats_resp.status != 200:
                        raise RuntimeError(f"Doctor /v1/stats returned HTTP {stats_resp.status}")
                    stats_data = await stats_resp.json()
        finally:
            await daemon.stop()

    health_ok = health_latency_ms < 10.0 and health_data.get("status") == "ok"
    clean_shutdown = not daemon.state_path.exists() and not daemon.is_running
    ok = health_ok and clean_shutdown and int(stats_data.get("total_requests", 0)) >= 1

    report = {
        "status": "ok" if ok else "degraded",
        "host": "127.0.0.1",
        "port": daemon.bound_port,
        "health_latency_ms": round(health_latency_ms, 3),
        "health_under_10ms": health_latency_ms < 10.0,
        "evaluate_latency_ms": round(evaluate_latency_ms, 3),
        "evaluate_action": verdict.action.value,
        "active_driver": health_data.get("active_driver"),
        "active_cartridge": health_data.get("active_cartridge"),
        "clean_shutdown": clean_shutdown,
    }
    lines = [
        f"QuadGate doctor: {report['status'].upper()}",
        f"  health_latency_ms:   {report['health_latency_ms']:.3f} ms (<10ms: {report['health_under_10ms']})",
        f"  evaluate_latency_ms: {report['evaluate_latency_ms']:.3f} ms (action={report['evaluate_action']})",
        f"  active_driver:       {report['active_driver']} | cartridge={report['active_cartridge']}",
        f"  clean_shutdown:      {report['clean_shutdown']}",
    ]
    _render_output(report, lines, as_json=as_json)
    return 0 if ok else 1


async def _cmd_bench(ns: argparse.Namespace) -> int:
    repo_str = str(_REPO_ROOT)
    if repo_str not in sys.path:
        sys.path.insert(0, repo_str)

    if str(ns.suite) == "pvq":
        from benchmarks.pvq_benchmark import run_pvq_benchmark_async

        output_path = Path(str(getattr(ns, "output", "benchmarks/reports/PVQ_BENCHMARK_REPORT.md")))
        pvq_summary = await run_pvq_benchmark_async(
            live_decision1=bool(getattr(ns, "live", False)),
            rounds=max(1, int(ns.runs)),
            output_dir=output_path.parent,
        )
        pvq_payload: dict[str, Any] = {
            "status": "ok" if pvq_summary.all_gates_passed else "failed",
            "suite": "pvq",
            "defects_caught": pvq_summary.defects_caught,
            "defects_total": pvq_summary.defects_total,
            "s8_clean_skip": pvq_summary.s8_clean_skip,
            "s8_latency_ms": pvq_summary.s8_latency_ms,
            "s10_sla_surfaced": pvq_summary.s10_sla_surfaced,
            "gate4_p50_ms": pvq_summary.gate4_p50_ms,
            "gate4_p95_ms": pvq_summary.gate4_p95_ms,
            "gate4_under_500ms": pvq_summary.gate4_under_500ms,
            "kv_prefix_invalidations": pvq_summary.kv_prefix_invalidations,
            "overall_calibrated_ece": pvq_summary.overall_calibrated_ece,
            "all_ece_under_004": pvq_summary.all_ece_under_004,
            "all_gates_passed": pvq_summary.all_gates_passed,
            "report_sha256": pvq_summary.report_sha256,
            "report_path": str(output_path.parent / "PVQ_BENCHMARK_REPORT.md"),
        }
        pvq_lines = [
            f"QuadGate PVQ bench (runs={ns.runs}, live={bool(getattr(ns, 'live', False))}):",
            f"  defects:   {pvq_summary.defects_caught}/{pvq_summary.defects_total}",
            f"  S8 skip:   {pvq_summary.s8_clean_skip} ({pvq_summary.s8_latency_ms:.3f} ms)",
            f"  S10 SLA:   {pvq_summary.s10_sla_surfaced}",
            f"  Gate 4:    p50={pvq_summary.gate4_p50_ms:.2f} ms | p95={pvq_summary.gate4_p95_ms:.2f} ms",
            f"  KV cache:  {pvq_summary.kv_prefix_invalidations} invalidations ({pvq_summary.kv_cache_preserved_pct:.0f}%)",
            f"  ECE:       {pvq_summary.overall_calibrated_ece:.4f} (all <= 0.04: {pvq_summary.all_ece_under_004})",
            f"  report:    {output_path.parent / 'PVQ_BENCHMARK_REPORT.md'}",
        ]
        _render_output(pvq_payload, pvq_lines, as_json=bool(getattr(ns, "json", False)))
        return 0 if pvq_summary.all_gates_passed else 1

    if str(ns.suite) == "pillar3":
        from benchmarks.pillar3_benchmark import run_pillar3_benchmark_async

        output_path = Path(
            str(getattr(ns, "output", "benchmarks/reports/PILLAR3_BENCHMARK_REPORT.md"))
        )
        p3_summary = await run_pillar3_benchmark_async(
            runs=max(1, int(ns.runs)),
            output_dir=output_path.parent,
        )
        p3_payload: dict[str, Any] = {
            "status": "ok" if p3_summary.all_gates_passed else "failed",
            "suite": "pillar3",
            "storage_shrinkage_pct": p3_summary.storage_shrinkage_pct,
            "storage_post_bytes": p3_summary.storage_post_bytes,
            "poison_block_rate_pct": p3_summary.poison_block_rate_pct,
            "slicer_token_reduction_pct": p3_summary.slicer_token_reduction_pct,
            "slicer_candidates_count": p3_summary.slicer_candidates_count,
            "slicer_p95_ms": p3_summary.slicer_p95_ms,
            "kv_prefix_invalidations": p3_summary.kv_prefix_invalidations,
            "delta_clean_p95_ms": p3_summary.delta_clean_p95_ms,
            "pvq_specs_passed": f"{p3_summary.pvq_specs_passed}/{p3_summary.pvq_specs_total}",
            "all_gates_passed": p3_summary.all_gates_passed,
            "report_sha256": p3_summary.report_sha256,
            "report_path": str(output_path.parent / "PILLAR3_BENCHMARK_REPORT.md"),
        }
        p3_lines = [
            f"QuadGate Pillar 3 bench (runs={ns.runs}):",
            f"  storage:     {p3_summary.storage_shrinkage_pct:.2f}% shrinkage ({p3_summary.storage_post_bytes / (1024 * 1024):.2f} MB active)",
            f"  poisoning:   {p3_summary.poison_tests_blocked}/{p3_summary.poison_tests_run} ({p3_summary.poison_block_rate_pct:.0f}%) blocked",
            f"  slicer:      {p3_summary.slicer_token_reduction_pct:.2f}% token reduction, {p3_summary.slicer_candidates_count} candidates, {p3_summary.slicer_p95_ms:.2f} ms p95",
            f"  KV cache:    {p3_summary.kv_prefix_invalidations} prefix invalidations, {p3_summary.delta_clean_p95_ms:.2f} ms delta p95",
            f"  PVQ parity:  {p3_summary.pvq_specs_passed}/{p3_summary.pvq_specs_total} specs passed, lock intact={p3_summary.pvq_lock_intact}",
            f"  report:      {output_path.parent / 'PILLAR3_BENCHMARK_REPORT.md'}",
        ]
        _render_output(p3_payload, p3_lines, as_json=bool(getattr(ns, "json", False)))
        return 0 if p3_summary.all_gates_passed else 1

    from benchmarks.runner import BenchmarkRunner

    dry_replay = not bool(getattr(ns, "live", False))
    output_path = Path(str(getattr(ns, "output", "benchmarks/reports/LATEST_PROOF.md")))
    runner = BenchmarkRunner(reports_dir=output_path.parent)
    receipts = await runner.run_suite(
        suite=ns.suite,
        runs=int(ns.runs),
        dry_replay=dry_replay,
        output_path=output_path,
    )

    base_r = [r for r in receipts if r.mode == "baseline"]
    qg_r = [r for r in receipts if r.mode == "quadgate"]

    def _mode_summary(items: list[Any]) -> tuple[float, float, float]:
        if not items:
            return 0.0, 0.0, 0.0
        pass_pct = (sum(1 for r in items if r.passed) / float(len(items))) * 100.0
        total_in = sum(r.total_input_tokens for r in items)
        cache_hit = (
            (sum(r.cache_read_input_tokens for r in items) / float(total_in)) * 100.0
            if total_in > 0
            else 0.0
        )
        total_cost = sum(r.total_cost_usd for r in items)
        return pass_pct, cache_hit, total_cost

    base_pass, base_cache, base_cost = _mode_summary(base_r)
    qg_pass, qg_cache, qg_cost = _mode_summary(qg_r)

    summary = {
        "status": "ok",
        "suite": str(ns.suite),
        "runs": int(ns.runs),
        "dry_replay": dry_replay,
        "total_receipts": len(receipts),
        "baseline_pass_rate_pct": round(base_pass, 2),
        "quadgate_pass_rate_pct": round(qg_pass, 2),
        "baseline_warm_cache_hit_pct": round(base_cache, 2),
        "quadgate_warm_cache_hit_pct": round(qg_cache, 2),
        "baseline_total_cost_usd": round(base_cost, 6),
        "quadgate_total_cost_usd": round(qg_cost, 6),
        "cost_delta_usd": round(qg_cost - base_cost, 6),
        "report_path": str(output_path),
    }
    lines = [
        f"QuadGate bench ({ns.suite}, runs={ns.runs}, dry_replay={dry_replay}):",
        f"  receipts:  {len(receipts)} ({len(qg_r)} paired tasks)",
        f"  pass@1:    baseline={base_pass:.1f}% vs quadgate={qg_pass:.1f}%",
        f"  KV cache:  baseline={base_cache:.1f}% vs quadgate={qg_cache:.1f}%",
        (
            f"  cost USD:  baseline=${base_cost:.4f} vs quadgate=${qg_cost:.4f} "
            f"(delta={qg_cost - base_cost:+.4f})"
        ),
        f"  report:    {output_path}",
    ]
    _render_output(summary, lines, as_json=bool(getattr(ns, "json", False)))
    return 0


def _resolve_index_db_path(ns: argparse.Namespace) -> Path:
    if getattr(ns, "db", None):
        db_path = Path(str(ns.db)).expanduser().resolve()
    else:
        home_override = (
            Path(str(ns.home)).expanduser().resolve()
            if getattr(ns, "home", None)
            else None
        )
        home_dir = resolve_quadgate_home(home_override)
        db_path = home_dir / "pass0.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    return db_path


def _cmd_index_status(fts_store: SqliteFtsStore, as_json: bool) -> int:
    report = fts_store.get_storage_stats()
    lines = [
        f"QuadGate index status (db={report.db_path}):",
        f"  size_bytes:        {report.pre_bytes}",
        f"  active_workspaces: {len(report.workspaces)}",
    ]
    for ws in report.workspaces:
        lines.append(
            f"    - {ws.workspace_hash[:12]} ({ws.workspace_root or 'unknown'}): "
            f"files={ws.file_count}, facts={ws.fact_count}, edges={ws.edge_count}, "
            f"pinned={ws.pinned}, trigram={ws.trigram_mode.value}, ttl_days={ws.ttl_days}"
        )
    _render_output(report.model_dump(mode="json"), lines, as_json=as_json)
    return 0


def _cmd_index_compact(
    fts_store: SqliteFtsStore,
    ns: argparse.Namespace,
    ws_hash: str,
    as_json: bool,
) -> int:
    if getattr(ns, "pin", False):
        fts_store.set_workspace_pinned(ws_hash, True)
    elif getattr(ns, "unpin", False):
        fts_store.set_workspace_pinned(ws_hash, False)

    trigram_mode_val = getattr(ns, "trigram_mode", None)
    if trigram_mode_val:
        fts_store.set_workspace_trigram_mode(ws_hash, trigram_mode_val)

    no_evict = bool(getattr(ns, "no_evict", False))
    report = fts_store.compact(
        evict_ttl=not no_evict,
        trigram_mode=trigram_mode_val,
    )
    lines = [
        f"QuadGate index compaction complete (db={report.db_path}):",
        f"  pre_bytes:         {report.pre_bytes}",
        f"  post_bytes:        {report.post_bytes}",
        f"  reclaimed_bytes:   {report.reclaimed_bytes}",
        f"  purged_workspaces: {report.purged_workspaces}",
        f"  purged_rows:       {report.purged_rows} (facts={report.purged_facts}, edges={report.purged_edges})",
        f"  auto_vacuum:       {'migrated' if report.migrated_auto_vacuum else 'incremental'}",
        f"  duration_ms:       {report.duration_ms:.2f} ms",
    ]
    _render_output(report.model_dump(mode="json"), lines, as_json=as_json)
    return 0


def _cmd_index_evict(
    fts_store: SqliteFtsStore,
    db_path: Path,
    ns: argparse.Namespace,
    as_json: bool,
) -> int:
    ttl_days = getattr(ns, "ttl_days", None)
    evicted = fts_store.evict_expired(ttl_days_override=ttl_days)
    payload = {
        "status": "ok",
        "db_path": str(db_path),
        "ttl_days_override": ttl_days,
        "evicted": evicted,
    }
    lines = [
        f"QuadGate index eviction complete (db={db_path}):",
        f"  purged_workspaces: {evicted.get('purged_workspaces', 0)}",
        f"  purged_gists:      {evicted.get('purged_gists', 0)}",
        f"  purged_facts:      {evicted.get('purged_facts', 0)}",
        f"  purged_edges:      {evicted.get('purged_edges', 0)}",
    ]
    _render_output(payload, lines, as_json=as_json)
    return 0


def _cmd_index_slice(
    fts_store: SqliteFtsStore,
    graph_store: StateGraphStore,
    ns: argparse.Namespace,
    ws_path: Path,
    ws_root: str,
    ws_hash: str,
    as_json: bool,
) -> int:
    with fts_store._lock:
        conn = fts_store._ensure_initialized()
        cnt_row = conn.execute(
            "SELECT count(*) FROM gists WHERE workspace_hash = ?",
            (ws_hash,),
        ).fetchone()
        gist_count = int(cnt_row[0]) if cnt_row else 0

    reindex = bool(getattr(ns, "reindex", False))
    if gist_count == 0 or reindex:
        indexer = AstGistIndexer(ws_path)
        gists = indexer.index_workspace(incremental=False)
        fts_store.upsert_gists(gists)
        graph_store.sync_import_edges(ws_hash, gists)

    query = str(getattr(ns, "query", "") or "")
    budget = int(getattr(ns, "budget", 2000) or 2000)
    max_cands = int(getattr(ns, "max_candidates", 32) or 32)

    slicer = HybridContextSlicer(fts_store, graph_store)
    bundle = slicer.slice(
        query=query,
        workspace_hash=ws_hash,
        workspace_root=ws_root,
        token_budget=budget,
        max_candidates=max_cands,
    )
    if as_json:
        _render_output(bundle.model_dump(mode="json"), [], as_json=True)
    else:
        sys.stdout.write(render_slice(bundle) + "\n")
    return 0


def _cmd_index_facts(
    graph_store: StateGraphStore,
    ns: argparse.Namespace,
    ws_root: str,
    ws_hash: str,
    as_json: bool,
) -> int:
    fact_action = str(getattr(ns, "fact_action", "query") or "query")
    subject = getattr(ns, "subject", None)
    predicate = getattr(ns, "predicate", None)

    if fact_action == "query":
        facts = graph_store.query_active_facts(
            ws_hash,
            subject_key=subject,
            predicate=predicate,
        )
        cloud_egress = check_facts_air_gap(facts, workspace_root=ws_root)
        verified_text = format_verified_facts(facts)
        untrusted_text = format_untrusted_facts(facts)
        payload = {
            "status": "ok",
            "action": "query",
            "workspace_hash": ws_hash,
            "count": len(facts),
            "cloud_egress_allowed": cloud_egress,
            "facts": [f.model_dump(mode="json") for f in facts],
            "verified_text": verified_text,
            "untrusted_data_block": untrusted_text,
        }
        lines = [
            f"Active facts for workspace {ws_hash[:12]} ({len(facts)} total, cloud_egress_allowed={cloud_egress}):",
        ]
        if verified_text:
            lines.append("Verified facts:")
            lines.extend(f"  {ln}" for ln in verified_text.splitlines())
        if untrusted_text:
            lines.append("Untrusted facts:")
            lines.extend(f"  {ln}" for ln in untrusted_text.splitlines())
        if not facts:
            lines.append("  (No active facts)")
        _render_output(payload, lines, as_json=as_json)
        return 0

    if fact_action == "upsert":
        text = getattr(ns, "text", None)
        source_type = str(getattr(ns, "source_type", "cli") or "cli")
        writer_id = str(getattr(ns, "writer_id", "cli-user") or "cli-user")
        trust_tier = str(getattr(ns, "trust_tier", "tier2_internal") or "tier2_internal")
        reviewed = bool(getattr(ns, "reviewed", False))
        fact_ttl = getattr(ns, "fact_ttl", None)
        ttl_sec = float(fact_ttl) if fact_ttl is not None else None

        try:
            fact = graph_store.upsert_fact(
                ws_hash,
                subject_key=subject or "",
                predicate=predicate or "",
                fact_text=text or "",
                source_type=source_type,
                writer_id=writer_id,
                trust_tier=trust_tier,
                reviewed=reviewed,
                ttl_seconds=ttl_sec,
            )
            cloud_egress = check_facts_air_gap([fact], workspace_root=ws_root)
            payload = {
                "status": "ok",
                "action": "upsert",
                "workspace_hash": ws_hash,
                "cloud_egress_allowed": cloud_egress,
                "fact": fact.model_dump(mode="json"),
            }
            lines = [
                f"Upserted fact {fact.fact_id} ({fact.trust_tier.value}):",
                f"  subject:   {fact.subject_key}",
                f"  predicate: {fact.predicate}",
                f"  text:      {fact.fact_text}",
                f"  egress:    {cloud_egress}",
            ]
            _render_output(payload, lines, as_json=as_json)
            return 0
        except PoisonRejectionError as exc:
            err_payload = {
                "status": "rejected",
                "action": "upsert",
                "cloud_egress_allowed": False,
                "error": str(exc),
                "violation_receipt": exc.receipt.model_dump(mode="json"),
            }
            _render_output(
                err_payload,
                [
                    f"Fact upsert REJECTED: {exc}",
                    f"  rule_id:     {exc.receipt.rule_id}",
                    f"  remediation: {exc.receipt.remediation}",
                ],
                as_json=as_json,
            )
            return 1

    if fact_action == "retract":
        fact_id = getattr(ns, "fact_id", None)
        retracted = graph_store.retract_fact(
            ws_hash,
            subject_key=subject or "",
            predicate=predicate,
            fact_id=fact_id,
        )
        payload = {
            "status": "ok",
            "action": "retract",
            "workspace_hash": ws_hash,
            "retracted_count": retracted,
        }
        lines = [
            f"Retracted {retracted} fact(s) for workspace {ws_hash[:12]}",
        ]
        _render_output(payload, lines, as_json=as_json)
        return 0

    if fact_action == "as_of":
        as_of_val = getattr(ns, "as_of", None)
        as_of_ns = int(as_of_val) if as_of_val is not None else time.time_ns()
        facts = graph_store.query_facts_as_of(
            ws_hash,
            as_of_ns=as_of_ns,
            subject_key=subject,
            predicate=predicate,
        )
        cloud_egress = check_facts_air_gap(facts, workspace_root=ws_root)
        verified_text = format_verified_facts(facts)
        untrusted_text = format_untrusted_facts(facts)
        payload = {
            "status": "ok",
            "action": "as_of",
            "workspace_hash": ws_hash,
            "as_of_ns": as_of_ns,
            "count": len(facts),
            "cloud_egress_allowed": cloud_egress,
            "facts": [f.model_dump(mode="json") for f in facts],
            "verified_text": verified_text,
            "untrusted_data_block": untrusted_text,
        }
        lines = [
            f"Facts as of {as_of_ns} for workspace {ws_hash[:12]} ({len(facts)} total, cloud_egress_allowed={cloud_egress}):",
        ]
        if verified_text:
            lines.append("Verified facts:")
            lines.extend(f"  {ln}" for ln in verified_text.splitlines())
        if untrusted_text:
            lines.append("Untrusted facts:")
            lines.extend(f"  {ln}" for ln in untrusted_text.splitlines())
        if not facts:
            lines.append("  (No facts found as of timestamp)")
        _render_output(payload, lines, as_json=as_json)
        return 0

    raise ValueError(f"Unknown fact-action: {fact_action}")


def _cmd_index(ns: argparse.Namespace) -> int:
    db_path = _resolve_index_db_path(ns)
    as_json = bool(getattr(ns, "json", False))
    ws_path = Path(getattr(ns, "workspace", ".")).resolve()
    ws_root = str(ws_path)
    ws_hash = _workspace_hash_cli(ws_root)

    fts_store = SqliteFtsStore(db_path)
    graph_store = StateGraphStore(fts_store)
    try:
        fts_store.initialize()
        action = getattr(ns, "action", "")
        if action == "status":
            return _cmd_index_status(fts_store, as_json)
        if action == "compact":
            return _cmd_index_compact(fts_store, ns, ws_hash, as_json)
        if action == "evict":
            return _cmd_index_evict(fts_store, db_path, ns, as_json)
        if action == "slice":
            return _cmd_index_slice(
                fts_store, graph_store, ns, ws_path, ws_root, ws_hash, as_json
            )
        if action == "facts":
            return _cmd_index_facts(graph_store, ns, ws_root, ws_hash, as_json)
        raise ValueError(f"Unknown index action: {action}")
    finally:
        graph_store.close()
        fts_store.close()


def build_parser() -> argparse.ArgumentParser:
    """Construct the CLI argument parser for all QuadGate subcommands."""
    parser = argparse.ArgumentParser(
        prog="quadgate",
        description="Model-agnostic & harness-agnostic 4-gate discriminative control plane.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_p = subparsers.add_parser("init", help="Initialize workspace index and harness hooks.")
    init_p.add_argument(
        "--harness",
        choices=["antigravity", "claude-code", "codex", "mcp"],
        default="antigravity",
    )
    init_p.add_argument("--local", action="store_true", help="Prepare local ONNX model assets.")
    init_p.add_argument("--workspace", default=".")
    init_p.add_argument("--cartridge", default="software_engineering")
    init_p.add_argument("--force", action="store_true")
    init_p.add_argument("--json", action="store_true")

    daemon_p = subparsers.add_parser("daemon", help="Manage the persistent local kernel daemon.")
    daemon_p.add_argument("action", choices=["start", "stop", "status", "verify-status"])
    daemon_p.add_argument("--config", default="quadgate.toml")
    daemon_p.add_argument("--foreground", action="store_true")
    daemon_p.add_argument("--host", default=None)
    daemon_p.add_argument("--port", type=int, default=None)
    daemon_p.add_argument("--idle-minutes", type=int, default=None)
    daemon_p.add_argument("--workspace", default=None)
    daemon_p.add_argument("--json", action="store_true")

    cal_p = subparsers.add_parser("calibrate", help="Fit conformal calibration profile for a driver.")
    cal_p.add_argument("--driver", default="onnx_local")
    cal_p.add_argument("--dataset", default="benchmarks/calibration_gold.jsonl")
    cal_p.add_argument(
        "--method",
        choices=["temperature_scaling", "isotonic"],
        default="temperature_scaling",
    )
    cal_p.add_argument("--profile-dir", default=None)
    cal_p.add_argument("--json", action="store_true")

    status_p = subparsers.add_parser("status", help="Show active daemon, cartridge, and calibration status.")
    status_p.add_argument("--config", default="quadgate.toml")
    status_p.add_argument("--json", action="store_true")

    stats_p = subparsers.add_parser("stats", help="Show gate evaluation and promotion telemetry.")
    stats_p.add_argument("--config", default="quadgate.toml")
    stats_p.add_argument("--json", action="store_true")

    doctor_p = subparsers.add_parser("doctor", help="Run end-to-end health and latency diagnostics.")
    doctor_p.add_argument("--config", default="quadgate.toml")
    doctor_p.add_argument("--port", type=int, default=0)
    doctor_p.add_argument("--json", action="store_true")

    bench_p = subparsers.add_parser("bench", help="Run reproducible A/B benchmark suite.")
    bench_p.add_argument(
        "--suite",
        choices=[
            "coding",
            "knowledge",
            "all",
            "stress_long_context",
            "stress_tool_cache_routing",
            "stress_adversarial_resilience",
            "stress_all",
            "everything",
            "pvq",
            "pillar3",
        ],
        default="all",
    )
    bench_p.add_argument("--runs", type=int, default=1)
    bench_p.add_argument("--dry-replay", action="store_true")
    bench_p.add_argument("--live", action="store_true")
    bench_p.add_argument("--output", default="benchmarks/reports/LATEST_PROOF.md")
    bench_p.add_argument("--json", action="store_true")

    codex_p = subparsers.add_parser("exec-codex", help="Run OpenAI Codex CLI under QuadGate guards.")
    codex_p.add_argument("codex_args", nargs=argparse.REMAINDER)

    subparsers.add_parser("mcp", help="Run stdio MCP server bridge.")

    index_p = subparsers.add_parser(
        "index",
        help="Pass-0 AST index, storage hygiene, and atomic state graph.",
    )
    index_p.add_argument(
        "action",
        choices=["status", "compact", "evict", "slice", "facts"],
        help="Index operation to execute.",
    )
    index_p.add_argument("--db", default=None, help="Explicit SQLite database path for pass0.db.")
    index_p.add_argument("--home", default=None, help="QuadGate home directory override.")
    index_p.add_argument("--workspace", default=".", help="Workspace root path.")
    index_p.add_argument("--json", action="store_true", help="Emit structured JSON output.")
    index_p.add_argument("--ttl-days", type=int, default=None, help="TTL days override for eviction.")
    index_p.add_argument(
        "--trigram-mode",
        choices=["bounded", "off", "full"],
        default=None,
        help="Trigram indexing policy.",
    )
    index_p.add_argument("--pin", action="store_true", help="Pin workspace to prevent TTL eviction.")
    index_p.add_argument("--unpin", action="store_true", help="Unpin workspace to allow TTL eviction.")
    index_p.add_argument("--no-evict", action="store_true", help="Skip TTL eviction during compaction.")
    index_p.add_argument("--query", default="", help="Query string for context slicing.")
    index_p.add_argument("--budget", type=int, default=2000, help="Token budget for context slice.")
    index_p.add_argument("--max-candidates", type=int, default=32, help="Max candidates in context slice.")
    index_p.add_argument("--reindex", action="store_true", help="Force reindexing workspace before slicing.")
    index_p.add_argument(
        "--fact-action",
        choices=["query", "upsert", "retract", "as_of"],
        default="query",
        help="Fact operation to perform.",
    )
    index_p.add_argument("--subject", default=None, help="Subject key for fact operation.")
    index_p.add_argument("--predicate", default=None, help="Predicate for fact operation.")
    index_p.add_argument("--text", default=None, help="Fact text content.")
    index_p.add_argument("--source-type", default="cli", help="Source type for fact provenance.")
    index_p.add_argument("--writer-id", default="cli-user", help="Writer ID for fact provenance.")
    index_p.add_argument(
        "--trust-tier",
        choices=["tier1_verified", "tier2_internal", "tier3_untrusted_data"],
        default="tier2_internal",
        help="Trust tier for fact.",
    )
    index_p.add_argument("--reviewed", action="store_true", help="Mark fact as human reviewed.")
    index_p.add_argument("--fact-id", default=None, help="Fact ID for retraction.")
    index_p.add_argument("--as-of", type=int, default=None, help="Point-in-time timestamp (ns) for query.")
    index_p.add_argument("--fact-ttl", type=int, default=None, help="Fact TTL in seconds.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Parse CLI arguments and dispatch to the requested subcommand."""
    parser = build_parser()
    ns = parser.parse_args(list(argv) if argv is not None else None)
    if ns.command == "init":
        return asyncio.run(_cmd_init(ns))
    if ns.command == "daemon":
        if ns.action == "start":
            return _cmd_daemon_start(ns)
        if ns.action == "stop":
            return _cmd_daemon_stop(ns)
        if ns.action == "status":
            return _cmd_status(ns)
        if ns.action == "verify-status":
            return _cmd_daemon_verify_status(ns)
    if ns.command == "status":
        return _cmd_status(ns)
    if ns.command == "stats":
        return _cmd_stats(ns)
    if ns.command == "calibrate":
        return asyncio.run(_cmd_calibrate(ns))
    if ns.command == "doctor":
        return asyncio.run(_cmd_doctor(ns))
    if ns.command == "exec-codex":
        return CodexCliAdapter().run_exec_codex(list(getattr(ns, "codex_args", []) or []))
    if ns.command == "mcp":
        mcp_adapter = McpBridgeAdapter()
        try:
            return asyncio.run(mcp_adapter.serve_stdio())
        finally:
            mcp_adapter.close()
    if ns.command == "bench":
        return asyncio.run(_cmd_bench(ns))
    if ns.command == "index":
        return _cmd_index(ns)
    raise NotImplementedError(f"Unsupported command: {ns.command}")


if __name__ == "__main__":
    raise SystemExit(main())
