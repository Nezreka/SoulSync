"""Leftover audio in the Soulseek download subfolders (opt-in sweep)."""
import time


def test_stale_leftover_sweep(tmp_path):
    import os
    from core.downloads.cleanup import sweep_stale_download_leftovers
    old = time.time() - 10 * 86400
    root = tmp_path / "downloads"

    def mk(rel, age=old):
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x" * 10)
        os.utime(p, (age, age))
        return p

    a = mk("Album A/01 - One.flac")
    cover = mk("Album A/cover.jpg")
    fresh = mk("Album B/01 - New.mp3", age=time.time())
    live = mk("Album C/02 - Live.mp3")
    keep_c = mk("Album C/03 - Gone.mp3")
    q = mk("ss_quarantine/x.mp3")
    rootf = mk("root.mp3")
    staged = mk("stage/s.mp3")
    os.utime(root / "Album A", (old, old))

    assert sweep_stale_download_leftovers(str(root), max_age_days=0)["removed"] == []
    dry = sweep_stale_download_leftovers(str(root), max_age_days=7, dry_run=True,
                                         referenced_basenames={"02 - Live.mp3"},
                                         skip_paths=[str(root / "stage")])
    assert sorted(dry["removed"]) == sorted([str(a), str(keep_c)])
    assert a.exists()
    out = sweep_stale_download_leftovers(str(root), max_age_days=7,
                                         referenced_basenames={"02 - live.MP3"},
                                         skip_paths=[str(root / "stage")])
    assert sorted(out["removed"]) == sorted([str(a), str(keep_c)])
    assert not (root / "Album A").exists() and not cover.exists()
    assert fresh.exists() and live.exists() and q.exists() and rootf.exists() and staged.exists()
    assert (root / "Album C").exists()
