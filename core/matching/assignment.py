"""Maximum-weight bipartite assignment (Kuhn-Munkres / Hungarian algorithm).

Provides an authoritative, pure-Python O(n^3) solver with optional delegation
to the Rust ``soulsync_native.linear_sum_assignment`` accelerator when present.
Used by both auto-import album matching and Soulseek album track assignment so
global 1-to-1 track-to-file pairings are optimal regardless of track order.
"""

from __future__ import annotations

import math
from typing import Sequence


def _hungarian_python(
    num_rows: int,
    num_cols: int,
    edges: Sequence[tuple[int, int, float]],
) -> list[tuple[int, int]]:
    """Pure-Python O(n^3) Kuhn-Munkres maximum-weight partial assignment.

    Only edges with strictly positive finite weight are eligible; absent edges
    have weight 0 so rows/columns may remain unmatched rather than being forced
    onto an ineligible pair.
    """
    if num_rows <= 0 or num_cols <= 0 or not edges:
        return []

    valid: dict[tuple[int, int], float] = {}
    max_w = 0.0
    for row, col, weight in edges:
        if not (0 <= row < num_rows and 0 <= col < num_cols):
            continue
        if not math.isfinite(weight) or weight <= 0.0:
            continue
        prev = valid.get((row, col))
        if prev is None or weight > prev:
            valid[(row, col)] = weight
            if weight > max_w:
                max_w = weight

    if not valid:
        return []

    n = max(num_rows, num_cols)
    cost = [[max_w] * n for _ in range(n)]
    for (row, col), weight in valid.items():
        cost[row][col] = max_w - weight

    # 1-indexed potentials u (rows), v (cols), p[j] = row assigned to col j
    u = [0.0] * (n + 1)
    v = [0.0] * (n + 1)
    p = [0] * (n + 1)
    way = [0] * (n + 1)
    inf = float("inf")

    for i in range(1, n + 1):
        p[0] = i
        j0 = 0
        minv = [inf] * (n + 1)
        used = [False] * (n + 1)
        while True:
            used[j0] = True
            i0 = p[j0]
            delta = inf
            j1 = 0
            row_cost = cost[i0 - 1]
            for j in range(1, n + 1):
                if not used[j]:
                    cur = row_cost[j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j] = cur
                        way[j] = j0
                    if minv[j] < delta:
                        delta = minv[j]
                        j1 = j
            for j in range(n + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break

    pairs: list[tuple[int, int]] = []
    for j in range(1, n + 1):
        row = p[j] - 1
        col = j - 1
        if 0 <= row < num_rows and 0 <= col < num_cols and (row, col) in valid:
            pairs.append((row, col))
    pairs.sort()
    return pairs


def max_weight_assignment(
    num_rows: int,
    num_cols: int,
    edges: Sequence[tuple[int, int, float]],
    *,
    maximize_cardinality: bool = False,
) -> list[tuple[int, int]]:
    """Return optimal 1-to-1 ``(row, col)`` pairs from eligible positive edges.

    When ``maximize_cardinality`` is True, cardinality (number of matched pairs)
    strictly takes precedence over total weight, and total weight breaks ties
    among all maximum-cardinality matchings.
    """
    if num_rows <= 0 or num_cols <= 0 or not edges:
        return []

    clean_edges: list[tuple[int, int, float]] = []
    min_w = float("inf")
    max_w = 0.0
    for row, col, weight in edges:
        if 0 <= row < num_rows and 0 <= col < num_cols and math.isfinite(weight) and weight > 0.0:
            w = float(weight)
            clean_edges.append((int(row), int(col), w))
            if w < min_w:
                min_w = w
            if w > max_w:
                max_w = w

    if not clean_edges:
        return []

    if maximize_cardinality:
        n = min(num_rows, num_cols)
        spread = max(0.0, max_w - min_w)
        bonus = (n + 1) * spread + max_w + 1.0
        solve_edges = [(r, c, w + bonus) for r, c, w in clean_edges]
    else:
        solve_edges = clean_edges

    from core import acceleration as acc

    native_pairs = acc.linear_sum_assignment(num_rows, num_cols, solve_edges)
    if native_pairs is not None:
        return native_pairs
    return _hungarian_python(num_rows, num_cols, solve_edges)
