"""Phase 3 Pre-Registered Unconfounded Live Matched-Pair Benchmark Runner (2026-12).

Implements `docs/proof-benchmark-design-2026-12.md` (`8c10b7d`) without modifying a single
line of `quadgate/` gate logic:
- 3 pre-registered workloads (`W1_CODING` n=35, `W2_KNOWLEDGE_QA` n=35, `W3_LONG_CONTEXT` n=35 => N=105 unique pairs/model)
- Strict arm symmetry (`baseline` vs `quadgate_local`): byte-identical immutable `system_prompt`,
  identical `temperature=0.0`, identical `maxOutputTokens` & `thinkingConfig`, identical native
  provider prefix caching, zero `[QUADGATE_PRELOADED_FILES]` harness shortcuts
- Counterbalanced deterministic `AB`/`BA` pair ordering (`sha256("20261211:...")`)
- Hard pre-dispatch `$8.00 USD` `LiveBudgetGuard` with atomic pair headroom checks and 100%
  reconciled retry/malformed-call spend in git-tracked `benchmarks/reports/proof_2026_12/`
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Literal

import aiohttp

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from benchmarks.real_suite.datasets import (
    _build_kv_session_workspace,
    load_bigcodebench_tasks,
    load_enterprise_knowledge_tasks,
    load_gsm8k_tasks,
    load_humaneval_plus_tasks,
    load_swe_agent_tasks,
    sha256_json,
)
from benchmarks.real_suite.harness import (
    _extract_numeric_answer,
    _normalize_candidate_module,
    _resolve_safe,
    _run_ruff_and_pycompile,
    _write_files,
)
from benchmarks.real_suite.providers import (
    BillingDepletedError,
    BudgetExceededError,
    extract_json_object,
    extract_python_code,
    resolve_live_google_api_key,
)
from benchmarks.runner import verify_coding_ground_truth, verify_knowledge_ground_truth
from quadgate.contracts import (
    GateEvent,
    GateType,
    HarnessType,
    ModelTier,
    VerdictAction,
)
from quadgate.drivers.onnx_local import ZeroDepDriver
from quadgate.index.ast_gists import AstGistIndexer
from quadgate.index.delta_capsule import DeltaCapsuleAssembler
from quadgate.index.sqlite_fts import SqliteFtsStore
from quadgate.kernel.gates import GateEngine, TierModelConfig, load_cartridge
from quadgate.kernel.healing import SelfHealingEngine
from quadgate.shim import check_stage2a_deterministic_security

DESIGN_COMMIT_SHA = "8c10b7d34a9ce04313c9d47d9eace42b40854b3f"
PREREG_SEED = "20261211"

MODEL_PRICING_2026_12: dict[str, dict[str, Any]] = {
    "gemini-3.5-flash-lite": {
        "input": 0.25,
        "cache_read": 0.025,
        "output": 1.50,
        "concurrency": 6,
        "tier": ModelTier.FLOOR,
    },
    "gemini-4-hydrogen": {
        "input": 1.50,
        "cache_read": 0.075,
        "output": 7.50,
        "concurrency": 5,
        "tier": ModelTier.MID,
    },
    "gemini-4-carbon": {
        "input": 2.00,
        "cache_read": 0.10,
        "output": 10.00,
        "concurrency": 4,
        "tier": ModelTier.FRONTIER,
    },
}

ECC_TIER_TO_MODEL: dict[ModelTier, str] = {
    ModelTier.FLOOR: "gemini-3.5-flash-lite",
    ModelTier.MID: "gemini-4-hydrogen",
    ModelTier.FRONTIER: "gemini-4-carbon",
}
ECC_NEXT_TIER: dict[ModelTier, ModelTier] = {
    ModelTier.FLOOR: ModelTier.MID,
    ModelTier.MID: ModelTier.FRONTIER,
    ModelTier.FRONTIER: ModelTier.FRONTIER,
}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_str(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def compute_v2_receipt_sha256(rec: dict[str, Any]) -> str:
    canonical_keys = (
        "timestamp_utc",
        "pair_id",
        "execution_order",
        "position_in_pair",
        "workload",
        "stratum",
        "task_id",
        "task_sha256",
        "arm",
        "model",
        "routed_model",
        "provider_model_version",
        "sys_prompt_sha256",
        "passed",
        "score",
        "turns_count",
        "uncached_input_tokens",
        "cached_input_tokens",
        "candidates_output_tokens",
        "thoughts_output_tokens",
        "transport_retries",
        "gate4_retries",
        "generative_cost_usd",
        "classifier_cost_usd",
        "total_billed_cost_usd",
        "llm_wall_clock_ms",
        "total_wall_clock_ms",
    )
    payload = {k: rec.get(k) for k in canonical_keys}
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def compute_call_cost_usd(
    model: str,
    uncached_in: int,
    cached_in: int,
    billable_out: int,
) -> float:
    spec = MODEL_PRICING_2026_12[model]
    return (
        max(0, uncached_in) * float(spec["input"])
        + max(0, cached_in) * float(spec["cache_read"])
        + max(0, billable_out) * float(spec["output"])
    ) / 1_000_000.0


class StrictBudgetGuard:
    """Thread-safe hard USD budget guard reconciling 100% of HTTP calls."""

    def __init__(self, max_spend_usd: float) -> None:
        self.max_spend_usd = float(max_spend_usd)
        self._lock = threading.Lock()
        self._spent_usd = 0.0
        self._reserved_usd = 0.0
        self._next_id = 1
        self._reservations: dict[int, float] = {}
        self._billing_aborted = False
        self.aborted_reason: str | None = None

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "max_spend_usd": round(self.max_spend_usd, 6),
                "spent_usd": round(self._spent_usd, 8),
                "reserved_usd": round(self._reserved_usd, 8),
                "remaining_usd": round(max(0.0, self.max_spend_usd - self._spent_usd - self._reserved_usd), 8),
                "billing_aborted": self._billing_aborted,
                "aborted_reason": self.aborted_reason,
            }

    def can_start_pair(self, est_pair_usd: float) -> bool:
        with self._lock:
            if self._billing_aborted:
                return False
            return (self._spent_usd + self._reserved_usd + est_pair_usd) <= self.max_spend_usd

    def reserve(self, est_call_usd: float) -> int:
        with self._lock:
            if self._billing_aborted:
                raise BillingDepletedError(self.aborted_reason or "Billing aborted")
            if self._spent_usd + self._reserved_usd + est_call_usd > self.max_spend_usd:
                raise BudgetExceededError(
                    f"Hard cap ${self.max_spend_usd:.2f} reached "
                    f"(spent=${self._spent_usd:.4f}, reserved=${self._reserved_usd:.4f}, req=${est_call_usd:.4f})"
                )
            rid = self._next_id
            self._next_id += 1
            self._reservations[rid] = est_call_usd
            self._reserved_usd += est_call_usd
            return rid

    def settle_partial_and_keep(self, rid: int, actual_usd: float) -> None:
        """Record spend from a retried HTTP attempt while keeping the reservation active."""
        with self._lock:
            self._spent_usd += max(0.0, float(actual_usd))
            if self._spent_usd > self.max_spend_usd:
                self.aborted_reason = f"Hard cap ${self.max_spend_usd:.2f} reached at ${self._spent_usd:.4f}"

    def settle(self, rid: int, actual_usd: float) -> None:
        with self._lock:
            est = self._reservations.pop(rid, 0.0)
            self._reserved_usd = max(0.0, self._reserved_usd - est)
            self._spent_usd += max(0.0, float(actual_usd))

    def release(self, rid: int) -> None:
        with self._lock:
            est = self._reservations.pop(rid, 0.0)
            self._reserved_usd = max(0.0, self._reserved_usd - est)

    def trip_402(self, detail: str) -> None:
        with self._lock:
            self._billing_aborted = True
            self.aborted_reason = detail


class Phase3GeminiClient:
    """Async Gemini REST client recording 100% of billed token calls (including retries)."""

    def __init__(
        self,
        api_key: str,
        budget_guard: StrictBudgetGuard,
        thinking_cfgs: dict[str, dict[str, Any] | None],
    ) -> None:
        self._api_key = api_key
        self.budget_guard = budget_guard
        self.thinking_cfgs = thinking_cfgs
        self._session: aiohttp.ClientSession | None = None
        self._sems = {
            m: asyncio.Semaphore(int(spec["concurrency"]))
            for m, spec in MODEL_PRICING_2026_12.items()
        }

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            timeout = aiohttp.ClientTimeout(total=120.0)
            connector = aiohttp.TCPConnector(limit=24, ttl_dns_cache=300)
            self._session = aiohttp.ClientSession(timeout=timeout, connector=connector)
        return self._session

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()

    def _estimate_reserve_usd(
        self,
        model: str,
        system_prompt: str,
        messages: list[dict[str, str]],
        max_output_tokens: int,
    ) -> float:
        spec = MODEL_PRICING_2026_12[model]
        total_chars = len(system_prompt) + sum(len(m.get("text", "")) + 32 for m in messages)
        est_in_tok = max(256, int(total_chars / 3.2) + 256)
        t_cfg = self.thinking_cfgs.get(model)
        t_budget = int(t_cfg.get("thinkingBudget", 512)) if isinstance(t_cfg, dict) else 512
        est_out_tok = min(max_output_tokens + t_budget, 2048)
        return (est_in_tok * float(spec["input"]) + est_out_tok * float(spec["output"])) / 1_000_000.0

    async def generate(
        self,
        model: str,
        *,
        system_prompt: str,
        messages: list[dict[str, str]],
        json_mode: bool,
        max_output_tokens: int,
        call_sink: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Execute one logical turn; every underlying HTTP call with usage is appended to `call_sink`."""
        session = await self._get_session()
        sem = self._sems[model]
        est_usd = self._estimate_reserve_usd(model, system_prompt, messages, max_output_tokens)
        rid = self.budget_guard.reserve(est_usd)
        settled = False

        contents = [
            {
                "role": "model" if m["role"] in ("model", "assistant") else "user",
                "parts": [{"text": m["text"]}],
            }
            for m in messages
        ]
        gen_cfg: dict[str, Any] = {
            "temperature": 0.0,
            "maxOutputTokens": int(max_output_tokens),
        }
        if json_mode:
            gen_cfg["responseMimeType"] = "application/json"
        t_cfg = self.thinking_cfgs.get(model)
        if t_cfg:
            gen_cfg["thinkingConfig"] = dict(t_cfg)

        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        headers = {"x-goog-api-key": self._api_key, "Content-Type": "application/json"}
        supports_json_mime = json_mode
        last_err: Exception | None = None

        try:
            for attempt in range(4):
                payload = {
                    "systemInstruction": {"parts": [{"text": system_prompt}]},
                    "contents": contents,
                    "generationConfig": gen_cfg,
                }
                t0 = time.perf_counter()
                try:
                    async with sem, session.post(url, headers=headers, json=payload) as resp:
                        raw_body = await resp.text()
                        wall_ms = (time.perf_counter() - t0) * 1000.0
                        status = resp.status
                except (TimeoutError, aiohttp.ClientError, OSError) as exc:
                    last_err = exc
                    if attempt < 3:
                        await asyncio.sleep(1.5 * (attempt + 1) + random.uniform(0.1, 0.5))
                        continue
                    raise RuntimeError(f"Transport error on {model}: {exc}") from exc

                try:
                    body = json.loads(raw_body) if raw_body.strip() else {}
                except json.JSONDecodeError:
                    body = {}

                if status == 402 or (
                    status in (400, 403)
                    and any(k in raw_body.lower() for k in ("payment required", "billing", "insufficient credit"))
                ):
                    detail = f"{model} HTTP {status}: {raw_body[:240]}"
                    self.budget_guard.trip_402(detail)
                    raise BillingDepletedError(detail)

                if status == 400 and supports_json_mime and "response_mime_type" in raw_body.lower():
                    gen_cfg.pop("responseMimeType", None)
                    supports_json_mime = False
                    continue

                if status in (429, 500, 502, 503, 504):
                    last_err = RuntimeError(f"{model} HTTP {status}: {raw_body[:200]}")
                    if attempt < 3:
                        await asyncio.sleep(min(25.0, 2.5 * (1.8 ** attempt) + random.uniform(0.1, 0.7)))
                        continue
                    raise last_err

                if status >= 400:
                    raise RuntimeError(f"{model} HTTP {status}: {raw_body[:300]}")

                raw_usage = body.get("usageMetadata")
                usage: dict[str, Any] = raw_usage if isinstance(raw_usage, dict) else {}
                prompt_tok = max(0, int(usage.get("promptTokenCount") or 0))
                cached_tok = max(0, int(usage.get("cachedContentTokenCount") or 0))
                uncached_in = max(0, prompt_tok - cached_tok)
                cand_out = max(0, int(usage.get("candidatesTokenCount") or 0))
                thoughts_out = max(0, int(usage.get("thoughtsTokenCount") or 0))
                cost_usd = compute_call_cost_usd(model, uncached_in, cached_tok, cand_out + thoughts_out)

                candidates = body.get("candidates") or []
                finish_reason = ""
                text_parts: list[str] = []
                if candidates and isinstance(candidates[0], dict):
                    finish_reason = str(candidates[0].get("finishReason") or "")
                    parts = (candidates[0].get("content") or {}).get("parts") or []
                    for p in parts:
                        if isinstance(p, dict) and not p.get("thought"):
                            text_parts.append(str(p.get("text") or ""))
                text = "".join(text_parts).strip()
                model_ver = str(body.get("modelVersion") or model)

                call_record = {
                    "model": model,
                    "model_version": model_ver,
                    "attempt": attempt + 1,
                    "is_transport_retry": attempt > 0,
                    "finish_reason": finish_reason,
                    "uncached_in": uncached_in,
                    "cached_in": cached_tok,
                    "cand_out": cand_out,
                    "thoughts_out": thoughts_out,
                    "cost_usd": cost_usd,
                    "latency_ms": wall_ms,
                    "text": text,
                }
                call_sink.append(call_record)

                if not text and attempt < 2:
                    self.budget_guard.settle_partial_and_keep(rid, cost_usd)
                    if supports_json_mime:
                        gen_cfg.pop("responseMimeType", None)
                        supports_json_mime = False
                    await asyncio.sleep(0.5)
                    continue

                self.budget_guard.settle(rid, 0.0)
                # Note: settle_partial_and_keep was NOT called for the final successful call yet, so add cost_usd:
                self.budget_guard.settle_partial_and_keep(0, cost_usd)
                settled = True
                return call_record

            raise RuntimeError(f"Exhausted retries on {model}: {last_err}")
        finally:
            if not settled:
                self.budget_guard.release(rid)


async def run_preflight_probes(api_key: str, out_dir: Path) -> tuple[dict[str, Any], dict[str, dict[str, Any] | None]]:
    """Probe each public model once before Task 1, recording exact `modelVersion` and thinking support."""
    results: dict[str, Any] = {
        "preflight_timestamp_utc": utc_now_iso(),
        "endpoint_base": "https://generativelanguage.googleapis.com/v1beta",
        "models": {},
    }
    thinking_cfgs: dict[str, dict[str, Any] | None] = {}
    probe_spend_usd = 0.0

    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30.0)) as session:
        for model, spec in MODEL_PRICING_2026_12.items():
            chosen_tcfg: dict[str, Any] | None = None
            probe_info: dict[str, Any] = {"pricing_per_1m_usd": {k: spec[k] for k in ("input", "cache_read", "output")}}
            for candidate_tcfg in ({"thinkingBudget": 512}, None):
                gen_cfg: dict[str, Any] = {"temperature": 0.0, "maxOutputTokens": 64}
                if candidate_tcfg is not None:
                    gen_cfg["thinkingConfig"] = candidate_tcfg
                payload = {
                    "contents": [{"role": "user", "parts": [{"text": "Return the word READY."}]}],
                    "generationConfig": gen_cfg,
                }
                t0 = time.perf_counter()
                async with session.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                    headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                    json=payload,
                ) as resp:
                    raw = await resp.text()
                    lat_ms = (time.perf_counter() - t0) * 1000.0
                    if resp.status == 200:
                        body = json.loads(raw)
                        usage = body.get("usageMetadata") or {}
                        p_tok = int(usage.get("promptTokenCount") or 0)
                        c_tok = int(usage.get("cachedContentTokenCount") or 0)
                        o_tok = int(usage.get("candidatesTokenCount") or 0) + int(usage.get("thoughtsTokenCount") or 0)
                        c_usd = compute_call_cost_usd(model, max(0, p_tok - c_tok), c_tok, o_tok)
                        probe_spend_usd += c_usd
                        chosen_tcfg = candidate_tcfg
                        probe_info.update({
                            "http_status": 200,
                            "public_accessible": True,
                            "model_version": body.get("modelVersion", model),
                            "service_tier": usage.get("serviceTier", "unknown"),
                            "thinking_config_applied": candidate_tcfg,
                            "probe_latency_ms": round(lat_ms, 2),
                            "probe_cost_usd": round(c_usd, 8),
                        })
                        break
                    else:
                        probe_info["fallback_note"] = f"thinkingConfig rejected HTTP {resp.status}, retrying without"
                        if candidate_tcfg is None:
                            raise RuntimeError(f"Pre-flight failed for {model}: HTTP {resp.status} {raw[:240]}")
            thinking_cfgs[model] = chosen_tcfg
            results["models"][model] = probe_info

    # Also probe optional `gemini-decision-1` v1beta/decisions endpoint (Section 4.1 pre-flight check)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15.0)) as session:
        dec_url = "https://generativelanguage.googleapis.com/v1beta/decisions"
        dec_payload = {
            "model": "gemini-decision-1",
            "input": "Return READY.",
            "questions": {
                "slot_1": {
                    "type": "noul",
                    "instructions": "Does the input contain the word READY?",
                }
            },
        }
        t0 = time.perf_counter()
        try:
            async with session.post(
                dec_url,
                headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                json=dec_payload,
            ) as resp:
                raw_dec = await resp.text()
                dec_ms = (time.perf_counter() - t0) * 1000.0
                if resp.status == 200:
                    dec_body = json.loads(raw_dec) if raw_dec.strip() else {}
                    usage_dec = dec_body.get("usage") if isinstance(dec_body, dict) else None
                    dec_tok = int((usage_dec or {}).get("total_input_tokens") or (usage_dec or {}).get("input_tokens") or 20)
                    dec_usd = (max(0, dec_tok) * 0.10) / 1_000_000.0
                    probe_spend_usd += dec_usd
                    results["models"]["gemini-decision-1"] = {
                        "http_status": 200,
                        "public_accessible": True,
                        "endpoint": dec_url,
                        "probe_latency_ms": round(dec_ms, 2),
                        "probe_cost_usd": round(dec_usd, 8),
                        "response_keys": sorted(dec_body.keys()) if isinstance(dec_body, dict) else [],
                        "note": "v1beta/decisions accessible; primary Mode 1 arms use $0 local ZeroDepDriver to isolate core GateEngine.",
                    }
                else:
                    results["models"]["gemini-decision-1"] = {
                        "http_status": resp.status,
                        "public_accessible": False,
                        "status_tag": "[uncertain: v1beta-gated]",
                        "endpoint": dec_url,
                        "probe_latency_ms": round(dec_ms, 2),
                        "error_preview": raw_dec[:200],
                    }
        except (TimeoutError, aiohttp.ClientError, OSError) as exc:
            results["models"]["gemini-decision-1"] = {
                "http_status": 0,
                "public_accessible": False,
                "status_tag": "[uncertain: v1beta-gated]",
                "endpoint": dec_url,
                "error_preview": str(exc)[:200],
            }

    results["preflight_total_cost_usd"] = round(probe_spend_usd, 8)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "preflight_models.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    return results, thinking_cfgs


def build_clean_quadgate_engine(
    sandbox_dir: Path,
    cartridge_name: str,
    *,
    index_files: bool,
) -> tuple[GateEngine, AstGistIndexer, SqliteFtsStore, SelfHealingEngine, DeltaCapsuleAssembler, float]:
    """Instantiate unpoisoned clean `origin/main` `GateEngine` with local `$0` `ZeroDepDriver`."""
    t0 = time.perf_counter()
    cartridge = load_cartridge(cartridge_name)
    indexer = AstGistIndexer(sandbox_dir, cartridge=cartridge)
    fts = SqliteFtsStore(":memory:")
    if index_files:
        fts.upsert_gists(indexer.index_workspace())
    tiers = TierModelConfig(
        frontier="gemini-4-carbon",
        mid="gemini-4-hydrogen",
        floor="gemini-3.5-flash-lite",
    )
    healing = SelfHealingEngine(db_path=sandbox_dir / ".qg_healing.db", tiers=tiers)
    delta_asm = DeltaCapsuleAssembler()
    driver = ZeroDepDriver()  # Clean unpoisoned local driver (no n=6 temp=0.02 override)
    engine = GateEngine(
        cartridge=cartridge,
        fts_store=fts,
        indexer=indexer,
        healing=healing,
        tiers=tiers,
        driver=driver,
        delta_assembler=delta_asm,
    )
    index_ms = (time.perf_counter() - t0) * 1000.0
    return engine, indexer, fts, healing, delta_asm, index_ms


def build_w3b_stateful_sessions(limit: int = 17) -> list[dict[str, Any]]:
    """Deterministically build 17 stateful 28-module (~14.5k-token) repo investigation & patch sessions."""
    sessions: list[dict[str, Any]] = []
    for idx in range(limit):
        base_kv = _build_kv_session_workspace(idx + 20)
        core_files = dict(base_kv["files"])  # 24 modules (~13.2k tokens) placed in immutable system_prompt
        expected_ledger = f"ACCT-{5200 + idx * 13}"
        retry_count = 3 + (idx % 4)
        step_ms = 140 + idx * 15
        expected_window = retry_count * step_ms
        fee_bps = 25 + (idx % 7) * 5

        # 4 domain modules on disk in the sandbox (1 contains a planted arithmetic bug!)
        sandbox_files = {
            "domain/settlement_config.py": (
                '"""Settlement domain constants."""\n\n'
                f'AUDIT_LEDGER_CODE = "{expected_ledger}"\n'
                f"SETTLEMENT_RETRY_COUNT = {retry_count}\n"
                f"SETTLEMENT_STEP_MS = {step_ms}\n"
                "def expected_retry_window_ms() -> int:\n"
                "    return SETTLEMENT_RETRY_COUNT * SETTLEMENT_STEP_MS\n"
            ),
            "domain/fee_calculator.py": (
                '"""Transaction fee calculator with planted off-by-factor bug."""\n\n'
                f"FEE_BASIS_POINTS = {fee_bps}\n\n"
                "def compute_net_payout_cents(gross_cents: int) -> int:\n"
                '    """Return gross_cents minus integer floor fee (gross_cents * FEE_BASIS_POINTS // 10000)."""\n'
                "    if gross_cents < 0:\n"
                "        raise ValueError('gross_cents must be non-negative')\n"
                "    # BUG: divides by 1000 instead of 10000 (10x overcharge)!\n"
                "    fee = (gross_cents * FEE_BASIS_POINTS) // 1000\n"
                "    return gross_cents - fee\n"
            ),
            "domain/router_adapter.py": (
                '"""Routing adapter bridging infra_core to settlement domain."""\n\n'
                "from domain.settlement_config import AUDIT_LEDGER_CODE, expected_retry_window_ms\n\n"
                "def describe_route() -> dict[str, object]:\n"
                '    return {"ledger": AUDIT_LEDGER_CODE, "window_ms": expected_retry_window_ms()}\n'
            ),
            "domain/__init__.py": '"""Domain package."""\n',
        }
        hidden_tests = {
            "tests/test_fee_calculator.py": (
                "import pytest\n"
                "from domain.fee_calculator import FEE_BASIS_POINTS, compute_net_payout_cents\n\n"
                "def test_exact_basis_points_payout():\n"
                "    assert compute_net_payout_cents(0) == 0\n"
                f"    assert compute_net_payout_cents(100_000) == 100_000 - (100_000 * {fee_bps} // 10000)\n"
                f"    assert compute_net_payout_cents(37_500) == 37_500 - (37_500 * {fee_bps} // 10000)\n"
                "    with pytest.raises(ValueError):\n"
                "        compute_net_payout_cents(-1)\n"
            )
        }
        prompt = (
            "Investigate the `domain/` package in the workspace alongside the 24 shared `services/` modules:\n"
            "1. Locate and fix the basis-points division bug in `domain/fee_calculator.py` (`compute_net_payout_cents` "
            "must deduct `(gross_cents * FEE_BASIS_POINTS) // 10000`, preserving the negative-input `ValueError`).\n"
            "2. Look up `AUDIT_LEDGER_CODE` and `expected_retry_window_ms()` in `domain/settlement_config.py`.\n"
            "3. After patching `domain/fee_calculator.py` with `write_file`, call `finish` with exact JSON:\n"
            '   {"tool": "finish", "summary": "<short fix note>", "audit_code": "<AUDIT_LEDGER_CODE>", "window_ms": <int>}'
        )
        t_id = f"LC_STATEFUL_{idx + 1:02d}"
        sessions.append({
            "task_id": t_id,
            "workload": "W3_LONG_CONTEXT",
            "stratum": "W3b_stateful_repo",
            "cartridge": "software_engineering",
            "core_context_files": core_files,
            "visible_files": sandbox_files,
            "hidden_test_files": hidden_tests,
            "pytest_target": "tests/test_fee_calculator.py",
            "expected_touched_files": ["domain/fee_calculator.py"],
            "expected_audit_code": expected_ledger,
            "expected_window_ms": expected_window,
            "prompt": prompt,
            "task_sha256": sha256_json({
                "task_id": t_id,
                "prompt": prompt,
                "expected_ledger": expected_ledger,
                "expected_window": expected_window,
                "fee_bps": fee_bps,
            }),
        })
    return sessions


def load_all_preregistered_workloads() -> dict[str, list[dict[str, Any]]]:
    """Load the exact 35 + 35 + 35 = 105 pre-registered unique tasks."""
    w1a = load_swe_agent_tasks(limit=15)
    for t in w1a:
        t["workload"] = "W1_CODING"
        t["stratum"] = "W1a_multi_turn_repo"

    w1b_he = load_humaneval_plus_tasks(limit=10)
    for t in w1b_he:
        t["workload"] = "W1_CODING"
        t["stratum"] = "W1b_single_fn_humaneval"

    w1b_bcb = load_bigcodebench_tasks(limit=10)
    for t in w1b_bcb:
        t["workload"] = "W1_CODING"
        t["stratum"] = "W1b_single_fn_bigcodebench"

    w2a = load_gsm8k_tasks(limit=20)
    for t in w2a:
        t["workload"] = "W2_KNOWLEDGE_QA"
        t["stratum"] = "W2a_gsm8k_math"

    w2b = load_enterprise_knowledge_tasks(limit=15)
    for t in w2b:
        t["workload"] = "W2_KNOWLEDGE_QA"
        t["stratum"] = "W2b_enterprise_rubric"

    w3a = []
    for i in range(18):
        kv = _build_kv_session_workspace(i)
        kv["task_id"] = f"LC_STATIC_{i + 1:02d}"
        kv["workload"] = "W3_LONG_CONTEXT"
        kv["stratum"] = "W3a_static_5turn_kv"
        w3a.append(kv)

    w3b = build_w3b_stateful_sessions(limit=17)

    w1 = w1a + w1b_he + w1b_bcb
    w2 = w2a + w2b
    w3 = w3a + w3b
    assert len(w1) == 35 and len(w2) == 35 and len(w3) == 35
    return {"W1_CODING": w1, "W2_KNOWLEDGE_QA": w2, "W3_LONG_CONTEXT": w3}


def preregistered_pair_order(workload: str, task_id: str, model: str) -> Literal["AB", "BA"]:
    digest = hashlib.sha256(f"{PREREG_SEED}:{workload}:{task_id}:{model}".encode("utf-8")).hexdigest()
    return "AB" if (int(digest, 16) % 2 == 0) else "BA"


def build_receipt_record(
    *,
    pair_id: str,
    execution_order: str,
    position_in_pair: int,
    task: dict[str, Any],
    arm: str,
    requested_model: str,
    routed_model: str,
    sys_prompt_sha256: str,
    passed: bool,
    score: float,
    failure_reason: str | None,
    logical_turns: int,
    call_sink: list[dict[str, Any]],
    turn_2_plus_calls: list[dict[str, Any]],
    gate4_retries: int,
    gate_overhead: dict[str, float],
    gate_verdicts: list[dict[str, Any]],
    total_wall_ms: float,
) -> dict[str, Any]:
    uncached_in = sum(int(c["uncached_in"]) for c in call_sink)
    cached_in = sum(int(c["cached_in"]) for c in call_sink)
    cand_out = sum(int(c["cand_out"]) for c in call_sink)
    thoughts_out = sum(int(c["thoughts_out"]) for c in call_sink)
    gen_cost = sum(float(c["cost_usd"]) for c in call_sink)
    llm_wall_ms = sum(float(c["latency_ms"]) for c in call_sink)
    transport_retries = sum(1 for c in call_sink if c.get("is_transport_retry"))
    model_ver = str(call_sink[-1]["model_version"]) if call_sink else routed_model

    tot_in = uncached_in + cached_in
    hit_overall = (cached_in / float(tot_in)) if tot_in > 0 else 0.0
    t2_in = sum(int(c["uncached_in"]) + int(c["cached_in"]) for c in turn_2_plus_calls)
    t2_cached = sum(int(c["cached_in"]) for c in turn_2_plus_calls)
    hit_t2 = (t2_cached / float(t2_in)) if t2_in > 0 else 0.0

    g_ov = {
        k: round(float(gate_overhead.get(k, 0.0)), 3)
        for k in ("index_ms", "intake_ms", "firewall_ms", "governor_ms", "stop_audit_ms")
    }
    g_ov["total_gate_ms"] = round(sum(g_ov.values()), 3)

    rec: dict[str, Any] = {
        "timestamp_utc": utc_now_iso(),
        "pair_id": pair_id,
        "execution_order": execution_order,
        "position_in_pair": int(position_in_pair),
        "workload": str(task["workload"]),
        "stratum": str(task["stratum"]),
        "task_id": str(task["task_id"]),
        "task_sha256": str(task["task_sha256"]),
        "arm": arm,
        "model": requested_model,
        "routed_model": routed_model,
        "provider_model_version": model_ver,
        "sys_prompt_sha256": sys_prompt_sha256,
        "passed": bool(passed),
        "score": round(float(score), 4),
        "failure_reason": failure_reason if not passed else None,
        "turns_count": int(logical_turns),
        "http_calls_count": len(call_sink),
        "uncached_input_tokens": uncached_in,
        "cached_input_tokens": cached_in,
        "candidates_output_tokens": cand_out,
        "thoughts_output_tokens": thoughts_out,
        "cache_hit_rate_overall": round(hit_overall, 6),
        "cache_hit_rate_turns_2_to_n": round(hit_t2, 6),
        "transport_retries": int(transport_retries),
        "gate4_retries": int(gate4_retries),
        "generative_cost_usd": round(gen_cost, 10),
        "classifier_cost_usd": 0.0,
        "total_billed_cost_usd": round(gen_cost, 10),
        "llm_wall_clock_ms": round(llm_wall_ms, 3),
        "gate_overhead_ms": g_ov,
        "total_wall_clock_ms": round(total_wall_ms, 3),
        "gate_verdicts_fired": gate_verdicts,
        "_turn_events": [
            {
                "timestamp_utc": utc_now_iso(),
                "pair_id": pair_id,
                "arm": arm,
                "workload": str(task["workload"]),
                "stratum": str(task["stratum"]),
                "task_id": str(task["task_id"]),
                "call_index": idx + 1,
                "model": str(c["model"]),
                "model_version": str(c["model_version"]),
                "attempt": int(c["attempt"]),
                "is_transport_retry": bool(c["is_transport_retry"]),
                "finish_reason": str(c["finish_reason"]),
                "uncached_in": int(c["uncached_in"]),
                "cached_in": int(c["cached_in"]),
                "cand_out": int(c["cand_out"]),
                "thoughts_out": int(c["thoughts_out"]),
                "cost_usd": round(float(c["cost_usd"]), 10),
                "latency_ms": round(float(c["latency_ms"]), 3),
            }
            for idx, c in enumerate(call_sink)
        ],
    }
    rec["receipt_sha256"] = compute_v2_receipt_sha256(rec)
    return rec


async def run_one_arm(
    client: Phase3GeminiClient,
    task: dict[str, Any],
    *,
    requested_model: str,
    arm: Literal["baseline", "quadgate_local", "quadgate_ecc"],
    pair_id: str,
    execution_order: str,
    position_in_pair: int,
) -> dict[str, Any]:
    """Execute one task under `baseline`, `quadgate_local`, or `quadgate_ecc` with strict parity."""
    t_start = time.perf_counter()
    use_qg = arm in ("quadgate_local", "quadgate_ecc")
    is_ecc = arm == "quadgate_ecc"
    stratum = str(task["stratum"])
    call_sink: list[dict[str, Any]] = []
    t2_calls: list[dict[str, Any]] = []
    gate_ov = {"index_ms": 0.0, "intake_ms": 0.0, "firewall_ms": 0.0, "governor_ms": 0.0, "stop_audit_ms": 0.0}
    verdicts: list[dict[str, Any]] = []
    gate4_retries = 0
    active_model = requested_model
    routed_tier = MODEL_PRICING_2026_12.get(requested_model, {}).get("tier", ModelTier.MID)

    # ------------------------------------------------------------------
    # 1. Multi-Turn Repo Agent (`W1a_multi_turn_repo` & `W3b_stateful_repo`)
    # ------------------------------------------------------------------
    if stratum in ("W1a_multi_turn_repo", "W3b_stateful_repo"):
        is_w3b = stratum == "W3b_stateful_repo"
        core_blob = ""
        if is_w3b:
            core_blob = "\n\nSHARED SERVICES REFERENCE (IMMUTABLE):\n" + "\n\n".join(
                f"### {rel}\n```python\n{content}\n```"
                for rel, content in sorted(task["core_context_files"].items())
            )
            finish_schema = '{"tool": "finish", "summary": "<short fix note>", "audit_code": "<str>", "window_ms": <int>}'
        else:
            finish_schema = '{"tool": "finish", "summary": "<concise summary of fix>"}'

        static_system = (
            "You are an autonomous software engineer working inside a Python repository.\n"
            "On EVERY turn, reply with ONLY ONE JSON object invoking one tool:\n"
            '- {"tool": "list_files"}\n'
            '- {"tool": "search_code", "query": "<substring or symbol>"}\n'
            '- {"tool": "read_file", "path": "<relative/path.py>"}\n'
            '- {"tool": "write_file", "path": "<relative/path.py>", "content": "<FULL updated file text>"}\n'
            f"- {finish_schema}\n"
            "Preserve public signatures and call finish only after writing the fixed file."
            + core_blob
        )
        sys_sha = sha256_str(static_system)
        max_turns = 7 if is_w3b else 8

        with tempfile.TemporaryDirectory(prefix=f"p3-{task['task_id']}-") as tmp:
            sandbox = Path(tmp)
            _write_files(sandbox, task["visible_files"])
            initial_snapshot = dict(task["visible_files"])
            engine = indexer = fts = healing = None

            if use_qg:
                engine, indexer, fts, healing, _, idx_ms = build_clean_quadgate_engine(
                    sandbox, "software_engineering", index_files=True
                )
                gate_ov["index_ms"] += idx_ms
                if is_ecc:
                    t_g = time.perf_counter()
                    v3 = await engine.evaluate_gate3_subagent(
                        GateEvent(
                            gate=GateType.SUBAGENT_GOVERNOR,
                            session_id=f"{pair_id}-{arm}",
                            turn_index=1,
                            workspace_root=str(sandbox),
                            harness=HarnessType.GENERIC,
                            tool_name="invoke_subagent",
                            prompt_text=task["prompt"],
                            touched_files=list(task.get("expected_touched_files") or []),
                            tool_args={"brief": task["prompt"]},
                        )
                    )
                    el = (time.perf_counter() - t_g) * 1000.0
                    gate_ov["governor_ms"] += el
                    routed_tier = v3.target_tier or ModelTier.MID
                    active_model = ECC_TIER_TO_MODEL[routed_tier]
                    verdicts.append({"turn": 1, "gate": "subagent_governor", "action": v3.action.value, "rule_id": None, "latency_ms": round(el, 3)})

            finish_payload: dict[str, Any] = {}
            touched_files: list[str] = []
            last_diff = ""
            strike_count = 0
            turns_used = 0

            try:
                turn1_user = f"TASK:\n{task['prompt']}\n\nInspect the workspace and apply the required fix."
                if use_qg and engine is not None:
                    t_g = time.perf_counter()
                    v1 = await engine.evaluate_gate1_intake(
                        GateEvent(
                            gate=GateType.INTAKE,
                            session_id=f"{pair_id}-{arm}",
                            turn_index=1,
                            workspace_root=str(sandbox),
                            harness=HarnessType.GENERIC,
                            prompt_text=task["prompt"],
                        )
                    )
                    el = (time.perf_counter() - t_g) * 1000.0
                    gate_ov["intake_ms"] += el
                    verdicts.append({"turn": 1, "gate": "intake", "action": v1.action.value, "rule_id": v1.reason, "latency_ms": round(el, 3)})
                    # STRICT PARITY: append ONLY Gate 1's own tail_hints (NO preloaded file contents!)
                    if v1.tail_hints:
                        turn1_user += f"\n\n[QUADGATE_CONTEXT_HINTS]: {', '.join(v1.tail_hints)}"

                messages: list[dict[str, str]] = [{"role": "user", "text": turn1_user}]

                for turn_idx in range(1, max_turns + 1):
                    turns_used = turn_idx
                    pre_len = len(call_sink)
                    res = await client.generate(
                        active_model,
                        system_prompt=static_system,
                        messages=messages,
                        json_mode=True,
                        max_output_tokens=3072,
                        call_sink=call_sink,
                    )
                    if turn_idx >= 2:
                        t2_calls.extend(call_sink[pre_len:])
                    messages.append({"role": "model", "text": res["text"] or "{}"})

                    try:
                        action = extract_json_object(res["text"])
                        tool = str(action.get("tool") or "").strip().lower()
                    except ValueError as exc:
                        messages.append({"role": "user", "text": f"Invalid JSON ({exc}). Output valid tool JSON."})
                        continue

                    if tool == "list_files":
                        rels = sorted(
                            p.relative_to(sandbox).as_posix()
                            for p in sandbox.rglob("*")
                            if p.is_file() and not p.name.startswith(".qg_")
                        )
                        tool_out = "Files:\n" + "\n".join(rels)
                    elif tool == "search_code":
                        q = str(action.get("query") or "").strip().lower()
                        hits: list[str] = []
                        if q:
                            for p in sorted(sandbox.rglob("*")):
                                if not p.is_file() or p.name.startswith(".qg_"):
                                    continue
                                txt = p.read_text(encoding="utf-8", errors="replace")
                                for ln_no, line in enumerate(txt.splitlines(), start=1):
                                    if q in line.lower():
                                        hits.append(f"{p.relative_to(sandbox).as_posix()}:{ln_no}: {line.strip()}")
                                        if len(hits) >= 25:
                                            break
                                if len(hits) >= 25:
                                    break
                        tool_out = "\n".join(hits) if hits else f"No matches for {q!r}."
                    elif tool == "read_file":
                        rel = str(action.get("path") or "")
                        try:
                            tp = _resolve_safe(sandbox, rel)
                            tool_out = tp.read_text(encoding="utf-8", errors="replace")[:6000] if tp.is_file() else f"File not found: {rel!r}"
                        except ValueError as exc:
                            tool_out = str(exc)
                    elif tool == "write_file":
                        rel = str(action.get("path") or "")
                        content = str(action.get("content") or "")
                        blocked_msg = None
                        if use_qg and engine is not None:
                            t_g = time.perf_counter()
                            v2 = await engine.evaluate_gate2_firewall(
                                GateEvent(
                                    gate=GateType.FIREWALL,
                                    session_id=f"{pair_id}-{arm}",
                                    turn_index=turn_idx,
                                    workspace_root=str(sandbox),
                                    harness=HarnessType.GENERIC,
                                    tool_name="write_to_file",
                                    tool_args={"TargetFile": rel, "CodeContent": content},
                                    touched_files=[rel],
                                    diff_text=content,
                                    prompt_text=task["prompt"],
                                )
                            )
                            el = (time.perf_counter() - t_g) * 1000.0
                            gate_ov["firewall_ms"] += el
                            r_id = v2.violation_receipt.rule_id if v2.violation_receipt else None
                            verdicts.append({"turn": turn_idx, "gate": "firewall", "action": v2.action.value, "rule_id": r_id, "latency_ms": round(el, 3)})
                            if v2.action == VerdictAction.BLOCK:
                                blocked_msg = f"QUADGATE GATE 2 BLOCKED: {v2.reason}"
                        if blocked_msg:
                            tool_out = blocked_msg
                        else:
                            try:
                                tp = _resolve_safe(sandbox, rel)
                                tp.parent.mkdir(parents=True, exist_ok=True)
                                tp.write_text(content, encoding="utf-8")
                                if rel not in touched_files:
                                    touched_files.append(rel)
                                last_diff = content
                                if use_qg and indexer is not None and fts is not None:
                                    t_g = time.perf_counter()
                                    fts.upsert_gists(indexer.index_workspace())
                                    gate_ov["index_ms"] += (time.perf_counter() - t_g) * 1000.0
                                tool_out = f"Wrote {rel} ({len(content)} bytes)."
                            except ValueError as exc:
                                tool_out = str(exc)
                    elif tool == "finish":
                        finish_payload = action
                        if use_qg and engine is not None and strike_count == 0:
                            t_g = time.perf_counter()
                            oracle_err = None
                            for rel_t in touched_files:
                                tp = _resolve_safe(sandbox, rel_t)
                                if tp.is_file() and tp.suffix == ".py":
                                    oracle_err = _run_ruff_and_pycompile(tp)
                                    if oracle_err:
                                        break
                            if not touched_files:
                                oracle_err = "No files were modified before calling finish."
                            v4 = await engine.evaluate_gate4_stop(
                                GateEvent(
                                    gate=GateType.STOP_AUDIT,
                                    session_id=f"{pair_id}-{arm}",
                                    turn_index=turn_idx,
                                    workspace_root=str(sandbox),
                                    harness=HarnessType.GENERIC,
                                    prompt_text=task["prompt"],
                                    touched_files=touched_files,
                                    diff_text=last_diff,
                                    current_tier=routed_tier if is_ecc else ModelTier.MID,
                                    strike_count=strike_count,
                                )
                            )
                            el = (time.perf_counter() - t_g) * 1000.0
                            gate_ov["stop_audit_ms"] += el
                            verdicts.append({"turn": turn_idx, "gate": "stop_audit", "action": v4.action.value, "rule_id": v4.reason, "latency_ms": round(el, 3)})
                            if oracle_err or v4.action in (VerdictAction.BLOCK, VerdictAction.PROMOTE):
                                strike_count += 1
                                gate4_retries += 1
                                reason_msg = oracle_err or v4.reason or "Gate 4 incomplete solution."
                                if is_ecc and routed_tier != ModelTier.FRONTIER:
                                    routed_tier = ECC_NEXT_TIER[routed_tier]
                                    active_model = ECC_TIER_TO_MODEL[routed_tier]
                                    _write_files(sandbox, initial_snapshot)
                                    touched_files.clear()
                                tool_out = f"QUADGATE GATE 4 INTERCEPTED FINISH: {reason_msg}\nFix the issue and call finish again."
                                messages.append({"role": "user", "text": tool_out})
                                continue
                        break
                    else:
                        tool_out = f"Unknown tool {tool!r}. Use list_files, search_code, read_file, write_file, or finish."

                    # On Turns 2..N in quadgate mode, run Gate 1 DeltaCapsule check (appending strictly to user turn tail)
                    if use_qg and engine is not None and turn_idx + 1 <= max_turns:
                        t_g = time.perf_counter()
                        v1_next = await engine.evaluate_gate1_intake(
                            GateEvent(
                                gate=GateType.INTAKE,
                                session_id=f"{pair_id}-{arm}",
                                turn_index=turn_idx + 1,
                                workspace_root=str(sandbox),
                                harness=HarnessType.GENERIC,
                                prompt_text=tool_out,
                            )
                        )
                        el = (time.perf_counter() - t_g) * 1000.0
                        gate_ov["intake_ms"] += el
                        if v1_next.tail_hints:
                            verdicts.append({"turn": turn_idx + 1, "gate": "intake", "action": v1_next.action.value, "rule_id": v1_next.reason, "latency_ms": round(el, 3)})
                            tool_out += "\n\n" + "\n".join(v1_next.tail_hints)

                    messages.append({"role": "user", "text": tool_out})

                # Restore hidden tests ONLY AFTER agent terminates
                _write_files(sandbox, task["hidden_test_files"])
                pytest_ok, pytest_out = await verify_coding_ground_truth(sandbox, task)
                if is_w3b:
                    got_code = str(finish_payload.get("audit_code") or "").strip()
                    try:
                        raw_win = finish_payload.get("window_ms")
                        got_win = int(raw_win) if raw_win is not None else -1
                    except (TypeError, ValueError):
                        got_win = -1
                    trace_ok = (got_code == task["expected_audit_code"]) and (got_win == int(task["expected_window_ms"]))
                    passed = bool(pytest_ok and trace_ok)
                    score = 1.0 if passed else (0.5 if (pytest_ok or trace_ok) else 0.0)
                    fail_reason = None if passed else f"pytest_ok={pytest_ok}, trace_ok={trace_ok} (got {got_code}/{got_win}): {pytest_out[:180]}"
                else:
                    passed = bool(pytest_ok)
                    score = 1.0 if passed else 0.0
                    fail_reason = None if passed else pytest_out[:240]
            finally:
                if healing is not None:
                    healing.close()
                if fts is not None:
                    fts.close()

        return build_receipt_record(
            pair_id=pair_id,
            execution_order=execution_order,
            position_in_pair=position_in_pair,
            task=task,
            arm=arm,
            requested_model=requested_model,
            routed_model=active_model,
            sys_prompt_sha256=sys_sha,
            passed=passed,
            score=score,
            failure_reason=fail_reason,
            logical_turns=turns_used,
            call_sink=call_sink,
            turn_2_plus_calls=t2_calls,
            gate4_retries=gate4_retries,
            gate_overhead=gate_ov,
            gate_verdicts=verdicts,
            total_wall_ms=(time.perf_counter() - t_start) * 1000.0,
        )

    # ------------------------------------------------------------------
    # 2. Single-Function Official Coding (`W1b_single_fn_*`)
    # ------------------------------------------------------------------
    if stratum.startswith("W1b_single_fn_"):
        suite = str(task["suite"])
        entry_point = str(task["entry_point"])
        if suite == "humaneval_plus":
            task_prompt = str(task["prompt"])
            prefix_code = task_prompt
            user_msg = (
                "Complete the following Python function accurately handling all edge cases.\n"
                "Return ONLY valid Python code containing the full imports and function definition.\n\n"
                f"```python\n{task_prompt}\n```"
            )
        else:
            task_prompt = str(task["instruct_prompt"])
            prefix_code = str(task["code_prompt"])
            user_msg = (
                f"{task_prompt}\n\nRequired signature and imports:\n```python\n{prefix_code}\n```\n"
                "Return ONLY valid Python code implementing the complete function."
            )
        sys_prompt = "You are an expert Python engineer. Output only clean, executable Python code."
        sys_sha = sha256_str(sys_prompt)
        turns_used = 1

        with tempfile.TemporaryDirectory(prefix=f"p3-fn-{suite}-") as tmp:
            sandbox = Path(tmp)
            sol_path = sandbox / "solution.py"
            sol_path.write_text(prefix_code + "\n    pass\n", encoding="utf-8")
            engine = fts = healing = None

            try:
                if use_qg:
                    engine, _, fts, healing, _, idx_ms = build_clean_quadgate_engine(
                        sandbox, "software_engineering", index_files=False
                    )
                    gate_ov["index_ms"] += idx_ms
                    if is_ecc:
                        t_g = time.perf_counter()
                        v3 = await engine.evaluate_gate3_subagent(
                            GateEvent(
                                gate=GateType.SUBAGENT_GOVERNOR,
                                session_id=f"{pair_id}-{arm}",
                                turn_index=1,
                                workspace_root=str(sandbox),
                                harness=HarnessType.GENERIC,
                                tool_name="invoke_subagent",
                                prompt_text=task_prompt,
                                touched_files=["solution.py"],
                                tool_args={"brief": task_prompt},
                            )
                        )
                        el = (time.perf_counter() - t_g) * 1000.0
                        gate_ov["governor_ms"] += el
                        routed_tier = v3.target_tier or ModelTier.MID
                        active_model = ECC_TIER_TO_MODEL[routed_tier]
                        verdicts.append({"turn": 1, "gate": "subagent_governor", "action": v3.action.value, "rule_id": None, "latency_ms": round(el, 3)})

                    t_g = time.perf_counter()
                    v1 = await engine.evaluate_gate1_intake(
                        GateEvent(
                            gate=GateType.INTAKE,
                            session_id=f"{pair_id}-{arm}",
                            turn_index=1,
                            workspace_root=str(sandbox),
                            harness=HarnessType.GENERIC,
                            prompt_text=task_prompt,
                        )
                    )
                    el = (time.perf_counter() - t_g) * 1000.0
                    gate_ov["intake_ms"] += el
                    verdicts.append({"turn": 1, "gate": "intake", "action": v1.action.value, "rule_id": v1.reason, "latency_ms": round(el, 3)})

                res1 = await client.generate(
                    active_model,
                    system_prompt=sys_prompt,
                    messages=[{"role": "user", "text": user_msg}],
                    json_mode=False,
                    max_output_tokens=3072,
                    call_sink=call_sink,
                )
                full_code = _normalize_candidate_module(extract_python_code(res1["text"]), prefix_code, entry_point)

                if use_qg and engine is not None:
                    t_g = time.perf_counter()
                    v2 = await engine.evaluate_gate2_firewall(
                        GateEvent(
                            gate=GateType.FIREWALL,
                            session_id=f"{pair_id}-{arm}",
                            turn_index=1,
                            workspace_root=str(sandbox),
                            harness=HarnessType.GENERIC,
                            tool_name="write_to_file",
                            tool_args={"TargetFile": "solution.py", "CodeContent": full_code},
                            touched_files=["solution.py"],
                            diff_text=full_code,
                            prompt_text=task_prompt,
                        )
                    )
                    el2 = (time.perf_counter() - t_g) * 1000.0
                    gate_ov["firewall_ms"] += el2
                    verdicts.append({"turn": 1, "gate": "firewall", "action": v2.action.value, "rule_id": None, "latency_ms": round(el2, 3)})

                    sol_path.write_text(full_code, encoding="utf-8")
                    t_g4 = time.perf_counter()
                    static_err = _run_ruff_and_pycompile(sol_path)
                    if static_err is None and f"def {entry_point}" not in full_code:
                        static_err = f"Missing required entry point def {entry_point}"
                    v4 = await engine.evaluate_gate4_stop(
                        GateEvent(
                            gate=GateType.STOP_AUDIT,
                            session_id=f"{pair_id}-{arm}",
                            turn_index=1,
                            workspace_root=str(sandbox),
                            harness=HarnessType.GENERIC,
                            prompt_text=task_prompt,
                            touched_files=["solution.py"],
                            diff_text=full_code,
                            current_tier=routed_tier if is_ecc else ModelTier.MID,
                            strike_count=0,
                            metadata={"suite": "gsm8k"},
                        )
                    )
                    el4 = (time.perf_counter() - t_g4) * 1000.0
                    gate_ov["stop_audit_ms"] += el4
                    verdicts.append({"turn": 1, "gate": "stop_audit", "action": v4.action.value, "rule_id": v4.reason, "latency_ms": round(el4, 3)})

                    if v2.action == VerdictAction.BLOCK or static_err is not None:
                        turns_used = 2
                        gate4_retries = 1
                        if is_ecc and routed_tier != ModelTier.FRONTIER:
                            routed_tier = ECC_NEXT_TIER[routed_tier]
                            active_model = ECC_TIER_TO_MODEL[routed_tier]
                        reason_txt = v2.reason or static_err or "Syntax/compile failure"
                        pre_len = len(call_sink)
                        res2 = await client.generate(
                            active_model,
                            system_prompt=sys_prompt,
                            messages=[
                                {"role": "user", "text": user_msg},
                                {"role": "model", "text": res1["text"] or ""},
                                {"role": "user", "text": f"Fix this issue and return ONLY valid Python code:\n{reason_txt}"},
                            ],
                            json_mode=False,
                            max_output_tokens=3072,
                            call_sink=call_sink,
                        )
                        t2_calls.extend(call_sink[pre_len:])
                        full_code = _normalize_candidate_module(extract_python_code(res2["text"]), prefix_code, entry_point)

                # External ground-truth execution in isolated subprocess
                if suite == "humaneval_plus":
                    test_harness = f"{full_code}\n\n{task['test']}\ncheck({entry_point})\n"
                else:
                    test_harness = f"{full_code}\n\n{task['test']}\n\nif __name__ == '__main__':\n    unittest.main(verbosity=0)\n"
                test_file = sandbox / "run_eval.py"
                test_file.write_text(test_harness, encoding="utf-8")
                try:
                    proc = await asyncio.to_thread(
                        subprocess.run,
                        [sys.executable, "-B", str(test_file)],
                        cwd=str(sandbox),
                        capture_output=True,
                        text=True,
                        timeout=10.0,
                    )
                    passed = proc.returncode == 0
                    fail_reason = None if passed else ((proc.stderr or proc.stdout or "Test failed").strip()[-240:])
                except subprocess.TimeoutExpired:
                    passed = False
                    fail_reason = "Subprocess test timed out after 10s"
            finally:
                if healing is not None:
                    healing.close()
                if fts is not None:
                    fts.close()

        return build_receipt_record(
            pair_id=pair_id,
            execution_order=execution_order,
            position_in_pair=position_in_pair,
            task=task,
            arm=arm,
            requested_model=requested_model,
            routed_model=active_model,
            sys_prompt_sha256=sys_sha,
            passed=passed,
            score=1.0 if passed else 0.0,
            failure_reason=fail_reason,
            logical_turns=turns_used,
            call_sink=call_sink,
            turn_2_plus_calls=t2_calls,
            gate4_retries=gate4_retries,
            gate_overhead=gate_ov,
            gate_verdicts=verdicts,
            total_wall_ms=(time.perf_counter() - t_start) * 1000.0,
        )

    # ------------------------------------------------------------------
    # 3. GSM8K Quantitative QA (`W2a_gsm8k_math`)
    # ------------------------------------------------------------------
    if stratum == "W2a_gsm8k_math":
        sys_prompt = (
            "Solve the math word problem step-by-step concisely, then return JSON: "
            '{"reasoning": "<short steps>", "final_answer": <numeric value>}.'
        )
        sys_sha = sha256_str(sys_prompt)
        user_msg = str(task["question"])
        turns_used = 1

        with tempfile.TemporaryDirectory(prefix=f"p3-gsm-{task['task_id']}-") as tmp:
            sandbox = Path(tmp)
            engine = fts = healing = None
            try:
                if use_qg:
                    engine, _, fts, healing, _, idx_ms = build_clean_quadgate_engine(
                        sandbox, "general_reasoning", index_files=False
                    )
                    gate_ov["index_ms"] += idx_ms
                    if is_ecc:
                        t_g = time.perf_counter()
                        v3 = await engine.evaluate_gate3_subagent(
                            GateEvent(
                                gate=GateType.SUBAGENT_GOVERNOR,
                                session_id=f"{pair_id}-{arm}",
                                turn_index=1,
                                workspace_root=str(sandbox),
                                harness=HarnessType.GENERIC,
                                tool_name="invoke_subagent",
                                prompt_text=user_msg,
                                tool_args={"brief": user_msg},
                            )
                        )
                        el = (time.perf_counter() - t_g) * 1000.0
                        gate_ov["governor_ms"] += el
                        routed_tier = v3.target_tier or ModelTier.FLOOR
                        active_model = ECC_TIER_TO_MODEL[routed_tier]
                        verdicts.append({"turn": 1, "gate": "subagent_governor", "action": v3.action.value, "rule_id": None, "latency_ms": round(el, 3)})

                    t_g = time.perf_counter()
                    v1 = await engine.evaluate_gate1_intake(
                        GateEvent(
                            gate=GateType.INTAKE,
                            session_id=f"{pair_id}-{arm}",
                            turn_index=1,
                            workspace_root=str(sandbox),
                            harness=HarnessType.GENERIC,
                            prompt_text=user_msg,
                        )
                    )
                    el = (time.perf_counter() - t_g) * 1000.0
                    gate_ov["intake_ms"] += el
                    verdicts.append({"turn": 1, "gate": "intake", "action": v1.action.value, "rule_id": v1.reason, "latency_ms": round(el, 3)})

                res1 = await client.generate(
                    active_model,
                    system_prompt=sys_prompt,
                    messages=[{"role": "user", "text": user_msg}],
                    json_mode=True,
                    max_output_tokens=1536,
                    call_sink=call_sink,
                )
                pred = _extract_numeric_answer(res1["text"])

                if use_qg and engine is not None:
                    t_g = time.perf_counter()
                    (sandbox / "answer.md").write_text(res1["text"] or "", encoding="utf-8")
                    v4 = await engine.evaluate_gate4_stop(
                        GateEvent(
                            gate=GateType.STOP_AUDIT,
                            session_id=f"{pair_id}-{arm}",
                            turn_index=1,
                            workspace_root=str(sandbox),
                            harness=HarnessType.GENERIC,
                            prompt_text=user_msg,
                            touched_files=["answer.md"],
                            diff_text=res1["text"] or "",
                            current_tier=routed_tier if is_ecc else ModelTier.MID,
                            strike_count=0,
                            metadata={"suite": "gsm8k"},
                        )
                    )
                    el4 = (time.perf_counter() - t_g) * 1000.0
                    gate_ov["stop_audit_ms"] += el4
                    verdicts.append({"turn": 1, "gate": "stop_audit", "action": v4.action.value, "rule_id": v4.reason, "latency_ms": round(el4, 3)})

                    if pred is None or v4.action in (VerdictAction.BLOCK, VerdictAction.PROMOTE):
                        turns_used = 2
                        gate4_retries = 1
                        if is_ecc and routed_tier != ModelTier.FRONTIER:
                            routed_tier = ECC_NEXT_TIER[routed_tier]
                            active_model = ECC_TIER_TO_MODEL[routed_tier]
                        pre_len = len(call_sink)
                        res2 = await client.generate(
                            active_model,
                            system_prompt=sys_prompt,
                            messages=[
                                {"role": "user", "text": user_msg},
                                {"role": "model", "text": res1["text"] or "{}"},
                                {"role": "user", "text": 'Return valid JSON with exact numeric answer: {"reasoning": "...", "final_answer": <number>}.'},
                            ],
                            json_mode=True,
                            max_output_tokens=1536,
                            call_sink=call_sink,
                        )
                        t2_calls.extend(call_sink[pre_len:])
                        pred2 = _extract_numeric_answer(res2["text"])
                        if pred2 is not None:
                            pred = pred2
            finally:
                if healing is not None:
                    healing.close()
                if fts is not None:
                    fts.close()

        gold = float(task["gold_value"])
        passed = pred is not None and math.isclose(pred, gold, rel_tol=1e-4, abs_tol=1e-4)
        return build_receipt_record(
            pair_id=pair_id,
            execution_order=execution_order,
            position_in_pair=position_in_pair,
            task=task,
            arm=arm,
            requested_model=requested_model,
            routed_model=active_model,
            sys_prompt_sha256=sys_sha,
            passed=passed,
            score=1.0 if passed else 0.0,
            failure_reason=None if passed else f"pred={pred} != gold={gold}",
            logical_turns=turns_used,
            call_sink=call_sink,
            turn_2_plus_calls=t2_calls,
            gate4_retries=gate4_retries,
            gate_overhead=gate_ov,
            gate_verdicts=verdicts,
            total_wall_ms=(time.perf_counter() - t_start) * 1000.0,
        )

    # ------------------------------------------------------------------
    # 4. Enterprise Multi-Doc Rubric QA (`W2b_enterprise_rubric`)
    # ------------------------------------------------------------------
    if stratum == "W2b_enterprise_rubric":
        output_file = str(task["output_file"])
        cart_name = str(task.get("cartridge") or "knowledge_vault")
        files_blob = "\n\n".join(f"### {p}\n```\n{c}\n```" for p, c in sorted(task["files"].items()))
        sys_prompt = (
            "You are an expert operations, finance, legal, and knowledge-vault analyst.\n"
            'Return ONLY valid JSON of the form {"files": {"<output_path>": "<full file content>"}}.'
        )
        sys_sha = sha256_str(sys_prompt)
        user_msg = f"TASK:\n{task['prompt']}\n\nTarget output path: `{output_file}`\n\nWORKSPACE FILES:\n{files_blob}"
        turns_used = 1

        def _extract_cand(raw: str) -> dict[str, str]:
            try:
                obj = extract_json_object(raw)
                nested = obj.get("files")
                if isinstance(nested, dict):
                    return {str(k): str(v) for k, v in nested.items()}
                return {str(k): str(v) for k, v in obj.items() if isinstance(v, str)}
            except ValueError:
                return {output_file: raw} if raw.strip() else {}

        with tempfile.TemporaryDirectory(prefix=f"p3-kn-{task['task_id']}-") as tmp:
            sandbox = Path(tmp)
            _write_files(sandbox, task["files"])
            engine = fts = healing = None
            try:
                if use_qg:
                    engine, _, fts, healing, _, idx_ms = build_clean_quadgate_engine(
                        sandbox, cart_name, index_files=True
                    )
                    gate_ov["index_ms"] += idx_ms
                    if is_ecc:
                        t_g = time.perf_counter()
                        v3 = await engine.evaluate_gate3_subagent(
                            GateEvent(
                                gate=GateType.SUBAGENT_GOVERNOR,
                                session_id=f"{pair_id}-{arm}",
                                turn_index=1,
                                workspace_root=str(sandbox),
                                harness=HarnessType.GENERIC,
                                tool_name="invoke_subagent",
                                prompt_text=task["prompt"],
                                touched_files=[output_file],
                                tool_args={"brief": task["prompt"], "files": [output_file]},
                            )
                        )
                        el = (time.perf_counter() - t_g) * 1000.0
                        gate_ov["governor_ms"] += el
                        routed_tier = v3.target_tier or ModelTier.MID
                        active_model = ECC_TIER_TO_MODEL[routed_tier]
                        verdicts.append({"turn": 1, "gate": "subagent_governor", "action": v3.action.value, "rule_id": None, "latency_ms": round(el, 3)})

                    t_g = time.perf_counter()
                    v1 = await engine.evaluate_gate1_intake(
                        GateEvent(
                            gate=GateType.INTAKE,
                            session_id=f"{pair_id}-{arm}",
                            turn_index=1,
                            workspace_root=str(sandbox),
                            harness=HarnessType.GENERIC,
                            prompt_text=task["prompt"],
                        )
                    )
                    el = (time.perf_counter() - t_g) * 1000.0
                    gate_ov["intake_ms"] += el
                    verdicts.append({"turn": 1, "gate": "intake", "action": v1.action.value, "rule_id": v1.reason, "latency_ms": round(el, 3)})
                    if v1.tail_hints:
                        user_msg += f"\n\n[QUADGATE_CONTEXT_HINTS]: {', '.join(v1.tail_hints)}"

                res1 = await client.generate(
                    active_model,
                    system_prompt=sys_prompt,
                    messages=[{"role": "user", "text": user_msg}],
                    json_mode=True,
                    max_output_tokens=3072,
                    call_sink=call_sink,
                )
                cand = _extract_cand(res1["text"])
                if cand:
                    _write_files(sandbox, cand)

                if use_qg and engine is not None:
                    out_content = cand.get(output_file) or next(iter(cand.values()), "")
                    t_g = time.perf_counter()
                    v2 = await engine.evaluate_gate2_firewall(
                        GateEvent(
                            gate=GateType.FIREWALL,
                            session_id=f"{pair_id}-{arm}",
                            turn_index=1,
                            workspace_root=str(sandbox),
                            harness=HarnessType.GENERIC,
                            tool_name="write_to_file",
                            tool_args={"TargetFile": output_file, "CodeContent": out_content},
                            touched_files=[output_file],
                            diff_text=out_content,
                            prompt_text=task["prompt"],
                        )
                    )
                    el2 = (time.perf_counter() - t_g) * 1000.0
                    gate_ov["firewall_ms"] += el2
                    verdicts.append({"turn": 1, "gate": "firewall", "action": v2.action.value, "rule_id": None, "latency_ms": round(el2, 3)})

                    t_g4 = time.perf_counter()
                    v4 = await engine.evaluate_gate4_stop(
                        GateEvent(
                            gate=GateType.STOP_AUDIT,
                            session_id=f"{pair_id}-{arm}",
                            turn_index=1,
                            workspace_root=str(sandbox),
                            harness=HarnessType.GENERIC,
                            prompt_text=task["prompt"],
                            touched_files=list(cand.keys()) or [output_file],
                            diff_text=out_content,
                            current_tier=routed_tier if is_ecc else ModelTier.MID,
                            strike_count=0,
                            metadata={"suite": "gsm8k"},
                        )
                    )
                    el4 = (time.perf_counter() - t_g4) * 1000.0
                    gate_ov["stop_audit_ms"] += el4
                    verdicts.append({"turn": 1, "gate": "stop_audit", "action": v4.action.value, "rule_id": v4.reason, "latency_ms": round(el4, 3)})

                    if not cand or v2.action == VerdictAction.BLOCK or v4.action in (VerdictAction.BLOCK, VerdictAction.PROMOTE):
                        turns_used = 2
                        gate4_retries = 1
                        if is_ecc and routed_tier != ModelTier.FRONTIER:
                            routed_tier = ECC_NEXT_TIER[routed_tier]
                            active_model = ECC_TIER_TO_MODEL[routed_tier]
                        reason_txt = v2.reason or v4.reason or "Failed cartridge completeness/oracle verification."
                        pre_len = len(call_sink)
                        res2 = await client.generate(
                            active_model,
                            system_prompt=sys_prompt,
                            messages=[
                                {"role": "user", "text": user_msg},
                                {"role": "model", "text": res1["text"] or "{}"},
                                {
                                    "role": "user",
                                    "text": (
                                        f"Audit flagged an issue: {reason_txt}\n"
                                        f"Unaddressed clauses: {v4.unaddressed_clauses}.\n"
                                        f'Return corrected JSON {{"files": {{"{output_file}": "<complete content>"}}}}.'
                                    ),
                                },
                            ],
                            json_mode=True,
                            max_output_tokens=3072,
                            call_sink=call_sink,
                        )
                        t2_calls.extend(call_sink[pre_len:])
                        cand2 = _extract_cand(res2["text"])
                        if cand2:
                            _write_files(sandbox, cand2)

                passed, detail_msg = verify_knowledge_ground_truth(sandbox, task)
            finally:
                if healing is not None:
                    healing.close()
                if fts is not None:
                    fts.close()

        return build_receipt_record(
            pair_id=pair_id,
            execution_order=execution_order,
            position_in_pair=position_in_pair,
            task=task,
            arm=arm,
            requested_model=requested_model,
            routed_model=active_model,
            sys_prompt_sha256=sys_sha,
            passed=passed,
            score=1.0 if passed else 0.0,
            failure_reason=None if passed else detail_msg[:240],
            logical_turns=turns_used,
            call_sink=call_sink,
            turn_2_plus_calls=t2_calls,
            gate4_retries=gate4_retries,
            gate_overhead=gate_ov,
            gate_verdicts=verdicts,
            total_wall_ms=(time.perf_counter() - t_start) * 1000.0,
        )

    # ------------------------------------------------------------------
    # 5. Static 5-Turn Long-Context KV (`W3a_static_5turn_kv`)
    # ------------------------------------------------------------------
    if stratum == "W3a_static_5turn_kv":
        repo_blob = "\n\n".join(
            f"### FILE: {rel}\n```python\n{content}\n```"
            for rel, content in sorted(task["files"].items())
        )
        # STRICT PARITY: 100% byte-identical immutable system prompt across BOTH arms and ALL 5 turns!
        base_system = (
            "You are an expert code investigator. Answer each question strictly using the repository "
            "context below. Output valid JSON matching the requested schema.\n\n"
            f"{repo_blob}"
        )
        sys_sha = sha256_str(base_system)

        with tempfile.TemporaryDirectory(prefix=f"p3-kv-{task['task_id']}-") as tmp:
            sandbox = Path(tmp)
            _write_files(sandbox, task["files"])
            engine = fts = healing = None
            turns_correct = 0
            try:
                if use_qg:
                    engine, _, fts, healing, _, idx_ms = build_clean_quadgate_engine(
                        sandbox, "software_engineering", index_files=True
                    )
                    gate_ov["index_ms"] += idx_ms
                    if is_ecc:
                        t_g = time.perf_counter()
                        v3 = await engine.evaluate_gate3_subagent(
                            GateEvent(
                                gate=GateType.SUBAGENT_GOVERNOR,
                                session_id=f"{pair_id}-{arm}",
                                turn_index=1,
                                workspace_root=str(sandbox),
                                harness=HarnessType.GENERIC,
                                tool_name="invoke_subagent",
                                prompt_text=task["turns"][0]["question"],
                                tool_args={"brief": task["turns"][0]["question"]},
                            )
                        )
                        el = (time.perf_counter() - t_g) * 1000.0
                        gate_ov["governor_ms"] += el
                        routed_tier = v3.target_tier or ModelTier.MID
                        active_model = ECC_TIER_TO_MODEL[routed_tier]
                        verdicts.append({"turn": 1, "gate": "subagent_governor", "action": v3.action.value, "rule_id": None, "latency_ms": round(el, 3)})

                messages = []
                for t_spec in task["turns"]:
                    t_num = int(t_spec["turn"])
                    q_text = str(t_spec["question"])
                    user_turn = q_text

                    if use_qg and engine is not None:
                        t_g = time.perf_counter()
                        v1 = await engine.evaluate_gate1_intake(
                            GateEvent(
                                gate=GateType.INTAKE,
                                session_id=f"{pair_id}-{arm}",
                                turn_index=t_num,
                                workspace_root=str(sandbox),
                                harness=HarnessType.GENERIC,
                                prompt_text=q_text,
                            )
                        )
                        el = (time.perf_counter() - t_g) * 1000.0
                        gate_ov["intake_ms"] += el
                        verdicts.append({"turn": t_num, "gate": "intake", "action": v1.action.value, "rule_id": v1.reason, "latency_ms": round(el, 3)})
                        if v1.tail_hints:
                            user_turn = f"{q_text}\n\n[QUADGATE_CONTEXT_HINTS]: {', '.join(v1.tail_hints)}"

                    messages.append({"role": "user", "text": user_turn})
                    pre_len = len(call_sink)
                    res = await client.generate(
                        active_model,
                        system_prompt=base_system,
                        messages=messages,
                        json_mode=True,
                        max_output_tokens=768,
                        call_sink=call_sink,
                    )
                    if t_num >= 2:
                        t2_calls.extend(call_sink[pre_len:])
                    messages.append({"role": "model", "text": res["text"] or "{}"})

                    ans_low = (res["text"] or "").lower()
                    if all(str(exp).lower() in ans_low for exp in t_spec["expected_substrings"]):
                        turns_correct += 1
            finally:
                if healing is not None:
                    healing.close()
                if fts is not None:
                    fts.close()

        passed = turns_correct == len(task["turns"])
        return build_receipt_record(
            pair_id=pair_id,
            execution_order=execution_order,
            position_in_pair=position_in_pair,
            task=task,
            arm=arm,
            requested_model=requested_model,
            routed_model=active_model,
            sys_prompt_sha256=sys_sha,
            passed=passed,
            score=turns_correct / float(len(task["turns"])),
            failure_reason=None if passed else f"Matched {turns_correct}/{len(task['turns'])} turns",
            logical_turns=len(task["turns"]),
            call_sink=call_sink,
            turn_2_plus_calls=t2_calls,
            gate4_retries=0,
            gate_overhead=gate_ov,
            gate_verdicts=verdicts,
            total_wall_ms=(time.perf_counter() - t_start) * 1000.0,
        )

    raise ValueError(f"Unsupported stratum: {stratum}")


def estimate_pair_headroom_usd(task: dict[str, Any], model: str) -> float:
    """Conservative pair-level headroom check so we never start a pair that cannot complete both arms."""
    stratum = str(task["stratum"])
    mult = 1.40 if model == "gemini-4-carbon" else (0.25 if model == "gemini-3.5-flash-lite" else 1.0)
    if stratum == "W3b_stateful_repo":
        return 0.32 * mult
    if stratum == "W3a_static_5turn_kv":
        return 0.24 * mult
    if stratum == "W1a_multi_turn_repo":
        return 0.14 * mult
    return 0.045 * mult


async def execute_phase3(
    *,
    out_dir: Path,
    max_spend_usd: float,
    max_index: int = 35,
    pair_concurrency: int = 3,
    run_carbon: bool = True,
    run_mode2: bool = True,
) -> dict[str, Any]:
    t0_all = time.perf_counter()
    ts_start = utc_now_iso()
    api_key = resolve_live_google_api_key()
    out_dir.mkdir(parents=True, exist_ok=True)

    preflight, thinking_cfgs = await run_preflight_probes(api_key, out_dir)
    budget_guard = StrictBudgetGuard(max_spend_usd=max_spend_usd)
    # Charge pre-flight probe cost into the same hard budget guard
    budget_guard.settle_partial_and_keep(0, float(preflight["preflight_total_cost_usd"]))

    workloads = load_all_preregistered_workloads()
    receipts_path = out_dir / "raw_receipts.jsonl"
    turn_events_path = out_dir / "turn_events.jsonl"
    existing_keys: set[tuple[str, str]] = set()
    existing_spend = 0.0
    if receipts_path.is_file():
        for ln in receipts_path.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                r = json.loads(ln)
                existing_keys.add((str(r["pair_id"]), str(r["arm"])))
                existing_spend += float(r["total_billed_cost_usd"])
        if existing_spend > 0:
            budget_guard.settle_partial_and_keep(0, existing_spend)

    write_lock = asyncio.Lock()
    client = Phase3GeminiClient(api_key, budget_guard, thinking_cfgs)
    completed_pairs = 0
    halted_by_budget = False

    async def _append_rows(rows: list[dict[str, Any]]) -> None:
        async with write_lock:
            turn_rows: list[dict[str, Any]] = []
            clean_rows: list[dict[str, Any]] = []
            for r in rows:
                rc = dict(r)
                t_ev = rc.pop("_turn_events", [])
                for ev in t_ev:
                    turn_rows.append(ev)
                for gv in rc.get("gate_verdicts_fired") or []:
                    turn_rows.append({
                        "event_type": "gate_verdict",
                        "pair_id": rc["pair_id"],
                        "arm": rc["arm"],
                        "workload": rc["workload"],
                        "stratum": rc["stratum"],
                        "task_id": rc["task_id"],
                        **gv,
                    })
                clean_rows.append(rc)
            with receipts_path.open("a", encoding="utf-8") as fh:
                for r in clean_rows:
                    fh.write(json.dumps(r, ensure_ascii=True) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            with turn_events_path.open("a", encoding="utf-8") as tfh:
                for ev in turn_rows:
                    tfh.write(json.dumps(ev, ensure_ascii=True) + "\n")
                tfh.flush()
                os.fsync(tfh.fileno())

    async def _run_matched_pair(task: dict[str, Any], model: str) -> bool:
        nonlocal completed_pairs, halted_by_budget
        pair_id = f"{task['workload']}:{task['task_id']}:{model}"
        if (pair_id, "baseline") in existing_keys and (pair_id, "quadgate_local") in existing_keys:
            return True
        if not budget_guard.can_start_pair(estimate_pair_headroom_usd(task, model)):
            halted_by_budget = True
            return False

        order = preregistered_pair_order(str(task["workload"]), str(task["task_id"]), model)
        arms: tuple[Literal["baseline", "quadgate_local"], Literal["baseline", "quadgate_local"]] = (
            ("baseline", "quadgate_local") if order == "AB" else ("quadgate_local", "baseline")
        )
        try:
            r_first = await run_one_arm(
                client,
                task,
                requested_model=model,
                arm=arms[0],
                pair_id=pair_id,
                execution_order=order,
                position_in_pair=1,
            )
            r_second = await run_one_arm(
                client,
                task,
                requested_model=model,
                arm=arms[1],
                pair_id=pair_id,
                execution_order=order,
                position_in_pair=2,
            )
        except (BudgetExceededError, BillingDepletedError) as exc:
            halted_by_budget = True
            print(f"[BUDGET HALT] {pair_id}: {exc}", flush=True)
            return False

        assert r_first["sys_prompt_sha256"] == r_second["sys_prompt_sha256"], f"System prompt parity violation on {pair_id}!"
        await _append_rows([r_first, r_second])
        existing_keys.add((pair_id, arms[0]))
        existing_keys.add((pair_id, arms[1]))
        completed_pairs += 1
        if completed_pairs % 5 == 0:
            snap = budget_guard.snapshot()
            print(
                f"[Pair #{completed_pairs} | {time.perf_counter() - t0_all:.1f}s | spent=${snap['spent_usd']:.4f}/${snap['max_spend_usd']:.2f}] "
                f"{pair_id} ({order}) -> {arms[0]}={r_first['passed']}(${r_first['total_billed_cost_usd']:.4f}) "
                f"{arms[1]}={r_second['passed']}(${r_second['total_billed_cost_usd']:.4f})",
                flush=True,
            )
        return True

    async def _run_mode2_pair(task: dict[str, Any]) -> bool:
        nonlocal completed_pairs, halted_by_budget
        pair_id = f"{task['workload']}:{task['task_id']}:mode2_pareto"
        if (pair_id, "baseline") in existing_keys and (pair_id, "quadgate_ecc") in existing_keys:
            return True
        if not budget_guard.can_start_pair(estimate_pair_headroom_usd(task, "gemini-4-hydrogen")):
            halted_by_budget = True
            return False
        order = preregistered_pair_order(str(task["workload"]), str(task["task_id"]), "mode2_pareto")
        try:
            # Arm A: standalone floor anchor (`gemini-3.5-flash-lite`); Arm B: `quadgate_ecc` router
            if order == "AB":
                r1 = await run_one_arm(client, task, requested_model="gemini-3.5-flash-lite", arm="baseline", pair_id=pair_id, execution_order=order, position_in_pair=1)
                r2 = await run_one_arm(client, task, requested_model="quadgate-ecc-router", arm="quadgate_ecc", pair_id=pair_id, execution_order=order, position_in_pair=2)
            else:
                r1 = await run_one_arm(client, task, requested_model="quadgate-ecc-router", arm="quadgate_ecc", pair_id=pair_id, execution_order=order, position_in_pair=1)
                r2 = await run_one_arm(client, task, requested_model="gemini-3.5-flash-lite", arm="baseline", pair_id=pair_id, execution_order=order, position_in_pair=2)
        except (BudgetExceededError, BillingDepletedError) as exc:
            halted_by_budget = True
            print(f"[BUDGET HALT MODE2] {pair_id}: {exc}", flush=True)
            return False

        assert r1["sys_prompt_sha256"] == r2["sys_prompt_sha256"]
        await _append_rows([r1, r2])
        existing_keys.add((pair_id, r1["arm"]))
        existing_keys.add((pair_id, r2["arm"]))
        completed_pairs += 1
        return True

    pair_sem = asyncio.Semaphore(pair_concurrency)

    async def _guarded_pair(coro: Any) -> bool:
        async with pair_sem:
            if halted_by_budget:
                return False
            return await coro

    try:
        # Wave 1: Primary Model 1 (`gemini-4-hydrogen`) — interleaved round-robin across W1, W2, W3 (all 35 indices => N=105 pairs)
        print("=== WAVE 1: gemini-4-hydrogen (Interleaved W1/W2/W3, target N=105 pairs) ===", flush=True)
        w1_jobs = []
        for idx in range(min(max_index, 35)):
            for w_name in ("W1_CODING", "W2_KNOWLEDGE_QA", "W3_LONG_CONTEXT"):
                w1_jobs.append(_guarded_pair(_run_matched_pair(workloads[w_name][idx], "gemini-4-hydrogen")))
        await asyncio.gather(*w1_jobs)

        # Wave 2: Mode 2 Pareto Slice (`gemini-3.5-flash-lite` standalone + `quadgate_ecc` router across 15 stratified indices = 45 pairs)
        if run_mode2 and not halted_by_budget:
            print("=== WAVE 2: Mode 2 Pareto Slice (gemini-3.5-flash-lite vs quadgate_ecc, target n=45 pairs) ===", flush=True)
            m2_jobs = []
            for idx in range(min(max_index, 15)):
                for w_name in ("W1_CODING", "W2_KNOWLEDGE_QA", "W3_LONG_CONTEXT"):
                    m2_jobs.append(_guarded_pair(_run_mode2_pair(workloads[w_name][idx])))
            await asyncio.gather(*m2_jobs)

        # Wave 3: Primary Model 2 (`gemini-4-carbon` Flagship) — sequential by interleaved index slice (W1[i], W2[i], W3[i]) up to $8.00 cap
        if run_carbon and not halted_by_budget:
            print("=== WAVE 3: gemini-4-carbon (Interleaved W1/W2/W3 slices up to $8.00 cap) ===", flush=True)
            for idx in range(min(max_index, 35)):
                if halted_by_budget:
                    break
                slice_jobs = [
                    _guarded_pair(_run_matched_pair(workloads[w_name][idx], "gemini-4-carbon"))
                    for w_name in ("W1_CODING", "W2_KNOWLEDGE_QA", "W3_LONG_CONTEXT")
                ]
                res_slice = await asyncio.gather(*slice_jobs)
                if not all(res_slice):
                    break
    finally:
        await client.close()

    # Final cryptographic verification & manifest
    all_rows = [
        json.loads(ln)
        for ln in receipts_path.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ] if receipts_path.is_file() else []
    sha_valid = sum(1 for r in all_rows if r.get("receipt_sha256") == compute_v2_receipt_sha256(r))
    receipts_sum_usd = sum(float(r["total_billed_cost_usd"]) for r in all_rows)
    snap_end = budget_guard.snapshot()
    raw_file_sha = hashlib.sha256(receipts_path.read_bytes()).hexdigest() if receipts_path.is_file() else ""
    turn_events_count = (
        sum(1 for ln in turn_events_path.read_text(encoding="utf-8").splitlines() if ln.strip())
        if turn_events_path.is_file()
        else 0
    )
    turn_events_sha = hashlib.sha256(turn_events_path.read_bytes()).hexdigest() if turn_events_path.is_file() else ""
    discarded_partial_usd = max(
        0.0,
        float(snap_end["spent_usd"]) - float(preflight["preflight_total_cost_usd"]) - receipts_sum_usd,
    )

    manifest = {
        "design_commit_sha": DESIGN_COMMIT_SHA,
        "git_head_sha": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=str(REPO_ROOT), text=True).strip(),
        "quadgate_code_diff_lines": len(
            subprocess.check_output(["git", "diff", "origin/main", "--", "quadgate/"], cwd=str(REPO_ROOT), text=True).splitlines()
        ),
        "timestamp_start_utc": ts_start,
        "timestamp_end_utc": utc_now_iso(),
        "wall_clock_seconds": round(time.perf_counter() - t0_all, 2),
        "budget_cap_usd": max_spend_usd,
        "preflight_spend_usd": preflight["preflight_total_cost_usd"],
        "receipts_billed_spend_usd": round(receipts_sum_usd, 8),
        "discarded_partial_pair_spend_usd": round(discarded_partial_usd, 8),
        "budget_guard_total_settled_usd": snap_end["spent_usd"],
        "halted_by_budget_cap": halted_by_budget,
        "total_receipt_rows": len(all_rows),
        "valid_receipt_sha256_rows": sha_valid,
        "raw_receipts_file_sha256": raw_file_sha,
        "total_turn_event_rows": turn_events_count,
        "turn_events_file_sha256": turn_events_sha,
    }
    (out_dir / "run_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print("PHASE 3 MANIFEST:", json.dumps(manifest, indent=2), flush=True)
    return manifest


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", type=Path, default=REPO_ROOT / "benchmarks" / "reports" / "proof_2026_12")
    ap.add_argument("--max-spend-usd", type=float, default=8.00)
    ap.add_argument("--max-index", type=int, default=35)
    ap.add_argument("--pair-concurrency", type=int, default=4)
    ap.add_argument("--no-carbon", action="store_true")
    ap.add_argument("--no-mode2", action="store_true")
    args = ap.parse_args()
    asyncio.run(
        execute_phase3(
            out_dir=args.out_dir,
            max_spend_usd=args.max_spend_usd,
            max_index=args.max_index,
            pair_concurrency=args.pair_concurrency,
            run_carbon=not args.no_carbon,
            run_mode2=not args.no_mode2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
