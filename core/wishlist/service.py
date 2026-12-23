#!/usr/bin/env python3

"""
Wishlist Service - High-level service for managing failed download track wishlist
"""

from typing import Any, Dict, List, Optional

from core.requests.acquisition import AWAITING as AWAITING_SELECTION
from core.wishlist.payloads import extract_wishlist_track_from_modal_info
from database.music_database import MusicDatabase, get_database
from utils.logging_config import get_logger


logger = get_logger("wishlist.service")


def _artist_names(artists: Any) -> List[str]:
    """the names in a row's artists list (dicts or strings)."""
    names = []
    for artist in artists if isinstance(artists, list) else []:
        name = artist.get("name") if isinstance(artist, dict) else artist
        if str(name or "").strip():
            names.append(str(name).strip())
    return names


class WishlistService:
    """Service for managing the wishlist of failed download tracks"""

    def __init__(self, database_path: str = "database/music_library.db"):
        self.database_path = database_path
        self._database = None

    @property
    def database(self):
        """Get database instance (lazy loading)"""
        if self._database is None:
            self._database = get_database(self.database_path)
        return self._database

    def add_failed_track_from_modal(
        self,
        track_info: Dict[str, Any],
        source_type: str = "unknown",
        source_context: Dict[str, Any] = None,
        profile_id: int = 1,
        quality_profile_id: Optional[int] = None,
        detailed: bool = False,
    ):
        """
        Add a failed track from a download modal to the wishlist.

        Args:
            track_info: Track info dictionary from modal's permanently_failed_tracks
            source_type: Type of source ('playlist', 'album', 'manual')
            source_context: Additional context (playlist name, album info, etc.)
            detailed: return the ``add_to_wishlist_detailed`` outcome dict
                instead of the legacy bool, so a caller can tell "already on
                the wishlist" or "blocklisted" apart from a real failure.
        """
        def _not_added(status: str, reason: str):
            if detailed:
                return MusicDatabase._wishlist_outcome(status, reason=reason)
            return False

        try:
            # Reject podcasts from music wishlist
            _is_pod = False
            if source_type == "podcast":
                _is_pod = True
            elif isinstance(track_info, dict) and (
                track_info.get("download_source") == "Podcast"
                or track_info.get("origin") == "podcast"
                or track_info.get("batch_id") == "podcasts"
                or track_info.get("playlist_id") == "podcasts"
            ):
                _is_pod = True
            elif isinstance(source_context, dict) and (
                source_context.get("source_page") == "Podcasts"
                or source_context.get("playlist_id") == "podcasts"
            ):
                _is_pod = True
            elif isinstance(source_context, str) and (
                '"source_page": "Podcasts"' in source_context
                or '"playlist_id": "podcasts"' in source_context
            ):
                _is_pod = True

            if _is_pod:
                logger.info(
                    "Skipping wishlist addition for podcast item: %s",
                    track_info.get("track_name") if isinstance(track_info, dict) else "",
                )
                return _not_added("rejected", "podcast_not_eligible")

            # Extract track data from the modal structure.
            track_data = extract_wishlist_track_from_modal_info(track_info)
            if not track_data:
                logger.error("Could not extract track data from modal info")
                return _not_added("rejected", "no track data")

            # Get failure reason from track_info if available
            failure_reason = track_info.get("failure_reason", "Download failed")

            # Create source info
            source_info = dict(source_context or {})
            if quality_profile_id is None:
                quality_profile_id = (
                    track_info.get("quality_profile_id")
                    or track_data.get("quality_profile_id")
                )

            # Clean up candidates to avoid TrackResult serialization issues
            candidates = track_info.get("candidates", [])
            cleaned_candidates = []
            for candidate in candidates:
                if hasattr(candidate, "__dict__"):
                    # Convert TrackResult objects to simple dictionaries
                    cleaned_candidates.append(
                        {
                            "title": getattr(candidate, "title", "Unknown"),
                            "artist": getattr(candidate, "artist", "Unknown"),
                            "filename": getattr(candidate, "filename", "Unknown"),
                        }
                    )
                else:
                    # Keep simple data as-is
                    cleaned_candidates.append(candidate)

            source_info["original_modal_data"] = {
                "download_index": track_info.get("download_index"),
                "table_index": track_info.get("table_index"),
                "candidates": cleaned_candidates,
            }

            # Add to wishlist via database
            add = (self.database.add_to_wishlist_detailed if detailed
                   else self.database.add_to_wishlist)
            return add(
                spotify_track_data=track_data,
                failure_reason=failure_reason,
                source_type=source_type,
                source_info=source_info,
                profile_id=profile_id,
                quality_profile_id=quality_profile_id,
            )

        except Exception as e:
            logger.error(f"Error adding failed track to wishlist: {e}")
            return _not_added("error", str(e))

    def add_track_to_wishlist(
        self,
        track_data: Dict[str, Any] = None,
        spotify_track_data: Dict[str, Any] = None,
        failure_reason: str = "",
        source_type: str = "manual",
        source_context: Dict[str, Any] = None,
        profile_id: int = 1,
        user_initiated: bool = False,
        quality_profile_id: Optional[int] = None,
        quality_profile_explicit: bool = False,
    ) -> bool:
        """
        Directly add a track to the wishlist.

        Args:
            track_data: Full track data dictionary
            failure_reason: Reason for the failure
            source_type: Source type ('playlist', 'album', 'manual')
            source_context: Additional context information
            profile_id: Profile to add to
            user_initiated: True for an explicit user add — bypasses + clears the
                ignore-list while keeping the real source_type (#874/#897).
        """
        if track_data is None:
            track_data = spotify_track_data

        if not track_data:
            logger.error("No track data provided for wishlist add")
            return False

        return self.add_track_to_wishlist_detailed(
            track_data=track_data,
            failure_reason=failure_reason,
            source_type=source_type,
            source_context=source_context,
            profile_id=profile_id,
            user_initiated=user_initiated,
            quality_profile_id=quality_profile_id,
            quality_profile_explicit=quality_profile_explicit,
        )["created"]

    def add_track_to_wishlist_detailed(
        self,
        track_data: Dict[str, Any] = None,
        spotify_track_data: Dict[str, Any] = None,
        failure_reason: str = "",
        source_type: str = "manual",
        source_context: Dict[str, Any] = None,
        profile_id: int = 1,
        user_initiated: bool = False,
        quality_profile_id: Optional[int] = None,
        quality_profile_explicit: bool = False,
    ) -> Dict[str, Any]:
        """Like :meth:`add_track_to_wishlist` but reports the full outcome.

        Callers that re-run over tracks which may already be queued (Artist
        Enhance) must be able to tell "already there, refreshed" apart from a
        real failure, instead of counting every repeat as an error (R2-03).
        """
        if track_data is None:
            track_data = spotify_track_data

        if not track_data:
            logger.error("No track data provided for wishlist add")
            return self.database._wishlist_outcome("rejected", reason="no track data")

        outcome = self.database.add_to_wishlist_detailed(
            track_data=track_data,
            failure_reason=failure_reason,
            source_type=source_type,
            source_info=source_context or {},
            profile_id=profile_id,
            user_initiated=user_initiated,
            quality_profile_id=quality_profile_id,
            quality_profile_explicit=quality_profile_explicit,
        )
        return outcome

    def add_spotify_track_to_wishlist(
        self,
        spotify_track_data: Dict[str, Any] = None,
        track_data: Dict[str, Any] = None,
        failure_reason: str = "",
        source_type: str = "manual",
        source_context: Dict[str, Any] = None,
        profile_id: int = 1,
        quality_profile_id: Optional[int] = None,
        detailed: bool = False,
        user_initiated: bool = False,
    ):
        """Backward-compatible wrapper for `add_track_to_wishlist`.

        ``detailed=True`` returns the full outcome dict instead of the legacy
        bool, so a caller can tell a refreshed duplicate from a failure (R2-03).
        """
        if track_data is None:
            track_data = spotify_track_data

        outcome = self.add_track_to_wishlist_detailed(
            track_data=track_data,
            failure_reason=failure_reason,
            source_type=source_type,
            source_context=source_context,
            profile_id=profile_id,
            quality_profile_id=quality_profile_id,
            user_initiated=user_initiated,
        )
        return outcome if detailed else outcome["created"]

    @staticmethod
    def format_track_for_download(wishlist_track: Dict[str, Any]) -> Dict[str, Any]:
        """One wishlist row in the shape the download pipeline's track_info uses."""
        track_data = wishlist_track.get("track_data") or wishlist_track.get("spotify_data") or {}
        if isinstance(track_data, str):
            try:
                import json

                track_data = json.loads(track_data)
            except Exception:
                track_data = {}
        if not isinstance(track_data, dict):
            track_data = {}

        track_id = wishlist_track.get("spotify_track_id") or wishlist_track.get("id") or track_data.get("id")
        track_name = track_data.get("name", "Unknown Track")
        artists = track_data.get("artists", [])
        album = track_data.get("album") if isinstance(track_data.get("album"), dict) else {}
        if isinstance(artists, list) and artists:
            first_artist = artists[0]
            if isinstance(first_artist, dict):
                artist_name = first_artist.get("name", "Unknown Artist")
            else:
                artist_name = str(first_artist)
        else:
            artist_name = "Unknown Artist"
        album_name = album.get("name", "") if isinstance(album, dict) else str(album) if album else ""

        # The row's metadata source, flattened onto the flat track (#1508).
        # Rows carry it under "provider", "source", or "_source" depending on
        # which path created them (playlist extras vs discography/wishlist
        # dicts). One precedence for both flat keys — provider, then source,
        # then _source — so every consumer of the formatted track sees the
        # same source value and they can never disagree about it. Without the
        # flat "_source", get_import_source() (which reads only the flat
        # source/_source keys) resolved a Deezer-sourced wishlist row to ''
        # and the Deezer contributors upgrade in extract_source_metadata()
        # never ran.
        row_source = (
            track_data.get("provider")
            or track_data.get("source")
            or track_data.get("_source")
            if isinstance(track_data, dict)
            else None
        )

        formatted_track = {
            "wishlist_id": wishlist_track["id"],
            "track_id": track_id,
            "track_data": track_data,
            "track_name": track_name,
            "artist_name": artist_name,
            "album_name": album_name,
            "provider": row_source,
            "_source": row_source,
            "spotify_track_id": wishlist_track["spotify_track_id"],
            "spotify_data": track_data,
            "failure_reason": wishlist_track["failure_reason"],
            "retry_count": wishlist_track["retry_count"],
            "date_added": wishlist_track["date_added"],
            "last_attempted": wishlist_track["last_attempted"],
            "source_type": wishlist_track["source_type"],
            "source_info": wishlist_track["source_info"],
            # the album's MusicBrainz release group, matched in the background:
            # lets Lidarr fetch the album by id instead of by name
            "musicbrainz_release_group_id": wishlist_track.get("musicbrainz_release_group_id"),
            # Per-item quality-profile pointer, resolved once at
            # wishlist-insert time (see core/quality/migrate_to_profiles.py).
            # The download/import pipeline resolves the profile's actual
            # settings LIVE via core/quality/selection.py::load_profile_by_id
            # when it needs them — this is only ever the pointer.
            "quality_profile_id": wishlist_track.get("quality_profile_id"),
            # only a picked profile may pin the imported track (review 5 W2-WD-1)
            "quality_profile_explicit": wishlist_track.get("quality_profile_explicit") is True,
            "id": track_id,
            "name": track_name,
            "artists": artists,
            "album": album or {},
            "duration_ms": track_data.get("duration_ms", 0) if isinstance(track_data, dict) else 0,
            "preview_url": track_data.get("preview_url") if isinstance(track_data, dict) else None,
            "external_urls": track_data.get("external_urls", {}) if isinstance(track_data, dict) else {},
            "popularity": track_data.get("popularity", 0) if isinstance(track_data, dict) else 0,
            # "Track 01" bug: 0 = "unknown position", NOT a fabricated 1.
            # A fake 1 looks authoritative and blocks the import
            # pipeline's track-number recovery; 0 lets it recover the
            # real position (file tag / source lookup) before the floor.
            "track_number": track_data.get("track_number", 0) if isinstance(track_data, dict) else 0,
            "disc_number": track_data.get("disc_number", 1) if isinstance(track_data, dict) else 1,
        }
        return formatted_track

    @staticmethod
    def apply_search_override(track: Dict[str, Any], name: Any = None, artist: Any = None) -> Dict[str, Any]:
        """the formatted track with the title/artist someone typed into the
        interactive search instead of what the row says (a playlist that
        tagged a song as "Various Artists"). blank or unchanged leaves it be.

        the source ids go: they point at the song the row was wrong about,
        and the import would pull its metadata back over what was typed.
        wishlist_id stays, so a finished download still clears the row.
        a new title drops the length (a different song), a new artist drops
        the album and its track number (that artist's album, or a comp).
        """
        name = str(name or "").strip()
        artist = str(artist or "").strip()
        new_name = bool(name) and name != (track.get("name") or "")
        # the window shows every credited artist joined ("A, B"): that is the
        # row's own artist, not a retype (#2751)
        from core.library2.entity_search import same_artist
        new_artist = bool(artist) and not same_artist(
            artist, track.get("artist_name"), _artist_names(track.get("artists")))
        if not new_name and not new_artist:
            return track
        out = dict(track)
        if new_name:
            out["name"] = out["track_name"] = name
            out["duration_ms"] = 0
        if new_artist:
            out["artists"] = [{"name": artist}]
            out["artist_name"] = artist
            out["album"] = {}
            out["album_name"] = ""
            out["track_number"] = 0
        for key in ("id", "track_id", "spotify_track_id"):
            out[key] = ""
        out["provider"] = out["_source"] = None
        data = {
            "name": out["name"],
            "artists": out["artists"],
            "album": out["album"],
            "duration_ms": out["duration_ms"],
        }
        out["track_data"] = out["spotify_data"] = data
        return out

    def get_wishlist_tracks_including_held(self, profile_id: int = 1) -> List[Dict[str, Any]]:
        """every row, held request rows (#2199) too: for the sweeps that clear
        tracks the library already has, never for a download feed."""
        return self.get_wishlist_tracks_for_download(profile_id=profile_id, include_held=True)

    def get_wishlist_tracks_for_download(
        self,
        limit: Optional[int] = None,
        profile_id: int = 1,
        approved_only: bool = False,
        include_held: bool = False,
        fill_durations: bool = True,
        slim: bool = False,
    ) -> List[Dict[str, Any]]:
        """
        Get wishlist tracks formatted for the download modal.
        ``fill_durations=False`` skips the catalogue length lookup, for a
        caller that only counts (the stats, #2603). ``slim`` drops the market
        lists nothing reads, for the page (#2705).
        Returns tracks in a format similar to playlist tracks for compatibility.
        ``approved_only``: just the rows an admin approved (a profile without
        download rights, see core/requests/music.py). an approved request
        held for a release pick (#2199) is never in it unless
        ``include_held`` (the owned-track sweeps, which only remove).
        """
        try:
            if approved_only:
                wishlist_tracks = self.database.get_wishlist_tracks(limit=limit, profile_id=profile_id,
                                                                    approved_only=True)
            elif slim:
                wishlist_tracks = self.database.get_wishlist_tracks(limit=limit, profile_id=profile_id, slim=True)
            else:
                wishlist_tracks = self.database.get_wishlist_tracks(limit=limit, profile_id=profile_id)
            formatted_tracks = []

            for wishlist_track in wishlist_tracks:
                # an approved request held for a release pick (#2199) is the
                # admin's to choose: no download path takes it, whatever the
                # owner's rights are now
                if not include_held and wishlist_track.get("request_status") == AWAITING_SELECTION:
                    continue
                formatted_track = self.format_track_for_download(wishlist_track)
                # H10: the formatted track must know which profile's wishlist
                # row it came from. Without the owner, a cross-profile batch
                # is stamped with the runtime's profile and the master worker
                # downloads the track into the wrong library (#1199).
                formatted_track.setdefault("profile_id", profile_id)
                formatted_tracks.append(formatted_track)

            if fill_durations:
                try:
                    from core.library2.wishlist_mirror import fill_catalogue_durations
                    fill_catalogue_durations(self.database, formatted_tracks)
                except Exception as e:  # noqa: BLE001 - a length is a check, not the queue
                    logger.warning("Wishlist: catalogue lengths not filled in: %s", e)
            return formatted_tracks

        except Exception as e:
            logger.error(f"Error getting wishlist tracks for download: {e}")
            return []

    def get_wishlist_tracks_for_count(self, profile_id: int = 1) -> List[Dict[str, Any]]:
        """the rows the stats count: the download feed's, without the
        catalogue lengths, which no count reads (#2603)"""
        return self.get_wishlist_tracks_for_download(profile_id=profile_id, fill_durations=False)

    # what the stats count, read by sqlite out of the json in C (#2706): the
    # full read parsed every row's json in python (~15s of cpu on a 20k
    # wishlist) to look at four values. a row that isn't a plain object, or
    # nests its data, goes through the python classifier as before.
    _COUNT_SQL = """
        SELECT id, spotify_track_id, request_status,
               CASE WHEN ok THEN json_type(d) END AS kind,
               CASE WHEN ok AND json_type(d) = 'object'
                    THEN json_extract(d, '$.album.album_type', '$.album.total_tracks', '$.track_data',
                                      '$.spotify_data', '$.metadata', '$.track') || '' END AS fields,
               info_ok
        FROM (SELECT id, spotify_track_id, {request_col}, spotify_data AS d,
                     json_valid(spotify_data) AS ok,
                     (source_info IS NULL OR source_info = '' OR json_valid(source_info)) AS info_ok
              FROM wishlist_tracks WHERE profile_id = ?)
    """

    def count_wishlist_by_category(self, profile_id: int = 1) -> Optional[Dict[str, int]]:
        """{singles, albums, total}: the stats' counts, the same numbers
        count_wishlist_tracks_by_category gives for the download feed's rows,
        without reading the rows into python. None when sqlite can't (no
        json functions): the caller counts the old way."""
        import json

        from core.wishlist.classification import classify_album_fields, classify_wishlist_track
        from database.packed_rows import packed_rows

        database = self.database
        try:
            with database._get_connection() as conn:
                # added on first use (#2199): an older db has no such column
                columns = getattr(database, "_wishlist_columns", None)
                has_status = "request_status" in (columns(conn.cursor()) if callable(columns) else {
                    c[1] for c in conn.execute("PRAGMA table_info(wishlist_tracks)").fetchall()})
                sql = self._COUNT_SQL.format(
                    request_col="request_status" if has_status else "NULL AS request_status")
                rows = []
                odd_ids = []
                # in one step: row by row next to busy threads this took minutes (#2649)
                for row_id, track_id, request_status, kind, fields, info_ok in packed_rows(conn, sql, (profile_id,)):
                    # [album_type, total_tracks, then the keys a row nests its data under]
                    values = json.loads(fields) if fields else None
                    plain = kind == "object" and values is not None and not any(values[2:])
                    rows.append((row_id, track_id, request_status, kind, info_ok,
                                 values[:2] if plain else None))
                    if kind is not None and not plain:
                        odd_ids.append(row_id)
                odd_rows: Dict[int, Any] = {}
                for start in range(0, len(odd_ids), 500):
                    chunk = odd_ids[start:start + 500]
                    for oid, data in conn.execute(
                            f"SELECT id, spotify_data FROM wishlist_tracks WHERE id IN ({','.join('?' * len(chunk))})",
                            chunk).fetchall():
                        odd_rows[oid] = data
        except Exception as exc:  # noqa: BLE001 - count the old way
            logger.warning("Wishlist: lean count unavailable (%s), reading the rows", exc)
            return None

        singles = albums = 0
        seen: set = set()
        for row_id, track_id, request_status, kind, info_ok, album_fields in rows:
            if kind is None or not info_ok:
                continue  # unreadable json: the full read skips it too
            if request_status == AWAITING_SELECTION:
                continue  # held for a release pick (#2199)
            key = track_id or row_id
            if key in seen:
                continue
            seen.add(key)
            if album_fields is not None:
                category = classify_album_fields(*album_fields)
            else:
                try:
                    data = json.loads(odd_rows.get(row_id) or "null")
                except ValueError:
                    continue
                category = classify_wishlist_track(self.format_track_for_download({
                    "id": row_id, "spotify_track_id": track_id, "spotify_data": data,
                    "failure_reason": None, "retry_count": 0, "date_added": None,
                    "last_attempted": None, "source_type": None, "source_info": {},
                }))
            if category == "singles":
                singles += 1
            else:
                albums += 1
        return {"singles": singles, "albums": albums, "total": singles + albums}

    def mark_track_download_result(
        self,
        spotify_track_id: str,
        success: bool,
        error_message: str = None,
        profile_id: int = 1,
        *,
        profile_ids=None,
        audit=None,
    ) -> bool:
        """
        Mark the result of a download attempt for a wishlist track.

        Args:
            spotify_track_id: Spotify track ID
            success: Whether the download was successful
            error_message: Error message if failed
            profile_id: Profile to scope the operation to
            profile_ids: On success, the exact profiles whose library now holds
                the file — those rows and no others are removed. None keeps the
                historical all-profiles sweep for callers that cannot tell.
            audit: Optional ``{reason, final_path, batch_id, source}`` recorded
                alongside the removal so "why did this track vanish?" is a query
                rather than a log-correlation exercise (#1289).
        """
        return self.database.update_wishlist_retry(
            spotify_track_id, success, error_message, profile_id=profile_id,
            profile_ids=profile_ids, audit=audit)

    def remove_track_from_wishlist(self, spotify_track_id: str, profile_id: int = 1) -> bool:
        """Remove a track from the wishlist (typically after successful download)"""
        return self.database.remove_from_wishlist(spotify_track_id, profile_id=profile_id)

    def get_wishlist_count(self, profile_id: int = 1, approved_only: bool = False) -> int:
        """Get the total number of tracks in the wishlist"""
        if approved_only:
            return self.database.get_wishlist_count(profile_id=profile_id, approved_only=True)
        return self.database.get_wishlist_count(profile_id=profile_id)

    def clear_wishlist(self, profile_id: int = 1) -> bool:
        """Clear all tracks from the wishlist"""
        return self.database.clear_wishlist(profile_id=profile_id)

    def check_track_in_wishlist(self, spotify_track_id: str) -> bool:
        """Check if a track exists in the wishlist by track ID."""
        try:
            wishlist_tracks = self.get_wishlist_tracks_for_download()
            for track in wishlist_tracks:
                if (
                    track.get("track_id") == spotify_track_id
                    or track.get("spotify_track_id") == spotify_track_id
                    or track.get("id") == spotify_track_id
                ):
                    return True
            return False
        except Exception as e:
            logger.error(f"Error checking track in wishlist: {e}")
            return False

    def find_matching_wishlist_track(self, track_name: str, artist_name: str) -> Optional[Dict[str, Any]]:
        """
        Find a matching track in the wishlist using fuzzy matching on name and artist.
        Returns the first matching wishlist track or None if no match found.
        """
        try:
            wishlist_tracks = self.get_wishlist_tracks_for_download()

            # Normalize input for comparison
            normalized_track_name = track_name.lower().strip()
            normalized_artist_name = artist_name.lower().strip()

            for wl_track in wishlist_tracks:
                wl_name = (wl_track.get("track_name") or wl_track.get("name") or "").lower().strip()
                wl_artists = wl_track.get("artists", [])

                wl_artist_name = ""
                if wl_artists:
                    if isinstance(wl_artists[0], dict):
                        wl_artist_name = wl_artists[0].get("name", "").lower().strip()
                    else:
                        wl_artist_name = str(wl_artists[0]).lower().strip()

                # Simple exact matching (could be enhanced with fuzzy matching algorithms)
                if wl_name == normalized_track_name and wl_artist_name == normalized_artist_name:
                    return wl_track

            return None

        except Exception as e:
            logger.error(f"Error finding matching wishlist track: {e}")
            return None

    def get_wishlist_summary(self, profile_id: int = 1) -> Dict[str, Any]:
        """Get a summary of the wishlist for dashboard display"""
        try:
            total_tracks = self.get_wishlist_count(profile_id=profile_id)

            if total_tracks == 0:
                return {
                    "total_tracks": 0,
                    "by_source_type": {},
                    "recent_failures": [],
                }

            # Get detailed breakdown
            wishlist_tracks = self.database.get_wishlist_tracks(profile_id=profile_id)

            # Group by source type
            by_source_type = {}
            recent_failures = []

            for track in wishlist_tracks:
                source_type = track["source_type"]
                by_source_type[source_type] = by_source_type.get(source_type, 0) + 1

                # Keep track of recent failures (last 5)
                if len(recent_failures) < 5:
                    spotify_data = track.get("track_data") or track["spotify_data"] or {}
                    if isinstance(spotify_data, str):
                        try:
                            import json

                            spotify_data = json.loads(spotify_data)
                        except Exception:
                            spotify_data = {}
                    if not isinstance(spotify_data, dict):
                        spotify_data = {}
                    recent_failures.append(
                        {
                            "name": spotify_data.get("name", "Unknown Track"),
                            "artist": (
                                spotify_data.get("artists", [{}])[0].get("name", "Unknown Artist")
                                if isinstance(spotify_data.get("artists", [{}])[0], dict)
                                else spotify_data.get("artists", ["Unknown Artist"])[0]
                            )
                            if spotify_data.get("artists")
                            else "Unknown Artist",
                            "failure_reason": track["failure_reason"],
                            "retry_count": track["retry_count"],
                            "date_added": track["date_added"],
                        }
                    )

            return {
                "total_tracks": total_tracks,
                "by_source_type": by_source_type,
                "recent_failures": recent_failures,
            }

        except Exception as e:
            logger.error(f"Error getting wishlist summary: {e}")
            return {"total_tracks": 0, "by_source_type": {}, "recent_failures": []}


_wishlist_service = None


def get_wishlist_service() -> WishlistService:
    """Get the global wishlist service instance"""
    global _wishlist_service
    if _wishlist_service is None:
        _wishlist_service = WishlistService()
    return _wishlist_service


__all__ = ["WishlistService", "get_wishlist_service"]


def wishlist_rows_for_sweep(wishlist_service, profile_id: int) -> List[Dict[str, Any]]:
    """a profile's rows for a sweep that removes what the library already
    has: held request rows (#2199) included, so a picked release that landed
    still clears its row. a service without the method (a test double) gives
    its download rows."""
    fn = getattr(wishlist_service, "get_wishlist_tracks_including_held", None)
    if callable(fn):
        rows = fn(profile_id=profile_id)
        # a mock answers every name with another mock: only a list is rows
        if isinstance(rows, list):
            return rows
    return wishlist_service.get_wishlist_tracks_for_download(profile_id=profile_id)
