"""
backends/base.py — Abstract base class and shared safety/wrapping logic for all
pen-plotter firmware/slicer backends.
"""

import re
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from common_tools import TOOLPATH_END_MARKER, TOOLPATH_START_MARKER

# Commands stripped from incoming toolpath G-code before wrapping for 3D-printer/CNC hardware:
# - M104, M109: Hotend temperature commands (prevent accidental nozzle heating during pen plotting)
# - M140, M190: Heated bed temperature commands (prevent bed warming/warping paper)
# - G28:        Mid-job homing (headers home once safely; homing with a pen mounted can crash)
# - M2, M30:    Program end / rewind commands (would terminate before the footer parks the head)
# - M84:        Early stepper disable (footers disable motors only after lifting & parking safely)
# Note: G4 (dwell/pause) is intentionally allowed so corner-alignment pauses execute normally.
DEFAULT_STRIPPED_GCODES: tuple[str, ...] = (
    "M104",
    "M109",
    "M140",
    "M190",
    "G28",
    "M2",
    "M30",
    "M84",
)


class BaseBackend(ABC):
    """Shared contract and G-code safety pipeline for all machine/slicer backends."""

    name: str = "base"
    stripped_gcodes: tuple[str, ...] = DEFAULT_STRIPPED_GCODES

    def sanitize_gcode(
        self,
        raw_gcode: str,
        machine: dict[str, Any],
        motion: dict[str, Any] | None = None,
    ) -> str:
        """
        Filters unsafe 3D-printing commands out of raw toolpath G-code and enforces
        safe Z clearance before the first XY travel move so the pen never drags across
        the build plate or paper on startup.
        """
        safe_travel_z = float(machine.get("safe_travel_z", 6.0))
        safe_z_feedrate = float(motion["z_feedrate"]) if motion and "z_feedrate" in motion else 1800.0

        codes_group = "|".join(re.escape(code) for code in self.stripped_gcodes)
        strip_pattern = re.compile(rf"^\s*({codes_group})\b", re.IGNORECASE)
        has_moved_xy = False
        cleaned_lines: list[str] = []

        for line in raw_gcode.splitlines():
            if self.stripped_gcodes and strip_pattern.match(line):
                cleaned_lines.append(f"; [stripped by {self.name} backend] {line}")
                continue

            if re.match(r"^\s*G0?[01]\b", line, re.IGNORECASE):
                has_x_or_y = bool(re.search(r"[XY]-?\d", line, re.IGNORECASE))
                z_match = re.search(r"Z(-?\d+(?:\.\d+)?)", line, re.IGNORECASE)

                if z_match and not has_x_or_y and not has_moved_xy:
                    z_val = float(z_match.group(1))
                    if z_val < safe_travel_z:
                        cleaned_lines.append(
                            f"; [prevented early plunge] {line}\nG1 Z{safe_travel_z:.2f} F{safe_z_feedrate:g}"
                        )
                        continue

                if has_x_or_y:
                    has_moved_xy = True

            cleaned_lines.append(line)

        return "\n".join(cleaned_lines)

    @abstractmethod
    def build_header(self, machine: dict[str, Any], **kwargs: Any) -> str:
        """Builds backend-specific startup G-code ending with TOOLPATH_START_MARKER."""

    @abstractmethod
    def build_footer(self, machine: dict[str, Any], **kwargs: Any) -> str:
        """Builds backend-specific parking/shutdown G-code starting with TOOLPATH_END_MARKER."""

    def wrap_toolpath(
        self,
        gcode_text: str,
        machine: dict[str, Any],
        motion: dict[str, Any] | None = None,
        header_kwargs: dict[str, Any] | None = None,
        footer_kwargs: dict[str, Any] | None = None,
    ) -> str:
        """Sanitizes toolpath G-code and wraps it with header, markers, and footer."""
        header = self.build_header(machine, **(header_kwargs or {}))
        body = self.sanitize_gcode(gcode_text, machine, motion=motion)
        footer = self.build_footer(machine, **(footer_kwargs or {}))
        return f"{header}\n{body}\n{footer}\n"

    @abstractmethod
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
        """Packages toolpath G-code into the target machine/slicer artifact."""


__all__ = [
    "BaseBackend",
    "DEFAULT_STRIPPED_GCODES",
    "TOOLPATH_END_MARKER",
    "TOOLPATH_START_MARKER",
]
