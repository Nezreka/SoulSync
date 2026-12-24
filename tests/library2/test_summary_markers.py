"""The legacy plex updater's "-updatedAt<date>" marker is not a biography.

It is written into each plex artist's summary as bookkeeping; the library
import copied it as the bio, so 443 artists showed "-updatedAt2026-04-13" on
their page, and real biographies never filled in (Nov 4 2026).
"""

from __future__ import annotations

import pytest

from core.library2.provider_adapters import fetch_descriptive_metadata
from core.library2.schema import ensure_library_v2_schema, run_library_v2_backfills
from core.library2.summary_markers import (
    clean_summary,
    provider_text,
    repair_artist_summaries,
)
from tests.lib2_seed import row_conn


def test_a_marker_alone_is_no_biography():
    assert clean_summary("-updatedAt2026-04-13") is None
    assert clean_summary("-IgnoreUpdate\n\n-updatedAt2026-04-13") is None


def test_a_real_biography_keeps_its_text():
    assert clean_summary("An Irish rock band.\n\n-updatedAt2026-04-13") == "An Irish rock band."
    assert clean_summary("Formed in Dublin.\n\n-IgnoreUpdate\n\n-updatedAt2026-01-02") == "Formed in Dublin."


def test_ordinary_text_is_untouched():
    text = "Their 2003 album was up-dated at the label's request -- twice."
    assert clean_summary(text) == text
    assert clean_summary(None) is None


def test_stored_biographies_are_repaired_on_start(tmp_path):
    conn = row_conn(str(tmp_path / "lib2.db"))
    ensure_library_v2_schema(conn)
    for name, summary in (("A", "-updatedAt2026-04-13"),
                          ("B", "Real bio.\n\n-updatedAt2026-04-13"),
                          ("C", "Untouched bio.")):
        conn.execute("INSERT INTO lib2_artists(name, summary) VALUES(?, ?)", (name, summary))
    conn.commit()

    stats = run_library_v2_backfills(conn, commit=True)

    got = dict(conn.execute("SELECT name, summary FROM lib2_artists").fetchall())
    assert got == {"A": None, "B": "Real bio.", "C": "Untouched bio."}
    assert stats["artist_summary_markers"] == {"cleared": 1, "cleaned": 1}
    assert repair_artist_summaries(conn.cursor()) == {"cleared": 0, "cleaned": 0}
    conn.close()


QOBUZ = {
    "summary": "<p>Throughout his career, few things...</p>",
    "content": "<p>Throughout his career,<br />few things changed &amp; that is fine.</p><p>Later on.</p>",
    "source": "Qobuz", "language": "en",
}
QOBUZ_WORDS = "Throughout his career,\nfew things changed & that is fine.\n\nLater on."


@pytest.mark.parametrize("sent, words", [
    ({"plain": "Hailing from North Bergen.\n\nFrom teaching herself."},
     "Hailing from North Bergen.\n\nFrom teaching herself."),
    ({"plain": "?"}, None),                     # genius: nobody wrote one
    (QOBUZ, QOBUZ_WORDS),                       # the whole text, not its teaser
    ({"content": " ", "summary": "Short."}, "Short."),
    ({"id": 5}, None),
    ("A band from Leeds.", "A band from Leeds."),
    ("We <3 Leeds", "We <3 Leeds"),
    ('A band. <a href="https://www.last.fm/music/X">Read more on Last.fm</a>. User-contributed'
     ' text is available under a licence.', "A band."),
    (["A band."], None), ("", None), (None, None),
])
def test_the_words_come_out_of_what_a_provider_sends(sent, words):
    assert provider_text(sent) == words


def test_a_refresh_stores_the_words():
    """genius' description is an object. it was stored as one"""
    class Genius:
        def get_artist(self, artist_id):
            return {"id": artist_id, "description": {"plain": "Hailing from North Bergen."}}

    got = fetch_descriptive_metadata(
        "artist", {"genius": "650841"}, source_order=("genius",), clients={"genius": Genius()})
    assert (got.provider, got.summary) == ("genius", "Hailing from North Bergen.")


def test_stored_objects_become_their_words(tmp_path):
    conn = row_conn(str(tmp_path / "lib2.db"))
    ensure_library_v2_schema(conn)
    braces = "{'a': stage name, a dare} is how he writes it."
    for name, summary in (("070 Shake", str({"plain": "It's a \"force\"."})),
                          ("Nobody", str({"plain": "?"})),
                          ("Rone", str(QOBUZ)),
                          ("Braces", braces),
                          ("Both", str({"plain": "Real bio.\n\n-updatedAt2026-04-13"}))):
        conn.execute("INSERT INTO lib2_artists(name, summary) VALUES(?, ?)", (name, summary))

    assert repair_artist_summaries(conn.cursor()) == {"cleared": 1, "cleaned": 3}
    got = dict(conn.execute("SELECT name, summary FROM lib2_artists").fetchall())
    assert got == {"070 Shake": 'It\'s a "force".', "Nobody": None, "Rone": QOBUZ_WORDS,
                   "Braces": braces, "Both": "Real bio."}
    assert repair_artist_summaries(conn.cursor()) == {"cleared": 0, "cleaned": 0}
    conn.close()
