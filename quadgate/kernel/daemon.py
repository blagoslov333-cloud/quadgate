"""Async localhost HTTP/IPC kernel daemon (`127.0.0.1:8787`)."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import importlib
import importlib.util
import json
import logging
import os
import secrets
import statistics
import sys
import tempfile
import time
import tomllib
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import yaml  # type: ignore[import-untyped]
from aiohttp import web
from pydantic import BaseModel, ConfigDict, Field, ValidationError

import quadgate.kernel.gates as _gates_mod
from quadgate import __version__
from quadgate.contracts import (
    CartridgeSpec,
    GateEvent,
    GateType,
    GateVerdict,
    SolverBackend,
    SpecAuditCard,
    TriadCheckResult,
    TrustTier,
    VerdictAction,
    VerificationStatus,
)
from quadgate.drivers.base import CalibrationMethod, ClassifierDriver
from quadgate.drivers.decision1 import Decision1Driver
from quadgate.drivers.jev import JevDriver
from quadgate.drivers.layaa import LayaaDriver
from quadgate.drivers.logprob_fallback import LogprobFallbackDriver
from quadgate.drivers.onnx_local import LocalOnnxDriver, ZeroDepDriver
from quadgate.index.ast_gists import AstGistIndexer
from quadgate.index.cochange import CoChangeGraph
from quadgate.index.delta_capsule import DeltaCapsuleAssembler
from quadgate.index.slicer import HybridContextSlicer, render_slice
from quadgate.index.sqlite_fts import SqliteFtsStore, is_broad_umbrella_workspace_root
from quadgate.index.state_graph import (
    PoisonRejectionError,
    StateGraphStore,
    check_facts_air_gap,
    format_untrusted_facts,
    format_verified_facts,
)
from quadgate.kernel.audit_ledger import AuditLedger
from quadgate.kernel.calibration import CalibrationEngine
from quadgate.kernel.gates import GateEngine, ThresholdConfig, TierModelConfig
from quadgate.kernel.healing import SelfHealingEngine
from quadgate.kernel.hook_mux import HookMultiplexer
from quadgate.pvq.ast_cache import PvqTwoLayerCache
from quadgate.pvq.locks import check_atomicity_yield_parity, verify_invariants_lock
from quadgate.pvq.property_shims import (
    FastCheckSchedulerRunner,
    HypothesisStatefulRunner,
    StatefulMachine,
    evaluate_property_verdict,
    probe_property_runtimes,
)
from quadgate.pvq.solvers import SyncTier1Runner
from quadgate.pvq.solvers import check_prereqs as check_tier1_prereqs
from quadgate.pvq.spec_audit import validate_spec_audit_card
from quadgate.pvq.statechart import render_mermaid_statechart
from quadgate.pvq.tier2_adapters import Tier2JobSpec, check_tier2_prereqs, run_tier2_job
from quadgate.pvq.tier2_queue import Tier2VerificationQueue

DAEMON_VERSION = __version__
_CARTRIDGES_DIR = Path(__file__).resolve().parent.parent / "cartridges"
_DEFAULT_LATENCY_WINDOW = 10_000
_logger = logging.getLogger(__name__)


class DaemonConfig(BaseModel):
    """Runtime network and timeout settings for the persistent daemon."""

    model_config = ConfigDict(extra="forbid")

    host: str = "127.0.0.1"
    port: int = Field(default=8787, ge=0, le=65535)
    proxy_port: int = Field(default=8788, ge=0, le=65535)
    shim_timeout_ms: int = Field(default=450, ge=50, le=5000)
    idle_shutdown_minutes: int = Field(default=30, ge=0)


@dataclass(slots=True)
class _WorkspaceContext:
    """Isolated per-workspace state cached by canonical realpath hash."""

    workspace_hash: str
    workspace_root: Path
    cartridge: CartridgeSpec
    indexer: AstGistIndexer
    cochange: CoChangeGraph
    healing: SelfHealingEngine
    engine: GateEngine
    last_used_monotonic: float
    last_synced_monotonic: float = 0.0
    last_root_mtime_ns: int = -1
    sync_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    sync_in_flight: bool = False
    pending_sync_task: asyncio.Task[None] | None = None
    audit_ledger: AuditLedger | None = None


def _safe_stat_mtime_ns(path: Path | str) -> int:
    """Return st_mtime_ns for path, or -1 if missing/inaccessible."""
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        return -1


def resolve_quadgate_home(home_dir: Path | str | None = None) -> Path:
    """Resolve the QuadGate runtime home directory (`QUADGATE_HOME` or `~/.quadgate`)."""
    if home_dir is not None:
        return Path(home_dir).expanduser()
    env_home = os.environ.get("QUADGATE_HOME")
    if env_home:
        return Path(env_home).expanduser()
    return Path("~/.quadgate").expanduser()


def resolve_token_path(
    *,
    home_dir: Path | str | None = None,
    token_path: Path | str | None = None,
) -> Path:
    """Resolve the Bearer token file path honoring explicit args, env, and home dir."""
    if token_path is not None:
        return Path(token_path).expanduser()
    if home_dir is not None:
        return Path(home_dir).expanduser() / "run.token"
    env_token = os.environ.get("QUADGATE_TOKEN_PATH")
    if env_token:
        return Path(env_token).expanduser()
    return resolve_quadgate_home() / "run.token"


def resolve_state_path(
    *,
    home_dir: Path | str | None = None,
    state_path: Path | str | None = None,
) -> Path:
    """Resolve the runtime `daemon.json` state file path."""
    if state_path is not None:
        return Path(state_path).expanduser()
    if home_dir is not None:
        return Path(home_dir).expanduser() / "daemon.json"
    env_state = os.environ.get("QUADGATE_STATE_PATH")
    if env_state:
        return Path(env_state).expanduser()
    return resolve_quadgate_home() / "daemon.json"


def load_toml_config(config_path: Path | str | None = None) -> dict[str, Any]:
    """Load `quadgate.toml` when present, returning an empty dict if missing."""
    if config_path is None:
        return {}
    path = Path(config_path).expanduser()
    if not path.is_file():
        return {}
    with path.open("rb") as fh:
        data = tomllib.load(fh)
    return data if isinstance(data, dict) else {}


def load_cartridge_spec(name_or_path: CartridgeSpec | str | Path | None = None) -> CartridgeSpec:
    """Load a Domain Cartridge via `quadgate.kernel.gates.load_cartridge` or YAML fallback."""
    if isinstance(name_or_path, CartridgeSpec):
        return name_or_path
    target = name_or_path if name_or_path is not None else "software_engineering"
    loader = getattr(_gates_mod, "load_cartridge", None)
    if callable(loader):
        spec = loader(target)
        if isinstance(spec, CartridgeSpec):
            return spec

    candidate = Path(target).expanduser()
    if not candidate.is_file():
        stem = str(target).strip()
        if stem.endswith(".yaml"):
            candidate = _CARTRIDGES_DIR / stem
        else:
            candidate = _CARTRIDGES_DIR / f"{stem}.yaml"
    if not candidate.is_file():
        raise FileNotFoundError(f"Domain cartridge not found: {target!r}")
    raw = yaml.safe_load(candidate.read_text(encoding="utf-8"))
    return CartridgeSpec.model_validate(raw)


def _attach_saved_calibration(
    driver: ClassifierDriver,
    calibration_dir: Path,
) -> ClassifierDriver:
    """Attach an existing calibration profile for `driver.driver_id` if present on disk."""
    if driver.calibration_profile is not None:
        return driver
    if (
        isinstance(driver, LocalOnnxDriver)
        and driver.fallback_to_zero_dep
        and not driver._resolved_model_path.is_file()
    ):
        return driver
    try:
        profile = CalibrationEngine(profile_dir=calibration_dir).load_profile(driver.driver_id)
    except Exception:  # noqa: BLE001
        profile = None
    if profile is not None:
        if (
            profile.method == CalibrationMethod.TEMPERATURE_SCALING
            and profile.sample_count < 30
            and profile.temperature <= 0.35
        ):
            _logger.warning(
                "Skipping overfit low-sample calibration profile for %s "
                "(sample_count=%d, temperature=%.4f).",
                driver.driver_id,
                profile.sample_count,
                profile.temperature,
            )
            return driver
        driver.set_calibration_profile(profile)
    return driver


def _resolve_api_key_with_credentials(api_key_env: str, home_dir: Path) -> str | None:
    """Resolve `api_key_env` from `os.environ` or fallback `home_dir/credentials.json`."""
    env_val = (os.environ.get(api_key_env) or "").strip()
    if env_val:
        return env_val
    creds_path = home_dir / "credentials.json"
    if creds_path.is_file():
        try:
            creds = json.loads(creds_path.read_text(encoding="utf-8"))
            if isinstance(creds, dict):
                cred_val = str(creds.get(api_key_env) or "").strip()
                if cred_val:
                    return cred_val
        except (OSError, ValueError):
            pass
    return None


def build_driver_from_config(
    driver_name: str | None = None,
    *,
    toml_data: dict[str, Any] | None = None,
    calibration_dir: Path | None = None,
) -> ClassifierDriver:
    """Instantiate a configured ClassifierDriver with offline zero-dep fallback safety."""
    cfg = toml_data or {}
    classifier_cfg = cfg.get("classifier", {}) if isinstance(cfg.get("classifier"), dict) else {}

    active_cfg = classifier_cfg.get("active_driver")
    requested = (
        driver_name
        or (str(active_cfg) if active_cfg else None)
        or "zero_dep"
    ).strip().lower()
    fallback_name = str(classifier_cfg.get("fallback_driver", "zero_dep")).strip().lower()
    cal_dir = calibration_dir or (resolve_quadgate_home() / "calibration")

    driver: ClassifierDriver
    if requested == "zero_dep":
        driver = ZeroDepDriver()
    elif requested == "onnx_local":
        default_model = str(cal_dir.parent / "models" / "modernbert-int8.onnx")
        onnx_cfg = classifier_cfg.get("onnx_local", {})
        model_path = (
            str(onnx_cfg.get("model_path", default_model))
            if isinstance(onnx_cfg, dict)
            else default_model
        )
        device = str(onnx_cfg.get("device", "cpu")) if isinstance(onnx_cfg, dict) else "cpu"
        resolved_model = Path(model_path).expanduser()
        has_ort = False
        try:
            import importlib.util

            has_ort = importlib.util.find_spec("onnxruntime") is not None
        except Exception:  # noqa: BLE001
            has_ort = False
        if resolved_model.is_file() and has_ort:
            driver = LocalOnnxDriver(model_path=model_path, device=device)
        elif fallback_name == "zero_dep":
            driver = ZeroDepDriver()
        else:
            driver = LocalOnnxDriver(
                model_path=model_path,
                device=device,
                fallback_to_zero_dep=True,
            )
    elif requested == "layaa":
        layaa_cfg = classifier_cfg.get("layaa", {})
        if isinstance(layaa_cfg, dict):
            driver = LayaaDriver(
                model_path=str(layaa_cfg.get("model_path", "~/.quadgate/models/layaa-int8.onnx")),
                device=str(layaa_cfg.get("device", "cpu")),
                endpoint=layaa_cfg.get("endpoint"),
            )
        else:
            driver = LayaaDriver()
    elif requested == "decision1":
        d1_cfg = classifier_cfg.get("decision1", {})
        if isinstance(d1_cfg, dict):
            api_key_env = str(d1_cfg.get("api_key_env", "DECISION1_API_KEY"))
            driver = Decision1Driver(
                endpoint=str(d1_cfg.get("endpoint", "https://api.decision1.ai/v1/score")),
                api_key=_resolve_api_key_with_credentials(api_key_env, cal_dir.parent),
                max_heads=int(d1_cfg.get("max_heads", 1000)),
            )
        else:
            driver = Decision1Driver(
                api_key=_resolve_api_key_with_credentials("DECISION1_API_KEY", cal_dir.parent)
            )
    elif requested == "jev":
        jev_cfg = classifier_cfg.get("jev", {})
        if isinstance(jev_cfg, dict):
            api_key_env = str(jev_cfg.get("api_key_env", "JEV_API_KEY"))
            driver = JevDriver(
                endpoint=jev_cfg.get("endpoint"),
                api_key=os.environ.get(api_key_env),
                max_heads=int(jev_cfg.get("max_heads", 800)),
            )
        else:
            driver = JevDriver()
    elif requested == "logprob_fallback":
        driver = LogprobFallbackDriver()
    else:
        raise ValueError(f"Unsupported classifier driver: {requested!r}")

    return _attach_saved_calibration(driver, cal_dir)


def _atomic_write_text(path: Path, content: str, *, mode: int | None = None) -> None:
    """Atomically write UTF-8 text to `path` via a sibling temp file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        if mode is not None and os.name != "nt":
            os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _workspace_hash_for_path(workspace_root: str | Path) -> tuple[Path, str]:
    """Return canonical realpath and 128-bit blake2b workspace hash."""
    resolved = Path(os.path.realpath(str(workspace_root)))
    norm = os.path.normcase(str(resolved))
    ws_hash = hashlib.blake2b(norm.encode("utf-8"), digest_size=16).hexdigest()
    return resolved, ws_hash


def _read_contained_spec_path(spec_path_raw: Any, workspace_root: str) -> str:
    """Resolve and read `spec_path` enforcing strict containment inside `workspace_root`."""
    if not isinstance(spec_path_raw, str) or not spec_path_raw.strip():
        raise ValueError("Field 'spec_path' must be a non-empty string.")
    ws_real = os.path.realpath(os.path.expanduser(str(workspace_root or ".")))
    ws_norm = os.path.normcase(ws_real)
    raw_expanded = os.path.expanduser(spec_path_raw.strip())
    if (
        os.path.isabs(raw_expanded)
        or raw_expanded.startswith(("/", "\\"))
        or bool(os.path.splitdrive(raw_expanded)[0])
    ):
        cand_real = os.path.realpath(raw_expanded)
    else:
        cand_real = os.path.realpath(os.path.join(ws_real, raw_expanded))
    cand_norm = os.path.normcase(cand_real)
    try:
        inside = os.path.commonpath([ws_norm, cand_norm]) == ws_norm
    except ValueError:
        inside = False
    if not inside:
        raise ValueError(f"spec_path {spec_path_raw!r} resolves outside workspace_root.")
    cand_path = Path(cand_real)
    if not cand_path.is_file():
        raise ValueError(f"spec_path {spec_path_raw!r} not found in workspace_root.")
    return cand_path.read_text(encoding="utf-8")


def _resolve_hypothesis_machine_class(
    python_target: str,
    machine_class: str | None,
    workspace_root: str,
) -> type[Any]:
    """Load a `StatefulMachine` subclass from a file path or module target."""
    target_str = python_target.strip()
    if not target_str:
        raise ValueError("Field 'python_target' must be a non-empty file or module path.")

    mod: Any
    candidate_path = Path(target_str)
    if not candidate_path.is_absolute():
        ws_candidate = Path(workspace_root or ".") / candidate_path
        if ws_candidate.is_file():
            candidate_path = ws_candidate

    if candidate_path.is_file():
        spec = importlib.util.spec_from_file_location(
            f"_quadgate_pvq_hyp_{abs(hash(str(candidate_path)))}", candidate_path
        )
        if spec is None or spec.loader is None:
            raise ValueError(f"Unable to load Python target {candidate_path!s}.")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
    elif ":" in target_str:
        mod_name, cls_name = target_str.split(":", 1)
        mod = importlib.import_module(mod_name)
        machine_class = machine_class or cls_name
    else:
        mod = importlib.import_module(target_str)

    if machine_class:
        cls_obj = getattr(mod, machine_class, None)
        if not isinstance(cls_obj, type):
            raise ValueError(
                f"StatefulMachine class {machine_class!r} not found in {target_str!r}."
            )
        return cls_obj

    for attr in vars(mod).values():
        if (
            isinstance(attr, type)
            and attr is not StatefulMachine
            and issubclass(attr, StatefulMachine)
        ):
            return attr
    raise ValueError(f"No StatefulMachine subclass found in {target_str!r}.")


class QuadGateDaemon:
    """Async HTTP/IPC control-plane server handling `/v1/evaluate`, `/v1/health`, `/v1/stats`."""

    def __init__(
        self,
        config: DaemonConfig | None = None,
        *,
        home_dir: Path | str | None = None,
        token_path: Path | str | None = None,
        state_path: Path | str | None = None,
        cartridge: CartridgeSpec | str | Path | None = None,
        driver: ClassifierDriver | None = None,
        driver_name: str | None = None,
        thresholds: ThresholdConfig | None = None,
        tiers: TierModelConfig | None = None,
        idle_timeout_seconds: float | None = None,
        hygiene_interval_seconds: float | None = None,
        calibration_dir: Path | str | None = None,
    ) -> None:
        self.config = config or DaemonConfig()
        self.home_dir = resolve_quadgate_home(home_dir)
        self.token_path = resolve_token_path(home_dir=home_dir, token_path=token_path)
        self.state_path = resolve_state_path(home_dir=home_dir, state_path=state_path)
        self.calibration_dir = (
            Path(calibration_dir).expanduser()
            if calibration_dir is not None
            else self.home_dir / "calibration"
        )

        self.cartridge = load_cartridge_spec(cartridge)
        self.thresholds = thresholds or ThresholdConfig()
        self.tiers = tiers or TierModelConfig()

        if driver is not None:
            self.driver: ClassifierDriver = _attach_saved_calibration(driver, self.calibration_dir)
        elif driver_name is not None:
            self.driver = build_driver_from_config(
                driver_name,
                calibration_dir=self.calibration_dir,
            )
        else:
            self.driver = _attach_saved_calibration(ZeroDepDriver(), self.calibration_dir)

        if idle_timeout_seconds is not None:
            if idle_timeout_seconds <= 0:
                raise ValueError(
                    f"idle_timeout_seconds must be > 0; got {idle_timeout_seconds!r}."
                )
            self._idle_timeout_seconds = float(idle_timeout_seconds)
        else:
            self._idle_timeout_seconds = float(self.config.idle_shutdown_minutes) * 60.0

        if hygiene_interval_seconds is not None:
            if hygiene_interval_seconds <= 0:
                raise ValueError(
                    f"hygiene_interval_seconds must be > 0; got {hygiene_interval_seconds!r}."
                )
            self._hygiene_interval_seconds = float(hygiene_interval_seconds)
        else:
            self._hygiene_interval_seconds = 300.0

        self.bound_port: int = self.config.port
        self._auth_token: str | None = None
        self._wrote_token: bool = False
        self._wrote_state: bool = False
        self._started_at_iso: str | None = None
        self._started_monotonic: float | None = None
        self._last_activity_monotonic: float = time.monotonic()

        self._runner: web.AppRunner | None = None
        self._site: web.TCPSite | None = None
        self._idle_task: asyncio.Task[None] | None = None
        self._hygiene_task: asyncio.Task[None] | None = None
        self._shutdown_task: asyncio.Task[None] | None = None
        self._running: bool = False
        self._lifecycle_lock: asyncio.Lock | None = None
        self._workspace_lock: asyncio.Lock | None = None
        self._workspace_init_locks: dict[str, asyncio.Lock] = {}
        self._stopped_event: asyncio.Event | None = None
        self._audit_tasks: set[asyncio.Task[None]] = set()

        self._fts_store = SqliteFtsStore(self.home_dir / "pass0.db")
        self._fts_initialized: bool = False
        self._state_graph = StateGraphStore(self._fts_store)
        self._slicer = HybridContextSlicer(self._fts_store, self._state_graph)
        self._delta_assembler = DeltaCapsuleAssembler()
        self.tier2_queue = Tier2VerificationQueue(db_path=self.home_dir / "pvq_receipts.db")
        self._workspaces: dict[str, _WorkspaceContext] = {}
        self._hook_mux = HookMultiplexer()
        self._pvq_cache = PvqTwoLayerCache()

        # Telemetry metrics
        self._inflight_requests: int = 0
        self._total_requests: int = 0
        self._latency_sum_ms: float = 0.0
        self._latencies_ms: deque[float] = deque(maxlen=_DEFAULT_LATENCY_WINDOW)
        self._verdict_counts: dict[str, int] = {action.value: 0 for action in VerdictAction}
        self._gate_counts: dict[str, int] = {gate.value: 0 for gate in GateType}

    @classmethod
    def from_toml(
        cls,
        config_path: Path | str | None = None,
        *,
        host: str | None = None,
        port: int | None = None,
        idle_shutdown_minutes: int | None = None,
        idle_timeout_seconds: float | None = None,
        hygiene_interval_seconds: float | None = None,
        home_dir: Path | str | None = None,
        token_path: Path | str | None = None,
        state_path: Path | str | None = None,
        calibration_dir: Path | str | None = None,
    ) -> QuadGateDaemon:
        """Construct a daemon configured from `quadgate.toml` and optional CLI overrides."""
        data = load_toml_config(config_path)
        daemon_raw = dict(data.get("daemon", {})) if isinstance(data.get("daemon"), dict) else {}
        if host is not None:
            daemon_raw["host"] = host
        if port is not None:
            daemon_raw["port"] = port
        if idle_shutdown_minutes is not None:
            daemon_raw["idle_shutdown_minutes"] = idle_shutdown_minutes
        daemon_cfg = DaemonConfig.model_validate(daemon_raw)

        thresholds_raw = data.get("thresholds", {})
        thresholds = (
            ThresholdConfig.model_validate(thresholds_raw)
            if isinstance(thresholds_raw, dict) and thresholds_raw
            else ThresholdConfig()
        )

        tiers_section = data.get("tiers", {})
        models_raw = (
            tiers_section.get("models", {}) if isinstance(tiers_section, dict) else {}
        )
        tiers = (
            TierModelConfig.model_validate(models_raw)
            if isinstance(models_raw, dict) and models_raw
            else TierModelConfig()
        )

        cart_section = data.get("cartridge", {})
        cartridge_name = (
            str(cart_section.get("active", "software_engineering"))
            if isinstance(cart_section, dict)
            else "software_engineering"
        )

        resolved_home = resolve_quadgate_home(home_dir)
        resolved_cal = (
            Path(calibration_dir).expanduser()
            if calibration_dir is not None
            else (resolved_home / "calibration")
        )
        driver = build_driver_from_config(
            toml_data=data,
            calibration_dir=resolved_cal,
        )
        return cls(
            daemon_cfg,
            home_dir=home_dir,
            token_path=token_path,
            state_path=state_path,
            cartridge=cartridge_name,
            driver=driver,
            thresholds=thresholds,
            tiers=tiers,
            idle_timeout_seconds=idle_timeout_seconds,
            hygiene_interval_seconds=hygiene_interval_seconds,
            calibration_dir=resolved_cal,
        )

    @property
    def base_url(self) -> str:
        """Return the base HTTP URL for the bound daemon listener."""
        return f"http://{self.config.host}:{self.bound_port}"

    @property
    def auth_token(self) -> str | None:
        """Return the active Bearer authentication token if started."""
        return self._auth_token

    @property
    def is_running(self) -> bool:
        """Return True while the daemon HTTP server is actively serving."""
        return self._running

    def _get_lifecycle_lock(self) -> asyncio.Lock:
        if self._lifecycle_lock is None:
            self._lifecycle_lock = asyncio.Lock()
        return self._lifecycle_lock

    def _get_workspace_lock(self) -> asyncio.Lock:
        if self._workspace_lock is None:
            self._workspace_lock = asyncio.Lock()
        return self._workspace_lock

    def _get_stopped_event(self) -> asyncio.Event:
        if self._stopped_event is None:
            self._stopped_event = asyncio.Event()
        return self._stopped_event

    def _uptime_s(self) -> float:
        if self._started_monotonic is None:
            return 0.0
        return max(0.0, time.monotonic() - self._started_monotonic)

    def _health_payload(self) -> dict[str, object]:
        return {
            "status": "ok",
            "version": DAEMON_VERSION,
            "port": self.bound_port,
            "active_driver": self.driver.driver_id,
            "active_cartridge": self.cartridge.name,
            "uptime_s": round(self._uptime_s(), 3),
        }

    def _verify_bearer_header(self, request: web.Request) -> bool:
        expected = self._auth_token
        if not expected:
            return False
        auth_header = request.headers.get("Authorization")
        if not auth_header:
            return False
        parts = auth_header.split(None, 1)
        if len(parts) != 2 or parts[0].lower() != "bearer":
            return False
        provided = parts[1].strip().replace("\r", "").replace("\n", "")
        if not provided:
            return False
        return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))

    def _sync_workspace_index(
        self,
        indexer: AstGistIndexer,
        cochange: CoChangeGraph | None = None,
    ) -> None:
        if not self._fts_initialized or getattr(self._fts_store, "_conn", None) is None:
            self._fts_store.initialize()
            self._fts_initialized = True
        prev_cached = getattr(indexer, "_cached_result", None)
        gists = indexer.index_workspace(incremental=True)
        curr_cached = getattr(indexer, "_cached_result", None)
        if prev_cached is None:
            if gists:
                self._fts_store.upsert_gists(gists)
        elif curr_cached is not prev_cached:
            removed_paths = getattr(indexer, "last_removed_paths", None)
            if removed_paths:
                self._fts_store.delete_gists(indexer.workspace_hash, removed_paths)
            changed_gists = getattr(indexer, "last_changed_gists", None)
            if changed_gists is None:
                if gists:
                    self._fts_store.upsert_gists(gists)
            elif changed_gists:
                self._fts_store.upsert_gists(changed_gists)
        if cochange is not None:
            cochange.build_from_git_log()
            strong_pairs = cochange.export_strong_pairs(min_weight=0.40)
            if strong_pairs:
                self._state_graph.sync_cochange_edges(
                    indexer.workspace_hash, strong_pairs, min_weight=0.40
                )
        self._fts_store.register_workspace(
            indexer.workspace_hash, str(indexer.workspace_root)
        )
        if gists:
            self._state_graph.sync_import_edges(indexer.workspace_hash, gists)

    @staticmethod
    def _classify_resync_need(ctx: _WorkspaceContext, now_mono: float) -> str | None:
        cur_root_mtime = _safe_stat_mtime_ns(ctx.workspace_root)
        if cur_root_mtime == -1 or cur_root_mtime != ctx.last_root_mtime_ns:
            return "dirty"
        dir_mtimes: dict[str, int] | None = getattr(ctx.indexer, "_dir_mtimes", None)
        if isinstance(dir_mtimes, dict) and 0 < len(dir_mtimes) <= 8:
            ws_root_str = str(ctx.workspace_root)
            for rel_dir, prev_mtime in dir_mtimes.items():
                if not rel_dir:
                    continue
                sub_path = os.path.join(ws_root_str, rel_dir)
                if _safe_stat_mtime_ns(sub_path) != prev_mtime:
                    return "dirty"
        if (now_mono - ctx.last_synced_monotonic) >= 30.0:
            return "periodic"
        return None

    @staticmethod
    def _needs_workspace_resync(ctx: _WorkspaceContext, now_mono: float) -> bool:
        return QuadGateDaemon._classify_resync_need(ctx, now_mono) is not None

    async def _run_periodic_workspace_sync(self, ctx: _WorkspaceContext) -> None:
        if ctx.sync_in_flight or is_broad_umbrella_workspace_root(str(ctx.workspace_root)):
            return
        async with ctx.sync_lock:
            if not self._running or self._classify_resync_need(ctx, time.monotonic()) is None:
                return
            ctx.sync_in_flight = True
            try:
                await asyncio.to_thread(self._sync_workspace_index, ctx.indexer, None)
                ctx.last_synced_monotonic = time.monotonic()
                ctx.last_root_mtime_ns = _safe_stat_mtime_ns(ctx.workspace_root)
            except Exception:  # noqa: BLE001, S110
                pass
            finally:
                ctx.sync_in_flight = False

    async def _get_or_create_workspace(
        self,
        workspace_root: str,
        *,
        reindex_if_intake_turn1: bool = False,
    ) -> _WorkspaceContext:
        resolved, ws_hash = _workspace_hash_for_path(workspace_root)
        ctx = self._workspaces.get(ws_hash)
        if ctx is not None:
            now_mono = time.monotonic()
            ctx.last_used_monotonic = now_mono
            if reindex_if_intake_turn1:
                resync_kind = self._classify_resync_need(ctx, now_mono)
                if resync_kind is None:
                    return ctx
                if resync_kind == "dirty" and not is_broad_umbrella_workspace_root(
                    str(ctx.workspace_root)
                ):
                    async with ctx.sync_lock:
                        if self._classify_resync_need(ctx, time.monotonic()) is not None:
                            ctx.sync_in_flight = True
                            try:
                                await asyncio.to_thread(
                                    self._sync_workspace_index, ctx.indexer, None
                                )
                                ctx.last_synced_monotonic = time.monotonic()
                                ctx.last_root_mtime_ns = _safe_stat_mtime_ns(
                                    ctx.workspace_root
                                )
                            finally:
                                ctx.sync_in_flight = False
                elif resync_kind == "periodic" and not ctx.sync_in_flight and (
                    ctx.pending_sync_task is None or ctx.pending_sync_task.done()
                ):
                    ctx.pending_sync_task = asyncio.create_task(
                        self._run_periodic_workspace_sync(ctx)
                    )
            return ctx

        ws_lock = self._workspace_init_locks.get(ws_hash)
        if ws_lock is None:
            ws_lock = asyncio.Lock()
            self._workspace_init_locks[ws_hash] = ws_lock
        async with ws_lock:
            ctx = self._workspaces.get(ws_hash)
            if ctx is not None:
                ctx.last_used_monotonic = time.monotonic()
                return ctx

            indexer = AstGistIndexer(resolved, cartridge=self.cartridge)
            cochange = CoChangeGraph(resolved)
            if not is_broad_umbrella_workspace_root(str(resolved)):
                await asyncio.to_thread(self._sync_workspace_index, indexer, cochange)

            ws_state_dir = self.home_dir / "workspaces" / ws_hash
            healing_db = ws_state_dir / "healing.db"
            grey_zone_log = (
                resolved / ".quadgate" / "logs" / "grey_zone.jsonl"
                if resolved.exists()
                else ws_state_dir / "grey_zone.jsonl"
            )
            healing = SelfHealingEngine(
                db_path=healing_db,
                workspace_root=resolved,
                grey_zone_log_path=grey_zone_log,
                tiers=self.tiers,
                state_graph=self._state_graph,
            )
            env_audit = os.environ.get("QUADGATE_AUDIT_LEDGER", "").strip().lower()
            audit_ledger: AuditLedger | None = None
            if env_audit not in {"0", "false", "no", "off"} and (
                env_audit in {"1", "true", "yes", "on"} or (resolved / ".quadgate").is_dir()
            ):
                    ledger_target = (
                        resolved / ".quadgate" / "logs" / "audit_ledger.jsonl"
                        if resolved.exists()
                        else ws_state_dir / "audit_ledger.jsonl"
                    )
                    audit_ledger = AuditLedger(ledger_target)

            engine = GateEngine(
                self.cartridge,
                thresholds=self.thresholds,
                tiers=self.tiers,
                driver=self.driver,
                fts_store=self._fts_store,
                indexer=indexer,
                cochange=cochange,
                healing=healing,
                state_graph=self._state_graph,
                slicer=self._slicer,
                delta_assembler=self._delta_assembler,
                tier2_queue=self.tier2_queue,
                audit_ledger=audit_ledger,
                audit_async_dispatch=True,
            )
            sync_mono = time.monotonic()
            ctx = _WorkspaceContext(
                workspace_hash=ws_hash,
                workspace_root=resolved,
                cartridge=self.cartridge,
                indexer=indexer,
                cochange=cochange,
                healing=healing,
                engine=engine,
                last_used_monotonic=sync_mono,
                last_synced_monotonic=sync_mono,
                last_root_mtime_ns=_safe_stat_mtime_ns(resolved),
                audit_ledger=audit_ledger,
            )
            self._workspaces[ws_hash] = ctx
            return ctx

    def _record_stats(self, event: GateEvent, verdict: GateVerdict, elapsed_ms: float) -> None:
        self._total_requests += 1
        self._latency_sum_ms += elapsed_ms
        self._latencies_ms.append(elapsed_ms)
        action_key = verdict.action.value
        self._verdict_counts[action_key] = self._verdict_counts.get(action_key, 0) + 1
        gate_key = event.gate.value
        self._gate_counts[gate_key] = self._gate_counts.get(gate_key, 0) + 1

    async def _http_health(self, request: web.Request) -> web.Response:
        if "Authorization" in request.headers and not self._verify_bearer_header(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        body = json.dumps(self._health_payload(), separators=(",", ":"))
        return web.Response(text=body, status=200, content_type="application/json")

    async def _http_stats(self, request: web.Request) -> web.Response:
        if not self._verify_bearer_header(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        payload = await self.stats()
        return web.json_response(payload, status=200)

    async def _http_evaluate(self, request: web.Request) -> web.Response:
        if not self._verify_bearer_header(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        try:
            raw = await request.read()
            body = json.loads(raw)
        except Exception as exc:  # noqa: BLE001
            return web.json_response({"error": f"Invalid JSON payload: {exc}"}, status=400)
        if not isinstance(body, dict):
            return web.json_response({"error": "Request body must be a JSON object"}, status=400)
        try:
            event = GateEvent.model_validate(body)
        except ValidationError as exc:
            return web.json_response(
                {"error": "Invalid GateEvent", "details": exc.errors()},
                status=400,
            )

        verdict = await self.handle_evaluate(event)
        return web.Response(
            text=verdict.model_dump_json(),
            status=200,
            content_type="application/json",
        )

    async def _http_hook_mux(self, request: web.Request) -> web.Response:
        body, err_resp = await self._read_auth_json_body(request)
        if err_resp is not None or body is None:
            return err_resp  # type: ignore[return-value]

        raw_event = body.get("event")
        event_str = str(raw_event).strip() if isinstance(raw_event, str) else None
        payload_obj = body.get("payload")
        if payload_obj is None:
            payload_dict = {
                k: v for k, v in body.items() if k not in {"event", "payload", "runtime_env"}
            }
        elif isinstance(payload_obj, dict):
            payload_dict = payload_obj
        else:
            return web.json_response({"error": "Field 'payload' must be a JSON object"}, status=400)

        raw_env = body.get("runtime_env")
        runtime_env = (
            {str(k): str(v) for k, v in raw_env.items() if isinstance(k, str) and isinstance(v, str)}
            if isinstance(raw_env, dict)
            else None
        )

        self._last_activity_monotonic = time.monotonic()
        proto = self._hook_mux.evaluate(event_str, payload_dict, runtime_env=runtime_env)
        return web.Response(
            text=json.dumps(proto, ensure_ascii=False, separators=(",", ":")),
            status=200,
            content_type="application/json",
        )

    async def _delayed_stop(self) -> None:
        await asyncio.sleep(0.02)
        await self.stop()

    async def _http_shutdown(self, request: web.Request) -> web.Response:
        if not self._verify_bearer_header(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        if self._shutdown_task is None or self._shutdown_task.done():
            self._shutdown_task = asyncio.create_task(self._delayed_stop())
        return web.json_response({"status": "shutting_down"}, status=200)

    async def _read_auth_json_body(
        self,
        request: web.Request,
    ) -> tuple[dict[str, Any] | None, web.Response | None]:
        if not self._verify_bearer_header(request):
            return None, web.json_response({"error": "Unauthorized"}, status=401)
        try:
            raw = await request.read()
            body = json.loads(raw) if raw.strip() else {}
        except Exception as exc:  # noqa: BLE001
            return None, web.json_response({"error": f"Invalid JSON payload: {exc}"}, status=400)
        if not isinstance(body, dict):
            return None, web.json_response({"error": "Request body must be a JSON object"}, status=400)
        return body, None

    async def _http_pvq_verify_status(self, request: web.Request) -> web.Response:
        if not self._verify_bearer_header(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        ws_root = request.query.get("workspace_root")
        ws_hash = request.query.get("workspace_hash")
        if not ws_hash and ws_root:
            _, ws_hash = _workspace_hash_for_path(ws_root)

        self.tier2_queue.store.initialize()
        status_summary = self.tier2_queue.status_summary(workspace_hash=ws_hash)
        receipts = [
            r.model_dump()
            for r in self.tier2_queue.store.list_receipts(workspace_hash=ws_hash)
        ]
        dirty_branches = status_summary.get("dirty_branches", {})
        alerts = [
            a.model_dump()
            for a in self.tier2_queue.alerts
            if ws_hash is None or a.workspace_hash == ws_hash
        ]
        prereqs = {
            "tier1": check_tier1_prereqs(),
            "property_runtimes": probe_property_runtimes(ws_root),
            "tier2": check_tier2_prereqs(workspace_root=ws_root),
        }
        return web.json_response(
            {
                "status_summary": status_summary,
                "receipts": receipts,
                "dirty_branches": dirty_branches,
                "alerts": alerts,
                "prereqs": prereqs,
            },
            status=200,
        )

    async def _http_pvq_enqueue(self, request: web.Request) -> web.Response:
        body, err_resp = await self._read_auth_json_body(request)
        if err_resp is not None or body is None:
            return err_resp  # type: ignore[return-value]
        try:
            job_spec = Tier2JobSpec.model_validate(body)
        except ValidationError as exc:
            return web.json_response(
                {"error": "Invalid Tier2JobSpec", "details": exc.errors()},
                status=400,
            )
        job_id = self.tier2_queue.enqueue(job_spec)
        job_status = self.tier2_queue.get_job(job_id)
        return web.json_response(
            {
                "job_id": job_id,
                "status": "queued",
                "workspace_hash": job_status.workspace_hash if job_status else "",
                "receipt_id": job_status.receipt_id if job_status else "",
            },
            status=200,
        )

    async def _http_pvq_solve(self, request: web.Request) -> web.Response:
        body, err_resp = await self._read_auth_json_body(request)
        if err_resp is not None or body is None:
            return err_resp  # type: ignore[return-value]

        solver_raw = str(body.get("solver") or "").strip().lower()
        is_tier2_trace = (
            body.get("trace_events") is not None
            or body.get("trace_path") is not None
            or body.get("tier") == "tier2"
            or solver_raw in {"tlc", "quint", "kani", "lean4"}
        )
        if is_tier2_trace:
            job_dict = dict(body)
            job_dict.setdefault("solver", solver_raw or SolverBackend.TLC.value)
            job_dict.setdefault("fn_name", "solve_target")
            try:
                job_spec = Tier2JobSpec.model_validate(job_dict)
            except ValidationError as exc:
                return web.json_response(
                    {"error": "Invalid Tier-2 solve request", "details": exc.errors()},
                    status=400,
                )
            t2_res = await run_tier2_job(job_spec)
            return web.json_response(
                {
                    "passed": t2_res.passed,
                    "status": t2_res.status.value,
                    "result": t2_res.model_dump(),
                },
                status=200,
            )

        ws_root = str(body.get("workspace_root") or ".")
        if solver_raw == "hypothesis" or (
            body.get("python_target") is not None
            or body.get("machine_class") is not None
        ):
            py_target_raw = body.get("python_target") or body.get("target")
            py_target = str(py_target_raw).strip() if isinstance(py_target_raw, str) else ""
            cls_name_raw = body.get("machine_class")
            cls_name = (
                str(cls_name_raw).strip()
                if isinstance(cls_name_raw, str) and cls_name_raw.strip()
                else None
            )
            try:
                machine_cls = _resolve_hypothesis_machine_class(py_target, cls_name, ws_root)
            except (ValueError, ImportError) as exc:
                return web.json_response({"error": str(exc)}, status=400)
            hyp_runner = HypothesisStatefulRunner(
                timeout_ms=float(body.get("timeout_ms", 450.0)),
                max_examples=int(body.get("max_examples", 60)),
                max_steps=int(body.get("max_steps", 16)),
                workspace_root=ws_root,
            )
            prop_res = await asyncio.to_thread(
                hyp_runner.run,
                machine_cls,
                seed=int(body.get("seed", 0)),
                fn_name=str(body["fn_name"]) if body.get("fn_name") is not None else None,
            )
            verdict = evaluate_property_verdict(prop_res)
            return web.json_response(
                {
                    "passed": prop_res.passed,
                    "status": (
                        prop_res.receipt.status.value
                        if prop_res.receipt is not None
                        else ("provisional_pass" if prop_res.passed else "failed")
                    ),
                    "result": prop_res.model_dump(),
                    "verdict": verdict.model_dump(),
                },
                status=200,
            )

        if solver_raw == "fast_check" or "target" in body or "js_target" in body:
            target = body.get("target") or body.get("js_target")
            if not isinstance(target, str) or not target.strip():
                return web.json_response({"error": "Missing JS/TS 'target' source or path."}, status=400)
            fc_runner = FastCheckSchedulerRunner(
                timeout_ms=float(body.get("timeout_ms", 450.0)),
                max_runs=int(body.get("max_runs", 16)),
                workspace_root=body.get("workspace_root"),
            )
            prop_res = await asyncio.to_thread(
                fc_runner.run,
                target,
                seed=int(body.get("seed", 0)),
                fn_name=str(body.get("fn_name", "async_target")),
            )
            verdict = evaluate_property_verdict(prop_res)
            return web.json_response(
                {
                    "passed": prop_res.passed,
                    "status": (
                        prop_res.receipt.status.value
                        if prop_res.receipt is not None
                        else ("provisional_pass" if prop_res.passed else "failed")
                    ),
                    "result": prop_res.model_dump(),
                    "verdict": verdict.model_dump(),
                },
                status=200,
            )

        spec_input: Any = body.get("spec") or body.get("triad_spec") or body.get("spec_text")
        if spec_input is None and body.get("spec_path") is not None:
            try:
                spec_input = _read_contained_spec_path(body.get("spec_path"), ws_root)
            except ValueError as exc:
                return web.json_response({"error": str(exc)}, status=400)
        if spec_input is None:
            spec_input = body
        solver_enum: SolverBackend | None = None
        if solver_raw:
            try:
                solver_enum = SolverBackend(solver_raw)
            except ValueError:
                return web.json_response({"error": f"Unsupported solver: {solver_raw!r}"}, status=400)

        runner = SyncTier1Runner(budget_ms=float(body.get("budget_ms", 500.0)))
        receipt = await asyncio.to_thread(
            self._pvq_cache.solve_tier1_cached,
            runner,
            spec_input,
            workspace_root=str(body.get("workspace_root", ".")),
            fn_name=body.get("fn_name"),
            solver=solver_enum,
            commit_sha=str(body.get("commit_sha", "")),
        )
        return web.json_response(
            {
                "passed": receipt.status == VerificationStatus.PROVISIONAL_PASS,
                "status": receipt.status.value,
                "receipt": receipt.model_dump(),
                "triad": receipt.triad.model_dump() if receipt.triad is not None else None,
            },
            status=200,
        )

    async def _http_pvq_check_invariants(self, request: web.Request) -> web.Response:
        body, err_resp = await self._read_auth_json_body(request)
        if err_resp is not None or body is None:
            return err_resp  # type: ignore[return-value]

        ws_root = str(body.get("workspace_root") or ".")
        target_path = body.get("target_path") or body.get("spec_path")
        proposed_text = body.get("proposed_text")
        diff_text = body.get("diff_text")
        bypass_gates = bool(body.get("bypass_gates", False))

        lock_receipt = verify_invariants_lock(
            ws_root,
            target_path=str(target_path) if target_path is not None else None,
            proposed_text=str(proposed_text) if proposed_text is not None else None,
            diff_text=str(diff_text) if diff_text is not None else None,
            bypass_gates=bypass_gates,
        )

        atomicity_receipt = None
        spec_text_val = (
            str(body["spec_text"])
            if body.get("spec_text") is not None
            else (str(proposed_text) if proposed_text is not None else None)
        )
        code_text_val = str(body["code_text"]) if body.get("code_text") is not None else ""
        if not code_text_val and body.get("code_path") is not None:
            cp = Path(str(body["code_path"]))
            if not cp.is_absolute():
                cp = Path(ws_root) / cp
            if cp.is_file():
                code_text_val = cp.read_text(encoding="utf-8", errors="replace")
        raw_yield = body.get("yield_count")
        yield_count_val = int(raw_yield) if raw_yield is not None else None
        if target_path is not None or spec_text_val is not None or code_text_val:
            atomicity_receipt = check_atomicity_yield_parity(
                ws_root,
                spec_path=str(target_path) if target_path is not None else None,
                spec_text=spec_text_val,
                yield_count=yield_count_val,
                code_text=code_text_val,
                target_fn=str(body["target_fn"]) if body.get("target_fn") is not None else None,
                bypass_gates=bypass_gates,
            )

        spec_audit_errors: list[str] = []
        if body.get("spec_audit_card") is not None:
            try:
                card = SpecAuditCard.model_validate(body["spec_audit_card"])
            except ValidationError as exc:
                return web.json_response(
                    {"error": "Invalid SpecAuditCard", "details": exc.errors()},
                    status=400,
                )
            spec_audit_errors = validate_spec_audit_card(card)
        elif body.get("spec_audit_markdown") is not None:
            spec_audit_errors = validate_spec_audit_card(str(body["spec_audit_markdown"]))
        elif body.get("check_spec_audit"):
            audit_path = Path(ws_root) / "SPEC_AUDIT.md"
            if audit_path.is_file():
                spec_audit_errors = validate_spec_audit_card(
                    audit_path.read_text(encoding="utf-8", errors="replace")
                )
            else:
                spec_audit_errors = ["SPEC_AUDIT.md not found."]

        passed = (
            lock_receipt is None
            and atomicity_receipt is None
            and not spec_audit_errors
        )
        return web.json_response(
            {
                "passed": passed,
                "lock_ok": lock_receipt is None,
                "atomicity_ok": atomicity_receipt is None,
                "lock_receipt": lock_receipt.model_dump() if lock_receipt is not None else None,
                "atomicity_receipt": (
                    atomicity_receipt.model_dump() if atomicity_receipt is not None else None
                ),
                "spec_audit_errors": spec_audit_errors,
            },
            status=200,
        )

    async def _http_pvq_triage_trace(self, request: web.Request) -> web.Response:
        body, err_resp = await self._read_auth_json_body(request)
        if err_resp is not None or body is None:
            return err_resp  # type: ignore[return-value]

        triad_res: TriadCheckResult | None = None
        if isinstance(body.get("triad_result"), dict):
            try:
                triad_res = TriadCheckResult.model_validate(body["triad_result"])
            except ValidationError as exc:
                return web.json_response(
                    {"error": "Invalid TriadCheckResult", "details": exc.errors()},
                    status=400,
                )

        state_graph = body.get("state_graph")
        ce_trace = body.get("counterexample_trace")
        if triad_res is None and (
            isinstance(state_graph, dict)
            or (isinstance(ce_trace, list) and bool(ce_trace))
        ):
            sg = dict(state_graph) if isinstance(state_graph, dict) else {}
            ce = list(ce_trace) if isinstance(ce_trace, list) else []
            triad_res = TriadCheckResult(
                spec_id=str(body.get("spec_id", "trace")),
                safety_passed=not bool(sg.get("failing") or ce),
                non_vacuity_passed=True,
                liveness_passed=True,
                state_graph=sg,
                counterexample_trace=ce,
            )

        from quadgate.pvq.healing_loop import CounterexampleHealer

        healer_driver = (
            self.driver
            if not self.driver.capabilities.is_cloud
            else ZeroDepDriver()
        )
        healer = CounterexampleHealer(driver=healer_driver, tiers=self.tiers)
        cause, conf = await healer.classify_counterexample(
            triad_res,
            failure_reason=str(body.get("failure_reason", "")),
            code_snippet=str(body.get("code_snippet", "")),
            spec_text=str(body.get("spec_text", "")),
            cloud_egress_allowed=bool(body.get("cloud_egress_allowed", False)),
        )
        decision = healer.decide_healing_action(
            cause,
            strike_count=int(body.get("strike_count", 0)),
            confidence=conf,
            workspace_root=body.get("workspace_root"),
            spec_path=body.get("spec_path"),
            proposed_spec_text=body.get("proposed_spec_text"),
            violated_path=body.get("violated_path"),
        )

        mermaid_str: str | None = None
        if triad_res is not None:
            raw_dtype = str(body.get("diagram_type", "flowchart"))
            dtype: Literal["stateDiagram-v2", "flowchart"] = (
                "stateDiagram-v2" if raw_dtype == "stateDiagram-v2" else "flowchart"
            )
            mermaid_str = render_mermaid_statechart(triad_res, diagram_type=dtype)

        triage_payload: dict[str, Any] | None = None
        has_code_pair = (
            isinstance(body.get("old_code"), str) and isinstance(body.get("new_code"), str)
        )
        if (
            body.get("run_triage")
            or has_code_pair
            or body.get("old_function_hashes") is not None
            or body.get("new_function_hashes") is not None
        ):
            from quadgate.pvq.triage import PvqTriageEngine

            ws_root = str(body.get("workspace_root") or ".")
            old_fn_h = body.get("old_function_hashes")
            new_fn_h = body.get("new_function_hashes")
            old_yc = body.get("old_yield_counts")
            new_yc = body.get("new_yield_counts")
            if has_code_pair and old_fn_h is None and new_fn_h is None:
                old_fn_h, new_fn_h, auto_old_yc, auto_new_yc = (
                    self._pvq_cache.extract_triage_hashes(
                        str(body["old_code"]),
                        str(body["new_code"]),
                    )
                )
                if old_yc is None:
                    old_yc = auto_old_yc
                if new_yc is None:
                    new_yc = auto_new_yc

            triage_engine = PvqTriageEngine(
                driver=healer_driver,
                workspace_root=ws_root,
                cloud_egress_allowed=bool(body.get("cloud_egress_allowed", False)),
            )
            triage_decision = await triage_engine.triage(
                old_function_hashes=old_fn_h,
                new_function_hashes=new_fn_h,
                old_yield_counts=old_yc,
                new_yield_counts=new_yc,
                query_text=str(body.get("query_text", body.get("failure_reason", ""))),
                diff_text=str(body.get("diff_text", "")),
            )
            triage_payload = triage_decision.model_dump()

        return web.json_response(
            {
                "root_cause": cause.value,
                "confidence": conf,
                "healing_decision": decision.model_dump(),
                "mermaid": mermaid_str,
                "triage": triage_payload,
            },
            status=200,
        )

    async def _http_index_slice(self, request: web.Request) -> web.Response:
        body, err_resp = await self._read_auth_json_body(request)
        if err_resp is not None or body is None:
            return err_resp  # type: ignore[return-value]

        query = body.get("query")
        if not isinstance(query, str) or not query.strip():
            return web.json_response(
                {"error": "Field 'query' must be a non-empty string."},
                status=400,
            )

        workspace_root = str(body.get("workspace_root") or ".")
        try:
            token_budget = int(body.get("token_budget", 2000))
        except (TypeError, ValueError):
            token_budget = 2000

        try:
            max_candidates = int(body.get("max_candidates", 32))
        except (TypeError, ValueError):
            max_candidates = 32

        self._inflight_requests += 1
        self._last_activity_monotonic = time.monotonic()
        try:
            ctx = await self._get_or_create_workspace(
                workspace_root,
                reindex_if_intake_turn1=True,
            )
            bundle = await asyncio.to_thread(
                self._slicer.slice,
                query=query,
                workspace_hash=ctx.workspace_hash,
                workspace_root=str(ctx.workspace_root),
                token_budget=token_budget,
                max_candidates=max_candidates,
            )
            rendered = render_slice(bundle)
            return web.json_response(
                {
                    "status": "ok",
                    "bundle": bundle.model_dump(mode="json"),
                    "rendered_text": rendered,
                    "cloud_egress_allowed": bundle.cloud_egress_allowed,
                },
                status=200,
            )
        finally:
            self._inflight_requests = max(0, self._inflight_requests - 1)
            self._last_activity_monotonic = time.monotonic()

    async def _http_index_facts(self, request: web.Request) -> web.Response:
        body, err_resp = await self._read_auth_json_body(request)
        if err_resp is not None or body is None:
            return err_resp  # type: ignore[return-value]

        action = str(body.get("action") or "query").strip().lower()
        workspace_root = str(body.get("workspace_root") or ".")
        resolved, ws_hash = _workspace_hash_for_path(workspace_root)
        ws_root_str = str(resolved)

        if not self._fts_initialized or getattr(self._fts_store, "_conn", None) is None:
            self._fts_store.initialize()
            self._fts_initialized = True

        self._inflight_requests += 1
        self._last_activity_monotonic = time.monotonic()
        try:
            if action == "query":
                now_ns = body.get("now_ns")
                include_untrusted = bool(body.get("include_untrusted", True))
                facts = await asyncio.to_thread(
                    self._state_graph.query_active_facts,
                    ws_hash,
                    subject_key=body.get("subject_key"),
                    predicate=body.get("predicate"),
                    now_ns=int(now_ns) if now_ns is not None else None,
                    include_untrusted=include_untrusted,
                )
                verified_text = format_verified_facts(facts)
                untrusted_data_block = format_untrusted_facts(facts)
                cloud_egress_allowed = check_facts_air_gap(facts, workspace_root=ws_root_str)
                return web.json_response(
                    {
                        "status": "ok",
                        "action": action,
                        "facts": [f.model_dump(mode="json") for f in facts],
                        "verified_text": verified_text,
                        "untrusted_data_block": untrusted_data_block,
                        "cloud_egress_allowed": cloud_egress_allowed,
                    },
                    status=200,
                )

            if action == "as_of":
                as_of_ns = body.get("as_of_ns")
                target_as_of = int(as_of_ns) if as_of_ns is not None else time.time_ns()
                facts = await asyncio.to_thread(
                    self._state_graph.query_facts_as_of,
                    ws_hash,
                    target_as_of,
                    subject_key=body.get("subject_key"),
                    predicate=body.get("predicate"),
                )
                verified_text = format_verified_facts(facts)
                untrusted_data_block = format_untrusted_facts(facts)
                cloud_egress_allowed = check_facts_air_gap(facts, workspace_root=ws_root_str)
                return web.json_response(
                    {
                        "status": "ok",
                        "action": action,
                        "facts": [f.model_dump(mode="json") for f in facts],
                        "verified_text": verified_text,
                        "untrusted_data_block": untrusted_data_block,
                        "cloud_egress_allowed": cloud_egress_allowed,
                    },
                    status=200,
                )

            if action == "upsert":
                subject_key = body.get("subject_key")
                predicate = body.get("predicate")
                fact_text = body.get("fact_text")
                source_type = body.get("source_type") or "internal"
                writer_id = body.get("writer_id") or "daemon"
                trust_tier = body.get("trust_tier") or TrustTier.TIER2_INTERNAL
                reviewed = bool(body.get("reviewed", False))
                valid_from_ns = body.get("valid_from_ns")
                expires_at_ns = body.get("expires_at_ns")
                ttl_seconds = body.get("ttl_seconds")
                metadata = body.get("metadata")
                jaccard_threshold = float(body.get("jaccard_threshold", 0.85))
                now_ns = body.get("now_ns")

                try:
                    fact = await asyncio.to_thread(
                        self._state_graph.upsert_fact,
                        ws_hash,
                        subject_key=str(subject_key or ""),
                        predicate=str(predicate or ""),
                        fact_text=str(fact_text or ""),
                        source_type=str(source_type),
                        writer_id=str(writer_id),
                        trust_tier=trust_tier,
                        reviewed=reviewed,
                        valid_from_ns=int(valid_from_ns) if valid_from_ns is not None else None,
                        expires_at_ns=int(expires_at_ns) if expires_at_ns is not None else None,
                        ttl_seconds=float(ttl_seconds) if ttl_seconds is not None else None,
                        metadata=metadata if isinstance(metadata, dict) else None,
                        jaccard_threshold=jaccard_threshold,
                        now_ns=int(now_ns) if now_ns is not None else None,
                    )
                except PoisonRejectionError as exc:
                    return web.json_response(
                        {
                            "status": "rejected",
                            "action": action,
                            "cloud_egress_allowed": False,
                            "violation_receipt": exc.receipt.model_dump(mode="json"),
                        },
                        status=422,
                    )
                except ValueError as exc:
                    return web.json_response({"error": str(exc)}, status=400)

                verified_text = format_verified_facts([fact])
                untrusted_data_block = format_untrusted_facts([fact])
                cloud_egress_allowed = check_facts_air_gap([fact], workspace_root=ws_root_str)
                return web.json_response(
                    {
                        "status": "ok",
                        "action": action,
                        "fact": fact.model_dump(mode="json"),
                        "verified_text": verified_text,
                        "untrusted_data_block": untrusted_data_block,
                        "cloud_egress_allowed": cloud_egress_allowed,
                    },
                    status=200,
                )

            if action == "retract":
                subject_key = str(body.get("subject_key") or "")
                predicate = body.get("predicate")
                fact_id = body.get("fact_id")
                now_ns = body.get("now_ns")
                retracted_count = await asyncio.to_thread(
                    self._state_graph.retract_fact,
                    ws_hash,
                    subject_key=subject_key,
                    predicate=str(predicate) if predicate is not None else None,
                    fact_id=str(fact_id) if fact_id is not None else None,
                    now_ns=int(now_ns) if now_ns is not None else None,
                )
                return web.json_response(
                    {
                        "status": "ok",
                        "action": action,
                        "retracted_count": retracted_count,
                        "verified_text": "",
                        "untrusted_data_block": "",
                        "cloud_egress_allowed": True,
                    },
                    status=200,
                )

            return web.json_response({"error": f"Unsupported facts action: {action!r}"}, status=400)
        finally:
            self._inflight_requests = max(0, self._inflight_requests - 1)
            self._last_activity_monotonic = time.monotonic()

    async def _http_index_maintain(self, request: web.Request) -> web.Response:
        body, err_resp = await self._read_auth_json_body(request)
        if err_resp is not None or body is None:
            return err_resp  # type: ignore[return-value]

        action = str(body.get("action") or "status").strip().lower()
        workspace_root = body.get("workspace_root")

        if not self._fts_initialized or getattr(self._fts_store, "_conn", None) is None:
            self._fts_store.initialize()
            self._fts_initialized = True

        self._inflight_requests += 1
        self._last_activity_monotonic = time.monotonic()
        try:
            if workspace_root is not None and str(workspace_root).strip():
                _, ws_hash = _workspace_hash_for_path(str(workspace_root))
                if body.get("pinned") is not None:
                    await asyncio.to_thread(
                        self._fts_store.set_workspace_pinned, ws_hash, bool(body["pinned"])
                    )
                if body.get("trigram_mode") is not None:
                    await asyncio.to_thread(
                        self._fts_store.set_workspace_trigram_mode, ws_hash, str(body["trigram_mode"])
                    )

            if action == "status":
                report = await asyncio.to_thread(self._fts_store.get_storage_stats)
                return web.json_response(
                    {
                        "status": "ok",
                        "action": action,
                        "report": report.model_dump(mode="json"),
                    },
                    status=200,
                )

            if action == "compact":
                evict_ttl = bool(body.get("evict_ttl", True))
                trigram_mode = body.get("trigram_mode")
                report = await asyncio.to_thread(
                    self._fts_store.compact,
                    evict_ttl=evict_ttl,
                    trigram_mode=str(trigram_mode) if trigram_mode is not None else None,
                )
                return web.json_response(
                    {
                        "status": "ok",
                        "action": action,
                        "report": report.model_dump(mode="json"),
                    },
                    status=200,
                )

            if action == "evict":
                ttl_days_override = body.get("ttl_days_override")
                evicted = await asyncio.to_thread(
                    self._fts_store.evict_expired,
                    ttl_days_override=int(ttl_days_override) if ttl_days_override is not None else None,
                )
                report = await asyncio.to_thread(self._fts_store.get_storage_stats)
                return web.json_response(
                    {
                        "status": "ok",
                        "action": action,
                        "evicted": evicted,
                        "report": report.model_dump(mode="json"),
                    },
                    status=200,
                )

            return web.json_response({"error": f"Unsupported maintain action: {action!r}"}, status=400)
        finally:
            self._inflight_requests = max(0, self._inflight_requests - 1)
            self._last_activity_monotonic = time.monotonic()

    async def _hygiene_monitor_loop(self) -> None:
        if self._hygiene_interval_seconds <= 0:
            return
        while self._running:
            try:
                await asyncio.sleep(self._hygiene_interval_seconds)
            except asyncio.CancelledError:
                break
            if not self._running:
                break
            try:
                await asyncio.to_thread(self._run_hygiene_cycle)
            except asyncio.CancelledError:
                break
            except Exception:  # noqa: BLE001, S110
                pass

    def _run_hygiene_cycle(self) -> None:
        if not self._fts_initialized or getattr(self._fts_store, "_conn", None) is None:
            return
        with contextlib.suppress(Exception):
            self._fts_store.compact(evict_ttl=True, vacuum_pages=100)

    async def _idle_monitor_loop(self) -> None:
        if self._idle_timeout_seconds <= 0:
            return
        interval = max(0.01, min(5.0, self._idle_timeout_seconds / 4.0))
        while self._running:
            await asyncio.sleep(interval)
            if not self._running or self._idle_timeout_seconds <= 0:
                break
            if self._inflight_requests > 0:
                continue
            idle_for = time.monotonic() - self._last_activity_monotonic
            if idle_for >= self._idle_timeout_seconds:
                await self.stop()
                break

    async def start(self) -> None:
        """Bind localhost server, generate Bearer token, and persist daemon metadata."""
        async with self._get_lifecycle_lock():
            if self._running:
                return

            self._fts_store.initialize()
            self._fts_initialized = True
            await self.tier2_queue.start()
            self._auth_token = secrets.token_urlsafe(32)
            self._wrote_token = False
            self._wrote_state = False

            if getattr(self._hook_mux, "_closed", False):
                self._hook_mux = HookMultiplexer()

            app = web.Application()
            app.router.add_post("/v1/evaluate", self._http_evaluate)
            app.router.add_post("/v1/hook-mux", self._http_hook_mux)
            app.router.add_get("/v1/health", self._http_health)
            app.router.add_get("/v1/stats", self._http_stats)
            app.router.add_post("/v1/shutdown", self._http_shutdown)
            app.router.add_get("/v1/pvq/verify-status", self._http_pvq_verify_status)
            app.router.add_post("/v1/pvq/enqueue", self._http_pvq_enqueue)
            app.router.add_post("/v1/pvq/solve", self._http_pvq_solve)
            app.router.add_post("/v1/pvq/check-invariants", self._http_pvq_check_invariants)
            app.router.add_post("/v1/pvq/triage-trace", self._http_pvq_triage_trace)
            app.router.add_post("/v1/index/slice", self._http_index_slice)
            app.router.add_post("/v1/index/facts", self._http_index_facts)
            app.router.add_post("/v1/index/maintain", self._http_index_maintain)

            runner = web.AppRunner(app, access_log=None)
            await runner.setup()
            try:
                site = web.TCPSite(runner, self.config.host, self.config.port)
                await site.start()
            except Exception:
                await runner.cleanup()
                raise

            _atomic_write_text(self.token_path, self._auth_token + "\n", mode=0o600)
            self._wrote_token = True

            self._runner = runner
            self._site = site
            addresses = runner.addresses
            if addresses:
                self.bound_port = int(addresses[0][1])
            else:
                self.bound_port = self.config.port

            now_iso = datetime.now(UTC).isoformat()
            now_mono = time.monotonic()
            self._started_at_iso = now_iso
            self._started_monotonic = now_mono
            self._last_activity_monotonic = now_mono
            self._running = True
            self._get_stopped_event().clear()

            state_payload = {
                "host": self.config.host,
                "port": self.bound_port,
                "proxy_port": self.config.proxy_port,
                "pid": os.getpid(),
                "started_at": now_iso,
                "token_path": str(self.token_path),
                "active_driver": self.driver.driver_id,
                "active_cartridge": self.cartridge.name,
            }
            _atomic_write_text(
                self.state_path,
                json.dumps(state_payload, indent=2) + "\n",
                mode=0o600,
            )
            self._wrote_state = True

            if self._idle_timeout_seconds > 0:
                self._idle_task = asyncio.create_task(self._idle_monitor_loop())
            else:
                self._idle_task = None

            if self._hygiene_interval_seconds > 0:
                self._hygiene_task = asyncio.create_task(self._hygiene_monitor_loop())
            else:
                self._hygiene_task = None

    async def stop(self) -> None:
        """Flush telemetry, shut down server, and remove runtime state cleanly."""
        async with self._get_lifecycle_lock():
            current = asyncio.current_task()
            was_running = self._running or self._runner is not None
            self._running = False

            idle_task = self._idle_task
            self._idle_task = None
            if idle_task is not None and idle_task is not current and not idle_task.done():
                idle_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await idle_task

            hygiene_task = self._hygiene_task
            self._hygiene_task = None
            if (
                hygiene_task is not None
                and hygiene_task is not current
                and not hygiene_task.done()
            ):
                hygiene_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await hygiene_task

            shutdown_task = self._shutdown_task
            self._shutdown_task = None
            if (
                shutdown_task is not None
                and shutdown_task is not current
                and not shutdown_task.done()
            ):
                shutdown_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await shutdown_task

            runner = self._runner
            self._runner = None
            self._site = None
            if runner is not None:
                await runner.cleanup()

            for ctx in list(self._workspaces.values()):
                pending_task = ctx.pending_sync_task
                ctx.pending_sync_task = None
                if (
                    pending_task is not None
                    and pending_task is not current
                    and not pending_task.done()
                ):
                    pending_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await pending_task
                with contextlib.suppress(Exception):
                    ctx.healing.close()
            self._workspaces.clear()

            if self._audit_tasks:
                pending_audit = [t for t in list(self._audit_tasks) if not t.done()]
                if pending_audit:
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(
                            asyncio.gather(*pending_audit, return_exceptions=True),
                            timeout=1.0,
                        )
                self._audit_tasks.clear()

            with contextlib.suppress(Exception):
                await self.tier2_queue.stop()

            with contextlib.suppress(Exception):
                self._hook_mux.close(wait=False)

            with contextlib.suppress(Exception):
                self._state_graph.close()

            with contextlib.suppress(Exception):
                self._fts_store.close()
            self._fts_initialized = False

            if was_running:
                with contextlib.suppress(Exception):
                    await self.driver.close()

            if self._wrote_state:
                self.state_path.unlink(missing_ok=True)
                self._wrote_state = False
            if self._wrote_token and self._auth_token is not None:
                try:
                    if self.token_path.is_file():
                        on_disk = self.token_path.read_text(encoding="utf-8").strip()
                        if on_disk == self._auth_token:
                            self.token_path.unlink(missing_ok=True)
                except OSError:
                    pass
                self._wrote_token = False

            self._get_stopped_event().set()

    async def wait_until_stopped(self) -> None:
        """Await daemon shutdown (via `/v1/shutdown`, idle timeout, or `stop()`)."""
        await self._get_stopped_event().wait()

    async def handle_evaluate(self, event: GateEvent) -> GateVerdict:
        """Route a canonical GateEvent through Gates 1-4 and return GateVerdict."""
        self._inflight_requests += 1
        self._last_activity_monotonic = time.monotonic()
        t0 = time.perf_counter()

        try:
            is_turn1_intake = event.gate == GateType.INTAKE and (
                event.turn_index == 1 or event.metadata.get("compact_reset") is True
            )
            ctx = await self._get_or_create_workspace(
                event.workspace_root,
                reindex_if_intake_turn1=is_turn1_intake,
            )
            verdict = await ctx.engine.evaluate(event)
            elapsed_ms = max(0.0, (time.perf_counter() - t0) * 1000.0)
            if verdict.latency_ms <= 0.0:
                verdict = verdict.model_copy(update={"latency_ms": round(elapsed_ms, 4)})
            self._record_stats(event, verdict, elapsed_ms)
            if ctx.audit_ledger is not None:
                self._schedule_audit_append(ctx.audit_ledger, event, verdict)
            return verdict
        finally:
            self._inflight_requests = max(0, self._inflight_requests - 1)
            self._last_activity_monotonic = time.monotonic()

    def _schedule_audit_append(
        self,
        ledger: AuditLedger,
        event: GateEvent,
        verdict: GateVerdict,
    ) -> None:
        rule_ids: list[str] = []
        summary = verdict.reason or ""
        if verdict.violation_receipt is not None:
            rule_ids.append(verdict.violation_receipt.rule_id)
            summary = verdict.violation_receipt.remediation
            if verdict.violation_receipt.violated_path:
                summary = f"{summary} (violated_path={verdict.violation_receipt.violated_path})"

        async def _flush() -> None:
            with contextlib.suppress(Exception):
                await asyncio.to_thread(
                    ledger.append_event,
                    event.harness.value,
                    event.gate.value,
                    verdict.action.value,
                    rule_ids=rule_ids,
                    workspace_root=event.workspace_root,
                    session_id=event.session_id,
                    tool_name=event.tool_name,
                    summary=summary,
                )

        task = asyncio.create_task(_flush())
        self._audit_tasks.add(task)
        task.add_done_callback(self._audit_tasks.discard)

    async def health(self) -> dict[str, object]:
        """Return daemon liveness, uptime, and active driver metadata."""
        return self._health_payload()

    async def stats(self) -> dict[str, object]:
        """Return evaluation telemetry, latency percentiles, and SelfHealingEngine summary."""
        count = self._total_requests
        mean_ms = (self._latency_sum_ms / count) if count > 0 else 0.0
        samples = sorted(self._latencies_ms)
        if samples:
            p50_ms = float(statistics.median(samples))
            p95_idx = min(len(samples) - 1, max(0, int(0.95 * (len(samples) - 1))))
            p95_ms = float(samples[p95_idx])
        else:
            p50_ms = 0.0
            p95_ms = 0.0

        healing_totals: dict[str, Any] = {}
        healing_by_ws: dict[str, dict[str, Any]] = {}
        for ctx in self._workspaces.values():
            summary = ctx.healing.get_telemetry_summary()
            healing_by_ws[str(ctx.workspace_root)] = summary
            for key, val in summary.items():
                if isinstance(val, (int, float)) and not isinstance(val, bool):
                    healing_totals[key] = healing_totals.get(key, 0) + val
                elif key not in healing_totals:
                    healing_totals[key] = val

        return {
            "status": "ok" if self._running else "stopped",
            "version": DAEMON_VERSION,
            "port": self.bound_port,
            "uptime_s": round(self._uptime_s(), 3),
            "active_driver": self.driver.driver_id,
            "active_cartridge": self.cartridge.name,
            "total_requests": count,
            "request_count": count,
            "verdict_breakdown": dict(self._verdict_counts),
            "gate_breakdown": dict(self._gate_counts),
            "mean_latency_ms": round(mean_ms, 4),
            "p50_latency_ms": round(p50_ms, 4),
            "p95_latency_ms": round(p95_ms, 4),
            "workspaces_active": len(self._workspaces),
            "self_healing": {
                **healing_totals,
                "workspaces": healing_by_ws,
            },
        }


__all__ = [
    "DAEMON_VERSION",
    "DaemonConfig",
    "QuadGateDaemon",
    "build_driver_from_config",
    "load_cartridge_spec",
    "load_toml_config",
    "resolve_quadgate_home",
    "resolve_state_path",
    "resolve_token_path",
]
