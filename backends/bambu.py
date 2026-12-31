"""
backends/bambu.py — Bambu Lab A1 firmware wrapper and .gcode.3mf packager.
"""

import hashlib
import io
import json
import math
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from backends.base import (
    BaseBackend,
    DEFAULT_STRIPPED_GCODES,
    TOOLPATH_END_MARKER,
    TOOLPATH_START_MARKER,
)

# Backwards-compatible alias for code/tests referencing STRIPPED_GCODES directly.
STRIPPED_GCODES: tuple[str, ...] = DEFAULT_STRIPPED_GCODES

_THUMB_OBJECT_ID = 72
_THUMB_DRAW_COLOR = (137, 180, 250, 255)  # High-contrast blue RGBA on transparent plate canvas
_THUMB_PICK_COLOR = (_THUMB_OBJECT_ID, 0, 0, 255)
_MOVE_RE = re.compile(r"^\s*G0?[01]\b", re.IGNORECASE)
_X_RE = re.compile(r"X(-?\d+(?:\.\d+)?)", re.IGNORECASE)
_Y_RE = re.compile(r"Y(-?\d+(?:\.\d+)?)", re.IGNORECASE)
_Z_RE = re.compile(r"Z(-?\d+(?:\.\d+)?)", re.IGNORECASE)
_F_RE = re.compile(r"F(\d+(?:\.\d+)?)", re.IGNORECASE)


def _format_bambu_duration(seconds: float) -> str:
    """Formats seconds into Bambu HEADER_BLOCK duration format (e.g., '3m 42s')."""
    total = max(1, int(round(seconds)))
    hrs, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    if hrs > 0:
        return f"{hrs}h {mins}m {secs}s"
    return f"{mins}m {secs}s"


def _extract_preview_geometry(
    gcode_text: str,
    motion_cfg: dict[str, Any] | None = None,
) -> tuple[list[tuple[tuple[float, float], tuple[float, float]]], tuple[float, float, float, float], float]:
    """
    Extracts drawable line segments, bounding box, and estimated duration (sec) from
    raw toolpath G-code. Falls back to all XY moves if none lie below pen-down Z
    (e.g., hover-trace boundary jobs).
    """
    if motion_cfg and "pen_down_z" in motion_cfg and "pen_up_z" in motion_cfg:
        z_threshold = (float(motion_cfg["pen_down_z"]) + float(motion_cfg["pen_up_z"])) / 2.0
    else:
        z_vals = [float(m.group(1)) for l in gcode_text.splitlines() if _MOVE_RE.match(l) and (m := _Z_RE.search(l))]
        z_threshold = (min(z_vals) + max(z_vals)) / 2.0 if len(z_vals) >= 2 else 3.5

    curr_x: float | None = None
    curr_y: float | None = None
    curr_z: float = z_threshold + 1.0
    modal_f = float(motion_cfg.get("travel_feedrate", 6000.0)) if motion_cfg else 6000.0

    draw_segments: list[tuple[tuple[float, float], tuple[float, float]]] = []
    all_segments: list[tuple[tuple[float, float], tuple[float, float]]] = []
    total_minutes = 0.0

    for line in gcode_text.splitlines():
        if not _MOVE_RE.match(line):
            continue
        f_m = _F_RE.search(line)
        if f_m:
            modal_f = float(f_m.group(1))
        z_m = _Z_RE.search(line)
        if z_m:
            next_z = float(z_m.group(1))
            dz = abs(next_z - curr_z)
            if dz > 0 and modal_f > 0:
                total_minutes += dz / modal_f
            curr_z = next_z

        x_m = _X_RE.search(line)
        y_m = _Y_RE.search(line)
        if x_m or y_m:
            next_x = float(x_m.group(1)) if x_m else curr_x
            next_y = float(y_m.group(1)) if y_m else curr_y
            if curr_x is not None and curr_y is not None and next_x is not None and next_y is not None:
                dist = math.hypot(next_x - curr_x, next_y - curr_y)
                if dist > 0:
                    seg = ((curr_x, curr_y), (next_x, next_y))
                    all_segments.append(seg)
                    if curr_z <= z_threshold:
                        draw_segments.append(seg)
                    if modal_f > 0:
                        total_minutes += dist / modal_f
            curr_x, curr_y = next_x, next_y

    segments = draw_segments if draw_segments else all_segments
    if segments:
        xs = [pt[0] for seg in segments for pt in seg]
        ys = [pt[1] for seg in segments for pt in seg]
        bbox = (min(xs), min(ys), max(xs), max(ys))
    else:
        bbox = (0.0, 0.0, 0.0, 0.0)

    return segments, bbox, total_minutes * 60.0


def _render_thumbnail_png(
    segments: list[tuple[tuple[float, float], tuple[float, float]]],
    bed_w: float,
    bed_h: float,
    size: int,
    color: tuple[int, int, int, int],
) -> bytes:
    """Renders 2D toolpath segments onto a transparent RGBA PNG matching Bambu plate orientation."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    if segments and bed_w > 0 and bed_h > 0:
        draw = ImageDraw.Draw(img)
        sx = (size - 1) / bed_w
        sy = (size - 1) / bed_h
        width = max(1, int(round(size / 256.0)))
        for (x0, y0), (x1, y1) in segments:
            p0 = (x0 * sx, (bed_h - y0) * sy)
            p1 = (x1 * sx, (bed_h - y1) * sy)
            draw.line((p0, p1), fill=color, width=width)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _build_plate_json(
    bbox: tuple[float, float, float, float],
    job_name: str,
    est_sec: float,
) -> bytes:
    """Builds Metadata/plate_1.json with accurate artwork bounding box and object metadata."""
    x0, y0, x1, y1 = bbox
    area = max(0.0, (x1 - x0) * (y1 - y0))
    payload = {
        "bbox_all": [round(x0, 3), round(y0, 3), round(x1, 3), round(y1, 3)],
        "bbox_objects": [
            {
                "area": round(area, 3),
                "bbox": [round(x0, 3), round(y0, 3), round(x1, 3), round(y1, 3)],
                "id": _THUMB_OBJECT_ID,
                "layer_height": 0.2,
                "name": job_name,
            }
        ],
        "bed_type": "textured_plate",
        "filament_colors": ["#89B4FA"],
        "filament_ids": [0],
        "first_extruder": 0,
        "first_layer_time": round(est_sec, 3),
        "is_seq_print": False,
        "nozzle_diameter": 0.4,
        "version": 2,
    }
    return json.dumps(payload).encode("utf-8")


def _build_slice_info_xml(template_xml: bytes, job_name: str, est_sec: float) -> bytes:
    """Updates Metadata/slice_info.config from the template with accurate job stats and object name."""
    root = ET.fromstring(template_xml)
    plate = root.find("plate")
    if plate is not None:
        meta_updates = {
            "prediction": str(max(1, int(round(est_sec)))),
            "weight": "0.00",
            "pause_count": "1",
            "first_layer_time": f"{est_sec:.3f}",
        }
        for item in plate.findall("metadata"):
            key = item.attrib.get("key")
            if key in meta_updates:
                item.attrib["value"] = meta_updates[key]

        for obj in plate.findall("object"):
            obj.attrib["identify_id"] = str(_THUMB_OBJECT_ID)
            obj.attrib["name"] = job_name

        for fil in plate.findall("filament"):
            fil.attrib["used_m"] = "0.00"
            fil.attrib["used_g"] = "0.00"
            fil.attrib["total_load_time"] = "0.00"
            fil.attrib["total_unload_time"] = "0.00"

        for warn in list(plate.findall("warning")):
            plate.remove(warn)

        layer_lists = plate.find("layer_filament_lists")
        if layer_lists is not None:
            for lfl in layer_lists.findall("layer_filament_list"):
                lfl.attrib["layer_ranges"] = "0 0"

    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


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

    def build_header(
        self,
        machine: dict[str, Any],
        config_block: str = "",
        est_sec: float = 0.0,
        **kwargs: Any,
    ) -> str:
        offset_x = float(machine["pen_offset_x"])
        offset_y = float(machine["pen_offset_y"])
        park_x = float(machine["park_x"])
        park_y = float(machine["park_y"])
        pause_z = float(machine["pause_z_height"])
        travel_z = float(machine["safe_travel_z"])
        max_z = float(machine["max_z_height"])

        pen_park_x = park_x + offset_x
        pen_park_y = park_y + offset_y
        est_str = _format_bambu_duration(est_sec)

        return f"""\
; HEADER_BLOCK_START
; BambuStudio 02.09.01.70
; model printing time: {est_str}; total estimated time: {est_str}
; total layer number: 1
; total filament length [mm] : 0.00
; total filament volume [cm^3] : 0.00
; total filament weight [g] : 0.00
; filament_density: 1.24
; filament_diameter: 1.75
; max_z_height: {max_z:.1f}
; filament: 1
; support_material_on_wipe_tower: 0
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
        segments, bbox, est_sec = _extract_preview_geometry(gcode_text, motion_cfg=motion_cfg)
        bed_w = float(machine_cfg.get("bed_width_mm", 256.0))
        bed_h = float(machine_cfg.get("bed_depth_mm", 256.0))

        thumb_512 = _render_thumbnail_png(segments, bed_w, bed_h, 512, _THUMB_DRAW_COLOR)
        thumb_128 = _render_thumbnail_png(segments, bed_w, bed_h, 128, _THUMB_DRAW_COLOR)
        pick_512 = _render_thumbnail_png(segments, bed_w, bed_h, 512, _THUMB_PICK_COLOR)
        thumb_map = {
            "Metadata/plate_1.png": thumb_512,
            "Metadata/plate_1_small.png": thumb_128,
            "Metadata/plate_no_light_1.png": thumb_512,
            "Metadata/top_1.png": thumb_512,
            "Metadata/pick_1.png": pick_512,
        }
        plate_json_bytes = _build_plate_json(bbox, job_name=stem_with_tag, est_sec=est_sec)

        with zipfile.ZipFile(template_bytes, "r") as zin:
            template_gcode = zin.read("Metadata/plate_1.gcode").decode("utf-8", errors="replace")
            config_block = _extract_config_block(template_gcode)

            full_gcode = self.wrap_toolpath(
                gcode_text=gcode_text,
                machine=machine_cfg,
                motion=motion_cfg,
                header_kwargs={"config_block": config_block, "est_sec": est_sec},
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
                    elif item.filename == "Metadata/plate_1.json":
                        zout.writestr(item, plate_json_bytes)
                    elif item.filename == "Metadata/slice_info.config":
                        updated_slice = _build_slice_info_xml(
                            zin.read(item.filename), job_name=stem_with_tag, est_sec=est_sec
                        )
                        zout.writestr(item, updated_slice)
                    elif item.filename in thumb_map:
                        zout.writestr(item, thumb_map[item.filename])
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
