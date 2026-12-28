"""Deterministic offline cassette replay and network air-gap primitives for QuadGate."""

from quadgate.testing.offline_replay import (
    CassetteEntry,
    CassetteMissError,
    CassetteStore,
    OfflineNetworkBlockedError,
    OfflineSocketGuard,
    canonical_request_key,
    is_loopback_host,
    scrub_secrets,
)

__all__ = [
    "CassetteEntry",
    "CassetteMissError",
    "CassetteStore",
    "OfflineNetworkBlockedError",
    "OfflineSocketGuard",
    "canonical_request_key",
    "is_loopback_host",
    "scrub_secrets",
]
