"""which of these ids does plex still have: one request for a hundred of them.
it leaves out the ones it doesn't have, and answers 404 when it has none"""

from types import SimpleNamespace as NS

import pytest
from plexapi.exceptions import NotFound

from core.plex_client import PlexClient


class _Server:
    def __init__(self, live, trash=()):
        self.live, self.trash, self.asked = set(live), set(trash), []

    def fetchItems(self, ids):
        assert all(type(i) is int for i in ids)  # anything else is a path to plexapi
        self.asked.append(len(ids))
        found = [NS(ratingKey=i, _data=NS(attrib={"deletedAt": "1790000000"} if i in self.trash else {}))
                 for i in ids if i in self.live | self.trash]
        if not found:
            raise NotFound("(404) not_found")
        return found


def _client(server, connected=True):
    client = PlexClient.__new__(PlexClient)
    client.server = server
    client.ensure_connection = lambda: connected
    return client


@pytest.mark.parametrize("asked, known", [
    (["1", "2"], {"1", "2"}), (["1", "9"], {"1"}), (["8", "9"], set()), (["1", "3"], {"1"}), ([], set())])
def test_the_ids_it_has(asked, known):
    assert _client(_Server({1, 2}, trash={3}))._known_ids(asked) == known


def test_a_hundred_at_a_time():
    server = _Server({5, 250})
    assert _client(server)._known_ids([str(n) for n in range(251)]) == {"5", "250"}
    assert server.asked == [100, 100, 51]


def test_no_answer_is_not_none_of_them():
    def down(ids):
        raise ConnectionError("no route to host")
    assert _client(NS(fetchItems=down))._known_ids(["1"]) is None
    assert _client(_Server({1}), connected=False)._known_ids(["1"]) is None
    assert _client(_Server({1}))._known_ids(["not a plex id"]) is None
