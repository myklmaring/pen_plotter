"""
backends/__init__.py — Machine/slicer backend registry for pen-plotter G-code packaging.
"""

from pathlib import Path
from typing import Callable

from backends.base import BaseBackend
from common_tools import TOOLPATH_END_MARKER, TOOLPATH_START_MARKER

PackageFn = Callable[..., Path]


def get_backend(backend_name: str) -> BaseBackend:
    """Returns a BaseBackend instance for the configured machine/slicer backend."""
    name = backend_name.strip().lower()
    if name == "bambu":
        from backends.bambu import BambuBackend
        return BambuBackend()
    if name in ("orca", "orcaslicer"):
        from backends.orca import OrcaBackend
        return OrcaBackend()
    if name in ("prusa", "prusaslicer"):
        from backends.prusaslicer import PrusaSlicerBackend
        return PrusaSlicerBackend()
    if name in ("generic", "marlin", "klipper", "grbl"):
        from backends.generic import GenericBackend
        return GenericBackend()
    raise ValueError(
        f"Unknown machine backend '{backend_name}'. "
        "Supported: bambu, generic (marlin/klipper/grbl), orca (stub), prusaslicer (stub)."
    )


def get_backend_packager(backend_name: str) -> PackageFn:
    """Returns the packaging callable for the configured machine backend."""
    return get_backend(backend_name).package_job


__all__ = [
    "BaseBackend",
    "PackageFn",
    "TOOLPATH_END_MARKER",
    "TOOLPATH_START_MARKER",
    "get_backend",
    "get_backend_packager",
]
