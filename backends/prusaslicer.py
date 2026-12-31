"""
backends/prusaslicer.py — Placeholder backend for PrusaSlicer plain .gcode output.
"""

from pathlib import Path
from typing import Any

from backends.base import BaseBackend


class PrusaSlicerBackend(BaseBackend):
    """Stub backend for PrusaSlicer .gcode output (not yet implemented)."""

    name = "prusaslicer"

    def build_header(self, machine: dict[str, Any], **kwargs: Any) -> str:
        raise NotImplementedError("PrusaSlicerBackend header is not yet implemented.")

    def build_footer(self, machine: dict[str, Any], **kwargs: Any) -> str:
        raise NotImplementedError("PrusaSlicerBackend footer is not yet implemented.")

    def package_job(
        self,
        gcode_path: str | Path,
        machine_cfg: dict[str, Any],
        output_dir: str | Path,
        stem_with_tag: str,
        gcode_text: str,
        template_path: str | Path | None = None,
        motion_cfg: dict[str, Any] | None = None,
    ) -> Path:
        raise NotImplementedError(
            "PrusaSlicerBackend is stubbed out but not yet implemented. "
            "Use 'bambu' or 'generic' for now."
        )


def package_job(
    gcode_path: str | Path,
    machine_cfg: dict[str, Any],
    output_dir: str | Path,
    stem_with_tag: str,
    gcode_text: str,
    template_path: str | Path | None = None,
    motion_cfg: dict[str, Any] | None = None,
) -> Path:
    return PrusaSlicerBackend().package_job(
        gcode_path=gcode_path,
        machine_cfg=machine_cfg,
        output_dir=output_dir,
        stem_with_tag=stem_with_tag,
        gcode_text=gcode_text,
        template_path=template_path,
        motion_cfg=motion_cfg,
    )
