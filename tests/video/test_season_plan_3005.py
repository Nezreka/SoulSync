"""#3005 (Thibs): Grab season never looked for a season pack.

it went episode by episode on purpose (SeadogsBooty didn't want packs), from
before there was a season pack preference (#2345). the wishlist followed the
preference, the two Grab season buttons (the show page's in video-grab.js, the
get modal's in video-download-view.js) didn't. now the server answers what to
ask for first and both do that.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from flask import Flask

from core.video.season_plan import season_plan

PACK_FIRST, EPISODES_FIRST = ["pack", "episodes"], ["episodes", "pack"]


@pytest.mark.parametrize("mode, missing, more, plan", [
    ("prefer_packs", 3, {}, PACK_FIRST),
    ("prefer_packs", 2, {}, EPISODES_FIRST),                     # under the minimum
    ("prefer_packs", 8, {"airing": True}, EPISODES_FIRST),       # no pack can exist yet
    ("prefer_packs", 8, {"series_type": "daily"}, EPISODES_FIRST),
    ("prefer_packs", 8, {"series_type": "anime"}, EPISODES_FIRST),
    ("prefer_episodes", 8, {}, EPISODES_FIRST),
    ("packs_only", 8, {}, ["pack"]),
    ("packs_only", 1, {}, EPISODES_FIRST),                       # one episode is no pack
    ("episodes_only", 8, {}, ["episodes"]),
    ("", 8, {}, EPISODES_FIRST),
])
def test_the_plan_follows_the_preference(mode, missing, more, plan):
    assert season_plan(mode, missing, 3, **more) == plan


def test_a_minimum_of_one_is_still_two():
    """like the wishlist: a pack for one missing episode is the whole season again"""
    assert season_plan("prefer_packs", 1, 1) == EPISODES_FIRST
    assert season_plan("prefer_packs", 2, 1) == PACK_FIRST


# ── the route ────────────────────────────────────────────────────────────────

@pytest.fixture()
def ask(tmp_path, monkeypatch):
    import api.video as videoapi
    import core.video.sources as sources
    from database.video_database import VideoDatabase
    monkeypatch.setattr(sources, "resolve_video_server", lambda: "plex")
    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    monkeypatch.setattr(videoapi, "_video_db", db)
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    client = app.test_client()

    def call(**args):
        res = client.get("/api/video/downloads/season-plan", query_string={
            "title": "Some Show", "tmdb_id": 77, "missing": 8, "last_air": "2019-05-01", **args})
        assert res.status_code == 200, res.data
        return res.get_json()["plan"]
    call.db = db
    return call


def test_the_quality_profile_decides(ask):
    from core.video import quality_profile as qp
    assert ask() == PACK_FIRST, "prefer packs is the default"
    prof = qp.load(ask.db)
    for mode, plan in (("prefer_episodes", EPISODES_FIRST), ("packs_only", ["pack"]),
                       ("episodes_only", ["episodes"])):
        qp.save(ask.db, {**prof, "season_pack_preference": mode})
        assert ask() == plan, mode
    qp.save(ask.db, {**prof, "season_pack_min_missing": 9})
    assert ask() == EPISODES_FIRST
    assert ask(missing=9) == PACK_FIRST


def test_the_show_itself_wins_over_its_profile(ask):
    sid = ask.db.upsert_show_tree("plex", {"server_id": "s1", "title": "Some Show", "tmdb_id": 77, "seasons": []})
    assert ask.db.set_title_overrides("show", sid, pack_preference="episodes_only")
    assert ask() == ["episodes"]
    # the show page names it by its library id
    assert ask(tmdb_id="", media_id=sid, media_source="library") == ["episodes"]


def test_a_season_that_still_airs_goes_by_episode(ask):
    from datetime import date, timedelta
    assert ask(last_air=(date.today() + timedelta(days=7)).isoformat()) == EPISODES_FIRST
    assert ask(last_air="") == PACK_FIRST, "unknown counts as aired, the episodes come after"


def test_nonsense_is_an_answer_not_an_error(ask):
    assert ask(missing="x", tmdb_id="abc", media_id="--", media_source="library") == EPISODES_FIRST


# ── both buttons, driven in node ─────────────────────────────────────────────

def _node():
    for candidate in ("node", "/mnt/c/Program Files/nodejs/node.exe"):
        if shutil.which(candidate) or Path(candidate).exists():
            return candidate
    return None


def _run(script):
    out = subprocess.run([_node(), "-e", script], capture_output=True, text=True, timeout=120, encoding="utf-8")
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip())


_PAGE = r"""
const src = require('fs').readFileSync('webui/static/video/video-grab.js', 'utf8');
async function run(plan, has, extra) {
  const calls = [], states = {};
  global.window = {}; global.document = { dispatchEvent() {} }; global.CustomEvent = function () {};
  global.fetch = (url, opt) => {
    const body = opt && opt.body ? JSON.parse(opt.body) : null;
    const reply = (x) => Promise.resolve({ ok: x !== null, json: () => Promise.resolve(x) });
    if (url.includes('/season-plan')) { calls.push('plan?' + url.split('?')[1]); return reply(plan && { plan }); }
    if (url.includes('/downloads/config')) return reply({ download_mode: 'hybrid', hybrid_order: ['soulseek', 'usenet', 'torrent'] });
    if (url.includes('/search/start')) {
      calls.push(body.scope + ':' + body.source);
      const hit = [{ accepted: true, username: 'x', title: 'S', is_season_pack: body.scope === 'season' }];
      return reply({ results: has.includes(body.scope + ':' + body.source) || has.includes(body.scope) ? hit : [] });
    }
    if (url.includes('/downloads/grab')) { calls.push('grab ' + body.search_ctx.scope); return reply({ ok: true, id: 1 }); }
    return reply({});
  };
  eval(src);
  const res = await global.window.VideoGrab.season({ title: 'Show', season: 1, episodes: [1, 2, 3], tmdbId: 77,
    lastAir: '2019-05-01', ...extra }, (en, s) => { states[en] = s; });
  return { res, calls, states };
}
(async () => console.log(JSON.stringify(await run(%s))))();
"""


def _page(plan, has, **extra):
    return _run(_PAGE % ", ".join(json.dumps(x) for x in (plan, has, extra)))


needs_node = pytest.mark.skipif(_node() is None, reason="node not available")


@needs_node
def test_the_page_grabs_the_pack_first():
    d = _page(PACK_FIRST, ["season:usenet", "episode"])
    assert d["res"] == {"grabbed": 3, "total": 3, "missed": [], "pack": True}
    assert d["calls"][0] == "plan?title=Show&missing=3&last_air=2019-05-01&tmdb_id=77"
    assert d["calls"][1:] == ["season:usenet", "grab season"], "no episode was searched"
    assert set(d["states"].values()) == {"grabbing"}


@needs_node
def test_the_page_asks_every_pack_source():
    d = _page(PACK_FIRST, ["season:torrent"])
    assert d["calls"][1:] == ["season:usenet", "season:torrent", "grab season"]


@needs_node
def test_the_page_falls_back_to_the_episodes():
    d = _page(PACK_FIRST, ["episode"], wholeSeason=True)
    assert d["res"]["grabbed"] == 3 and not d["res"]["pack"]
    # and doesn't look for the pack a second time when those have nothing either
    d = _page(PACK_FIRST, [], wholeSeason=True)
    assert d["res"]["missed"] == [1, 2, 3]
    assert d["calls"].count("season:usenet") == 1
    assert set(d["states"].values()) == {"none"}


@needs_node
def test_packs_only_and_episodes_only_mean_it():
    d = _page(["pack"], ["episode"])
    assert d["res"]["missed"] == [1, 2, 3], "all three go on the wishlist"
    assert not [c for c in d["calls"] if c.startswith("episode")]
    d = _page(["episodes"], ["season"], wholeSeason=True)
    assert d["res"]["missed"] == [1, 2, 3]
    assert not [c for c in d["calls"] if c.startswith("season")]


@needs_node
def test_without_an_answer_the_page_does_what_it_did():
    d = _page(None, ["season"], wholeSeason=True)
    assert d["res"]["pack"], "the episodes first, then the pack (#2368)"
    assert d["calls"][1].startswith("episode:")


_MODAL = r"""
const src = require('fs').readFileSync('webui/static/video/video-download-view.js', 'utf8');
const cut = (a, b) => src.slice(src.indexOf(a), src.indexOf(b, src.indexOf(a)));
const body = cut('function grabSeasonPack(', 'function grabSeasonPackFrom(') + cut('function grabSeason(', '// is this download for the show');
async function run(plan, has) {
  const calls = [], rows = {};
  const btn = { disabled: false, textContent: 'Grab season' };
  let asked = null;
  const env = {
    SRC_META: { soulseek: 1, usenet: 1, torrent: 1 }, toast: (t) => calls.push('say ' + t),
    epSearching: (el) => { rows[el] = 'searching'; }, epTrack: (el, id) => { rows[el] = 'track ' + id; },
    epNoRelease: (el) => { rows[el] = 'none'; }, _epEl: (c, sn, en) => en,
    grabSeasonPackFrom: (c, st, sn, s) => { calls.push('season:' + s); return Promise.resolve(has.includes('season:' + s) ? { ok: true, id: 9 } : { ok: false }); },
    autoGrabEpisode: (c, st, sn, en, s) => { calls.push('episode'); const ok = has.includes('episode'); rows[en] = ok ? 'track 1' : 'none'; return Promise.resolve({ ok }); },
    wishlistMissed: (st, sn, m) => { calls.push('wish ' + m.join()); return Promise.resolve(m.length > 0); },
    document: { dispatchEvent() {} }, CustomEvent: function () {},
    window: { VideoGrab: { seasonPlan: (o) => { asked = o; return Promise.resolve(plan); } } },
  };
  const f = new Function(...Object.keys(env), body + '; return grabSeason;')(...Object.values(env));
  const st = { title: 'Show', tvId: 77, mediaId: 5, mediaSource: 'library', year: 2019, sources: ['soulseek', 'usenet', 'torrent'],
    epMeta: { '1_1': { state: 'missing', air_date: '2019-04-01' }, '1_2': { state: 'missing', air_date: '2019-05-01' }, '2_1': { state: 'owned', air_date: '2024-01-01' } } };
  f({ querySelector: (q) => q.includes('season-grab') ? btn : null }, st, 1);
  await new Promise((r) => setTimeout(r, 60));
  return { calls, rows, btn, asked };
}
(async () => console.log(JSON.stringify(await run(%s))))();
"""


def _modal(plan, has):
    d = _run(_MODAL % ", ".join(json.dumps(x) for x in (plan, has)))
    assert d["btn"] == {"disabled": False, "textContent": "Grab season"}, "the button came back"
    return d


@needs_node
def test_the_modal_follows_the_same_plan():
    d = _modal(PACK_FIRST, ["season:torrent", "episode"])
    assert d["asked"] == {"title": "Show", "missing": 2, "lastAir": "2019-05-01", "mediaId": 5,
                          "mediaSource": "library", "tmdbId": 77, "year": 2019}
    assert d["calls"] == ["season:usenet", "season:torrent", "say Grabbing season 1 as one pack"]
    assert d["rows"] == {"1": "track 9", "2": "track 9"}

    d = _modal(PACK_FIRST, [])
    assert d["calls"].count("season:usenet") == 1 and d["calls"].count("episode") == 2
    assert "wish 1,2" in d["calls"]

    d = _modal(["pack"], ["episode"])
    assert "episode" not in d["calls"] and "wish 1,2" in d["calls"]
    assert d["rows"] == {"1": "none", "2": "none"}

    d = _modal(["episodes"], ["season:usenet"])
    assert "season:usenet" not in d["calls"] and "wish 1,2" in d["calls"]

    d = _modal(EPISODES_FIRST, ["season:usenet"])
    assert d["calls"].index("episode") < d["calls"].index("season:usenet")
    assert d["rows"] == {"1": "track 9", "2": "track 9"}
