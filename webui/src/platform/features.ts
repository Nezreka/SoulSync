/**
 * React's view of what this profile chose to see (#1909).
 *
 * The state lives in the shell bundle (src/shell/features.ts) as
 * window.SoulSyncFeatures, because the sidebar and the vanilla pages need it
 * too. Importing that module here would give React its own copy, so this
 * reads through window and listens for the change event.
 */

import { useSyncExternalStore } from 'react';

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

/** the sides (video, audiobooks, podcasts, games) off for the whole server
 *  (#2783), space separated; none without a shell */
function sidesOffKey(): string {
  // the live answer once loaded, else what the page was served with
  const live = window.SoulSyncFeatures?.get().payload?.sides_off;
  return (live ?? window.SOULSYNC_SIDES_OFF ?? []).join(' ');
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

export type SideId = 'video' | 'audiobooks' | 'podcasts' | 'games';

export const SIDE_LABELS: Record<SideId, string> = {
  video: 'Movies & TV',
  audiobooks: 'Audiobooks',
  podcasts: 'Podcasts',
  games: 'Games',
};

/** true while this side is off for the whole server (#2783) */
export function useSideOff(side: SideId | null | undefined): boolean {
  const off = useSidesOff();
  return !!side && off.includes(side);
}
