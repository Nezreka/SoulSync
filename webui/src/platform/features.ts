/**
 * React's view of what this profile chose to see (#1909).
 *
 * The state lives in the shell bundle (src/shell/features.ts) as
 * window.SoulSyncFeatures, because the sidebar and the vanilla pages need it
 * too. Importing that module here would give React its own copy, so this
 * reads through window and listens for the change event.
 */

import { useSyncExternalStore } from 'react';

import { sidesOffKey } from './sides-off';

export const FEATURES_CHANGED_EVENT = 'ss:features-changed';

export type FeatureId =
  | 'discover'
  | 'charts'
  | 'news'
  | 'playlists'
  | 'explorer'
  | 'import'
  | 'stats'
  | 'music_videos'
  | 'sample_studio'
  | 'podcasts'
  | 'audiobooks'
  | 'video'
  | 'games'
  | 'video_discover'
  | 'video_calendar'
  | 'chat'
  | 'social'
  | 'automations'
  | 'tools';

function subscribe(onChange: () => void): () => void {
  window.addEventListener(FEATURES_CHANGED_EVENT, onChange);
  return () => window.removeEventListener(FEATURES_CHANGED_EVENT, onChange);
}

/** no shell (tests, a page opened on its own) means everything is on */
export function isFeatureOn(id: FeatureId): boolean {
  return window.SoulSyncFeatures?.isOn(id) ?? true;
}

export function useFeatureOn(id: FeatureId): boolean {
  return useSyncExternalStore(
    subscribe,
    () => isFeatureOn(id),
    () => true,
  );
}

/** the pages this profile hid right now, the server's list (a page under a
 *  parent like charts under discover is in it when the parent is off) */
function hiddenPagesKey(): string {
  return (window.SoulSyncFeatures?.get().hiddenPages ?? []).join(' ');
}

export function useHiddenPages(): string[] {
  const key = useSyncExternalStore(subscribe, hiddenPagesKey, () => '');
  return key ? key.split(' ') : [];
}

export function useSidesOff(): string[] {
  const key = useSyncExternalStore(subscribe, sidesOffKey, () => '');
  return key ? key.split(' ') : [];
}

/** an admin locked what this profile shows (#2164): every way into the
 *  picker goes, there's nothing for them to change */
export function isFeaturesLocked(): boolean {
  return window.SoulSyncFeatures?.get().payload?.locked === true;
}

export function useFeaturesLocked(): boolean {
  return useSyncExternalStore(subscribe, isFeaturesLocked, () => false);
}

export function openFeaturePicker(): void {
  window.openFeaturePicker?.();
}

export type SideId = 'music' | 'video' | 'audiobooks' | 'podcasts' | 'games';

export const SIDE_LABELS: Record<SideId, string> = {
  music: 'Music',
  video: 'Movies & TV',
  audiobooks: 'Audiobooks',
  podcasts: 'Podcasts',
  games: 'Games',
};

/** music's own pages, gone while it's off for the server (#3051). the same
 *  list as MUSIC_PAGES in core/ui_features.py */
export const MUSIC_PAGES: ReadonlySet<string> = new Set([
  'dashboard',
  'search',
  'discover',
  'charts',
  'news',
  'shows',
  'releases',
  'sync',
  'playlist-explorer',
  'library',
  'artist-detail',
  'label-detail',
  'import',
  'stats',
  'sample-studio',
  'hydrabase',
  'social',
  'video-social',
  'games-social',
]);

/** true while this side is off for the whole server (#2783) */
export function useSideOff(side: SideId | null | undefined): boolean {
  const off = useSidesOff();
  return !!side && off.includes(side);
}
