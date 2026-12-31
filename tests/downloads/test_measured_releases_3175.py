"""an upgrade doesn't fetch the same album again to find out what it is (#3175).

somebody with 16-bit FLACs asked for 24-bit: "Primus - Green Naugahyde 2011" came
down nine times in 50 minutes, a whole album for one song each time, measured,
found to be no better, and quarantined.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from core.downloads import candidates as cands
from core.downloads import measured_releases as M
from core.imports.upgrade_intent import CONTEXT_KEY, issue_upgrade_intent
from core.library2 import upgrade_attempts
from core.quality.model import AudioQuality, QualityTarget, rank_candidate
from core.runtime_state import download_tasks
from database.music_database import MusicDatabase

NAME = "Band - Some Album 2011"
CD = {"format": "flac", "bit_depth": 16, "sample_rate": 44100}
HIRES = {"format": "flac", "bit_depth": 24, "sample_rate": 96000}


@pytest.fixture()
def db(tmp_path):
    return MusicDatabase(str(tmp_path / "m.db"))


def test_a_release_is_known_by_its_name_whoever_posts_it(db):
    assert M.remember(db, "usenet", f"tok1||{NAME}", 500_000_000, CD)
    known = M.measured(db, "usenet", f"other-token||{NAME.upper().replace(' ', '.')}", 512_000_000)
    assert (known.format, known.bit_depth) == ("flac", 16)
    assert M.measured(db, "usenet", f"x||{NAME}").bit_depth == 16          # no size listed
    # not another album, another source or a plain file
    assert M.measured(db, "usenet", "x||Band - Some Album 2011 Remaster", 500_000_000) is None
    assert M.measured(db, "torrent", f"x||{NAME}", 500_000_000) is None
    assert M.release_name("some_peer", f"x||{NAME}") is None and M.release_name("usenet", NAME) is None


def test_a_much_bigger_post_of_the_name_may_be_the_better_one(db):
    M.remember(db, "usenet", f"a||{NAME}", 500_000_000, CD)
    assert M.measured(db, "usenet", f"b||{NAME}", 900_000_000) is None
    M.remember(db, "usenet", f"b||{NAME}", 900_000_000, HIRES)
    # each size says what it was
    assert M.measured(db, "usenet", f"c||{NAME}", 890_000_000).bit_depth == 24
    assert M.measured(db, "usenet", f"c||{NAME}", 510_000_000).bit_depth == 16


def test_it_is_forgotten_after_a_while_and_never_in_the_way(db):
    M.remember(db, "usenet", f"a||{NAME}", 5, CD)
    conn = db._get_connection()
    conn.execute("UPDATE measured_releases SET measured_at='2020-01-01 00:00:00'")
    conn.commit()
    assert M.measured(db, "usenet", f"a||{NAME}", 5) is None
    M.remember(db, "usenet", "a||Another One 2012", 5, CD)
    assert conn.execute("SELECT COUNT(*) FROM measured_releases").fetchone()[0] == 1
    conn.execute("UPDATE measured_releases SET quality_json='not json'")
    conn.commit()
    conn.close()
    assert M.measured(db, "usenet", "a||Another One 2012", 5) is None
    broken = SimpleNamespace(_get_connection=lambda: (_ for _ in ()).throw(RuntimeError("no database")))
    assert M.measured(broken, "usenet", f"a||{NAME}") is None
    assert M.remember(broken, "usenet", f"a||{NAME}", 5, CD) is False
    assert M.remember(db, "usenet", f"a||{NAME}", 5, None) is False


# ── in the walk over what a search found ────────────────────────────────────

def _post(token, name=NAME, size=500_000_000, quality=None):
    return SimpleNamespace(username="usenet", filename=f"{token}||{name}", size=size,
                           audio_quality=quality or AudioQuality(format="unknown"))


@pytest.fixture()
def walk(db, monkeypatch):
    targets = [QualityTarget(label="FLAC 24", format="flac", bit_depth=24),
               QualityTarget(label="FLAC 16", format="flac", bit_depth=16)]
    have = AudioQuality(**CD)
    monkeypatch.setattr(upgrade_attempts, "upgrade_basis", lambda conn, track_id: {
        "targets": targets, "rank": rank_candidate(have, targets)[0], "score": have.tier_score(),
        "quality": have, "source": "", "added": None})
    settled = []
    monkeypatch.setattr(upgrade_attempts, "settle_refused", lambda conn, track_id: settled.append(track_id) or 1)
    monkeypatch.setattr("core.downloads.size_limit.filter_music_candidates", lambda rows, **kw: rows)
    started = []

    def begins(task_id, status):
        started.append(task_id)
        raise RuntimeError("far enough")         # the download itself isn't what is tested
    deps = SimpleNamespace(get_database=lambda: db, update_task_status=begins)

    def go(task_id, *posts, upgrade=True):
        download_tasks[task_id] = {"status": "searching",
                                   **({CONTEXT_KEY: issue_upgrade_intent(41, origin="wishlist")} if upgrade else {})}
        started.clear()
        cands.attempt_download_with_candidates(
            task_id, list(posts), SimpleNamespace(name="A Song", duration_ms=200_000), deps=deps)
        return len(started), download_tasks[task_id].get("start_failures") or []
    go.settled = settled
    yield go
    for tid in ("song-1", "song-2"):
        download_tasks.pop(tid, None)


def test_the_next_song_of_the_album_does_not_fetch_it_again(db, walk):
    assert walk("song-1", _post("a"))[0] == 1               # nobody knows yet: it is tried
    download_tasks["song-1"]["status"] = "failed"
    M.remember(db, "usenet", f"a||{NAME}", 500_000_000, CD)
    # neither the same post nor a repost, for the next song or this one again
    for task in ("song-2", "song-1"):
        tried, why = walk(task, _post("a"), _post("b", size=506_000_000))
        assert tried == 0 and why == ["fetched before, no better than the file you have"]
    assert walk.settled                                      # and its turn is over
    # a bigger one, another release, and anything that is no upgrade, still go
    assert walk("song-2", _post("c", size=900_000_000))[0] == 1
    assert walk("song-2", _post("d", name="Band - Some Album 24bit"))[0] == 1
    assert walk("song-2", _post("a"), upgrade=False)[0] == 1


def test_songs_that_start_together_wait_for_the_first_one(db, walk):
    walk("song-1", _post("a"))
    download_tasks["song-1"]["status"] = "downloading"
    walk.settled.clear()
    tried, why = walk("song-2", _post("b", size=506_000_000))
    assert tried == 0 and "being fetched for another song" in why[0]
    assert walk.settled == []                               # nothing was found out yet
    # one whose quality is told isn't held up, nor is anything once the first is done
    assert walk("song-2", _post("b", quality=AudioQuality(**HIRES)))[0] == 1
    download_tasks["song-1"]["status"] = "failed"
    assert walk("song-2", _post("b"))[0] == 1


def test_the_import_notes_what_it_measured(db, monkeypatch):
    from core.imports import pipeline
    monkeypatch.setattr(pipeline, "get_database", lambda: db)
    download_tasks["song-1"] = {"username": "usenet", "filename": f"a||{NAME}",
                                "picked_candidate": {"size": 500_000_000}}
    try:
        pipeline._note_measured_release({"task_id": "song-1", "_acquired_audio_quality": CD})
        assert M.measured(db, "usenet", f"b||{NAME}", 500_000_000).bit_depth == 16
        pipeline._note_measured_release({"task_id": "gone", "_acquired_audio_quality": CD})
        pipeline._note_measured_release({})
    finally:
        download_tasks.pop("song-1", None)
