"""librosa without its compiler (#2936).

librosa loads numba, and with it LLVM, the moment it's imported. it's there for
a few small loops, and the process that analyses songs held about 150 MB for
it, all day and for weeks on a new library.

``install`` puts a stand-in where librosa finds numba. the loops a song needs
are here in plain numpy, with the same answers to the last digit
(tests/test_analysis_memory_2936.py holds them next to numba's). anything else
is compiled when it's first called, by the real numba, which is loaded then and
not before: endless playback's beat tracking is the one that does.

only for a process of its own (core/analysis/isolated.py): it swaps a module.
"""

from __future__ import annotations

import functools
import sys
import threading
import types
from typing import Any, Callable, Dict, Tuple

import numpy as np

from core import acceleration

_BLOCK = 1 << 20        # values worked on at once: a whole song's spectrum takes no copy of itself


def _rows(x: np.ndarray, *others: np.ndarray):
    """the arrays a few rows at a time (their last axis whole)"""
    if x.ndim == 1:
        yield (x, *others)
        return
    lead = x.shape[:-1]
    step = max(1, _BLOCK // max(1, x.shape[-1] * int(np.prod(lead[1:], dtype=np.int64))))
    for at in range(0, lead[0], step):
        yield tuple(a[at:at + step] for a in (x, *others))


def _localmax(x: np.ndarray, y: np.ndarray) -> None:
    for a, out in _rows(x, y):
        out[..., :1] = out[..., -1:] = False
        out[..., 1:-1] = (a[..., 1:-1] > a[..., :-2]) & (a[..., 1:-1] >= a[..., 2:])


def _pi_wrapper(x: np.ndarray, y: np.ndarray) -> None:
    """where between its neighbours a peak really is: a parabola through the three"""
    for v, out in _rows(x, y):
        before, here, after = v[..., :-2], v[..., 1:-1], v[..., 2:]
        a = (after + before).astype(np.float64) - 2.0 * here.astype(np.float64)
        b = (after - before).astype(np.float64) / 2
        with np.errstate(divide="ignore", invalid="ignore"):
            shift = -b / a
        shift[np.abs(b) >= np.abs(a)] = 0       # further than one bin
        out[..., :1] = out[..., -1:] = 0
        out[..., 1:-1] = shift


def _zc_wrapper(x: np.ndarray, threshold: Any, zero_pos: Any, y: np.ndarray) -> None:
    near = x.dtype.type(threshold)
    side = np.signbit if zero_pos else np.sign
    for a, out in _rows(x, y):
        s = side(np.where((a >= -near) & (a <= near), x.dtype.type(0), a))
        out[..., :1] = False
        out[..., 1:] = s[..., 1:] != s[..., :-1]


def _mean(x: np.ndarray) -> float:
    """added up one after the other in the array's own precision, like the loop
    it stands for (numpy's own mean adds in pairs)"""
    return float(np.cumsum(x, dtype=x.dtype if x.dtype.kind == "f" else np.float64)[-1]) / x.size


def _peak_pick(x: np.ndarray, pre_max: Any, post_max: Any, pre_avg: Any, post_avg: Any,
               delta: Any, wait: Any, peaks: np.ndarray) -> None:
    if x.ndim > 1:
        for a, out in zip(x, peaks, strict=True):
            _peak_pick(a, pre_max, post_max, pre_avg, post_avg, delta, wait, out)
        return
    pre_max, post_max, pre_avg, post_avg, wait = map(int, (pre_max, post_max, pre_avg, post_avg, wait))
    delta = float(np.float32(delta))
    # Keep the Python loop for unsupported dtypes and unusually large
    # inputs. The packed copy is a short onset envelope, never raw audio.
    if (acceleration.native is not None and 32 <= x.size <= 262144
            and x.dtype in (np.float32, np.float64) and peaks.dtype == np.bool_
            and 0 <= min(pre_max, pre_avg, wait) and min(post_max, post_avg) > 0
            and max(pre_max, post_max, pre_avg, post_avg, wait) <= 1024):
        mask = acceleration.native.peak_pick(
            x.tobytes(), (pre_max, post_max, pre_avg, post_avg), delta, wait,
            x.dtype == np.float32, np.result_type(np.float32(0), 0.0) == np.float32)
        if mask is not None:
            flags = np.frombuffer(mask, dtype=np.uint8)
            np.copyto(peaks, flags == 1, where=flags != 2)
            return
    n = 0
    while n < x.shape[0]:
        here = x[n]
        peaks[n] = (here == np.max(x[max(0, n - pre_max):n + post_max]) if n else here >= np.max(x[:post_max]))
        if peaks[n]:
            peaks[n] = here >= _mean(x[max(0, n - pre_avg):n + post_avg]) + delta
        n += wait + 1 if peaks[n] else 1


def _cabs2(x: Any) -> Any:
    return np.square(np.real(x)) + np.square(np.imag(x))


def _phasor_angles(x: Any) -> Any:
    x = np.asarray(x)
    if x.dtype != np.float32:
        x = x.astype(np.float64)
    out = np.empty(x.shape, dtype=np.result_type(x.dtype, np.complex64))
    out.real, out.imag = np.cos(x), np.sin(x)
    return out[()]


PLAIN: Dict[Tuple[str, str], Callable[..., Any]] = {
    ("librosa.util.utils", "_localmax"): _localmax,
    ("librosa.util.utils", "__peak_pick"): _peak_pick,
    ("librosa.util.utils", "_cabs2"): _cabs2,
    ("librosa.util.utils", "_phasor_angles"): _phasor_angles,
    ("librosa.core.pitch", "_pi_wrapper"): _pi_wrapper,
    ("librosa.core.audio", "_zc_wrapper"): _zc_wrapper,
}
# a few steps for a whole song: python does them as they're written
AS_WRITTEN = {("librosa.core.constantq", "__num_two_factors")}

_real: Any = None
_lock = threading.RLock()


def compiler() -> Any:
    """the real numba, loaded now if it isn't yet"""
    global _real
    with _lock:
        if _real is None:
            stand_in = sys.modules.pop("numba", None)
            try:
                import numba
            except BaseException:
                if stand_in is not None:
                    sys.modules["numba"] = stand_in
                raise
            _real = numba
        return _real


class _Later:
    """a function numba would have compiled while librosa was loading"""

    def __init__(self, fn: Callable[..., Any], how: str, args: tuple, options: Dict[str, Any]):
        functools.update_wrapper(self, fn)
        self._fn, self._how, self._args, self._options = fn, how, args, options
        which = (fn.__module__, fn.__name__)
        self._run: Any = fn if which in AS_WRITTEN else PLAIN.get(which)

    def compiled(self) -> Any:
        """numba's own, and those of the ones it calls: compiled code can't call us"""
        numba = compiler()
        with _lock:
            if not isinstance(self._run, _Done):
                known = self._fn.__globals__
                for name in self._fn.__code__.co_names:
                    if isinstance(known.get(name), _Later):
                        known[name] = known[name].compiled()
                make = getattr(numba, self._how)
                self._run = _Done(make(*self._args, **self._options)(self._fn)
                                  if self._args or self._options else make(self._fn))
            return self._run.fn

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        run = self._run
        if run is None:
            run = self.compiled()
        elif isinstance(run, _Done):
            run = run.fn
        return run(*args, **kwargs)


class _Done:
    def __init__(self, fn: Any):
        self.fn = fn


def _decorator(how: str) -> Callable[..., Any]:
    def decorate(*args: Any, **options: Any) -> Any:
        if len(args) == 1 and not options and isinstance(args[0], types.FunctionType):
            return _Later(args[0], how, (), {})
        return lambda fn: _Later(fn, how, args, options)
    return decorate


def install() -> bool:
    """False when numba or librosa is here already: then there's nothing to save"""
    if "numba" in sys.modules or "librosa" in sys.modules:
        return False
    stand_in = types.ModuleType("numba", "a stand-in, see core/analysis/without_compiler.py")
    for how in ("jit", "njit", "vectorize", "guvectorize", "stencil"):
        setattr(stand_in, how, _decorator(how))
    stand_in.prange = range
    stand_in.__getattr__ = lambda name: _attribute(name)
    sys.modules["numba"] = stand_in
    return True


def _attribute(name: str) -> Any:
    if name.startswith("__"):       # python asking about the module itself
        raise AttributeError(name)
    return getattr(compiler(), name)
