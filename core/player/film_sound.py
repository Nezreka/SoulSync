"""a film's sound for a living room: voices you can follow and explosions that
don't wake anybody.

a film is mixed for a cinema. the loudest scenes of a normal one sit 15 to 20
dB over its voices, so somebody holds the remote. three things help, each on
its own or together:

  even     "on" holds loud scenes down and brings quiet ones up, "night" does
           it harder. it works on the sound as it comes, nothing has to be
           scanned first.
  voices   in surround sound they have a speaker of their own, the centre: it
           goes up and the rest down. stereo has no such speaker: what both
           sides share goes up where speech is, and the deep end down.
  level    the dB that bring this file to the loudness of the others, from
           its measurement (core/video/loudness).

the web player and the app do this themselves (filmsound.ts, FilmSound.kt) with
the same numbers: keep them equal. a roku can't change its sound, so the
converter makes it here (``?even=on&voices=1&level=1``), the picture copied as
it was. measured on two films in surround, the loudest scenes came from 20 and
14 dB over the voices down to 8 and 5 ("night": 4 and 3).
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

# what the rules below expect a film to measure (LUFS, the broadcast standard is
# a hair under). a file that wasn't measured is taken to be there already
HOME = -24.0
# a quiet film is brought up at most this much: past it, it's the mix
MOST_UP = 10.0
MOST = 24.0
# where sound begins to be held down (dB under full scale), how hard, how soon
# and how long (ms), and what everything goes up by afterwards (dB)
EVEN: Dict[str, Dict[str, float]] = {
    "on": {"from": -34.0, "ratio": 3.0, "attack": 20.0, "release": 400.0, "up": 10.0},
    "night": {"from": -40.0, "ratio": 5.0, "attack": 10.0, "release": 500.0, "up": 12.0},
}
# how soft the corner is: ffmpeg's knee, a factor. 8 is 9 dB to each side of it
KNEE = 8.0
# nothing leaves louder than this: an aac encoder's rounding goes over what it's given
CEILING = 0.9
# the centre speaker and the others with clearer voices (+2 and -4 dB)
VOICE = 1.26
REST = 0.63
# stereo: how much of the other side each side takes, and the two bands (Hz, dB)
SHARE = 0.3
SPEECH = (2200, 4.0)
DEEP = (180, -6.0)
# the width of a browser's shelf. ffmpeg's own is wider, and the three places
# that make this sound are meant to make the same one
DEEP_Q = 0.707
# what a centre or back speaker is in two speakers, as everywhere
_HALF = 0.707


def mode(sent: Any) -> str:
    """"on", "night" or "" for off. anything else is off"""
    return sent if sent in EVEN else ""


def level_db(loud: Optional[Dict[str, Any]], even: str, held: Dict[str, Any], audio: int = 0) -> float:
    """the dB a film is moved by. evened out it goes to HOME, without that to
    five under the listener's music (loudness.ts videoLevelDb, the same rule).
    0 for one that wasn't measured, or another audio track than the one that was"""
    lufs = (loud or {}).get("integrated_lufs")
    if not isinstance(lufs, (int, float)) or not math.isfinite(lufs):
        return 0.0
    if int((loud or {}).get("audio_stream") or 0) != int(audio or 0):
        return 0.0
    if mode(even):
        db = min(HOME - lufs, MOST_UP)
    else:
        db = min(float(held["target"]) - 5.0 - lufs + float(held["preamp"]), MOST_UP)
        if held["prevent_clipping"]:
            peak = (loud or {}).get("true_peak_db")
            db = min(db, -peak if isinstance(peak, (int, float)) and math.isfinite(peak) else 0.0)
    return round(max(-MOST, min(MOST, db)), 2)


def _speakers(channels: Optional[int], out: int, voices: bool) -> List[str]:
    """the film's speakers on the ones it's made for, with the centre up for
    clearer voices. here and not at the end: added together after the limiter
    they'd go over full scale again"""
    if not channels or channels <= 2:
        return ["aformat=channel_layouts=mono|stereo"]
    voice, rest = (VOICE, REST) if voices else (1.0, 1.0)
    if out > 2:
        # a layout without one of these speakers just doesn't add it
        return [f"pan=5.1|FL={rest}*FL|FR={rest}*FR|FC={voice}*FC|LFE={rest}*LFE"
                f"|BL={rest}*BL+{rest}*SL|BR={rest}*BR+{rest}*SR"]
    half = round(rest * _HALF, 3)
    centre = round(voice * _HALF, 3)
    return [f"pan=stereo|FL={rest}*FL+{centre}*FC+{half}*BL+{half}*SL"
            f"|FR={rest}*FR+{centre}*FC+{half}*BR+{half}*SR"]


def filters(*, even: str = "", voices: bool = False, level: float = 0.0,
            channels: Optional[int] = None, out: int = 2) -> List[str]:
    """ffmpeg's filters for it, none when everything is as the file has it.
    channels: the film's own, None when nobody knows. out: what it's made for"""
    even = mode(even)
    if not (even or voices or level):
        return []
    chain = _speakers(channels, out, voices)
    if voices and (not channels or channels <= 2):
        if channels == 2:
            own = round(1 - SHARE, 3)
            chain.append(f"pan=stereo|c0={own}*c0+{SHARE}*c1|c1={SHARE}*c0+{own}*c1")
        chain.append(f"equalizer=f={SPEECH[0]}:t=o:w=2:g={SPEECH[1]:g}")
        chain.append(f"lowshelf=f={DEEP[0]}:g={DEEP[1]:g}:w={DEEP_Q}")
    if level:
        chain.append(f"volume={level:g}dB")
    if even:
        e = EVEN[even]
        # the loudest speaker decides for all of them, or the picture of the sound moves
        chain.append(f"acompressor=threshold={10 ** (e['from'] / 20):.5f}:ratio={e['ratio']:g}:knee={KNEE:g}"
                     f":attack={e['attack']:g}:release={e['release']:g}:makeup={10 ** (e['up'] / 20):.3f}:link=maximum")
    chain.append(f"alimiter=limit={CEILING}:attack=5:release=100:level=0")
    return chain


def said(even: str = "", voices: bool = False, level: float = 0.0) -> List[str]:
    """what was done to it, for the player's details"""
    out = []
    if mode(even):
        out.append("loud scenes held down" + (" for the night" if even == "night" else ""))
    if voices:
        out.append("voices brought up")
    if level:
        out.append(f"loudness {level:+g} dB")
    return out


__all__ = ["CEILING", "EVEN", "HOME", "MOST_UP", "filters", "level_db", "mode", "said"]
