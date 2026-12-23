/**
 * user playlists: the ones people make inside soulsync.
 *
 * on the server they are mirrored playlists with source 'soulsync', so rename,
 * delete, identify, sync and auto-sync all go through the mirrored routes.
 * this file is only the parts a mirror never had: make one, and add / remove /
 * reorder its tracks. it lives under features/ because every page with a
 * track on it will call addToUserPlaylist, not just the playlists page.
 */

import { getLanguage, t as i18nT } from '@/i18n';

export const USER_PLAYLIST_SOURCE = 'soulsync';

/** what a page hands over. artist + title is the whole contract; album and
 *  duration help identify pick the right version when the page has them. */
export interface UserPlaylistTrack {
  track_name: string;
  artist_name: string;
  album_name?: string;
  duration_ms?: number;
  image_url?: string | null;
  /** where the page got it (spotify, deezer, …) and that service's id for it.
   *  identify fetches the exact track by it instead of searching. */
  source?: string;
  source_id?: string;
  /** a song picked from the library names its track, never searched again */
  lib2_track_id?: number;
}

/** #2550: a song to add, from the playlist's artists and the ones like them */
export interface SuggestedTrack extends UserPlaylistTrack {
  in_library: boolean;
  /** why it's suggested: "Sounds like Teardrop", "Similar to Air" */
  reason?: string | null;
}

export interface PlaylistSuggestions {
  tracks: SuggestedTrack[];
  based_on: string[];
  from_listening: boolean;
  /** there's another page */
  more: boolean;
}

export async function fetchPlaylistSuggestions(
  playlistId: number,
  page = 0,
): Promise<PlaylistSuggestions> {
  const data = await send<{
    tracks?: SuggestedTrack[];
    based_on?: string[];
    from_listening?: boolean;
    more?: boolean;
  }>(`/api/user-playlists/${playlistId}/suggestions${page ? `?page=${page}` : ''}`);
  return {
    tracks: data.tracks ?? [],
    based_on: data.based_on ?? [],
    from_listening: Boolean(data.from_listening),
    more: Boolean(data.more),
  };
}

export interface FlowOrder {
  /** the playlist's 1-based positions, in the order they flow */
  order: number[];
  /** how many of its songs have been listened to so far */
  analysed: number;
  total: number;
  /** longer than an order can be worked out for */
  too_long: boolean;
}

/** the order a playlist's songs follow each other best in, by sound, key and
 *  tempo. nothing is saved by asking */
export async function fetchFlowOrder(playlistId: number): Promise<FlowOrder> {
  const data = await send<Partial<FlowOrder>>(`/api/mirrored-playlists/${playlistId}/flow-order`);
  return {
    order: data.order ?? [],
    analysed: data.analysed ?? 0,
    total: data.total ?? 0,
    too_long: Boolean(data.too_long),
  };
}

/** puts a saved order back: which position each song is at now, by where it was */
export function undoOrder(order: readonly number[]): number[] {
  const back: number[] = [];
  order.forEach((was, i) => {
    back[was - 1] = i + 1;
  });
  return back;
}

export interface UserPlaylistSummary {
  id: number;
  name: string;
  track_count: number;
  image_url?: string | null;
  /** the collage the playlists page draws when there's no cover of its own. */
  cover_tiles?: string[];
  /** the profile's Liked Songs, pinned first. */
  liked?: boolean;
  /** someone else's playlist you can edit (shared with you) */
  shared?: boolean;
  /** whose it is, when shared */
  owner_name?: string | null;
}

export interface AddTracksResult {
  added: number;
  /** each song that looked already there, and the copy it matched (which can
   *  be spelled differently: "Alright" vs "Alright (Remastered)") */
  duplicates: {
    track_name: string;
    artist_name: string;
    existing_track_name?: string;
    existing_artist_name?: string;
  }[];
  track_count: number;
}

export async function send<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  let data: (T & { error?: string }) | null = null;
  try {
    data = (await response.json()) as T & { error?: string };
  } catch {
    data = null;
  }
  if (!response.ok || !data || data.error) {
    throw new Error(
      data?.error ||
        i18nT('common.playlists.requestFailed', {
          defaultValue: 'Request failed ({{status}})',
          status: response.status,
        }),
    );
  }
  return data;
}

export function json(method: string, body: unknown): RequestInit {
  return {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  };
}

// made once per language: a new one for each of a few thousand rows is most of
// drawing them. the app language picks the month names; English stays US style
let dayFormat: Intl.DateTimeFormat | null = null;
let dayLocale = '';

/** the day a song joined its playlist ("Dec 12, 2026"), stored in utc. nothing
 *  for one from before SoulSync kept it. */
export function addedLabel(addedAt: string | null | undefined): string {
  if (!addedAt) return '';
  const iso = addedAt.trim().replace(' ', 'T');
  const day = new Date(/(?:Z|[+-]\d\d:?\d\d)$/.test(iso) ? iso : `${iso}Z`);
  if (Number.isNaN(day.getTime())) return '';
  return dayFormatter().format(day);
}

function dayFormatter(): Intl.DateTimeFormat {
  const language = getLanguage();
  if (dayFormat && dayLocale === language) return dayFormat;
  const tag = language === 'en' ? 'en-US' : language;
  const options: Intl.DateTimeFormatOptions = {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
  };
  let format = new Intl.DateTimeFormat('en-US', options);
  try {
    // an unknown language tag throws and keeps the US English fallback
    format = new Intl.DateTimeFormat(tag, options);
  } catch {
    // keep the fallback
  }
  dayFormat = format;
  dayLocale = language;
  return format;
}

/** the fixed source id of a profile's Liked Songs (core/playlists/user_playlists). */
export const LIKED_SOURCE_ID = 'liked';

export function isLikedPlaylist(
  row: { source?: string | null; source_playlist_id?: string | null } | null | undefined,
): boolean {
  return row?.source === USER_PLAYLIST_SOURCE && row?.source_playlist_id === LIKED_SOURCE_ID;
}

export function isUserPlaylist(row: { source?: string | null } | null | undefined): boolean {
  return row?.source === USER_PLAYLIST_SOURCE;
}

export async function fetchUserPlaylists(): Promise<UserPlaylistSummary[]> {
  const data = await send<{ playlists: UserPlaylistSummary[] }>('/api/user-playlists');
  return data.playlists ?? [];
}

/** make a playlist, and optionally drop the first tracks in on the same trip. */
export async function createUserPlaylist(
  name: string,
  tracks: readonly UserPlaylistTrack[] = [],
  isRequestList = false,
): Promise<{ id: number } & Partial<AddTracksResult>> {
  return send(
    '/api/user-playlists',
    json('POST', {
      name,
      tracks,
      ...(isRequestList ? { is_request_list: true } : {}),
    }),
  );
}

/** a song already in the playlist comes back in `duplicates` and is not added,
 *  unless allowDuplicates. */
export async function addToUserPlaylist(
  playlistId: number,
  tracks: readonly UserPlaylistTrack[],
  allowDuplicates = false,
): Promise<AddTracksResult> {
  return send(
    `/api/user-playlists/${playlistId}/tracks`,
    json('POST', { tracks, allow_duplicates: allowDuplicates }),
  );
}

/** the picker's untick: drop these songs wherever they sit in the playlist. */
export async function removeSongsFromUserPlaylist(
  playlistId: number,
  tracks: readonly UserPlaylistTrack[],
): Promise<{ removed: number; track_count: number }> {
  return send(`/api/user-playlists/${playlistId}/tracks/remove`, json('POST', { tracks }));
}

/** how many of these songs each of your playlists already has. playlists with
 *  none are left out. */
export interface PlaylistMembership {
  total: number;
  playlists: Record<string, number>;
}

export async function fetchMembership(
  tracks: readonly UserPlaylistTrack[],
): Promise<PlaylistMembership> {
  return send('/api/user-playlists/membership', json('POST', { tracks }));
}

/** heart songs into Liked Songs (made on first use). */
export async function likeSongs(
  tracks: readonly UserPlaylistTrack[],
): Promise<{ id: number; added: number; track_count: number }> {
  return send('/api/user-playlists/liked', json('POST', { tracks }));
}

export async function unlikeSongs(
  tracks: readonly UserPlaylistTrack[],
): Promise<{ id: number | null; removed: number; track_count: number }> {
  return send('/api/user-playlists/liked/remove', json('POST', { tracks }));
}

/** an editable copy of a mirrored playlist in My Playlists; the mirror stays. */
export async function copyMirrorToUserPlaylist(
  mirrorId: number,
  name?: string,
): Promise<{ id: number; name: string }> {
  return send(
    `/api/user-playlists/from-mirror/${mirrorId}`,
    json('POST', name === undefined ? {} : { name }),
  );
}

/** position is 1-based, as the detail payload numbers them. */
export async function removeFromUserPlaylist(
  playlistId: number,
  position: number,
): Promise<{ track_count: number }> {
  return send(`/api/user-playlists/${playlistId}/tracks/${position}`, { method: 'DELETE' });
}

/** every current 1-based position, once each, in the new order. */
export async function reorderUserPlaylist(
  playlistId: number,
  order: readonly number[],
): Promise<void> {
  await send(`/api/user-playlists/${playlistId}/order`, json('PUT', { order }));
}

/** move one item, for drag-to-reorder: the position list after dragging
 *  `from` onto `to` (both 0-based indexes into the current list). */
export function movedOrder(count: number, from: number, to: number): number[] {
  const order = Array.from({ length: count }, (_, i) => i + 1);
  if (from === to || from < 0 || to < 0 || from >= count || to >= count) return order;
  const [item] = order.splice(from, 1);
  order.splice(to, 0, item);
  return order;
}

/** the short blurb under the playlist's name. blank clears it. */
export async function setPlaylistDescription(
  playlistId: number,
  description: string,
): Promise<{ description: string }> {
  return send(`/api/user-playlists/${playlistId}`, json('PATCH', { description }));
}

/** copy the whole playlist under a new id: tracks, cover and description. */
export async function duplicateUserPlaylist(
  playlistId: number,
  name?: string,
): Promise<{ id: number; name: string }> {
  return send(
    `/api/user-playlists/${playlistId}/duplicate`,
    json('POST', name === undefined ? {} : { name }),
  );
}

/** upload a photo; the server re-encodes it to a square webp. */
export async function uploadPlaylistCover(
  playlistId: number,
  file: File,
): Promise<{ image_url: string }> {
  const form = new FormData();
  form.append('file', file);
  return send(`/api/user-playlists/${playlistId}/cover`, { method: 'POST', body: form });
}

/** point the cover at a remote http(s) image. */
export async function setPlaylistCoverUrl(
  playlistId: number,
  imageUrl: string,
): Promise<{ image_url: string }> {
  return send(`/api/user-playlists/${playlistId}/cover`, json('PUT', { image_url: imageUrl }));
}

/** borrow a track's artwork. fromTrack is 1-based, as the detail numbers them. */
export async function setPlaylistCoverFromTrack(
  playlistId: number,
  fromTrack: number,
): Promise<{ image_url: string }> {
  return send(`/api/user-playlists/${playlistId}/cover`, json('PUT', { from_track: fromTrack }));
}

/** back to no cover: the views fall back to track art. */
export async function clearPlaylistCover(playlistId: number): Promise<void> {
  await send(`/api/user-playlists/${playlistId}/cover`, { method: 'DELETE' });
}

// ── sharing (core/playlists/collab.py) ───────────────────────────────────

/** what a profile may do on a playlist. owner: everything; editor: the
 *  songs; viewer: play it. */
export type PlaylistRole = 'owner' | 'editor' | 'viewer';

export interface ProfileFace {
  id: number;
  name: string | null;
  avatar_color?: string | null;
  avatar_url?: string | null;
}

export interface PlaylistMember extends ProfileFace {
  role: 'editor' | 'viewer';
  joined_at?: string;
}

export interface PlaylistActivity {
  actor_id: number | null;
  actor: string | null;
  actor_face?: ProfileFace | null;
  action: string;
  count: number;
  /** "Sam added 3 songs", "You left" */
  text: string;
  at: string;
}

/** the share sheet's payload. candidates and lists_profiles are the owner's only. */
export interface PlaylistSharing {
  me?: number;
  role: PlaylistRole;
  /** why it can't be shared (a mirror, Liked Songs), or null */
  refusal?: string | null;
  owner: ProfileFace;
  members: PlaylistMember[];
  activity: PlaylistActivity[];
  /** false in login mode for a member: they add people by name */
  lists_profiles?: boolean;
  candidates?: ProfileFace[];
}

/** a row's role on it: absent means it's yours (or an admin looking after it) */
export function playlistRole(row: { my_role?: string | null } | null | undefined): PlaylistRole {
  const role = row?.my_role;
  return role === 'editor' || role === 'viewer' ? role : 'owner';
}

/** shared with you by someone else */
export function isSharedWithMe(row: { my_role?: string | null } | null | undefined): boolean {
  return playlistRole(row) !== 'owner';
}

/** a playlist as a list lidarr can follow (core/playlists/lidarr_feed.py) */
export type LidarrFeed =
  | { on: false }
  | {
      on: true;
      /** the link's path, secret included */
      path: string;
      songs: 'missing' | 'all';
      read_at: string | null;
      artists: number;
      /** artists musicbrainz hasn't been asked about yet */
      waiting: number;
      /** credits musicbrainz can't place */
      unknown: string[];
    };

const feedUrl = (playlistId: number) => `/api/mirrored-playlists/${playlistId}/lidarr-feed`;

export async function fetchLidarrFeed(playlistId: number): Promise<LidarrFeed> {
  return send(feedUrl(playlistId));
}

export async function saveLidarrFeed(
  playlistId: number,
  change: { songs?: 'missing' | 'all'; new_link?: true },
): Promise<LidarrFeed> {
  return send(feedUrl(playlistId), json('POST', change));
}

export async function removeLidarrFeed(playlistId: number): Promise<LidarrFeed> {
  return send(feedUrl(playlistId), { method: 'DELETE' });
}

export async function fetchPlaylistSharing(playlistId: number): Promise<PlaylistSharing> {
  return send(`/api/user-playlists/${playlistId}/members`);
}

/** add someone: by id from the list, or by name where the list is private */
export async function addPlaylistMember(
  playlistId: number,
  who: { profile_id: number } | { name: string },
  role: 'editor' | 'viewer',
): Promise<PlaylistSharing> {
  return send(`/api/user-playlists/${playlistId}/members`, json('POST', { ...who, role }));
}

export async function setPlaylistMemberRole(
  playlistId: number,
  profileId: number,
  role: 'editor' | 'viewer',
): Promise<PlaylistSharing> {
  return send(`/api/user-playlists/${playlistId}/members/${profileId}`, json('PATCH', { role }));
}

/** the owner takes someone off; your own id is leaving */
export async function removePlaylistMember(
  playlistId: number,
  profileId: number,
): Promise<PlaylistSharing & { left?: boolean }> {
  return send(`/api/user-playlists/${playlistId}/members/${profileId}`, { method: 'DELETE' });
}

/** "don't count plays from this playlist": plays started from it stay out of
 *  history, stats, taste and scrobbles. works on mirrors too. */
/** #2561: take back what a music app changed on the server copy */
export async function setKeepServerEdits(playlistId: number, on: boolean): Promise<void> {
  await send(
    `/api/mirrored-playlists/${playlistId}/preferences`,
    json('PATCH', { keep_server_edits: on }),
  );
}

/** how many songs this playlist's syncs put on your wishlist */
export async function fetchPlaylistWishlistCount(playlistId: number): Promise<number> {
  const data = await send<{ count?: number }>(`/api/wishlist/from-playlist/${playlistId}`);
  return Number(data.count ?? 0);
}

/** take every song this playlist's syncs put on your wishlist off it */
export async function removePlaylistWishlist(playlistId: number): Promise<number> {
  const data = await send<{ removed?: number }>(`/api/wishlist/from-playlist/${playlistId}`, {
    method: 'POST',
  });
  return Number(data.removed ?? 0);
}

/** in "Sync all playlists" or left out (a mirror identify made starts out) */
export async function setAutoSync(playlistId: number, on: boolean): Promise<void> {
  await send(`/api/mirrored-playlists/${playlistId}/preferences`, json('PATCH', { auto_sync: on }));
}

export async function setPrivatePlays(playlistId: number, on: boolean): Promise<void> {
  await send(
    `/api/mirrored-playlists/${playlistId}/preferences`,
    json('PATCH', { private_plays: on }),
  );
}
