"""TDD unit and integration tests for Issue 002: QuadGate daemon bridge and always-on mode."""

from __future__ import annotations

import asyncio
import gc
import json
import logging
import warnings
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from quadgate.adapters.mcp_bridge import (
    DaemonAuthError,
    DaemonProtocolError,
    DaemonUnavailableError,
    McpBridgeAdapter,
    resolve_daemon_token,
    resolve_daemon_url,
)
from quadgate.contracts import GateType, GateVerdict, VerdictAction
from quadgate.kernel.daemon import DaemonConfig, QuadGateDaemon
from quadgate.kernel.gates import GateEngine, load_cartridge


@pytest.fixture(autouse=True)
def _isolate_quadgate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Ensure every test is 100% hermetic from host ~/.quadgate state and cloud drivers."""
    monkeypatch.setenv("QUADGATE_HOME", str(tmp_path / "_isolated_home"))
    monkeypatch.delenv("QUADGATE_DAEMON_URL", raising=False)
    monkeypatch.delenv("QUADGATE_DAEMON_PORT", raising=False)
    monkeypatch.delenv("QUADGATE_DAEMON_HOST", raising=False)
    monkeypatch.delenv("QUADGATE_DAEMON_TOKEN", raising=False)
    monkeypatch.delenv("QUADGATE_TOKEN_PATH", raising=False)
    monkeypatch.delenv("QUADGATE_STATE_PATH", raising=False)


def test_parse_event_preserves_value_error_contract() -> None:
    """parse_event and field coercers raise ValueError consistently across invalid shapes."""
    adapter = McpBridgeAdapter()
    try:
        with pytest.raises(ValueError, match="MCP payload must be a JSON object"):
            adapter.parse_event(GateType.INTAKE, ["not-a-dict"])  # type: ignore[arg-type]

        with pytest.raises(ValueError, match="must be a string"):
            adapter.parse_event(GateType.INTAKE, {"prompt_text": 123})

        with pytest.raises(ValueError, match="must be an integer"):
            adapter.parse_event(GateType.INTAKE, {"prompt_text": "ok", "turn_index": True})

        with pytest.raises(ValueError, match="must be a boolean"):
            adapter.parse_event(GateType.INTAKE, {"prompt_text": "ok", "bypass_gates": "yes"})

        with pytest.raises(ValueError, match="must be a list of strings"):
            adapter.parse_event(GateType.FIREWALL, {"touched_files": 42})

        with pytest.raises(ValueError, match="Elements of 'touched_files' must be strings"):
            adapter.parse_event(GateType.FIREWALL, {"touched_files": ["ok.py", 99]})
    finally:
        adapter.close()


def test_daemon_config_permits_zero_idle_and_rejects_negative() -> None:
    """DaemonConfig permits idle_shutdown_minutes = 0 (always-on) and rejects negative."""
    cfg_zero = DaemonConfig(idle_shutdown_minutes=0)
    assert cfg_zero.idle_shutdown_minutes == 0

    cfg_default = DaemonConfig()
    assert cfg_default.idle_shutdown_minutes == 30

    with pytest.raises(ValidationError):
        DaemonConfig(idle_shutdown_minutes=-1)


def test_daemon_preserves_explicit_idle_timeout_seconds_validation_and_override() -> None:
    """Explicit idle_timeout_seconds <= 0 raises ValueError; > 0 overrides config cleanly."""
    with pytest.raises(ValueError, match="idle_timeout_seconds must be > 0"):
        QuadGateDaemon(
            DaemonConfig(idle_shutdown_minutes=0),
            idle_timeout_seconds=0,
        )

    with pytest.raises(ValueError, match="idle_timeout_seconds must be > 0"):
        QuadGateDaemon(
            DaemonConfig(idle_shutdown_minutes=0),
            idle_timeout_seconds=-5.0,
        )

    overridden = QuadGateDaemon(
        DaemonConfig(idle_shutdown_minutes=0),
        idle_timeout_seconds=0.25,
    )
    assert overridden._idle_timeout_seconds == 0.25


async def test_daemon_always_on_from_toml_and_end_to_end_bridge(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """QuadGateDaemon with idle_shutdown_minutes=0 stays running and serves McpBridgeAdapter."""
    qg_home = tmp_path / "omni_qg_home"
    monkeypatch.setenv("QUADGATE_HOME", str(qg_home))

    toml_file = tmp_path / "quadgate.toml"
    toml_file.write_text(
        "[daemon]\nhost = \"127.0.0.1\"\nport = 0\nidle_shutdown_minutes = 0\n",
        encoding="utf-8",
    )

    ws = tmp_path / "repo"
    ws.mkdir()
    (ws / "service.py").write_text("def ping() -> str:\n    return 'pong'\n", encoding="utf-8")

    daemon = QuadGateDaemon.from_toml(toml_file, home_dir=qg_home)
    assert daemon.config.idle_shutdown_minutes == 0
    assert daemon._idle_timeout_seconds == 0.0

    await daemon.start()
    try:
        assert daemon.is_running
        assert daemon._idle_task is None
        # Direct invocation of watchdog loop is also a safe no-op when always-on.
        await daemon._idle_monitor_loop()
        assert daemon.is_running

        with warnings.catch_warnings(record=True) as caught_warnings:
            warnings.simplefilter("always", ResourceWarning)

            # Default zero-arg McpBridgeAdapter discovers daemon.json + run.token in QUADGATE_HOME.
            adapter = McpBridgeAdapter()
            assert adapter.daemon_url == daemon.base_url
            assert adapter.daemon_token == daemon.auth_token

            # 1. quadgate_context_sieve
            resp_sieve = await adapter.handle_rpc_request(
                {
                    "jsonrpc": "2.0",
                    "id": "req-1",
                    "method": "tools/call",
                    "params": {
                        "name": "quadgate_context_sieve",
                        "arguments": {
                            "prompt_text": "Update ping in service.py",
                            "workspace_root": str(ws),
                            "turn_index": 1,
                            "session_id": "sess-persist-1",
                        },
                    },
                }
            )
            assert resp_sieve is not None
            assert resp_sieve["result"]["isError"] is False
            data_sieve = json.loads(resp_sieve["result"]["content"][0]["text"])
            assert data_sieve["action"] in {"allow", "augment"}
            assert len(adapter._engine_cache) == 0

            stats1: dict[str, Any] = await daemon.stats()
            assert stats1["total_requests"] == 1
            assert stats1["gate_breakdown"]["intake"] == 1

            # 2. quadgate_verify_mutation (with subagent_model triggering Gate 2 + Gate 3)
            resp_mutation = await adapter.handle_rpc_request(
                {
                    "jsonrpc": "2.0",
                    "id": "req-2",
                    "method": "tools/call",
                    "params": {
                        "name": "quadgate_verify_mutation",
                        "arguments": {
                            "tool_name": "invoke_subagent",
                            "tool_args": {"brief": "Add docstring comment in service.py"},
                            "touched_files": ["service.py"],
                            "subagent_model": "pro",
                            "workspace_root": str(ws),
                            "session_id": "sess-persist-1",
                        },
                    },
                }
            )
            assert resp_mutation is not None
            assert resp_mutation["result"]["isError"] is False
            data_mutation = json.loads(resp_mutation["result"]["content"][0]["text"])
            assert data_mutation["allowed"] is True

            stats2: dict[str, Any] = await daemon.stats()
            assert stats2["total_requests"] == 3
            assert stats2["gate_breakdown"]["firewall"] == 1
            assert stats2["gate_breakdown"]["subagent_governor"] == 1

            # 3. quadgate_audit_completion
            resp_audit = await adapter.handle_rpc_request(
                {
                    "jsonrpc": "2.0",
                    "id": "req-3",
                    "method": "tools/call",
                    "params": {
                        "name": "quadgate_audit_completion",
                        "arguments": {
                            "prompt_text": "Implement ping in service.py",
                            "touched_files": ["service.py"],
                            "workspace_root": str(ws),
                            "session_id": "sess-persist-1",
                        },
                    },
                }
            )
            assert resp_audit is not None
            assert resp_audit["result"]["isError"] is False
            data_audit = json.loads(resp_audit["result"]["content"][0]["text"])
            assert data_audit["passed"] is True

            stats3: dict[str, Any] = await daemon.stats()
            assert stats3["total_requests"] == 4
            assert stats3["gate_breakdown"]["stop_audit"] == 1
            assert len(adapter._engine_cache) == 0

            await adapter.aclose()
            await asyncio.sleep(0)
            gc.collect()

        resource_warnings = [w for w in caught_warnings if issubclass(w.category, ResourceWarning)]
        assert resource_warnings == []
    finally:
        await daemon.stop()
    assert not daemon.is_running


async def test_mcp_bridge_preserves_401_and_403_auth_errors_without_memory_fallback(
    tmp_path: Path,
) -> None:
    """Invalid daemon tokens raise DaemonAuthError instead of falling back to :memory:."""
    ws = tmp_path / "repo"
    ws.mkdir()
    (ws / "app.py").write_text("def ok() -> bool:\n    return True\n", encoding="utf-8")

    daemon = QuadGateDaemon(
        DaemonConfig(host="127.0.0.1", port=0, idle_shutdown_minutes=0),
        home_dir=tmp_path / "qg_auth_home",
    )
    await daemon.start()
    try:
        # Even with fallback_mode=True, HTTP 401 from wrong token MUST NOT fall back to :memory:
        bad_adapter = McpBridgeAdapter(
            daemon_url=daemon.base_url,
            daemon_token="wrong-secret-token",
            fallback_mode=True,
        )
        with pytest.raises(DaemonAuthError) as exc_401:
            await bad_adapter._run_context_sieve(
                {"prompt_text": "Inspect app.py", "workspace_root": str(ws)}
            )
        assert exc_401.value.status_code == 401
        assert len(bad_adapter._engine_cache) == 0

        rpc_401 = await bad_adapter.handle_rpc_request(
            {
                "jsonrpc": "2.0",
                "id": "auth-401",
                "method": "tools/call",
                "params": {
                    "name": "quadgate_context_sieve",
                    "arguments": {"prompt_text": "Inspect app.py", "workspace_root": str(ws)},
                },
            }
        )
        assert rpc_401 is not None
        assert rpc_401["result"]["isError"] is True
        assert "HTTP 401" in rpc_401["result"]["content"][0]["text"]
        assert len(bad_adapter._engine_cache) == 0
        bad_adapter.close()
    finally:
        await daemon.stop()

    # HTTP 403 via injected transport also raises DaemonAuthError without fallback
    async def forbidden_transport(
        method: str,
        url: str,
        headers: dict[str, str],
        json: dict[str, Any],
    ) -> tuple[int, dict[str, str]]:
        del method, url, headers, json
        return 403, {"error": "Forbidden scope"}

    adapter_403 = McpBridgeAdapter(
        daemon_url="http://127.0.0.1:9999",
        daemon_token="scoped-token",
        http_client=forbidden_transport,
        fallback_mode=True,
    )
    with pytest.raises(DaemonAuthError) as exc_403:
        await adapter_403._run_audit_completion({"workspace_root": str(ws)})
    assert exc_403.value.status_code == 403
    assert len(adapter_403._engine_cache) == 0
    adapter_403.close()


async def test_mcp_bridge_protocol_error_not_swallowed(tmp_path: Path) -> None:
    """HTTP 400 from daemon raises DaemonProtocolError instead of silent fallback."""

    async def bad_request_transport(
        method: str,
        url: str,
        headers: dict[str, str],
        json: dict[str, Any],
    ) -> tuple[int, dict[str, str]]:
        del method, url, headers, json
        return 400, {"error": "Invalid GateEvent"}

    adapter = McpBridgeAdapter(
        daemon_url="http://127.0.0.1:9999",
        daemon_token="tok",
        http_client=bad_request_transport,
        fallback_mode=True,
    )
    with pytest.raises(DaemonProtocolError, match="HTTP 400"):
        await adapter._run_context_sieve(
            {"prompt_text": "Check protocol", "workspace_root": str(tmp_path)}
        )
    assert len(adapter._engine_cache) == 0
    adapter.close()


async def test_mcp_bridge_injectable_http_client(tmp_path: Path) -> None:
    """McpBridgeAdapter supports an injectable HTTP transport for deterministic AFK tests."""
    captured_calls: list[dict[str, Any]] = []

    async def mock_transport(
        method: str,
        url: str,
        headers: dict[str, str],
        json: dict[str, Any],
    ) -> dict[str, Any]:
        captured_calls.append({"method": method, "url": url, "headers": headers, "json": json})
        verdict = GateVerdict(
            action=VerdictAction.ALLOW,
            gate=GateType(json["gate"]),
            latency_ms=0.5,
        )
        return verdict.model_dump(mode="json")

    adapter = McpBridgeAdapter(
        daemon_url="http://127.0.0.1:9999",
        daemon_token="test-secret-token",
        http_client=mock_transport,
    )

    resp = await adapter.handle_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": "afk-1",
            "method": "tools/call",
            "params": {
                "name": "quadgate_context_sieve",
                "arguments": {
                    "prompt_text": "Refactor router in app.py",
                    "workspace_root": str(tmp_path),
                },
            },
        }
    )
    assert resp is not None
    assert resp["result"]["isError"] is False

    assert len(captured_calls) == 1
    call = captured_calls[0]
    assert call["method"] == "POST"
    assert call["url"] == "http://127.0.0.1:9999/v1/evaluate"
    assert call["headers"]["Authorization"] == "Bearer test-secret-token"
    assert call["json"]["gate"] == "intake"
    assert call["json"]["prompt_text"] == "Refactor router in app.py"

    adapter.close()


async def test_mcp_bridge_graceful_local_fallback_logs_warning_and_strict_mode_fails(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """When daemon is unreachable, fallback_mode=True logs a warning and falls back; False fails."""
    ws = tmp_path / "repo"
    ws.mkdir()
    (ws / "mod.py").write_text("def run() -> None: pass\n", encoding="utf-8")

    async def unreachable_transport(
        method: str,
        url: str,
        headers: dict[str, str],
        json: dict[str, Any],
    ) -> dict[str, Any]:
        del method, url, headers, json
        raise ConnectionRefusedError("Daemon socket refused connection")

    # 1. Fallback mode enabled: logs WARNING and falls back to local GateEngine
    adapter_fallback = McpBridgeAdapter(
        daemon_url="http://127.0.0.1:59998",
        daemon_token="tok",
        http_client=unreachable_transport,
        fallback_mode=True,
    )
    with caplog.at_level(logging.WARNING, logger="quadgate.adapters.mcp_bridge"):
        resp = await adapter_fallback.handle_rpc_request(
            {
                "jsonrpc": "2.0",
                "id": "fb-1",
                "method": "tools/call",
                "params": {
                    "name": "quadgate_context_sieve",
                    "arguments": {
                        "prompt_text": "Inspect mod.py",
                        "workspace_root": str(ws),
                    },
                },
            }
        )
    assert resp is not None
    assert resp["result"]["isError"] is False
    assert any(
        "http://127.0.0.1:59998" in rec.message and "falling back" in rec.message
        for rec in caplog.records
    )
    adapter_fallback.close()

    # 2. Fallback mode disabled: raises DaemonUnavailableError / returns JSON-RPC isError=True
    adapter_strict = McpBridgeAdapter(
        daemon_url="http://127.0.0.1:59998",
        daemon_token="tok",
        http_client=unreachable_transport,
        fallback_mode=False,
    )
    with pytest.raises(DaemonUnavailableError):
        await adapter_strict._run_context_sieve(
            {"prompt_text": "Inspect mod.py", "workspace_root": str(ws)}
        )

    resp_err = await adapter_strict.handle_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": "strict-1",
            "method": "tools/call",
            "params": {
                "name": "quadgate_context_sieve",
                "arguments": {
                    "prompt_text": "Inspect mod.py",
                    "workspace_root": str(ws),
                },
            },
        }
    )
    assert resp_err is not None
    assert resp_err["result"]["isError"] is True
    adapter_strict.close()


async def test_mcp_bridge_injected_gate_engine_bypasses_daemon(tmp_path: Path) -> None:
    """When an in-process gate_engine is explicitly injected, daemon HTTP routing is bypassed."""
    cartridge = load_cartridge("software_engineering")
    engine = GateEngine(cartridge=cartridge)

    adapter = McpBridgeAdapter(
        gate_engine=engine,
        daemon_url="http://127.0.0.1:59997",
        fallback_mode=False,
    )

    resp = await adapter.handle_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": "eng-1",
            "method": "tools/call",
            "params": {
                "name": "quadgate_verify_mutation",
                "arguments": {
                    "tool_name": "Edit",
                    "tool_args": {"file_path": "test.py", "new_string": "x = 1"},
                    "workspace_root": str(tmp_path),
                },
            },
        }
    )
    assert resp is not None
    assert resp["result"]["isError"] is False
    adapter.close()


def test_resolve_daemon_url_and_token_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Verify URL and token resolution from args, env, daemon.json, and disk."""
    assert resolve_daemon_url("http://custom:1234/") == "http://custom:1234"

    monkeypatch.setenv("QUADGATE_DAEMON_URL", "http://env-host:5678/")
    assert resolve_daemon_url() == "http://env-host:5678"

    monkeypatch.delenv("QUADGATE_DAEMON_URL", raising=False)
    monkeypatch.setenv("QUADGATE_DAEMON_PORT", "9090")
    monkeypatch.setenv("QUADGATE_DAEMON_HOST", "127.0.0.2")
    assert resolve_daemon_url() == "http://127.0.0.2:9090"

    monkeypatch.delenv("QUADGATE_DAEMON_PORT", raising=False)
    monkeypatch.delenv("QUADGATE_DAEMON_HOST", raising=False)
    state_file = tmp_path / "daemon.json"
    state_file.write_text(
        json.dumps({"host": "0.0.0.0", "port": 18787}),
        encoding="utf-8",
    )
    assert resolve_daemon_url(state_path=state_file) == "http://127.0.0.1:18787"

    assert resolve_daemon_token("my-token") == "my-token"

    monkeypatch.setenv("QUADGATE_DAEMON_TOKEN", "env-token-xyz")
    assert resolve_daemon_token() == "env-token-xyz"

    monkeypatch.delenv("QUADGATE_DAEMON_TOKEN", raising=False)
    token_file = tmp_path / "run.token"
    token_file.write_text("disk-token-abc\n", encoding="utf-8")
    assert resolve_daemon_token(token_path=token_file) == "disk-token-abc"
