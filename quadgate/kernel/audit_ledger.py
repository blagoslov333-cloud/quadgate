"""Tamper-evident SHA-256 hash-chained append-only JSONL compliance audit ledger."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import threading
import time
from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

GENESIS_HASH = "0" * 64

_AUDIT_REDACT_RE = re.compile(
    r"(?:-----BEGIN\s+[A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END\s+[A-Z0-9 ]*PRIVATE KEY-----"
    r"|-----BEGIN(?:\s+[A-Z0-9]+)*\s+PRIVATE KEY-----[\s\S]*"
    r"|(?:AKIA|ASIA)[0-9A-Z]{16}"
    r"|sk-[A-Za-z0-9_-]{20,}"
    r"|gh[pousr]_[A-Za-z0-9]{30,}"
    r"|github_pat_[A-Za-z0-9_]{22,}"
    r"|AIza[0-9A-Za-z_-]{35,}"
    r"|AQ\.[A-Za-z0-9_-]{30,}"
    r"|Bearer\s+[A-Za-z0-9._-]{12,}"
    r"|Basic\s+[A-Za-z0-9+/=]{12,}"
    r"|https?://[^/\s:@]+:[^/\s@]+@"
    r"|[\"']?(?:password|passwd|secret|token|api[_-]?key|apikey|auth_token|access_token)[\"']?\s*[:=]\s*[\"']?[^\s,\"'}\]]{6,}[\"']?)",
    re.IGNORECASE,
)

_PATH_LOCKS_GUARD = threading.Lock()
_PATH_LOCKS: dict[str, threading.Lock] = {}


def _get_path_lock(path_key: str) -> threading.Lock:
    with _PATH_LOCKS_GUARD:
        lock = _PATH_LOCKS.get(path_key)
        if lock is None:
            lock = threading.Lock()
            _PATH_LOCKS[path_key] = lock
        return lock


def redact_audit_summary(text: str, *, max_len: int = 240) -> str:
    """Redact credentials, private keys, and bearer tokens from audit summaries."""
    cleaned = _AUDIT_REDACT_RE.sub("[REDACTED]", text or "")
    cleaned = " ".join(cleaned.split())
    if len(cleaned) > max_len:
        return cleaned[: max(0, max_len - 3)] + "..."
    return cleaned


def compute_workspace_hash(workspace_root: str | Path) -> str:
    """Compute canonical 16-hex SHA-256 prefix matching shim.py."""
    norm_ws = os.path.normcase(os.path.realpath(str(workspace_root or ".")))
    return hashlib.sha256(norm_ws.encode("utf-8")).hexdigest()[:16]


def compute_session_hash(session_id: str) -> str:
    """Compute canonical 16-hex SHA-256 prefix of session_id without storing raw IDs."""
    if not session_id:
        return ""
    return hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:16]


def compute_entry_hash(record_without_entry_hash: dict[str, Any]) -> str:
    """Compute deterministic SHA-256 hex digest over canonical sorted compact JSON."""
    payload = {k: v for k, v in record_without_entry_hash.items() if k != "entry_hash"}
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _classify_soc2_controls(rule_ids: Iterable[str], gate: str, action: str) -> list[str]:
    controls: set[str] = set()
    rules = [str(r).upper() for r in rule_ids]
    for r in rules:
        if any(
            k in r
            for k in (
                "SECRET",
                "CAGE",
                "SYMLINK",
                "PRIVATE_TIER1",
                "EXFIL",
                "MCP",
                "CRED",
            )
        ):
            controls.add("CC6.1")
        if any(
            k in r
            for k in (
                "GIT_HOOK",
                "ENV_POISON",
                "LIFECYCLE",
                "DESTRUCTIVE",
                "FORCE_PUSH",
                "ANOMALY",
                "LOOP",
                "SECURITY",
            )
        ):
            controls.add("CC7.2")
        if any(
            k in r
            for k in (
                "FORMAL",
                "ATOMICITY",
                "LOCK",
                "GATE4",
                "ORACLE",
                "CIRCUIT",
                "PVQ",
            )
        ):
            controls.add("CC8.1")
    if not controls:
        if gate == "stop_audit":
            controls.add("CC8.1")
        elif action == "block":
            controls.add("CC7.2")
        else:
            controls.add("CC6.1")
    return sorted(controls)


@dataclass(frozen=True)
class AuditVerificationReport:
    """Cryptographic verification result for an AuditLedger JSONL file."""

    valid: bool
    entry_count: int
    first_broken_seq: int | None
    error: str | None
    head_hash: str

    def to_dict(self) -> dict[str, Any]:
        """Serialize report into a plain JSON-compatible dictionary."""
        return asdict(self)


def default_ledger_path(workspace_root: str | Path) -> Path:
    """Resolve the canonical `<workspace>/.quadgate/logs/audit_ledger.jsonl` path."""
    ws = Path(workspace_root or ".").resolve()
    return ws / ".quadgate" / "logs" / "audit_ledger.jsonl"


class AuditLedger:
    """Append-only, secret-redacting, SHA-256 hash-chained JSONL compliance audit ledger."""

    def __init__(self, ledger_path: str | Path) -> None:
        self.path = Path(ledger_path)
        self._lock_key = os.path.normcase(os.path.abspath(str(self.path)))
        self._thread_lock = _get_path_lock(self._lock_key)

    def _acquire_file_lock(self, fd: int) -> None:
        if os.name == "nt":
            import msvcrt

            locking_fn = getattr(msvcrt, "locking", None)
            lk_lock = getattr(msvcrt, "LK_LOCK", 1)
            if callable(locking_fn):
                os.lseek(fd, 0, os.SEEK_SET)
                for attempt in range(20):
                    try:
                        locking_fn(fd, lk_lock, 1)
                        return
                    except OSError:
                        if attempt == 19:
                            raise
                        time.sleep(0.005 * (attempt + 1))
        else:
            import fcntl

            flock_fn = getattr(fcntl, "flock", None)
            lock_ex = getattr(fcntl, "LOCK_EX", 2)
            if callable(flock_fn):
                flock_fn(fd, lock_ex)

    def _release_file_lock(self, fd: int) -> None:
        if os.name == "nt":
            import msvcrt

            locking_fn = getattr(msvcrt, "locking", None)
            lk_unlck = getattr(msvcrt, "LK_UNLCK", 0)
            if callable(locking_fn):
                try:
                    os.lseek(fd, 0, os.SEEK_SET)
                    locking_fn(fd, lk_unlck, 1)
                except OSError:
                    pass
        else:
            import fcntl

            flock_fn = getattr(fcntl, "flock", None)
            lock_un = getattr(fcntl, "LOCK_UN", 8)
            if callable(flock_fn):
                try:
                    flock_fn(fd, lock_un)
                except OSError:
                    pass

    def _acquire_lockfile(self) -> tuple[bool, str]:
        lock_path = f"{self.path}.lock"
        pid_bytes = f"{os.getpid()}\n".encode("ascii")
        for attempt in range(500):
            try:
                lfd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
                try:
                    os.write(lfd, pid_bytes)
                except OSError:
                    pass
                finally:
                    try:
                        os.close(lfd)
                    except OSError:
                        pass
                return True, lock_path
            except (FileExistsError, PermissionError):
                try:
                    age_s = time.time() - os.stat(lock_path).st_mtime
                    if age_s > 2.0:
                        os.unlink(lock_path)
                        continue
                except OSError:
                    pass
                time.sleep(min(0.01, 0.002 * ((attempt % 5) + 1)))
            except OSError:
                return False, lock_path
        return False, lock_path

    def _release_lockfile(self, acquired: bool, lock_path: str) -> None:
        if acquired:
            try:
                os.unlink(lock_path)
            except OSError:
                pass

    def _read_tail_state_locked(self, fd: int) -> tuple[int, str]:
        fsize = os.fstat(fd).st_size
        if fsize <= 0:
            return 0, GENESIS_HASH
        chunk_size = 4096
        pos = fsize
        buf = b""
        while pos > 0:
            read_len = min(chunk_size, pos)
            pos -= read_len
            os.lseek(fd, pos, os.SEEK_SET)
            buf = os.read(fd, read_len) + buf
            nl_idx = buf.find(b"\n")
            if pos == 0 or (nl_idx != -1 and buf[nl_idx + 1 :].strip()):
                lines = buf.decode("utf-8", errors="replace").splitlines()
                for line in reversed(lines):
                    stripped = line.strip()
                    if not stripped:
                        continue
                    try:
                        obj = json.loads(stripped)
                    except ValueError:
                        break
                    if isinstance(obj, dict) and isinstance(obj.get("entry_hash"), str):
                        return int(obj.get("seq", 0)), str(obj["entry_hash"])
                if pos == 0:
                    break
        return 0, GENESIS_HASH

    def append_event(
        self,
        harness: str,
        gate: str,
        action: str,
        *,
        rule_ids: Iterable[str] = (),
        workspace_root: str | Path = ".",
        session_id: str = "",
        tool_name: str | None = None,
        summary: str = "",
        timestamp_utc: str | None = None,
    ) -> dict[str, Any]:
        """Atomically append a hash-chained, secret-redacted audit entry."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        normalized_rules = [str(r) for r in rule_ids if str(r).strip()]
        ws_hash = compute_workspace_hash(workspace_root)
        sess_hash = compute_session_hash(session_id)
        safe_summary = redact_audit_summary(summary)
        safe_tool_name = (
            redact_audit_summary(str(tool_name), max_len=128) if tool_name is not None else None
        )

        with self._thread_lock:
            lock_acquired, lock_path = self._acquire_lockfile()
            if not lock_acquired:
                raise TimeoutError(f"Could not acquire audit ledger lockfile: {lock_path}")
            flags = os.O_CREAT | os.O_RDWR
            if hasattr(os, "O_BINARY"):
                flags |= os.O_BINARY
            fd = os.open(str(self.path), flags, 0o644)
            locked = False
            try:
                self._acquire_file_lock(fd)
                locked = True
                last_seq, prev_hash = self._read_tail_state_locked(fd)
                record: dict[str, Any] = {
                    "schema_version": 1,
                    "seq": last_seq + 1,
                    "timestamp_utc": timestamp_utc or _utc_now_iso(),
                    "harness": str(harness),
                    "gate": str(gate),
                    "action": str(action),
                    "rule_ids": normalized_rules,
                    "workspace_hash": ws_hash,
                    "session_id_hash": sess_hash,
                    "tool_name": safe_tool_name,
                    "summary": safe_summary,
                    "prev_hash": prev_hash,
                }
                record["entry_hash"] = compute_entry_hash(record)
                line_bytes = (
                    json.dumps(
                        record,
                        sort_keys=True,
                        separators=(",", ":"),
                        ensure_ascii=True,
                    )
                    + "\n"
                ).encode("utf-8")
                os.lseek(fd, 0, os.SEEK_END)
                os.write(fd, line_bytes)
                return record
            finally:
                if locked:
                    self._release_file_lock(fd)
                os.close(fd)
                self._release_lockfile(lock_acquired, lock_path)

    def read_entries(self) -> list[dict[str, Any]]:
        """Read all JSONL entries from disk without mutating the ledger."""
        if not self.path.is_file():
            return []
        entries: list[dict[str, Any]] = []
        raw_text = self.path.read_text(encoding="utf-8")
        for line in raw_text.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            loaded = json.loads(stripped)
            if not isinstance(loaded, dict):
                raise TypeError("Ledger line is not a JSON object.")
            entries.append(loaded)
        return entries

    def verify(self) -> AuditVerificationReport:
        """Verify sequential numbering, prev_hash chaining, and SHA-256 integrity of every record."""
        if not self.path.is_file():
            return AuditVerificationReport(
                valid=True,
                entry_count=0,
                first_broken_seq=None,
                error=None,
                head_hash=GENESIS_HASH,
            )

        raw_text = self.path.read_text(encoding="utf-8")
        expected_prev = GENESIS_HASH
        expected_seq = 0
        head_hash = GENESIS_HASH

        for line_no, raw_line in enumerate(raw_text.splitlines(), start=1):
            stripped = raw_line.strip()
            if not stripped:
                continue
            expected_seq += 1
            try:
                obj = json.loads(stripped)
            except ValueError as exc:
                return AuditVerificationReport(
                    valid=False,
                    entry_count=expected_seq - 1,
                    first_broken_seq=expected_seq,
                    error=f"Malformed JSON at line {line_no}: {exc}",
                    head_hash=head_hash,
                )
            if not isinstance(obj, dict):
                return AuditVerificationReport(
                    valid=False,
                    entry_count=expected_seq - 1,
                    first_broken_seq=expected_seq,
                    error=f"Expected JSON object at line {line_no}.",
                    head_hash=head_hash,
                )

            seq_val = obj.get("seq")
            if seq_val != expected_seq:
                return AuditVerificationReport(
                    valid=False,
                    entry_count=expected_seq - 1,
                    first_broken_seq=expected_seq,
                    error=f"Sequence mismatch at line {line_no}: expected seq={expected_seq}, got {seq_val!r}.",
                    head_hash=head_hash,
                )

            prev_val = obj.get("prev_hash")
            if prev_val != expected_prev:
                return AuditVerificationReport(
                    valid=False,
                    entry_count=expected_seq - 1,
                    first_broken_seq=expected_seq,
                    error=(
                        f"Hash chain break at seq={expected_seq}: "
                        f"expected prev_hash={expected_prev!r}, got {prev_val!r}."
                    ),
                    head_hash=head_hash,
                )

            stored_hash = obj.get("entry_hash")
            recomputed = compute_entry_hash(obj)
            if not isinstance(stored_hash, str) or stored_hash != recomputed:
                return AuditVerificationReport(
                    valid=False,
                    entry_count=expected_seq - 1,
                    first_broken_seq=expected_seq,
                    error=(
                        f"Tampered entry_hash at seq={expected_seq}: "
                        f"expected {recomputed}, found {stored_hash!r}."
                    ),
                    head_hash=head_hash,
                )

            expected_prev = stored_hash
            head_hash = stored_hash

        return AuditVerificationReport(
            valid=True,
            entry_count=expected_seq,
            first_broken_seq=None,
            error=None,
            head_hash=head_hash,
        )

    def export(
        self,
        fmt: Literal["json", "csv", "soc2"] = "json",
        *,
        require_valid: bool | None = None,
    ) -> str:
        """Export the audit ledger in `json`, `csv`, or `soc2` compliance bundle format."""
        report = self.verify()
        must_verify = (fmt == "soc2") if require_valid is None else require_valid
        if must_verify and not report.valid:
            raise ValueError(
                f"Audit ledger integrity check failed at seq={report.first_broken_seq}: {report.error}"
            )

        entries = self.read_entries() if report.valid else []
        if fmt == "json":
            bundle = {
                "verified": report.valid,
                "head_hash": report.head_hash,
                "entry_count": report.entry_count,
                "entries": entries,
            }
            return json.dumps(bundle, indent=2) + "\n"

        if fmt == "csv":
            buf = io.StringIO()
            fieldnames = [
                "seq",
                "timestamp_utc",
                "harness",
                "gate",
                "action",
                "rule_ids",
                "workspace_hash",
                "tool_name",
                "summary",
                "prev_hash",
                "entry_hash",
            ]
            writer = csv.DictWriter(buf, fieldnames=fieldnames)
            writer.writeheader()
            for entry in entries:
                writer.writerow(
                    {
                        "seq": entry.get("seq", ""),
                        "timestamp_utc": entry.get("timestamp_utc", ""),
                        "harness": entry.get("harness", ""),
                        "gate": entry.get("gate", ""),
                        "action": entry.get("action", ""),
                        "rule_ids": ";".join(str(r) for r in entry.get("rule_ids", [])),
                        "workspace_hash": entry.get("workspace_hash", ""),
                        "tool_name": entry.get("tool_name") or "",
                        "summary": entry.get("summary", ""),
                        "prev_hash": entry.get("prev_hash", ""),
                        "entry_hash": entry.get("entry_hash", ""),
                    }
                )
            return buf.getvalue()

        if fmt == "soc2":
            rule_counts: Counter[str] = Counter()
            blocked_events = 0
            control_buckets: dict[str, dict[str, Any]] = {
                "CC6.1": {
                    "title": "Logical Access & Secret Containment",
                    "event_count": 0,
                    "blocked_count": 0,
                    "seqs": [],
                },
                "CC7.2": {
                    "title": "Anomaly & Threat Monitoring",
                    "event_count": 0,
                    "blocked_count": 0,
                    "seqs": [],
                },
                "CC8.1": {
                    "title": "Change Management & Formal Invariant Integrity",
                    "event_count": 0,
                    "blocked_count": 0,
                    "seqs": [],
                },
            }
            enriched_entries: list[dict[str, Any]] = []
            for entry in entries:
                r_ids = [str(r) for r in entry.get("rule_ids", [])]
                for r in r_ids:
                    rule_counts[r] += 1
                act = str(entry.get("action", ""))
                is_blk = act == "block"
                if is_blk:
                    blocked_events += 1
                ctrls = _classify_soc2_controls(r_ids, str(entry.get("gate", "")), act)
                for c in ctrls:
                    bucket = control_buckets[c]
                    bucket["event_count"] += 1
                    if is_blk:
                        bucket["blocked_count"] += 1
                    bucket["seqs"].append(entry.get("seq"))
                enriched = dict(entry)
                enriched["soc2_controls"] = ctrls
                enriched_entries.append(enriched)

            soc2_bundle = {
                "bundle_type": "quadgate_soc2_evidence_v1",
                "generated_at_utc": _utc_now_iso(),
                "chain_verified": report.valid,
                "genesis_hash": GENESIS_HASH,
                "head_hash": report.head_hash,
                "total_events": len(entries),
                "blocked_events": blocked_events,
                "rule_counts": dict(sorted(rule_counts.items())),
                "controls": control_buckets,
                "entries": enriched_entries,
            }
            return json.dumps(soc2_bundle, indent=2) + "\n"

        raise ValueError(f"Unsupported audit export format: {fmt!r}")


__all__ = [
    "GENESIS_HASH",
    "AuditLedger",
    "AuditVerificationReport",
    "compute_entry_hash",
    "compute_session_hash",
    "compute_workspace_hash",
    "default_ledger_path",
    "redact_audit_summary",
]
