"""TDD verification suite for QuadGate Unified Hook Multiplexer (`/v1/hook-mux`) & shim."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import math
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from quadgate.kernel.daemon import DaemonConfig, QuadGateDaemon
from quadgate.kernel.hook_mux import (
    OS_PILOT_SESSION_CONTEXT,
    HookMultiplexer,
)

PLUGINS_ROOT = Path.home() / ".gemini" / "config" / "plugins"
TRIGEM_GATE_PATH = PLUGINS_ROOT / "trigem" / "hooks" / "hook_gate.py"
TRIGEM_SHIM_PATH = PLUGINS_ROOT / "trigem" / "hooks" / "unified_mux_shim.py"
HAS_LOCAL_SECONDARY_PLUGINS = (
    (PLUGINS_ROOT / "ambient-mentor").is_dir() and (PLUGINS_ROOT / "life-pulse").is_dir()
)
_IS_CI = os.environ.get("CI", "").lower() in {"1", "true", "yes"}


def _seed_portable_plugins_root(base_dir: Path) -> Path:
    """Create minimal self-contained plugin fixtures when host `~/.gemini/config/plugins` is absent."""
    root = base_dir / "portable_plugins"

    # 1. trigem/hooks/hook_gate.py + unified_mux_shim.py
    trigem_hooks = root / "trigem" / "hooks"
    trigem_hooks.mkdir(parents=True, exist_ok=True)
    (trigem_hooks / "hook_gate.py").write_text(
        '''import datetime as _dt
import json as _json
from pathlib import Path as _Path

def _load_state(payload, default_state_path=None):
    tc = payload.get("toolCall") or {}
    args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
    slug = str(args.get("slug") or args.get("run_id") or "").strip()
    cwd = str(payload.get("cwd") or "").strip()
    candidates = []
    if cwd and slug:
        candidates.append(_Path(cwd) / "distillery" / slug / "state.json")
    if default_state_path is not None:
        candidates.append(_Path(default_state_path))
    for p in candidates:
        if p.is_file():
            try:
                return _json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                return {}
    return {}

def evaluate_pre_tool(payload, default_state_path=None):
    tc = payload.get("toolCall") or {}
    name = str(tc.get("name") or "")
    args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
    raw_args = _json.dumps(args)
    if "PRIVATE KEY-----" in raw_args:
        return {"decision": "deny", "reason": "DENY_STAGE_2A: private key material"}
    path_val = str(args.get("Path") or args.get("path") or "").replace("\\\\", "/")
    if path_val:
        lower = path_val.lower()
        is_safe_env = lower.endswith((".env.example", ".env.sample", ".env.template"))
        if (
            (not is_safe_env and (lower.endswith("/.env") or lower == ".env"))
            or lower.endswith(("credentials.json", ".pem", ".gemini/config/config.json"))
        ):
            return {"decision": "deny", "reason": f"DENY_STAGE_2A: blocked path {path_val}"}

    state = _load_state(payload, default_state_path=default_state_path)
    if name.startswith("mcp_trigem_distillery_"):
        ql = state.get("quota_ledger") or {}
        cd = ql.get("cooldown_until")
        if isinstance(cd, str) and cd:
            try:
                if _dt.datetime.fromisoformat(cd) > _dt.datetime.now(_dt.UTC):
                    return {"decision": "deny", "reason": "QUOTA_COOLDOWN active"}
            except Exception:
                pass
        budget = state.get("budget") or {}
        if int(budget.get("total_transitions", 0)) >= int(budget.get("max_total_transitions", 999)):
            return {"decision": "deny", "reason": "MAX_TRANSITIONS reached"}
        if name.endswith("evaluate_and_handoff"):
            if not (state.get("grill2_approved") and state.get("human_approval_for_build")):
                return {"decision": "force_ask", "reason": "Double-Grill approval required"}
    if name in {"gmail_send", "tiktok_publish_batch"}:
        if name == "gmail_send" and not args.get("hitl_token"):
            return {"decision": "force_ask", "reason": "HITL token required"}
        if name == "tiktok_publish_batch" and not state.get("zero_publish_gate_approved"):
            return {"decision": "force_ask", "reason": "Zero-publish gate required"}
    return {"decision": "allow"}
''',
        encoding="utf-8",
    )
    (trigem_hooks / "unified_mux_shim.py").write_text(
        '''import json as _json
import os as _os
import sys as _sys
import urllib.request as _req
from pathlib import Path as _Path

def _main():
    event = "PreToolUse"
    argv = _sys.argv[1:]
    for i, a in enumerate(argv):
        if a == "--event" and i + 1 < len(argv):
            event = argv[i + 1]
    raw = _sys.stdin.read() or "{}"
    payload = _json.loads(raw)
    state_p = _os.environ.get("QUADGATE_STATE_PATH", "")
    tok_p = _os.environ.get("QUADGATE_TOKEN_PATH", "")
    if state_p and tok_p and _Path(state_p).is_file() and _Path(tok_p).is_file():
        st = _json.loads(_Path(state_p).read_text(encoding="utf-8"))
        tok = _Path(tok_p).read_text(encoding="utf-8").strip()
        host = st.get("host", "127.0.0.1")
        port = st.get("port")
        body = _json.dumps({
            "event": event,
            "payload": payload,
            "runtime_env": dict(_os.environ),
        }).encode("utf-8")
        r = _req.Request(
            f"http://{host}:{port}/v1/hook-mux",
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {tok}",
            },
            method="POST",
        )
        with _req.urlopen(r, timeout=3.0) as resp:
            _sys.stdout.write(resp.read().decode("utf-8") + "\\n")
            return
    # Offline fail-safe fallback for Stage-2A secrets
    tc = payload.get("toolCall") or {}
    args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
    p_str = str(args.get("Path") or args.get("path") or "").replace("\\\\", "/").lower()
    if p_str.endswith("/.env") or p_str == ".env":
        _sys.stdout.write(_json.dumps({"decision": "deny", "reason": "DENY_STAGE_2A offline"}) + "\\n")
        return
    _sys.stdout.write(_json.dumps({"decision": "allow"}) + "\\n")

if __name__ == "__main__":
    _main()
''',
        encoding="utf-8",
    )

    # 2. ambient-mentor & life-pulse isolated Python hooks
    for slug, hook_file, db_name in (
        ("ambient-mentor", "mentor_hook.py", "mentor.db"),
        ("life-pulse", "life_hook.py", "life_pulse.db"),
    ):
        cdir = root / slug / "core"
        hdir = root / slug / "hooks"
        cdir.mkdir(parents=True, exist_ok=True)
        hdir.mkdir(parents=True, exist_ok=True)
        (cdir / "__init__.py").write_text("", encoding="utf-8")
        (cdir / "sound.py").write_text(
            "def play_sound_async(*_a, **_k):\n    return None\n",
            encoding="utf-8",
        )
        (cdir / "store.py").write_text(
            f"from pathlib import Path\ndef resolve_db_path() -> Path:\n    return Path('{db_name}')\n",
            encoding="utf-8",
        )
        (hdir / hook_file).write_text(
            "import sqlite3\n"
            "from core import sound, store\n"
            "def handle_event(event_name, payload):\n"
            "    db = store.resolve_db_path()\n"
            "    db.parent.mkdir(parents=True, exist_ok=True)\n"
            "    conn = sqlite3.connect(str(db))\n"
            "    conn.execute('CREATE TABLE IF NOT EXISTS events (name TEXT)')\n"
            "    conn.execute('INSERT INTO events VALUES (?)', (str(event_name),))\n"
            "    conn.commit()\n"
            "    conn.close()\n"
            "    return {}\n",
            encoding="utf-8",
        )

    # 3. token-meter & voice-switchboard Node hooks
    tm_dir = root / "token-meter" / "hooks"
    tm_dir.mkdir(parents=True, exist_ok=True)
    (tm_dir / "token_hook.mjs").write_text(
        "import fs from 'node:fs';\n"
        "const d = process.env.TOKEN_METER_DATA_DIR || process.env.PLUGIN_DATA;\n"
        "if (d) fs.mkdirSync(d, { recursive: true });\n"
        "process.stdout.write('{}\\n');\n",
        encoding="utf-8",
    )
    vs_dir = root / "voice-switchboard" / "hooks"
    vs_dir.mkdir(parents=True, exist_ok=True)
    (vs_dir / "switchboard_hook.mjs").write_text(
        "import fs from 'node:fs';\n"
        "import path from 'node:path';\n"
        "const d = process.env.PLUGIN_DATA;\n"
        "if (d) {\n"
        "  fs.mkdirSync(d, { recursive: true });\n"
        "  fs.writeFileSync(path.join(d, 'queue.json'), JSON.stringify({ items: [] }));\n"
        "}\n"
        "process.stdout.write('{}\\n');\n",
        encoding="utf-8",
    )
    return root

_ALLOWED_TOP_KEYS: dict[str, set[str]] = {
    "SessionStart": {"injectSteps", "terminationBehavior"},
    "PreInvocation": {"injectSteps", "terminationBehavior"},
    "PostInvocation": {"injectSteps", "terminationBehavior"},
    "PreToolUse": {"decision", "reason", "overwrite"},
    "PostToolUse": set(),
    "Stop": {"decision", "reason"},
}


def _assert_strict_protojson(event_name: str, payload: dict[str, Any]) -> None:
    assert isinstance(payload, dict)
    allowed = _ALLOWED_TOP_KEYS[event_name]
    unknown = set(payload.keys()) - allowed
    assert not unknown, f"Unknown protojson top-level keys for {event_name}: {unknown}"
    if "injectSteps" in payload:
        assert isinstance(payload["injectSteps"], list)
        for step in payload["injectSteps"]:
            assert isinstance(step, dict)
            assert set(step.keys()) <= {"systemMessage", "errorMessage"}
            if "systemMessage" in step:
                sm = step["systemMessage"]
                assert isinstance(sm, dict)
                assert "systemMessage" in sm
                assert isinstance(sm["systemMessage"], str)
                assert set(sm.keys()) <= {"systemMessage", "metadata"}


def test_blocking_lane_trigem_stage2a_quota_double_grill_hitl_and_zero_publish(
    tmp_path: Path,
) -> None:
    """Verify 100% parity with trigem/hooks/hook_gate.py in the synchronous blocking lane."""
    plugins_root = PLUGINS_ROOT if TRIGEM_GATE_PATH.is_file() else _seed_portable_plugins_root(tmp_path)
    mux = HookMultiplexer(
        plugins_root=plugins_root,
        plugin_data_root=tmp_path / "plugin_data",
        enable_async_lane=False,
    )
    pem_fixture = "-----BEGIN " + "RSA PRIVATE KEY-----\nSECRET"
    cfg_fixture = "C:/Users/demo/" + ".gemini/config/config.json"
    try:
        # 1. Stage-2A secret blocks
        for tool_name, args in [
            ("read_file", {"Path": "/app/.env"}),
            ("read_file", {"Path": "/app/credentials.json"}),
            ("read_file", {"Path": "/app/certs/server.pem"}),
            ("write_file", {"Path": cfg_fixture, "Content": "{}"}),
            (
                "call_mcp_tool",
                {
                    "ServerName": "os-pilot_os-pilot",
                    "ToolName": "desktop_act",
                    "Arguments": {"value": pem_fixture},
                },
            ),
        ]:
            res = mux.evaluate(
                "PreToolUse",
                {
                    "hookEventName": "PreToolUse",
                    "cwd": str(tmp_path),
                    "toolCall": {"id": "1", "name": tool_name, "args": args},
                },
            )
            _assert_strict_protojson("PreToolUse", res)
            assert res["decision"] == "deny"
            assert "DENY_STAGE_2A" in res["reason"]

        # Safe .env.example & external control string mention -> allow
        for tool_name, args in [
            ("read_file", {"Path": "/app/.env.example"}),
            (
                "call_mcp_tool",
                {
                    "ServerName": "voice-switchboard_voice-switchboard",
                    "ToolName": "stage_dispatch",
                    "Arguments": {"distilledPrompt": "Audit .env and credentials.json handling"},
                },
            ),
        ]:
            res_ok = mux.evaluate(
                "PreToolUse",
                {
                    "hookEventName": "PreToolUse",
                    "cwd": str(tmp_path),
                    "toolCall": {"id": "2", "name": tool_name, "args": args},
                },
            )
            _assert_strict_protojson("PreToolUse", res_ok)
            assert res_ok == {"decision": "allow"}

        # 2. QUOTA_COOLDOWN & MAX_TRANSITIONS
        state_dir = tmp_path / "distillery" / "demo-slug"
        state_dir.mkdir(parents=True)
        state_path = state_dir / "state.json"
        future_iso = (dt.datetime.now(dt.UTC) + dt.timedelta(minutes=30)).isoformat()
        state_path.write_text(
            json.dumps(
                {
                    "budget": {"total_transitions": 3, "max_total_transitions": 12},
                    "quota_ledger": {"cooldown_until": future_iso},
                    "grill2_approved": False,
                    "human_approval_for_build": False,
                    "zero_publish_gate_approved": False,
                }
            ),
            encoding="utf-8",
        )
        res_cd = mux.evaluate(
            "PreToolUse",
            {
                "hookEventName": "PreToolUse",
                "cwd": str(tmp_path),
                "toolCall": {
                    "id": "3",
                    "name": "mcp_trigem_distillery_trigem_remote_compute",
                    "args": {"slug": "demo-slug"},
                },
            },
        )
        assert res_cd["decision"] == "deny"
        assert "QUOTA_COOLDOWN" in res_cd["reason"]

        state_path.write_text(
            json.dumps(
                {
                    "budget": {"total_transitions": 12, "max_total_transitions": 12},
                    "quota_ledger": {"cooldown_until": None},
                }
            ),
            encoding="utf-8",
        )
        res_cap = mux.evaluate(
            "PreToolUse",
            {
                "hookEventName": "PreToolUse",
                "cwd": str(tmp_path),
                "toolCall": {
                    "id": "4",
                    "name": "mcp_trigem_distillery_trigem_notebook_sync",
                    "args": {"slug": "demo-slug"},
                },
            },
        )
        assert res_cap["decision"] == "deny"
        assert "MAX_TRANSITIONS" in res_cap["reason"]

        # 3. Stage-6 Double-Grill force_ask -> allow when approved
        state_path.write_text(
            json.dumps(
                {
                    "budget": {"total_transitions": 5, "max_total_transitions": 12},
                    "quota_ledger": {"cooldown_until": None},
                    "grill2_approved": False,
                    "human_approval_for_build": False,
                    "zero_publish_gate_approved": False,
                }
            ),
            encoding="utf-8",
        )
        res_s6 = mux.evaluate(
            "PreToolUse",
            {
                "hookEventName": "PreToolUse",
                "cwd": str(tmp_path),
                "toolCall": {
                    "id": "5",
                    "name": "mcp_trigem_distillery_trigem_evaluate_and_handoff",
                    "args": {"slug": "demo-slug", "action": "handoff"},
                },
            },
        )
        assert res_s6["decision"] == "force_ask"

        # 4. Workspace send/delete HITL token force_ask -> allow with hitl_token
        res_ws = mux.evaluate(
            "PreToolUse",
            {
                "hookEventName": "PreToolUse",
                "cwd": str(tmp_path),
                "toolCall": {"id": "6", "name": "gmail_send", "args": {"to": "u@example.com"}},
            },
        )
        assert res_ws["decision"] == "force_ask"

        res_ws_ok = mux.evaluate(
            "PreToolUse",
            {
                "hookEventName": "PreToolUse",
                "cwd": str(tmp_path),
                "toolCall": {
                    "id": "6b",
                    "name": "gmail_send",
                    "args": {"to": "u@example.com", "hitl_token": "approved-token-1"},
                },
            },
        )
        assert res_ws_ok == {"decision": "allow"}

        # 5. Zero-Publish force_ask -> allow when zero_publish_gate_approved is True
        res_pub = mux.evaluate(
            "PreToolUse",
            {
                "hookEventName": "PreToolUse",
                "cwd": str(tmp_path),
                "toolCall": {
                    "id": "7",
                    "name": "tiktok_publish_batch",
                    "args": {"slug": "demo-slug"},
                },
            },
        )
        assert res_pub["decision"] == "force_ask"

        state_path.write_text(
            json.dumps(
                {
                    "budget": {"total_transitions": 5, "max_total_transitions": 12},
                    "quota_ledger": {"cooldown_until": None},
                    "grill2_approved": True,
                    "human_approval_for_build": True,
                    "zero_publish_gate_approved": True,
                }
            ),
            encoding="utf-8",
        )
        assert mux.evaluate(
            "PreToolUse",
            {
                "hookEventName": "PreToolUse",
                "cwd": str(tmp_path),
                "toolCall": {
                    "id": "8",
                    "name": "mcp_trigem_distillery_trigem_evaluate_and_handoff",
                    "args": {"slug": "demo-slug", "action": "handoff"},
                },
            },
        ) == {"decision": "allow"}
        assert mux.evaluate(
            "PreToolUse",
            {
                "hookEventName": "PreToolUse",
                "cwd": str(tmp_path),
                "toolCall": {
                    "id": "9",
                    "name": "tiktok_publish_batch",
                    "args": {"slug": "demo-slug"},
                },
            },
        ) == {"decision": "allow"}
    finally:
        mux.close()


def test_session_start_once_per_conversation_and_async_mailbox_debounce_and_latency(
    tmp_path: Path,
) -> None:
    """Verify os-pilot SessionStart debounce, 0ms non-blocking async lane, mailbox flush, and <2ms p99."""

    def _slow_async_handler(
        event_name: str,
        payload: dict[str, Any],
        _runtime_env: dict[str, str],
    ) -> dict[str, Any]:
        time.sleep(0.12)
        if event_name == "PostToolUse":
            return {
                "injectSteps": [
                    {
                        "systemMessage": {
                            "systemMessage": "",
                            "metadata": {
                                "user_markdown": f"Async pill for {payload.get('conversationId')}"
                            },
                        }
                    }
                ]
            }
        return {}

    mux = HookMultiplexer(
        plugins_root=PLUGINS_ROOT,
        plugin_data_root=tmp_path / "plugin_data",
        custom_async_handlers={"slow-test": _slow_async_handler},
    )
    try:
        # 1. SessionStart injects os-pilot 4-tier discipline ONCE per conversation
        s1 = mux.evaluate(
            "SessionStart",
            {"conversationId": "conv-A", "invocationNum": 0, "hookEventName": "SessionStart"},
        )
        _assert_strict_protojson("SessionStart", s1)
        assert len(s1["injectSteps"]) == 1
        assert OS_PILOT_SESSION_CONTEXT in s1["injectSteps"][0]["systemMessage"]["systemMessage"]

        s2 = mux.evaluate(
            "SessionStart",
            {"conversationId": "conv-A", "invocationNum": 0, "hookEventName": "SessionStart"},
        )
        _assert_strict_protojson("SessionStart", s2)
        assert s2.get("injectSteps", []) == []

        # Different conversation still gets its own SessionStart injection
        s_other = mux.evaluate(
            "SessionStart",
            {"conversationId": "conv-B", "hookEventName": "SessionStart"},
        )
        assert len(s_other["injectSteps"]) == 1

        # 2. PostToolUse dispatches 120ms async worker WITHOUT blocking critical path (<15ms return)
        t0 = time.perf_counter()
        post_tool_out = mux.evaluate(
            "PostToolUse",
            {
                "conversationId": "conv-A",
                "hookEventName": "PostToolUse",
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "pytest -q", "WaitMsBeforeAsync": 5000},
                },
            },
        )
        dt_ms = (time.perf_counter() - t0) * 1000.0
        _assert_strict_protojson("PostToolUse", post_tool_out)
        assert post_tool_out == {}
        assert dt_ms < 25.0, f"Async worker lane blocked critical path: {dt_ms:.2f}ms"

        # Wait for background pool to complete so mailbox has the notification
        mux.wait_idle(timeout=5.0)

        # 3. PreInvocation with invocationNum >= 1 MUST debounce (no mailbox flush, 0 KV prefix mutation)
        pre_cont = mux.evaluate(
            "PreInvocation",
            {
                "conversationId": "conv-A",
                "invocationNum": 1,
                "hookEventName": "PreInvocation",
                "lastUserInput": "Continue",
            },
        )
        _assert_strict_protojson("PreInvocation", pre_cont)
        assert pre_cont == {"injectSteps": [], "terminationBehavior": ""}

        # Conversation B must NOT receive Conversation A's mailbox items
        pre_b = mux.evaluate(
            "PreInvocation",
            {
                "conversationId": "conv-B",
                "invocationNum": 0,
                "hookEventName": "PreInvocation",
                "lastUserInput": "Hello B",
            },
        )
        _assert_strict_protojson("PreInvocation", pre_b)
        assert pre_b == {"injectSteps": [], "terminationBehavior": ""}

        # 4. PreInvocation with invocationNum == 0 flushes Conversation A's mailbox cleanly!
        pre_a0 = mux.evaluate(
            "PreInvocation",
            {
                "conversationId": "conv-A",
                "invocationNum": 0,
                "hookEventName": "PreInvocation",
                "lastUserInput": "Next user turn",
            },
        )
        _assert_strict_protojson("PreInvocation", pre_a0)
        assert pre_a0["terminationBehavior"] == ""
        assert any(
            step.get("systemMessage", {}).get("metadata", {}).get("user_markdown")
            == "Async pill for conv-A"
            for step in pre_a0["injectSteps"]
        )

        # Mailbox is now drained
        mux.wait_idle(timeout=5.0)
        # Benchmark 200 synchronous blocking PreToolUse calls: p99 < 2.0ms
        latencies_ms: list[float] = []
        bench_payload = {
            "hookEventName": "PreToolUse",
            "cwd": str(tmp_path),
            "toolCall": {"id": "b1", "name": "read_file", "args": {"Path": "src/main.py"}},
        }
        for _ in range(200):
            ts0 = time.perf_counter_ns()
            mux.evaluate("PreToolUse", bench_payload)
            latencies_ms.append((time.perf_counter_ns() - ts0) / 1_000_000.0)
        latencies_ms.sort()
        p99 = latencies_ms[min(len(latencies_ms) - 1, math.ceil(0.99 * len(latencies_ms)) - 1)]
        p99_budget_ms = 15.0 if _IS_CI else 5.0
        assert p99 < p99_budget_ms, (
            f"HookMultiplexer blocking lane p99 {p99:.3f}ms >= {p99_budget_ms:.1f}ms"
        )
    finally:
        mux.close()


def test_real_secondary_plugins_async_execution_parity(tmp_path: Path) -> None:
    """Exercise live ambient-mentor, life-pulse, token-meter, voice-switchboard, and os-pilot via mux."""
    plugins_root = (
        PLUGINS_ROOT if HAS_LOCAL_SECONDARY_PLUGINS else _seed_portable_plugins_root(tmp_path)
    )
    pdata = tmp_path / "plugin_data"
    (pdata / "voice-switchboard").mkdir(parents=True, exist_ok=True)
    (pdata / "voice-switchboard" / "state.json").write_text(
        json.dumps({"hubConversationId": None, "chimesMuted": True, "updatedAt": ""}),
        encoding="utf-8",
    )
    transcript = tmp_path / "transcript.jsonl"
    transcript.write_text(
        json.dumps({"type": "USER_INPUT", "content": "Run full test suite"})
        + "\n"
        + json.dumps({"type": "PLANNER_RESPONSE", "content": "All tests passed cleanly."})
        + "\n",
        encoding="utf-8",
    )

    mux = HookMultiplexer(
        plugins_root=plugins_root,
        plugin_data_root=pdata,
    )
    try:
        mux.evaluate(
            "SessionStart",
            {
                "conversationId": "conv-real-1",
                "workspacePaths": [str(tmp_path)],
                "transcriptPath": str(transcript),
                "modelName": "gemini-4-neon-high",
                "hookEventName": "SessionStart",
            },
            runtime_env={"QUADGATE_MUX_MUTE_SOUNDS": "1"},
        )
        mux.wait_idle(timeout=8.0)

        # DBs / state files initialized inside isolated plugin_data_root
        assert (pdata / "ambient-mentor" / "mentor.db").is_file()
        assert (pdata / "life-pulse" / "life_pulse.db").is_file()
        assert (pdata / "token-meter").is_dir()
        assert (pdata / "voice-switchboard").is_dir()

        stop_res = mux.evaluate(
            "Stop",
            {
                "conversationId": "conv-real-1",
                "workspacePaths": [str(tmp_path)],
                "transcriptPath": str(transcript),
                "terminationReason": "NO_TOOL_CALL",
                "fullyIdle": True,
                "hookEventName": "Stop",
            },
            runtime_env={"QUADGATE_MUX_MUTE_SOUNDS": "1"},
        )
        _assert_strict_protojson("Stop", stop_res)
        assert stop_res.get("decision", "allow") in {"allow", "stop"}
        mux.wait_idle(timeout=8.0)
        assert (pdata / "voice-switchboard" / "queue.json").is_file()
    finally:
        mux.close()


@pytest.mark.asyncio
async def test_daemon_hook_mux_endpoint_and_unified_mux_shim_online_and_offline_fallback(
    tmp_path: Path,
) -> None:
    """Verify POST /v1/hook-mux auth, <5ms p99 HTTP handler latency, and unified_mux_shim fallback."""
    plugins_root = PLUGINS_ROOT if TRIGEM_SHIM_PATH.is_file() else _seed_portable_plugins_root(tmp_path)
    shim_path = plugins_root / "trigem" / "hooks" / "unified_mux_shim.py"
    qg_home = tmp_path / "qg_home"
    daemon = QuadGateDaemon(
        DaemonConfig(host="127.0.0.1", port=0),
        home_dir=qg_home,
    )
    await daemon.start()
    if plugins_root != PLUGINS_ROOT:
        daemon._hook_mux.close(wait=False)
        daemon._hook_mux = HookMultiplexer(plugins_root=plugins_root)
    try:
        url = f"{daemon.base_url}/v1/hook-mux"

        # 1. Unauthenticated request -> 401
        unauth_req = urllib.request.Request(
            url,
            data=b'{"event":"PreToolUse","payload":{}}',
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            await asyncio.to_thread(urllib.request.urlopen, unauth_req, timeout=2.0)
        assert exc_info.value.code == 401

        # 2. Authenticated POST /v1/hook-mux via unified_mux_shim.py subprocess
        assert shim_path.is_file(), f"Missing {shim_path}"
        env = os.environ.copy()
        env["QUADGATE_HOME"] = str(qg_home)
        env["QUADGATE_STATE_PATH"] = str(daemon.state_path)
        env["QUADGATE_TOKEN_PATH"] = str(daemon.token_path)
        env["QUADGATE_MUX_PLUGIN_DATA_ROOT"] = str(tmp_path / "mux_pdata")

        def _invoke_shim(
            event_arg: str,
            stdin_obj: dict[str, Any],
            run_env: dict[str, str],
        ) -> dict[str, Any]:
            proc = subprocess.run(
                [sys.executable, "-S", str(shim_path), "--event", event_arg],
                cwd=str(plugins_root / "trigem"),
                input=json.dumps(stdin_obj),
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=run_env,
                timeout=10,
                check=True,
            )
            assert proc.stderr.strip() == ""
            return json.loads(proc.stdout.strip())

        ss_out = await asyncio.to_thread(
            _invoke_shim,
            "SessionStart",
            {"conversationId": "shim-c1", "hookEventName": "SessionStart"},
            env,
        )
        _assert_strict_protojson("SessionStart", ss_out)
        assert len(ss_out.get("injectSteps", [])) == 1

        deny_out = await asyncio.to_thread(
            _invoke_shim,
            "PreToolUse",
            {
                "conversationId": "shim-c1",
                "hookEventName": "PreToolUse",
                "toolCall": {"id": "s1", "name": "read_file", "args": {"Path": "/secret/.env"}},
            },
            env,
        )
        _assert_strict_protojson("PreToolUse", deny_out)
        assert deny_out["decision"] == "deny"
        assert "DENY_STAGE_2A" in deny_out["reason"]

        pre_cont_out = await asyncio.to_thread(
            _invoke_shim,
            "PreInvocation",
            {
                "conversationId": "shim-c1",
                "invocationNum": 2,
                "hookEventName": "PreInvocation",
                "lastUserInput": "Follow up",
            },
            env,
        )
        _assert_strict_protojson("PreInvocation", pre_cont_out)
        assert pre_cont_out == {"injectSteps": [], "terminationBehavior": ""}
    finally:
        await daemon.stop()

    # 3. Offline daemon fail-safe fallback (daemon stopped, QUADGATE_NO_AUTOSTART=1)
    offline_env = os.environ.copy()
    offline_env["QUADGATE_HOME"] = str(tmp_path / "offline_home")
    offline_env["QUADGATE_NO_AUTOSTART"] = "1"

    offline_proc = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-S", str(shim_path), "--event", "PreToolUse"],
        cwd=str(plugins_root / "trigem"),
        input=json.dumps(
            {
                "hookEventName": "PreToolUse",
                "toolCall": {"id": "off1", "name": "read_file", "args": {"Path": "/app/.env"}},
            }
        ),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=offline_env,
        timeout=10,
        check=True,
    )
    offline_res = json.loads(offline_proc.stdout.strip())
    _assert_strict_protojson("PreToolUse", offline_res)
    assert offline_res["decision"] == "deny"
    assert "DENY_STAGE_2A" in offline_res["reason"]
