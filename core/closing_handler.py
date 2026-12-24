"""An answer is closed even when its client hung up.

werkzeug sends an answer, reads away what the client may still be sending,
and then calls close() on the answer. When the client is gone (a page change
cancels its requests) that read fails and close() never runs: whatever the
answer held stays held. The request watchdog counted every such request as
still running, and after some forty of them a direct run (python web_server.py)
turned away every api call until its next start.

Gunicorn always closes. This is for the servers werkzeug runs: the direct run
and the Connect port (core/connect/rendezvous.py).
"""

from __future__ import annotations

from werkzeug.serving import WSGIRequestHandler


class _Reader:
    """the socket's reader, for werkzeug's own last read: a client that is
    gone has nothing left to send"""

    def __init__(self, reader):
        self._reader = reader

    def read(self, *args):
        try:
            return self._reader.read(*args)
        except OSError:  # reset, aborted, timed out, tls ended
            return b""

    def __getattr__(self, name):
        return getattr(self._reader, name)


class ClosingRequestHandler(WSGIRequestHandler):
    def make_environ(self):
        environ = super().make_environ()  # the app reads the body itself, errors and all
        self.rfile = _Reader(self.rfile)  # one request a connection: nobody else reads after
        return environ


__all__ = ["ClosingRequestHandler"]
