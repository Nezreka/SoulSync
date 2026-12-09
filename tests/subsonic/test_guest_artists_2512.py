"""#2512: an artist credited only on songs (a guest, a collab partner) is a
real artist in music apps: info, picture and top songs answer, the artist
list and search find them, top songs are only the songs credited to them,
and once they have an album of their own the collab stays on their page."""
from tests.subsonic.test_api import body, call, env, db, key, L  # noqa: F401 - fixtures


def _setup(env):
    pid, _ = env.profile()
    creds = key(env.app(pid))
    bm = env._x("INSERT INTO lib2_artists (name) VALUES (?)", ("BABYMETAL %s" % env.tag,))
    ec = env._x("INSERT INTO lib2_artists (name) VALUES (?)", ("Electric Callboy %s" % env.tag,))
    env.lib2["lib2_artists"] += [bm, ec]
    single = env._x("INSERT INTO lib2_albums (primary_artist_id, title, year, album_type) VALUES (?, ?, 2024, 'single')",
                    (bm, "RATATATA %s" % env.tag))
    env.lib2["lib2_albums"].append(single)
    tid, _ = env.track("RATATATA %s" % env.tag, album=single)
    solo, _ = env.track("Solo %s" % env.tag, album=single)
    env._x("INSERT INTO lib2_track_artists (track_id, artist_id, role, position) VALUES (?, ?, 'primary', 0)", (tid, bm))
    env._x("INSERT INTO lib2_track_artists (track_id, artist_id, role, position) VALUES (?, ?, 'primary', 1)", (tid, ec))
    env._x("INSERT INTO lib2_track_artists (track_id, artist_id, role, position) VALUES (?, ?, 'primary', 0)", (solo, bm))
    L.forget_snapshots()
    return creds, bm, ec, single, tid, solo


def _cleanup(env, *tids):
    for t in tids:
        env._x("DELETE FROM lib2_track_artists WHERE track_id = ?", (t,))


def test_a_guest_answers_info_and_top_songs(env):
    creds, bm, ec, single, tid, solo = _setup(env)
    ec_id = L.sid(L.ARTIST, ec)
    try:
        for m in ("getArtistInfo", "getArtistInfo2"):
            assert "error" not in body(call(m, creds, id=ec_id)), m
        top = body(call("getTopSongs", creds, id=ec_id))["topSongs"]["song"]
        # only the song credited to them, never the whole single
        assert [s["id"] for s in top] == [L.sid(L.TRACK, tid)]
        by_name = body(call("getTopSongs", creds, artist="Electric Callboy %s" % env.tag))["topSongs"]["song"]
        assert [s["id"] for s in by_name] == [L.sid(L.TRACK, tid)]
    finally:
        _cleanup(env, tid, solo)


def test_a_guest_is_in_the_artist_list_and_search(env):
    creds, bm, ec, single, tid, solo = _setup(env)
    try:
        idx = body(call("getArtists", creds))["artists"]["index"]
        names = [a["name"] for g in idx for a in g["artist"] if env.tag in a["name"]]
        assert sorted(names) == sorted(["BABYMETAL %s" % env.tag, "Electric Callboy %s" % env.tag])
        s = body(call("search3", creds, query="Electric Callboy %s" % env.tag))["searchResult3"]
        assert [a["name"] for a in s.get("artist", [])] == ["Electric Callboy %s" % env.tag]
    finally:
        _cleanup(env, tid, solo)


def test_an_album_artists_top_songs_are_unchanged(env):
    creds, bm, ec, single, tid, solo = _setup(env)
    try:
        top = body(call("getTopSongs", creds, id=L.sid(L.ARTIST, bm)))["topSongs"]["song"]
        assert sorted(s["id"] for s in top) == sorted([L.sid(L.TRACK, tid), L.sid(L.TRACK, solo)])
    finally:
        _cleanup(env, tid, solo)


def test_the_collab_stays_on_their_page_once_they_have_their_own_album(env):
    creds, bm, ec, single, tid, solo = _setup(env)
    own = env._x("INSERT INTO lib2_albums (primary_artist_id, title, year) VALUES (?, ?, 2022)",
                 (ec, "TEKKNO %s" % env.tag))
    env.lib2["lib2_albums"].append(own)
    own_tid, _ = env.track("Pump It %s" % env.tag, album=own)
    L.forget_snapshots()
    try:
        art = body(call("getArtist", creds, id=L.sid(L.ARTIST, ec)))["artist"]
        assert [a["name"] for a in art["album"]] == ["TEKKNO %s" % env.tag, "RATATATA %s" % env.tag]
        assert art["albumCount"] == 2
    finally:
        _cleanup(env, tid, solo)


def test_a_guest_only_on_a_song_with_no_file_is_not_listed(env):
    """the snapshot's own rule: a song this profile can't play (no file in
    its library) doesn't make its guest an artist the profile can see"""
    creds, bm, ec, single, tid, solo = _setup(env)
    ghost = env._x("INSERT INTO lib2_artists (name) VALUES (?)", ("Ghost Guest %s" % env.tag,))
    env.lib2["lib2_artists"].append(ghost)
    nofile, _ = env.track("No File %s" % env.tag, album=single, path=False)
    env._x("INSERT INTO lib2_track_artists (track_id, artist_id, role, position) VALUES (?, ?, 'primary', 1)",
           (nofile, ghost))
    L.forget_snapshots()
    try:
        idx = body(call("getArtists", creds))["artists"]["index"]
        names = [a["name"] for g in idx for a in g["artist"] if env.tag in a["name"]]
        assert "Ghost Guest %s" % env.tag not in names
        r = body(call("getArtistInfo2", creds, id=L.sid(L.ARTIST, ghost)))
        assert r.get("error", {}).get("code") == 70
    finally:
        _cleanup(env, tid, solo, nofile)


def test_the_artist_list_reads_the_snapshot_once_not_per_artist(env, monkeypatch):
    """getArtists with many artists: one snapshot read for the list, not one
    or two per artist (each read is a query, and a scan can swap snapshots
    mid-request)"""
    creds, bm, ec, single, tid, solo = _setup(env)
    extra = []
    for i in range(12):
        ar = env._x("INSERT INTO lib2_artists (name) VALUES (?)", ("Many %d %s" % (i, env.tag),))
        env.lib2["lib2_artists"].append(ar)
        al = env._x("INSERT INTO lib2_albums (primary_artist_id, title, year) VALUES (?, ?, 2020)",
                    (ar, "Many Album %d %s" % (i, env.tag)))
        env.lib2["lib2_albums"].append(al)
        t, _ = env.track("Many Song %d %s" % (i, env.tag), album=al)
        extra.append(t)
    L.forget_snapshots()
    reads = []
    real = L.snapshot

    def counting(*a, **k):
        reads.append(1)
        return real(*a, **k)

    monkeypatch.setattr(L, "snapshot", counting)
    try:
        body(call("getArtists", creds))
        assert len(reads) < 6, len(reads)
    finally:
        _cleanup(env, tid, solo, *extra)


def test_an_unknown_artist_is_still_not_found(env):
    creds, *_rest = _setup(env)
    try:
        r = body(call("getArtistInfo2", creds, id=L.sid(L.ARTIST, 987654321)))
        assert r.get("error", {}).get("code") == 70
    finally:
        _cleanup(env, *_rest[3:])


def test_a_guest_has_a_picture(env):
    creds, bm, ec, single, tid, solo = _setup(env)
    from PIL import Image

    from core.library2 import artwork as A
    try:
        f = A.artwork_file(env.db, "artist", ec)
        f.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (8, 8), (200, 0, 0)).save(str(f), "JPEG")
        cov = call("getCoverArt", creds, id=L.sid(L.ARTIST, ec))
        assert "image" in cov.content_type
    finally:
        _cleanup(env, tid, solo)
