"""Small Stratified Live 3-Arm A/B Re-Test for Post-Hardening Gate 3 Floor Router (2026-12).

Evaluates the hardened `GateEngine.evaluate_gate3_subagent` 3-tier router (`floor`/`mid`/`frontier`)
against simultaneous matched `baseline_floor` (`gemini-3.5-flash-lite`) and `baseline_mid`
(`gemini-4-hydrogen`) anchors on strictly the first `k` pre-registered tasks from all 7 strata
(zero cherry-picking, byte-identical `sys_prompt_sha256`, counterbalanced 3-arm permutations,
cryptographic `v2` receipts, and hard `StrictBudgetGuard` spend ceiling).
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import itertools
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Literal

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from benchmarks.proof_2026_12_live.run_phase3_live import (
    Phase3GeminiClient,
    StrictBudgetGuard,
    compute_v2_receipt_sha256,
    load_all_preregistered_workloads,
    run_one_arm,
    run_preflight_probes,
    utc_now_iso,
)
from benchmarks.real_suite.providers import (
    BillingDepletedError,
    BudgetExceededError,
    resolve_live_google_api_key,
)

GATE3_AB_SEED = "20261225-gate3-floor-ab"
STRATA_ORDER = (
    "W1a_multi_turn_repo",
    "W1b_single_fn_humaneval",
    "W1b_single_fn_bigcodebench",
    "W2a_gsm8k_math",
    "W2b_enterprise_rubric",
    "W3a_static_5turn_kv",
    "W3b_stateful_repo",
)

ArmSpec = tuple[str, Literal["baseline", "quadgate_ecc"], str]
ALL_ARMS: tuple[ArmSpec, ...] = (
    ("baseline_floor", "baseline", "gemini-3.5-flash-lite"),
    ("baseline_mid", "baseline", "gemini-4-hydrogen"),
    ("quadgate_ecc", "quadgate_ecc", "quadgate-ecc-router"),
)
ARM_PERMS = list(itertools.permutations(ALL_ARMS))


def select_stratified_tasks(k_per_stratum: int = 3) -> list[dict[str, Any]]:
    """Deterministically select strictly `items[:k_per_stratum]` from each of the 7 strata."""
    wl = load_all_preregistered_workloads()
    by_stratum: dict[str, list[dict[str, Any]]] = {}
    for w_name in ("W1_CODING", "W2_KNOWLEDGE_QA", "W3_LONG_CONTEXT"):
        for task in wl[w_name]:
            by_stratum.setdefault(str(task["stratum"]), []).append(task)
    # Interleave strata round-robin so partial budget halts (if ever triggered) stay balanced
    selected: list[dict[str, Any]] = []
    for idx in range(k_per_stratum):
        for s_name in STRATA_ORDER:
            items = by_stratum.get(s_name, [])
            if idx < len(items):
                selected.append(items[idx])
    return selected


def counterbalanced_arm_order(task_id: str) -> tuple[str, tuple[ArmSpec, ...]]:
    """Deterministic counterbalanced 3-arm execution permutation."""
    digest = hashlib.sha256(f"{GATE3_AB_SEED}:{task_id}".encode()).hexdigest()
    perm_idx = int(digest, 16) % len(ARM_PERMS)
    perm = ARM_PERMS[perm_idx]
    order_code = "".join(
        "F" if a[0] == "baseline_floor" else ("M" if a[0] == "baseline_mid" else "Q")
        for a in perm
    )
    return order_code, perm


def estimate_triplet_headroom_usd(task: dict[str, Any]) -> float:
    """Conservative 3-arm headroom estimate before dispatching a task triplet."""
    stratum = str(task["stratum"])
    if stratum == "W3b_stateful_repo":
        return 0.24
    if stratum == "W3a_static_5turn_kv":
        return 0.10
    if stratum == "W1a_multi_turn_repo":
        return 0.08
    return 0.04


def summarize_gate3_ab(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute paired 3-arm Pareto frontier, routing breakdown, and per-stratum stats."""
    by_pair: dict[str, dict[str, dict[str, Any]]] = {}
    for r in rows:
        arm_label = str(r.get("arm_label") or r.get("arm"))
        by_pair.setdefault(str(r["pair_id"]), {})[arm_label] = r

    complete_pairs = [
        p
        for p in by_pair.values()
        if all(a in p for a in ("baseline_floor", "baseline_mid", "quadgate_ecc"))
    ]
    n_pairs = len(complete_pairs)

    def _arm_agg(arm_key: str, pairs: list[dict[str, dict[str, Any]]]) -> dict[str, Any]:
        sub = [p[arm_key] for p in pairs]
        passed = sum(1 for r in sub if r["passed"])
        cost = sum(float(r["total_billed_cost_usd"]) for r in sub)
        walls = [float(r["total_wall_clock_ms"]) / 1000.0 for r in sub]
        routed_models: dict[str, int] = {}
        promotions = 0
        for r in sub:
            rm = str(r.get("routed_model") or r.get("model"))
            routed_models[rm] = routed_models.get(rm, 0) + 1
            if int(r.get("gate4_retries") or 0) > 0:
                promotions += 1
        return {
            "n": len(sub),
            "passed": passed,
            "pass_at_1": round(passed / len(sub), 6) if sub else 0.0,
            "total_cost_usd": round(cost, 6),
            "wall_p50_s": round(statistics.median(walls), 3) if walls else 0.0,
            "wall_mean_s": round(statistics.mean(walls), 3) if walls else 0.0,
            "routed_models": routed_models,
            "gate4_promotions": promotions,
        }

    overall = {
        k: _arm_agg(k, complete_pairs)
        for k in ("baseline_floor", "baseline_mid", "quadgate_ecc")
    }

    by_stratum_summary: dict[str, Any] = {}
    for s_name in STRATA_ORDER:
        s_pairs = [p for p in complete_pairs if p["quadgate_ecc"]["stratum"] == s_name]
        if s_pairs:
            by_stratum_summary[s_name] = {
                k: _arm_agg(k, s_pairs)
                for k in ("baseline_floor", "baseline_mid", "quadgate_ecc")
            }

    fl = overall["baseline_floor"]
    md = overall["baseline_mid"]
    qg = overall["quadgate_ecc"]

    def _dominates(a: dict[str, Any], b: dict[str, Any]) -> bool:
        better_or_eq = a["pass_at_1"] >= b["pass_at_1"] and a["total_cost_usd"] <= b["total_cost_usd"]
        strictly_better = a["pass_at_1"] > b["pass_at_1"] or a["total_cost_usd"] < b["total_cost_usd"]
        return better_or_eq and strictly_better

    cost_vs_mid_pct = (
        round(((qg["total_cost_usd"] - md["total_cost_usd"]) / md["total_cost_usd"]) * 100.0, 2)
        if md["total_cost_usd"] > 0
        else 0.0
    )
    cost_vs_floor_ratio = (
        round(qg["total_cost_usd"] / fl["total_cost_usd"], 2)
        if fl["total_cost_usd"] > 0
        else 0.0
    )

    per_task = []
    for pid, p in sorted(by_pair.items()):
        if not all(a in p for a in ("baseline_floor", "baseline_mid", "quadgate_ecc")):
            continue
        q = p["quadgate_ecc"]
        f = p["baseline_floor"]
        m = p["baseline_mid"]
        per_task.append(
            {
                "task_id": q["task_id"],
                "stratum": q["stratum"],
                "routed_model": q["routed_model"],
                "gate4_retries": q["gate4_retries"],
                "floor_pass": f["passed"],
                "floor_cost": round(f["total_billed_cost_usd"], 6),
                "mid_pass": m["passed"],
                "mid_cost": round(m["total_billed_cost_usd"], 6),
                "qg_pass": q["passed"],
                "qg_cost": round(q["total_billed_cost_usd"], 6),
            }
        )

    return {
        "complete_triplets": n_pairs,
        "overall": overall,
        "comparisons": {
            "qg_cost_delta_vs_mid_pct": cost_vs_mid_pct,
            "qg_pass_delta_vs_mid_pp": round((qg["pass_at_1"] - md["pass_at_1"]) * 100.0, 2),
            "qg_pass_delta_vs_floor_pp": round((qg["pass_at_1"] - fl["pass_at_1"]) * 100.0, 2),
            "qg_cost_ratio_vs_floor": cost_vs_floor_ratio,
            "floor_strictly_dominates_qg": _dominates(fl, qg),
            "mid_strictly_dominates_qg": _dominates(md, qg),
            "qg_strictly_dominates_mid": _dominates(qg, md),
            "qg_strictly_dominates_floor": _dominates(qg, fl),
            "qg_on_pareto_frontier": not (_dominates(fl, qg) or _dominates(md, qg)),
        },
        "by_stratum": by_stratum_summary,
        "per_task": per_task,
    }


async def execute_gate3_ab(
    *,
    out_dir: Path,
    max_spend_usd: float,
    k_per_stratum: int = 3,
    concurrency: int = 4,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    ts_start = utc_now_iso()
    api_key = resolve_live_google_api_key()
    out_dir.mkdir(parents=True, exist_ok=True)

    preflight, thinking_cfgs = await run_preflight_probes(api_key, out_dir)
    budget_guard = StrictBudgetGuard(max_spend_usd=max_spend_usd)
    budget_guard.settle_partial_and_keep(0, float(preflight["preflight_total_cost_usd"]))

    tasks = select_stratified_tasks(k_per_stratum=k_per_stratum)
    receipts_path = out_dir / "raw_receipts.jsonl"
    turn_events_path = out_dir / "turn_events.jsonl"
    existing_keys: set[tuple[str, str]] = set()
    existing_spend = 0.0
    if receipts_path.is_file():
        for ln in receipts_path.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                r = json.loads(ln)
                existing_keys.add((str(r["pair_id"]), str(r.get("arm_label") or r["arm"])))
                existing_spend += float(r["total_billed_cost_usd"])
        if existing_spend > 0:
            budget_guard.settle_partial_and_keep(0, existing_spend)

    write_lock = asyncio.Lock()
    client = Phase3GeminiClient(api_key, budget_guard, thinking_cfgs)
    completed = 0
    halted_by_budget = False

    async def _append_rows(rows: list[dict[str, Any]]) -> None:
        async with write_lock:
            turn_rows: list[dict[str, Any]] = []
            clean_rows: list[dict[str, Any]] = []
            for r in rows:
                rc = dict(r)
                for ev in rc.pop("_turn_events", []):
                    ev["arm_label"] = rc.get("arm_label")
                    turn_rows.append(ev)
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

    sem = asyncio.Semaphore(concurrency)

    async def _run_triplet(task: dict[str, Any]) -> bool:
        nonlocal completed, halted_by_budget
        async with sem:
            if halted_by_budget:
                return False
            pair_id = f"{task['workload']}:{task['task_id']}:gate3_floor_ab"
            if all((pair_id, a[0]) in existing_keys for a in ALL_ARMS):
                return True
            if not budget_guard.can_start_pair(estimate_triplet_headroom_usd(task)):
                halted_by_budget = True
                return False

            order_code, perm = counterbalanced_arm_order(str(task["task_id"]))
            results: list[dict[str, Any]] = []
            try:
                for pos, (arm_label, runner_arm, req_model) in enumerate(perm, start=1):
                    rec = await run_one_arm(
                        client,
                        task,
                        requested_model=req_model,
                        arm=runner_arm,
                        pair_id=pair_id,
                        execution_order=order_code,
                        position_in_pair=pos,
                    )
                    rec["arm_label"] = arm_label
                    results.append(rec)
            except (BudgetExceededError, BillingDepletedError) as exc:
                halted_by_budget = True
                print(f"[BUDGET HALT] {pair_id}: {exc}", flush=True)
                return False

            shas = {r["sys_prompt_sha256"] for r in results}
            assert len(shas) == 1, f"sys_prompt_sha256 mismatch across arms on {pair_id}: {shas}"
            await _append_rows(results)
            for r in results:
                existing_keys.add((pair_id, str(r["arm_label"])))
            completed += 1
            snap = budget_guard.snapshot()
            by_l = {r["arm_label"]: r for r in results}
            print(
                f"[{completed:02d}/{len(tasks)} | {time.perf_counter() - t0:.1f}s | "
                f"${snap['spent_usd']:.4f}/${snap['max_spend_usd']:.2f}] "
                f"{task['stratum']:24s} {task['task_id']:18s} ({order_code}) | "
                f"fl={by_l['baseline_floor']['passed']}(${by_l['baseline_floor']['total_billed_cost_usd']:.4f}) "
                f"mid={by_l['baseline_mid']['passed']}(${by_l['baseline_mid']['total_billed_cost_usd']:.4f}) "
                f"qg={by_l['quadgate_ecc']['passed']}->{by_l['quadgate_ecc']['routed_model']}"
                f"(${by_l['quadgate_ecc']['total_billed_cost_usd']:.4f})",
                flush=True,
            )
            return True

    try:
        print(
            f"=== Gate 3 Floor Router Live 3-Arm A/B (n={len(tasks)} tasks, "
            f"k={k_per_stratum}/stratum, cap=${max_spend_usd:.2f}) ===",
            flush=True,
        )
        await asyncio.gather(*[_run_triplet(t) for t in tasks])
    finally:
        await client.close()

    all_rows = (
        [
            json.loads(ln)
            for ln in receipts_path.read_text(encoding="utf-8").splitlines()
            if ln.strip()
        ]
        if receipts_path.is_file()
        else []
    )
    sha_valid = sum(1 for r in all_rows if r.get("receipt_sha256") == compute_v2_receipt_sha256(r))
    receipts_sum_usd = sum(float(r["total_billed_cost_usd"]) for r in all_rows)
    snap_end = budget_guard.snapshot()
    summary = summarize_gate3_ab(all_rows)
    (out_dir / "gate3_ab_summary.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8"
    )

    git_head_sha = (
        await asyncio.to_thread(
            subprocess.check_output,
            ["git", "rev-parse", "HEAD"],
            cwd=str(REPO_ROOT),
            text=True,
        )
    ).strip()
    manifest = {
        "experiment": "gate3_floor_router_live_3arm_ab_2026_12",
        "git_head_sha": git_head_sha,
        "seed": GATE3_AB_SEED,
        "k_per_stratum": k_per_stratum,
        "strata": list(STRATA_ORDER),
        "timestamp_start_utc": ts_start,
        "timestamp_end_utc": utc_now_iso(),
        "wall_clock_seconds": round(time.perf_counter() - t0, 2),
        "budget_cap_usd": max_spend_usd,
        "preflight_spend_usd": preflight["preflight_total_cost_usd"],
        "receipts_billed_spend_usd": round(receipts_sum_usd, 8),
        "budget_guard_total_settled_usd": snap_end["spent_usd"],
        "halted_by_budget_cap": halted_by_budget,
        "total_receipt_rows": len(all_rows),
        "valid_receipt_sha256_rows": sha_valid,
        "raw_receipts_file_sha256": (
            hashlib.sha256(receipts_path.read_bytes()).hexdigest()
            if receipts_path.is_file()
            else ""
        ),
        "summary_file_sha256": hashlib.sha256(
            (out_dir / "gate3_ab_summary.json").read_bytes()
        ).hexdigest(),
    }
    (out_dir / "run_manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    print("\n=== GATE 3 LIVE A/B SUMMARY ===", flush=True)
    print(json.dumps(summary["overall"], indent=2), flush=True)
    print(json.dumps(summary["comparisons"], indent=2), flush=True)
    print("MANIFEST:", json.dumps(manifest, indent=2), flush=True)
    return {"manifest": manifest, "summary": summary}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--out-dir",
        type=Path,
        default=REPO_ROOT / "benchmarks" / "reports" / "proof_2026_12_gate3_live",
    )
    ap.add_argument("--max-spend-usd", type=float, default=1.25)
    ap.add_argument("--k-per-stratum", type=int, default=3)
    ap.add_argument("--concurrency", type=int, default=4)
    args = ap.parse_args()
    asyncio.run(
        execute_gate3_ab(
            out_dir=args.out_dir,
            max_spend_usd=args.max_spend_usd,
            k_per_stratum=args.k_per_stratum,
            concurrency=args.concurrency,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
