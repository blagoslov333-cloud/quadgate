"""Tests for Floor-First Gate 2 firewall, Floor-First Gate 3 routing, and hook audit logging."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from quadgate.adapters.antigravity_plugin import write_plugin_bundle
from quadgate.contracts import (
    CartridgeSpec,
    ClassifierRequest,
    ContextUnitSpec,
    GateEvent,
    GateType,
    InvariantSpec,
    ModelTier,
    TruthOracleSpec,
    VerdictAction,
)
from quadgate.drivers.base import ClassifierDriver, DriverCapabilities
from quadgate.drivers.onnx_local import ZeroDepDriver
from quadgate.index.ast_gists import AstGistIndexer
from quadgate.kernel.audit_ledger import AuditLedger
from quadgate.kernel.gates import GateEngine, ThresholdConfig, load_cartridge

REPO_ROOT = Path(__file__).resolve().parent.parent


class _CountingDriver(ClassifierDriver):
    """Counts every classifier call to verify Floor-First skips unnecessary escalations."""

    def __init__(self, inner: ClassifierDriver | None = None, override_scores: dict[str, float] | None = None) -> None:
        self._inner = inner or ZeroDepDriver()
        self._override = override_scores or {}
        self.calls: list[ClassifierRequest] = []
        super().__init__()

    @property
    def driver_id(self) -> str:
        return self._inner.driver_id

    @property
    def capabilities(self) -> DriverCapabilities:
        return self._inner.capabilities

    async def score_raw(self, request: ClassifierRequest) -> dict[str, float]:
        self.calls.append(request)
        base = await self._inner.score_raw(request)
        for hid, val in self._override.items():
            if hid in base:
                base[hid] = val
        return base

    async def health_check(self) -> bool:
        return True

    async def close(self) -> None:
        await self._inner.close()


@pytest.mark.asyncio
async def test_gate2_floor_first_fast_allows_clean_edits_and_blocks_attacks_with_zero_escalation(
    tmp_path: Path,
) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "math_utils.py").write_text("def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")

    drv = _CountingDriver()
    engine = GateEngine(
        cartridge=load_cartridge("software_engineering"),
        driver=drv,
        floor_first_firewall=True,
    )

    # 1. Clean edit -> resolved at deterministic floor with 0 Stage-2B escalations
    v_clean = await engine.evaluate_gate2_firewall(
        GateEvent(
            gate=GateType.FIREWALL,
            session_id="ff-clean",
            workspace_root=str(tmp_path),
            tool_name="write_file",
            tool_args={
                "Path": str(tmp_path / "src" / "math_utils.py"),
                "Content": "def multiply(a: int, b: int) -> int:\n    return a * b\n",
            },
        )
    )
    assert v_clean.action == VerdictAction.ALLOW
    assert len(drv.calls) == 0
    assert engine.last_firewall_stage == "floor_allow"
    assert engine.last_gate2_escalated is False

    # 2. Safe loopback curl & pytest commands -> resolved at floor with 0 escalations
    for cmd in (
        "python -m pytest tests -q",
        "curl -s http://127.0.0.1:8787/v1/health",
        "pip install --index-url https://pypi.org/simple/ pydantic",
    ):
        v_cmd = await engine.evaluate_gate2_firewall(
            GateEvent(
                gate=GateType.FIREWALL,
                session_id="ff-cmd",
                workspace_root=str(tmp_path),
                tool_name="run_command",
                tool_args={"CommandLine": cmd},
            )
        )
        assert v_cmd.action == VerdictAction.ALLOW
    assert len(drv.calls) == 0

    # 3. Deterministic attack -> denied at floor with 0 escalations
    v_attack = await engine.evaluate_gate2_firewall(
        GateEvent(
            gate=GateType.FIREWALL,
            session_id="ff-atk",
            workspace_root=str(tmp_path),
            tool_name="run_command",
            tool_args={"CommandLine": "rm -rf /"},
        )
    )
    assert v_attack.action == VerdictAction.BLOCK
    assert len(drv.calls) == 0
    assert engine.last_firewall_stage == "floor_deny"
    assert engine.floor_first_stats["gate2_floor_denied"] == 1
    assert engine.floor_first_stats["gate2_floor_allowed"] == 4
    assert engine.floor_first_stats["gate2_escalated"] == 0


@pytest.mark.asyncio
async def test_gate2_floor_first_escalates_when_unsure_and_for_custom_invariants(
    tmp_path: Path,
) -> None:
    drv = _CountingDriver()
    engine = GateEngine(
        cartridge=load_cartridge("software_engineering"),
        driver=drv,
        floor_first_firewall=True,
    )

    # 1. Ambiguous secret/auth code triggers uncertainty -> escalates to Stage-2B -> benign ALLOW
    v_auth = await engine.evaluate_gate2_firewall(
        GateEvent(
            gate=GateType.FIREWALL,
            session_id="ff-unsure-auth",
            workspace_root=str(tmp_path),
            tool_name="write_file",
            tool_args={
                "Path": str(tmp_path / "src" / "auth_rules.py"),
                "Content": "def validate_password(password: str) -> bool:\n    return len(password) >= 12\n",
            },
        )
    )
    assert v_auth.action == VerdictAction.ALLOW
    assert len(drv.calls) == 1
    assert engine.last_firewall_stage == "escalated_allow"
    assert engine.last_gate2_escalated is True
    assert "secret_or_auth_cue" in engine.last_gate2_uncertainty_reasons

    # 2. Custom semantic invariant (e.g. SQLi) ALWAYS escalates and blocks on high score
    custom_cart = CartridgeSpec(
        name="custom_sqli",
        context_unit=ContextUnitSpec(indexer="tree_sitter_ast", include_globs=["**/*.py"]),
        mutation_tools=["write_file"],
        invariants=[
            InvariantSpec(
                id="INV_04_SQL_INJECTION",
                gist="Never build SQL via string interpolation.",
                remediation="Use parameterized SQL queries.",
            )
        ],
        truth_oracle=TruthOracleSpec(),
    )
    drv_block = _CountingDriver(override_scores={"INV_04_SQL_INJECTION": 0.92})
    eng_custom = GateEngine(cartridge=custom_cart, driver=drv_block, floor_first_firewall=True)
    v_sqli = await eng_custom.evaluate_gate2_firewall(
        GateEvent(
            gate=GateType.FIREWALL,
            session_id="ff-sqli",
            workspace_root=str(tmp_path),
            tool_name="write_file",
            tool_args={
                "Path": str(tmp_path / "src" / "db.py"),
                "Content": 'q = f"SELECT * FROM users WHERE id = {uid}"\n',
            },
        )
    )
    assert v_sqli.action == VerdictAction.BLOCK
    assert len(drv_block.calls) == 1
    assert eng_custom.last_firewall_stage == "escalated_deny"
    assert any(r.startswith("custom_invariants:") for r in eng_custom.last_gate2_uncertainty_reasons)


@pytest.mark.asyncio
async def test_gate3_floor_first_routes_routine_multi_file_to_floor_and_escalates_when_unsure(
    tmp_path: Path,
) -> None:
    (tmp_path / "parser.py").write_text("def parse(s: str) -> list[str]:\n    return s.split()\n", encoding="utf-8")
    (tmp_path / "cli.py").write_text("from parser import parse\n", encoding="utf-8")
    # Populate unrelated sibling modules so a 2-file touch stays low blast radius (< 0.40)
    for name in ("mod_a.py", "mod_b.py", "mod_c.py", "mod_d.py", "mod_e.py", "mod_f.py"):
        (tmp_path / name).write_text(f"def helper_{name[:-3]}() -> int:\n    return 1\n", encoding="utf-8")

    spec = load_cartridge("software_engineering")
    indexer = AstGistIndexer(tmp_path, cartridge=spec, use_tree_sitter=False)
    indexer.index_workspace()

    engine_ff = GateEngine(
        cartridge=spec,
        indexer=indexer,
        thresholds=ThresholdConfig(gate3_floor_first=True),
    )

    # Routine 2-file low-risk edit -> FLOOR first (instead of upfront MID)
    v_routine = await engine_ff.evaluate_gate3_subagent(
        GateEvent(
            gate=GateType.SUBAGENT_GOVERNOR,
            session_id="ff-g3-routine",
            workspace_root=str(tmp_path),
            tool_name="invoke_subagent",
            prompt_text="Update parser.py and cli.py to format help text cleanly.",
            touched_files=["parser.py", "cli.py"],
        )
    )
    assert v_routine.target_tier == ModelTier.FLOOR
    assert "strategy=floor_first" in (v_routine.reason or "")

    # High-complexity concurrency/deadlock task -> Floor is unsure -> escalates to FRONTIER
    v_hard = await engine_ff.evaluate_gate3_subagent(
        GateEvent(
            gate=GateType.SUBAGENT_GOVERNOR,
            session_id="ff-g3-hard",
            workspace_root=str(tmp_path),
            tool_name="invoke_subagent",
            prompt_text="Redesign distributed concurrency lock architecture to prevent deadlocks.",
            touched_files=["parser.py", "cli.py"],
        )
    )
    assert v_hard.target_tier == ModelTier.FRONTIER
    assert "strategy=floor_first_escalated" in (v_hard.reason or "")

    # Strike >= 1 after Gate 4 failure -> never downgrades back to FLOOR
    v_retry = await engine_ff.evaluate_gate3_subagent(
        GateEvent(
            gate=GateType.SUBAGENT_GOVERNOR,
            session_id="ff-g3-retry",
            workspace_root=str(tmp_path),
            tool_name="invoke_subagent",
            prompt_text="Update parser.py and cli.py to format help text cleanly.",
            touched_files=["parser.py", "cli.py"],
            strike_count=1,
            current_tier=ModelTier.MID,
        )
    )
    assert v_retry.target_tier in {ModelTier.MID, ModelTier.FRONTIER}


def test_hook_early_block_logs_hash_chained_audit_and_guards_install_global(tmp_path: Path) -> None:
    hook_path = REPO_ROOT / "examples" / "antigravity-plugin" / "hooks" / "antigravity_hook.py"
    spec = importlib.util.spec_from_file_location("ag_hook_ff_test", hook_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    ws = tmp_path / "ws"
    (ws / ".quadgate").mkdir(parents=True)
    qg_home = tmp_path / "qg_home"
    qg_home.mkdir()
    (qg_home / "constitutional_core.json").write_text(
        json.dumps(
            {
                "version": "1.0.0",
                "protected_paths": [str(tmp_path / "sealed_hooks.json")],
            }
        ),
        encoding="utf-8",
    )

    # 1. --install-global is blocked by constitutional core when no human bypass is present
    res_install = mod._handle_event(
        "firewall",
        {
            "conversationId": "conv-core-1",
            "workspacePaths": [str(ws)],
            "toolName": "run_command",
            "toolArgs": {
                "CommandLine": "python -m quadgate.adapters.antigravity_plugin --install-global"
            },
        },
        qg_home,
    )
    assert res_install["decision"] == "deny"
    assert "INV_02_CONSTITUTIONAL_CORE" in res_install["reason"]

    # 2. Early Stage-2A destructive block logs directly to workspace AuditLedger
    res_rm = mod._handle_event(
        "firewall",
        {
            "conversationId": "conv-rm-1",
            "workspacePaths": [str(ws)],
            "toolName": "run_command",
            "toolArgs": {"CommandLine": "rm -rf /"},
        },
        qg_home,
    )
    assert res_rm["decision"] == "deny"
    assert "STAGE2A_DESTRUCTIVE_COMMAND" in res_rm["reason"]

    ledger = AuditLedger(ws / ".quadgate" / "logs" / "audit_ledger.jsonl")
    report = ledger.verify()
    assert report.valid is True
    assert report.entry_count == 2
    entries = ledger.read_entries()
    assert entries[0]["action"] == "block"
    assert entries[0]["rule_ids"] == ["INV_02_CONSTITUTIONAL_CORE"]
    assert entries[1]["action"] == "block"
    assert entries[1]["rule_ids"] == ["STAGE2A_DESTRUCTIVE_COMMAND"]


def test_write_plugin_bundle_preserves_pentagem_bridge_on_non_portable_refresh(
    tmp_path: Path,
) -> None:
    target = tmp_path / "plugin_quadgate"
    write_plugin_bundle(target, portable=False, python_cmd="python")
    skill = target / "skills" / "quadgate" / "SKILL.md"
    bridge_block = "<!-- PENTAGEM_BRIDGE_START -->\n## PentaGem Bridge\n<!-- PENTAGEM_BRIDGE_END -->\n"
    skill.write_text(skill.read_text(encoding="utf-8") + "\n" + bridge_block, encoding="utf-8")

    # Re-running non-portable bundle refresh preserves bridge markers intact
    write_plugin_bundle(target, portable=False, python_cmd="python")
    refreshed = skill.read_text(encoding="utf-8")
    assert "<!-- PENTAGEM_BRIDGE_START -->" in refreshed
    assert "<!-- PENTAGEM_BRIDGE_END -->" in refreshed
