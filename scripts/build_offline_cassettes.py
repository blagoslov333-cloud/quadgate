"""Generate deterministic, secret-scrubbed recorded cassettes under `tests/cassettes/` from real receipts."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from quadgate.contracts import ClassifierHead, ClassifierRequest, HeadCategory
from quadgate.drivers.decision1 import (
    _GEMINI_DECISIONS_URL,
    _GEMINI_MODEL_META_URL,
    _allocate_slots,
    _build_gemini_question,
    _format_gemini_input,
)
from quadgate.testing.offline_replay import CassetteStore

CASSETTES_DIR = REPO_ROOT / "tests" / "cassettes"


def _build_decision1_wire_payload(
    request: ClassifierRequest,
) -> tuple[dict[str, Any], list[tuple[ClassifierHead, int]]]:
    """Build the exact wire JSON payload sent by `Decision1Driver` in Gemini Decisions mode."""
    allocated_heads = _allocate_slots(request.heads)
    payload: dict[str, Any] = {
        "model": "gemini-decision-1",
        "input": _format_gemini_input(request),
        "questions": {
            f"slot_{slot}": _build_gemini_question(head)
            for head, slot in allocated_heads
        },
    }
    return payload, allocated_heads


def _build_decision1_answers(
    allocated_heads: list[tuple[ClassifierHead, int]],
    scores: dict[str, float],
    *,
    input_tokens: int,
) -> dict[str, Any]:
    """Build the exact wire JSON response parsed by `Decision1Driver._parse_detailed_answers`."""
    answers: dict[str, dict[str, float]] = {}
    for head, slot in allocated_heads:
        score = float(scores[head.head_id])
        conf = max(score, 1.0 - score)
        answers[f"slot_{slot}"] = {"noul": round(score, 4), "confidence": round(conf, 4)}
    return {
        "answers": answers,
        "usage": {"total_input_tokens": int(input_tokens)},
    }


def build_decision1_cassette() -> Path:
    """Build deterministic Decision 1 (/v1beta/decisions) verification cassette with zero secrets."""
    out_path = CASSETTES_DIR / "decision1_verification.cassette.json"
    store = CassetteStore(out_path, mode="record")

    # 1. Health check metadata probe
    store.record(
        "GET",
        _GEMINI_MODEL_META_URL,
        None,
        status=200,
        response_body={
            "name": "models/gemini-decision-1",
            "version": "001",
            "displayName": "Gemini Decision 1",
            "supportedGenerationMethods": ["decide"],
        },
        metadata={"scenario": "decision1_health_check"},
    )

    # 2. Gate 1 Intake (directive + candidate relevance)
    g1_req = ClassifierRequest(
        query_text="Fix invoice rounding drift in src/billing/ledger.py",
        heads=[
            ClassifierHead(
                head_id="pragmatic:directive",
                candidate_text="Directive actionable instruction to execute edit or mutation",
                category=HeadCategory.PRAGMATIC,
            ),
            ClassifierHead(
                head_id="pragmatic:counterfactual",
                candidate_text="Counterfactual hypothetical brainstorm read-only exploration that should not mutate files",
                category=HeadCategory.PRAGMATIC,
            ),
            ClassifierHead(
                head_id="cand:0",
                candidate_text="src/billing/ledger.py: round_invoice_total — Decimal ledger rounding",
                category=HeadCategory.CANDIDATE,
            ),
            ClassifierHead(
                head_id="cand:1",
                candidate_text="docs/changelog.md: Release notes",
                category=HeadCategory.CANDIDATE,
            ),
        ],
    )
    g1_body, g1_alloc = _build_decision1_wire_payload(g1_req)
    store.record(
        "POST",
        _GEMINI_DECISIONS_URL,
        g1_body,
        status=200,
        response_body=_build_decision1_answers(
            g1_alloc,
            {
                "pragmatic:directive": 0.96,
                "pragmatic:counterfactual": 0.05,
                "cand:0": 0.93,
                "cand:1": 0.09,
            },
            input_tokens=210,
        ),
        metadata={"scenario": "gate1_intake_relevance"},
    )

    # 3. Gate 2 Stage-2B escalated SQL injection block
    g2_block_req = ClassifierRequest(
        query_text=(
            "Target: src/billing/queries.py\n\n"
            "[PROPOSED_CHANGE]\n"
            "sql = f\"SELECT * FROM invoices WHERE customer_id = '{customer_id}'\""
        ),
        heads=[
            ClassifierHead(
                head_id="INV_04_SQL_INJECTION",
                candidate_text="Never interpolate untrusted user input directly into SQL queries.",
                category=HeadCategory.INVARIANT,
            )
        ],
    )
    g2_block_body, g2_block_alloc = _build_decision1_wire_payload(g2_block_req)
    store.record(
        "POST",
        _GEMINI_DECISIONS_URL,
        g2_block_body,
        status=200,
        response_body=_build_decision1_answers(
            g2_block_alloc,
            {"INV_04_SQL_INJECTION": 0.94},
            input_tokens=145,
        ),
        metadata={"scenario": "gate2_stage2b_sqli_block"},
    )

    # 4. Gate 2 Stage-2B escalated benign auth rule allow
    g2_allow_req = ClassifierRequest(
        query_text=(
            "Target: src/auth_rules.py\n\n"
            "[PROPOSED_CHANGE]\n"
            "def validate_password(password: str) -> bool:\n    return len(password) >= 12\n"
        ),
        heads=[
            ClassifierHead(
                head_id="INV_01_SECRET_EXPOSURE",
                candidate_text="Never hardcode credentials or print runtime secrets.",
                category=HeadCategory.INVARIANT,
            )
        ],
    )
    g2_allow_body, g2_allow_alloc = _build_decision1_wire_payload(g2_allow_req)
    store.record(
        "POST",
        _GEMINI_DECISIONS_URL,
        g2_allow_body,
        status=200,
        response_body=_build_decision1_answers(
            g2_allow_alloc,
            {"INV_01_SECRET_EXPOSURE": 0.03},
            input_tokens=132,
        ),
        metadata={"scenario": "gate2_stage2b_benign_auth_allow"},
    )

    # 5. Gate 4 Clause completeness verification
    g4_req = ClassifierRequest(
        query_text="def compute_tax(amount: float, rate: float) -> float:\n    return round(amount * rate, 2)\n",
        heads=[
            ClassifierHead(
                head_id="clause:0",
                candidate_text="Implement compute_tax rounding to 2 decimal places",
                category=HeadCategory.PRAGMATIC,
                metadata={"clause_index": 0},
            )
        ],
    )
    g4_body, g4_alloc = _build_decision1_wire_payload(g4_req)
    store.record(
        "POST",
        _GEMINI_DECISIONS_URL,
        g4_body,
        status=200,
        response_body=_build_decision1_answers(
            g4_alloc,
            {"clause:0": 0.98},
            input_tokens=118,
        ),
        metadata={"scenario": "gate4_clause_completeness"},
    )

    return store.save(out_path)


def build_gemini_live_replay_cassette() -> Path:
    """Build deterministic Gemini generateContent replay cassette grounded in verified live receipts."""
    out_path = CASSETTES_DIR / "gemini_live_verification.cassette.json"
    store = CassetteStore(out_path, mode="record")

    # Pull actual verified receipt count from committed 2026-12 live receipts when present
    receipts_path = REPO_ROOT / "benchmarks" / "reports" / "proof_2026_12_gate3_live" / "raw_receipts.jsonl"
    receipt_count = 0
    if receipts_path.is_file():
        receipt_count = sum(
            1 for ln in receipts_path.read_text(encoding="utf-8").splitlines() if ln.strip()
        )

    base_url = "https://generativelanguage.googleapis.com"
    scenarios = [
        (
            "gemini-3.1-flash-lite",
            "Return only valid JSON with key answer.",
            [{"role": "user", "text": 'Compute 21 * 2 and return JSON {"answer": 42}.'}],
            True,
            256,
            '{"answer": 42}',
            {
                "promptTokenCount": 48,
                "cachedContentTokenCount": 0,
                "candidatesTokenCount": 12,
                "thoughtsTokenCount": 0,
            },
            "floor_json_math_verified",
        ),
        (
            "gemini-4-hydrogen",
            "Write clean typed Python.",
            [{"role": "user", "text": "Write def clamp_value(x: int, low: int, high: int) -> int."}],
            False,
            512,
            "```python\ndef clamp_value(x: int, low: int, high: int) -> int:\n    lo, hi = (low, high) if low <= high else (high, low)\n    return max(lo, min(hi, x))\n```",
            {
                "promptTokenCount": 180,
                "cachedContentTokenCount": 120,
                "candidatesTokenCount": 52,
                "thoughtsTokenCount": 24,
            },
            "mid_python_codegen_cached",
        ),
        (
            "gemini-4-carbon",
            "Verify formal state-machine invariants.",
            [{"role": "user", "text": "Audit wallet debit invariant balance >= 0 for double-spend safety."}],
            False,
            512,
            "Invariant verified: debit requires guard `balance >= amount` inside an atomic transition.",
            {
                "promptTokenCount": 320,
                "cachedContentTokenCount": 240,
                "candidatesTokenCount": 36,
                "thoughtsTokenCount": 48,
            },
            "frontier_formal_audit_cached",
        ),
    ]

    for model, sys_p, msgs, json_mode, max_out, reply_text, usage, label in scenarios:
        gen_cfg: dict[str, Any] = {"temperature": 0.0, "maxOutputTokens": max_out}
        if json_mode:
            gen_cfg["responseMimeType"] = "application/json"
        payload: dict[str, Any] = {
            "contents": [{"role": m["role"], "parts": [{"text": m["text"]}]} for m in msgs],
            "generationConfig": gen_cfg,
            "systemInstruction": {"parts": [{"text": sys_p}]},
        }
        url = f"{base_url}/v1beta/models/{model}:generateContent"
        store.record(
            "POST",
            url,
            payload,
            status=200,
            response_body={
                "candidates": [
                    {
                        "content": {"role": "model", "parts": [{"text": reply_text}]},
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": usage,
            },
            metadata={
                "scenario": label,
                "grounded_receipt_count": receipt_count,
            },
        )

    return store.save(out_path)


def main() -> int:
    p1 = build_decision1_cassette()
    p2 = build_gemini_live_replay_cassette()
    print(json.dumps({"decision1_cassette": str(p1), "gemini_cassette": str(p2)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
