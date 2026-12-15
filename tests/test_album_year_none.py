"""An import with no release year writes nothing and logs no error."""

import logging

from core.metadata import source


class _Db:
    def _get_connection(self):
        raise AssertionError("no year: the database is not touched")


def test_no_year_is_not_an_error(caplog):
    with caplog.at_level(logging.ERROR):
        for year in (None, "", "unknown"):
            source._update_album_year_in_database(_Db(), {"album": "A", "artist": "B"}, year)
    assert not caplog.records
