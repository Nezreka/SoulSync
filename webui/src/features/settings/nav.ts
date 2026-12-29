/**
 * Where on the Settings page a person is (settings-bic DESIGN.md 3.1, 3.2):
 * the tab, the pill inside it (view), the kind of media a pill is showing,
 * and the sheet that is open. It is the address:
 *
 *   /settings?tab=downloads&view=sources&kind=video&open=soulseek
 *
 * One store. The route writes the address into it and follows it; the page's
 * tabs and pills change it; everything that used to call
 * switchSettingsTab('sources') still can, because old tab keys are aliases.
 */

import { useSyncExternalStore } from 'react';

import type { SideId } from '@/platform/features';

import { sidesOffNow } from '@/platform/sides-off';

import type { IconName } from './ui/icons';

export type TabKey =
  | 'connections'
  | 'downloads'
  | 'quality'
  | 'library'
  | 'discovery'
  | 'people'
  | 'devices'
  | 'plugins'
  | 'appearance'
  | 'advanced';

export type SettingsSide = 'music' | 'video' | 'games';

export interface ViewDef {
  key: string;
  label: string;
  /** shown on this side's page only (still opened by a link or the search) */
  side?: SettingsSide;
  /** the side it is for: the pill goes while that side is off for the whole
   *  server (#2973, kinds.tsx) */
  of?: SideId;
}

export interface TabDef {
  key: TabKey;
  /** the key in the address, where it differs (System is `advanced` in code) */
  slug?: string;
  label: string;
  icon: IconName;
  title: string;
  sub: string;
  /** its pills; a tab with one view shows none */
  views: ViewDef[];
  /** on the video side these pills come first, and the first is the default */
  videoFirst?: string[];
  /** on the games side this pill is selected by default while staying in its list position */
  gamesDefault?: string;
}

const ONE: ViewDef[] = [{ key: 'all', label: 'All' }];

/** the eight tabs, in setup order: connect, choose sources, choose quality,
 *  point at folders */
export const TABS: TabDef[] = [
  {
    key: 'connections',
    label: 'Connections',
    icon: 'plug',
    title: 'Connections',
    sub: 'Your media server, and the accounts and API keys SoulSync connects to',
    views: [
      // every pill on all sides: which side you're standing on is no reason
      // to lose a setting (#2403, #2406)
      { key: 'services', label: 'Servers and services' },
      { key: 'metasync', label: 'MetaSync' },
      { key: 'giveback', label: 'Give back' },
      // the movies & tv side's own (music tells through its automations)
      { key: 'notifications', label: 'Notifications', of: 'video' },
      { key: 'games', label: 'Games', of: 'games' },
    ],
    gamesDefault: 'games',
  },
  {
    key: 'downloads',
    label: 'Downloads',
    icon: 'dl',
    title: 'Downloads',
    sub: 'Where downloads come from, in what order, and what gets skipped',
    views: [
      { key: 'sources', label: 'Sources' },
      { key: 'clients', label: 'Clients' },
      { key: 'indexers', label: 'Indexers' },
      { key: 'libraries', label: 'Library Downloads' },
      { key: 'policies', label: 'Policies' },
      { key: 'filtering', label: 'Filtering', side: 'music', of: 'music' },
    ],
  },
  {
    key: 'quality',
    label: 'Quality',
    icon: 'sliders',
    title: 'Quality',
    sub: 'What SoulSync is allowed to download, what it prefers, and what it keeps',
    views: [
      { key: 'music', label: 'Music', of: 'music' },
      { key: 'audiobooks', label: 'Audiobooks', of: 'audiobooks' },
      { key: 'video', label: 'Movies and TV', of: 'video' },
      { key: 'youtube', label: 'YouTube', of: 'video' },
      { key: 'games', label: 'Games', of: 'games' },
    ],
    videoFirst: ['video', 'youtube'],
    gamesDefault: 'games',
  },
  {
    key: 'library',
    label: 'Library',
    icon: 'lib',
    title: 'Library',
    sub: 'Where your files live, how they are named and tagged, and what happens on import',
    views: [
      { key: 'folders', label: 'Folders' },
      { key: 'naming', label: 'Naming' },
      { key: 'tags', label: 'Tags and artwork' },
      { key: 'import', label: 'Import and files' },
      // both sides: the music side's Whisper lyrics use the models managed
      // here (#2442)
      { key: 'subtitles', label: 'Subtitles' },
      { key: 'emulation', label: 'Emulation & BIOS', of: 'games' },
    ],
  },
  {
    key: 'discovery',
    label: 'Discovery',
    icon: 'compass',
    title: 'Discovery',
    sub: 'Playlists, listening stats, recommendations and import lists',
    views: [
      { key: 'recommendations', label: 'Recommendations', of: 'music' },
      { key: 'playlists', label: 'Playlists', of: 'music' },
      { key: 'import-lists', label: 'Import lists', side: 'video', of: 'video' },
    ],
  },
  {
    key: 'people',
    label: 'People',
    icon: 'people',
    title: 'People',
    sub: 'Who uses SoulSync here, templates, the global policy and invites',
    views: ONE,
  },
  {
    key: 'devices',
    label: 'Devices',
    icon: 'phone',
    title: 'Devices',
    sub: 'Phones, TVs and music apps paired with this server, and how they reach it',
    views: [
      { key: 'paired', label: 'Paired devices' },
      { key: 'outside', label: 'Reach from outside' },
      { key: 'apps', label: 'Music apps' },
      { key: 'friends', label: 'Friend servers' },
      { key: 'workers', label: 'Workers' },
    ],
  },
  {
    key: 'plugins',
    label: 'Plugins',
    icon: 'puzzle',
    title: 'Plugins',
    sub: 'Small programs people make that add to SoulSync',
    views: ONE,
  },
  {
    key: 'appearance',
    label: 'Appearance',
    icon: 'palette',
    title: 'Appearance',
    sub: 'Accent color, effects and the sidebar weather',
    views: ONE,
  },
  {
    key: 'advanced',
    slug: 'system',
    label: 'System',
    icon: 'gear',
    title: 'System',
    sub: 'Security, the database, backups, caches, background tasks, the API, developer tools and logs',
    views: [
      { key: 'general', label: 'General' },
      { key: 'security', label: 'Security' },
      { key: 'api', label: 'API' },
      { key: 'maintenance', label: 'Maintenance' },
      { key: 'backups', label: 'Backups' },
      { key: 'tasks', label: 'Tasks' },
      { key: 'activity', label: 'Server Activity' },
      { key: 'developer', label: 'Developer' },
      { key: 'logs', label: 'Logs' },
    ],
  },
];

export const tabDef = (key: TabKey): TabDef => TABS.find((tab) => tab.key === key) ?? TABS[0];

const currentSide = (): SettingsSide => {
  if (typeof document === 'undefined') return 'music';
  const raw = document.body?.getAttribute('data-side');
  return raw === 'video' ? 'video' : raw === 'games' ? 'games' : 'music';
};

/** a tab's pills in the order this side shows them (Games always stays last) */
export function viewsFor(def: TabDef, side: SettingsSide): ViewDef[] {
  const order = side === 'video' ? def.videoFirst : undefined;
  if (!order) return def.views;
  const first = order
    .map((key) => def.views.find((v) => v.key === key))
    .filter((v): v is ViewDef => !!v);
  return [...first, ...def.views.filter((v) => !order.includes(v.key))];
}

/** those of them this side shows, without the ones of a side that's off for
 *  the whole server */
export function shownViews(def: TabDef, side: SettingsSide, off: string[]): ViewDef[] {
  return viewsFor(def, side).filter(
    (view) => (!view.side || view.side === side) && !(view.of && off.includes(view.of)),
  );
}

export interface NavState {
  tab: TabKey;
  view: string;
  kind: string | null;
  open: string | null;
}

/** tab keys that went when ten tabs became eight, and where each now lives */
const ALIASES: Record<string, { tab: TabKey; view?: string }> = {
  sources: { tab: 'downloads', view: 'sources' },
  logs: { tab: 'advanced', view: 'logs' },
  // it was under the media server on Connections until settings-bic phase 3
  'server-activity': { tab: 'advanced', view: 'activity' },
  // the System tab asked for by key opens on General (it was one Settings
  // pill until settings-bic phase 6)
  advanced: { tab: 'advanced', view: 'general' },
  system: { tab: 'advanced', view: 'general' },
  // a health fix that names the place it means (core/help/health.py)
  security: { tab: 'advanced', view: 'security' },
  // the library coverage fix (core/help/health.py): the Folders pill even
  // when Library is already open on another one
  'library-folders': { tab: 'library', view: 'folders' },
};

/** old pill keys inside a tab that moved (e.g. Downloads > Behaviour became Policies, #2415) */
const VIEW_ALIASES: Record<string, string> = {
  'downloads/behaviour': 'policies',
  'downloads/games': 'sources',
};

/** a tab key from anywhere (a button, an old caller, the address) as a place */
export function resolveTab(key: unknown, view?: unknown): { tab: TabKey; view: string } {
  const name = typeof key === 'string' ? key : '';
  const alias = ALIASES[name];
  const def = TABS.find((tab) => tab.key === (alias?.tab ?? name)) ?? TABS[0];
  const rawView = typeof view === 'string' ? (VIEW_ALIASES[`${def.key}/${view}`] ?? view) : '';
  // a pill named outright wins over the one an old key implies
  const named = rawView && def.views.some((v) => v.key === rawView) ? rawView : null;
  const want = named ?? alias?.view ?? '';
  const side = currentSide();
  const shown = shownViews(def, side, sidesOffNow());
  const defaultView =
    side === 'games' && def.gamesDefault && def.views.some((v) => v.key === def.gamesDefault)
      ? def.gamesDefault
      : (shown[0] ?? viewsFor(def, side)[0]).key;
  return {
    tab: def.key,
    view: def.views.some((v) => v.key === want) ? want : defaultView,
  };
}

const clean = (value: unknown) =>
  typeof value === 'string' && /^[\w-]{1,40}$/.test(value) ? value : null;

/** the address's search, as a place (anything missing or odd is the default) */
export function navFromSearch(search: Record<string, unknown>): NavState {
  return {
    ...resolveTab(search.tab, search.view),
    kind: clean(search.kind),
    open: clean(search.open),
  };
}

/** a place, as the address's search */
export function navToSearch(state: NavState): Record<string, string> {
  const def = tabDef(state.tab);
  const out: Record<string, string> = { tab: def.slug ?? def.key };
  if (def.views.length > 1) out.view = state.view;
  if (state.kind) out.kind = state.kind;
  if (state.open) out.open = state.open;
  return out;
}

/** the old pages' key for what is on screen: the tabs not rebuilt yet still
 *  render under it, and their blocks carry it (data-stg) */
export function legacyKey(state: Pick<NavState, 'tab' | 'view'>): string {
  if (state.tab === 'advanced')
    return state.view === 'logs'
      ? 'logs'
      : state.view === 'activity'
        ? 'server-activity'
        : 'advanced';
  return state.tab;
}

export type NavHow = 'push' | 'replace' | 'address';

function createNav() {
  let state: NavState = navFromSearch({});
  const listeners = new Set<(state: NavState, how: NavHow) => void>();
  const same = (a: NavState, b: NavState) =>
    a.tab === b.tab && a.view === b.view && a.kind === b.kind && a.open === b.open;
  const set = (next: NavState, how: NavHow) => {
    if (same(next, state)) return;
    state = next;
    for (const listener of listeners) listener(state, how);
  };
  return {
    get: () => state,
    subscribe: (listener: (state: NavState, how: NavHow) => void) => {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    /** open a tab (old keys too), on a pill if one is named: a new place, so
     *  Back returns from it */
    go(key: string, view?: string, more?: Partial<Pick<NavState, 'kind' | 'open'>>) {
      const place = resolveTab(key, view);
      // the same tab asked for again with no pill named stays on its pill
      if (place.tab === state.tab && view === undefined && !ALIASES[key]?.view && !more) return;
      set({ ...place, kind: more?.kind ?? null, open: more?.open ?? null }, 'push');
    },
    /** another pill of this tab */
    view(view: string) {
      set({ ...resolveTab(state.tab, view), kind: null, open: null }, 'push');
    },
    /** the kind switch and the open sheet: the same place, more exactly */
    patch(patch: Partial<Pick<NavState, 'kind' | 'open'>>) {
      set({ ...state, ...patch }, 'replace');
    },
    /** the address changed (a link, Back, a reload) */
    fromAddress(search: Record<string, unknown>) {
      set(navFromSearch(search), 'address');
    },
    /** for tests, and a fresh visit */
    reset() {
      state = navFromSearch({});
    },
  };
}

export const nav = createNav();

export function useNav(): NavState {
  return useSyncExternalStore((listener) => nav.subscribe(listener), nav.get, nav.get);
}
