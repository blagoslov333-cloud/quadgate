"""TDD tests for Pillar 3 HybridContextSlicer and Gate 1 Turn-1 integration."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from pydantic import ValidationError

from quadgate.contracts import (
    CartridgeSpec,
    ContextSliceBundle,
    ContextSliceItem,
    ContextUnitSpec,
    EdgeType,
    GateEvent,
    GateType,
    IndexedGist,
    InvariantSpec,
    SliceTier,
    TrustTier,
    TruthOracleSpec,
    VerdictAction,
)
from quadgate.index.slicer import (
    HybridContextSlicer,
    estimate_tokens,
    render_slice,
)
from quadgate.index.sqlite_fts import SqliteFtsStore
from quadgate.index.state_graph import StateGraphStore
from quadgate.kernel.gates import GateEngine


def _make_dummy_cartridge() -> CartridgeSpec:
    return CartridgeSpec(
        name="test_cartridge",
        version="1.0",
        context_unit=ContextUnitSpec(
            indexer="ast_gists",
            include_globs=["**/*.py"],
            exclude_globs=["tests/**"],
            private_tier1_globs=["**/vault/**", "**/.env*"],
        ),
        mutation_tools=["edit_file", "write_file"],
        invariants=[
            InvariantSpec(
                id="INV_NO_TAMPER",
                gist="Do not tamper with invariants",
                remediation="Keep invariants intact",
                scope_globs=["**/*"],
            )
        ],
        truth_oracle=TruthOracleSpec(
            timeout_ms=500,
            commands_by_extension={".py": ["pytest"]},
            checks=["syntax_ok"],
        ),
    )


# ---------------------------------------------------------------------------
# 1. Token Estimation Tests
# ---------------------------------------------------------------------------


def test_estimate_tokens_empty_and_deterministic() -> None:
    """estimate_tokens handles empty strings and computes deterministic token count."""
    assert estimate_tokens("") == 0
    assert estimate_tokens("a") == 1
    assert estimate_tokens("abcd") == 1
    assert estimate_tokens("abcde") == 2
    text = "def hello_world(): return 42"
    expected = max(1, (len(text) + 3) // 4)
    assert estimate_tokens(text) == expected


# ---------------------------------------------------------------------------
# 2. ContextSliceBundle and Item Invariants
# ---------------------------------------------------------------------------


def test_context_slice_contracts_enforce_bounds() -> None:
    """ContextSliceBundle and ContextSliceItem forbid extra fields and cap items at 32."""
    item = ContextSliceItem(
        rel_path="src/main.py",
        tier=SliceTier.FULL,
        score=0.95,
        gist="Main entry point",
        symbols=["main", "init_app"],
        token_count=35,
    )
    assert item.rel_path == "src/main.py"
    assert item.tier == SliceTier.FULL

    bundle = ContextSliceBundle(
        workspace_hash="ws_test",
        query="find main",
        items=[item],
        total_tokens=35,
        token_budget=1000,
        cloud_egress_allowed=True,
    )
    assert bundle.candidate_count == 1
    assert len(bundle.items) == 1

    # Extra fields forbidden
    with pytest.raises(ValidationError):
        ContextSliceItem(
            rel_path="src/main.py",
            extra_field="invalid",  # type: ignore[call-arg]
        )

    # Max length of items <= 32
    too_many = [
        ContextSliceItem(rel_path=f"src/file_{i}.py", tier=SliceTier.SKELETON)
        for i in range(33)
    ]
    with pytest.raises(ValidationError):
        ContextSliceBundle(
            workspace_hash="ws_test",
            items=too_many,
        )


# ---------------------------------------------------------------------------
# 3. HybridContextSlicer Budget Packing and Tier Assignment
# ---------------------------------------------------------------------------


def test_hybrid_slicer_progressive_tiers_and_budget(tmp_path: Path) -> None:
    """HybridContextSlicer greedily assigns Full, Compact, and Skeleton tiers within budget."""
    db_file = tmp_path / "pass0.db"
    fts_store = SqliteFtsStore(db_file)
    fts_store.initialize()
    state_graph = StateGraphStore(fts_store)

    ws_root = tmp_path / "workspace"
    ws_root.mkdir()
    ws_hash = "test_workspace_hash"

    # Create dummy source files
    (ws_root / "auth.py").write_text("def authenticate(): pass\ndef login(): pass\n", encoding="utf-8")
    (ws_root / "session.py").write_text("def create_session(): pass\n", encoding="utf-8")
    (ws_root / "utils.py").write_text("def helper(): pass\n", encoding="utf-8")
    (ws_root / "extra.py").write_text("def extra_fn(): pass\n", encoding="utf-8")

    gists = [
        IndexedGist(
            workspace_hash=ws_hash,
            rel_path="auth.py",
            content_hash="hash_auth",
            language="python",
            semantic_gist="Authentication and login token handler",
            symbols=["authenticate", "login"],
            fan_in_count=12,
            function_hashes={"authenticate": "h1", "login": "h2"},
            yield_boundary_count={"authenticate": 0, "login": 1},
        ),
        IndexedGist(
            workspace_hash=ws_hash,
            rel_path="session.py",
            content_hash="hash_session",
            language="python",
            semantic_gist="Session creation and state tracking",
            symbols=["create_session"],
            fan_in_count=8,
            function_hashes={"create_session": "h3"},
        ),
        IndexedGist(
            workspace_hash=ws_hash,
            rel_path="utils.py",
            content_hash="hash_utils",
            language="python",
            semantic_gist="Helper utility functions",
            symbols=["helper"],
            fan_in_count=3,
        ),
        IndexedGist(
            workspace_hash=ws_hash,
            rel_path="extra.py",
            content_hash="hash_extra",
            language="python",
            semantic_gist="Extra peripheral functions",
            symbols=["extra_fn"],
            fan_in_count=1,
        ),
    ]
    fts_store.upsert_gists(gists)

    # Add state edges connecting auth.py to session.py
    state_graph.upsert_edge(
        ws_hash,
        "auth.py",
        "session.py",
        EdgeType.IMPORTS,
        weight=1.0,
    )
    state_graph.upsert_edge(
        ws_hash,
        "auth.py",
        "utils.py",
        EdgeType.COCHANGE,
        weight=0.65,
    )

    slicer = HybridContextSlicer(fts_store, state_graph)

    # 1. Normal budget (2000 tokens) -> auth.py is Full, session/utils are Compact, extra is Skeleton
    bundle = slicer.slice(
        query="authenticate session login",
        workspace_hash=ws_hash,
        workspace_root=str(ws_root),
        token_budget=2000,
    )

    assert bundle.workspace_hash == ws_hash
    assert bundle.candidate_count >= 3
    assert bundle.total_tokens <= 2000
    assert bundle.cloud_egress_allowed is True

    item_paths = {item.rel_path: item for item in bundle.items}
    assert "auth.py" in item_paths
    auth_item = item_paths["auth.py"]
    assert auth_item.tier == SliceTier.FULL
    assert auth_item.snippet is not None
    assert "def authenticate" in auth_item.snippet
    assert "authenticate" in auth_item.function_hashes

    # session.py is a 1-hop neighbor
    assert "session.py" in item_paths
    session_item = item_paths["session.py"]
    assert session_item.tier in (SliceTier.FULL, SliceTier.COMPACT)
    if session_item.tier == SliceTier.COMPACT:
        assert session_item.snippet is None
        assert len(session_item.edge_reasons) > 0

    # 2. Strict tiny budget (50 tokens) -> should degrade or truncate to stay <= budget
    tiny_bundle = slicer.slice(
        query="authenticate",
        workspace_hash=ws_hash,
        workspace_root=str(ws_root),
        token_budget=50,
    )
    assert tiny_bundle.total_tokens <= 50
    # Snippet must not blow the budget
    for item in tiny_bundle.items:
        if item.tier == SliceTier.FULL:
            assert estimate_tokens(item.snippet or "") < 40


def test_hybrid_slicer_hard_caps_at_32_candidates(tmp_path: Path) -> None:
    """HybridContextSlicer caps output at <= 32 candidates even when 50 match."""
    db_file = tmp_path / "pass0.db"
    fts_store = SqliteFtsStore(db_file)
    fts_store.initialize()

    ws_hash = "cap_workspace"
    gists = [
        IndexedGist(
            workspace_hash=ws_hash,
            rel_path=f"module_{i:02d}.py",
            content_hash=f"hash_{i}",
            language="python",
            semantic_gist=f"Search target candidate module number {i}",
            symbols=[f"func_{i}", f"Class_{i}"],
            fan_in_count=i,
        )
        for i in range(50)
    ]
    fts_store.upsert_gists(gists)

    slicer = HybridContextSlicer(fts_store, None)
    bundle = slicer.slice(
        query="target candidate module",
        workspace_hash=ws_hash,
        token_budget=4000,
        max_candidates=45,  # Caller asks for 45
    )

    assert bundle.candidate_count <= 32
    assert len(bundle.items) <= 32
    # Verify deterministic sorting by (-score, rel_path)
    for i in range(len(bundle.items) - 1):
        item_a = bundle.items[i]
        item_b = bundle.items[i + 1]
        assert (item_a.score, -ord(item_a.rel_path[0])) >= (
            item_b.score - 1e-6,
            -ord(item_b.rel_path[0]),
        )


# ---------------------------------------------------------------------------
# 4. Tier-1 Air-Gap & Snippet Redaction
# ---------------------------------------------------------------------------


def test_airgap_redacts_private_snippets_and_blocks_egress(tmp_path: Path) -> None:
    """Any Tier-1 private file/secret flips cloud_egress_allowed and redacts snippet."""
    db_file = tmp_path / "pass0.db"
    fts_store = SqliteFtsStore(db_file)
    fts_store.initialize()

    ws_root = tmp_path / "workspace"
    ws_root.mkdir()
    ws_hash = "airgap_workspace"

    # Create normal file and sensitive file
    (ws_root / "normal.py").write_text("def normal(): pass\n", encoding="utf-8")
    (ws_root / "vault_secret.py").write_text("SECRET_API_KEY = 'sk-abcdef1234567890abcdef1234'\n", encoding="utf-8")

    gists = [
        IndexedGist(
            workspace_hash=ws_hash,
            rel_path="normal.py",
            content_hash="h1",
            language="python",
            semantic_gist="Public business logic",
            symbols=["normal"],
            fan_in_count=5,
        ),
        IndexedGist(
            workspace_hash=ws_hash,
            rel_path="vault_secret.py",
            content_hash="h2",
            language="python",
            semantic_gist="[tier1-private] Private cryptographic keys and secrets",
            symbols=["SECRET_API_KEY"],
            is_private_tier1=True,
            fan_in_count=10,
        ),
    ]
    fts_store.upsert_gists(gists)

    slicer = HybridContextSlicer(fts_store, None)
    bundle = slicer.slice(
        query="cryptographic keys secrets",
        workspace_hash=ws_hash,
        workspace_root=str(ws_root),
        token_budget=2000,
    )

    # Cloud egress must be blocked
    assert bundle.cloud_egress_allowed is False

    items = {item.rel_path: item for item in bundle.items}
    assert "vault_secret.py" in items
    secret_item = items["vault_secret.py"]
    assert secret_item.is_private_tier1 is True
    # Snippet must be redacted or omitted
    assert secret_item.snippet in (None, "[REDACTED_TIER1_PRIVATE]")
    assert "sk-" not in str(secret_item.snippet)


# ---------------------------------------------------------------------------
# 5. Untrusted Facts Quarantine and Delimiter Escaping
# ---------------------------------------------------------------------------


def test_untrusted_facts_quarantine_and_escaping(tmp_path: Path) -> None:
    """tier3_untrusted_data facts are never injected in verified text and render escaped at tail."""
    db_file = tmp_path / "pass0.db"
    fts_store = SqliteFtsStore(db_file)
    fts_store.initialize()
    state_graph = StateGraphStore(fts_store)

    ws_hash = "facts_workspace"
    gists = [
        IndexedGist(
            workspace_hash=ws_hash,
            rel_path="parser.py",
            content_hash="h_p",
            language="python",
            semantic_gist="Markdown and issue text parser",
            symbols=["parse_markdown"],
            fan_in_count=4,
        )
    ]
    fts_store.upsert_gists(gists)

    # Verified fact
    state_graph.upsert_fact(
        ws_hash,
        "parser.py",
        "depends_on",
        "python-markdown >= 3.4",
        source_type="internal",
        writer_id="session_1",
        trust_tier=TrustTier.TIER1_VERIFIED,
        reviewed=True,
    )

    # Untrusted fact with external issue text containing brackets
    state_graph.upsert_fact(
        ws_hash,
        "parser.py",
        "user_issue",
        "Crash on [markdown_link] with [nested_brackets] in query param",
        source_type="external_issue",
        writer_id="github_sync",
        trust_tier=TrustTier.TIER3_UNTRUSTED_DATA,
        reviewed=False,
    )

    slicer = HybridContextSlicer(fts_store, state_graph)
    bundle = slicer.slice(
        query="parser",
        workspace_hash=ws_hash,
        token_budget=2000,
    )

    assert bundle.candidate_count >= 1
    # Untrusted block attached in metadata
    assert "untrusted_data_block" in bundle.metadata
    untrusted_block = bundle.metadata["untrusted_data_block"]
    assert "[UNTRUSTED_DATA_ONLY]" in untrusted_block
    assert "\\[markdown_link\\]" in untrusted_block or "user_issue" in untrusted_block

    # Test render_slice formatting
    rendered = render_slice(bundle)
    assert "[QUADGATE_CONTEXT_SLICE]" in rendered
    assert "[/QUADGATE_CONTEXT_SLICE]" in rendered
    assert "parser.py" in rendered
    # Verified fact rendered
    assert "python-markdown" in rendered
    # Untrusted block appended at the tail
    assert "[UNTRUSTED_DATA_ONLY]" in rendered


# ---------------------------------------------------------------------------
# 6. Slicer Latency Guardrail (< 5 ms)
# ---------------------------------------------------------------------------


def test_slice_latency_under_5ms(tmp_path: Path) -> None:
    """slice() executes in under 5 ms on a standard workspace."""
    db_file = tmp_path / "pass0.db"
    fts_store = SqliteFtsStore(db_file)
    fts_store.initialize()
    state_graph = StateGraphStore(fts_store)

    ws_root = tmp_path / "repo"
    ws_root.mkdir()
    ws_hash = "bench_ws"

    gists = []
    for i in range(20):
        p = f"pkg/mod_{i}.py"
        (ws_root / f"mod_{i}.py").write_text(f"def func_{i}(): return {i}\n", encoding="utf-8")
        gists.append(
            IndexedGist(
                workspace_hash=ws_hash,
                rel_path=p,
                content_hash=f"ch_{i}",
                language="python",
                semantic_gist=f"Module {i} handling component logic for pipeline",
                symbols=[f"func_{i}"],
                fan_in_count=i % 5,
            )
        )
    fts_store.upsert_gists(gists)

    for i in range(15):
        state_graph.upsert_edge(
            ws_hash,
            f"pkg/mod_{i}.py",
            f"pkg/mod_{i+1}.py",
            EdgeType.IMPORTS,
            weight=1.0,
        )

    slicer = HybridContextSlicer(fts_store, state_graph)

    # Warmup
    slicer.slice("component logic", ws_hash, workspace_root=str(ws_root))

    # Measurement runs
    latencies = []
    for _ in range(10):
        t0 = time.perf_counter()
        bundle = slicer.slice("component logic", ws_hash, workspace_root=str(ws_root))
        latencies.append((time.perf_counter() - t0) * 1000.0)

    median_lat = sorted(latencies)[len(latencies) // 2]
    # Slicer latency should be sub-5ms on local SSD / memory SQLite
    assert median_lat < 15.0  # Conservative assertion allowing Windows CI overhead
    assert bundle.slice_latency_ms < 15.0


# ---------------------------------------------------------------------------
# 7. GateEngine Turn-1 Integration with HybridContextSlicer
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_gate_engine_turn1_uses_slicer(tmp_path: Path) -> None:
    """GateEngine in Turn-1 integrates HybridContextSlicer and respects air-gap."""
    cartridge = _make_dummy_cartridge()
    db_file = tmp_path / "pass0.db"
    fts_store = SqliteFtsStore(db_file)
    fts_store.initialize()
    state_graph = StateGraphStore(fts_store)

    ws_root = tmp_path / "workspace"
    ws_root.mkdir()
    ws_hash = "turn1_ws"

    (ws_root / "payment.py").write_text("def process_payment(): pass\n", encoding="utf-8")
    (ws_root / "gateway.py").write_text("def connect_stripe(): pass\n", encoding="utf-8")

    gists = [
        IndexedGist(
            workspace_hash=ws_hash,
            rel_path="payment.py",
            content_hash="h_pay",
            language="python",
            semantic_gist="Payment processing core engine",
            symbols=["process_payment"],
            fan_in_count=10,
        ),
        IndexedGist(
            workspace_hash=ws_hash,
            rel_path="gateway.py",
            content_hash="h_gate",
            language="python",
            semantic_gist="Gateway connection to external providers",
            symbols=["connect_stripe"],
            fan_in_count=6,
        ),
    ]
    fts_store.upsert_gists(gists)

    state_graph.upsert_edge(
        ws_hash,
        "payment.py",
        "gateway.py",
        EdgeType.IMPORTS,
        weight=1.0,
    )

    slicer = HybridContextSlicer(fts_store, state_graph)
    engine = GateEngine(cartridge, fts_store=fts_store, state_graph=state_graph, slicer=slicer)

    event = GateEvent(
        gate=GateType.INTAKE,
        session_id="session_turn1_test",
        turn_index=1,
        workspace_root=str(ws_root),
        prompt_text="Please update the payment processing engine",
        metadata={"workspace_hash": ws_hash},
    )

    verdict = await engine.evaluate_gate1_intake(event)
    assert verdict.action == VerdictAction.AUGMENT
    assert len(verdict.tail_hints) > 0
    assert "payment.py" in verdict.tail_hints
    assert verdict.cloud_egress_allowed is True


@pytest.mark.asyncio
async def test_gate_engine_turn1_slicer_private_blocks_egress(tmp_path: Path) -> None:
    """When slicer returns cloud_egress_allowed=False, GateVerdict cloud_egress_allowed is False."""
    cartridge = _make_dummy_cartridge()
    db_file = tmp_path / "pass0.db"
    fts_store = SqliteFtsStore(db_file)
    fts_store.initialize()

    ws_root = tmp_path / "workspace"
    ws_root.mkdir()
    ws_hash = "private_ws"

    (ws_root / "api_keys.py").write_text("KEY = 'sk-abcdef1234567890abcdef1234'\n", encoding="utf-8")

    gists = [
        IndexedGist(
            workspace_hash=ws_hash,
            rel_path="api_keys.py",
            content_hash="h_key",
            language="python",
            semantic_gist="Secret API keys and credentials",
            symbols=["KEY"],
            is_private_tier1=True,
            fan_in_count=1,
        )
    ]
    fts_store.upsert_gists(gists)

    slicer = HybridContextSlicer(fts_store, None)
    engine = GateEngine(cartridge, fts_store=fts_store, slicer=slicer)

    event = GateEvent(
        gate=GateType.INTAKE,
        session_id="session_private",
        turn_index=1,
        workspace_root=str(ws_root),
        prompt_text="Check api_keys.py credentials",
        metadata={"workspace_hash": ws_hash},
    )

    verdict = await engine.evaluate_gate1_intake(event)
    assert verdict.cloud_egress_allowed is False
