"""Which files are music: one list for everything that goes through a music
folder or the import folder.

What is in it can be read (mutagen), played (a browser gets a converted copy of
what it can't play itself: core/player/song_convert.py) and imported. Every
folder walk used to have its own list, and most of them had never heard of
WavPack or DSD, so those songs were never found.

Not in it: ``.m4b`` (a book, those are the audiobook side's) and ``.mka``
(nothing can read its tags, so every one would land under its file name).
"""

from __future__ import annotations

MUSIC_EXTENSIONS = frozenset({
    ".mp3", ".flac", ".ogg", ".oga", ".opus", ".m4a", ".aac", ".alac",
    ".wav", ".wma", ".aiff", ".aif", ".ape", ".wv", ".dsf", ".dff",
})
