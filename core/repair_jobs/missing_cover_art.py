"""Missing Cover Art Filler Job — finds albums without artwork and locates art from APIs."""

import hashlib
import json
from contextlib import nullcontext

from core.library2.maintenance_subjects import active_album_subjects
from core.library2.maintenance_subjects import subject_details
from core.lookup_failures import LookupFailures, watch_lookup_failures
from core.repair_jobs import register_job
from core.repair_jobs.empty_lookup_memory import EmptyLookupMemory
from core.repair_jobs.base import (
    JobContext, JobResult, RepairJob, whole_library_run,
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


def _resolve_complete(db, job_id, album_ids) -> int:
    """#2202: an album the scan found complete has nothing left to fill. its
    open finding, filed before a check was fixed or a cover was added by
    hand, stayed open with nothing to change"""
    ids = [f"lib2:{int(album_id)}" for album_id in album_ids if album_id is not None]
    if not ids:
        return 0
    resolved = 0
    conn = db._get_connection()
    try:
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            resolved += conn.execute(
                "UPDATE repair_findings SET status = 'resolved', user_action = 'obsolete', "
                "resolved_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP "
                "WHERE job_id = ? AND status = 'pending' AND finding_type = 'missing_cover_art' "
                f"AND entity_type = 'album' AND entity_id IN ({','.join('?' for _ in chunk)})",
                [job_id, *chunk]).rowcount or 0
        conn.commit()
        if resolved:
            logger.info("[Cover Art Filler] closed %d finding(s) for albums that have every cover", resolved)
    except Exception as exc:  # noqa: BLE001 - tidying old rows never fails a scan
        logger.debug("[Cover Art Filler] closing complete findings failed: %s", exc)
    finally:
        conn.close()
    return resolved


def _drop_hand_tagged_albums(context, albums):
    from core.library2.maintenance_subjects import active_file_subjects
    from core.repair_jobs.base import hand_tagged_path_keys, is_hand_tagged_path
    keys = hand_tagged_path_keys(getattr(context, 'db', None))
    if not keys:
        return list(albums)
    locked = {s.get('album_id') for s in active_file_subjects(context.db, context.config_manager)
              if is_hand_tagged_path(s.get('path'), keys)}
    return [a for a in albums if a.get('album_id') not in locked
            and not is_hand_tagged_path(a.get('rep_path'), keys)]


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
        '- Remember Empty Lookups: When on, an album no source had art for is not searched '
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

    def scan(self, context: JobContext) -> JobResult:
        result = JobResult()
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
        albums = _drop_hand_tagged_albums(
            context, active_album_subjects(context.db, context.config_manager))
        total = len(albums)
        # Opt-in (#1708): an album no source had art for is not searched again
        # until what is asked changes or the recheck time passes.
        memory = None
        if settings.get('remember_empty_lookups'):
            try:
                recheck_days = max(0.0, float(settings.get('recheck_after_days', 7)))
            except (TypeError, ValueError):
                recheck_days = 7.0
            memory = EmptyLookupMemory.open(context.db, self.job_id, recheck_days)
        # The provider clients turn a failed request into an empty result, so
        # the requests are watched: a throttled lookup is not an empty answer.
        watching = watch_lookup_failures() if memory else nullcontext(LookupFailures())
        try:
            with watching as health:
                finished = self._scan_albums(context, result, albums, source_order, memory, health)
                if finished and settings.get('include_artists', True):
                    self._scan_artists(context, result)
            if memory and finished and whole_library_run(context):
                # only a scan that saw every album may forget the missing ones,
                # and a run in one library saw that library's albums only
                memory.prune(str(subject['album_id']) for subject in albums)
        finally:
            if memory:
                memory.close()
        if context.update_progress:
            context.update_progress(total, total)
        return result

    def _scan_albums(self, context, result, albums, source_order, memory, health):
        import os

        from core.library2.paths import resolve_lib2_path
        from core.library2.provider_adapters import fetch_artwork_url
        from core.library2.tag_cache import observe_file_tags
        from core.library2.validation import artwork_checks

        complete, flagged = set(), set()
        for index, subject in enumerate(albums):
            if context.check_stop() or (index % 10 == 0 and context.wait_if_paused()):
                return False
            if memory and index % 25 == 0:
                memory.commit()
            result.scanned += 1
            raw_path = str(subject.get("rep_path") or "")
            resolved = raw_path if os.path.isfile(raw_path) else resolve_lib2_path(
                raw_path, config_manager=context.config_manager,
            )
            tags = observe_file_tags(context.db, subject['file_id'], resolved, context.config_manager, self.job_id) if resolved else {}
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
            artist_result = None if _has_photo(subject.get("artist_image")) else fetch_artwork_url(
                "artist",
                artist_name=subject.get("artist_name") or "",
                source_ids=subject.get("artist_source_ids") or {},
            )
            if artist_result is None and not _has_photo(subject.get("artist_image")):
                # no provider id reaches this artist: search by name, as 3.6.1 did
                url, source = _artist_art_by_name(subject.get("artist_name"))
                if url:
                    from core.library2.provider_adapters import ArtworkProviderResult
                    artist_result = ArtworkProviderResult(
                        kind="artist", source=source, provider_entity_id=None, url=url)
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
        _resolve_complete(context.db, self.job_id, complete - flagged)
        return True

    def _scan_artists(self, context, result) -> None:
        """Scan artists missing a picture (including non-MBID artists) via verified
        artist artwork lookups (Phase 12)."""
        from core.metadata import artist_artwork
        from core.metadata.artist_image import is_placeholder_artist_image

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
            mbid_col = "musicbrainz_id" if "musicbrainz_id" in cols else "NULL"
            dz_col = "deezer_id" if "deezer_id" in cols else "NULL"
            rows = conn.execute(
                f"SELECT id, name, image_url, {mbid_col}, {dz_col} FROM lib2_artists"
            ).fetchall()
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
                    ).fetchall():
                        if aid is not None and atitle:
                            albums_by_artist.setdefault(int(aid), []).append(str(atitle))
        except Exception as exc:  # noqa: BLE001
            logger.debug("missing_cover_art artist scan skipped: %s", exc)
            return
        finally:
            conn.close()

        for artist_id, name, image_url, mbid, deezer_id in rows:
            if context.check_stop():
                return
            if image_url and str(image_url).strip() and not is_placeholder_artist_image(image_url):
                continue
            if not name or not str(name).strip():
                continue
            cand = artist_artwork.candidates(
                str(name).strip(),
                mbid=str(mbid or "").strip(),
                deezer_id=str(deezer_id or "").strip(),
                allow_name_lookup=True,
                expected_albums=albums_by_artist.get(int(artist_id), ()),
            )
            photos = cand.get("photos") or []
            if not photos:
                continue
            best_url, source = photos[0]
            if context.create_finding:
                inserted = context.create_finding(
                    job_id=self.job_id,
                    finding_type="missing_artist_art",
                    severity="info",
                    entity_type="artist",
                    entity_id=f"lib2:{artist_id}",
                    file_path=None,
                    title=f"Missing artist photo: {name}",
                    description=f'Artist "{name}" is missing a picture; verified photo found on {source}.',
                    details={
                        "artist_id": int(artist_id),
                        "artist_name": str(name),
                        "found_artist_url": best_url,
                        "artist_artwork_source": source,
                        "musicbrainz_artist_id": str(mbid or "").strip() or None,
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
            return len(active_album_subjects(context.db, context.config_manager))
        except Exception:
            return 0
