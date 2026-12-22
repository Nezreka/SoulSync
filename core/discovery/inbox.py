"""The discovery inbox (plan phase 6): one place for things worth coming back to.

Sources, each independent (one failing never blanks the rest):

- new_release: a watchlist artist's release from the last few weeks
  (discovery_recent_albums, which the watchlist scan fills per profile).
- upcoming: the same, dated in the future. The scan already caches these;
  the radar skips them, the inbox is where they belong.
- saved_rec: a recommendation saved from its ⋯ menu.
- concert: a watchlist artist playing soon, when Ticketmaster is set up.
- artist_news: what a registered news provider said about a watchlist
  artist in the last 30 days. No provider registered means the source is
  "off", not failed. music news (core/discovery/news.py) is one, and it
  answers for the whole profile at once (for_profile): stories about the
  watchlist and the artists played most.

States per profile: unread, saved, dismissed, added. A refresh adds new items
as unread and never resets a state someone chose. "Added" is observed, not
clicked: the release is in the library, the saved artist is on the watchlist.

Blocked (and not-now) artists never show, the same filter as every discover
surface (core/discovery/blocked.py).
"""

from __future__ import annotations

import json
import threading
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional

from utils.logging_config import get_logger

logger = get_logger("discovery.inbox")

KINDS = ('new_release', 'upcoming', 'saved_rec', 'concert', 'artist_news')
STATES = ('unread', 'saved', 'dismissed', 'added')
SOURCES = ('releases', 'concerts', 'news')

NEW_RELEASE_DAYS = 30        # how far back a release still counts as news
NEWS_KEEP_DAYS = 30           # how long a news item stays news
CONCERT_ARTISTS = 25         # watchlist artists asked about per refresh
STALE_AFTER = timedelta(hours=6)
KEEP_DISMISSED = timedelta(days=90)


def _norm(text: Any) -> str:
    return str(text or '').strip().casefold()


def item_key(*parts: Any) -> str:
    return '\x1f'.join(_norm(p) for p in parts)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(dt: datetime) -> str:
    return dt.strftime('%Y-%m-%d %H:%M:%S')


# ---- storage ----------------------------------------------------------------

def upsert(database, profile_id: int, kind: str, key: str, *, title: str,
           artist_name: str = '', image_url: str = '', item_date: str = '',
           payload: Optional[Dict[str, Any]] = None, state: str = 'unread') -> Optional[int]:
    """Add an item, or refresh what we know about it. A state someone chose
    (saved, dismissed) is never reset by a refresh; ``state`` is only the
    starting one."""
    if kind not in KINDS or state not in STATES or not key or not title:
        return None
    body = json.dumps(payload or {})
    with database._get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO discovery_inbox (profile_id, kind, entity_key, title, artist_name, "
            "image_url, item_date, payload_json, state) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(profile_id, kind, entity_key) DO UPDATE SET "
            "title = excluded.title, artist_name = excluded.artist_name, "
            "image_url = COALESCE(NULLIF(excluded.image_url, ''), discovery_inbox.image_url), "
            "item_date = excluded.item_date, payload_json = excluded.payload_json, "
            "updated_at = CURRENT_TIMESTAMP",
            (profile_id, kind, key, title, artist_name, image_url, item_date, body, state))
        cur.execute("SELECT id FROM discovery_inbox WHERE profile_id = ? AND kind = ? AND entity_key = ?",
                    (profile_id, kind, key))
        row = cur.fetchone()
        conn.commit()
        return row[0] if row else None


def set_state(database, profile_id: int, item_id: int, state: str) -> bool:
    if state not in STATES:
        return False
    with database._get_connection() as conn:
        cur = conn.cursor()
        cur.execute("UPDATE discovery_inbox SET state = ?, updated_at = CURRENT_TIMESTAMP "
                    "WHERE id = ? AND profile_id = ?", (state, int(item_id), profile_id))
        conn.commit()
        return cur.rowcount > 0


def dismiss_all_unread(database, profile_id: int) -> int:
    with database._get_connection() as conn:
        cur = conn.cursor()
        cur.execute("UPDATE discovery_inbox SET state = 'dismissed', updated_at = CURRENT_TIMESTAMP "
                    "WHERE profile_id = ? AND state = 'unread'", (profile_id,))
        conn.commit()
        return cur.rowcount


def _rows(database, profile_id: int, states: Iterable[str]) -> List[Dict[str, Any]]:
    states = [s for s in states if s in STATES]
    if not states:
        return []
    marks = ','.join('?' * len(states))
    with database._get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            f"SELECT id, kind, entity_key, title, artist_name, image_url, item_date, payload_json, "
            f"state, created_at, updated_at FROM discovery_inbox "
            f"WHERE profile_id = ? AND state IN ({marks})", (profile_id, *states))
        out = []
        for r in cur.fetchall():
            row = dict(r)
            try:
                row['payload'] = json.loads(row.pop('payload_json') or '{}')
            except (TypeError, ValueError):
                row['payload'] = {}
            out.append(row)
        return out


def _visible(database, profile_id: int, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    from core.discovery.blocked import BlockedArtists
    hidden = BlockedArtists.load(database, profile_id)
    if hidden.is_empty:
        return rows
    hidden.prime(r.get('artist_name') for r in rows)
    return [r for r in rows if not hidden.hides(
        {'artist_name': r.get('artist_name'), 'name': r.get('title')})]


def _ordered(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """New releases, artist news, and saved recs newest first; upcoming
    releases and concerts soonest first, after them."""
    out: List[Dict[str, Any]] = []
    for kind, newest_first in (('new_release', True), ('saved_rec', True),
                               ('artist_news', True), ('upcoming', False),
                               ('concert', False)):
        group = [r for r in rows if r.get('kind') == kind]
        key = 'updated_at' if kind == 'saved_rec' else 'item_date'
        group.sort(key=lambda r: (r.get(key) or '', r.get('id') or 0), reverse=newest_first)
        out.extend(group)
    return out


def list_items(database, profile_id: int, view: str = 'new') -> List[Dict[str, Any]]:
    """``new`` is the unread; ``saved`` what you kept."""
    states = ('saved',) if view == 'saved' else ('unread',)
    return _ordered(_visible(database, profile_id, _rows(database, profile_id, states)))


def unread_count(database, profile_id: int) -> int:
    """the badge: read on every page, so only what decides it (#2816)"""
    from database.packed_rows import packed_dicts
    with database._get_connection() as conn:
        rows = packed_dicts(
            conn, "SELECT title, artist_name FROM discovery_inbox WHERE profile_id = ? AND state = 'unread'",
            (profile_id,))
    return len(_visible(database, profile_id, rows)) if rows else 0


# ---- sources ------------------------------------------------------------------

def _watchlist(database, profile_id: int) -> Dict[str, Any]:
    return {_norm(a.artist_name): a for a in (database.get_watchlist_artists(profile_id=profile_id) or [])
            if getattr(a, 'artist_name', None)}


def _album_payload(album: Dict[str, Any]) -> Dict[str, Any]:
    ids = {src: album.get(col) for src, col in (('spotify', 'album_spotify_id'),
                                                 ('itunes', 'album_itunes_id'),
                                                 ('deezer', 'album_deezer_id')) if album.get(col)}
    return {'ids': ids, 'source': album.get('source'), 'album_type': album.get('album_type')}


def collect_releases(database, profile_id: int, today: Optional[date] = None) -> int:
    """Watchlist artists' releases from the last NEW_RELEASE_DAYS, and the
    ones not out yet."""
    today = today or date.today()
    watched = _watchlist(database, profile_id)
    if not watched:
        return 0
    albums = database.get_discovery_recent_albums(limit=500, profile_id=profile_id) or []
    oldest = (today - timedelta(days=NEW_RELEASE_DAYS)).isoformat()
    added = 0
    for album in albums:
        artist = album.get('artist_name') or ''
        released = str(album.get('release_date') or '')[:10]
        if _norm(artist) not in watched or not album.get('album_name') or len(released) < 4:
            continue
        kind = 'upcoming' if released > today.isoformat() else 'new_release'
        if kind == 'new_release' and released < oldest:
            continue
        if upsert(database, profile_id, kind, item_key(artist, album['album_name']),
                  title=album['album_name'], artist_name=artist,
                  image_url=album.get('album_cover_url') or '', item_date=released,
                  payload=_album_payload(album)):
            added += 1
    return added


class SourceFailed(RuntimeError):
    """A source that didn't answer at all this refresh."""


def drop_foreign_concerts(database, profile_id: int, country: str) -> int:
    """unread concerts outside ``country`` go. before the country setting the
    inbox kept every date on earth (boulder's was 24 shows in brisbane, perth
    and des moines), and setting it has to clear those, not just stop new
    ones. a concert you saved stays, you kept it on purpose. a row stored
    before the code was recorded has no code to match, so it goes too; the
    refresh that follows re-adds it if it really is local."""
    removed = 0
    with database._get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT id, payload_json FROM discovery_inbox WHERE profile_id = ? "
                    "AND kind = 'concert' AND state = 'unread'", (profile_id,))
        for item_id, raw in cur.fetchall():
            try:
                code = str((json.loads(raw or '{}') or {}).get('country_code') or '').upper()
            except (TypeError, ValueError):
                code = ''
            if code != country:
                cur.execute("DELETE FROM discovery_inbox WHERE id = ?", (item_id,))
                removed += 1
        conn.commit()
    return removed


def collect_concerts(database, profile_id: int,
                     lookup: Optional[Callable[[str], Dict[str, Any]]] = None,
                     country: Optional[str] = None) -> Optional[int]:
    """Upcoming dates for watchlist artists. None when Ticketmaster isn't set
    up: that's "off", not a failure. The client reports errors in its answer
    rather than raising, so an outage is read from there: every lookup failing
    is a failed source; some failing still keeps the ones that answered.

    ``country`` keeps it to one country (None reads the setting, '' means
    anywhere)."""
    from core import concerts_client
    if lookup is None:
        nearby = _collect_area_concerts(database, profile_id)
        if nearby is not False:
            return nearby
    if country is None:
        country = concerts_client.concert_country()
    if lookup is None:
        if not concerts_client.ticketmaster_configured():
            return None
        lookup = lambda name: concerts_client.ticketmaster_upcoming(  # noqa: E731
            name, limit=3, country_code=country)
    if country:
        drop_foreign_concerts(database, profile_id, country)
    added, asked, errors = 0, 0, []
    for name, artist in list(_watchlist(database, profile_id).items())[:CONCERT_ARTISTS]:
        answer = lookup(artist.artist_name) or {}
        asked += 1
        if answer.get('error'):
            errors.append(str(answer['error']))
            continue
        for event in answer.get('events') or []:
            when = str(event.get('datetime') or '')[:10]
            venue = event.get('venue') or ''
            city = event.get('city') or ''
            if len(when) < 10:
                continue
            code = str(event.get('country_code') or '').upper()
            if country and code and code != country:
                continue
            title = ' · '.join(p for p in (venue, city) if p) or 'Live'
            if upsert(database, profile_id, 'concert', item_key(name, when, venue),
                      title=title, artist_name=artist.artist_name, item_date=when,
                      payload={'url': event.get('tickets_url') or event.get('url') or '',
                               'venue': venue, 'city': city,
                               'country': event.get('country') or '',
                               'country_code': event.get('country_code') or ''}):
                added += 1
    if asked and len(errors) == asked:
        raise SourceFailed(errors[0])
    return added


def _collect_area_concerts(database, profile_id: int):
    """a profile with an area (shows near you) gets its concerts from that
    one area search: every artist it watches, owns or plays, not just 25
    watchlist artists. False when it has no area (the old way runs).

    the inbox and the concerts page read the same search. unread concerts
    that aren't in it go, so setting an area clears the old nationwide ones
    (boulder's inbox kept vancouver and auckland dates after he set medford)"""
    from core import concerts_client
    from core.discovery import nearby_shows as N
    area = N.get_area(database, profile_id)
    if not area:
        return False
    key = concerts_client._cfg("concerts.ticketmaster_api_key")
    if not key:
        return None
    # the inbox refresh is already off the request thread, so it can wait
    cached = N.ensure_fresh(database, area, key)
    if cached["error"] and not cached["events"]:
        raise SourceFailed(cached["error"])
    shows = N.matches(cached["events"], N.artists_for(database, profile_id),
                      include=("watchlist", "library", "listened"))
    added = 0
    keep = set()
    for show in shows:
        lead = show["artists"][0]["name"]
        venue, city = show.get("venue") or "", show.get("city") or ""
        title = ' · '.join(p for p in (venue, city) if p) or 'Live'
        k = item_key(lead, show["date"], venue)
        keep.add(k)
        if upsert(database, profile_id, 'concert', k,
                  title=title, artist_name=lead, item_date=show["date"],
                  payload={'url': show.get('url') or '', 'venue': venue, 'city': city,
                           'country': show.get('country') or '', 'country_code': show.get('country_code') or '',
                           'km': show.get('km'), 'reason': show.get('reason')}):
            added += 1
    with database._get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT id, entity_key FROM discovery_inbox WHERE profile_id = ? "
                    "AND kind = 'concert' AND state = 'unread'", (profile_id,))
        gone = [row[0] for row in cur.fetchall() if row[1] not in keep]
        cur.executemany("DELETE FROM discovery_inbox WHERE id = ?", [(i,) for i in gone])
        conn.commit()
    return added


# ---- artist news ---------------------------------------------------------------

NewsProvider = Callable[[str, Dict[str, Any]], Optional[List[Dict[str, Any]]]]
"""A news provider answers ``provider(artist_name, context)`` with a list of
dicts: ``title`` (required), ``url``, ``published_at`` (or ``date``),
``image_url``, ``summary``. Anything malformed is skipped.

A provider with a ``for_profile(database, profile_id)`` attribute is asked
once for the whole profile instead, and each item also names its
``artist_name`` (required), and may carry a stable ``key`` and a ``source``
(the site, stored as payload ``site``). None from it means it's off."""

_news_providers: Dict[str, NewsProvider] = {}
_news_guard = threading.Lock()


def register_news_provider(name: str, provider: NewsProvider) -> None:
    with _news_guard:
        _news_providers[name] = provider


def unregister_news_provider(name: str) -> bool:
    with _news_guard:
        return _news_providers.pop(name, None) is not None


def list_news_providers() -> List[str]:
    with _news_guard:
        return list(_news_providers)


def _news_item(item: Any) -> Optional[Dict[str, Any]]:
    """A provider item that survives: a dict with a real title."""
    if not isinstance(item, dict):
        return None
    title = str(item.get('title') or '').strip()
    if not title:
        return None
    published = str(item.get('published_at') or item.get('date') or '').strip()[:10]
    return {'title': title,
            'url': str(item.get('url') or '').strip(),
            'published': published,
            'image_url': str(item.get('image_url') or '').strip(),
            'summary': str(item.get('summary') or '').strip()[:500],
            'artist_name': str(item.get('artist_name') or '').strip(),
            'key': str(item.get('key') or '').strip(),
            'source': str(item.get('source') or '').strip()}


def collect_news(database, profile_id: int,
                 providers: Optional[Dict[str, NewsProvider]] = None) -> Optional[int]:
    """News about watchlist artists from the registered providers. None when
    no provider is registered: that's "off", not a failure. Every provider
    that answered keeps what it found even when another one raised; when
    every provider failed the source failed."""
    if providers is None:
        with _news_guard:
            providers = dict(_news_providers)
    if not providers:
        return None
    watched = _watchlist(database, profile_id)
    added, asked, failed_providers, errors, off = 0, 0, 0, [], 0
    for provider_name, provider in providers.items():
        try:
            whole = getattr(provider, 'for_profile', None)
            if whole is not None:
                items = whole(database, profile_id)
                if items is None:
                    off += 1
                    continue
                for item in items:
                    news = _news_item(item)
                    if news is None or not news['artist_name']:
                        continue
                    artist = news['artist_name']
                    key = item_key(artist, news['key'] or news['title'], '' if news['key'] else news['published'])
                    if upsert(database, profile_id, 'artist_news', key,
                              title=news['title'], artist_name=artist,
                              image_url=news['image_url'], item_date=news['published'],
                              payload={'url': news['url'], 'provider': provider_name,
                                       'site': news['source'] or None,
                                       'summary': news['summary'] or None}):
                        added += 1
                continue
            for key, artist in watched.items():
                asked += 1
                items = provider(artist.artist_name,
                                 {'provider': provider_name}) or []
                for item in items:
                    news = _news_item(item)
                    if news is None:
                        continue
                    if upsert(database, profile_id, 'artist_news',
                              item_key(key, news['title'], news['published']),
                              title=news['title'], artist_name=artist.artist_name,
                              image_url=news['image_url'], item_date=news['published'],
                              payload={'url': news['url'], 'provider': provider_name,
                                       'summary': news['summary'] or None}):
                        added += 1
        except Exception as exc:  # noqa: BLE001 - one provider never blanks the rest
            failed_providers += 1
            errors.append(f"{provider_name}: {exc}")
    if failed_providers and failed_providers == len(providers) - off:
        raise SourceFailed(errors[0])
    if off == len(providers):
        return None
    return added


def save_rec(database, profile_id: int, entity: Dict[str, Any],
             explanation: Optional[Dict[str, Any]] = None, image_url: str = '') -> Optional[int]:
    """A recommendation kept for later from its ⋯ menu: saved from the start,
    since you put it there."""
    etype = str(entity.get('type') or '')
    name = str(entity.get('name') or '').strip()
    artist = name if etype == 'artist' else str(entity.get('artist_name') or '').strip()
    if etype not in ('artist', 'album', 'track') or not name or not artist:
        return None
    return upsert(database, profile_id, 'saved_rec', item_key(etype, artist, name),
                  title=name, artist_name=artist, image_url=image_url or '',
                  payload={'entity_type': etype, 'ids': entity.get('ids') or {},
                           'explanation': explanation or None},
                  state='saved')


def _mark_added(database, profile_id: int, rows: List[Dict[str, Any]],
                owned: Callable[[str, str], bool]) -> int:
    """Observed, not clicked: a release now in the library, a saved artist now
    watched, is added."""
    watched = _watchlist(database, profile_id)
    n = 0
    for row in rows:
        kind = row.get('kind')
        if kind in ('new_release', 'upcoming'):
            done = owned(row.get('artist_name') or '', row.get('title') or '')
        elif kind == 'saved_rec' and (row.get('payload') or {}).get('entity_type') == 'artist':
            done = _norm(row.get('artist_name')) in watched
        else:
            done = False
        if done and set_state(database, profile_id, row['id'], 'added'):
            n += 1
    return n


def _library_has(database) -> Callable[[str, str], bool]:
    def owned(artist: str, album: str) -> bool:
        try:
            # SQLite LOWER() does not fold Cyrillic, and _norm() does, so
            # Этажи never matched. An artist has few albums: read them by
            # the indexed name key and compare the title here.
            from core.library2.sql_util import owned_sql
            from core.text.normalize import artist_name_key
            key = artist_name_key(str(artist or ""))
            wanted = _norm(album)
            if not key or not wanted:
                return False
            with database._get_connection() as conn:
                rows = conn.execute(
                    "SELECT al.title FROM lib2_albums al "
                    "JOIN lib2_artists ar ON ar.id = al.primary_artist_id "
                    f"WHERE ar.name_key = ? AND {owned_sql('album', 'al')}",
                    (key,),
                ).fetchall()
            return any(_norm(row[0]) == wanted for row in rows)
        except Exception as exc:  # noqa: BLE001 - unknown means not added
            logger.debug("inbox ownership check failed: %s", exc)
            return False
    return owned


def _prune(database, profile_id: int, today: date) -> None:
    with database._get_connection() as conn:
        cur = conn.cursor()
        # an upcoming release that's out arrives again as a new release
        cur.execute("DELETE FROM discovery_inbox WHERE profile_id = ? AND kind = 'upcoming' "
                    "AND item_date < ? AND state != 'saved'", (profile_id, today.isoformat()))
        cur.execute("DELETE FROM discovery_inbox WHERE profile_id = ? AND kind = 'concert' "
                    "AND item_date < ?", (profile_id, today.isoformat()))
        cur.execute("DELETE FROM discovery_inbox WHERE profile_id = ? AND state = 'dismissed' "
                    "AND updated_at < ?", (profile_id, _stamp(_now() - KEEP_DISMISSED)))
        # a new release stops being news NEW_RELEASE_DAYS after its date; drop
        # the unread ones (a saved one the user explicitly kept stays)
        cur.execute("DELETE FROM discovery_inbox WHERE profile_id = ? AND kind = 'new_release' "
                    "AND state IN ('unread', 'added') AND item_date < ?",
                    (profile_id, (today - timedelta(days=NEW_RELEASE_DAYS)).isoformat()))
        # news stops being news NEWS_KEEP_DAYS after its date; a saved one
        # the user explicitly kept stays. dateless items have no age to outlive.
        cur.execute("DELETE FROM discovery_inbox WHERE profile_id = ? AND kind = 'artist_news' "
                    "AND state != 'saved' AND item_date != '' AND item_date < ?",
                    (profile_id, (today - timedelta(days=NEWS_KEEP_DAYS)).isoformat()))
        # expired "not now" answers are filtered out of reads; delete them so
        # the table doesn't grow. same text comparison the read query uses.
        cur.execute("DELETE FROM discovery_feedback WHERE profile_id = ? AND kind = 'not_now' "
                    "AND expires_at IS NOT NULL AND expires_at <= datetime('now')", (profile_id,))
        conn.commit()


# ---- refresh --------------------------------------------------------------------

_STATUS_KEY = 'discovery_inbox_status:{}'
_locks: Dict[int, threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock(profile_id: int) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(profile_id, threading.Lock())


def status(database, profile_id: int) -> Dict[str, Any]:
    try:
        return json.loads(database.get_metadata(_STATUS_KEY.format(profile_id)) or '{}') or {}
    except (TypeError, ValueError):
        return {}


def is_stale(database, profile_id: int) -> bool:
    at = status(database, profile_id).get('refreshed_at')
    try:
        return not at or _now() - datetime.fromisoformat(at) > STALE_AFTER
    except ValueError:
        return True


def refresh(database, profile_id: int, *, today: Optional[date] = None,
            concerts: Optional[Callable[[str], List[Dict[str, Any]]]] = None) -> Dict[str, Any]:
    """Run every source. Each one that fails is reported and the rest still
    land: the inbox shows what it has and says what didn't answer."""
    today = today or date.today()
    sources: Dict[str, Dict[str, Any]] = {}
    for name, run in (('releases', lambda: collect_releases(database, profile_id, today)),
                      ('concerts', lambda: collect_concerts(database, profile_id, concerts)),
                      ('news', lambda: collect_news(database, profile_id))):
        try:
            n = run()
            sources[name] = {'state': 'off'} if n is None else {'state': 'ok', 'count': n}
        except Exception as exc:  # noqa: BLE001 - one source never blanks the rest
            logger.warning("inbox source %s failed: %s", name, exc)
            sources[name] = {'state': 'failed', 'error': str(exc)[:200]}
    try:
        _prune(database, profile_id, today)
        _mark_added(database, profile_id, _rows(database, profile_id, ('unread', 'saved')),
                    _library_has(database))
    except Exception as exc:  # noqa: BLE001
        logger.debug("inbox housekeeping failed: %s", exc)
    result = {'refreshed_at': _now().isoformat(timespec='seconds'), 'sources': sources}
    try:
        database.set_metadata(_STATUS_KEY.format(profile_id), json.dumps(result))
    except Exception as exc:  # noqa: BLE001
        logger.debug("inbox status write failed: %s", exc)
    return result


def refresh_in_background(database, profile_id: int) -> bool:
    """Start a refresh unless one is already running for the profile."""
    lock = _lock(profile_id)
    if not lock.acquire(blocking=False):
        return False

    def run():
        try:
            refresh(database, profile_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("inbox refresh failed: %s", exc)
        finally:
            lock.release()

    from core.library_scope import carrying_scope

    threading.Thread(target=carrying_scope(run), name=f"inbox-refresh-{profile_id}", daemon=True).start()
    return True


def is_refreshing(profile_id: int) -> bool:
    return _lock(profile_id).locked()


def unanswered(status_payload: Dict[str, Any]) -> List[str]:
    """The sources that failed last time, for "X didn't answer, showing the rest"."""
    return [name for name, s in (status_payload.get('sources') or {}).items()
            if s.get('state') == 'failed']
