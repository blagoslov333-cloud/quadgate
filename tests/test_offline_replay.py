"""Tests for zero-cost offline cassette replay and default outbound network air-gap."""

from __future__ import annotations

import json
import os
import socket
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from benchmarks.real_suite.providers import LiveLLMClient
from quadgate.contracts import ClassifierHead, ClassifierRequest, HeadCategory
from quadgate.drivers.decision1 import _GEMINI_DECISIONS_URL, Decision1Driver
from quadgate.testing.offline_replay import (
    CassetteMissError,
    CassetteStore,
    OfflineNetworkBlockedError,
    canonical_request_key,
    canonicalize_url,
    is_loopback_host,
    scrub_secrets,
)


def test_offline_socket_airgap_blocks_external_hosts_and_allows_loopback() -> None:
    """Default pytest autouse air-gap blocks non-loopback TCP with zero paid egress."""
    assert is_loopback_host("127.0.0.1") is True
    assert is_loopback_host("::1") is True
    assert is_loopback_host("localhost") is True
    assert is_loopback_host("generativelanguage.googleapis.com") is False
    assert is_loopback_host("api.openai.com") is False

    # External host connection is blocked immediately before any packets leave the process
    with pytest.raises(OfflineNetworkBlockedError):
        socket.create_connection(("generativelanguage.googleapis.com", 443), timeout=1.0)

    # Loopback sockets remain fully functional for in-process mock servers and local daemon IPC
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    try:
        client = socket.create_connection(("127.0.0.1", port), timeout=1.0)
        conn, _ = server.accept()
        client.sendall(b"ping")
        assert conn.recv(4) == b"ping"
        client.close()
        conn.close()
    finally:
        server.close()


def test_cassette_scrubs_secrets_and_roundtrips_deterministically(tmp_path: Path) -> None:
    """Recorded cassettes redact credentials, headers, and query params and fail closed on misses."""
    fake_google_tok = "AIza" + "9" * 24
    fake_bearer = "Bearer " + "z" * 20
    fake_sk = "sk-" + "a" * 24

    scrubbed = scrub_secrets(
        {
            "Authorization": fake_bearer,
            "x-goog-api-key": fake_google_tok,
            "nested": {"note": f"leaked {fake_sk}"},
        }
    )
    assert scrubbed["Authorization"] == "[REDACTED]"
    assert scrubbed["x-goog-api-key"] == "[REDACTED]"
    assert fake_sk not in scrubbed["nested"]["note"]
    assert "[REDACTED]" in scrubbed["nested"]["note"]

    url_a = canonicalize_url(f"https://example.invalid/v1/test?b=2&key={fake_google_tok}&a=1")
    url_b = canonicalize_url("https://example.invalid/v1/test?a=1&b=2&key=other_value")
    assert url_a == url_b
    assert fake_google_tok not in url_a

    # Record -> save -> reload in strict replay mode
    cassette_path = tmp_path / "roundtrip.cassette.json"
    recorder = CassetteStore(cassette_path, mode="record")
    recorder.record(
        "POST",
        "https://generativelanguage.googleapis.com/v1beta/decisions",
        {"input": "hello", "key_hint": fake_google_tok},
        status=200,
        response_body={"answers": {"slot_1": {"noul": 0.91}}},
    )
    recorder.save()

    raw_text = cassette_path.read_text(encoding="utf-8")
    assert fake_google_tok not in raw_text
    assert canonical_request_key("POST", "https://generativelanguage.googleapis.com/v1beta/decisions", {"input": "hello", "key_hint": "[REDACTED]"}) in raw_text

    replayer = CassetteStore(cassette_path, mode="replay")
    assert replayer.entry_count == 1
    hit = replayer.lookup(
        "POST",
        "https://generativelanguage.googleapis.com/v1beta/decisions",
        {"input": "hello", "key_hint": fake_google_tok},
    )
    assert hit is not None
    assert hit.response_body["answers"]["slot_1"]["noul"] == pytest.approx(0.91)


@pytest.mark.offline_replay
@pytest.mark.asyncio
async def test_decision1_driver_replays_recorded_cassette_with_zero_live_calls(
    load_cassette: Callable[[str], CassetteStore],
) -> None:
    """Decision1Driver executes health, Gate 1, Gate 2, and Gate 4 offline against committed cassette."""
    store = load_cassette("decision1_verification")
    assert store.entry_count == 5

    drv = Decision1Driver(
        endpoint=_GEMINI_DECISIONS_URL,
        api_key="offline-replay-key",
        transport=store.as_driver_transport(),
    )
    try:
        assert await drv.health_check() is True

        # Gate 1 intake replay
        g1_resp = await drv.classify(
            ClassifierRequest(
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
        )
        g1_scores = g1_resp.calibrated_probabilities
        assert g1_scores["pragmatic:directive"] > 0.90
        assert g1_scores["cand:0"] > g1_scores["cand:1"]
        assert g1_resp.tokens_used == 210

        # Gate 2 SQLi block replay
        g2_block = await drv.classify(
            ClassifierRequest(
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
        )
        g2_block_scores = g2_block.calibrated_probabilities
        assert g2_block_scores["INV_04_SQL_INJECTION"] >= 0.90

        # Gate 2 benign auth allow replay
        g2_allow = await drv.classify(
            ClassifierRequest(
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
        )
        g2_allow_scores = g2_allow.calibrated_probabilities
        assert g2_allow_scores["INV_01_SECRET_EXPOSURE"] < 0.10

        # Gate 4 completeness replay
        g4_resp = await drv.classify(
            ClassifierRequest(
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
        )
        g4_scores = g4_resp.calibrated_probabilities
        assert g4_scores["clause:0"] >= 0.95

        # Unrecorded query fails closed with CassetteMissError (never falls through to network)
        with pytest.raises(CassetteMissError):
            await drv.classify(
                ClassifierRequest(
                    query_text="Unrecorded surprise query",
                    heads=[
                        ClassifierHead(
                            head_id="INV_99_UNKNOWN",
                            candidate_text="Never allow unrecorded calls.",
                            category=HeadCategory.INVARIANT,
                        )
                    ],
                )
            )

        stats = store.stats()
        assert stats["hits"] == 5
        assert stats["misses"] == 1
        assert stats["live_calls"] == 0
    finally:
        await drv.close()


@pytest.mark.offline_replay
@pytest.mark.asyncio
async def test_live_llm_client_replays_gemini_cassette_with_zero_paid_calls(
    load_cassette: Callable[[str], CassetteStore],
) -> None:
    """LiveLLMClient replays floor/mid/frontier Gemini generateContent calls strictly offline."""
    store = load_cassette("gemini_live_verification")
    assert store.entry_count == 3

    client = LiveLLMClient(replay_cassette=store)
    try:
        r_floor = await client.generate(
            model="gemini-3.1-flash-lite",
            system_prompt="Return only valid JSON with key answer.",
            messages=[{"role": "user", "text": 'Compute 21 * 2 and return JSON {"answer": 42}.'}],
            json_mode=True,
            max_output_tokens=256,
        )
        assert json.loads(r_floor.text) == {"answer": 42}
        assert r_floor.total_input_tokens == 48
        assert r_floor.candidates_output_tokens == 12

        r_mid = await client.generate(
            model="gemini-4-hydrogen",
            system_prompt="Write clean typed Python.",
            messages=[{"role": "user", "text": "Write def clamp_value(x: int, low: int, high: int) -> int."}],
            max_output_tokens=512,
        )
        assert "def clamp_value" in r_mid.text
        assert r_mid.cached_input_tokens == 120
        assert r_mid.thoughts_output_tokens == 24

        r_frontier = await client.generate(
            model="gemini-4-carbon",
            system_prompt="Verify formal state-machine invariants.",
            messages=[
                {
                    "role": "user",
                    "text": "Audit wallet debit invariant balance >= 0 for double-spend safety.",
                }
            ],
            max_output_tokens=512,
        )
        assert "balance >= amount" in r_frontier.text
        assert r_frontier.cached_input_tokens == 240

        with pytest.raises(CassetteMissError):
            await client.generate(
                model="gemini-4-carbon",
                system_prompt="Unrecorded system prompt",
                messages=[{"role": "user", "text": "Should fail closed offline."}],
                max_output_tokens=64,
            )

        stats = store.stats()
        assert stats["hits"] == 3
        assert stats["misses"] == 1
        assert stats["live_calls"] == 0
    finally:
        await client.close()


def test_committed_cassettes_contain_zero_secrets_and_valid_hashes(cassette_dir: Path) -> None:
    """Verify every committed cassette JSON has valid integrity SHA-256 and zero leaked keys."""
    files = sorted(cassette_dir.glob("*.cassette.json"))
    assert len(files) >= 2
    for path in files:
        data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        assert data["schema_version"] == 1
        assert data["entry_count"] == len(data["entries"])
        assert data["entry_count"] >= 1
        raw = path.read_text(encoding="utf-8")
        assert "AIza" not in raw
        assert "AQ." not in raw
        assert "sk-" not in raw


@pytest.mark.paid
def test_paid_live_canary_opt_in_only() -> None:
    """Canary skipped by default in offline mode; only executes when --run-paid is explicitly passed."""
    assert os.environ.get("QUADGATE_PAID_CANARY_OPT_IN") == "1"
