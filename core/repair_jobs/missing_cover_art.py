"""Missing Cover Art Filler Job — finds albums without artwork and locates art from APIs."""

import hashlib
import json
from contextlib import closing, nullcontext

from core.library2.maintenance_subjects import active_album_subjects, active_album_subject_chunks
from core.library2.maintenance_subjects import subject_details
from core.lookup_failures import LookupFailures, watch_lookup_failures
from core.repair_jobs import register_job
from core.repair_jobs.empty_lookup_memory import EmptyLookupMemory
from core.repair_jobs.base import (
    JobContext, JobResult, RepairJob, get_scope_entities, get_scope_file_paths,
    stop_or_pause, whole_library_run,
)
from core.repair_jobs.cover_art_state import library_picture
from utils.logging_config import get_logger

logger = get_logger("repair_job.cover_art")

_NAME_STOPWORDS = {'the', 'a', 'an', 'and', 'of', 'feat', 'ft', 'featuring'}


def _name_tokens(value) -> set:
    """significant words of a name: case, punctuation, (qualifiers) and a
    trailing feat. dropped"""
    import re
    s = (value or '').lower()
    s = re.sub(r'[\(\[\{].*?[\)\]\}]', ' ', s)
    s = re.sub(r'\b(?:feat|ft|featuring)\b.*', ' ', s)
    s = re.sub(r'[^a-z0-9]+', ' ', s)
    return set(s.split()) - _NAME_STOPWORDS


def _artist_art_by_name(artist_name, source_order=None):
    """3.6.1's artist-photo search by name, for an artist no provider id
    reaches. exact significant-word match only, never a fuzzy photo.
    returns (url, source) or (None, None)"""
    if not artist_name or not _name_tokens(artist_name):
        return None, None
    try:
        from core.metadata_service import get_client_for_source, get_primary_source, get_source_priority
        order = list(source_order or get_source_priority(get_primary_source()))
    except Exception as e:  # noqa: BLE001 - no registry, no search
        logger.debug("artist-art name search unavailable: %s", e)
        return None, None
    for source in order:
        try:
            client = get_client_for_source(source)
        except Exception:  # noqa: BLE001
            client = None
        if not client or not hasattr(client, 'search_artists'):
            continue
        try:
            for res in (client.search_artists(artist_name, limit=5) or []):
                name = res.get('name') if isinstance(res, dict) else getattr(res, 'name', None)
                if not name or _name_tokens(name) != _name_tokens(artist_name):
                    continue
                url = getattr(res, 'image_url', None)
                if isinstance(res, dict):
                    url = res.get('image_url') or next(
                        (i.get('url') for i in (res.get('images') or []) if isinstance(i, dict)),
                        None)
                if url:
                    return url, source
        except Exception as e:  # noqa: BLE001 - one source must not end the search
            logger.debug("%s artist-art lookup failed for %r: %s", source, artist_name, e)
    return None, None


def _has_photo(url) -> bool:
    """the library holds a real picture for this artist, not a blank or a
    provider's placeholder"""
    url = str(url or '').strip()
    if not url:
        return False
    try:
        from core.metadata.artist_image import is_placeholder_artist_image
        return not is_placeholder_artist_image(url)
    except Exception:  # noqa: BLE001 - no checker, a url is a photo
        return True


def _source_words(source) -> str:
    return {'library': "the library's own cover",
            'embedded': 'the cover inside the files'}.get(str(source or ''), str(source or 'a source'))


# findings closed per transaction by _resolve_complete
_RESOLVE_BATCH = 100
# albums judged between two rounds of closes in a run
_RESOLVE_EVERY = 1000
# a batch that meets a locked database is tried again this many times, after
# these pauses (seconds): the connection already waits its busy timeout first
_RESOLVE_RETRY_PAUSES = (2.0, 5.0, 10.0)


def _resolve_complete(db, job_id, album_ids) -> int:
    """#2202: an album the scan found complete has nothing left to fill. its
    open finding, filed before a check was fixed or a cover was added by
    hand, stayed open with nothing to change

    committed per small batch: one transaction over a chunk's albums held the
    write lock 14-22 s for ~700 closes. a batch that meets a locked database
    is tried again; before, the first "database is locked" dropped every
    close of the chunk, said only at debug level, and a whole pass on a busy
    library closed nothing."""
    import sqlite3
    import time

    ids = [f"lib2:{int(album_id)}" for album_id in album_ids if album_id is not None]
    if not ids:
        return 0
    resolved = failed = 0
    conn = db._get_connection()
    try:
        for start in range(0, len(ids), _RESOLVE_BATCH):
            chunk = ids[start:start + _RESOLVE_BATCH]
            for attempt in range(len(_RESOLVE_RETRY_PAUSES) + 1):
                try:
                    closed = conn.execute(
                        "UPDATE repair_findings SET status = 'resolved', user_action = 'obsolete', "
                        "resolved_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP "
                        # the unary + keeps the planner on the entity index: with
                        # a hundred ids it chose (status, job_id, finding_type)
                        # and walked every pending finding of the job (90k,
                        # 1-2 s with the write lock held) for each batch
                        "WHERE +job_id = ? AND +status = 'pending' AND +finding_type = 'missing_cover_art' "
                        f"AND entity_type = 'album' AND entity_id IN ({','.join('?' for _ in chunk)})",
                        [job_id, *chunk]).rowcount or 0
                    conn.commit()
                    resolved += closed
                    break
                except sqlite3.OperationalError as exc:
                    try:
                        conn.rollback()
                    except Exception as rb:  # noqa: BLE001
                        logger.debug("[Cover Art Filler] rollback failed: %s", rb)
                    if "locked" not in str(exc).lower() or attempt == len(_RESOLVE_RETRY_PAUSES):
                        failed += len(chunk)
                        logger.warning("[Cover Art Filler] could not close the findings of %d complete "
                                       "album(s): %s", len(chunk), exc)
                        break
                    time.sleep(_RESOLVE_RETRY_PAUSES[attempt])
        if resolved:
            logger.info("[Cover Art Filler] closed %d finding(s) for albums that have every cover", resolved)
    except Exception as exc:  # noqa: BLE001 - tidying old rows never fails a scan
        logger.warning("[Cover Art Filler] closing complete findings failed: %s", exc)
    finally:
        conn.close()
    return resolved


def _hand_tagged_filter(context):
    """a function that drops the hand-tagged albums from a list of album
    subjects: any hand-tagged file protects its album (3.6.1's album lock).
    The locked album ids are read once, a chunk of whole albums at a time
    (not every file's subject: past 14 GB on a 1.2M-file library)."""
    from core.library2.maintenance_subjects import active_file_subject_chunks, active_file_subjects
    from core.repair_jobs.base import hand_tagged_path_keys, is_hand_tagged_path
    keys = hand_tagged_path_keys(getattr(context, 'db', None))
    if not keys:
        return list
    locked = set()
    for chunk in active_file_subject_chunks(context.db, context.config_manager,
                                            read=active_file_subjects):
        locked.update(s.get('album_id') for s in chunk
                      if is_hand_tagged_path(s.get('path'), keys))
    return lambda albums: [a for a in albums if a.get('album_id') not in locked
                           and not is_hand_tagged_path(a.get('rep_path'), keys)]


def _drop_hand_tagged_albums(context, albums, keep=None):
    """``keep``: a run's _hand_tagged_filter, read once for all its chunks"""
    return (keep or _hand_tagged_filter(context))(albums)


def _kept_artist_photo(stored, signature):
    """the photo a past run found for this artist, if it was found for the
    same provider ids"""
    if not stored:
        return None
    try:
        data = json.loads(stored)
        if data.get("sig") != signature or not data.get("url"):
            return None
        from core.library2.provider_adapters import ArtworkProviderResult
        return ArtworkProviderResult(kind="artist", source=data.get("source") or "",
                                     provider_entity_id=data.get("id"), url=data["url"])
    except (TypeError, ValueError, AttributeError):
        return None


def _stored_cover_tags(conn, file_id, path, config):
    """the cover verdict stored for this file, when the file has not changed
    since it was read: the same size on disk as the row says. ``None`` means
    read the file.

    a whole pass opened one audio file per album to see whether it carries
    a cover (hours on a quarter of a million albums, most of the pass),
    though the tag cache already says so for every file read before.
    embedding or removing a cover changes the size, so such a file is read
    again. the folder's cover file is looked up live when it counts."""
    if conn is None or not file_id or not path:
        return None
    try:
        row = conn.execute("SELECT size, tags_json FROM lib2_track_files WHERE id=?",
                           (int(file_id),)).fetchone()
        if not row or row[0] is None:
            return None
        stored = json.loads(row[1] or "{}")
        if not isinstance(stored, dict) or "cover" not in stored:
            return None
        import os
        if os.stat(path).st_size != int(row[0]):
            return None
    except Exception:  # noqa: BLE001 - anything unclear: read the file
        return None
    tags = {"has_cover_art": bool(stored["cover"])}
    if (config or {}).get("metadata_enhancement.cover_art_download", True):
        import os
        from core.metadata.art_apply import folder_has_cover_sidecar
        tags["cover_sidecar"] = folder_has_cover_sidecar(os.path.dirname(path))
    return tags


@register_job
class MissingCoverArtJob(RepairJob):
    job_id = 'missing_cover_art'
    display_name = 'Cover Art Filler'
    description = 'Finds albums missing artwork and locates art from metadata sources'
    help_text = (
        'Checks three places for every album: the cover saved in the library, the cover '
        'inside the audio files (only when embedding art is on in Settings), and a cover '
        'file such as cover.jpg in the album folder (only when cover.jpg downloads are on). '
        'An album missing a cover in any of them gets a finding that shows all three side '
        'by side.\n\n'
        'Where the cover comes from: when the library already has one, no source is '
        'asked. When it has none, your cover-art sources '
        '(Settings > metadata enhancement art order) are searched by album and artist, '
        'then Prefer Source (if set) or the primary metadata source, and the finding says '
        'which source answered.\n\n'
        'A cover file counts by any usual name in any case (cover, folder, front, album, '
        'albumart; jpg, jpeg, png, webp), and a Disc 1 / CD2 folder counts the one in the '
        'release folder above it. A saved library cover that no longer loads counts as '
        'missing. An album that has every cover closes its old finding on the next scan.\n\n'
        'Every cover on a finding can be picked: the library\'s, the folder\'s, the one inside '
        'the files or the found one. The best one starts picked. Apply Art only fills the '
        'places that are missing a cover with it. A cover you have is kept, and a cover you '
        'picked yourself wins, unless you pick the found cover over it. Change cover on a '
        'finding opens the same picker as the album page, so you can choose any other cover. '
        'An artist with no photo at all also gets a suggested photo, applied only when '
        'you press Use for artist.\n\n'
        'Settings:\n'
        '- Prefer Source: Optional source to try first; otherwise the primary metadata source is used\n'
        '- Remember Empty Lookups: When on, an empty album or artist name search is not run '
        'again until it changes, your art sources change, or the recheck time passes. '
        'Fewer repeated requests to the metadata services\n'
        '- Recheck After Days: How long an empty answer is trusted (default 7)'
    )
    icon = 'repair-icon-coverart'
    default_enabled = True
    default_interval_hours = 48
    default_settings = {
        'remember_empty_lookups': False,
        'recheck_after_days': 7,
        'include_artists': True,
    }
    auto_fix = False
    supports_file_scope = True

    def scan(self, context: JobContext) -> JobResult:
        result = JobResult()
        self._artist_photos = {}  # _artist_photo, one run's answers
        settings = self._get_settings(context)
        configured_order = (
            context.config_manager.get("metadata_enhancement.album_art_order")
            if context.config_manager else None
        )
        source_order = tuple(configured_order or ()) or None
        prefer_source = str(settings.get("prefer_source") or "").strip().lower()
        if prefer_source:
            remaining = tuple(source for source in (source_order or ()) if source != prefer_source)
            source_order = (prefer_source, *remaining)
        # hand-tagged: the user typed this release, a name search would give a
        # bootleg the studio cover
        # any hand-tagged file protects its album, not only the one the album
        # row happens to show (3.6.1's album lock)
        # a chunk of albums at a time: the whole list of album subjects went
        # past 6 GB on a 250k-album library. only the album ids are kept
        # across chunks (the empty-lookup memory prunes by them)
        keep = _hand_tagged_filter(context)
        plan = {'total': 0}
        # a whole-library run judges only the albums that changed since this
        # job last judged them, and every album once a month (album_changes)
        changes = getattr(context, 'album_changes', None)
        about = None
        if get_scope_file_paths(context) is not None:
            with closing(context.db._get_connection()) as conn:
                about = get_scope_entities(context, conn)
        chunks = active_album_subject_chunks(
            context.db, context.config_manager, changes=changes,
            **({} if about is None else {'only': {i for kind, i in about if kind == 'album'}}),
            on_plan=lambda count: plan.update(total=count))
        seen_ids: list = []

        def _albums():
            for chunk in chunks:
                kept = _drop_hand_tagged_albums(context, chunk, keep=keep)
                seen_ids.extend(subject['album_id'] for subject in kept)
                yield from kept
                # the run judged the whole chunk (a stop leaves the generator
                # here, unresumed): a restart goes on after it
                if changes is not None:
                    changes.checked(subject['album_id'] for subject in chunk)
        # Opt-in (#1708): an album no source had art for is not searched again
        # until what is asked changes or the recheck time passes.
        memory = None
        if settings.get('remember_empty_lookups'):
            try:
                recheck_days = max(0.0, float(settings.get('recheck_after_days', 7)))
            except (TypeError, ValueError):
                recheck_days = 7.0
            memory = EmptyLookupMemory.open(context.db, self.job_id, recheck_days)
            # artists no source had a photo for, kept apart from the albums
            # (a whole pass prunes the album keys it did not see)
            self._artist_memory = EmptyLookupMemory.open(
                context.db, f"{self.job_id}:artist_photo", recheck_days)
            # and the photo a source did have: it is only suggested, so the
            # artist stays photo-less until the suggestion is accepted and
            # every pass searched for the same photo again
            self._artist_found = EmptyLookupMemory.open(
                context.db, f"{self.job_id}:artist_photo_found", recheck_days)
        # The provider clients turn a failed request into an empty result, so
        # the requests are watched: a throttled lookup is not an empty answer.
        remembering = memory or self.__dict__.get('_artist_memory')
        watching = watch_lookup_failures() if remembering else nullcontext(LookupFailures())
        try:
            with watching as health:
                self._artist_health = health
                finished = self._scan_albums(context, result, _albums(), source_order, memory, health,
                                             total_of=lambda: plan['total'])
                if finished and settings.get('include_artists', True):
                    from core.metadata.artist_artwork import artist_scan
                    with artist_scan():
                        self._scan_artists(context, result, about)
            if (memory and finished and whole_library_run(context)
                    and (changes is None or changes.album_count is None)):
                # only a scan that saw every album may forget the missing ones,
                # and a run in one library saw that library's albums only. a
                # changed-albums run, or the rest of a whole pass, saw a part
                memory.prune(str(album_id) for album_id in seen_ids)
        finally:
            if memory:
                memory.close()
            for attr in ('_artist_memory', '_artist_found'):
                kept = self.__dict__.pop(attr, None)
                if kept:
                    kept.close()
            self.__dict__.pop('_artist_health', None)
        total = plan['total']
        if context.update_progress:
            context.update_progress(total, total)
        return result

    def _artist_photo(self, subject):
        """a photo for an artist that has none, asked once per run: the same
        searches ran again for every album of the artist (a DJ with a thousand
        albums, a thousand identical lookups across every source). an artist
        no source had a photo for is remembered too: the next run asks again"""
        cache = self.__dict__.setdefault('_artist_photos', {})
        key = (subject.get("artist_id") or subject.get("artist_name") or "",
               tuple(sorted((subject.get("artist_source_ids") or {}).items())))
        if key in cache:
            return cache[key]
        # with remember_empty_lookups on, an artist no source had a photo for
        # is not asked again until the recheck time passes, across restarts
        # too: after a restart every photo-less artist was searched again, at
        # one MusicBrainz request a second (16 albums/min instead of ~150)
        artist_memory = self.__dict__.get('_artist_memory')
        memory_key = str(key[0])
        memory_sig = repr(key[1])
        if artist_memory and artist_memory.recently_empty(memory_key, memory_sig):
            cache[key] = None
            return None
        found = self.__dict__.get('_artist_found')
        kept = _kept_artist_photo(found.recent(memory_key) if found else None, memory_sig)
        if kept is not None:
            cache[key] = kept
            return kept
        health = self.__dict__.get('_artist_health')
        failures_before = getattr(health, 'count', 0)
        from core.library2.provider_adapters import fetch_artwork_url
        artist_result = fetch_artwork_url(
            "artist",
            artist_name=subject.get("artist_name") or "",
            source_ids=subject.get("artist_source_ids") or {},
        )
        if artist_result is None:
            # no provider id reaches this artist: search by name, as 3.6.1 did
            url, source = _artist_art_by_name(subject.get("artist_name"))
            if url:
                from core.library2.provider_adapters import ArtworkProviderResult
                artist_result = ArtworkProviderResult(
                    kind="artist", source=source, provider_entity_id=None, url=url)
        cache[key] = artist_result
        if found is not None:
            if artist_result is not None:
                found.remember(memory_key, json.dumps({
                    "sig": memory_sig, "source": artist_result.source,
                    "id": artist_result.provider_entity_id, "url": artist_result.url}))
            else:
                found.forget(memory_key)
        if artist_memory:
            if artist_result is not None:
                artist_memory.forget(memory_key)
            elif getattr(health, 'count', 0) == failures_before:
                # a throttled or failed request is not "no photo"
                artist_memory.remember(memory_key, memory_sig)
        return artist_result

    def _scan_albums(self, context, result, albums, source_order, memory, health, total_of=None):
        # one connection for the stored tag reads (_stored_cover_tags)
        try:
            conn = context.db._get_connection()
        except Exception:  # noqa: BLE001 - no connection: every file is read
            conn = None
        try:
            return self._scan_album_list(context, result, albums, source_order, memory, health,
                                         total_of=total_of, conn=conn)
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception as exc:  # noqa: BLE001
                    logger.debug("closing the stored tag connection failed: %s", exc)

    def _scan_album_list(self, context, result, albums, source_order, memory, health,
                         total_of=None, conn=None):
        import os

        from core.library2.paths import resolve_lib2_path
        from core.library2.provider_adapters import fetch_artwork_url
        from core.library2.tag_cache import observe_file_tags
        from core.library2.validation import artwork_checks

        complete, flagged, closed = set(), set(), set()
        for index, subject in enumerate(albums):
            if context.check_stop() or (index % 10 == 0 and context.wait_if_paused()):
                return False
            if memory and index % 25 == 0:
                memory.commit()
                for attr in ('_artist_memory', '_artist_found'):
                    if self.__dict__.get(attr):
                        self.__dict__[attr].commit()
            # closed as the run goes: kept to the end of a whole pass (hours on
            # a large library), every close was lost to a restart while the
            # pass itself resumed after the albums already judged
            if index and index % _RESOLVE_EVERY == 0:
                closing = complete - flagged - closed
                _resolve_complete(context.db, self.job_id, closing)
                closed |= closing
            # the bar moves while the run works, not only at its end
            if index % 25 == 0 and context.update_progress and total_of is not None:
                total = total_of()
                context.update_progress(index, max(total, index))
            result.scanned += 1
            raw_path = str(subject.get("rep_path") or "")
            resolved = raw_path if os.path.isfile(raw_path) else resolve_lib2_path(
                raw_path, config_manager=context.config_manager,
            )
            tags = (_stored_cover_tags(conn, subject.get('file_id'), resolved, context.config_manager)
                    if resolved else {})
            if tags is None:
                tags = observe_file_tags(context.db, subject['file_id'], resolved, context.config_manager, self.job_id)
            if tags.get('error'):
                result.errors += 1
                continue
            embedded, sidecar = bool(tags.get('has_cover_art')), bool(tags.get('cover_sidecar'))
            checks = artwork_checks(str(subject.get('album_image') or '').strip(),
                                    tags, context.config_manager or {})
            db_missing, embed_missing, sidecar_missing = (checks[key] == 'missing' for key in ('artwork_database', 'cover', 'artwork_sidecar'))
            if not (db_missing or embed_missing or sidecar_missing):
                # #2202: nothing missing, so a finding filed before (a check
                # that has since been fixed, a cover added by hand) closes
                complete.add(subject['album_id'])
                result.skipped += 1
                continue
            flagged.add(subject['album_id'])

            # #2202: a saved cover counts only when it is a picture. a link
            # that no longer loads said "the library has a cover to copy"
            # over an empty tile, and Apply Art had nothing to copy
            library_broken = not db_missing and not library_picture(
                context.db, context.config_manager, subject['album_id'],
                subject.get('album_image'))
            if library_broken:
                db_missing = True
                checks = {**checks, 'artwork_database': 'missing'}

            key = str(subject['album_id'])
            signature = self._lookup_signature(subject, source_order)
            # #2169: a library that already has a cover gives it to the files
            # and the folder. asking a source for another one only showed a
            # picture apply never used
            library_cover = not db_missing
            if library_cover or (memory and memory.recently_empty(key, signature)):
                provider_result = None
            else:
                failures_before = health.count
                provider_result = fetch_artwork_url(
                    "album",
                    artist_name=subject.get("artist_name") or "",
                    album_title=subject.get("title") or "",
                    source_ids=subject.get("album_source_ids") or {},
                    source_order=source_order,
                )
                if memory and provider_result:
                    memory.forget(key)
                elif memory and health.count == failures_before and not self._spotify_rate_limited(context):
                    memory.remember(key, signature)
            sidecar_from_embedded = sidecar_missing and embedded
            # #2202: any cover the album already has can fill the places
            # without one: the folder's fills the files too
            folder_cover = embed_missing and sidecar
            if provider_result is None and not (sidecar_from_embedded or folder_cover or library_cover):
                result.skipped += 1
                continue
            # #2169: an artist photo is only suggested for an artist with no
            # photo at all. offering one beside a photo they have put avatars
            # in a cover tool, often the same picture twice
            artist_result = None
            if not _has_photo(subject.get("artist_image")):
                artist_result = self._artist_photo(subject)
            details = {
                "album_id": f"lib2:{subject['album_id']}",
                "library_owner_id": subject.get("owner_profile_id"),
                "album_title": subject.get("title"),
                "artist": subject.get("artist_name"),
                "artist_id": subject.get("artist_id"),
                "found_artwork_url": provider_result.url if provider_result else None,
                "artwork_source": (provider_result.source if provider_result
                                   else "library" if library_cover
                                   else "embedded" if sidecar_from_embedded
                                   else "folder" if folder_cover else "library"),
                "library_has_cover": library_cover,
                "library_cover_broken": library_broken,
                "artwork_source_id": (
                    provider_result.provider_entity_id if provider_result else None
                ),
                "artist_thumb_url": subject.get("artist_image"),
                "found_artist_url": (
                    artist_result.url
                    if artist_result and artist_result.url != subject.get("artist_image")
                    else None
                ),
                "artist_artwork_source": artist_result.source if artist_result else None,
                "album_folder": os.path.dirname(raw_path) if raw_path else None,
                "db_missing": db_missing,
                "artwork_checks": checks,
                "embed_missing": embed_missing,
                "sidecar_missing": sidecar_missing,
                "sidecar_from_embedded": sidecar_from_embedded,
                "musicbrainz_release_id": (
                    subject.get("album_source_ids") or {}
                ).get("musicbrainz"),
            }
            details.update(subject_details(subject))
            if context.create_finding:
                inserted = context.create_finding(
                    job_id=self.job_id,
                    finding_type="missing_cover_art",
                    severity="info",
                    entity_type="album",
                    entity_id=f"lib2:{subject['album_id']}",
                    file_path=raw_path or None,
                    title=f"Artwork storage gaps: {subject.get('title') or 'Unknown'}",
                    description=(
                        f'Artwork for "{subject.get("title")}" by '
                        f'{subject.get("artist_name") or "Unknown"} can be repaired '
                        f'from {_source_words(details["artwork_source"])}. Missing: '
                        + ', '.join(name for name, missing in (('database image', db_missing), ('embedded image', embed_missing), ('cover file', sidecar_missing)) if missing)
                        + ('. The saved library cover no longer loads' if library_broken else '')
                    ),
                    details=details,
                )
                if inserted:
                    result.findings_created += 1
                else:
                    result.findings_skipped_dedup += 1
        # an album listed twice (one row per library) closes only when no
        # row of it is missing anything
        _resolve_complete(context.db, self.job_id, complete - flagged - closed)
        return True

    def _scan_artists(self, context, result, about=None) -> None:
        """Scan artists missing a picture (including non-MBID artists) via verified
        artist artwork lookups (Phase 12). ``about``: what a scoped run asked for."""
        from core.metadata import artist_artwork
        from core.metadata.artist_image import (
            checked_photo_urls, is_placeholder_artist_image, remember_photo_checks)

        self._has_fanart = bool(artist_artwork.fanart_api_key())
        try:
            conn = context.db._get_connection()
        except Exception:  # noqa: BLE001
            return
        try:
            has_artists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='lib2_artists'"
            ).fetchone()
            if not has_artists:
                return
            cols = {
                str(r[1]).lower()
                for r in conn.execute("PRAGMA table_info(lib2_artists)").fetchall()
            }
            if "name" not in cols or "image_url" not in cols:
                return
            mbid_col = "a.musicbrainz_id" if "musicbrainz_id" in cols else "NULL"
            # the deezer id lives in external_ids; there's no deezer_id column,
            # so every artist without an mbid went by name (#2888)
            if "deezer_id" in cols:
                dz_col = "a.deezer_id"
            elif "external_ids" in cols:
                dz_col = "json_extract(a.external_ids, '$.deezer')"
            else:
                dz_col = "NULL"
            tables = {
                str(r[0]) for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            # only artists with music on disk: an artist credited on a song
            # with no file shows nowhere, and a photo lookup for them only
            # fills Findings with strangers (#2888)
            owned = ""
            if {"lib2_albums", "lib2_tracks", "lib2_track_files", "lib2_track_artists"} <= tables:
                owned = (
                    " WHERE EXISTS (SELECT 1 FROM lib2_albums oal"
                    "   JOIN lib2_tracks ot ON ot.album_id = oal.id"
                    "   JOIN lib2_track_files ofl ON ofl.track_id = ot.id"
                    "  WHERE oal.primary_artist_id = a.id)"
                    " OR EXISTS (SELECT 1 FROM lib2_track_artists ota"
                    "   JOIN lib2_track_files ofl2 ON ofl2.track_id = ota.track_id"
                    "  WHERE ota.artist_id = a.id)"
                )
            rows = conn.execute(
                f"SELECT a.id, a.name, a.image_url, {mbid_col}, {dz_col} FROM lib2_artists a{owned}"
            ).fetchall()
            if about is not None:
                rows = [row for row in rows if ("artist", row[0]) in about]
            photo_checks = checked_photo_urls(conn)
            has_albums = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='lib2_albums'"
            ).fetchone() is not None
            albums_by_artist: dict = {}
            if has_albums:
                alb_cols = {
                    str(r[1]).lower()
                    for r in conn.execute("PRAGMA table_info(lib2_albums)").fetchall()
                }
                alb_artist_col = (
                    "primary_artist_id"
                    if "primary_artist_id" in alb_cols
                    else ("artist_id" if "artist_id" in alb_cols else None)
                )
                if alb_artist_col and "title" in alb_cols:
                    for aid, atitle in conn.execute(
                        f"SELECT {alb_artist_col}, title FROM lib2_albums WHERE title IS NOT NULL"
                    ):
                        if aid is not None and atitle:
                            albums_by_artist.setdefault(int(aid), []).append(str(atitle))
        except Exception as exc:  # noqa: BLE001
            logger.debug("missing_cover_art artist scan skipped: %s", exc)
            return
        finally:
            conn.close()

        new_checks: dict = {}
        try:
            memory = self.__dict__.get('_artist_memory')
            for i, (artist_id, name, image_url, mbid, deezer_id) in enumerate(rows):
                if stop_or_pause(context):
                    return
                if memory and i % 50 == 0:
                    memory.commit()
                stored = str(image_url or "").strip()
                if stored and not is_placeholder_artist_image(stored):
                    # a stored deezer photo can be its stand-in behind a
                    # redirect (#2888): asked once per address, remembered
                    deezer = "dzcdn.net" in stored or "deezer.com" in stored
                    known = photo_checks.get(stored, new_checks.get(stored)) if deezer else False
                    if known is None and len(new_checks) < self._PHOTO_CHECKS_PER_RUN:
                        known = artist_artwork.deezer_redirect_placeholder(stored)
                        if known is not None:
                            new_checks[stored] = known
                    if not known:
                        continue
                if not name or not str(name).strip():
                    continue
                self._artist_photo_finding(
                    context, result, artist_artwork, artist_id, name, mbid, deezer_id,
                    tuple(albums_by_artist.get(int(artist_id), ())))
        finally:
            if new_checks:
                try:
                    from contextlib import closing
                    with closing(context.db._get_connection()) as wconn:
                        remember_photo_checks(wconn, new_checks)
                        wconn.commit()
                except Exception as exc:  # noqa: BLE001 - asked again next run
                    logger.debug("artist photo checks not saved: %s", exc)

    # deezer photo addresses asked about per run: the first scan of a big
    # library spreads its HEADs over a few runs instead of one long one
    _PHOTO_CHECKS_PER_RUN = 400

    def _artist_photo_finding(self, context, result, artist_artwork, artist_id, name,
                              mbid, deezer_id, expected_albums) -> None:
        mbid = str(mbid or "").strip()
        deezer_id = str(deezer_id or "").strip()
        # Without provider IDs only Deezer is queried. This path checks
        # namesakes against the artist's albums, unlike the album job's
        # separate photo cache. Neither answer can stand in for the other.
        # An artist with provider IDs no source had a photo for is remembered
        # too, under its own key with the IDs in the signature: otherwise
        # every pass searched all of them again (tens of thousands in a big
        # library, hours holding the queue at 100 %)
        memory = self.__dict__.get('_artist_memory')
        name = str(name).strip()
        if mbid or deezer_id:
            key = f"artist-ids:{artist_id}"
            # a fanart.tv key that came since is one more place to look
            signed = [name, mbid, deezer_id, sorted(expected_albums),
                      bool(mbid and self.__dict__.get('_has_fanart'))]
        else:
            key = f"deezer-name:{artist_id}"
            signed = [name, sorted(expected_albums)]
        if memory:
            signature = hashlib.sha256(json.dumps(signed).encode()).hexdigest()
            if memory.recently_empty(key, signature):
                return
            failures = self._artist_health.count
        cand = artist_artwork.candidates(
            name,
            mbid=mbid,
            deezer_id=deezer_id,
            allow_name_lookup=True,
            expected_albums=expected_albums,
        )
        photos = cand.get("photos") or []
        if not photos:
            if memory and self._artist_health.count == failures:
                memory.remember(key, signature)
            return
        if memory:
            memory.forget(key)
        best_url, source = photos[0]
        # a deezer hit by name alone, with no album of theirs to check it
        # against, can be a namesake: said so, and never applied unseen
        by_name_only = (source == "Deezer" and not mbid and not deezer_id
                        and not expected_albums)
        found = (f"photo found on {source} by name only, check it's them"
                 if by_name_only else f"verified photo found on {source}")
        if context.create_finding:
            inserted = context.create_finding(
                job_id=self.job_id,
                finding_type="missing_artist_art",
                severity="info",
                entity_type="artist",
                entity_id=f"lib2:{artist_id}",
                file_path=None,
                title=f"Missing artist photo: {name}",
                description=f'Artist "{name}" is missing a picture; {found}.',
                details={
                    "artist_id": int(artist_id),
                    "artist_name": str(name),
                    "found_artist_url": best_url,
                    "artist_artwork_source": source,
                    "musicbrainz_artist_id": mbid or None,
                    "by_name_only": by_name_only,
                },
            )
            if inserted:
                result.findings_created += 1
            else:
                result.findings_skipped_dedup += 1

    @staticmethod
    def _lookup_signature(subject, source_order) -> str:
        """A short fingerprint of everything that decides what the lookup asks."""
        ids = subject.get("album_source_ids") or {}
        payload = json.dumps(
            [subject.get("title"), subject.get("artist_name"),
             sorted((k, str(v)) for k, v in ids.items() if v), list(source_order or [])],
            default=str)
        return hashlib.sha1(payload.encode('utf-8')).hexdigest()[:16]

    @staticmethod
    def _spotify_rate_limited(context) -> bool:
        check = getattr(context, 'is_spotify_rate_limited', None)
        try:
            return bool(check()) if callable(check) else False
        except Exception:  # noqa: BLE001 - an unreadable flag means "do not trust this answer"
            return True

    def _get_settings(self, context: JobContext) -> dict:
        if not context.config_manager:
            return self.default_settings.copy()
        cfg = context.config_manager.get(f'repair.jobs.{self.job_id}.settings', {})
        merged = self.default_settings.copy()
        merged.update(cfg)
        return merged

    def estimate_scope(self, context: JobContext) -> int:
        try:
            # the plan's light id query, not the whole list of subjects
            count = {'n': 0}
            chunks = active_album_subject_chunks(context.db, context.config_manager, chunk_albums=1,
                                                 on_plan=lambda n: count.update(n=n))
            next(chunks, None)
            chunks.close()
            return count['n']
        except Exception:
            return 0
