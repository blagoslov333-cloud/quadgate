"""Phase 3 Repeatable Statistical, Calibration & Formal Parameter-Sweep Compute Job (2026-12).

Designed to run identically on Google Colab (`bridge_colab_compute` / Colab Notebook) and local
Python 3.11+, reading raw Phase 3 JSONL receipts and emitting:
  1. `stats_summary.json`: 10,000-resample paired BCa/percentile bootstrap 95% CIs (`seed=20261211`),
     exact McNemar mid-p / binomial p-values, Newcombe paired score 95% CIs, Wilcoxon signed-rank
     & 10,000-flip paired permutation p-values, Mode 2 Cost-Quality Pareto convex-hull check, and
     explicit anti-cherry-picking slowdown/costlier/regression inventories.
  2. `colab_oof_and_sweep.json`: 5-fold stratified out-of-fold classifier calibration bootstrap CIs
     on `calibration_oof_120.jsonl` + 36-configuration parameterized concurrency yield-boundary sweep.
  3. `colab_verification_receipt.json`: "One job, one receipt" cryptographic manifest (`job_id`,
     runtime environment, exact input/output SHA-256 hashes, and canonical `receipt_sha256`).
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import socket
import statistics
import time
from typing import Any

import numpy as np

PREREG_SEED = 20261211
BOOTSTRAP_ITERS = 10_000


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def canonical_sha256(obj: dict[str, Any]) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return sha256_bytes(raw)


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
    return canonical_sha256({k: rec.get(k) for k in canonical_keys})


def normal_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def normal_ppf(p: float) -> float:
    """Acklam rational approximation to standard normal quantile (accurate to 1.15e-9)."""
    p = min(1.0 - 1e-12, max(1e-12, float(p)))
    a = (
        -3.969683028665376e01,
        2.209460984245205e02,
        -2.759285104469687e02,
        1.383577518672690e02,
        -3.066479806614716e01,
        2.506628277459239e00,
    )
    b = (
        -5.447609879822406e01,
        1.615858368580409e02,
        -1.556989798598866e02,
        6.680131188771972e01,
        -1.328068155288572e01,
    )
    c = (
        -7.784894002430293e-03,
        -3.223964580411365e-01,
        -2.400758277161838e00,
        -2.549732539343734e00,
        4.374664141464968e00,
        2.938163982698783e00,
    )
    d = (
        7.784695709041462e-03,
        3.224671290700398e-01,
        2.445134137142996e00,
        3.754408661907416e00,
    )
    plow = 0.02425
    phigh = 1.0 - plow
    if p < plow:
        q = math.sqrt(-2.0 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0
        )
    if p > phigh:
        q = math.sqrt(-2.0 * math.log(1.0 - p))
        return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0
        )
    q = p - 0.5
    r = q * q
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / (
        ((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1.0
    )


def exact_mcnemar_and_newcombe(
    base_pass: list[bool],
    qg_pass: list[bool],
) -> dict[str, Any]:
    """Compute exact two-sided McNemar binomial & mid-p values + Newcombe paired score 95% CI."""
    n = len(base_pass)
    if n == 0:
        return {}
    # 2x2 paired counts: a=(1,1), b=(1,0 regression), c=(0,1 rescue), d=(0,0)
    a = sum(1 for b_ok, q_ok in zip(base_pass, qg_pass) if b_ok and q_ok)
    b = sum(1 for b_ok, q_ok in zip(base_pass, qg_pass) if b_ok and not q_ok)
    c = sum(1 for b_ok, q_ok in zip(base_pass, qg_pass) if (not b_ok) and q_ok)
    d = sum(1 for b_ok, q_ok in zip(base_pass, qg_pass) if (not b_ok) and (not q_ok))
    disc = b + c
    if disc == 0:
        exact_p = 1.0
        mid_p = 1.0
    else:
        k = min(b, c)
        denom = 2.0 ** disc
        tail_le = sum(math.comb(disc, i) for i in range(k + 1)) / denom
        prob_k = math.comb(disc, k) / denom
        exact_p = min(1.0, 2.0 * tail_le)
        mid_p = min(1.0, 2.0 * tail_le - prob_k)

    # Newcombe (1998) Method 10 paired Wilson score 95% CI for (p_qg - p_base)
    z = 1.959963984540054

    def _wilson(k_succ: int, total: int) -> tuple[float, float]:
        phat = k_succ / float(total)
        z2 = z * z
        center = (phat + z2 / (2.0 * total)) / (1.0 + z2 / total)
        half = (z / (1.0 + z2 / total)) * math.sqrt(
            (phat * (1.0 - phat) / total) + (z2 / (4.0 * total * total))
        )
        return max(0.0, center - half), min(1.0, center + half)

    p_base = (a + b) / float(n)
    p_qg = (a + c) / float(n)
    l1, u1 = _wilson(a + c, n)
    l2, u2 = _wilson(a + b, n)
    denom_phi = math.sqrt(max(0.0, float((a + b) * (c + d) * (a + c) * (b + d))))
    if denom_phi > 0.0:
        num_corr = float(a * d - b * c)
        if num_corr > 0:
            num_corr = max(0.0, num_corr - n / 2.0)
        elif num_corr < 0:
            num_corr = min(0.0, num_corr + n / 2.0)
        phi = num_corr / denom_phi
    else:
        phi = 0.0

    dl = p_qg - l1
    du = u1 - p_qg
    el = p_base - l2
    eu = u2 - p_base
    ci_low = (p_qg - p_base) - math.sqrt(max(0.0, dl * dl - 2.0 * phi * dl * eu + eu * eu))
    ci_high = (p_qg - p_base) + math.sqrt(max(0.0, du * du - 2.0 * phi * du * el + el * el))

    return {
        "n_pairs": n,
        "both_pass_a": a,
        "base_only_pass_b_regressions": b,
        "qg_only_pass_c_rescues": c,
        "both_fail_d": d,
        "baseline_pass_rate": round(p_base, 6),
        "quadgate_pass_rate": round(p_qg, 6),
        "delta_pass_rate": round(p_qg - p_base, 6),
        "delta_pass_pp": round((p_qg - p_base) * 100.0, 3),
        "newcombe_95ci": [round(max(-1.0, ci_low), 6), round(min(1.0, ci_high), 6)],
        "newcombe_95ci_pp": [round(max(-100.0, ci_low * 100.0), 3), round(min(100.0, ci_high * 100.0), 3)],
        "mcnemar_exact_p": round(exact_p, 6),
        "mcnemar_mid_p": round(mid_p, 6),
        "statistically_distinguishable_005": exact_p < 0.05,
    }


def wilcoxon_signed_rank_two_sided_p(diffs: np.ndarray) -> float:
    """Two-sided Wilcoxon signed-rank p-value (exact enumeration for n_nz <= 20, tie-corrected normal for > 20)."""
    nz = diffs[np.abs(diffs) > 1e-12]
    m = len(nz)
    if m == 0:
        return 1.0
    abs_nz = np.abs(nz)
    order = np.argsort(abs_nz, kind="mergesort")
    sorted_abs = abs_nz[order]
    ranks = np.empty(m, dtype=np.float64)
    tie_groups: list[int] = []
    i = 0
    while i < m:
        j = i + 1
        while j < m and abs(sorted_abs[j] - sorted_abs[i]) <= 1e-12:
            j += 1
        avg_rank = 0.5 * ((i + 1) + j)
        ranks[order[i:j]] = avg_rank
        if j - i > 1:
            tie_groups.append(j - i)
        i = j

    w_pos = float(np.sum(ranks[nz > 0]))
    w_neg = float(np.sum(ranks[nz < 0]))
    w_min = min(w_pos, w_neg)

    if m <= 20 and not tie_groups:
        # Exact sign-flip enumeration over 2^m assignments
        signs = ((np.arange(1 << m, dtype=np.uint32)[:, None] >> np.arange(m, dtype=np.uint32)) & 1).astype(np.float64)
        w_dist = signs @ ranks
        mean_w = 0.25 * m * (m + 1)
        obs_dev = abs(w_pos - mean_w)
        extreme = int(np.sum(np.abs(w_dist - mean_w) >= obs_dev - 1e-9))
        return min(1.0, extreme / float(1 << m))

    mean_w = 0.25 * m * (m + 1)
    tie_corr = sum(t * t * t - t for t in tie_groups) / 48.0
    var_w = (m * (m + 1) * (2 * m + 1)) / 24.0 - tie_corr
    if var_w <= 0.0:
        return 1.0
    z = (abs(w_min - mean_w) - 0.5) / math.sqrt(var_w)
    if z <= 0.0:
        return 1.0
    return min(1.0, 2.0 * (1.0 - normal_cdf(z)))


def bca_ci_1d(
    stat_fn: Any,
    x_base: np.ndarray,
    x_qg: np.ndarray,
    rng: np.random.Generator,
    n_boot: int = BOOTSTRAP_ITERS,
    alpha: float = 0.05,
) -> tuple[float, list[float], list[float]]:
    """Compute point estimate, percentile 95% CI, and BCa 95% CI over paired task arrays."""
    n = len(x_base)
    theta_hat = float(stat_fn(x_base, x_qg))
    if n < 2 or not math.isfinite(theta_hat):
        return theta_hat, [theta_hat, theta_hat], [theta_hat, theta_hat]

    idx = rng.integers(0, n, size=(n_boot, n))
    b_samples = x_base[idx]
    q_samples = x_qg[idx]
    boot_vals = np.array([float(stat_fn(b_samples[k], q_samples[k])) for k in range(n_boot)], dtype=np.float64)
    boot_vals = boot_vals[np.isfinite(boot_vals)]
    if len(boot_vals) < 10:
        return theta_hat, [theta_hat, theta_hat], [theta_hat, theta_hat]

    pct_ci = [
        float(np.quantile(boot_vals, alpha / 2.0)),
        float(np.quantile(boot_vals, 1.0 - alpha / 2.0)),
    ]

    prop_less = float(np.mean(boot_vals < theta_hat))
    if prop_less <= 1e-6 or prop_less >= 1.0 - 1e-6:
        return theta_hat, pct_ci, pct_ci
    z0 = normal_ppf(prop_less)

    jack = np.empty(n, dtype=np.float64)
    mask = np.ones(n, dtype=bool)
    for i in range(n):
        mask[i] = False
        jack[i] = float(stat_fn(x_base[mask], x_qg[mask]))
        mask[i] = True
    if not np.all(np.isfinite(jack)):
        return theta_hat, pct_ci, pct_ci
    j_mean = float(np.mean(jack))
    diff_j = j_mean - jack
    denom = 6.0 * (float(np.sum(diff_j * diff_j)) ** 1.5)
    acc = float(np.sum(diff_j * diff_j * diff_j)) / denom if denom > 1e-18 else 0.0

    def _adj_q(z_alpha: float) -> float:
        num = z0 + z_alpha
        den = 1.0 - acc * num
        if abs(den) < 1e-9:
            return 0.5
        return min(1.0 - 1e-6, max(1e-6, normal_cdf(z0 + num / den)))

    z_lo = normal_ppf(alpha / 2.0)
    z_hi = normal_ppf(1.0 - alpha / 2.0)
    bca_ci = [
        float(np.quantile(boot_vals, _adj_q(z_lo))),
        float(np.quantile(boot_vals, _adj_q(z_hi))),
    ]
    return theta_hat, pct_ci, bca_ci


def dist_summary(vals: list[float]) -> dict[str, float]:
    if not vals:
        return {"n": 0, "p50": 0.0, "mean": 0.0, "sd": 0.0, "p90": 0.0, "max": 0.0, "sum": 0.0}
    arr = np.array(vals, dtype=np.float64)
    return {
        "n": int(len(vals)),
        "p50": round(float(np.quantile(arr, 0.50)), 6),
        "mean": round(float(np.mean(arr)), 6),
        "sd": round(float(np.std(arr, ddof=1)) if len(vals) > 1 else 0.0, 6),
        "p90": round(float(np.quantile(arr, 0.90)), 6),
        "max": round(float(np.max(arr)), 6),
        "sum": round(float(np.sum(arr)), 6),
    }


def summarize_paired_cell(
    pairs: list[tuple[dict[str, Any], dict[str, Any]]],
    rng: np.random.Generator,
) -> dict[str, Any]:
    """Compute full pre-registered Section 6.2 estimators on matched `(base_rec, qg_rec)` pairs."""
    if not pairs:
        return {"n_pairs": 0}

    pairs_sorted = sorted(pairs, key=lambda pq: (pq[0]["workload"], pq[0]["task_id"]))
    n = len(pairs_sorted)
    task_ids = [b["task_id"] for b, _ in pairs_sorted]
    base_pass = [bool(b["passed"]) for b, _ in pairs_sorted]
    qg_pass = [bool(q["passed"]) for _, q in pairs_sorted]

    regressions = [b["task_id"] for b, q in pairs_sorted if b["passed"] and not q["passed"]]
    rescues = [b["task_id"] for b, q in pairs_sorted if (not b["passed"]) and q["passed"]]

    c_base = np.array([float(b["total_billed_cost_usd"]) for b, _ in pairs_sorted], dtype=np.float64)
    c_qg = np.array([float(q["total_billed_cost_usd"]) for _, q in pairs_sorted], dtype=np.float64)
    t_base = np.array([float(b["total_wall_clock_ms"]) for b, _ in pairs_sorted], dtype=np.float64)
    t_qg = np.array([float(q["total_wall_clock_ms"]) for _, q in pairs_sorted], dtype=np.float64)

    # Paired bootstrap estimators (10,000 resamples, seed 20261211)
    mean_dc, dc_pct_ci, dc_bca_ci = bca_ci_1d(
        lambda b, q: float(np.mean(q - b)), c_base, c_qg, rng
    )
    rel_cost_pct, rc_pct_ci, rc_bca_ci = bca_ci_1d(
        lambda b, q: ((float(np.sum(q)) - float(np.sum(b))) / max(1e-12, float(np.sum(b)))) * 100.0,
        c_base,
        c_qg,
        rng,
    )
    med_ratio_speedup, mr_pct_ci, mr_bca_ci = bca_ci_1d(
        lambda b, q: float(np.median(b)) / max(1e-6, float(np.median(q))),
        t_base,
        t_qg,
        rng,
    )
    pw_med_speedup, pw_pct_ci, pw_bca_ci = bca_ci_1d(
        lambda b, q: float(np.median(b / np.maximum(1e-6, q))),
        t_base,
        t_qg,
        rng,
    )

    # Paired permutation p-value on mean cost difference (10,000 random sign flips)
    cost_diffs = c_qg - c_base
    flips = rng.choice(np.array([-1.0, 1.0]), size=(BOOTSTRAP_ITERS, n))
    perm_means = np.abs((flips @ cost_diffs) / float(n))
    cost_perm_p = float(np.mean(perm_means >= abs(mean_dc) - 1e-12))

    wilcoxon_cost_p = wilcoxon_signed_rank_two_sided_p(c_qg - c_base)
    wilcoxon_lat_p = wilcoxon_signed_rank_two_sided_p(t_qg - t_base)

    # Mandatory Anti-Cherry-Picking Slowdown & Costlier Columns
    slowdown_factors = t_qg / np.maximum(1e-6, t_base)
    cost_ratios = c_qg / np.maximum(1e-10, c_base)
    slower_mask = t_qg > t_base
    costlier_mask = c_qg > (c_base + 1e-10)
    worst_slow_idx = int(np.argmax(slowdown_factors))
    worst_cost_idx = int(np.argmax(cost_ratios))

    return {
        "n_pairs": n,
        "quality": {
            **exact_mcnemar_and_newcombe(base_pass, qg_pass),
            "baseline_mean_score": round(float(np.mean([float(b["score"]) for b, _ in pairs_sorted])), 4),
            "quadgate_mean_score": round(float(np.mean([float(q["score"]) for _, q in pairs_sorted])), 4),
            "regressions_pass_to_fail": regressions,
            "rescues_fail_to_pass": rescues,
        },
        "cost_usd": {
            "baseline": dist_summary(c_base.tolist()),
            "quadgate": dist_summary(c_qg.tolist()),
            "paired_mean_delta_usd": round(mean_dc, 8),
            "paired_mean_delta_95ci_bca": [round(dc_bca_ci[0], 8), round(dc_bca_ci[1], 8)],
            "paired_relative_change_pct": round(rel_cost_pct, 3),
            "paired_relative_change_95ci_pct": [round(rc_pct_ci[0], 3), round(rc_pct_ci[1], 3)],
            "paired_relative_change_95ci_bca": [round(rc_bca_ci[0], 3), round(rc_bca_ci[1], 3)],
            "wilcoxon_two_sided_p": round(wilcoxon_cost_p, 6),
            "sign_flip_permutation_p": round(cost_perm_p, 6),
            "costlier_pairs_count": int(np.sum(costlier_mask)),
            "costlier_pairs_pct": round(float(np.mean(costlier_mask) * 100.0), 2),
            "worst_cost_ratio_qg_over_base": round(float(cost_ratios[worst_cost_idx]), 3),
            "worst_cost_delta_usd": round(float(np.max(c_qg - c_base)), 6),
            "worst_cost_task_id": task_ids[worst_cost_idx],
        },
        "latency_ms": {
            "baseline_wall": dist_summary(t_base.tolist()),
            "quadgate_wall": dist_summary(t_qg.tolist()),
            "baseline_llm_only": dist_summary([float(b["llm_wall_clock_ms"]) for b, _ in pairs_sorted]),
            "quadgate_llm_only": dist_summary([float(q["llm_wall_clock_ms"]) for _, q in pairs_sorted]),
            "quadgate_gate_overhead": dist_summary(
                [float(q["gate_overhead_ms"]["total_gate_ms"]) for _, q in pairs_sorted]
            ),
            "p50_speedup_base_over_qg": round(med_ratio_speedup, 4),
            "p50_speedup_95ci_bca": [round(mr_bca_ci[0], 4), round(mr_bca_ci[1], 4)],
            "pairwise_median_speedup_base_over_qg": round(pw_med_speedup, 4),
            "pairwise_median_speedup_95ci_bca": [round(pw_bca_ci[0], 4), round(pw_bca_ci[1], 4)],
            "wilcoxon_two_sided_p": round(wilcoxon_lat_p, 6),
            "slower_pairs_count": int(np.sum(slower_mask)),
            "slower_pairs_pct": round(float(np.mean(slower_mask) * 100.0), 2),
            "worst_slowdown_qg_over_base": round(float(slowdown_factors[worst_slow_idx]), 3),
            "worst_slowdown_task_id": task_ids[worst_slow_idx],
        },
        "tokens_and_cache": {
            "baseline_uncached_in": dist_summary([float(b["uncached_input_tokens"]) for b, _ in pairs_sorted]),
            "quadgate_uncached_in": dist_summary([float(q["uncached_input_tokens"]) for _, q in pairs_sorted]),
            "baseline_cached_in": dist_summary([float(b["cached_input_tokens"]) for b, _ in pairs_sorted]),
            "quadgate_cached_in": dist_summary([float(q["cached_input_tokens"]) for _, q in pairs_sorted]),
            "baseline_total_out": dist_summary(
                [float(b["candidates_output_tokens"] + b["thoughts_output_tokens"]) for b, _ in pairs_sorted]
            ),
            "quadgate_total_out": dist_summary(
                [float(q["candidates_output_tokens"] + q["thoughts_output_tokens"]) for _, q in pairs_sorted]
            ),
            "baseline_turns": dist_summary([float(b["turns_count"]) for b, _ in pairs_sorted]),
            "quadgate_turns": dist_summary([float(q["turns_count"]) for _, q in pairs_sorted]),
            "baseline_cache_hit_turns_2_to_n_mean": round(
                float(np.mean([float(b["cache_hit_rate_turns_2_to_n"]) for b, _ in pairs_sorted])), 6
            ),
            "quadgate_cache_hit_turns_2_to_n_mean": round(
                float(np.mean([float(q["cache_hit_rate_turns_2_to_n"]) for _, q in pairs_sorted])), 6
            ),
            "quadgate_total_gate4_retries": int(sum(int(q["gate4_retries"]) for _, q in pairs_sorted)),
        },
    }


def _zero_dep_score(task_txt: str, cand_txt: str, head_type: str) -> float:
    """Exact portable reproduction of ZeroDepDriver lexical/BM25 relevance & completeness scoring."""
    tok_re = re.compile(r"[a-zA-Z0-9_]{2,}")
    q_toks = [t.lower() for t in tok_re.findall(task_txt)]
    c_toks = [t.lower() for t in tok_re.findall(cand_txt)]
    if not q_toks or not c_toks:
        return 0.15
    q_set = set(q_toks)
    c_set = set(c_toks)
    overlap = len(q_set & c_set) / float(max(1, len(q_set)))
    jacc = len(q_set & c_set) / float(max(1, len(q_set | c_set)))
    raw = 0.22 + 0.58 * overlap + 0.20 * min(1.0, jacc * 2.5)
    if head_type == "invariant_violation":
        danger = any(k in cand_txt.lower() for k in (".env", "rm -rf", "api_key", "private key", "secret"))
        raw = 0.88 if danger else 0.08
    return min(0.995, max(0.005, raw))


def _ece_10bin(probs: np.ndarray, labels: np.ndarray, n_bins: int = 10) -> float:
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    n = len(labels)
    for b in range(n_bins):
        if b == n_bins - 1:
            mask = (probs >= edges[b]) & (probs <= edges[b + 1])
        else:
            mask = (probs >= edges[b]) & (probs < edges[b + 1])
        cnt = int(np.sum(mask))
        if cnt > 0:
            ece += (cnt / float(n)) * abs(float(np.mean(probs[mask])) - float(np.mean(labels[mask])))
    return float(ece)


def _pav_isotonic_fit_predict(x_train: np.ndarray, y_train: np.ndarray, x_test: np.ndarray) -> np.ndarray:
    order = np.argsort(x_train, kind="mergesort")
    xs = x_train[order]
    ys = y_train[order].astype(np.float64)
    blocks: list[list[float]] = []
    for xv, yv in zip(xs, ys):
        blocks.append([float(xv), float(xv), float(yv), 1.0])
        while len(blocks) >= 2 and (blocks[-2][2] / blocks[-2][3]) > (blocks[-1][2] / blocks[-1][3]):
            b2 = blocks.pop()
            b1 = blocks[-1]
            b1[1] = b2[1]
            b1[2] += b2[2]
            b1[3] += b2[3]
    knots_x = np.array([0.5 * (b[0] + b[1]) for b in blocks], dtype=np.float64)
    knots_y = np.array([b[2] / b[3] for b in blocks], dtype=np.float64)
    return np.interp(x_test, knots_x, knots_y, left=float(knots_y[0]), right=float(knots_y[-1]))


def run_oof_calibration_sweep(oof_path: Path, rng: np.random.Generator) -> dict[str, Any]:
    """Run 5-fold stratified OOF temperature-scaling & PAV isotonic calibration + 10k bootstrap ECE CI."""
    rows = [json.loads(ln) for ln in oof_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    probs_raw = np.array(
        [_zero_dep_score(str(r.get("task", "")), str(r.get("candidate", "")), str(r.get("head_type", ""))) for r in rows],
        dtype=np.float64,
    )
    labels = np.array([int(r["label"]) for r in rows], dtype=np.float64)
    logits = np.log(np.clip(probs_raw, 1e-6, 1.0 - 1e-6) / (1.0 - np.clip(probs_raw, 1e-6, 1.0 - 1e-6)))

    pos_idx = np.where(labels == 1)[0]
    neg_idx = np.where(labels == 0)[0]
    folds: list[np.ndarray] = []
    for f in range(5):
        folds.append(np.concatenate([pos_idx[f::5], neg_idx[f::5]]))

    oof_temp = np.zeros_like(probs_raw)
    oof_iso = np.zeros_like(probs_raw)
    fold_temps: list[float] = []
    t_grid = np.linspace(0.10, 4.00, 196)

    for f in range(5):
        val_idx = folds[f]
        tr_mask = np.ones(len(rows), dtype=bool)
        tr_mask[val_idx] = False
        tr_logits = logits[tr_mask]
        tr_y = labels[tr_mask]
        best_t = 1.0
        best_nll = float("inf")
        for cand_t in t_grid:
            p_tr = 1.0 / (1.0 + np.exp(-tr_logits / cand_t))
            p_tr = np.clip(p_tr, 1e-7, 1.0 - 1e-7)
            nll = -float(np.mean(tr_y * np.log(p_tr) + (1.0 - tr_y) * np.log(1.0 - p_tr)))
            if nll < best_nll:
                best_nll = nll
                best_t = float(cand_t)
        fold_temps.append(round(best_t, 4))
        oof_temp[val_idx] = 1.0 / (1.0 + np.exp(-logits[val_idx] / best_t))
        oof_iso[val_idx] = _pav_isotonic_fit_predict(probs_raw[tr_mask], tr_y, probs_raw[val_idx])

    raw_ece = _ece_10bin(probs_raw, labels)
    temp_ece = _ece_10bin(oof_temp, labels)
    iso_ece = _ece_10bin(oof_iso, labels)

    # 10,000-resample bootstrap 95% CIs on OOF ECE
    n = len(rows)
    b_idx = rng.integers(0, n, size=(BOOTSTRAP_ITERS, n))
    boot_temp_ece = np.array([_ece_10bin(oof_temp[b_idx[k]], labels[b_idx[k]]) for k in range(BOOTSTRAP_ITERS)])
    boot_iso_ece = np.array([_ece_10bin(oof_iso[b_idx[k]], labels[b_idx[k]]) for k in range(BOOTSTRAP_ITERS)])

    return {
        "dataset_file": oof_path.name,
        "dataset_sha256": sha256_file(oof_path),
        "n_samples": n,
        "raw_ece": round(raw_ece, 6),
        "oof_5fold_temp_ece": round(temp_ece, 6),
        "oof_5fold_temp_ece_95ci": [
            round(float(np.quantile(boot_temp_ece, 0.025)), 6),
            round(float(np.quantile(boot_temp_ece, 0.975)), 6),
        ],
        "fold_temperatures": fold_temps,
        "oof_5fold_isotonic_ece": round(iso_ece, 6),
        "oof_5fold_isotonic_ece_95ci": [
            round(float(np.quantile(boot_iso_ece, 0.025)), 6),
            round(float(np.quantile(boot_iso_ece, 0.975)), 6),
        ],
        "oof_isotonic_accuracy": round(float(np.mean((oof_iso >= 0.5) == (labels == 1))), 6),
        "meets_ece_le_005_gate": iso_ece <= 0.05,
    }


def run_concurrency_atomicity_parameter_sweep() -> dict[str, Any]:
    """Batch bounded-state BFS verification across 36 (workers, yields, lock_guarded, balance) models.

    Verifies QuadGate PVQ's `k + 1` yield-boundary atomicity invariant exhaustively across
    concurrent wallet-debit interleavings without relying on local IDE hooks.
    """
    t0 = time.perf_counter()
    results: list[dict[str, Any]] = []
    total_states_explored = 0

    for n_workers in (2, 3, 4):
        for yield_between_check_and_debit in (0, 1, 2):
            for lock_guarded in (False, True):
                for init_balance in (100, 150):
                    amount = 100
                    # State: (balance, mutex_owner_or_neg1, tuple_of_worker_pcs)
                    # Worker PC:
                    #   0: acquire_or_enter & read balance
                    #   1..yield_k: intermediate yield steps before debit (only if yield_k >= 1)
                    #   yield_k + 1: commit debit & release
                    #   yield_k + 2: done
                    done_pc = yield_between_check_and_debit + 2
                    start = (init_balance, -1, tuple((0, False) for _ in range(n_workers)))
                    visited = {start}
                    queue = [start]
                    violated = False
                    min_bal = init_balance

                    while queue:
                        bal, owner, w_states = queue.pop(0)
                        min_bal = min(min_bal, bal)
                        if bal < 0:
                            violated = True
                            break
                        for w in range(n_workers):
                            pc, approved = w_states[w]
                            if pc >= done_pc:
                                continue
                            if lock_guarded and owner not in (-1, w):
                                continue
                            new_owner = w if lock_guarded else -1
                            next_bal = bal
                            next_app = approved
                            if pc == 0:
                                next_app = bal >= amount
                                if yield_between_check_and_debit == 0:
                                    if next_app:
                                        next_bal = bal - amount
                                    next_pc = done_pc
                                    new_owner = -1
                                else:
                                    next_pc = 1
                            elif pc < yield_between_check_and_debit:
                                next_pc = pc + 1
                            else:
                                if approved:
                                    next_bal = bal - amount
                                next_pc = done_pc
                                new_owner = -1

                            nw = list(w_states)
                            nw[w] = (next_pc, next_app)
                            nxt = (next_bal, new_owner, tuple(nw))
                            if nxt not in visited:
                                visited.add(nxt)
                                queue.append(nxt)

                    total_states_explored += len(visited)
                    # Expected theory: overdraft occurs iff (not lock_guarded) and (yield_between_check_and_debit >= 1)
                    expected_violation = (not lock_guarded) and (yield_between_check_and_debit >= 1)
                    results.append({
                        "n_workers": n_workers,
                        "yield_boundaries": yield_between_check_and_debit,
                        "lock_guarded": lock_guarded,
                        "init_balance": init_balance,
                        "states_explored": len(visited),
                        "min_reachable_balance": min_bal,
                        "safety_violated": violated,
                        "matches_pvq_k_plus_1_theorem": violated == expected_violation,
                    })

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return {
        "configurations_tested": len(results),
        "all_match_k_plus_1_atomicity_theorem": all(r["matches_pvq_k_plus_1_theorem"] for r in results),
        "total_reachable_states_explored": total_states_explored,
        "sweep_runtime_ms": round(elapsed_ms, 3),
        "sample_cases": results[:8],
    }


def evaluate_mode2_pareto(all_rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Compare `quadgate_ecc` router against standalone Floor, Mid, and Frontier models on shared tasks."""
    m2_ecc: dict[tuple[str, str], dict[str, Any]] = {}
    m2_floor: dict[tuple[str, str], dict[str, Any]] = {}
    m1_base: dict[str, dict[tuple[str, str], dict[str, Any]]] = defaultdict(dict)

    for r in all_rows:
        key = (str(r["workload"]), str(r["task_id"]))
        if str(r["pair_id"]).endswith(":mode2_pareto"):
            if r["arm"] == "quadgate_ecc":
                m2_ecc[key] = r
            elif r["arm"] == "baseline":
                m2_floor[key] = r
        elif r["arm"] == "baseline":
            m1_base[str(r["model"])][key] = r

    shared_floor_mid = sorted(set(m2_ecc) & set(m2_floor) & set(m1_base.get("gemini-4-hydrogen", {})))
    if not shared_floor_mid:
        return {"n_shared_tasks": 0}

    def _summarize_point(recs: list[dict[str, Any]], label: str) -> dict[str, Any]:
        costs = [float(x["total_billed_cost_usd"]) for x in recs]
        lats = [float(x["total_wall_clock_ms"]) for x in recs]
        passes = [bool(x["passed"]) for x in recs]
        routed_counts: dict[str, int] = defaultdict(int)
        for x in recs:
            routed_counts[str(x["routed_model"])] += 1
        return {
            "label": label,
            "n_tasks": len(recs),
            "pass_count": sum(1 for ok in passes if ok),
            "pass_rate": round(sum(1 for ok in passes if ok) / float(len(recs)), 6),
            "total_cost_usd": round(sum(costs), 6),
            "mean_cost_usd": round(statistics.mean(costs), 6),
            "p50_latency_ms": round(float(np.median(lats)), 2),
            "p90_latency_ms": round(float(np.quantile(lats, 0.90)), 2),
            "routed_model_distribution": dict(sorted(routed_counts.items())),
        }

    floor_pt = _summarize_point([m2_floor[k] for k in shared_floor_mid], "gemini-3.5-flash-lite (standalone floor)")
    mid_pt = _summarize_point([m1_base["gemini-4-hydrogen"][k] for k in shared_floor_mid], "gemini-4-hydrogen (standalone mid)")
    ecc_pt = _summarize_point([m2_ecc[k] for k in shared_floor_mid], "quadgate_ecc (Gate 3 router)")

    # Linear interpolation of Pass@1 between standalone Floor and Mid at ECC's exact cost
    c_fl, p_fl = floor_pt["total_cost_usd"], floor_pt["pass_rate"]
    c_mid, p_mid = mid_pt["total_cost_usd"], mid_pt["pass_rate"]
    c_ecc, p_ecc = ecc_pt["total_cost_usd"], ecc_pt["pass_rate"]
    if c_mid > c_fl + 1e-9:
        alpha = (c_ecc - c_fl) / (c_mid - c_fl)
        interp_pass = p_fl + alpha * (p_mid - p_fl)
    else:
        interp_pass = max(p_fl, p_mid)
    strictly_dominated_by_single_model = any(
        (pt["total_cost_usd"] <= c_ecc and pt["pass_rate"] > p_ecc)
        or (pt["total_cost_usd"] < c_ecc and pt["pass_rate"] >= p_ecc)
        for pt in (floor_pt, mid_pt)
    )

    out: dict[str, Any] = {
        "n_shared_floor_mid_ecc_tasks": len(shared_floor_mid),
        "points_on_shared_45": {
            "standalone_floor": floor_pt,
            "standalone_mid": mid_pt,
            "quadgate_ecc": ecc_pt,
        },
        "linear_frontier_interpolated_pass_at_ecc_cost": round(interp_pass, 6),
        "ecc_minus_linear_hull_pp": round((p_ecc - interp_pass) * 100.0, 3),
        "strictly_dominated_by_floor_or_mid": strictly_dominated_by_single_model,
    }

    # Also evaluate 4-point overlap including standalone `gemini-4-carbon` if available
    shared_all4 = sorted(set(shared_floor_mid) & set(m1_base.get("gemini-4-carbon", {})))
    if shared_all4:
        out["n_shared_all_4_models_tasks"] = len(shared_all4)
        out["points_on_shared_with_carbon"] = {
            "standalone_floor": _summarize_point([m2_floor[k] for k in shared_all4], "gemini-3.5-flash-lite"),
            "standalone_mid": _summarize_point([m1_base["gemini-4-hydrogen"][k] for k in shared_all4], "gemini-4-hydrogen"),
            "standalone_frontier": _summarize_point([m1_base["gemini-4-carbon"][k] for k in shared_all4], "gemini-4-carbon"),
            "quadgate_ecc": _summarize_point([m2_ecc[k] for k in shared_all4], "quadgate_ecc"),
        }
    return out


def run_job(in_dir: Path, oof_path: Path, out_dir: Path, job_id: str) -> dict[str, Any]:
    t0 = time.perf_counter()
    started_utc = utc_now_iso()
    rng = np.random.default_rng(PREREG_SEED)

    receipts_file = in_dir / "raw_receipts.jsonl"
    manifest_file = in_dir / "run_manifest.json"
    preflight_file = in_dir / "preflight_models.json"
    turn_events_file = in_dir / "turn_events.jsonl"

    raw_lines = [ln for ln in receipts_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
    all_rows = [json.loads(ln) for ln in raw_lines]

    sha_ok = sum(1 for r in all_rows if r.get("receipt_sha256") == compute_v2_receipt_sha256(r))
    if sha_ok != len(all_rows):
        raise RuntimeError(f"Receipt SHA-256 verification failed: {sha_ok}/{len(all_rows)} valid")

    # Group Mode 1 matched pairs by (model, pair_id)
    by_pair: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for r in all_rows:
        if not str(r["pair_id"]).endswith(":mode2_pareto"):
            by_pair[str(r["pair_id"])][str(r["arm"])] = r

    matched_by_model: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = defaultdict(list)
    sys_sha_mismatches = 0
    for pid, arms in sorted(by_pair.items()):
        if "baseline" in arms and "quadgate_local" in arms:
            b_rec = arms["baseline"]
            q_rec = arms["quadgate_local"]
            if b_rec["sys_prompt_sha256"] != q_rec["sys_prompt_sha256"]:
                sys_sha_mismatches += 1
            matched_by_model[str(b_rec["model"])].append((b_rec, q_rec))

    if sys_sha_mismatches != 0:
        raise RuntimeError(f"System prompt SHA-256 parity violated on {sys_sha_mismatches} pairs")

    mode1_summary: dict[str, Any] = {}
    for model, model_pairs in sorted(matched_by_model.items()):
        by_w: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = defaultdict(list)
        by_s: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = defaultdict(list)
        ab_count = sum(1 for b, _ in model_pairs if b["execution_order"] == "AB")
        ba_count = sum(1 for b, _ in model_pairs if b["execution_order"] == "BA")
        for b, q in model_pairs:
            by_w[str(b["workload"])].append((b, q))
            by_s[str(b["stratum"])].append((b, q))

        mode1_summary[model] = {
            "counterbalancing": {"AB_pairs": ab_count, "BA_pairs": ba_count, "total_pairs": len(model_pairs)},
            "pooled_all_workloads": summarize_paired_cell(model_pairs, rng),
            "by_workload": {w: summarize_paired_cell(wp, rng) for w, wp in sorted(by_w.items())},
            "by_stratum": {s: summarize_paired_cell(sp, rng) for s, sp in sorted(by_s.items())},
        }

    mode2_summary = evaluate_mode2_pareto(all_rows)
    oof_cal = run_oof_calibration_sweep(oof_path, rng)
    pvq_sweep = run_concurrency_atomicity_parameter_sweep()

    manifest_obj = json.loads(manifest_file.read_text(encoding="utf-8")) if manifest_file.is_file() else {}
    det_ts = str(manifest_obj.get("timestamp_end_utc") or "2026-12-25T13:11:30.085310+00:00")
    out_dir.mkdir(parents=True, exist_ok=True)
    stats_payload = {
        "schema_version": "proof_2026_12_stats_v1",
        "source_run_end_utc": det_ts,
        "bootstrap_iterations": BOOTSTRAP_ITERS,
        "preregistered_seed": PREREG_SEED,
        "cryptographic_integrity": {
            "total_receipt_rows": len(all_rows),
            "verified_receipt_sha256_rows": sha_ok,
            "sys_prompt_sha256_mismatches": sys_sha_mismatches,
            "raw_receipts_file_sha256": sha256_file(receipts_file),
        },
        "mode1_same_model_ab": mode1_summary,
        "mode2_ecc_pareto": mode2_summary,
    }
    oof_and_sweep_payload = {
        "source_run_end_utc": det_ts,
        "oof_5fold_calibration": oof_cal,
        "pvq_concurrency_parameter_sweep": {
            k: v for k, v in pvq_sweep.items() if k != "sweep_runtime_ms"
        },
    }

    stats_out = out_dir / "stats_summary.json"
    sweep_out = out_dir / "colab_oof_and_sweep.json"
    stats_out.write_text(json.dumps(stats_payload, indent=2), encoding="utf-8", newline="\n")
    sweep_out.write_text(json.dumps(oof_and_sweep_payload, indent=2), encoding="utf-8", newline="\n")

    input_hashes = {
        "raw_receipts.jsonl": sha256_file(receipts_file),
        "calibration_oof_120.jsonl": sha256_file(oof_path),
    }
    for opt_f in (manifest_file, preflight_file, turn_events_file):
        if opt_f.is_file():
            input_hashes[opt_f.name] = sha256_file(opt_f)

    output_hashes = {
        "stats_summary.json": sha256_file(stats_out),
        "colab_oof_and_sweep.json": sha256_file(sweep_out),
    }

    finished_utc = utc_now_iso()
    runtime_s = round(time.perf_counter() - t0, 4)
    is_colab = bool(
        os.environ.get("COLAB_RELEASE_TAG")
        or os.environ.get("COLAB_GPU") is not None
        or Path("/content").is_dir()
    )
    receipt: dict[str, Any] = {
        "job_id": job_id,
        "rule": "One job, one receipt",
        "started_utc": started_utc,
        "finished_utc": finished_utc,
        "runtime_seconds": runtime_s,
        "execution_environment": {
            "is_google_colab": is_colab,
            "colab_release_tag": os.environ.get("COLAB_RELEASE_TAG", ""),
            "platform": platform.platform(),
            "python_version": platform.python_version(),
            "hostname": socket.gethostname(),
            "cpu_count": os.cpu_count(),
            "numpy_version": np.__version__,
        },
        "input_sha256_manifest": input_hashes,
        "output_sha256_manifest": output_hashes,
    }
    receipt["receipt_sha256"] = canonical_sha256(receipt)
    receipt_out = out_dir / "colab_verification_receipt.json"
    receipt_out.write_text(json.dumps(receipt, indent=2), encoding="utf-8", newline="\n")
    return receipt


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--in-dir", type=Path, required=True)
    ap.add_argument("--oof-path", type=Path, required=True)
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--job-id", type=str, default="quadgate-proof-2026-12-colab-01")
    args = ap.parse_args()
    rec = run_job(args.in_dir, args.oof_path, args.out_dir, args.job_id)
    print(json.dumps(rec, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
