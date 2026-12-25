"""a song you don't own, whole, from a music service the server is signed in to
(#2994): better than what youtube has, and never the wrong version of it.

a login is for one listener at a time. while it's downloading, or plays for
somebody else, it's left alone and the song comes from youtube, as it does
without any login. a second login only for playing never meets a download.

who may: the admin, and everyone when the server's accounts are shared
(core/playlists/account_isolation). never a clean profile, which hears clips.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Dict, Hashable, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("player.own_login")

SETTING = "download_source.play_from_own_login"
# a song nobody knows the length of
_A_SONG_S = 4 * 60


class OwnLogins:
    def __init__(self, services: List[Any]):
        self._services = services
        self._playing: Dict[str, Tuple[Hashable, float]] = {}   # letter -> (who, until)
        self._lengths: Dict[str, int] = {}                      # key -> seconds
        self._lock = threading.Lock()

    def _taken(self, letter: str, who: Hashable) -> bool:
        with self._lock:
            by, until = self._playing.get(letter, (who, 0.0))
        return by != who and time.monotonic() < until

    def find(self, song: Dict[str, Any], *, who: Hashable, mp3: bool = False) -> Optional[Dict[str, Any]]:
        """how the song can be heard from one of them, or None"""
        for service in self._services:
            try:
                if not service.ready():
                    continue
                if self._taken(service.letter, who) or service.downloading():
                    logger.info("%s is busy, %s - %s plays from elsewhere",
                                service.name, song["artist"], song["title"])
                    continue
                got = service.find(song, mp3=mp3)
            except Exception:  # noqa: BLE001 - one service in trouble, there are others
                logger.exception("couldn't ask %s for a song", service.name)
                continue
            if got:
                key = f"{service.letter}{got['id']}"
                with self._lock:
                    if len(self._lengths) >= 500:
                        self._lengths.pop(next(iter(self._lengths)))
                    self._lengths[key] = got["seconds"] or _A_SONG_S
                return {"key": key, "clip": False, "seconds": got["seconds"],
                        "image_url": got["image_url"], "mime": got["mime"], "service": service.name}
        return None

    def sound(self, key: str, *, who: Hashable, mp3: bool = False, range_header: Optional[str] = None,
              head: bool = False) -> Any:
        """the song's sound as a response, or None. it was found when the login
        was free, so it plays even if that changed: a skipped song is worse"""
        for service in self._services:
            if service.letter != key[:1]:
                continue
            answer = service.sound(key[1:], mp3=mp3, range_header=range_header, head=head)
            if answer is not None and answer.status_code < 400 and not head:
                with self._lock:
                    self._playing[service.letter] = (who, time.monotonic() + self._lengths.get(key, _A_SONG_S))
            return answer
        return None
