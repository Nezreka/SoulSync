/**
 * Client for /api/player/up-next and /api/player/video-playlists.
 */

import { apiClient, readJson } from '@/app/api-client';

import type { PlayItem } from '../-engine/types';

import { youtubeItems } from './play-items';

export interface VideoPlaylistEntry {
  id?: number;
  position?: number;
  item_type: 'movie' | 'episode' | 'youtube' | 'home';
  item_id: string;
  title: string;
  subtitle?: string;
  artwork?: string | null;
  duration_s?: number;
  parent_id?: string | null;
  /** youtube: the channel's name */
  parent_title?: string | null;
}

export interface VideoPlaylistSummary {
  id: number;
  name: string;
  description: string;
  item_count: number;
  total_duration_s: number;
  cover_artwork?: string | null;
  updated_at: number;
}

export interface VideoPlaylistDetail extends VideoPlaylistSummary {
  items: VideoPlaylistEntry[];
}

export function entryToPlayItem(e: VideoPlaylistEntry): PlayItem {
  return {
    type: e.item_type,
    id: String(e.item_id),
    title: e.title || 'Untitled',
    subtitle: e.subtitle || undefined,
    artwork: e.artwork ?? null,
    duration: e.duration_s || undefined,
    parentId: e.parent_id ?? undefined,
  };
}

/** the kinds that play on into the next one by themselves */
export type UpNextType = 'movie' | 'episode' | 'youtube';

/**
 * what a play asks the server to follow with, or null. one title played on
 * its own does; a queue someone picked (a playlist, play all, shuffle) or a
 * guide channel already says what's next.
 */
export function upNextFor(
  items: readonly PlayItem[],
  live?: boolean,
): { type: UpNextType; id: string } | null {
  if (live || items.length !== 1) return null;
  const first = items[0];
  if (first.type !== 'episode' && first.type !== 'movie' && first.type !== 'youtube') return null;
  return { type: first.type, id: String(first.id) };
}

/** a youtube up-next row as the same item a channel page plays */
function upNextItem(e: VideoPlaylistEntry): PlayItem {
  if (e.item_type !== 'youtube') return entryToPlayItem(e);
  return youtubeItems([
    {
      id: String(e.item_id),
      title: e.title || 'Untitled',
      channel_id: e.parent_id ?? null,
      channel_title: e.parent_title ?? e.subtitle ?? null,
      thumbnail: e.artwork ?? '',
      duration_seconds: e.duration_s || null,
      published_at: null,
      views: null,
      downloaded: true,
    },
  ])[0];
}

export async function fetchUpNext(
  itemType: UpNextType,
  itemId: string,
): Promise<{ reason: string; label?: string; items: PlayItem[] }> {
  const res = await readJson<{
    success?: boolean;
    reason?: string;
    label?: string;
    items?: VideoPlaylistEntry[];
  }>(apiClient.get(`player/up-next/${encodeURIComponent(itemType)}/${encodeURIComponent(itemId)}`));
  return {
    reason: res.reason ?? 'none',
    label: res.label,
    items: (res.items ?? []).map(upNextItem),
  };
}

export async function fetchVideoPlaylists(): Promise<VideoPlaylistSummary[]> {
  const res = await readJson<{ success?: boolean; playlists?: VideoPlaylistSummary[] }>(
    apiClient.get('player/video-playlists'),
  );
  return res.playlists ?? [];
}

export async function fetchVideoPlaylist(id: number): Promise<VideoPlaylistDetail | null> {
  const res = await readJson<{ success?: boolean; playlist?: VideoPlaylistDetail }>(
    apiClient.get(`player/video-playlists/${id}`),
  );
  return res.playlist ?? null;
}

export async function createVideoPlaylist(
  name: string,
  description = '',
  items?: VideoPlaylistEntry[],
): Promise<VideoPlaylistDetail | null> {
  const res = await readJson<{ success?: boolean; playlist?: VideoPlaylistDetail }>(
    apiClient.post('player/video-playlists', { json: { name, description, items } }),
  );
  return res.playlist ?? null;
}

export async function deleteVideoPlaylist(id: number): Promise<void> {
  await apiClient.delete(`player/video-playlists/${id}`);
}

export async function addVideoPlaylistItem(
  playlistId: number,
  item: VideoPlaylistEntry,
): Promise<void> {
  await apiClient.post(`player/video-playlists/${playlistId}/items`, { json: item });
}

export async function removeVideoPlaylistItem(playlistId: number, entryId: number): Promise<void> {
  await apiClient.delete(`player/video-playlists/${playlistId}/items/${entryId}`);
}
