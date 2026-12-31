"""The music release calendar: the catalogue's releases and the MusicBrainz
sweep's, in a window of days, each saying where it stands for you."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from core.library2 import release_sweep
from core.library2.release_calendar import read_window

TODAY = date(2026, 12, 1)
DRAKE_MBID = "9fff2f8a-21e6-47de-a2b8-7f449929d43f"


def _album(conn, title, day, *, artist=1, kind="album", monitored=0, origin="discography", rg=None):
    cur = conn.execute(
        "INSERT INTO lib2_albums (primary_artist_id, title, album_type, release_date, origin, monitored, "
        "musicbrainz_release_group_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (artist, title, kind, day, origin, monitored, rg))
    return cur.lastrowid


@pytest.fixture
def cal(imported_conn):
    c = imported_conn
    c.execute("UPDATE lib2_albums SET release_date='2026-11-25' WHERE title='Views'")      # owned
    _album(c, "Wanted EP", "2026-12-05", kind="ep", monitored=1)
    _album(c, "Upcoming LP", "2026-12-20")
    _album(c, "Out Missing", "2026-11-20")
    _album(c, "Upcoming LP", "2026-12-20")                 # a second edition, same day
    _album(c, "Year Only", "2026")                         # can't be put on a day
    _album(c, "Best Of", "2026-12-02", kind="compilation")  # not a release to wait for
    _album(c, "Wizkid Solo", "2026-12-03", artist=2)        # an artist you have nothing by
    c.commit()
    return c


def _states(out):
    return {(r["title"], r["date"]): r["state"] for r in out["releases"]}


def test_each_release_says_where_it_stands(cal):
    out = read_window(cal, start="2026-11-15", days=45, today=TODAY)
    assert _states(out) == {
        ("Out Missing", "2026-11-20"): "missing",
        ("Views", "2026-11-25"): "owned",
        ("Wanted EP", "2026-12-05"): "wanted",
        ("Upcoming LP", "2026-12-20"): "upcoming",
    }
    assert [r["date"] for r in out["releases"]] == sorted(r["date"] for r in out["releases"])
    assert out["counts"] == {"missing": 1, "owned": 1, "wanted": 1, "upcoming": 1}
    assert (out["start"], out["end"], out["days"]) == ("2026-11-15", "2026-12-29", 45)


def test_the_window_is_the_window(cal):
    out = read_window(cal, start="2026-12-01", days=7, today=TODAY)
    assert [r["title"] for r in out["releases"]] == ["Wanted EP"]
    # a nonsense start is today, and the span is capped
    out = read_window(cal, start="soon", days=99999, today=TODAY)
    assert out["start"] == "2026-12-01" and out["days"] == 400


def test_watchlist_is_only_watched_artists(cal):
    assert read_window(cal, start="2026-11-15", days=45, scope="watchlist", today=TODAY)["total"] == 0
    cal.execute("UPDATE lib2_artists SET monitored=1 WHERE id=1")
    cal.commit()
    out = read_window(cal, start="2026-11-15", days=45, scope="watchlist", today=TODAY)
    assert out["total"] == 4 and all(r["on_watchlist"] for r in out["releases"])


def _sweep_rows(conn, rows):
    release_sweep.ensure_table(conn)
    conn.executemany(
        "INSERT INTO music_release_calendar VALUES (?, ?, ?, ?, NULL, ?, '2026-12-01T00:00:00+00:00')", rows)
    conn.commit()


def test_the_sweep_adds_what_the_catalogue_hasnt_seen(cal):
    cal.execute("UPDATE lib2_artists SET musicbrainz_id=? WHERE id=1", (DRAKE_MBID,))
    rg_known = "11111111-1111-1111-1111-111111111111"
    _album(cal, "Known Elsewhere", "2026-12-10", rg=rg_known)
    cal.commit()
    _sweep_rows(cal, [
        ("22222222-2222-2222-2222-222222222222", DRAKE_MBID, "Brand New", "album", "2026-12-30"),
        ("33333333-3333-3333-3333-333333333333", DRAKE_MBID, "Upcoming LP (Deluxe)", "album", "2026-12-21"),
        (rg_known, DRAKE_MBID, "Known Elsewhere", "album", "2026-12-11"),
        ("44444444-4444-4444-4444-444444444444", DRAKE_MBID, "Old News", "single", "2026-11-18"),
        ("55555555-5555-5555-5555-555555555555", "00000000-0000-0000-0000-000000000000", "Stranger", "album", "2026-12-12"),
    ])
    out = read_window(cal, start="2026-11-15", days=60, today=TODAY)
    swept = {r["title"]: r for r in out["releases"] if str(r["id"]).startswith("mb-")}
    # "Upcoming LP (Deluxe)" is the catalogue's Upcoming LP; the release group
    # the catalogue has is shown once, as the catalogue's; a stranger never
    assert set(swept) == {"Brand New", "Old News"}
    assert swept["Brand New"]["state"] == "upcoming" and swept["Old News"]["state"] == "missing"
    assert swept["Brand New"]["artist_name"] == "Drake"
    assert swept["Brand New"]["image_url"].endswith("/release-group/22222222-2222-2222-2222-222222222222/front-250")
    assert [r["title"] for r in out["releases"]].count("Known Elsewhere") == 1


def test_the_sweep_only_shows_artists_that_are_yours(cal):
    # artist 2 is in the catalogue but you have nothing by them and don't
    # watch them: their announced release is someone else's business (an own
    # library profile must never see the admin's artists this way)
    wiz = "66666666-6666-6666-6666-666666666666"
    cal.execute("UPDATE lib2_artists SET musicbrainz_id=? WHERE id=1", (DRAKE_MBID,))
    cal.execute("UPDATE lib2_artists SET musicbrainz_id=? WHERE id=2", (wiz,))
    cal.commit()
    _sweep_rows(cal, [
        ("77777777-7777-7777-7777-777777777777", DRAKE_MBID, "Mine", "album", "2026-12-12"),
        ("88888888-8888-8888-8888-888888888888", wiz, "Not Mine", "album", "2026-12-12"),
    ])
    titles = {r["title"] for r in read_window(cal, start="2026-12-01", days=30, today=TODAY)["releases"]}
    assert "Mine" in titles and "Not Mine" not in titles


# ── the sweep ────────────────────────────────────────────────────────────────

class _Client:
    def __init__(self, pages, fail_on=()):
        self.pages, self.fail_on, self.calls = pages, set(fail_on), []

    def search_release_groups_by_artists(self, batch, first, last, *, limit=100, offset=0):
        self.calls.append((tuple(batch), first, last, offset))
        if len(self.calls) in self.fail_on:
            raise RuntimeError("musicbrainz busy")
        return self.pages.get((batch[0], offset), {"count": 0, "release-groups": []})


def _rg(rid, title, day, artist, kind="Album", secondary=()):
    return {"id": rid, "title": title, "first-release-date": day, "primary-type": kind,
            "secondary-types": list(secondary), "artist-credit": [{"artist": {"id": artist}}]}


@pytest.fixture
def mine(imported_conn, monkeypatch):
    ids = [f"{i:08d}-0000-0000-0000-000000000000" for i in range(45)]
    monkeypatch.setattr(release_sweep, "artists_to_sweep", lambda conn: ids)
    return imported_conn, ids


def test_the_sweep_batches_pages_and_keeps_only_dated_releases(mine):
    conn, ids = mine
    first, second = ids[0], ids[40]
    client = _Client({
        (first, 0): {"count": 3, "release-groups": [
            _rg("a1", "Real", "2026-12-12", first),
            _rg("a2", "Year", "2026", first),
            _rg("a3", "Mix", "2026-11-11", first, secondary=["DJ-mix"])]},
        (first, 3): {"count": 3, "release-groups": []},
        (second, 0): {"count": 1, "release-groups": [_rg("b1", "Guest spot", "2026-12-13", "x-not-ours")]},
    })
    out = release_sweep.sweep(conn, client, today=TODAY)
    assert out == {"artists": 45, "batches": 2, "answered": 2, "releases": 1, "complete": True}
    assert [len(c[0]) for c in client.calls[:1]] == [40]
    assert client.calls[0][1:3] == ("2026-09-02", "2027-03-01")
    assert [tuple(r) for r in conn.execute("SELECT release_group_mbid, title FROM music_release_calendar")] == [("a1", "Real")]
    assert not release_sweep.is_stale(conn)


def test_a_sweep_that_cant_finish_keeps_the_last_ones(mine):
    conn, ids = mine
    release_sweep.sweep(conn, _Client({(ids[0], 0): {"count": 1, "release-groups": [
        _rg("old", "Kept", "2026-12-12", ids[0])]}}), today=TODAY)
    swept_at = release_sweep.status(conn)["swept_at"]
    out = release_sweep.sweep(conn, _Client({}, fail_on={1}), today=TODAY)
    assert out["complete"] is False
    assert [r[0] for r in conn.execute("SELECT title FROM music_release_calendar")] == ["Kept"]
    st = release_sweep.status(conn)
    assert st["swept_at"] == swept_at and "busy" in st["last_error"]


def _lb(rid, title, day, *artists, kind="Album", secondary=None):
    return {"release_group_mbid": rid, "release_name": title, "release_date": day, "artist_mbids": list(artists),
            "release_group_primary_type": kind, "release_group_secondary_type": secondary}


def test_everybodys_list_is_asked_first_and_the_batches_once_a_week(mine, monkeypatch):
    conn, ids = mine
    lists = [[_lb("L1", "Announced", "2027-01-15", "x-somebody", ids[3].upper()),
              _lb("L2", "Not yours", "2026-12-10", "x-somebody"),
              _lb("L3", "A mix", "2026-12-10", ids[0], secondary="DJ-mix"),
              _lb("L4", "Far away", "2027-08-01", ids[0]),
              _lb("L5", "Live", "2026-12-20", ids[1], kind="EP", secondary="Live")]]
    monkeypatch.setattr("core.listenbrainz_public.fresh_releases", lambda days: lists[-1])
    client = _Client({(ids[0], 0): {"count": 1, "release-groups": [_rg("m1", "Only there", "2026-12-12", ids[0])]}})
    kept = lambda: {r[0]: tuple(r[1:]) for r in conn.execute(  # noqa: E731
        "SELECT release_group_mbid, title, artist_mbid, primary_type, secondary_types, release_date "
        "FROM music_release_calendar")}
    assert release_sweep.sweep(conn, client, today=TODAY)["releases"] == 3
    assert set(kept()) == {"l1", "l5", "m1"} and len(client.calls) == 2
    assert kept()["l5"] == ("Live", ids[1], "ep", "live", "2026-12-20")

    # the next day: one request, a moved date is moved, and what only MusicBrainz knew stays
    lists.append([_lb("L1", "Announced", "2027-02-01", ids[3])])
    out = release_sweep.sweep(conn, client, today=TODAY)
    assert out["complete"] and out["batches"] == 0 and len(client.calls) == 2
    assert kept()["l1"][-1] == "2027-02-01" and "m1" in kept()

    # an artist that isn't yours any more takes their releases along
    monkeypatch.setattr(release_sweep, "artists_to_sweep", lambda c: ids[1:])
    release_sweep.sweep(conn, client, today=TODAY)
    assert "m1" not in kept() and "l5" in kept()

    # a week later the batches are asked again. they fail: the list still counts
    release_sweep._set_meta(conn, "batches_at", "2020-01-01T00:00:00+00:00")
    out = release_sweep.sweep(conn, _Client({}, fail_on={1, 2}), today=TODAY)
    assert out["complete"] is False
    st = release_sweep.status(conn)
    assert st["last_error"] is None and not release_sweep.is_stale(conn) and "l1" in kept()


def test_stale_after_a_day(imported_conn):
    conn = imported_conn
    assert release_sweep.is_stale(conn)
    release_sweep.ensure_table(conn)
    now = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
    release_sweep._set_meta(conn, "swept_at", (now - timedelta(hours=2)).isoformat())
    assert not release_sweep.is_stale(conn, now)
    release_sweep._set_meta(conn, "swept_at", (now - timedelta(hours=30)).isoformat())
    assert release_sweep.is_stale(conn, now)


def test_never_two_sweeps_at_once(monkeypatch):
    monkeypatch.setitem(release_sweep._running, "on", True)
    assert release_sweep.start_if_stale(lambda: pytest.fail("asked"), lambda: None, force=True) is False
