"""Issue 010: End-to-end S1-S10 PVQ-Stack benchmark, latency, KV-cache, and ECE <= 0.04 audit tests."""

from __future__ import annotations

import json
from pathlib import Path

from benchmarks.pvq_benchmark import (
    compute_pvq_report_sha256,
    run_pvq_benchmark_async,
    run_pvq_calibration_audit,
)
from quadgate.cli import main as cli_main
from quadgate.pvq.spec_audit import validate_spec_audit_card
from quadgate.pvq.statechart import validate_mermaid_syntax


async def test_issue010_s1_to_s10_gate4_latency_and_kv_prefix(tmp_path: Path) -> None:
    """Verify 8/8 defect catch, S8 <3ms AST skip, S10 SLA card, Gate 4 <500ms, and 0 KV breaks."""
    summary = await run_pvq_benchmark_async(
        live_decision1=False,
        rounds=2,
        output_dir=tmp_path,
    )

    assert summary.all_gates_passed is True
    assert summary.defects_caught == 8
    assert summary.defects_total == 8
    assert summary.s8_clean_skip is True
    assert summary.s8_latency_ms < 3.0
    assert summary.s10_sla_surfaced is True
    assert summary.gate4_under_500ms is True
    assert summary.gate4_p50_ms < 500.0
    assert summary.gate4_p95_ms < 500.0
    assert summary.kv_turns_checked == 4
    assert summary.kv_prefix_invalidations == 0
    assert summary.kv_cache_preserved_pct == 100.0

    by_id = {row.scenario_id: row for row in summary.scenarios}
    assert set(by_id.keys()) == {f"S{i}" for i in range(1, 11)}
    assert all(row.passed for row in summary.scenarios)
    assert by_id["S2"].axiom1_tested is True
    assert by_id["S9"].axiom1_tested is True

    # Validate emitted Mermaid statecharts and 3-line SPEC_AUDIT.md card
    diagram_rows = [row for row in summary.scenarios if row.mermaid_diagram is not None]
    assert len(diagram_rows) >= 3
    for row in diagram_rows:
        assert row.mermaid_diagram is not None
        assert validate_mermaid_syntax(row.mermaid_diagram) == []

    assert by_id["S10"].spec_audit_markdown is not None
    assert validate_spec_audit_card(by_id["S10"].spec_audit_markdown) == []
    assert "Stripe /v1/charges idempotency retention >= 24h" in by_id["S10"].spec_audit_markdown

    # Verify generated report artifacts & canonical SHA-256 signature
    json_file = tmp_path / "pvq_benchmark_results.json"
    md_file = tmp_path / "PVQ_BENCHMARK_REPORT.md"
    assert json_file.is_file()
    assert md_file.is_file()
    raw_payload = json.loads(json_file.read_text(encoding="utf-8"))
    assert raw_payload["report_sha256"] == compute_pvq_report_sha256(raw_payload)
    assert summary.report_sha256 == raw_payload["report_sha256"]


async def test_issue010_four_dimension_conformal_calibration_ece_under_004() -> None:
    """Verify all 4 PVQ classifier dimensions calibrate cleanly to ECE <= 0.04."""
    audit = await run_pvq_calibration_audit()

    assert audit["all_ece_under_004"] is True
    assert audit["overall_calibrated_ece"] <= 0.04
    assert audit["overall_calibrated_ece"] < audit["overall_raw_ece"]
    assert audit["gold_ece"] <= 0.04

    dims = {d.dimension: d for d in audit["calibration_dimensions"]}
    assert set(dims.keys()) == {
        "risk_tier",
        "anti_gaming_veto",
        "drift_class",
        "clause_coverage",
    }
    for dim in dims.values():
        assert dim.sample_count >= 24
        assert dim.calibrated_ece <= 0.04
        assert dim.calibrated_ece < dim.raw_ece
        assert dim.passes_ece_gate is True


def test_issue010_cli_bench_suite_pvq(tmp_path: Path, capsys: object) -> None:
    """Verify `quadgate bench --suite pvq --json` runs end-to-end and returns exit 0."""
    out_md = tmp_path / "PVQ_BENCHMARK_REPORT.md"
    rc = cli_main(["bench", "--suite", "pvq", "--runs", "1", "--output", str(out_md), "--json"])
    assert rc == 0
    assert out_md.is_file()
    assert (tmp_path / "pvq_benchmark_results.json").is_file()
