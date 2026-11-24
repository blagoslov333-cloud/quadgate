"""PVQ-Stack formal verification, AST yield, lock, and Triad contracts."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

from quadgate.contracts import (
    CounterexampleRootCause,
    DriftClass,
    InvariantLockEntry,
    QuestionType,
    SolverBackend,
    SpecAuditCard,
    TriadCheckResult,
    VerificationReceipt,
    VerificationStatus,
    VerificationTier,
    deterministic_domination_allows,
)

if TYPE_CHECKING:
    from quadgate.pvq.healing_loop import (
        CounterexampleHealer as CounterexampleHealer,
    )
    from quadgate.pvq.healing_loop import (
        HealingDecision as HealingDecision,
    )
    from quadgate.pvq.healing_loop import (
        SpecCandidateResult as SpecCandidateResult,
    )
    from quadgate.pvq.healing_loop import (
        SpecSynthesisGovernor as SpecSynthesisGovernor,
    )
    from quadgate.pvq.healing_loop import (
        SpecSynthesisOutcome as SpecSynthesisOutcome,
    )
    from quadgate.pvq.locks import (
        canonicalize_invariant_text as canonicalize_invariant_text,
    )
    from quadgate.pvq.locks import (
        check_atomicity_yield_parity as check_atomicity_yield_parity,
    )
    from quadgate.pvq.locks import (
        compute_invariant_sha256 as compute_invariant_sha256,
    )
    from quadgate.pvq.locks import (
        extract_spec_invariants as extract_spec_invariants,
    )
    from quadgate.pvq.locks import (
        load_invariants_lock as load_invariants_lock,
    )
    from quadgate.pvq.locks import (
        refresh_invariants_lock as refresh_invariants_lock,
    )
    from quadgate.pvq.locks import (
        verify_invariants_lock as verify_invariants_lock,
    )
    from quadgate.pvq.locks import (
        write_invariants_lock as write_invariants_lock,
    )
    from quadgate.pvq.property_shims import (
        FastCheckSchedulerRunner as FastCheckSchedulerRunner,
    )
    from quadgate.pvq.property_shims import (
        HypothesisStatefulRunner as HypothesisStatefulRunner,
    )
    from quadgate.pvq.property_shims import (
        PropertyRunResult as PropertyRunResult,
    )
    from quadgate.pvq.property_shims import (
        StatefulMachine as StatefulMachine,
    )
    from quadgate.pvq.property_shims import (
        evaluate_property_verdict as evaluate_property_verdict,
    )
    from quadgate.pvq.property_shims import (
        probe_property_runtimes as probe_property_runtimes,
    )
    from quadgate.pvq.solvers import (
        FizzBeeSolverAdapter as FizzBeeSolverAdapter,
    )
    from quadgate.pvq.solvers import (
        SyncTier1Runner as SyncTier1Runner,
    )
    from quadgate.pvq.solvers import (
        Z3SolverAdapter as Z3SolverAdapter,
    )
    from quadgate.pvq.solvers import (
        check_prereqs as check_prereqs,
    )
    from quadgate.pvq.spec_audit import (
        build_spec_audit_card as build_spec_audit_card,
    )
    from quadgate.pvq.spec_audit import (
        render_spec_audit_markdown as render_spec_audit_markdown,
    )
    from quadgate.pvq.spec_audit import (
        upsert_spec_audit_md as upsert_spec_audit_md,
    )
    from quadgate.pvq.spec_audit import (
        validate_spec_audit_card as validate_spec_audit_card,
    )
    from quadgate.pvq.statechart import (
        render_mermaid_statechart as render_mermaid_statechart,
    )
    from quadgate.pvq.statechart import (
        shortest_counterexample_path as shortest_counterexample_path,
    )
    from quadgate.pvq.statechart import (
        validate_mermaid_syntax as validate_mermaid_syntax,
    )
    from quadgate.pvq.tier2_adapters import (
        KaniAdapter as KaniAdapter,
    )
    from quadgate.pvq.tier2_adapters import (
        Lean4Adapter as Lean4Adapter,
    )
    from quadgate.pvq.tier2_adapters import (
        QuintAdapter as QuintAdapter,
    )
    from quadgate.pvq.tier2_adapters import (
        Tier2AdapterResult as Tier2AdapterResult,
    )
    from quadgate.pvq.tier2_adapters import (
        Tier2JobSpec as Tier2JobSpec,
    )
    from quadgate.pvq.tier2_adapters import (
        TlcAdapter as TlcAdapter,
    )
    from quadgate.pvq.tier2_adapters import (
        check_tier2_prereqs as check_tier2_prereqs,
    )
    from quadgate.pvq.tier2_adapters import (
        run_tier2_job as run_tier2_job,
    )
    from quadgate.pvq.tier2_queue import (
        StoredVerificationReceipt as StoredVerificationReceipt,
    )
    from quadgate.pvq.tier2_queue import (
        Tier2FailureAlert as Tier2FailureAlert,
    )
    from quadgate.pvq.tier2_queue import (
        Tier2JobStatus as Tier2JobStatus,
    )
    from quadgate.pvq.tier2_queue import (
        Tier2VerificationQueue as Tier2VerificationQueue,
    )
    from quadgate.pvq.tier2_queue import (
        VerificationReceiptStore as VerificationReceiptStore,
    )
    from quadgate.pvq.triad import (
        TriadAction as TriadAction,
    )
    from quadgate.pvq.triad import (
        TriadExpressionError as TriadExpressionError,
    )
    from quadgate.pvq.triad import (
        TriadSpec as TriadSpec,
    )
    from quadgate.pvq.triad import (
        eval_triad_expr as eval_triad_expr,
    )
    from quadgate.pvq.triad import (
        parse_triad_spec as parse_triad_spec,
    )
    from quadgate.pvq.triad import (
        run_triad_bfs as run_triad_bfs,
    )
    from quadgate.pvq.triad import (
        validate_triad_spec as validate_triad_spec,
    )
    from quadgate.pvq.triage import (
        PvqTriageEngine as PvqTriageEngine,
    )
    from quadgate.pvq.triage import (
        TriageDecision as TriageDecision,
    )
    from quadgate.pvq.triage import (
        build_pvq_triage_heads as build_pvq_triage_heads,
    )

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    # locks
    "canonicalize_invariant_text": ("quadgate.pvq.locks", "canonicalize_invariant_text"),
    "check_atomicity_yield_parity": ("quadgate.pvq.locks", "check_atomicity_yield_parity"),
    "compute_invariant_sha256": ("quadgate.pvq.locks", "compute_invariant_sha256"),
    "extract_spec_invariants": ("quadgate.pvq.locks", "extract_spec_invariants"),
    "load_invariants_lock": ("quadgate.pvq.locks", "load_invariants_lock"),
    "refresh_invariants_lock": ("quadgate.pvq.locks", "refresh_invariants_lock"),
    "verify_invariants_lock": ("quadgate.pvq.locks", "verify_invariants_lock"),
    "write_invariants_lock": ("quadgate.pvq.locks", "write_invariants_lock"),
    # triad
    "TriadAction": ("quadgate.pvq.triad", "TriadAction"),
    "TriadExpressionError": ("quadgate.pvq.triad", "TriadExpressionError"),
    "TriadSpec": ("quadgate.pvq.triad", "TriadSpec"),
    "eval_triad_expr": ("quadgate.pvq.triad", "eval_triad_expr"),
    "parse_triad_spec": ("quadgate.pvq.triad", "parse_triad_spec"),
    "run_triad_bfs": ("quadgate.pvq.triad", "run_triad_bfs"),
    "validate_triad_spec": ("quadgate.pvq.triad", "validate_triad_spec"),
    # solvers
    "FizzBeeSolverAdapter": ("quadgate.pvq.solvers", "FizzBeeSolverAdapter"),
    "SyncTier1Runner": ("quadgate.pvq.solvers", "SyncTier1Runner"),
    "Z3SolverAdapter": ("quadgate.pvq.solvers", "Z3SolverAdapter"),
    "check_prereqs": ("quadgate.pvq.solvers", "check_prereqs"),
    # property_shims
    "FastCheckSchedulerRunner": ("quadgate.pvq.property_shims", "FastCheckSchedulerRunner"),
    "HypothesisStatefulRunner": ("quadgate.pvq.property_shims", "HypothesisStatefulRunner"),
    "PropertyRunResult": ("quadgate.pvq.property_shims", "PropertyRunResult"),
    "StatefulMachine": ("quadgate.pvq.property_shims", "StatefulMachine"),
    "evaluate_property_verdict": ("quadgate.pvq.property_shims", "evaluate_property_verdict"),
    "probe_property_runtimes": ("quadgate.pvq.property_shims", "probe_property_runtimes"),
    # tier2_adapters
    "KaniAdapter": ("quadgate.pvq.tier2_adapters", "KaniAdapter"),
    "Lean4Adapter": ("quadgate.pvq.tier2_adapters", "Lean4Adapter"),
    "QuintAdapter": ("quadgate.pvq.tier2_adapters", "QuintAdapter"),
    "Tier2AdapterResult": ("quadgate.pvq.tier2_adapters", "Tier2AdapterResult"),
    "Tier2JobSpec": ("quadgate.pvq.tier2_adapters", "Tier2JobSpec"),
    "TlcAdapter": ("quadgate.pvq.tier2_adapters", "TlcAdapter"),
    "check_tier2_prereqs": ("quadgate.pvq.tier2_adapters", "check_tier2_prereqs"),
    "run_tier2_job": ("quadgate.pvq.tier2_adapters", "run_tier2_job"),
    # tier2_queue
    "StoredVerificationReceipt": ("quadgate.pvq.tier2_queue", "StoredVerificationReceipt"),
    "Tier2FailureAlert": ("quadgate.pvq.tier2_queue", "Tier2FailureAlert"),
    "Tier2JobStatus": ("quadgate.pvq.tier2_queue", "Tier2JobStatus"),
    "Tier2VerificationQueue": ("quadgate.pvq.tier2_queue", "Tier2VerificationQueue"),
    "VerificationReceiptStore": ("quadgate.pvq.tier2_queue", "VerificationReceiptStore"),
    # triage
    "PvqTriageEngine": ("quadgate.pvq.triage", "PvqTriageEngine"),
    "TriageDecision": ("quadgate.pvq.triage", "TriageDecision"),
    "build_pvq_triage_heads": ("quadgate.pvq.triage", "build_pvq_triage_heads"),
    # healing_loop
    "CounterexampleHealer": ("quadgate.pvq.healing_loop", "CounterexampleHealer"),
    "HealingDecision": ("quadgate.pvq.healing_loop", "HealingDecision"),
    "SpecCandidateResult": ("quadgate.pvq.healing_loop", "SpecCandidateResult"),
    "SpecSynthesisGovernor": ("quadgate.pvq.healing_loop", "SpecSynthesisGovernor"),
    "SpecSynthesisOutcome": ("quadgate.pvq.healing_loop", "SpecSynthesisOutcome"),
    # spec_audit
    "build_spec_audit_card": ("quadgate.pvq.spec_audit", "build_spec_audit_card"),
    "render_spec_audit_markdown": ("quadgate.pvq.spec_audit", "render_spec_audit_markdown"),
    "upsert_spec_audit_md": ("quadgate.pvq.spec_audit", "upsert_spec_audit_md"),
    "validate_spec_audit_card": ("quadgate.pvq.spec_audit", "validate_spec_audit_card"),
    # statechart
    "render_mermaid_statechart": ("quadgate.pvq.statechart", "render_mermaid_statechart"),
    "shortest_counterexample_path": ("quadgate.pvq.statechart", "shortest_counterexample_path"),
    "validate_mermaid_syntax": ("quadgate.pvq.statechart", "validate_mermaid_syntax"),
}


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod_name, attr_name = target
    mod = importlib.import_module(mod_name)
    value = getattr(mod, attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(__all__) | set(_LAZY_EXPORTS.keys()))


__all__ = [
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
]
