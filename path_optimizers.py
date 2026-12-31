"""
path_optimizers.py — Pluggable stroke merging and travel-order optimization algorithms.

Register new algorithms in MERGE_ALGORITHMS or SORT_ALGORITHMS so they can be
selected from configs/plotter_config.yaml (`svg.merge_algo`, `svg.sort_algo`).
"""

import math
from typing import Callable

from common_tools import Point, Stroke

MergeFn = Callable[[list[Stroke], float], list[Stroke]]
SortFn = Callable[[list[Stroke]], list[Stroke]]


def fast_merge_strokes(strokes: list[Stroke], tol_mm: float = 0.05) -> list[Stroke]:
    """
    Builds a spatial proximity graph of stroke endpoints (within `tol_mm`) and walks
    continuous Eulerian trails through intersections—preferring the straightest angle
    continuation—so the pen stays down across connected roads and junctions.
    """
    if tol_mm <= 0 or len(strokes) < 2:
        return strokes

    inv_tol = 1.0 / tol_mm
    tol_sq = tol_mm * tol_mm

    cell_to_verts: dict[tuple[int, int], list[int]] = {}
    vert_coords: list[Point] = []

    def get_or_create_vertex(pt: Point) -> int:
        px, py = pt
        cx, cy = math.floor(px * inv_tol), math.floor(py * inv_tol)
        best_v: int | None = None
        best_d2 = tol_sq
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for vid in cell_to_verts.get((cx + dx, cy + dy), ()):
                    vx, vy = vert_coords[vid]
                    d2 = (vx - px) ** 2 + (vy - py) ** 2
                    if d2 <= best_d2:
                        best_d2 = d2
                        best_v = vid
        if best_v is not None:
            return best_v
        vid = len(vert_coords)
        vert_coords.append(pt)
        cell_to_verts.setdefault((cx, cy), []).append(vid)
        return vid

    edges: list[list[Point]] = [list(s.points) for s in strokes if len(s.points) >= 2]
    num_edges = len(edges)
    edge_verts: list[tuple[int, int]] = []
    adj: list[list[int]] = []

    for eid, pts in enumerate(edges):
        u = get_or_create_vertex(pts[0])
        v = get_or_create_vertex(pts[-1])
        while len(adj) <= max(u, v):
            adj.append([])
        edge_verts.append((u, v))
        adj[u].append(eid)
        if v != u:
            adj[v].append(eid)

    visited = [False] * num_edges
    merged: list[Stroke] = []

    def _dir_vec(pts: list[Point], from_start: bool) -> tuple[float, float]:
        p0, p1 = (pts[0], pts[1]) if from_start else (pts[-1], pts[-2])
        dx, dy = p1[0] - p0[0], p1[1] - p0[1]
        mag = (dx * dx + dy * dy) ** 0.5
        return (dx / mag, dy / mag) if mag > 1e-9 else (0.0, 0.0)

    def _extend_from(curr_v: int, incoming_dir: tuple[float, float], chain: list[Point]) -> None:
        while True:
            best_eid: int | None = None
            best_score = -2.0
            for eid in adj[curr_v]:
                if visited[eid]:
                    continue
                u, v = edge_verts[eid]
                from_start = (u == curr_v)
                out_dir = _dir_vec(edges[eid], from_start=from_start)
                score = incoming_dir[0] * out_dir[0] + incoming_dir[1] * out_dir[1]
                if score > best_score:
                    best_score = score
                    best_eid = eid

            if best_eid is None:
                break

            visited[best_eid] = True
            u, v = edge_verts[best_eid]
            seg = edges[best_eid]
            if u == curr_v:
                chain.extend(seg[1:])
                incoming_dir = _dir_vec(seg, from_start=False)
                incoming_dir = (-incoming_dir[0], -incoming_dir[1])
                curr_v = v
            else:
                rev = list(reversed(seg))
                chain.extend(rev[1:])
                incoming_dir = _dir_vec(rev, from_start=False)
                incoming_dir = (-incoming_dir[0], -incoming_dir[1])
                curr_v = u

    start_order = sorted(range(num_edges), key=lambda e: (len(adj[edge_verts[e][0]]) % 2 == 0))

    for eid in start_order:
        if visited[eid]:
            continue
        visited[eid] = True
        u, v = edge_verts[eid]
        chain = list(edges[eid])

        tail_dir = _dir_vec(chain, from_start=False)
        _extend_from(v, (-tail_dir[0], -tail_dir[1]), chain)

        head_chain: list[Point] = [chain[0]]
        head_dir = _dir_vec(chain, from_start=True)
        _extend_from(u, (-head_dir[0], -head_dir[1]), head_chain)
        if len(head_chain) > 1:
            chain = list(reversed(head_chain)) + chain[1:]

        merged.append(Stroke(points=chain))

    return merged


def _morton_code(x_norm: float, y_norm: float) -> int:
    """Computes a 32-bit 2D Morton Z-order spatial hash for normalized coordinates in [0, 1]."""
    ix = min(max(int(x_norm * 65535.0), 0), 65535)
    iy = min(max(int(y_norm * 65535.0), 0), 65535)

    def spread_bits(v: int) -> int:
        v = (v | (v << 8)) & 0x00FF00FF
        v = (v | (v << 4)) & 0x0F0F0F0F
        v = (v | (v << 2)) & 0x33333333
        v = (v | (v << 1)) & 0x55555555
        return v

    return spread_bits(ix) | (spread_bits(iy) << 1)


def fast_spatial_sort(strokes: list[Stroke]) -> list[Stroke]:
    """
    O(N log N) spatial sorting using a 2D Morton Z-order curve on stroke midpoints,
    followed by greedy endpoint flipping to minimize pen-up travel on dense maps.
    """
    if len(strokes) < 2:
        return strokes

    xs = [pt[0] for s in strokes for pt in s.points]
    ys = [pt[1] for s in strokes for pt in s.points]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    span_x = max(max_x - min_x, 1e-6)
    span_y = max(max_y - min_y, 1e-6)

    def stroke_key(s: Stroke) -> int:
        mid_x = 0.5 * (s.points[0][0] + s.points[-1][0])
        mid_y = 0.5 * (s.points[0][1] + s.points[-1][1])
        return _morton_code((mid_x - min_x) / span_x, (mid_y - min_y) / span_y)

    ordered = sorted(strokes, key=stroke_key)

    oriented: list[Stroke] = [ordered[0]]
    curr_x, curr_y = ordered[0].points[-1]
    for s in ordered[1:]:
        sx, sy = s.points[0]
        ex, ey = s.points[-1]
        d_start = (sx - curr_x) ** 2 + (sy - curr_y) ** 2
        d_end = (ex - curr_x) ** 2 + (ey - curr_y) ** 2
        if d_end < d_start:
            pts = list(reversed(s.points))
            oriented.append(Stroke(points=pts))
            curr_x, curr_y = pts[-1]
        else:
            oriented.append(s)
            curr_x, curr_y = ex, ey

    return oriented


MERGE_ALGORITHMS: dict[str, MergeFn] = {
    "none": lambda strokes, tol_mm: strokes,
    "eulerian": fast_merge_strokes,
}

SORT_ALGORITHMS: dict[str, SortFn] = {
    "none": lambda strokes: strokes,
    "morton": fast_spatial_sort,
}


def get_merge_algorithm(name: str) -> MergeFn:
    """Returns a stroke-level merge algorithm by name."""
    key = name.strip().lower()
    if key not in MERGE_ALGORITHMS:
        available = ", ".join(sorted((*MERGE_ALGORITHMS.keys(), "vpype")))
        raise ValueError(f"Unknown merge algorithm '{name}'. Supported: {available}.")
    return MERGE_ALGORITHMS[key]


def get_sort_algorithm(name: str) -> SortFn:
    """Returns a stroke-level travel sort algorithm by name."""
    key = name.strip().lower()
    if key not in SORT_ALGORITHMS:
        available = ", ".join(sorted(SORT_ALGORITHMS.keys()))
        raise ValueError(f"Unknown sort algorithm '{name}'. Supported: {available}.")
    return SORT_ALGORITHMS[key]
