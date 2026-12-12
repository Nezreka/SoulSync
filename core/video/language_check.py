"""the after-download language check of a video quality profile (#2556).

a release name can't be trusted about its audio: an untagged Black Clover
release read as english, and one tagged MULTI had japanese audio with english
subtitles inside. with ``verify_languages`` on, the importer reads the file's
own tracks before it files it:

- an audio track in a language the profile wants: fine
- else, with the fallback on, the original audio with full subtitles in the
  fallback language: embedded (a forced-only track doesn't count), a subtitle
  file that came with the release, or one SoulSync will fetch because
  subtitle downloads are on for that language
- else it isn't filed: the release is blocklisted, the wish stays wanted for
  the next search, and the file waits on the Import page for a look

a file whose audio tracks carry no language says nothing, so it's let through.
pure: the caller hands in the probe, the folder listing and the settings.
"""

from __future__ import annotations

import os
import re
from typing import Any, Iterable, Optional, Tuple

_SUB_EXT = (".srt", ".ass", ".ssa", ".sub", ".vtt")


def _base(code: Any) -> str:
    return str(code or "").lower().split("-")[0]


def sidecar_languages(video_name: str, names: Iterable[str]) -> set:
    """languages of the subtitle files beside a video ('Movie.en.srt',
    'Movie.English.forced.srt' left out as forced)"""
    from core.video.subtitles.languages import to_code
    stem = os.path.splitext(os.path.basename(video_name or ""))[0].lower()
    out = set()
    for name in names or []:
        low = str(name).lower()
        if not low.endswith(_SUB_EXT) or "forced" in low:
            continue
        rest = os.path.splitext(low)[0]
        if stem and rest.startswith(stem):
            rest = rest[len(stem):]
        for part in re.split(r"[ ._\-\[\]()]+", rest):
            code = to_code(part) if part else None
            if code:
                out.add(_base(code))
    return out


def check(profile: Any, probe: Any, *, sidecars: Iterable[str] = (),
          fetch_languages: Iterable[str] = ()) -> Tuple[bool, Optional[str], str]:
    """(ok, reason when not, outcome): outcome is 'off', 'unknown',
    'preferred', 'fallback' or 'missing'"""
    profile = profile if isinstance(profile, dict) else {}
    wanted = {_base(c) for c in profile.get("audio_languages") or [] if c}
    if (not profile.get("verify_languages")
            or profile.get("audio_language_mode") not in ("prefer", "require") or not wanted):
        return True, None, "off"
    if not isinstance(probe, dict) or not probe.get("ok"):
        return True, None, "unknown"
    audio = {_base(c) for c in probe.get("audio_languages") or [] if c}
    if not audio:
        return True, None, "unknown"
    if audio & wanted:
        return True, None, "preferred"
    from core.video.quality_eval import _lang_names
    want_txt = _lang_names(sorted(wanted))
    have_txt = _lang_names(sorted(audio))
    if profile.get("audio_fallback"):
        sub = _base(profile.get("fallback_subtitle_language") or "en")
        subs = {_base(c) for c in probe.get("dialogue_subtitle_languages",
                                            probe.get("subtitle_languages")) or [] if c}
        subs |= {_base(c) for c in sidecars or []}
        if sub in subs:
            return True, None, "fallback"
        if sub in {_base(c) for c in fetch_languages or []}:
            # subtitle downloads are on for it: they're fetched right after
            return True, None, "fallback"
        return False, ("Language check: %s audio and no full %s subtitles, you want %s audio"
                       % (have_txt, _lang_names([sub]), want_txt)), "missing"
    return False, "Language check: %s audio, you want %s" % (have_txt, want_txt), "missing"


__all__ = ["check", "sidecar_languages"]
