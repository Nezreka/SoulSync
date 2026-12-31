/**
 * what plugins add to the player (api/plugins.py): rows on pages, a page of
 * their own, entries in menus, search results. the player asks once which
 * plugins there are, and as long as there are none no page asks for more.
 */

import { queryOptions, useQuery } from '@tanstack/react-query';

import { apiClient } from '@/app/api-client';
import { currentPlace } from '@/platform/place';
import { usePermNotOff } from '@/platform/shell/my-permissions';

import type { PlayItem } from '../-engine/types';
import type { ContextMenuTarget } from '../-ui/context-menu';
import type { PlayableSong } from './playlists';

import { type QueueItem, toPlayItem } from './queue-items';
import { radioSetOf } from './radio';

export type PluginPlace =
  | 'home'
  | 'artist'
  | 'album'
  | 'playlist'
  | 'explore'
  | 'movies'
  | 'movie'
  | 'shows'
  | 'show';

export type PluginValue = string | number | boolean | string[] | null;

/** one field of a form or of somebody's settings */
export interface PluginField {
  key: string;
  type: 'text' | 'number' | 'switch' | 'secret' | 'choice' | 'tags';
  label: string;
  help?: string;
  default?: PluginValue;
  choices?: string[];
  min?: number;
  max?: number;
  placeholder?: string;
  /** the plugin knows what may be meant while somebody types */
  suggest?: boolean;
  required?: boolean;
  value?: PluginValue;
  is_set?: boolean;
}

export interface PluginAction {
  name: string;
  label: string;
  on: string[];
  confirm: string;
  form: PluginField[];
}

export interface MyPlugin {
  id: string;
  name: string;
  description: string;
  places: PluginPlace[];
  page: boolean;
  search: boolean;
  links: string[];
  actions: PluginAction[];
  settings: boolean;
  /** it's told of this profile's downloads and playlists, or of what it plays */
  hears?: ('events' | 'playing')[];
  /** it puts headings between the songs of an album */
  groups?: boolean;
  /** switched off by this profile, for itself: nothing else of it is here */
  off?: boolean;
  /** where it turns up and what it hears, each with whether this profile wants that */
  spots?: Partial<Record<PluginSpot, boolean>>;
}

export type PluginSpot =
  | PluginPlace
  | 'search'
  | 'actions'
  | 'radio'
  | 'groups'
  | 'events'
  | 'playing';

export interface PluginButton {
  action: string;
  label: string;
  confirm: string;
  form: PluginField[];
  about: unknown;
}

interface ItemBase {
  title: string;
  subtitle: string;
  image: string;
}

export interface PluginSong {
  title: string;
  artist: string;
  album: string;
  duration_ms: number | null;
}

export type PluginSongItem = ItemBase & {
  kind: 'song';
  /** null: it isn't in the library */
  id: number | null;
  song: PluginSong;
  album_id?: number | null;
  artist_id?: number | null;
};

export type PluginItem =
  | PluginSongItem
  /** several songs that are played together: one recording of a work */
  | (ItemBase & { kind: 'set'; songs: PluginSongItem[] })
  /** a playlist the plugin can read, looked at before it's one of yours */
  | (ItemBase & { kind: 'link'; url: string })
  | (ItemBase & { kind: 'album' | 'artist' | 'playlist'; id: number })
  /** here: there is a file to play */
  | (ItemBase & { kind: 'movie' | 'show'; id: number; here: boolean })
  | (ItemBase & { kind: 'episode'; id: number; show_id: number; show: string })
  | (ItemBase & { kind: 'page'; page: string })
  | (ItemBase & { kind: 'url'; url: string })
  | (ItemBase & { kind: 'text' })
  | (ItemBase & { kind: 'action' } & PluginButton);

/** where an item of ours opens. an action has no address */
export function pluginItemHref(item: PluginItem, plugin: string): string | undefined {
  switch (item.kind) {
    case 'album':
    case 'artist':
    case 'playlist':
      return `/player/music/${item.kind}/${item.id}`;
    case 'movie':
      return `/player/movies/${item.id}`;
    case 'show':
      return `/player/tv/${item.id}`;
    case 'episode':
      return `/player/tv/${item.show_id}/episode/${item.id}`;
    case 'page':
      return pluginHref(plugin, item.page);
    default:
      return undefined;
  }
}

export interface PluginFact {
  label: string;
  value: string;
}

export interface PluginSection {
  title: string;
  subtitle: string;
  text: string;
  style: 'cards' | 'list';
  items: PluginItem[];
  buttons: PluginButton[];
  facts?: PluginFact[];
  /** asked on the page itself. its fields have what they start with */
  form?: PluginButton | null;
  plugin: string;
  plugin_name: string;
}

export interface PluginRows {
  sections: PluginSection[];
  /** plugins that need longer: ask again in a moment */
  later: string[];
}

export interface PluginAnswer {
  message: string;
  page: string;
  url: string;
  playlist: number | null;
  refresh: boolean;
  /** played in the player it was pressed in */
  play?: { how: 'now' | 'next' | 'last'; items: QueueItem[] } | null;
}

/** what an answer plays, as this player's queue has it */
export const answerItems = (answer: PluginAnswer): PlayItem[] =>
  (answer.play?.items ?? []).map(toPlayItem);

/** a plugin may take longer than a page does */
const PATIENCE = 20_000;
const LATER_MS = 1_500;
/** a slow one shows up within half a minute or not at all */
const LATER_TIMES = 20;

export const PLUGINS_KEY = ['player', 'plugins'] as const;

export const myPluginsQuery = () =>
  queryOptions({
    queryKey: [...PLUGINS_KEY, 'mine'],
    queryFn: async ({ signal }) =>
      (await apiClient.get('player/plugins', { signal }).json<{ plugins?: MyPlugin[] }>())
        .plugins ?? [],
    staleTime: 5 * 60_000,
    retry: false,
  });

const NONE: MyPlugin[] = [];

/** the plugins this profile has something of. none at a friend's place */
export function useMyPlugins(): MyPlugin[] {
  const may = usePermNotOff('music.plugins') && currentPlace() === null;
  const mine = useQuery({ ...myPluginsQuery(), enabled: may });
  return (may && mine.data) || NONE;
}

/** the one that reads this link. only https, as on the server */
export function readerOf(plugins: MyPlugin[], raw: string): MyPlugin | null {
  const text = raw.trim();
  if (!text.startsWith('https://') || !URL.canParse(text)) return null;
  const host = new URL(text).hostname.toLowerCase();
  return plugins.find((p) => p.links.some((l) => host === l || host.endsWith(`.${l}`))) ?? null;
}

/** ask again while some of them are still at work */
function again(answer: PluginRows | undefined, asked: number): number | false {
  return answer?.later?.length && asked < LATER_TIMES ? LATER_MS : false;
}

export const pluginRowsQuery = (place: PluginPlace, id?: number) =>
  queryOptions({
    queryKey: [...PLUGINS_KEY, 'rows', place, id ?? 0],
    queryFn: ({ signal }) =>
      apiClient
        .get('player/plugins/rows', {
          signal,
          timeout: PATIENCE,
          searchParams: { place, ...(id ? { id } : {}) },
        })
        .json<PluginRows>(),
    staleTime: 5 * 60_000,
    retry: false,
    refetchInterval: (q) => again(q.state.data, q.state.dataUpdateCount),
  });

export const pluginSearchQuery = (words: string) =>
  queryOptions({
    queryKey: [...PLUGINS_KEY, 'search', words],
    queryFn: ({ signal }) =>
      apiClient
        .get('player/plugins/search', { signal, timeout: PATIENCE, searchParams: { q: words } })
        .json<PluginRows>(),
    staleTime: 60_000,
    retry: false,
    refetchInterval: (q) => again(q.state.data, q.state.dataUpdateCount),
  });

export interface PluginPage {
  title: string;
  subtitle: string;
  image?: string;
  /** a play button for every song on it */
  play?: boolean;
  facts?: PluginFact[];
  buttons?: PluginButton[];
  sections: PluginSection[];
}

export const pluginPageQuery = (plugin: string, path: string) =>
  queryOptions({
    queryKey: [...PLUGINS_KEY, 'page', plugin, path],
    queryFn: ({ signal }) =>
      apiClient
        .get(`player/plugins/${encodeURIComponent(plugin)}/page`, {
          signal,
          timeout: PATIENCE,
          searchParams: { path },
        })
        .json<PluginPage>(),
    staleTime: 60_000,
    retry: false,
  });

export interface PluginGroup {
  title: string;
  subtitle: string;
  page: string;
  songs: number[];
  plugin: string;
  plugin_name: string;
}

export const pluginGroupsQuery = (album: number) =>
  queryOptions({
    queryKey: [...PLUGINS_KEY, 'groups', album],
    queryFn: async ({ signal }) =>
      (
        await apiClient
          .get('player/plugins/groups', { signal, timeout: PATIENCE, searchParams: { id: album } })
          .json<{ groups?: PluginGroup[] }>()
      ).groups ?? [],
    staleTime: 5 * 60_000,
    retry: false,
  });

export const pluginSuggestQuery = (plugin: string, action: string, field: string, words: string) =>
  queryOptions({
    queryKey: [...PLUGINS_KEY, 'suggest', plugin, action, field, words],
    queryFn: async ({ signal }) =>
      (
        await apiClient
          .get(`player/plugins/${encodeURIComponent(plugin)}/suggest`, {
            signal,
            searchParams: { action, field, q: words },
          })
          .json<{ suggestions?: string[] }>()
      ).suggestions ?? [],
    staleTime: 60_000,
    retry: false,
  });

export const mySettingsQuery = (plugin: string) =>
  queryOptions({
    queryKey: [...PLUGINS_KEY, 'settings', plugin],
    queryFn: ({ signal }) =>
      apiClient
        .get(`player/plugins/${encodeURIComponent(plugin)}/settings`, { signal })
        .json<{ fields: PluginField[] }>(),
    retry: false,
  });

export const saveMySettings = (plugin: string, settings: Record<string, unknown>) =>
  apiClient
    .put(`player/plugins/${encodeURIComponent(plugin)}/settings`, { json: { settings } })
    .json<{ fields: PluginField[] }>();

/** for this profile only */
export const switchMyPlugin = (plugin: string, on: boolean) =>
  apiClient.put(`player/plugins/${encodeURIComponent(plugin)}/settings`, { json: { on } }).json();

export const wantPlugin = (plugin: string, spots: Partial<Record<PluginSpot, boolean>>) =>
  apiClient
    .put(`player/plugins/${encodeURIComponent(plugin)}/settings`, { json: { spots } })
    .json();

/** what an entry was pressed on: something of ours, or what the plugin gave it */
export type PressedOn =
  | { kind: string; id: number }
  /** the songs somebody ticked */
  | { kind: 'songs'; ids: number[] }
  | { about: unknown };

export const runPluginAction = (
  plugin: string,
  action: string,
  on: PressedOn,
  form: Record<string, unknown>,
) =>
  apiClient
    .post(`player/plugins/${encodeURIComponent(plugin)}/action`, {
      json: { action, on, form },
      timeout: 40_000,
    })
    .json<PluginAnswer>();

export const pluginHref = (plugin: string, path = '') =>
  `/player/plugins/${encodeURIComponent(plugin)}${path ? `?path=${encodeURIComponent(path)}` : ''}`;

/** which of our things a menu is on, as a plugin knows them */
export function pressedOn(target: Pick<ContextMenuTarget, 'kind' | 'id' | 'href' | 'owned'>): {
  kind: 'song' | 'album' | 'artist' | 'playlist' | 'movie' | 'show' | 'episode';
  id: number;
} | null {
  if (target.owned === false) return null;
  const id = /^\d+$/.test(target.id ?? '') ? Number(target.id) : 0;
  if (target.kind === 'track') return id ? { kind: 'song', id } : null;
  if (['album', 'movie', 'show', 'episode'].includes(target.kind))
    return id ? { kind: target.kind as 'album' | 'movie' | 'show' | 'episode', id } : null;
  if (target.kind !== 'other') return null;
  const set = radioSetOf(target.href);
  return set ? { kind: set.kind, id: Number(set.id) } : null;
}

/** a plugin's song the way a playlist's row is: it plays, or can be asked for */
export function asRow(item: PluginSongItem, index: number): PlayableSong {
  return {
    position: index,
    title: item.song.title,
    artist: item.song.artist,
    album: item.song.album || null,
    album_id: item.album_id ?? null,
    artist_id: item.artist_id ?? null,
    duration_ms: item.song.duration_ms,
    track_id: item.id,
    unplayable: item.id === null ? 'missing' : null,
    image_url: item.image || null,
  } as PlayableSong;
}
