"""ratings and reviews: half stars on anything, one rating for music whichever
app set it, reviews with replies/reactions/helpful, who may do what, the
"rate it?" question, the Home row, and the notifications"""

from __future__ import annotations

import sqlite3

import pytest
from flask import Flask

import api.player as player_api
import api.player_reviews as reviews_api
import api.player_social as social_api
from core.player import notes, notifications, ratings, reviews, social


@pytest.fixture
def db(tmp_path):
    from database.player_database import PlayerDatabase
    return PlayerDatabase(str(tmp_path / "player.db"))


class _MusicDb:
    """like MusicDatabase: _get_connection hands back a connection (a
    context manager that commits, and something to close)"""

    def __init__(self, path):
        self.database_path = path

    def _get_connection(self):
        conn = sqlite3.connect(self.database_path, timeout=30)
        conn.row_factory = sqlite3.Row
        return conn


@pytest.fixture
def mdb(tmp_path):
    """a music db with what ratings and the taste read: lib2 albums, songs,
    artists and the music apps' ratings table"""
    m = _MusicDb(str(tmp_path / "music.db"))
    with m._get_connection() as conn:
        conn.executescript("""
            CREATE TABLE lib2_artists (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE lib2_albums (id INTEGER PRIMARY KEY, title TEXT, primary_artist_id INTEGER,
                                      image_url TEXT, explicit INTEGER);
            CREATE TABLE lib2_tracks (id INTEGER PRIMARY KEY, album_id INTEGER, title TEXT, explicit INTEGER);
            INSERT INTO lib2_artists VALUES (1, 'Low'), (2, 'Loud');
            INSERT INTO lib2_albums VALUES (10, 'Things We Lost', 1, NULL, 0), (20, 'Noise', 2, NULL, 1);
            INSERT INTO lib2_tracks VALUES (100, 10, 'Laser Beam', 0), (200, 20, 'Bang', 1);
        """)
        from core.subsonic import store
        store.ensure_tables(conn.cursor())
        conn.commit()
    return m


@pytest.fixture(autouse=True)
def _fresh_limits():
    ratings.reset_limits()
    yield
    ratings.reset_limits()


ADMIN = 1
GUEST = 9
KID = 4


@pytest.fixture
def client(db, mdb, monkeypatch):
    monkeypatch.setattr(player_api, "player_db", lambda: db)
    # "secret" is a title nobody here may see; 666 only the kid can't
    monkeypatch.setattr(player_api, "_may_see_title",
                        lambda t, i: i != "secret" and not (_current() == KID and i == "666"))
    monkeypatch.setattr(reviews_api, "_mdb", lambda: mdb)
    monkeypatch.setattr(social_api, "_guest", lambda pid: pid == GUEST)
    monkeypatch.setattr(social_api, "_capped", lambda: _current() == KID)
    monkeypatch.setattr(player_api, "_is_player_admin", lambda: _current() == ADMIN)
    import core.guest as guest
    monkeypatch.setattr(guest, "guest_ids", lambda *a, **k: frozenset({GUEST}))
    player_api._who.update({"at": 1e18, "map": {1: {"name": "Admin"}, 2: {"name": "Ada"}, 3: {"name": "Bo"},
                                                 4: {"name": "Kid"}, 9: {"name": "Guest"}}})
    app = Flask(__name__)
    app.secret_key = "test"
    app.register_blueprint(player_api.create_blueprint())
    app.register_blueprint(social_api.create_blueprint())
    app.register_blueprint(reviews_api.create_blueprint())
    yield app.test_client()
    player_api._who.update({"at": 0.0, "map": {}})


def _current():
    from flask import session
    try:
        return session.get("profile_id")
    except RuntimeError:
        return None


def _as(client, profile_id):
    with client.session_transaction() as sess:
        sess["profile_id"] = profile_id


def _told(db, pid):
    return [(n["kind"], n["title"]) for n in notifications.list_for(db, pid)["notifications"]]


def _review(client, pid, kind="movie", ident="7", **body):
    _as(client, pid)
    body.setdefault("rating", 4)
    return client.put(f"/api/player/reviews/{kind}/{ident}", json=body)


# ── half stars ───────────────────────────────────────────────────────────

def test_half_stars_only():
    assert ratings.to_half(0.5) == 1 and ratings.to_half(5) == 10 and ratings.to_half(3.5) == 7
    assert ratings.to_half(0) == 0 and ratings.to_half(None) == 0
    for bad in (0.25, 5.5, -1, "4", True, float("nan"), 6):
        with pytest.raises(ratings.RatingError):
            ratings.to_half(bad)
    assert ratings.whole_stars(7) == 4 and ratings.whole_stars(1) == 1 and ratings.whole_stars(10) == 5
    with pytest.raises(ratings.RatingError):
        ratings.kind_of("artist", "1")                 # not something the player rates
    with pytest.raises(ratings.RatingError):
        ratings.kind_of("album", "abc")                # music ids are numbers


def test_music_has_one_rating_whichever_app_set_it(db, mdb):
    from core.subsonic import store
    assert ratings.set_rating(db, mdb, 2, "album", "10", 3.5) == 3.5
    with mdb._get_connection() as conn:
        row = conn.execute("SELECT rating, rating10 FROM subsonic_ratings WHERE profile_id = 2").fetchone()
    assert tuple(row) == (4, 7)                        # music apps see whole stars, the half is kept
    assert store.ratings(mdb, 2)[0]["rating"] == 4
    store.set_rating(mdb, 2, "al", 10, 2)              # a music app changes it
    assert ratings.get_rating(db, mdb, 2, "album", "10") == 2.0
    store.set_rating(mdb, 2, "tr", 100, 5)
    assert ratings.mine(db, mdb, 2, "track", ["100", "200"]) == {"100": 5.0}
    ratings.set_rating(db, mdb, 2, "album", "10", 0)
    assert store.ratings(mdb, 2) == [{"kind": "tr", "item_id": 100, "rating": 5}]
    # nothing music went into player.db
    ratings.ensure_schema(db)
    with db._get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM player_ratings").fetchone()[0] == 0


def test_an_old_music_rating_without_halves_reads_as_whole_stars(tmp_path):
    from database.player_database import PlayerDatabase
    m = PlayerDatabase(str(tmp_path / "old.db"))
    with m._get_connection() as conn:
        conn.execute("CREATE TABLE subsonic_ratings (profile_id INTEGER NOT NULL, kind TEXT NOT NULL, "
                     "item_id INTEGER NOT NULL, rating INTEGER NOT NULL, rated_at TIMESTAMP DEFAULT "
                     "CURRENT_TIMESTAMP, PRIMARY KEY (profile_id, kind, item_id))")
        conn.execute("INSERT INTO subsonic_ratings (profile_id, kind, item_id, rating) VALUES (2, 'al', 5, 3)")
        conn.commit()
    p = PlayerDatabase(str(tmp_path / "p.db"))
    assert ratings.get_rating(p, m, 2, "album", "5") == 3.0
    with m._get_connection() as conn:
        assert "rating10" in {r[1] for r in conn.execute("PRAGMA table_info(subsonic_ratings)")}


def test_server_score(db, mdb):
    for pid, stars in ((2, 5), (3, 4.5), (5, 4.5), (GUEST, 0.5)):
        ratings.set_rating(db, mdb, pid, "movie", "7", stars)
    got = ratings.summary(db, mdb, "movie", "7", skip=[GUEST])
    assert got["count"] == 3 and got["average"] == 4.67
    assert got["distribution"]["4.5"] == 2 and got["distribution"]["5"] == 1 and got["distribution"]["0.5"] == 0
    assert ratings.summary(db, mdb, "movie", "8")["average"] is None
    assert ratings.averages(db, mdb, "movie", ["7", "8"], skip=[GUEST]) == {"7": {"average": 4.67, "count": 3}}


def test_your_ratings_list_mixes_both_stores(db, mdb):
    ratings.set_rating(db, mdb, 2, "movie", "7", 3, now=100)
    ratings.set_rating(db, mdb, 2, "album", "10", 5, now=200)
    ratings.set_rating(db, mdb, 2, "episode", "55", 1.5, now=300)
    ratings.set_rating(db, mdb, 3, "movie", "7", 5)
    got = ratings.list_mine(db, mdb, 2)
    assert [r["item_type"] for r in got["ratings"]] == ["episode", "album", "movie"]
    assert got["counts"] == {"movie": 1, "album": 1, "episode": 1}
    assert [r["rating"] for r in ratings.list_mine(db, mdb, 2, sort="rating")["ratings"]] == [5.0, 3.0, 1.5]
    assert [r["item_id"] for r in ratings.list_mine(db, mdb, 2, kind="album")["ratings"]] == ["10"]


# ── the rating routes ────────────────────────────────────────────────────

def test_rate_from_the_title_page(client, db, mdb):
    _as(client, 2)
    r = client.put("/api/player/ratings/movie/7", json={"rating": 4.5})
    assert r.status_code == 200 and r.json["rating"] == 4.5 and r.json["server"]["count"] == 1
    got = client.get("/api/player/ratings/movie/7").json
    assert got["rating"] == 4.5 and got["can"] == {"rate": True, "review": True, "words": True, "moderate": False}
    assert client.put("/api/player/ratings/movie/7", json={"rating": 4.25}).status_code == 400
    assert client.put("/api/player/ratings/movie/7", json={}).status_code == 400
    assert client.delete("/api/player/ratings/movie/7").json["rating"] is None
    look = client.post("/api/player/ratings/lookup", json={"item_type": "movie", "item_ids": ["7"]}).json
    assert look["mine"] == {} and look["server"] == {}


def test_a_hidden_title_is_nothing_everywhere(client, db):
    _as(client, 2)
    assert client.get("/api/player/ratings/movie/secret").status_code == 404
    assert client.put("/api/player/ratings/movie/secret", json={"rating": 3}).status_code == 404
    assert client.delete("/api/player/ratings/movie/secret").status_code == 404
    assert client.get("/api/player/reviews/movie/secret").status_code == 404
    assert client.put("/api/player/reviews/movie/secret", json={"rating": 3}).status_code == 404
    # a review on a title a kid can't see isn't the kid's to read or answer
    rid = _review(client, 2, ident="666", body="grown up stuff").json["review"]["id"]
    _as(client, KID)
    assert client.get("/api/player/reviews/movie/666").status_code == 404
    assert client.get(f"/api/player/review/{rid}").status_code == 404
    assert client.post(f"/api/player/review/{rid}/helpful").status_code == 404
    assert client.post(f"/api/player/review/{rid}/react", json={"emoji": "joy"}).status_code == 404
    assert client.get("/api/player/reviews/recent").json["reviews"] == []
    # and a rating of it drops off your list when you can't see it any more
    ratings.set_rating(db, reviews_api._mdb(), KID, "movie", "666", 5)
    assert client.get("/api/player/ratings").json["ratings"] == []


def test_the_rate_limit(client, monkeypatch):
    monkeypatch.setattr(ratings, "PER_HOUR", 3)
    _as(client, 2)
    for i in range(3):
        assert client.put(f"/api/player/ratings/movie/{i}", json={"rating": 3}).status_code == 200
    r = client.put("/api/player/ratings/movie/9", json={"rating": 3})
    assert r.status_code == 400 and "one hour" in r.json["message"]
    _as(client, 3)                                     # someone else isn't held up
    assert client.put("/api/player/ratings/movie/9", json={"rating": 3}).status_code == 200


# ── reviews ──────────────────────────────────────────────────────────────

def test_one_review_per_profile_per_title(client, db):
    _as(client, 2)
    assert client.put("/api/player/reviews/movie/7", json={"body": "no stars"}).status_code == 400
    r = _review(client, 2, body="Loved it.\n\n\n\nReally.", rating=4.5, spoiler=True)
    assert r.status_code == 200
    first = r.json["review"]
    assert first["body"] == "Loved it.\n\nReally." and first["spoiler"] and first["shared"]
    assert first["rating"] == 4.5 and first["edited_at"] is None
    again = _review(client, 2, body="Loved it.\n\nReally.", rating=5).json["review"]
    assert again["id"] == first["id"] and again["edited_at"] is None and again["rating"] == 5
    edited = _review(client, 2, body="Changed my mind.", rating=5).json["review"]
    assert edited["id"] == first["id"] and edited["edited_at"] is not None
    assert client.put("/api/player/reviews/movie/7", json={"body": "x" * 5001}).status_code == 400
    assert client.put("/api/player/reviews/movie/7", json={"rating": 0}).status_code == 400
    # one rating: the review's stars are the title page's
    assert client.get("/api/player/ratings/movie/7").json["rating"] == 5.0
    with db._get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM player_reviews").fetchone()[0] == 1


def test_reviews_stay_out_of_the_comments(client, db):
    rid = _review(client, 2, body="the review").json["review"]["id"]
    _as(client, 3)
    client.post(f"/api/player/review/{rid}/replies", json={"body": "a reply"})
    notes.add(db, 3, "movie", "7", "a comment")
    assert [n["body"] for n in notes.list_for(db, 3, "movie", "7")] == ["a comment"]
    got = client.get("/api/player/reviews/movie/7").json
    assert [x["body"] for x in got["reviews"]] == ["the review"]
    assert [x["body"] for x in got["reviews"][0]["replies"]] == ["a reply"]


def test_a_review_body_only_changes_through_the_review(client, db):
    r = _review(client, 2, body="mine").json["review"]
    assert notes.edit(db, 2, r["note_id"], "sneaky") is None
    assert notes.remove(db, 2, r["note_id"]) is False
    _as(client, 2)
    assert client.delete(f"/api/player/note/{r['note_id']}").status_code == 404
    assert reviews.get(db, r["id"])["body"] == "mine"


def test_a_private_review_is_yours_alone(client, db):
    rid = _review(client, 2, body="just for me", shared=False).json["review"]["id"]
    _as(client, 3)
    assert client.get("/api/player/reviews/movie/7").json["reviews"] == []
    assert client.get(f"/api/player/review/{rid}").status_code == 404
    assert client.post(f"/api/player/review/{rid}/replies", json={"body": "hi"}).status_code == 404
    assert client.post(f"/api/player/review/{rid}/helpful").status_code == 404
    assert client.post(f"/api/player/review/{rid}/react", json={"emoji": "joy"}).status_code == 404
    # the comments' own react route can't reach it either
    note_id = reviews.get(db, rid)["note_id"]
    assert client.post(f"/api/player/note/{note_id}/react", json={"emoji": "joy"}).status_code == 404
    _as(client, ADMIN)                                 # an admin can't see it, so can't take it down
    assert client.delete(f"/api/player/review/{rid}").status_code == 404
    _as(client, 2)
    assert client.get("/api/player/reviews/movie/7").json["mine"]["body"] == "just for me"


def test_helpful_and_the_sorts(client, db):
    a = _review(client, 2, body="first", rating=3).json["review"]["id"]
    b = _review(client, 3, body="second", rating=5).json["review"]["id"]
    c = _review(client, 5, body="third", rating=1).json["review"]["id"]
    _as(client, 6)
    assert client.post(f"/api/player/review/{a}/helpful").json == {"success": True, "helpful": 1, "my_helpful": True}
    _as(client, 3)
    client.post(f"/api/player/review/{a}/helpful")
    assert client.post(f"/api/player/review/{b}/helpful").status_code == 400      # your own
    _as(client, 6)
    assert [r["id"] for r in client.get("/api/player/reviews/movie/7?sort=newest").json["reviews"]] == [c, b, a]
    assert [r["id"] for r in client.get("/api/player/reviews/movie/7?sort=helpful").json["reviews"]] == [a, c, b]
    # friends: someone you sent something to comes first
    social.send(db, 6, [2], {"item_type": "movie", "item_id": "8", "title": "Heat"})
    got = client.get("/api/player/reviews/movie/7?sort=friends").json["reviews"]
    assert [r["id"] for r in got] == [a, c, b] and got[0]["friend"] and not got[1]["friend"]
    assert client.get("/api/player/reviews/movie/7?sort=loudest").status_code == 400
    assert client.post(f"/api/player/review/{a}/helpful").json["my_helpful"] is False


def test_watch_party_people_are_friends(client, db):
    from core.player import parties
    parties.ensure_schema(db)
    with db._get_connection() as conn:
        conn.execute("INSERT INTO player_watch_party_members (party_id, profile_id, joined_at, seen_at) "
                     "VALUES ('p', 6, 0, 0), ('p', 5, 0, 0)")
        conn.commit()
    assert reviews_api.friends_of(6) == {5}
    assert reviews_api.friends_of(7) == set()


def test_reactions_and_replies_reuse_the_comments(client, db):
    rid = _review(client, 2, body="the review").json["review"]["id"]
    _as(client, 3)
    assert client.post(f"/api/player/review/{rid}/react", json={"emoji": "fire"}).json["reactions"] == {"fire": 1}
    reply = client.post(f"/api/player/review/{rid}/replies", json={"body": "agreed"}).json["reply"]
    # a reply's reactions and delete are the comments' routes
    _as(client, 2)
    assert client.post(f"/api/player/note/{reply['id']}/react", json={"emoji": "joy"}).status_code == 200
    got = client.get("/api/player/reviews/movie/7").json["mine"]
    assert got["reactions"] == {"fire": 1} and got["replies"][0]["reactions"] == {"joy": 1}
    _as(client, 3)
    assert client.delete(f"/api/player/note/{reply['id']}").status_code == 200
    assert client.get("/api/player/reviews/movie/7").json["reviews"][0]["replies"] == []
    # deleting the review takes its reactions
    _as(client, 2)
    note_id = reviews.get(db, rid)["note_id"]
    assert client.delete(f"/api/player/review/{rid}").status_code == 200
    assert social.note_reactions(db, 2, [note_id]) == {}
    assert client.get("/api/player/ratings/movie/7").json["rating"] == 4.0    # the rating stays


def test_the_author_hears_replies_reactions_and_helpful(client, db):
    rid = _review(client, 2, body="the review").json["review"]["id"]
    _as(client, 3)
    client.post(f"/api/player/review/{rid}/replies", json={"body": "agreed"})
    client.post(f"/api/player/review/{rid}/react", json={"emoji": "fire"})
    client.post(f"/api/player/review/{rid}/helpful")
    told = _told(db, 2)
    kinds = {k for k, _ in told}
    assert kinds == {"review_reply"}
    titles = [t for _, t in told]
    assert any(t.startswith("Bo replied to your review") for t in titles)
    assert any(t.startswith("Bo reacted") for t in titles)
    assert any(t.startswith("Bo found your review") and t.endswith("helpful") for t in titles)
    # a reaction or reply that came the comments' way still says review
    _as(client, 5)
    note_id = reviews.get(db, rid)["note_id"]
    client.post(f"/api/player/note/{note_id}/react", json={"emoji": "joy"})
    client.post("/api/player/notes/movie/7", json={"body": "via notes", "parent_id": note_id})
    later = _told(db, 2)[: len(_told(db, 2)) - len(told)]
    assert {k for k, _ in later} == {"review_reply"} and len(later) == 2
    # nobody hears about their own
    _as(client, 2)
    before = len(_told(db, 2))
    client.post(f"/api/player/review/{rid}/replies", json={"body": "thanks"})
    assert len(_told(db, 2)) == before


def test_the_review_switch_in_notification_settings_is_honoured(client, db):
    notifications.put_prefs(db, 2, {"kinds": {"review_reply": False}})
    rid = _review(client, 2, body="quiet please").json["review"]["id"]
    _as(client, 3)
    client.post(f"/api/player/review/{rid}/replies", json={"body": "hi"})
    assert _told(db, 2) == []


def test_whoever_sent_it_hears_it_was_reviewed(client, db):
    social.send(db, 3, [2], {"item_type": "movie", "item_id": "7", "title": "Heat"})
    _review(client, 2, body="thanks for this", rating=4.5)
    told = _told(db, 3)
    assert told and told[0][0] == "review_of_share" and told[0][1].startswith("Ada reviewed")
    # a private review tells nobody
    social.send(db, 3, [2], {"item_type": "movie", "item_id": "8", "title": "Ronin"})
    _review(client, 2, ident="8", body="hmm", shared=False)
    assert len(_told(db, 3)) == 1


def test_an_admin_takes_down_a_shared_review(client, db):
    rid = _review(client, 2, body="rude words").json["review"]["id"]
    _as(client, 3)
    assert client.delete(f"/api/player/review/{rid}").status_code == 404           # not an admin
    assert reviews.get(db, rid) is not None
    _as(client, ADMIN)
    assert client.get("/api/player/reviews/movie/7").json["can"]["moderate"] is True
    assert client.delete(f"/api/player/review/{rid}").status_code == 200
    assert reviews.get(db, rid) is None


def test_the_guest_reads_and_writes_nothing(client, db):
    _review(client, 2, body="good")
    _as(client, GUEST)
    assert client.put("/api/player/ratings/movie/7", json={"rating": 3}).status_code == 403
    assert client.delete("/api/player/ratings/movie/7").status_code == 403
    assert client.put("/api/player/reviews/movie/7", json={"rating": 3}).status_code == 403
    got = client.get("/api/player/reviews/movie/7").json
    assert got["mine"] is None and len(got["reviews"]) == 1 and got["can"]["review"] is False
    rid = got["reviews"][0]["id"]
    assert client.post(f"/api/player/review/{rid}/helpful").status_code == 403
    assert client.post(f"/api/player/review/{rid}/replies", json={"body": "x"}).status_code == 403
    assert client.post(f"/api/player/review/{rid}/react", json={"emoji": "joy"}).status_code == 403
    assert client.post("/api/player/ratings/prompt", json={"item_type": "movie", "item_id": "7"}).json["ask"] is False
    assert client.get("/api/player/ratings").json["ratings"] == []
    with db._get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM player_ratings WHERE profile_id = ?", (GUEST,)).fetchone()[0] == 0


def test_a_kid_rates_with_stars_only_unless_the_admin_allows_words(client, db):
    _as(client, KID)
    r = client.put("/api/player/reviews/movie/7", json={"rating": 5, "body": "best movie ever"})
    assert r.status_code == 403 and r.json["error"] == "stars_only"
    assert client.put("/api/player/reviews/movie/7", json={"rating": 5}).status_code == 200
    assert client.get("/api/player/ratings/movie/7").json["can"]["words"] is False
    rid = _review(client, 2, body="grown-up review").json["review"]["id"]
    _as(client, KID)
    assert client.post(f"/api/player/review/{rid}/replies", json={"body": "hi"}).status_code == 403
    assert client.post(f"/api/player/review/{rid}/helpful").status_code == 200      # a tap isn't words
    assert client.put("/api/player/reviews/settings", json={"kids_text": True}).status_code == 403
    _as(client, 2)
    assert client.put("/api/player/reviews/settings", json={"kids_text": True}).status_code == 403
    _as(client, ADMIN)
    assert client.put("/api/player/reviews/settings", json={"kids_text": True}).json["settings"] == {"kids_text": True}
    _as(client, KID)
    assert client.put("/api/player/reviews/movie/7", json={"body": "best movie ever"}).status_code == 200


def test_reviews_are_rate_limited(client, monkeypatch):
    monkeypatch.setattr(reviews, "WRITES_PER_DAY", 2)
    _review(client, 2, ident="1", body="a")
    _review(client, 2, ident="2", body="b")
    assert _review(client, 2, ident="2", body="b, changed").status_code == 200     # today's, again
    r = _review(client, 2, ident="3", body="c")
    assert r.status_code == 400 and "one day" in r.json["message"]
    monkeypatch.setattr(reviews, "REPLIES_PER_DAY", 1)
    rid = _review(client, 3, ident="1", body="d").json["review"]["id"]
    _as(client, 5)
    assert client.post(f"/api/player/review/{rid}/replies", json={"body": "x"}).status_code == 200
    assert client.post(f"/api/player/review/{rid}/replies", json={"body": "y"}).status_code == 400


# ── "rate it?" ───────────────────────────────────────────────────────────

def test_rate_it_asks_once_and_only_when_finished(client, db):
    from core.player import progress
    _as(client, 2)
    ask = lambda kind="movie", i="7": client.post(  # noqa: E731
        "/api/player/ratings/prompt", json={"item_type": kind, "item_id": i, "meta": {"title": "Heat"}}).json
    progress.save(db, 2, "movie", "7", 600, 6000)
    assert ask()["ask"] is False                       # not finished
    progress.save(db, 2, "movie", "7", 5990, 6000, finished=True)
    got = ask()
    assert got["ask"] is True and got["title"]
    assert ask()["ask"] is False                       # once per title
    progress.save(db, 2, "movie", "8", 5990, 6000, finished=True)
    client.put("/api/player/ratings/movie/8", json={"rating": 3})
    assert ask(i="8")["ask"] is False                  # rated already
    progress.save(db, 2, "movie", "9", 5990, 6000, finished=True)
    client.put("/api/player/social/prefs", json={"rate_prompt": False})
    assert ask(i="9")["ask"] is False                  # turned off
    client.put("/api/player/social/prefs", json={"rate_prompt": True})
    assert ask(i="9")["ask"] is True
    assert ask("track", "100")["ask"] is False         # a song is too short to ask about
    progress.save(db, 2, "youtube", "yt1", 590, 600, finished=True)
    assert ask("youtube", "yt1")["ask"] is False       # a youtube video has no rating anywhere
    assert ask("album", "10")["ask"] is True           # the app says the album finished
    progress.save(db, 2, "movie", "secret", 5990, 6000, finished=True)
    assert ask(i="secret")["ask"] is False


def test_the_end_screen_asks_at_the_credits(client, db):
    from core.player import progress
    _as(client, 2)
    ask = lambda i="7", **kw: client.post(  # noqa: E731
        "/api/player/ratings/prompt", json={"item_type": "movie", "item_id": i, **kw}).json
    # into the credits: the saves there keep finished at 0
    progress.save(db, 2, "movie", "7", 5400, 6000)
    assert ask()["ask"] is False                       # the corner card still waits for the end
    assert ask(at_end=True)["ask"] is True             # the end screen asks now
    assert ask(at_end=True)["ask"] is False            # once per title, the corner card too
    assert ask()["ask"] is False
    # jumped straight to the credits: not watched, not asked
    progress.save(db, 2, "movie", "8", 900, 6000)
    assert ask("8", at_end=True)["ask"] is False
    # never played here at all
    assert ask("9", at_end=True)["ask"] is False
    # an audiobook has no end screen: at_end means nothing for it
    progress.save(db, 2, "audiobook", "5", 5400, 6000)
    assert client.post("/api/player/ratings/prompt",
                       json={"item_type": "audiobook", "item_id": "5", "at_end": True}).json["ask"] is False
    _as(client, GUEST)
    progress.save(db, GUEST, "movie", "7", 5400, 6000)
    assert ask(at_end=True)["ask"] is False


# ── Home: reviewed on your server ────────────────────────────────────────

def test_the_home_row(client, db):
    _review(client, 2, ident="1", body="ok")
    _review(client, 3, ident="1", body="newer, same title")
    _review(client, 3, ident="2", body="the twist!", spoiler=True)
    _review(client, 3, ident="3", body="private", shared=False)
    _review(client, 3, ident="666", body="not for kids")
    _review(client, 3, ident="secret", body="hidden")
    _as(client, KID)
    got = client.get("/api/player/reviews/recent").json["reviews"]
    assert [(r["item_id"], r["body"]) for r in got] == [("2", ""), ("1", "newer, same title")]
    assert got[0]["spoiler"] and got[1]["profile"]["name"] == "Bo" and got[1]["rating"] == 4.0
    _as(client, 3)                                     # your own aren't news to you
    assert [r["item_id"] for r in client.get("/api/player/reviews/recent").json["reviews"]] == ["1"]


# ── the rest ─────────────────────────────────────────────────────────────

def test_your_ratings_page(client, db):
    _as(client, 2)
    client.put("/api/player/ratings/album/10", json={"rating": 4.5})
    client.put("/api/player/ratings/podcast_episode/ep-1", json={
        "rating": 2, "meta": {"title": "Episode one", "artwork": "javascript:alert(1)", "href": "/player/podcasts/5"}})
    _review(client, 2, kind="album", ident="10", body="lovely")
    _as(client, 2)
    got = client.get("/api/player/ratings?sort=rating").json
    assert got["total"] == 2 and got["counts"] == {"album": 1, "podcast_episode": 1}
    first, second = got["ratings"]
    assert first["title"] == "Things We Lost" and first["subtitle"] == "Low" and first["review"]["body"] == "lovely"
    assert first["href"] == "/player/music/album/10"
    # by its id, never what's saved with the album: that's often the media
    # server's own path, which nothing here can open
    assert first["artwork"] == "/api/library/v2/artwork/album/10?size=thumb"
    assert second["title"] == "Episode one" and second["artwork"] is None and second["href"] == "/player/podcasts/5"
    assert client.get("/api/player/ratings?kind=album").json["total"] == 1
    assert client.get("/api/player/ratings?sort=worst").status_code == 400


def test_a_rated_song_has_its_albums_cover(client, mdb):
    with mdb._get_connection() as conn:
        song, album = conn.execute("SELECT id, album_id FROM lib2_tracks LIMIT 1").fetchone()
        conn.execute("UPDATE lib2_albums SET image_url = '/library/metadata/5/thumb/1' WHERE id = ?", (album,))
        conn.commit()
    got = reviews_api.describe("track", str(song))
    assert got["artwork"] == f"/api/library/v2/artwork/album/{album}?size=thumb"
    assert got["href"] == f"/player/music/album/{album}?track={song}"


def test_explicit_music_follows_the_profile(mdb, monkeypatch):
    monkeypatch.setattr(player_api, "get_database", lambda: mdb)
    import api.content_guard as guard
    monkeypatch.setattr("core.permissions.map_refuses", lambda p: False)
    monkeypatch.setattr(guard, "_hide_explicit", lambda: True)
    assert player_api._may_see_title("album", "10") is True
    assert player_api._may_see_title("album", "20") is False
    assert player_api._may_see_title("track", "200") is False
    monkeypatch.setattr(guard, "_hide_explicit", lambda: False)
    assert player_api._may_see_title("album", "20") is True


def test_a_deleted_profile_takes_its_reviews_and_ratings(client, db, mdb, monkeypatch):
    rid = _review(client, 2, body="bye").json["review"]["id"]
    _as(client, 3)
    client.post(f"/api/player/review/{rid}/replies", json={"body": "a reply"})
    client.post(f"/api/player/review/{rid}/helpful")
    ratings.set_rating(db, mdb, 2, "show", "4", 2)
    import database.player_database as pdb
    from api.profiles import _sweep_player_profile_data
    monkeypatch.setattr(pdb, "get_player_database", lambda: db)
    _sweep_player_profile_data(2)
    with db._get_connection() as conn:
        for table in ("player_reviews", "player_review_helpful", "player_ratings"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table   # noqa: S608
        assert conn.execute("SELECT COUNT(*) FROM player_notes").fetchone()[0] == 0    # the reply went too


def test_an_old_notes_table_gets_the_review_column(tmp_path):
    from database.player_database import PlayerDatabase
    p = PlayerDatabase(str(tmp_path / "old.db"))
    with p._get_connection() as conn:
        conn.execute("CREATE TABLE player_notes (id INTEGER PRIMARY KEY AUTOINCREMENT, profile_id INTEGER NOT NULL, "
                     "item_type TEXT NOT NULL, item_id TEXT NOT NULL, at_seconds REAL, body TEXT NOT NULL DEFAULT '', "
                     "shared INTEGER NOT NULL DEFAULT 1, created_at REAL NOT NULL, edited_at REAL, emoji TEXT, "
                     "parent_id INTEGER)")
        conn.execute("INSERT INTO player_notes (profile_id, item_type, item_id, body, created_at) "
                     "VALUES (2, 'movie', '7', 'old comment', 1)")
        conn.execute("CREATE TABLE player_social_prefs (profile_id INTEGER PRIMARY KEY, see TEXT NOT NULL "
                     "DEFAULT 'everyone', tell_sender INTEGER NOT NULL DEFAULT 1, updated_at REAL)")
        conn.execute("INSERT INTO player_social_prefs (profile_id, see, tell_sender) VALUES (2, 'mine', 0)")
        conn.commit()
    assert [n["body"] for n in notes.list_for(p, 2, "movie", "7")] == ["old comment"]
    assert social.get_prefs(p, 2) == {"see": "mine", "tell_sender": False, "rate_prompt": True}


def test_ratings_count_in_music_taste(mdb, db):
    from core.discovery import favorite_seeds as F
    ratings.set_rating(db, mdb, 2, "album", "10", 5)
    ratings.set_rating(db, mdb, 2, "track", "200", 1)
    with mdb._get_connection() as conn:
        got = F.rated_artists(conn, 2)
    assert got["low"] == ("Low", F.RATED_ALBUM_UNITS)
    assert got["loud"] == ("Loud", -F.RATED_TRACK_UNITS)
    F.clear_cache()
    units = F.favorite_artist_units(mdb, 2)
    assert units.get("Low") == F.RATED_ALBUM_UNITS and "Loud" not in units
    F.clear_cache()


def test_every_review_route_is_open_to_paired_devices():
    from core.connect.device_access import PLAYBACK, device_access
    for name in ("rating_get", "rating_put", "rating_clear", "rating_lookup", "ratings_mine", "rating_prompt",
                 "reviews_list", "review_put", "review_get", "review_delete", "review_helpful", "review_reply",
                 "review_react", "reviews_recent", "review_settings_get", "review_settings_put"):
        assert device_access(getattr(reviews_api, name)) == PLAYBACK, name


def test_kinds_catalogue_has_the_review_switches():
    ids = [k["id"] for k in notifications.kinds_catalogue()]
    assert "review_reply" in ids and "review_of_share" in ids
    assert notifications.defaults()["kinds"]["review_reply"] is True



def test_admin_takedown_rules_in_the_store(db):
    shared = reviews.write(db, 2, "movie", "7", body="out loud")
    private = reviews.write(db, 2, "movie", "8", body="to myself", shared=False)
    assert reviews.remove(db, 3, shared["id"]) is None                       # someone else
    assert reviews.remove(db, 3, private["id"], moderator=True) is None      # an admin, a private one
    assert reviews.remove(db, 3, shared["id"], moderator=True)["id"] == shared["id"]
    assert reviews.remove(db, 2, private["id"])["id"] == private["id"]       # your own
