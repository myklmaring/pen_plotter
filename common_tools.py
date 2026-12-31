"""
common_tools.py — Shared machine-agnostic types, markers, config loading, and
paper-layout helpers used across the pen-plotter pipeline.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent / "configs" / "plotter_config.yaml"

TOOLPATH_START_MARKER = "; === PLOTTER TOOLPATHS START ==="
TOOLPATH_END_MARKER = "; === PLOTTER TOOLPATHS END ==="

Point = tuple[float, float]


@dataclass
class Stroke:
    """Represents one continuous pen-down path."""
    points: list[Point] = field(default_factory=list)


@dataclass
class GCodeProfile:
    """Z-heights and modal feedrates for canonical plotter G-code."""
    pen_down_z: float = 2.2
    pen_up_z: float = 5.0
    draw_feedrate: float = 2400.0
    travel_feedrate: float = 9000.0
    z_feedrate: float = 3600.0


def profile_from_motion_cfg(motion_cfg: dict[str, Any]) -> GCodeProfile:
    """Constructs a GCodeProfile from the `motion` section of plotter_config.yaml."""
    return GCodeProfile(
        pen_down_z=float(motion_cfg["pen_down_z"]),
        pen_up_z=float(motion_cfg["pen_up_z"]),
        draw_feedrate=float(motion_cfg["draw_feedrate"]),
        travel_feedrate=float(motion_cfg["travel_feedrate"]),
        z_feedrate=float(motion_cfg["z_feedrate"]),
    )


def extract_toolpath_body(raw_gcode: str) -> str:
    """
    Returns the core toolpath section between TOOLPATH_START_MARKER and
    TOOLPATH_END_MARKER if present; otherwise returns raw_gcode unchanged.
    """
    if TOOLPATH_START_MARKER in raw_gcode:
        body = raw_gcode.split(TOOLPATH_START_MARKER, 1)[1]
        if TOOLPATH_END_MARKER in body:
            body = body.split(TOOLPATH_END_MARKER, 1)[0]
        return body
    return raw_gcode


def load_plotter_config(
    config_path: str | Path | None = None,
    paper_preset: str | None = None,
    profile_name: str | None = None,
) -> dict[str, Any]:
    """Loads shared plotter configuration from YAML and resolves paper & density profiles."""
    path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
    if not path.exists():
        raise FileNotFoundError(f"Configuration file not found: {path}")

    cfg: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}

    # 1. Resolve density/speed profile ("sparse" vs "dense")
    profiles = cfg.get("profiles", {})
    chosen_profile = profile_name or cfg.get("active_profile")
    if chosen_profile:
        if chosen_profile not in profiles:
            available = ", ".join(profiles.keys()) or "none"
            raise ValueError(f"Unknown profile '{chosen_profile}'. Available profiles: {available}")
        prof_data = profiles[chosen_profile]
        for section in ("motion", "svg", "effects"):
            if section in prof_data and isinstance(prof_data[section], dict):
                cfg.setdefault(section, {}).update(prof_data[section])
        cfg["active_profile"] = chosen_profile

    # 2. Resolve paper size preset
    paper = cfg.setdefault("paper", {})
    presets = paper.get("presets", {})
    chosen_preset = paper_preset or paper.get("active_preset")
    if chosen_preset:
        if chosen_preset not in presets:
            available = ", ".join(presets.keys()) or "none"
            raise ValueError(f"Unknown paper preset '{chosen_preset}'. Available presets: {available}")
        paper["width_mm"] = float(presets[chosen_preset]["width_mm"])
        paper["height_mm"] = float(presets[chosen_preset]["height_mm"])
        paper["active_preset"] = chosen_preset

    return cfg


def get_reachable_bounds(machine: dict[str, Any]) -> tuple[float, float, float, float]:
    """
    Returns (min_x, min_y, max_x, max_y) in pen-tip coordinates that the toolhead
    can physically reach without exceeding [0, bed_w] x [0, bed_h].
    """
    bed_w = float(machine["bed_width_mm"])
    bed_h = float(machine["bed_depth_mm"])
    off_x = float(machine.get("pen_offset_x", 0.0))
    off_y = float(machine.get("pen_offset_y", 0.0))

    min_x = max(0.0, off_x)
    max_x = min(bed_w, bed_w + off_x)
    min_y = max(0.0, off_y)
    max_y = min(bed_h, bed_h + off_y)
    return min_x, min_y, max_x, max_y


def get_paper_layout(cfg: dict[str, Any]) -> dict[str, float]:
    """
    Computes bed dimensions, reachable pen-tip bounds, clamped paper dimensions,
    and clamped paper origin (origin_x, origin_y) from the loaded config dict.
    """
    machine = cfg["machine"]
    paper = cfg["paper"]

    bed_w = float(machine["bed_width_mm"])
    bed_h = float(machine["bed_depth_mm"])
    reach_x0, reach_y0, reach_x1, reach_y1 = get_reachable_bounds(machine)
    reach_w = reach_x1 - reach_x0
    reach_h = reach_y1 - reach_y0

    paper_w = min(float(paper["width_mm"]), reach_w)
    paper_h = min(float(paper["height_mm"]), reach_h)

    if paper.get("anchor", "center") == "custom":
        origin_x, origin_y = map(float, paper["custom_origin_xy"])
    else:
        origin_x = reach_x0 + (reach_w - paper_w) / 2.0
        origin_y = reach_y0 + (reach_h - paper_h) / 2.0

    origin_x = max(reach_x0, min(origin_x, reach_x1 - paper_w))
    origin_y = max(reach_y0, min(origin_y, reach_y1 - paper_h))

    return {
        "bed_w": bed_w,
        "bed_h": bed_h,
        "reach_x0": reach_x0,
        "reach_y0": reach_y0,
        "reach_x1": reach_x1,
        "reach_y1": reach_y1,
        "paper_w": paper_w,
        "paper_h": paper_h,
        "origin_x": origin_x,
        "origin_y": origin_y,
    }
