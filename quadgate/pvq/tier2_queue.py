"""Asynchronous Tier-2 verification worker queue and WAL-mode SQLite receipt store."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import inspect
import json
import os
import sqlite3
import threading
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field

from quadgate.contracts import (
    SolverBackend,
    TriadCheckResult,
    VerificationReceipt,
    VerificationStatus,
    VerificationTier,
)
from quadgate.pvq.tier2_adapters import (
    AsyncCommandRunner,
    SubprocessCommandRunner,
    Tier2AdapterResult,
    Tier2JobSpec,
    run_tier2_job,
)


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _resolve_receipt_db_path(
    db_path: Path | str | None = None,
    home_dir: Path | str | None = None,
) -> Path:
    if db_path is not None:
        return Path(db_path).expanduser()
    if home_dir is not None:
        return Path(home_dir).expanduser() / "pvq_receipts.db"
    env_home = os.environ.get("QUADGATE_HOME")
    base = Path(env_home).expanduser() if env_home else Path("~/.quadgate").expanduser()
    return base / "pvq_receipts.db"


class StoredVerificationReceipt(BaseModel):
    """Persisted verification receipt record including counterexample JSON and update timestamps."""

    model_config = ConfigDict(extra="forbid")

    receipt_id: str = Field(min_length=1)
    workspace_hash: str = Field(min_length=1)
    fn_name: str = Field(min_length=1)
    fn_ast_hash: str = Field(min_length=1)
    commit_sha: str = ""
    solver: SolverBackend
    tier: VerificationTier
    status: VerificationStatus
    receipt_sha256: str = ""
    branch_dirty: bool = False
    counterexample_json: str = "[]"
    triad: TriadCheckResult | None = None
    latency_ms: float = Field(default=0.0, ge=0.0)
    seed: int | None = None
    error: str | None = None
    created_at_iso: str
    updated_at_iso: str

    def to_verification_receipt(self) -> VerificationReceipt:
        """Convert this stored record back into a canonical `VerificationReceipt`."""
        return VerificationReceipt(
            receipt_id=self.receipt_id,
            workspace_hash=self.workspace_hash,
            fn_name=self.fn_name,
            fn_ast_hash=self.fn_ast_hash,
            commit_sha=self.commit_sha,
            solver=self.solver,
            tier=self.tier,
            status=self.status,
            triad=self.triad,
            latency_ms=self.latency_ms,
            seed=self.seed,
            receipt_sha256=self.receipt_sha256,
            branch_dirty=self.branch_dirty,
            error=self.error,
            created_at_iso=self.created_at_iso,
        )


_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS verification_receipts (
    receipt_id TEXT PRIMARY KEY,
    workspace_hash TEXT NOT NULL,
    fn_name TEXT NOT NULL,
    fn_ast_hash TEXT NOT NULL,
    commit_sha TEXT NOT NULL DEFAULT '',
    solver TEXT NOT NULL,
    tier TEXT NOT NULL,
    status TEXT NOT NULL,
    receipt_sha256 TEXT NOT NULL DEFAULT '',
    branch_dirty INTEGER NOT NULL DEFAULT 0,
    counterexample_json TEXT NOT NULL DEFAULT '[]',
    triad_json TEXT,
    latency_ms REAL NOT NULL DEFAULT 0.0,
    seed INTEGER,
    error TEXT,
    created_at_iso TEXT NOT NULL,
    updated_at_iso TEXT NOT NULL,
    UNIQUE(workspace_hash, fn_name, fn_ast_hash, commit_sha, solver)
);
CREATE INDEX IF NOT EXISTS idx_vr_ws_status
    ON verification_receipts (workspace_hash, status);
CREATE INDEX IF NOT EXISTS idx_vr_ws_dirty
    ON verification_receipts (workspace_hash, branch_dirty);
"""


class VerificationReceiptStore:
    """Thread-safe WAL-mode SQLite store for Tier-1 and Tier-2 PVQ verification receipts."""

    def __init__(
        self,
        db_path: Path | str | None = None,
        *,
        home_dir: Path | str | None = None,
    ) -> None:
        self.db_path = _resolve_receipt_db_path(db_path=db_path, home_dir=home_dir)
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        self._journal_mode: str = ""

    @property
    def journal_mode(self) -> str:
        """Return the active SQLite journal mode (initializes store if needed)."""
        with self._lock:
            self._ensure_conn()
            return self._journal_mode

    def initialize(self) -> None:
        """Open the SQLite connection, enable WAL mode, and ensure receipt tables exist."""
        with self._lock:
            self._ensure_conn()

    def _ensure_conn(self) -> sqlite3.Connection:
        if self._conn is not None:
            return self._conn
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        row = conn.execute("PRAGMA journal_mode=WAL;").fetchone()
        self._journal_mode = str(row[0]) if row else "wal"
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.executescript(_SCHEMA_SQL)
        conn.commit()
        self._conn = conn
        return conn

    def close(self) -> None:
        """Close the underlying SQLite connection cleanly."""
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def __enter__(self) -> Self:
        self.initialize()
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> StoredVerificationReceipt:
        triad_raw = row["triad_json"]
        triad = TriadCheckResult.model_validate_json(triad_raw) if triad_raw else None
        return StoredVerificationReceipt(
            receipt_id=str(row["receipt_id"]),
            workspace_hash=str(row["workspace_hash"]),
            fn_name=str(row["fn_name"]),
            fn_ast_hash=str(row["fn_ast_hash"]),
            commit_sha=str(row["commit_sha"]),
            solver=SolverBackend(str(row["solver"])),
            tier=VerificationTier(str(row["tier"])),
            status=VerificationStatus(str(row["status"])),
            receipt_sha256=str(row["receipt_sha256"]),
            branch_dirty=bool(row["branch_dirty"]),
            counterexample_json=str(row["counterexample_json"]),
            triad=triad,
            latency_ms=float(row["latency_ms"]),
            seed=row["seed"],
            error=row["error"],
            created_at_iso=str(row["created_at_iso"]),
            updated_at_iso=str(row["updated_at_iso"]),
        )

    def upsert_receipt(
        self,
        receipt: VerificationReceipt | Mapping[str, Any],
        *,
        counterexample_trace: Sequence[Mapping[str, Any]] | None = None,
    ) -> StoredVerificationReceipt:
        """Insert or update a verification receipt keyed by `(workspace_hash, fn_name, fn_ast_hash, commit_sha, solver)`."""
        vr = (
            receipt
            if isinstance(receipt, VerificationReceipt)
            else VerificationReceipt.model_validate(dict(receipt))
        )
        now = _now_iso()
        created = vr.created_at_iso or now
        if counterexample_trace is not None:
            ce_json = json.dumps([dict(item) for item in counterexample_trace], sort_keys=True)
        elif vr.triad is not None and vr.triad.counterexample_trace:
            ce_json = json.dumps(vr.triad.counterexample_trace, sort_keys=True)
        else:
            ce_json = "[]"
        triad_json = vr.triad.model_dump_json() if vr.triad is not None else None

        with self._lock:
            conn = self._ensure_conn()
            conn.execute(
                """
                INSERT INTO verification_receipts (
                    receipt_id, workspace_hash, fn_name, fn_ast_hash, commit_sha,
                    solver, tier, status, receipt_sha256, branch_dirty,
                    counterexample_json, triad_json, latency_ms, seed, error,
                    created_at_iso, updated_at_iso
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(workspace_hash, fn_name, fn_ast_hash, commit_sha, solver)
                DO UPDATE SET
                    receipt_id = excluded.receipt_id,
                    tier = excluded.tier,
                    status = excluded.status,
                    receipt_sha256 = excluded.receipt_sha256,
                    branch_dirty = excluded.branch_dirty,
                    counterexample_json = excluded.counterexample_json,
                    triad_json = excluded.triad_json,
                    latency_ms = excluded.latency_ms,
                    seed = excluded.seed,
                    error = excluded.error,
                    updated_at_iso = excluded.updated_at_iso
                """,
                (
                    vr.receipt_id,
                    vr.workspace_hash,
                    vr.fn_name,
                    vr.fn_ast_hash,
                    vr.commit_sha,
                    vr.solver.value,
                    vr.tier.value,
                    vr.status.value,
                    vr.receipt_sha256,
                    1 if vr.branch_dirty else 0,
                    ce_json,
                    triad_json,
                    float(vr.latency_ms),
                    vr.seed,
                    vr.error,
                    created,
                    now,
                ),
            )
            conn.commit()
            saved = self.get_receipt(
                workspace_hash=vr.workspace_hash,
                fn_name=vr.fn_name,
                fn_ast_hash=vr.fn_ast_hash,
                commit_sha=vr.commit_sha,
                solver=vr.solver,
            )
            if saved is None:
                raise RuntimeError("Failed to read back upserted verification receipt.")
            return saved

    def get_receipt(
        self,
        receipt_id: str | None = None,
        *,
        workspace_hash: str | None = None,
        fn_name: str | None = None,
        fn_ast_hash: str | None = None,
        commit_sha: str | None = None,
        solver: SolverBackend | str | None = None,
    ) -> StoredVerificationReceipt | None:
        """Fetch a receipt by `receipt_id` or by composite `(workspace_hash, fn_name, fn_ast_hash, commit_sha, solver)` key."""
        with self._lock:
            conn = self._ensure_conn()
            if receipt_id is not None:
                row = conn.execute(
                    "SELECT * FROM verification_receipts WHERE receipt_id = ? LIMIT 1",
                    (receipt_id,),
                ).fetchone()
                return self._row_to_record(row) if row is not None else None

            clauses: list[str] = []
            params: list[Any] = []
            for col, val in (
                ("workspace_hash", workspace_hash),
                ("fn_name", fn_name),
                ("fn_ast_hash", fn_ast_hash),
                ("commit_sha", commit_sha),
                ("solver", solver.value if isinstance(solver, SolverBackend) else solver),
            ):
                if val is not None:
                    clauses.append(f"{col} = ?")
                    params.append(val)
            if not clauses:
                raise ValueError("get_receipt requires receipt_id or composite key filters.")
            sql = (
                "SELECT * FROM verification_receipts WHERE "
                + " AND ".join(clauses)
                + " ORDER BY updated_at_iso DESC LIMIT 1"
            )
            row = conn.execute(sql, tuple(params)).fetchone()
            return self._row_to_record(row) if row is not None else None

    def list_receipts(
        self,
        *,
        workspace_hash: str | None = None,
        status: VerificationStatus | str | None = None,
        branch_dirty: bool | None = None,
        solver: SolverBackend | str | None = None,
        limit: int = 200,
    ) -> list[StoredVerificationReceipt]:
        """List stored verification receipts matching optional filters."""
        clauses: list[str] = []
        params: list[Any] = []
        if workspace_hash is not None:
            clauses.append("workspace_hash = ?")
            params.append(workspace_hash)
        if status is not None:
            clauses.append("status = ?")
            params.append(status.value if isinstance(status, VerificationStatus) else status)
        if branch_dirty is not None:
            clauses.append("branch_dirty = ?")
            params.append(1 if branch_dirty else 0)
        if solver is not None:
            clauses.append("solver = ?")
            params.append(solver.value if isinstance(solver, SolverBackend) else solver)

        where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"SELECT * FROM verification_receipts{where_sql} ORDER BY updated_at_iso DESC LIMIT ?"
        params.append(max(1, int(limit)))

        with self._lock:
            conn = self._ensure_conn()
            rows = conn.execute(sql, tuple(params)).fetchall()
            return [self._row_to_record(row) for row in rows]

    def mark_branch_dirty(
        self,
        workspace_hash: str,
        *,
        commit_sha: str | None = None,
        fn_name: str | None = None,
        dirty: bool = True,
    ) -> int:
        """Set or clear `branch_dirty` across matching receipts for `workspace_hash`."""
        clauses = ["workspace_hash = ?"]
        params: list[Any] = [1 if dirty else 0, _now_iso(), workspace_hash]
        if commit_sha is not None:
            clauses.append("commit_sha = ?")
            params.append(commit_sha)
        if fn_name is not None:
            clauses.append("fn_name = ?")
            params.append(fn_name)
        sql = (
            "UPDATE verification_receipts SET branch_dirty = ?, updated_at_iso = ? WHERE "
            + " AND ".join(clauses)
        )
        with self._lock:
            conn = self._ensure_conn()
            cur = conn.execute(sql, tuple(params))
            conn.commit()
            return int(cur.rowcount)

    def summary(self, *, workspace_hash: str | None = None) -> dict[str, Any]:
        """Return aggregate status counts and dirty-branch summary for `workspace_hash` (or all)."""
        where_sql = " WHERE workspace_hash = ?" if workspace_hash is not None else ""
        params: tuple[Any, ...] = (workspace_hash,) if workspace_hash is not None else ()

        counts: dict[str, int] = {st.value: 0 for st in VerificationStatus}
        with self._lock:
            conn = self._ensure_conn()
            rows = conn.execute(
                f"SELECT status, COUNT(*) AS cnt FROM verification_receipts{where_sql} GROUP BY status",
                params,
            ).fetchall()
            for row in rows:
                counts[str(row["status"])] = int(row["cnt"])

            dirty_row = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM verification_receipts"
                f"{where_sql + ' AND ' if where_sql else ' WHERE '}branch_dirty = 1",
                params,
            ).fetchone()
            dirty_count = int(dirty_row["cnt"]) if dirty_row else 0

        total = sum(counts.values())
        return {
            "workspace_hash": workspace_hash,
            "total": total,
            **counts,
            "dirty_count": dirty_count,
            "branch_dirty": dirty_count > 0,
        }


def _compute_workspace_hash(workspace_root: str) -> str:
    real_norm = os.path.normcase(os.path.realpath(workspace_root or "."))
    return hashlib.blake2b(real_norm.encode("utf-8"), digest_size=16).hexdigest()


def _compute_tier2_receipt_sha256(
    workspace_hash: str,
    fn_name: str,
    fn_ast_hash: str,
    commit_sha: str,
    solver: SolverBackend,
    status: VerificationStatus,
    result: Tier2AdapterResult,
) -> str:
    payload = {
        "workspace_hash": workspace_hash,
        "fn_name": fn_name,
        "fn_ast_hash": fn_ast_hash,
        "commit_sha": commit_sha,
        "solver": solver.value,
        "tier": VerificationTier.ASYNC_TIER2.value,
        "status": status.value,
        "states_explored": result.states_explored,
        "passed": result.passed,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class Tier2FailureAlert(BaseModel):
    """Out-of-band counterexample failure / un-mergeable dirty branch alert."""

    model_config = ConfigDict(extra="forbid")

    alert_id: str = Field(min_length=1)
    job_id: str = Field(min_length=1)
    receipt_id: str = Field(min_length=1)
    workspace_hash: str = Field(min_length=1)
    fn_name: str = Field(min_length=1)
    fn_ast_hash: str = Field(min_length=1)
    commit_sha: str = ""
    solver: SolverBackend
    status: VerificationStatus
    branch_dirty: bool = True
    counterexample_trace: list[dict[str, Any]] = Field(default_factory=list)
    message: str = Field(min_length=1)
    created_at_iso: str


class Tier2JobStatus(BaseModel):
    """Live status snapshot of an enqueued Tier-2 verification job."""

    model_config = ConfigDict(extra="forbid")

    job_id: str = Field(min_length=1)
    solver: SolverBackend
    workspace_hash: str = Field(min_length=1)
    fn_name: str = Field(min_length=1)
    fn_ast_hash: str = Field(min_length=1)
    commit_sha: str = ""
    status: VerificationStatus
    receipt_id: str | None = None
    result: Tier2AdapterResult | None = None
    error: str | None = None
    created_at_iso: str
    updated_at_iso: str


class Tier2VerificationQueue:
    """Detached async background worker pool for heavy Tier-2 formal verification jobs."""

    def __init__(
        self,
        store: VerificationReceiptStore | None = None,
        *,
        db_path: Path | str | None = None,
        home_dir: Path | str | None = None,
        max_workers: int = 2,
        runner: AsyncCommandRunner | None = None,
        alert_callback: Callable[[Tier2FailureAlert], Awaitable[None] | None] | None = None,
    ) -> None:
        self.store = store or VerificationReceiptStore(db_path=db_path, home_dir=home_dir)
        self.max_workers = max(1, int(max_workers))
        self._runner: AsyncCommandRunner = runner or SubprocessCommandRunner()
        self._alert_callback = alert_callback

        self._queue: asyncio.Queue[Tier2JobSpec] | None = None
        self._pending_before_start: list[Tier2JobSpec] = []
        self._workers: list[asyncio.Task[None]] = []
        self._jobs: dict[str, Tier2JobStatus] = {}
        self._job_done_events: dict[str, asyncio.Event] = {}
        self._running: bool = False

        self.dirty_branches: dict[str, dict[str, Any]] = {}
        self.alerts: list[Tier2FailureAlert] = []
        self.events: asyncio.Queue[Tier2FailureAlert] = asyncio.Queue()

    @property
    def is_running(self) -> bool:
        """Return True while background worker tasks are active."""
        return self._running

    async def start(self) -> None:
        """Initialize the receipt store and launch background verification workers."""
        if self._running:
            return
        self.store.initialize()
        if self._queue is None:
            self._queue = asyncio.Queue()
        while self._pending_before_start:
            self._queue.put_nowait(self._pending_before_start.pop(0))
        self._running = True
        self._workers = [
            asyncio.create_task(self._worker_loop(idx), name=f"pvq-tier2-worker-{idx}")
            for idx in range(self.max_workers)
        ]

    async def stop(self) -> None:
        """Cancel active workers, terminate tracked subprocess trees, and close SQLite cleanly."""
        self._running = False
        workers = list(self._workers)
        self._workers.clear()
        for task in workers:
            if not task.done():
                task.cancel()

        terminate_fn = getattr(self._runner, "terminate_all", None)
        if callable(terminate_fn):
            res = terminate_fn()
            if inspect.isawaitable(res):
                with contextlib.suppress(Exception):
                    await res

        for task in workers:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

        for ev in self._job_done_events.values():
            ev.set()

        self.store.close()

    def enqueue(self, job_spec: Tier2JobSpec | Mapping[str, Any]) -> str:
        """Enqueue a Tier-2 job without blocking (`< 1 ms`) and return its `job_id`."""
        raw_spec = (
            job_spec
            if isinstance(job_spec, Tier2JobSpec)
            else Tier2JobSpec.model_validate(dict(job_spec))
        )
        job_id = raw_spec.job_id or f"t2-{uuid.uuid4().hex[:12]}"
        ws_hash = raw_spec.workspace_hash or _compute_workspace_hash(raw_spec.workspace_root)
        fn_ast_hash = raw_spec.fn_ast_hash or hashlib.blake2b(
            f"{raw_spec.fn_name}:{raw_spec.spec_path or ''}".encode(),
            digest_size=16,
        ).hexdigest()
        normalized = raw_spec.model_copy(
            update={
                "job_id": job_id,
                "workspace_hash": ws_hash,
                "fn_ast_hash": fn_ast_hash,
            }
        )

        now = _now_iso()
        receipt_id = f"pvq-t2-{normalized.solver.value}-{job_id}"
        self._jobs[job_id] = Tier2JobStatus(
            job_id=job_id,
            solver=normalized.solver,
            workspace_hash=ws_hash,
            fn_name=normalized.fn_name,
            fn_ast_hash=fn_ast_hash,
            commit_sha=normalized.commit_sha,
            status=VerificationStatus.QUEUED,
            receipt_id=receipt_id,
            created_at_iso=now,
            updated_at_iso=now,
        )
        self._job_done_events[job_id] = asyncio.Event()

        self.store.upsert_receipt(
            VerificationReceipt(
                receipt_id=receipt_id,
                workspace_hash=ws_hash,
                fn_name=normalized.fn_name,
                fn_ast_hash=fn_ast_hash,
                commit_sha=normalized.commit_sha,
                solver=normalized.solver,
                tier=VerificationTier.ASYNC_TIER2,
                status=VerificationStatus.QUEUED,
                created_at_iso=now,
            )
        )

        if self._queue is not None and self._running:
            self._queue.put_nowait(normalized)
        else:
            self._pending_before_start.append(normalized)
        return job_id

    def get_job(self, job_id: str) -> Tier2JobStatus | None:
        """Return the current status record for `job_id`, or None if unknown."""
        return self._jobs.get(job_id)

    async def wait_for_job(self, job_id: str, *, timeout_s: float = 30.0) -> Tier2JobStatus:
        """Wait until `job_id` finishes (or raise TimeoutError) and return its `Tier2JobStatus`."""
        ev = self._job_done_events.get(job_id)
        if ev is None:
            raise KeyError(f"Unknown Tier-2 job_id: {job_id!r}")
        await asyncio.wait_for(ev.wait(), timeout=timeout_s)
        status = self._jobs.get(job_id)
        if status is None:
            raise KeyError(f"Unknown Tier-2 job_id: {job_id!r}")
        return status

    async def drain(self, *, timeout_s: float = 30.0) -> None:
        """Wait until all currently queued Tier-2 jobs have finished processing."""
        if self._queue is None:
            return
        await asyncio.wait_for(self._queue.join(), timeout=timeout_s)

    def status_summary(self, *, workspace_hash: str | None = None) -> dict[str, Any]:
        """Return combined live queue metrics, SQLite receipt counts, and dirty-branch alerts."""
        store_summary = self.store.summary(workspace_hash=workspace_hash)
        jobs = [
            j
            for j in self._jobs.values()
            if workspace_hash is None or j.workspace_hash == workspace_hash
        ]
        queued_in_mem = sum(1 for j in jobs if j.status == VerificationStatus.QUEUED)
        dirty_map = (
            {k: v for k, v in self.dirty_branches.items() if k == workspace_hash}
            if workspace_hash is not None
            else dict(self.dirty_branches)
        )
        alerts_filtered = [
            a.model_dump()
            for a in self.alerts
            if workspace_hash is None or a.workspace_hash == workspace_hash
        ]
        return {
            **store_summary,
            "running": self._running,
            "max_workers": self.max_workers,
            "jobs_tracked": len(jobs),
            "queued_jobs": queued_in_mem,
            "dirty_branches": dirty_map,
            "alerts_count": len(alerts_filtered),
            "recent_alerts": alerts_filtered[-10:],
        }

    async def _emit_failure_alert(self, alert: Tier2FailureAlert) -> None:
        self.dirty_branches[alert.workspace_hash] = {
            "workspace_hash": alert.workspace_hash,
            "commit_sha": alert.commit_sha,
            "fn_name": alert.fn_name,
            "solver": alert.solver.value,
            "receipt_id": alert.receipt_id,
            "message": alert.message,
            "detected_at_iso": alert.created_at_iso,
        }
        self.alerts.append(alert)
        self.events.put_nowait(alert)
        if self._alert_callback is not None:
            try:
                maybe_awaitable = self._alert_callback(alert)
                if inspect.isawaitable(maybe_awaitable):
                    await maybe_awaitable
            except Exception:  # noqa: BLE001, S110
                pass

    async def _execute_job(self, job: Tier2JobSpec) -> None:
        job_state = self._jobs[job.job_id]
        receipt_id = job_state.receipt_id or f"pvq-t2-{job.solver.value}-{job.job_id}"
        try:
            result = await run_tier2_job(job, runner=self._runner)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            result = Tier2AdapterResult(
                solver=job.solver,
                status=VerificationStatus.ERROR,
                passed=False,
                exit_code=-1,
                error=f"Tier-2 worker error: {exc}",
            )

        now = _now_iso()
        if result.passed and result.status == VerificationStatus.SEALED:
            final_status = VerificationStatus.SEALED
            branch_dirty = False
        elif result.status == VerificationStatus.FAILED:
            final_status = VerificationStatus.FAILED
            branch_dirty = True
        else:
            final_status = VerificationStatus.ERROR
            branch_dirty = False

        receipt_sha = _compute_tier2_receipt_sha256(
            job.workspace_hash,
            job.fn_name,
            job.fn_ast_hash,
            job.commit_sha,
            job.solver,
            final_status,
            result,
        )

        receipt = VerificationReceipt(
            receipt_id=receipt_id,
            workspace_hash=job.workspace_hash,
            fn_name=job.fn_name,
            fn_ast_hash=job.fn_ast_hash,
            commit_sha=job.commit_sha,
            solver=job.solver,
            tier=VerificationTier.ASYNC_TIER2,
            status=final_status,
            triad=result.triad,
            latency_ms=result.latency_ms,
            receipt_sha256=receipt_sha,
            branch_dirty=branch_dirty,
            error=result.error,
            created_at_iso=job_state.created_at_iso,
        )
        self.store.upsert_receipt(receipt, counterexample_trace=result.counterexample_trace)

        self._jobs[job.job_id] = job_state.model_copy(
            update={
                "status": final_status,
                "result": result,
                "error": result.error,
                "updated_at_iso": now,
            }
        )

        if final_status == VerificationStatus.FAILED:
            self.store.mark_branch_dirty(
                job.workspace_hash,
                commit_sha=job.commit_sha or None,
                dirty=True,
            )
            alert = Tier2FailureAlert(
                alert_id=f"alert-{job.job_id}",
                job_id=job.job_id,
                receipt_id=receipt_id,
                workspace_hash=job.workspace_hash,
                fn_name=job.fn_name,
                fn_ast_hash=job.fn_ast_hash,
                commit_sha=job.commit_sha,
                solver=job.solver,
                status=final_status,
                branch_dirty=True,
                counterexample_trace=result.counterexample_trace,
                message=result.error or f"Tier-2 {job.solver.value} counterexample failure on {job.fn_name}.",
                created_at_iso=now,
            )
            await self._emit_failure_alert(alert)

    async def _worker_loop(self, _worker_idx: int) -> None:
        assert self._queue is not None
        while self._running:
            job = await self._queue.get()
            try:
                if self._running:
                    await self._execute_job(job)
            finally:
                done_ev = self._job_done_events.get(job.job_id)
                if done_ev is not None:
                    done_ev.set()
                self._queue.task_done()


__all__ = [
    "StoredVerificationReceipt",
    "Tier2FailureAlert",
    "Tier2JobStatus",
    "Tier2VerificationQueue",
    "VerificationReceiptStore",
]
