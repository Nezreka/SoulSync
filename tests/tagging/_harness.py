"""golden tag snapshots: the safety net under every tag writer.

each test writes a known set of metadata into a fresh, silent audio file of
one container, then dumps EVERY tag the file holds, exactly, into a sorted
JSON snapshot committed beside the tests (tests/tagging/golden). a change to
what lands in a file, in any container, fails the test unless the snapshot
is updated on purpose:

    SOULSYNC_UPDATE_GOLDEN=1 python -m pytest tests/tagging

and the diff is reviewed. ffmpeg's own version strings (encoder, the FLAC
vendor) are stripped, so a snapshot is the same on every machine.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict

import pytest

GOLDEN = Path(__file__).parent / "golden"

# container -> (file suffix, ffmpeg encoder args)
CONTAINERS: Dict[str, tuple] = {
    "mp3": (".mp3", ["-c:a", "libmp3lame", "-b:a", "64k"]),
    "flac": (".flac", ["-c:a", "flac"]),
    "ogg": (".ogg", ["-c:a", "libvorbis"]),
    "opus": (".opus", ["-c:a", "libopus"]),
    "m4a": (".m4a", ["-c:a", "aac", "-b:a", "64k"]),
    "aiff": (".aiff", ["-c:a", "pcm_s16be"]),
}

# what ffmpeg or the encoder library stamps in, version by version
_VOLATILE = {"encoder", "TSSE", "\xa9too", "encoded_by", "ENCODER"}

# a 1x1 PNG, the same bytes every run
PNG_1PX = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")


def make_audio(tmp_path: Path, container: str) -> Path:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg not available")
    suffix, enc = CONTAINERS[container]
    path = tmp_path / f"t{suffix}"
    subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "anullsrc=r=44100:cl=stereo", "-t", "0.3", *enc,
                    "-map_metadata", "-1", "-fflags", "+bitexact", "-flags:a", "+bitexact",
                    str(path)], check=True)
    return path


def _norm(value: Any) -> Any:
    if isinstance(value, bytes):
        return "bytes:sha1:" + hashlib.sha1(value).hexdigest()
    if isinstance(value, (list, tuple)):
        return [_norm(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _norm(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)


def dump_tags(path: Path) -> Dict[str, Any]:
    """every tag in the file, as plain sorted data: ID3 frames by their hash
    key with text, owner, description and picture bytes (hashed); Vorbis
    comments by key; MP4 atoms by key (freeform atoms decoded, covers hashed)"""
    import mutagen
    from mutagen.id3 import APIC, ID3
    audio = mutagen.File(str(path))
    out: Dict[str, Any] = {}
    tags = getattr(audio, "tags", None)
    if tags is None:
        return out
    if isinstance(tags, ID3):
        for key, frame in sorted(tags.items()):
            if frame.FrameID in _VOLATILE or key.split(":", 1)[0] in _VOLATILE:
                continue
            entry: Dict[str, Any] = {"frame": frame.FrameID}
            for attr in ("text", "desc", "lang", "owner", "email", "rating", "count", "mime", "type", "format", "people"):
                if hasattr(frame, attr):
                    entry[attr] = getattr(frame, attr)
            if isinstance(frame, APIC):
                entry["data"] = frame.data
            elif hasattr(frame, "data"):
                entry["data"] = frame.data
            if hasattr(frame, "url"):
                entry["url"] = frame.url
            out[key] = _norm(entry)
        # the version a writer saves with is part of what lands in the file
        out["__id3_version__"] = list(getattr(tags, "version", ()))[:2]
        return out
    try:
        items = tags.items()
    except AttributeError:
        items = []
    for key, val in sorted(items, key=lambda kv: str(kv[0])):
        if str(key) in _VOLATILE or str(key).lower() in {v.lower() for v in _VOLATILE}:
            continue
        if isinstance(val, list):
            norm = []
            for v in val:
                if hasattr(v, "imageformat"):          # MP4Cover
                    norm.append({"cover_format": int(v.imageformat), "data": bytes(v)})
                elif hasattr(v, "dataformat"):          # MP4FreeForm
                    norm.append(bytes(v).decode("utf-8", "replace"))
                else:
                    norm.append(v)
            out[str(key)] = _norm(norm)
        else:
            out[str(key)] = _norm(val)
    pics = getattr(audio, "pictures", None)
    if pics:
        out["__flac_pictures__"] = _norm([{"type": p.type, "mime": p.mime, "data": p.data,
                                           "width": p.width, "height": p.height} for p in pics])
    return out


def check_golden(name: str, actual: Dict[str, Any]) -> None:
    path = GOLDEN / f"{name}.json"
    text = json.dumps(actual, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    if os.environ.get("SOULSYNC_UPDATE_GOLDEN") == "1" or not path.exists():
        if not path.exists() and os.environ.get("CI"):
            pytest.fail(f"golden snapshot {path.name} is missing; make it locally and commit it")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        return
    expected = path.read_text(encoding="utf-8")
    assert json.loads(text) == json.loads(expected), (
        f"tags written changed for {name}. if this change is intended, regenerate with "
        f"SOULSYNC_UPDATE_GOLDEN=1 and review the diff of tests/tagging/golden/{name}.json")
