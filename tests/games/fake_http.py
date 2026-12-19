"""A fully offline fake for the games clients' HTTP layer.

The P1a clients take their HTTP transport by injection (the ``requests``
module in production). Tests pass this fake instead: routes are matched
by (method, URL substring), every call is recorded for assertions, and
an unrouted call answers 404 — no test can reach the network through
it, because it has no socket code at all.
"""

from __future__ import annotations


class FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        json_data=None,
        content: bytes = b"",
        headers: dict | None = None,
    ):
        self.status_code = status_code
        self._json_data = json_data
        if not content and json_data is not None and not isinstance(json_data, Exception):
            import json

            # a streamed read sees the same body .json() returns
            content = json.dumps(json_data).encode()
        self.content = content
        self.headers = headers or {}
        self.closed = False

    def json(self):
        if isinstance(self._json_data, Exception):
            raise self._json_data
        return self._json_data

    def iter_content(self, chunk_size: int = 65536):
        for start in range(0, len(self.content), chunk_size):
            yield self.content[start:start + chunk_size]

    def close(self):
        self.closed = True


class FakeHTTP:
    """Route-table transport. Handlers receive the recorded call dict."""

    def __init__(self):
        self.calls: list[dict] = []
        self._routes: list[tuple[str, str, object]] = []

    def add(self, method: str, url_part: str, handler) -> None:
        """handler: a FakeResponse, or callable(call) -> FakeResponse."""
        self._routes.append((method, url_part, handler))

    def request(self, method: str, url: str, **kwargs) -> FakeResponse:
        call = {"method": method, "url": url, **kwargs}
        self.calls.append(call)
        for route_method, url_part, handler in self._routes:
            if route_method == method and url_part in url:
                return handler(call) if callable(handler) else handler
        return FakeResponse(404)

    def calls_to(self, url_part: str) -> list[dict]:
        return [c for c in self.calls if url_part in c["url"]]


# A tiny valid-enough PNG: the art cache sniffs magic bytes, and the
# 1x1 transparent PNG is the smallest honest fixture.
PNG_BYTES = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000a49444154789c63000100000500010d0a2db4000000"
    "0049454e44ae426082"
)
