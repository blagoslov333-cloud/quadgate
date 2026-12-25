"""Live Swarm Capability Router & Active Model Catalog Resolver (`~/.quadgate/live_models.json`)."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from quadgate.contracts import ModelTier

DEFAULT_ACTIVE_SWARM_MODELS: tuple[str, ...] = (
    "gemini-4-hydrogen-low",
    "gemini-4-hydrogen-medium",
    "gemini-4-hydrogen-high",
    "gemini-4-hydrogen-xhigh",
    "gemini-4-neon-medium",
    "gemini-4-neon-high",
    "gemini-4-neon-xhigh",
    "gemini-4-carbon-medium",
    "gemini-4-carbon-high",
    "gemini-pro-orchestrator",
    "gemini-pro-orchestrator-neon",
    "claude-opus-5-5-high",
    "claude-opus-5-5-medium",
    "claude-sonnet-5-5-high",
    "claude-sonnet-5-5-medium",
)

DEFAULT_ROLE_BINDINGS: dict[str, str] = {
    "planner": "gemini-4-neon-high",
    "executor": "gemini-4-hydrogen-high",
    "critic": "gemini-4-carbon-high",
    "triage": "gemini-4-hydrogen-low",
}

DEFAULT_TIER_BINDINGS: dict[str, str] = {
    ModelTier.FLOOR.value: "gemini-4-hydrogen-low",
    ModelTier.MID.value: "gemini-4-hydrogen-high",
    ModelTier.FRONTIER.value: "gemini-4-neon-high",
}

ACTIVE_FRONTIER_SWARM_MODELS: frozenset[str] = frozenset(
    {
        "gemini-4-neon-high",
        "gemini-4-neon-medium",
        "gemini-4-neon-xhigh",
        "gemini-4-carbon-high",
        "gemini-4-carbon-medium",
        "gemini-4-hydrogen-xhigh",
        "claude-opus-5-5-high",
        "claude-opus-5-5-medium",
        "claude-sonnet-5-5-high",
        "claude-sonnet-5-5-medium",
        "gemini-pro-orchestrator",
        "gemini-pro-orchestrator-neon",
    }
)

LEGACY_RETIRED_TO_ROLE: dict[str, str] = {
    # Retired Floor / Flash-Low / Flash-Lite aliases -> triage (floor)
    "gemini-3.8-flash-low": "triage",
    "gemini-3.8-flash-lite": "triage",
    "gemini-3-flash-lite": "triage",
    "gemini-2.5-flash-lite": "triage",
    "gemini-2.0-flash-lite": "triage",
    "gemini-flash-lite": "triage",
    "flash_lite": "triage",
    "flash-lite": "triage",
    "floor": "triage",
    # Retired Mid / Flash-High aliases -> executor (mid)
    "gemini-3.8-flash-high": "executor",
    "gemini-3.8-flash-medium": "executor",
    "gemini-3.8-flash": "executor",
    "gemini-flash-worker-agy": "executor",
    "gemini-3-flash": "executor",
    "gemini-2.5-flash": "executor",
    "gemini-2.0-flash": "executor",
    "flash": "executor",
    "mid": "executor",
    # Retired Argon / Legacy Pro aliases -> planner (frontier)
    "gemini-4-argon-high": "planner",
    "gemini-4-argon-medium": "planner",
    "gemini-4-argon-xhigh": "planner",
    "gemini-4-argon-low": "planner",
    "gemini-pro-orchestrator-argon": "planner",
    "gemini-3.8-pro-high": "planner",
    "gemini-3.8-pro": "planner",
    "gemini-3.1-pro": "planner",
    "gemini-3-pro": "planner",
    "gemini-2.5-pro": "planner",
    "pro": "planner",
    "frontier": "planner",
}

_ROLE_ALIASES: dict[str, str] = {
    "role:planner": "planner",
    "planner": "planner",
    "role:executor": "executor",
    "executor": "executor",
    "role:critic": "critic",
    "critic": "critic",
    "role:triage": "triage",
    "triage": "triage",
}

_LEGACY_ARGON_OR_PRO_RE = re.compile(
    r"(?:^gemini-4-argon-|argon|gemini-3(?:\.\d+)?-pro|gemini-2\.\d+-pro)",
    re.IGNORECASE,
)
_LEGACY_FLASH_LOW_RE = re.compile(
    r"gemini-(?:3(?:\.\d+)?|2\.\d+)-flash-(?:low|lite)",
    re.IGNORECASE,
)
_LEGACY_FLASH_MID_RE = re.compile(
    r"gemini-(?:3(?:\.\d+)?|2\.\d+)-flash",
    re.IGNORECASE,
)


@dataclass(slots=True)
class _CatalogSnapshot:
    has_custom_file: bool
    active_models: tuple[str, ...]
    active_lower_map: dict[str, str]
    roles: dict[str, str | None]
    tiers: dict[str, str | None]
    legacy_aliases: dict[str, str]


def _default_catalog_path() -> Path:
    env_home = os.environ.get("QUADGATE_HOME", "").strip()
    base = Path(env_home).expanduser() if env_home else (Path.home() / ".quadgate")
    return base / "live_models.json"


def _infer_bindings_from_active_list(
    active: list[str],
) -> tuple[dict[str, str | None], dict[str, str | None]]:
    if not active:
        empty_roles: dict[str, str | None] = {k: None for k in DEFAULT_ROLE_BINDINGS}
        empty_tiers: dict[str, str | None] = {k: None for k in DEFAULT_TIER_BINDINGS}
        return empty_roles, empty_tiers

    floor = next((m for m in active if "low" in m.lower() or "lite" in m.lower()), active[0])
    frontier = next(
        (
            m
            for m in active
            if any(tok in m.lower() for tok in ("neon", "omega", "orchestrator", "opus", "pro"))
        ),
        active[-1],
    )
    critic = next(
        (
            m
            for m in active
            if any(tok in m.lower() for tok in ("critic", "carbon", "opus", "sonnet"))
        ),
        frontier,
    )
    mid = next(
        (
            m
            for m in active
            if m not in {floor, frontier, critic} and ("high" in m.lower() or "medium" in m.lower())
        ),
        next((m for m in active if m != floor), active[0]),
    )
    roles: dict[str, str | None] = {
        "planner": frontier,
        "executor": mid,
        "critic": critic,
        "triage": floor,
    }
    tiers: dict[str, str | None] = {
        ModelTier.FLOOR.value: floor,
        ModelTier.MID.value: mid,
        ModelTier.FRONTIER.value: frontier,
    }
    return roles, tiers


class LiveModelCatalog:
    """Mtime-cached capability role and legacy model resolver against `~/.quadgate/live_models.json`."""

    def __init__(self, *, catalog_path: Path | str | None = None) -> None:
        self._explicit_path = Path(catalog_path).expanduser() if catalog_path is not None else None
        self._cached_path_str: str = ""
        self._cached_mtime_ns: int = -2
        self._cached_snapshot: _CatalogSnapshot | None = None

    @property
    def catalog_path(self) -> Path:
        if self._explicit_path is not None:
            return self._explicit_path
        return _default_catalog_path()

    def _load_snapshot(self) -> _CatalogSnapshot:
        path = self.catalog_path
        path_str = str(path)
        try:
            mtime_ns = os.stat(path).st_mtime_ns
        except OSError:
            mtime_ns = -1

        if (
            self._cached_snapshot is not None
            and self._cached_path_str == path_str
            and self._cached_mtime_ns == mtime_ns
        ):
            return self._cached_snapshot

        snap = self._build_snapshot(path if mtime_ns >= 0 else None)
        self._cached_path_str = path_str
        self._cached_mtime_ns = mtime_ns
        self._cached_snapshot = snap
        return snap

    @staticmethod
    def _build_snapshot(path: Path | None) -> _CatalogSnapshot:
        if path is None:
            floor_m = os.environ.get("QUADGATE_SWARM_FLOOR_MODEL", DEFAULT_TIER_BINDINGS["floor"])
            mid_m = os.environ.get("QUADGATE_SWARM_MID_MODEL", DEFAULT_TIER_BINDINGS["mid"])
            front_m = os.environ.get(
                "QUADGATE_SWARM_FRONTIER_MODEL", DEFAULT_TIER_BINDINGS["frontier"]
            )
            critic_m = os.environ.get("QUADGATE_SWARM_CRITIC_MODEL", DEFAULT_ROLE_BINDINGS["critic"])
            active_list = list(
                dict.fromkeys([*DEFAULT_ACTIVE_SWARM_MODELS, floor_m, mid_m, front_m, critic_m])
            )
            return _CatalogSnapshot(
                has_custom_file=False,
                active_models=tuple(active_list),
                active_lower_map={m.lower(): m for m in active_list},
                roles={
                    "planner": front_m,
                    "executor": mid_m,
                    "critic": critic_m,
                    "triage": floor_m,
                },
                tiers={
                    ModelTier.FLOOR.value: floor_m,
                    ModelTier.MID.value: mid_m,
                    ModelTier.FRONTIER.value: front_m,
                },
                legacy_aliases={},
            )

        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return LiveModelCatalog._build_snapshot(None)

        raw_active: Any = None
        raw_roles: dict[str, Any] = {}
        raw_tiers: dict[str, Any] = {}
        raw_aliases: dict[str, Any] = {}

        if isinstance(loaded, list):
            raw_active = loaded
        elif isinstance(loaded, dict):
            if "active_models" in loaded:
                raw_active = loaded["active_models"]
            elif "models" in loaded:
                raw_active = loaded["models"]
            if isinstance(loaded.get("roles"), dict):
                raw_roles = loaded["roles"]
            if isinstance(loaded.get("tiers"), dict):
                raw_tiers = loaded["tiers"]
            if isinstance(loaded.get("legacy_aliases"), dict):
                raw_aliases = loaded["legacy_aliases"]

        if isinstance(raw_active, list):
            active_clean = [
                str(item).strip()
                for item in raw_active
                if isinstance(item, str) and str(item).strip()
            ]
        else:
            active_clean = list(DEFAULT_ACTIVE_SWARM_MODELS)

        lower_map = {m.lower(): m for m in active_clean}
        inferred_roles, inferred_tiers = _infer_bindings_from_active_list(active_clean)

        for r_key in ("planner", "executor", "critic", "triage"):
            cand = raw_roles.get(r_key) or raw_roles.get(f"role:{r_key}")
            if isinstance(cand, str) and cand.strip().lower() in lower_map:
                inferred_roles[r_key] = lower_map[cand.strip().lower()]

        for t_key in (ModelTier.FLOOR.value, ModelTier.MID.value, ModelTier.FRONTIER.value):
            cand = raw_tiers.get(t_key)
            if isinstance(cand, str) and cand.strip().lower() in lower_map:
                inferred_tiers[t_key] = lower_map[cand.strip().lower()]

        custom_aliases: dict[str, str] = {}
        for k, v in raw_aliases.items():
            if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip():
                v_low = v.strip().lower()
                if v_low in lower_map:
                    custom_aliases[k.strip().lower()] = lower_map[v_low]
                elif v_low in _ROLE_ALIASES:
                    mapped_role = _ROLE_ALIASES[v_low]
                    bound = inferred_roles.get(mapped_role)
                    if bound:
                        custom_aliases[k.strip().lower()] = bound

        return _CatalogSnapshot(
            has_custom_file=True,
            active_models=tuple(active_clean),
            active_lower_map=lower_map,
            roles=inferred_roles,
            tiers=inferred_tiers,
            legacy_aliases=custom_aliases,
        )

    @staticmethod
    def parse_virtual_role(raw_model: object) -> str | None:
        """Return canonical role name ('planner', 'executor', 'critic', 'triage') if `raw_model` is a role."""
        if not isinstance(raw_model, str):
            return None
        return _ROLE_ALIASES.get(raw_model.strip().lower())

    def resolve_model(self, raw_model: object) -> str | None:
        """Resolve a virtual role, active model, or retired legacy alias; return None if unknown/invalid."""
        if not isinstance(raw_model, str):
            return None
        cleaned = raw_model.strip()
        if not cleaned or cleaned.lower() == "inherit":
            return None

        snap = self._load_snapshot()
        low = cleaned.lower()

        # 1. Virtual capability roles (`role:planner`, `role:critic`, `role:executor`, `role:triage`)
        role = _ROLE_ALIASES.get(low)
        if role is not None:
            return snap.roles.get(role)

        # 2. Currently active model
        if low in snap.active_lower_map:
            return snap.active_lower_map[low]

        # 3. Custom live_models.json legacy_aliases
        if low in snap.legacy_aliases:
            return snap.legacy_aliases[low]

        # 4. Built-in retired legacy model ID remapping (`gemini-3.8-flash-*`, `gemini-4-argon-*`, etc.)
        mapped_role = LEGACY_RETIRED_TO_ROLE.get(low)
        if mapped_role is not None:
            return snap.roles.get(mapped_role)

        if _LEGACY_FLASH_LOW_RE.search(low):
            return snap.roles.get("triage")
        if _LEGACY_FLASH_MID_RE.search(low):
            return snap.roles.get("executor")
        if _LEGACY_ARGON_OR_PRO_RE.search(low):
            return snap.roles.get("planner")

        # 5. Unrecognized / invalid unknown model string -> return None (safe omit)
        return None

    def resolve_for_tier(self, tier: ModelTier) -> str | None:
        """Return the active Swarm model ID for `tier`, or None if catalog has no active models."""
        snap = self._load_snapshot()
        if not snap.has_custom_file:
            if tier == ModelTier.FLOOR:
                return os.environ.get("QUADGATE_SWARM_FLOOR_MODEL", "gemini-4-hydrogen-low")
            if tier == ModelTier.MID:
                return os.environ.get("QUADGATE_SWARM_MID_MODEL", "gemini-4-hydrogen-high")
            return os.environ.get("QUADGATE_SWARM_FRONTIER_MODEL", "gemini-4-neon-high")
        return snap.tiers.get(tier.value)

    def resolve_swarm_gate3(
        self,
        tier: ModelTier,
        requested_model: object = None,
    ) -> str | None:
        """Resolve Gate 3 Swarm worker model with virtual roles, retired-ID remap, and safe unknown omit."""
        snap = self._load_snapshot()
        if not snap.active_models:
            return None

        role = self.parse_virtual_role(requested_model)
        if role == "critic":
            return snap.roles.get("critic")
        if role == "planner":
            return snap.roles.get("planner")
        if role == "executor" and tier == ModelTier.FLOOR:
            return self.resolve_for_tier(ModelTier.MID)

        if isinstance(requested_model, str) and requested_model.strip():
            req_clean = requested_model.strip()
            if req_clean.lower() == "inherit":
                return self.resolve_for_tier(tier)

            resolved_req = self.resolve_model(req_clean)
            if resolved_req is None:
                # Unknown/invalid model string not in active catalog or legacy aliases -> omit safely
                return None

            if (
                tier == ModelTier.FRONTIER
                and req_clean.lower() in snap.active_lower_map
                and (
                    req_clean.lower() in {m.lower() for m in ACTIVE_FRONTIER_SWARM_MODELS}
                    or resolved_req == snap.tiers.get(ModelTier.FRONTIER.value)
                    or resolved_req == snap.roles.get("critic")
                )
            ):
                return resolved_req

        return self.resolve_for_tier(tier)


_GLOBAL_MODEL_CATALOG = LiveModelCatalog()


def get_live_model_catalog() -> LiveModelCatalog:
    """Return the shared mtime-cached LiveModelCatalog instance."""
    return _GLOBAL_MODEL_CATALOG


__all__ = [
    "ACTIVE_FRONTIER_SWARM_MODELS",
    "DEFAULT_ACTIVE_SWARM_MODELS",
    "DEFAULT_ROLE_BINDINGS",
    "DEFAULT_TIER_BINDINGS",
    "LEGACY_RETIRED_TO_ROLE",
    "LiveModelCatalog",
    "get_live_model_catalog",
]
