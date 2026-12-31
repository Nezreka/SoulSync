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

import { t as i18nT } from '@/i18n';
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

const ONE: ViewDef[] = [
  {
    key: 'all',
    get label() {
      return i18nT('settings.page.nav.viewAll', { defaultValue: 'All' });
    },
  },
];

/** the eight tabs, in setup order: connect, choose sources, choose quality,
 *  point at folders */
export const TABS: TabDef[] = [
  {
    key: 'connections',
    get label() {
      return i18nT('settings.page.nav.tabConnections', { defaultValue: 'Connections' });
    },
    icon: 'plug',
    get title() {
      return i18nT('settings.page.nav.tabConnectionsTitle', { defaultValue: 'Connections' });
    },
    get sub() {
      return i18nT('settings.page.nav.tabConnectionsSub', {
        defaultValue: 'Your media server, and the accounts and API keys SoulSync connects to',
      });
    },
    views: [
      // every pill on all sides: which side you're standing on is no reason
      // to lose a setting (#2403, #2406)
      {
        key: 'services',
        get label() {
          return i18nT('settings.page.nav.connViewServices', {
            defaultValue: 'Servers and services',
          });
        },
      },
      { key: 'metasync', label: 'MetaSync' },
      {
        key: 'giveback',
        get label() {
          return i18nT('settings.page.nav.connViewGiveBack', { defaultValue: 'Give back' });
        },
      },
      // the movies & tv side's own (music tells through its automations)
      {
        key: 'notifications',
        get label() {
          return i18nT('settings.page.nav.connViewNotifications', {
            defaultValue: 'Notifications',
          });
        },
        of: 'video',
      },
      {
        key: 'games',
        get label() {
          return i18nT('settings.page.nav.connViewGames', { defaultValue: 'Games' });
        },
        of: 'games',
      },
    ],
    gamesDefault: 'games',
  },
  {
    key: 'downloads',
    get label() {
      return i18nT('settings.page.nav.tabDownloads', { defaultValue: 'Downloads' });
    },
    icon: 'dl',
    get title() {
      return i18nT('settings.page.nav.tabDownloadsTitle', { defaultValue: 'Downloads' });
    },
    get sub() {
      return i18nT('settings.page.nav.tabDownloadsSub', {
        defaultValue: 'Where downloads come from, in what order, and what gets skipped',
      });
    },
    views: [
      {
        key: 'sources',
        get label() {
          return i18nT('settings.page.nav.dlViewSources', { defaultValue: 'Sources' });
        },
      },
      {
        key: 'clients',
        get label() {
          return i18nT('settings.page.nav.dlViewClients', { defaultValue: 'Clients' });
        },
      },
      {
        key: 'indexers',
        get label() {
          return i18nT('settings.page.nav.dlViewIndexers', { defaultValue: 'Indexers' });
        },
      },
      {
        key: 'libraries',
        get label() {
          return i18nT('settings.page.nav.dlViewLibraries', { defaultValue: 'Library Downloads' });
        },
      },
      {
        key: 'policies',
        get label() {
          return i18nT('settings.page.nav.dlViewPolicies', { defaultValue: 'Policies' });
        },
      },
      {
        key: 'filtering',
        get label() {
          return i18nT('settings.page.nav.dlViewFiltering', { defaultValue: 'Filtering' });
        },
        side: 'music',
        of: 'music',
      },
    ],
  },
  {
    key: 'quality',
    get label() {
      return i18nT('settings.page.nav.tabQuality', { defaultValue: 'Quality' });
    },
    icon: 'sliders',
    get title() {
      return i18nT('settings.page.nav.tabQualityTitle', { defaultValue: 'Quality' });
    },
    get sub() {
      return i18nT('settings.page.nav.tabQualitySub', {
        defaultValue: 'What SoulSync is allowed to download, what it prefers, and what it keeps',
      });
    },
    views: [
      {
        key: 'music',
        get label() {
          return i18nT('settings.page.nav.qualityViewMusic', { defaultValue: 'Music' });
        },
        of: 'music',
      },
      {
        key: 'audiobooks',
        get label() {
          return i18nT('settings.page.nav.qualityViewAudiobooks', { defaultValue: 'Audiobooks' });
        },
        of: 'audiobooks',
      },
      {
        key: 'video',
        get label() {
          return i18nT('settings.page.nav.qualityViewVideo', { defaultValue: 'Movies and TV' });
        },
        of: 'video',
      },
      { key: 'youtube', label: 'YouTube', of: 'video' },
      {
        key: 'games',
        get label() {
          return i18nT('settings.page.nav.qualityViewGames', { defaultValue: 'Games' });
        },
        of: 'games',
      },
    ],
    videoFirst: ['video', 'youtube'],
    gamesDefault: 'games',
  },
  {
    key: 'library',
    get label() {
      return i18nT('settings.page.nav.tabLibrary', { defaultValue: 'Library' });
    },
    icon: 'lib',
    get title() {
      return i18nT('settings.page.nav.tabLibraryTitle', { defaultValue: 'Library' });
    },
    get sub() {
      return i18nT('settings.page.nav.tabLibrarySub', {
        defaultValue:
          'Where your files live, how they are named and tagged, and what happens on import',
      });
    },
    views: [
      {
        key: 'folders',
        get label() {
          return i18nT('settings.page.nav.libViewFolders', { defaultValue: 'Folders' });
        },
      },
      {
        key: 'naming',
        get label() {
          return i18nT('settings.page.nav.libViewNaming', { defaultValue: 'Naming' });
        },
      },
      {
        key: 'tags',
        get label() {
          return i18nT('settings.page.nav.libViewTags', { defaultValue: 'Tags and artwork' });
        },
      },
      {
        key: 'import',
        get label() {
          return i18nT('settings.page.nav.libViewImport', { defaultValue: 'Import and files' });
        },
      },
      // both sides: the music side's Whisper lyrics use the models managed
      // here (#2442)
      {
        key: 'subtitles',
        get label() {
          return i18nT('settings.page.nav.libViewSubtitles', { defaultValue: 'Subtitles' });
        },
      },
      {
        key: 'emulation',
        get label() {
          return i18nT('settings.page.nav.libViewEmulation', { defaultValue: 'Emulation & BIOS' });
        },
        of: 'games',
      },
    ],
  },
  {
    key: 'discovery',
    get label() {
      return i18nT('settings.page.nav.tabDiscovery', { defaultValue: 'Discovery' });
    },
    icon: 'compass',
    get title() {
      return i18nT('settings.page.nav.tabDiscoveryTitle', { defaultValue: 'Discovery' });
    },
    get sub() {
      return i18nT('settings.page.nav.tabDiscoverySub', {
        defaultValue: 'Playlists, listening stats, recommendations and import lists',
      });
    },
    views: [
      {
        key: 'recommendations',
        get label() {
          return i18nT('settings.page.nav.discoveryViewRecommendations', {
            defaultValue: 'Recommendations',
          });
        },
        of: 'music',
      },
      {
        key: 'playlists',
        get label() {
          return i18nT('settings.page.nav.discoveryViewPlaylists', { defaultValue: 'Playlists' });
        },
        of: 'music',
      },
      {
        key: 'import-lists',
        get label() {
          return i18nT('settings.page.nav.discoveryViewImportLists', {
            defaultValue: 'Import lists',
          });
        },
        side: 'video',
        of: 'video',
      },
    ],
  },
  {
    key: 'people',
    get label() {
      return i18nT('settings.page.nav.tabPeople', { defaultValue: 'People' });
    },
    icon: 'people',
    get title() {
      return i18nT('settings.page.nav.tabPeopleTitle', { defaultValue: 'People' });
    },
    get sub() {
      return i18nT('settings.page.nav.tabPeopleSub', {
        defaultValue: 'Who uses SoulSync here, templates, the global policy and invites',
      });
    },
    views: ONE,
  },
  {
    key: 'devices',
    get label() {
      return i18nT('settings.page.nav.tabDevices', { defaultValue: 'Devices' });
    },
    icon: 'phone',
    get title() {
      return i18nT('settings.page.nav.tabDevicesTitle', { defaultValue: 'Devices' });
    },
    get sub() {
      return i18nT('settings.page.nav.tabDevicesSub', {
        defaultValue: 'Phones, TVs and music apps paired with this server, and how they reach it',
      });
    },
    views: [
      {
        key: 'paired',
        get label() {
          return i18nT('settings.page.nav.devicesViewPaired', { defaultValue: 'Paired devices' });
        },
      },
      {
        key: 'outside',
        get label() {
          return i18nT('settings.page.nav.devicesViewOutside', {
            defaultValue: 'Reach from outside',
          });
        },
      },
      {
        key: 'apps',
        get label() {
          return i18nT('settings.page.nav.devicesViewApps', { defaultValue: 'Music apps' });
        },
      },
      {
        key: 'friends',
        get label() {
          return i18nT('settings.page.nav.devicesViewFriends', { defaultValue: 'Friend servers' });
        },
      },
      {
        key: 'workers',
        get label() {
          return i18nT('settings.page.nav.devicesViewWorkers', { defaultValue: 'Workers' });
        },
      },
    ],
  },
  {
    key: 'plugins',
    get label() {
      return i18nT('settings.page.nav.tabPlugins', { defaultValue: 'Plugins' });
    },
    icon: 'puzzle',
    get title() {
      return i18nT('settings.page.nav.tabPluginsTitle', { defaultValue: 'Plugins' });
    },
    get sub() {
      return i18nT('settings.page.nav.tabPluginsSub', {
        defaultValue: 'Small programs people make that add to SoulSync',
      });
    },
    views: ONE,
  },
  {
    key: 'appearance',
    get label() {
      return i18nT('settings.page.nav.tabAppearance', { defaultValue: 'Appearance' });
    },
    icon: 'palette',
    get title() {
      return i18nT('settings.page.nav.tabAppearanceTitle', { defaultValue: 'Appearance' });
    },
    get sub() {
      return i18nT('settings.page.nav.tabAppearanceSub', {
        defaultValue: 'Accent color, effects and the sidebar weather',
      });
    },
    views: ONE,
  },
  {
    key: 'advanced',
    slug: 'system',
    get label() {
      return i18nT('settings.page.nav.tabSystem', { defaultValue: 'System' });
    },
    icon: 'gear',
    get title() {
      return i18nT('settings.page.nav.tabSystemTitle', { defaultValue: 'System' });
    },
    get sub() {
      return i18nT('settings.page.nav.tabSystemSub', {
        defaultValue:
          'Security, the database, backups, caches, background tasks, the API, developer tools and logs',
      });
    },
    views: [
      {
        key: 'general',
        get label() {
          return i18nT('settings.page.nav.systemViewGeneral', { defaultValue: 'General' });
        },
      },
      {
        key: 'security',
        get label() {
          return i18nT('settings.page.nav.systemViewSecurity', { defaultValue: 'Security' });
        },
      },
      { key: 'api', label: 'API' },
      {
        key: 'maintenance',
        get label() {
          return i18nT('settings.page.nav.systemViewMaintenance', { defaultValue: 'Maintenance' });
        },
      },
      {
        key: 'backups',
        get label() {
          return i18nT('settings.page.nav.systemViewBackups', { defaultValue: 'Backups' });
        },
      },
      {
        key: 'tasks',
        get label() {
          return i18nT('settings.page.nav.systemViewTasks', { defaultValue: 'Tasks' });
        },
      },
      {
        key: 'activity',
        get label() {
          return i18nT('settings.page.nav.systemViewActivity', {
            defaultValue: 'Server Activity',
          });
        },
      },
      {
        key: 'developer',
        get label() {
          return i18nT('settings.page.nav.systemViewDeveloper', { defaultValue: 'Developer' });
        },
      },
      {
        key: 'logs',
        get label() {
          return i18nT('settings.page.nav.systemViewLogs', { defaultValue: 'Logs' });
        },
      },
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
