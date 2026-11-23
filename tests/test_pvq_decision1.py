"""Offline replay and unit tests for Issue 001: multi-type Decision 1, TPM compression, and offline PVQ fallback."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from quadgate.cli import main as cli_main
from quadgate.contracts import ClassifierHead, ClassifierRequest, HeadCategory, QuestionType
from quadgate.drivers.base import cluster_pvq_offline_request
from quadgate.drivers.decision1 import Decision1Driver, _build_gemini_question
from quadgate.drivers.layaa import LayaaDriver
from quadgate.drivers.onnx_local import LocalOnnxDriver, ZeroDepDriver


async def test_decision1_multitype_noul_choice_score_serialization_and_parsing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DECISION1_API_KEY", "AIza-fake-pvq-key")
    captured_bodies: list[dict[str, Any]] = []

    async def transport(
        method: str,
        url: str,
        headers: dict[str, str],
        body: dict[str, Any] | None,
        timeout_s: float,
    ) -> tuple[int, dict[str, Any]]:
        assert method == "POST"
        assert body is not None
        captured_bodies.append(body)
        questions = body["questions"]
        assert questions["slot_1"]["type"] == "noul"
        assert isinstance(questions["slot_1"]["instructions"], str)
        assert "criteria" not in questions["slot_1"]

        assert questions["slot_81"]["type"] == "choice"
        assert isinstance(questions["slot_81"]["criteria"], dict)
        assert questions["slot_81"]["criteria"] == {
            "z3": "Arithmetic bounds and pure SMT assertions",
            "tlc": "Concurrent state machine model checking",
            "kani": "Rust memory safety proof",
        }

        assert questions["slot_161"]["type"] == "score"
        assert isinstance(questions["slot_161"]["criteria"], list)
        assert questions["slot_161"]["criteria"] == [
            "0: low risk",
            "1: moderate risk",
            "2: high risk",
            "3: critical risk",
        ]

        return 200, {
            "answers": {
                "slot_1": {"type": "noul", "noul": 0.12, "confidence": 0.91},
                "slot_81": {
                    "type": "choice",
                    "choice": "tlc",
                    "probabilities": {"z3": 0.08, "tlc": 0.84, "kani": 0.08},
                    "confidence": 0.84,
                },
                "slot_161": {
                    "type": "score",
                    "score": 2.4,
                    "probabilities": {"0": 0.05, "1": 0.10, "2": 0.25, "3": 0.60},
                    "legend": {
                        "0": "0: low risk",
                        "1": "1: moderate risk",
                        "2": "2: high risk",
                        "3": "3: critical risk",
                    },
                    "confidence": 0.78,
                },
            },
            "usage": {"total_input_tokens": 420, "total_tokens": 420},
        }

    driver = Decision1Driver(
        endpoint="https://generativelanguage.googleapis.com/v1beta/decisions",
        transport=transport,
    )
    heads = [
        ClassifierHead(
            head_id="anti_gaming_veto",
            candidate_text="Detect disabled assertions or locked invariant tampering",
            category=HeadCategory.INVARIANT,
            question_type=QuestionType.NOUL,
        ),
        ClassifierHead(
            head_id="solver_route",
            candidate_text="Select the optimal formal verification solver backend",
            category=HeadCategory.PRAGMATIC,
            question_type=QuestionType.CHOICE,
            criteria={
                "z3": "Arithmetic bounds and pure SMT assertions",
                "tlc": "Concurrent state machine model checking",
                "kani": "Rust memory safety proof",
            },
        ),
        ClassifierHead(
            head_id="risk_tier",
            candidate_text="Assess invariant violation risk tier for async checkout diff",
            category=HeadCategory.CANDIDATE,
            question_type=QuestionType.SCORE,
            criteria=[
                "0: low risk",
                "1: moderate risk",
                "2: high risk",
                "3: critical risk",
            ],
        ),
    ]
    req = ClassifierRequest(query_text="async def checkout(): await db.get(); await db.set()", heads=heads)
    resp = await driver.classify(req)

    assert len(captured_bodies) == 1
    assert resp.raw_scores["anti_gaming_veto"] == pytest.approx(0.12)
    assert resp.calibrated_probabilities["anti_gaming_veto"] == pytest.approx(0.12)
    assert resp.confidence["anti_gaming_veto"] == pytest.approx(0.91)

    assert resp.choices["solver_route"] == "tlc"
    assert resp.choice_probabilities["solver_route"] == pytest.approx(
        {"z3": 0.08, "tlc": 0.84, "kani": 0.08}
    )
    assert resp.confidence["solver_route"] == pytest.approx(0.84)

    # Raw expected score (2.4) preserved in raw_scores; normalized into [0, 1] (2.4 / 3 = 0.8)
    assert resp.raw_scores["risk_tier"] == pytest.approx(2.4)
    assert resp.calibrated_probabilities["risk_tier"] == pytest.approx(0.8)
    assert resp.confidence["risk_tier"] == pytest.approx(0.78)
    assert resp.legends["risk_tier"]["3"] == "3: critical risk"
    assert resp.choice_probabilities["risk_tier"] == pytest.approx(
        {"0": 0.05, "1": 0.10, "2": 0.25, "3": 0.60}
    )
    assert resp.tokens_used == 420
    await driver.close()


def test_build_gemini_question_rejects_dict_criteria_for_score_preventing_http_400() -> None:
    malformed = ClassifierHead.model_construct(
        head_id="bad_score",
        candidate_text="Score risk",
        category=HeadCategory.CANDIDATE,
        question_type=QuestionType.SCORE,
        criteria={"0": "low", "1": "high"},
        metadata={},
    )
    with pytest.raises(ValueError, match="list\\[str\\]"):
        _build_gemini_question(malformed)


async def test_decision1_legacy_endpoint_attaches_question_type_and_criteria() -> None:
    captured: list[dict[str, Any]] = []

    async def transport(
        method: str,
        url: str,
        headers: dict[str, str],
        body: dict[str, Any] | None,
        timeout_s: float,
    ) -> tuple[int, dict[str, Any]]:
        assert body is not None
        captured.append(body)
        return 200, {
            "results": [
                {"slot": 1, "head_id": "inv_0", "score": 0.05},
                {
                    "slot": 81,
                    "head_id": "drift",
                    "choice": "local_refactor",
                    "probabilities": {"cosmetic": 0.1, "local_refactor": 0.8, "semantic_change": 0.1},
                    "confidence": 0.8,
                },
                {
                    "slot": 161,
                    "head_id": "risk",
                    "score": 1.5,
                    "probabilities": {"0": 0.1, "1": 0.3, "2": 0.6},
                    "legend": {"0": "low", "1": "med", "2": "high"},
                    "confidence": 0.72,
                },
            ]
        }

    driver = Decision1Driver(endpoint="https://api.decision1.ai/v1/score", transport=transport)
    heads = [
        ClassifierHead(head_id="inv_0", candidate_text="no secrets", category=HeadCategory.INVARIANT),
        ClassifierHead(
            head_id="drift",
            candidate_text="Classify drift",
            category=HeadCategory.PRAGMATIC,
            question_type=QuestionType.CHOICE,
            criteria={"cosmetic": "formatting", "local_refactor": "rename", "semantic_change": "logic"},
        ),
        ClassifierHead(
            head_id="risk",
            candidate_text="Score risk",
            category=HeadCategory.CANDIDATE,
            question_type=QuestionType.SCORE,
            criteria=["low", "med", "high"],
        ),
    ]
    resp = await driver.classify(ClassifierRequest(query_text="def f(): pass", heads=heads))
    sent_heads = {item["head_id"]: item for item in captured[0]["heads"]}
    assert "question_type" not in sent_heads["inv_0"]
    assert sent_heads["drift"]["question_type"] == "choice"
    assert isinstance(sent_heads["drift"]["criteria"], dict)
    assert sent_heads["risk"]["question_type"] == "score"
    assert sent_heads["risk"]["criteria"] == ["low", "med", "high"]
    assert resp.choices["drift"] == "local_refactor"
    assert resp.raw_scores["risk"] == pytest.approx(1.5)
    assert resp.calibrated_probabilities["risk"] == pytest.approx(0.75)
    await driver.close()


async def test_decision1_custom_slot_bands_and_dynamic_bands_allow_over_80_invariants(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DECISION1_API_KEY", "AIza-fake-pvq-key")

    async def transport(
        method: str,
        url: str,
        headers: dict[str, str],
        body: dict[str, Any] | None,
        timeout_s: float,
    ) -> tuple[int, dict[str, Any]]:
        assert body is not None
        answers = {
            slot_key: {"type": "noul", "noul": 0.1, "confidence": 0.9}
            for slot_key in body["questions"]
        }
        return 200, {"answers": answers}

    inv_120 = [
        ClassifierHead(
            head_id=f"inv_{i}",
            candidate_text=f"Invariant rule {i}",
            category=HeadCategory.INVARIANT,
        )
        for i in range(120)
    ]
    prag_5 = [
        ClassifierHead(
            head_id=f"prag_{i}",
            candidate_text=f"Pragmatic check {i}",
            category=HeadCategory.PRAGMATIC,
        )
        for i in range(5)
    ]
    cand_10 = [
        ClassifierHead(
            head_id=f"cand_{i}",
            candidate_text=f"mod_{i}.py",
            category=HeadCategory.CANDIDATE,
        )
        for i in range(10)
    ]
    req = ClassifierRequest(query_text="check 120 invariants", heads=inv_120 + prag_5 + cand_10)

    # Default driver still enforces 80 invariant cap
    default_driver = Decision1Driver(
        endpoint="https://generativelanguage.googleapis.com/v1beta/decisions",
        transport=transport,
    )
    with pytest.raises(ValueError, match="at most 80 invariant"):
        await default_driver.classify(req)

    # Custom slot_bands allows >80 invariants
    custom_driver = Decision1Driver(
        endpoint="https://generativelanguage.googleapis.com/v1beta/decisions",
        transport=transport,
        slot_bands={
            HeadCategory.INVARIANT: (1, 150),
            HeadCategory.PRAGMATIC: (151, 200),
            HeadCategory.CANDIDATE: (201, 1000),
        },
    )
    resp_custom = await custom_driver.classify(req)
    assert len(resp_custom.raw_scores) == 135
    assert resp_custom.raw_scores["inv_119"] == pytest.approx(0.1)

    # dynamic_bands=True packs >80 invariants automatically
    dynamic_driver = Decision1Driver(
        endpoint="https://generativelanguage.googleapis.com/v1beta/decisions",
        transport=transport,
        dynamic_bands=True,
    )
    resp_dyn = await dynamic_driver.classify(req)
    assert len(resp_dyn.raw_scores) == 135
    assert resp_dyn.raw_scores["cand_9"] == pytest.approx(0.1)
    await default_driver.close()
    await custom_driver.close()
    await dynamic_driver.close()


async def test_decision1_free_tier_tpm_ast_gist_compression(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DECISION1_API_KEY", "AIza-fake-pvq-key")
    captured_inputs: list[str] = []

    async def transport(
        method: str,
        url: str,
        headers: dict[str, str],
        body: dict[str, Any] | None,
        timeout_s: float,
    ) -> tuple[int, dict[str, Any]]:
        assert body is not None
        captured_inputs.append(str(body["input"]))
        return 200, {
            "answers": {
                "slot_1": {"type": "noul", "noul": 0.08, "confidence": 0.92},
            }
        }

    # Build a valid Python module > 160,000 chars (~42,000+ tokens > 35,000)
    filler_funcs = "\n".join(
        f"def helper_{i}(x: int) -> int:\n    # {'padding ' * 40}\n    return x + {i}\n"
        for i in range(420)
    )
    large_python = (
        "import asyncio\nfrom decimal import Decimal\n\n"
        "class PaymentLedger:\n"
        "    async def transfer_funds(self, acct: str, amount: Decimal) -> bool:\n"
        "        return True\n\n"
        + filler_funcs
        + "\ndef critical_final_guard(token: str) -> bool:\n    return bool(token)\n"
    )
    assert len(large_python) // 4 > 35_000

    req = ClassifierRequest(
        query_text=large_python,
        heads=[
            ClassifierHead(
                head_id="inv_0",
                candidate_text="Prevent double spend",
                category=HeadCategory.INVARIANT,
            )
        ],
    )

    compact_driver = Decision1Driver(
        endpoint="https://generativelanguage.googleapis.com/v1beta/decisions",
        transport=transport,
        max_input_tokens=35_000,
        compact_mode=True,
    )
    await compact_driver.classify(req)
    compressed = captured_inputs[0]
    assert len(compressed) // 4 <= 35_000
    assert len(compressed) < len(large_python)
    assert "PaymentLedger" in compressed
    assert "transfer_funds" in compressed

    # compact_mode=False leaves oversized input untouched
    raw_driver = Decision1Driver(
        endpoint="https://generativelanguage.googleapis.com/v1beta/decisions",
        transport=transport,
        max_input_tokens=35_000,
        compact_mode=False,
    )
    await raw_driver.classify(req)
    assert len(captured_inputs[1]) == len(large_python)
    await compact_driver.close()
    await raw_driver.close()


async def test_offline_drivers_evaluate_choice_and_score_heads_deterministically() -> None:
    noul_head = ClassifierHead(
        head_id="cand_jwt",
        candidate_text="src/auth/jwt_validator.py: verify_token(token)",
        category=HeadCategory.CANDIDATE,
        question_type=QuestionType.NOUL,
    )
    choice_head = ClassifierHead(
        head_id="solver_choice",
        candidate_text="Choose formal solver backend",
        category=HeadCategory.PRAGMATIC,
        question_type=QuestionType.CHOICE,
        criteria={
            "z3": "Arithmetic bounds and SMT integer constraints",
            "tlc": "Concurrent distributed state machine transitions and deadlock",
            "kani": "Rust unsafe memory pointer verification",
        },
    )
    score_head = ClassifierHead(
        head_id="risk_score",
        candidate_text="Score state-space and race condition risk",
        category=HeadCategory.PRAGMATIC,
        question_type=QuestionType.SCORE,
        criteria=[
            "0: cosmetic comment change",
            "1: local refactor",
            "2: concurrent state machine race or deadlock",
            "3: critical invariant violation",
        ],
    )
    req = ClassifierRequest(
        query_text="Concurrent distributed state machine transitions have a race condition and deadlock",
        heads=[noul_head, choice_head, score_head],
        cloud_egress_allowed=False,
    )

    zero_dep = ZeroDepDriver()
    # Preserve exact noul score
    noul_only = await zero_dep.score_raw(
        ClassifierRequest(query_text=req.query_text, heads=[noul_head], cloud_egress_allowed=False)
    )
    z_resp = await zero_dep.classify(req)
    assert z_resp.raw_scores["cand_jwt"] == pytest.approx(noul_only["cand_jwt"])
    assert z_resp.choices["solver_choice"] == "tlc"
    assert sum(z_resp.choice_probabilities["solver_choice"].values()) == pytest.approx(1.0, abs=1e-4)
    assert z_resp.confidence["solver_choice"] > 0.34
    assert set(z_resp.legends["solver_choice"].keys()) == {"z3", "tlc", "kani"}

    assert 0.0 <= z_resp.raw_scores["risk_score"] <= 3.0
    assert 0.0 <= z_resp.calibrated_probabilities["risk_score"] <= 1.0
    assert set(z_resp.choice_probabilities["risk_score"].keys()) == {"0", "1", "2", "3"}
    assert z_resp.legends["risk_score"]["2"] == "2: concurrent state machine race or deadlock"
    assert 0.0 <= z_resp.confidence["risk_score"] <= 1.0
    await zero_dep.close()

    # LocalOnnxDriver in fallback mode and mock ONNX session mode
    onnx_fb = LocalOnnxDriver(model_path="/nonexistent/model.onnx", fallback_to_zero_dep=True)
    fb_resp = await onnx_fb.classify(req)
    assert fb_resp.choices["solver_choice"] == "tlc"
    assert set(fb_resp.choice_probabilities["risk_score"].keys()) == {"0", "1", "2", "3"}
    assert 0.0 <= fb_resp.calibrated_probabilities["risk_score"] <= 1.0
    await onnx_fb.close()

    class _SimpleSession:
        def run(self, _out: Any, feed: dict[str, Any]) -> list[Any]:
            import numpy as np

            bs = feed["input_ids"].shape[0]
            return [np.array([[0.2 * (bs - i)] for i in range(bs)], dtype=np.float32)]

    onnx_sess = LocalOnnxDriver(session_factory=lambda mp, dev: _SimpleSession())
    sess_resp = await onnx_sess.classify(req)
    assert sess_resp.choices["solver_choice"] in {"z3", "tlc", "kani"}
    assert sum(sess_resp.choice_probabilities["solver_choice"].values()) == pytest.approx(1.0, abs=1e-4)
    assert 0.0 <= sess_resp.calibrated_probabilities["risk_score"] <= 1.0
    assert set(sess_resp.legends["risk_score"].keys()) == {"0", "1", "2", "3"}
    await onnx_sess.close()

    # LayaaDriver in mock ONNX session mode and HTTP mode
    layaa_sess = LayaaDriver(session_factory=lambda mp, dev: _SimpleSession())
    l_resp = await layaa_sess.classify(req)
    assert l_resp.choices["solver_choice"] in {"z3", "tlc", "kani"}
    assert set(l_resp.choice_probabilities["risk_score"].keys()) == {"0", "1", "2", "3"}
    assert 0.0 <= l_resp.calibrated_probabilities["risk_score"] <= 1.0
    await layaa_sess.close()

    async def layaa_http(
        method: str,
        url: str,
        headers: dict[str, str],
        body: dict[str, Any] | None,
        timeout_s: float,
    ) -> tuple[int, dict[str, Any]]:
        assert body is not None
        return 200, {"scores": {hid: 0.5 + 0.1 * idx for idx, hid in enumerate(body["head_ids"])}}

    layaa_ep = LayaaDriver(endpoint="http://127.0.0.1:9999/v1/classify", http_transport=layaa_http)
    lh_resp = await layaa_ep.classify(req)
    assert lh_resp.choices["solver_choice"] in {"z3", "tlc", "kani"}
    assert set(lh_resp.choice_probabilities["risk_score"].keys()) == {"0", "1", "2", "3"}
    assert 0.0 <= lh_resp.calibrated_probabilities["risk_score"] <= 1.0
    await layaa_ep.close()


async def test_offline_pvq_4_composite_head_clustering_and_350ms_budget() -> None:
    import time

    heads: list[ClassifierHead] = [
        ClassifierHead(
            head_id=f"inv_{i}",
            candidate_text=f"Locked invariant {i}: prevent unauthorized state transition",
            category=HeadCategory.INVARIANT,
        )
        for i in range(25)
    ] + [
        ClassifierHead(
            head_id=f"prag_{i}",
            candidate_text=f"Semantic drift check {i}",
            category=HeadCategory.PRAGMATIC,
        )
        for i in range(15)
    ] + [
        ClassifierHead(
            head_id=f"clause:{i}",
            candidate_text=f"Requirement clause {i}: verify atomic idempotency",
            category=HeadCategory.CANDIDATE,
            metadata={"clause_index": i},
        )
        for i in range(20)
    ] + [
        ClassifierHead(
            head_id=f"cand_{i}",
            candidate_text=f"src/service_{i}.py: execute_tx_{i}()",
            category=HeadCategory.CANDIDATE,
            metadata={"rel_path": f"src/service_{i}.py"},
        )
        for i in range(60)
    ]

    blast_radius = {f"cand_{i}": float(i) / 60.0 for i in range(60)}
    req = ClassifierRequest(
        query_text="async def execute_tx_59(): await db.get(); await db.set()",
        heads=heads,
        cloud_egress_allowed=False,
    )

    t0 = time.perf_counter()
    clustered = cluster_pvq_offline_request(
        req,
        blast_radius_by_head=blast_radius,
        max_candidates=24,  # must clamp to <= 16
    )
    assert [h.head_id for h in clustered.heads] == [
        "risk_tier",
        "anti_gaming_veto",
        "drift_class",
        "clause_coverage",
    ]
    assert clustered.max_candidates is not None and clustered.max_candidates <= 16

    selected = clustered.heads[0].metadata["selected_candidate_head_ids"]
    assert len(selected) == 16
    assert selected == [f"cand_{i}" for i in range(59, 43, -1)]

    zero_dep = ZeroDepDriver()
    resp = await zero_dep.classify(clustered)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 350.0, f"Offline PVQ clustering exceeded 350ms budget: {elapsed_ms:.2f}ms"
    assert resp.head_ids == ["risk_tier", "anti_gaming_veto", "drift_class", "clause_coverage"]
    assert resp.choices["drift_class"] in {
        "cosmetic",
        "local_refactor",
        "semantic_change",
        "invariant_breaking",
    }
    assert set(resp.choice_probabilities["risk_tier"].keys()) == {"0", "1", "2", "3"}

    # Verify convenience helper on offline drivers
    fb_onnx = LocalOnnxDriver(model_path="/nonexistent/model.onnx", fallback_to_zero_dep=True)
    helper_resp = await fb_onnx.classify_pvq_offline(req, blast_radius_by_head=blast_radius)
    assert helper_resp.head_ids == ["risk_tier", "anti_gaming_veto", "drift_class", "clause_coverage"]
    await zero_dep.close()
    await fb_onnx.close()


def test_cli_status_surfaces_multitype_capabilities_and_offline_pvq_clustering(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import json

    home_dir = tmp_path / "qg_home"
    home_dir.mkdir(parents=True)
    monkeypatch.setenv("QUADGATE_HOME", str(home_dir))
    monkeypatch.delenv("QUADGATE_STATE_PATH", raising=False)
    monkeypatch.delenv("QUADGATE_TOKEN_PATH", raising=False)

    cfg = tmp_path / "quadgate.toml"
    cfg.write_text('[classifier]\nactive_driver = "decision1"\n', encoding="utf-8")

    rc_json = cli_main(["status", "--config", str(cfg), "--json"])
    assert rc_json == 0
    payload = json.loads(capsys.readouterr().out)
    caps = payload["driver_capabilities"]
    assert caps["driver_id"] == "decision1"
    assert caps["supports_multi_type_questions"] is True
    assert caps["supported_question_types"] == ["noul", "choice", "score"]
    clustering = caps["offline_pvq_clustering"]
    assert clustering["supported"] is True
    assert clustering["composite_heads"] == [
        "risk_tier",
        "anti_gaming_veto",
        "drift_class",
        "clause_coverage",
    ]
    assert clustering["max_candidates"] == 16
    assert clustering["cpu_budget_ms"] == 350

    rc_text = cli_main(["status", "--config", str(cfg)])
    assert rc_text == 0
    text_out = capsys.readouterr().out
    assert "supports_multi_type_questions" in text_out
    assert "noul/choice/score" in text_out
    assert "offline_pvq_clustering" in text_out
