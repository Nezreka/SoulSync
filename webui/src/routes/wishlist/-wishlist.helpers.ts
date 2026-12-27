import { dateLocale, t as i18nT } from '@/i18n';
import { parseStamp } from '@/routes/active-downloads/-dl.format';

import {
  WL_FAILING_ATTEMPTS,
  type ParsedWishlistTrack,
  type WishlistArtistGroup,
  type WishlistTrackRow,
} from './-wishlist.types';

/**
 * Unpack one wishlist row.
 *
 * `spotify_data` arrives either as an object or as a JSON string depending on
 * the endpoint, and `album` is either a bare string or a full object. A row
 * that cannot be parsed is dropped rather than rendered as "Unknown/Unknown" —
 * that is what the vanilla `_parse` did by returning null.
 */
export function parseWishlistTrack(
  row: WishlistTrackRow,
  type: 'album' | 'single',
): ParsedWishlistTrack | null {
  let data: unknown = row.spotify_data;
  if (typeof data === 'string') {
    try {
      data = JSON.parse(data);
    } catch {
      return null;
    }
  }
  if (!data || typeof data !== 'object') return null;

  const sd = data as {
    name?: string;
    album?: unknown;
    artists?: unknown;
  };

  const rawAlbum = sd.album;
  const albumName =
    (typeof rawAlbum === 'string'
      ? rawAlbum
      : (rawAlbum as { name?: string } | null | undefined)?.name) || 'Unknown';
  const albumImages =
    typeof rawAlbum === 'object' && rawAlbum !== null
      ? ((rawAlbum as { images?: { url?: string }[] }).images ?? [])
      : [];
  const albumImage = albumImages[0]?.url || '';
  // The next DIFFERENT url in the list. For a Library-v2 row that is the
  // provider CDN cover sitting behind the local artwork endpoint, which is
  // exactly what should be painted while the local copy is still being built.
  const albumImageFallback =
    albumImages.find((entry) => entry?.url && entry.url !== albumImage)?.url || '';

  let artist = 'Unknown Artist';
  const artists = sd.artists;
  if (Array.isArray(artists) && artists.length > 0) {
    const first = artists[0];
    if (
      first &&
      typeof first === 'object' &&
      typeof (first as { name?: string }).name === 'string'
    ) {
      artist = (first as { name: string }).name;
    } else if (typeof first === 'string') {
      artist = first;
    }
  }

  // the album's own artist, for an album row: 93 Empire's album credits
  // every track to a guest and was split into one orb per guest (#2300)
  let albumArtist = '';
  if (type === 'album' && typeof rawAlbum === 'object' && rawAlbum !== null) {
    const credits = (rawAlbum as { artists?: unknown }).artists;
    const lead: unknown = Array.isArray(credits) ? credits[0] : undefined;
    const name =
      typeof lead === 'string'
        ? lead
        : lead && typeof lead === 'object'
          ? (lead as { name?: unknown }).name
          : '';
    albumArtist = typeof name === 'string' ? name.trim() : '';
  }

  const source = parseSourceInfo(row.source_info);
  const retry = Number(row.retry_count) || 0;
  return {
    track: sd.name || 'Unknown',
    artist,
    ...(albumArtist && albumArtist !== artist ? { albumArtist } : {}),
    album: albumName,
    image: albumImage,
    imageFallback: albumImageFallback,
    type,
    id: String(row.spotify_track_id || row.id || ''),
    retry,
    failing: retry >= WL_FAILING_ATTEMPTS,
    lastTried: row.last_attempted || '',
    failReason: row.failure_reason || '',
    upgrade: source.upgrade_check === true,
    currentQuality: typeof source.original_quality === 'string' ? source.original_quality : '',
    ...(Number(source.lib2_track_id) > 0 ? { lib2TrackId: Number(source.lib2_track_id) } : {}),
  };
}

/**
 * Unpack `source_info`, which — like `spotify_data` — is a dict from the
 * service and a JSON string from some callers.
 */
function parseSourceInfo(raw: unknown): Record<string, unknown> {
  let value = raw;
  if (typeof value === 'string') {
    try {
      value = JSON.parse(value);
    } catch {
      return {};
    }
  }
  return value && typeof value === 'object' ? (value as Record<string, unknown>) : {};
}

/**
 * What an upgrade row's badge says.
 *
 * The wishlist mixes two completely different intents — "I don't have this"
 * and "I have this but want it better" — and showed them identically. Someone
 * whose quality profile pulled 343 owned tracks in read it as the wishlist
 * duplicating their library.
 */
export function upgradeTitle(track: ParsedWishlistTrack): string {
  return track.currentQuality
    ? i18nT('wishlist.helpers.upgradeTitleQuality', {
        defaultValue: 'Quality upgrade — you already have this as {{quality}}',
        quality: track.currentQuality,
      })
    : i18nT('wishlist.helpers.upgradeTitle', {
        defaultValue: 'Quality upgrade — you already have this file',
      });
}

/**
 * Artist name -> image URL.
 *
 * Library photos (shipped alongside the tracks, covering every wishlist artist)
 * seed the map; curated watchlist photos override where present. Order matters
 * — the watchlist photo is the better picture when it exists.
 */
export function buildArtistImageMap(
  trackResponses: { artist_images?: Record<string, string> }[],
  watchlistArtists: { artist_name?: string | null; image_url?: string | null }[],
): Map<string, string> {
  const map = new Map<string, string>();
  for (const res of trackResponses) {
    for (const [name, url] of Object.entries(res.artist_images ?? {})) {
      if (name && url) map.set(name.toLowerCase(), url);
    }
  }
  for (const artist of watchlistArtists) {
    if (artist.artist_name && artist.image_url) {
      map.set(artist.artist_name.toLowerCase(), artist.image_url);
    }
  }
  return map;
}

/**
 * Artist name -> CDN photo, for the artists whose primary URL is the local
 * artwork endpoint.
 *
 * Kept as a SECOND map rather than folded into the first: the primary map is
 * what everything already reads, and a curated watchlist photo must keep
 * overriding it. This one is consulted only when the primary URL fails to
 * load, which for a Library-v2 artist means the local build is still cold.
 */
export function buildArtistImageFallbackMap(
  trackResponses: { artist_images_fallback?: Record<string, string> }[],
): Map<string, string> {
  const map = new Map<string, string>();
  for (const res of trackResponses) {
    for (const [name, url] of Object.entries(res.artist_images_fallback ?? {})) {
      if (name && url) map.set(name.toLowerCase(), url);
    }
  }
  return map;
}

/**
 * Group parsed tracks into artist orbs, busiest first.
 *
 * Album tracks nest under their album, filed under the album's artist;
 * singles hang off the track's artist directly.
 * Insertion order is preserved inside each artist so albums appear in the order
 * the API returned them.
 */
export function groupWishlistArtists(
  albumTracks: ParsedWishlistTrack[],
  singleTracks: ParsedWishlistTrack[],
): WishlistArtistGroup[] {
  const byArtist = new Map<
    string,
    { albums: Map<string, WishlistAlbumAcc>; singles: ParsedWishlistTrack[] }
  >();

  const ensure = (artist: string) => {
    let entry = byArtist.get(artist);
    if (!entry) {
      entry = { albums: new Map(), singles: [] };
      byArtist.set(artist, entry);
    }
    return entry;
  };

  for (const track of albumTracks) {
    const entry = ensure(track.albumArtist || track.artist);
    let album = entry.albums.get(track.album);
    if (!album) {
      album = { image: track.image, imageFallback: track.imageFallback ?? '', tracks: [] };
      entry.albums.set(track.album, album);
    }
    album.tracks.push(track);
  }
  for (const track of singleTracks) {
    ensure(track.artist).singles.push(track);
  }

  const groups: WishlistArtistGroup[] = [...byArtist.entries()].map(([name, entry]) => {
    const albums = [...entry.albums.entries()].map(([albumName, acc]) => ({
      name: albumName,
      image: acc.image,
      imageFallback: acc.imageFallback,
      tracks: acc.tracks,
    }));
    const total =
      albums.reduce((sum, album) => sum + album.tracks.length, 0) + entry.singles.length;
    const failingCount =
      albums.reduce((sum, album) => sum + album.tracks.filter((t) => t.failing).length, 0) +
      entry.singles.filter((t) => t.failing).length;
    return { name, albums, singles: entry.singles, total, failingCount };
  });

  // Busiest artist first. Stable for equal counts because Array#sort is stable,
  // so insertion order (API order) breaks ties.
  return groups.sort((a, b) => b.total - a.total);
}

interface WishlistAlbumAcc {
  image: string;
  imageFallback: string;
  tracks: ParsedWishlistTrack[];
}

/** Deterministic hue per artist name, so an orb keeps its colour across loads. */
export function artistHue(name: string): number {
  let hash = 0;
  for (let i = 0; i < name.length; i++) {
    hash = name.charCodeAt(i) + ((hash << 5) - hash);
  }
  return Math.abs(hash) % 360;
}

/** Orb size band. Thresholds are the vanilla ones: 10+ large, 4+ medium. */
export function orbSizeClass(total: number): 'orb-lg' | 'orb-md' | 'orb-sm' {
  if (total >= 10) return 'orb-lg';
  if (total >= 4) return 'orb-md';
  return 'orb-sm';
}

/**
 * The orb's picture: curated artist photo first, then any album cover, then a
 * single's cover. Empty means render the initials instead.
 */
export function orbImage(group: WishlistArtistGroup, artistImages: Map<string, string>): string {
  const curated = artistImages.get(group.name.toLowerCase());
  if (curated) return curated;
  for (const album of group.albums) {
    if (album.image) return album.image;
  }
  return group.singles.find((single) => single.image)?.image || '';
}

/**
 * What to paint if `orbImage`'s pick fails to load.
 *
 * Mirrors `orbImage`'s own precedence so the fallback belongs to the same
 * subject: an artist photo falls back to that artist's CDN photo, an orb
 * standing in with a cover falls back to that cover's CDN url.
 */
export function orbImageFallback(
  group: WishlistArtistGroup,
  artistImages: Map<string, string>,
  artistFallbacks: Map<string, string>,
): string {
  const key = group.name.toLowerCase();
  if (artistImages.get(key)) return artistFallbacks.get(key) || '';
  for (const album of group.albums) {
    if (album.image) return album.imageFallback;
  }
  return group.singles.find((single) => single.image)?.imageFallback || '';
}

/**
 * Album covers orbiting the orb — up to 6, albums before singles.
 *
 * Fewer than 3 renders nothing: a ring of one or two looks like a mistake
 * rather than a ring, which is why the vanilla code gated on it.
 */
export function orbRingCovers(group: WishlistArtistGroup): string[] {
  const covers: string[] = [];
  for (const album of group.albums) {
    if (album.image && covers.length < 6) covers.push(album.image);
  }
  for (const single of group.singles) {
    if (single.image && covers.length < 6) covers.push(single.image);
  }
  return covers.length >= 3 ? covers : [];
}

/** Staggered entry animation, capped so a big wishlist still finishes promptly. */
export function orbAnimationDelay(index: number): number {
  return Math.min(index * 60, 800);
}

/** Tooltip text for a failing badge. */
export function failingTitle(track: ParsedWishlistTrack): string {
  let text = i18nT('wishlist.helpers.failedAttempts', {
    count: track.retry,
    defaultValue_one: '{{count}} failed attempt',
    defaultValue_other: '{{count}} failed attempts',
  });
  if (track.lastTried) {
    text += i18nT('wishlist.helpers.lastTriedSuffix', {
      defaultValue: ' · last tried {{when}}',
      when: track.lastTried,
    });
  }
  if (track.failReason) text += `\n${track.failReason}`;
  return text;
}

/** "12 tracks" / "1 track". */
export function trackCountLabel(count: number): string {
  return i18nT('wishlist.helpers.trackCount', {
    count,
    defaultValue: '{{count}} tracks',
    defaultValue_one: '{{count}} track',
    defaultValue_other: '{{count}} tracks',
  });
}

/**
 * Apply the search box and the Failing-only chip.
 *
 * Matches the artist name OR any of its album names, which is what the vanilla
 * filter intended. It queried `.wl-satellite` for album names, but f59c56438
 * renamed that markup to `.wl-album-tile` and never updated the selector, so
 * the album branch silently matched nothing from that commit onward. Restored
 * here — searching "geogaddi" finds the artist holding it again.
 */
export function filterWishlistGroups(
  groups: WishlistArtistGroup[],
  query: string,
  failingOnly: boolean,
): WishlistArtistGroup[] {
  const needle = query.toLowerCase().trim();
  return groups.filter((group) => {
    if (failingOnly && group.failingCount === 0) return false;
    if (!needle) return true;
    if (group.name.toLowerCase().includes(needle)) return true;
    return group.albums.some((album) => album.name.toLowerCase().includes(needle));
  });
}

/**
 * what's keeping a track off the shelf. only failing tracks get a trouble
 * kind, everything else is still hunting. failure_reason also carries the
 * reason a track was ADDED (watchlist scan, quality upgrade), so anything
 * that isn't a known post-download rejection or a no-match lands in
 * 'failed' rather than being read as the cause.
 */
export type WishlistTrouble = 'rejected' | 'notfound' | 'failed' | 'hunting';

/** worst first. the order zones render in and the order an artist is filed by. */
export const TROUBLE_ORDER: WishlistTrouble[] = ['rejected', 'notfound', 'failed', 'hunting'];

const REJECTED =
  /^(file integrity check failed|acoustid verification failed|post-processing failed)|quarantin/i;

export function troubleKind(track: ParsedWishlistTrack): WishlistTrouble {
  if (!track.failing) return 'hunting';
  const reason = track.failReason.trim();
  if (REJECTED.test(reason)) return 'rejected';
  if (/^no matching track found/i.test(reason)) return 'notfound';
  return 'failed';
}

export function groupTracks(group: WishlistArtistGroup): ParsedWishlistTrack[] {
  return [...group.albums.flatMap((album) => album.tracks), ...group.singles];
}

/** the artist is filed under its worst track. */
export function groupTrouble(group: WishlistArtistGroup): WishlistTrouble {
  let worst = TROUBLE_ORDER.length - 1;
  for (const track of groupTracks(group)) {
    worst = Math.min(worst, TROUBLE_ORDER.indexOf(troubleKind(track)));
  }
  return TROUBLE_ORDER[worst];
}

export interface WishlistZone {
  kind: WishlistTrouble;
  title: string;
  /** "3 artists · the file came in bad" */
  sub: string;
  groups: WishlistArtistGroup[];
  /** every failing track id in the zone, for its retry button. */
  stuckIds: string[];
}

/** a zone's heading. a switch of literal calls so the words follow the language. */
function zoneTitle(kind: WishlistTrouble): string {
  switch (kind) {
    case 'rejected':
      return i18nT('wishlist.helpers.zoneRejectedTitle', {
        defaultValue: 'Downloaded, then rejected',
      });
    case 'notfound':
      return i18nT('wishlist.helpers.zoneNotFoundTitle', { defaultValue: 'No match found' });
    case 'failed':
      return i18nT('wishlist.helpers.zoneFailedTitle', {
        defaultValue: 'Download keeps failing',
      });
    default:
      return i18nT('wishlist.common.stillHunting', { defaultValue: 'Still hunting' });
  }
}

/** what the zone's sub line says after the artist count. */
function zoneSub(kind: WishlistTrouble): string {
  switch (kind) {
    case 'rejected':
      return i18nT('wishlist.helpers.zoneRejectedSub', {
        defaultValue: 'the file came in bad',
      });
    case 'notfound':
      return i18nT('wishlist.helpers.zoneNotFoundSub', {
        defaultValue: 'nothing on your sources yet',
      });
    case 'failed':
      return i18nT('wishlist.helpers.zoneFailedSub', {
        defaultValue: 'still retrying on the backoff',
      });
    default:
      return i18nT('wishlist.helpers.zoneHuntingSub', {
        defaultValue: 'in line for the next pass',
      });
  }
}

/**
 * split artists into zones by what's wrong. keeps the incoming order inside
 * each zone, so the page's sort still decides who comes first. empty zones
 * are dropped.
 */
export function wishlistZones(groups: WishlistArtistGroup[]): WishlistZone[] {
  const buckets = new Map<WishlistTrouble, WishlistArtistGroup[]>();
  for (const group of groups) {
    const kind = groupTrouble(group);
    const list = buckets.get(kind) ?? [];
    list.push(group);
    buckets.set(kind, list);
  }
  return TROUBLE_ORDER.filter((kind) => buckets.has(kind)).map((kind) => {
    const zoneGroups = buckets.get(kind)!;
    const count = zoneGroups.length;
    return {
      kind,
      title: zoneTitle(kind),
      sub: i18nT('wishlist.helpers.zoneSub', {
        count,
        detail: zoneSub(kind),
        defaultValue_one: '{{count}} artist · {{detail}}',
        defaultValue_other: '{{count}} artists · {{detail}}',
      }),
      groups: zoneGroups,
      stuckIds: zoneGroups.flatMap((g) =>
        groupTracks(g)
          .filter((t) => t.failing)
          .map((t) => t.id),
      ),
    };
  });
}

/** sqlite stamps are bare utc. "today", "yesterday", else "Oct 17". */
export function shortStamp(value: string, now: number = Date.now()): string {
  const ms = parseStamp(value);
  if (ms === null) return '';
  const day = (t: number) => new Date(t).toDateString();
  if (day(ms) === day(now)) {
    return i18nT('wishlist.helpers.today', { defaultValue: 'today' });
  }
  if (day(ms) === day(now - 86_400_000)) {
    return i18nT('wishlist.helpers.yesterday', { defaultValue: 'yesterday' });
  }
  const sameYear = new Date(ms).getFullYear() === new Date(now).getFullYear();
  return new Date(ms).toLocaleDateString(dateLocale(), {
    month: 'short',
    day: 'numeric',
    ...(sameYear ? {} : { year: 'numeric' }),
  });
}

function clock(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(Math.round(seconds % 60)).padStart(2, '0')}`;
}

function clip(text: string, max = 160): string {
  return text.length > max ? `${text.slice(0, max - 1).trimEnd()}…` : text;
}

/** what went wrong, in words a person would use. */
export function describeTrouble(track: ParsedWishlistTrack): {
  kind: WishlistTrouble;
  headline: string;
  detail: string;
} {
  const kind = troubleKind(track);
  const reason = track.failReason.trim();
  const after = reason.replace(/^[^:]*:\s*/, '');

  if (kind === 'hunting') {
    const last = shortStamp(track.lastTried);
    return {
      kind,
      headline: i18nT('wishlist.common.waiting', { defaultValue: 'Waiting' }),
      detail:
        track.retry > 0
          ? last
            ? i18nT('wishlist.helpers.triedCountLast', {
                count: track.retry,
                when: last,
                defaultValue: 'Tried {{count}}×, last {{when}}',
              })
            : i18nT('wishlist.helpers.triedCount', {
                count: track.retry,
                defaultValue: 'Tried {{count}}×',
              })
          : i18nT('wishlist.helpers.notTriedYet', { defaultValue: 'Not tried yet' }),
    };
  }
  if (kind === 'notfound') {
    return {
      kind,
      headline: zoneTitle(kind),
      detail: i18nT('wishlist.helpers.notFoundDetail', {
        defaultValue: 'None of your sources had a match yet.',
      }),
    };
  }
  if (kind === 'failed') {
    return {
      kind,
      headline: zoneTitle(kind),
      detail: reason
        ? clip(
            i18nT('wishlist.helpers.lastNote', {
              defaultValue: 'Last note: {{reason}}',
              reason,
            }),
          )
        : i18nT('wishlist.helpers.noReasonRecorded', {
            defaultValue: 'No reason was recorded.',
          }),
    };
  }

  if (/^file integrity/i.test(reason)) {
    const partial = /only ~?(\d+)s actually decodes of a (\d+)s/i.exec(reason);
    return {
      kind,
      headline: i18nT('wishlist.helpers.integrityHeadline', {
        defaultValue: 'Downloaded, then thrown out',
      }),
      detail: partial
        ? i18nT('wishlist.helpers.integrityPartial', {
            defaultValue:
              'Only ~{{seconds}}s of {{length}} actually played. A preview clip or a broken download, so the integrity check threw it out.',
            seconds: partial[1],
            length: clock(Number(partial[2])),
          })
        : clip(
            i18nT('wishlist.helpers.integrityFailed', {
              defaultValue: 'The file failed the integrity check: {{error}}',
              error: after,
            }),
          ),
    };
  }
  if (/^acoustid/i.test(reason)) {
    const heard = /mismatch:\s*'(.+?)' by '(.+?)'/i.exec(reason);
    return {
      kind,
      headline: i18nT('wishlist.helpers.acoustidHeadline', {
        defaultValue: 'The wrong song came back',
      }),
      detail: heard
        ? clip(
            i18nT('wishlist.helpers.acoustidHeard', {
              defaultValue:
                'The audio fingerprint says it was "{{heard}}" by {{artist}}, not this track.',
              heard: heard[1],
              artist: heard[2],
            }),
          )
        : i18nT('wishlist.helpers.acoustidNoMatch', {
            defaultValue: "The audio fingerprint didn't match this track.",
          }),
    };
  }
  if (/^post-processing/i.test(reason)) {
    return {
      kind,
      headline: i18nT('wishlist.helpers.saveHeadline', {
        defaultValue: 'Downloaded, then failed to save',
      }),
      detail: /winerror 3|cannot find the path/i.test(reason)
        ? i18nT('wishlist.helpers.saveNoFolder', {
            defaultValue: 'The file came in, but its folder could not be created on disk.',
          })
        : clip(
            i18nT('wishlist.helpers.saveFailed', {
              defaultValue: 'The file came in, but saving it failed: {{error}}',
              error: after,
            }),
          ),
    };
  }
  return {
    kind,
    headline: i18nT('wishlist.helpers.quarantineHeadline', {
      defaultValue: 'Downloaded, then quarantined',
    }),
    detail: clip(reason),
  };
}

/** the quiet line under an orb. */
export function orbMeta(group: WishlistArtistGroup): string {
  const stuck = groupTracks(group).filter((t) => t.failing);
  if (stuck.length === 0) return trackCountLabel(group.total);
  const latest = stuck.reduce(
    (best, t) => ((parseStamp(t.lastTried) ?? 0) > (parseStamp(best.lastTried) ?? 0) ? t : best),
    stuck[0],
  );
  const when = shortStamp(latest.lastTried);
  const head =
    group.total === 1
      ? i18nT('wishlist.helpers.orbMetaTries', {
          count: stuck[0].retry,
          defaultValue: '{{count}} tries',
        })
      : i18nT('wishlist.helpers.orbMetaStuck', {
          count: stuck.length,
          stuck: stuck.length,
          total: group.total,
          defaultValue: '{{stuck}} of {{total}} stuck',
        });
  return when ? `${head} · ${when}` : head;
}
