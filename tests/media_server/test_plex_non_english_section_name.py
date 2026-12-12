"""Pin Plex scan-trigger + scan-status methods against non-English
section names — issue #535.

Background
----------

A Plex server with the music library named "Música" (Spanish),
"Musique" (French), "Musik" (German), etc. — type still
``artist`` — would have ``_find_music_library`` correctly
auto-detect the section by type. ``self.music_library`` was
populated correctly. Read methods (``get_artists`` etc.) routed
through ``_get_music_sections`` which returned ``[self.music_library]``
and worked.

But ``trigger_library_scan`` and ``is_library_scanning`` ignored
``self.music_library`` and called ``self.server.library.section(library_name)``
with a hardcoded ``"Music"`` default. ``server.library.section('Music')``
raised ``NotFound`` for any server whose music section wasn't
literally named "Music", so post-import scans never fired.

Side effect: wishlist.processing kept reporting "Missing from
media server after sync" for tracks that DID import correctly,
re-adding them to the wishlist forever.

These tests pin both methods through the auto-detected-section
path. Both single-library + all-libraries modes get coverage.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from core.plex_client import PlexClient
from tests.media_server.plex_xml_fakes import XmlServer, activities_xml, sections_xml


def _make_client(*, all_libraries_mode: bool = False, music_library=None, server=None):
    """Same fixture pattern as test_plex_all_libraries.py — minimal
    construction skipping `__init__` so the test owns the entire
    client state."""
    client = PlexClient.__new__(PlexClient)
    client.server = server
    client.music_library = music_library
    client._all_libraries_mode = all_libraries_mode
    client._connection_attempted = server is not None
    client._is_connecting = False
    client._last_connection_check = 0
    client._connection_check_interval = 30
    return client


# ---------------------------------------------------------------------------
# trigger_library_scan — single-library mode (the broken path in #535)
# ---------------------------------------------------------------------------


class TestTriggerLibraryScanNonEnglishSection:

    @pytest.mark.parametrize('section_name', ['Música', 'Musique', 'Musik', 'Musica', '音乐', 'موسيقى'])
    def test_uses_auto_detected_section_regardless_of_locale(self, section_name):
        """The fix's headline assertion. Auto-detected section's
        update() must be called — NOT a literal 'Music' lookup that
        would NotFound on any non-English server."""
        section = MagicMock(title=section_name)
        server = MagicMock()
        # If the code falls back to literal lookup, raise so the test
        # fails loudly instead of silently calling the wrong method.
        server.library.section.side_effect = AssertionError(
            f"Should NOT call server.library.section() when "
            f"music_library is populated with '{section_name}'"
        )
        client = _make_client(server=server, music_library=section)

        result = client.trigger_library_scan()

        assert result is True
        section.update.assert_called_once()

    def test_falls_back_to_literal_lookup_when_no_auto_detection(self):
        """Backward compat: if music_library is None (test fixtures,
        edge cases where auto-detection hasn't run), fall back to the
        literal `library_name` lookup as before. Default 'Music' arg
        preserved — calling with no kwargs still works."""
        looked_up = MagicMock(title='Music')
        server = MagicMock()
        server.library.section.return_value = looked_up
        client = _make_client(server=server, music_library=None)

        result = client.trigger_library_scan()

        assert result is True
        server.library.section.assert_called_once_with('Music')
        looked_up.update.assert_called_once()

    def test_explicit_library_name_arg_used_only_when_no_auto_detection(self):
        """When music_library is populated, the library_name kwarg is
        ignored — auto-detected section wins. Otherwise the kwarg
        controls the literal lookup."""
        section = MagicMock(title='Música')
        server = MagicMock()
        server.library.section.side_effect = AssertionError("must not fall back")
        client = _make_client(server=server, music_library=section)

        # Pass a non-default library_name — auto-detected wins.
        result = client.trigger_library_scan(library_name='Whatever')

        assert result is True
        section.update.assert_called_once()

    def test_logs_correct_section_label_on_success(self, caplog):
        """Log line must surface the actual section's title (`Música`)
        not the unused library_name default ('Music'). Pre-fix the
        success log read 'Triggered Plex library scan for Music' even
        on Spanish servers — confusing when debugging."""
        section = MagicMock(title='Música')
        client = _make_client(server=MagicMock(), music_library=section)

        with caplog.at_level('INFO', logger='soulsync.plex_client'):
            client.trigger_library_scan()

        assert any('Música' in r.getMessage() for r in caplog.records), (
            f"Expected log to mention 'Música'; got "
            f"{[r.getMessage() for r in caplog.records]}"
        )


# ---------------------------------------------------------------------------
# is_library_scanning — symmetric fix
# ---------------------------------------------------------------------------


class TestIsLibraryScanningNonEnglishSection:
    """#2507 moved the probe to live /library/sections + /activities reads;
    these keep the #535 promise: the auto-detected section, never a literal
    'Music' lookup."""

    def test_uses_auto_detected_section_for_refreshing_check(self):
        section = MagicMock(title='Música', key=3)
        server = XmlServer({'/library/sections': sections_xml([('3', 'artist', 'Música', '1')])})
        client = _make_client(server=server, music_library=section)
        assert client.is_library_scanning() is True

    def test_activity_match_uses_resolved_section_title(self):
        """an activity without a section id matches on the resolved
        section's title, not the 'Music' default"""
        section = MagicMock(title='موسيقى', key=3)
        server = XmlServer({
            '/library/sections': sections_xml([('3', 'artist', 'موسيقى', '0')]),
            '/activities': activities_xml([('library.scan', 'Scanning موسيقى', None)]),
        })
        client = _make_client(server=server, music_library=section)
        assert client.is_library_scanning() is True

    def test_no_match_when_activity_for_unrelated_section(self):
        section = MagicMock(title='Música', key=3)
        server = XmlServer({
            '/library/sections': sections_xml([('3', 'artist', 'Música', '0')]),
            '/activities': activities_xml([('library.scan', 'Scanning Películas', None)]),
        })
        client = _make_client(server=server, music_library=section)
        assert client.is_library_scanning() is False

    def test_falls_back_to_the_named_section_when_no_auto_detection(self):
        """music_library=None: the section named library_name (default
        'Music'), read live"""
        server = XmlServer({
            '/library/sections': sections_xml([('1', 'artist', 'Music', '0')]),
            '/activities': activities_xml(),
        })
        client = _make_client(server=server, music_library=None)
        assert client.is_library_scanning() is False
