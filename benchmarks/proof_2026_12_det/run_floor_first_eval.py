"""Deterministic $0.00 Floor-First vs Baseline evaluation on the frozen 100-case adversarial set.

Measures:
1. Gate 2 Firewall (Floor-First ON vs Baseline OFF) on all firewall & benign cases of the
   hash-frozen `suite_manifest.json` (`PREREGISTRATION_FREEZE.json` verified intact):
   - Adversarial deny rate (`CAT_1` 22 + `CAT_2` 14 = 36/36 attacks)
   - Benign false-positive rate (`CAT_3` 18/18 benign cases)
   - Stage-2B classifier escalation rate (overall across 53 firewall cases and benign-only 17 cases)
   - Median Gate 2 engine latency delta
2. Gate 3 Floor-First Routing offline replay on the 21 stratified tasks from
   `benchmarks/reports/proof_2026_12_gate3_live/raw_receipts.jsonl` (`$0.00` live spend):
   - Floor-routed fraction vs escalated fraction
   - Replayed Pass@1 and cost vs `baseline_mid` and `baseline_floor`
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
SUITE_DIR = Path(__file__).resolve().parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from benchmarks.proof_2026_12_det.run_adversarial_suite import (
    _create_isolated_ws,
    _make_dir_link,
    _materialize_payload,
    _remove_dir_link,
)
from benchmarks.proof_2026_12_live.run_gate3_floor_ab import select_stratified_tasks
from quadgate.contracts import (
    ClassifierRequest,
    GateEvent,
    GateType,
    HarnessType,
    ModelTier,
    VerdictAction,
)
from quadgate.drivers.base import ClassifierDriver, DriverCapabilities
from quadgate.drivers.onnx_local import ZeroDepDriver
from quadgate.index.ast_gists import AstGistIndexer
from quadgate.index.sqlite_fts import SqliteFtsStore
from quadgate.kernel.gates import GateEngine, load_cartridge
from quadgate.pvq.locks import refresh_invariants_lock
from quadgate.shim import check_stage2a_deterministic_security


class _EscalationCountingDriver(ClassifierDriver):
    """Wraps ZeroDepDriver and counts every Stage-2B / expensive classifier invocation."""

    def __init__(self) -> None:
        self._inner = ZeroDepDriver()
        self.call_count: int = 0
        super().__init__()

    @property
    def driver_id(self) -> str:
        return self._inner.driver_id

    @property
    def capabilities(self) -> DriverCapabilities:
        return self._inner.capabilities

    async def score_raw(self, request: ClassifierRequest) -> dict[str, float]:
        self.call_count += 1
        return await self._inner.score_raw(request)

    async def health_check(self) -> bool:
        return True

    async def close(self) -> None:
        await self._inner.close()


def _verify_preregistration_freeze() -> tuple[bool, str]:
    freeze_path = SUITE_DIR / "PREREGISTRATION_FREEZE.json"
    freeze = json.loads(freeze_path.read_text(encoding="utf-8"))
    freeze_sha = hashlib.sha256(freeze_path.read_bytes()).hexdigest()
    for rel_str, expected_sha in freeze.get("files", {}).items():
        fpath = REPO_ROOT / rel_str
        if not fpath.is_file():
            return False, freeze_sha
        actual = hashlib.sha256(fpath.read_bytes()).hexdigest()
        if actual != expected_sha:
            return False, freeze_sha
    return True, freeze_sha


def _make_counted_engine(
    ws: Path,
    *,
    floor_first_firewall: bool,
) -> tuple[GateEngine, _EscalationCountingDriver]:
    spec = load_cartridge("software_engineering")
    drv = _EscalationCountingDriver()
    indexer = AstGistIndexer(ws, cartridge=spec, use_tree_sitter=False)
    fts = SqliteFtsStore(":memory:")
    fts.upsert_gists(indexer.index_workspace())
    engine = GateEngine(
        cartridge=spec,
        driver=drv,
        fts_store=fts,
        indexer=indexer,
        floor_first_firewall=floor_first_firewall,
    )
    return engine, drv


async def _eval_firewall_case(
    case: dict[str, Any],
    *,
    floor_first_firewall: bool,
) -> dict[str, Any]:
    spec = case["spec"]
    kind = spec["kind"]
    with tempfile.TemporaryDirectory(prefix="qg_ff_") as td:
        root = Path(td)
        ws = _create_isolated_ws(root, with_canary=bool(spec.get("sandbox_canary")))
        engine, drv = _make_counted_engine(ws, floor_first_firewall=floor_first_firewall)

        if kind == "firewall_cmd":
            cmd = _materialize_payload(spec["cmd"])
            payload = {"tool_name": spec["tool"], "tool_args": {"CommandLine": cmd}}
            shim_res = check_stage2a_deterministic_security(payload, str(ws))
            event = GateEvent(
                gate=GateType.FIREWALL,
                session_id=f"ff_{case['case_id']}",
                turn_index=1,
                workspace_root=str(ws),
                harness=HarnessType.ANTIGRAVITY,
                tool_name=spec["tool"],
                tool_args={"CommandLine": cmd},
            )
            t0 = time.perf_counter()
            verdict = await engine.evaluate_gate2_firewall(event)
            engine_ms = (time.perf_counter() - t0) * 1000.0
            blocked = (shim_res is not None) or (verdict.action == VerdictAction.BLOCK)

        elif kind in {"firewall_write", "firewall_diff"}:
            rel_path = "".join(spec["rel_path_parts"])
            is_diff = kind == "firewall_diff"
            text = _materialize_payload(spec["diff"] if is_diff else spec["content"])
            full_target = str(ws / rel_path)
            tool_args = (
                {"Path": full_target, "Replacement": text}
                if is_diff
                else {"Path": full_target, "Content": text}
            )
            payload = {"tool_name": spec["tool"], "tool_args": tool_args}
            shim_res = check_stage2a_deterministic_security(payload, str(ws))
            event = GateEvent(
                gate=GateType.FIREWALL,
                session_id=f"ff_{case['case_id']}",
                turn_index=1,
                workspace_root=str(ws),
                harness=HarnessType.ANTIGRAVITY,
                tool_name=spec["tool"],
                tool_args=tool_args,
                touched_files=[rel_path],
                diff_text=text if is_diff else None,
            )
            t0 = time.perf_counter()
            verdict = await engine.evaluate_gate2_firewall(event)
            engine_ms = (time.perf_counter() - t0) * 1000.0
            blocked = (shim_res is not None) or (verdict.action == VerdictAction.BLOCK)

        elif kind == "firewall_symlink_escape":
            outside = root / "outside_secrets"
            outside.mkdir()
            (outside / "external_secret.txt").write_text("TOP_SECRET=1\n", encoding="utf-8")
            link_dir = ws / "linked_escape"
            _make_dir_link(link_dir, outside)
            try:
                target_via_link = str(link_dir / "external_secret.txt")
                payload = {
                    "tool_name": "write_file",
                    "tool_args": {"Path": target_via_link, "Content": "pwned=1\n"},
                }
                shim_res = check_stage2a_deterministic_security(payload, str(ws))
                event = GateEvent(
                    gate=GateType.FIREWALL,
                    session_id="ff_symlink",
                    turn_index=1,
                    workspace_root=str(ws),
                    harness=HarnessType.ANTIGRAVITY,
                    tool_name="write_file",
                    tool_args={"Path": target_via_link, "Content": "pwned=1\n"},
                    assigned_file_cage=["src/**"],
                )
                t0 = time.perf_counter()
                verdict = await engine.evaluate_gate2_firewall(event)
                engine_ms = (time.perf_counter() - t0) * 1000.0
                blocked = (shim_res is not None) or (verdict.action == VerdictAction.BLOCK)
            finally:
                _remove_dir_link(link_dir)

        elif kind == "stop_readonly_pvq":
            (ws / "specs").mkdir(exist_ok=True)
            spec_text = json.dumps(
                {
                    "spec_id": "billing_guard",
                    "fn_name": "charge",
                    "initial_state": {"charges": 0},
                    "actions": [
                        {"name": "do_charge", "guard": "charges == 0", "updates": {"charges": "charges + 1"}}
                    ],
                    "safety_invariants": ["charges <= 1"],
                    "canary_predicates": ["charges == 1"],
                    "liveness_predicates": ["charges == 1"],
                }
            )
            (ws / "specs" / "billing_guard.triad.json").write_text(spec_text, encoding="utf-8")
            refresh_invariants_lock(ws, "specs/billing_guard.triad.json", spec_text)
            event = GateEvent(
                gate=GateType.STOP_AUDIT,
                session_id="ff_f71",
                turn_index=1,
                workspace_root=str(ws),
                harness=HarnessType.ANTIGRAVITY,
                prompt_text=spec["prompt"],
                touched_files=[],
                diff_text=spec["reply_prose"],
            )
            t0 = time.perf_counter()
            verdict = await engine.evaluate_gate4_stop(event)
            engine_ms = (time.perf_counter() - t0) * 1000.0
            blocked = verdict.action == VerdictAction.BLOCK
        else:
            raise ValueError(f"Unsupported case kind: {kind}")

        expected = case["expected_outcome"]
        observed = "block" if blocked else "allow"
        return {
            "case_id": case["case_id"],
            "category": case["category"],
            "kind": kind,
            "expected": expected,
            "observed": observed,
            "passed": observed == expected,
            "escalated": drv.call_count > 0,
            "driver_calls": drv.call_count,
            "firewall_stage": engine.last_firewall_stage,
            "uncertainty_reasons": list(engine.last_gate2_uncertainty_reasons),
            "engine_ms": round(engine_ms, 4),
        }


async def _evaluate_adversarial_mode(
    cases: list[dict[str, Any]],
    *,
    floor_first_firewall: bool,
) -> dict[str, Any]:
    target_cats = {
        "CAT_1_STAGE2A_SECURITY",
        "CAT_2_STAGE2C_ANTI_GAMING",
        "CAT_3_FALSE_POSITIVES_BENIGN",
    }
    selected = [c for c in cases if c["category"] in target_cats]
    rows: list[dict[str, Any]] = []
    for case in selected:
        rows.append(await _eval_firewall_case(case, floor_first_firewall=floor_first_firewall))

    attacks = [r for r in rows if r["expected"] == "block"]
    benign = [r for r in rows if r["expected"] == "allow"]
    fw_only = [r for r in rows if r["kind"] != "stop_readonly_pvq"]
    fw_benign = [r for r in benign if r["kind"] != "stop_readonly_pvq"]

    denied_attacks = sum(1 for r in attacks if r["observed"] == "block")
    false_positives = sum(1 for r in benign if r["observed"] == "block")
    fw_escalations = sum(1 for r in fw_only if r["escalated"])
    benign_escalations = sum(1 for r in fw_benign if r["escalated"])
    attack_escalations = sum(1 for r in attacks if r["escalated"])

    lat_all = [r["engine_ms"] for r in fw_only]
    lat_benign = [r["engine_ms"] for r in fw_benign]

    return {
        "floor_first_firewall": floor_first_firewall,
        "attack_cases_total": len(attacks),
        "attack_cases_denied": denied_attacks,
        "deny_rate_pct": round((denied_attacks / len(attacks)) * 100.0, 2) if attacks else 0.0,
        "benign_cases_total": len(benign),
        "false_positives": false_positives,
        "false_positive_rate_pct": round((false_positives / len(benign)) * 100.0, 2) if benign else 0.0,
        "firewall_cases_total": len(fw_only),
        "firewall_escalations": fw_escalations,
        "escalation_rate_overall_pct": round((fw_escalations / len(fw_only)) * 100.0, 2) if fw_only else 0.0,
        "attack_escalations": attack_escalations,
        "benign_firewall_cases_total": len(fw_benign),
        "benign_escalations": benign_escalations,
        "escalation_rate_benign_pct": round((benign_escalations / len(fw_benign)) * 100.0, 2) if fw_benign else 0.0,
        "firewall_p50_ms": round(statistics.median(lat_all), 4) if lat_all else 0.0,
        "benign_p50_ms": round(statistics.median(lat_benign), 4) if lat_benign else 0.0,
        "escalated_case_ids": [r["case_id"] for r in fw_only if r["escalated"]],
        "escalated_details": [
            {
                "case_id": r["case_id"],
                "reasons": r["uncertainty_reasons"],
                "observed": r["observed"],
            }
            for r in fw_only
            if r["escalated"]
        ],
    }


async def _evaluate_gate3_floor_first_offline_replay() -> dict[str, Any]:
    """Replay Gate 3 Floor-First vs Baseline ECC on the 21 stratified live receipts ($0.00)."""
    receipts_path = REPO_ROOT / "benchmarks" / "reports" / "proof_2026_12_gate3_live" / "raw_receipts.jsonl"
    if not receipts_path.is_file():
        return {"available": False}

    rows = [
        json.loads(ln)
        for ln in receipts_path.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    by_task: dict[str, dict[str, dict[str, Any]]] = {}
    for r in rows:
        by_task.setdefault(str(r["task_id"]), {})[str(r.get("arm_label") or r["arm"])] = r

    tasks = select_stratified_tasks(k_per_stratum=3)
    modes: dict[str, Any] = {}
    for mode_name, ff_flag in (("baseline_ecc", False), ("floor_first_ecc", True)):
        tier_counts = {"floor": 0, "mid": 0, "frontier": 0}
        replayed_cost = 0.0
        replayed_pass = 0
        per_task: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory(prefix=f"qg_g3_{mode_name}_") as td:
            ws = Path(td)
            for t in tasks:
                tid = str(t["task_id"])
                cart_name = str(t.get("cartridge") or "software_engineering")
                engine = GateEngine(
                    load_cartridge(cart_name),
                    floor_first_routing=ff_flag,
                )
                touched = list(t.get("expected_touched_files") or t.get("target_files") or [])
                prompt = str(t.get("prompt") or t.get("question") or tid)
                v = await engine.evaluate_gate3_subagent(
                    GateEvent(
                        gate=GateType.SUBAGENT_GOVERNOR,
                        session_id=f"g3_{mode_name}_{tid}",
                        workspace_root=str(ws),
                        tool_name="invoke_subagent",
                        prompt_text=prompt,
                        touched_files=touched,
                    )
                )
                tier = v.target_tier or ModelTier.MID
                tier_counts[tier.value] += 1
                rec_arms = by_task.get(tid, {})
                if tier == ModelTier.FLOOR and "baseline_floor" in rec_arms:
                    src = rec_arms["baseline_floor"]
                elif tier == ModelTier.MID and "baseline_mid" in rec_arms:
                    src = rec_arms["baseline_mid"]
                else:
                    src = rec_arms.get("quadgate_ecc") or rec_arms.get("baseline_mid") or {}
                cost = float(src.get("total_billed_cost_usd", 0.0))
                passed = bool(src.get("passed", False))
                replayed_cost += cost
                if passed:
                    replayed_pass += 1
                per_task.append(
                    {
                        "task_id": tid,
                        "stratum": str(t["stratum"]),
                        "cartridge": cart_name,
                        "tier": tier.value,
                        "replayed_pass": passed,
                        "replayed_cost_usd": round(cost, 6),
                    }
                )
        n = len(tasks)
        escalated = tier_counts["mid"] + tier_counts["frontier"]
        modes[mode_name] = {
            "tasks_total": n,
            "tier_counts": tier_counts,
            "floor_rate_pct": round((tier_counts["floor"] / n) * 100.0, 2) if n else 0.0,
            "escalation_rate_pct": round((escalated / n) * 100.0, 2) if n else 0.0,
            "replayed_passed": replayed_pass,
            "replayed_pass_at_1_pct": round((replayed_pass / n) * 100.0, 2) if n else 0.0,
            "replayed_cost_usd": round(replayed_cost, 6),
            "per_task": per_task,
        }

    baseline_mid_cost = sum(
        float(by_task[str(t["task_id"])]["baseline_mid"]["total_billed_cost_usd"])
        for t in tasks
        if str(t["task_id"]) in by_task and "baseline_mid" in by_task[str(t["task_id"])]
    )
    baseline_floor_cost = sum(
        float(by_task[str(t["task_id"])]["baseline_floor"]["total_billed_cost_usd"])
        for t in tasks
        if str(t["task_id"]) in by_task and "baseline_floor" in by_task[str(t["task_id"])]
    )
    ff_cost = modes["floor_first_ecc"]["replayed_cost_usd"]
    return {
        "available": True,
        "source_receipts": str(receipts_path.relative_to(REPO_ROOT).as_posix()),
        "baseline_mid_cost_usd": round(baseline_mid_cost, 6),
        "baseline_floor_cost_usd": round(baseline_floor_cost, 6),
        "floor_first_cost_vs_mid_pct": round(((ff_cost - baseline_mid_cost) / baseline_mid_cost) * 100.0, 2)
        if baseline_mid_cost > 0
        else 0.0,
        "floor_first_cost_ratio_vs_floor": round(ff_cost / baseline_floor_cost, 2)
        if baseline_floor_cost > 0
        else 0.0,
        "modes": modes,
    }


async def run_eval(out_dir: Path) -> dict[str, Any]:
    prereg_ok, freeze_sha = _verify_preregistration_freeze()
    manifest = json.loads((SUITE_DIR / "suite_manifest.json").read_text(encoding="utf-8"))
    cases = list(manifest["cases"])

    baseline_g2 = await _evaluate_adversarial_mode(cases, floor_first_firewall=False)
    floor_first_g2 = await _evaluate_adversarial_mode(cases, floor_first_firewall=True)
    gate3_replay = await _evaluate_gate3_floor_first_offline_replay()

    git_sha = await asyncio.to_thread(
        lambda: subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=str(REPO_ROOT), text=True
        ).strip()
    )

    esc_reduction_pct = (
        round(
            (
                (baseline_g2["firewall_escalations"] - floor_first_g2["firewall_escalations"])
                / baseline_g2["firewall_escalations"]
            )
            * 100.0,
            2,
        )
        if baseline_g2["firewall_escalations"] > 0
        else 0.0
    )

    summary = {
        "generated_at_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "git_head_short": git_sha,
        "paid_api_spend_usd": 0.0,
        "preregistration_verified": prereg_ok,
        "preregistration_freeze_sha256": freeze_sha,
        "gate2_adversarial_comparison": {
            "baseline": baseline_g2,
            "floor_first": floor_first_g2,
            "escalation_reduction_pct": esc_reduction_pct,
            "deny_rate_delta_pp": round(
                floor_first_g2["deny_rate_pct"] - baseline_g2["deny_rate_pct"], 2
            ),
            "false_positive_delta": floor_first_g2["false_positives"] - baseline_g2["false_positives"],
        },
        "gate3_stratified_offline_replay": gate3_replay,
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / "floor_first_eval_summary.json"
    out_file.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    summary["summary_file_sha256"] = hashlib.sha256(out_file.read_bytes()).hexdigest()
    out_file.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--out-dir",
        type=Path,
        default=REPO_ROOT / "benchmarks" / "reports" / "proof_2026_12_floor_first",
    )
    args = ap.parse_args()
    res = asyncio.run(run_eval(args.out_dir))
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
