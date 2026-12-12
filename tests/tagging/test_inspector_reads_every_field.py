"""the file tag inspector (core/library/file_tags.read_embedded_tags: the
library's tag view, the lidarr handoff, acoustid give-back, artist.nfo,
quarantine) keeps its own maps of where a field lives. every field the
table (core/metadata/tagfields.FIELDS) writes must show up in it, in every
container, so a field added to the table can't be written and then go
unseen (Gemini, Phase 2 review: the maps drift as Phase 3 adds fields)."""
from __future__ import annotations

import mutagen
import pytest

from core.library.file_tags import read_embedded_tags
from core.metadata import tagfields as TF
from core.metadata.common import get_mutagen_symbols
from tests.tagging._harness import make_audio

CONTAINERS = ["mp3", "flac", "ogg", "opus", "m4a", "aiff"]
# values that aren't free text: a flag reads back as on, a number as itself
SPECIAL = {
    "compilation": True,
    "bpm": 128,
    "date": "2019-03-04",
    "originaldate": "2018-05-01",
    "originalyear": "2018",
    "explicit": "1",
    "performer": "Slash (guitar)",
    "synced_lyrics": "[00:01.00]line one\n[00:02.50]line two",
}
# left out of the tag view on purpose: noise next to the tags people edit
# (the passlist in core/library/file_tags.py says so)
HIDDEN = {"encoder"}


def _value(name):
    return SPECIAL.get(name, f"V{abs(hash(name)) % 100000:05d}{name[:4].upper()}")


def _texts(obj):
    out = []
    if isinstance(obj, dict):
        for v in obj.values():
            out += _texts(v)
    elif isinstance(obj, (list, tuple, set)):
        for v in obj:
            out += _texts(v)
    elif obj is not None:
        out.append(str(obj))
    return out


@pytest.mark.parametrize("container", CONTAINERS)
@pytest.mark.parametrize("name", sorted(set(TF.FIELDS) - HIDDEN))
def test_every_field_the_table_writes_is_seen_by_the_inspector(tmp_path, container, name):
    path = make_audio(tmp_path, container)
    audio = mutagen.File(str(path))
    if audio.tags is None:
        audio.add_tags()
    symbols = get_mutagen_symbols()
    TF.write(audio, symbols, name, _value(name))
    audio.save()
    seen = read_embedded_tags(str(path))
    texts = " ".join(_texts(seen))
    if name == "compilation":
        assert str((seen.get("tags") or {}).get("compilation")).lower() in ("1", "true"), seen
    elif name == "explicit":
        assert str((seen.get("tags") or {}).get("explicit")) == "1", seen
    elif name == "bpm":
        assert "128" in texts, seen
    else:
        assert _value(name) in texts, (name, seen)
