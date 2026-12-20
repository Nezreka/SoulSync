"""Lyrics Filler, "Save Directly": a .lrc next to the song, no finding, the
audio untouched, and only lyrics that fit the song."""

import time
from contextlib import closing
from types import SimpleNamespace

import pytest

from core.library2.album_changes import changes_for_run
from core.lyrics_client import LyricsClient, LyricsFetchResult
from core.repair_jobs.base import JobContext
from core.repair_jobs.lyrics_files import matching, song_title
from core.repair_jobs.missing_lyrics import MissingLyricsJob
from tests.library2.test_native_duplicate_review import library, copy  # noqa: F401

TIMED = "[00:01.00] one\n[00:05.00] two"


def record(title="Song", artist="Artist", seconds=180, synced=TIMED, plain="one\ntwo", instrumental=False):
    return SimpleNamespace(track_name=title, artist_name=artist, duration=seconds, synced_lyrics=synced,
                           plain_lyrics=plain, instrumental=instrumental)


class Client:
    api = object()

    def __init__(self, answers=None, failure=None):
        self.answers, self.failure, self.asked = answers or {}, failure, []

    def search_records(self, title, artist):
        self.asked.append(title)
        if self.failure is not None:
            return None, self.failure
        return self.answers.get(title, []), None

    def exact_record(self, *song):
        self.asked.append(song)
        return None, None


@pytest.fixture
def run(library, monkeypatch):
    db, config, *_ = library
    config.values["repair.jobs.missing_lyrics.settings"] = {"save_directly": True, "recheck_after_days": 180}
    findings = []

    def _run(client, changes=True, slice_ends=None):
        with closing(db._get_connection()) as conn:
            conn.execute("UPDATE lib2_track_files SET tags_json='{\"title\": \"x\"}'")
            conn.commit()
        monkeypatch.setattr("core.lyrics_client.lyrics_client", client)
        context = JobContext(db=db, transfer_folder="", config_manager=config,
                             create_finding=lambda **f: findings.append(f) or True)
        context.album_changes = changes_for_run(db, config, "missing_lyrics") if changes else None
        context.slice_ends = slice_ends
        result = MissingLyricsJob().scan(context)
        if not result.stopped_early and context.album_changes:
            context.album_changes.record_run()
        assert not findings
        return result
    return _run


def test_the_lrc_is_saved_and_the_audio_left_alone(library, run):
    _t, _f, path = copy(library)
    before = path.read_bytes()
    result = run(Client({"Song": [record(seconds=300, synced="[00:09.00] live"), record()]}))
    assert path.with_suffix(".lrc").read_text() == TIMED
    assert path.read_bytes() == before and result.auto_fixed == 1
    assert sorted(p.suffix for p in path.parent.iterdir()) == [".flac", ".lrc"]


@pytest.mark.parametrize("wrong", [
    record(seconds=190), record(title="Song (Live)"), record(artist="Someone Else"),
    record(instrumental=True), record(synced=None), record(synced="not timed")])
def test_lyrics_that_do_not_fit_are_not_saved(library, run, wrong):
    _t, _f, path = copy(library)
    assert run(Client({"Song": [wrong]})).auto_fixed == 0
    assert list(path.parent.iterdir()) == [path]


def test_lyrics_already_there_are_never_replaced(library, run):
    _t, _f, path = copy(library)
    path.with_suffix(".lrc").write_text("mine")
    client = Client({"Song": [record()]})
    run(client)
    assert path.with_suffix(".lrc").read_text() == "mine" and not client.asked


def test_one_question_for_a_song_on_several_albums_and_none_again(library, run):
    paths = [copy(library, album=a)[2] for a in ("Single", "Album", "Best Of")]
    copy(library, album="Album", title="No Words")
    client = Client({"Song": [record()]})
    assert run(client).auto_fixed == 3
    assert sorted(client.asked) == ["No Words", "Song"]
    assert all(p.with_suffix(".lrc").exists() for p in paths)
    again = Client()
    run(again, changes=False)        # every album, as a whole pass reads them
    assert not again.asked


def test_a_service_that_fails_is_not_an_answer(library, run):
    for n in range(8):
        copy(library, album=f"A{n}", title=f"S{n}")
    down = Client(failure=LyricsFetchResult("unknown", error_kind="server", reason="down"))
    result = run(down)
    assert "stopped answering" in result.stopped_early and not result.unfinished
    up = Client({f"S{n}": [record(title=f"S{n}")] for n in range(8)})
    assert run(up).auto_fixed == 8


def test_the_turn_ends_and_the_next_one_goes_on(library, run):
    copy(library)
    client = Client({"Song": [record()]})
    assert run(client, slice_ends=time.monotonic()).unfinished and not client.asked
    assert run(client).auto_fixed == 1


def test_titles():
    assert song_title("Song (feat. B) - 2011 Remaster") == "Song"
    assert song_title("Song [Remastered 2009]") == "Song"
    assert song_title("Song (Live, Remastered)") == "Song (Live, Remastered)"
    assert song_title("Song - Acoustic") == "Song - Acoustic"
    assert matching([record(title="SÓNG", artist="Artist, Guest")], "Song (ft. Guest)", "Artist")
    assert not matching([record(title="歌")], "曲", "Artist")


def test_without_the_setting_nothing_changes(library):
    db, config, *_ = library
    assert changes_for_run(db, config, "missing_lyrics") is None


def test_the_client_hands_back_every_version():
    client = LyricsClient.__new__(LyricsClient)
    client.api = SimpleNamespace(search_lyrics=lambda **_k: [1, 2])
    assert client.search_records("Song", "Artist") == ([1, 2], None)
