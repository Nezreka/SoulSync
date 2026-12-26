"""the 'Clearing N existing tags' log line stays text: a tag key with raw
bytes in it wrote NUL and binary runs into the app log"""

from core.metadata.enrichment import _printable_key


def test_a_key_with_raw_bytes_is_logged_printable():
    out = _printable_key('PRIV:\x00\xff\x01junk' + '\x00' * 5000)
    assert out.isprintable() and len(out) <= 61


def test_an_ordinary_key_is_unchanged():
    assert _printable_key('TXXX:replaygain_track_gain') == 'TXXX:replaygain_track_gain'
