"""WSGI entrypoint: HTTP is available while protected database boot runs."""
from core import child_processes, gil_turns, memory_return
from core.request_watchdog import track_requests
from core.startup_application import StartupApplication


gil_turns.take_short_turns()
# before the app starts its threads
memory_return.start()
# and before it takes its memory: the server that was here before may have been
# killed, and what it left running holds some
child_processes.end_leftovers()


def _load_application():
    from web_server import app, start_runtime_services

    start_runtime_services()
    return app


# outermost: a request counts from the moment it holds a gunicorn thread
application = track_requests(StartupApplication(_load_application))
