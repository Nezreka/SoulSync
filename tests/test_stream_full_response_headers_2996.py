"""a full (no Range) response from _serve_audio_file_with_range must carry
Content-Length and Accept-Ranges once: send_file already sets both, and adding
them again sends each header twice, which Subsonic clients reject and retry
forever (issue #2996)."""

from __future__ import annotations

import pytest
from werkzeug.test import Client
from werkzeug.wrappers import Response as WerkzeugResponse

web_server = pytest.importorskip("web_server")

BODY = b"ID3" + bytes(range(100))


@pytest.fixture
def audio_file(tmp_path):
    path = tmp_path / "song.mp3"
    path.write_bytes(BODY)
    return str(path)


def _wsgi_client(path, req_headers=None):
    def mini_app(environ, start_response):
        with web_server.app.request_context(environ):
            resp = web_server._serve_audio_file_with_range(path)
            return resp(environ, start_response)

    return Client(mini_app, WerkzeugResponse)


def test_full_response_headers_are_not_duplicated(audio_file):
    with web_server.app.test_request_context("/rest/stream"):
        response = web_server._serve_audio_file_with_range(audio_file)
    assert response.headers.getlist("Content-Length") == [str(len(BODY))]
    assert response.headers.getlist("Accept-Ranges") == ["bytes"]
    assert response.headers.getlist("Cache-Control") == ["no-cache"]


def test_full_response_sends_one_content_length_and_accept_ranges(audio_file):
    r = _wsgi_client(audio_file).get("/rest/stream")
    assert r.status_code == 200
    assert r.data == BODY
    assert [v for k, v in r.headers if k.lower() == "content-length"] == [str(len(BODY))]
    assert [v for k, v in r.headers if k.lower() == "accept-ranges"] == ["bytes"]


def test_range_response_still_sends_each_header_once(audio_file):
    r = _wsgi_client(audio_file).get("/rest/stream", headers={"Range": "bytes=0-9"})
    assert r.status_code == 206
    assert r.data == BODY[:10]
    assert [v for k, v in r.headers if k.lower() == "content-range"] == ["bytes 0-9/%d" % len(BODY)]
    assert [v for k, v in r.headers if k.lower() == "accept-ranges"] == ["bytes"]
    assert [v for k, v in r.headers if k.lower() == "content-length"] == ["10"]
