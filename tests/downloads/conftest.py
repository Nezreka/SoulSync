"""Shared setup for the download tests."""

import pytest


@pytest.fixture(autouse=True)
def _no_musicbrainz_alias_lookups(monkeypatch):
    """the alias rescue asks musicbrainz for an artist's other names. nothing
    here stubs it by default, so a slow musicbrainz held a test past its 180s
    timeout and turned ci red on branches that never touched downloads. a test
    that wants aliases sets validation._artist_aliases itself."""
    monkeypatch.setattr(
        'core.acoustid_verification._resolve_expected_artist_aliases',
        lambda _name: [],
    )
