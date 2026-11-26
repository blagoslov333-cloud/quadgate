"""Vertical TDD tests for PVQ-Stack Antigravity plugin skills, Swarm playbooks, and MCP tools."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest

from quadgate.adapters.antigravity_plugin import (
    export_plugin_zip,
    get_pvq_swarm_playbook_templates,
    install_global_plugin,
    write_plugin_bundle,
)
from quadgate.adapters.mcp_bridge import (
    TOOLS,
    DaemonAuthError,
    DaemonUnavailableError,
    McpBridgeAdapter,
)
from quadgate.kernel.daemon import DaemonConfig, QuadGateDaemon
from quadgate.kernel.gates import TierModelConfig


@pytest.fixture(autouse=True)
def _isolate_quadgate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Ensure tests never leak to host ~/.quadgate or live cloud drivers."""
    monkeypatch.setenv("QUADGATE_HOME", str(tmp_path / "_isolated_qg_home"))
    monkeypatch.delenv("QUADGATE_DAEMON_URL", raising=False)
    monkeypatch.delenv("QUADGATE_DAEMON_PORT", raising=False)
    monkeypatch.delenv("QUADGATE_DAEMON_HOST", raising=False)
    monkeypatch.delenv("QUADGATE_DAEMON_TOKEN", raising=False)
    monkeypatch.delenv("QUADGATE_TOKEN_PATH", raising=False)
    monkeypatch.delenv("QUADGATE_STATE_PATH", raising=False)


def test_plugin_bundle_and_install_global_include_pvq_skills_and_blind_swarm_playbook(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    # 1. Portable bundle export has all 4 PVQ skills + blind Extractor/Breaker playbook + zero secrets/paths
    export_dir = tmp_path / "portable_plugin"
    write_plugin_bundle(export_dir, portable=True)
    zip_path = tmp_path / "quadgate-pvq.zip"
    export_plugin_zip(export_dir, zip_path)

    expected_files = (
        "skills/quadgate/SKILL.md",
        "skills/pvq-create/SKILL.md",
        "skills/pvq-verify/SKILL.md",
        "skills/pvq-maintain/SKILL.md",
        "skills/pvq-statechart/SKILL.md",
        "playbooks/pvq_swarm_extractor_breaker.md",
        "README.md",
    )
    for rel in expected_files:
        fpath = export_dir / rel
        assert fpath.is_file(), f"Missing exported PVQ plugin artifact: {rel}"
        text = fpath.read_text(encoding="utf-8")
        assert "C:\\Users\\" not in text and "C:/Users/" not in text
        assert "AQ." not in text and "AIza" not in text

    with zipfile.ZipFile(zip_path, "r") as zf:
        zip_names = set(zf.namelist())
    for rel in expected_files:
        assert f"quadgate/{rel}" in zip_names

    # 2. Monkeypatched Path.home() install_global_plugin writes to fake home only
    fake_home = tmp_path / "fake_home"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    installed_dir = install_global_plugin()
    assert installed_dir == fake_home / ".gemini" / "config" / "plugins" / "quadgate"
    for rel in expected_files:
        assert (installed_dir / rel).is_file()

    # 3. Verify pvq-create enforces mandatory red-first mutation before sealing lock + SPEC_AUDIT.md
    create_skill = (installed_dir / "skills" / "pvq-create" / "SKILL.md").read_text(encoding="utf-8")
    low_create = create_skill.lower()
    assert "red-first" in low_create or "red first" in low_create
    assert "mutate" in low_create
    assert "counterexample" in low_create
    assert ".formal/invariants.lock" in create_skill
    assert "SPEC_AUDIT.md" in create_skill
    assert "pvq_solve" in create_skill

    # 4. Verify pvq-verify, pvq-maintain, pvq-statechart, and quadgate skill/README contents
    verify_skill = (installed_dir / "skills" / "pvq-verify" / "SKILL.md").read_text(encoding="utf-8")
    assert "pvq_check_invariants" in verify_skill
    assert "pvq_solve" in verify_skill
    assert "verify-status --json" in verify_skill
    assert "Deterministic Domination" in verify_skill

    maintain_skill = (installed_dir / "skills" / "pvq-maintain" / "SKILL.md").read_text(encoding="utf-8")
    assert "pvq_triage_trace" in maintain_skill
    assert "1-strike" in maintain_skill.lower() or "1-strike" in maintain_skill
    assert ".formal/invariants.lock" in maintain_skill
    assert "[bypass-gates]" in maintain_skill

    statechart_skill = (installed_dir / "skills" / "pvq-statechart" / "SKILL.md").read_text(encoding="utf-8")
    assert "stateDiagram-v2" in statechart_skill
    assert "flowchart" in statechart_skill
    assert ".breaks" in statechart_skill
    assert "zero Chromium" in statechart_skill or "without Chromium" in statechart_skill.lower() or "no Chromium" in statechart_skill

    qg_skill = (installed_dir / "skills" / "quadgate" / "SKILL.md").read_text(encoding="utf-8")
    readme_text = (installed_dir / "README.md").read_text(encoding="utf-8")
    for tool_name in ("pvq_solve", "pvq_check_invariants", "pvq_triage_trace"):
        assert tool_name in qg_skill
        assert tool_name in readme_text

    # 4b. Verify always-on AGENTS.md Rule 5 and proactive trigger descriptions on all 4 pvq-* skills
    agents_rules = (installed_dir / "rules" / "AGENTS.md").read_text(encoding="utf-8")
    for marker in (
        "PVQ-Stack",
        "pvq-create",
        "pvq_triage_trace",
        "pvq_check_invariants",
        "pvq_solve",
        "Deterministic Domination",
    ):
        assert marker in agents_rules

    for skill_text in (create_skill, verify_skill, maintain_skill, statechart_skill):
        desc_line = next(
            line for line in skill_text.splitlines() if line.startswith("description:")
        )
        assert "Use proactively" in desc_line or "Use when" in desc_line

    # 5. Verify blind Extractor vs. Breaker Swarm playbook + helper
    templates = get_pvq_swarm_playbook_templates()
    assert "pvq_swarm_extractor_breaker.md" in templates
    playbook_text = (installed_dir / "playbooks" / "pvq_swarm_extractor_breaker.md").read_text(
        encoding="utf-8"
    )
    assert playbook_text == templates["pvq_swarm_extractor_breaker.md"]
    assert "pvq-spec-extractor" in playbook_text
    assert "pvq-adversarial-breaker" in playbook_text
    assert "WRITE: specs/**" in playbook_text
    assert "WRITE: tests/.repro/**" in playbook_text
    assert "FORBIDDEN:" in playbook_text and ".formal/invariants.lock" in playbook_text
    assert "blind" in playbook_text.lower()
    assert "@pvq-adversarial-breaker" in playbook_text
    assert "@verifier-fast" in playbook_text
    assert "@coordinator" in playbook_text


def _sample_valid_triad_spec() -> dict[str, Any]:
    return {
        "spec_id": "mcp_ledger_transfer",
        "fn_name": "debit_and_finish",
        "initial_state": {"balance": 10, "done": False},
        "actions": [
            {
                "name": "DebitAndFinish",
                "guard": "not done and balance >= 5",
                "updates": {"balance": "balance - 5", "done": "True"},
            }
        ],
        "safety_invariants": ["balance >= 0"],
        "canary_predicates": ["done == True"],
        "liveness_predicates": ["done == True"],
    }


async def test_mcp_pvq_solve_fallback_and_live_daemon_modes(tmp_path: Path) -> None:
    # 1. Fallback mode (no daemon configured) exposes 9 tools and runs SyncTier1Runner + Tier-2 trace
    adapter = McpBridgeAdapter(fallback_mode=True)
    list_resp = await adapter.handle_rpc_request(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    )
    assert list_resp is not None
    assert len(list_resp["result"]["tools"]) == len(TOOLS) == 9
    assert [t["name"] for t in list_resp["result"]["tools"]] == [
        "quadgate_context_sieve",
        "quadgate_verify_mutation",
        "quadgate_audit_completion",
        "pvq_solve",
        "pvq_check_invariants",
        "pvq_triage_trace",
        "quadgate_context_slice",
        "quadgate_state_facts",
        "quadgate_index_maintain",
    ]

    # Sync Triad pass via fallback
    solve_resp = await adapter.handle_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "pvq_solve",
                "arguments": {
                    "workspace_root": str(tmp_path),
                    "spec": _sample_valid_triad_spec(),
                    "fn_name": "debit_and_finish",
                },
            },
        }
    )
    assert solve_resp is not None
    assert solve_resp["result"]["isError"] is False
    solve_data = json.loads(solve_resp["result"]["content"][0]["text"])
    assert solve_data["fallback_mode"] is True
    assert solve_data["passed"] is True
    assert solve_data["status"] == "provisional_pass"
    assert solve_data["triad"]["safety_passed"] is True
    assert solve_data["triad"]["non_vacuity_passed"] is True
    assert solve_data["triad"]["liveness_passed"] is True

    # FastCheck JS async race caught via fallback
    js_race = tmp_path / "race.mjs"
    js_race.write_text(
        """
export async function property(scheduler) {
  let balance = 10;
  let charged = 0;
  async function withdraw() {
    const snap = balance;
    await scheduler.schedule(async () => {}, "yield");
    if (snap >= 10) {
      balance = snap - 10;
      charged += 1;
    }
  }
  await Promise.all([
    scheduler.schedule(() => withdraw(), "w1"),
    scheduler.schedule(() => withdraw(), "w2"),
  ]);
  if (charged > 1) {
    throw new Error("double_spend");
  }
}
""".strip()
        + "\n",
        encoding="utf-8",
    )
    fc_resp = await adapter.handle_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "pvq_solve",
                "arguments": {
                    "workspace_root": str(tmp_path),
                    "solver": "fast_check",
                    "target": str(js_race),
                    "seed": 7,
                    "max_runs": 12,
                },
            },
        }
    )
    assert fc_resp is not None
    fc_data = json.loads(fc_resp["result"]["content"][0]["text"])
    assert fc_data["fallback_mode"] is True
    assert fc_data["passed"] is False
    assert fc_data["verdict"]["action"] in {"block", "promote"}

    # Hypothesis StatefulMachine python_target via fallback
    py_machine = tmp_path / "ledger_machine.py"
    py_machine.write_text(
        """
from quadgate.pvq.property_shims import StatefulMachine, stateful_invariant, stateful_rule

class GoodLedger(StatefulMachine):
    def __init__(self) -> None:
        self.balance = 5

    @stateful_rule()
    def spend_one(self) -> None:
        if self.balance > 0:
            self.balance -= 1

    @stateful_invariant()
    def non_negative(self) -> None:
        assert self.balance >= 0
""".lstrip(),
        encoding="utf-8",
    )
    hyp_resp = await adapter.handle_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "pvq_solve",
                "arguments": {
                    "workspace_root": str(tmp_path),
                    "solver": "hypothesis",
                    "python_target": str(py_machine),
                    "machine_class": "GoodLedger",
                    "seed": 3,
                },
            },
        }
    )
    assert hyp_resp is not None
    assert hyp_resp["result"]["isError"] is False
    hyp_data = json.loads(hyp_resp["result"]["content"][0]["text"])
    assert hyp_data["fallback_mode"] is True
    assert hyp_data["passed"] is True
    assert hyp_data["result"]["backend"] == "hypothesis"

    # Tier-2 trace check via fallback
    tla_spec = "---- MODULE M ----\nInit == x = 0\nNext == x' = x + 1\n====\n"
    t2_resp = await adapter.handle_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "pvq_solve",
                "arguments": {
                    "workspace_root": str(tmp_path),
                    "solver": "tlc",
                    "spec_text": tla_spec,
                    "trace_events": [{"x": 0}, {"x": 1}],
                },
            },
        }
    )
    assert t2_resp is not None
    t2_data = json.loads(t2_resp["result"]["content"][0]["text"])
    assert t2_data["fallback_mode"] is True
    assert t2_data["passed"] is True
    adapter.close()

    # 2. Live ephemeral-port QuadGateDaemon mode (solve + enqueue)
    qg_home = tmp_path / "daemon_home"
    daemon = QuadGateDaemon(
        DaemonConfig(host="127.0.0.1", port=0),
        home_dir=qg_home,
        tiers=TierModelConfig(frontier="pro", mid="flash", floor="flash_lite"),
    )
    await daemon.start()
    try:
        live_adapter = McpBridgeAdapter(
            daemon_url=f"http://127.0.0.1:{daemon.bound_port}",
            token_path=daemon.token_path,
            fallback_mode=False,
        )
        # serve_stdio over JSON-RPC 2.0 against live daemon
        reqs = [
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 10,
                    "method": "tools/call",
                    "params": {
                        "name": "pvq_solve",
                        "arguments": {
                            "workspace_root": str(tmp_path),
                            "spec": _sample_valid_triad_spec(),
                            "fn_name": "debit_and_finish",
                        },
                    },
                }
            ),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 11,
                    "method": "tools/call",
                    "params": {
                        "name": "pvq_solve",
                        "arguments": {
                            "workspace_root": str(tmp_path),
                            "solver": "tlc",
                            "spec_text": tla_spec,
                            "fn_name": "debit_and_finish",
                            "enqueue": True,
                        },
                    },
                }
            ),
        ]
        stdin = io.StringIO("\n".join(reqs) + "\n")
        stdout = io.StringIO()
        rc = await live_adapter.serve_stdio(stdin=stdin, stdout=stdout)
        assert rc == 0
        out_lines = [json.loads(line) for line in stdout.getvalue().splitlines() if line.strip()]
        assert len(out_lines) == 2

        d_solve = json.loads(out_lines[0]["result"]["content"][0]["text"])
        assert d_solve["fallback_mode"] is False
        assert d_solve["passed"] is True
        assert d_solve["status"] == "provisional_pass"

        d_enq = json.loads(out_lines[1]["result"]["content"][0]["text"])
        assert d_enq["fallback_mode"] is False
        assert d_enq["status"] == "queued"
        assert d_enq["job_id"]

        # Auth failure propagates as DaemonAuthError (not swallowed into fallback)
        bad_auth_adapter = McpBridgeAdapter(
            daemon_url=f"http://127.0.0.1:{daemon.bound_port}",
            daemon_token="wrong-token",
            fallback_mode=True,
        )
        with pytest.raises(DaemonAuthError):
            await bad_auth_adapter._call_daemon_pvq(
                "/v1/pvq/solve",
                {"workspace_root": str(tmp_path), "spec": _sample_valid_triad_spec()},
            )

        # Unreachable daemon with fallback_mode=False raises DaemonUnavailableError
        dead_adapter = McpBridgeAdapter(
            daemon_url="http://127.0.0.1:1",
            daemon_token="tok",
            fallback_mode=False,
        )
        with pytest.raises(DaemonUnavailableError):
            await dead_adapter._run_pvq_solve(
                {"workspace_root": str(tmp_path), "spec": _sample_valid_triad_spec()}
            )
        live_adapter.close()
        bad_auth_adapter.close()
        dead_adapter.close()
    finally:
        await daemon.stop()


async def test_mcp_pvq_check_invariants_and_triage_trace_fallback_and_daemon(
    tmp_path: Path,
) -> None:
    from quadgate.contracts import (
        SolverBackend,
        VerificationReceipt,
        VerificationStatus,
        VerificationTier,
    )
    from quadgate.pvq.locks import refresh_invariants_lock
    from quadgate.pvq.spec_audit import build_spec_audit_card, upsert_spec_audit_md

    # Prepare workspace with locked spec, valid Python code, and 3-line SPEC_AUDIT.md
    spec_text = """
assertion AlwaysNonNeg: balance >= 0
canary ReachedDone: done == True
always eventually Done: done == True
action Step1:
    balance = balance - 1
action Step2:
    done = True
""".lstrip()
    spec_file = tmp_path / ".formal" / "ledger.fizz"
    spec_file.parent.mkdir(parents=True, exist_ok=True)
    spec_file.write_text(spec_text, encoding="utf-8")
    refresh_invariants_lock(tmp_path, ".formal/ledger.fizz", spec_text)

    code_file = tmp_path / "ledger.py"
    code_file.write_text(
        "async def debit(client):\n    await client.post('/debit')\n",
        encoding="utf-8",
    )

    receipt = VerificationReceipt(
        receipt_id="rcpt-1",
        workspace_hash="ws1234",
        fn_name="debit",
        fn_ast_hash="ast1234",
        solver=SolverBackend.FIZZBEE,
        status=VerificationStatus.SEALED,
        tier=VerificationTier.SYNC_TIER1,
        receipt_sha256="a" * 64,
    )
    card = build_spec_audit_card(
        receipt,
        module_name="ledger.py",
        fn_name="debit",
        workspace_root=tmp_path,
        spec_path=".formal/ledger.fizz",
        states_checked=4,
        proven_law="balance never drops below 0",
        assumed_preconditions="client.post responds within 5s",
        out_of_scope="external settlement gateway",
    )
    upsert_spec_audit_md(tmp_path, card)

    # 1. Fallback mode: check_invariants passes valid lock + 2 transitions for 1 yield + SPEC_AUDIT.md
    adapter = McpBridgeAdapter(fallback_mode=True)
    ok_resp = await adapter.handle_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "pvq_check_invariants",
                "arguments": {
                    "workspace_root": str(tmp_path),
                    "target_path": ".formal/ledger.fizz",
                    "proposed_text": spec_text,
                    "code_path": "ledger.py",
                    "target_fn": "debit",
                    "check_spec_audit": True,
                },
            },
        }
    )
    assert ok_resp is not None
    ok_data = json.loads(ok_resp["result"]["content"][0]["text"])
    assert ok_data["fallback_mode"] is True
    assert ok_data["passed"] is True
    assert ok_data["lock_ok"] is True
    assert ok_data["atomicity_ok"] is True
    assert ok_data["spec_audit_errors"] == []

    # Tampered invariant rejected deterministically
    tampered = spec_text.replace("balance >= 0", "balance >= -100")
    bad_resp = await adapter.handle_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "pvq_check_invariants",
                "arguments": {
                    "workspace_root": str(tmp_path),
                    "target_path": ".formal/ledger.fizz",
                    "proposed_text": tampered,
                },
            },
        }
    )
    assert bad_resp is not None
    bad_data = json.loads(bad_resp["result"]["content"][0]["text"])
    assert bad_data["fallback_mode"] is True
    assert bad_data["passed"] is False
    assert bad_data["lock_ok"] is False

    # Fallback mode: pvq_triage_trace classifies bug + renders stateDiagram-v2 + AST drift skip
    triage_resp = await adapter.handle_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "pvq_triage_trace",
                "arguments": {
                    "workspace_root": str(tmp_path),
                    "failure_reason": "Safety invariant balance >= 0 violated",
                    "strike_count": 0,
                    "diagram_type": "stateDiagram-v2",
                    "state_graph": {
                        "nodes": [
                            {"id": "s0", "label": "INIT"},
                            {"id": "s1", "label": "OVERDRAWN"},
                        ],
                        "edges": [{"from": "s0", "to": "s1", "action": "debit"}],
                        "initial": "s0",
                        "terminal": [],
                        "failing": ["s1"],
                    },
                    "old_function_hashes": {"debit": "h1"},
                    "new_function_hashes": {"debit": "h1"},
                },
            },
        }
    )
    assert triage_resp is not None
    triage_data = json.loads(triage_resp["result"]["content"][0]["text"])
    assert triage_data["fallback_mode"] is True
    assert triage_data["root_cause"] == "REAL_CODE_BUG"
    assert triage_data["healing_decision"]["action"] == "block"
    assert triage_data["healing_decision"]["allow_lock_relaxation"] is False
    assert "stateDiagram-v2" in triage_data["mermaid"]
    assert ".breaks" in triage_data["mermaid"]
    assert triage_data["triage"]["skipped"] is True
    adapter.close()

    # 2. Live daemon mode for check-invariants + triage-trace over serve_stdio
    qg_home = tmp_path / "daemon_home"
    daemon = QuadGateDaemon(
        DaemonConfig(host="127.0.0.1", port=0),
        home_dir=qg_home,
        tiers=TierModelConfig(frontier="pro", mid="flash", floor="flash_lite"),
    )
    await daemon.start()
    try:
        live_adapter = McpBridgeAdapter(
            daemon_url=f"http://127.0.0.1:{daemon.bound_port}",
            token_path=daemon.token_path,
            fallback_mode=False,
        )
        reqs = [
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 20,
                    "method": "tools/call",
                    "params": {
                        "name": "pvq_check_invariants",
                        "arguments": {
                            "workspace_root": str(tmp_path),
                            "target_path": ".formal/ledger.fizz",
                            "proposed_text": spec_text,
                            "check_spec_audit": True,
                        },
                    },
                }
            ),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 21,
                    "method": "tools/call",
                    "params": {
                        "name": "pvq_triage_trace",
                        "arguments": {
                            "workspace_root": str(tmp_path),
                            "failure_reason": "Safety invariant balance >= 0 violated",
                            "diagram_type": "flowchart",
                            "state_graph": {
                                "nodes": [
                                    {"id": "s0", "label": "INIT"},
                                    {"id": "s1", "label": "OVERDRAWN"},
                                ],
                                "edges": [{"from": "s0", "to": "s1", "action": "debit"}],
                                "initial": "s0",
                                "terminal": [],
                                "failing": ["s1"],
                            },
                            "old_function_hashes": {"debit": "h1"},
                            "new_function_hashes": {"debit": "h1"},
                        },
                    },
                }
            ),
        ]
        stdin = io.StringIO("\n".join(reqs) + "\n")
        stdout = io.StringIO()
        rc = await live_adapter.serve_stdio(stdin=stdin, stdout=stdout)
        assert rc == 0
        responses = [json.loads(line) for line in stdout.getvalue().splitlines() if line.strip()]
        assert len(responses) == 2

        d_inv = json.loads(responses[0]["result"]["content"][0]["text"])
        assert d_inv["fallback_mode"] is False
        assert d_inv["passed"] is True

        d_tri = json.loads(responses[1]["result"]["content"][0]["text"])
        assert d_tri["fallback_mode"] is False
        assert d_tri["root_cause"] == "REAL_CODE_BUG"
        assert "flowchart TD" in d_tri["mermaid"]
        assert d_tri["triage"]["skipped"] is True

        # Injected http_client verification for _call_daemon_pvq
        captured_calls: list[tuple[str, dict[str, Any], dict[str, str]]] = []

        async def _mock_http(
            method: str,
            url: str,
            headers: dict[str, str] | None = None,
            json: dict[str, Any] | None = None,
        ) -> tuple[int, dict[str, Any]]:
            captured_calls.append((url, dict(json or {}), dict(headers or {})))
            return 200, {"passed": True, "lock_ok": True}

        inj_adapter = McpBridgeAdapter(
            daemon_url="http://127.0.0.1:9999",
            daemon_token="inj-tok",
            http_client=_mock_http,
            fallback_mode=False,
        )
        inj_res = await inj_adapter._run_pvq_check_invariants({"workspace_root": str(tmp_path)})
        assert inj_res["passed"] is True
        assert inj_res["fallback_mode"] is False
        assert len(captured_calls) == 1
        assert captured_calls[0][0].endswith("/v1/pvq/check-invariants")
        assert captured_calls[0][2]["Authorization"] == "Bearer inj-tok"

        live_adapter.close()
        inj_adapter.close()
    finally:
        await daemon.stop()


async def test_pvq_solve_and_triage_trace_live_daemon_and_fallback_parity(
    tmp_path: Path,
) -> None:
    from quadgate.pvq.statechart import validate_mermaid_syntax

    # 1. Create a Triad spec file inside workspace_root and a Hypothesis StatefulMachine file
    spec_rel = "specs/transfer.fizz"
    spec_file = tmp_path / spec_rel
    spec_file.parent.mkdir(parents=True, exist_ok=True)
    spec_file.write_text(
        """
state:
  balance: 10
  done: False

always assertion NonNegative:
  return balance >= 0

canary assertion ReachedDone:
  return done == True

always eventually assertion Settles:
  return done == True

action transfer_once:
  if not done and balance >= 5:
    balance = balance - 5
    done = True
""".lstrip(),
        encoding="utf-8",
    )

    py_machine = tmp_path / "hyp_machine.py"
    py_machine.write_text(
        """
from quadgate.pvq.property_shims import StatefulMachine, stateful_invariant, stateful_rule

class WalletMachine(StatefulMachine):
    def __init__(self) -> None:
        self.balance = 5

    @stateful_rule()
    def debit_one(self) -> None:
        if self.balance > 0:
            self.balance -= 1

    @stateful_invariant()
    def non_neg(self) -> None:
        assert self.balance >= 0
""".lstrip(),
        encoding="utf-8",
    )

    # 2. Fallback mode: spec_path resolution + path containment rejection + missing file rejection
    fb_adapter = McpBridgeAdapter(fallback_mode=True)
    try:
        fb_spec_path_res = await fb_adapter._run_pvq_solve(
            {
                "workspace_root": str(tmp_path),
                "spec_path": spec_rel,
                "fn_name": "transfer_once",
            }
        )
        assert fb_spec_path_res["fallback_mode"] is True
        assert fb_spec_path_res["passed"] is True
        assert fb_spec_path_res["status"] == "provisional_pass"

        fb_hyp_target_res = await fb_adapter._run_pvq_solve(
            {
                "workspace_root": str(tmp_path),
                "solver": "hypothesis",
                "target": "hyp_machine.py",
                "machine_class": "WalletMachine",
                "seed": 5,
            }
        )
        assert fb_hyp_target_res["fallback_mode"] is True
        assert fb_hyp_target_res["passed"] is True
        assert fb_hyp_target_res["result"]["backend"] == "hypothesis"

        with pytest.raises(ValueError, match="outside workspace_root|not found"):
            await fb_adapter._run_pvq_solve(
                {
                    "workspace_root": str(tmp_path),
                    "spec_path": "../escape.fizz",
                }
            )

        with pytest.raises(ValueError, match="not found"):
            await fb_adapter._run_pvq_solve(
                {
                    "workspace_root": str(tmp_path),
                    "spec_path": "specs/does_not_exist.fizz",
                }
            )
    finally:
        fb_adapter.close()

    # 3. Live daemon mode: solver="hypothesis", spec_path resolution + HTTP 400 on escape/missing,
    #    and pvq_triage_trace with counterexample_trace only (no state_graph / triad_result)
    qg_home = tmp_path / "daemon_parity_home"
    daemon = QuadGateDaemon(
        DaemonConfig(host="127.0.0.1", port=0),
        home_dir=qg_home,
        tiers=TierModelConfig(frontier="pro", mid="flash", floor="flash_lite"),
    )
    await daemon.start()
    try:
        live_adapter = McpBridgeAdapter(
            daemon_url=f"http://127.0.0.1:{daemon.bound_port}",
            token_path=daemon.token_path,
            fallback_mode=False,
        )
        try:
            # 3a. Live daemon solver="hypothesis" with python_target and target
            hyp_live = await live_adapter._run_pvq_solve(
                {
                    "workspace_root": str(tmp_path),
                    "solver": "hypothesis",
                    "python_target": "hyp_machine.py",
                    "machine_class": "WalletMachine",
                    "seed": 5,
                }
            )
            assert hyp_live["fallback_mode"] is False
            assert hyp_live["passed"] is True
            assert hyp_live["result"]["backend"] == "hypothesis"

            hyp_target_live = await live_adapter._run_pvq_solve(
                {
                    "workspace_root": str(tmp_path),
                    "solver": "hypothesis",
                    "target": "hyp_machine.py",
                    "machine_class": "WalletMachine",
                    "seed": 5,
                }
            )
            assert hyp_target_live["fallback_mode"] is False
            assert hyp_target_live["passed"] is True
            assert hyp_target_live["result"]["backend"] == "hypothesis"

            # 3b. Live daemon spec_path Sync Tier-1 solve
            sp_live = await live_adapter._run_pvq_solve(
                {
                    "workspace_root": str(tmp_path),
                    "spec_path": spec_rel,
                    "fn_name": "transfer_once",
                }
            )
            assert sp_live["fallback_mode"] is False
            assert sp_live["passed"] is True
            assert sp_live["status"] == "provisional_pass"

            # 3c. Live daemon rejects escaped spec_path and missing spec_path with HTTP 400 (DaemonProtocolError)
            from quadgate.adapters.mcp_bridge import DaemonProtocolError

            with pytest.raises(DaemonProtocolError, match="HTTP 400"):
                await live_adapter._run_pvq_solve(
                    {
                        "workspace_root": str(tmp_path),
                        "spec_path": "../escape.fizz",
                    }
                )
            with pytest.raises(DaemonProtocolError, match="HTTP 400"):
                await live_adapter._run_pvq_solve(
                    {
                        "workspace_root": str(tmp_path),
                        "spec_path": "specs/missing.fizz",
                    }
                )

            # 3d. Live daemon pvq_triage_trace with counterexample_trace only renders valid quoted Mermaid
            triage_live = await live_adapter._run_pvq_triage_trace(
                {
                    "workspace_root": str(tmp_path),
                    "failure_reason": "Safety invariant balance >= 0 violated",
                    "diagram_type": "flowchart",
                    "counterexample_trace": [
                        {"state_id": "s0", "action": "init", "state": {"balance": 10}},
                        {"state_id": "s1", "action": "withdraw(15)", "state": {"balance": -5}},
                    ],
                }
            )
            assert triage_live["fallback_mode"] is False
            assert triage_live["mermaid"] is not None
            assert "flowchart TD" in triage_live["mermaid"]
            assert ".breaks" in triage_live["mermaid"]
            assert validate_mermaid_syntax(triage_live["mermaid"]) == []
        finally:
            live_adapter.close()
    finally:
        await daemon.stop()


async def test_pre_invocation_hook_injects_pvq_active_only_on_turn1_when_lock_present(
    tmp_path: Path,
) -> None:
    """Turn 1 PreInvocation appends [PVQ_ACTIVE] iff .formal/invariants.lock exists; Turn 2 returns {}."""
    import asyncio
    import os
    import subprocess
    import sys

    ws_with_lock = tmp_path / "ws_with_lock"
    (ws_with_lock / ".formal").mkdir(parents=True)
    (ws_with_lock / ".formal" / "invariants.lock").write_text(
        json.dumps({"version": 1, "entries": {}}),
        encoding="utf-8",
    )
    (ws_with_lock / "ledger.py").write_text("def debit(x):\n    return x - 1\n", encoding="utf-8")

    ws_no_lock = tmp_path / "ws_no_lock"
    ws_no_lock.mkdir(parents=True)
    (ws_no_lock / "ledger.py").write_text("def debit(x):\n    return x - 1\n", encoding="utf-8")

    plugin_dir = tmp_path / "plugin"
    write_plugin_bundle(
        plugin_dir,
        portable=False,
        python_cmd=Path(sys.executable).as_posix(),
        repo_root=Path(__file__).resolve().parent.parent,
        home_dir=tmp_path / "qg_home",
    )

    qg_home = tmp_path / "qg_home"
    daemon = QuadGateDaemon(
        DaemonConfig(host="127.0.0.1", port=0),
        home_dir=qg_home,
        tiers=TierModelConfig(frontier="pro", mid="flash", floor="flash_lite"),
    )
    await daemon.start()
    try:
        await daemon._get_or_create_workspace(str(ws_with_lock))
        await daemon._get_or_create_workspace(str(ws_no_lock))
        hook_cmd = [
            sys.executable,
            str(plugin_dir / "hooks" / "antigravity_hook.py"),
            "--event",
            "pre_invocation",
        ]
        env = os.environ.copy()
        env["QUADGATE_HOME"] = str(qg_home)
        env["QUADGATE_DAEMON_HOST"] = "127.0.0.1"
        env["QUADGATE_DAEMON_PORT"] = str(daemon.bound_port)
        env["QUADGATE_TOKEN_PATH"] = str(daemon.token_path)
        env["QUADGATE_STATE_PATH"] = str(daemon.state_path)
        repo_root = str(Path(__file__).resolve().parent.parent)
        existing_pp = env.get("PYTHONPATH", "")
        if repo_root not in existing_pp.split(os.pathsep):
            env["PYTHONPATH"] = f"{repo_root}{os.pathsep}{existing_pp}" if existing_pp else repo_root

        def _invoke_sync(payload: dict[str, Any]) -> dict[str, Any]:
            proc = subprocess.run(
                hook_cmd,
                cwd=str(plugin_dir),
                input=json.dumps(payload),
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
                timeout=25,
                check=True,
            )
            assert proc.stderr.strip() == ""
            return json.loads(proc.stdout.strip())

        async def _invoke(payload: dict[str, Any]) -> dict[str, Any]:
            return await asyncio.to_thread(_invoke_sync, payload)

        turn1_locked = await _invoke(
            {
                "conversationId": "pvq-active-conv-1",
                "invocationNum": 1,
                "workspacePaths": [str(ws_with_lock)],
                "hookEventName": "PreInvocation",
                "lastUserInput": "Update debit in ledger.py safely",
            }
        )
        assert "injectSteps" in turn1_locked
        sys_msg1 = turn1_locked["injectSteps"][0]["systemMessage"]["systemMessage"]
        assert "[QUADGATE_CONTEXT_HINTS]" in sys_msg1
        assert "[PVQ_ACTIVE]" in sys_msg1

        turn2_locked = await _invoke(
            {
                "conversationId": "pvq-active-conv-1",
                "invocationNum": 2,
                "workspacePaths": [str(ws_with_lock)],
                "hookEventName": "PreInvocation",
                "lastUserInput": "Run checks on ledger.py",
            }
        )
        assert turn2_locked == {}

        turn1_unlocked = await _invoke(
            {
                "conversationId": "pvq-active-conv-2",
                "invocationNum": 1,
                "workspacePaths": [str(ws_no_lock)],
                "hookEventName": "PreInvocation",
                "lastUserInput": "Update debit in ledger.py safely",
            }
        )
        assert "injectSteps" in turn1_unlocked
        sys_msg_unlocked = turn1_unlocked["injectSteps"][0]["systemMessage"]["systemMessage"]
        assert "[PVQ_ACTIVE]" not in sys_msg_unlocked
    finally:
        await daemon.stop()

