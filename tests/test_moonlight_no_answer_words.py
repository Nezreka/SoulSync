"""a PC that doesn't answer is explained on the TV in words, never with the
request that failed: a launch url carries the stream's key."""

import pytest
import requests

from core.games import moonlight_protocol as ML

URL = "https://10.0.0.2:47984/launch?rikey=deadbeef"


@pytest.mark.parametrize("exc, says", [
    (requests.exceptions.ReadTimeout(URL), "isn't responding"),
    (requests.exceptions.ConnectTimeout(URL), "Check that it's on"),
    (requests.exceptions.ConnectionError(URL), "Check that it's on"),
    (requests.exceptions.SSLError(URL), "pair this PC again"),
    (requests.exceptions.HTTPError(URL), "still paired"),
])
@pytest.mark.parametrize("scheme", ["https", "http"])
def test_the_words(monkeypatch, exc, says, scheme):
    def boom(*_a, **_k):
        raise exc
    monkeypatch.setattr(requests, "get", boom)
    monkeypatch.setattr(requests.Session, "get", boom)
    monkeypatch.setattr(ML.logger, "info", lambda msg, *a: seen.append(msg % a))
    seen = []
    with pytest.raises(ML.MoonlightError) as err:
        ML._http_get(f"{scheme}://10.0.0.2:47984/launch", pinned_fingerprint="ab" * 32)
    assert says in str(err.value)
    assert "rikey" not in str(err.value) and "http" not in str(err.value).lower()
    assert seen and "rikey" not in seen[0]
