"""Unified Lifecycle Hook Multiplexer (`/v1/hook-mux`) with `<2 ms` blocking lane & `0 ms` async worker lane."""

from __future__ import annotations

import contextlib
import functools
import importlib
import importlib.util
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import types
from collections import defaultdict, deque
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any

_logger = logging.getLogger(__name__)

OS_PILOT_SESSION_CONTEXT = (
    "os-pilot active: follow 4-tier speed discipline "
    "(Tier 0 os_fast, Tier 1A browser_snapshot, Tier 1B desktop_snapshot, "
    "Tier 2 batch_actions) and QuadGate Stage-2A safety."
)

_EVENT_ALIASES: dict[str, str] = {
    "sessionstart": "SessionStart",
    "session_start": "SessionStart",
    "session-start": "SessionStart",
    "preinvocation": "PreInvocation",
    "pre_invocation": "PreInvocation",
    "pre-invocation": "PreInvocation",
    "pretooluse": "PreToolUse",
    "pre_tool_use": "PreToolUse",
    "pre-tool-use": "PreToolUse",
    "pre-tool": "PreToolUse",
    "posttooluse": "PostToolUse",
    "post_tool_use": "PostToolUse",
    "post-tool-use": "PostToolUse",
    "postinvocation": "PostInvocation",
    "post_invocation": "PostInvocation",
    "post-invocation": "PostInvocation",
    "stop": "Stop",
    "stop-check": "Stop",
    "stop_check": "Stop",
}

_DECISION_PRECEDENCE: dict[str, int] = {
    "deny": 4,
    "force_ask": 3,
    "ask": 2,
    "overwrite": 1,
    "allow": 0,
}

_WAIT_TOOL_MATCHER_RE = re.compile(r"^(?:run_command|invoke_subagent|swarm|run_workflow)$")
_MAX_MAILBOX_ITEMS_PER_CONV = 32
_MAX_TRACKED_CONVERSATIONS = 2048

_MODULE_LOAD_LOCK = threading.Lock()
_CACHED_TRIGEM_GATE: dict[str, Any] = {}
_CACHED_ISOLATED_HOOKS: dict[str, tuple[Any, threading.local]] = {}
_CACHED_CHAT_NAMER: dict[str, Any] = {}
_CACHED_OS_PILOT_HOOKS: Any | None = None
_OS_PILOT_PROBED = False


def normalize_hook_event_name(raw_event: str | None, payload: dict[str, Any] | None = None) -> str:
    """Normalize CLI or payload hook event names to canonical Antigravity PascalCase."""
    candidates = [
        raw_event or "",
        str((payload or {}).get("hookEventName") or ""),
        str((payload or {}).get("hook_event_name") or ""),
    ]
    for cand in candidates:
        cleaned = cand.strip()
        if not cleaned:
            continue
        mapped = _EVENT_ALIASES.get(cleaned.lower())
        if mapped:
            return mapped
    return "PreToolUse"


def _default_plugins_root() -> Path:
    return Path.home() / ".gemini" / "config" / "plugins"


def _default_plugin_data_root() -> Path:
    return Path.home() / ".gemini" / "antigravity" / "plugin_data"


def _extract_conversation_id(payload: dict[str, Any]) -> str:
    for key in ("conversationId", "conversation_id", "session_id", "sessionId"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return "default"


def _parse_invocation_num(payload: dict[str, Any]) -> int:
    raw = payload.get("invocationNum")
    if raw is None:
        return 0
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return 0


def sanitize_inject_steps(raw_steps: Any) -> list[dict[str, Any]]:
    """Sanitize `injectSteps` list to strict Antigravity protojson schema."""
    if not isinstance(raw_steps, list):
        return []
    clean: list[dict[str, Any]] = []
    for item in raw_steps:
        if not isinstance(item, dict):
            continue
        if "systemMessage" in item and isinstance(item["systemMessage"], dict):
            sm_in = item["systemMessage"]
            msg_text = sm_in.get("systemMessage")
            msg_str = str(msg_text) if isinstance(msg_text, str) else ""
            sm_out: dict[str, Any] = {"systemMessage": msg_str}
            meta = sm_in.get("metadata")
            if isinstance(meta, dict) and meta:
                sm_out["metadata"] = {str(k): v for k, v in meta.items()}
            if msg_str or sm_out.get("metadata"):
                clean.append({"systemMessage": sm_out})
        elif "errorMessage" in item and isinstance(item["errorMessage"], dict):
            em_in = item["errorMessage"]
            um = em_in.get("userMessage")
            if isinstance(um, str) and um.strip():
                clean.append({"errorMessage": {"userMessage": um.strip()}})
    return clean


def _load_trigem_hook_gate(plugins_root: Path) -> Any | None:
    gate_path = plugins_root / "trigem" / "hooks" / "hook_gate.py"
    cache_key = str(gate_path)
    cached = _CACHED_TRIGEM_GATE.get(cache_key)
    if cached is not None:
        return cached
    if not gate_path.is_file():
        return None
    with _MODULE_LOAD_LOCK:
        cached = _CACHED_TRIGEM_GATE.get(cache_key)
        if cached is not None:
            return cached
        spec = importlib.util.spec_from_file_location("_qg_mux_trigem_hook_gate", gate_path)
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        _CACHED_TRIGEM_GATE[cache_key] = mod
        return mod


def _load_isolated_core_hook(
    *,
    plugins_root: Path,
    plugin_slug: str,
    alias_pkg: str,
    hook_filename: str,
    submodules: tuple[str, ...],
) -> tuple[Any, threading.local] | None:
    """Load a plugin with its own `core/` package into an isolated namespace (zero `core` collision)."""
    plugin_dir = plugins_root / plugin_slug
    cache_key = f"{alias_pkg}:{plugin_dir}"
    cached = _CACHED_ISOLATED_HOOKS.get(cache_key)
    if cached is not None:
        return cached

    core_dir = plugin_dir / "core"
    hook_path = plugin_dir / "hooks" / hook_filename
    if not core_dir.is_dir() or not hook_path.is_file():
        return None

    with _MODULE_LOAD_LOCK:
        cached = _CACHED_ISOLATED_HOOKS.get(cache_key)
        if cached is not None:
            return cached

        root_pkg = types.ModuleType(alias_pkg)
        root_pkg.__path__ = [str(plugin_dir)]  # type: ignore[attr-defined]
        sys.modules[alias_pkg] = root_pkg

        core_pkg_name = f"{alias_pkg}.core"
        init_path = core_dir / "__init__.py"
        if init_path.is_file():
            init_spec = importlib.util.spec_from_file_location(
                core_pkg_name,
                init_path,
                submodule_search_locations=[str(core_dir)],
            )
            if init_spec is None or init_spec.loader is None:
                return None
            core_pkg = importlib.util.module_from_spec(init_spec)
            sys.modules[core_pkg_name] = core_pkg
            init_spec.loader.exec_module(core_pkg)
        else:
            core_pkg = types.ModuleType(core_pkg_name)
            core_pkg.__path__ = [str(core_dir)]  # type: ignore[attr-defined]
            sys.modules[core_pkg_name] = core_pkg
        root_pkg.core = core_pkg  # type: ignore[attr-defined]

        for sub in submodules:
            sub_path = core_dir / f"{sub}.py"
            if not sub_path.is_file():
                continue
            sub_full = f"{core_pkg_name}.{sub}"
            sub_spec = importlib.util.spec_from_file_location(sub_full, sub_path)
            if sub_spec is None or sub_spec.loader is None:
                continue
            sub_mod = importlib.util.module_from_spec(sub_spec)
            sub_mod.__package__ = core_pkg_name
            sys.modules[sub_full] = sub_mod
            sub_spec.loader.exec_module(sub_mod)
            setattr(core_pkg, sub, sub_mod)

        tls = threading.local()
        store_mod = getattr(core_pkg, "store", None)
        if store_mod is not None and hasattr(store_mod, "resolve_db_path"):
            orig_resolve = store_mod.resolve_db_path

            def _isolated_resolve_db_path(
                _tls: threading.local = tls,
                _orig: Callable[[], Path] = orig_resolve,
            ) -> Path:
                override: Path | None = getattr(_tls, "db_path", None)
                if override is not None:
                    override.parent.mkdir(parents=True, exist_ok=True)
                    return override
                return _orig()

            store_mod.resolve_db_path = _isolated_resolve_db_path

        sound_mod = getattr(core_pkg, "sound", None)
        if sound_mod is not None and hasattr(sound_mod, "play_sound_async"):
            orig_play = sound_mod.play_sound_async

            def _isolated_play_sound_async(
                *args: Any,
                _tls: threading.local = tls,
                _orig_play: Callable[..., Any] = orig_play,
                **kwargs: Any,
            ) -> Any:
                if getattr(_tls, "mute_sound", False):
                    return None
                return _orig_play(*args, **kwargs)

            sound_mod.play_sound_async = _isolated_play_sound_async

        raw_hook_src = hook_path.read_text(encoding="utf-8")
        patched_src = raw_hook_src.replace(
            "from core import sound, store",
            f"from {core_pkg_name} import sound, store",
        ).replace(
            "sys.path.insert(0, str(PLUGIN_ROOT))",
            "pass",
        )
        hook_mod_name = f"{alias_pkg}.hook"
        hook_mod = types.ModuleType(hook_mod_name)
        hook_mod.__file__ = str(hook_path)
        hook_mod.__package__ = alias_pkg
        sys.modules[hook_mod_name] = hook_mod
        code_obj = compile(patched_src, str(hook_path), "exec")
        exec(code_obj, hook_mod.__dict__)  # noqa: S102

        pair = (hook_mod, tls)
        _CACHED_ISOLATED_HOOKS[cache_key] = pair
        return pair


def _load_chat_namer_module(plugins_root: Path) -> Any | None:
    namer_path = plugins_root / "chat-namer" / "core" / "namer.py"
    cache_key = str(namer_path)
    cached = _CACHED_CHAT_NAMER.get(cache_key)
    if cached is not None:
        return cached
    if not namer_path.is_file():
        return None
    with _MODULE_LOAD_LOCK:
        cached = _CACHED_CHAT_NAMER.get(cache_key)
        if cached is not None:
            return cached
        spec = importlib.util.spec_from_file_location("_qg_mux_chat_namer_core", namer_path)
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        _CACHED_CHAT_NAMER[cache_key] = mod
        return mod


def _load_os_pilot_hooks(plugins_root: Path) -> Any | None:
    global _CACHED_OS_PILOT_HOOKS, _OS_PILOT_PROBED
    if _OS_PILOT_PROBED:
        return _CACHED_OS_PILOT_HOOKS
    with _MODULE_LOAD_LOCK:
        if _OS_PILOT_PROBED:
            return _CACHED_OS_PILOT_HOOKS
        candidate_srcs = [
            plugins_root / "os-pilot" / "src",
            Path.home() / "F" / "Root Node" / "src",
        ]
        for src in candidate_srcs:
            if (src / "os_pilot" / "hooks.py").is_file() and str(src) not in sys.path:
                sys.path.insert(0, str(src))
        try:
            osp_hooks = importlib.import_module("os_pilot.hooks")

            _CACHED_OS_PILOT_HOOKS = osp_hooks
        except Exception:  # noqa: BLE001
            _CACHED_OS_PILOT_HOOKS = None
        _OS_PILOT_PROBED = True
        return _CACHED_OS_PILOT_HOOKS


AsyncHandlerFn = Callable[[str, dict[str, Any], dict[str, str]], dict[str, Any] | None]


class HookMultiplexer:
    """In-memory Blocking Lane (`<2 ms`) + Async `ThreadPoolExecutor` Lane (`0 ms` critical-path wait)."""

    def __init__(
        self,
        *,
        plugins_root: Path | str | None = None,
        plugin_data_root: Path | str | None = None,
        max_workers: int = 4,
        enable_async_lane: bool = True,
        custom_async_handlers: dict[str, AsyncHandlerFn] | None = None,
    ) -> None:
        self.plugins_root = Path(plugins_root).expanduser() if plugins_root else _default_plugins_root()
        self.plugin_data_root = (
            Path(plugin_data_root).expanduser() if plugin_data_root else _default_plugin_data_root()
        )
        self.enable_async_lane = bool(enable_async_lane)
        self._custom_async_handlers: dict[str, AsyncHandlerFn] = dict(custom_async_handlers or {})

        self._executor: ThreadPoolExecutor | None = (
            ThreadPoolExecutor(max_workers=max(1, int(max_workers)), thread_name_prefix="qg-hook-mux")
            if self.enable_async_lane
            else None
        )
        self._lock = threading.Lock()
        self._trigem_env_lock = threading.Lock()
        self._seen_session_starts: deque[str] = deque(maxlen=_MAX_TRACKED_CONVERSATIONS)
        self._seen_session_starts_set: set[str] = set()
        self._mailbox: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self._pending_futures: set[Future[None]] = set()
        self._node_bin: str | None = shutil.which("node")
        self._closed = False

        # Warm the blocking lane module immediately so first PreToolUse is <1 ms.
        _load_trigem_hook_gate(self.plugins_root)

    def _effective_plugin_data_root(self, runtime_env: dict[str, str]) -> Path:
        override = (runtime_env.get("QUADGATE_MUX_PLUGIN_DATA_ROOT") or "").strip()
        if override:
            return Path(override).expanduser()
        return self.plugin_data_root

    def _deposit_mailbox(self, conv_id: str, steps: list[dict[str, Any]]) -> None:
        if not steps:
            return
        with self._lock:
            box = self._mailbox[conv_id]
            for step in steps:
                if step not in box:
                    box.append(step)
            if len(box) > _MAX_MAILBOX_ITEMS_PER_CONV:
                del box[:-_MAX_MAILBOX_ITEMS_PER_CONV]

    def _drain_mailbox(self, conv_id: str) -> list[dict[str, Any]]:
        with self._lock:
            items = self._mailbox.pop(conv_id, [])
            return list(items)

    def _mark_session_started_once(self, conv_id: str) -> bool:
        """Return True iff this is the first SessionStart recorded for `conv_id`."""
        with self._lock:
            if conv_id in self._seen_session_starts_set:
                return False
            if len(self._seen_session_starts) >= _MAX_TRACKED_CONVERSATIONS:
                evicted = self._seen_session_starts.popleft()
                self._seen_session_starts_set.discard(evicted)
            self._seen_session_starts.append(conv_id)
            self._seen_session_starts_set.add(conv_id)
            return True

    def _resolve_trigem_default_state_path(
        self,
        payload: dict[str, Any],
        eff_pdata_root: Path,
    ) -> Path | None:
        tool_call = payload.get("toolCall")
        args: dict[str, Any] = {}
        if isinstance(tool_call, dict):
            raw_args = tool_call.get("args")
            if isinstance(raw_args, dict):
                args = dict(raw_args)
            elif isinstance(raw_args, str):
                with contextlib.suppress(ValueError):
                    parsed = json.loads(raw_args)
                    if isinstance(parsed, dict):
                        args = parsed
            nested = args.get("Arguments") or args.get("arguments")
            if isinstance(nested, dict):
                args = {**args, **nested}

        trigem_data = eff_pdata_root / "trigem"
        slug = args.get("slug") or args.get("run_id") or args.get("runId")
        if isinstance(slug, str) and slug.strip():
            clean_slug = slug.strip()
            # Only fall back to PLUGIN_DATA if workspace roots do NOT have distillery/<slug>/state.json
            cwd_str = payload.get("cwd")
            roots: list[Path] = [Path(cwd_str)] if isinstance(cwd_str, str) and cwd_str.strip() else []
            ws_paths = payload.get("workspacePaths")
            if isinstance(ws_paths, list):
                for entry in ws_paths:
                    if isinstance(entry, str) and entry.strip():
                        roots.append(Path(entry))
            for r in roots:
                if (r / "distillery" / clean_slug / "state.json").exists():
                    return None
            for cand in (
                trigem_data / "distillery" / clean_slug / "state.json",
                trigem_data / "runs" / clean_slug / "state.json",
            ):
                if cand.exists():
                    return cand
        return None

    def _evaluate_trigem_pre_tool(
        self,
        payload: dict[str, Any],
        runtime_env: dict[str, str],
        eff_pdata_root: Path,
    ) -> dict[str, Any]:
        gate_mod = _load_trigem_hook_gate(self.plugins_root)
        if gate_mod is None:
            return {"decision": "allow"}

        default_sp = self._resolve_trigem_default_state_path(payload, eff_pdata_root)
        strict_osp = runtime_env.get("TRIGEM_STRICT_BLOCK_OS_PILOT")
        trigem_sp = runtime_env.get("TRIGEM_STATE_PATH")

        if strict_osp is None and trigem_sp is None:
            res = gate_mod.evaluate_pre_tool(payload, default_state_path=default_sp)
            return dict(res) if isinstance(res, dict) else {"decision": "allow"}

        with self._trigem_env_lock:
            prev_strict = os.environ.get("TRIGEM_STRICT_BLOCK_OS_PILOT")
            prev_sp = os.environ.get("TRIGEM_STATE_PATH")
            try:
                if strict_osp is not None:
                    os.environ["TRIGEM_STRICT_BLOCK_OS_PILOT"] = strict_osp
                if trigem_sp is not None:
                    os.environ["TRIGEM_STATE_PATH"] = trigem_sp
                res = gate_mod.evaluate_pre_tool(payload, default_state_path=default_sp)
                return dict(res) if isinstance(res, dict) else {"decision": "allow"}
            finally:
                if strict_osp is not None:
                    if prev_strict is None:
                        os.environ.pop("TRIGEM_STRICT_BLOCK_OS_PILOT", None)
                    else:
                        os.environ["TRIGEM_STRICT_BLOCK_OS_PILOT"] = prev_strict
                if trigem_sp is not None:
                    if prev_sp is None:
                        os.environ.pop("TRIGEM_STATE_PATH", None)
                    else:
                        os.environ["TRIGEM_STATE_PATH"] = prev_sp

    @staticmethod
    def _merge_pre_tool_decisions(decisions: list[dict[str, Any]]) -> dict[str, Any]:
        """Combine PreToolUse decisions using strict `deny > force_ask > ask > overwrite > allow` precedence."""
        best_rank = -1
        best: dict[str, Any] = {"decision": "allow"}
        for item in decisions:
            if not isinstance(item, dict):
                continue
            raw_dec = str(item.get("decision") or "allow").strip().lower()
            has_overwrite = raw_dec == "allow" and isinstance(item.get("overwrite"), dict)
            rank_key = "overwrite" if has_overwrite else raw_dec
            rank = _DECISION_PRECEDENCE.get(rank_key, 0)
            if rank > best_rank:
                best_rank = rank
                out: dict[str, Any] = {"decision": "allow" if rank_key == "overwrite" else raw_dec}
                reason = item.get("reason")
                if isinstance(reason, str) and reason.strip():
                    out["reason"] = reason.strip()
                if has_overwrite:
                    out["overwrite"] = dict(item["overwrite"])
                best = out
        return best

    def _submit_async(
        self,
        conv_id: str,
        fn: Callable[[], dict[str, Any] | None],
    ) -> None:
        executor = self._executor
        if executor is None or self._closed:
            return

        def _runner() -> None:
            try:
                res = fn()
                if isinstance(res, dict) and "injectSteps" in res:
                    steps = sanitize_inject_steps(res.get("injectSteps"))
                    if steps:
                        self._deposit_mailbox(conv_id, steps)
            except Exception as exc:  # noqa: BLE001
                _logger.debug("HookMultiplexer async worker ignored error: %s", exc)

        with self._lock:
            if self._closed:
                return
            fut = executor.submit(_runner)
            self._pending_futures.add(fut)
        fut.add_done_callback(self._discard_future)

    def _discard_future(self, fut: Future[None]) -> None:
        with self._lock:
            self._pending_futures.discard(fut)

    def _run_ambient_mentor_sync(
        self,
        snake_event: str,
        payload: dict[str, Any],
        eff_pdata_root: Path,
        runtime_env: dict[str, str],
    ) -> dict[str, Any] | None:
        loaded = _load_isolated_core_hook(
            plugins_root=self.plugins_root,
            plugin_slug="ambient-mentor",
            alias_pkg="_qg_mux_ambient_mentor",
            hook_filename="mentor_hook.py",
            submodules=("vault", "sound", "store"),
        )
        if loaded is None:
            return None
        hook_mod, tls = loaded
        explicit_db = (runtime_env.get("AMBIENT_MENTOR_DB") or "").strip()
        tls.db_path = (
            Path(explicit_db).expanduser()
            if explicit_db
            else (eff_pdata_root / "ambient-mentor" / "mentor.db")
        )
        tls.mute_sound = runtime_env.get("QUADGATE_MUX_MUTE_SOUNDS") == "1"
        try:
            res = hook_mod.handle_event(snake_event, payload)
            return dict(res) if isinstance(res, dict) else None
        finally:
            tls.db_path = None
            tls.mute_sound = False

    def _run_life_pulse_sync(
        self,
        snake_event: str,
        payload: dict[str, Any],
        eff_pdata_root: Path,
        runtime_env: dict[str, str],
    ) -> dict[str, Any] | None:
        loaded = _load_isolated_core_hook(
            plugins_root=self.plugins_root,
            plugin_slug="life-pulse",
            alias_pkg="_qg_mux_life_pulse",
            hook_filename="life_hook.py",
            submodules=("vault", "sound", "store"),
        )
        if loaded is None:
            return None
        hook_mod, tls = loaded
        explicit_db = (runtime_env.get("LIFE_PULSE_DB") or "").strip()
        tls.db_path = (
            Path(explicit_db).expanduser()
            if explicit_db
            else (eff_pdata_root / "life-pulse" / "life_pulse.db")
        )
        tls.mute_sound = runtime_env.get("QUADGATE_MUX_MUTE_SOUNDS") == "1"
        try:
            res = hook_mod.handle_event(snake_event, payload)
            return dict(res) if isinstance(res, dict) else None
        finally:
            tls.db_path = None
            tls.mute_sound = False

    def _run_chat_namer_stop_sync(
        self,
        payload: dict[str, Any],
        eff_pdata_root: Path,
        runtime_env: dict[str, str],
    ) -> dict[str, Any] | None:
        cid = str(payload.get("conversationId") or "").strip()
        addr = (
            runtime_env.get("ANTIGRAVITY_LS_ADDRESS")
            or os.environ.get("ANTIGRAVITY_LS_ADDRESS")
            or ""
        ).strip()
        tok = (
            runtime_env.get("ANTIGRAVITY_CSRF_TOKEN")
            or os.environ.get("ANTIGRAVITY_CSRF_TOKEN")
            or ""
        ).strip()
        if not cid or not addr or not tok:
            return None
        namer_mod = _load_chat_namer_module(self.plugins_root)
        if namer_mod is None:
            return None
        data_dir = eff_pdata_root / "chat-namer"
        data_dir.mkdir(parents=True, exist_ok=True)
        client = namer_mod.ConversationApiClient(addr, tok)
        ws = payload.get("workspacePaths")
        workspace_paths = [str(p) for p in ws if isinstance(p, str)] if isinstance(ws, list) else None
        namer_mod.process_conversation(
            client,
            cid,
            data_dir=data_dir,
            workspace_paths=workspace_paths,
            last_user_input=str(payload.get("lastUserInput") or ""),
            transcript_path=(
                payload.get("transcriptPath")
                if isinstance(payload.get("transcriptPath"), str)
                else None
            ),
        )
        return None

    def _run_os_pilot_stop_sync(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        osp_mod = _load_os_pilot_hooks(self.plugins_root)
        if osp_mod is None or not hasattr(osp_mod, "run_cli_hook"):
            return None
        osp_mod.run_cli_hook("Stop", payload, harness="antigravity")
        return None

    def _run_node_plugin_hook_sync(
        self,
        *,
        plugin_slug: str,
        script_rel: str,
        extra_args: list[str],
        payload: dict[str, Any],
        eff_pdata_root: Path,
        runtime_env: dict[str, str],
    ) -> dict[str, Any] | None:
        if not self._node_bin:
            return None
        plugin_dir = self.plugins_root / plugin_slug
        script_path = plugin_dir / script_rel
        if not script_path.is_file():
            return None
        data_dir = eff_pdata_root / plugin_slug
        data_dir.mkdir(parents=True, exist_ok=True)

        env = os.environ.copy()
        for k, v in runtime_env.items():
            if isinstance(k, str) and isinstance(v, str):
                env[k] = v
        env["PLUGIN_ROOT"] = str(plugin_dir)
        env["PLUGIN_DATA"] = str(data_dir)
        if plugin_slug == "token-meter":
            env.setdefault("TOKEN_METER_DATA_DIR", str(data_dir))

        run_kwargs: dict[str, Any] = {
            "cwd": str(plugin_dir),
            "input": json.dumps(payload, ensure_ascii=False),
            "capture_output": True,
            "text": True,
            "encoding": "utf-8",
            "env": env,
            "timeout": 4.5,
        }
        if os.name == "nt":
            run_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        proc = subprocess.run(
            [self._node_bin, str(script_path), *extra_args],
            check=False,
            **run_kwargs,
        )
        out_s = (proc.stdout or "").strip()
        if not out_s:
            return None
        last_line = out_s.splitlines()[-1].strip()
        parsed = json.loads(last_line)
        return parsed if isinstance(parsed, dict) else None

    def _dispatch_custom_handlers(
        self,
        conv_id: str,
        canonical_event: str,
        payload: dict[str, Any],
        runtime_env: dict[str, str],
    ) -> None:
        for handler in self._custom_async_handlers.values():
            self._submit_async(
                conv_id,
                functools.partial(handler, canonical_event, payload, runtime_env),
            )

    def evaluate(
        self,
        event_name: str | None,
        payload: dict[str, Any] | None,
        *,
        runtime_env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Evaluate an Antigravity lifecycle hook event and return strict protojson."""
        safe_payload = dict(payload) if isinstance(payload, dict) else {}
        safe_env = {
            str(k): str(v)
            for k, v in (runtime_env or {}).items()
            if isinstance(k, str) and isinstance(v, str)
        }
        canonical = normalize_hook_event_name(event_name, safe_payload)
        safe_payload.setdefault("hookEventName", canonical)
        conv_id = _extract_conversation_id(safe_payload)
        inv_num = _parse_invocation_num(safe_payload)
        eff_pdata = self._effective_plugin_data_root(safe_env)

        if canonical == "SessionStart":
            steps: list[dict[str, Any]] = []
            if inv_num == 0 and self._mark_session_started_once(conv_id):
                steps.append(
                    {"systemMessage": {"systemMessage": OS_PILOT_SESSION_CONTEXT}}
                )

            self._submit_async(
                conv_id,
                lambda: self._run_ambient_mentor_sync("session_start", safe_payload, eff_pdata, safe_env),
            )
            self._submit_async(
                conv_id,
                lambda: self._run_life_pulse_sync("session_start", safe_payload, eff_pdata, safe_env),
            )
            self._submit_async(
                conv_id,
                lambda: self._run_node_plugin_hook_sync(
                    plugin_slug="token-meter",
                    script_rel="hooks/token_hook.mjs",
                    extra_args=["--event", "session_start"],
                    payload=safe_payload,
                    eff_pdata_root=eff_pdata,
                    runtime_env=safe_env,
                ),
            )
            self._submit_async(
                conv_id,
                lambda: self._run_node_plugin_hook_sync(
                    plugin_slug="voice-switchboard",
                    script_rel="hooks/switchboard_hook.mjs",
                    extra_args=["--event", "SessionStart"],
                    payload=safe_payload,
                    eff_pdata_root=eff_pdata,
                    runtime_env=safe_env,
                ),
            )
            self._dispatch_custom_handlers(conv_id, canonical, safe_payload, safe_env)
            return {"injectSteps": steps} if steps else {}

        if canonical == "PreInvocation":
            # Debounce tool-call continuation steps (`invocationNum >= 1`) so cached KV prefix never mutates.
            if inv_num >= 1:
                return {"injectSteps": [], "terminationBehavior": ""}

            flushed = self._drain_mailbox(conv_id)

            # Normalize invocationNum=0 -> omitted/1 for token-meter JS `?? 1` check.
            tm_payload = dict(safe_payload)
            tm_payload["invocationNum"] = 1

            self._submit_async(
                conv_id,
                lambda: self._run_ambient_mentor_sync("pre_invocation", safe_payload, eff_pdata, safe_env),
            )
            self._submit_async(
                conv_id,
                lambda: self._run_life_pulse_sync("pre_invocation", safe_payload, eff_pdata, safe_env),
            )
            self._submit_async(
                conv_id,
                lambda: self._run_node_plugin_hook_sync(
                    plugin_slug="token-meter",
                    script_rel="hooks/token_hook.mjs",
                    extra_args=["--event", "pre_invocation"],
                    payload=tm_payload,
                    eff_pdata_root=eff_pdata,
                    runtime_env=safe_env,
                ),
            )
            self._submit_async(
                conv_id,
                lambda: self._run_node_plugin_hook_sync(
                    plugin_slug="voice-switchboard",
                    script_rel="hooks/switchboard_hook.mjs",
                    extra_args=["--event", "PreInvocation"],
                    payload=safe_payload,
                    eff_pdata_root=eff_pdata,
                    runtime_env=safe_env,
                ),
            )
            self._dispatch_custom_handlers(conv_id, canonical, safe_payload, safe_env)
            return {"injectSteps": flushed, "terminationBehavior": ""}

        if canonical == "PreToolUse":
            trigem_dec = self._evaluate_trigem_pre_tool(safe_payload, safe_env, eff_pdata)
            return self._merge_pre_tool_decisions([trigem_dec])

        if canonical == "PostToolUse":
            tool_call = safe_payload.get("toolCall")
            tool_name = (
                str(tool_call.get("name") or "").strip()
                if isinstance(tool_call, dict)
                else str(safe_payload.get("toolName") or "").strip()
            )
            if _WAIT_TOOL_MATCHER_RE.match(tool_name):
                self._submit_async(
                    conv_id,
                    lambda: self._run_ambient_mentor_sync("post_tool_use", safe_payload, eff_pdata, safe_env),
                )
                self._submit_async(
                    conv_id,
                    lambda: self._run_life_pulse_sync("post_tool_use", safe_payload, eff_pdata, safe_env),
                )
            self._dispatch_custom_handlers(conv_id, canonical, safe_payload, safe_env)
            return {}

        if canonical == "PostInvocation":
            flushed = self._drain_mailbox(conv_id)
            self._submit_async(
                conv_id,
                lambda: self._run_life_pulse_sync("post_invocation", safe_payload, eff_pdata, safe_env),
            )
            self._submit_async(
                conv_id,
                lambda: self._run_node_plugin_hook_sync(
                    plugin_slug="token-meter",
                    script_rel="hooks/token_hook.mjs",
                    extra_args=["--event", "post_invocation"],
                    payload=safe_payload,
                    eff_pdata_root=eff_pdata,
                    runtime_env=safe_env,
                ),
            )
            self._dispatch_custom_handlers(conv_id, canonical, safe_payload, safe_env)
            return {"injectSteps": flushed, "terminationBehavior": ""}

        if canonical == "Stop":
            gate_mod = _load_trigem_hook_gate(self.plugins_root)
            stop_dec: dict[str, Any] = {"decision": "allow"}
            if gate_mod is not None and hasattr(gate_mod, "evaluate_stop"):
                raw_stop = gate_mod.evaluate_stop(safe_payload)
                if isinstance(raw_stop, dict):
                    dec_val = str(raw_stop.get("decision") or "allow").strip().lower()
                    if dec_val == "continue":
                        stop_dec = {
                            "decision": "continue",
                            "reason": str(raw_stop.get("reason") or "Continue required."),
                        }
                    else:
                        stop_dec = {"decision": "allow"}

            self._submit_async(conv_id, lambda: self._run_os_pilot_stop_sync(safe_payload))
            self._submit_async(
                conv_id,
                lambda: self._run_chat_namer_stop_sync(safe_payload, eff_pdata, safe_env),
            )
            self._submit_async(
                conv_id,
                lambda: self._run_ambient_mentor_sync("stop", safe_payload, eff_pdata, safe_env),
            )
            self._submit_async(
                conv_id,
                lambda: self._run_life_pulse_sync("stop", safe_payload, eff_pdata, safe_env),
            )
            self._submit_async(
                conv_id,
                lambda: self._run_node_plugin_hook_sync(
                    plugin_slug="token-meter",
                    script_rel="hooks/token_hook.mjs",
                    extra_args=["--event", "stop"],
                    payload=safe_payload,
                    eff_pdata_root=eff_pdata,
                    runtime_env=safe_env,
                ),
            )
            self._submit_async(
                conv_id,
                lambda: self._run_node_plugin_hook_sync(
                    plugin_slug="voice-switchboard",
                    script_rel="hooks/switchboard_hook.mjs",
                    extra_args=["--event", "Stop"],
                    payload=safe_payload,
                    eff_pdata_root=eff_pdata,
                    runtime_env=safe_env,
                ),
            )
            self._dispatch_custom_handlers(conv_id, canonical, safe_payload, safe_env)
            return stop_dec

        return {}

    def wait_idle(self, timeout: float = 5.0) -> bool:
        """Wait for all currently queued async background hook workers to complete."""
        deadline = os.times().elapsed + timeout if hasattr(os.times(), "elapsed") else None
        import time as _time

        end = _time.monotonic() + max(0.01, float(timeout))
        _ = deadline
        while _time.monotonic() < end:
            with self._lock:
                pending = list(self._pending_futures)
            if not pending:
                return True
            for fut in pending:
                rem = max(0.01, end - _time.monotonic())
                with contextlib.suppress(Exception):
                    fut.result(timeout=rem)
        with self._lock:
            return len(self._pending_futures) == 0

    def close(self, *, wait: bool = False) -> None:
        """Shut down the async worker pool cleanly."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            executor = self._executor
            self._executor = None
        if executor is not None:
            executor.shutdown(wait=wait, cancel_futures=not wait)


__all__ = [
    "OS_PILOT_SESSION_CONTEXT",
    "HookMultiplexer",
    "normalize_hook_event_name",
    "sanitize_inject_steps",
]
