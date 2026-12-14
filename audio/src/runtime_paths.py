"""Paths and execution gate for the November development copy.

The source directory is determined from this file, never from the login home
or the current working directory. Persistent output and caches must stay in
this development workspace. No directory is created by importing this module.
"""

from __future__ import annotations

import os
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
WORKSPACE_ROOT = PROJECT_ROOT.parent

configured_root = os.environ.get("SAYFE_PROJECT_ROOT")
if configured_root and Path(configured_root).resolve() != PROJECT_ROOT:
    raise RuntimeError("SAYFE_PROJECT_ROOT must identify this development source")


def workspace_path(value: str | Path) -> Path:
    """Reject output/status/cache destinations outside this workspace."""
    path = Path(value).resolve()
    try:
        path.relative_to(WORKSPACE_ROOT)
    except ValueError as error:
        raise RuntimeError("Development output path must stay inside the workspace") from error
    return path


def _workspace_path(variable: str, default: str) -> Path:
    return workspace_path(os.environ.get(variable, str(WORKSPACE_ROOT / default)))


OUTPUT_ROOT = _workspace_path("SAYFE_OUTPUT_ROOT", "output")
CACHE_ROOT = _workspace_path("SAYFE_CACHE_ROOT", "cache")
PYTHON_BIN = PROJECT_ROOT / "venv_gpu" / "bin" / "python3"


def hardware_enabled() -> bool:
    """Explicit opt-in for development hardware and broadcast entry points."""
    return os.environ.get("SAYFE_DEV_ENABLE_HARDWARE") == "1"


def require_hardware_enabled() -> None:
    if not hardware_enabled():
        raise RuntimeError("Development hardware/broadcast execution is disabled")


def require_model_benchmark_enabled() -> None:
    if os.environ.get("SAYFE_DEV_ENABLE_MODEL_BENCHMARK") != "1":
        raise RuntimeError("Development model benchmark execution is disabled")
