from typing import Optional, Dict, Any
import json
import re
import threading
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from utils.logging_config import get_logger
from core.various_artists_ids import VARIOUS_ARTISTS_IDS
from core.musicbrainz_client import MusicBrainzClient
from core.worker_utils import catalog_overlap_score, pick_artist_by_catalog
from database.music_database import MusicDatabase
from core.text.fold import fold_title
from core.text.title_match import (base_title_before_dash, is_trailing_version_qualifier,
                                   recording_version_markers)

logger = get_logger("musicbrainz_service")

# "argument not given", for update_album_mbid's optional release group
# (None is a real value there: "matched, but no group known").
_UNSET = object()

# The cached form of "MusicBrainz answered, and the answer is no aliases".
# ``resolved`` is what separates it from the row the old failure path wrote,
# which had the same empty alias list but no answer behind it — see
# ``lookup_artist_aliases``. Rows predating this marker and carrying no MBID
# are ambiguous, so they get one retry rather than standing forever.
_NO_ALIASES = {'aliases': [], 'resolved': True}

# #1509 — recording-match duration gate. A legit recording-vs-file length
# difference (encoder padding, silence trims, remaster drift) is a few
# seconds; a same-titled recording by a different band — the reported class —
# is typically tens of seconds off (61s in the report). The gate only fires
# on a numeric MB `length`; a candidate with no length is not punished for
# missing data.
RECORDING_DURATION_TOLERANCE_MS = 30_000

# #1705 — a featuring credit in a title ("Rather Be (feat. Jess Glynne)")
# is part of the CREDIT, not of the MusicBrainz title: MB files that
# recording as plain "Rather Be" with Jess Glynne in the artist credit.
# The strict phrase searches below (`recording:"<title>"`,
# `release:"<title>"`) therefore return ZERO results for every
# feat.-titled track (verified live for the reported case: the feat.
# query counts 0, the stripped query finds the recording), and the raw
# title-similarity gates bury the same candidate when a looser search
# does surface it ("rather be (feat. jess glynne)" vs "rather be"
# scores 0.47 against a 0.6 floor). These helpers take the featuring
# segment back out for SEARCH AND SCORING ONLY — the stored title is
# never rewritten. Modelled on `core/downloads/candidates.py`'s
# `_strip_featuring`, plus `ft.`: only feat./ft./featuring segments go,
# every other qualifier ("(Live)", "(Remix)") stays, because those name
# a different performance and the version-marker gate must still see
# them.
_FEAT_BRACKET_RE = re.compile(
    r'\s*[\(\[]\s*(?:feat\.?|ft\.?|featuring)\b'
    r'(?:[^\[\]\(\)]|\([^)]*\)|\[[^\]]*\])*[\)\]]',
    re.IGNORECASE,
)
# Trailing credit: "Song feat. Z". The lazy tail stops at a bracket so
# a following "(Live)" survives — with its separating space intact.
# a name has to follow the keyword, so a title that just ends in the
# word ("Tribute to Little Feat") is left alone.
_FEAT_TRAILING_RE = re.compile(
    r'\s+(?:feat|ft|featuring)\b(?=\.?\s+[^\s\(\[]).*?(?=\s*(?:[\(\[]|$))',
    re.IGNORECASE,
)
_FEAT_SEGMENT_HEAD_RE = re.compile(
    r'^[\s\(\[]*(?:featuring|feat|ft)\.?\s*', re.IGNORECASE)
_DASH_SEPARATOR_RE = re.compile(r'\s[-–—]\s')


def _trailing_feat_segment(title: str):
    """The trailing featuring segment of ``title``, or None.

    Returns (segment, keep): ``segment`` is the credit text to remove
    (" feat. X"), ``keep`` is a dash tail that FOLLOWED the credit and
    must survive it ("Song feat. X - Remix", "Song feat. X - Pt. 2").
    The segment is ALWAYS cut at the first dash separator: what
    follows a dash is title text (a version, a distinct-track marker,
    a subtitle), never part of a featured artist's name — and the
    dangerous direction is deleting title text, not keeping it. An
    earlier version kept the tail only when it parsed as a version
    qualifier, which swallowed distinct-track tails whole
    ("Song feat. X - Pt. 2" stripped to "Song" and matched the plain
    recording at 100) precisely because `is_trailing_version_qualifier`
    vetoes distinct-track tokens by design.
    """
    match = _FEAT_TRAILING_RE.search(title or '')
    if not match:
        return None
    segment = match.group(0)
    dash = _DASH_SEPARATOR_RE.search(segment)
    if dash:
        return segment[:dash.start()], segment[dash.start():]
    return segment, ''


def strip_featuring_credit(title: str) -> str:
    """``title`` without its featuring-credit segment(s).

    ``"Rather Be (feat. Jess Glynne)"`` → ``"Rather Be"``;
    ``"Song (feat. X) (Live)"`` → ``"Song (Live)"`` and
    ``"Song feat. X - Remix"`` → ``"Song - Remix"`` (the version
    qualifier is kept in both forms — it is not part of the credit,
    and the stripped search's version-marker set must still see it).
    Returns the input unchanged when there is no featuring segment,
    and also when stripping would leave nothing (a title that is
    somehow only a credit has nothing searchable to fall back to).
    """
    if not title:
        return title
    cleaned = _FEAT_BRACKET_RE.sub('', title)
    trailing = _trailing_feat_segment(cleaned)
    if trailing is not None:
        _segment, keep = trailing
        match = _FEAT_TRAILING_RE.search(cleaned)
        cleaned = cleaned[:match.start()] + keep + cleaned[match.end():]
    if cleaned == title:
        return title
    # Only a title a featuring segment was actually cut from gets the
    # tidy-up below — a plain title is returned byte for byte.
    cleaned = re.sub(r'\s+', ' ', cleaned).strip()
    # Leftover empty brackets from a fully-nested credit ("[[feat. X]]").
    cleaned = re.sub(r'\(\s*\)|\[\s*\]', '', cleaned)
    # A doubled separator where the credit hung between two dash tails
    # ("Song - feat. X - Remix" is cut to "Song - - Remix").
    cleaned = re.sub(r'[-–—](?:\s+[-–—])+\s', '- ', cleaned)
    # Canonicalise an em/en-dash separator in front of a version tail
    # to the hyphen form: `recording_version_markers`' dash-tail rule
    # recognises only [-–], so "Song — Remix" would otherwise carry
    # its version invisibly past the marker gate and the bare studio
    # recording could match it. (A plain em-dash title has the same
    # blindness without this change; the normalisation only rides
    # along on titles a featuring cut already changed.)
    dash = _DASH_SEPARATOR_RE.search(cleaned)
    if (dash and dash.group(0).strip() != '-'
            and is_trailing_version_qualifier(cleaned[dash.end():])):
        cleaned = cleaned[:dash.start()] + ' - ' + cleaned[dash.end():]
    cleaned = re.sub(r'\s+', ' ', cleaned).strip().rstrip('-–—').strip()
    return cleaned if cleaned else title


def featured_credit_names(title: str) -> list:
    """The artist names a title's featuring credit names, in order.

    ``"Rather Be (feat. Jess Glynne)"`` → ``["Jess Glynne"]``. Used as
    EVIDENCE, not decoration: when the featuring-stripped search is
    scored, a candidate whose artist credit actually names the
    featured artist is the recording the file's title describes, ahead
    of a same-title candidate credited to the main artist alone.

    The WHOLE credit text always comes first ("Earth, Wind & Fire" is
    one artist, not three), followed — only when the credit is a
    comma-separated list — by its individual names ("X, Y & Z" also
    yields "X", "Y", "Z"), so multi-artist credits still match a
    candidate that credits just one of them. A bare "and"/"&" never
    splits on its own: too many single artists carry one in their name
    ("Hall and Oates") and a shattered fragment both loses the true
    comparison and can collide with an unrelated short name.
    """
    if not title:
        return []
    segments = [m.group(0) for m in _FEAT_BRACKET_RE.finditer(title)]
    trailing = _trailing_feat_segment(title)
    if trailing is not None:
        segments.append(trailing[0])
    names = []
    for segment in segments:
        inner = _FEAT_SEGMENT_HEAD_RE.sub('', segment).strip(')] ').strip()
        # A bracketed fragment nested inside the credit ("(feat. X
        # (Live))", "(feat. X (of Y))") is annotation, not name text —
        # leaving it in pollutes the comparison below the pool's
        # similarity threshold and the evidence is lost anyway.
        inner = re.split(r'\s[\(\[]', inner)[0].strip(')] ').strip()
        if not inner:
            continue
        if inner not in names:
            names.append(inner)
        if ',' in inner:
            from core.matching.artist_credit import split_names
            for sub in split_names(inner):
                sub = sub.strip(')] ').strip()
                if sub and sub not in names:
                    names.append(sub)
    return names


def _feat_miss_metadata(title: str) -> Optional[Dict[str, Any]]:
    """what a negative cache row stores for ``title``.

    a feat.-titled miss gets a marker saying the stripped retry already
    ran (#1705). plain titles store nothing, same as before.
    """
    if strip_featuring_credit(title) != title:
        return {'feat_retry': 1}
    return None


def _is_pre_feat_fix_miss(cached: Dict[str, Any], title: str) -> bool:
    """true for a negative row on a feat. title with no #1705 marker.

    those were written before the stripped retry existed, so they only
    prove the feat. phrase search missed. without this every track hit
    by #1705 stays unmatched until the 30 day negative ttl runs out.
    """
    if cached.get('musicbrainz_id'):
        return False
    if strip_featuring_credit(title) == title:
        return False
    metadata = cached.get('metadata')
    return not (isinstance(metadata, dict) and metadata.get('feat_retry'))


def _release_miss_metadata(title: str, artist_name: Optional[str],
                           track_titles: Any = None) -> Optional[Dict[str, Any]]:
    """what a negative RELEASE row stores: the feat. marker, one saying the
    title-alone search already ran (#2071), and one saying it had the album's
    track list to check candidates against."""
    metadata = dict(_feat_miss_metadata(title) or {})
    if artist_name:
        metadata['title_alone'] = 1
        if _enough_tracks_to_check(track_titles):
            metadata['track_list'] = 1
    return metadata or None


def _enough_tracks_to_check(track_titles: Any) -> bool:
    """two different track titles is the least a track list can prove with:
    one song named like its single proves nothing."""
    return len({str(title or '').strip().casefold() for title in track_titles or []} - {''}) >= 2


def _is_pre_title_alone_miss(cached: Dict[str, Any], artist_name: Optional[str],
                             track_titles: Any = None) -> bool:
    """true for a release miss that found nothing at all under an artist and
    was written before the title-alone search existed (#2071), or before that
    search could check a candidate's track list. it only proves the
    artist-scoped search was empty, so it is asked once more instead of
    waiting out the 30 day negative ttl."""
    if cached.get('musicbrainz_id') or not artist_name:
        return False
    if int(cached.get('confidence') or 0) > 0:
        return False
    metadata = cached.get('metadata')
    if not (isinstance(metadata, dict) and metadata.get('title_alone')):
        return True
    return _enough_tracks_to_check(track_titles) and not metadata.get('track_list')


class MusicBrainzService:
    """Service layer for MusicBrainz integration with caching and matching logic"""
    
    def __init__(self, database: MusicDatabase, app_name: str = "SoulSync", app_version: str = "1.0", contact_email: str = ""):
        self.db = database
        self.mb_client = MusicBrainzClient(app_name, app_version, contact_email)
        self.retry_days = 30  # Retry 'not_found' items after 30 days
    
    def _calculate_similarity(self, str1: str, str2: str) -> float:
        """Calculate string similarity score (0.0 to 1.0)"""
        if not str1 or not str2:
            return 0.0
        
        # Normalize for comparison
        s1 = str1.lower().strip()
        s2 = str2.lower().strip()
        
        if s1 == s2:
            return 1.0
        
        return SequenceMatcher(None, s1, s2).ratio()
    
    def _check_cache(self, entity_type: str, entity_name: str, artist_name: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Check if we have a cached MusicBrainz result"""
        conn = None
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()
            
            # Fix: Match exact artist_name (not OR artist_name IS NULL)
            # This prevents getting wrong cached results
            if artist_name is not None:
                cursor.execute("""
                    SELECT musicbrainz_id, metadata_json, match_confidence, last_updated
                    FROM musicbrainz_cache
                    WHERE entity_type = ? AND entity_name = ? AND artist_name = ?
                    ORDER BY last_updated DESC
                    LIMIT 1
                """, (entity_type, entity_name, artist_name))
            else:
                cursor.execute("""
                    SELECT musicbrainz_id, metadata_json, match_confidence, last_updated
                    FROM musicbrainz_cache
                    WHERE entity_type = ? AND entity_name = ? AND artist_name IS NULL
                    ORDER BY last_updated DESC
                    LIMIT 1
                """, (entity_type, entity_name))
            
            row = cursor.fetchone()
            
            if row:
                # Shorter TTL for null results (failed lookups) so they get retried sooner
                last_updated = datetime.fromisoformat(row[3]) if row[3] else None
                ttl_days = 30 if row[0] is None else 90  # row[0] is musicbrainz_id
                if last_updated and (datetime.now() - last_updated).days > ttl_days:
                    logger.debug(f"Cache entry for {entity_type} '{entity_name}' is stale (> {ttl_days} days)")
                    return None
                
                # Parse JSON with error handling
                try:
                    metadata = json.loads(row[1]) if row[1] else None
                except json.JSONDecodeError:
                    logger.warning(f"Invalid JSON in cache for {entity_type} '{entity_name}', ignoring")
                    metadata = None
                
                return {
                    'musicbrainz_id': row[0],
                    'metadata': metadata,
                    'confidence': row[2]
                }
            
            return None
            
        except Exception as e:
            logger.error(f"Error checking cache: {e}")
            return None
        finally:
            if conn:
                conn.close()
    
    @staticmethod
    def _cached_aliases(cached: Optional[Dict[str, Any]], *,
                        for_mbid: Optional[str] = None) -> Optional[list]:
        """What a cache row settles about an artist's aliases, or None.

        An EMPTY list is an answer only when the row records that MusicBrainz
        actually answered (the ``resolved`` marker). A stored MBID used to count
        as that proof, and it is not: ``fetch_artist_aliases`` returned ``[]``
        for a timeout exactly as readily as for a genuine absence, so a single
        rate-limited fetch wrote "this artist has no aliases" against a perfectly
        good identity and held it for the row's whole 90-day TTL. That is what
        left a correct download unverifiable on every later scan.

        ``for_mbid`` restricts the answer to a row resolved against that
        identity — a name-keyed row for some other entity says nothing about it.
        """
        if not cached:
            return None
        metadata = cached.get('metadata')
        metadata = metadata if isinstance(metadata, dict) else {}
        if for_mbid is not None and str(cached.get('musicbrainz_id') or '') != str(for_mbid):
            return None
        raw = metadata.get('aliases')
        cleaned = ([str(x).strip() for x in raw if x]
                   if isinstance(raw, list) else [])
        if cleaned:
            return cleaned
        return [] if metadata.get('resolved') else None

    def _save_to_cache(self, entity_type: str, entity_name: str, artist_name: Optional[str],
                       musicbrainz_id: Optional[str], metadata: Optional[Dict], confidence: int):
        """Save MusicBrainz result to cache"""
        conn = None
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()

            metadata_json = json.dumps(metadata) if metadata else None

            cursor.execute("""
                INSERT OR REPLACE INTO musicbrainz_cache
                (entity_type, entity_name, artist_name, musicbrainz_id, metadata_json, match_confidence, last_updated)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (entity_type, entity_name, artist_name, musicbrainz_id, metadata_json, confidence, datetime.now()))

            conn.commit()

            logger.debug(f"Cached {entity_type} '{entity_name}' (MBID: {musicbrainz_id}, confidence: {confidence})")

        except Exception as e:
            logger.error(f"Error saving to cache: {e}")
            if conn:
                conn.rollback()
        finally:
            if conn:
                conn.close()
    
    def _match_by_owned_album(self, artist_name, scored, owned_titles):
        """A match for an artist whose MusicBrainz name is in another script, or
        a near miss of ours: the names can't tell, an owned album can.

        Returns ``(match, settled)``: the same dict shape as
        :meth:`match_artist`, or None when no candidate clears the evidence bar;
        ``settled`` is False when a catalogue could not be read, so nobody was
        turned down yet.
        """
        from core.library2 import musicbrainz_identity as identity
        from core.matching.script_compat import is_cross_script_mismatch

        titles = identity.proving_titles(owned_titles)
        settled = True
        # Every candidate is scored before any is chosen. Taking the first one
        # that clears the bar would be taking MusicBrainz's result ORDER as the
        # tie-break — and that order is decided by name relevance, which is the
        # one signal this whole branch exists because it cannot use. A title as
        # ordinary as "Home" overlaps several catalogues, so the first hit is
        # not the best hit.
        best = None            # (overlap, result, mb_name)
        contested = False
        for _confidence, result in scored:
            mb_name = result.get('name', '') or ''
            if (result.get('score') or 0) < 90:
                continue
            if not (is_cross_script_mismatch(artist_name, mb_name)
                    or identity.record_answers(artist_name, result) == identity.CLOSE):
                continue
            if not titles:
                break
            theirs = self._candidate_release_titles(result.get('id'))
            settled = settled and bool(theirs)
            overlap = catalog_overlap_score(titles, theirs)
            if overlap < 1:
                continue
            if best is None or overlap > best[0]:
                best, contested = (overlap, result, mb_name), False
            elif overlap == best[0]:
                contested = True
        if best is None:
            return None, settled
        if contested:
            # Two entities the library owns records by, and no readable name to
            # separate them. The id would be written onto the artist row and
            # feed the alias bridge from there, so a coin flip here is a wrong
            # identity that outlives this call.
            logger.info(
                "Match by owned albums for %r refused: candidates tie on the "
                "overlap (%d), and their names cannot tell",
                artist_name, best[0],
            )
            return None, settled
        overlap, result, mb_name = best
        mbid = result.get('id')
        confidence = min(100, 60 + overlap * 20)
        self._save_to_cache('artist', artist_name, None, mbid,
                            {**result, identity.BY_ALBUM: True}, confidence)
        logger.info(
            "Matched artist %r → %r on %d shared album(s) "
            "(MBID: %s)", artist_name, mb_name, overlap, mbid,
        )
        return {'mbid': mbid, 'name': mb_name,
                'confidence': confidence, 'cached': False}, settled

    def _pick_named_artist(self, answers, owned_titles):
        """The candidate that carries the name: as its own, or as another name
        of its. Several, and the owned albums say which; with no album in
        common an own name goes first, and of the others only a clear leader
        counts."""
        from core.library2 import musicbrainz_identity as identity

        named = answers[identity.NAME]
        listed = sorted(answers[identity.LISTED], key=lambda r: -(r.get('score') or 0))
        chosen, overlap = pick_artist_by_catalog(
            named + listed, owned_titles or [],
            lambda r: self._candidate_release_titles(r.get('id')),
        )
        if overlap or named or len(listed) < 2:
            return chosen
        lead = (listed[0].get('score') or 0) - (listed[1].get('score') or 0)
        return listed[0] if lead >= 5 else None

    @staticmethod
    def _cached_match_stands(artist_name, cached, owned_titles) -> bool:
        """Is a cached answer still one? A record that doesn't answer to the
        name was stored before the names were held to it (#2974), and a
        refusal for want of an album is asked again once there is one."""
        from core.library2 import musicbrainz_identity as identity

        record = cached.get('metadata')
        record = record if isinstance(record, dict) else {}
        if not cached.get('musicbrainz_id'):
            return not (record.get(identity.ASK_WITH_ALBUMS)
                        and identity.proving_titles(owned_titles))
        return (not record.get('name') or bool(record.get(identity.BY_ALBUM))
                or identity.may_be(artist_name, record['name'], identity.other_names(record),
                                   identity.performing_names(record)))

    def _candidate_release_titles(self, mbid: str) -> list:
        """Release-group titles for a candidate MBID — the catalog side of
        same-name artist disambiguation."""
        if not mbid:
            return []
        try:
            data = self.mb_client.get_artist(mbid, includes=['release-groups'])
        except Exception:
            return []
        groups = (data or {}).get('release-groups') or []
        return [g.get('title') for g in groups if isinstance(g, dict) and g.get('title')]

    def match_artist(self, artist_name: str, owned_titles: Optional[list] = None) -> Optional[Dict[str, Any]]:
        """
        Match an artist by name to MusicBrainz.

        Only a record that answers to the name counts (``musicbrainz_identity``):
        the closest thing MusicBrainz has is somebody else as often as not.

        ``owned_titles`` — the library artist's owned album titles. When given and
        more than one same-name candidate exists, the one whose release groups
        overlap those owned titles is chosen (disambiguates the ~5 "Rone"s);
        omitted → the highest-confidence candidate. A near miss of the name and
        a name in another script count only with an owned album to prove them.

        Returns:
            Dict with 'mbid', 'name', 'confidence' or None if no good match
        """
        from core.library2 import musicbrainz_identity as identity

        # Check cache first
        cached = self._check_cache('artist', artist_name)
        if cached and self._cached_match_stands(artist_name, cached, owned_titles):
            cached_mbid = cached.get('musicbrainz_id')
            # Don't trust a cached mbid whose catalog has ZERO overlap with the
            # albums this library owns — that's the wrong same-name artist (and a
            # re-match would otherwise be blocked for up to the 90-day cache TTL,
            # #868). Fall through to a fresh, disambiguated resolve in that case.
            stale_wrong_match = bool(
                cached_mbid and owned_titles
                and catalog_overlap_score(owned_titles, self._candidate_release_titles(cached_mbid)) == 0
            )
            if not stale_wrong_match:
                logger.debug(f"Cache hit for artist '{artist_name}'")
                return {
                    'mbid': cached_mbid,
                    'name': artist_name,
                    'confidence': cached['confidence'],
                    'cached': True
                }
            logger.debug(f"Cached MB match for '{artist_name}' has no owned-catalog overlap — re-resolving")
        
        # Search MusicBrainz. `raise_on_error=True` matters here the same way
        # it does in `_search_and_score_artists`: without it a transient
        # failure (timeout / 429 / 503, or MusicBrainz's 200-status "busy"
        # body) comes back as `[]` — the exact value used below for "no such
        # artist" — and gets negative-cached for the same 30 days.
        try:
            results = self.mb_client.search_artist(
                artist_name, limit=5, raise_on_error=True)
            # Issue #586, which was fixed for the alias lookup and not for this:
            # a strict query hits the `artist` field alone and skips the alias
            # and sortname indexes — which is exactly where the romanised
            # spelling of a natively-scripted artist lives. Ask the fuzzy index
            # too when strict comes back empty, or with nobody of that name:
            # "Booker T. & the M.G.'s" brings a singer they once backed, the
            # band itself is spelled "MG's" there.
            if not any(identity.record_answers(artist_name, r) in (identity.NAME, identity.LISTED)
                       for r in results or []):
                known = {r.get('id') for r in results or []}
                results = list(results or []) + [
                    r for r in self.mb_client.search_artist(
                        artist_name, limit=5, strict=False, raise_on_error=True) or []
                    if r.get('id') not in known]

            if not results:
                logger.info(f"No MusicBrainz results for artist '{artist_name}'")
                self._save_to_cache('artist', artist_name, None, None, None, 0)
                return None
            
            # Score every candidate (name similarity 60% + MB's own relevance 40%).
            scored = []
            for result in results:
                mb_name = result.get('name', '')
                mb_score = result.get('score', 0)  # MusicBrainz search score
                similarity = self._calculate_similarity(artist_name, mb_name)
                # Cap at 100 to prevent edge cases where MB score > 100
                confidence = min(100, int((similarity * 60) + (mb_score / 100 * 40)))
                scored.append((confidence, result))
            scored.sort(key=lambda s: s[0], reverse=True)

            # Whose record each one is. The score above orders them and says
            # nothing about that: MusicBrainz calls its best hit 100, so any
            # half alike name cleared the gate ("Lucky White", Barry White).
            answers = {identity.NAME: [], identity.LISTED: [], identity.CLOSE: []}
            for _confidence, result in scored:
                answers.setdefault(
                    identity.record_answers(artist_name, result), []).append(result)

            # Among the ones carrying the name, disambiguate same-name artists by
            # which one's release groups overlap the albums this library owns.
            best_confidence = scored[0][0] if scored else 0
            best_match = self._pick_named_artist(answers, owned_titles)
            if best_match:
                best_confidence = min(100, int(60 + (best_match.get('score') or 0) * 0.4))

            # Only return matches with confidence >= 70%
            if best_match and best_confidence >= 70:
                mbid = best_match.get('id')
                mb_name = best_match.get('name')
                
                # Save to cache
                self._save_to_cache('artist', artist_name, None, mbid, best_match, best_confidence)
                
                logger.info(f"Matched artist '{artist_name}' → '{mb_name}' (MBID: {mbid}, confidence: {best_confidence})")
                
                return {
                    'mbid': mbid,
                    'name': mb_name,
                    'confidence': best_confidence,
                    'cached': False
                }
            # Nothing written in our own script cleared the bar. A name in
            # another script scores 0.0 against ours however certain
            # MusicBrainz is, so the formula above caps such a candidate at 40
            # against a gate of 70 — cross-script artists were structurally
            # unmatchable, and the only way to give one an id was by hand. The
            # name carries no information here, but the CATALOGUE does: album
            # titles survive a script difference far better than names, and an
            # entity holding records this library owns is not somebody else.
            # Deliberately strict — MusicBrainz confident about the name AND at
            # least one owned album in that entity's catalogue. Without owned
            # albums to check against there is no evidence, and it stays
            # unmatched rather than guessing.
            #
            # The same holds for a near miss of the name ("Infraction Music" and
            # Infraction are one, "Brenda Mayer" and Brendan Mayer are two).
            #
            # Runs LAST on purpose. Ahead of the gate it beat a same-script
            # candidate scoring 95 with one scoring 80, on nothing more than a
            # shared album title as common as "Home" — and the id it picked was
            # then written onto the artist row and fed the alias bridge from
            # there on. A fallback cannot do that: it only ever speaks where the
            # name path found nobody.
            proven, settled = self._match_by_owned_album(
                artist_name, scored, owned_titles)
            if proven is not None:
                return proven

            logger.info(f"Low confidence match for artist '{artist_name}' (best: {best_confidence})")
            if settled:
                self._save_to_cache(
                    'artist', artist_name, None, None,
                    None if identity.proving_titles(owned_titles)
                    else {identity.ASK_WITH_ALBUMS: True}, best_confidence)
            return None

        except Exception as e:
            # Includes a transient MusicBrainz failure re-raised by
            # `search_artist(raise_on_error=True)` above — expected under
            # normal outages/rate-limiting, not an application bug, so this
            # stays at warning rather than error-log spam. Deliberately NOT
            # cached: see `match_recording`'s except branch for why.
            logger.warning(f"Error matching artist '{artist_name}': {e}")
            return None
    
    # Version qualifiers that distinguish releases (Deluxe, Remastered, etc.)
    _VERSION_QUALIFIERS = re.compile(
        r'\b(deluxe|expanded|remaster(?:ed)?|anniversary|special|collector|'
        r'limited|bonus|platinum|gold|super\s*deluxe|standard)\b',
        re.IGNORECASE
    )

    def _extract_version_qualifier(self, title: str) -> str:
        """Extract version qualifiers from an album title, normalized and sorted."""
        qualifiers = sorted(set(q.lower() for q in self._VERSION_QUALIFIERS.findall(title)))
        return ' '.join(qualifiers)

    def _score_release_candidates(self, album_name: str, artist_name: Optional[str],
                                  results: list, *, featured_names: Optional[list] = None,
                                  track_count: Optional[int] = None) -> tuple:
        """Score one release search's candidates against ``album_name``.

        Returns (best_match, best_confidence). Factored out of
        `match_release` so the featuring-stripped retry (#1705) scores
        its candidates with the exact same formula and gates — a second
        scoring implementation would drift from this one.

        ``featured_names`` is the recording pool's release analogue:
        among candidates at/over the 70 bar WITH main-artist evidence
        (the artist bonus), one whose credit also names the featured
        artist wins — a same-title compilation appearance should not
        beat the single's own release just on MusicBrainz score when
        the file's title names who is actually on it.
        """
        # Extract version qualifier from search query for preference matching
        query_qualifier = self._extract_version_qualifier(album_name)

        best_match = None
        best_confidence = 0
        best_tie = (0, 0)
        featured_match = None
        featured_confidence = 0

        for result in results:
            mb_title = result.get('title', '')
            mb_score = result.get('score', 0)

            # Calculate title similarity
            title_similarity = self._calculate_similarity(album_name, mb_title)

            # Hard floor, mirroring match_recording's: without it the
            # bonuses (artist +20, version +10, mb_score up to +30) could
            # walk a ~0.4-title-similarity release past the 70 gate — and
            # that MBID feeds MBID-keyed cover art with no downstream
            # validation.
            if title_similarity < 0.6:
                continue

            # If we have artist info, check artist match too
            artist_bonus = 0
            if artist_name and 'artist-credit' in result:
                artist_credits = result['artist-credit']
                for credit in artist_credits:
                    if isinstance(credit, dict) and 'artist' in credit:
                        mb_artist = credit['artist'].get('name', '')
                        artist_similarity = self._calculate_similarity(artist_name, mb_artist)
                        if artist_similarity > 0.7:
                            artist_bonus = 20
                            break

            # Version qualifier matching: prefer releases with the same
            # edition qualifier (Deluxe, Remastered, etc.) as the query.
            # This prevents "Playing the Angel (Deluxe)" from matching the
            # standard "Playing the Angel" release.
            version_bonus = 0
            if query_qualifier:
                mb_qualifier = self._extract_version_qualifier(mb_title)
                if query_qualifier == mb_qualifier:
                    version_bonus = 10  # Same edition — strong preference
                elif mb_qualifier and mb_qualifier in query_qualifier:
                    version_bonus = 5   # Partial match (e.g. "deluxe" in "super deluxe")
                elif not mb_qualifier:
                    version_bonus = -5  # Query has qualifier but result doesn't — penalize

            # Combine scores - cap at 100
            confidence = min(100, int((title_similarity * 50) + (mb_score / 100 * 30) + artist_bonus + version_bonus))

            # Numeric difference = different release. 'Vol.4' vs 'Vol.4.5'
            # scores 0.97 string similarity, so a near-identical wrong
            # volume could win and its MBID then feeds CAA art with NO
            # downstream validation (CAA is MBID-keyed — Sokhi's wrong
            # covers). Halving lands any such candidate below the 70 gate
            # while leaving the exact-volume result untouched.
            from core.text.title_match import numeric_tokens_differ
            if numeric_tokens_differ(album_name, mb_title):
                confidence = int(confidence * 0.5)

            # #2475: two releases of one title score the same (the digital
            # album and its vinyl). the one with the synced release's number of
            # songs wins, then a digital one, before MusicBrainz's order
            tie = self._release_tie_break(result, track_count)
            if confidence > best_confidence or (best_match is not None and confidence == best_confidence
                                                and tie > best_tie):
                best_confidence = confidence
                best_match = result
                best_tie = tie

            if featured_names and confidence >= 70 and artist_bonus == 20:
                credit_names = self._candidate_credit_names(result)
                if any(self._calculate_similarity(featured, credited) > 0.8
                       for featured in featured_names
                       for credited in credit_names):
                    if confidence > featured_confidence:
                        featured_confidence = confidence
                        featured_match = result

        if featured_match is not None:
            return featured_match, featured_confidence
        return best_match, best_confidence

    @staticmethod
    def _release_tie_break(result: Dict[str, Any], track_count: Optional[int]) -> tuple:
        """(has the synced release's number of songs, is digital) for one
        search result: only ever compared between equal scores (#2475)"""
        try:
            fits = int(bool(track_count) and int(result.get('track-count') or 0) == int(track_count))
        except (TypeError, ValueError):
            fits = 0
        formats = ' '.join(str((m or {}).get('format') or '') for m in result.get('media') or ())
        return fits, int('digital' in formats.lower())

    #: MusicBrainz's own "Various Artists" artist (core/various_artists_ids.py)
    VARIOUS_ARTISTS_MBID = VARIOUS_ARTISTS_IDS['musicbrainz']
    #: what a title-alone match is worth: over the gate, under an artist match
    TITLE_ALONE_CONFIDENCE = 75
    #: a title this short is shared by too many releases to stand alone
    TITLE_ALONE_MIN_WORDS = 3

    @staticmethod
    def _title_words(title: str) -> list:
        import re
        import unicodedata
        text = unicodedata.normalize('NFKC', str(title or '')).casefold()
        return [part for part in re.split(r'\W+', text) if part]

    _TRAILING_BRACKETS = re.compile(r'(?:\s*[\(\[][^\)\]]*[\)\]])+\s*$')

    @classmethod
    def _track_title_keys(cls, title: Any) -> set:
        """The ways one track title can be listed: as it is, before spotify's
        ' - remastered 2011' tail, and without trailing brackets ('(live)',
        '(2011 remaster)'). a featuring credit never counts. both sides of a
        track-list check go through this, so 'Never Meant - Remastered' on a
        wishlist still finds 'Never Meant' on the release."""
        text = strip_featuring_credit(str(title or ''))
        forms = {text, base_title_before_dash(text), cls._TRAILING_BRACKETS.sub('', text)}
        return {tuple(cls._title_words(form)) for form in forms} - {()}

    @classmethod
    def _tracks_carried(cls, owned_titles: Any, release: Dict[str, Any]) -> tuple:
        """(how many of the owned titles the release lists, how many owned
        titles there are). titles that are the same words count once."""
        listed = set()
        for medium in release.get('media') or []:
            for track in medium.get('tracks') or []:
                listed |= cls._track_title_keys(track.get('title', ''))
        owned = {}
        for title in owned_titles or []:
            keys = cls._track_title_keys(title)
            if keys:
                owned.setdefault(tuple(cls._title_words(strip_featuring_credit(str(title)))), set()).update(keys)
        return sum(1 for keys in owned.values() if keys & listed), len(owned)

    #: how many same-titled releases have their track list fetched
    TRACK_LIST_CANDIDATES = 5
    #: the share of the album's own track titles a release has to carry
    TRACK_LIST_SHARE = 0.8

    def _match_release_by_title_alone(self, album_name: str,
                                      track_titles: Any = None) -> Optional[Dict[str, Any]]:
        """The release a title names with no artist to help, or None.

        Only for when the artist-scoped search came back empty. The title has
        to be the same words. Then one of two things has to pin it down:

        - the title by itself: long enough to be its own, and the answer either
          a Various Artists release or the one release group MusicBrainz knows
          under that title;
        - the album's own tracks: a release whose track list carries them.
          That is what finds a doujin compilation credited to its circle
          ("AD:PIANO" by Diverse System, every track by somebody else) when
          the library has it under a track artist (#2071, Storm), and what
          tells two albums of one title apart.

        Anything else stays unmatched: a wrong MBID here feeds cover art and
        tags with nothing downstream to catch it.
        """
        wanted = self._title_words(album_name)
        if not wanted:
            return None
        can_check_tracks = _enough_tracks_to_check(track_titles)
        long_enough = len(wanted) >= self.TITLE_ALONE_MIN_WORDS
        if not long_enough and not can_check_tracks:
            return None
        # a bare query reads "AD:PIANO" as the word PIANO in a field named AD,
        # so a title with query syntax in it is asked as a quoted phrase
        plain = not any(ch in ':/"[]{}^~\\' for ch in album_name)
        results = self.mb_client.search_release(
            album_name, None, limit=8, strict=not plain, raise_on_error=True)
        exact = [result for result in results or []
                 if self._title_words(result.get('title', '')) == wanted]
        if not exact:
            return None
        if long_enough:
            for result in exact:
                credits = result.get('artist-credit') or []
                if any(isinstance(credit, dict)
                       and (credit.get('artist') or {}).get('id') == self.VARIOUS_ARTISTS_MBID
                       for credit in credits):
                    return result
            groups = {self.release_group_of(result) for result in exact}
            if len(groups) == 1 and None not in groups:
                return exact[0]
        if can_check_tracks:
            return self._release_carrying_tracks(exact, track_titles)
        return None

    def _release_carrying_tracks(self, candidates: list, track_titles: Any,
                                 share: Optional[float] = None) -> Optional[Dict[str, Any]]:
        """The candidate whose track list carries the album's own tracks, when
        every candidate that does is the same release group. Raises when a
        track list could not be fetched and nothing was decided, so a timeout
        is not written down as "no such release"."""
        share = self.TRACK_LIST_SHARE if share is None else share
        carrying, unread = [], 0
        for candidate in candidates[:self.TRACK_LIST_CANDIDATES]:
            release = self.mb_client.get_release(candidate.get('id'), includes=['recordings'])
            if not isinstance(release, dict):
                unread += 1
                continue
            found, owned = self._tracks_carried(track_titles, release)
            if found >= max(2, -(-owned * int(share * 100) // 100)):
                carrying.append(candidate)
        groups = {self.release_group_of(candidate) for candidate in carrying}
        if carrying and len(groups) == 1 and None not in groups:
            return carrying[0]
        if unread and not carrying:
            raise RuntimeError('MusicBrainz track list could not be read')
        return None

    def match_release(self, album_name: str, artist_name: Optional[str] = None,
                      track_titles: Any = None, track_count: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """
        Match a release (album) by name to MusicBrainz

        ``track_titles`` are the album's own track titles when the caller has
        them: with no release under the artist, a same-titled release is
        believed when its track list carries them.

        ``track_count`` is how many songs the synced release has: between
        releases that score the same (a digital album and its vinyl), the one
        with that many songs wins over MusicBrainz's order (#2475).

        Returns:
            Dict with 'mbid', 'release_group_mbid', 'title', 'confidence'
            or None if no good match. ``release_group_mbid`` is None when
            the search result (or an old cache row) did not carry it.
        """
        # Check cache first
        cached = self._check_cache('release', album_name, artist_name)
        if (cached and not _is_pre_feat_fix_miss(cached, album_name)
                and not _is_pre_title_alone_miss(cached, artist_name, track_titles)):
            logger.debug(f"Cache hit for release '{album_name}'")
            return {
                'mbid': cached['musicbrainz_id'],
                'release_group_mbid': (
                    self.release_group_of(cached.get('metadata'))
                    if cached['musicbrainz_id'] else None
                ),
                'title': album_name,
                'confidence': cached['confidence'],
                'cached': True
            }

        # Search MusicBrainz. raise_on_error=True: see match_artist above —
        # a transient failure must not be indistinguishable from "no results"
        # here, or it gets negative-cached for 30 days like a genuine miss.
        try:
            results = self.mb_client.search_release(
                album_name, artist_name, limit=5, raise_on_error=True)

            best_match, best_confidence = (None, 0)
            if results:
                best_match, best_confidence = self._score_release_candidates(
                    album_name, artist_name, results, track_count=track_count)

            # #1705 — featuring-credit fallback, same shape as
            # match_recording's: a single's release title carries the
            # feat. segment ("Rather Be (feat. Jess Glynne)") while
            # MusicBrainz files the release under the plain title, so
            # the strict phrase search returns nothing and raw-similarity
            # scoring would floor the plain title anyway. Retry once
            # with the credit stripped, scored against the stripped
            # name, and keep whichever pass scored better. The cache
            # stays keyed on the ORIGINAL name either way.
            if best_confidence < 70:
                stripped_name = strip_featuring_credit(album_name)
                if stripped_name != album_name:
                    alt_results = self.mb_client.search_release(
                        stripped_name, artist_name, limit=5, raise_on_error=True)
                    if alt_results:
                        results = results or alt_results
                        alt_match, alt_confidence = self._score_release_candidates(
                            stripped_name, artist_name, alt_results,
                            featured_names=featured_credit_names(album_name), track_count=track_count)
                        if alt_confidence > best_confidence:
                            best_match, best_confidence = alt_match, alt_confidence

            # #2071: the artist on the album can be the wrong one (a box set
            # filed under its first composer, where MusicBrainz says Various
            # Artists), and then the artist-scoped search finds nothing at
            # all. ask again by title alone, and take only an answer the
            # title pins down by itself.
            if not results and artist_name:
                by_title = self._match_release_by_title_alone(album_name, track_titles)
                if by_title is not None:
                    best_match, best_confidence = by_title, self.TITLE_ALONE_CONFIDENCE
                    results = [by_title]

            if not results:
                logger.info(f"No MusicBrainz results for release '{album_name}'")
                self._save_to_cache('release', album_name, artist_name, None,
                                    _release_miss_metadata(album_name, artist_name, track_titles), 0)
                return None

            # Only return matches with confidence >= 70%
            if best_match and best_confidence >= 70:
                mbid = best_match.get('id')
                mb_title = best_match.get('title')
                
                # Save to cache
                self._save_to_cache('release', album_name, artist_name, mbid, best_match, best_confidence)
                
                logger.info(f"Matched release '{album_name}' → '{mb_title}' (MBID: {mbid}, confidence: {best_confidence})")
                
                return {
                    'mbid': mbid,
                    'release_group_mbid': self.release_group_of(best_match),
                    'title': mb_title,
                    'confidence': best_confidence,
                    'cached': False
                }
            else:
                logger.info(f"Low confidence match for release '{album_name}' (best: {best_confidence})")
                self._save_to_cache('release', album_name, artist_name, None,
                                    _release_miss_metadata(album_name, artist_name, track_titles),
                                    best_confidence)
                return None
                
        except Exception as e:
            # See match_artist's except branch: a raised transient MB failure
            # lands here rather than being folded into "no results" above.
            logger.warning(f"Error matching release '{album_name}': {e}")
            return None
    
    @staticmethod
    def _recording_credit_artist_mbids(result: Dict[str, Any]) -> set:
        """The artist MBIDs a recording candidate is credited to (lowercased).

        MusicBrainz's `/recording` search always returns `artist-credit` with
        the artist entity's `id` — the printed name can collide across bands,
        the id cannot. An empty set means the candidate carried no parseable
        identity at all, which is missing data, not a mismatch.
        """
        mbids = set()
        for credit in result.get('artist-credit') or []:
            artist = credit.get('artist') if isinstance(credit, dict) else None
            mbid = (artist or {}).get('id') if isinstance(artist, dict) else None
            if mbid:
                mbids.add(str(mbid).strip().lower())
        return mbids

    @staticmethod
    def _candidate_credit_names(result: Dict[str, Any]) -> list:
        """Every name a recording candidate is credited under: each
        credit's printed name plus its artist entity's name."""
        names = []
        for credit in result.get('artist-credit') or []:
            if not isinstance(credit, dict):
                continue
            if credit.get('name'):
                names.append(str(credit['name']))
            artist = credit.get('artist')
            if isinstance(artist, dict) and artist.get('name'):
                names.append(str(artist['name']))
        return names

    def _score_recording_candidates(self, track_name: str, artist_name: Optional[str],
                                    results: list, *, artist_pinned: bool,
                                    artist_mbid: Optional[str] = None,
                                    duration_ms: Optional[int] = None,
                                    featured_names: Optional[list] = None) -> tuple:
        """Shared scoring pass for both the plain and artist-pinned recording
        searches — same title-similarity gate and confidence formula either
        way. When ``artist_pinned`` is True the query already constrained the
        artist via ``arid:<mbid>``, so a candidate is treated as artist-matched
        (full artist bonus) without re-checking the printed credit text —
        that's the whole point of pinning.

        ``featured_names`` (the artists the ORIGINAL title's featuring
        credit names, #1705) marks a preferred pool: among candidates
        that clear every gate, reach the 70-confidence bar AND carry
        main-artist evidence (the artist bonus — a pinned query's
        server-side constraint, or a credit name matching the query
        artist), one whose credit also names a featured artist beats a
        higher-scored one that doesn't — the file's own title says the
        featured artist is on this recording, and MusicBrainz's
        relevance order cannot tell the featured cut from a same-title
        solo credit. The main-artist-evidence requirement matters: a
        candidate credited ONLY to the featured artist can clear 70 on
        title + MB score alone, and electing it would cache a different
        artist's recording under this title. The pool never rescues a
        candidate the gates rejected, so it can only choose among
        matches the plain pass would already have accepted on the same
        main-artist evidence.

        When the caller already knows the artist's MBID (``artist_mbid``), the
        printed credit is not trusted on its own: two different bands can
        share a name, and the stranger's credit then outscores the real
        artist's because its credit IS the exact query string (#1509). On the
        name-based pass a candidate is skipped unless one of its credited
        artists carries the known identity; the artist-pinned pass is not
        gated (its ``arid:`` query already constrained identity server-side).
        When ``duration_ms`` is given, a candidate whose MB ``length`` is
        further off than RECORDING_DURATION_TOLERANCE_MS is a different
        recording wearing the same title and is skipped too (both passes).

        Returns (best_match, best_confidence).
        """
        best_match = None
        best_confidence = 0
        featured_match = None
        featured_confidence = 0
        query_markers = recording_version_markers(track_name)
        artist_mbid = (str(artist_mbid or '').strip().lower()) or None
        try:
            duration_ms = int(duration_ms) if duration_ms else None
        except (TypeError, ValueError):
            duration_ms = None
        if duration_ms is not None and duration_ms <= 0:
            duration_ms = None

        for result in results:
            mb_title = result.get('title', '')
            mb_score = result.get('score', 0)

            # Calculate title similarity
            title_similarity = self._calculate_similarity(track_name, mb_title)

            # Hard gate: title must be at least 60% similar.
            # Without this, artist bonus + MB score can push totally
            # different titles (e.g. "Sweet Surrender" → "Answers")
            # past the confidence threshold.
            if title_similarity < 0.6:
                continue

            # Hard, symmetric version-marker gate: a bare query must not
            # match a "(Live)"/"(Acoustic)"/"(English Version)" recording
            # and vice versa — those are different PERFORMANCES of the
            # same song, not the same recording. Neither the title-
            # similarity floor above nor the bonuses below know this
            # ("Firewater" vs "Firewater (Acoustic)" scores ~0.76 and
            # sails past 0.6). Same marker set in both directions
            # (including both empty) passes; any asymmetry is rejected.
            # Applies to the artist-pinned retry too: `arid:` pins the
            # artist, it says nothing about which performance.
            candidate_markers = recording_version_markers(mb_title)
            if query_markers != candidate_markers:
                logger.debug(
                    f"Version marker mismatch for recording '{track_name}' "
                    f"({sorted(query_markers)}) vs '{mb_title}' "
                    f"({sorted(candidate_markers)}) — skipping"
                )
                continue

            # #1509 — artist-identity gate: when the caller's artist MBID is
            # known, the printed credit alone is not enough evidence. A
            # same-named stranger's credit matches the query name exactly
            # and would otherwise outscore the real artist. Skip any
            # candidate not credited to the known identity. Candidates with
            # no parseable credit MBIDs pass — missing data is not a
            # mismatch. Only the name-based pass is gated: the artist-pinned
            # pass already constrained identity server-side via `arid:`, so
            # a client-side re-check there could only reject on MB
            # index lag (merged artists, credit renames).
            if artist_mbid and not artist_pinned:
                credit_mbids = self._recording_credit_artist_mbids(result)
                if credit_mbids and artist_mbid not in credit_mbids:
                    logger.debug(
                        f"Recording '{mb_title}' rejected: credited to "
                        f"{sorted(credit_mbids)}, not artist {artist_mbid}"
                    )
                    continue

            # #1509 — duration gate: a candidate whose length is far from the
            # file's is a different recording wearing the same title
            # (209s vs 270s in the report). Only fires on a numeric MB
            # length.
            if duration_ms:
                try:
                    mb_length = int(result.get('length') or 0)
                except (TypeError, ValueError):
                    mb_length = 0
                if mb_length > 0 and abs(mb_length - duration_ms) > RECORDING_DURATION_TOLERANCE_MS:
                    logger.debug(
                        f"Recording '{mb_title}' rejected: length {mb_length}ms "
                        f"is further than {RECORDING_DURATION_TOLERANCE_MS}ms "
                        f"from the file's {duration_ms}ms"
                    )
                    continue

            # If we have artist info, check artist match too
            artist_bonus = 0
            if artist_pinned:
                artist_bonus = 20
            elif artist_name and 'artist-credit' in result:
                artist_credits = result['artist-credit']
                for credit in artist_credits:
                    if isinstance(credit, dict) and 'artist' in credit:
                        mb_artist = credit['artist'].get('name', '')
                        artist_similarity = self._calculate_similarity(artist_name, mb_artist)
                        if artist_similarity > 0.7:
                            artist_bonus = 20
                            break

            # Combine scores - cap at 100
            confidence = min(100, int((title_similarity * 50) + (mb_score / 100 * 30) + artist_bonus))

            if confidence > best_confidence:
                best_confidence = confidence
                best_match = result

            # #1705 featured-credit pool: see the docstring. Only
            # candidates at/over the caller's acceptance bar compete,
            # and only ones carrying MAIN-artist evidence (the artist
            # bonus is exactly that evidence: the pin's server-side
            # constraint, or a credit name matching the query artist) —
            # a candidate credited ONLY to the featured artist is some
            # other recording of that artist's, not this artist's
            # recording featuring them, however well it scores.
            if featured_names and confidence >= 70 and artist_bonus == 20:
                credit_names = self._candidate_credit_names(result)
                if any(self._calculate_similarity(featured, credited) > 0.8
                       for featured in featured_names
                       for credited in credit_names):
                    if confidence > featured_confidence:
                        featured_confidence = confidence
                        featured_match = result

        if featured_match is not None:
            return featured_match, featured_confidence
        return best_match, best_confidence

    @staticmethod
    def _artist_name_or_alias_matches(result: Dict[str, Any], artist_name: str) -> bool:
        """Whether an artist search result's own name or a matched alias is
        already an exact (case-insensitive) spelling of the query."""
        query = (artist_name or '').strip().lower()
        if not query:
            return False
        if str(result.get('name', '')).strip().lower() == query:
            return True
        for alias in result.get('aliases') or []:
            if isinstance(alias, dict) and str(alias.get('name', '')).strip().lower() == query:
                return True
        return False

    def _resolve_unambiguous_artist_mbid(self, artist_name: str) -> Optional[str]:
        """Resolve an artist name to an MBID for the recording-pin fallback,
        or None when no confident/unambiguous identity exists.

        Uses `search_artist(strict=False)` — a bare query, which hits MB's
        alias/sortname indexes and is what makes a romanised or cross-script
        name resolvable at all (the strict `artist:"..."` field alone would
        not find it, same #586 pattern as `lookup_artist_aliases`).

        Deliberately conservative: this MBID gets pinned onto a recording
        search and the result cached, so a wrong resolution here is a wrong
        recording match cached for the row's TTL. Accepted only when exactly
        ONE result's name or alias equals the query (case-insensitive) and
        that result scores >= 90. Neither a relevance gap nor the top score
        alone is evidence: MusicBrainz scales the best hit of any bare query
        to 100, so a name it has never heard of still comes back as
        `[unknown]` at 100 with a 78-point runner-up — and `[unknown]` has
        dozens of recordings called "Yesterday" to pin a wrong title onto.
        The same rule refuses a name several artists share outright (four
        MB artists are literally "Nirvana"); the plain search has to settle
        those, and it already does when the credit matches.

        Cached under its own entity_type so this costs one round trip per
        artist name, not one per track — but ONLY when MusicBrainz actually
        answered. `search_artist` is fail-soft by default and collapses a
        transient timeout/5xx into the same `[]` it returns for a genuine
        "nobody by that name"; caching that as a negative would silence this
        whole fallback for the row's TTL off the back of one outage.
        `raise_on_error=True` tells the two apart, and the raise is left to
        propagate: `match_recording`'s own except branch returns None
        without writing a cache row of any kind.
        """
        cached = self._check_cache('artist_recording_pin', artist_name)
        if cached is not None:
            return cached.get('musicbrainz_id')

        results = self.mb_client.search_artist(
            artist_name, limit=5, strict=False, raise_on_error=True)

        if not results:
            self._save_to_cache('artist_recording_pin', artist_name, None, None, None, 0)
            return None

        exact = [r for r in results if self._artist_name_or_alias_matches(r, artist_name)]
        if len(exact) == 1 and (exact[0].get('score', 0) or 0) >= 90:
            hit = exact[0]
            mbid = hit.get('id')
            self._save_to_cache('artist_recording_pin', artist_name, None, mbid, hit, hit.get('score', 0))
            return mbid

        top = results[0]
        logger.debug(
            "artist pin resolution for %r is ambiguous (top=%r score=%s, "
            "exact name/alias hits=%d) — no pin",
            artist_name, top.get('name'), top.get('score'), len(exact),
        )
        self._save_to_cache('artist_recording_pin', artist_name, None, None, top, top.get('score', 0) or 0)
        return None

    def _match_recording_by_artist_pin(self, track_name: str, artist_name: str, *,
                                       artist_mbid: Optional[str] = None,
                                       duration_ms: Optional[int] = None,
                                       featured_names: Optional[list] = None) -> tuple:
        """Fallback for `match_recording` when the strict name+artist search
        found nothing usable. Retries the recording search pinned to the
        artist's MBID (`arid:<mbid>`) instead of the printed credit text.

        When the caller already knows the artist's MBID (e.g. `match_artist`
        resolved it earlier in the pipeline), it is used directly — the
        name-based re-resolution is skipped, saving a round trip. Otherwise
        the artist is resolved via the alias-aware artist search, and only an
        unambiguous resolution is pinned.

        A transport failure in either request propagates: `match_recording`
        catches it, returns None and — unlike its "no results" branch — writes
        nothing to the cache, so an outage is not remembered as a miss for
        30 days. Returns (best_match, best_confidence), (None, 0) on no pin /
        no result.
        """
        if artist_mbid is None:
            artist_mbid = self._resolve_unambiguous_artist_mbid(artist_name)
        if not artist_mbid:
            return None, 0
        results = self.mb_client.search_recording_by_artist_mbid(
            track_name, artist_mbid, limit=5, raise_on_error=True)
        if not results:
            return None, 0
        # No identity gate here: the `arid:` query already constrained the
        # artist server-side — that's the whole point of pinning. Only the
        # duration gate still applies.
        return self._score_recording_candidates(
            track_name, artist_name, results, artist_pinned=True,
            duration_ms=duration_ms, featured_names=featured_names)

    def _search_recording_chain(self, track_name: str, artist_name: Optional[str], *,
                                artist_mbid: Optional[str] = None,
                                duration_ms: Optional[int] = None,
                                featured_names: Optional[list] = None) -> tuple:
        """One full name-based recording search for ``track_name``: the
        strict search scored, then — when nothing cleared the gates —
        the artist-pinned retry. Returns (best_match, best_confidence,
        saw_results); ``saw_results`` is what tells "MusicBrainz returned
        nothing at all" apart from "it returned candidates and every one
        failed the gates" for the caller's log line. A transport failure
        propagates (the strict search is `raise_on_error=True`) so the
        caller never caches an outage as a miss.
        """
        results = self.mb_client.search_recording(
            track_name, artist_name, limit=5, raise_on_error=True)

        best_match, best_confidence = (None, 0)
        if results:
            best_match, best_confidence = self._score_recording_candidates(
                track_name, artist_name, results, artist_pinned=False,
                artist_mbid=artist_mbid, duration_ms=duration_ms,
                featured_names=featured_names)

        # The `artist:"..."` clause on a strict recording search matches
        # the CREDIT printed on that recording, never the artist entity's
        # aliases — there is no alias field on /recording at all. A
        # romanised or cross-script artist name (e.g. "Tatsuro Yamashita"
        # for a recording credited "山下達郎") therefore finds nothing no
        # matter how exact the title is. When the plain search came back
        # empty, or nothing on it cleared the gates, retry once pinned to
        # the artist's MBID instead of its name — the caller's, when it
        # already resolved one, so no extra artist search is spent.
        if not best_match and (artist_mbid or (artist_name and str(artist_name).strip())):
            pin_match, pin_confidence = self._match_recording_by_artist_pin(
                track_name, artist_name or '', artist_mbid=artist_mbid,
                duration_ms=duration_ms, featured_names=featured_names)
            if pin_match:
                best_match, best_confidence = pin_match, pin_confidence

        return best_match, best_confidence, bool(results)

    def _match_recording_by_isrc(self, track_name: str, artist_name: Optional[str],
                                 isrc: str, *, artist_mbid: Optional[str] = None,
                                 duration_ms: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """The exact-identifier rung of `match_recording` (#1705).

        An ISRC names one recording regardless of how its title is
        credited, so when the caller knows the file's ISRC this runs
        BEFORE any name search — it is the only rung that can tell the
        file's actual master apart from the ~20 same-title, same-credit
        recordings a text search returns for a song like "Rather Be".

        Exact is not the same as unambiguous in MusicBrainz's data: an
        ISRC can sit on more than one recording row (the reported
        ISRC, GBAHS1300498, is also carried by a garbled remix-titled
        duplicate). Every candidate therefore still has to clear the
        same identity discipline as a search hit, keyed to the file:
        its featuring-stripped title must equal the file's, its version
        markers must agree (a "(Live)"/"(Remix)" row sharing the ISRC
        is data error, not this file), it must be credited to the known
        artist identity / name when credits are parseable (missing
        credit data is not a mismatch, the #1509 convention), and its
        length must sit inside the duration tolerance when known. If
        more than one candidate survives, the featuring credit narrows
        once more; anything still tied is AMBIGUOUS and this rung
        returns None rather than guessing — the name search below then
        decides, exactly as it would have without an ISRC.

        Failure discipline matches the rest of this service: the
        lookup is asked with `raise_on_error=True`, so a TRANSPORT
        failure raises out of this method; `match_recording` catches
        it, runs the name rungs anyway (a name hit during an
        /isrc/-only outage is still a real match), but suppresses the
        negative cache write if they miss — an outage on this rung
        must not be folded into "no such recording" and remembered
        for 30 days. A 404 (the ISRC is genuinely unknown to
        MusicBrainz) and a malformed code still come back as `[]`
        from the client and simply fall through to the name rungs.
        """
        recordings = self.mb_client.lookup_recordings_by_isrc(
            isrc, raise_on_error=True)
        if not recordings:
            return None

        def _title_key(value: str) -> str:
            # fold_title (diacritics, punctuation, case, any script)
            # with brackets KEPT: a subtitle qualifier is title text,
            # not noise — "Song (From 'Film')" is not "Song" — but a
            # curly apostrophe or an accent must not reject the exact
            # recording an ISRC identifies.
            return fold_title(
                strip_featuring_credit(value or ''), drop_brackets=False)

        want_title = _title_key(track_name)
        # Markers are read off the STRIPPED title, not the raw one: the
        # strip canonicalises an em/en-dash version tail to the hyphen
        # form the marker rule recognises, so an em-dash remix file
        # and its "(Remix)" candidate agree here instead of the file
        # reading as marker-less and a bare row passing.
        want_markers = recording_version_markers(strip_featuring_credit(track_name))
        featured = featured_credit_names(track_name)
        survivors = []
        for result in recordings:
            if not isinstance(result, dict) or not result.get('id'):
                continue
            candidate_title = result.get('title') or ''
            if _title_key(candidate_title) != want_title:
                continue
            if recording_version_markers(candidate_title) != want_markers:
                continue
            credit_mbids = self._recording_credit_artist_mbids(result)
            credit_names = self._candidate_credit_names(result)
            if artist_mbid and credit_mbids:
                # Identity evidence exists and is decisive either way.
                if artist_mbid not in credit_mbids:
                    continue
            elif artist_name and credit_names:
                # No usable identity evidence (no caller MBID, or the
                # credits carry names but no artist ids): the NAMES are
                # parseable evidence then, and a contradicting credit
                # must reject — checking them only when no MBID was
                # supplied would let a name-only foreign credit sail
                # through precisely when the caller knew the artist.
                if not any(self._calculate_similarity(artist_name, credited) > 0.7
                           for credited in credit_names):
                    continue
            if duration_ms:
                try:
                    mb_length = int(result.get('length') or 0)
                except (TypeError, ValueError):
                    mb_length = 0
                if mb_length > 0 and abs(mb_length - duration_ms) > RECORDING_DURATION_TOLERANCE_MS:
                    continue
            survivors.append(result)

        if len(survivors) > 1 and featured:
            featured_survivors = [
                result for result in survivors
                if any(self._calculate_similarity(featured_name, credited) > 0.8
                       for featured_name in featured
                       for credited in self._candidate_credit_names(result))
            ]
            if len(featured_survivors) == 1:
                survivors = featured_survivors

        if len(survivors) != 1:
            if survivors:
                logger.debug(
                    f"ISRC {isrc} left {len(survivors)} recordings standing "
                    f"for '{track_name}' — ambiguous, falling back to name search")
            return None
        return survivors[0]

    def match_recording(self, track_name: str, artist_name: Optional[str] = None, *,
                        artist_mbid: Optional[str] = None,
                        duration_ms: Optional[int] = None,
                        isrc: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """
        Match a recording (track) by name to MusicBrainz

        Args:
            track_name: The track title to look up.
            artist_name: The artist name as printed on the file.
            artist_mbid: The artist's MusicBrainz id, when the caller already
                resolved it (e.g. via `match_artist`). Candidates are then
                required to be credited to that identity (#1509: a same-named
                band's recording can otherwise outscore the real artist's),
                and the artist MBID becomes part of the cache key so a
                name-only cached miss can never be served to an
                identity-pinned lookup.
            duration_ms: The file's duration in milliseconds, when known.
                Candidates whose MusicBrainz `length` is further off than
                RECORDING_DURATION_TOLERANCE_MS are rejected as a different
                recording wearing the same title.
            isrc: The file's ISRC, when the caller knows it (a library
                track's stored ISRC, the downloaded file's embedded
                TSRC/ISRC tag, a source's per-track ISRC) — see
                `_match_recording_by_isrc`. A well-formed ISRC becomes
                part of the cache key, for the same reason the artist
                MBID is (#1509): the rung exists to tell masters apart
                that share a (title, artist) key, so serving one
                file's ISRC answer to a different file that merely
                shares the key would defeat it, and a negative row
                written by an ISRC-less lookup must not block an
                ISRC lookup for 30 days either. A malformed value is
                ignored entirely (the client's format check would
                drop it anyway) rather than fragmenting the cache.

        Returns:
            Dict with 'mbid', 'title', 'confidence' or None if no good match
        """
        artist_mbid = (str(artist_mbid or '').strip().lower()) or None
        try:
            duration_ms = int(duration_ms) if duration_ms else None
        except (TypeError, ValueError):
            duration_ms = None
        if duration_ms is not None and duration_ms <= 0:
            duration_ms = None

        isrc_code = re.sub(r'[^A-Za-z0-9]', '', str(isrc or '')).upper()
        if not re.match(r'^[A-Z0-9]{12}$', isrc_code):
            isrc_code = None

        # #1509: the known artist identity is part of the cache identity. A
        # name-only lookup can cache the wrong band's recording under
        # (track, name); an identity-pinned lookup must never read that row
        # back — or write its answer over it — so it gets its own key. The
        # MBID is lowercased so the same identity always maps to one row.
        # #1705: a well-formed ISRC joins the key for the same reason.
        cache_artist_name = artist_name
        if artist_mbid:
            cache_artist_name = f"{artist_name or ''} [mbid:{artist_mbid}]"
        if isrc_code:
            cache_artist_name = f"{cache_artist_name or ''} [isrc:{isrc_code}]"

        # Check cache first
        cached = self._check_cache('recording', track_name, cache_artist_name)
        if cached and not _is_pre_feat_fix_miss(cached, track_name):
            logger.debug(f"Cache hit for recording '{track_name}'")
            cached_metadata = cached.get('metadata')
            return {
                'mbid': cached['musicbrainz_id'],
                'title': track_name,
                'confidence': cached['confidence'],
                'recording_disambiguation': (
                    cached_metadata.get('disambiguation') if isinstance(cached_metadata, dict) else None
                ),
                'cached': True
            }

        # Search MusicBrainz. raise_on_error=True: see match_artist above —
        # a transient failure must not be indistinguishable from "no results"
        # here, or it gets negative-cached for 30 days like a genuine miss.
        try:
            featured_names = featured_credit_names(track_name)
            # Set when an ISRC lookup fails on transport: the rung
            # never answered, so a name-chain miss below must not be
            # negative-cached — the exact identifier might have
            # resolved it, and a cached miss would hide that for the
            # row's whole TTL (the outage-as-miss pattern this file
            # avoids everywhere else). A name-chain HIT during the
            # outage is still accepted and cached: it is a verified
            # answer, just not the exact one.
            isrc_lookup_failed = False

            def _isrc_rung():
                """The exact-identifier rung, or None. See
                `_match_recording_by_isrc` for the gates."""
                nonlocal isrc_lookup_failed
                if not isrc_code:
                    return None
                try:
                    return self._match_recording_by_isrc(
                        track_name, artist_name, isrc_code,
                        artist_mbid=artist_mbid, duration_ms=duration_ms)
                except Exception as e:  # noqa: BLE001 — the rung is one of several
                    isrc_lookup_failed = True
                    logger.debug(
                        f"ISRC lookup for recording '{track_name}' failed "
                        f"({e}) — continuing with the name search, "
                        f"and a miss will not be cached")
                    return None

            def _accept_isrc(isrc_match):
                mbid = isrc_match.get('id')
                self._save_to_cache(
                    'recording', track_name, cache_artist_name,
                    mbid, isrc_match, 100)
                logger.info(
                    f"Matched recording '{track_name}' → "
                    f"'{isrc_match.get('title')}' by ISRC (MBID: {mbid})")
                return {
                    'mbid': mbid,
                    'title': track_name,
                    'confidence': 100,
                    'recording_disambiguation': isrc_match.get('disambiguation'),
                    'cached': False
                }

            # #1705 — rung order is deliberate about MusicBrainz call
            # budget (every call is rate-limited): a feat.-titled track
            # asks the ISRC rung FIRST, because its name searches are
            # the ones that structurally miss — that is the reported
            # case, answered outright when the ISRC resolves. A plain
            # title keeps today's behaviour and pays for the ISRC
            # lookup only when the name chain could not reach the bar,
            # where the exact identifier can still separate masters the
            # name search scored but could not accept.
            isrc_tried = False
            if isrc_code and featured_names:
                isrc_tried = True
                isrc_match = _isrc_rung()
                if isrc_match:
                    return _accept_isrc(isrc_match)

            best_match, best_confidence, saw_results = self._search_recording_chain(
                track_name, artist_name, artist_mbid=artist_mbid,
                duration_ms=duration_ms)

            # #1705 — featuring-credit fallback: the strict phrase query
            # embeds the whole title, feat. segment included, and
            # MusicBrainz titles do not carry that segment, so the chain
            # above structurally finds nothing for a feat.-titled track
            # (and the artist-pinned retry repeats the same phrase).
            # Retry the whole chain once with the credit stripped — for
            # the search AND the scoring, whose raw title similarity
            # would bury the stripped title's candidates — with the
            # featured names passed as evidence so a candidate actually
            # credited to the featured artist wins over a same-title
            # solo credit. Runs whenever the original chain fell short
            # of the acceptance bar (a gate-passing also-ran at 50 must
            # not block it), and only its better score replaces the
            # original's.
            if best_confidence < 70:
                stripped_title = strip_featuring_credit(track_name)
                if stripped_title != track_name:
                    alt_match, alt_confidence, alt_saw = self._search_recording_chain(
                        stripped_title, artist_name, artist_mbid=artist_mbid,
                        duration_ms=duration_ms,
                        featured_names=featured_names)
                    saw_results = saw_results or alt_saw
                    if alt_match and alt_confidence > best_confidence:
                        best_match, best_confidence = alt_match, alt_confidence

            if best_confidence < 70 and isrc_code and not isrc_tried:
                isrc_match = _isrc_rung()
                if isrc_match:
                    return _accept_isrc(isrc_match)

            if not best_match:
                # `saw_results` (either chain's strict search) tells
                # "genuinely nothing came back" apart from "something
                # came back but every candidate — including any from the
                # artist-pinned retries — failed the gates". Same cached
                # values either way (mbid=None, confidence 0), only the
                # log text tells them apart, same as before these
                # fallbacks existed.
                if saw_results:
                    logger.info(f"Low confidence match for recording '{track_name}' (best: {best_confidence})")
                else:
                    logger.info(f"No MusicBrainz results for recording '{track_name}'")
                if not isrc_lookup_failed:
                    self._save_to_cache('recording', track_name, cache_artist_name, None,
                                        _feat_miss_metadata(track_name), best_confidence)
                return None

            # Only return matches with confidence >= 70%
            if best_match and best_confidence >= 70:
                mbid = best_match.get('id')
                mb_title = best_match.get('title')

                # Save to cache
                self._save_to_cache('recording', track_name, cache_artist_name, mbid, best_match, best_confidence)

                logger.info(f"Matched recording '{track_name}' → '{mb_title}' (MBID: {mbid}, confidence: {best_confidence})")

                from core.musicbrainz_client import artist_credit_list
                return {
                    'mbid': mbid,
                    'title': mb_title,
                    'confidence': best_confidence,
                    'recording_disambiguation': best_match.get('disambiguation'),
                    # the search hit's artist credit: the credit evidence,
                    # kept without another request
                    'artist_credit': artist_credit_list(best_match),
                    'cached': False
                }
            else:
                logger.info(f"Low confidence match for recording '{track_name}' (best: {best_confidence})")
                if not isrc_lookup_failed:
                    self._save_to_cache('recording', track_name, cache_artist_name, None,
                                        _feat_miss_metadata(track_name), best_confidence)
                return None

        except Exception as e:
            # See match_artist's except branch: a raised transient MB failure
            # (this is the fix for the outage that used to be negative-cached
            # for 30 days, mirroring the earlier lookup_artist_aliases fix)
            # lands here rather than being folded into "no results" above.
            logger.warning(f"Error matching recording '{track_name}': {e}")
            return None
    
    def lookup_artist_aliases(self, artist_name: str) -> list:
        """Find alternate-spelling aliases for an artist by NAME.

        Multi-tier resolution:
        1. Library DB row (`artists.aliases` populated by the MB
           worker when the artist was enriched). Fast path — no
           network.
        2. Existing musicbrainz_cache entry (entity_type='artist_aliases')
           — caches a prior live MB lookup for this name.
        3. Live MB lookup: search artist → fetch aliases for the best
           MBID → cache the result.

        Always returns a list (possibly empty) — never raises. Empty
        result on any tier means "no alternate spellings found, fall
        back to direct match" which is identical to pre-fix behaviour.

        Used by the AcoustID verifier when an artist comparison fails
        the direct similarity check. Caching means each unique artist
        name only hits MB once per cache TTL even if 100 download
        candidates fail verification with that artist.
        """
        if not artist_name:
            return []
        from core.library2 import musicbrainz_identity as identity

        # Tier 1: library DB
        library = self.get_artist_aliases(artist_name)
        if library:
            return library

        # Tier 1b: the artist's own MusicBrainz identity, when the catalogue
        # already knows it. Everything below this line GUESSES from the name,
        # and for a cross-script artist that guess is exactly what fails: the
        # trust gate's own comment names `Sawano Hiroyuki` as the case where a
        # decoy entity outscores the real `澤野弘之`, and MusicBrainz's
        # relevance scores are not stable enough for the escape hatch to be
        # relied on. That is why the bridge could work one day and not the
        # next. There is nothing to guess once the row carries the MBID.
        cached = self._check_cache('artist_aliases', artist_name)
        row_mbid = self._artist_row_mbid(artist_name)
        if row_mbid:
            # A cache row that was resolved against THIS identity says exactly
            # what a fresh fetch would say, and every fetch spends a second of
            # the process-wide MusicBrainz budget — one per scanned file for an
            # artist MusicBrainz lists no alias for, all of it contending with
            # the enrichment worker on the same lock.
            known = self._cached_aliases(cached, for_mbid=row_mbid)
            if known is not None:
                return known
            aliases = self.resolve_artist_aliases(row_mbid)
            if aliases is not None:
                self._save_to_cache(
                    'artist_aliases', artist_name, None, row_mbid,
                    {'aliases': aliases, 'resolved': True}, 100,
                )
                if aliases:
                    try:
                        self._persist_artist_identity(artist_name, row_mbid, aliases)
                    except Exception as e:  # noqa: BLE001
                        logger.debug("alias write-back for %r failed: %s",
                                     artist_name, e)
                return aliases
            # The fetch did not come back. That settles nothing, so carry on
            # rather than reporting "no aliases" off the back of it.

        # Tier 2: cached live lookup (re-uses musicbrainz_cache table). A list
        # stored before its record had to answer to the name may be a
        # stranger's (#2974), and it says so itself.
        answered = self._cached_aliases(cached)
        if answered and not (cached.get('metadata') or {}).get(identity.CHECKED) \
                and not identity.may_be(artist_name, answered[0], answered[1:]):
            answered = None
        if answered is not None:
            return answered

        # Tier 3: live MB lookup. Search → fetch by MBID → cache.
        # Issue #586 — strict search queries `artist:"..."` only and
        # MISSES alias / sortname indexes. When MB's canonical name is
        # the non-Latin form (e.g. `Дмитрий Яблонский`), the user's
        # Latin input ("Dmitry Yablonsky") finds nothing under strict.
        # Fall back to non-strict (bare query, hits alias + sortname
        # indexes) when strict returns empty OR all results fail the
        # trust gate.
        # `None` from a search means MusicBrainz never answered (timeout, rate
        # limit, 503). That is not the same as "no such artist", and caching it
        # as an empty alias list is how a single bulk-scan rate-limit could
        # silence the romaji↔kanji bridge for a month.
        strict_hits = self._search_and_score_artists(artist_name, strict=True)
        lookup_failed = strict_hits is None
        scored = strict_hits or []
        if self._best_score(scored)[0] < 0.85:
            non_strict = self._search_and_score_artists(artist_name, strict=False)
            if non_strict is None:
                lookup_failed = True
            elif non_strict and (not scored
                                 or self._best_score(non_strict) > self._best_score(scored)):
                scored = non_strict
                lookup_failed = False

        def _remember_no_aliases():
            """Write "no alternate spellings" down — unless a search failed.

            Every gate below can reject the candidates it was given and land
            here, and a rejection is only a verdict if the SEARCH was complete.
            When the strict query returned weak candidates and the non-strict
            one timed out, `scored` is non-empty (so the guard above does not
            fire) while the entity that would have passed may only have existed
            in the query that never answered. Caching then blocks the retry that
            would have found it.
            """
            if lookup_failed:
                logger.debug(
                    "lookup_artist_aliases: a search for %r did not complete — "
                    "not recording an empty result", artist_name,
                )
                return
            self._save_to_cache('artist_aliases', artist_name, None, None, _NO_ALIASES, 0)

        if not scored:
            _remember_no_aliases()
            return []

        scored.sort(key=lambda x: -x[0])
        best_score, best_mbid, best_mb_score, best_answer = scored[0]

        # The genuine cross-script match (romaji↔kanji, latin↔cyrillic)
        # has near-zero LOCAL similarity, so its COMBINED score sinks
        # below an unrelated same-script decoy — even though MB itself is
        # certain. "Sawano Hiroyuki": a decoy entity led on combined
        # (sim 0.82, mb_score 83, combined 0.82 — just under the 0.85 bar)
        # while the real artist '澤野弘之' had mb_score 100 but combined
        # 0.30, sorted last. So evaluate the MB-SCORE leader independently
        # of the combined ranking for the mb-only escape, not scored[0].
        mb_leader = max(scored, key=lambda x: x[2])  # (combined, mbid, raw_mb, answer)
        mb_scores_desc = sorted((x[2] for x in scored), reverse=True)
        mb_unambiguous = len(mb_scores_desc) < 2 or (mb_scores_desc[0] - mb_scores_desc[1]) >= 5

        # Trust gate. Two ways to pass:
        #   1. Combined score >= 0.85 (the historical strict bar that
        #      catches same-script matches) → trust the combined leader.
        #   2. MB's OWN score is very high (>= 95) AND that MB-score leader
        #      is unambiguous → trust IT. Bridges the cross-script case
        #      where local similarity is near zero ("Dmitry Yablonsky" vs
        #      "Дмитрий Яблонский" sim ~0) but MB's index is confident.
        # Either way the record has to answer to the name (#2974), or have
        # nothing in our script to answer with: MB is just as certain that
        # "Lucky White" is Barry White, and his names were then stored on them.
        own = (identity.NAME, identity.LISTED)
        passes_combined = best_score >= 0.85 and best_answer in own
        passes_mb_only = (mb_leader[2] >= 95 and mb_unambiguous
                          and mb_leader[3] in (*own, None))
        if not (passes_combined or passes_mb_only):
            logger.debug(
                "lookup_artist_aliases: best match for %r below trust "
                "threshold (combined=%.2f, best_mb=%d, leader_mb=%d)",
                artist_name, best_score, best_mb_score, mb_leader[2],
            )
            _remember_no_aliases()
            return []

        # Pick the entity to pull aliases from. Combined-strong matches use
        # the combined leader; the mb-only escape uses the MB-score leader
        # (which may differ from scored[0] in the cross-script case above).
        if passes_combined:
            chosen_mbid, chosen_conf = best_mbid, best_score
        else:
            chosen_mbid, chosen_conf = mb_leader[1], mb_leader[2] / 100.0

        # Ambiguity detection: when 2+ results both score high (within
        # 0.1 of the best combined), the search hit multiple distinct
        # artists with similar names. Pulling aliases for one could
        # produce wrong matches. Skip + cache empty. The unambiguous
        # MB-score leader (passes_mb_only) is exempt — its decisiveness
        # was already checked via mb_unambiguous.
        if len(scored) >= 2 and (scored[0][0] - scored[1][0]) < 0.1 and not passes_mb_only:
            logger.debug(
                "lookup_artist_aliases: ambiguous match for %r — top "
                "two results within 0.1 (%.2f / %.2f). Skipping alias lookup.",
                artist_name, scored[0][0], scored[1][0],
            )
            _remember_no_aliases()
            return []

        aliases = self.resolve_artist_aliases(chosen_mbid)
        if aliases is None:
            # The identity resolved, the alias fetch did not come back. Writing
            # that down as "no aliases" is precisely what froze this lookup for
            # a 90-day TTL and took the romaji-kanji bridge with it; leave the
            # question open instead.
            logger.debug(
                "lookup_artist_aliases: alias fetch for %r (%s) did not "
                "complete — not recording a result", artist_name, chosen_mbid,
            )
            return []
        self._save_to_cache(
            'artist_aliases', artist_name, None, chosen_mbid,
            {'aliases': aliases, 'resolved': True, identity.CHECKED: True}, int(chosen_conf * 100),
        )
        # Keep what we just learned on the ARTIST, not only in a cache keyed by
        # the spelling this caller happened to pass. Without this the knowledge
        # that let a download pass expires with the cache row and is invisible
        # to any later lookup that spells the name differently — which is how a
        # library scan came to disagree with the download about the same file.
        # Best-effort by design: the caller asked for aliases and has them.
        try:
            self._persist_artist_identity(artist_name, chosen_mbid, aliases)
        except Exception as e:  # noqa: BLE001
            logger.debug("alias write-back for %r failed: %s", artist_name, e)
        return aliases

    def _artist_row_mbid(self, artist_name: str) -> Optional[str]:
        """The MusicBrainz id the catalogue already holds for this artist name.

        Best-effort: any failure (no catalogue, no row, no id) returns None and
        the caller falls back to resolving by name, which is what it did before
        this existed.
        """
        try:
            conn = self.db._get_connection()
        except Exception:  # noqa: BLE001
            return None
        try:
            # DISTINCT, not LIMIT 1. A catalogue can hold several rows under
            # one display name — the same artist from two providers, or two
            # genuinely different artists who share it. Taking whichever row
            # sorted first would make an arbitrary pick authoritative for every
            # verification that ever compares against this name, and its aliases
            # could then let a wrong artist pass. Same-name rows agreeing on the
            # id is the normal case and stays free; disagreement means the name
            # does not identify anybody, so fall back to resolving it.
            rows = conn.execute(
                "SELECT DISTINCT musicbrainz_id FROM lib2_artists "
                "WHERE name = ? COLLATE NOCASE "
                "AND COALESCE(musicbrainz_id,'') <> ''",
                (artist_name,),
            ).fetchall()
            mbids = {str(r[0]) for r in rows if r and r[0]}
            if len(mbids) > 1:
                logger.debug(
                    "artist mbid lookup for %r is ambiguous — %d rows with that "
                    "name hold different MusicBrainz ids", artist_name, len(mbids))
                return None
            return next(iter(mbids)) if mbids else None
        except Exception as e:  # noqa: BLE001
            logger.debug("artist mbid lookup failed for %r: %s", artist_name, e)
            return None
        finally:
            try:
                conn.close()
            except Exception:  # noqa: BLE001, S110 — best effort
                pass

    def _persist_artist_identity(self, artist_name: str, mbid: Optional[str],
                                 aliases: Optional[list]) -> None:
        """Store a live-resolved MBID + alias list on the catalogue artist row.

        Matched by name because that is all the verifier ever has — it compares
        against a metadata-source string, not a library id. A differently-named
        artist already holding this MBID means the name search landed on the
        wrong entity, so the guard the enrichment worker uses applies here too:
        better no id than one smeared across two artists.

        A name can also address several rows — the same artist reached through
        two providers is the ordinary case, which is why ``provider_id_conflict``
        treats a same-named holder as no conflict. So every row under the name
        is read, and the write only happens when they AGREE about the identity:
        one of them already naming a different MBID means this name does not
        identify anybody, and picking a row would make the choice arbitrary.
        """
        if not artist_name or not mbid:
            return
        conn = None
        try:
            from core.library2.provider_attempts import record_attempt
            from core.library2.provider_writes import write_provider_enrichment
            from core.library2.worker_support import provider_id_conflict

            conn = self.db._get_connection()
            rows = conn.execute(
                "SELECT id, musicbrainz_id FROM lib2_artists "
                "WHERE name = ? COLLATE NOCASE",
                (artist_name,),
            ).fetchall()
            if not rows:
                return
            targets = [int(r[0]) for r in rows]
            stored = {str(r[1]) for r in rows if r[1]}
            # The aliases were fetched FROM this MBID, so they are only this
            # artist's aliases if this MBID is. Writing them without that is
            # how one artist's alternate spellings end up on another's row.
            if stored - {str(mbid)}:
                logger.debug(
                    "alias write-back skipped for %r: rows under that name hold "
                    "MBID(s) %s, the name search resolved %s",
                    artist_name, sorted(stored), mbid)
                return
            if not stored:
                conflict = provider_id_conflict(
                    conn, 'musicbrainz', mbid, targets[0], artist_name)
                if conflict:
                    logger.debug(
                        "alias write-back skipped for %r: MBID %s already held "
                        "by %r", artist_name, mbid, conflict)
                    return
                for artist_id in targets:
                    write_provider_enrichment(
                        conn, entity_type='artist', entity_id=artist_id,
                        service='musicbrainz', provider_id=mbid)
                    record_attempt(conn, entity_type='artist', entity_id=artist_id,
                                   service='musicbrainz', status='matched')
            if aliases:
                for artist_id in targets:
                    write_provider_enrichment(
                        conn, entity_type='artist', entity_id=artist_id,
                        service='musicbrainz',
                        columns={'aliases': json.dumps(aliases)})
            conn.commit()
            logger.info(
                "Stored MusicBrainz identity for artist %r on %d row(s) "
                "(mbid=%s, %d aliases)",
                artist_name, len(targets), mbid, len(aliases or []),
            )
        finally:
            if conn:
                conn.close()

    def _search_and_score_artists(self, artist_name: str, strict: bool):
        """Search MB for an artist and score each result.

        Returns a list of (combined_score, mbid, raw_mb_score, answer) tuples.
        Combined score: 70% local similarity + 30% MB's own relevance
        score (0..1). raw_mb_score preserved separately so the trust
        gate can prefer high-MB-score results in cross-script cases
        where local similarity is near zero. ``answer`` is what the record's
        names say (``musicbrainz_identity``), None when they say nothing.

        Returns ``None`` when the search itself did not complete (timeout,
        rate limit, transport error) and a list otherwise — including the
        empty list, which is MusicBrainz genuinely answering "nobody by that
        name". The caller has to tell those apart: only the second is a
        verdict worth caching.
        """
        try:
            # `raise_on_error` matters more than it looks: without it the client
            # catches a timeout / 429 / 503 and hands back `[]`, which is the
            # exact value it uses for "MusicBrainz knows nobody by that name".
            # Every distinction below would then be decided on a value that
            # cannot carry it, and the outage would be cached as a verdict.
            results = self.mb_client.search_artist(
                artist_name, limit=3, strict=strict, raise_on_error=True)
        except Exception as e:
            logger.debug(
                "lookup_artist_aliases: search_artist(%r, strict=%s) raised: %s",
                artist_name, strict, e,
            )
            return None
        from core.library2 import musicbrainz_identity as identity
        scored = []
        for result in results or []:
            mb_name = result.get('name', '')
            mb_score = result.get('score', 0)
            sim = self._calculate_similarity(artist_name, mb_name)
            combined = (sim * 0.7) + (mb_score / 100 * 0.3)
            mbid = result.get('id')
            if mbid:
                answer = identity.record_answers(artist_name, result)
                if not answer and identity.nothing_to_read(
                        artist_name, mb_name, identity.other_names(result)):
                    answer = None
                scored.append((combined, mbid, mb_score, answer))
        return scored

    @staticmethod
    def _best_score(scored) -> tuple:
        """the best of those that carry the name, then the best of any"""
        from core.library2 import musicbrainz_identity as identity
        own = [s[0] for s in scored if s[3] in (identity.NAME, identity.LISTED)]
        return max(own, default=0.0), max((s[0] for s in scored), default=0.0)

    def fetch_artist_aliases(self, mbid: str) -> list:
        """Alias list for an artist, with a failed fetch reported as empty.

        Kept for callers that genuinely cannot act on the difference (the
        enrichment worker, which only ever stores a non-empty list). Anything
        that CACHES the answer must use :meth:`resolve_artist_aliases` — see the
        note there.
        """
        return self.resolve_artist_aliases(mbid) or []

    def resolve_artist_aliases(self, mbid: str) -> Optional[list]:
        """Fetch the alias list for an artist from MusicBrainz.

        Issue #442 — Japanese kanji / Cyrillic / etc. spellings of an
        artist's name are stored as `aliases` on the MusicBrainz
        artist record. Pull them so SoulSync can recognise that
        `澤野弘之` and `Hiroyuki Sawano` refer to the same artist.

        Issue #586 — for some artists MB's CANONICAL `name` is the
        non-Latin spelling (e.g. `Дмитрий Яблонский`) while the
        Latin spelling lives in `aliases` — but the inverse also
        happens, where the Latin canonical name has the Cyrillic in
        aliases. Either way the canonical `name` and `sort-name` are
        themselves valid alternate spellings for matching purposes,
        so include them alongside the explicit alias entries.

        Returns the deduplicated list of alias `name` strings, or **None**
        when MusicBrainz never answered. That distinction is the whole point:
        an empty list means "MusicBrainz lists no alternate spelling", None
        means "we do not know", and only the first may ever be written down as
        a result. Collapsing the two is what let one timeout freeze a working
        cross-script bridge for 90 days.
        """
        if not mbid:
            return None
        try:
            data = self.mb_client.get_artist(
                mbid, includes=['aliases', 'artist-rels'], raise_on_error=True)
        except Exception as e:
            logger.debug("resolve_artist_aliases: get_artist(%s) raised: %s", mbid, e)
            return None
        if not data:
            return None

        seen = set()
        cleaned = []

        def _add(value):
            if not isinstance(value, str):
                return
            text = value.strip()
            if not text:
                return
            key = text.lower()
            if key in seen:
                return
            seen.add(key)
            cleaned.append(text)

        # Canonical name + sort-name treated as aliases for matching —
        # they're the strongest cross-script bridge when MB's
        # canonical spelling differs from the user's input.
        _add(data.get('name'))
        _add(data.get('sort-name'))

        # MB returns each alias as a dict with `name`, `sort-name`,
        # `locale`, `primary`, `type`, etc. We only care about the
        # display name — that's what `actual` artist strings will
        # match against. Also pull alias sort-name when present
        # (some entries have a different sortable form).
        for entry in data.get('aliases') or []:
            if not isinstance(entry, dict):
                continue
            _add(entry.get('name'))
            _add(entry.get('sort-name'))

        # the same person under another artist entry (#2757): musicbrainz
        # links a person's performance names with "is person" ("performs
        # as" / "performance name of"), not as aliases, so Lena Chappelle is
        # a linked artist of Lena Raine. either direction is the same person;
        # other relations (member of band) stay out
        for rel in data.get('relations') or []:
            if not isinstance(rel, dict) or rel.get('type') != 'is person':
                continue
            other = rel.get('artist')
            if isinstance(other, dict):
                _add(other.get('name'))
        return cleaned

    def resolve_artist_aliases_detailed(self, mbid: str) -> Optional[list]:
        """Fetch structured MusicBrainz aliases preserving ``locale``, ``primary``,
        ``type``, and ``sort-name`` for script/language selection (Phase 10).

        Returns a list of dicts or None if MusicBrainz did not answer.
        """
        if not mbid:
            return None
        try:
            data = self.mb_client.get_artist(
                mbid, includes=['aliases'], raise_on_error=True)
        except Exception as e:
            logger.debug("resolve_artist_aliases_detailed: get_artist(%s) raised: %s", mbid, e)
            return None
        if not data:
            return None
        detailed = []
        for entry in data.get('aliases') or []:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get('name') or '').strip()
            if not name:
                continue
            detailed.append({
                'name': name,
                'sort-name': str(entry.get('sort-name') or '').strip() or None,
                'locale': str(entry.get('locale') or '').strip() or None,
                'primary': bool(entry.get('primary')),
                'type': str(entry.get('type') or '').strip() or None,
            })
        return detailed

    def update_artist_aliases(self, artist_id: int, aliases: list) -> None:
        """Persist the alias list to ``lib2_artists.aliases`` as a JSON array.

        Idempotent — overwrites any existing value. An empty list clears the column
        (the caller may want this if MB no longer lists aliases for the artist), so
        this is an outright write rather than a backfill.
        """
        if artist_id is None:
            return
        conn = None
        try:
            from core.library2.provider_writes import write_provider_enrichment

            conn = self.db._get_connection()
            write_provider_enrichment(
                conn, entity_type='artist', entity_id=artist_id,
                service='musicbrainz',
                columns={'aliases': json.dumps(aliases) if aliases else '[]'},
            )
            conn.commit()
            logger.debug("Updated artist %s aliases (%d entries)", artist_id, len(aliases or []))
        except Exception as e:
            logger.error(f"Error updating artist aliases for {artist_id}: {e}")
            if conn:
                conn.rollback()
        finally:
            if conn:
                conn.close()

    def get_artist_aliases(self, artist_name: str) -> list:
        """Look up cached aliases for an artist by NAME (not id).

        Used by the verifier where the expected artist comes from a
        download's metadata-source data — we don't have a library
        row's `id` to query, just the display name. Returns empty
        list when the artist isn't in the library or has no aliases
        recorded. The verifier falls back to live MB lookup in that
        case.
        """
        if not artist_name:
            return []
        conn = None
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()
            # Reads lib2, because that is where update_artist_aliases writes now
            # (docs §32.3.1 stage 2). A reader left on legacy would not see the
            # aliases the worker just stored.
            from core.library2.artist_lookup import artist_ids_named
            ids = artist_ids_named(conn, artist_name)
            row = cursor.execute("SELECT aliases FROM lib2_artists WHERE id=?",
                                 (ids[0],)).fetchone() if ids else None
            if not row or not row[0]:
                return []
            try:
                parsed = json.loads(row[0])
            except (TypeError, json.JSONDecodeError):
                return []
            if not isinstance(parsed, list):
                return []
            return [str(x).strip() for x in parsed if x]
        except Exception as e:
            logger.debug("get_artist_aliases lookup failed for %r: %s", artist_name, e)
            return []
        finally:
            if conn:
                conn.close()

    def _record_mbid(self, entity_type: str, entity_id, mbid: Optional[str],
                     status: str):
        """Store an MBID and the attempt outcome on a Library-v2 row.

        One method for all three entity types: legacy needed three because the
        column name differed per table (musicbrainz_id / musicbrainz_release_id /
        musicbrainz_recording_id), while lib2 keeps the mbid in one promoted
        ``musicbrainz_id`` column plus ``external_ids`` on every entity.

        A miss records the attempt and leaves any stored id alone. Legacy nulled it
        out, which was a no-op on every path that can reach here — a stored id
        short-circuits into the preserve-manual-match branch long before — and
        keeping it means a transient failure can never erase a good id.
        """
        conn = None
        try:
            from core.library2.provider_attempts import record_attempt
            from core.library2.provider_writes import write_provider_enrichment

            conn = self.db._get_connection()
            if mbid:
                write_provider_enrichment(
                    conn, entity_type=entity_type, entity_id=entity_id,
                    service='musicbrainz', provider_id=mbid)
            record_attempt(conn, entity_type=entity_type, entity_id=entity_id,
                           service='musicbrainz', status=status)
            conn.commit()

            logger.debug(f"Updated {entity_type} {entity_id} with MBID: {mbid}, "
                         f"status: {status}")

        except Exception as e:
            logger.error(f"Error updating {entity_type} {entity_id}: {e}")
            if conn:
                conn.rollback()
        finally:
            if conn:
                conn.close()

    def update_artist_mbid(self, artist_id: int, mbid: Optional[str], status: str):
        """Update artist with MusicBrainz ID"""
        self._record_mbid('artist', artist_id, mbid, status)

    def update_album_mbid(self, album_id: int, mbid: Optional[str], status: str,
                          release_group_mbid: Any = _UNSET):
        """Update album with MusicBrainz release ID.

        ``release_group_mbid`` is written only when given: a match passes the
        group it found (or None), while re-marking an existing id as matched
        leaves the stored group alone. Written after the release id, so the
        trg_lib2_albums_release_group_reset trigger has already cleared an old
        edition's group when the release changed.
        """
        self._record_mbid('album', album_id, mbid, status)
        if release_group_mbid is _UNSET or not mbid:
            return
        if release_group_mbid:
            self.update_album_release_group(album_id, release_group_mbid)
        # no group from the match (an old cache row): leave the attempt
        # unstamped so the worker's backfill looks it up next

    @staticmethod
    def release_group_of(release: Any) -> Optional[str]:
        """The release-group MBID inside a MusicBrainz release object (a
        search hit or a lookup with inc=release-groups), or None."""
        if not isinstance(release, dict):
            return None
        group = release.get('release-group')
        mbid = group.get('id') if isinstance(group, dict) else None
        return str(mbid).strip().lower() if mbid else None

    #: the share of a wishlist album's track titles its matched release has to carry
    WISHLIST_TRACK_SHARE = 0.5

    def release_carries_tracks(self, release_mbid: str, track_titles: Any) -> Optional[bool]:
        """Whether this release's track list carries the album's own tracks.

        A title and an artist do not pin an album down: a band's self-titled
        records share both, and a record too new for MusicBrainz matches an
        older namesake. Half of the titles is enough, so a deluxe edition still
        matches its standard release. None when the track list could not be
        read, so a timeout is not taken for "a different album".
        """
        if not any(self._track_title_keys(title) for title in track_titles or []):
            return True
        release = self.mb_client.get_release(release_mbid, includes=['recordings'])
        if not isinstance(release, dict):
            return None
        found, owned = self._tracks_carried(track_titles, release)
        return found >= owned * self.WISHLIST_TRACK_SHARE

    def release_carrying_wishlist_tracks(self, album_name: str, artist_name: Optional[str],
                                         track_titles: Any, skip: Any = ()) -> Optional[Dict[str, Any]]:
        """Another same-titled release that does carry the album's tracks,
        for when the best-scored one did not: a band's self-titled records
        tie on title and artist, and the first of them is often the wrong
        one. None when no candidate does, or when they span release groups.
        Raises when track lists could not be read and nothing was decided."""
        wanted = self._title_words(album_name)
        results = self.mb_client.search_release(album_name, artist_name, limit=8, raise_on_error=True)
        candidates = [result for result in results or []
                      if result.get('id') not in set(skip or ())
                      and self._title_words(result.get('title', '')) == wanted]
        if not candidates:
            return None
        return self._release_carrying_tracks(candidates, track_titles, share=self.WISHLIST_TRACK_SHARE)

    def lookup_release_group(self, release_mbid: str) -> Optional[str]:
        """One MusicBrainz lookup: the release group a release belongs to.
        None when MusicBrainz has no answer (unknown release or an outage —
        the caller retries later either way)."""
        return self.lookup_release_group_and_types(release_mbid)[0]

    def lookup_release_group_and_types(self, release_mbid: str):
        """The same lookup, with the group's secondary types (live,
        soundtrack, ...) it answers in passing: ``(group id, types)``. Types
        are None when the answer does not carry them."""
        from core.library2.release_group_types import group_types
        data = self.mb_client.get_release(release_mbid, includes=['release-groups'])
        group = data.get('release-group') if isinstance(data, dict) else None
        return self.release_group_of(data), group_types(group)

    def lookup_release_group_types(self, release_group_mbid: str):
        """One lookup: a release group's secondary types, None when
        MusicBrainz has no answer."""
        from core.library2.release_group_types import group_types
        return group_types(self.mb_client.get_release_group(release_group_mbid))

    def update_album_release_group_types(self, album_id: int, release_group_mbid: str, types) -> None:
        """Keep what kind of release the album's group is (#2055)."""
        from core.library2.release_group_types import stamp
        conn = None
        try:
            conn = self.db._get_connection()
            if stamp(conn, album_id, release_group_mbid, types):
                conn.commit()
        except Exception as e:
            logger.error(f"Error storing release group types for album {album_id}: {e}")
            if conn:
                conn.rollback()
        finally:
            if conn:
                conn.close()

    def update_album_release_group(self, album_id: int, release_group_mbid: Optional[str]):
        """Store an album's release group (None = looked up, no answer) and
        stamp the attempt so the backfill paces its retries."""
        conn = None
        try:
            conn = self.db._get_connection()
            # a lookup that found nothing keeps a group mb_reconcile browsed
            conn.execute("""
                UPDATE lib2_albums
                SET musicbrainz_release_group_id = COALESCE(?, musicbrainz_release_group_id),
                    musicbrainz_release_group_attempted = ?
                WHERE id = ?
            """, (release_group_mbid, datetime.now(), album_id))
            conn.commit()
        except Exception as e:
            logger.error(f"Error updating release group for album {album_id}: {e}")
            if conn:
                conn.rollback()
        finally:
            if conn:
                conn.close()

    def update_wishlist_release_group(self, wishlist_id: int, release_group_mbid: Optional[str], status: str) -> bool:
        """Store a wishlist row's matched release group and match status.
        True once it is committed; False when the write failed (rolled back),
        so the caller doesn't call a match it couldn't save done (#2601)."""
        conn = None
        try:
            conn = self.db._get_connection()
            conn.execute("""
                UPDATE wishlist_tracks
                SET musicbrainz_release_group_id = ?,
                    musicbrainz_match_status = ?,
                    musicbrainz_last_attempted = ?
                WHERE id = ?
            """, (release_group_mbid, status, datetime.now(), wishlist_id))
            conn.commit()
            return True
        except Exception as e:
            logger.error(f"Error updating release group for wishlist row {wishlist_id}: {e}")
            if conn:
                try:
                    conn.rollback()
                except Exception:  # noqa: BLE001 - the write already failed; say so below
                    logger.debug("wishlist release group rollback failed", exc_info=True)
            return False
        finally:
            if conn:
                conn.close()

    def update_track_mbid(self, track_id: int, mbid: Optional[str], status: str,
                          recording_disambiguation: Optional[str] = None):
        """Update track identity and any disambiguation supplied by MusicBrainz.

        The comment belongs to the recording (upstream 5170059ed): a lookup
        without one keeps the stored comment of the SAME recording, and a new
        recording id drops the old comment (the schema trigger). A miss leaves
        both alone, like the id.
        """
        self._record_mbid('track', track_id, mbid, status)
        if not mbid or recording_disambiguation is None:
            return
        conn = None
        try:
            conn = self.db._get_connection()
            conn.execute(
                "UPDATE lib2_tracks SET recording_disambiguation = ?"
                " WHERE id = ? AND LOWER(COALESCE(musicbrainz_id, '')) = LOWER(?)",
                (recording_disambiguation.strip() or None, track_id, mbid))
            conn.commit()
        except Exception as e:
            logger.error(f"Error storing the recording comment of track {track_id}: {e}")
        finally:
            if conn:
                conn.close()



# ── Shared instance ─────────────────────────────────────────────────────────
# The service is stateless apart from its HTTP session and the rate limiter,
# and the rate limiter is what makes sharing matter: MusicBrainz allows one
# request per second per client, so every extra instance is another way to
# exceed it. Callers that only need a lookup should use this rather than
# constructing their own (core.acoustid_verification and
# core.exports.export_sources each grew a private singleton before this
# existed).
_shared_service = None
_shared_service_lock = threading.Lock()


def get_musicbrainz_service():
    """The process-wide MusicBrainzService, created on first use."""
    global _shared_service
    if _shared_service is None:
        with _shared_service_lock:
            if _shared_service is None:
                from database.music_database import get_database
                _shared_service = MusicBrainzService(get_database())
    return _shared_service
