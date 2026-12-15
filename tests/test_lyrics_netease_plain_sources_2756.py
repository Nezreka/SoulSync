"""NetEase's encrypted reply outside China, and LRCLIB plain-only lyrics
stopping the search for synced ones (#2756). the tests are the reporter's."""

from __future__ import annotations

from core import lyrics_providers as LP
from core.lyrics_client import STATUS_FOUND, LyricsClient, LyricsFetchResult
from tests.test_lyrics_wave1 import _FakeResp, _make_db, _make_flac, _MemCfg

# what music.163.com/api/search/get/web answered from a German IP (2026-12-13):
# HTTP 200, "code": 200, "result" is a hex string instead of {"songs": [...]}
ENCRYPTED = {"code": 200, "result": "35b1748964af8a7c1d883e3a6f3c773bc17825b13a7449faa095beda502ab3e8"}


def test_netease_encrypted_reply_is_a_plain_miss(tmp_path):
    LP.reset_provider_state()
    conn = _make_db(tmp_path / "ne.db")
    hits = {"n": 0}

    class _AbroadSession:
        def get(self, url, params=None, headers=None, timeout=None):
            hits["n"] += 1
            return _FakeResp(200, payload=ENCRYPTED)

    cfg = _MemCfg({"metadata_enhancement": {"lyrics_sources": {
        "order": ["netease"], "enabled": {pid: (pid == "netease") for pid in LP.PROVIDER_IDS}}}})
    r1 = LP.fetch_lyrics_multi_source("Keeper of My Heart", "Artist", config_manager=cfg,
                                      db_conn=conn, session=_AbroadSession())
    LP.ensure_lyrics_cache_schema(conn)
    cached = conn.execute("SELECT COUNT(*) FROM lib2_lyrics_cache").fetchone()[0]
    r2 = LP.fetch_lyrics_multi_source("Keeper of My Heart", "Artist", config_manager=cfg,
                                      db_conn=conn, session=_AbroadSession())
    print(f"\nG netease: 1st {r1.status} | cached rows {cached} | 2nd {r2.status} | requests sent {hits['n']}")
    conn.close()
    assert r1.status == "absent" and cached == 1 and hits["n"] == 1


def test_lrclib_plain_only_still_asks_the_other_sources_for_synced(tmp_path, monkeypatch):
    song = tmp_path / "track.flac"
    _make_flac(song)
    asked = []
    monkeypatch.setattr("core.library2.locks.blocks_file", lambda *a, **k: False)
    monkeypatch.setattr(LP, "get_lyrics_source_config", lambda _cfg=None: {
        "order": ["lrclib", "paxsenix"], "enabled": {"lrclib": True, "paxsenix": True},
        "prefer_word_synced": True})

    def _fake_ms(title, artist, **kw):
        asked.append(kw.get("source_override"))
        return LP.MultiSourceResult("found", candidate=LP.LyricsCandidate(
            source="paxsenix", synced="[00:02.00]Synced line", plain="Synced line", sync_type="line"))
    monkeypatch.setattr(LP, "fetch_lyrics_multi_source", _fake_ms)

    client = LyricsClient.__new__(LyricsClient)
    client.api = object()
    client.check_remote_lyrics = lambda *a, **k: LyricsFetchResult(
        STATUS_FOUND, data=type("R", (), {"synced_lyrics": None, "plain_lyrics": "Plain line"})())
    ok, _reason = client.create_lrc_file_detailed(str(song), "Song", "Artist")
    files = sorted(p.name for p in tmp_path.iterdir() if p.suffix in (".lrc", ".txt", ".elrc"))
    print(f"\nI plain-only LRCLIB: ok={ok} | other sources asked: {asked} | files: {files}")
    assert asked == ["paxsenix"] and files == ["track.lrc"]


def test_lrclib_plain_only_keeps_the_plain_lyrics_when_no_source_has_synced(tmp_path, monkeypatch):
    song = tmp_path / "track.flac"
    _make_flac(song)
    monkeypatch.setattr("core.library2.locks.blocks_file", lambda *a, **k: False)
    monkeypatch.setattr(LP, "get_lyrics_source_config", lambda _cfg=None: {
        "order": ["lrclib", "paxsenix"], "enabled": {"lrclib": True, "paxsenix": True},
        "prefer_word_synced": True})
    monkeypatch.setattr(LP, "fetch_lyrics_multi_source",
                        lambda *a, **k: LP.MultiSourceResult("found", candidate=LP.LyricsCandidate(
                            source="paxsenix", plain="Plain elsewhere", sync_type="plain")))
    client = LyricsClient.__new__(LyricsClient)
    client.api = object()
    client.check_remote_lyrics = lambda *a, **k: LyricsFetchResult(
        STATUS_FOUND, data=type("R", (), {"synced_lyrics": None, "plain_lyrics": "Plain line"})())
    ok, _reason = client.create_lrc_file_detailed(str(song), "Song", "Artist")
    assert ok is True and (tmp_path / "track.txt").read_text(encoding="utf-8") == "Plain line"
    assert not (tmp_path / "track.lrc").exists()


def test_another_sources_lyrics_honour_the_sidecar_setting(tmp_path, monkeypatch):
    """lyrics_write_sidecar off: LRClib's own path wrote no file, but the
    other-sources fallback wrote one anyway"""
    song = tmp_path / "track.flac"
    _make_flac(song)
    monkeypatch.setattr("core.library2.locks.blocks_file", lambda *a, **k: False)
    monkeypatch.setattr(LP, "get_lyrics_source_config", lambda _cfg=None: {
        "order": ["lrclib", "paxsenix"], "enabled": {"lrclib": True, "paxsenix": True},
        "prefer_word_synced": True})
    monkeypatch.setattr(LP, "fetch_lyrics_multi_source", lambda *a, **k: LP.MultiSourceResult(
        "found", candidate=LP.LyricsCandidate(source="paxsenix", synced="[00:02.00]x", plain="x",
                                              sync_type="line")))
    import core.metadata.common as mc
    monkeypatch.setattr(mc, "get_config_manager", lambda: _MemCfg(
        {"metadata_enhancement": {"lyrics_write_sidecar": False}}))
    client = LyricsClient.__new__(LyricsClient)
    client.api = object()
    embedded = []
    client._embed_lyrics = lambda path, text, **k: embedded.append(text)
    client.check_remote_lyrics = lambda *a, **k: LyricsFetchResult("absent")
    ok, _ = client.create_lrc_file_detailed(str(song), "Song", "Artist")
    assert ok is True and embedded == ["[00:02.00]x"]
    assert not [p for p in tmp_path.iterdir() if p.suffix in (".lrc", ".txt", ".elrc")]

