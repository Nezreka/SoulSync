"""Optional native kernels. The Python implementation remains authoritative."""
from __future__ import annotations

import os
from difflib import SequenceMatcher


_KERNELS = ("normalize_ascii", "ratio", "ratios", "peak_pick", "stereo_peaks")


def _load():
    if os.environ.get("SOULSYNC_NATIVE", "").strip().lower() in {"0", "false", "off"}:
        return None
    try:
        import soulsync_native
    except (ImportError, OSError):
        return None
    if getattr(soulsync_native, "API_VERSION", None) != 1:
        return None
    if not all(callable(getattr(soulsync_native, name, None)) for name in _KERNELS):
        return None
    return soulsync_native


native = _load()


def key_scores(chroma, profiles, *, studio=False):
    """Return the key index and rounded confidence, or defer close decisions.

    The 0.1 wheel still works with this server. A missing new function leaves
    that operation in Python, as does a rounding boundary or a near tie.
    """
    score = getattr(native, "key_scores", None)
    if score is None or chroma.shape != (12,):
        return None
    result = score(chroma.tolist(), profiles)
    if result is None:
        return None
    index, best, second = result
    confidence = best if studio else (best - second) * 5 + max(0.0, best) * 0.5
    confidence = max(0.0, min(1.0, confidence))
    if abs(confidence * 1000 % 1 - 0.5) < 1e-5:
        return None
    return index, round(confidence, 3)


def ratio(a: str, b: str) -> float:
    """Respect difflib's ordering, including ties and its long-string heuristic."""
    if native is not None and type(a) is str and type(b) is str and max(len(a), len(b)) < 200:
        try:
            result = native.ratio(a, b)
            if result is not None:
                return result
        except UnicodeEncodeError:
            pass  # filenames containing surrogate escapes
    return SequenceMatcher(None, a, b).ratio()


def similar_names(query: str, names: list[str], start: int, threshold: float):
    """Compare a sorted artist block in bounded chunks, preserving pair order."""
    for offset in range(start, len(names), 128):
        batch = names[offset:offset + 128]
        scores = None
        if native is not None and len(query) < 200 and all(len(name) < 200 for name in batch):
            try:
                scores = native.ratios(query, batch)
            except UnicodeEncodeError:
                scores = None
        for i, name in enumerate(batch):
            score = scores[i] if scores is not None else None
            if (score if score is not None else ratio(query, name)) >= threshold:
                yield name


def linear_sum_assignment(
    num_rows: int,
    num_cols: int,
    edges: list[tuple[int, int, float]],
) -> list[tuple[int, int]] | None:
    """Delegate Kuhn-Munkres assignment to Rust when the wheel includes it."""
    solve = getattr(native, "linear_sum_assignment", None)
    if solve is None:
        return None
    return list(solve(int(num_rows), int(num_cols), edges))
