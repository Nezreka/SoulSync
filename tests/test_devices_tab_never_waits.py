"""Settings > Devices never waits on tailscale or the router: a page gets the
last answer at once and the slow look happens on a thread (first loads took
up to 3 s for `tailscale status`, and router discovery waits on a timeout)."""

from __future__ import annotations

import threading
import time

from core.connect import remote_guide as G
from core.connect import tailnet as T


def _slow(result, started, release):
    def run():
        started.set()
        release.wait(5)
        return result
    return run


def test_a_page_gets_the_last_tailnet_answer_while_the_cli_runs_on_a_thread():
    old = {"state": "running", "ips": ["100.64.0.1"], "dns_name": "old.ts.net"}
    new = {"state": "running", "ips": ["100.64.0.2"], "dns_name": "new.ts.net"}
    T._set_for_tests(old, now=time.time() - T.CACHE_SECONDS - 5)  # stale
    started, release = threading.Event(), threading.Event()
    try:
        t0 = time.monotonic()
        got = T.cached(background=True, detector=_slow(new, started, release))
        assert time.monotonic() - t0 < 0.5 and got["dns_name"] == "old.ts.net"
        assert started.wait(2)
        release.set()
        for _ in range(50):
            if T.cached(detector=lambda: old)["dns_name"] == "new.ts.net":
                break
            time.sleep(0.05)
        assert T.cached(detector=lambda: old)["dns_name"] == "new.ts.net"
    finally:
        release.set()
        T._set_for_tests(None)


def test_one_tailnet_look_at_a_time():
    T._set_for_tests({"state": "missing", "ips": []}, now=time.time() - T.CACHE_SECONDS - 5)
    calls, started, release = [], threading.Event(), threading.Event()

    def detector():
        calls.append(1)
        started.set()
        release.wait(5)
        return {"state": "missing", "ips": []}
    try:
        for _ in range(5):
            T.cached(background=True, detector=detector)
        assert started.wait(2)
        assert len(calls) == 1
    finally:
        release.set()
        time.sleep(0.1)
        T._set_for_tests(None)


def test_check_again_still_waits_for_the_real_answer():
    T._set_for_tests({"state": "missing", "ips": []}, now=time.time() - T.CACHE_SECONDS - 5)
    try:
        got = T.cached(fresh=True, background=True, detector=lambda: {"state": "running", "ips": ["100.64.0.9"]})
        assert got["ips"] == ["100.64.0.9"]
    finally:
        T._set_for_tests(None)


def test_an_old_router_answer_is_served_and_renewed_on_a_thread():
    G._router_cache = (time.time() - G.ROUTER_CACHE_SECONDS - 5, {"ip": "203.0.113.1", "method": "upnp"})
    started, release = threading.Event(), threading.Event()
    try:
        t0 = time.monotonic()
        got = G.router_wan(asker=_slow({"ip": "203.0.113.2", "method": "upnp"}, started, release))
        assert time.monotonic() - t0 < 0.5 and got["ip"] == "203.0.113.1"
        assert started.wait(2)
        release.set()
        for _ in range(50):
            if G._router_cache and G._router_cache[1]["ip"] == "203.0.113.2":
                break
            time.sleep(0.05)
        assert G._router_cache[1]["ip"] == "203.0.113.2"
    finally:
        release.set()
        G._router_cache = None


def test_the_first_router_look_and_a_fresh_one_still_wait_for_the_answer():
    G._router_cache = None
    try:
        assert G.router_wan(asker=lambda: {"ip": "203.0.113.3", "method": "upnp"})["ip"] == "203.0.113.3"
        assert G.router_wan(fresh=True, asker=lambda: {"ip": "203.0.113.4", "method": "upnp"})["ip"] == "203.0.113.4"
    finally:
        G._router_cache = None
