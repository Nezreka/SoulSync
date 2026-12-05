"""#2308: a mirrored playlist's tracks were read once and only an automation
the user built read them again, so songs added on Spotify later never
arrived. a built-in daily refresh reads every mirror, spaced out for the
readers that have no limiter of their own, and the public Spotify fetch
says which entries it can't use instead of dropping them silently."""
import logging

from core.automation.handlers import refresh_mirrored as RM


def test_a_daily_refresh_of_every_mirror_is_built_in():
    from core.automation_engine import SYSTEM_AUTOMATIONS
    spec = next(s for s in SYSTEM_AUTOMATIONS if s["action_type"] == "refresh_mirrored")
    assert spec["trigger_type"] == "schedule"
    assert spec["trigger_config"] == {"interval": 24, "unit": "hours"}
    assert spec["action_config"] == {"all": True, "all_profiles": True}
    assert spec.get("initial_delay")          # off the boot path


class _Clock:
    def __init__(self):
        self.now = 100.0
        self.slept = []

    def clock(self):
        return self.now

    def sleep(self, s):
        self.slept.append(round(s, 2))
        self.now += s


def _clocked(monkeypatch):
    c = _Clock()
    monkeypatch.setattr(RM, "_clock", c.clock)
    monkeypatch.setattr(RM, "_sleep", c.sleep)
    return c


def test_two_reads_of_the_public_spotify_page_are_spaced(monkeypatch):
    c = _clocked(monkeypatch)
    last = {}
    RM._pace("spotify_public", last)
    c.now += 1.0
    RM._pace("spotify_public", last)
    assert c.slept == [2.0]


def test_other_sources_dont_wait_on_each_other(monkeypatch):
    c = _clocked(monkeypatch)
    last = {}
    RM._pace("spotify_public", last)
    RM._pace("youtube", last)
    assert c.slept == []


def test_sources_with_their_own_limiter_get_no_extra_wait(monkeypatch):
    c = _clocked(monkeypatch)
    last = {}
    for source in ("spotify", "deezer", "tidal", "spotify", "deezer", "tidal"):
        RM._pace(source, last)
    assert c.slept == []


def test_the_refresh_loop_spaces_its_reads(monkeypatch):
    c = _clocked(monkeypatch)
    monkeypatch.setattr(RM, "has_upstream", lambda pl: True)
    read = []
    monkeypatch.setattr(RM, "_fetch_detail", lambda source, sid, pl, deps, aid: read.append((source, c.now)) or None)

    class _Deps:
        def update_progress(self, *a, **k):
            pass
    pls = [{"name": n, "source": "spotify_public", "source_playlist_id": n} for n in "abc"]
    RM._refresh_playlists(pls, None, _Deps(), None, True)
    times = [t for _s, t in read]
    assert len(times) == 3 and all(b - a >= 3.0 for a, b in zip(times, times[1:]))


def test_the_public_fetch_names_what_it_drops(caplog):
    from core import spotify_public_api as API

    class _Client:
        def playlist(self, pid, limit=1):
            return {"name": "Lounge", "owner": {"display_name": "k"}}

        def playlist_items(self, pid):
            return {"items": [
                {"track": {"id": "1", "name": "Kept", "artists": [{"name": "A"}]}},
                {"track": None},
                {"is_local": True, "track": {"id": None, "name": "Home Demo", "artists": [{"name": "Me"}]}},
            ], "next": None}

    API.logger.addHandler(caplog.handler)
    try:
        with caplog.at_level(logging.WARNING):
            out = API.fetch_public_playlist_full("pid", client_factory=_Client)
    finally:
        API.logger.removeHandler(caplog.handler)
    assert [t["name"] for t in out["tracks"]] == ["Kept"]
    said = " ".join(r.getMessage() for r in caplog.records)
    assert "2 of its entries" in said
    assert "Me - Home Demo (a local file" in said
    assert "returned empty" in said
