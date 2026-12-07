"""QuadGate kernel daemon, proxy, gate algebra, calibration, and self-healing."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from quadgate.kernel.audit_ledger import (
        AuditLedger as AuditLedger,
    )
    from quadgate.kernel.audit_ledger import (
        AuditVerificationReport as AuditVerificationReport,
    )
    from quadgate.kernel.calibration import (
        CalibrationEngine as CalibrationEngine,
    )
    from quadgate.kernel.calibration import (
        CalibrationSample as CalibrationSample,
    )
    from quadgate.kernel.daemon import (
        DaemonConfig as DaemonConfig,
    )
    from quadgate.kernel.daemon import (
        QuadGateDaemon as QuadGateDaemon,
    )
    from quadgate.kernel.gates import (
        GateEngine as GateEngine,
    )
    from quadgate.kernel.gates import (
        ThresholdConfig as ThresholdConfig,
    )
    from quadgate.kernel.gates import (
        TierModelConfig as TierModelConfig,
    )
    from quadgate.kernel.healing import (
        SelfHealingEngine as SelfHealingEngine,
    )
    from quadgate.kernel.proxy import (
        ColdSessionProxy as ColdSessionProxy,
    )

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "AuditLedger": ("quadgate.kernel.audit_ledger", "AuditLedger"),
    "AuditVerificationReport": ("quadgate.kernel.audit_ledger", "AuditVerificationReport"),
    "CalibrationEngine": ("quadgate.kernel.calibration", "CalibrationEngine"),
    "CalibrationSample": ("quadgate.kernel.calibration", "CalibrationSample"),
    "ColdSessionProxy": ("quadgate.kernel.proxy", "ColdSessionProxy"),
    "DaemonConfig": ("quadgate.kernel.daemon", "DaemonConfig"),
    "GateEngine": ("quadgate.kernel.gates", "GateEngine"),
    "QuadGateDaemon": ("quadgate.kernel.daemon", "QuadGateDaemon"),
    "SelfHealingEngine": ("quadgate.kernel.healing", "SelfHealingEngine"),
    "ThresholdConfig": ("quadgate.kernel.gates", "ThresholdConfig"),
    "TierModelConfig": ("quadgate.kernel.gates", "TierModelConfig"),
}


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod_name, attr_name = target
    mod = importlib.import_module(mod_name)
    value = getattr(mod, attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(__all__) | set(_LAZY_EXPORTS.keys()))


__all__ = [
    "AuditLedger",
    "AuditVerificationReport",
    "CalibrationEngine",
    "CalibrationSample",
    "ColdSessionProxy",
    "DaemonConfig",
    "GateEngine",
    "QuadGateDaemon",
    "SelfHealingEngine",
    "ThresholdConfig",
    "TierModelConfig",
]
