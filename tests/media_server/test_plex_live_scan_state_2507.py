"""#2507: the Plex scan probe reads live state on every poll.

Single-library mode read ``refreshing`` off the cached LibrarySection, so a
flag that was true when it was fetched stayed true: the scan automation
waited out its 30 minutes after Plex had long finished. The probe now asks
/library/sections (and /activities) each time, picks the configured section
by key, and raises when the state can't be read, so callers keep waiting
under their own timeout instead of calling it done.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from core.plex_client import PlexClient
from tests.media_server.plex_xml_fakes import XmlServer, activities_xml, sections_xml


def _client(server, *, all_mode=False, music_library=None):
    c = PlexClient.__new__(PlexClient)
    c.server = server
    c.music_library = music_library
    c._all_libraries_mode = all_mode
    c.ensure_connection = lambda: True
    return c


def _cached(key, refreshing):
    """a LibrarySection as cached at connect time"""
    return SimpleNamespace(key=key, title="Music", refreshing=refreshing)


def test_a_cached_true_flag_does_not_outlive_the_scan():
    server = XmlServer({
        "/library/sections": sections_xml([("1", "artist", "Music", "0")]),
        "/activities": activities_xml(),
    })
    client = _client(server, music_library=_cached(1, True))   # cached mid-scan
    assert client.is_library_scanning() is False
    assert "/library/sections" in server.queries


def test_a_live_refreshing_section_is_still_scanning():
    server = XmlServer({"/library/sections": sections_xml([("1", "artist", "Music", "1")])})
    assert _client(server, music_library=_cached(1, False)).is_library_scanning() is True


def test_the_configured_section_is_picked_by_key_not_by_name():
    """two music sections with the same name: only the configured one counts"""
    server = XmlServer({
        "/library/sections": sections_xml([("1", "artist", "Music", "1"), ("2", "artist", "Music", "0")]),
        "/activities": activities_xml(),
    })
    assert _client(server, music_library=_cached(2, False)).is_library_scanning() is False
    assert _client(server, music_library=_cached(1, False)).is_library_scanning() is True


def test_combined_mode_waits_while_any_music_section_scans():
    server = XmlServer({
        "/library/sections": sections_xml([
            ("1", "artist", "Music", "0"), ("2", "artist", "Music 2", "1"), ("3", "movie", "Movies", "1")]),
    })
    assert _client(server, all_mode=True).is_library_scanning() is True
    server.responses["/library/sections"] = sections_xml([
        ("1", "artist", "Music", "0"), ("2", "artist", "Music 2", "0"), ("3", "movie", "Movies", "1")])
    server.responses["/activities"] = activities_xml()
    assert _client(server, all_mode=True).is_library_scanning() is False   # a movie scan isn't ours


def test_an_activity_on_the_section_counts_by_its_id():
    server = XmlServer({
        "/library/sections": sections_xml([("4", "artist", "Musique", "0")]),
        "/activities": activities_xml([("library.refresh", "Scanning", "4")]),
    })
    assert _client(server, music_library=_cached(4, False)).is_library_scanning() is True
    server.responses["/activities"] = activities_xml([("library.scan", "Scanning Musique", "9")])
    assert _client(server, music_library=_cached(4, False)).is_library_scanning() is False


@pytest.mark.parametrize("failure", [
    {"/library/sections": ConnectionError("timed out")},
    {"/library/sections": sections_xml([("2", "artist", "Other", "0")])},      # section gone
    {"/library/sections": sections_xml([("1", "artist", "Music", "maybe")])},  # unreadable flag
])
def test_an_unreadable_state_raises_instead_of_reading_as_done(failure):
    with pytest.raises(Exception):
        _client(XmlServer(failure), music_library=_cached(1, False)).is_library_scanning()


def test_not_connected_raises():
    client = _client(None)
    client.ensure_connection = lambda: False
    with pytest.raises(ConnectionError):
        client.is_library_scanning()


def test_the_scan_completion_check_waits_on_an_unreadable_state():
    """the web scan manager reads a raising probe as still scanning"""
    from core.web_scan_manager import WebScanManager
    mgr = WebScanManager.__new__(WebScanManager)
    bad = _client(XmlServer({"/library/sections": ConnectionError("down")}), music_library=_cached(1, False))
    mgr._current_server_type = "plex"
    mgr._engine = SimpleNamespace(client=lambda _t: bad)
    assert mgr._server_still_scanning() is True


def test_a_real_scan_activity_type_counts():
    """plex reports a library scan as library.update.section"""
    server = XmlServer({
        "/library/sections": sections_xml([("1", "artist", "Music", "0")]),
        "/activities": activities_xml([("library.update.section", "Scanning Music", "1")]),
    })
    assert _client(server, music_library=_cached(1, False)).is_library_scanning() is True
    server.responses["/activities"] = activities_xml([("media.generate.bif", "Thumbnails", "1")])
    assert _client(server, music_library=_cached(1, False)).is_library_scanning() is False


def test_a_recreated_library_is_found_by_its_name():
    """deleted and made again: a new key, the same name"""
    server = XmlServer({
        "/library/sections": sections_xml([("7", "artist", "Music", "1")]),
    })
    assert _client(server, music_library=_cached(1, False)).is_library_scanning() is True


def test_two_sections_with_the_name_and_no_key_match_is_unknown():
    server = XmlServer({
        "/library/sections": sections_xml([("7", "artist", "Music", "0"), ("8", "artist", "Music", "0")]),
    })
    with pytest.raises(LookupError):
        _client(server, music_library=_cached(1, False)).is_library_scanning()
