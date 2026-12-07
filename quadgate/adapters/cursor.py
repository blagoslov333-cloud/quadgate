"""Cursor native `.cursor/hooks.json` and hook payload adapter."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from quadgate.adapters.base import HarnessAdapter
from quadgate.adapters.pvq_skills import install_cursor_pvq_skills
from quadgate.contracts import (
    GateEvent,
    GateType,
    GateVerdict,
    HarnessType,
    VerdictAction,
)

_CURSOR_HOOK_SPECS: tuple[tuple[str, str, bool], ...] = (
    ("beforeSubmitPrompt", "qg-shim --harness cursor --gate intake", False),
    ("beforeShellExecution", "qg-shim --harness cursor --gate firewall", True),
    ("beforeMCPExecution", "qg-shim --harness cursor --gate firewall", True),
    ("beforeReadFile", "qg-shim --harness cursor --gate firewall", True),
    ("stop", "qg-shim --harness cursor --gate stop_audit", False),
)


def _first_non_empty_str(*values: Any) -> str | None:
    for val in values:
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _parse_int(raw_value: Any, *, default: int, minimum: int) -> int:
    if isinstance(raw_value, bool) or raw_value is None:
        return default
    try:
        return max(minimum, int(raw_value))
    except (TypeError, ValueError):
        return default


def _format_cursor_message(verdict: GateVerdict) -> str:
    receipt = verdict.violation_receipt
    if receipt is not None:
        msg = f"{receipt.rule_id}: {receipt.remediation}"
        if receipt.violated_path and receipt.violated_path not in msg:
            msg += f" [path: {receipt.violated_path}]"
        return msg
    if verdict.action == VerdictAction.PROMOTE:
        tier = verdict.target_tier.value if verdict.target_tier else "frontier"
        model = verdict.updated_model or "pro"
        reason = (verdict.reason or "").strip() or "Promote task to higher model tier."
        return f"QUADGATE_PROMOTE (tier={tier}, model={model}): {reason}"
    if verdict.reason and verdict.reason.strip():
        return verdict.reason.strip()
    if verdict.unaddressed_clauses:
        return "Unaddressed clauses: " + "; ".join(
            c.strip() for c in verdict.unaddressed_clauses if isinstance(c, str) and c.strip()
        )
    return "Blocked by QuadGate policy."


def _format_cursor_augment_text(verdict: GateVerdict) -> str:
    parts: list[str] = []
    if verdict.reason and verdict.reason.strip():
        parts.append(verdict.reason.strip())
    hints = [f"- {h.strip()}" for h in verdict.tail_hints if isinstance(h, str) and h.strip()]
    if hints:
        parts.append("[QUADGATE_CONTEXT_HINTS]\n" + "\n".join(hints))
    clauses = [
        f"- {c.strip()}" for c in verdict.unaddressed_clauses if isinstance(c, str) and c.strip()
    ]
    if clauses:
        parts.append("[QUADGATE_UNADDRESSED]\n" + "\n".join(clauses))
    return "\n".join(parts)


def _upsert_cursor_hook_entry(
    entries: list[Any],
    command: str,
    fail_closed: bool,
) -> list[Any]:
    for entry in entries:
        if isinstance(entry, dict) and str(entry.get("command", "")).strip() == command:
            if fail_closed:
                entry["failClosed"] = True
            return entries
    new_entry: dict[str, Any] = {"command": command}
    if fail_closed:
        new_entry["failClosed"] = True
    entries.append(new_entry)
    return entries


class CursorAdapter(HarnessAdapter):
    """Adapter for native Cursor hooks (`beforeSubmitPrompt`, `beforeShellExecution`, `beforeMCPExecution`, `beforeReadFile`, `stop`)."""

    @property
    def harness(self) -> HarnessType:
        """Return the canonical Cursor harness identifier."""
        return HarnessType.CURSOR

    def infer_gate(self, raw_payload: dict[str, Any]) -> GateType:
        """Infer the canonical QuadGate lifecycle gate from a Cursor hook payload."""
        raw_ev = raw_payload.get("hook_event_name")
        if raw_ev is None:
            raw_ev = raw_payload.get("hookEventName")
        event_name = raw_ev.strip() if isinstance(raw_ev, str) else ""

        if event_name == "beforeSubmitPrompt":
            return GateType.INTAKE
        if event_name in {"beforeShellExecution", "beforeMCPExecution", "beforeReadFile"}:
            return GateType.FIREWALL
        if event_name == "stop":
            return GateType.STOP_AUDIT
        if event_name:
            raise ValueError(f"Unsupported Cursor hook_event_name: {event_name!r}")

        raw_gate = raw_payload.get("gate")
        if isinstance(raw_gate, str) and raw_gate.strip():
            return GateType(raw_gate.strip())

        if (
            "command" in raw_payload
            or "file_path" in raw_payload
            or "tool_name" in raw_payload
            or "tool_input" in raw_payload
        ):
            return GateType.FIREWALL
        if "prompt" in raw_payload or "prompt_text" in raw_payload:
            return GateType.INTAKE
        if "loop_count" in raw_payload or "status" in raw_payload:
            return GateType.STOP_AUDIT
        raise ValueError("Cannot infer QuadGate gate from empty Cursor payload.")

    def parse_event(self, gate: GateType, raw_payload: dict[str, Any]) -> GateEvent:
        """Normalize Cursor hook JSON into a canonical `GateEvent`."""
        resolved_gate = GateType(gate)
        session_id = (
            _first_non_empty_str(
                raw_payload.get("conversation_id"),
                raw_payload.get("conversationId"),
                raw_payload.get("session_id"),
                raw_payload.get("sessionId"),
            )
            or "cursor-session"
        )
        turn_index = _parse_int(
            raw_payload.get("turn_index")
            if raw_payload.get("turn_index") is not None
            else raw_payload.get("generation_id"),
            default=1,
            minimum=1,
        )

        ws_from_roots: str | None = None
        raw_roots = raw_payload.get("workspace_roots")
        if isinstance(raw_roots, list):
            for entry in raw_roots:
                if isinstance(entry, str) and entry.strip():
                    ws_from_roots = entry.strip()
                    break
        workspace_root = (
            _first_non_empty_str(
                raw_payload.get("workspace_root"),
                ws_from_roots,
                raw_payload.get("cwd"),
            )
            or "."
        )

        hook_event_name = _first_non_empty_str(
            raw_payload.get("hook_event_name"),
            raw_payload.get("hookEventName"),
        )
        tool_name = _first_non_empty_str(
            raw_payload.get("tool_name"),
            raw_payload.get("toolName"),
        )
        tool_args: dict[str, Any] = {}
        raw_tool_input = raw_payload.get("tool_input")
        if isinstance(raw_tool_input, dict):
            tool_args = dict(raw_tool_input)
        elif isinstance(raw_tool_input, str) and raw_tool_input.lstrip().startswith("{"):
            try:
                parsed = json.loads(raw_tool_input)
                if isinstance(parsed, dict):
                    tool_args = dict(parsed)
            except ValueError:
                pass
        elif isinstance(raw_payload.get("tool_args"), dict):
            tool_args = dict(raw_payload["tool_args"])

        touched_files: list[str] = []
        raw_touched = raw_payload.get("touched_files")
        if isinstance(raw_touched, list):
            for item in raw_touched:
                if isinstance(item, str) and item.strip() and item.strip() not in touched_files:
                    touched_files.append(item.strip())

        if hook_event_name == "beforeShellExecution" or (
            resolved_gate == GateType.FIREWALL and isinstance(raw_payload.get("command"), str)
        ):
            tool_name = tool_name or "Shell"
            if isinstance(raw_payload.get("command"), str) and raw_payload["command"]:
                tool_args.setdefault("command", raw_payload["command"])
            if isinstance(raw_payload.get("cwd"), str) and raw_payload["cwd"]:
                tool_args.setdefault("cwd", raw_payload["cwd"])
        elif hook_event_name == "beforeMCPExecution":
            tool_name = tool_name or "mcp__unknown"
            for top_k in ("url", "command"):
                if isinstance(raw_payload.get(top_k), str) and raw_payload[top_k]:
                    tool_args.setdefault(top_k, raw_payload[top_k])
        elif hook_event_name == "beforeReadFile" or (
            resolved_gate == GateType.FIREWALL and isinstance(raw_payload.get("file_path"), str)
        ):
            tool_name = tool_name or "Read"
            if isinstance(raw_payload.get("file_path"), str) and raw_payload["file_path"].strip():
                fp = raw_payload["file_path"].strip()
                tool_args.setdefault("file_path", fp)
                if fp not in touched_files:
                    touched_files.append(fp)

        for pk in ("file_path", "path", "target_file"):
            pv = tool_args.get(pk)
            if isinstance(pv, str) and pv.strip() and pv.strip() not in touched_files:
                touched_files.append(pv.strip())

        prompt_text = _first_non_empty_str(
            raw_payload.get("prompt"),
            raw_payload.get("prompt_text"),
        )
        diff_text = _first_non_empty_str(
            raw_payload.get("diff_text"),
            tool_args.get("command"),
            tool_args.get("content"),
        )

        loop_count = _parse_int(raw_payload.get("loop_count"), default=0, minimum=0)
        continuation_active = bool(raw_payload.get("continuation_active", False)) or loop_count > 0

        metadata: dict[str, Any] = {}
        if isinstance(raw_payload.get("metadata"), dict):
            metadata.update(raw_payload["metadata"])
        if hook_event_name is not None:
            metadata.setdefault("hook_event_name", hook_event_name)
        if isinstance(raw_payload.get("attachments"), list):
            metadata["attachments"] = raw_payload["attachments"]
        if isinstance(raw_payload.get("status"), str):
            metadata["status"] = raw_payload["status"]
        if loop_count > 0:
            metadata["loop_count"] = loop_count

        bypass_gates = bool(raw_payload.get("bypass_gates", False)) or (
            prompt_text is not None and "[bypass-gates]" in prompt_text.lower()
        )
        raw_cage = raw_payload.get("assigned_file_cage")
        assigned_file_cage = (
            [item for item in raw_cage if isinstance(item, str) and item.strip()]
            if isinstance(raw_cage, list)
            else None
        )

        return GateEvent(
            gate=resolved_gate,
            session_id=session_id,
            turn_index=turn_index,
            workspace_root=workspace_root,
            harness=self.harness,
            tool_name=tool_name,
            tool_args=tool_args,
            prompt_text=prompt_text,
            assigned_file_cage=assigned_file_cage,
            strike_count=_parse_int(raw_payload.get("strike_count"), default=0, minimum=0),
            touched_files=touched_files,
            diff_text=diff_text,
            continuation_active=continuation_active,
            bypass_gates=bypass_gates,
            metadata=metadata,
        )

    def format_verdict(
        self,
        gate: GateType,
        verdict: GateVerdict,
    ) -> tuple[int, dict[str, Any] | str, str]:
        """Convert `GateVerdict` into Cursor `(exit_code, stdout_payload, stderr_text)`."""
        resolved_gate = GateType(gate)

        if resolved_gate == GateType.INTAKE:
            if verdict.action in {VerdictAction.BLOCK, VerdictAction.PROMOTE}:
                return (0, {"continue": False, "user_message": _format_cursor_message(verdict)}, "")
            if verdict.action == VerdictAction.AUGMENT:
                out: dict[str, Any] = {"continue": True}
                aug = _format_cursor_augment_text(verdict)
                if aug:
                    out["additional_context"] = aug
                return (0, out, "")
            return (0, {"continue": True}, "")

        if resolved_gate in {GateType.FIREWALL, GateType.SUBAGENT_GOVERNOR}:
            if verdict.action in {VerdictAction.BLOCK, VerdictAction.PROMOTE}:
                msg = _format_cursor_message(verdict)
                return (
                    0,
                    {
                        "permission": "deny",
                        "user_message": msg,
                        "agent_message": msg,
                    },
                    "",
                )
            if verdict.action == VerdictAction.AUGMENT:
                out = {"permission": "allow"}
                aug = _format_cursor_augment_text(verdict)
                if aug:
                    out["agent_message"] = aug
                return (0, out, "")
            return (0, {"permission": "allow"}, "")

        # GateType.STOP_AUDIT (`stop`)
        if verdict.action in {VerdictAction.BLOCK, VerdictAction.PROMOTE} or (
            verdict.action == VerdictAction.AUGMENT and bool(verdict.unaddressed_clauses)
        ):
            return (0, {"followup_message": _format_cursor_message(verdict)}, "")
        return (0, {}, "")

    def install_hooks(self, workspace_root: Path) -> Path:
        """Merge fail-closed QuadGate Cursor hooks idempotently into `<workspace_root>/.cursor/hooks.json`."""
        ws_root = Path(workspace_root)
        hooks_path = ws_root / ".cursor" / "hooks.json"
        hooks_path.parent.mkdir(parents=True, exist_ok=True)

        cfg: dict[str, Any] = {}
        if hooks_path.is_file():
            raw_text = hooks_path.read_text(encoding="utf-8")
            if raw_text.strip():
                loaded = json.loads(raw_text)
                if not isinstance(loaded, dict):
                    raise ValueError(
                        f"Expected JSON object in {hooks_path}, got {type(loaded).__name__}."
                    )
                cfg = copy.deepcopy(loaded)

        cfg.setdefault("version", 1)
        cfg["failClosed"] = True

        raw_hooks = cfg.get("hooks")
        if raw_hooks is None:
            hooks: dict[str, Any] = {}
        elif isinstance(raw_hooks, dict):
            hooks = dict(raw_hooks)
        else:
            raise ValueError(
                f"Expected 'hooks' to be a JSON object in {hooks_path}, got {type(raw_hooks).__name__}."
            )

        for event_name, command, fail_closed in _CURSOR_HOOK_SPECS:
            raw_entries = hooks.get(event_name)
            if raw_entries is None:
                entries: list[Any] = []
            elif isinstance(raw_entries, list):
                entries = list(raw_entries)
            else:
                raise ValueError(
                    f"Expected hooks.{event_name!r} to be a JSON list in {hooks_path}."
                )
            hooks[event_name] = _upsert_cursor_hook_entry(entries, command, fail_closed)

        cfg["hooks"] = hooks
        hooks_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
        return hooks_path

    def install_pvq_skills(self, workspace_root: str | Path) -> list[Path]:
        """Install `.cursor/rules/pvq-formal.mdc` idempotently into `workspace_root`."""
        return install_cursor_pvq_skills(workspace_root)


__all__ = ["CursorAdapter"]
