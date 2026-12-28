"""the last step of a spotify sign in, and why spotify turned one down, in
words somebody can act on.

"invalid_client" is all it says, for a wrong id, a wrong secret and one we
can't read ourselves (#507, #992, #3060)."""
from __future__ import annotations

import re
from typing import Any, Dict

_KEY = re.compile(r"[0-9a-fA-F]{32}\Z")
_WHERE = ("Copy the client ID and client secret again from your app on developer.spotify.com and save them in "
          "Settings > Connections. Editing config.json changes nothing: SoulSync reads that file the first time "
          "it starts and keeps its settings in its database from then on.")


def id_problem(config: Dict[str, Any]) -> str:
    """what's wrong with the saved client id as far as we can tell by looking
    at it, '' when nothing is"""
    client_id = str((config or {}).get("client_id") or "")
    if not client_id:
        return "No Spotify client ID is saved in SoulSync."
    if client_id.startswith("gAAAAA"):
        return ("SoulSync can't read its saved Spotify keys any more: the .encryption_key file next to its database "
                "isn't the one they were saved with.")
    if not _KEY.match(client_id):
        return ("The client ID saved in SoulSync isn't a Spotify client ID. A real one is 32 letters and numbers, "
                f"the saved one is {len(client_id)} characters.")
    return ""


def exchange_code(auth_manager: Any, code: str) -> Dict[str, Any]:
    """the token for the sign in that just happened.

    spotipy hands back the saved token first when it has one. that kept the
    old account after signing in with another, and a token from an app deleted
    since was renewed with the new app's keys: spotify calls that
    "invalid_client", so no key anybody pasted ever worked (#992, #3060)."""
    return auth_manager.get_access_token(code, check_cache=False)


def why_refused(error: Any, config: Dict[str, Any]) -> str:
    """the sentence for a failed code exchange"""
    said = str(error)
    if "invalid_client" not in said:
        return said
    problem = id_problem(config)
    if not problem:
        secret = str((config or {}).get("client_secret") or "")
        if secret.startswith("gAAAAA") or "secret" in said.lower():
            problem = "Spotify doesn't accept the client secret saved in SoulSync."
        else:
            problem = "Spotify doesn't accept the client ID and client secret saved in SoulSync."
    return f"{problem} {_WHERE} (Spotify said: {said})"
