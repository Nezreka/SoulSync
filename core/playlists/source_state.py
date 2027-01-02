"""why a playlist's own service won't hand it over.

a refresh that brings nothing can be a bad connection, or there is nothing left
to read: the playlist was deleted or made private, or the account is signed
out. the clients know which, but they log it and return None, so every run
failed the same way and the card only said "last runs failed". they ``note``
it here now, and a refresh that listens with ``watch`` learns it. for everybody
else nothing changes.
"""

from __future__ import annotations

import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, Optional

GONE = 'gone'                # the service says it was deleted
PRIVATE = 'private'          # the service says it isn't public
HIDDEN = 'hidden'            # one of the two, the service won't say which
REFUSED = 'refused'          # it's there, but the service won't list its songs
SIGNED_OUT = 'signed_out'    # nobody is signed in to read it
KINDS = (GONE, PRIVATE, HIDDEN, REFUSED, SIGNED_OUT)

NAMES = {
    'spotify': 'Spotify', 'spotify_public': 'Spotify', 'tidal': 'Tidal',
    'deezer': 'Deezer', 'qobuz': 'Qobuz', 'youtube': 'YouTube',
    'ytmusic': 'YouTube Music', 'itunes_link': 'Apple Music',
    'shared': 'SoulSync', 'setlistfm': 'setlist.fm', 'plugin': 'Plugin', 'soundcloud': 'SoundCloud',
}

# days until a run reads a missing one again: soon at first, a service can be
# wrong for an evening, then once a week. Refresh always looks
REST_DAYS = (1, 2, 4, 7)
# a daily run starts a little earlier or later each day
_SLACK = 2 * 3600

_heard: ContextVar[Optional[Dict[str, str]]] = ContextVar('playlist_source_problem', default=None)


@contextmanager
def watch() -> Iterator[Dict[str, str]]:
    """collects what the clients note while reading one playlist"""
    box: Dict[str, str] = {}
    token = _heard.set(box)
    try:
        yield box
    finally:
        _heard.reset(token)


def note(kind: Optional[str]) -> None:
    """a client says why it has nothing. the last word counts: a fallback
    knows better than the read it stands in for"""
    box = _heard.get()
    if box is not None and kind in KINDS:
        box['kind'] = kind


def forget() -> None:
    """another reader takes over, what the first one said doesn't count"""
    box = _heard.get()
    if box is not None:
        box.clear()


def note_status(status: Any) -> None:
    """what an http status says about the playlist itself"""
    note({404: HIDDEN, 410: GONE, 401: PRIVATE, 403: PRIVATE}.get(status))


def youtube_kind(said: str) -> Optional[str]:
    """youtube has no status, only what yt-dlp was told"""
    said = str(said or '').lower()
    if 'playlist does not exist' in said:
        return GONE
    return PRIVATE if 'playlist is private' in said or 'private playlist' in said else None


def looked(old: Optional[Dict[str, Any]], kind: str, now: Optional[float] = None) -> Dict[str, Any]:
    """the state to keep after one more look that ended in ``kind``"""
    now = int(time.time() if now is None else now)
    same = old if old and old.get('kind') == kind else None
    return {
        'kind': kind,
        'since': same['since'] if same else now,
        'looked': now,
        'tries': int(same.get('tries') or 1) + 1 if same else 1,
    }


def next_look(state: Optional[Dict[str, Any]]) -> Optional[int]:
    """when a run may read it again, None for the very next run"""
    if not state or state.get('kind') == SIGNED_OUT:
        return None
    tries = max(1, int(state.get('tries') or 1))
    return int(state.get('looked') or 0) + REST_DAYS[min(tries, len(REST_DAYS)) - 1] * 86400


def resting(state: Optional[Dict[str, Any]], now: Optional[float] = None) -> bool:
    at = next_look(state)
    return at is not None and (time.time() if now is None else now) < at - _SLACK


def words(kind: str, source: Any) -> Dict[str, str]:
    """{'text', 'detail'}: the line on the card, and what goes with it"""
    from core.i18n import tr

    if source == 'shared' and kind in (GONE, REFUSED):
        # a link from another soulsync server: it ended, or another server claimed it
        said = 'linkEnded' if kind == GONE else 'linkTaken'
        return {'text': tr(f'common.sourceProblem.{said}'), 'detail': tr(f'common.sourceProblem.{said}Detail')}
    if source == 'plugin':
        return {'text': tr('common.sourceProblem.pluginOff'), 'detail': tr('common.sourceProblem.pluginOffDetail')}
    name = NAMES.get(str(source or '')) or tr('common.sourceProblem.itsService')
    again = tr('common.sourceProblem.againDetail')
    if kind == GONE:
        return {'text': tr('common.sourceProblem.deleted', name=name), 'detail': again}
    if kind == PRIVATE:
        return {'text': tr('common.sourceProblem.private', name=name),
                'detail': tr('common.sourceProblem.privateDetail')}
    if kind == HIDDEN:
        return {'text': tr('common.sourceProblem.deletedOrPrivate', name=name), 'detail': again}
    if kind == REFUSED:
        return {'text': tr('common.sourceProblem.refused', name=name),
                'detail': tr('common.sourceProblem.refusedDetail', name=name)}
    signed_out = tr('common.sourceProblem.signedOutDetail')
    if source == 'ytmusic':
        return {'text': tr('common.sourceProblem.cookiesAgain'), 'detail': signed_out}
    return {'text': tr('common.sourceProblem.signInAgain', name=name), 'detail': signed_out}


def _iso(at: Any) -> Optional[str]:
    if not at:
        return None
    return datetime.fromtimestamp(int(at), timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


_registry: Any = None


def use_registry(registry: Any) -> None:
    """the live sources, so a list can ask whether one is signed in again"""
    global _registry
    _registry = registry


def _signed_out_now(source: str) -> bool:
    try:
        adapter = _registry.get_source(source) if _registry is not None else None
        return True if adapter is None else adapter.needs_sign_in()
    except Exception:  # noqa: BLE001 - no answer, so what the last run found stands
        return True


def shown(pl: Dict[str, Any], *, ask: bool = True) -> Optional[Dict[str, Any]]:
    """what a client gets to show for this playlist, None when it's fine.

    signing in again takes the line away without waiting for a refresh. ``ask``
    is False when an admin looks at someone else's: it's that profile's account."""
    state = pl.get('source_problem')
    if not isinstance(state, dict) or state.get('kind') not in KINDS:
        return None
    kind, source = state['kind'], str(pl.get('source') or '')
    if kind == SIGNED_OUT and ask and not _signed_out_now(source):
        return None
    return {'kind': kind, **words(kind, source),
            'since': _iso(state.get('since')), 'next_look': _iso(next_look(state))}
