"""
generate_gcode.py — Machine-agnostic SVG-to-G-code converter with pluggable
parser, merge, and travel-sort stages.

Usage:
    uv run generate_gcode.py <input.svg>
    uv run generate_gcode.py <input.svg> --paper a4 --profile dense
    uv run generate_gcode.py <input.svg> --parser fast --merge-algo eulerian --sort-algo morton
"""

import argparse
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import vpype
import vpype_cli

from common_tools import (
    GCodeProfile,
    Point,
    Stroke,
    get_paper_layout,
    load_plotter_config,
    profile_from_motion_cfg,
)
from path_optimizers import MERGE_ALGORITHMS, SORT_ALGORITHMS, get_merge_algorithm, get_sort_algorithm
from effects.gcode_effects import strokes_to_gcode

MM_PER_PX = 25.4 / 96.0
_TOKEN_RE = re.compile(r"[MmLlHhVvZz]|[-+]?(?:\d*\.\d+|\d+)(?:[eE][-+]?\d+)?")
_NON_RENDERED_TAGS = frozenset(
    {"defs", "clippath", "mask", "symbol", "marker", "pattern", "style", "title", "desc"}
)


def fast_parse_svg_polylines(svg_path: Path) -> list[list[Point]] | None:
    """
    Fast XML parser for polyline/line-heavy SVGs. Ignores non-rendered <defs>/<clipPath>
    subtrees and falls back to vpype if curves, basic shapes, transforms, or clip paths are used.
    """
    tree = ET.parse(svg_path)
    root = tree.getroot()
    raw_paths: list[list[Point]] = []

    def walk(elem: ET.Element) -> bool:
        tag = elem.tag.rsplit("}", 1)[-1].lower()
        if tag in _NON_RENDERED_TAGS:
            return tag != "clippath"
        if elem.attrib.get("transform") or elem.attrib.get("clip-path"):
            return False
        if elem.attrib.get("display") == "none" or elem.attrib.get("visibility") == "hidden":
            return True

        if tag in ("rect", "circle", "ellipse"):
            return False
        if tag == "line":
            x1, y1 = float(elem.attrib.get("x1", 0.0)), float(elem.attrib.get("y1", 0.0))
            x2, y2 = float(elem.attrib.get("x2", 0.0)), float(elem.attrib.get("y2", 0.0))
            if (x1, y1) != (x2, y2):
                raw_paths.append([(x1, y1), (x2, y2)])
        elif tag in ("polyline", "polygon"):
            pts_str = elem.attrib.get("points", "").strip()
            nums = [float(n) for n in re.findall(r"[-+]?(?:\d*\.\d+|\d+)(?:[eE][-+]?\d+)?", pts_str)]
            pts = [(nums[i], nums[i + 1]) for i in range(0, len(nums) - 1, 2)]
            if tag == "polygon" and len(pts) >= 2 and pts[0] != pts[-1]:
                pts.append(pts[0])
            if len(pts) >= 2:
                raw_paths.append(pts)
        elif tag == "path":
            d = elem.attrib.get("d", "")
            if d:
                if re.search(r"[CcSsQqTtAa]", d):
                    return False
                tokens = _TOKEN_RE.findall(d)
                idx, cmd, cx, cy, sx, sy = 0, "", 0.0, 0.0, 0.0, 0.0
                current: list[Point] = []
                while idx < len(tokens):
                    tok = tokens[idx]
                    if tok.isalpha():
                        cmd = tok
                        idx += 1
                        if cmd in ("Z", "z"):
                            if current and current[-1] != (sx, sy):
                                current.append((sx, sy))
                            if len(current) >= 2:
                                raw_paths.append(current)
                            current, cx, cy = [], sx, sy
                        continue
                    if cmd in ("M", "m"):
                        x, y = float(tokens[idx]), float(tokens[idx + 1])
                        idx += 2
                        if cmd == "m":
                            x, y = cx + x, cy + y
                        if len(current) >= 2:
                            raw_paths.append(current)
                        cx = sx = x
                        cy = sy = y
                        current = [(cx, cy)]
                        cmd = "L" if cmd == "M" else "l"
                    elif cmd in ("L", "l"):
                        x, y = float(tokens[idx]), float(tokens[idx + 1])
                        idx += 2
                        if cmd == "l":
                            x, y = cx + x, cy + y
                        cx, cy = x, y
                        current.append((cx, cy))
                    elif cmd in ("H", "h"):
                        x = float(tokens[idx])
                        idx += 1
                        cx = cx + x if cmd == "h" else x
                        current.append((cx, cy))
                    elif cmd in ("V", "v"):
                        y = float(tokens[idx])
                        idx += 1
                        cy = cy + y if cmd == "v" else y
                        current.append((cx, cy))
                    else:
                        return False
                if len(current) >= 2:
                    raw_paths.append(current)

        for child in elem:
            if not walk(child):
                return False
        return True

    return raw_paths if walk(root) else None


def _parse_svg_vpype(
    svg_path: Path,
    quant_mm: float,
    merge_tol: float,
    simp_tol: float,
    run_vpype_merge: bool,
) -> list[list[Point]]:
    """Loads an SVG with vpype and optionally runs vpype linemerge / linesimplify."""
    doc = vpype.read_multilayer_svg(str(svg_path), quantization=vpype.convert_length(f"{quant_mm}mm"))
    lc = vpype.LineCollection()
    for layer in doc.layers.values():
        lc.extend(layer)
    if len(lc) == 0:
        return []

    temp_doc = vpype.Document()
    temp_doc.add(lc, layer_id=1)
    cmds: list[str] = []
    if run_vpype_merge and merge_tol > 0:
        cmds.append(f"linemerge --tolerance {merge_tol}mm")
    if simp_tol > 0:
        cmds.append(f"linesimplify --tolerance {simp_tol}mm")
    if cmds:
        temp_doc = vpype_cli.execute(" ".join(cmds), document=temp_doc)

    return [[(pt.real, pt.imag) for pt in line] for line in temp_doc.layers[1] if len(line) >= 2]


def _fit_and_place_polylines(
    raw_polylines: list[list[Point]],
    unit_to_mm: float,
    paper: dict[str, Any],
    svg_cfg: dict[str, Any],
    reach_bounds: tuple[float, float, float, float],
    origin_x: float,
    origin_y: float,
    paper_w: float,
    paper_h: float,
    usable_w: float,
    usable_h: float,
) -> list[Stroke]:
    """Scales, rotates (if configured), flips Y, centers, and clamps raw polylines to bed bounds."""
    reach_x0, reach_y0, reach_x1, reach_y1 = reach_bounds

    all_x = [pt[0] for poly in raw_polylines for pt in poly]
    all_y = [pt[1] for poly in raw_polylines for pt in poly]
    if not all_x:
        return []

    min_x, max_x = min(all_x), max(all_x)
    min_y, max_y = min(all_y), max(all_y)
    art_w_mm = (max_x - min_x) * unit_to_mm
    art_h_mm = (max_y - min_y) * unit_to_mm
    if art_w_mm <= 0 and art_h_mm <= 0:
        return []

    rotate_90 = False
    if paper.get("rotate_auto", False) and art_w_mm > 0 and art_h_mm > 0:
        if (art_w_mm > art_h_mm) != (usable_w > usable_h):
            rotate_90 = True
            art_w_mm, art_h_mm = art_h_mm, art_w_mm

    fit_mode = paper.get("fit_mode", "fit")
    if fit_mode == "actual":
        scale = 1.0
    else:
        scale_x = usable_w / art_w_mm if art_w_mm > 0 else 1.0
        scale_y = usable_h / art_h_mm if art_h_mm > 0 else 1.0
        scale = min(scale_x, scale_y)

    scaled_w = art_w_mm * scale
    scaled_h = art_h_mm * scale
    target_x0 = origin_x + (paper_w - scaled_w) / 2.0
    target_y0 = origin_y + (paper_h - scaled_h) / 2.0
    flip_y = bool(svg_cfg.get("flip_y", True))
    orig_w_mm = (max_x - min_x) * unit_to_mm

    strokes: list[Stroke] = []
    for poly in raw_polylines:
        if len(poly) < 2:
            continue
        pts: list[Point] = []
        for px, py in poly:
            nx = (px - min_x) * unit_to_mm
            ny = (py - min_y) * unit_to_mm
            if rotate_90:
                nx, ny = ny, orig_w_mm - nx

            sx = nx * scale
            sy = ny * scale
            gx = target_x0 + sx
            gy = target_y0 + (scaled_h - sy) if flip_y else target_y0 + sy

            gx = max(reach_x0, min(gx, reach_x1))
            gy = max(reach_y0, min(gy, reach_y1))
            pts.append((gx, gy))
        strokes.append(Stroke(points=pts))

    return strokes


def _resolve_svg_pipeline(svg_cfg: dict[str, Any], fit_mode: str) -> tuple[str, str, str]:
    """Resolves (parser, merge_algo, sort_algo) with backward compatibility for optimize_order."""
    optimize = bool(svg_cfg.get("optimize_order", False))

    parser = str(svg_cfg.get("parser", "auto")).strip().lower()
    if parser not in ("auto", "fast", "vpype"):
        raise ValueError(f"Unknown SVG parser '{parser}'. Supported: auto, fast, vpype.")

    default_merge = "eulerian" if optimize else "vpype"
    default_sort = "morton" if optimize else "none"
    merge_algo = str(svg_cfg.get("merge_algo") or default_merge).strip().lower()
    sort_algo = str(svg_cfg.get("sort_algo") or default_sort).strip().lower()

    if merge_algo != "vpype":
        get_merge_algorithm(merge_algo)
    get_sort_algorithm(sort_algo)

    # Option A: always use vpype in `actual` fit mode so physical SVG units are honored
    if fit_mode == "actual":
        parser = "vpype"

    return parser, merge_algo, sort_algo


def svg_to_strokes(svg_path: Path, cfg: dict[str, Any]) -> list[Stroke]:
    """Converts an SVG file into Stroke objects using pluggable parser/merge/sort stages."""
    paper = cfg["paper"]
    svg_cfg = cfg["svg"]

    layout = get_paper_layout(cfg)
    reach_bounds = (
        layout["reach_x0"],
        layout["reach_y0"],
        layout["reach_x1"],
        layout["reach_y1"],
    )
    paper_w = layout["paper_w"]
    paper_h = layout["paper_h"]
    origin_x = layout["origin_x"]
    origin_y = layout["origin_y"]

    margin = float(paper["margin_mm"])
    usable_w = paper_w - 2.0 * margin
    usable_h = paper_h - 2.0 * margin
    if usable_w <= 0 or usable_h <= 0:
        raise ValueError(f"Paper margin ({margin} mm) leaves no drawable area on {paper_w}x{paper_h} mm paper.")

    fit_mode = str(paper.get("fit_mode", "fit"))
    parser_name, merge_algo, sort_algo = _resolve_svg_pipeline(svg_cfg, fit_mode)

    quant_mm = float(svg_cfg.get("curve_tolerance_mm", 0.15))
    merge_tol = float(svg_cfg.get("merge_tolerance_mm", 0.05))
    simp_tol = float(svg_cfg.get("simplify_tolerance_mm", 0.05))

    # Stage 1: Parse SVG (only run fast XML when not delegating merge to vpype)
    raw_polys: list[list[Point]] | None = None
    if parser_name == "fast" or (parser_name == "auto" and merge_algo != "vpype"):
        raw_polys = fast_parse_svg_polylines(svg_path)

    if raw_polys is None:
        raw_polys = _parse_svg_vpype(
            svg_path=svg_path,
            quant_mm=quant_mm,
            merge_tol=merge_tol,
            simp_tol=simp_tol,
            run_vpype_merge=(merge_algo == "vpype"),
        )

    strokes = _fit_and_place_polylines(
        raw_polys, MM_PER_PX, paper, svg_cfg, reach_bounds,
        origin_x, origin_y, paper_w, paper_h, usable_w, usable_h,
    )

    # Stage 2: Stroke-level merge (skip if vpype linemerge already ran)
    if merge_algo != "vpype":
        strokes = get_merge_algorithm(merge_algo)(strokes, merge_tol)

    # Stage 3: Travel-order optimization
    return get_sort_algorithm(sort_algo)(strokes)


def generate_gcode_from_svg(
    svg_path: str | Path,
    output_path: str | Path | None = None,
    config_path: str | Path | None = None,
    paper_preset: str | None = None,
    profile_name: str | None = None,
    overrides: dict[str, Any] | None = None,
) -> tuple[Path, list[Stroke], GCodeProfile]:
    """Converts an SVG file to clean G-code and returns (gcode_path, strokes, profile)."""
    svg_file = Path(svg_path).resolve()
    if not svg_file.exists():
        raise FileNotFoundError(f"SVG file not found: {svg_file}")

    cfg = load_plotter_config(config_path, paper_preset=paper_preset, profile_name=profile_name)
    if overrides:
        for section, values in overrides.items():
            if section in cfg and isinstance(values, dict):
                cfg[section].update(values)

    strokes = svg_to_strokes(svg_file, cfg)
    if not strokes:
        raise ValueError(f"No drawable vector paths found in {svg_file}")

    profile = profile_from_motion_cfg(cfg["motion"])
    gcode_text = strokes_to_gcode(strokes, profile)
    out_file = Path(output_path).resolve() if output_path else svg_file.with_suffix(".gcode")
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(gcode_text, encoding="utf-8")
    return out_file, strokes, profile


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Convert an SVG file into clean pen-plotter G-code.")
    parser.add_argument("svg_file", help="Path to input .svg file.")
    parser.add_argument("-o", "--output", help="Output .gcode path (default: <svg_stem>.gcode).")
    parser.add_argument("-c", "--config", help="Path to plotter_config.yaml (optional).")
    parser.add_argument("--paper", help="Paper preset name from plotter_config.yaml (e.g., 6x6, a4, letter).")
    parser.add_argument("--profile", help="Density profile from plotter_config.yaml (e.g., sparse, dense).")
    parser.add_argument("--paper-width", type=float, help="Override paper width in mm.")
    parser.add_argument("--paper-height", type=float, help="Override paper height in mm.")
    parser.add_argument("--margin", type=float, help="Override inner paper margin in mm.")
    parser.add_argument("--parser", choices=["auto", "fast", "vpype"], help="SVG parser stage override.")
    parser.add_argument(
        "--merge-algo",
        choices=sorted((*MERGE_ALGORITHMS.keys(), "vpype")),
        help="Path merge algorithm override.",
    )
    parser.add_argument(
        "--sort-algo",
        choices=sorted(SORT_ALGORITHMS.keys()),
        help="Travel-order sort algorithm override.",
    )
    parser.add_argument("--optimize", action="store_true", help="Shorthand for Eulerian merge + Morton Z-order sort.")
    args = parser.parse_args()

    cli_overrides: dict[str, dict[str, Any]] = {"paper": {}, "svg": {}}
    if args.paper_width is not None:
        cli_overrides["paper"]["width_mm"] = args.paper_width
    if args.paper_height is not None:
        cli_overrides["paper"]["height_mm"] = args.paper_height
    if args.margin is not None:
        cli_overrides["paper"]["margin_mm"] = args.margin
    if args.parser is not None:
        cli_overrides["svg"]["parser"] = args.parser
    if args.merge_algo is not None:
        cli_overrides["svg"]["merge_algo"] = args.merge_algo
    if args.sort_algo is not None:
        cli_overrides["svg"]["sort_algo"] = args.sort_algo
    if args.optimize:
        cli_overrides["svg"]["optimize_order"] = True
        cli_overrides["svg"].setdefault("merge_algo", "eulerian")
        cli_overrides["svg"].setdefault("sort_algo", "morton")

    out, _, _ = generate_gcode_from_svg(
        svg_path=args.svg_file,
        output_path=args.output,
        config_path=args.config,
        paper_preset=args.paper,
        profile_name=args.profile,
        overrides=cli_overrides,
    )
    print(f"Generated G-code -> {out}")
