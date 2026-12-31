"""
effects/gcode_effects.py — Post-processing library for 2D pen-plotter G-code.

Automatically infers Z-heights and feedrates from the input G-code and supports
linear or cubic Bezier spline connections for serpentine stitching and edge-point borders.

Standalone Usage:
    uv run python -m effects.gcode_effects <gcode_file> serpentine [--join-style {linear,spline}]
    uv run python -m effects.gcode_effects <gcode_file> side-borders [--join-style {linear,spline}] [--padding MM]
    uv run python -m effects.gcode_effects <gcode_file> box-border [--padding MM]
    uv run python -m effects.gcode_effects <gcode_file> serpentine-box [--join-style {linear,spline}] [--padding MM]
"""

import argparse
import math
import re
from collections import Counter
from pathlib import Path

from common_tools import (
    GCodeProfile,
    Point,
    Stroke,
    extract_toolpath_body,
    load_plotter_config,
    profile_from_motion_cfg,
)


def infer_gcode_profile(
    raw_gcode: str,
    default_profile: GCodeProfile | None = None,
) -> GCodeProfile:
    """
    Infers pen_down_z, pen_up_z, and modal feedrates (draw, travel, Z)
    from the toolpath body (ignoring backend header/footer wrappers when markers
    are present), falling back to `default_profile` for any missing values.
    """
    defaults = default_profile or GCodeProfile()
    body = extract_toolpath_body(raw_gcode)

    move_re = re.compile(r"^\s*G0?[01]\b", re.IGNORECASE)
    x_re = re.compile(r"X(-?\d+(?:\.\d+)?)", re.IGNORECASE)
    y_re = re.compile(r"Y(-?\d+(?:\.\d+)?)", re.IGNORECASE)
    z_re = re.compile(r"Z(-?\d+(?:\.\d+)?)", re.IGNORECASE)
    f_re = re.compile(r"F(\d+(?:\.\d+)?)", re.IGNORECASE)

    lines = [line for line in body.splitlines() if move_re.match(line)]

    z_values: list[float] = []
    z_after_xy: list[float] = []
    seen_xy = False
    for line in lines:
        if x_re.search(line) or y_re.search(line):
            seen_xy = True
        z_match = z_re.search(line)
        if z_match:
            z_val = float(z_match.group(1))
            z_values.append(z_val)
            if seen_xy:
                z_after_xy.append(z_val)

    if z_values:
        pen_down_z = min(z_values)
        upper_after_xy = [z for z in z_after_xy if z > pen_down_z + 1e-6]
        if upper_after_xy:
            pen_up_z = Counter(upper_after_xy).most_common(1)[0][0]
        else:
            pen_up_z = max(z_values)
        if math.isclose(pen_down_z, pen_up_z):
            gap = max(defaults.pen_up_z - defaults.pen_down_z, 3.0)
            pen_up_z = pen_down_z + gap
    else:
        pen_down_z = defaults.pen_down_z
        pen_up_z = defaults.pen_up_z

    z_threshold = (pen_down_z + pen_up_z) / 2.0

    curr_z = pen_up_z
    modal_f: float | None = None

    z_feeds: Counter[float] = Counter()
    travel_feeds: Counter[float] = Counter()
    draw_feeds: Counter[float] = Counter()

    for line in lines:
        f_match = f_re.search(line)
        if f_match:
            modal_f = float(f_match.group(1))

        has_xy = bool(x_re.search(line) or y_re.search(line))
        z_match = z_re.search(line)

        if z_match:
            curr_z = float(z_match.group(1))
            if not has_xy and modal_f is not None:
                z_feeds[modal_f] += 1

        if has_xy and modal_f is not None:
            if curr_z <= z_threshold:
                draw_feeds[modal_f] += 1
            else:
                travel_feeds[modal_f] += 1

    return GCodeProfile(
        pen_down_z=pen_down_z,
        pen_up_z=pen_up_z,
        draw_feedrate=draw_feeds.most_common(1)[0][0] if draw_feeds else defaults.draw_feedrate,
        travel_feedrate=travel_feeds.most_common(1)[0][0] if travel_feeds else defaults.travel_feedrate,
        z_feedrate=z_feeds.most_common(1)[0][0] if z_feeds else defaults.z_feedrate,
    )


def parse_strokes(raw_gcode: str, pen_down_threshold: float) -> list[Stroke]:
    """Extracts continuous pen-down strokes from G0/G1 toolpaths (marker-aware)."""
    body = extract_toolpath_body(raw_gcode)
    strokes: list[Stroke] = []
    current_stroke: Stroke | None = None

    curr_x: float | None = None
    curr_y: float | None = None
    curr_z: float = pen_down_threshold + 1.0

    move_re = re.compile(r"^\s*G0?[01]\b", re.IGNORECASE)
    x_re = re.compile(r"X(-?\d+(?:\.\d+)?)", re.IGNORECASE)
    y_re = re.compile(r"Y(-?\d+(?:\.\d+)?)", re.IGNORECASE)
    z_re = re.compile(r"Z(-?\d+(?:\.\d+)?)", re.IGNORECASE)

    for line in body.splitlines():
        if not move_re.match(line):
            continue

        x_match = x_re.search(line)
        y_match = y_re.search(line)
        z_match = z_re.search(line)

        if z_match:
            new_z = float(z_match.group(1))
            was_down = curr_z <= pen_down_threshold
            is_down = new_z <= pen_down_threshold
            curr_z = new_z

            if not was_down and is_down:
                current_stroke = Stroke()
                if curr_x is not None and curr_y is not None:
                    current_stroke.points.append((curr_x, curr_y))
                strokes.append(current_stroke)
            elif was_down and not is_down:
                current_stroke = None

        if x_match or y_match:
            if x_match:
                curr_x = float(x_match.group(1))
            if y_match:
                curr_y = float(y_match.group(1))

            if curr_x is not None and curr_y is not None and curr_z <= pen_down_threshold:
                if current_stroke is None:
                    current_stroke = Stroke()
                    strokes.append(current_stroke)
                if not current_stroke.points or current_stroke.points[-1] != (curr_x, curr_y):
                    current_stroke.points.append((curr_x, curr_y))

    return [s for s in strokes if len(s.points) >= 2]


def strokes_to_gcode(strokes: list[Stroke], profile: GCodeProfile) -> str:
    """Serializes Stroke objects back into G-code using inferred speeds and heights."""
    lines: list[str] = [
        "G90 ; absolute positioning",
        "G21 ; millimeters",
    ]
    if not strokes:
        lines.append(f"G1 Z{profile.pen_up_z:.2f} F{profile.z_feedrate:g}")
        return "\n".join(lines)

    for stroke in strokes:
        if len(stroke.points) < 2:
            continue

        start_x, start_y = stroke.points[0]
        lines.append(f"G1 Z{profile.pen_up_z:.2f} F{profile.z_feedrate:g}")
        lines.append(f"G1 X{start_x:.4f} Y{start_y:.4f} F{profile.travel_feedrate:g}")
        lines.append(f"G1 Z{profile.pen_down_z:.2f} F{profile.z_feedrate:g}")

        first_draw = True
        for px, py in stroke.points[1:]:
            if first_draw:
                lines.append(f"G1 X{px:.4f} Y{py:.4f} F{profile.draw_feedrate:g}")
                first_draw = False
            else:
                lines.append(f"G1 X{px:.4f} Y{py:.4f}")

    lines.append(f"G1 Z{profile.pen_up_z:.2f} F{profile.z_feedrate:g}")
    return "\n".join(lines)


def _sample_cubic_bezier(
        p0: Point,
        c1: Point,
        c2: Point,
        p3: Point,
        samples: int = 12,
        include_start: bool = False,
) -> list[Point]:
    """Evaluates a single cubic Bezier segment from p0 to p3 with control points c1, c2."""
    start_idx = 0 if include_start else 1
    pts: list[Point] = []
    for step in range(start_idx, samples + 1):
        t = step / samples
        mt = 1.0 - t
        bx = (mt ** 3) * p0[0] + 3 * (mt ** 2) * t * c1[0] + 3 * mt * (t ** 2) * c2[0] + (t ** 3) * p3[0]
        by = (mt ** 3) * p0[1] + 3 * (mt ** 2) * t * c1[1] + 3 * mt * (t ** 2) * c2[1] + (t ** 3) * p3[1]
        pts.append((bx, by))
    return pts


def _cubic_bezier_chain(
        points: list[Point],
        tension: float = 0.35,
        samples_per_segment: int = 12,
) -> list[Point]:
    """
    Constructs a smooth C1-continuous poly-Bezier (piecewise cubic Bezier spline)
    passing through every control point in `points`.
    """
    n = len(points)
    if n < 3:
        return list(points)

    tangents: list[Point] = []
    for i in range(n):
        if i == 0:
            tx = points[1][0] - points[0][0]
            ty = points[1][1] - points[0][1]
        elif i == n - 1:
            tx = points[-1][0] - points[-2][0]
            ty = points[-1][1] - points[-2][1]
        else:
            tx = (points[i + 1][0] - points[i - 1][0]) * 0.5
            ty = (points[i + 1][1] - points[i - 1][1]) * 0.5
        tangents.append((tx * tension, ty * tension))

    result: list[Point] = [points[0]]
    for i in range(n - 1):
        p0 = points[i]
        p3 = points[i + 1]
        c1 = (p0[0] + tangents[i][0], p0[1] + tangents[i][1])
        c2 = (p3[0] - tangents[i + 1][0], p3[1] - tangents[i + 1][1])
        result.extend(_sample_cubic_bezier(p0, c1, c2, p3, samples=samples_per_segment))

    return result


def _cubic_bezier_uturn(
        p_end: Point,
        p_prev: Point,
        p_next_start: Point,
        p_next_after: Point,
        bulge_factor: float = 0.65,
        samples: int = 12,
) -> list[Point]:
    """
    Creates a smooth tangent-matched cubic Bezier U-turn connecting the end of one row
    to the start of the next row.
    """
    row_gap = math.hypot(p_next_start[0] - p_end[0], p_next_start[1] - p_end[1])
    handle_len = max(row_gap * bulge_factor, 0.5)

    dx1, dy1 = p_end[0] - p_prev[0], p_end[1] - p_prev[1]
    len1 = max(math.hypot(dx1, dy1), 1e-6)
    c1 = (p_end[0] + (dx1 / len1) * handle_len, p_end[1] + (dy1 / len1) * handle_len)

    dx2, dy2 = p_next_start[0] - p_next_after[0], p_next_start[1] - p_next_after[1]
    len2 = max(math.hypot(dx2, dy2), 1e-6)
    c2 = (p_next_start[0] + (dx2 / len2) * handle_len, p_next_start[1] + (dy2 / len2) * handle_len)

    return _sample_cubic_bezier(p_end, c1, c2, p_next_start, samples=samples)[:-1]


def _merge_and_sort_rows(strokes: list[Stroke], y_tol: float = 0.5) -> list[Stroke]:
    """
    Groups fragmented segments belonging to the same horizontal scanline (within `y_tol`),
    sorts fragments left-to-right into a single row, and orders rows top-to-bottom.
    """
    if not strokes:
        return []

    by_y = sorted(
        strokes,
        key=lambda s: sum(pt[1] for pt in s.points) / len(s.points),
        reverse=True,
    )

    rows: list[list[Stroke]] = []
    row_ys: list[float] = []

    for s in by_y:
        avg_y = sum(pt[1] for pt in s.points) / len(s.points)
        if rows and abs(avg_y - row_ys[-1]) <= y_tol:
            rows[-1].append(s)
        else:
            rows.append([s])
            row_ys.append(avg_y)

    merged_rows: list[Stroke] = []
    for row_group in rows:
        normalized = [
            list(reversed(s.points)) if s.points[0][0] > s.points[-1][0] else list(s.points)
            for s in row_group
        ]
        normalized.sort(key=lambda pts: pts[0][0])
        combined_pts = [pt for seg in normalized for pt in seg]
        merged_rows.append(Stroke(points=combined_pts))

    return merged_rows


def stitch_serpentine(
        strokes: list[Stroke],
        join_style: str = "linear",
        max_connect_dist: float = 150.0,
        y_tol: float = 0.5,
) -> list[Stroke]:
    """
    Reverses alternating rows and stitches consecutive endpoints together
    using either 'linear' segments or smooth cubic Bezier 'spline' U-turns.
    """
    if not strokes:
        return []

    ordered = _merge_and_sort_rows(strokes, y_tol=y_tol)
    stitched: list[Stroke] = []
    active = Stroke(points=list(ordered[0].points))

    for idx in range(1, len(ordered)):
        next_pts = list(ordered[idx].points)
        if idx % 2 == 1:
            next_pts.reverse()
        end_pt = active.points[-1]
        start_pt = next_pts[0]
        dist = math.hypot(end_pt[0] - start_pt[0], end_pt[1] - start_pt[1])

        if dist <= max_connect_dist:
            if join_style == "spline" and len(active.points) >= 2 and len(next_pts) >= 2:
                uturn = _cubic_bezier_uturn(
                    p_end=end_pt,
                    p_prev=active.points[-2],
                    p_next_start=start_pt,
                    p_next_after=next_pts[1],
                )
                active.points.extend(uturn)
            active.points.extend(next_pts)
        else:
            stitched.append(active)
            active = Stroke(points=next_pts)

    stitched.append(active)
    return stitched


def add_side_borders(
        strokes: list[Stroke],
        padding_mm: float = 0.0,
        join_style: str = "linear",
        y_tol: float = 0.5,
) -> list[Stroke]:
    """
    Connects the leftmost point of every row down the left edge, and the rightmost point
    of every row down the right edge, using either 'linear' segments or a cubic Bezier 'spline'.
    """
    if not strokes:
        return []

    ordered = _merge_and_sort_rows(strokes, y_tol=y_tol)
    left_edge_pts: list[Point] = []
    right_edge_pts: list[Point] = []
    for row in ordered:
        left_pt = min(row.points, key=lambda pt: pt[0])
        right_pt = max(row.points, key=lambda pt: pt[0])
        left_edge_pts.append((left_pt[0] - padding_mm, left_pt[1]))
        right_edge_pts.append((right_pt[0] + padding_mm, right_pt[1]))

    right_edge_pts.reverse()
    if join_style == "spline":
        left_edge_pts = _cubic_bezier_chain(left_edge_pts)
        right_edge_pts = _cubic_bezier_chain(right_edge_pts)

    return [*ordered, Stroke(points=left_edge_pts), Stroke(points=right_edge_pts)]


def add_box_border(strokes: list[Stroke], padding_mm: float = 2.0) -> list[Stroke]:
    """Adds a continuous 4-sided rectangular frame around the global bounds."""
    if not strokes:
        return []

    xs = [pt[0] for s in strokes for pt in s.points]
    ys = [pt[1] for s in strokes for pt in s.points]
    x0, x1 = min(xs) - padding_mm, max(xs) + padding_mm
    y0, y1 = min(ys) - padding_mm, max(ys) + padding_mm
    frame = Stroke(points=[(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)])
    return [*strokes, frame]


def apply_effect_to_strokes(
        strokes: list[Stroke],
        profile: GCodeProfile,
        effect: str = "none",
        join_style: str = "spline",
        padding_mm: float = 0.0,
        max_connect_dist: float = 150.0,
        y_tol: float = 0.5,
) -> tuple[str, list[Stroke]]:
    """
    Applies the chosen border/stitching effect directly to in-memory Stroke objects
    and returns (processed_gcode, processed_strokes).
    """
    if not strokes or effect == "none":
        return strokes_to_gcode(strokes, profile=profile), strokes

    if effect == "serpentine":
        processed = stitch_serpentine(
            strokes, join_style=join_style, max_connect_dist=max_connect_dist, y_tol=y_tol
        )
    elif effect == "side-borders":
        processed = add_side_borders(
            strokes, padding_mm=padding_mm, join_style=join_style, y_tol=y_tol
        )
    elif effect == "box-border":
        processed = add_box_border(strokes, padding_mm=padding_mm)
    elif effect == "serpentine-box":
        processed = add_box_border(
            stitch_serpentine(
                strokes, join_style=join_style, max_connect_dist=max_connect_dist, y_tol=y_tol
            ),
            padding_mm=padding_mm,
        )
    else:
        raise ValueError(f"Unknown effect: {effect}")

    return strokes_to_gcode(processed, profile=profile), processed


def apply_border_effect(
        raw_gcode: str,
        effect: str = "none",
        join_style: str = "spline",
        padding_mm: float = 0.0,
        max_connect_dist: float = 150.0,
        y_tol: float = 0.5,
        profile: GCodeProfile | None = None,
        default_profile: GCodeProfile | None = None,
) -> tuple[str, GCodeProfile]:
    """
    Uses `profile` if supplied (otherwise infers speeds/heights from the toolpath body
    with `default_profile` fallbacks), applies the chosen border effect, and returns
    (processed_gcode, profile).
    """
    active_profile = profile or infer_gcode_profile(raw_gcode, default_profile=default_profile)
    threshold = (active_profile.pen_down_z + active_profile.pen_up_z) / 2.0
    strokes = parse_strokes(raw_gcode, pen_down_threshold=threshold)
    if not strokes or effect == "none":
        return extract_toolpath_body(raw_gcode) if profile is not None else raw_gcode, active_profile

    gcode_text, _ = apply_effect_to_strokes(
        strokes=strokes,
        profile=active_profile,
        effect=effect,
        join_style=join_style,
        padding_mm=padding_mm,
        max_connect_dist=max_connect_dist,
        y_tol=y_tol,
    )
    return gcode_text, active_profile


def format_effect_stem(stem: str, effect: str, join_style: str = "spline") -> str:
    """Builds the canonical underscored output stem for a given effect and join style."""
    if effect == "none":
        return stem
    effect_slug = effect.replace("-", "_")
    if effect in ("serpentine", "side-borders", "serpentine-box"):
        return f"{stem}_{effect_slug}_{join_style}"
    return f"{stem}_{effect_slug}"


def add_effect_subparsers(parser: argparse.ArgumentParser) -> None:
    """Attaches clean effect subcommands to any CLI parser (shared with build_archive.py)."""
    subparsers = parser.add_subparsers(dest="effect", required=False)
    subparsers.add_parser("none", help="Package raw G-code without border effects.")

    p_serp = subparsers.add_parser("serpentine", help="Stitch alternating rows into a continuous zig-zag path.")
    p_serp.add_argument("--join-style", choices=["linear", "spline"], default="spline",
                        help="Turn geometry (default: spline).")

    p_side = subparsers.add_parser("side-borders", help="Connect left and right row endpoints down both edges.")
    p_side.add_argument("--join-style", choices=["linear", "spline"], default="spline",
                        help="Edge geometry (default: spline).")
    p_side.add_argument("--padding", type=float, default=0.0, help="Outward X padding in mm (default: 0.0).")

    p_box = subparsers.add_parser("box-border", help="Draw a 4-sided rectangular frame around the artwork.")
    p_box.add_argument("--padding", type=float, default=2.0, help="Frame padding in mm (default: 2.0).")

    p_sbox = subparsers.add_parser("serpentine-box", help="Combine serpentine row stitching with a 4-sided frame.")
    p_sbox.add_argument("--join-style", choices=["linear", "spline"], default="spline",
                        help="Turn geometry (default: spline).")
    p_sbox.add_argument("--padding", type=float, default=2.0, help="Frame padding in mm (default: 2.0).")


if __name__ == "__main__":

    cli = argparse.ArgumentParser(description="Apply border/stitching effects to plotter G-code.")
    cli.add_argument("gcode_file", help="Path to input .gcode file.")
    cli.add_argument("-c", "--config", help="Path to plotter_config.yaml (optional).")
    add_effect_subparsers(cli)
    args = cli.parse_args()

    try:
        cfg = load_plotter_config(args.config)
        effects_cfg = cfg.get("effects", {})
        default_profile = profile_from_motion_cfg(cfg["motion"]) if "motion" in cfg else None
    except FileNotFoundError:
        effects_cfg = {}
        default_profile = None

    effect = args.effect or effects_cfg.get("default_effect", "none")
    join_style = getattr(args, "join_style", effects_cfg.get("default_join_style", "spline"))
    padding = getattr(args, "padding", float(effects_cfg.get("default_padding_mm", 2.0)))
    max_connect_dist = float(effects_cfg.get("max_connect_dist_mm", 150.0))
    y_tol = float(effects_cfg.get("row_y_tolerance_mm", 0.5))

    in_path = Path(args.gcode_file)
    out_stem = format_effect_stem(in_path.stem, effect, join_style)
    if effect == "none":
        out_stem = f"{in_path.stem}_none"
    out_path = in_path.with_name(f"{out_stem}.gcode")

    result, prof = apply_border_effect(
        in_path.read_text(encoding="utf-8", errors="replace"),
        effect=effect,
        join_style=join_style,
        padding_mm=padding,
        max_connect_dist=max_connect_dist,
        y_tol=y_tol,
        default_profile=default_profile,
    )
    out_path.write_text(result, encoding="utf-8")
    print(
        f"Inferred: Z=({prof.pen_down_z} / {prof.pen_up_z}), "
        f"Feed=(draw={prof.draw_feedrate:g}, travel={prof.travel_feedrate:g}, z={prof.z_feedrate:g})"
    )
    print(f"Saved -> {out_path}")
