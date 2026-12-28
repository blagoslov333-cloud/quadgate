"""Zero-dependency offline cassette recorder/replayer and outbound socket air-gap guard.

Enforces `$0.00` paid LLM spend by default across QuadGate's verification suite:
- `OfflineSocketGuard` blocks all non-loopback outbound TCP connections during tests while
  preserving loopback (`127.0.0.1`, `::1`, `localhost`) for in-process mock servers & daemon IPC.
- `CassetteStore` records and replays HTTP/LLM responses keyed by canonical SHA-256 request
  digests, scrubbing all API keys and Authorization headers automatically and failing closed
  (`CassetteMissError`) on unrecorded requests.
"""

from __future__ import annotations

import hashlib
import inspect
import ipaddress
import json
import re
import socket
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, Self
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

CASSETTE_SCHEMA_VERSION = 1

_SENSITIVE_HEADER_KEYS = frozenset(
    {
        "authorization",
        "x-goog-api-key",
        "x-api-key",
        "api-key",
        "x-auth-token",
        "cookie",
        "set-cookie",
        "proxy-authorization",
    }
)
_SENSITIVE_QUERY_KEYS = frozenset({"key", "api_key", "apikey", "token", "access_token", "secret"})
_SECRET_VALUE_RE = re.compile(
    r"(?:AIza[0-9A-Za-z_\-]{20,}"
    r"|sk-[A-Za-z0-9_\-]{16,}"
    r"|gh[pousr]_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|AQ\.[A-Za-z0-9_\-]{20,}"
    r"|Bearer\s+[A-Za-z0-9._\-]{12,}"
    r"|-----BEGIN\s+[A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END\s+[A-Z0-9 ]*PRIVATE KEY-----)",
    re.IGNORECASE,
)


class OfflineNetworkBlockedError(RuntimeError):
    """Raised when an outbound non-loopback network call is attempted in offline mode."""


class CassetteMissError(LookupError):
    """Raised in replay mode when a request has no matching recorded cassette entry."""


_FAST_LOOPBACK_HOSTS = frozenset({"", "localhost", "127.0.0.1", "::1", "0.0.0.0", "::"})


def is_loopback_host(host: Any) -> bool:
    """Return True if `host` refers strictly to localhost / loopback interface."""
    if host is None:
        return True
    if not isinstance(host, str):
        return False
    if host in _FAST_LOOPBACK_HOSTS:
        return True
    cleaned = host.strip().lower().strip("[]")
    if cleaned in _FAST_LOOPBACK_HOSTS:
        return True
    if cleaned.endswith(".localhost"):
        return True
    try:
        ip = ipaddress.ip_address(cleaned)
        return ip.is_loopback or ip.is_unspecified
    except ValueError:
        return False


def scrub_secrets(value: Any) -> Any:
    """Recursively redact API keys, Bearer tokens, and secret headers from JSON structures."""
    if isinstance(value, str):
        return _SECRET_VALUE_RE.sub("[REDACTED]", value)
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            k_str = str(k)
            if k_str.lower() in _SENSITIVE_HEADER_KEYS:
                cleaned[k_str] = "[REDACTED]"
            else:
                cleaned[k_str] = scrub_secrets(v)
        return cleaned
    if isinstance(value, list):
        return [scrub_secrets(item) for item in value]
    if isinstance(value, tuple):
        return [scrub_secrets(item) for item in value]
    return value


def canonicalize_url(url: str) -> str:
    """Strip secret query parameters and normalize query ordering for deterministic hashing."""
    parts = urlsplit(str(url).strip())
    if parts.query:
        filtered = [
            (k, "[REDACTED]" if k.lower() in _SENSITIVE_QUERY_KEYS else v)
            for k, v in parse_qsl(parts.query, keep_blank_values=True)
        ]
        filtered.sort()
        norm_query = urlencode(filtered)
    else:
        norm_query = ""
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path, norm_query, ""))


def canonical_request_key(method: str, url: str, body: Any = None) -> str:
    """Compute a deterministic SHA-256 request digest over method, canonical URL, and scrubbed body."""
    payload = {
        "method": str(method or "POST").strip().upper(),
        "url": canonicalize_url(url),
        "body": scrub_secrets(body),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "utf-8"
    )
    return hashlib.sha256(raw).hexdigest()


@dataclass(frozen=True)
class CassetteEntry:
    """Single recorded HTTP/LLM interaction stored in a cassette."""

    request_key: str
    method: str
    url: str
    status: int
    response_body: Any
    request_body: Any = None
    recorded_at_utc: str = ""
    metadata: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize entry into a deterministic JSON-compatible dict."""
        return {
            "request_key": self.request_key,
            "method": self.method,
            "url": self.url,
            "request_body": scrub_secrets(self.request_body),
            "status": int(self.status),
            "response_body": scrub_secrets(self.response_body),
            "recorded_at_utc": self.recorded_at_utc,
            "metadata": scrub_secrets(self.metadata or {}),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CassetteEntry:
        """Deserialize a cassette entry from a JSON dictionary."""
        return cls(
            request_key=str(data["request_key"]),
            method=str(data.get("method", "POST")).upper(),
            url=str(data.get("url", "")),
            status=int(data.get("status", 200)),
            response_body=data.get("response_body"),
            request_body=data.get("request_body"),
            recorded_at_utc=str(data.get("recorded_at_utc", "")),
            metadata=dict(data.get("metadata") or {}),
        )


CassetteMode = Literal["replay", "record", "record_if_missing"]
TransportCallable = Callable[
    [str, str, dict[str, str], dict[str, Any] | None, float],
    Awaitable[tuple[int, Any]] | tuple[int, Any],
]


class CassetteStore:
    """Deterministic JSON cassette store for zero-cost offline LLM & classifier replay."""

    def __init__(
        self,
        path: str | Path | None = None,
        *,
        mode: CassetteMode = "replay",
    ) -> None:
        self.path = Path(path) if path is not None else None
        self.mode: CassetteMode = mode
        self._lock = threading.Lock()
        self._entries: dict[str, CassetteEntry] = {}
        self.hits: int = 0
        self.misses: int = 0
        self.recorded_count: int = 0
        self.live_calls: int = 0
        if self.path is not None and self.path.is_file() and mode != "record":
            self.load(self.path)

    @property
    def entry_count(self) -> int:
        with self._lock:
            return len(self._entries)

    def load(self, path: str | Path | None = None) -> int:
        """Load recorded cassette entries from disk."""
        target = Path(path) if path is not None else self.path
        if target is None or not target.is_file():
            raise FileNotFoundError(f"Cassette file not found: {target}")
        raw = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or not isinstance(raw.get("entries"), list):
            raise TypeError(f"Invalid cassette schema in {target}")
        loaded: dict[str, CassetteEntry] = {}
        for item in raw["entries"]:
            entry = CassetteEntry.from_dict(item)
            loaded[entry.request_key] = entry
        with self._lock:
            self._entries = loaded
            return len(self._entries)

    def save(self, path: str | Path | None = None) -> Path:
        """Persist recorded cassette entries to disk with deterministic ordering and redaction."""
        target = Path(path) if path is not None else self.path
        if target is None:
            raise ValueError("Cannot save CassetteStore without a file path.")
        target.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            ordered = [self._entries[k].to_dict() for k in sorted(self._entries)]
        entries_raw = json.dumps(ordered, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        bundle = {
            "schema_version": CASSETTE_SCHEMA_VERSION,
            "entry_count": len(ordered),
            "entries_sha256": hashlib.sha256(entries_raw.encode("utf-8")).hexdigest(),
            "entries": ordered,
        }
        target.write_text(json.dumps(bundle, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return target

    def record(
        self,
        method: str,
        url: str,
        body: Any,
        *,
        status: int = 200,
        response_body: Any,
        metadata: dict[str, Any] | None = None,
    ) -> CassetteEntry:
        """Record a single scrubbed request/response pair into the cassette."""
        key = canonical_request_key(method, url, body)
        entry = CassetteEntry(
            request_key=key,
            method=str(method or "POST").strip().upper(),
            url=canonicalize_url(url),
            request_body=scrub_secrets(body),
            status=int(status),
            response_body=scrub_secrets(response_body),
            recorded_at_utc=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            metadata=scrub_secrets(metadata or {}),
        )
        with self._lock:
            self._entries[key] = entry
            self.recorded_count += 1
        return entry

    def lookup(self, method: str, url: str, body: Any = None) -> CassetteEntry | None:
        """Look up a recorded entry by canonical request digest."""
        key = canonical_request_key(method, url, body)
        with self._lock:
            return self._entries.get(key)

    def as_driver_transport(
        self,
        upstream: TransportCallable | None = None,
    ) -> Callable[
        [str, str, dict[str, str], dict[str, Any] | None, float],
        Awaitable[tuple[int, Any]],
    ]:
        """Return an async transport compatible with Decision1Driver / JevDriver / LogprobFallback."""

        async def _transport(
            method: str,
            url: str,
            headers: dict[str, str],
            body: dict[str, Any] | None,
            timeout_s: float,
        ) -> tuple[int, Any]:
            if self.mode != "record":
                hit = self.lookup(method, url, body)
                if hit is not None:
                    with self._lock:
                        self.hits += 1
                    return hit.status, hit.response_body

            if self.mode == "replay":
                with self._lock:
                    self.misses += 1
                key = canonical_request_key(method, url, body)
                raise CassetteMissError(
                    f"Offline cassette miss for {method.upper()} {canonicalize_url(url)} "
                    f"(key={key[:16]}). Zero live paid calls permitted in replay mode."
                )

            if upstream is None:
                raise RuntimeError(
                    f"CassetteStore mode={self.mode!r} requires an upstream transport to record."
                )
            with self._lock:
                self.live_calls += 1
            res = upstream(method, url, headers, body, timeout_s)
            if inspect.isawaitable(res):
                status, resp_body = await res
            else:
                status, resp_body = res
            self.record(method, url, body, status=int(status), response_body=resp_body)
            if self.path is not None:
                self.save(self.path)
            return int(status), resp_body

        return _transport

    def stats(self) -> dict[str, int | str]:
        """Return deterministic telemetry counters for audit reporting."""
        with self._lock:
            return {
                "mode": self.mode,
                "entry_count": len(self._entries),
                "hits": self.hits,
                "misses": self.misses,
                "recorded_count": self.recorded_count,
                "live_calls": self.live_calls,
            }


class OfflineSocketGuard:
    """Process-local socket air-gap blocking all non-loopback outbound TCP connections."""

    def __init__(self, *, allow_hosts: set[str] | None = None) -> None:
        self._allow_hosts = {h.strip().lower() for h in (allow_hosts or set()) if h.strip()}
        self._active = False
        self._orig_connect: Any = None
        self._orig_connect_ex: Any = None
        self._orig_create_connection: Any = None
        self.blocked_attempts: list[tuple[str, int]] = []
        self.loopback_connections: int = 0
        self._lock = threading.Lock()

    def _check_address(self, sock: socket.socket | None, address: Any) -> None:
        if isinstance(address, tuple) and len(address) >= 2:
            host = address[0]
            if isinstance(host, str) and host in _FAST_LOOPBACK_HOSTS:
                self.loopback_connections += 1
                return
            if sock is not None and hasattr(socket, "AF_UNIX") and sock.family == socket.AF_UNIX:
                return
            port = int(address[1]) if isinstance(address[1], int) else 0
            host_str = str(host or "").strip()
            if is_loopback_host(host_str) or host_str.lower() in self._allow_hosts:
                self.loopback_connections += 1
                return
            with self._lock:
                self.blocked_attempts.append((host_str, port))
            raise OfflineNetworkBlockedError(
                f"Offline verification air-gap blocked outbound TCP connection to {host_str!r}:{port}. "
                "Use recorded cassettes (quadgate.testing.offline_replay.CassetteStore) or pass --run-paid."
            )

    def install(self) -> None:
        """Activate socket patching to block non-loopback outbound connections."""
        if self._active:
            return
        self._orig_connect = socket.socket.connect
        self._orig_connect_ex = socket.socket.connect_ex
        self._orig_create_connection = socket.create_connection
        guard = self

        def _guarded_connect(sock_self: socket.socket, address: Any) -> Any:
            guard._check_address(sock_self, address)
            return guard._orig_connect(sock_self, address)

        def _guarded_connect_ex(sock_self: socket.socket, address: Any) -> Any:
            guard._check_address(sock_self, address)
            return guard._orig_connect_ex(sock_self, address)

        def _guarded_create_connection(address: tuple[str, int], *args: Any, **kwargs: Any) -> Any:
            guard._check_address(None, address)
            return guard._orig_create_connection(address, *args, **kwargs)

        socket.socket.connect = _guarded_connect  # type: ignore[method-assign,assignment]
        socket.socket.connect_ex = _guarded_connect_ex  # type: ignore[method-assign,assignment]
        socket.create_connection = _guarded_create_connection  # type: ignore[assignment]
        self._active = True

    def uninstall(self) -> None:
        """Restore original stdlib socket functions cleanly."""
        if not self._active:
            return
        if self._orig_connect is not None:
            socket.socket.connect = self._orig_connect  # type: ignore[method-assign]
        if self._orig_connect_ex is not None:
            socket.socket.connect_ex = self._orig_connect_ex  # type: ignore[method-assign]
        if self._orig_create_connection is not None:
            socket.create_connection = self._orig_create_connection  # type: ignore[assignment]
        self._active = False

    def __enter__(self) -> Self:
        self.install()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.uninstall()


__all__ = [
    "CASSETTE_SCHEMA_VERSION",
    "CassetteEntry",
    "CassetteMissError",
    "CassetteMode",
    "CassetteStore",
    "OfflineNetworkBlockedError",
    "OfflineSocketGuard",
    "canonical_request_key",
    "canonicalize_url",
    "is_loopback_host",
    "scrub_secrets",
]
