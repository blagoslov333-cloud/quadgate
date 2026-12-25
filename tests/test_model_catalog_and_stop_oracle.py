"""TDD verification suite for Live Model Catalog Router & Tri-State Multilingual/Voice Stop Oracle."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from quadgate.contracts import (
    GateEvent,
    GateType,
    HarnessType,
    ModelTier,
    VerdictAction,
)
from quadgate.kernel.gates import (
    GateEngine,
    StopOracleState,
    classify_stop_oracle_state,
    load_cartridge,
)
from quadgate.kernel.model_catalog import (
    DEFAULT_ACTIVE_SWARM_MODELS,
    LiveModelCatalog,
)


def test_model_catalog_resolves_virtual_roles_legacy_retired_ids_and_omits_unknown(
    tmp_path: Path,
) -> None:
    """Verify virtual roles, retired legacy IDs, live_models.json hot-reload, and safe unknown omit."""
    cat_path = tmp_path / "live_models.json"
    catalog = LiveModelCatalog(catalog_path=cat_path)

    # 1. Default 2026 Antigravity active models
    assert "gemini-4-hydrogen-low" in DEFAULT_ACTIVE_SWARM_MODELS
    assert "gemini-4-hydrogen-high" in DEFAULT_ACTIVE_SWARM_MODELS
    assert "gemini-4-neon-high" in DEFAULT_ACTIVE_SWARM_MODELS
    assert "gemini-4-carbon-high" in DEFAULT_ACTIVE_SWARM_MODELS

    # 2. Virtual roles
    assert catalog.resolve_model("role:planner") == "gemini-4-neon-high"
    assert catalog.resolve_model("role:executor") == "gemini-4-hydrogen-high"
    assert catalog.resolve_model("role:critic") == "gemini-4-carbon-high"
    assert catalog.resolve_model("role:triage") == "gemini-4-hydrogen-low"
    assert catalog.resolve_model("Critic") == "gemini-4-carbon-high"

    # 3. Retired legacy IDs (sim.db CLU-7b9a5542b628) never emit stale IDs
    assert catalog.resolve_model("gemini-3.8-flash-low") == "gemini-4-hydrogen-low"
    assert catalog.resolve_model("gemini-3.8-flash-high") == "gemini-4-hydrogen-high"
    assert catalog.resolve_model("gemini-4-argon-high") == "gemini-4-neon-high"
    assert catalog.resolve_model("gemini-4-argon-medium") == "gemini-4-neon-high"
    assert catalog.resolve_model("gemini-pro-orchestrator-argon") == "gemini-4-neon-high"

    # 4. Unrecognized / invalid unknown model strings return None (safe omit) instead of invalid ID
    assert catalog.resolve_model("gpt-99-nonexistent-turbo") is None
    assert catalog.resolve_model("inherit") is None
    assert catalog.resolve_model("") is None

    # 5. Live hot-reload from ~/.quadgate/live_models.json
    cat_path.write_text(
        json.dumps(
            {
                "active_models": [
                    "gemini-5-alpha-low",
                    "gemini-5-alpha-high",
                    "gemini-5-omega-high",
                    "gemini-5-critic-high",
                ],
                "roles": {
                    "planner": "gemini-5-omega-high",
                    "executor": "gemini-5-alpha-high",
                    "critic": "gemini-5-critic-high",
                    "triage": "gemini-5-alpha-low",
                },
                "tiers": {
                    "floor": "gemini-5-alpha-low",
                    "mid": "gemini-5-alpha-high",
                    "frontier": "gemini-5-omega-high",
                },
            }
        ),
        encoding="utf-8",
    )
    assert catalog.resolve_model("role:planner") == "gemini-5-omega-high"
    assert catalog.resolve_model("role:critic") == "gemini-5-critic-high"
    assert catalog.resolve_model("gemini-3.8-flash-low") == "gemini-5-alpha-low"
    # Model no longer in active_models is rejected/remapped or omitted
    assert catalog.resolve_model("totally-unknown-custom-id") is None


@pytest.mark.asyncio
async def test_gate3_swarm_router_virtual_roles_legacy_remap_and_safe_omit_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify Gate 3 resolves virtual roles, remaps retired argon/3.8-flash, and omits invalid models when catalog is empty."""
    qg_home = tmp_path / "qg_home"
    qg_home.mkdir()
    monkeypatch.setenv("QUADGATE_HOME", str(qg_home))

    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "kernel.py").write_text("def run():\n    return 1\n", encoding="utf-8")

    engine = GateEngine(cartridge=load_cartridge("software_engineering"))

    # 1. Virtual role `role:critic` -> `gemini-4-carbon-high`
    v_critic = await engine.evaluate_gate3_subagent(
        GateEvent(
            gate=GateType.SUBAGENT_GOVERNOR,
            harness=HarnessType.ANTIGRAVITY,
            session_id="g3-1",
            workspace_root=str(ws),
            tool_name="swarm",
            tool_args={
                "action": "add",
                "name": "verifier",
                "model": "role:critic",
                "brief": "Audit security invariants and verify edge cases in kernel.py",
            },
        )
    )
    assert v_critic.updated_model == "gemini-4-carbon-high"
    assert v_critic.updated_tool_args is not None
    assert v_critic.updated_tool_args["model"] == "gemini-4-carbon-high"

    # 2. Retired `gemini-4-argon-high` on complex kernel task -> remapped to `gemini-4-neon-high` (NEVER kept as argon!)
    v_argon = await engine.evaluate_gate3_subagent(
        GateEvent(
            gate=GateType.SUBAGENT_GOVERNOR,
            harness=HarnessType.ANTIGRAVITY,
            session_id="g3-2",
            workspace_root=str(ws),
            tool_name="swarm",
            tool_args={
                "action": "add",
                "name": "arch",
                "model": "gemini-4-argon-high",
                "brief": (
                    "Refactor distributed consensus architecture, concurrency locks, and "
                    "cryptographic authentication state machine across kernel.py"
                ),
            },
        )
    )
    assert v_argon.updated_model == "gemini-4-neon-high"
    assert v_argon.updated_tool_args is not None
    assert v_argon.updated_tool_args["model"] == "gemini-4-neon-high"

    # 3. Empty/unverified live_models.json + unknown invalid model -> omits `model` instead of crashing swarm(action="add")!
    (qg_home / "live_models.json").write_text(
        json.dumps({"active_models": []}),
        encoding="utf-8",
    )
    v_omit = await engine.evaluate_gate3_subagent(
        GateEvent(
            gate=GateType.SUBAGENT_GOVERNOR,
            harness=HarnessType.ANTIGRAVITY,
            session_id="g3-3",
            workspace_root=str(ws),
            tool_name="swarm",
            tool_args={
                "action": "add",
                "name": "worker",
                "model": "retired-invalid-model-xyz",
                "brief": "Add a docstring to kernel.py",
            },
        )
    )
    assert v_omit.updated_model is None
    assert v_omit.updated_tool_args is not None
    assert "model" not in v_omit.updated_tool_args


@pytest.mark.asyncio
async def test_gate4_tristate_stop_oracle_async_blocks_sidecar_voice_and_bulgarian(
    tmp_path: Path,
) -> None:
    """Verify Tri-State Stop Oracle ALLOWs pending/external blocks, sidecar exit-0, voice small-talk, and Bulgarian work turns."""
    ws = tmp_path / "repo"
    ws.mkdir()
    (ws / "parser.py").write_text(
        "def parse_items(items: list[str]) -> list[str]:\n"
        "    return [x.strip() for x in items if x and x.strip()]\n",
        encoding="utf-8",
    )
    engine = GateEngine(cartridge=load_cartridge("software_engineering"))

    # 1. Background / Async / External HITL / CAPTCHA / Quota gates -> PENDING_OR_EXTERNAL_BLOCK -> ALLOW
    for idx, (prompt, diff_evidence, meta) in enumerate(
        [
            (
                "Launch subagents to audit all 6 modules, aggregate findings, and write final_audit.md",
                "Executed tools: invoke_subagent\n\nLaunched 3 background research subagents; waiting for reactive wakeup.",
                {},
            ),
            (
                "Set a 5-minute timer and then deploy staging and run smoke tests",
                "Executed tools: schedule\n\nScheduled 300s timer; ending turn to wait for timer wakeup.",
                {},
            ),
            (
                "Open dashboard, extract metrics, and write report.csv",
                "Executed tools: browser_exec\n\nBlocked by Cloudflare Turnstile CAPTCHA challenge; handing off to user.",
                {},
            ),
            (
                "Run deep research and compile issues/prd.md",
                "Status: QUOTA_CONFIRMATION_REQUIRED — paused waiting for WAITING_HITL approval token.",
                {},
            ),
            (
                "Implement auth, billing, and notifications across 3 services",
                "Executed tools: async_queue",
                {"fullyIdle": False},
            ),
        ]
    ):
        ev = GateEvent(
            gate=GateType.STOP_AUDIT,
            session_id=f"pending-{idx}",
            workspace_root=str(ws),
            current_tier=ModelTier.FRONTIER,
            prompt_text=prompt,
            diff_text=diff_evidence,
            metadata=meta,
        )
        assert classify_stop_oracle_state(ev) == StopOracleState.PENDING_OR_EXTERNAL_BLOCK
        verdict = await engine.evaluate_gate4_stop(ev)
        assert verdict.action == VerdictAction.ALLOW, f"Failed pending case {idx}: {verdict}"

    # 2. Single-branch sidecar `If exit code is 0, stop silently` followed by unconditional clauses
    sidecar_ev = GateEvent(
        gate=GateType.STOP_AUDIT,
        session_id="sidecar-exit0-single",
        workspace_root=str(ws),
        current_tier=ModelTier.FRONTIER,
        prompt_text=(
            "Run python scripts/poll_inbox.py. "
            "If exit code is 0, stop silently. "
            "Read inbox_pending.json and summarize every urgent ticket in digest.md."
        ),
        diff_text="Executed tools: run_command\n\n`poll_inbox.py` finished with exit code 0.",
    )
    assert classify_stop_oracle_state(sidecar_ev) == StopOracleState.SATISFIED
    assert (await engine.evaluate_gate4_stop(sidecar_ev)).action == VerdictAction.ALLOW

    # 3. Short conversational & voice `<talker_agent_context>` small-talk (`<= 4` words)
    for v_idx, voice_prompt in enumerate(
        [
            "Да, супер, благодаря!",
            "Sounds good thanks",
            (
                "<talker_agent_context>\n"
                "[14:00:01] user: \"Implement full multi-module migration and write docs and tests\"\n"
                "[14:01:10] assistant: \"Done! Want anything else?\"\n"
                "[14:01:15] user: \"Супер е, мерси!\"\n"
                "</talker_agent_context>\n"
                "<voice_instructions>Speak naturally and concisely.</voice_instructions>"
            ),
        ]
    ):
        v_ev = GateEvent(
            gate=GateType.STOP_AUDIT,
            session_id=f"voice-{v_idx}",
            workspace_root=str(ws),
            current_tier=ModelTier.FRONTIER,
            prompt_text=voice_prompt,
            diff_text="Executed tools: manage_task\n\nChecked status; all clear.",
        )
        assert classify_stop_oracle_state(v_ev) == StopOracleState.SATISFIED
        assert (await engine.evaluate_gate4_stop(v_ev)).action == VerdictAction.ALLOW

    # 4. Cyrillic / Bulgarian engineering prompt with English Python code mutation (`touched_files` + `diff_text`)
    bg_done_ev = GateEvent(
        gate=GateType.STOP_AUDIT,
        session_id="bg-done-1",
        workspace_root=str(ws),
        current_tier=ModelTier.FRONTIER,
        touched_files=["parser.py"],
        prompt_text=(
            "Оправи бъга при обработката на празни елементи в списъка и "
            "почисти излишните празни интервали. Не пипай конфигурацията."
        ),
        diff_text=(
            "def parse_items(items: list[str]) -> list[str]:\n"
            "    return [x.strip() for x in items if x and x.strip()]\n"
        ),
    )
    v_bg_done = await engine.evaluate_gate4_stop(bg_done_ev)
    assert v_bg_done.action == VerdictAction.ALLOW, f"False block on completed BG turn: {v_bg_done}"


@pytest.mark.asyncio
async def test_gate4_preserves_missing_deliverable_detection_on_english_and_bulgarian_clauses(
    tmp_path: Path,
) -> None:
    """Verify unexecuted engineering clauses in BOTH English and Bulgarian still trigger FAILED_ACTIONABLE (AUGMENT)."""
    ws = tmp_path / "repo_missing"
    ws.mkdir()
    auth_code = "def login(user: str) -> bool:\n    return bool(user)\n"
    (ws / "auth.py").write_text(auth_code, encoding="utf-8")

    engine = GateEngine(cartridge=load_cartridge("software_engineering"))

    # 1. English multi-clause with missing unit tests & CHANGELOG.md
    en_inc = await engine.evaluate_gate4_stop(
        GateEvent(
            gate=GateType.STOP_AUDIT,
            session_id="en-missing",
            workspace_root=str(ws),
            current_tier=ModelTier.FRONTIER,
            touched_files=["auth.py"],
            prompt_text="Implement login in auth.py, write unit tests in test_auth.py, and update CHANGELOG.md",
            diff_text=auth_code,
        )
    )
    assert en_inc.action == VerdictAction.AUGMENT
    assert len(en_inc.unaddressed_clauses) >= 2

    # 2. Bulgarian multi-clause with missing unit tests & CHANGELOG.md
    bg_inc = await engine.evaluate_gate4_stop(
        GateEvent(
            gate=GateType.STOP_AUDIT,
            session_id="bg-missing-1",
            workspace_root=str(ws),
            current_tier=ModelTier.FRONTIER,
            touched_files=["auth.py"],
            prompt_text="Реализирай функцията за вход в auth.py, напиши тестове и обнови CHANGELOG.md",
            diff_text=auth_code,
        )
    )
    assert bg_inc.action == VerdictAction.AUGMENT
    assert len(bg_inc.unaddressed_clauses) >= 2

    # 3. Bulgarian multi-file directive where second file (`gateway.py`) was never touched
    bg_missing_file = await engine.evaluate_gate4_stop(
        GateEvent(
            gate=GateType.STOP_AUDIT,
            session_id="bg-missing-2",
            workspace_root=str(ws),
            current_tier=ModelTier.FRONTIER,
            touched_files=["auth.py"],
            prompt_text="Добави проверка за вход в auth.py и добави лимит на заявките в gateway.py",
            diff_text=auth_code,
        )
    )
    assert bg_missing_file.action == VerdictAction.AUGMENT
    assert any("gateway.py" in c for c in bg_missing_file.unaddressed_clauses)
