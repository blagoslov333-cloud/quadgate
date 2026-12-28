"""Pytest global offline-by-default network air-gap and recorded cassette fixtures.

By default, every `pytest` run executes with ZERO paid LLM API calls and ZERO outbound
non-loopback network connections (`OfflineSocketGuard`). Loopback (`127.0.0.1`, `::1`,
`localhost`) remains permitted for in-process mock HTTP servers and local QuadGate daemon IPC.
Tests marked `@pytest.mark.paid` are automatically skipped unless `--run-paid` is passed.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from quadgate.testing.offline_replay import CassetteStore, OfflineSocketGuard

CASSETTES_DIR = Path(__file__).resolve().parent / "cassettes"


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--run-paid",
        action="store_true",
        default=False,
        help="Opt-in flag to run @pytest.mark.paid live LLM API tests (disabled by default).",
    )


def pytest_collection_modifyitems(
    config: pytest.Config,
    items: list[pytest.Item],
) -> None:
    if config.getoption("--run-paid"):
        return
    kept: list[pytest.Item] = []
    deselected: list[pytest.Item] = []
    for item in items:
        if "paid" in item.keywords:
            deselected.append(item)
        else:
            kept.append(item)
    if deselected:
        config.hook.pytest_deselected(items=deselected)
        items[:] = kept


@pytest.fixture(scope="session", autouse=True)
def _quadgate_offline_socket_airgap(request: pytest.FixtureRequest) -> Iterator[OfflineSocketGuard]:
    """Enforce zero outbound non-loopback network calls by default across the entire suite."""
    allow_live = (
        bool(request.config.getoption("--run-paid"))
        or os.environ.get("QUADGATE_ALLOW_LIVE_NETWORK", "").strip() == "1"
    )

    guard = OfflineSocketGuard()
    if not allow_live:
        guard.install()
    try:
        yield guard
    finally:
        guard.uninstall()


@pytest.fixture(scope="session")
def cassette_dir() -> Path:
    """Return the committed directory storing recorded offline replay cassettes."""
    return CASSETTES_DIR


@pytest.fixture
def load_cassette() -> Callable[[str], CassetteStore]:
    """Load a named recorded cassette JSON file from `tests/cassettes/` in strict replay mode."""

    def _loader(name: str) -> CassetteStore:
        path = CASSETTES_DIR / name
        if not path.is_file() and not name.endswith(".json"):
            path = CASSETTES_DIR / f"{name}.cassette.json"
        return CassetteStore(path, mode="replay")

    return _loader
