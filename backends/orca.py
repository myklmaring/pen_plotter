"""
backends/orca.py — Placeholder backend for OrcaSlicer (.gcode.3mf).

OrcaSlicer is a fork of Bambu Studio and shares the .gcode.3mf container format.
Subclassing BambuBackend lets OrcaSlicer reuse ZIP/MD5 packaging and override only
Orca-specific header/config tags once implemented and tested.
"""

from pathlib import Path
from typing import Any

from backends.bambu import BambuBackend


class OrcaBackend(BambuBackend):
    """Stub backend for OrcaSlicer .gcode.3mf output (not yet implemented)."""

    name = "orca"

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
            "OrcaBackend is stubbed out but not yet implemented. "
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
    return OrcaBackend().package_job(
        gcode_path=gcode_path,
        machine_cfg=machine_cfg,
        output_dir=output_dir,
        stem_with_tag=stem_with_tag,
        gcode_text=gcode_text,
        template_path=template_path,
        motion_cfg=motion_cfg,
    )
