# Pen-Plotter Path Optimization: Spatial Hashing & Eulerian Trail Stitching

## 1. Overview & Motivation

Raw vector exports—especially street maps (OpenStreetMap, Mapbox), generative line art, and CAD exports—frequently store connected artwork as thousands of individual, disconnected 2-point segments.

Without path stitching, a pen plotter must perform a full **pen-up / travel / pen-down** cycle for every single segment:
* A Z-axis lift and plunge takes ~0.25–0.30 seconds per stroke.
* On a dense map with 25,000 segments, Z-axis transitions alone add **~2 hours** of overhead, even before counting XY travel moves.

To solve this in linear $O(N)$ time without altering the drawn geometry, `generate_gcode.py` (`fast_merge_strokes` and `fast_spatial_sort`) combines three classic computer science algorithms:
1. **2D Spatial Hashing** (to snap nearby endpoints into shared graph vertices in $O(N)$ time).
2. **Greedy Angle-Weighted Eulerian Trail Walking** (to keep the pen down across intersections and junctions).
3. **Morton Z-Order Curve Spatial Sorting** (to order disconnected components so pen-up jumps stay short).

---

## 2. Step-by-Step Algorithm Breakdown

### Step 1: Spatial Hashing into Graph Vertices (`get_or_create_vertex`)
Due to floating-point rounding or curve quantization, two lines meeting at an intersection may have endpoints separated by a tiny gap (e.g., `0.01 mm`). Comparing every endpoint against every other endpoint takes $O(N^2)$ time, which stalls on large maps.

Instead, we divide the 2D workspace into uniform grid cells of width `tol_mm` (default `0.05 mm`):
1. Each point $(x, y)$ maps to an integer grid coordinate $(\lfloor x / \text{tol} \rfloor, \lfloor y / \text{tol} \rfloor)$.
2. To prevent boundary misses (where two points are `0.01 mm` apart but sit on opposite sides of a grid line), the lookup checks the **3×3 neighborhood** of adjacent cells around $(cx, cy)$.
3. If an existing vertex lies within Euclidean distance $\le \text{tol\_mm}$, the endpoint snaps to that existing vertex ID; otherwise, a new vertex ID is created.

This converts the raw list of 2D polylines into an **undirected multigraph** $G = (V, E)$, where vertices $V$ are intersections/endpoints and edges $E$ are the drawable strokes.

---

### Step 2: Angle-Weighted Trail Walking (`_extend_from`)
Once the drawing is represented as an adjacency list `adj[v]`, we trace continuous pen-down paths through the graph:

* When the pen enters intersection `curr_v` moving along unit vector $\vec{d}_{\text{in}}$, it inspects all unvisited edges attached to `curr_v`.
* For each candidate outgoing edge, it computes the unit tangent vector $\vec{d}_{\text{out}}$ leaving `curr_v` and evaluates the **dot product**:
  $$\text{score} = \vec{d}_{\text{in}} \cdot \vec{d}_{\text{out}} = \cos(\theta)$$
  * $+1.0$: Straight ahead ($0^\circ$ turn — ideal continuation along a road or curve)
  * $0.0$: Perpendicular turn ($90^\circ$ cross-street)
  * $-1.0$: Hairpin reversal ($180^\circ$ turn)
* The walker selects the unvisited edge with the highest dot-product score, marks it `visited = True`, appends its coordinates (reversing the point list if traversed from end-to-start), and advances to the next vertex until reaching a dead end with no unvisited edges.

---

### Step 3: Odd-Degree Vertex Prioritization & Bidirectional Extension
By **Euler's Theorem**, a continuous trail in a graph starts and ends at vertices with an **odd degree** (an odd number of connected edges, such as a dead end with degree 1 or a T-junction with degree 3):
* **Odd-Degree Sorting (`start_order`):** Starting walks at odd-degree vertices prevents the algorithm from starting in the middle of a continuous avenue and artificially splitting it into two strokes.
* **Bidirectional Extension:** After extending forward from the initial edge's end vertex $v$ until hitting a dead end, the algorithm also extends backward from the start vertex $u$ in case the seed edge began mid-trail—stitching both halves into one continuous `Stroke`.

---

### Step 4: Morton Z-Order Spatial Sorting (`fast_spatial_sort`)
After all connected components are merged into maximal trails, some disconnected islands still require pen-up travel moves:
* Each trail's midpoint is mapped to a **32-bit Morton code (Z-order curve)** by interleaving the binary bits of its normalized $X$ and $Y$ coordinates.
* Sorting trails by their Morton code orders them along a space-filling fractal curve in $O(N \log N)$ time, keeping consecutive pen-up jumps spatially localized without expensive all-pairs distance matrices.

---

## 3. Complexity Summary

| Stage | Naive Approach | Optimized Approach | Time Complexity |
| :--- | :--- | :--- | :--- |
| **Endpoint Matching** | All-pairs distance check | 3×3 Spatial Hash Grid | $O(N)$ |
| **Intersection Stitching** | Single-tail linear scan | Bidirectional Eulerian Trail Walk | $O(N)$ |
| **Travel Ordering** | Greedy nearest-neighbor ($N \times N$) | Morton Z-Order Curve + Endpoint Flip | $O(N \log N)$ |

---

## 4. Further Reading & References

### Graph Theory & Eulerian Trails
* **Eulerian Path (Wikipedia):** Overview of Euler's theorem, vertex degree parity, and Hierholzer's algorithm for linear-time trail construction.  
  `https://wikipedia.org`
* **Hierholzer's Algorithm for Finding an Eulerian Path (CP-Algorithms):** Detailed walkthrough and $O(E)$ implementation notes for undirected graphs.  
  `https://cp-algorithms.com`

### Spatial Hashing & Space-Filling Curves
* **Spatial Hashing (Matthias Teschner et al., "Optimized Spatial Hashing for Collision Detection of Deformable Objects"):** Foundational paper on grid-cell hashing for $O(N)$ spatial proximity queries.  
  `https://github.io`
* **Z-Order Curve / Morton Codes (Wikipedia):** Explanation of bit-interleaving 2D coordinates to preserve spatial locality in 1D sorting.  
  `https://wikipedia.org`

### Pen Plotter Toolpath Optimization Tools
* **vpype Documentation (`linemerge` & `linesort`):** Reference for standard open-source vector plotter optimization pipelines.  
  `https://readthedocs.io`
* **Optimizing Pen Plotter Toolpaths (Matt DesLauriers / Plotter Community Notes):** Practical overview of how graph merging and path sorting reduce pen lifts and plot duration.  
  `https://drawingbots.net`
