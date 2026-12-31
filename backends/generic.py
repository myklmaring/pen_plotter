"""
backends/generic.py — Standard machine-agnostic .gcode output backend (Marlin / Klipper / GRBL).
"""

from pathlib import Path
from typing import Any

from backends.base import BaseBackend, TOOLPATH_END_MARKER, TOOLPATH_START_MARKER


class GenericBackend(BaseBackend):
    """Wraps toolpath G-code with standard G90/G21 start/end headers into a plain .gcode file."""

    name = "generic"

    def build_header(self, machine: dict[str, Any], **kwargs: Any) -> str:
        pause_z = float(machine.get("pause_z_height", 15.0))
        return (
            f"G90 ; absolute positioning\n"
            f"G21 ; millimeters\n"
            f"G1 Z{pause_z:.2f} F1800\n"
            f"{TOOLPATH_START_MARKER}\n"
        )

    def build_footer(self, machine: dict[str, Any], **kwargs: Any) -> str:
        park_x = float(machine.get("park_x", 0.0))
        park_y = float(machine.get("park_y", 0.0))
        pause_z = float(machine.get("pause_z_height", 15.0))
        return (
            f"{TOOLPATH_END_MARKER}\n"
            f"G1 Z{pause_z:.2f} F1800\n"
            f"G1 X{park_x:.2f} Y{park_y:.2f} F6000\n"
            f"M84 ; disable motors\n"
        )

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
        """Wraps sanitized toolpath G-code and writes `<stem_with_tag>_ready.gcode`."""
        out_folder = Path(output_dir).resolve()
        out_file = out_folder / f"{stem_with_tag}_ready.gcode"
        wrapped = self.wrap_toolpath(gcode_text, machine_cfg, motion=motion_cfg)
        out_file.write_text(wrapped, encoding="utf-8")
        return out_file


_DEFAULT_BACKEND = GenericBackend()
package_job = _DEFAULT_BACKEND.package_job
