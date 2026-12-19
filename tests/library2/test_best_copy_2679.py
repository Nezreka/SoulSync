"""#2679: play the best copy of a recording you already own. It may miss an
upgrade, it must never play a different recording."""
from __future__ import annotations

import contextlib
import json

import pytest

from core.library2 import best_copy as BC
from core.library2.schema import ensure_library_v2_schema
from tests.lib2_seed import row_conn


class _Db:
    def __init__(self, conn):
        self.conn, self.meta = conn, {}

    @contextlib.contextmanager
    def _get_connection(self):
        yield self.conn

    def get_metadata(self, key):
        return self.meta.get(key)

    def set_metadata(self, key, value):
        self.meta[key] = value


@pytest.fixture()
def db(monkeypatch):
    conn = row_conn(":memory:")
    ensure_library_v2_schema(conn)
    d = _Db(conn)
    d.meta[BC.SETTINGS_KEY] = json.dumps({"enabled": True})
    d.meta[BC.BUILT_KEY] = "9999999999"  # never rebuilt behind the test's back
    BC._cache["conf"] = None
    yield d
    BC._cache["conf"] = None
    conn.close()


_artists = {}


def _track(db, album, title, *, mb=None, isrc=None, ms=292000, explicit=None, artist="Kate Bush",
           fmt="flac", bitrate=900, depth=16, manual=0, state="active"):
    c = db.conn
    aid = c.execute("SELECT id FROM lib2_artists WHERE name=?", (artist,)).fetchone()
    aid = aid[0] if aid else c.execute("INSERT INTO lib2_artists(name,name_key) VALUES(?,?)",
                                       (artist, artist.lower())).lastrowid
    alb = c.execute("SELECT id FROM lib2_albums WHERE title=?", (album,)).fetchone()
    alb = alb[0] if alb else c.execute("INSERT INTO lib2_albums(primary_artist_id,title) VALUES(?,?)",
                                       (aid, album)).lastrowid
    tid = c.execute("INSERT INTO lib2_tracks(album_id,title,duration,musicbrainz_id,isrc,explicit)"
                    " VALUES(?,?,?,?,?,?)", (alb, title, ms, mb, isrc, explicit)).lastrowid
    c.execute("INSERT INTO lib2_track_artists(track_id,artist_id,role,position) VALUES(?,?,'primary',0)",
              (tid, aid))
    c.execute("INSERT INTO lib2_track_files(track_id,path,is_primary,file_state,format,bitrate,bit_depth,"
              "primary_manual) VALUES(?,?,1,?,?,?,?,?)",
              (tid, f"/music/{album}/{title}.{fmt}", state, fmt, bitrate, depth, manual))
    return tid


def _groups(db):
    BC.rebuild(db)
    rows = db.conn.execute("SELECT group_key, track_id FROM lib2_recording_twins ORDER BY track_id").fetchall()
    out = {}
    for key, tid in rows:
        out.setdefault(key, []).append(tid)
    return sorted(out.values())


def test_the_same_recording_on_two_releases_is_one_group(db):
    mp3 = _track(db, "Compilation", "December Will Be Magic Again", mb="rec-1", fmt="mp3", bitrate=128)
    flac = _track(db, "The Other Sides", "December Will Be Magic Again", mb="rec-1")
    assert _groups(db) == [[mp3, flac]]
    assert BC.better_twin(db.conn, db, mp3, lambda _: True) == flac
    assert BC.better_twin(db.conn, db, flac, lambda _: True) is None  # already the best


@pytest.mark.parametrize("other", [
    dict(title="December Will Be Magic Again (Live)"),          # another recording
    dict(title="December Will Be Magic Again - Remastered 2018"),  # another master
    dict(title="December Will Be Magic Again (Radio Edit)"),
    dict(ms=296000),                                              # 4 s apart
    dict(ms=0),                                                   # length unknown
    dict(explicit=1),                                             # clean vs explicit
    dict(artist="Kathleen Bielawski"),                            # a cover sharing the code
])
def test_anything_that_might_be_another_recording_is_left_alone(db, other):
    _track(db, "Compilation", "December Will Be Magic Again", isrc="GBAYE0000001", fmt="mp3", bitrate=128)
    kwargs = dict(title="December Will Be Magic Again", isrc="GBAYE0000001")
    kwargs.update(other)
    title = kwargs.pop("title")
    _track(db, "The Other Sides", title, **kwargs)
    assert _groups(db) == []


def test_an_isrc_two_musicbrainz_recordings_share_groups_nothing(db):
    _track(db, "A", "Song", isrc="X1", mb="rec-a", fmt="mp3", bitrate=128)
    _track(db, "B", "Song", isrc="X1", mb="rec-b")
    assert _groups(db) == []


def test_an_isrc_with_one_musicbrainz_id_or_none_groups(db):
    a = _track(db, "A", "Song", isrc="X1", mb="rec-a", fmt="mp3", bitrate=128)
    b = _track(db, "B", "Song", isrc="X1")
    assert _groups(db) == [[a, b]]


def test_two_copies_on_one_album_are_not_this_feature(db):
    _track(db, "A", "Song", mb="rec-a", fmt="mp3", bitrate=128)
    _track(db, "A", "Song", mb="rec-a")
    assert _groups(db) == []


def test_lossless_beats_lossy_then_depth_then_bitrate(db):
    mp3 = _track(db, "A", "Song", mb="r", fmt="mp3", bitrate=320)
    flac16 = _track(db, "B", "Song", mb="r", depth=16)
    flac24 = _track(db, "C", "Song", mb="r", depth=24)
    _groups(db)
    assert BC.better_twin(db.conn, db, mp3, lambda _: True) == flac24
    assert BC.better_twin(db.conn, db, flac16, lambda _: True) == flac24


def test_a_copy_the_profile_may_not_play_is_never_picked(db):
    mp3 = _track(db, "A", "Song", mb="r", fmt="mp3", bitrate=128)
    flac = _track(db, "B", "Song", mb="r")
    _groups(db)
    assert BC.better_twin(db.conn, db, mp3, lambda other: other != flac) is None


def test_a_file_a_person_picked_by_hand_keeps_playing(db):
    mp3 = _track(db, "A", "Song", mb="r", fmt="mp3", bitrate=128, manual=1)
    _track(db, "B", "Song", mb="r")
    _groups(db)
    assert BC.better_twin(db.conn, db, mp3, lambda _: True) is None


def test_off_by_default_and_off_means_off(db):
    mp3 = _track(db, "A", "Song", mb="r", fmt="mp3", bitrate=128)
    _track(db, "B", "Song", mb="r")
    _groups(db)
    db.meta.pop(BC.SETTINGS_KEY)
    BC._cache["conf"] = None
    assert BC.load(db) == {"enabled": False}
    assert BC.better_twin(db.conn, db, mp3, lambda _: True) is None


def test_a_better_copy_whose_file_is_gone_drops_out(db):
    mp3 = _track(db, "A", "Song", mb="r", fmt="mp3", bitrate=128)
    flac = _track(db, "B", "Song", mb="r")
    _groups(db)
    db.conn.execute("UPDATE lib2_track_files SET file_state='missing_confirmed' WHERE track_id=?", (flac,))
    assert BC.better_twin(db.conn, db, mp3, lambda _: True) is None


def _map(db, tid, sid, library=""):
    db.conn.execute("INSERT INTO lib2_media_server_mappings(entity_type,entity_id,server_source,"
                    "server_library_id,server_id,match_status) VALUES('track',?,'plex',?,?,'recognized')",
                    (tid, library, sid))


def test_a_playlist_sent_to_plex_names_the_better_copy_only_when_plex_has_it(db):
    mp3 = _track(db, "A", "Song", mb="r", fmt="mp3", bitrate=128)
    flac = _track(db, "B", "Song", mb="r")
    _groups(db)
    _map(db, mp3, "111")
    assert BC.twin_server_id(db, "plex", "111") is None      # the flac isn't in plex yet
    _map(db, flac, "222", library="own:5")
    assert BC.twin_server_id(db, "plex", "111") is None      # in another library
    _map(db, flac, "333")
    assert BC.twin_server_id(db, "plex", "111") == "333"
    assert BC.twin_server_id(db, "plex", "333") is None      # the best already
