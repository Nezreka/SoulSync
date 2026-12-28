"""The Stats page's server-side strings: translated at the boundary, never lost.

`core/stats/queries.py`, `core/stats/year_extras.py` and `api/stats.py` emit a few
sentences through `tr()`. Those calls have no `t()` call site in the frontend, so
the collector and the parity gate never see them — pin the catalog entries here.
"""

from __future__ import annotations

from core import i18n
from core.stats import year_extras


def test_the_listening_details_title_is_translated():
    assert i18n.translate("en", "stats.server.listeningDetails") == "Listening details"
    assert i18n.translate("ru", "stats.server.listeningDetails") == "Детали прослушивания"


def test_the_weekday_hour_title_composes():
    day = i18n.translate("ru", "stats.server.weekday.3")
    assert day == "Среда"
    title = i18n.translate("ru", "stats.server.weekdayHour", day=day, hour="21:00")
    assert title == "Среда, 21:00"
    assert i18n.translate(
        "en", "stats.server.weekdayHour",
        day=i18n.translate("en", "stats.server.weekday.3"), hour="21:00",
    ) == "Wednesday 21:00"


def test_the_year_playlist_name_is_translated():
    assert year_extras.playlist_name(2026) == "Your 2026"  # no request -> English
    assert i18n.translate("ru", "stats.server.yourYear", year=2026) == "Ваш 2026 год"


def test_every_server_key_exists_in_both_locales():
    keys = [
        "stats.server.listeningDetails",
        "stats.server.weekdayHour",
        "stats.server.yourYear",
        "stats.server.yearReady",
        "stats.server.nothingPlayed",
        "stats.server.playlistDescription",
        "stats.server.savePlaylistFailed",
        "stats.server.syncWorkerMissing",
        "stats.server.sharedHistoryLocked",
        "stats.server.importerUnavailable",
        "stats.server.connectListenbrainz",
        "stats.server.connectLastfm",
        "stats.server.historyReadFailed",
        "stats.server.rowsNotList",
        "stats.server.sendTooMany",
        "stats.server.storePlaysFailed",
        "stats.server.finishImportFailed",
        "stats.server.includeInStatsRequired",
        "stats.server.nothingImportedYet",
        "stats.server.saveThatFailed",
        "stats.server.removeImportFailed",
    ] + [f"stats.server.weekday.{i}" for i in range(7)]
    for key in keys:
        assert i18n.translate("en", key) != key, key
        assert i18n.translate("ru", key) != key, key
        assert i18n.translate("ru", key) != i18n.translate("en", key), key
