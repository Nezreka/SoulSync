"""the library sorted into songs that belong together, and one profile's weekly
shelf of mixes from it"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest

from core.analysis import sonic, sound_groups as G
from core.analysis.features import FEEL
from core.personalized import sound_mixes as S

STYLES = ("deep house", "folk", "metal")


def _library(per_style=160, artists=20, seed=0, feel=None):
    """three styles, each its own direction in the index and its own tag.
    ids 1..n, artist ids 1..; feel: style -> {measure: z}"""
    rng = np.random.default_rng(seed)
    vecs, facts, artist, title, feels = [], {}, [], [], []
    tid = 0
    for s, style in enumerate(STYLES):
        for n in range(per_style):
            tid += 1
            v = np.zeros(6)
            v[s] = 1.0
            vecs.append(v + rng.normal(0, 0.15, 6))
            artist.append(s * artists + n % artists + 1)
            title.append(f"song {tid}")
            facts[tid] = {"ms": 200_000, "tags": {style: 1.0, "music": 0.0}, "year": 1990 + 10 * s + n % 10}
            f = np.zeros(len(FEEL))
            for k, z in (feel or {}).get(style, {}).items():
                f[list(FEEL).index(k)] = z
            feels.append(f)
    v = np.array(vecs, np.float32)
    v /= np.linalg.norm(v, axis=1, keepdims=True)
    n = len(v)
    idx = sonic.Index(np.arange(1, n + 1), v, np.full(n, 120, np.float32), [None] * n,
                      np.array(artist), title, np.array(feels, np.float32))
    return idx, facts


def test_songs_that_sound_alike_and_share_a_style_end_up_together():
    idx, facts = _library()
    groups = G.group_library(idx, facts)
    assert {g["styles"][0] for g in groups} == set(STYLES)
    for g in groups:
        tags = Counter(next(iter(facts[t]["tags"])) for t in g["songs"])
        assert len(tags) == 1
        assert g["artists"] >= G.MIN_ARTISTS
        assert max(Counter(int(idx.artist[t - 1]) for t in g["songs"]).values()) <= G.KEEP_PER_ARTIST
    assert len({g["title"] for g in groups}) == len(groups)
    assert {g["decade"] for g in groups} == {1990, 2000, 2010}


def test_a_small_library_is_not_sorted():
    idx, facts = _library(per_style=20)
    assert G.group_library(idx, facts) == []


def test_songs_that_are_not_for_a_mix_are_left_out():
    idx, facts = _library()
    for t in range(1, 30):
        facts[t]["ms"] = 20_000            # a skit
    for t in range(30, 60):
        facts[t]["tags"]["christmas"] = 0.5
    songs = {t for g in G.group_library(idx, facts) for t in g["songs"]}
    assert songs and not songs & set(range(1, 60))


def test_a_group_keeps_its_id_and_name_when_the_library_grows():
    idx, facts = _library()
    before = G.group_library(idx, facts)
    more, more_facts = _library(per_style=190, seed=4)
    # the first 160 songs of each style are the same songs as before
    old_id = {s * 190 + n + 1: s * 160 + n + 1 for s in range(3) for n in range(160)}
    more.ids = np.array([old_id.get(int(t), 10_000 + int(t)) for t in more.ids])
    more_facts = {old_id.get(t, 10_000 + t): f for t, f in more_facts.items()}
    after = G.group_library(more, more_facts, before)
    name = {g["id"]: g["title"] for g in before}
    # several groups may share a style; every old one that's still there kept its name
    kept = [g for g in after if g["id"] in name]
    assert len(kept) >= len(before) - 1 and len({g["id"] for g in after}) == len(after)
    assert all(g["title"] == name[g["id"]] for g in kept)


def _group(gid, styles, feel, size=100):
    return {"id": gid, "styles": styles, "feel": {**dict.fromkeys(G.AXES, 0.0), **feel}, "size": size, "songs": []}


def test_names_say_the_style_and_what_sets_it_apart():
    groups = [_group("a", ["house"], {"loud": 1.4, "noisy": 2.2}), _group("b", ["house"], {"loud": -1.3, "bright": -2.0}),
              _group("c", ["house"], {"tempo": 1.5, "drums": 1.5}), _group("d", ["folk"], {"loud": -0.9})]
    G.name_groups(groups)
    names = {g["id"]: g["title"] for g in groups}
    assert names["a"] == "Heavy House" and names["b"] == "Mellow House"
    assert names["c"] == "Driving House" and names["d"] == "Quiet Folk"


def test_no_two_groups_share_a_name_however_alike():
    groups = [_group(str(n), ["r&b"], {}) for n in range(40)]
    G.name_groups(groups)
    titles = [g["title"] for g in groups]
    assert len({t.casefold() for t in titles}) == 40 and all("R&B" in t for t in titles)


@pytest.mark.parametrize("raw, tags", [
    ('["Rap/Hip Hop", "Hip-Hop", "rap"]', ["hip-hop"]),
    ('["Electro", "Electronic"]', ["electro", "electronic"]),
    ('["RnB", "Funk / Soul"]', ["r&b", "funk"]),
    ("house, techno", ["house", "techno"]),
    (None, []), ('{"a": 1}', []), ("[1, null]", []),
])
def test_one_style_however_it_is_spelled(raw, tags):
    assert G._tags(raw) == tags


def test_when_the_library_is_sorted_again():
    now = datetime.now(timezone.utc)
    fresh = {"analysed": 1000, "built_at": now.isoformat()}
    old = {"analysed": 1000, "built_at": (now - timedelta(days=8)).isoformat()}
    assert G.is_due(None, G.MIN_SONGS) and not G.is_due(None, G.MIN_SONGS - 1)
    assert not G.is_due(fresh, 1100) and G.is_due(fresh, 1300)
    # a week old is due, but not when nothing new was analysed since
    assert G.is_due(old, 1010) and not G.is_due(old, 1000)


# ── one profile's shelf ─────────────────────────────────────────────────────

def _shelf_groups(n=40):
    return [{"id": f"g{i:02d}", "styles": [f"style {i // 5}"], "songs": [], "title": f"T{i}"} for i in range(n)]


def test_the_shelf_leads_with_yours_and_the_rest_take_turns():
    groups = _shelf_groups()
    score = {"g07": 3.0, "g30": 2.0, "g31": 1.0}
    one = S.choose(groups, score, "2026-w51", 1)
    assert [g["id"] for g in one[:3]] == ["g07", "g30", "g31"] and [g["yours"] for g in one[:4]] == [True] * 3 + [False]
    assert len(one) == S.SHELF and len({g["id"] for g in one}) == S.SHELF
    assert max(Counter(g["styles"][0] for g in one).values()) <= S.PER_STYLE
    assert S.choose(groups, score, "2026-w51", 1) == one               # the same all week
    two = S.choose(groups, score, "2026-w52", 1)
    assert {g["id"] for g in two[3:]} != {g["id"] for g in one[3:]}     # and new on monday
    assert {g["id"] for g in S.choose(groups, score, "2026-w51", 2)[3:]} != {g["id"] for g in one[3:]}


def test_one_favourite_band_does_not_make_a_group_yours():
    artist = {**dict.fromkeys(range(1, 31), 1), **{t: t for t in range(31, 61)}}
    band = {"songs": list(range(1, 31)) + list(range(31, 41))}
    scene = {"songs": list(range(31, 61))}
    plays = {1: 500, **dict.fromkeys(range(31, 61), 20)}
    assert S.closeness(scene, artist, plays) > S.closeness({"songs": list(range(1, 31)) + list(range(41, 51))},
                                                           artist, {1: 500})
    assert S.closeness(band, artist, {}) == 0.0


@pytest.fixture
def owned(tmp_path, monkeypatch):
    """a library of three styles, sorted, with files; artist n is 'Artist n'"""
    from database.music_database import MusicDatabase
    db = MusicDatabase(str(tmp_path / "m.db"))
    idx, facts = _library()
    with db._get_connection() as conn:
        for a in sorted(set(idx.artist.tolist())):
            conn.execute("INSERT INTO lib2_artists (id, name, name_key) VALUES (?,?,?)",
                         (a, f"Artist {a}", f"artist {a}"))
            conn.execute("INSERT INTO lib2_albums (id, title, primary_artist_id) VALUES (?,?,?)", (a, f"Album {a}", a))
            conn.execute("INSERT INTO lib2_albums (id, title, primary_artist_id) VALUES (?,?,?)",
                         (a + 500, f"Second {a}", a))
        for i, t in enumerate(idx.ids.tolist()):
            a = int(idx.artist[i])
            conn.execute("INSERT INTO lib2_tracks (id, title, album_id, duration) VALUES (?,?,?,200000)",
                         (t, f"Song {t}", a if t % 2 else a + 500))
            conn.execute("INSERT INTO lib2_track_files (track_id, path, is_primary, file_state) VALUES (?,?,1,'active')",
                         (t, f"/m/{t}.flac"))
        conn.commit()
    groups = G.group_library(idx, facts)
    db.save_curated_playlist(G.STORE_KEY, {"v": G.VERSION, "groups": groups, "analysed": 480,
                                           "built_at": datetime.now(timezone.utc).isoformat()}, 1)
    monkeypatch.setattr(G, "analysed_count", lambda _db: 480)
    monkeypatch.setattr(sonic, "get_index", lambda _db: idx)
    return db


def test_a_shelf_is_songs_you_own_spread_over_artists(owned):
    out = S.get_or_build(owned, 1)
    assert out["mixes"] and out["building"] is False
    for m in out["mixes"]:
        who = [t["artists"][0]["name"] for t in m["tracks"]]
        assert len(who) >= S.MIN_TRACKS and max(Counter(who).values()) <= S.PER_ARTIST
        assert all(a != b for a, b in zip(who, who[1:], strict=False))
        assert all(t["owned"] and t["lib2_track_id"] for t in m["tracks"])


def test_no_christmas_songs_outside_the_season(owned, monkeypatch):
    with owned._get_connection() as conn:
        conn.execute("UPDATE lib2_tracks SET title = 'Jingle Bells ' || id WHERE id % 2 = 0")
        conn.commit()

    def titles(today):
        from core.holiday_music import Policy
        monkeypatch.setattr("core.holiday_music.policy", lambda _db=None: Policy(today=today))
        return [t["name"] for m in S.generate(owned, 1) for t in m["tracks"]]
    july, december = titles(date(2026, 7, 1)), titles(date(2026, 12, 20))
    assert july and not [t for t in july if "Jingle" in t]
    assert [t for t in december if "Jingle" in t]


def test_the_shelf_is_kept_until_the_block_list_changes(owned, monkeypatch):
    first = S.get_or_build(owned, 1)
    real, calls = S.generate, []
    monkeypatch.setattr(S, "generate", lambda *a, **k: calls.append(1) or real(*a, **k))
    assert S.get_or_build(owned, 1)["mixes"] == first["mixes"] and not calls
    someone = first["mixes"][0]["tracks"][0]["artists"][0]["name"]
    owned.add_blocklist_entry(1, "artist", someone)
    again = S.get_or_build(owned, 1)
    assert calls and someone not in {t["artists"][0]["name"] for m in again["mixes"] for t in m["tracks"]}


def test_a_profiles_own_rules_hold_and_are_not_served_to_another(owned, monkeypatch):
    from core.profile_visibility import ProfileRules
    from core.radio import smart
    everything = S.get_or_build(owned, 1)
    monkeypatch.setattr(smart, "visible_to_me", lambda _db: lambda ids: {i for i in ids if i % 2})
    monkeypatch.setattr("core.profile_visibility.current_rules", lambda: ProfileRules(profile_id=1, hide_explicit=True))
    kept = S.get_or_build(owned, 1)
    ids = {t["lib2_track_id"] for m in kept["mixes"] for t in m["tracks"]}
    assert ids and all(i % 2 for i in ids)
    assert any(not t["lib2_track_id"] % 2 for m in everything["mixes"] for t in m["tracks"])


def test_what_you_play_puts_a_mix_first_and_says_why(owned):
    folk = next(g for g in G.stored(owned)["groups"] if g["styles"][0] == "folk")
    with owned._get_connection() as conn:
        for n in range(80):
            t = folk["songs"][n % 10]
            conn.execute("INSERT INTO listening_history (track_id, title, artist, played_at, lib2_track_id, profile_id) "
                         "VALUES (?,?,?,?,?,1)", (str(t), "x", "y",
                                                  (datetime.now(timezone.utc) - timedelta(days=10, minutes=n))
                                                  .replace(tzinfo=None).isoformat(" "), t))
        conn.commit()
    first = S.get_or_build(owned, 1)["mixes"][0]
    assert first["yours"] and "folk" in first["styles"]
    assert first["reason"] is None or first["reason"].startswith("Because you play Artist")


def test_a_synced_mix_renews_after_the_shelf_moved_on(owned):
    gid = G.stored(owned)["groups"][-1]["id"]
    assert S.one(owned, 1, gid)["key"] == f"sound_{gid}"
    assert S.one(owned, 1, "gone") is None


def test_the_player_lists_them_from_what_is_stored(owned, monkeypatch):
    from core.player import discovery as D
    assert D._sounds(owned, 1) == []
    out = S.get_or_build(owned, 1)
    cards = D._sounds(owned, 1)
    assert [c["name"] for c in cards] == [m["name"] for m in out["mixes"]]
    assert all(D.KEY_RE.match(c["key"]) and c["section"] == "sounds" for c in cards)
    monkeypatch.setattr("core.holiday_music.policy", lambda _db: type("P", (), {"allows_holiday": True})())
    assert D._find(owned, 1, cards[0]["key"])["name"] == cards[0]["name"]


def test_it_syncs_as_a_playlist_kind(owned):
    from core.personalized.generators import discover_shelves as DS
    from core.personalized.specs import get_registry
    from core.personalized.types import PlaylistConfig
    deps = {"database": owned, "get_current_profile_id": lambda: 1}
    variants = DS.sound_variants(deps)
    assert variants
    tracks = DS.generate_sound(deps, variants[0], PlaylistConfig(limit=10))
    assert len(tracks) == 10 and tracks[0].artist_name.startswith("Artist")
    spec = get_registry().get("sound_mix")
    assert spec.display_name(variants[0]) == DS.sound_label(variants[0]) != "Sound mix"
