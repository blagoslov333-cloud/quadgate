"""Vertical TDD tests for Issue 008: Symbolic Statechart Generator and 3-line SPEC_AUDIT.md."""

from __future__ import annotations

import time

from quadgate.pvq.triad import TriadAction, TriadSpec, run_triad_bfs


def _make_s1_double_charge_spec() -> TriadSpec:
    return TriadSpec(
        spec_id="s1_double_charge",
        fn_name="process_payment",
        initial_state={
            "status": "OPEN",
            "w1_read": False,
            "w2_read": False,
            "charges": 0,
        },
        actions=[
            TriadAction(
                name="w1_check_open",
                guard="status == 'OPEN' and not w1_read",
                updates={"w1_read": True},
            ),
            TriadAction(
                name="w2_check_open",
                guard="status == 'OPEN' and not w2_read",
                updates={"w2_read": True},
            ),
            TriadAction(
                name="w1_charge_and_close",
                guard="w1_read and charges < 2",
                updates={"charges": "charges + 1", "w1_read": False, "status": "'PAID'"},
            ),
            TriadAction(
                name="w2_charge_and_close",
                guard="w2_read and charges < 2",
                updates={"charges": "charges + 1", "w2_read": False, "status": "'PAID'"},
            ),
        ],
        safety_invariants=["charges <= 1"],
        canary_predicates=["status == 'PAID' and charges == 1"],
        liveness_predicates=["status == 'PAID'"],
    )


def test_statechart_s1_shortest_counterexample_and_flowchart_under_1ms() -> None:
    """S1: O(V+E) shortest counterexample BFS and flowchart rendering complete in < 1 ms with valid Mermaid."""
    from quadgate.pvq.statechart import (
        render_mermaid_statechart,
        shortest_counterexample_path,
        validate_mermaid_syntax,
    )

    result = run_triad_bfs(_make_s1_double_charge_spec())
    assert result.safety_passed is False

    t0 = time.perf_counter()
    ce_path = shortest_counterexample_path(result.state_graph)
    mermaid_text = render_mermaid_statechart(result, diagram_type="flowchart")
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert elapsed_ms < 1.0
    assert len(ce_path) >= 2
    assert len(ce_path) == len(result.state_graph["counterexample_edges"])
    assert mermaid_text.startswith("flowchart ")
    assert "classDef breaks " in mermaid_text
    assert "[COUNTEREXAMPLE]" in mermaid_text
    assert "linkStyle " in mermaid_text
    assert "<br" not in mermaid_text.lower()
    assert validate_mermaid_syntax(mermaid_text) == []


def test_statechart_s2_deadlock_s6_double_click_and_state_diagram_v2() -> None:
    """S2 vacuous deadlock, S6 double-click, cycle traps, and stateDiagram-v2 all render cleanly."""
    from quadgate.pvq.statechart import (
        render_mermaid_statechart,
        shortest_counterexample_path,
        validate_mermaid_syntax,
    )

    # S2: vacuous guard typo deadlocks at s0
    s2_spec = TriadSpec(
        spec_id="s2_vacuous_typo",
        fn_name="finalize_order",
        initial_state={"status": "INIT", "charges": 0},
        actions=[
            TriadAction(
                name="charge_order",
                guard="status == 'INITIALIZING_TYPO'",
                updates={"status": "'COMPLETED'", "charges": "charges + 1"},
            ),
        ],
        safety_invariants=["charges <= 1"],
        canary_predicates=["status == 'COMPLETED'"],
        liveness_predicates=["status == 'COMPLETED'"],
    )
    s2_res = run_triad_bfs(s2_spec)
    assert s2_res.non_vacuity_passed is False

    s2_sd = render_mermaid_statechart(s2_res, diagram_type="stateDiagram-v2")
    assert s2_sd.startswith("stateDiagram-v2\n")
    assert "[*] --> s0" in s2_sd
    assert "class s0 deadlock" in s2_sd
    assert "class s0 breaks" in s2_sd
    assert validate_mermaid_syntax(s2_sd) == []

    # S6: double-click storm without inflight mutex
    s6_spec = TriadSpec(
        spec_id="s6_double_click",
        fn_name="submit_button_click",
        initial_state={"inflight": 0, "submitted": 0, "done": False},
        actions=[
            TriadAction(
                name="click_1",
                guard="submitted < 2 and inflight < 2",
                updates={"inflight": "inflight + 1"},
            ),
            TriadAction(
                name="resolve_request",
                guard="inflight > 0",
                updates={
                    "inflight": "inflight - 1",
                    "submitted": "submitted + 1",
                    "done": True,
                },
            ),
        ],
        safety_invariants=["submitted <= 1"],
        canary_predicates=["done == True and submitted == 1"],
        liveness_predicates=["done == True and inflight == 0"],
    )
    s6_res = run_triad_bfs(s6_spec)
    assert s6_res.safety_passed is False

    s6_sd = render_mermaid_statechart(s6_res, diagram_type="stateDiagram-v2")
    assert "[COUNTEREXAMPLE]" in s6_sd
    assert "--> [*]" in s6_sd
    assert "classDef breaks " in s6_sd
    assert validate_mermaid_syntax(s6_sd) == []

    # Explicit graph dict: shorter path wins BFS, cycle traps & special chars/HTML sanitized
    explicit_graph = {
        "initial": "start(0)",
        "terminal": ["done[ok]"],
        "failing": ["bad_state"],
        "nodes": [
            {"id": "start(0)", "label": "start(0)<br><b>init</b>"},
            {"id": "mid_a", "label": "mid_a [hop 1]"},
            {"id": "mid_b", "label": "mid_b (hop 2)"},
            {"id": "trap_1", "label": "trap_1 (pending)"},
            {"id": "trap_2", "label": "trap_2 (retry)"},
            {"id": "done[ok]", "label": "done[ok]"},
            {"id": "bad_state", "label": 'bad_state "fail"'},
        ],
        "edges": [
            {"from": "start(0)", "to": "mid_a", "action": "step(a)"},
            {"from": "mid_a", "to": "mid_b", "action": "step(b)"},
            {"from": "mid_b", "to": "bad_state", "action": "long_fail"},
            {"from": "start(0)", "to": "bad_state", "action": "fast_fail"},
            {"from": "start(0)", "to": "done[ok]", "action": "finish"},
            {"from": "start(0)", "to": "trap_1", "action": "enter_trap"},
            {"from": "trap_1", "to": "trap_2", "action": "loop_a"},
            {"from": "trap_2", "to": "trap_1", "action": "loop_b"},
        ],
    }
    shortest = shortest_counterexample_path(explicit_graph)
    assert len(shortest) == 1
    assert shortest[0]["action"] == "fast_fail"

    fc = render_mermaid_statechart(explicit_graph, diagram_type="flowchart")
    assert "class trap_1 trap" in fc
    assert "class trap_2 trap" in fc
    assert "class bad_state breaks" in fc
    assert "<br>" not in fc
    assert "<b>" not in fc
    assert validate_mermaid_syntax(fc) == []


def test_validate_mermaid_syntax_rejects_malformed_outputs() -> None:
    """validate_mermaid_syntax flags bad headers, HTML tags, unbalanced quotes/brackets, empty graphs, and unquoted parens."""
    from quadgate.pvq.statechart import validate_mermaid_syntax

    assert validate_mermaid_syntax("")
    assert validate_mermaid_syntax("sequenceDiagram\n  A->>B: msg")
    assert validate_mermaid_syntax('flowchart TD\n  s0["line1<br>line2"]')
    assert validate_mermaid_syntax('flowchart TD\n  s0["unbalanced]')
    assert validate_mermaid_syntax('flowchart TD\n  s0["ok"]\n  s1[unclosed')
    assert validate_mermaid_syntax("flowchart TD\n  classDef breaks fill:#f00")
    assert validate_mermaid_syntax('flowchart TD\n  s0(bad_id) --> s1["ok"]')
    assert validate_mermaid_syntax('stateDiagram-v2\n  s0(bad) --> s1 : step')


def test_spec_audit_s10_card_builder_and_three_line_markdown(tmp_path: object) -> None:
    """S10: build_spec_audit_card and render_spec_audit_markdown emit deterministic 3-line cards with Stripe TTL SLA."""
    from pathlib import Path

    from quadgate.pvq.locks import refresh_invariants_lock
    from quadgate.pvq.solvers import SyncTier1Runner
    from quadgate.pvq.spec_audit import build_spec_audit_card, render_spec_audit_markdown

    ws = Path(str(tmp_path))
    s10_fizz = """
state:
  status: "IDLE"
  charges: 0
  idempotency_key_valid: True

always assertion SingleChargeWithinTTL:
  return charges <= 1

canary assertion ReachPaid:
  return status == "PAID"

always eventually assertion Settles:
  return status in ("PAID", "FAILED")

action charge_stripe:
  if status == "IDLE" and idempotency_key_valid:
    charges = charges + 1
    status = "PAID"
"""
    refresh_invariants_lock(ws, ".formal/stripe_checkout.fizz", s10_fizz)

    runner = SyncTier1Runner(budget_ms=500.0)
    receipt = runner.run(
        s10_fizz,
        workspace_root=ws,
        fn_name="charge_customer",
        fn_ast_hash="blake2b_s10_stripe_001",
    )

    card = build_spec_audit_card(
        receipt,
        module_name="payments/stripe.py",
        workspace_root=ws,
        spec_path=".formal/stripe_checkout.fizz",
        proven_law="charges <= 1 across all reachable transitions assuming valid idempotency key",
        assumed_preconditions="Stripe idempotency key TTL >= 24h on upstream payment gateway",
        external_vendor_assumptions=["Stripe /v1/charges idempotency retention >= 24h"],
        out_of_scope_and_receipt="Upstream Stripe SLA TTL expiry or silent vendor policy drift",
    )

    assert card.fn_name == "charge_customer"
    assert card.fn_ast_hash == "blake2b_s10_stripe_001"
    assert "LOCKED" in card.lock_status
    assert card.states_checked == receipt.triad.states_explored  # type: ignore[union-attr]
    assert "Stripe" in card.assumed_preconditions

    md = render_spec_audit_markdown(card)
    numbered_lines = [ln for ln in md.splitlines() if ln.strip()[:3] in ("1. ", "2. ", "3. ")]
    assert len(numbered_lines) == 3
    assert numbered_lines[0].startswith("1. **Proven Law & Triad:**")
    assert numbered_lines[1].startswith("2. **Assumed Preconditions (Unchecked External SLAs):**")
    assert numbered_lines[2].startswith("3. **Explicit Out-of-Scope & Receipt:**")
    assert "blake2b_s10_stripe_001" in numbered_lines[2]
    assert "LOCKED" in numbered_lines[2]
    assert receipt.receipt_sha256[:12] in numbered_lines[2]
    assert "Stripe" in numbered_lines[1]
    assert md == render_spec_audit_markdown(card)


def test_upsert_spec_audit_md_is_idempotent_and_preserves_siblings(tmp_path: object) -> None:
    """upsert_spec_audit_md creates SPEC_AUDIT.md, updates components in place, and preserves siblings."""
    from pathlib import Path

    from quadgate.contracts import SpecAuditCard
    from quadgate.pvq.solvers import SyncTier1Runner
    from quadgate.pvq.spec_audit import (
        build_spec_audit_card,
        upsert_spec_audit_md,
        validate_spec_audit_card,
    )

    ws = Path(str(tmp_path))
    runner = SyncTier1Runner(budget_ms=500.0)
    receipt_s1 = runner.run(_make_s1_double_charge_spec(), workspace_root=ws, fn_ast_hash="ast_s1_v1")

    card_a = build_spec_audit_card(
        receipt_s1,
        module_name="checkout/pay.py",
        workspace_root=ws,
        proven_law="charges <= 1 safety failed with counterexample trace",
        assumed_preconditions="Database advisory lock required before reading order status",
        out_of_scope_and_receipt="Browser double-submit UI debouncing out of scope",
    )
    audit_path = upsert_spec_audit_md(ws, card_a)
    assert audit_path.name == "SPEC_AUDIT.md"
    first_content = audit_path.read_text(encoding="utf-8")
    assert validate_spec_audit_card(first_content) == []

    # Idempotent second write produces byte-for-byte identical file
    upsert_spec_audit_md(ws, card_a)
    assert audit_path.read_text(encoding="utf-8") == first_content

    # Add a second sibling component
    card_b = SpecAuditCard(
        module_name="orders/submit.py",
        fn_name="submit_order",
        fn_ast_hash="ast_s6_v1",
        lock_status="LOCKED (sha256:1234567890ab...)",
        proven_law="submitted <= 1 when inflight mutex held across 6 states",
        assumed_preconditions="Single-tab browser event loop ordering",
        out_of_scope_and_receipt="Multi-device concurrent sessions out of scope | receipt_sha256=" + ("c" * 64),
        states_checked=6,
    )
    upsert_spec_audit_md(ws, card_b)
    two_cards = audit_path.read_text(encoding="utf-8")
    assert "checkout/pay.py::process_payment" in two_cards
    assert "orders/submit.py::submit_order" in two_cards
    assert validate_spec_audit_card(two_cards) == []

    # Update card_a in place: preserves card_b and does not duplicate card_a
    card_a_v2 = build_spec_audit_card(
        receipt_s1,
        module_name="checkout/pay.py",
        fn_ast_hash="ast_s1_v2",
        lock_status="LOCKED (sha256:abcdef123456...)",
        proven_law="charges <= 1 verified after atomic DB transaction fix",
        assumed_preconditions="PostgreSQL SERIALIZABLE isolation enabled",
        out_of_scope_and_receipt="External gateway network timeouts out of scope",
    )
    upsert_spec_audit_md(ws, card_a_v2)
    updated_content = audit_path.read_text(encoding="utf-8")
    assert updated_content.count("### `checkout/pay.py::process_payment`") == 1
    assert updated_content.count("### `orders/submit.py::submit_order`") == 1
    assert "ast_s1_v2" in updated_content
    assert "ast_s1_v1" not in updated_content
    assert validate_spec_audit_card(updated_content) == []


def test_validate_spec_audit_card_rejects_missing_or_placeholder_contracts(tmp_path: object) -> None:
    """validate_spec_audit_card rejects missing lines, missing hash/lock, and TBD/TODO/N/A/none placeholders."""
    from pathlib import Path

    import pytest

    from quadgate.contracts import SpecAuditCard
    from quadgate.pvq.solvers import SyncTier1Runner
    from quadgate.pvq.spec_audit import (
        build_spec_audit_card,
        render_spec_audit_markdown,
        upsert_spec_audit_md,
        validate_spec_audit_card,
    )

    ws = Path(str(tmp_path))
    runner = SyncTier1Runner(budget_ms=500.0)
    receipt = runner.run(_make_s1_double_charge_spec(), workspace_root=ws, fn_ast_hash="ast_hash_123")

    for placeholder in ("TBD", "TODO", "N/A", "none", "None"):
        bad_precond = build_spec_audit_card(
            receipt,
            module_name="pay.py",
            lock_status="LOCKED (sha256:abcd)",
            proven_law="charges <= 1",
            assumed_preconditions=placeholder,
            out_of_scope_and_receipt="External gateway outages out of scope",
        )
        assert validate_spec_audit_card(bad_precond)
        assert validate_spec_audit_card(render_spec_audit_markdown(bad_precond))

        bad_scope = build_spec_audit_card(
            receipt,
            module_name="pay.py",
            lock_status="LOCKED (sha256:abcd)",
            proven_law="charges <= 1",
            assumed_preconditions="PostgreSQL row lock held",
            out_of_scope_and_receipt=placeholder,
        )
        assert validate_spec_audit_card(bad_scope)
        assert validate_spec_audit_card(render_spec_audit_markdown(bad_scope))

        with pytest.raises(ValueError):
            upsert_spec_audit_md(ws, bad_precond)

    # Missing AST hash / lock status on SpecAuditCard
    bad_meta = SpecAuditCard(
        module_name="pay.py",
        fn_name="process_payment",
        fn_ast_hash="TBD",
        lock_status="N/A",
        proven_law="charges <= 1",
        assumed_preconditions="DB transaction lock held",
        out_of_scope_and_receipt="Vendor outage out of scope",
        states_checked=4,
    )
    meta_errors = validate_spec_audit_card(bad_meta)
    assert len(meta_errors) >= 2

    # Missing numbered line or missing lock/hash in Markdown
    missing_line_md = (
        "### `pay.py::process_payment`\n"
        "1. **Proven Law & Triad:** charges <= 1 (states_checked=4)\n"
        "2. **Assumed Preconditions (Unchecked External SLAs):** DB lock held"
    )
    assert validate_spec_audit_card(missing_line_md)

    missing_hash_md = (
        "### `pay.py::process_payment`\n"
        "1. **Proven Law & Triad:** charges <= 1 (states_checked=4)\n"
        "2. **Assumed Preconditions (Unchecked External SLAs):** DB lock held\n"
        "3. **Explicit Out-of-Scope & Receipt:** External outages out of scope"
    )
    assert validate_spec_audit_card(missing_hash_md)



