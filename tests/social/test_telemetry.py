"""telemetry math: known overlaps in, known scores out"""

from __future__ import annotations

from core.social import telemetry as T


def snap(artists30=(), tracks30=(), genres30=(), artists6=(), tracks6=(), genres6=(),
         plays30=100, plays6=600):
    def period(artists, tracks, genres, plays):
        return {"minutes": 0, "play_count": plays, "unique_artists": len(artists),
                "top_artists": list(artists), "top_tracks": list(tracks),
                "top_genres": list(genres)}
    return {"period_30d": period(artists30, tracks30, genres30, plays30),
            "period_6m": period(artists6, tracks6, genres6, plays6),
            "top_albums": [], "computed_at": "2026-12-28T00:00:00Z"}


def artist(name, plays, mbid=None, genres=()):
    entry = {"name": name, "play_count": plays, "genres": list(genres)}
    if mbid:
        entry["mbid"] = mbid
    return entry


def test_identical_snapshots_match_100():
    s = snap(artists30=[artist("Alpha", 10, "mbid-a"), artist("Beta", 5)],
             genres30=[{"name": "Rock", "share": 1.0}],
             artists6=[artist("Alpha", 60, "mbid-a")],
             genres6=[{"name": "Rock", "share": 1.0}])
    assert T.taste_match(s, s) == 100.0


def test_disjoint_snapshots_match_0():
    a = snap(artists30=[artist("Alpha", 10)], genres30=[{"name": "Rock", "share": 1.0}])
    b = snap(artists30=[artist("Beta", 10)], genres30=[{"name": "Jazz", "share": 1.0}])
    assert T.taste_match(a, b) == 0.0
    assert T.taste_match(None, None) == 0.0
    assert T.taste_match({}, {}) == 0.0


def test_half_overlap_weighted_jaccard():
    # 30d only: jaccard = min sums / max sums = (10) / (10 + 10) = 0.5,
    # genres identical (cosine 1): score = 100 * (0.7*0.5 + 0.3*1.0) = 65
    a = snap(artists30=[artist("Alpha", 10), artist("Beta", 10)],
             genres30=[{"name": "Rock", "share": 1.0}])
    b = snap(artists30=[artist("Alpha", 10)],
             genres30=[{"name": "Rock", "share": 1.0}])
    assert T.taste_match(a, b) == 65.0
    breakdown = T.taste_breakdown(a, b)
    assert breakdown["shared_artists"] == ["Alpha"]
    assert breakdown["per_period"]["period_30d"]["artist_overlap"] == 0.5


def test_mbid_and_name_keys_unify():
    # same artist, one side keyed by mbid, other by name only: the mbid
    # side's key wins in its own snapshot, so a name-only twin does NOT
    # unify — but two name-only entries do (case-insensitive)
    a = snap(artists30=[artist("The Alpha Band", 10)])
    b = snap(artists30=[artist("the alpha band", 10)])
    assert T.taste_match(a, b) == 100.0 * 0.7 + 0.0  # artists match, no genres either side


def test_in_their_rotation():
    theirs = snap(artists30=[artist("Known", 9, "mbid-k"), artist("New One", 8)],
                  artists6=[artist("Older", 40), artist("New One", 30)])
    mine_library = [T.artist_key({"name": "Known", "mbid": "mbid-k"})]
    mine_played = [T.artist_key({"name": "Older"})]
    out = T.in_their_rotation(theirs, mine_library, mine_played)
    assert [a["name"] for a in out] == ["New One"]


def test_genre_lift_filters():
    mine = snap(genres30=[{"name": "Shoegaze", "share": 0.20},
                          {"name": "Rock", "share": 0.50},
                          {"name": "Rare", "share": 0.01}], plays30=100)
    baselines = {"genre_shares": {"Shoegaze": 0.02, "Rock": 0.40, "Rare": 0.001},
                 "obscurity_bands": {}}
    out = T.genre_lift(mine, baselines)
    # shoegaze: lift 10, plays 20 -> kept. rock: lift 1.25 -> dropped.
    # rare: lift 10 but plays 1 -> dropped
    assert out == [{"genre": "Shoegaze", "lift": 10.0, "plays": 20}]
    assert T.genre_lift(mine, None) == []
    assert T.genre_lift(mine, {}) == []


def test_obscurity_percentile_dict_and_list_bands():
    mine = snap(artists30=[artist("Obscure", 5, "mbid-o"), artist("Famous", 5, "mbid-f")])
    bands = {"obscurity_bands": {"mbid-o": 95, "mbid-f": 5}}
    assert T.obscurity_percentile(mine, bands) == 50.0
    rows = {"obscurity_bands": [{"mbid": "mbid-o", "percentile": 90},
                                {"mbid": "mbid-f", "percentile": 10}]}
    assert T.obscurity_percentile(mine, rows) == 50.0
    assert T.obscurity_percentile(mine, {"obscurity_bands": {}}) is None
    assert T.obscurity_percentile(mine, None) is None


def test_build_blend_interleaves_and_marks_owned():
    track = lambda title, artist_name, mbid=None: {  # noqa: E731
        "title": title, "artist": artist_name, "album": "A", "duration_ms": 1000,
        "play_count": 3, **({"recording_mbid": mbid} if mbid else {})}
    mine = snap(artists30=[artist("Shared", 10)],
                tracks30=[track("Mine1", "Shared", "r1"), track("Mine2", "Solo")])
    theirs = snap(artists30=[artist("Shared", 9)],
                  tracks30=[track("Theirs1", "Shared", "r2"), track("Mine1", "Shared", "r1")])
    owned = {"Mine1": 42}
    out = T.build_blend(mine, theirs, lambda t: owned.get(t["title"]))
    titles = [i["title"] for i in out]
    assert titles[:3] == ["Mine1", "Theirs1", "Mine2"]  # interleaved, dupe dropped
    by_title = {i["title"]: i for i in out}
    assert by_title["Mine1"]["owned"] is True
    assert by_title["Mine1"]["local_track_id"] == 42
    assert by_title["Theirs1"]["owned"] is False
    assert by_title["Theirs1"]["recording_mbid"] == "r2"
