"""Tests for #2350: stale MUSICBRAINZ_ALBUMCOMMENT / MUSICBRAINZ_TRACKCOMMENT cleared on retag."""

from types import SimpleNamespace

from core.metadata import source
from core.metadata.musicbrainz_tags import read_tag, remove_tag, write_tag


class _FakeVorbis(dict):
    """Minimal Vorbis-like container recognized by tagfields."""


def _symbols():
    return SimpleNamespace(
        ID3=tuple(),
        FLAC=_FakeVorbis,
        OggVorbis=tuple(),
        OggOpus=tuple(),
        MP4=tuple(),
        MP3=tuple(),
    )


def test_remove_tag_clears_vorbis_comment():
    symbols = _symbols()
    audio = _FakeVorbis()
    write_tag(audio, "MUSICBRAINZ_ALBUMCOMMENT", "Deluxe Edition", symbols)
    write_tag(audio, "MUSICBRAINZ_TRACKCOMMENT", "live", symbols)
    assert read_tag(audio, "MUSICBRAINZ_ALBUMCOMMENT", symbols) == "Deluxe Edition"
    assert read_tag(audio, "MUSICBRAINZ_TRACKCOMMENT", symbols) == "live"

    remove_tag(audio, "MUSICBRAINZ_ALBUMCOMMENT", symbols)
    remove_tag(audio, "MUSICBRAINZ_TRACKCOMMENT", symbols)
    assert read_tag(audio, "MUSICBRAINZ_ALBUMCOMMENT", symbols) is None
    assert read_tag(audio, "MUSICBRAINZ_TRACKCOMMENT", symbols) is None


def test_write_embedded_metadata_clears_stale_disambiguation_tags():
    symbols = _symbols()
    audio = _FakeVorbis()
    write_tag(audio, "MUSICBRAINZ_ALBUMCOMMENT", "Old Release Comment", symbols)
    write_tag(audio, "MUSICBRAINZ_TRACKCOMMENT", "Old Track Comment", symbols)

    class _Cfg:
        def get(self, key, default=None):
            return True if "tags." in key else default

    pp = source._blank_post_process_state()
    pp["id_tags"] = {"MUSICBRAINZ_RELEASE_ID": "rel-123"}
    pp["clear_tags"] = {"MUSICBRAINZ_ALBUMCOMMENT", "MUSICBRAINZ_TRACKCOMMENT"}
    source._write_embedded_metadata(audio, {"date": "2024"}, pp, _Cfg(), symbols)
    assert read_tag(audio, "MUSICBRAINZ_ALBUMCOMMENT", symbols) is None
    assert read_tag(audio, "MUSICBRAINZ_TRACKCOMMENT", symbols) is None
    assert read_tag(audio, "MUSICBRAINZ_RELEASE_ID", symbols) == "rel-123"
