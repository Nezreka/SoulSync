"""Source-agnostic audio quality model.

Every download source maps its result into ``AudioQuality``.
The ``QualityTarget`` list in the user's profile defines the
priority order (1st choice, 2nd choice, …). ``rank_candidate``
scores any ``AudioQuality`` against that list so the same
logic drives Soulseek, Tidal, Deezer, torrent — no per-source
quality pipelines needed.

Soulseek attribute type codes (Soulseek protocol spec):
  0 = bitrate (kbps)
  1 = duration (seconds)
  2 = VBR flag
  4 = sample rate (Hz)  — FLAC / WAV only
  5 = bit depth         — FLAC / WAV only
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple


@dataclass
class AudioQuality:
    """Unified audio quality descriptor — source-agnostic."""

    format: str                        # 'flac', 'mp3', 'aac', 'ogg', 'wav', 'unknown'
    bitrate: Optional[int] = None      # kbps
    sample_rate: Optional[int] = None  # Hz  (e.g. 44100, 96000, 192000)
    bit_depth: Optional[int] = None    # bits per sample (16, 24, 32)

    def tier_score(self) -> float:
        """Continuous score for ranking within a matched target bucket.
        Higher = better.  Used as a tiebreaker after target-list matching.
        """
        # NOTE: this only orders the *fallback* path (nothing matched a ranked
        # target) and tie-breaks candidates of the SAME format within one
        # matched target. Cross-format PRIORITY is decided solely by the user's
        # ranked-target list (target index), never by these numbers.
        format_base: dict[str, float] = {
            'dsf':   102.0,   # DSD — 1-bit hi-res lossless, ranks at/above FLAC (#939)
            'flac':  100.0,
            'alac':   98.0,   # lossless (Apple)
            'wav':    95.0,
            'ogg':    70.0,
            'opus':   65.0,
            'aac':    60.0,
            'mp3':    50.0,
            'wma':    30.0,
        }
        base = format_base.get(self.format.lower(), 10.0)

        if self.format.lower() in ('flac', 'alac', 'wav'):
            sr = self.sample_rate or 44100
            bd = self.bit_depth or 16
            # sample-rate contribution: 44.1 kHz = 0, 192 kHz = +20
            sr_score = min(sr / 192_000, 1.0) * 20
            # bit-depth contribution: 16-bit = 0, 24-bit = +10
            bd_score = max(bd - 16, 0) / 8 * 10
            return base + sr_score + bd_score
        else:
            br = self.bitrate or 0
            return base + min(br / 320, 1.0) * 10

    def matches_target(self, target: QualityTarget) -> bool:
        """True when this quality satisfies every constraint in *target*."""
        if target.format and target.format.lower() != self.format.lower():
            return False
        if not _within_max_rate(self, target):
            return False
        if target.min_bitrate and (self.bitrate or 0) < target.min_bitrate:
            return False
        if target.min_sample_rate:
            if self.sample_rate is not None:
                if self.sample_rate < target.min_sample_rate:
                    return False
            else:
                # No sample-rate metadata (common on slskd FLAC). Use the kbps
                # heuristic when a bitrate is present; otherwise we CANNOT
                # confirm the spec, so fail the strict target rather than
                # over-claim it — an unknown-spec FLAC must not outrank a known
                # 16/44 FLAC under a hi-res target (#896 review #4). It falls to
                # the plain-flac bucket instead.
                # 16-bit/44.1 kHz ≈ 1411 kbps; 24-bit/96 kHz ≈ 4608 kbps.
                if self.format.lower() == 'flac' and self.bitrate:
                    required_kbps = _sample_rate_to_min_kbps(target.min_sample_rate, target.bit_depth or 24)
                    if self.bitrate < required_kbps:
                        return False
                else:
                    return False
        if target.bit_depth:
            if self.bit_depth is not None:
                if self.bit_depth < target.bit_depth:
                    return False
            else:
                # No bit-depth metadata. A hi-res (>=24-bit) target needs proof:
                # use the kbps heuristic if a bitrate is present, else fail
                # rather than over-claim. The 16-bit baseline still matches an
                # unknown-spec FLAC (any FLAC is at least CD quality). #896 review #4.
                if self.format.lower() == 'flac' and target.bit_depth >= 24:
                    if self.bitrate:
                        if self.bitrate < 1450:
                            return False
                    else:
                        return False
        return True

    def label(self) -> str:
        """Human-readable label, e.g. 'FLAC 24-bit/192kHz' or 'MP3 320kbps'."""
        fmt = self.format.upper()
        if self.format.lower() in ('flac', 'alac', 'wav'):
            bd = f"{self.bit_depth}-bit/" if self.bit_depth else ""
            sr = f"{self.sample_rate // 1000}kHz" if self.sample_rate else ""
            detail = f" {bd}{sr}".rstrip()
            return f"{fmt}{detail}" if detail.strip() else fmt
        else:
            br = f" {self.bitrate}kbps" if self.bitrate else ""
            return f"{fmt}{br}"

    def to_dict(self) -> dict:
        """JSON-safe representation used by acquisition/retention provenance."""
        return {
            key: value for key, value in {
                "format": self.format,
                "bitrate": self.bitrate,
                "sample_rate": self.sample_rate,
                "bit_depth": self.bit_depth,
            }.items() if value is not None
        }

    @classmethod
    def from_dict(cls, value: dict) -> 'AudioQuality':
        """Rebuild a quality descriptor from persisted provenance."""
        if not isinstance(value, dict) or not value.get("format"):
            raise ValueError("audio quality needs a format")
        return cls(
            format=str(value["format"]),
            bitrate=_optional_int(value.get("bitrate")),
            sample_rate=_optional_int(value.get("sample_rate")),
            bit_depth=_optional_int(value.get("bit_depth")),
        )

    @classmethod
    def from_slskd_file(cls, file_data: dict, extension: str) -> 'AudioQuality':
        """Build from a raw slskd API file entry.

        slskd exposes Soulseek protocol file attributes as:
          ``{"attributes": [{"type": 4, "value": 96000}, {"type": 5, "value": 24}, ...]}``
        """
        attrs = {a['type']: a['value'] for a in file_data.get('attributes', [])}
        return cls(
            format=extension.lower().lstrip('.'),
            bitrate=file_data.get('bitRate') or attrs.get(0),
            # Newer slskd responses expose these as direct fields while older
            # versions only carry Soulseek protocol attributes.  Prefer the
            # direct representation and retain the attribute fallback so both
            # response shapes feed the same profile ranking.
            sample_rate=file_data.get('sampleRate') or attrs.get(4),
            bit_depth=file_data.get('bitDepth') or attrs.get(5),
        )

    @classmethod
    def from_tier(cls, fmt: str, bitrate: int, sample_rate: Optional[int] = None, bit_depth: Optional[int] = None) -> 'AudioQuality':
        """Build from a hardcoded quality tier (Tidal, Deezer, Qobuz)."""
        return cls(format=fmt, bitrate=bitrate, sample_rate=sample_rate, bit_depth=bit_depth)

    @classmethod
    def from_extension_and_bitrate(cls, extension: str, bitrate: Optional[int]) -> 'AudioQuality':
        """Minimal constructor when only format + bitrate are known (torrent, YouTube)."""
        return cls(format=extension.lower().lstrip('.'), bitrate=bitrate)


def _optional_int(value) -> Optional[int]:
    if value in (None, ""):
        return None
    return int(value)


@dataclass
class QualityTarget:
    """One ranked entry in the user's quality priority list."""

    label: str = ""
    format: Optional[str] = None           # 'flac', 'mp3', 'aac', …
    bit_depth: Optional[int] = None        # 16, 24
    min_sample_rate: Optional[int] = None  # Hz
    # Hz, optional (#2481): 'up to 48 kHz', so a copy converted up to 192 kHz
    # doesn't match the target and push out every true 24/48 copy. None: no cap
    max_sample_rate: Optional[int] = None
    min_bitrate: Optional[int] = None      # kbps (lossy)

    def to_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if v not in (None, "")}

    @classmethod
    def from_dict(cls, d: dict) -> 'QualityTarget':
        known = {f.name for f in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in d.items() if k in known})


# ── Default priority list ──────────────────────────────────────────────────────

DEFAULT_RANKED_TARGETS: List[QualityTarget] = [
    QualityTarget(label='FLAC 24-bit/192kHz', format='flac', bit_depth=24, min_sample_rate=192_000),
    QualityTarget(label='FLAC 24-bit/96kHz',  format='flac', bit_depth=24, min_sample_rate=96_000),
    QualityTarget(label='FLAC 24-bit/48kHz',  format='flac', bit_depth=24, min_sample_rate=48_000),
    QualityTarget(label='FLAC 24-bit/44.1kHz',format='flac', bit_depth=24, min_sample_rate=44_100),
    QualityTarget(label='FLAC 16-bit',        format='flac', bit_depth=16),
    QualityTarget(label='MP3 320kbps',        format='mp3',  min_bitrate=320),
    QualityTarget(label='MP3 256kbps',        format='mp3',  min_bitrate=256),
    QualityTarget(label='MP3 192kbps',        format='mp3',  min_bitrate=192),
]


# ── Ranking helpers ────────────────────────────────────────────────────────────

def rank_candidate(aq: AudioQuality, targets: List[QualityTarget]) -> Tuple[int, float]:
    """Return *(target_index, tier_score)* for sorting.

    Lower ``target_index`` → higher priority match.
    Candidates that satisfy no target get ``index = len(targets)``
    (they sort last but are not discarded — the caller decides that).
    """
    for i, target in enumerate(targets):
        if aq.matches_target(target):
            return (i, aq.tier_score())
    return (len(targets), aq.tier_score())


#: a fifth more bitrate, before a file is swapped for one of the same lossy
#: codec. 139 -> 153 kbps opus is a difference nobody hears, and each swap can
#: go wrong (#2957). 128 -> 160, 160 -> 192 and 256 -> 320 are still upgrades
MIN_LOSSY_GAIN = 0.2
_LOSSY_FORMATS = frozenset({"mp3", "aac", "opus", "ogg", "wma"})


def is_small_lossy_gain(old: AudioQuality, new: AudioQuality) -> bool:
    """the same lossy codec, and not enough more bitrate to be worth a swap.
    False when a bitrate is unknown: nothing can be said then."""
    fmt = str(getattr(old, "format", "") or "").lower()
    if fmt not in _LOSSY_FORMATS or str(getattr(new, "format", "") or "").lower() != fmt:
        return False
    before, after = getattr(old, "bitrate", None), getattr(new, "bitrate", None)
    if not before or not after:
        return False
    return float(after) < float(before) * (1 + MIN_LOSSY_GAIN)


def satisfies_a_target_on_stated_facts(
    aq, targets, *, unproven_resolution_ok: bool = True,
) -> bool:
    """Whether a release COULD satisfy any target, judged on what it claimed.

    ``matches_target`` is the rule for a probed file: a FLAC with no stated
    resolution fails a hi-res target, because an unproven file must not
    over-claim. A Prowlarr release is not a probed file. Its title almost never
    carries sample rate, bit depth or bitrate, so that rule does not filter the
    lane, it empties it. The stock MP3 target's min_bitrate of 320 is enough on
    its own.

    So a value the release never stated cannot disqualify it, and a value it did
    state is enforced exactly. Format is always required: an unreadable format
    matches no target, which is the same answer the pre-grab gate gives. The
    file itself is still probed at import.

    Lives here so the per-track lane and the album-bundle picker cannot drift.
    They did: the picker used ``matches_target`` and refused whole albums the
    per-track lane accepted from the same indexer.

    ``unproven_resolution_ok=False`` keeps the silence rule for BITRATE only and
    still requires a hi-res target's sample rate / bit depth to be stated. A
    lossy title almost never carries its bitrate, so relaxing that is the
    difference between filtering the lane and emptying it. Asking for 24/96 is
    the opposite: a deliberate, narrow request, and a whole album is a lot of
    bandwidth to spend on the hope that a bare ``[FLAC]`` happens to be hi-res.
    The album picker passes False for that reason.
    """
    fmt = str(getattr(aq, 'format', '') or '').lower()
    for target in targets or ():
        wanted = str(getattr(target, 'format', '') or '').lower()
        if wanted and wanted != fmt:
            continue
        if not wanted and fmt in ('', 'unknown'):
            continue
        bitrate = getattr(aq, 'bitrate', None)
        minimum = getattr(target, 'min_bitrate', None)
        if minimum and bitrate is not None and bitrate < minimum:
            continue
        sample_rate = getattr(aq, 'sample_rate', None)
        min_rate = getattr(target, 'min_sample_rate', None)
        if min_rate:
            if sample_rate is None:
                if not unproven_resolution_ok:
                    continue
            elif sample_rate < min_rate:
                continue
        if not _within_max_rate(aq, target):
            continue
        depth = getattr(aq, 'bit_depth', None)
        min_depth = getattr(target, 'bit_depth', None)
        if min_depth:
            if depth is None:
                if not unproven_resolution_ok:
                    continue
            elif depth < min_depth:
                continue
        return True
    return False


def filter_and_rank(
    candidates: list,
    targets: List[QualityTarget],
    *,
    fallback_enabled: bool = True,
) -> list:
    """Sort *candidates* (any objects with an ``audio_quality`` attribute)
    by quality priority.

    Returns the subset that matched the *highest-priority* satisfied target,
    sorted by ``tier_score`` descending within that group.
    Falls back to all candidates sorted by score when ``fallback_enabled``
    and nothing matches, or when targets list is empty.
    """
    if not targets:
        candidates_copy = list(candidates)
        candidates_copy.sort(key=lambda c: c.audio_quality.tier_score(), reverse=True)
        return candidates_copy

    scored = [(rank_candidate(c.audio_quality, targets), c) for c in candidates]

    # Best target index that any candidate reached
    best_idx = min((s[0][0] for s in scored), default=len(targets))

    if best_idx < len(targets):
        winners = [c for (idx, _), c in scored if idx == best_idx]
        winners.sort(key=lambda c: c.audio_quality.tier_score(), reverse=True)
        return winners

    if fallback_enabled:
        # Nothing satisfied the ladder, so we take what's on offer — but the
        # user's FORMAT preference still stands. Ranking purely by tier_score
        # here always crowned FLAC (base 100) over MP3 (base 50), which is the
        # exact opposite of what a "Space Saver" (MP3-only ladder) user asked
        # for (#1130).
        #
        # This is reachable for a lossy ladder far more often than it looks:
        # slskd frequently omits the bitrate attribute, and `matches_target`
        # fails a `min_bitrate` target whenever the bitrate is unknown, so a
        # perfectly good MP3 matches NO tier and drops into this branch. The
        # FLAC targets already carry explicit "missing metadata" heuristics;
        # the lossy side has none, so the fallback is where it lands.
        #
        # Formats the user actually named rank above formats they didn't.
        # tier_score still orders within each group, so a profile naming both
        # (e.g. "balanced") is unaffected.
        preferred_formats = {t.format.lower() for t in targets if t.format}
        all_sorted = list(candidates)
        all_sorted.sort(
            key=lambda c: (
                c.audio_quality.format.lower() in preferred_formats,
                c.audio_quality.tier_score(),
            ),
            reverse=True,
        )
        return all_sorted

    return []


# ── Migration helper ───────────────────────────────────────────────────────────

def v2_qualities_to_ranked_targets(qualities: dict) -> List[dict]:
    """Convert old v2 ``qualities`` dict to a ranked-targets list.

    Preserves the user's existing priority order while upgrading to the
    richer target format.
    """
    _FORMAT_MAP = {
        'flac':    {'format': 'flac', 'bit_depth': None},
        'mp3_320': {'format': 'mp3',  'min_bitrate': 320},
        'mp3_256': {'format': 'mp3',  'min_bitrate': 256},
        'mp3_192': {'format': 'mp3',  'min_bitrate': 192},
        # AAC (#886): opt-in tier. Match on format alone — Soulseek AAC/.m4a
        # rarely carries a bitrate attribute, so a min_bitrate gate would
        # reject every bitrate-less AAC. Priority order (above MP3, below FLAC)
        # is preserved by the caller's priority sort, not by min_bitrate.
        'aac':     {'format': 'aac'},
    }
    enabled = [
        (cfg.get('priority', 999), name, cfg)
        for name, cfg in qualities.items()
        if cfg.get('enabled', False)
    ]
    enabled.sort()
    targets = []
    for _, name, cfg in enabled:
        base = _FORMAT_MAP.get(name, {}).copy()
        if not base:
            continue
        if name == 'flac':
            bd = cfg.get('bit_depth', 'any')
            if bd == '24':
                base['bit_depth'] = 24
                base['label'] = 'FLAC 24-bit'
            elif bd == '16':
                base['bit_depth'] = 16
                base['label'] = 'FLAC 16-bit'
            else:
                base['label'] = 'FLAC (any)'
        else:
            base['label'] = name.upper().replace('_', ' ')
        targets.append(base)
    return targets


# ── Internal helpers ───────────────────────────────────────────────────────────

def _within_max_rate(aq, target) -> bool:
    """a target's optional ceiling on the sample rate (#2481). a stated rate
    above it fails. with no stated rate, only a FLAC whose bitrate is above
    the UNCOMPRESSED rate of the maximum is out: it can't be within it, and
    anything less can't be told, so it isn't held against the file"""
    cap = getattr(target, 'max_sample_rate', None)
    if not cap:
        return True
    sample_rate = getattr(aq, 'sample_rate', None)
    if sample_rate is not None:
        return sample_rate <= cap
    bitrate = getattr(aq, 'bitrate', None)
    if str(getattr(aq, 'format', '') or '').lower() == 'flac' and bitrate:
        # the file's own depth when it's known; a target's bit_depth is a
        # minimum, so it can't bound the ceiling below 24-bit
        depth = getattr(aq, 'bit_depth', None) or max(getattr(target, 'bit_depth', None) or 0, 24)
        return bitrate <= cap * 2 * depth / 1000
    return True


def _sample_rate_to_min_kbps(sample_rate: int, bit_depth: int) -> int:
    """Approximate minimum kbps for a lossless file at the given spec.
    Used as heuristic when actual sample-rate metadata is absent.
    """
    # kbps = sample_rate * channels * bit_depth / 1000 * compression_ratio
    # Assume stereo (2 ch) and ~0.6 FLAC compression ratio
    raw_kbps = sample_rate * 2 * bit_depth / 1000
    return int(raw_kbps * 0.55)  # conservative compressed estimate
