"""Wave 1 tests: best-in-class lyrics (enhanced LRC, multi-source fallback,
ISRC + ±2s duration matching, caching & rate-limiting, AI translation & offline
romanisation, timing-offset editor, and Whisper-last-resort order)."""

from __future__ import annotations

import errno
import json
import os
import sqlite3
import struct
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from flask import Flask

from core import lyrics_editor as LED
from core import lyrics_enhanced as LE
from core import lyrics_local as LL
from core import lyrics_providers as LP
from core import lyrics_translate as LT
from core.library2 import schema as LIB2_SCHEMA
from core.settings import ConfigManager


def _make_flac(path) -> None:
    from mutagen.flac import FLAC

    si = bytearray(34)
    si[0:2] = struct.pack(">H", 4096)
    si[2:4] = struct.pack(">H", 4096)
    si[10] = 0x0A
    si[12] = 0x70
    path.write_bytes(b"fLaC" + bytes([0x80, 0x00, 0x00, 0x22]) + bytes(si) + bytes(range(256)) * 8)
    audio = FLAC(str(path))
    audio["TITLE"] = ["Song"]
    audio.save()


def _make_db(db_path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = OFF")
    for ddl in (
        LIB2_SCHEMA.LIB2_ARTISTS_DDL,
        LIB2_SCHEMA.LIB2_ALBUMS_DDL,
        LIB2_SCHEMA.LIB2_ALBUM_ARTISTS_DDL,
        LIB2_SCHEMA.LIB2_TRACKS_DDL,
        LIB2_SCHEMA.LIB2_TRACK_ARTISTS_DDL,
        LIB2_SCHEMA.LIB2_TRACK_FILES_DDL,
    ):
        conn.executescript(ddl)
    conn.commit()
    return conn


class _FakeResp:
    def __init__(self, status_code: int, payload=None, text: str = "", headers=None):
        self.status_code = status_code
        self._payload = payload
        self.text = text or (json.dumps(payload) if payload is not None else "")
        self.headers = headers or {}

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class _MemCfg:
    def __init__(self, data=None):
        self.data = data or {}

    def get(self, key, default=None):
        if key in self.data:
            return self.data[key]
        parts = key.split(".")
        cur = self.data
        for p in parts:
            if isinstance(cur, dict) and p in cur:
                cur = cur[p]
            else:
                return default
        return cur


# ── Enhanced LRC & format converters ────────────────────────────────────────


def test_ttml_conversion_preserves_words_duet_agents_and_background_vocals():
    ttml = """<?xml version="1.0" encoding="utf-8"?>
    <tt xmlns="http://www.w3.org/ns/ttml" xmlns:ttm="http://www.w3.org/ns/ttml#metadata">
      <body>
        <div>
          <p begin="00:10.000" end="00:13.000" ttm:agent="v1">
            <span begin="00:10.000" end="00:10.800">Hello </span>
            <span begin="00:10.800" end="00:12.000">world</span>
            <span ttm:role="x-bg">
              <span begin="00:12.100" end="00:12.800">ooh yeah</span>
            </span>
          </p>
          <p begin="00:14.000" end="00:16.000" ttm:agent="v2">
            <span begin="00:14.000" end="00:15.500">Answer back</span>
          </p>
        </div>
      </body>
    </tt>"""
    enh, line, plain = LE.ttml_to_enhanced_lrc(ttml)
    assert enh is not None and LE.is_enhanced_lrc(enh)
    assert line is not None and not LE.is_enhanced_lrc(line)
    assert plain == "Hello world\nAnswer back"

    parsed = LE.parse_enhanced_lrc(enh)
    assert len(parsed) == 2
    assert parsed[0]["text"] == "Hello world"
    assert len(parsed[0]["words"]) == 2
    assert parsed[0]["bg"]["text"] == "ooh yeah"
    assert parsed[1]["agent"] == "v2"
    assert parsed[1]["text"] == "Answer back"

    # Reject unsafe XML DOCTYPE/ENTITY payloads cleanly.
    unsafe = '<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><tt>&xxe;</tt>'
    assert LE.ttml_to_enhanced_lrc(unsafe) == (None, None, None)


def test_yrc_word_json_and_offset_shift_moves_both_line_and_word_stamps():
    yrc = "[10000,2000](10000,500,0)Ni (10500,600,0)hao"
    enh, line, plain = LE.yrc_to_enhanced_lrc(yrc)
    assert enh and "<00:10.00>" in enh and "<00:10.50>" in enh
    assert line == "[00:10.00]Ni hao"
    assert plain == "Ni hao"

    # Shift +500ms (show lyrics 0.5s earlier): both [mm:ss.xx] and <mm:ss.xx> move -0.50s.
    shifted = LE.shift_lrc_timestamps("[00:10.00]<00:10.00>Ni <00:10.50>hao", 500)
    assert shifted == "[00:09.50]<00:09.50>Ni <00:10.00>hao"

    # Never goes below 00:00.00.
    clamped = LE.shift_lrc_timestamps("[00:00.20]<00:00.20>hi", 2000)
    assert clamped == "[00:00.00]<00:00.00>hi"


# ── Multi-source resolver: ISRC, ±2s duration, priority, cache, rate-limit ──


def test_duration_tolerance_rejects_outside_two_seconds():
    assert LP.duration_matches(200, 200) is True
    assert LP.duration_matches(200, 202.0) is True
    assert LP.duration_matches(200, 198.0) is True
    assert LP.duration_matches(200, 202.1) is False
    assert LP.duration_matches(200, 197.5) is False
    assert LP.duration_matches(None, 240) is True


def test_multi_source_prefers_word_over_line_respects_toggles_and_caches(tmp_path, monkeypatch):
    LP.reset_provider_state()
    db_path = tmp_path / "cache.db"
    conn = _make_db(db_path)

    # LRCLIB returns line-synced only.
    fake_lrc = SimpleNamespace(
        api=object(),
        lookup_remote_lyrics=lambda **kw: SimpleNamespace(
            status="found",
            data=SimpleNamespace(
                synced_lyrics="[00:05.00]Line from lrclib",
                plain_lyrics="Line from lrclib",
                duration=200,
            ),
            error_kind="",
            reason="",
            retry_after=None,
        ),
    )
    monkeypatch.setattr("core.lyrics_client.lyrics_client", fake_lrc)

    calls = []

    class _FakeSession:
        def get(self, url, params=None, headers=None, timeout=None):
            calls.append((url, params))
            if "lyricsplus" in url:
                return _FakeResp(
                    200,
                    {
                        "metadata": {"duration": 200500, "isrc": "USRC17607839"},
                        "lyrics": [
                            {
                                "startTimeMs": 5000,
                                "syllabus": [
                                    {"text": "Word", "time": 5000, "duration": 400},
                                    {"text": "sync", "time": 5400, "duration": 500},
                                ],
                            }
                        ],
                    },
                )
            return _FakeResp(404)

    cfg = _MemCfg({
        "metadata_enhancement": {
            "lrclib_enabled": True,
            "lyrics_sources": {
                "order": ["lrclib", "paxsenix", "lyricsplus"],
                "enabled": {
                    "lrclib": True,
                    "paxsenix": False,  # switched off: must NEVER be called!
                    "lyricsplus": True,
                    "betterlyrics": False,
                    "lrcred": False,
                    "netease": False,
                    "musixmatch": False,
                },
                "prefer_word_synced": True,
            },
        }
    })

    res = LP.fetch_lyrics_multi_source(
        "Track",
        "Artist",
        duration_seconds=200,
        isrc="US-RC1-76-07839",
        config_manager=cfg,
        db_conn=conn,
        session=_FakeSession(),
    )
    assert res.status == "found"
    assert res.candidate is not None
    assert res.candidate.source == "lyricsplus"
    assert res.candidate.sync_type == "word"
    assert res.candidate.matched_by == "isrc"
    assert LE.is_enhanced_lrc(res.candidate.enhanced)
    assert not any("paxsenix" in u for u, _ in calls)

    # Second call hits cache with zero extra HTTP requests.
    calls_before = len(calls)
    LP._MEM_CACHE.clear()  # force SQLite cache read
    res2 = LP.fetch_lyrics_multi_source(
        "Track",
        "Artist",
        duration_seconds=200,
        isrc="US-RC1-76-07839",
        config_manager=cfg,
        db_conn=conn,
        session=_FakeSession(),
    )
    assert res2.status == "found" and res2.candidate.source == "lyricsplus"
    assert len(calls) == calls_before
    conn.close()


def test_transient_429_is_not_cached_and_triggers_provider_cooldown(tmp_path):
    LP.reset_provider_state()
    conn = _make_db(tmp_path / "rl.db")
    hits = {"n": 0}

    class _RateLimitSession:
        def get(self, url, params=None, headers=None, timeout=None):
            hits["n"] += 1
            return _FakeResp(429, headers={"Retry-After": "15"})

    cfg = _MemCfg({
        "metadata_enhancement": {
            "lrclib_enabled": False,
            "lyrics_sources": {
                "order": ["lrcred"],
                "enabled": {pid: (pid == "lrcred") for pid in LP.PROVIDER_IDS},
            },
        }
    })

    r1 = LP.fetch_lyrics_multi_source(
        "Song", "Artist", config_manager=cfg, db_conn=conn, session=_RateLimitSession()
    )
    assert r1.status == "unknown" and r1.retryable is True
    assert hits["n"] == 1
    # Must NOT have cached the 429 in SQLite.
    LP.ensure_lyrics_cache_schema(conn)
    assert conn.execute("SELECT COUNT(*) FROM lib2_lyrics_cache").fetchone()[0] == 0

    # Immediate second call is blocked by the cooldown limiter without firing HTTP.
    r2 = LP.fetch_lyrics_multi_source(
        "Song", "Artist", config_manager=cfg, db_conn=conn, session=_RateLimitSession()
    )
    assert r2.status == "unknown" and r2.retryable is True
    assert hits["n"] == 1
    conn.close()


def test_default_enabled_providers_only_lrclib_and_decoupled_from_download_flag():
    cfg_default = LP.get_lyrics_source_config(None)
    assert cfg_default["enabled"]["lrclib"] is True
    for pid in ("paxsenix", "lyricsplus", "betterlyrics", "lrcred", "netease", "musixmatch"):
        assert cfg_default["enabled"][pid] is False

    # Turning off post-download .lrc file generation must NOT disable LRCLIB in the player chain.
    cfg = _MemCfg({"metadata_enhancement": {"lrclib_enabled": False}})
    parsed = LP.get_lyrics_source_config(cfg)
    assert parsed["enabled"]["lrclib"] is True


def test_overall_deadline_caps_slow_provider_chain_and_returns_retryable_unknown(tmp_path, monkeypatch):
    import time as _time

    LP.reset_provider_state()
    conn = _make_db(tmp_path / "deadline.db")
    called: list[str] = []

    def _make_slow(name: str):
        def _fn(title, artist, album, duration_seconds, isrc, session, max_wait_seconds):
            called.append(name)
            _time.sleep(0.22)
            return LP.ProviderOutcome("absent", error_kind="not_found")
        return _fn

    monkeypatch.setitem(LP._PROVIDER_DISPATCH, "paxsenix", _make_slow("paxsenix"))
    monkeypatch.setitem(LP._PROVIDER_DISPATCH, "lyricsplus", _make_slow("lyricsplus"))
    monkeypatch.setitem(LP._PROVIDER_DISPATCH, "betterlyrics", _make_slow("betterlyrics"))
    monkeypatch.setitem(LP._PROVIDER_DISPATCH, "lrcred", _make_slow("lrcred"))

    cfg = _MemCfg({
        "metadata_enhancement": {
            "lyrics_sources": {
                "order": ["paxsenix", "lyricsplus", "betterlyrics", "lrcred"],
                "enabled": {
                    "lrclib": False,
                    "paxsenix": True,
                    "lyricsplus": True,
                    "betterlyrics": True,
                    "lrcred": True,
                    "netease": False,
                    "musixmatch": False,
                },
            }
        }
    })

    t0 = _time.monotonic()
    res = LP.fetch_lyrics_multi_source(
        "Slow Song",
        "Slow Artist",
        config_manager=cfg,
        db_conn=conn,
        max_wait_seconds=0.35,
    )
    elapsed = _time.monotonic() - t0
    # two 0.22 s providers fit the 0.35 s deadline; all four would be 0.88+.
    # 0.75 failed at 0.76 on a busy ci runner (dev 21e0260ab)
    assert elapsed < 0.85
    assert len(called) <= 2  # stopped once overall deadline was spent
    assert res.status == "unknown"
    assert res.retryable is True
    # Overall timeout must NOT poison the in-memory cache with a miss.
    assert len(LP._MEM_CACHE) == 0
    conn.close()


def test_whisper_stays_last_resort_after_online_sources(tmp_path, monkeypatch):
    """When LRCLIB misses, enabled online fallback runs BEFORE Whisper."""
    from core.lyrics_client import STATUS_ABSENT, LyricsClient, LyricsFetchResult

    song = tmp_path / "track.flac"
    _make_flac(song)
    order = []

    monkeypatch.setattr("core.library2.locks.blocks_file", lambda *a, **k: False)
    monkeypatch.setattr(
        LP,
        "get_lyrics_source_config",
        lambda _cfg=None: {
            "order": ["lrclib", "lrcred"],
            "enabled": {"lrclib": True, "lrcred": True},
            "prefer_word_synced": True,
        },
    )

    def _fake_ms(title, artist, **kw):
        order.append("online:" + str(kw.get("source_override")))
        return LP.MultiSourceResult(
            "found",
            candidate=LP.LyricsCandidate(
                source="lrcred",
                synced="[00:02.00]From online fallback",
                enhanced="[00:02.00]<00:02.00>From <00:02.50>online",
                plain="From online fallback",
                sync_type="word",
            ),
        )

    monkeypatch.setattr(LP, "fetch_lyrics_multi_source", _fake_ms)
    monkeypatch.setattr("core.whisper_lyrics.is_enabled", lambda _cfg=None: True)
    monkeypatch.setattr(
        "core.whisper_lyrics.generate_lyrics_for_file",
        lambda *a, **k: order.append("whisper") or {"success": True},
    )

    client = LyricsClient.__new__(LyricsClient)
    client.api = object()
    client.check_remote_lyrics = lambda *a, **k: LyricsFetchResult(STATUS_ABSENT)

    ok, reason = client.create_lrc_file_detailed(str(song), "Song", "Artist")
    assert ok is True and reason is None
    assert order == ["online:lrcred"]  # Whisper was NOT invoked because online fallback hit!
    assert (tmp_path / "track.lrc").exists()
    assert (tmp_path / "track.elrc").exists()


# ── AI translation, offline romanisation, and encryption secret ─────────────


def test_offline_romanisation_for_hangul_kana_and_cyrillic():
    assert LT.romanise_line("사랑해") == "saranghae"
    assert LT.romanise_line("またあした") == "mataashita"
    assert LT.romanise_line("きょう") == "kyou"
    assert LT.romanise_line("きって") == "kitte"
    assert LT.romanise_line("Привет") == "Privet"
    assert LT.has_non_latin_script("사랑해") is True
    assert LT.has_non_latin_script("Hello world") is False


def test_ai_translation_caches_per_track_and_language_and_redacts_key(tmp_path):
    assert "lyrics_ai.api_key" in ConfigManager._SENSITIVE_PATHS

    conn = _make_db(tmp_path / "trans.db")
    cfg = _MemCfg({
        "lyrics_ai": {
            "enabled": True,
            "base_url": "http://localhost:11434/v1",
            "api_key": "secret-token-xyz",
            "model": "llama3.2",
            "target_language": "en",
        }
    })
    pub = LT.ai_public_status(cfg)
    assert pub["configured"] is True
    assert "api_key" not in pub
    assert "secret-token-xyz" not in json.dumps(pub)

    http_calls = {"n": 0}

    class _FakeAISession:
        def post(self, url, json=None, headers=None, timeout=None):
            http_calls["n"] += 1
            assert url == "http://localhost:11434/v1/chat/completions"
            assert headers.get("Authorization") == "Bearer secret-token-xyz"
            return _FakeResp(
                200,
                {
                    "choices": [
                        {
                            "message": {
                                "content": '{"lines": [{"index": 0, "translation": "Your name"}, {"index": 1, "translation": "See you tomorrow"}]}'
                            }
                        }
                    ]
                },
            )

    r1 = LT.translate_or_romanise_lyrics(
        ["君の名前", "また明日"],
        track_id=42,
        target_language="en",
        mode="translate",
        config_manager=cfg,
        db_conn=conn,
        session=_FakeAISession(),
    )
    assert r1["success"] is True and r1["cached"] is False
    assert r1["lines"][0]["translation"] == "Your name"
    assert http_calls["n"] == 1

    # Second call for same track + language + lyrics hits SQLite cache (0 HTTP calls).
    r2 = LT.translate_or_romanise_lyrics(
        ["君の名前", "また明日"],
        track_id=42,
        target_language="en",
        mode="translate",
        config_manager=cfg,
        db_conn=conn,
        session=_FakeAISession(),
    )
    assert r2["success"] is True and r2["cached"] is True
    assert http_calls["n"] == 1

    # Different language triggers fresh AI call.
    r3 = LT.translate_or_romanise_lyrics(
        ["君の名前", "また明日"],
        track_id=42,
        target_language="es",
        mode="translate",
        config_manager=cfg,
        db_conn=conn,
        session=_FakeAISession(),
    )
    assert r3["success"] is True and r3["cached"] is False
    assert http_calls["n"] == 2
    conn.close()


# ── Timing-offset lyrics editor & player routes ─────────────────────────────


def test_offset_editor_shifts_lrc_elrc_and_embedded_tags_and_respects_lock(tmp_path, monkeypatch):
    db_path = tmp_path / "edit.db"
    conn = _make_db(db_path)
    song = tmp_path / "01 Song.flac"
    _make_flac(song)
    (tmp_path / "01 Song.lrc").write_text("[00:10.00]Hello world\n", encoding="utf-8")
    (tmp_path / "01 Song.elrc").write_text(
        "[00:10.00]<00:10.00>Hello <00:10.50>world\n", encoding="utf-8"
    )

    conn.execute("INSERT INTO lib2_artists (id, name) VALUES (1, 'Artist')")
    conn.execute("INSERT INTO lib2_albums (id, primary_artist_id, title) VALUES (1, 1, 'Album')")
    conn.execute(
        "INSERT INTO lib2_tracks (id, album_id, title, duration, isrc) "
        "VALUES (10, 1, 'Song', 200000, 'USRC17607839')"
    )
    conn.execute(
        "INSERT INTO lib2_track_files (id, track_id, path, is_primary, file_state) "
        "VALUES (1, 10, ?, 1, 'active')",
        (str(song),),
    )
    conn.commit()

    # Locked album must refuse edit.
    monkeypatch.setattr("core.library2.locks.blocks_file", lambda *a, **k: True)
    locked_res = LED.shift_track_lyrics_offset(
        conn, 10, 500, resolve_fn=lambda p: p
    )
    assert locked_res["success"] is False and locked_res.get("locked") is True

    # Unlocked album shifts both .lrc and .elrc and embeds in FLAC tags.
    monkeypatch.setattr("core.library2.locks.blocks_file", lambda *a, **k: False)
    res = LED.shift_track_lyrics_offset(conn, 10, 500, resolve_fn=lambda p: p)
    assert res["success"] is True
    assert res["synced"] == "[00:09.50]Hello world"
    assert res["enhanced"] == "[00:09.50]<00:09.50>Hello <00:10.00>world"
    assert "[00:09.50]Hello world" in (tmp_path / "01 Song.lrc").read_text(encoding="utf-8")
    assert "<00:09.50>Hello <00:10.00>world" in (tmp_path / "01 Song.elrc").read_text(encoding="utf-8")

    embedded_synced, _ = LL.read_embedded(str(song))
    assert embedded_synced == "[00:09.50]Hello world"
    conn.close()


def _add_track_with_file(conn, song, track_id: int = 10) -> None:
    _make_flac(song)
    conn.execute("INSERT OR IGNORE INTO lib2_artists (id, name) VALUES (1, 'Artist')")
    conn.execute("INSERT OR IGNORE INTO lib2_albums (id, primary_artist_id, title) VALUES (1, 1, 'Album')")
    conn.execute(
        "INSERT INTO lib2_tracks (id, album_id, title, duration) VALUES (?, 1, ?, 200000)",
        (track_id, song.stem),
    )
    conn.execute(
        "INSERT INTO lib2_track_files (id, track_id, path, is_primary, file_state) "
        "VALUES (?, ?, ?, 1, 'active')",
        (track_id, track_id, str(song)),
    )
    conn.commit()


@pytest.mark.parametrize("name", [
    "03 - Mr. Brightside",
    "01. Song",
    "02 - Song (feat. Someone)",
    "04 - Greatest Hits Vol. 2",
])
def test_offset_editor_writes_beside_a_file_with_a_dot_in_its_name(tmp_path, monkeypatch, name):
    monkeypatch.setattr("core.library2.locks.blocks_file", lambda *a, **k: False)
    conn = _make_db(tmp_path / "edit.db")
    album = tmp_path / "album"
    album.mkdir()
    song = album / f"{name}.flac"
    _add_track_with_file(conn, song)
    (album / f"{name}.lrc").write_text("[00:10.00]Hello world\n", encoding="utf-8")
    (album / f"{name}.elrc").write_text("[00:10.00]<00:10.00>Hello <00:10.50>world\n", encoding="utf-8")

    res = LED.shift_track_lyrics_offset(conn, 10, 500, resolve_fn=lambda p: p)
    conn.close()

    assert res["success"] is True
    assert sorted(p.name for p in album.iterdir()) == sorted(f"{name}{ext}" for ext in (".flac", ".lrc", ".elrc"))
    # what the player reads the next time the song is opened
    local = LL.read_local_rich(str(song))
    assert local["synced"] == "[00:09.50]Hello world"
    assert local["enhanced"] == "[00:09.50]<00:09.50>Hello <00:10.00>world"


def test_plain_lyrics_edit_leaves_another_songs_sidecar_alone(tmp_path, monkeypatch):
    monkeypatch.setattr("core.library2.locks.blocks_file", lambda *a, **k: False)
    conn = _make_db(tmp_path / "edit.db")
    song = tmp_path / "Intro. Reprise.flac"
    _add_track_with_file(conn, song)
    other = tmp_path / "Intro.txt"
    other.write_text("the other song\n", encoding="utf-8")

    res = LED.save_track_lyrics(conn, 10, plain="my words", resolve_fn=lambda p: p)
    conn.close()

    assert res["success"] is True
    assert other.read_text(encoding="utf-8") == "the other song\n"
    assert (tmp_path / "Intro. Reprise.txt").read_text(encoding="utf-8") == "my words\n"


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_offset_editor_keeps_the_sidecar_readable_for_other_users(tmp_path, monkeypatch):
    monkeypatch.setattr("core.library2.locks.blocks_file", lambda *a, **k: False)
    conn = _make_db(tmp_path / "edit.db")
    album = tmp_path / "album"
    album.mkdir()
    album.chmod(0o755)
    song = album / "01 Song.flac"
    _add_track_with_file(conn, song)
    lrc = album / "01 Song.lrc"
    lrc.write_text("[00:10.00]<00:10.00>Hello\n", encoding="utf-8")
    lrc.chmod(0o664)

    res = LED.shift_track_lyrics_offset(conn, 10, 500, resolve_fn=lambda p: p)
    conn.close()

    assert res["success"] is True
    assert lrc.stat().st_mode & 0o777 == 0o664
    assert (album / "01 Song.elrc").stat().st_mode & 0o777 == 0o644


def test_offset_editor_shifts_no_sidecar_when_one_cannot_be_written(tmp_path, monkeypatch):
    """a retry would shift the one that was written a second time"""
    monkeypatch.setattr("core.library2.locks.blocks_file", lambda *a, **k: False)
    conn = _make_db(tmp_path / "edit.db")
    song = tmp_path / "01 Song.flac"
    _add_track_with_file(conn, song)
    before = {
        "01 Song.lrc": "[00:10.00]Hello world\n",
        "01 Song.elrc": "[00:10.00]<00:10.00>Hello <00:10.50>world\n",
    }
    for name, text in before.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    files = sorted(p.name for p in tmp_path.iterdir())

    real_fdopen, opened = os.fdopen, []

    def _second_one_fails(fd, *args, **kwargs):
        fh = real_fdopen(fd, *args, **kwargs)
        opened.append(fd)
        if len(opened) == 2:
            fh.close()
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        return fh

    monkeypatch.setattr(LED.os, "fdopen", _second_one_fails)
    res = LED.shift_track_lyrics_offset(conn, 10, 500, resolve_fn=lambda p: p)
    conn.close()

    assert res["success"] is False
    assert {name: (tmp_path / name).read_text(encoding="utf-8") for name in before} == before
    assert sorted(p.name for p in tmp_path.iterdir()) == files
    assert os.strerror(errno.ENOSPC) in res["error"]


def test_offset_editor_puts_the_first_sidecar_back_when_the_second_cannot_be_replaced(tmp_path, monkeypatch):
    monkeypatch.setattr("core.library2.locks.blocks_file", lambda *a, **k: False)
    conn = _make_db(tmp_path / "edit.db")
    song = tmp_path / "01 Song.flac"
    _add_track_with_file(conn, song)
    elrc = tmp_path / "01 Song.elrc"
    elrc.write_text("[00:10.00]<00:10.00>Hello <00:10.50>world\n", encoding="utf-8")
    (tmp_path / "01 Song.lrc").mkdir()  # os.replace refuses it, like a file another program holds
    files = sorted(p.name for p in tmp_path.iterdir())

    for _attempt in range(2):
        res = LED.shift_track_lyrics_offset(conn, 10, 500, resolve_fn=lambda p: p)
        assert res["success"] is False
        assert elrc.read_text(encoding="utf-8") == "[00:10.00]<00:10.00>Hello <00:10.50>world\n"
        assert sorted(p.name for p in tmp_path.iterdir()) == files

    # nothing to put back: the new one goes away again
    elrc.unlink()
    with pytest.raises(OSError):
        LED._write_texts_atomic({str(elrc): "new", str(tmp_path / "01 Song.lrc"): "new"})
    assert not elrc.exists()
    conn.close()


@pytest.mark.parametrize("encoding", ["latin-1", "utf-16"])
def test_offset_editor_leaves_a_sidecar_that_is_not_utf8_alone(tmp_path, monkeypatch, encoding):
    monkeypatch.setattr("core.library2.locks.blocks_file", lambda *a, **k: False)
    conn = _make_db(tmp_path / "edit.db")
    song = tmp_path / "01 Song.flac"
    _add_track_with_file(conn, song)
    lrc = tmp_path / "01 Song.lrc"
    before = "[00:10.00]Canción\n".encode(encoding)
    lrc.write_bytes(before)

    res = LED.shift_track_lyrics_offset(
        conn, 10, 500, resolve_fn=lambda p: p, fallback_synced="[00:50.00]other words")
    conn.close()

    assert res["success"] is False
    assert "01 Song.lrc is not UTF-8" in res["error"]
    assert lrc.read_bytes() == before


def test_offset_editor_does_not_replace_a_sidecar_it_cannot_read(tmp_path, monkeypatch):
    monkeypatch.setattr("core.library2.locks.blocks_file", lambda *a, **k: False)
    conn = _make_db(tmp_path / "edit.db")
    song = tmp_path / "01 Song.flac"
    _add_track_with_file(conn, song)
    lrc = tmp_path / "01 Song.lrc"
    lrc.write_text("[00:10.00]Hello world\n", encoding="utf-8")

    def _denied(path, *args, **kwargs):
        if str(path) == str(lrc):
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(path))
        return open(path, *args, **kwargs)

    for module in (LED, LL):
        monkeypatch.setattr(module, "open", _denied, raising=False)
    res = LED.shift_track_lyrics_offset(
        conn, 10, 500, resolve_fn=lambda p: p, fallback_synced="[00:50.00]other words")
    conn.close()

    assert res["success"] is False
    assert res["error"] == f"Could not read 01 Song.lrc: {os.strerror(errno.EACCES)}"
    assert lrc.read_text(encoding="utf-8") == "[00:10.00]Hello world\n"


def test_player_lyrics_routes_offset_auth_and_rich_payload(tmp_path, monkeypatch):
    import api.player_tracks as pt

    db_path = tmp_path / "routes.db"
    conn = _make_db(db_path)
    song = tmp_path / "song.flac"
    _make_flac(song)
    (tmp_path / "song.lrc").write_text("[00:05.00]사랑해\n", encoding="utf-8")
    (tmp_path / "song.elrc").write_text("[00:05.00]<00:05.00>사랑해\n", encoding="utf-8")

    conn.execute("INSERT INTO lib2_artists (id, name) VALUES (1, 'Artist')")
    conn.execute("INSERT INTO lib2_albums (id, primary_artist_id, title) VALUES (1, 1, 'Album')")
    conn.execute(
        "INSERT INTO lib2_tracks (id, album_id, title, duration, isrc) "
        "VALUES (7, 1, 'Love', 180000, 'KRA001234567')"
    )
    conn.execute(
        "INSERT INTO lib2_track_files (id, track_id, path, is_primary, file_state) "
        "VALUES (1, 7, ?, 1, 'active')",
        (str(song),),
    )
    conn.commit()
    conn.close()

    class _DB:
        def _get_connection(self):
            c = sqlite3.connect(str(db_path))
            c.row_factory = sqlite3.Row
            return c

    monkeypatch.setattr("database.music_database.get_database", lambda: _DB())
    monkeypatch.setattr(
        "core.player.playable.resolve",
        lambda kind, tid: SimpleNamespace(mode="file", path=str(song)),
    )
    monkeypatch.setattr("core.library2.paths.resolve_lib2_path", lambda p, cfg=None: p)
    monkeypatch.setattr("core.library2.locks.blocks_file", lambda *a, **k: False)
    monkeypatch.setattr("core.permissions.can", lambda *a, **k: True)

    app = Flask(__name__)
    app.register_blueprint(pt.bp)
    client = app.test_client()

    # GET lyrics returns both line-synced and enhanced word-synced LRC.
    r_get = client.get("/api/player/lyrics/track/7")
    assert r_get.status_code == 200
    body = r_get.get_json()
    assert body["success"] is True
    assert body["sync_type"] == "word"
    assert "<00:05.00>" in body["enhanced"]
    assert body["synced"] == "[00:05.00]사랑해"

    # POST translate (romanise) works offline for Korean Hangul.
    r_rom = client.post("/api/player/lyrics/track/7/translate", json={"mode": "romanise"})
    assert r_rom.status_code == 200
    rom_body = r_rom.get_json()
    assert rom_body["success"] is True
    assert rom_body["lines"][0]["romanisation"] == "saranghae"

    # POST offset refuses non-admin (403) and succeeds for admin (200).
    monkeypatch.setattr("core.profile_context.is_admin_request", lambda: False)
    r_denied = client.post("/api/player/lyrics/track/7/offset", json={"offset_ms": 500})
    assert r_denied.status_code == 403

    monkeypatch.setattr("core.profile_context.is_admin_request", lambda: True)
    r_ok = client.post("/api/player/lyrics/track/7/offset", json={"offset_ms": 500})
    assert r_ok.status_code == 200
    assert r_ok.get_json()["synced"] == "[00:04.50]사랑해"
    assert r_ok.get_json()["enhanced"] == "[00:04.50]<00:04.50>사랑해"
