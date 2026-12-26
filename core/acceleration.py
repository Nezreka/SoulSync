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
