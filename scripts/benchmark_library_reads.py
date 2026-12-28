"""Offline query comparison. Run python -m scripts.benchmark_library_reads.

All data is synthetic and in memory. Report medians, never machine-dependent
pass/fail thresholds. The playlist has just a few older songs left to analyse.
"""
import sqlite3
from contextlib import closing
from statistics import median
from time import perf_counter
from unittest.mock import patch

from core.analysis import worker
from core.library2 import schema


def measure(label, read):
    times = []
    result = read()
    for _ in range(5):
        start = perf_counter()
        current = read()
        times.append((perf_counter() - start) * 1000)
        assert current == result
    print(f"{label:32} {median(times):8.2f} ms")
    return result


def compare(conn, size=100_000):
    print(f"SQLite {sqlite3.sqlite_version}, {size:,} tracks")
    conn.executescript("""
        CREATE TABLE lib2_tracks(id INTEGER PRIMARY KEY, legacy_track_id TEXT);
        CREATE INDEX legacy ON lib2_tracks(legacy_track_id);
        CREATE TABLE lib2_track_files(id INTEGER PRIMARY KEY, track_id INTEGER,
            file_state TEXT, import_status TEXT, is_primary INTEGER);
        CREATE INDEX by_track ON lib2_track_files(track_id);
        CREATE TABLE listening_history(lib2_track_id INTEGER, played_at TEXT);
        CREATE TABLE mirrored_playlist_tracks(extra_data TEXT);
        CREATE TABLE lib2_music_analysis(track_id INTEGER PRIMARY KEY, file_id INTEGER,
            feature_version INTEGER, attempts INTEGER, error TEXT, analyzed_at REAL, waveform_json TEXT);
        CREATE TABLE sonic_embeddings(track_id INTEGER PRIMARY KEY, feature_version INTEGER, vector_blob BLOB);
    """)
    conn.executemany("INSERT INTO lib2_tracks VALUES (?,?)", ((i, str(i)) for i in range(1, size + 1)))
    conn.executescript("""
        INSERT INTO lib2_track_files SELECT id,id,'active','imported',1 FROM lib2_tracks;
        INSERT INTO mirrored_playlist_tracks
            SELECT json_object('library_track_id',legacy_track_id) FROM lib2_tracks WHERE id <= 1000;
        INSERT INTO lib2_music_analysis
            SELECT id,id,1000,0,NULL,0,hex(zeroblob(256)) FROM lib2_tracks WHERE id > 5;
        INSERT INTO sonic_embeddings SELECT id,1000,zeroblob(512) FROM lib2_tracks WHERE id > 5;
    """)

    class PreviousJoin:
        def execute(self, sql, args):
            return conn.execute(sql.replace("songs CROSS JOIN", "songs JOIN"), args)

    # Pin the synthetic feature version without loading the DSP libraries.
    with patch.object(worker, "_version", return_value=3):
        before = measure("Playlist, planner chooses order", lambda: worker.wanted_files(PreviousJoin()))
        after = measure("Playlist, songs first", lambda: worker.wanted_files(conn))
    assert before == after == [5, 4, 3, 2, 1]

    def counts():
        return (
            conn.execute("SELECT COUNT(*) FROM sonic_embeddings WHERE feature_version>=3").fetchone()[0],
            conn.execute("SELECT COUNT(*) FROM lib2_music_analysis WHERE feature_version>=3 "
                         "AND error IS NULL").fetchone()[0],
            conn.execute("SELECT COUNT(*) FROM lib2_music_analysis WHERE attempts>=3 "
                         "AND error IS NOT NULL").fetchone()[0],
        )

    before = measure("Analysis counts, unindexed", counts)
    schema.ensure_analysis_indexes(conn.cursor())
    after = measure("Analysis counts, indexed", counts)
    assert before == after == (size - 5, size - 5, 0)


if __name__ == "__main__":
    with closing(sqlite3.connect(":memory:")) as db:
        compare(db)
