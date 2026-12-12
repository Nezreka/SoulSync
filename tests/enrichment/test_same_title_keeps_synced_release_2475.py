"""the library album came from the synced release (Vessels 2017, 15 songs).
Spotify lists a second release named exactly "Vessels" (16 songs) first."""
import threading
from contextlib import closing
from types import SimpleNamespace

from core.library2.schema import ensure_library_v2_schema
from core.spotify_worker import SpotifyWorker
from tests.lib2_seed import RowDb, album, artist, track

SYNCED, OTHER = "4iJ9B2uDKJzclQo7U9BqS8", "3lmH5DXsCM21Iu2NJXf2r1"


def _release(rid, date, count):
    return SimpleNamespace(id=rid, name="Vessels", release_date=date, total_tracks=count,
                           album_type="album", image_url=None,
                           artists=["STARSET"], artist_ids=["0kD8IT1CzF7js2XKM9lLLa"])


def test_the_synced_edition_loses_its_id_to_a_same_titled_one(tmp_path):
    db = RowDb(str(tmp_path / "library.db"))
    with closing(db._get_connection()) as conn, conn:
        ensure_library_v2_schema(conn)
        artist(conn, "STARSET", spotify_id="0kD8IT1CzF7js2XKM9lLLa")
        album_id = album(conn, "STARSET", "Vessels", spotify_id=SYNCED,
                         external_ids='{"spotify":"%s"}' % SYNCED, expected_track_count=15)
        track(conn, "STARSET", "Vessels", "Unbecoming", track_number=12)

    worker = object.__new__(SpotifyWorker)
    worker.db = db
    worker.name_similarity_threshold = 0.80
    worker.batch_inter_item_sleep = 0
    worker._stop_event = threading.Event()
    worker.stats = {"matched": 0, "not_found": 0, "errors": 0}
    # newest first, as get_artist_albums returns them
    worker.client = SimpleNamespace(get_artist_albums=lambda *a, **k: [
        _release(OTHER, "2018-01-01", 16), _release(SYNCED, "2017", 15)])

    pending = worker._get_unmatched_albums_for_artist(1)
    print("\npending for the Spotify album batch:", pending)
    worker._process_album_batch({"artist_id": 1, "spotify_artist_id": "0kD8IT1CzF7js2XKM9lLLa",
                                 "artist_name": "STARSET"})
    with closing(db._get_connection()) as conn:
        row = conn.execute("SELECT spotify_id, external_ids, expected_track_count FROM lib2_albums "
                           "WHERE id=?", (album_id,)).fetchone()
    print(f"before: spotify_id={SYNCED} expected_track_count=15")
    print(f"after:  spotify_id={row['spotify_id']} expected_track_count={row['expected_track_count']} "
          f"external_ids={row['external_ids']}")
    assert row["spotify_id"] == SYNCED


def test_the_picker_prefers_the_carried_release_only_between_same_titles():
    from core.worker_utils import pick_album_match

    def score(a, b):
        return 1.0 if a.lower() == b.lower() else 0.9

    other, mine = _release(OTHER, "2018", 16), _release(SYNCED, "2017", 15)
    assert pick_album_match("Vessels", [other, mine], score, 0.8, current_id=SYNCED) is mine
    assert pick_album_match("Vessels", [other, mine], score, 0.8) is other   # no id: as before
    # an exact title still beats the carried release under another name
    deluxe = SimpleNamespace(**{**vars(mine), "name": "Vessels (Deluxe)"})
    assert pick_album_match("Vessels", [other, deluxe], score, 0.8, current_id=SYNCED) is other
