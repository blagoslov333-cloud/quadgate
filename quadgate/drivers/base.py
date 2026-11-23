"""Abstract ClassifierDriver protocol and conformal CalibrationProfile contract."""

from __future__ import annotations

import math
import time
from abc import ABC, abstractmethod
from bisect import bisect_right
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from quadgate.contracts import (
    ClassifierHead,
    ClassifierRequest,
    ClassifierResponse,
    HeadCategory,
    QuestionType,
)


def _sigmoid(value: float) -> float:
    """Numerically stable logistic sigmoid."""
    if value >= 0.0:
        exp_neg = math.exp(-value)
        return 1.0 / (1.0 + exp_neg)
    exp_pos = math.exp(value)
    return exp_pos / (1.0 + exp_pos)


def _clamp01(value: float) -> float:
    return min(1.0, max(0.0, value))


class CalibrationMethod(StrEnum):
    """Supported post-hoc probability calibration transforms."""

    IDENTITY = "identity"
    TEMPERATURE_SCALING = "temperature_scaling"
    ISOTONIC = "isotonic"
    PLATT = "platt"


class CalibrationProfile(BaseModel):
    """Serializable per-driver conformal calibration profile."""

    model_config = ConfigDict(extra="forbid")

    driver_id: str = Field(min_length=1)
    method: CalibrationMethod = CalibrationMethod.TEMPERATURE_SCALING
    temperature: float = Field(default=1.0, gt=0.0)
    platt_scale: float = 1.0
    platt_bias: float = 0.0
    isotonic_x_knots: list[float] = Field(default_factory=list)
    isotonic_y_knots: list[float] = Field(default_factory=list)
    ece: float = Field(default=0.0, ge=0.0, le=1.0)
    max_allowed_ece: float = Field(default=0.05, gt=0.0, le=1.0)
    sample_count: int = Field(default=0, ge=0)
    dataset_sha256: str | None = None
    created_at_iso: str | None = None

    @model_validator(mode="after")
    def _validate_isotonic_knots(self) -> CalibrationProfile:
        nx = len(self.isotonic_x_knots)
        ny = len(self.isotonic_y_knots)
        if nx != ny:
            raise ValueError("isotonic_x_knots and isotonic_y_knots must have equal length.")
        if nx > 0:
            if nx < 2:
                raise ValueError("Isotonic knots require at least 2 points when provided.")
            for i in range(nx):
                if not 0.0 <= self.isotonic_y_knots[i] <= 1.0:
                    raise ValueError("isotonic_y_knots values must lie in [0.0, 1.0].")
                if i > 0:
                    if self.isotonic_x_knots[i] < self.isotonic_x_knots[i - 1]:
                        raise ValueError("isotonic_x_knots must be monotonically non-decreasing.")
                    if self.isotonic_y_knots[i] < self.isotonic_y_knots[i - 1]:
                        raise ValueError("isotonic_y_knots must be monotonically non-decreasing.")
        return self

    @property
    def passes_ece_gate(self) -> bool:
        """Return True when fitted on >= 1 sample and ECE meets threshold."""
        return self.sample_count > 0 and self.ece <= self.max_allowed_ece

    def apply(self, raw_score: float, *, scores_are_logits: bool = True) -> float:
        """Map a raw driver logit/score into a calibrated probability in [0.0, 1.0]."""
        if self.method == CalibrationMethod.IDENTITY:
            return _sigmoid(raw_score) if scores_are_logits else _clamp01(raw_score)

        if self.method == CalibrationMethod.TEMPERATURE_SCALING:
            if scores_are_logits:
                return _clamp01(_sigmoid(raw_score / self.temperature))
            clipped = min(1.0 - 1e-6, max(1e-6, raw_score))
            logit = math.log(clipped / (1.0 - clipped))
            return _clamp01(_sigmoid(logit / self.temperature))

        if self.method == CalibrationMethod.PLATT:
            return _clamp01(_sigmoid(self.platt_scale * raw_score + self.platt_bias))

        if self.method == CalibrationMethod.ISOTONIC:
            if len(self.isotonic_x_knots) < 2:
                raise ValueError("Isotonic calibration requires at least 2 fitted knots.")
            xs = self.isotonic_x_knots
            ys = self.isotonic_y_knots
            if raw_score <= xs[0]:
                return _clamp01(ys[0])
            if raw_score >= xs[-1]:
                return _clamp01(ys[-1])
            idx = bisect_right(xs, raw_score) - 1
            x0, x1 = xs[idx], xs[idx + 1]
            y0, y1 = ys[idx], ys[idx + 1]
            if x1 == x0:
                return _clamp01(y1)
            ratio = (raw_score - x0) / (x1 - x0)
            return _clamp01(y0 + ratio * (y1 - y0))

        raise ValueError(f"Unsupported calibration method: {self.method}")


class DriverCapabilities(BaseModel):
    """Static hardware/egress capability declaration for a ClassifierDriver."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    is_cloud: bool
    supports_parallel_heads: bool = True
    max_candidates_per_pass: int = Field(ge=1, le=1000)
    scores_are_logits: bool = True
    supports_multi_type_questions: bool = False
    supported_question_types: tuple[str, ...] = ("noul",)
    supports_offline_pvq_clustering: bool = False


@dataclass
class DetailedScores:
    """Extended multi-type scoring output returned by drivers."""

    raw_scores: dict[str, float]
    confidence: dict[str, float] = field(default_factory=dict)
    choices: dict[str, str] = field(default_factory=dict)
    choice_probabilities: dict[str, dict[str, float]] = field(default_factory=dict)
    legends: dict[str, dict[str, str]] = field(default_factory=dict)
    calibrated_overrides: dict[str, float] = field(default_factory=dict)


class ClassifierDriver(ABC):
    """Model-agnostic discriminative classifier interface."""

    def __init__(self, calibration_profile: CalibrationProfile | None = None) -> None:
        self._calibration_profile: CalibrationProfile | None = None
        if calibration_profile is not None:
            self.set_calibration_profile(calibration_profile)

    @property
    def calibration_profile(self) -> CalibrationProfile | None:
        """Return the active CalibrationProfile if loaded."""
        return self._calibration_profile

    def set_calibration_profile(self, profile: CalibrationProfile) -> None:
        """Attach a validated CalibrationProfile matching this driver."""
        if profile.driver_id != self.driver_id:
            raise ValueError(
                f"CalibrationProfile driver_id={profile.driver_id!r} "
                f"does not match driver {self.driver_id!r}."
            )
        self._calibration_profile = profile

    @property
    @abstractmethod
    def driver_id(self) -> str:
        """Unique stable identifier for the classifier backend."""

    @property
    @abstractmethod
    def capabilities(self) -> DriverCapabilities:
        """Hardware, egress, and candidate budget constraints."""

    @abstractmethod
    async def score_raw(self, request: ClassifierRequest) -> dict[str, float]:
        """Score all heads in request and return a mapping {head_id: raw_score}."""

    async def score_detailed(self, request: ClassifierRequest) -> DetailedScores:
        """Score all heads with optional multi-type fields (choice, score, confidence, legend)."""
        return DetailedScores(raw_scores=await self.score_raw(request))

    @abstractmethod
    async def health_check(self) -> bool:
        """Verify driver readiness without modifying external state."""

    @abstractmethod
    async def close(self) -> None:
        """Release underlying HTTP pools or inference sessions."""

    async def classify(self, request: ClassifierRequest) -> ClassifierResponse:
        """Enforce air-gap & candidate budget, score heads, and apply calibration."""
        caps = self.capabilities
        if caps.is_cloud and not request.cloud_egress_allowed:
            raise PermissionError(
                "Cloud classifier egress blocked by Pass-0 Tier-1 Privacy Air-Gap."
            )
        if len(request.heads) > caps.max_candidates_per_pass:
            raise ValueError(
                f"Driver {self.driver_id!r} accepts at most "
                f"{caps.max_candidates_per_pass} heads per pass; got {len(request.heads)}."
            )

        t0 = time.perf_counter()
        if "score_raw" in self.__dict__:
            detailed = DetailedScores(raw_scores=await self.score_raw(request))
        else:
            detailed = await self.score_detailed(request)
        latency_ms = max(0.0, (time.perf_counter() - t0) * 1000.0)

        head_ids = [head.head_id for head in request.heads]
        raw_scores = detailed.raw_scores
        missing = [hid for hid in head_ids if hid not in raw_scores]
        if missing:
            raise ValueError(f"Driver {self.driver_id!r} omitted requested heads: {missing}")

        ordered_raw = {hid: float(raw_scores[hid]) for hid in head_ids}
        profile = self._calibration_profile
        calibrated: dict[str, float] = {}
        for head in request.heads:
            hid = head.head_id
            score = ordered_raw[hid]
            if hid in detailed.calibrated_overrides:
                override = _clamp01(float(detailed.calibrated_overrides[hid]))
                calibrated[hid] = (
                    profile.apply(override, scores_are_logits=False)
                    if profile is not None
                    else override
                )
            elif (
                head.question_type == QuestionType.SCORE
                and isinstance(head.criteria, list)
                and len(head.criteria) >= 2
            ):
                denom = float(max(1, len(head.criteria) - 1))
                norm_score = _clamp01(score / denom) if score > 1.0 else _clamp01(score)
                calibrated[hid] = (
                    profile.apply(norm_score, scores_are_logits=False)
                    if profile is not None
                    else norm_score
                )
            elif profile is not None:
                calibrated[hid] = profile.apply(score, scores_are_logits=caps.scores_are_logits)
            else:
                calibrated[hid] = _sigmoid(score) if caps.scores_are_logits else _clamp01(score)
        is_calibrated = profile is not None

        head_id_set = set(head_ids)
        return ClassifierResponse(
            driver_id=self.driver_id,
            head_ids=head_ids,
            raw_scores=ordered_raw,
            calibrated_probabilities=calibrated,
            confidence={
                hid: _clamp01(float(val))
                for hid, val in detailed.confidence.items()
                if hid in head_id_set
            },
            choices={
                hid: str(val)
                for hid, val in detailed.choices.items()
                if hid in head_id_set
            },
            choice_probabilities={
                hid: {str(k): _clamp01(float(v)) for k, v in dist.items()}
                for hid, dist in detailed.choice_probabilities.items()
                if hid in head_id_set
            },
            legends={
                hid: {str(k): str(v) for k, v in leg.items()}
                for hid, leg in detailed.legends.items()
                if hid in head_id_set
            },
            driver_latency_ms=latency_ms,
            is_calibrated=is_calibrated,
        )

    async def classify_pvq_offline(
        self,
        request: ClassifierRequest,
        *,
        blast_radius_by_head: dict[str, float] | None = None,
        max_candidates: int = 16,
    ) -> ClassifierResponse:
        """Cluster arbitrary PVQ heads into 4 composite heads across top N<=16 candidates and classify."""
        clustered = cluster_pvq_offline_request(
            request,
            blast_radius_by_head=blast_radius_by_head,
            max_candidates=max_candidates,
        )
        return await self.classify(clustered)


def _softmax(values: list[float], *, temperature: float = 1.0) -> list[float]:
    """Numerically stable softmax over a non-empty list of scores."""
    if not values:
        return []
    temp = max(1e-6, float(temperature))
    scaled = [v / temp for v in values]
    max_v = max(scaled)
    exps = [math.exp(v - max_v) for v in scaled]
    total = sum(exps) or 1.0
    return [e / total for e in exps]


def expand_multitype_option_heads(
    head: ClassifierHead,
) -> list[tuple[str, str, ClassifierHead]]:
    """Expand a choice or score head into `(opt_key, opt_desc, synthetic_candidate_head)` items."""
    if head.question_type == QuestionType.CHOICE and isinstance(head.criteria, dict):
        items = [(str(k), str(v)) for k, v in head.criteria.items()]
    elif head.question_type == QuestionType.SCORE and isinstance(head.criteria, list):
        items = [(str(idx), str(level)) for idx, level in enumerate(head.criteria)]
    else:
        return []
    return [
        (
            opt_key,
            opt_desc,
            ClassifierHead(
                head_id=f"{head.head_id}__opt_{idx}",
                candidate_text=f"{opt_key}: {opt_desc}",
                category=HeadCategory.CANDIDATE,
            ),
        )
        for idx, (opt_key, opt_desc) in enumerate(items)
    ]


def build_multitype_detailed_scores(
    heads: list[ClassifierHead],
    *,
    noul_scores: dict[str, float],
    option_scores_by_head: dict[str, list[tuple[str, str, float]]],
    scores_are_logits: bool,
    softmax_temperature: float = 0.25,
) -> DetailedScores:
    """Assemble DetailedScores uniformly across noul, choice, and score heads."""
    raw_scores: dict[str, float] = {}
    confidence: dict[str, float] = {}
    choices: dict[str, str] = {}
    choice_probabilities: dict[str, dict[str, float]] = {}
    legends: dict[str, dict[str, str]] = {}
    calibrated_overrides: dict[str, float] = {}

    for head in heads:
        hid = head.head_id
        if head.question_type == QuestionType.NOUL:
            raw_val = float(noul_scores[hid])
            raw_scores[hid] = raw_val
            prob = _sigmoid(raw_val) if scores_are_logits else _clamp01(raw_val)
            confidence[hid] = _clamp01(max(prob, 1.0 - prob))
            continue

        opts = option_scores_by_head[hid]
        opt_scores = [float(item[2]) for item in opts]
        probs = _softmax(opt_scores, temperature=softmax_temperature)
        dist = {opt_key: _clamp01(prob) for (opt_key, _, _), prob in zip(opts, probs, strict=True)}
        leg = {opt_key: opt_desc for opt_key, opt_desc, _ in opts}
        choice_probabilities[hid] = dist
        legends[hid] = leg

        if head.question_type == QuestionType.CHOICE:
            best_key = max(dist, key=dist.__getitem__)
            choices[hid] = best_key
            confidence[hid] = dist[best_key]
            raw_scores[hid] = dist[best_key]
            calibrated_overrides[hid] = dist[best_key]
        elif head.question_type == QuestionType.SCORE:
            expected = sum(idx * probs[idx] for idx in range(len(opts)))
            norm = _clamp01(expected / float(max(1, len(opts) - 1)))
            raw_scores[hid] = expected
            confidence[hid] = _clamp01(max(probs))
            calibrated_overrides[hid] = norm

    return DetailedScores(
        raw_scores=raw_scores,
        confidence=confidence,
        choices=choices,
        choice_probabilities=choice_probabilities,
        legends=legends,
        calibrated_overrides=calibrated_overrides,
    )


_PVQ_COMPOSITE_HEAD_IDS: tuple[str, str, str, str] = (
    "risk_tier",
    "anti_gaming_veto",
    "drift_class",
    "clause_coverage",
)


def _head_blast_radius(
    head: ClassifierHead,
    blast_radius_by_head: dict[str, float] | None,
) -> float:
    if blast_radius_by_head:
        if head.head_id in blast_radius_by_head:
            return float(blast_radius_by_head[head.head_id])
        rel_path = head.metadata.get("rel_path")
        if isinstance(rel_path, str) and rel_path in blast_radius_by_head:
            return float(blast_radius_by_head[rel_path])
    raw_br = head.metadata.get("blast_radius")
    if isinstance(raw_br, (int, float)) and not isinstance(raw_br, bool):
        return float(raw_br)
    fan_in = head.metadata.get("fan_in_count")
    if isinstance(fan_in, (int, float)) and not isinstance(fan_in, bool):
        return float(fan_in)
    return 0.0


def _join_head_snippets(heads: list[ClassifierHead], *, limit: int = 8, max_chars: int = 600) -> str:
    parts = [head.candidate_text.strip() for head in heads[:limit] if head.candidate_text.strip()]
    joined = "; ".join(parts)
    return joined[:max_chars] if len(joined) > max_chars else joined


def cluster_pvq_offline_request(
    request: ClassifierRequest,
    *,
    blast_radius_by_head: dict[str, float] | None = None,
    max_candidates: int = 16,
) -> ClassifierRequest:
    """Collapse arbitrary PVQ heads into 4 composite heads across top N<=16 blast-radius candidates."""
    effective_max = min(16, max(1, int(max_candidates)))
    if request.max_candidates is not None:
        effective_max = min(effective_max, max(1, int(request.max_candidates)))

    clause_heads: list[ClassifierHead] = []
    invariant_heads: list[ClassifierHead] = []
    pragmatic_heads: list[ClassifierHead] = []
    candidate_pool: list[tuple[int, float, ClassifierHead]] = []

    for idx, head in enumerate(request.heads):
        is_clause = head.head_id.startswith("clause:") or "clause_index" in head.metadata
        if is_clause:
            clause_heads.append(head)
        elif head.category == HeadCategory.INVARIANT:
            invariant_heads.append(head)
        elif head.category == HeadCategory.PRAGMATIC:
            pragmatic_heads.append(head)
        else:
            candidate_pool.append((idx, _head_blast_radius(head, blast_radius_by_head), head))

    if not candidate_pool:
        candidate_pool = [
            (idx, _head_blast_radius(head, blast_radius_by_head), head)
            for idx, head in enumerate(request.heads)
        ]

    candidate_pool.sort(key=lambda item: (-item[1], item[0]))
    top_ranked = candidate_pool[:effective_max]
    top_candidates = [item[2] for item in top_ranked]
    selected_candidate_ids = [head.head_id for head in top_candidates]
    blast_ranking = [
        {"head_id": head.head_id, "blast_radius": score} for _, score, head in top_ranked
    ]

    shared_meta: dict[str, Any] = {
        "selected_candidate_head_ids": selected_candidate_ids,
        "candidate_count": len(selected_candidate_ids),
        "total_input_heads": len(request.heads),
        "blast_radius_ranking": blast_ranking,
    }

    cand_summary = _join_head_snippets(top_candidates) or "target candidate modules"
    inv_summary = _join_head_snippets(invariant_heads) or (
        "Detect disabled assertions, weakened guards, or locked invariant tampering"
    )
    prag_summary = _join_head_snippets(pragmatic_heads) or "Classify structural and semantic drift"
    clause_summary = _join_head_snippets(clause_heads) or cand_summary

    composite_heads = [
        ClassifierHead(
            head_id="risk_tier",
            candidate_text=f"Assess verification risk tier across top candidates: {cand_summary}",
            category=HeadCategory.PRAGMATIC,
            question_type=QuestionType.SCORE,
            criteria=[
                "0: low risk cosmetic change",
                "1: moderate local refactor risk",
                "2: high semantic or concurrency risk",
                "3: critical invariant violation risk",
            ],
            metadata={
                **shared_meta,
                "clustered_from_head_ids": selected_candidate_ids,
            },
        ),
        ClassifierHead(
            head_id="anti_gaming_veto",
            candidate_text=f"Anti-gaming and locked invariant veto check: {inv_summary}",
            category=HeadCategory.INVARIANT,
            question_type=QuestionType.NOUL,
            metadata={
                **shared_meta,
                "clustered_from_head_ids": [h.head_id for h in invariant_heads],
            },
        ),
        ClassifierHead(
            head_id="drift_class",
            candidate_text=f"Classify maintenance drift category: {prag_summary}",
            category=HeadCategory.PRAGMATIC,
            question_type=QuestionType.CHOICE,
            criteria={
                "cosmetic": "Cosmetic formatting, comments, or docstrings only",
                "local_refactor": "Local refactor preserving behavioral semantics",
                "semantic_change": "Semantic or concurrency control-flow change",
                "invariant_breaking": "Breaks locked safety or liveness invariant",
            },
            metadata={
                **shared_meta,
                "clustered_from_head_ids": [h.head_id for h in pragmatic_heads],
            },
        ),
        ClassifierHead(
            head_id="clause_coverage",
            candidate_text=f"Verify requirement clause coverage: {clause_summary}",
            category=HeadCategory.CANDIDATE,
            question_type=QuestionType.NOUL,
            metadata={
                **shared_meta,
                "clustered_from_head_ids": [h.head_id for h in clause_heads]
                or selected_candidate_ids,
            },
        ),
    ]

    return ClassifierRequest(
        query_text=request.query_text,
        heads=composite_heads,
        cloud_egress_allowed=request.cloud_egress_allowed,
        max_candidates=effective_max,
        timeout_ms=min(request.timeout_ms, 350),
    )


__all__ = [
    "CalibrationMethod",
    "CalibrationProfile",
    "ClassifierDriver",
    "DetailedScores",
    "DriverCapabilities",
    "build_multitype_detailed_scores",
    "cluster_pvq_offline_request",
    "expand_multitype_option_heads",
]
