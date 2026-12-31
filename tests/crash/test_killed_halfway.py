"""a power cut at every single step of the three places that move your music:
the album upgrade, the album publish and the move between two disks (#3142).

after the restart each of them has to end in one of two states, all of the
old or all of the new, with every library row naming a file that is there,
nothing lost and nothing of ours left lying around. the restart can lose
power too.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.downloads import atomic_album_publish as publish
from core.downloads import atomic_recovery as recovery
from core.imports import file_ops
from core.library2 import album_upgrade as au
from tests.crash.power import Killed, Power
from tests.lib2_seed import row_conn

SONGS = ("Intro", "Song Two", "Last One")


class DB:
    def __init__(self, path):
        self.database_path = str(path)

    def _get_connection(self):
        return row_conn(self.database_path)


class World:
    """a library of one album, with a snapshot to start over from."""

    def __init__(self, base: Path):
        self.base, self.live, self.saved = base, base / "live", base / "saved"
        self.root = self.live / "music"
        self.album = self.root / "Band" / "Record (2001)"
        self.album.mkdir(parents=True)
        self.db = DB(self.live / "lib2.db")

    def save(self):
        shutil.copytree(self.live, self.saved)

    def reset(self):
        shutil.rmtree(self.live)
        shutil.copytree(self.saved, self.live)

    def rows(self):
        conn = self.db._get_connection()
        try:
            return [tuple(r) for r in conn.execute(
                "SELECT track_id, path, size FROM lib2_track_files ORDER BY track_id")]
        finally:
            conn.close()

    def seed(self, paths, size=None):
        from core.library2.schema import ensure_library_v2_schema
        conn = self.db._get_connection()
        ensure_library_v2_schema(conn)
        conn.execute("INSERT INTO lib2_artists(id, name, sort_name) VALUES(1, 'Band', 'Band')")
        conn.execute("INSERT INTO lib2_albums(id, primary_artist_id, title) VALUES(1, 1, 'Record')")
        for n, (title, path) in enumerate(zip(SONGS, paths), 1):
            conn.execute("INSERT INTO lib2_tracks(id, album_id, title, track_number) VALUES(?, 1, ?, ?)",
                         (n, title, n))
            conn.execute("INSERT INTO lib2_track_files(id, track_id, path, format, size, is_primary)"
                         " VALUES(?, ?, ?, 'flac', ?, 1)", (n * 10, n, str(path), size and size(path)))
        conn.commit()
        conn.close()

    def files(self):
        return {str(p.relative_to(self.root)): p.read_bytes()
                for p in self.root.rglob("*") if p.is_file()}


def _sweep(run, restart, reset, check):
    """run it to the end once to count its steps, then once per step with the
    power cut there; and for each of those, once per step of the restart."""
    reset()
    with pytest.MonkeyPatch.context() as mp:
        whole = Power(mp, None)
        run(whole)
    check("nothing went wrong")
    assert whole.used > 3
    for cut in range(whole.used):
        again = 0
        while True:
            reset()
            with pytest.MonkeyPatch.context() as mp, pytest.raises(Killed):
                run(Power(mp, cut))
            with pytest.MonkeyPatch.context() as mp:
                second = Power(mp, again)
                try:
                    restart(second)
                    done = True
                except Killed:
                    done = False
            if not done:
                with pytest.MonkeyPatch.context() as mp:
                    restart(Power(mp, None))
            check(f"cut at step {cut}" + ("" if done else f", and the restart at step {again}"))
            if done:
                break
            again += 1
    return whole.used


# ── the album upgrade ────────────────────────────────────────────────────────

@pytest.mark.parametrize("old_ext", [".mp3", ".flac"])
def test_an_album_upgrade_is_all_old_or_all_new(tmp_path, old_ext):
    """.flac is the one where the new file has the old one's name."""
    world = World(tmp_path)
    old = {}
    for n, title in enumerate(SONGS, 1):
        path = world.album / f"{n:02d} - {title}{old_ext}"
        path.write_bytes(b"old " + title.encode())
        old[n] = path
    world.seed(old.values(), size=lambda p: p.stat().st_size)
    staging = world.root / publish.STAGING_DIRNAME / f"{au.STAGING_PREFIX}1-1"
    staging.mkdir(parents=True)
    for n, title in enumerate(SONGS, 1):
        (staging / f"{n:02d} - {title}.flac").write_bytes(b"new and longer " + title.encode())
    world.save()
    quality = SimpleNamespace(format="flac", bitrate=900, sample_rate=44100, bit_depth=16)

    def items():
        out = []
        for n, title in enumerate(SONGS, 1):
            new = str(old[n].with_suffix(".flac"))
            out.append(au.SwapItem(
                track_id=n, file_id=n * 10, staged=str(staging / f"{n:02d} - {title}.flac"),
                old_local=str(old[n]), new_local=new, old_stored=str(old[n]), new_stored=new,
                temp=new + au.TEMP_SUFFIX, backup=str(old[n]) + au.BACKUP_SUFFIX, quality=quality))
        return out

    def run(power):
        def apply_db(those):
            power.step()                 # a commit is one step: it happened or it didn't
            au.db_applier(world.db)(those)

        ok, why, _ = au.swap_album(
            items(), journal_dir=str(staging), album_id=1, apply_db=apply_db, copy=power.copy,
            retire=lambda backup, original: au.retire_to_deleted(backup, original, str(world.root)))
        assert ok, why
        shutil.rmtree(staging, ignore_errors=True)

    def restart(_power):
        au.recover_interrupted_swaps([str(world.root)], world.db)

    def check(when):
        files, rows = world.files(), world.rows()
        here = {name: data for name, data in files.items() if name.startswith("Band")}
        assert len(here) == 3, f"{when}: {sorted(here)}"
        is_new = [data.startswith(b"new and longer ") for data in here.values()]
        assert all(is_new) or not any(is_new), f"{when}: half an album"
        for n, path, size in rows:
            data = Path(path).read_bytes() if os.path.isfile(path) else None
            assert data is not None, f"{when}: the library names a file that isn't there"
            assert data.endswith(SONGS[n - 1].encode()), when
            assert size == len(data), f"{when}: the library describes the other file"
        for title in SONGS:
            assert b"old " + title.encode() in files.values(), f"{when}: the old {title} is gone"
        assert not staging.exists(), when

    _sweep(run, restart, world.reset, check)


# ── the album publish ────────────────────────────────────────────────────────

def test_a_published_album_is_whole_after_the_restart(tmp_path, monkeypatch):
    world = World(tmp_path)
    batch = Path(publish.staging_root_for_batch(str(world.root), "batch1"))
    staged = []
    for n, title in enumerate(SONGS, 1):
        path = batch / "Band" / "Record (2001)" / f"{n:02d} - {title}.flac"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"new " + title.encode())
        staged.append(path)
    world.seed(staged)
    world.save()
    monkeypatch.setattr("database.music_database.MusicDatabase", lambda *a, **k: world.db)

    def run(power):
        update = recovery.make_db_path_updater(world.db)

        def repoint(a, b):
            power.step()
            return update(a, b)

        result = recovery.publish_without_overwriting(
            str(batch), str(world.root), file_ops.safe_move_file, repoint)
        assert result["success"], result

    def restart(_power):
        recovery.recover_orphan_staging([str(world.root)], remove_from_wishlist=lambda *a, **k: 0)
        recovery.repair_staged_path_records(world.db)

    def check(when):
        files = {n: d for n, d in world.files().items() if n.startswith("Band")}
        assert sorted(files.values()) == sorted(b"new " + t.encode() for t in SONGS), when
        for n, path, _size in world.rows():
            assert os.path.isfile(path), f"{when}: the library names {path}, which isn't there"
            assert Path(path).read_bytes().endswith(SONGS[n - 1].encode()), when
        assert not batch.exists(), when

    _sweep(run, restart, world.reset, check)


# ── the move between two disks ───────────────────────────────────────────────

@pytest.mark.parametrize("had_one", [False, True])
def test_a_move_between_disks_never_shows_half_a_file(tmp_path, had_one):
    downloads, album = tmp_path / "downloads", tmp_path / "music" / "Album"
    downloads.mkdir()
    album.mkdir(parents=True)
    src, dst = downloads / "song.flac", album / "01 - Song.flac"
    new, old = b"the new song" * 9, b"the old one"

    def start():
        for path in list(album.iterdir()):
            path.unlink()
        src.write_bytes(new)
        if had_one:
            dst.write_bytes(old)

    def two_disks(a, b):
        return ("downloads" in Path(a).parts) != ("downloads" in Path(b).parts)

    start()
    with pytest.MonkeyPatch.context() as mp:
        whole = Power(mp, None, other_disk=two_disks)
        file_ops.safe_move_file(src, dst)
    assert dst.read_bytes() == new and not src.exists() and os.listdir(album) == [dst.name]

    for cut in range(whole.used):
        start()
        with pytest.MonkeyPatch.context() as mp, pytest.raises(Killed):
            Power(mp, cut, other_disk=two_disks)
            file_ops.safe_move_file(src, dst)
        # whoever looks now sees the whole old song, the whole new one, or none
        assert (dst.read_bytes() if dst.exists() else None) in (new, old if had_one else None), cut
        assert src.exists() and src.read_bytes() == new or dst.read_bytes() == new, cut
        # the next day another song goes into the folder
        for left in album.iterdir():
            if left != dst:
                os.utime(left, (left.stat().st_atime, left.stat().st_mtime - 2 * 86400))
        with pytest.MonkeyPatch.context() as mp:
            Power(mp, None, other_disk=two_disks)
            file_ops.safe_move_file(src, dst)
        assert dst.read_bytes() == new and os.listdir(album) == [dst.name], cut
