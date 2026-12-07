"""Decision 1 Pass-0 risk triage, AST drift routing, and grey-zone calibration logger."""

from __future__ import annotations

import json
import math
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from quadgate.contracts import (
    ClassifierHead,
    ClassifierRequest,
    ClassifierResponse,
    DriftClass,
    HeadCategory,
    IndexedGist,
    QuestionType,
    SolverBackend,
)
from quadgate.drivers.base import CalibrationMethod, CalibrationProfile, ClassifierDriver
from quadgate.drivers.onnx_local import ZeroDepDriver
from quadgate.index.ast_gists import diff_function_hashes
from quadgate.kernel.calibration import CalibrationEngine

_SOLVER_ROUTE_BACKENDS: tuple[SolverBackend, ...] = (
    SolverBackend.Z3,
    SolverBackend.FIZZBEE,
    SolverBackend.FAST_CHECK,
    SolverBackend.HYPOTHESIS,
    SolverBackend.TLC,
    SolverBackend.QUINT,
    SolverBackend.KANI,
    SolverBackend.LEAN4,
)

_RISK_TIER_CRITERIA: list[str] = [
    "0: low risk cosmetic or documentation change",
    "1: moderate local refactor with bounded impact",
    "2: high semantic, concurrency, or arithmetic boundary risk",
    "3: critical invariant violation or double-spend/race risk",
]

_DRIFT_CLASS_CRITERIA: dict[str, str] = {
    DriftClass.COSMETIC.value: "Cosmetic formatting, comments, or docstrings only",
    DriftClass.LOCAL_REFACTOR.value: "Local refactor preserving behavioral semantics",
    DriftClass.SEMANTIC_CHANGE.value: "Semantic, guard, or concurrency control-flow change",
    DriftClass.INVARIANT_BREAKING.value: "Breaks or weakens locked safety or liveness invariant",
}

_SOLVER_ROUTER_CRITERIA: dict[str, str] = {
    SolverBackend.Z3.value: "Arithmetic bounds, quotas, and pure SMT guard assertions",
    SolverBackend.FIZZBEE.value: "Bounded concurrent state-machine interleaving (<10k states)",
    SolverBackend.FAST_CHECK.value: "TypeScript/JavaScript async promise scheduling and races",
    SolverBackend.HYPOTHESIS.value: "Python stateful property-based rule testing",
    SolverBackend.TLC.value: "Full TLA+ distributed protocol and trace-validated state space",
    SolverBackend.QUINT.value: "Quint/Apalache symbolic state-machine specification check",
    SolverBackend.KANI.value: "Rust bounded model checking and memory safety proof",
    SolverBackend.LEAN4.value: "Dependent-type mathematical theorem proof in Lean 4",
}


def build_risk_tier_head(
    candidate_text: str = "Assess formal verification risk tier (0..3) for the changed AST.",
    *,
    head_id: str = "risk_tier",
    metadata: dict[str, Any] | None = None,
) -> ClassifierHead:
    """Build calibrated Decision 1 `score` head for PVQ risk tiering (0..3)."""
    return ClassifierHead(
        head_id=head_id,
        candidate_text=candidate_text,
        category=HeadCategory.PRAGMATIC,
        question_type=QuestionType.SCORE,
        criteria=list(_RISK_TIER_CRITERIA),
        metadata=dict(metadata) if metadata else {},
    )


def build_anti_gaming_veto_head(
    candidate_text: str = (
        "Detect disabled assertions, weakened guards, tautologies, or locked invariant tampering."
    ),
    *,
    head_id: str = "anti_gaming_veto",
    metadata: dict[str, Any] | None = None,
) -> ClassifierHead:
    """Build calibrated Decision 1 `noul` head for anti-gaming veto screening."""
    return ClassifierHead(
        head_id=head_id,
        candidate_text=candidate_text,
        category=HeadCategory.INVARIANT,
        question_type=QuestionType.NOUL,
        criteria=None,
        metadata=dict(metadata) if metadata else {},
    )


def build_drift_class_head(
    candidate_text: str = "Classify AST and specification maintenance drift category.",
    *,
    head_id: str = "drift_class",
    metadata: dict[str, Any] | None = None,
) -> ClassifierHead:
    """Build calibrated Decision 1 `choice` head over `DriftClass` values."""
    return ClassifierHead(
        head_id=head_id,
        candidate_text=candidate_text,
        category=HeadCategory.PRAGMATIC,
        question_type=QuestionType.CHOICE,
        criteria=dict(_DRIFT_CLASS_CRITERIA),
        metadata=dict(metadata) if metadata else {},
    )


def build_clause_coverage_head(
    candidate_text: str = (
        "Verify that the implementation and specification cover all required safety, "
        "canary, and liveness clauses."
    ),
    *,
    head_id: str = "clause_coverage",
    metadata: dict[str, Any] | None = None,
) -> ClassifierHead:
    """Build calibrated Decision 1 `noul` head for specification clause coverage."""
    return ClassifierHead(
        head_id=head_id,
        candidate_text=candidate_text,
        category=HeadCategory.CANDIDATE,
        question_type=QuestionType.NOUL,
        criteria=None,
        metadata=dict(metadata) if metadata else {},
    )


def build_solver_router_head(
    candidate_text: str = "Select the optimal formal verification solver backend for the changed AST.",
    *,
    head_id: str = "solver_route",
    metadata: dict[str, Any] | None = None,
) -> ClassifierHead:
    """Build Decision 1 `choice` head routing across all 8 PVQ solver backends."""
    return ClassifierHead(
        head_id=head_id,
        candidate_text=candidate_text,
        category=HeadCategory.PRAGMATIC,
        question_type=QuestionType.CHOICE,
        criteria=dict(_SOLVER_ROUTER_CRITERIA),
        metadata=dict(metadata) if metadata else {},
    )


def build_pvq_triage_heads(
    *,
    context_summary: str = "",
) -> list[ClassifierHead]:
    """Build the 4 core calibrated PVQ heads plus the 8-backend solver router head."""
    suffix = f" Target: {context_summary}" if context_summary.strip() else ""
    return [
        build_risk_tier_head(
            f"Assess formal verification risk tier (0..3) for the changed AST.{suffix}"
        ),
        build_anti_gaming_veto_head(
            "Detect disabled assertions, weakened guards, tautologies, or locked invariant "
            f"tampering.{suffix}"
        ),
        build_drift_class_head(
            f"Classify AST and specification maintenance drift category.{suffix}"
        ),
        build_clause_coverage_head(
            "Verify that the implementation and specification cover all required safety, "
            f"canary, and liveness clauses.{suffix}"
        ),
        build_solver_router_head(
            f"Select the optimal formal verification solver backend for the changed AST.{suffix}"
        ),
    ]


class TriageDecision(BaseModel):
    """Structured PVQ Pass-0 triage and solver routing verdict."""

    model_config = ConfigDict(extra="forbid")

    skipped: bool
    must_verify: bool
    cost_usd: float = Field(default=0.0, ge=0.0)
    tokens_used: int = Field(default=0, ge=0)
    latency_ms: float = Field(default=0.0, ge=0.0)
    driver_called: bool = False
    driver_id: str | None = None
    risk_tier: int = Field(default=0, ge=0, le=3)
    risk_score: float = Field(default=0.0, ge=0.0, le=1.0)
    anti_gaming_veto_score: float = Field(default=0.0, ge=0.0, le=1.0)
    anti_gaming_veto: bool = False
    drift_class: DriftClass = DriftClass.COSMETIC
    clause_coverage_score: float = Field(default=1.0, ge=0.0, le=1.0)
    selected_solver: SolverBackend = SolverBackend.Z3
    solver_probabilities: dict[str, float] = Field(default_factory=dict)
    changed_functions: list[str] = Field(default_factory=list)
    added_functions: list[str] = Field(default_factory=list)
    removed_functions: list[str] = Field(default_factory=list)
    unchanged_functions: list[str] = Field(default_factory=list)
    grey_zone_logged: int = Field(default=0, ge=0)
    is_calibrated: bool = False
    head_scores: dict[str, float] = Field(default_factory=dict)
    reason: str = ""


def _coerce_gist(
    gist: IndexedGist | None,
    function_hashes: Mapping[str, str] | None,
    yield_counts: Mapping[str, int] | None,
    *,
    rel_path: str = "module.py",
) -> IndexedGist:
    if gist is not None:
        return gist
    hashes = {str(k): str(v) for k, v in (function_hashes or {}).items()}
    yields = {str(k): int(v) for k, v in (yield_counts or {}).items()}
    return IndexedGist(
        workspace_hash="triage-inline",
        rel_path=rel_path,
        content_hash="inline",
        language="python",
        semantic_gist="",
        function_hashes=hashes,
        yield_boundary_count=yields,
    )


class PvqTriageEngine:
    """AST-short-circuiting Pass-0 risk triage, solver routing, and grey-zone logger."""

    def __init__(
        self,
        *,
        driver: ClassifierDriver | None = None,
        workspace_root: Path | str = ".",
        grey_zone_log_path: Path | str | None = None,
        grey_zone_low: float = 0.60,
        grey_zone_high: float = 0.84,
        anti_gaming_threshold: float = 0.70,
        calibration_engine: CalibrationEngine | None = None,
        cloud_egress_allowed: bool = True,
    ) -> None:
        if (
            isinstance(grey_zone_low, bool)
            or isinstance(grey_zone_high, bool)
            or not math.isfinite(grey_zone_low)
            or not math.isfinite(grey_zone_high)
            or not (0.0 <= grey_zone_low <= grey_zone_high <= 1.0)
        ):
            raise ValueError(
                f"Invalid grey-zone bounds: low={grey_zone_low!r}, high={grey_zone_high!r}"
            )
        self.driver = driver
        self.workspace_root = Path(workspace_root)
        self.grey_zone_log_path = (
            Path(grey_zone_log_path)
            if grey_zone_log_path is not None
            else self.workspace_root / ".quadgate" / "logs" / "grey_zone.jsonl"
        )
        self.grey_zone_low = float(grey_zone_low)
        self.grey_zone_high = float(grey_zone_high)
        self.anti_gaming_threshold = float(anti_gaming_threshold)
        self.calibration_engine = calibration_engine or CalibrationEngine(max_allowed_ece=0.04)
        self.cloud_egress_allowed = bool(cloud_egress_allowed)

    async def triage(
        self,
        *,
        old_gist: IndexedGist | None = None,
        new_gist: IndexedGist | None = None,
        old_function_hashes: Mapping[str, str] | None = None,
        new_function_hashes: Mapping[str, str] | None = None,
        old_yield_counts: Mapping[str, int] | None = None,
        new_yield_counts: Mapping[str, int] | None = None,
        target_functions: Sequence[str] | None = None,
        query_text: str = "",
        diff_text: str = "",
        cloud_egress_allowed: bool | None = None,
    ) -> TriageDecision:
        """Short-circuit unchanged ASTs in <3ms at $0.00; triage changed ASTs via Decision 1."""
        t0 = time.perf_counter()
        old_snap = _coerce_gist(old_gist, old_function_hashes, old_yield_counts)
        new_snap = _coerce_gist(new_gist, new_function_hashes, new_yield_counts)
        diff = diff_function_hashes(old_snap, new_snap)

        if target_functions is not None:
            target_set = {str(fn) for fn in target_functions}
            changed = [fn for fn in diff["changed"] if fn in target_set]
            added = [fn for fn in diff["added"] if fn in target_set]
            removed = [fn for fn in diff["removed"] if fn in target_set]
            unchanged = [fn for fn in diff["unchanged"] if fn in target_set]
        else:
            changed = diff["changed"]
            added = diff["added"]
            removed = diff["removed"]
            unchanged = diff["unchanged"]

        if not changed and not added:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            return TriageDecision(
                skipped=True,
                must_verify=False,
                cost_usd=0.0,
                tokens_used=0,
                latency_ms=elapsed_ms,
                driver_called=False,
                changed_functions=[],
                added_functions=[],
                removed_functions=removed,
                unchanged_functions=unchanged,
                reason="S8 unchanged AST hash and yield count short-circuit.",
            )

        return await self._triage_changed_ast(
            t0=t0,
            old_snap=old_snap,
            new_snap=new_snap,
            changed=changed,
            added=added,
            removed=removed,
            unchanged=unchanged,
            query_text=query_text,
            diff_text=diff_text,
            cloud_egress_allowed=(
                self.cloud_egress_allowed
                if cloud_egress_allowed is None
                else bool(cloud_egress_allowed)
            ),
        )

    def _select_driver(self, cloud_egress_allowed: bool) -> ClassifierDriver:
        if self.driver is not None:
            if self.driver.capabilities.is_cloud and not cloud_egress_allowed:
                return ZeroDepDriver()
            return self.driver
        return ZeroDepDriver()

    @staticmethod
    def _build_triage_query(
        *,
        old_snap: IndexedGist,
        new_snap: IndexedGist,
        changed: list[str],
        added: list[str],
        query_text: str,
        diff_text: str,
    ) -> str:
        parts: list[str] = [
            f"file={new_snap.rel_path}",
            f"language={new_snap.language}",
        ]
        if changed:
            deltas = [
                f"{fn}(yields:{old_snap.yield_boundary_count.get(fn, 0)}->"
                f"{new_snap.yield_boundary_count.get(fn, 0)})"
                for fn in changed
            ]
            parts.append("changed_functions=" + ", ".join(deltas))
        if added:
            adds = [
                f"{fn}(yields:{new_snap.yield_boundary_count.get(fn, 0)})"
                for fn in added
            ]
            parts.append("added_functions=" + ", ".join(adds))
        if new_snap.semantic_gist:
            parts.append(f"gist={new_snap.semantic_gist}")
        if query_text.strip():
            parts.append(query_text.strip())
        if diff_text.strip():
            parts.append(f"diff:\n{diff_text.strip()}")
        return "\n".join(parts)

    @staticmethod
    def _resolve_drift_class(resp: ClassifierResponse) -> DriftClass:
        raw_choice = resp.choices.get("drift_class")
        if raw_choice:
            try:
                return DriftClass(raw_choice)
            except ValueError:
                pass
        dist = resp.choice_probabilities.get("drift_class", {})
        if dist:
            best = max(dist, key=dist.__getitem__)
            try:
                return DriftClass(best)
            except ValueError:
                pass
        return DriftClass.SEMANTIC_CHANGE

    @staticmethod
    def _resolve_solver(
        resp: ClassifierResponse,
        new_snap: IndexedGist,
        target_fns: list[str],
    ) -> tuple[SolverBackend, dict[str, float]]:
        valid_values = {b.value: b for b in _SOLVER_ROUTE_BACKENDS}
        dist = {
            str(k): float(v)
            for k, v in resp.choice_probabilities.get("solver_route", {}).items()
            if str(k) in valid_values
        }
        raw_choice = resp.choices.get("solver_route")
        if raw_choice and raw_choice in valid_values:
            return valid_values[raw_choice], dist
        if dist:
            best_key = max(dist, key=dist.__getitem__)
            return valid_values[best_key], dist
        has_yields = any(new_snap.yield_boundary_count.get(fn, 0) > 0 for fn in target_fns)
        return (SolverBackend.FIZZBEE if has_yields else SolverBackend.Z3), dist

    async def _triage_changed_ast(
        self,
        *,
        t0: float,
        old_snap: IndexedGist,
        new_snap: IndexedGist,
        changed: list[str],
        added: list[str],
        removed: list[str],
        unchanged: list[str],
        query_text: str,
        diff_text: str,
        cloud_egress_allowed: bool,
    ) -> TriageDecision:
        effective_cloud_egress = bool(cloud_egress_allowed and self.cloud_egress_allowed)
        active_driver = self._select_driver(effective_cloud_egress)
        target_fns = [*changed, *added]
        context_summary = f"{new_snap.rel_path}: {', '.join(target_fns[:6])}"
        heads = build_pvq_triage_heads(context_summary=context_summary)
        combined_query = self._build_triage_query(
            old_snap=old_snap,
            new_snap=new_snap,
            changed=changed,
            added=added,
            query_text=query_text,
            diff_text=diff_text,
        )
        req = ClassifierRequest(
            query_text=combined_query,
            heads=heads,
            cloud_egress_allowed=effective_cloud_egress,
        )
        if not effective_cloud_egress and hasattr(active_driver, "classify_pvq_offline"):
            resp = await active_driver.classify_pvq_offline(req)
        else:
            resp = await active_driver.classify(req)

        raw_risk = float(resp.raw_scores.get("risk_tier", 0.0))
        risk_tier = max(0, min(3, round(raw_risk)))
        risk_score = float(resp.calibrated_probabilities.get("risk_tier", 0.0))
        veto_score = float(resp.calibrated_probabilities.get("anti_gaming_veto", 0.0))
        clause_score = float(resp.calibrated_probabilities.get("clause_coverage", 1.0))
        drift_class = self._resolve_drift_class(resp)
        selected_solver, solver_probs = self._resolve_solver(resp, new_snap, target_fns)

        grey_logged = self._log_grey_zone_entries(
            resp=resp,
            heads=heads,
            rel_path=new_snap.rel_path,
            changed=changed,
            added=added,
            drift_class=drift_class,
            selected_solver=selected_solver,
        )

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        # Deterministic Domination Axiom (S2/S9): changed or added AST MUST ALWAYS verify.
        return TriageDecision(
            skipped=False,
            must_verify=True,
            cost_usd=float(resp.estimated_cost_usd),
            tokens_used=int(resp.tokens_used),
            latency_ms=elapsed_ms,
            driver_called=True,
            driver_id=resp.driver_id,
            risk_tier=risk_tier,
            risk_score=risk_score,
            anti_gaming_veto_score=veto_score,
            anti_gaming_veto=veto_score >= self.anti_gaming_threshold,
            drift_class=drift_class,
            clause_coverage_score=clause_score,
            selected_solver=selected_solver,
            solver_probabilities=solver_probs,
            changed_functions=changed,
            added_functions=added,
            removed_functions=removed,
            unchanged_functions=unchanged,
            grey_zone_logged=grey_logged,
            is_calibrated=bool(resp.is_calibrated),
            head_scores={k: float(v) for k, v in resp.calibrated_probabilities.items()},
            reason=(
                f"Changed/added AST ({len(changed)} changed, {len(added)} added) "
                f"routed to {selected_solver.value}; must_verify=True enforced."
            ),
        )

    def _log_grey_zone_entries(
        self,
        *,
        resp: ClassifierResponse,
        heads: Sequence[ClassifierHead],
        rel_path: str,
        changed: list[str],
        added: list[str],
        drift_class: DriftClass,
        selected_solver: SolverBackend,
    ) -> int:
        head_by_id = {h.head_id: h for h in heads}
        lines: list[str] = []
        now_ns = time.time_ns()
        now_iso = datetime.now(UTC).isoformat()

        for head_id, raw_prob in resp.calibrated_probabilities.items():
            prob = float(raw_prob)
            if not math.isfinite(prob):
                continue
            if not (self.grey_zone_low <= prob <= self.grey_zone_high):
                continue
            head = head_by_id.get(head_id)
            record: dict[str, Any] = {
                "timestamp_ns": now_ns,
                "timestamp_iso": now_iso,
                "workspace_root": str(self.workspace_root),
                "driver_id": resp.driver_id,
                "rel_path": rel_path,
                "head_id": head_id,
                "question_type": head.question_type.value if head is not None else "noul",
                "score": round(prob, 6),
                "raw_score": round(float(resp.raw_scores.get(head_id, prob)), 6),
                "choice": resp.choices.get(head_id),
                "changed_functions": list(changed),
                "added_functions": list(added),
                "drift_class": drift_class.value,
                "selected_solver": selected_solver.value,
                "grey_zone_low": self.grey_zone_low,
                "grey_zone_high": self.grey_zone_high,
            }
            lines.append(json.dumps(record, separators=(",", ":")) + "\n")

        if not lines:
            return 0

        self.grey_zone_log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.grey_zone_log_path.open("a", encoding="utf-8") as fh:
            fh.writelines(lines)
            fh.flush()
        return len(lines)

    def calibrate_from_grey_zone_logs(
        self,
        *,
        driver_id: str | None = None,
        default_labels: Sequence[int] | None = None,
        method: CalibrationMethod = CalibrationMethod.ISOTONIC,
        persist: bool = False,
    ) -> CalibrationProfile:
        """Fit an incremental CalibrationProfile from `.quadgate/logs/grey_zone.jsonl`."""
        if not self.grey_zone_log_path.is_file():
            raise FileNotFoundError(f"Grey-zone log not found: {self.grey_zone_log_path}")

        scores: list[float] = []
        labels: list[int] = []
        default_iter = iter(default_labels) if default_labels is not None else None

        for raw_line in self.grey_zone_log_path.read_text(encoding="utf-8").splitlines():
            stripped = raw_line.strip()
            if not stripped:
                continue
            row = json.loads(stripped)
            if "score" not in row:
                continue
            score = float(row["score"])
            raw_label = row.get("label")
            if raw_label is None:
                if default_iter is None:
                    continue
                try:
                    raw_label = next(default_iter)
                except StopIteration:
                    continue
            scores.append(score)
            labels.append(1 if int(raw_label) == 1 else 0)

        resolved_driver_id = driver_id or (
            self.driver.driver_id if self.driver is not None else "decision1"
        )
        if method == CalibrationMethod.ISOTONIC:
            profile = self.calibration_engine.fit_isotonic(resolved_driver_id, scores, labels)
        elif method == CalibrationMethod.TEMPERATURE_SCALING:
            profile = self.calibration_engine.fit_temperature(
                resolved_driver_id,
                scores,
                labels,
                scores_are_logits=False,
            )
        else:
            raise ValueError(f"Unsupported calibration method: {method!r}")

        if self.driver is not None and self.driver.driver_id == resolved_driver_id:
            self.driver.set_calibration_profile(profile)
        if persist:
            self.calibration_engine.save_profile(profile)
        return profile


__all__ = [
    "PvqTriageEngine",
    "TriageDecision",
    "build_anti_gaming_veto_head",
    "build_clause_coverage_head",
    "build_drift_class_head",
    "build_pvq_triage_heads",
    "build_risk_tier_head",
    "build_solver_router_head",
]
