"""
art_boundary_gcode.py — Generates a standalone boundary-tracing G-code package that hovers
over the four corners of a configured paper/artwork area so you can align and tape your
sheet to the build plate before plotting.

Usage:
    uv run art_boundary_gcode.py
    uv run art_boundary_gcode.py --paper a4 --loops 3 --hover-z 3.5
    uv run art_boundary_gcode.py --backend generic
"""

import argparse
from pathlib import Path

from backends import get_backend_packager
from common_tools import get_paper_layout, load_plotter_config


def build_art_boundary_package(
    paper_preset: str | None = None,
    loops: int = 3,
    hover_z: float = 3.5,
    corner_dwell_sec: int = 2,
    output_dir: str | Path | None = None,
    config_path: str | Path | None = None,
    template_path: str | Path | None = None,
    backend: str | None = None,
) -> Path:
    """Creates an art_boundary_<preset> package tracing the paper corners at hover height."""
    cfg = load_plotter_config(config_path, paper_preset=paper_preset)
    machine = cfg["machine"]
    paper = cfg["paper"]
    motion = cfg["motion"]

    layout = get_paper_layout(cfg)
    paper_w = layout["paper_w"]
    paper_h = layout["paper_h"]
    ox = layout["origin_x"]
    oy = layout["origin_y"]

    x0, y0 = ox, oy
    x1, y1 = ox + paper_w, oy + paper_h
    travel_z = float(machine["safe_travel_z"])
    z_feed = float(motion["z_feedrate"])
    trace_feed = 3000.0

    lines: list[str] = [
        "G90 ; absolute positioning",
        "G21 ; millimeters",
        f"G1 Z{travel_z:.2f} F{z_feed:g}",
        f"G1 X{x0:.2f} Y{y0:.2f} F6000",
        f"G1 Z{hover_z:.2f} F{z_feed:g}",
    ]

    corners = [
        (x0, y0, "Front-Left"),
        (x1, y0, "Front-Right"),
        (x1, y1, "Back-Right"),
        (x0, y1, "Back-Left"),
    ]

    for loop_idx in range(1, loops + 1):
        lines.append(f"; --- Boundary Trace Loop {loop_idx}/{loops} ---")
        for cx, cy, label in corners:
            lines.append(f"G1 X{cx:.2f} Y{cy:.2f} F{trace_feed:g} ; {label} corner")
            if corner_dwell_sec > 0:
                lines.append(f"G4 S{corner_dwell_sec} ; hold at corner for alignment")
        lines.append(f"G1 X{x0:.2f} Y{y0:.2f} F{trace_feed:g}")

    lines.append(f"G1 Z{travel_z:.2f} F{z_feed:g}")

    preset_name = str(paper.get("active_preset", f"{paper_w:g}x{paper_h:g}"))
    out_folder = Path(output_dir).resolve() if output_dir else Path(__file__).resolve().parent / "boundaries"
    out_folder.mkdir(parents=True, exist_ok=True)

    stem_name = f"art_boundary_{preset_name}"
    dummy_gcode = out_folder / f"{stem_name}.gcode"
    backend_name = backend or str(machine.get("backend", "bambu"))
    packager = get_backend_packager(backend_name)

    archive_path = packager(
        gcode_path=dummy_gcode,
        machine_cfg=machine,
        output_dir=out_folder,
        stem_with_tag=stem_name,
        gcode_text="\n".join(lines),
        template_path=template_path,
        motion_cfg=motion,
    )
    print(f"Generated boundary trace ({paper_w:g}x{paper_h:g} mm, {loops} loops, backend={backend_name}) -> {archive_path}")
    return archive_path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate a standalone artwork/paper boundary G-code package.")
    parser.add_argument("--paper", help="Paper preset name from plotter_config.yaml (e.g., 6x6, a4, letter).")
    parser.add_argument("--loops", type=int, default=3, help="Number of times to trace the rectangle (default: 3).")
    parser.add_argument("--hover-z", type=float, default=3.5, help="Hover Z height in mm (default: 3.5).")
    parser.add_argument("--dwell", type=int, default=2, help="Seconds to pause at each corner (default: 2).")
    parser.add_argument("-o", "--out-dir", help="Output directory (default: ./boundaries/).")
    parser.add_argument("-c", "--config", help="Path to plotter_config.yaml (optional).")
    parser.add_argument("-t", "--template", help="Path to machine archive template (optional).")
    parser.add_argument("--backend", help="Machine backend override (e.g., bambu, generic).")
    args = parser.parse_args()

    build_art_boundary_package(
        paper_preset=args.paper,
        loops=args.loops,
        hover_z=args.hover_z,
        corner_dwell_sec=args.dwell,
        output_dir=args.out_dir,
        config_path=args.config,
        template_path=args.template,
        backend=args.backend,
    )
