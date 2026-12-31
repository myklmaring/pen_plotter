"""
backends/bambu.py — Bambu Lab A1 firmware wrapper and .gcode.3mf packager.
"""

import hashlib
import io
import zipfile
from pathlib import Path
from typing import Any

from backends.base import (
    BaseBackend,
    DEFAULT_STRIPPED_GCODES,
    TOOLPATH_END_MARKER,
    TOOLPATH_START_MARKER,
)

# Backwards-compatible alias for code/tests referencing STRIPPED_GCODES directly.
STRIPPED_GCODES: tuple[str, ...] = DEFAULT_STRIPPED_GCODES


def resolve_template_path(gcode_file: Path, template_name: str, template_arg: str | None) -> Path:
    if template_arg:
        return Path(template_arg)

    project_root = Path(__file__).resolve().parent.parent
    configs_template = project_root / "configs" / template_name
    if configs_template.exists():
        return configs_template

    root_template = project_root / template_name
    if root_template.exists():
        return root_template

    drawing_dir_template = gcode_file.parent / template_name
    if drawing_dir_template.exists():
        return drawing_dir_template

    return configs_template


def _extract_config_block(template_gcode: str) -> str:
    """Extracts the '; CONFIG_BLOCK_START ... ; CONFIG_BLOCK_END' section from the template."""
    start_tag = "; CONFIG_BLOCK_START"
    end_tag = "; CONFIG_BLOCK_END"
    if start_tag in template_gcode and end_tag in template_gcode:
        block = template_gcode.split(start_tag, 1)[1].split(end_tag, 1)[0]
        return f"{start_tag}{block}{end_tag}\n"
    return ""


class BambuBackend(BaseBackend):
    """Packages toolpath G-code into a Bambu Lab A1 .gcode.3mf archive."""

    name = "bambu"
    stripped_gcodes = STRIPPED_GCODES

    def build_header(self, machine: dict[str, Any], config_block: str = "", **kwargs: Any) -> str:
        offset_x = float(machine["pen_offset_x"])
        offset_y = float(machine["pen_offset_y"])
        park_x = float(machine["park_x"])
        park_y = float(machine["park_y"])
        pause_z = float(machine["pause_z_height"])
        travel_z = float(machine["safe_travel_z"])
        max_z = float(machine["max_z_height"])

        pen_park_x = park_x + offset_x
        pen_park_y = park_y + offset_y

        return f"""\
; HEADER_BLOCK_START
; BambuStudio 02.09.01.70
; total layer number: 1
; filament_diameter: 1.75
; max_z_height: {max_z:.1f}
; filament: 1
; HEADER_BLOCK_END

{config_block}; EXECUTABLE_BLOCK_START
M73 P0 R0
G90 ; use absolute coordinates
M83 ; extruder relative mode
M104 S0 ; ensure nozzle heater is off
M140 S0 ; ensure bed heater is off
M106 S0 ; turn off part cooling fan
M106 P2 S0 ; turn off auxiliary fan
M412 S0 ; disable filament runout sensor

; Ensure pen is slid UP before starting! Home X, Y, and Z with bare nozzle
G28

; Lift high so you can slide the pen down onto your gauge block
G1 Z{pause_z:.2f} F1800
G1 X{park_x:.2f} Y{park_y:.2f} F6000 ; present bed forward

; Pause to set pen height with gauge block and tape paper, then tap Resume
M400 U1

; Shift coordinate system so future G1 moves position the PEN TIP instead of the nozzle
G92 X{pen_park_x:.2f} Y{pen_park_y:.2f}

; Stay at safe travel height while moving to the start of the artwork
G1 Z{travel_z:.2f} F1800
; CHANGE_LAYER
; Z_HEIGHT: 0.2
; LAYER_HEIGHT: 0.2
; FEATURE: Outer wall
{TOOLPATH_START_MARKER}
"""

    def build_footer(self, machine: dict[str, Any], **kwargs: Any) -> str:
        offset_x = float(machine["pen_offset_x"])
        offset_y = float(machine["pen_offset_y"])
        park_y = float(machine["park_y"])
        pause_z = float(machine["pause_z_height"])

        return f"""\
{TOOLPATH_END_MARKER}
G90 ; ensure absolute positioning
G1 Z{pause_z:.2f} F1800 ; lift pen well clear of paper & jig
G1 X{10.0 + offset_x:.2f} Y{park_y + offset_y:.2f} F6000 ; park toolhead left (nozzle at X10 Y{park_y:g})
M400 ; wait for all moves to finish
M104 S0 ; turn off hotend
M140 S0 ; turn off bed
M84 ; disable stepper motors
M73 P100 R0
; EXECUTABLE_BLOCK_END
"""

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
        """Packages toolpath G-code into a Bambu Lab A1 .gcode.3mf archive."""
        gcode_file = Path(gcode_path).resolve()
        out_folder = Path(output_dir).resolve()
        archive_path = out_folder / f"{stem_with_tag}.gcode.3mf"

        template_name = str(machine_cfg["template_name"])
        template_file = resolve_template_path(
            gcode_file, template_name, str(template_path) if template_path else None
        ).resolve()
        if not template_file.exists():
            raise FileNotFoundError(f"Bambu template '{template_name}' not found at '{template_file}'.")

        if archive_path == template_file:
            raise ValueError(f"Output file '{archive_path}' would overwrite the template file.")

        template_bytes = io.BytesIO(template_file.read_bytes())
        with zipfile.ZipFile(template_bytes, "r") as zin:
            template_gcode = zin.read("Metadata/plate_1.gcode").decode("utf-8", errors="replace")
            config_block = _extract_config_block(template_gcode)

            full_gcode = self.wrap_toolpath(
                gcode_text=gcode_text,
                machine=machine_cfg,
                motion=motion_cfg,
                header_kwargs={"config_block": config_block},
            )
            gcode_bytes = full_gcode.encode("utf-8")
            md5_hash = hashlib.md5(gcode_bytes).hexdigest().encode("ascii")

            with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as zout:
                has_md5 = False
                for item in zin.infolist():
                    if item.filename == "Metadata/plate_1.gcode":
                        zout.writestr(item, gcode_bytes)
                    elif item.filename == "Metadata/plate_1.gcode.md5":
                        zout.writestr(item, md5_hash)
                        has_md5 = True
                    else:
                        zout.writestr(item, zin.read(item.filename))

                if not has_md5:
                    zout.writestr("Metadata/plate_1.gcode.md5", md5_hash)

        return archive_path


_DEFAULT_BACKEND = BambuBackend()
build_header = _DEFAULT_BACKEND.build_header
build_footer = _DEFAULT_BACKEND.build_footer
sanitize_gcode = _DEFAULT_BACKEND.sanitize_gcode
package_job = _DEFAULT_BACKEND.package_job
