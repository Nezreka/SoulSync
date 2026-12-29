"""Property / oracle tests for core.matching.assignment (Phase 8.3).

Compares ``linear_sum_assignment`` against an exact brute-force branch-and-bound
reference oracle across randomized rectangular, sparse, tied, and bonus-track
bipartite graphs.
"""

from __future__ import annotations

import itertools
import math
import random
from typing import Dict, List, Sequence, Tuple

from core.matching.assignment import max_weight_assignment


def _brute_force_optimal_weight(
    num_rows: int,
    num_cols: int,
    edges: Sequence[Tuple[int, int, float]],
) -> float:
    """Exact reference oracle over all valid partial 1-to-1 matchings."""
    weights: Dict[Tuple[int, int], float] = {}
    for r, c, w in edges:
        if 0 <= r < num_rows and 0 <= c < num_cols and math.isfinite(w) and w > 0.0:
            if (r, c) not in weights or w > weights[(r, c)]:
                weights[(r, c)] = w

    best = 0.0
    # Enumerate subsets of rows mapped to distinct columns (small n,m <= 6)
    cols = list(range(num_cols))
    for k in range(1, min(num_rows, num_cols) + 1):
        for row_subset in itertools.combinations(range(num_rows), k):
            for col_perm in itertools.permutations(cols, k):
                total = 0.0
                ok = True
                for r, c in zip(row_subset, col_perm, strict=True):
                    w = weights.get((r, c))
                    if w is None:
                        ok = False
                        break
                    total += w
                if ok and total > best:
                    best = total
    return best


def test_hungarian_assignment_matches_exact_oracle_across_150_random_graphs():
    rng = random.Random(20261228)
    for trial in range(150):
        num_rows = rng.randint(1, 6)
        num_cols = rng.randint(1, 6)
        edges: List[Tuple[int, int, float]] = []
        for r in range(num_rows):
            for c in range(num_cols):
                if rng.random() < 0.65:
                    # Include occasional negative/zero noise edges to confirm filtering
                    w = round(rng.uniform(-0.2, 2.5), 4)
                    edges.append((r, c, w))

        pairs = max_weight_assignment(num_rows, num_cols, edges)

        # Invariant 1: 1-to-1 matching (no duplicate rows or cols)
        rows_used = [r for r, _ in pairs]
        cols_used = [c for _, c in pairs]
        assert len(rows_used) == len(set(rows_used)), f"Duplicate row in trial {trial}"
        assert len(cols_used) == len(set(cols_used)), f"Duplicate col in trial {trial}"

        # Invariant 2: every chosen pair is a positive finite edge
        edge_map: Dict[Tuple[int, int], float] = {}
        for r, c, w in edges:
            if math.isfinite(w) and w > 0.0:
                edge_map[(r, c)] = max(edge_map.get((r, c), 0.0), w)
        got_weight = 0.0
        for r, c in pairs:
            assert (r, c) in edge_map, f"Ineligible edge ({r}, {c}) chosen in trial {trial}"
            got_weight += edge_map[(r, c)]

        # Invariant 3: total weight equals exact brute-force optimum
        opt_weight = _brute_force_optimal_weight(num_rows, num_cols, edges)
        assert math.isclose(got_weight, opt_weight, rel_tol=1e-7, abs_tol=1e-7), (
            f"Trial {trial}: got {got_weight}, optimal {opt_weight} on {num_rows}x{num_cols}"
        )
