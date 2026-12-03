"""read-only library folders (#20): nothing soulsync runs may change them.

the guard is a process-wide audit hook, which can't be removed once it's on,
so the real proof runs in a child python: it installs the guard, tries every
kind of write soulsync and its libraries make, and the folder must come out
byte for byte the same. the helpers are tested here directly.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap

import pytest

from core.library import read_only as ro


@pytest.fixture(autouse=True)
def _no_roots():
    ro.set_roots(())
    yield
    ro.set_roots(())


def test_a_path_inside_a_read_only_folder_is_read_only(tmp_path):
    shared = tmp_path / "nas" / "music"
    shared.mkdir(parents=True)
    ro.set_roots([str(shared)])
    assert ro.is_read_only(shared / "Artist" / "Album" / "01.flac")
    assert ro.is_read_only(shared)
    assert not ro.is_read_only(tmp_path / "nas" / "music-mine" / "x.flac")   # a sibling with the same prefix
    assert not ro.is_read_only(tmp_path / "library" / "x.flac")
    assert not ro.is_read_only(None) and not ro.is_read_only(3)


def test_no_folders_means_the_hook_does_nothing(tmp_path):
    ro._hook("open", (str(tmp_path / "x"), "w", 0))   # no roots: never raises


def test_the_hook_refuses_writes_and_lets_reads_through(tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir()
    f = shared / "a.flac"
    ro.set_roots([str(shared)])
    ro._hook("open", (str(f), "rb", 0))                       # reading is fine
    ro._hook("open", (str(tmp_path / "elsewhere.flac"), "wb", 0))
    for event, args in [("open", (str(f), "r+b", 0)), ("open", (str(f), "ab", 0)),
                        ("open", (str(f), None, os.O_WRONLY)), ("os.remove", (str(f),)),
                        ("os.rename", (str(f), str(tmp_path / "out.flac"))),
                        ("os.rename", (str(tmp_path / "in.flac"), str(f))),
                        ("shutil.move", (str(f), str(tmp_path))), ("os.mkdir", (str(shared / "new"),)),
                        ("shutil.copyfile", (str(tmp_path / "x"), str(f))), ("os.utime", (str(f),))]:
        with pytest.raises(PermissionError) as e:
            ro._hook(event, args)
        assert e.value.errno == __import__("errno").EROFS, event


def test_tools_that_write_in_place_or_to_their_last_argument(tmp_path):
    shared = tmp_path / "shared"
    ro.set_roots([str(shared)])
    inside = str(shared / "a.flac")
    out = str(tmp_path / "out.m4a")
    assert ro._subprocess_target(["rsgain", "easy", inside]) == inside
    assert ro._subprocess_target(["/usr/bin/metaflac", "--remove-tag=X", inside]) == inside
    # ffmpeg may read from a read-only folder, never write into one
    assert ro._subprocess_target(["ffmpeg", "-i", inside, "-c", "copy", out]) is None
    assert ro._subprocess_target(["ffmpeg.exe", "-i", out, inside]) == inside
    assert ro._subprocess_target(["ffprobe", inside]) is None
    assert ro._subprocess_target("ffmpeg -i x y") is None
    # windows passes the hook one command line: a path with spaces still counts
    import subprocess as sp
    spaced = str(shared / "My Album" / "01 Song (live).m4a")
    assert ro._subprocess_target(sp.list2cmdline(["ffmpeg", "-i", out, spaced])) == spaced
    assert ro._subprocess_target(sp.list2cmdline(["rsgain", "easy", spaced])) == spaced
    assert ro._split_command_line(sp.list2cmdline(["a b", 'q"x', "c\\", ""])) == ["a b", 'q"x', "c\\", ""]


def test_a_read_only_folder_cant_hold_the_library_or_another(tmp_path):
    lib = str(tmp_path / "music" / "Transfer")
    assert ro.problems([str(tmp_path / "music")], [lib])              # above the library
    assert not ro.problems([str(tmp_path / "nas")], [lib])            # beside it
    assert ro.problems([str(tmp_path / "nas"), str(tmp_path / "nas" / "a")], [])
    assert not ro.problems([], [lib])


def test_the_folders_come_from_settings():
    class _Cfg:
        def get(self, key, default=None):
            return {"library.read_only_paths": ["/srv/nas", "", 5]}.get(key, default)
    roots = ro.load_roots(_Cfg())
    assert len([r for r in roots if r.endswith("nas")]) >= 1


CHILD = textwrap.dedent(r"""
    import json, os, shutil, subprocess, sys, pathlib
    sys.path.insert(0, sys.argv[1])
    shared, outside = pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
    from core.library import read_only as ro

    class Cfg:
        def get(self, key, default=None):
            return [str(shared)] if key == ro.CONFIG_KEY else default

    ro.install(Cfg())
    song = shared / "Artist" / "Album" / "01 Song.flac"
    results = {}

    def attempt(name, fn):
        try:
            fn()
            results[name] = "allowed"
        except PermissionError as e:
            results[name] = "refused" if e.errno == 30 else f"other {e.errno}"
        except FileNotFoundError:
            results[name] = "not found"
        except Exception as e:
            results[name] = type(e).__name__

    attempt("read", lambda: open(song, "rb").read())
    attempt("write", lambda: open(song, "wb").write(b"x"))
    attempt("tag_in_place", lambda: open(song, "r+b").write(b"x"))
    attempt("append", lambda: open(song, "ab").write(b"x"))
    attempt("lrc_beside", lambda: (song.parent / "01 Song.lrc").write_text("[00:01]hi"))
    attempt("cover_jpg", lambda: (song.parent / "cover.jpg").write_bytes(b"img"))
    attempt("remove", lambda: os.remove(song))
    attempt("unlink", lambda: song.unlink())
    attempt("rename", lambda: os.rename(song, song.with_name("02.flac")))
    attempt("replace_into", lambda: os.replace(outside / "new.flac", song))
    attempt("move_out", lambda: shutil.move(str(song), str(outside / "moved.flac")))
    attempt("move_in", lambda: shutil.move(str(outside / "new.flac"), str(song.parent / "in.flac")))
    attempt("copy_in", lambda: shutil.copy2(str(outside / "new.flac"), str(song.parent / "copy.flac")))
    attempt("mkdir", lambda: (shared / "Artist" / "New").mkdir())
    attempt("rmtree", lambda: shutil.rmtree(shared / "Artist"))
    attempt("ffmpeg_out", lambda: subprocess.Popen(["ffmpeg", "-i", str(outside / "new.flac"), str(song.parent / "x.m4a")]))
    attempt("outside_write", lambda: (outside / "ok.txt").write_text("fine"))
    try:
        import mutagen.flac
        attempt("mutagen_save", lambda: mutagen.flac.FLAC(str(outside / "real.flac")))
    except ImportError:
        pass
    print(json.dumps(results))
""")


def test_nothing_changes_a_read_only_folder_in_a_real_process(tmp_path):
    shared = tmp_path / "shared"
    album = shared / "Artist" / "Album"
    album.mkdir(parents=True)
    (album / "01 Song.flac").write_bytes(b"fLaC original bytes")
    outside = tmp_path / "library"
    outside.mkdir()
    (outside / "new.flac").write_bytes(b"new")
    before = {p.relative_to(shared).as_posix(): p.read_bytes() for p in shared.rglob("*") if p.is_file()}
    script = tmp_path / "child.py"
    script.write_text(CHILD)
    repo = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    run = subprocess.run([sys.executable, str(script), repo, str(shared), str(outside)],
                         capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, run.stderr[-2000:]
    got = json.loads(run.stdout.strip().splitlines()[-1])
    assert got["read"] == "allowed" and got["outside_write"] == "allowed"
    for name in ("write", "tag_in_place", "append", "lrc_beside", "cover_jpg", "remove", "unlink",
                 "rename", "replace_into", "move_out", "move_in", "copy_in", "mkdir", "rmtree", "ffmpeg_out"):
        assert got[name] == "refused", (name, got[name])
    after = {p.relative_to(shared).as_posix(): p.read_bytes() for p in shared.rglob("*") if p.is_file()}
    assert after == before
    assert sorted(p.name for p in album.iterdir()) == ["01 Song.flac"]


def test_a_read_only_folder_holding_the_library_is_not_guarded(tmp_path):
    """marking /music read-only when the library is /music/Transfer would
    make every import fail: that folder is left out, and the log says why"""
    music = tmp_path / "music"

    class _Cfg:
        def get(self, key, default=None):
            return {"library.read_only_paths": [str(music), str(tmp_path / "nas")],
                    "soulseek.transfer_path": str(music / "Transfer"),
                    "soulseek.download_path": str(tmp_path / "downloads")}.get(key, default)
    roots = ro.load_roots(_Cfg())
    assert not ro.is_read_only(music / "Transfer" / "a.flac")
    assert ro.is_read_only(tmp_path / "nas" / "a.flac")
    assert all("music" not in r.rsplit("\\", 1)[-1].rsplit("/", 1)[-1] for r in roots)


def test_a_finding_on_a_read_only_file_isnt_raised_unless_its_fix_is_elsewhere(tmp_path):
    shared = tmp_path / "shared"
    ro.set_roots([str(shared)])
    f = str(shared / "a.flac")
    assert ro.skips_finding("library_retag", f)
    assert ro.skips_finding("missing_cover_art", f)
    assert not ro.skips_finding("incomplete_album", f)     # the missing track goes to the library
    assert not ro.skips_finding("library_retag", str(tmp_path / "mine" / "a.flac"))
    assert not ro.skips_finding("library_retag", "")
