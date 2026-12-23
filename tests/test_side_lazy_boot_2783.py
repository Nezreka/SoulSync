"""a side that's off doesn't load at all (#2783), for real: a server
started with every side but music off has none of their api or worker code
imported, answers their shared reads empty, and turning one on loads it and
starts its workers, no restart.

runs the server import in a child process (its own temp databases and
config), so this process's modules don't count."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# every side but music switched off in the app
SWITCHED_OFF = textwrap.dedent('''
    import json
    from database.music_database import MusicDatabase
    db = MusicDatabase()
    db.set_metadata("ui_features_off:1", json.dumps(["podcasts", "audiobooks", "video", "games"]))
    db.set_metadata("ui_features_paused", json.dumps(["podcasts", "audiobooks", "video", "games"]))
    db.set_metadata("ui_features_paused_from_setup", "1")
''')

WHILE_OFF = textwrap.dedent('''
    import json, os, sys
    import web_server
    from core import side_routes, sides, ui_features

    NEVER = ("api.video", "api.games", "api.podcasts", "api.audiobooks",
             "core.video.repair", "core.video.subtitles", "core.video.markers",
             "core.video.preview_thumbs_job", "core.video.download_monitor",
             "core.video.folder_watch", "core.video.import_folder",
             "core.games.download_monitor", "core.games.events", "core.games.service",
             "core.audiobook_download_monitor", "core.audiobook_database",
             "core.podcast_automation", "core.player.chapter_thumbs")
    def _side(m):
        return any(m == n or m.startswith(n + ".") for n in NEVER)
    loaded = sorted(m for m in sys.modules if _side(m))
    print("LOADED_WHILE_OFF", json.dumps(loaded))

    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s["profile_id"] = 1
    r = c.get("/api/video/downloads/active")
    print("OFF_READ", r.status_code, json.dumps(r.get_json()))
    print("OFF_WORK", c.post("/api/video/scan", json={}).status_code)
    print("OFF_OTHER", c.get("/api/games/library").status_code)
    r = c.get("/api/video/search?q=alien")
    print("OFF_SEARCH", r.status_code, json.dumps(r.get_json()))
    r = c.get("/api/player/home-layout")
    from core.player import home_layout
    rows = [x["id"] for x in (r.get_json() or {}).get("layout", {}).get("rows", [])]
    print("OFF_HOME", r.status_code, json.dumps(sorted({home_layout.row_side(x) or "shared" for x in rows})))
    print("STILL_UNLOADED", json.dumps(sorted(m for m in sys.modules if _side(m))))
''')

BACK_ON = textwrap.dedent('''
    # one profile shows movies & tv again and the pause goes: on, live
    ui_features.save_off(db, 1, ["podcasts", "audiobooks", "games"])
    ui_features.set_paused(db, "video", False)
    sides.changed(wait=True)
    r = c.get("/api/video/requests/counts")
    print("ON_READ", r.status_code, json.dumps(r.get_json()))
    print("ON_LOADED", "api.video" in sys.modules, side_routes.loaded("video"))
    r = c.get("/api/player/home-layout")
    rows = [x["id"] for x in (r.get_json() or {}).get("layout", {}).get("rows", [])]
    print("ON_HOME", r.status_code, json.dumps(sorted({home_layout.row_side(x) or "shared" for x in rows})))
    running = sorted(w.name for w in sides.workers("video") if w.running)
    print("ON_WORKERS", json.dumps(running))
    print("GAMES_STILL_OFF", "core.games.download_monitor" in sys.modules)
''')

DONE = textwrap.dedent('''
    print("DONE yes")
    sys.stdout.flush()
    os._exit(0)
''')


def _run(tmp_path, *parts, **more_env):
    env = dict(os.environ)
    for key, rel in (("DATABASE_PATH", "music_library.db"), ("VIDEO_DATABASE_PATH", "video_library.db"),
                     ("AUDIOBOOK_DATABASE_PATH", "audiobooks.db"), ("GAMES_DATABASE_PATH", "games_library.db"),
                     ("PLAYER_DATABASE_PATH", "player.db"), ("SOULSYNC_CONFIG_PATH", "config.json"),
                     ("SOULSYNC_IMAGE_CACHE_DIR", "img"), ("SOULSYNC_SA_IMAGE_DIR", "sa"),
                     ("SOULSYNC_SONG_CACHE_DIR", "song"), ("SOULSYNC_LOG_FILE", "app.log"),
                     ("SOULSYNC_PLAYLIST_COVER_DIR", "covers"), ("SOULSYNC_AVATAR_DIR", "avatars"),
                     ("GAMES_ART_CACHE_DIR", "games_art")):
        env[key] = str(tmp_path / rel)
    env.update(SOULSYNC_NO_DISCOVER_WARMUP="1", SOULSYNC_NO_LIBRARY_BACKGROUND="1",
               PYTHONPATH=ROOT, SOULSYNC_TEST_DB_READY="1", **more_env)
    out = subprocess.run([sys.executable, "-c", "".join(parts) + DONE], cwd=str(tmp_path), env=env,
                         capture_output=True, text=True, timeout=900)
    lines = {}
    for line in out.stdout.splitlines():
        key, _, rest = line.partition(" ")
        if key.isupper():
            lines[key] = rest
    assert "DONE" in lines, out.stdout[-3000:] + out.stderr[-3000:]
    return lines


def _nothing_of_a_side(got):
    assert json.loads(got["LOADED_WHILE_OFF"]) == []
    status, _, body = got["OFF_READ"].partition(" ")
    assert status == "200" and json.loads(body) == {"downloads": [], "side_off": "video"}
    assert got["OFF_WORK"] == "409"
    assert got["OFF_OTHER"] == "404"
    status, _, body = got["OFF_SEARCH"].partition(" ")
    assert status == "200" and json.loads(body) == {"results": [], "query": "alien", "side_off": "video"}
    status, _, body = got["OFF_HOME"].partition(" ")
    assert status == "200" and json.loads(body) == ["shared"]   # music and live tv only
    # answering those loaded nothing either
    assert json.loads(got["STILL_UNLOADED"]) == []


def test_music_only_from_outside_boots_with_music_alone(tmp_path):
    """SOULSYNC_MUSIC_ONLY=1 on a brand new install (#2973): nobody hid or
    switched off a thing in the app"""
    _nothing_of_a_side(_run(tmp_path, WHILE_OFF, SOULSYNC_MUSIC_ONLY="1"))
    # not one database of theirs was even made
    made = sorted(p.name for p in tmp_path.glob("*.db"))
    assert "music_library.db" in made
    assert not {"video_library.db", "games_library.db", "audiobooks.db"} & set(made), made


def test_an_off_side_loads_nothing_and_comes_on_live(tmp_path):
    got = _run(tmp_path, SWITCHED_OFF, WHILE_OFF, BACK_ON)
    _nothing_of_a_side(got)
    status, _, body = got["ON_READ"].partition(" ")
    assert status == "200" and "side_off" not in json.loads(body) and "pending" in json.loads(body)
    assert got["ON_LOADED"] == "True True"
    status, _, body = got["ON_HOME"].partition(" ")
    assert status == "200" and json.loads(body) == ["shared", "video"]
    running = json.loads(got["ON_WORKERS"])
    for name in ("video download monitor", "video repair worker", "skip markers",
                 "preview thumbnails", "video turn-on chores"):
        assert name in running, running
    # games stayed off: its monitor never loaded
    assert got["GAMES_STILL_OFF"] == "False"
