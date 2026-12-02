"""Import bridge to the ``medcostiq_ml`` package (installed, or the in-repo ``ml/`` directory)."""

from __future__ import annotations

import importlib
import sys
from types import ModuleType
from typing import Any

from .config import REPO_ROOT


def _ensure_path() -> None:
    ml_dir = str(REPO_ROOT / "ml")
    if ml_dir not in sys.path:
        sys.path.insert(0, ml_dir)


def import_ml(name: str) -> ModuleType:
    try:
        return importlib.import_module(f"medcostiq_ml.{name}")
    except ModuleNotFoundError as exc:
        if exc.name not in {"medcostiq_ml", f"medcostiq_ml.{name}"}:
            raise
        _ensure_path()
        return importlib.import_module(f"medcostiq_ml.{name}")


def try_import_ml(name: str) -> ModuleType | None:
    try:
        return import_ml(name)
    except ModuleNotFoundError:
        return None


features: Any = import_ml("features")
MODE_SPECS: dict[str, Any] = features.MODE_SPECS
MARKET_CURRENCY: dict[str, str] = features.MARKET_CURRENCY


def get_spec(mode: str) -> Any:
    return features.get_spec(mode)


def coerce_payload(spec: Any, payload: dict[str, Any], *, strict: bool = True) -> dict[str, Any]:
    out: dict[str, Any] = features.coerce_payload(spec, payload, strict=strict)
    return out


def coerce_payload_report(spec: Any, payload: dict[str, Any], *, strict: bool = True,
                          require: bool = False) -> tuple[dict[str, Any], list[str]]:
    """Validate like ``coerce_payload`` and also return the names of fields filled with their defaults."""
    clean, defaults = features.coerce_payload_report(spec, payload, strict=strict, require=require)
    return dict(clean), list(defaults)
