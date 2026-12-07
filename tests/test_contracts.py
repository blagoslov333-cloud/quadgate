"""Wave 0 contract lock unit tests for QuadGate."""

from __future__ import annotations

import ast
import importlib
import json
import math
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from quadgate.contracts import (
    CartridgeSpec,
    ClassifierHead,
    ClassifierRequest,
    ClassifierResponse,
    CounterexampleRootCause,
    DriftClass,
    GateEvent,
    GateType,
    GateVerdict,
    HarnessType,
    HeadCategory,
    IndexedGist,
    InvariantLockEntry,
    ModelTier,
    QuestionType,
    SolverBackend,
    SpecAuditCard,
    TriadCheckResult,
    TruthOracleSpec,
    VerdictAction,
    VerificationReceipt,
    VerificationStatus,
    VerificationTier,
    ViolationReceipt,
    deterministic_domination_allows,
)
from quadgate.drivers.base import (
    CalibrationMethod,
    CalibrationProfile,
    ClassifierDriver,
    DriverCapabilities,
)
from quadgate.kernel.calibration import CalibrationSample
from quadgate.kernel.daemon import DaemonConfig
from quadgate.kernel.gates import ThresholdConfig, TierModelConfig
from quadgate.shim import parse_shim_args

REPO_ROOT = Path(__file__).resolve().parent.parent


class _DummyDriver(ClassifierDriver):
    """Test-only concrete ClassifierDriver subclass verifying abstract contract."""

    def __init__(
        self,
        *,
        is_cloud: bool = True,
        max_candidates: int = 8,
        scores_are_logits: bool = True,
        calibration_profile: CalibrationProfile | None = None,
    ) -> None:
        self._is_cloud = is_cloud
        self._max_candidates = max_candidates
        self._scores_are_logits = scores_are_logits
        super().__init__(calibration_profile=calibration_profile)

    @property
    def driver_id(self) -> str:
        return "dummy_test"

    @property
    def capabilities(self) -> DriverCapabilities:
        return DriverCapabilities(
            is_cloud=self._is_cloud,
            supports_parallel_heads=True,
            max_candidates_per_pass=self._max_candidates,
            scores_are_logits=self._scores_are_logits,
        )

    async def score_raw(self, request: ClassifierRequest) -> dict[str, float]:
        return {head.head_id: float(idx) for idx, head in enumerate(request.heads)}

    async def health_check(self) -> bool:
        return True

    async def close(self) -> None:
        return None


def test_enums_str_values() -> None:
    assert [g.value for g in GateType] == [
        "intake",
        "firewall",
        "subagent_governor",
        "stop_audit",
    ]
    assert [h.value for h in HarnessType] == [
        "antigravity",
        "claude_code",
        "codex_cli",
        "cursor",
        "mcp",
        "generic",
    ]
    assert [a.value for a in VerdictAction] == [
        "allow",
        "block",
        "augment",
        "modify",
        "promote",
    ]
    assert [t.value for t in ModelTier] == ["floor", "mid", "frontier"]
    assert [c.value for c in HeadCategory] == ["invariant", "pragmatic", "candidate"]
    assert isinstance(GateType.INTAKE, str)


def test_gate_event_validation_and_roundtrip() -> None:
    ev = GateEvent(
        gate=GateType.FIREWALL,
        session_id="sess-01",
        turn_index=2,
        workspace_root="/repo",
        harness="claude-code",
        tool_name="Write",
        tool_args={"path": "app.py"},
        prompt_text="Update auth check",
    )
    assert ev.harness == HarnessType.CLAUDE_CODE

    ev_codex = GateEvent(
        session_id="sess-02",
        workspace_root="/repo",
        harness="codex",
    )
    assert ev_codex.harness == HarnessType.CODEX_CLI

    ev_cursor = GateEvent(
        session_id="sess-03",
        workspace_root="/repo",
        harness="cursor-ide",
    )
    assert ev_cursor.harness == HarnessType.CURSOR

    dumped = ev.model_dump_json()
    reloaded = GateEvent.model_validate_json(dumped)
    assert reloaded == ev

    with pytest.raises(ValidationError):
        GateEvent(session_id="sess-01", turn_index=0, workspace_root="/repo")

    with pytest.raises(ValidationError):
        GateEvent(session_id="sess-01", workspace_root="/repo", unknown_field=True)


def test_gate_verdict_actions_and_invariants() -> None:
    v_allow = GateVerdict(action=VerdictAction.ALLOW, gate=GateType.INTAKE, latency_ms=1.2)
    assert v_allow.verdict == VerdictAction.ALLOW

    v_augment = GateVerdict(
        verdict=VerdictAction.AUGMENT,
        gate=GateType.INTAKE,
        tail_hints=["src/auth/jwt_validator.py"],
    )
    assert v_augment.action == VerdictAction.AUGMENT

    v_modify = GateVerdict(
        action=VerdictAction.MODIFY,
        gate=GateType.SUBAGENT_GOVERNOR,
        updated_model="flash_lite",
        target_tier=ModelTier.FLOOR,
        updated_tool_args={"Model": "flash_lite"},
    )
    assert v_modify.target_tier == ModelTier.FLOOR

    receipt = ViolationReceipt(
        rule_id="INV_01_SECRET_EXPOSURE",
        score=0.95,
        stage="deterministic_2a",
        remediation="Use environment variables.",
        violated_path=".env",
    )
    v_block = GateVerdict(
        action=VerdictAction.BLOCK,
        gate=GateType.FIREWALL,
        violation_receipt=receipt,
    )
    assert GateVerdict.model_validate_json(v_block.model_dump_json()) == v_block

    v_promote = GateVerdict(
        action=VerdictAction.PROMOTE,
        gate=GateType.STOP_AUDIT,
        updated_model="pro",
        target_tier=ModelTier.FRONTIER,
    )
    assert v_promote.action == VerdictAction.PROMOTE

    with pytest.raises(ValidationError):
        GateVerdict(action=VerdictAction.BLOCK, gate=GateType.FIREWALL)

    with pytest.raises(ValidationError):
        GateVerdict(action=VerdictAction.PROMOTE, gate=GateType.STOP_AUDIT)


def test_classifier_request_and_response_contracts() -> None:
    heads = [
        ClassifierHead(head_id="h1", candidate_text="auth.py", category=HeadCategory.CANDIDATE),
        ClassifierHead(head_id="h2", candidate_text="INV_01", category=HeadCategory.INVARIANT),
    ]
    req = ClassifierRequest(query_text="fix auth", heads=heads)
    assert len(req.heads) == 2

    with pytest.raises(ValidationError):
        ClassifierRequest(query_text="fix auth", heads=[heads[0], heads[0]])

    resp = ClassifierResponse(
        driver_id="onnx_local",
        raw_scores={"h1": 2.0, "h2": -1.0},
        calibrated_probabilities={"h1": 0.88, "h2": 0.27},
        driver_latency_ms=4.5,
        is_calibrated=True,
    )
    assert resp.head_ids == ["h1", "h2"]

    with pytest.raises(ValidationError):
        ClassifierResponse(
            driver_id="onnx_local",
            head_ids=["h1", "h2"],
            raw_scores={"h1": 1.0},
            calibrated_probabilities={"h1": 0.5, "h2": 0.5},
            driver_latency_ms=1.0,
        )

    with pytest.raises(ValidationError):
        ClassifierResponse(
            driver_id="onnx_local",
            head_ids=["h1"],
            raw_scores={"h1": 1.0},
            calibrated_probabilities={"h1": 1.5},
            driver_latency_ms=1.0,
        )


def test_calibration_profile_transforms_and_validation() -> None:
    temp_profile = CalibrationProfile(
        driver_id="dummy_test",
        method=CalibrationMethod.TEMPERATURE_SCALING,
        temperature=2.0,
        ece=0.03,
        sample_count=64,
    )
    assert temp_profile.passes_ece_gate
    assert temp_profile.apply(0.0, scores_are_logits=True) == pytest.approx(0.5)
    assert temp_profile.apply(2.0, scores_are_logits=True) == pytest.approx(
        1.0 / (1.0 + math.exp(-1.0))
    )

    platt_profile = CalibrationProfile(
        driver_id="dummy_test",
        method=CalibrationMethod.PLATT,
        platt_scale=2.0,
        platt_bias=0.0,
    )
    assert platt_profile.apply(0.0) == pytest.approx(0.5)
    assert platt_profile.apply(1.0) > 0.85

    iso_profile = CalibrationProfile(
        driver_id="dummy_test",
        method=CalibrationMethod.ISOTONIC,
        isotonic_x_knots=[0.0, 0.5, 1.0],
        isotonic_y_knots=[0.1, 0.5, 0.9],
        ece=0.04,
        sample_count=64,
    )
    assert iso_profile.apply(-1.0) == pytest.approx(0.1)
    assert iso_profile.apply(0.25) == pytest.approx(0.3)
    assert iso_profile.apply(2.0) == pytest.approx(0.9)

    id_profile = CalibrationProfile(driver_id="dummy_test", method=CalibrationMethod.IDENTITY)
    assert id_profile.apply(0.75, scores_are_logits=False) == pytest.approx(0.75)

    with pytest.raises(ValidationError):
        CalibrationProfile(
            driver_id="dummy_test",
            method=CalibrationMethod.ISOTONIC,
            isotonic_x_knots=[0.0, 1.0],
            isotonic_y_knots=[0.8, 0.2],
        )


async def test_classifier_driver_abc_airgap_and_budget() -> None:
    with pytest.raises(TypeError):
        ClassifierDriver()  # type: ignore[abstract]

    wrong_profile = CalibrationProfile(driver_id="other_driver")
    with pytest.raises(ValueError, match="does not match"):
        _DummyDriver(calibration_profile=wrong_profile)

    profile = CalibrationProfile(driver_id="dummy_test", temperature=1.0, sample_count=10, ece=0.02)
    cloud_driver = _DummyDriver(is_cloud=True, max_candidates=2, calibration_profile=profile)

    req_ok = ClassifierRequest(
        query_text="find validator",
        heads=[
            ClassifierHead(head_id="a", candidate_text="a.py"),
            ClassifierHead(head_id="b", candidate_text="b.py"),
        ],
        cloud_egress_allowed=True,
    )
    resp = await cloud_driver.classify(req_ok)
    assert resp.is_calibrated is True
    assert resp.driver_latency_ms >= 0.0
    assert resp.calibrated_probabilities["a"] == pytest.approx(0.5)

    req_airgap = ClassifierRequest(
        query_text="secret check",
        heads=[ClassifierHead(head_id="a", candidate_text="a.py")],
        cloud_egress_allowed=False,
    )
    with pytest.raises(PermissionError, match="Privacy Air-Gap"):
        await cloud_driver.classify(req_airgap)

    req_over_budget = ClassifierRequest(
        query_text="too many",
        heads=[
            ClassifierHead(head_id="1", candidate_text="1"),
            ClassifierHead(head_id="2", candidate_text="2"),
            ClassifierHead(head_id="3", candidate_text="3"),
        ],
    )
    with pytest.raises(ValueError, match="at most 2"):
        await cloud_driver.classify(req_over_budget)


def test_cartridges_gold_dataset_and_example_toml_parse() -> None:
    cartridge_files = sorted((REPO_ROOT / "quadgate" / "cartridges").glob("*.yaml"))
    assert len(cartridge_files) == 5
    for path in cartridge_files:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        spec = CartridgeSpec.model_validate(raw)
        assert spec.name

    gold_path = REPO_ROOT / "benchmarks" / "calibration_gold.jsonl"
    lines = [ln for ln in gold_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines) >= 6
    for line in lines:
        sample = CalibrationSample.model_validate(json.loads(line))
        assert sample.id

    example_toml = tomllib.loads((REPO_ROOT / "quadgate.example.toml").read_text(encoding="utf-8"))
    daemon_cfg = DaemonConfig.model_validate(example_toml["daemon"])
    thresh_cfg = ThresholdConfig.model_validate(example_toml["thresholds"])
    tiers_cfg = TierModelConfig.model_validate(example_toml["tiers"]["models"])
    assert daemon_cfg.port == 8787
    assert thresh_cfg.gate2_invariant_block == pytest.approx(0.78)
    assert tiers_cfg.floor == "flash_lite"


def test_shim_stdlib_only_ast_and_cold_boot() -> None:
    shim_path = REPO_ROOT / "quadgate" / "shim.py"
    tree = ast.parse(shim_path.read_text(encoding="utf-8"), filename=str(shim_path))
    allowed_imports = {"sys", "json", "os", "re", "urllib", "urllib.request", "socket"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name in allowed_imports, f"Disallowed import in shim.py: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert mod in allowed_imports, f"Disallowed from-import in shim.py: {mod}"

    assert parse_shim_args(["--harness", "antigravity", "--gate", "intake"]) == (
        "antigravity",
        "intake",
    )
    assert parse_shim_args(["--harness=claude_code", "--gate=firewall"]) == (
        "claude_code",
        "firewall",
    )
    with pytest.raises(ValueError):
        parse_shim_args(["--harness", "antigravity", "--gate", "bogus"])

    probe = (
        "import sys, quadgate.shim; "
        "forbidden = {'pydantic', 'yaml', 'aiohttp', 'tree_sitter'} & set(sys.modules); "
        "assert not forbidden, f'Third-party modules loaded: {forbidden}'"
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_all_repository_modules_import_cleanly() -> None:
    discovered: list[str] = []
    for root_name in ("quadgate", "benchmarks"):
        root_dir = REPO_ROOT / root_name
        for py_file in sorted(root_dir.rglob("*.py")):
            rel = py_file.relative_to(REPO_ROOT).with_suffix("")
            parts = list(rel.parts)
            if parts[-1] == "__init__":
                parts = parts[:-1]
            mod_name = ".".join(parts)
            discovered.append(mod_name)
            importlib.import_module(mod_name)
    assert "quadgate.contracts" in discovered
    assert "quadgate.pvq" in discovered
    assert "quadgate.drivers.base" in discovered
    assert "quadgate.shim" in discovered
    assert "benchmarks.runner" in discovered


def test_pvq_enums_and_package_reexports() -> None:
    from quadgate import pvq

    assert [q.value for q in QuestionType] == ["noul", "choice", "score"]
    assert [s.value for s in SolverBackend] == [
        "z3",
        "fizzbee",
        "fast_check",
        "hypothesis",
        "tlc",
        "quint",
        "kani",
        "lean4",
        "python_bfs",
    ]
    assert [t.value for t in VerificationTier] == ["sync_tier1", "async_tier2"]
    assert [st.value for st in VerificationStatus] == [
        "queued",
        "provisional_pass",
        "sealed",
        "failed",
        "error",
    ]
    assert [rc.value for rc in CounterexampleRootCause] == [
        "SYNTAX_OR_TYPE_ERR",
        "MODEL_FIDELITY_BUG",
        "REAL_CODE_BUG",
        "VACUOUS_DEADLOCK",
        "STATE_EXPLOSION",
    ]
    assert [dc.value for dc in DriftClass] == [
        "cosmetic",
        "local_refactor",
        "semantic_change",
        "invariant_breaking",
    ]
    expected_exports = {
        "CounterexampleRootCause",
        "DriftClass",
        "InvariantLockEntry",
        "QuestionType",
        "SolverBackend",
        "SpecAuditCard",
        "TriadCheckResult",
        "VerificationReceipt",
        "VerificationStatus",
        "VerificationTier",
        "deterministic_domination_allows",
    }
    assert set(pvq.__all__) == expected_exports
    for sym in expected_exports:
        assert getattr(pvq, sym) is not None


def test_classifier_head_question_type_and_criteria_validation() -> None:
    noul_head = ClassifierHead(head_id="n1", candidate_text="Does code leak secrets?")
    assert noul_head.question_type == QuestionType.NOUL
    assert noul_head.criteria is None

    with pytest.raises(ValidationError):
        ClassifierHead(
            head_id="n_bad",
            candidate_text="bad noul",
            question_type=QuestionType.NOUL,
            criteria=["0: no", "1: yes"],
        )

    choice_head = ClassifierHead(
        head_id="c1",
        candidate_text="Select optimal solver backend",
        question_type=QuestionType.CHOICE,
        criteria={"z3": "Arithmetic SMT", "fizzbee": "Bounded model checker"},
    )
    assert choice_head.question_type == QuestionType.CHOICE
    assert isinstance(choice_head.criteria, dict)

    with pytest.raises(ValidationError):
        ClassifierHead(
            head_id="c_list",
            candidate_text="choice rejects list",
            question_type=QuestionType.CHOICE,
            criteria=["z3", "fizzbee"],
        )

    with pytest.raises(ValidationError):
        ClassifierHead(
            head_id="c_too_few",
            candidate_text="choice requires >=2 keys",
            question_type=QuestionType.CHOICE,
            criteria={"z3": "only one"},
        )

    with pytest.raises(ValidationError):
        ClassifierHead(
            head_id="c_too_many",
            candidate_text="choice requires <=255 keys",
            question_type=QuestionType.CHOICE,
            criteria={f"k{i}": "desc" for i in range(256)},
        )

    with pytest.raises(ValidationError):
        ClassifierHead(
            head_id="c_empty_val",
            candidate_text="choice rejects blank value",
            question_type=QuestionType.CHOICE,
            criteria={"a": "valid", "b": "   "},
        )

    with pytest.raises(ValidationError):
        ClassifierHead(
            head_id="c_empty_key",
            candidate_text="choice rejects blank key",
            question_type=QuestionType.CHOICE,
            criteria={"": "valid", "b": "valid"},
        )

    score_head = ClassifierHead(
        head_id="s1",
        candidate_text="Rate concurrency hazard severity",
        question_type=QuestionType.SCORE,
        criteria=["0: pure synchronous", "1: bounded async", "2: distributed TOCTOU"],
    )
    assert score_head.question_type == QuestionType.SCORE
    assert isinstance(score_head.criteria, list)

    # Strictly reject dict for score.criteria (Decision 1 HTTP 400 prevention)
    with pytest.raises(ValidationError):
        ClassifierHead(
            head_id="s_dict_rejected",
            candidate_text="score strictly rejects dict",
            question_type=QuestionType.SCORE,
            criteria={"0": "low", "1": "high"},
        )

    with pytest.raises(ValidationError):
        ClassifierHead(
            head_id="s_too_few",
            candidate_text="score requires >=2 levels",
            question_type=QuestionType.SCORE,
            criteria=["0: single level"],
        )

    with pytest.raises(ValidationError):
        ClassifierHead(
            head_id="s_too_many",
            candidate_text="score requires <=255 levels",
            question_type=QuestionType.SCORE,
            criteria=[f"{i}: level" for i in range(256)],
        )

    with pytest.raises(ValidationError):
        ClassifierHead(
            head_id="s_blank",
            candidate_text="score rejects blank string",
            question_type=QuestionType.SCORE,
            criteria=["0: low", "  "],
        )


def test_classifier_response_pvq_extensions_and_bounds() -> None:
    resp = ClassifierResponse(
        driver_id="decision1",
        head_ids=["h_noul", "h_choice", "h_score"],
        raw_scores={"h_noul": 0.9, "h_choice": 1.0, "h_score": 1.6},
        calibrated_probabilities={"h_noul": 0.9, "h_choice": 0.85, "h_score": 0.8},
        confidence={"h_noul": 0.94, "h_choice": 0.88, "h_score": 0.91},
        choices={"h_choice": "fizzbee"},
        choice_probabilities={
            "h_choice": {"z3": 0.15, "fizzbee": 0.85},
            "h_score": {"0": 0.1, "1": 0.2, "2": 0.7},
        },
        legends={"h_score": {"0": "low", "1": "mid", "2": "high"}},
        driver_latency_ms=112.4,
        is_calibrated=True,
    )
    assert resp.choices["h_choice"] == "fizzbee"
    assert resp.confidence["h_noul"] == pytest.approx(0.94)
    assert resp.legends["h_score"]["2"] == "high"

    # Unknown head_id in confidence / choices / choice_probabilities / legends
    with pytest.raises(ValidationError):
        ClassifierResponse(
            driver_id="decision1",
            head_ids=["h1"],
            raw_scores={"h1": 0.5},
            calibrated_probabilities={"h1": 0.5},
            confidence={"unknown": 0.5},
            driver_latency_ms=1.0,
        )

    with pytest.raises(ValidationError):
        ClassifierResponse(
            driver_id="decision1",
            head_ids=["h1"],
            raw_scores={"h1": 0.5},
            calibrated_probabilities={"h1": 0.5},
            choices={"unknown": "opt"},
            driver_latency_ms=1.0,
        )

    with pytest.raises(ValidationError):
        ClassifierResponse(
            driver_id="decision1",
            head_ids=["h1"],
            raw_scores={"h1": 0.5},
            calibrated_probabilities={"h1": 0.5},
            choice_probabilities={"unknown": {"a": 0.5}},
            driver_latency_ms=1.0,
        )

    with pytest.raises(ValidationError):
        ClassifierResponse(
            driver_id="decision1",
            head_ids=["h1"],
            raw_scores={"h1": 0.5},
            calibrated_probabilities={"h1": 0.5},
            legends={"unknown": {"0": "a"}},
            driver_latency_ms=1.0,
        )

    # Out-of-bounds confidence and choice_probabilities
    with pytest.raises(ValidationError):
        ClassifierResponse(
            driver_id="decision1",
            head_ids=["h1"],
            raw_scores={"h1": 0.5},
            calibrated_probabilities={"h1": 0.5},
            confidence={"h1": 1.05},
            driver_latency_ms=1.0,
        )

    with pytest.raises(ValidationError):
        ClassifierResponse(
            driver_id="decision1",
            head_ids=["h1"],
            raw_scores={"h1": 0.5},
            calibrated_probabilities={"h1": 0.5},
            choice_probabilities={"h1": {"a": -0.01, "b": 1.0}},
            driver_latency_ms=1.0,
        )


def test_indexed_gist_and_truth_oracle_pvq_fields() -> None:
    gist = IndexedGist(
        workspace_hash="ws123",
        rel_path="src/ledger.py",
        content_hash="abc123",
        language="python",
        semantic_gist="transfer(amount)",
        function_hashes={"transfer": "b2b_deadbeef"},
        yield_boundary_count={"transfer": 2},
        yield_sites={"transfer": [{"kind": "await", "line": 14}, {"kind": "await", "line": 19}]},
    )
    assert gist.function_hashes["transfer"] == "b2b_deadbeef"
    assert gist.yield_boundary_count["transfer"] == 2
    assert len(gist.yield_sites["transfer"]) == 2

    oracle = TruthOracleSpec(
        pvq_enabled=True,
        pvq_sync_budget_ms=450,
        pvq_async_enabled=False,
        require_spec_audit_card=True,
    )
    assert oracle.pvq_enabled is True
    assert oracle.pvq_sync_budget_ms == 450
    assert oracle.pvq_async_enabled is False
    assert oracle.require_spec_audit_card is True

    with pytest.raises(ValidationError):
        TruthOracleSpec(pvq_sync_budget_ms=10)

    with pytest.raises(ValidationError):
        TruthOracleSpec(pvq_sync_budget_ms=6000)


def test_triad_lock_receipt_audit_card_and_deterministic_domination() -> None:
    triad_ok = TriadCheckResult(
        spec_id="ledger_transfer",
        safety_passed=True,
        non_vacuity_passed=True,
        liveness_passed=True,
        states_explored=142,
        latency_ms=18.5,
    )
    assert triad_ok.all_passed is True

    triad_vacuous = TriadCheckResult(
        spec_id="ledger_transfer",
        safety_passed=True,
        non_vacuity_passed=False,
        liveness_passed=True,
        failure_reason="Canary terminal state unreachable",
    )
    assert triad_vacuous.all_passed is False

    lock = InvariantLockEntry(
        spec_path="specs/ledger.py",
        invariant_id="INV_NO_OVERDRAFT",
        kind="safety",
        sha256="a" * 64,
        canonical_text="balance >= 0",
    )
    assert lock.sha256 == "a" * 64

    with pytest.raises(ValidationError):
        InvariantLockEntry(
            spec_path="specs/ledger.py",
            invariant_id="INV_BAD",
            sha256="not-a-sha256",
        )

    receipt = VerificationReceipt(
        receipt_id="rcpt-001",
        workspace_hash="ws-001",
        fn_name="transfer",
        fn_ast_hash="ast-999",
        commit_sha="1234567",
        solver=SolverBackend.FIZZBEE,
        tier=VerificationTier.SYNC_TIER1,
        status=VerificationStatus.SEALED,
        triad=triad_ok,
        latency_ms=22.1,
        seed=42,
        receipt_sha256="b" * 64,
    )
    assert receipt.triad is not None
    assert receipt.triad.all_passed is True
    assert VerificationReceipt.model_validate_json(receipt.model_dump_json()) == receipt

    card = SpecAuditCard(
        module_name="src/ledger.py",
        fn_name="transfer",
        fn_ast_hash="ast-999",
        lock_status="LOCKED (sha256:aaaa...)",
        proven_law="balance >= 0 and charges <= 1 across 142 reachable states",
        assumed_preconditions="PostgreSQL SERIALIZABLE isolation or row lock held",
        out_of_scope_and_receipt="Network partition recovery out of scope; receipt rcpt-001",
        states_checked=142,
        external_vendor_assumptions=["Stripe idempotency key TTL >= 24h"],
    )
    assert card.states_checked == 142
    assert len(card.external_vendor_assumptions) == 1

    # Deterministic Domination Axiom: P(Accept | Oracle Fails) == 0
    assert deterministic_domination_allows(False, 1.0) is False
    assert deterministic_domination_allows(False, 0.99, min_accept_prob=0.0) is False
    assert deterministic_domination_allows(True, 0.85, min_accept_prob=0.80) is True
    assert deterministic_domination_allows(True, 0.75, min_accept_prob=0.80) is False


def test_cli_parser_and_unbuilt_command_contract(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io

    from quadgate.cli import build_parser
    from quadgate.cli import main as cli_main

    parser = build_parser()
    ns = parser.parse_args(["init", "--harness", "claude-code", "--local"])
    assert ns.command == "init"
    assert ns.harness == "claude-code"
    assert ns.local is True

    bench_ns = parser.parse_args(
        ["bench", "--suite", "coding", "--runs", "2", "--dry-replay", "--output", "out.md"]
    )
    assert bench_ns.command == "bench"
    assert bench_ns.suite == "coding"
    assert bench_ns.runs == 2
    assert bench_ns.dry_replay is True
    assert bench_ns.live is False
    assert bench_ns.output == "out.md"

    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    assert cli_main(["mcp"]) == 0

    monkeypatch.chdir(tmp_path)
    assert cli_main(["exec-codex", "--", "cat", ".env"]) == 2

