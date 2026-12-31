"""tells an address what players do: {"state": "started", "kind": "movie", "title": ...}"""

import json
import urllib.error
import urllib.request

SWITCH = {"movie": "movies", "episode": "episodes", "song": "music"}
# states of an event: started, paused, resumed, stopped. "played" is one that was heard or watched
NAMES = ("title", "artist", "album", "subtitle", "of")


def event(ctx, name, about):
    if not ctx.settings.get(SWITCH.get(about["kind"], "others")):
        return
    only = [p.lower() for p in ctx.settings.get("players") or []]
    if only and name == "playback_changed" and about["player"].lower() not in only:
        return
    said = {"state": about.get("state", "played"), "kind": about["kind"]}
    said.update({k: about[k] for k in ("player", "position_s", "duration_s") if k in about})
    if ctx.settings.get("titles"):
        said.update({k: about[k] for k in NAMES if about.get(k)})
    _send(ctx, said)


def test(ctx):
    _send(ctx, {"state": "test", "kind": "movie", "title": "A test from SoulSync"})
    return "It took the test"


def _send(ctx, said):
    address = (ctx.settings.get("address") or "").strip()
    if not address.startswith(("http://", "https://")):
        raise ctx.Stop("Its settings need an address that starts with http")
    asked = urllib.request.Request(address, data=json.dumps(said).encode(), method="POST",
                                   headers={"Content-Type": "application/json", "User-Agent": "SoulSync lights/1.0"})
    try:
        with urllib.request.urlopen(asked, timeout=5):
            pass
    except urllib.error.HTTPError as exc:
        raise ctx.Stop(f"The address answered {exc.code}") from None
    except OSError as exc:
        raise ctx.Stop(f"The address can't be reached: {getattr(exc, 'reason', exc)}") from None
