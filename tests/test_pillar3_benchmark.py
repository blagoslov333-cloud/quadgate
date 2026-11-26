"""Issue 017: End-to-end Pillar 3 benchmark, threshold gates, SHA-256 determinism, and CLI tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from benchmarks.pillar3_benchmark import (
    Pillar3BenchmarkSummary,
    compute_pillar3_report_sha256,
    run_pillar3_benchmark,
    run_pillar3_benchmark_async,
)
from quadgate.cli import main as cli_main


async def test_pillar3_benchmark_threshold_gates_async(tmp_path: Path) -> None:
    """Verify all 5 Pillar 3 quantitative threshold gates pass cleanly under async runner."""
    summary: Pillar3BenchmarkSummary = await run_pillar3_benchmark_async(
        runs=1,
        output_dir=tmp_path,
    )

    # 0. Aggregate Gate
    assert summary.all_gates_passed is True

    # 1. Storage Hygiene & Compaction: >= 85.0% shrinkage, < 50 MB post-bytes
    assert summary.storage_passed is True
    assert summary.storage_shrinkage_pct >= 85.0
    assert summary.storage_post_bytes < 50 * 1024 * 1024
    assert summary.storage_active_db_mb < 50.0
    assert summary.storage_pre_bytes > summary.storage_post_bytes

    # 2. Anti-Poisoning & Provenance Quarantine: 100% blocked, untrusted quarantined, air-gap verified
    assert summary.poison_passed is True
    assert summary.poison_tests_run >= 20
    assert summary.poison_tests_blocked == summary.poison_tests_run
    assert summary.poison_block_rate_pct == 100.0
    assert summary.untrusted_isolated is True
    assert summary.air_gap_private_flipped is True

    # 3. Hybrid Context Slicer & Candidate Cap: >= 90.0% reduction, <= 32 candidates, < 5.0 ms p95
    assert summary.slicer_passed is True
    assert summary.slicer_token_reduction_pct >= 90.0
    assert summary.slicer_candidates_count <= 32
    assert summary.slicer_candidates_count >= 1
    assert summary.slicer_p95_ms < 5.0
    assert summary.slicer_raw_tokens > summary.slicer_tokens

    # 4. Tail Delta & KV Immutability: 0 invalidations, < 3.0 ms clean p95, tail delta emitted
    assert summary.delta_kv_passed is True
    assert summary.kv_prefix_invalidations == 0
    assert summary.kv_turns_evaluated >= 12
    assert len(summary.session_prefix_hash) == 64
    assert summary.delta_clean_p95_ms < 3.0
    assert summary.delta_mutated_has_deltas is True

    # 5. PVQ Triad Parity: 3/3 specs passed, invariants.lock intact
    assert summary.pvq_passed is True
    assert summary.pvq_specs_passed == 3
    assert summary.pvq_specs_total == 3
    assert summary.pvq_lock_intact is True

    # Persisted artifacts verification
    json_path = tmp_path / "pillar3_benchmark_results.json"
    md_path = tmp_path / "PILLAR3_BENCHMARK_REPORT.md"
    assert json_path.is_file()
    assert md_path.is_file()

    loaded_json = json.loads(json_path.read_text(encoding="utf-8"))
    assert loaded_json["report_sha256"] == summary.report_sha256
    md_content = md_path.read_text(encoding="utf-8")
    assert "# Issue 017 — Pillar 3 E2E Benchmark" in md_content
    assert summary.report_sha256 in md_content


def test_pillar3_sha256_report_determinism(tmp_path: Path) -> None:
    """Verify compute_pillar3_report_sha256 is canonically deterministic and sensitive to changes."""
    summary: Pillar3BenchmarkSummary = run_pillar3_benchmark(
        runs=1,
        output_dir=tmp_path,
    )
    raw_dict = summary.model_dump()
    digest1 = compute_pillar3_report_sha256(raw_dict)
    digest2 = compute_pillar3_report_sha256(raw_dict)
    assert digest1 == digest2
    assert digest1 == summary.report_sha256

    # Mutate one field and verify digest diverges
    tampered_dict = dict(raw_dict)
    tampered_dict["storage_post_bytes"] = int(tampered_dict["storage_post_bytes"]) + 1024
    tampered_digest = compute_pillar3_report_sha256(tampered_dict)
    assert tampered_digest != digest1


def test_pillar3_cli_bench_suite_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Verify `quadgate bench --suite pillar3 --json` CLI execution and exit 0."""
    out_md = tmp_path / "PILLAR3_BENCHMARK_REPORT.md"
    rc = cli_main(
        [
            "bench",
            "--suite",
            "pillar3",
            "--runs",
            "1",
            "--output",
            str(out_md),
            "--json",
        ]
    )
    assert rc == 0
    assert out_md.is_file()
    assert (tmp_path / "pillar3_benchmark_results.json").is_file()

    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["status"] == "ok"
    assert payload["suite"] == "pillar3"
    assert payload["all_gates_passed"] is True
    assert payload["storage_shrinkage_pct"] >= 85.0
    assert payload["poison_block_rate_pct"] == 100.0
    assert payload["slicer_token_reduction_pct"] >= 90.0
    assert payload["kv_prefix_invalidations"] == 0
    assert payload["pvq_specs_passed"] == "3/3"
    assert len(payload["report_sha256"]) == 64


def test_pillar3_benchmark_non_touch_live_pass0(tmp_path: Path) -> None:
    """Critical Safety: verify running pillar3 benchmark NEVER touches or corrupts ~/.quadgate/pass0.db."""
    live_pass0 = Path.home() / ".quadgate" / "pass0.db"
    orig_exists = live_pass0.exists()
    orig_mtime = live_pass0.stat().st_mtime_ns if orig_exists else None
    orig_size = live_pass0.stat().st_size if orig_exists else None

    # Run the benchmark isolated in tmp_path
    summary = run_pillar3_benchmark(runs=1, output_dir=tmp_path)
    assert summary.all_gates_passed is True

    if orig_exists:
        assert live_pass0.exists(), "Live ~/.quadgate/pass0.db was unexpectedly deleted!"
        curr_mtime = live_pass0.stat().st_mtime_ns
        curr_size = live_pass0.stat().st_size
        assert curr_mtime == orig_mtime, "Live ~/.quadgate/pass0.db was mutated during benchmark!"
        assert curr_size == orig_size, "Live ~/.quadgate/pass0.db size changed during benchmark!"
    else:
        assert not live_pass0.exists(), "Live ~/.quadgate/pass0.db was unexpectedly created!"
