"""the games side's Service Status in the sidebar, and its test button.

``snapshot`` says what is set up, read from what is saved and what is on disk:
the sidebar asks for it every minute, so it asks nobody outside and starts
nothing. ``check`` is the button: one real request to IGDB and one to
ScreenScraper.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from core.games.errors import AuthError, NetworkError, NotConfiguredError
from utils.logging_config import get_logger

logger = get_logger("games.service_status")


def snapshot(settings) -> dict[str, Any]:
    """{metadata: {igdb, screenscraper}, host, bridge, download: [{id, ready}]},
    the download sources in the order they are tried"""
    from core.games import bridge_install, host_install

    keys = settings.credential_flags()
    return {
        "metadata": {
            "igdb": keys["igdb_client_id"] and keys["igdb_client_secret"],
            "screenscraper": keys["screenscraper_user"] and keys["screenscraper_password"],
        },
        "host": host_install.in_place(),
        "bridge": bridge_install.in_place(),
        "download": [{"id": source, "ready": source_ready(source)} for source in settings.acquisition_sources],
    }


def source_ready(source: str) -> bool | None:
    """can a game come from here: its client is set up and, for torrents and
    usenet, so is an indexer to find one with. None when that can't be told"""
    try:
        if source == "soulseek":
            from core.settings import config_manager

            return bool(str(config_manager.get("soulseek.slskd_url", "") or "").strip())
        if source == "torrent":
            from core.torrent_clients import get_active_adapter
        else:
            from core.usenet_clients import get_active_adapter
        from core.indexer_client import IndexerClient

        adapter = get_active_adapter()
        return bool(adapter and adapter.is_configured() and IndexerClient().is_configured())
    except Exception:  # noqa: BLE001 - one odd client is no reason to lose the whole status
        logger.debug("couldn't tell whether %s is set up", source, exc_info=True)
        return None


def check(enrichment) -> dict[str, Any]:
    """{success, message}: what IGDB and ScreenScraper said, in a person's words"""
    from core.games.igdb import plain_error

    asked = (
        ("IGDB", enrichment.igdb_client, plain_error),
        ("ScreenScraper", enrichment.screenscraper_client, _screenscraper_error),
    )
    # side by side: a service that's down takes its time to say so
    with ThreadPoolExecutor(max_workers=len(asked)) as pool:
        said = list(pool.map(lambda one: _ask(*one), asked))
    return {"success": all(ok for ok, _ in said), "message": ". ".join(words for _, words in said)}


def _ask(name: str, client, why: Callable[[Exception], str]) -> tuple[bool, str]:
    try:
        client.check()
    except Exception as error:  # noqa: BLE001 - whatever went wrong is the answer
        return False, why(error)
    return True, f"{name} works"


def _screenscraper_error(error: Exception) -> str:
    if isinstance(error, AuthError):
        return "ScreenScraper refused the user name or password"
    if isinstance(error, NetworkError):
        return "ScreenScraper couldn't be reached"
    if isinstance(error, NotConfiguredError):
        return "ScreenScraper isn't set up"
    status = getattr(error, "status", None)
    if status == 430:
        return "ScreenScraper takes no more requests from this account today"
    return f"ScreenScraper answered with an error ({status})" if status else "ScreenScraper didn't answer"
