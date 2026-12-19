import type {
  MediaRequest,
  MusicRequestList,
  MusicRequestRow,
  MusicRequestStatus,
  MusicVideoRequest,
  RequestEnrichmentFields,
  RequestHistoryEvent,
  RequestItem,
  RequestQuota,
  RequestTab,
} from './-requests.types';

export const REQUEST_TABS: ReadonlyArray<{ id: RequestTab; label: string }> = [
  { id: 'waiting', label: 'Waiting' },
  // approved, waiting for a release pick (#2199): deciders only, see showPickTab
  { id: 'pick', label: 'Pick a release' },
  { id: 'on-the-way', label: 'On the way' },
  { id: 'available', label: 'Available' },
  { id: 'declined', label: 'Declined' },
  { id: 'all', label: 'All' },
];

function isVideoRow(
  row: MusicRequestRow | MusicVideoRequest | MediaRequest,
): row is MusicVideoRequest {
  return 'video_id' in row;
}

function isMediaRow(row: MusicRequestRow | MusicVideoRequest | MediaRequest): row is MediaRequest {
  return 'item_key' in row;
}

/** a video or an audiobook / episode ask: one stored row */
function storedOf(item: RequestItem): MusicVideoRequest | MediaRequest | null {
  if (item.source === 'video-pending' || item.source === 'video-history') return item.video;
  if (item.source === 'media-pending' || item.source === 'media-history') return item.media;
  return null;
}

// waiting asks first, then the history newest first. videos merge into the
// same two blocks: track groups keep their server order, video pendings sort
// newest-first after them, and both histories interleave by resolved_at.
export function buildRequestItems(list: MusicRequestList): RequestItem[] {
  const pending: RequestItem[] = list.pending.map((group) => ({
    source: 'pending',
    status: 'pending',
    group,
  }));
  // videos have no wishlist to derive a pending queue from, so pending video
  // asks arrive as stored rows
  const pendingVideos: RequestItem[] = [...list.pendingVideos]
    .sort((a, b) => String(b.created_at || '').localeCompare(String(a.created_at || '')))
    .map(
      (video): RequestItem =>
        video.status === 'pending'
          ? { source: 'video-pending', status: 'pending', video }
          : { source: 'video-history', status: video.status, video },
    );
  // audiobook and episode asks (#2188) wait beside the videos
  const pendingMedia: RequestItem[] = [...(list.pendingMedia ?? [])]
    .sort((a, b) => String(b.created_at || '').localeCompare(String(a.created_at || '')))
    .map(
      (media): RequestItem =>
        media.status === 'pending'
          ? { source: 'media-pending', status: 'pending', media }
          : { source: 'media-history', status: media.status, media },
    );
  const history: RequestItem[] = [
    ...list.history,
    ...list.videoHistory,
    ...(list.mediaHistory ?? []),
  ]
    .sort((a, b) => String(b.resolved_at || '').localeCompare(String(a.resolved_at || '')))
    .map((row): RequestItem => {
      if (isMediaRow(row)) {
        return row.status === 'pending'
          ? { source: 'media-pending', status: 'pending', media: row }
          : { source: 'media-history', status: row.status, media: row };
      }
      if (isVideoRow(row)) {
        return row.status === 'pending'
          ? { source: 'video-pending', status: 'pending', video: row }
          : { source: 'video-history', status: row.status, video: row };
      }
      return { source: 'history', status: row.status, row };
    });
  return [...pending, ...pendingVideos, ...pendingMedia, ...history];
}

const TAB_STATUSES: Record<Exclude<RequestTab, 'all' | 'pick'>, MusicRequestStatus[]> = {
  waiting: ['pending'],
  // approved, and approved but waiting for a release to be picked (#2199)
  'on-the-way': ['approved', 'awaiting_selection'],
  available: ['available'],
  declined: ['declined'],
};

// videos share the same status strings, so they land in the right tabs as-is.
// the pick tab is its own queue (pick-queue.tsx), never these rows
export function filterRequestItems(items: RequestItem[], tab: RequestTab): RequestItem[] {
  if (tab === 'all') return items;
  if (tab === 'pick') return [];
  const statuses = TAB_STATUSES[tab];
  return items.filter((item) => statuses.includes(item.status));
}

/** the pick tab is for the people who may pick, and only once there is
 *  something to pick or a kind is set to be picked by hand */
export function showPickTab(decider: boolean, waitingForPick: number, anyManual: boolean): boolean {
  return decider && (waitingForPick > 0 || anyManual);
}

export function countForTab(items: RequestItem[], tab: RequestTab): number {
  return filterRequestItems(items, tab).length;
}

/** "Waiting · 3" for the tabs that are worth a number, plain label otherwise. */
export function tabLabel(tab: { id: RequestTab; label: string }, count: number): string {
  if ((tab.id === 'waiting' || tab.id === 'on-the-way' || tab.id === 'pick') && count > 0) {
    return `${tab.label} · ${count}`;
  }
  return tab.label;
}

export function statusText(item: RequestItem): string {
  switch (item.status) {
    case 'pending':
      return 'Waiting';
    case 'approved':
      return 'On the way';
    case 'awaiting_selection':
      return 'Approved, waiting for a release to be picked';
    case 'available':
      return 'In your library';
    case 'declined':
      return 'Declined';
    case 'removed':
      return 'Removed before it arrived';
  }
}

export function itemKey(item: RequestItem): string {
  if (item.source === 'video-pending' || item.source === 'video-history') {
    return `v:${item.video.id}`;
  }
  if (item.source === 'media-pending' || item.source === 'media-history') {
    return `m:${item.media.id}`;
  }
  return item.source === 'pending'
    ? `p:${item.group.profile_id}:${item.group.key}`
    : `h:${item.row.id}`;
}

export function itemTitle(item: RequestItem): string {
  const stored = storedOf(item);
  if (stored) return stored.title || 'Untitled';
  if (item.source !== 'pending' && item.source !== 'history') return 'Untitled';
  return (item.source === 'pending' ? item.group.title : item.row.title) || 'Untitled';
}

export type RequestItemKind =
  | 'album'
  | 'track'
  | 'playlist'
  | 'video'
  | 'audiobook'
  | 'podcast'
  | 'game';

export function itemKind(item: RequestItem): RequestItemKind {
  if (item.source === 'video-pending' || item.source === 'video-history') return 'video';
  if (item.source === 'media-pending' || item.source === 'media-history') return item.media.kind;
  return item.source === 'pending' ? item.group.kind : item.row.kind;
}

/** the word on a row's kind pill */
export function kindLabel(kind: RequestItemKind): string {
  return {
    album: 'Album',
    track: 'Track',
    playlist: 'Playlist',
    video: 'Music video',
    audiobook: 'Audiobook',
    podcast: 'Podcast episode',
    game: 'Game',
  }[kind];
}

export function itemImage(item: RequestItem): string {
  if (item.source === 'video-pending' || item.source === 'video-history') {
    return item.video.thumbnail_url || '';
  }
  if (item.source === 'media-pending' || item.source === 'media-history') {
    return item.media.image_url || '';
  }
  return (item.source === 'pending' ? item.group.image_url : item.row.image_url) || '';
}

export function itemTracks(item: RequestItem) {
  if (item.source !== 'pending' && item.source !== 'history') return [];
  return item.source === 'pending' ? item.group.tracks : item.row.tracks;
}

/**
 * artist · 12 tracks for albums, artist · album for a lone track,
 * channel · Music video for videos.
 */
export function subLine(item: RequestItem): string {
  if (item.source === 'video-pending' || item.source === 'video-history') {
    const channel = item.video.channel;
    return channel ? `${channel} · Music video` : 'Music video';
  }
  if (item.source === 'media-pending' || item.source === 'media-history') {
    return item.media.subtitle || '';
  }
  const artist = item.source === 'pending' ? item.group.artist : item.row.artist;
  const count =
    item.source === 'pending'
      ? item.group.track_count || item.group.tracks.length
      : item.row.track_count || item.row.tracks.length;
  const bits: string[] = [];
  if (artist) bits.push(artist);
  if (itemKind(item) === 'playlist') {
    // a playlist is many artists: the line says how much was asked for
    if (count) bits.push(`${count} song${count === 1 ? '' : 's'} from this playlist`);
  } else if (itemKind(item) === 'album') {
    if (count) bits.push(`${count} track${count === 1 ? '' : 's'}`);
  } else if (
    item.source === 'pending' &&
    item.group.album &&
    item.group.album !== item.group.title
  ) {
    bits.push(item.group.album);
  }
  return bits.join(' · ');
}

/** whose request this is */
export function itemOwner(item: RequestItem): number {
  if (item.source === 'pending') return Number(item.group.profile_id);
  if (item.source === 'history') return Number(item.row.profile_id);
  if (item.source === 'media-pending' || item.source === 'media-history') {
    return Number(item.media.profile_id);
  }
  return Number(item.video.profile_id);
}

/** may this viewer approve or decline it (#2166): admins any, moderators
 *  anyone's but their own, everyone else none */
export function canAnswer(
  item: RequestItem,
  rights: { isAdmin: boolean; moderate: boolean },
  viewerId: number,
): boolean {
  if (item.status !== 'pending') return false;
  if (rights.isAdmin) return true;
  return rights.moderate && itemOwner(item) !== viewerId;
}

/**
 * "Kim asked · 2 days ago" for someone who sees everyone's (admins, and
 * members with see-everyone's-requests), "You asked · 2 days ago" for your
 * own. viewerId turns the viewer's own rows back into "You".
 */
export function whoAsked(
  item: RequestItem,
  showNames: boolean,
  now = Date.now(),
  viewerId?: number,
): string {
  const name =
    item.source === 'pending'
      ? item.group.requester_name
      : item.source === 'history'
        ? item.row.requester_name
        : storedOf(item)?.requester_name;
  const mine = viewerId != null && itemOwner(item) === viewerId;
  const who = showNames && !mine ? name || 'Someone' : 'You';
  const when =
    item.source === 'pending'
      ? item.group.created_at
      : item.source === 'history'
        ? item.row.resolved_at
        : item.status === 'pending'
          ? storedOf(item)?.created_at
          : storedOf(item)?.resolved_at;
  const ago = relativeTime(when, now);
  if (item.status === 'pending') {
    return ago ? `${who} asked · ${ago}` : `${who} asked`;
  }
  return ago ? `${who} asked · decided ${ago}` : `${who} asked`;
}

// sqlite hands back "YYYY-MM-DD HH:MM:SS" in utc with no zone
export function parseServerTime(value: string | null | undefined): number | null {
  if (!value) return null;
  const text = String(value).trim();
  const iso = /[zZ]|[+-]\d\d:?\d\d$/.test(text) ? text : `${text.replace(' ', 'T')}Z`;
  const ms = Date.parse(iso);
  return Number.isFinite(ms) ? ms : null;
}

export function relativeTime(value: string | null | undefined, now = Date.now()): string {
  const ms = parseServerTime(value);
  if (ms == null) return '';
  const secs = Math.max(0, Math.round((now - ms) / 1000));
  if (secs < 60) return 'just now';
  const mins = Math.round(secs / 60);
  if (mins < 60) return `${mins} min ago`;
  const hours = Math.round(mins / 60);
  if (hours < 24) return `${hours} hour${hours === 1 ? '' : 's'} ago`;
  const days = Math.round(hours / 24);
  if (days < 30) return `${days} day${days === 1 ? '' : 's'} ago`;
  const months = Math.round(days / 30);
  if (months < 12) return `${months} month${months === 1 ? '' : 's'} ago`;
  const years = Math.round(months / 12);
  return `${years} year${years === 1 ? '' : 's'} ago`;
}

export function exactTime(value: string | null | undefined): string {
  const ms = parseServerTime(value);
  if (ms == null) return '';
  try {
    return new Date(ms).toLocaleString(undefined, {
      year: 'numeric',
      month: 'short',
      day: 'numeric',
      hour: 'numeric',
      minute: '2-digit',
    });
  } catch {
    return new Date(ms).toISOString();
  }
}

export type RequestSortKey =
  | 'requested_desc'
  | 'requested_asc'
  | 'modified_desc'
  | 'requester_asc'
  | 'status_asc';

export interface RequestFilters {
  requester: string;
  kind: string;
  library: string;
  quality: string;
}

export function itemMeta(item: RequestItem): RequestEnrichmentFields & {
  requester_name?: string | null;
  created_at?: string | null;
  resolved_at?: string | null;
  available_at?: string | null;
  admin_response?: string | null;
} {
  if (item.source === 'pending') return item.group;
  if (item.source === 'history') return item.row;
  if (item.source === 'media-pending' || item.source === 'media-history') return item.media;
  return item.video;
}

export function itemTargetLibrary(item: RequestItem): string {
  const m = itemMeta(item);
  if (m.target_library_name) return m.target_library_name;
  const kind = itemKind(item);
  if (kind === 'audiobook') return 'Audiobooks';
  if (kind === 'podcast') return 'Podcasts';
  if (kind === 'game') return 'Games';
  if (kind === 'video') return 'Music Videos';
  return 'Music';
}

export function itemQualityProfile(item: RequestItem): string {
  const m = itemMeta(item);
  if (m.quality_profile_name) return m.quality_profile_name;
  const kind = itemKind(item);
  if (kind === 'video') return 'Video';
  if (kind === 'audiobook' || kind === 'podcast') return 'Audio';
  if (kind === 'game') return 'Verified ROM';
  return 'Default';
}

export function itemSourceLabel(item: RequestItem): string {
  const m = itemMeta(item);
  if (m.source_label) return m.source_label;
  return m.source?.toLowerCase() === 'seerr' ? 'Seerr' : 'SoulSync';
}

export function itemRequesterName(item: RequestItem): string {
  return itemMeta(item).requester_name || 'Someone';
}

export function itemRequestedAt(item: RequestItem): string | null {
  const m = itemMeta(item);
  return m.created_at ?? m.resolved_at ?? null;
}

export function itemLastModifiedAt(item: RequestItem): string | null {
  const m = itemMeta(item);
  return m.last_modified_at ?? m.available_at ?? m.resolved_at ?? null;
}

export function itemHistoryEvents(item: RequestItem): RequestHistoryEvent[] {
  const m = itemMeta(item);
  if (Array.isArray(m.history) && m.history.length > 0) return m.history;
  const events: RequestHistoryEvent[] = [];
  if (m.created_at) {
    events.push({
      event_type: 'submitted',
      actor_id: itemOwner(item),
      actor_name: m.requester_name || 'Someone',
      actor_avatar_url: m.requester_avatar_url,
      actor_avatar_color: m.requester_avatar_color,
      source: m.source || 'soulsync',
      details: null,
      created_at: m.created_at,
    });
  }
  if (
    (item.status === 'approved' ||
      item.status === 'awaiting_selection' ||
      item.status === 'available' ||
      item.status === 'removed') &&
    m.resolved_at
  ) {
    events.push({
      event_type: 'approved',
      actor_name: m.approved_by_name || 'Admin',
      actor_avatar_url: m.approved_by_avatar_url,
      actor_avatar_color: m.approved_by_avatar_color,
      source: 'soulsync',
      details:
        item.status === 'awaiting_selection' ? 'Held for release pick' : (m.admin_response ?? null),
      created_at: m.resolved_at,
    });
  } else if (item.status === 'declined' && m.resolved_at) {
    events.push({
      event_type: 'declined',
      actor_name: m.approved_by_name || 'Admin',
      actor_avatar_url: m.approved_by_avatar_url,
      actor_avatar_color: m.approved_by_avatar_color,
      source: 'soulsync',
      details: m.admin_response ?? null,
      created_at: m.resolved_at,
    });
  }
  if (m.available_at) {
    events.push({
      event_type: 'available',
      actor_name: 'System',
      source: 'system',
      details: `Available in ${itemTargetLibrary(item)}`,
      created_at: m.available_at,
    });
  }
  return events;
}

const STATUS_RANK: Record<MusicRequestStatus, number> = {
  pending: 0,
  awaiting_selection: 1,
  approved: 2,
  available: 3,
  declined: 4,
  removed: 5,
};

export function applyFiltersAndSort(
  items: RequestItem[],
  filters: RequestFilters,
  sort: RequestSortKey,
): RequestItem[] {
  let out = items;
  if (filters.requester) {
    out = out.filter((item) => itemRequesterName(item) === filters.requester);
  }
  if (filters.kind) {
    out = out.filter((item) => itemKind(item) === filters.kind);
  }
  if (filters.library) {
    out = out.filter((item) => itemTargetLibrary(item) === filters.library);
  }
  if (filters.quality) {
    out = out.filter((item) => itemQualityProfile(item) === filters.quality);
  }
  if (sort === 'requested_desc') {
    return [...out].sort(
      (a, b) =>
        (parseServerTime(itemRequestedAt(b)) ?? 0) - (parseServerTime(itemRequestedAt(a)) ?? 0),
    );
  }
  if (sort === 'requested_asc') {
    return [...out].sort(
      (a, b) =>
        (parseServerTime(itemRequestedAt(a)) ?? 0) - (parseServerTime(itemRequestedAt(b)) ?? 0),
    );
  }
  if (sort === 'modified_desc') {
    return [...out].sort(
      (a, b) =>
        (parseServerTime(itemLastModifiedAt(b) ?? itemRequestedAt(b)) ?? 0) -
        (parseServerTime(itemLastModifiedAt(a) ?? itemRequestedAt(a)) ?? 0),
    );
  }
  if (sort === 'requester_asc') {
    return [...out].sort(
      (a, b) =>
        itemRequesterName(a).localeCompare(itemRequesterName(b)) ||
        (parseServerTime(itemRequestedAt(b)) ?? 0) - (parseServerTime(itemRequestedAt(a)) ?? 0),
    );
  }
  if (sort === 'status_asc') {
    return [...out].sort(
      (a, b) =>
        (STATUS_RANK[a.status] ?? 9) - (STATUS_RANK[b.status] ?? 9) ||
        (parseServerTime(itemRequestedAt(b)) ?? 0) - (parseServerTime(itemRequestedAt(a)) ?? 0),
    );
  }
  return out;
}

export function emptyText(tab: RequestTab, isAdmin: boolean, asksFirst: boolean): string {
  if (tab === 'waiting') {
    if (isAdmin) return 'Nothing waiting. When someone asks for something, it lands here.';
    return asksFirst
      ? 'Nothing waiting. Add an album or track to your wishlist and it comes here as a request.'
      : 'Nothing waiting.';
  }
  if (tab === 'on-the-way') return 'Nothing on the way right now.';
  if (tab === 'pick') return 'Nothing waiting for a release pick.';
  if (tab === 'available') return 'Nothing has arrived yet.';
  if (tab === 'declined') return 'Nothing declined.';
  return isAdmin ? 'No requests yet.' : 'You haven’t asked for anything yet.';
}

function quotaSpan(days: number): string {
  if (days === 1) return 'today';
  if (days === 7) return 'this week';
  if (days === 30) return 'this month';
  return `in the last ${days} days`;
}

/** "2 of 3 music requests left this week", or that they're used up. '' with
 *  no limit. this page's limit is music's (movies and TV have their own). */
export function quotaLine(quota: RequestQuota | null | undefined): string {
  if (!quota || quota.limit <= 0) return '';
  const noun = quota.limit === 1 ? 'music request' : 'music requests';
  const span = quotaSpan(quota.days);
  if (quota.remaining <= 0) {
    return quota.limit === 1
      ? `You’ve used your music request ${span}`
      : `You’ve used all ${quota.limit} music requests ${span}`;
  }
  return `${quota.remaining} of ${quota.limit} ${noun} left ${span}`;
}
