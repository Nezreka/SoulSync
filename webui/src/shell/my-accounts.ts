/**
 * My Account - one modal for everything that's yours on this install.
 *
 * used to be two: My Accounts (streaming logins) and My Settings (who you are
 * on the media server, vanilla init.js). two icons, no obvious difference, and
 * after #1293 your navidrome login and your last.fm sat behind different ones.
 * now it's one: who you are on the media server, then your music services.
 *
 * rows stay calm until you touch them. a connect or a manage opens that row in
 * place, nothing else on the page moves. the listening card up top says whose
 * history your stats read (#1293).
 *
 * the admin never gets this, it uses Settings (the sidebar hides the button).
 * the one exception is the sign-in card: an admin who connects oidc from
 * Settings comes back here to see how it went.
 *
 * Backend: GET /api/profiles/me/connections, the per-service save/OAuth
 * routes, POST /api/profiles/me/connections/<service>/disconnect, and the
 * media-server routes the old My Settings used, GET/DELETE
 * /api/profiles/me/oidc for the sign-in card, and /api/weather for your own
 * sidebar weather (#2163: the server answers each profile with its own).
 */

import { t as i18nT } from '@/i18n';
import {
  type CanDoRow,
  describePermissions,
  loadAdminName,
  LIMIT_KINDS,
  type LimitKind,
  requestLimit,
} from '@/platform/shell/my-permissions-core';
import { confirmThenGo } from '@/platform/step-up';
import { appURL } from '@/platform/url-base';

import { escapeHtml, toast } from './html';
import { type MyKeys, makeKey, myKeysSection, revokeKey } from './my-api-keys';
import { PERMS_CHANGED_EVENT, getMyPermissions, loadMyPermissions } from './my-permissions';

type ServiceId = 'spotify' | 'tidal' | 'listenbrainz' | 'lastfm';

interface MaService {
  id: ServiceId;
  name: string;
  logo: string;
  /** what the row says when you're not connected */
  blurb: string;
  /** oauth opens a popup; token and username open a text box in the row */
  kind: 'oauth' | 'token' | 'username';
  saveUrl?: string;
  label?: string;
  placeholder?: string;
  help?: string;
  /** imports listening history, so the row shows the import */
  history?: 'listenbrainz' | 'lastfm';
  connect?: (pid: number) => string;
}

const _MA_SERVICES: MaService[] = [
  {
    id: 'spotify',
    name: 'Spotify',
    logo: '/static/img/brands/spotify.png',
    get blurb() {
      return i18nT('shellWindows.myAccount.services.spotify.blurb', {
        defaultValue: 'Sync your Spotify playlists',
      });
    },
    kind: 'oauth',
    connect: (pid) => `/auth/spotify?profile_id=${pid}`,
  },
  {
    id: 'tidal',
    name: 'Tidal',
    logo: '/static/img/brands/tidal.png',
    get blurb() {
      return i18nT('shellWindows.myAccount.services.tidal.blurb', {
        defaultValue: 'Sync your Tidal playlists',
      });
    },
    kind: 'oauth',
    connect: (pid) => `/auth/tidal?profile_id=${pid}`,
  },
  {
    id: 'listenbrainz',
    name: 'ListenBrainz',
    logo: '/static/img/brands/listenbrainz.png',
    get blurb() {
      return i18nT('shellWindows.myAccount.services.listenbrainz.blurb', {
        defaultValue: 'Your listening history and playlists',
      });
    },
    kind: 'token',
    saveUrl: '/api/profiles/me/listenbrainz',
    get label() {
      return i18nT('shellWindows.myAccount.services.listenbrainz.label', {
        defaultValue: 'ListenBrainz token',
      });
    },
    get placeholder() {
      return i18nT('shellWindows.myAccount.services.listenbrainz.placeholder', {
        defaultValue: 'Paste your token',
      });
    },
    get help() {
      return i18nT('shellWindows.myAccount.services.listenbrainz.help', {
        defaultValue:
          'Find it at listenbrainz.org under your profile settings. Your stats will use your own listening.',
      });
    },
    history: 'listenbrainz',
  },
  {
    // just a username, scrobbles are public and the app's key reads them (#1293)
    id: 'lastfm',
    name: 'Last.fm',
    logo: '/static/img/brands/lastfm.png',
    get blurb() {
      return i18nT('shellWindows.myAccount.services.lastfm.blurb', {
        defaultValue: 'Bring in your scrobbles',
      });
    },
    kind: 'username',
    saveUrl: '/api/profiles/me/lastfm',
    get label() {
      return i18nT('shellWindows.myAccount.services.lastfm.label', {
        defaultValue: 'Last.fm username',
      });
    },
    get placeholder() {
      return i18nT('shellWindows.myAccount.services.lastfm.placeholder', {
        defaultValue: 'Your Last.fm username',
      });
    },
    get help() {
      return i18nT('shellWindows.myAccount.services.lastfm.help', {
        defaultValue: 'Scrobbles are public, so your username is all SoulSync needs.',
      });
    },
    history: 'lastfm',
  },
];

/** where this profile scrobbles its own plays (Phonk_Ben_67) */
interface MaScrobbling {
  managed_in_settings?: boolean;
  lastfm?: { connected?: boolean; user?: string; available?: boolean };
  listenbrainz?: { enabled?: boolean; available?: boolean };
}

interface MaConnections {
  connections?: Record<string, { connected?: boolean; account?: string | null }>;
  is_admin?: boolean;
  listening?: { scope?: string; sources?: string[] };
}

interface OidcStatus {
  enabled?: boolean;
  label?: string;
  /** the admin's https logo url, or '' for the plain key icon */
  icon?: string;
  connected?: boolean;
  /** how the connect that just came back went, handed over once */
  last?: { connected?: boolean; error?: string | null } | null;
}

/** GET /api/weather as a member sees it: their own place, never the admin's */
interface MaWeather {
  enabled?: boolean;
  units?: 'celsius' | 'fahrenheit';
  holidays?: boolean;
  location?: { query?: string; name?: string } | null;
  snapshot?: { current?: { temp?: number | null; condition?: string | null } | null } | null;
}

export const OIDC_CONNECT_URL = '/api/profiles/me/oidc-connect/start';

interface ImportStatus {
  own_account?: boolean;
  running?: boolean;
  status?: string;
  progress?: number | null;
  inserted?: number;
  imported?: number;
  total_scrobbles?: number | null;
  last_success_at?: string | null;
  error?: string | null;
}

interface PlexHomeUser {
  id: string;
  title: string;
  protected?: boolean;
}
interface NamedOption {
  id: string;
  name: string;
}

interface NavidromeLibrary {
  id: string;
  name: string;
  shared?: boolean;
}

interface ServerModel {
  type: 'navidrome' | 'plex' | 'jellyfin' | 'none';
  navidromeUser?: string;
  /** an own library on navidrome (#2031): the profile has one, whether this
   * navidrome can do it, why not, and the libraries its login sees */
  navidromeOwn?: boolean;
  navidromeOwnSupported?: boolean;
  navidromeOwnMessage?: string;
  navidromeLibraries?: NavidromeLibrary[];
  navidromeLibrary?: string;
  plexLinkedUser?: string;
  plexHomeUserId?: string;
  plexHomeUsers?: PlexHomeUser[];
  plexLibraries?: string[];
  plexLibrary?: string;
  jellyUsers?: NamedOption[];
  jellyUser?: string;
  jellyLibraries?: NamedOption[];
  jellyLibrary?: string;
}

const SERVER_META: Record<ServerModel['type'], { name: string; logo: string }> = {
  navidrome: { name: 'Navidrome', logo: '/static/img/brands/navidrome.png' },
  plex: { name: 'Plex', logo: '/static/img/brands/plex.png' },
  jellyfin: { name: 'Jellyfin', logo: '/static/img/brands/jellyfin.png' },
  none: {
    get name() {
      return i18nT('shellWindows.myAccount.server.mediaServer', { defaultValue: 'Media server' });
    },
    logo: '',
  },
};

/** GET /api/profiles/me/listening-privacy: share listening (blends) and the
 * private session, the caller's own */
export interface MaPrivacy {
  share_listening?: boolean;
  /** people here can open what you play as playlists */
  share_plays?: boolean;
  asked?: boolean;
  ask?: boolean;
  private_session?: boolean;
  private_until?: string | null;
}

// init.js fires this when the signed-in profile is known or changes (the same
// name as SHELL_PROFILE_CONTEXT_CHANGED_EVENT; the shell bundle keeps its own copy)
const PROFILE_CONTEXT_CHANGED_EVENT = 'ss:webui-profile-context-changed';

const _ma: {
  data: MaConnections | null;
  server: ServerModel | null;
  oidc: OidcStatus | null;
  imports: Partial<Record<'listenbrainz' | 'lastfm', ImportStatus>>;
  scrobbling: MaScrobbling | null;
  weather: MaWeather | null;
  privacy: MaPrivacy | null;
  /** asks used in each limited kind's window, for "5 asks a week, 2 used" */
  asksUsed: Partial<Record<LimitKind, number>> | null;
  adminName: string;
  /** what this person could ask an admin to switch on, and what they have (#2304) */
  features: { requestable: { key: string; label: string }[]; pending: string[] } | null;
  open: string | null;
  poll: ReturnType<typeof setTimeout> | null;
  /** your own api keys, and a key just made (shown once) */
  keys: MyKeys | null;
  madeKey: string | null;
} = {
  data: null,
  server: null,
  oidc: null,
  imports: {},
  scrobbling: null,
  weather: null,
  privacy: null,
  asksUsed: null,
  adminName: '',
  features: null,
  open: null,
  poll: null,
  keys: null,
  madeKey: null,
};

function _maProfile(): { id: number; name: string; color: string; avatar: string } {
  try {
    const ctx = window.getCurrentProfileContext?.();
    if (ctx) {
      return {
        id: ctx.profileId,
        name: ctx.name || '',
        color: ctx.avatarColor || '',
        avatar: ctx.avatarUrl || '',
      };
    }
  } catch {
    /* fall through */
  }
  return { id: 1, name: '', color: '', avatar: '' };
}

// ── open / close ────────────────────────────────────────────────────────────

/**
 * Close the mobile nav drawer, if it is open (Oct 13 fold, M-04).
 *
 * The My Account button lives INSIDE the sidebar drawer, so the natural
 * phone flow is drawer-first: drawer open → tap My Account → this modal.
 * The drawer is z-10001 and this overlay z-10000, so without this the modal
 * opened UNDER the still-open drawer — and the hamburger that closes the
 * drawer is hidden while the modal is open, trapping the user. This mirrors
 * init.js's closeMobileNav teardown exactly (that function is scoped inside
 * initializeMobileNavigation and is not reachable from here).
 */
function _maCloseMobileNav(): void {
  const sidebar = document.querySelector('.sidebar');
  const hamburger = document.getElementById('hamburger-btn');
  const overlay = document.getElementById('mobile-overlay');
  if (!sidebar?.classList.contains('mobile-open')) return;
  sidebar.classList.remove('mobile-open');
  hamburger?.classList.remove('active');
  hamburger?.setAttribute('aria-expanded', 'false');
  hamburger?.setAttribute(
    'aria-label',
    i18nT('shellWindows.myAccount.nav.open', { defaultValue: 'Open navigation' }),
  );
  overlay?.classList.remove('active');
  document.body.classList.remove('mobile-nav-open');
}

export function openMyAccountsModal(): void {
  _maCloseMobileNav();
  let overlay = document.getElementById('my-accounts-overlay');
  if (!overlay) {
    overlay = document.createElement('div');
    overlay.id = 'my-accounts-overlay';
    overlay.className = 'modal-overlay ma-overlay hidden';
    overlay.addEventListener('click', _maOnClick);
    overlay.addEventListener('change', _maOnChange);
    overlay.addEventListener('keydown', _maOnFieldKey);
    document.body.appendChild(overlay);
  }
  _ma.open = null;
  overlay.innerHTML = `
    <div class="ma-modal" role="dialog" aria-modal="true" aria-labelledby="ma-title" tabindex="-1">
      ${_maHeader()}
      <div class="ma-body" id="ma-body"><div class="ma-loading" aria-live="polite">${i18nT('shellWindows.myAccount.loading', { defaultValue: 'Loading your account…' })}</div></div>
    </div>`;
  overlay.classList.remove('hidden');
  const modal = overlay.querySelector<HTMLElement>('.ma-modal');
  if (modal) {
    modal.classList.remove('ma-in');
    void modal.offsetWidth;
    modal.classList.add('ma-in');
    modal.focus();
  }
  document.addEventListener('keydown', _maOnKeydown);
  // opened straight after a page load (back from an oidc connect) this can
  // beat the shell to knowing who is signed in, so the header redraws when it
  // finds out instead of staying on "?"
  window.addEventListener(PROFILE_CONTEXT_CHANGED_EVENT, _maRefreshHeader);
  // an admin's change reaches the open card
  window.addEventListener(PERMS_CHANGED_EVENT, _maRefreshCanDo);
  void _maLoad();
}

function _maRefreshCanDo(): void {
  const box = document.getElementById('ma-cando');
  if (box) box.outerHTML = _maCanDoSection();
}

function _maRefreshHeader(): void {
  const head = document.querySelector('#my-accounts-overlay .ma-head');
  if (head) head.outerHTML = _maHeader();
}

export function closeMyAccountsModal(): void {
  const o = document.getElementById('my-accounts-overlay');
  if (o) o.classList.add('hidden');
  document.removeEventListener('keydown', _maOnKeydown);
  window.removeEventListener(PROFILE_CONTEXT_CHANGED_EVENT, _maRefreshHeader);
  window.removeEventListener(PERMS_CHANGED_EVENT, _maRefreshCanDo);
  _maStopPoll();
}

/** the old My Settings entry point. everything it held lives here now. */
export function openPersonalSettings(): void {
  openMyAccountsModal();
}

function _maOnKeydown(e: KeyboardEvent): void {
  if (e.key === 'Escape') closeMyAccountsModal();
}

// ── loading ─────────────────────────────────────────────────────────────────

async function _maJson<T>(url: string): Promise<T | null> {
  try {
    const res = await fetch(url);
    if (!res.ok) return null;
    return (await res.json()) as T;
  } catch {
    return null;
  }
}

async function _maLoad(): Promise<void> {
  const [data, server, oidc, scrobbling, weather, privacy, keys] = await Promise.all([
    _maJson<MaConnections>('/api/profiles/me/connections'),
    _maLoadServer(),
    _maJson<OidcStatus>('/api/profiles/me/oidc'),
    _maJson<MaScrobbling>('/api/profiles/me/scrobbling'),
    _maJson<MaWeather>('/api/weather'),
    _maJson<MaPrivacy>('/api/profiles/me/listening-privacy'),
    _maJson<MyKeys>('/api/profiles/me/api-keys'),
    _maLoadCanDo(),
  ]);
  _ma.keys = keys;
  _ma.madeKey = null;
  _ma.data = data || { connections: {}, is_admin: false };
  _ma.server = server;
  _ma.oidc = oidc;
  _ma.scrobbling = scrobbling;
  _ma.weather = weather;
  _ma.privacy = privacy;
  _maRefreshHeader();
  _maRender();
  const last = oidc?.last;
  if (last) {
    if (last.connected)
      toast(
        i18nT('shellWindows.myAccount.toast.connected', {
          defaultValue: 'Connected. You can now {{action}}',
          action: (
            oidc?.label ||
            i18nT('shellWindows.myAccount.oidc.signInFallback', {
              defaultValue: 'sign in with OIDC',
            })
          ).toLowerCase(),
        }),
        'success',
      );
    else
      toast(
        last.error ||
          i18nT('shellWindows.myAccount.toast.connectFailed', {
            defaultValue: 'Connecting failed. Try again.',
          }),
        'error',
      );
  }
  await _maLoadImports();
}

/** what you can do (#2166): the server's map, fresh, and how many asks the
 * window has used when there's a limit */
async function _maLoadCanDo(): Promise<void> {
  const [perms, admin] = await Promise.all([
    loadMyPermissions({ force: true }).catch(() => getMyPermissions()),
    loadAdminName(),
  ]);
  _ma.adminName = admin;
  _ma.asksUsed = null;
  if (!perms.isAdmin) {
    const f = await _maJson<{
      requestable?: { key: string; label: string }[];
      pending?: string[];
    }>('/api/profiles/me/feature-requests');
    _ma.features = f ? { requestable: f.requestable ?? [], pending: f.pending ?? [] } : null;
  }
  if (LIMIT_KINDS.some((k) => requestLimit(perms, k))) {
    // music, movies, TV and anime each count on their own (/api/profiles/me/asks;
    // anime only once the anime rows count)
    const q = await _maJson<{ asks?: Partial<Record<LimitKind, { used?: number }>> }>(
      '/api/profiles/me/asks',
    );
    const used: Partial<Record<LimitKind, number>> = {};
    for (const k of LIMIT_KINDS) {
      const n = q?.asks?.[k]?.used;
      if (typeof n === 'number') used[k] = n;
    }
    _ma.asksUsed = used;
  }
}

/** who you are on the media server. the ACTIVE server decides the card, a
 * jellyfin install with a leftover plex token must not get the plex card
 * (#1265). */
async function _maLoadServer(): Promise<ServerModel> {
  const [active, current] = await Promise.all([
    _maJson<{ server?: { active?: string } }>('/api/profiles/me/active-sources'),
    _maJson<Record<string, string | null>>('/api/profiles/me/server-library'),
  ]);
  const activeServer = active?.server?.active || '';
  const lib = current || {};

  if (activeServer === 'navidrome') {
    const own = await _maJson<{
      own_library?: boolean;
      supported?: boolean;
      message?: string | null;
      selected?: string;
      folders?: NavidromeLibrary[];
    }>('/api/profiles/me/navidrome-libraries');
    return {
      type: 'navidrome',
      navidromeUser: lib.navidrome_username || '',
      navidromeOwn: !!own?.own_library,
      navidromeOwnSupported: own?.supported !== false,
      navidromeOwnMessage: own?.message || '',
      navidromeLibraries: own?.folders || [],
      navidromeLibrary: own?.selected || '',
    };
  }
  if (activeServer === 'plex' || activeServer === '') {
    const plex = await _maJson<{ libraries?: Array<string | { name?: string; title?: string }> }>(
      '/api/plex/music-libraries',
    );
    const libraries = (plex?.libraries || []).map((l) =>
      typeof l === 'string' ? l : l.name || l.title || '',
    );
    if (libraries.length) {
      const users = await _maJson<{ users?: PlexHomeUser[] }>('/api/profiles/me/plex-home-users');
      return {
        type: 'plex',
        plexLibraries: libraries.filter(Boolean),
        plexLibrary: lib.plex_library_id || '',
        plexLinkedUser: lib.plex_home_user_title || '',
        plexHomeUserId: lib.plex_home_user_id ? String(lib.plex_home_user_id) : '',
        plexHomeUsers: users?.users || [],
      };
    }
  }
  if (activeServer === 'jellyfin' || activeServer === 'emby' || activeServer === '') {
    const jelly = await _maJson<{
      libraries?: Array<{
        key?: string;
        id?: string;
        Id?: string;
        name?: string;
        Name?: string;
        title?: string;
      }>;
      users?: Array<{ id?: string; Id?: string; name?: string; Name?: string }>;
    }>('/api/jellyfin/music-libraries');
    if (jelly?.libraries?.length) {
      return {
        type: 'jellyfin',
        jellyLibraries: jelly.libraries.map((l) => ({
          id: String(l.key || l.id || l.Id || ''),
          name: String(l.name || l.Name || l.title || ''),
        })),
        jellyUsers: (jelly.users || []).map((u) => ({
          id: String(u.id || u.Id || ''),
          name: String(u.name || u.Name || ''),
        })),
        jellyUser: lib.jellyfin_user_id || '',
        jellyLibrary: lib.jellyfin_library_id || '',
      };
    }
  }
  return { type: 'none' };
}

/** the import behind each history service this profile connected. polls
 * while one is running so the row's progress moves. */
async function _maLoadImports(): Promise<void> {
  _maStopPoll();
  const conns = _ma.data?.connections || {};
  const wanted = (['listenbrainz', 'lastfm'] as const).filter((s) => conns[s]?.connected);
  const results = await Promise.all(
    wanted.map((s) => _maJson<ImportStatus>(`/api/${s}/listening-import/status`)),
  );
  wanted.forEach((s, i) => {
    const st = results[i];
    if (st && st.own_account) _ma.imports[s] = st;
    else delete _ma.imports[s];
    _maPaintImport(s);
  });
  const overlay = document.getElementById('my-accounts-overlay');
  const stillOpen = overlay && !overlay.classList.contains('hidden');
  if (stillOpen && wanted.some((s) => _ma.imports[s]?.running)) {
    _ma.poll = setTimeout(() => void _maLoadImports(), 2500);
  }
}

function _maStopPoll(): void {
  if (_ma.poll) clearTimeout(_ma.poll);
  _ma.poll = null;
}

// ── rendering ───────────────────────────────────────────────────────────────

const _CHEVRON = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 6l6 6-6 6"/></svg>`;
const _CLOSE = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg>`;
const _PULSE = `<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 12h3l3-8 4 16 3-8h5"/></svg>`;

function _maHeader(): string {
  const p = _maProfile();
  const initial = escapeHtml((p.name || '?').trim().charAt(0).toUpperCase() || '?');
  const avatar = p.avatar
    ? `<img class="ma-avatar-img" src="${escapeHtml(p.avatar)}" alt="">`
    : initial;
  const bg = p.color ? ` style="--ma-avatar:${escapeHtml(p.color)}"` : '';
  return `
    <div class="ma-head">
      <div class="ma-avatar"${bg}>${avatar}</div>
      <div class="ma-head-text">
        <h3 class="ma-title" id="ma-title">${escapeHtml(
          p.name || i18nT('shellWindows.myAccount.title', { defaultValue: 'My Account' }),
        )}</h3>
        <div class="ma-sub">${i18nT('shellWindows.myAccount.sub', {
          defaultValue: 'Your account. Only you see this.',
        })}</div>
      </div>
      <button type="button" class="ma-close" data-ma="close" aria-label="${i18nT(
        'shellWindows.myAccount.close',
        { defaultValue: 'Close' },
      )}">${_CLOSE}</button>
    </div>`;
}

function _maRender(): void {
  const body = document.getElementById('ma-body');
  if (!body || !_ma.data) return;
  if (_ma.data.is_admin) {
    body.innerHTML = `<div class="ma-empty">${i18nT('shellWindows.myAccount.adminEmpty', { defaultValue: "Your accounts are the app's own. They're set up in Settings." })}</div>${_maPrivacySection()}${_maSignInSection()}${myKeysSection(_ma.keys, _ma.madeKey)}`;
    return;
  }
  body.innerHTML = `
    ${_maCanDoSection()}
    ${_maListeningCard()}
    <section class="ma-section" aria-labelledby="ma-server-h">
      <h4 class="ma-section-title" id="ma-server-h">${i18nT('shellWindows.myAccount.sections.server', { defaultValue: 'Media server' })}</h4>
      <div class="ma-group">${_maServerRow()}</div>
    </section>
    <section class="ma-section" aria-labelledby="ma-services-h">
      <h4 class="ma-section-title" id="ma-services-h">${i18nT('shellWindows.myAccount.sections.services', { defaultValue: 'Music services' })}</h4>
      <div class="ma-group">${_MA_SERVICES.map(_maServiceRow).join('')}</div>
    </section>
    ${_maPrivacySection()}
    ${_maWeatherSection()}
    ${_maSignInSection()}
    ${myKeysSection(_ma.keys, _ma.madeKey)}
    <p class="ma-foot">${i18nT('shellWindows.myAccount.foot', { defaultValue: "The app's own accounts are set up by the admin in Settings. Anything you change here only affects you." })}</p>`;
  for (const s of ['listenbrainz', 'lastfm'] as const) _maPaintImport(s);
  const focus = body.querySelector<HTMLElement>('.ma-row.is-open input, .ma-row.is-open select');
  focus?.focus();
}

const _CAN_ICONS: Record<CanDoRow['id'], string> = {
  music:
    '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/></svg>',
  movies:
    '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="2" y="3" width="20" height="18" rx="2"/><path d="M7 3v18M17 3v18M2 9h5M17 9h5M2 15h5M17 15h5"/></svg>',
  tv: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="2" y="7" width="20" height="14" rx="2"/><path d="M17 2l-5 5-5-5"/></svg>',
  // the People editor's anime mark: a screen with a small sparkle
  anime:
    '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="6" width="18" height="13" rx="2"/><path d="m12 9.5 1 2.5 2.5 1-2.5 1-1 2.5-1-2.5-2.5-1 2.5-1z"/></svg>',
  books:
    '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20V3H6.5A2.5 2.5 0 0 0 4 5.5z"/><path d="M4 19.5A2.5 2.5 0 0 0 6.5 22H20v-5"/></svg>',
  requests:
    '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M22 12h-6l-2 3h-4l-2-3H2"/><path d="M5.5 5.1 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.5-6.9A2 2 0 0 0 16.8 4H7.2a2 2 0 0 0-1.7 1.1z"/></svg>',
};

/** what you can do (#2166): the same plain-words summary the admin's editor
 * shows, read-only, with who to ask when something is off. built from the
 * server's map, so it is the truth, not a copy of a form */
export function _maCanDoSection(): string {
  const perms = getMyPermissions();
  if (perms.isAdmin) return '';
  const can = describePermissions(perms, { used: _ma.asksUsed, forMember: true });
  const rows = can.rows
    .map((r) => {
      const lead = r.strong
        ? `<b>${escapeHtml(r.lead)}</b>`
        : r.off
          ? `<span class="ma-can-off">${escapeHtml(r.lead)}</span>`
          : escapeHtml(r.lead);
      const detail = r.detail.map((d) => ` · ${escapeHtml(d)}`).join('');
      return `
        <div class="ma-can-row" data-can="${r.id}">
          <span class="ma-can-icon">${_CAN_ICONS[r.id]}</span>
          <div class="ma-can-text">
            <div class="ma-can-k">${escapeHtml(r.label)}</div>
            <div class="ma-can-v">${lead}${detail}</div>
          </div>
        </div>`;
    })
    .join('');
  const who = escapeHtml(
    _ma.adminName || i18nT('shellWindows.myAccount.yourAdmin', { defaultValue: 'your admin' }),
  );
  // what else there is, as something to ask for, not a list of what is denied
  // (#2303), each with a button that asks (#2304). when the list of what can
  // be asked for didn't load, the names alone, as before.
  const askable = _ma.features?.requestable ?? [];
  const waiting = new Set(_ma.features?.pending ?? []);
  const askMore = i18nT('shellWindows.myAccount.canDo.askMore', {
    defaultValue: "There's more you can ask {{who}} for:",
    who,
  });
  const never = askable.length
    ? `<div class="ma-can-never"><b>${askMore}</b>
        <div class="ma-can-asks">${askable
          .map((f) =>
            waiting.has(f.key)
              ? `<span class="ma-can-ask-chip" data-asked="true">${escapeHtml(f.label)} · ${i18nT('shellWindows.myAccount.canDo.asked', { defaultValue: 'asked' })}</span>`
              : `<button type="button" class="ma-can-ask-chip" data-ma="ask-feature" data-id="${escapeHtml(f.key)}" aria-label="${escapeHtml(
                  i18nT('shellWindows.myAccount.canDo.askFor', {
                    defaultValue: 'Ask for {{label}}',
                    label: f.label,
                  }),
                )}">${escapeHtml(f.label)} · ${i18nT('shellWindows.myAccount.canDo.ask', { defaultValue: 'Ask' })}</button>`,
          )
          .join('')}</div></div>`
    : can.never.length
      ? `<div class="ma-can-never"><b>${askMore}</b> ${escapeHtml(can.never.join(', '))}.</div>`
      : '';
  const ask =
    can.anyOff && !can.never.length
      ? `<p class="ma-can-ask">${i18nT('shellWindows.myAccount.canDo.askAdmin', {
          defaultValue: "Something you'd like that isn't here? Ask {{who}}.",
          who,
        })}</p>`
      : '';
  return `
    <section class="ma-section" id="ma-cando" aria-labelledby="ma-cando-h">
      <h4 class="ma-section-title" id="ma-cando-h">${i18nT('shellWindows.myAccount.sections.canDo', { defaultValue: 'What you can do' })}</h4>
      <div class="ma-can">
        <p class="ma-can-lead">${escapeHtml(can.sentence)}</p>
        ${rows}
        ${never}
        ${ask}
      </div>
    </section>`;
}

/** sign in with oidc: connect this profile to your account at the provider,
 * or stop it signing in. only shown when the admin turned oidc sign-in on */
export function _maSignInSection(): string {
  const o = _ma.oidc;
  if (!o?.enabled) return '';
  const label = escapeHtml(
    o.label || i18nT('shellWindows.myAccount.oidc.signIn', { defaultValue: 'Sign in with OIDC' }),
  );
  const sub = o.connected
    ? i18nT('shellWindows.myAccount.oidc.connected', {
        defaultValue: 'Connected. You can use "{{label}}" on the sign-in screen.',
        label,
      })
    : i18nT('shellWindows.myAccount.oidc.notConnected', {
        defaultValue: 'Not connected. Connect your account to use "{{label}}".',
        label,
      });
  const trailing = o.connected
    ? `<button type="button" class="ma-btn ma-btn-danger" data-ma="oidc-disconnect">${i18nT('shellWindows.myAccount.oidc.disconnect', { defaultValue: 'Disconnect' })}</button>`
    : `<button type="button" class="ma-btn ma-btn-outline" data-ma="oidc-connect">${i18nT('shellWindows.myAccount.oidc.connect', { defaultValue: 'Connect' })}</button>`;
  return `
    <section class="ma-section" aria-labelledby="ma-signin-h">
      <h4 class="ma-section-title" id="ma-signin-h">${i18nT('shellWindows.myAccount.sections.signIn', { defaultValue: 'Sign-in' })}</h4>
      <div class="ma-group">
        <div class="ma-row">
          <div class="ma-row-main">
            ${_maSignInLogo(o.icon || '')}
            <div class="ma-row-text">
              <div class="ma-row-name">${label}</div>
              <div class="ma-row-sub">${sub}</div>
            </div>
            ${trailing}
          </div>
        </div>
      </div>
    </section>`;
}

const _SUN = `<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>`;

/** what the weather row says: your place and its sky, or how to turn it on */
export function _maWeatherLine(w: MaWeather | null): string {
  const loc = w?.location;
  if (!loc)
    return i18nT('shellWindows.myAccount.weather.off', {
      defaultValue: 'Off. Add your town to see its weather and time in the sidebar.',
    });
  const name =
    loc.name ||
    loc.query ||
    i18nT('shellWindows.myAccount.weather.yourPlace', { defaultValue: 'Your place' });
  if (w?.enabled === false)
    return i18nT('shellWindows.myAccount.weather.hidden', {
      defaultValue: '{{name}}. Hidden from the sidebar.',
      name,
    });
  const cur = w?.snapshot?.current;
  if (!cur || typeof cur.temp !== 'number')
    return i18nT('shellWindows.myAccount.weather.forecast', {
      defaultValue: '{{name}}. Forecast on its way.',
      name,
    });
  const unit = w?.units === 'celsius' ? 'C' : 'F';
  const sky = cur.condition ? `, ${cur.condition.toLowerCase()}` : '';
  return `${name}, ${Math.round(cur.temp)}°${unit}${sky}`;
}

/** "ends at 9:40 PM" for a private session's stamp (stored in utc) */
export function _maPrivateUntil(until: string | null | undefined): string {
  if (!until) return '';
  const when = new Date(until.replace(' ', 'T') + 'Z');
  if (Number.isNaN(when.getTime())) return '';
  return when.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
}

/** who sees your listening: blends only when you say yes, and a private
 * session that keeps plays out of everything for a few hours */
export function _maPrivacySection(): string {
  const p = _ma.privacy;
  if (!p) return '';
  const row = (key: string, name: string, sub: string, on: boolean) => `
        <div class="ma-row">
          <div class="ma-row-main">
            <span class="ma-logo ma-logo-key">${_PULSE}</span>
            <div class="ma-row-text">
              <div class="ma-row-name">${name}</div>
              <div class="ma-row-sub" id="ma-sub-${key}">${escapeHtml(sub)}</div>
            </div>
            <label class="ma-switch">
              <input type="checkbox" data-ma-privacy="${key}" aria-label="${name}"${on ? ' checked' : ''}>
              <span></span>
            </label>
          </div>
        </div>`;
  const ends = _maPrivateUntil(p.private_until);
  return `
    <section class="ma-section" aria-labelledby="ma-privacy-h">
      <h4 class="ma-section-title" id="ma-privacy-h">${i18nT('shellWindows.myAccount.privacy.title', { defaultValue: 'Your listening' })}</h4>
      <div class="ma-group">
        ${row(
          'share',
          i18nT('shellWindows.myAccount.privacy.share.label', {
            defaultValue: 'Share my listening',
          }),
          p.share_listening
            ? i18nT('shellWindows.myAccount.privacy.share.on', {
                defaultValue: 'On. Blends mix your plays with people here who also share theirs.',
              })
            : i18nT('shellWindows.myAccount.privacy.share.off', {
                defaultValue: 'Off. Nobody else on this server gets a blend made from your plays.',
              }),
          !!p.share_listening,
        )}
        ${row(
          'plays',
          i18nT('shellWindows.myAccount.privacy.plays.label', {
            defaultValue: 'Show what I play',
          }),
          p.share_plays
            ? i18nT('shellWindows.myAccount.privacy.plays.on', {
                defaultValue:
                  'On. People here can open what you play most and what you heard lately, as playlists.',
              })
            : i18nT('shellWindows.myAccount.privacy.plays.off', {
                defaultValue: "Off. Nobody else here gets a list of what you've played.",
              }),
          !!p.share_plays,
        )}
        ${row(
          'private',
          i18nT('shellWindows.myAccount.privacy.private.label', {
            defaultValue: 'Private session',
          }),
          p.private_session
            ? ends
              ? i18nT('shellWindows.myAccount.privacy.private.onUntil', {
                  defaultValue:
                    "On until {{until}}. What you play now isn't saved, scrobbled or used for your mixes.",
                  until: ends,
                })
              : i18nT('shellWindows.myAccount.privacy.private.on', {
                  defaultValue:
                    "On. What you play now isn't saved, scrobbled or used for your mixes.",
                })
            : i18nT('shellWindows.myAccount.privacy.private.off', {
                defaultValue:
                  "Plays in a private session aren't saved, scrobbled or used for your mixes. It turns itself off after 6 hours.",
              }),
          !!p.private_session,
        )}
      </div>
    </section>`;
}

async function _maPrivacyCall(body: Record<string, boolean>, said: (p: MaPrivacy) => string) {
  try {
    const res = await fetch('/api/profiles/me/listening-privacy', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    const data = (await res.json().catch(() => null)) as (MaPrivacy & { success?: boolean }) | null;
    if (!res.ok || !data || data.success === false) throw new Error('save failed');
    _ma.privacy = data;
    toast(said(data), 'success');
  } catch {
    toast(
      i18nT('shellWindows.myAccount.privacy.saveFailed', {
        defaultValue: "Couldn't save that. Try again.",
      }),
      'error',
    );
  }
  _maRender();
}

/** your own sidebar weather (#2163). the admin's lives in Settings and is
 * never shown here: the server answers each profile with its own */
function _maWeatherSection(): string {
  const w = _ma.weather;
  if (!w) return '';
  const open = _ma.open === 'weather';
  const loc = w.location;
  const trailing = open
    ? ''
    : `<button type="button" class="ma-btn ma-btn-outline" data-ma="toggle" data-id="weather" aria-expanded="false">${
        loc
          ? i18nT('shellWindows.myAccount.weather.change', { defaultValue: 'Change' })
          : i18nT('shellWindows.myAccount.weather.setUp', { defaultValue: 'Set up' })
      }</button>`;
  const sw = (key: string, label: string, on: boolean) => `
    <div class="ma-scrobble">
      <span>${label}</span>
      <label class="ma-switch">
        <input type="checkbox" data-ma-weather="${key}" aria-label="${label}"${on ? ' checked' : ''}>
        <span></span>
      </label>
    </div>`;
  const panel = open
    ? `
      <div class="ma-panel">
        ${_maField(
          'ma-wx-loc',
          i18nT('shellWindows.myAccount.weather.townLabel', { defaultValue: 'Your town' }),
          `<input class="ma-input" id="ma-wx-loc" type="text" autocomplete="off" spellcheck="false"
             placeholder="${i18nT('shellWindows.myAccount.weather.townPlaceholder', { defaultValue: 'ZIP or city, e.g. 97501 or Berlin' })}" value="${escapeHtml(loc?.query || '')}" data-submit="weather">`,
          i18nT('shellWindows.myAccount.weather.townHint', {
            defaultValue: 'Only you see this. The sidebar shows its weather and its local time.',
          }),
        )}
        ${
          loc
            ? sw(
                'celsius',
                i18nT('shellWindows.myAccount.weather.celsius', { defaultValue: 'Use °C' }),
                w.units === 'celsius',
              )
            : ''
        }
        ${
          loc
            ? sw(
                'holidays',
                i18nT('shellWindows.myAccount.weather.holidays', {
                  defaultValue: 'Holiday decorations',
                }),
                w.holidays !== false,
              )
            : ''
        }
        <div class="ma-actions">
          <button type="button" class="ma-btn ma-btn-quiet" data-ma="toggle" data-id="weather">${i18nT('shellWindows.myAccount.weather.cancel', { defaultValue: 'Cancel' })}</button>
          ${loc ? `<button type="button" class="ma-btn ma-btn-quiet" data-ma="wx-clear">${i18nT('shellWindows.myAccount.weather.turnOff', { defaultValue: 'Turn off' })}</button>` : ''}
          <button type="button" class="ma-btn ma-btn-primary" data-ma="wx-save">${i18nT('shellWindows.myAccount.weather.save', { defaultValue: 'Save' })}</button>
        </div>
      </div>`
    : '';
  return `
    <section class="ma-section" aria-labelledby="ma-weather-h">
      <h4 class="ma-section-title" id="ma-weather-h">${i18nT('shellWindows.myAccount.weather.title', { defaultValue: 'Sidebar weather' })}</h4>
      <div class="ma-group">
        <div class="ma-row${open ? ' is-open' : ''}">
          <div class="ma-row-main">
            <span class="ma-logo ma-logo-key">${_SUN}</span>
            <div class="ma-row-text">
              <div class="ma-row-name">${i18nT('shellWindows.myAccount.weather.rowName', { defaultValue: 'Weather' })}</div>
              <div class="ma-row-sub" id="ma-sub-weather">${escapeHtml(_maWeatherLine(w))}</div>
            </div>
            ${trailing}
          </div>
          ${panel}
        </div>
      </div>
    </section>`;
}

const _KEY = `<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="8" cy="15" r="4"/><path d="M10.8 12.2 20 3M16 7l3 3M14 9l2 2"/></svg>`;

/** the provider's logo when the admin set one, else a plain key. the url is
 * the admin's, so it is escaped like any other value and only https reaches
 * here (the server drops anything else) */
function _maSignInLogo(icon: string): string {
  if (icon.startsWith('https://')) {
    return `<span class="ma-logo"><img src="${escapeHtml(icon)}" alt="" onerror="this.style.display='none'"></span>`;
  }
  return `<span class="ma-logo ma-logo-key">${_KEY}</span>`;
}

function _maListeningCard(): string {
  const listening = _ma.data?.listening || {};
  const names = (listening.sources || [])
    .map((s) => _MA_SERVICES.find((x) => x.id === s)?.name || _MA_SOURCE_NAMES[s])
    .filter(Boolean) as string[];
  if (listening.scope === 'profile' && names.length) {
    return `
      <div class="ma-listening is-own">
        <div class="ma-listening-icon">${_PULSE}</div>
        <div>
          <div class="ma-listening-title">${i18nT('shellWindows.myAccount.listening.ownTitle', { defaultValue: 'Your listening is your own' })}</div>
          <div class="ma-listening-text">${i18nT('shellWindows.myAccount.listening.ownText', {
            defaultValue:
              'Stats, Recently Played and recommendations use your plays from {{names}}.',
            names: escapeHtml(
              names.join(i18nT('shellWindows.myAccount.listening.and', { defaultValue: ' and ' })),
            ),
          })}</div>
        </div>
      </div>`;
  }
  return `
    <div class="ma-listening">
      <div class="ma-listening-icon">${_PULSE}</div>
      <div>
        <div class="ma-listening-title">${i18nT('shellWindows.myAccount.listening.sharedTitle', { defaultValue: "You're on the shared listening history" })}</div>
        <div class="ma-listening-text">${i18nT('shellWindows.myAccount.listening.sharedText', {
          defaultValue:
            'Connect ListenBrainz or Last.fm below and your stats and recommendations become yours.',
        })}</div>
      </div>
    </div>`;
}

function _maLogo(src: string): string {
  return `<span class="ma-logo">${src ? `<img src="${src}" alt="" onerror="this.style.display='none'">` : ''}</span>`;
}

function _maServerRow(): string {
  const s = _ma.server || { type: 'none' as const };
  const meta = SERVER_META[s.type];
  if (s.type === 'none') {
    return `
      <div class="ma-row">
        <div class="ma-row-main">
          ${_maLogo('')}
          <div class="ma-row-text">
            <div class="ma-row-name">${i18nT('shellWindows.myAccount.server.mediaServer', { defaultValue: 'Media server' })}</div>
            <div class="ma-row-sub">${i18nT('shellWindows.myAccount.server.none', { defaultValue: 'No media server is set up yet. Ask your admin.' })}</div>
          </div>
        </div>
      </div>`;
  }
  const open = _ma.open === 'server';
  return `
    <div class="ma-row${open ? ' is-open' : ''}">
      <div class="ma-row-main">
        ${_maLogo(meta.logo)}
        <div class="ma-row-text">
          <div class="ma-row-name">${meta.name}</div>
          <div class="ma-row-sub">${_maServerLine(s)}</div>
        </div>
        <button type="button" class="ma-manage" data-ma="toggle" data-id="server" aria-expanded="${open}">
          ${
            open
              ? i18nT('shellWindows.myAccount.server.done', { defaultValue: 'Done' })
              : i18nT('shellWindows.myAccount.server.manage', { defaultValue: 'Manage' })
          }${open ? '' : _CHEVRON}
        </button>
      </div>
      ${open ? `<div class="ma-panel">${_maServerForm(s)}</div>` : ''}
    </div>`;
}

function _maServerLine(s: ServerModel): string {
  if (s.type === 'navidrome') {
    const own = s.navidromeLibraries?.find((l) => l.id === s.navidromeLibrary)?.name;
    const lib =
      s.navidromeOwn && own
        ? i18nT('shellWindows.myAccount.server.navidrome.ownLibrary', {
            defaultValue: ' Your library: {{name}}.',
            name: escapeHtml(own),
          })
        : '';
    return s.navidromeUser
      ? i18nT('shellWindows.myAccount.server.navidrome.signedIn', {
          defaultValue: 'Signed in as {{user}}. Your playlists sync to your own account.',
          user: escapeHtml(s.navidromeUser),
        }) + lib
      : i18nT('shellWindows.myAccount.server.navidrome.appAccount', {
          defaultValue: "Using the app's account. Sign in so the playlists you sync are yours.",
        });
  }
  if (s.type === 'plex') {
    const lib = s.plexLibrary
      ? i18nT('shellWindows.myAccount.server.plex.syncingTo', {
          defaultValue: ', syncing to {{library}}',
          library: escapeHtml(s.plexLibrary),
        })
      : '';
    return s.plexLinkedUser
      ? i18nT('shellWindows.myAccount.server.plex.linked', {
          defaultValue: "You're {{user}} on Plex{{library}}.",
          user: escapeHtml(s.plexLinkedUser),
          library: lib,
        })
      : i18nT('shellWindows.myAccount.server.plex.appAccount', {
          defaultValue:
            "Using the app's account{{library}}. Connect your Plex account to make it yours.",
          library: lib,
        });
  }
  const user = s.jellyUsers?.find((u) => u.id === s.jellyUser)?.name;
  const lib = s.jellyLibraries?.find((l) => l.id === s.jellyLibrary)?.name;
  if (user || lib) {
    if (user && lib)
      return i18nT('shellWindows.myAccount.server.jellyfin.syncingUserLibrary', {
        defaultValue: 'Syncing as {{user}} to {{library}}.',
        user: escapeHtml(user),
        library: escapeHtml(lib),
      });
    if (user)
      return i18nT('shellWindows.myAccount.server.jellyfin.syncingUser', {
        defaultValue: 'Syncing as {{user}}.',
        user: escapeHtml(user),
      });
    return i18nT('shellWindows.myAccount.server.jellyfin.syncingLibrary', {
      defaultValue: 'Syncing to {{library}}.',
      library: escapeHtml(lib),
    });
  }
  return i18nT('shellWindows.myAccount.server.jellyfin.defaultAccount', {
    defaultValue: "Using the admin's default user and library.",
  });
}

function _maField(id: string, label: string, control: string, hint = ''): string {
  return `
    <div class="ma-field">
      <label for="${id}">${label}</label>
      ${control}
      ${hint ? `<div class="ma-hint">${hint}</div>` : ''}
    </div>`;
}

function _maOptions(
  opts: Array<{ value: string; label: string }>,
  selected: string,
  empty: string,
): string {
  return `<option value="">${escapeHtml(empty)}</option>${opts
    .map(
      (o) =>
        `<option value="${escapeHtml(o.value)}"${o.value === selected ? ' selected' : ''}>${escapeHtml(o.label)}</option>`,
    )
    .join('')}`;
}

function _maServerForm(s: ServerModel): string {
  if (s.type === 'navidrome') {
    return `
      <p class="ma-panel-text">${i18nT('shellWindows.myAccount.server.navidrome.panelText', {
        defaultValue:
          'Log in with your own Navidrome user and the playlists you sync will belong to you there.',
      })}</p>
      ${_maField(
        'ma-nd-user',
        i18nT('shellWindows.myAccount.server.navidrome.userLabel', {
          defaultValue: 'Navidrome username',
        }),
        `<input class="ma-input" id="ma-nd-user" type="text" autocomplete="off" value="${escapeHtml(s.navidromeUser || '')}">`,
      )}
      ${_maField(
        'ma-nd-pass',
        i18nT('shellWindows.myAccount.server.navidrome.passLabel', {
          defaultValue: 'Navidrome password',
        }),
        `<input class="ma-input" id="ma-nd-pass" type="password" autocomplete="new-password" placeholder="${
          s.navidromeUser
            ? i18nT('shellWindows.myAccount.server.navidrome.saved', { defaultValue: 'Saved' })
            : ''
        }">`,
      )}
      <div class="ma-actions">
        ${
          s.navidromeUser
            ? `<button type="button" class="ma-btn ma-btn-quiet" data-ma="nd-clear">${i18nT('shellWindows.myAccount.server.useAppAccount', { defaultValue: 'Use app account' })}</button>`
            : ''
        }
        <button type="button" class="ma-btn ma-btn-primary" data-ma="nd-save">${i18nT('shellWindows.myAccount.server.save', { defaultValue: 'Save' })}</button>
      </div>
      ${_maNavidromeLibraryForm(s)}`;
  }
  if (s.type === 'plex') {
    const users = s.plexHomeUsers || [];
    const picked = users.find((u) => String(u.id) === s.plexHomeUserId);
    // connect with plex: proves the account on plex's own page, so it works
    // for everyone the server is shared with, not just plex home users
    const connect = `
      <div class="ma-actions">
        <button type="button" class="ma-btn ma-btn-primary" data-ma="plex-connect">${
          s.plexLinkedUser
            ? i18nT('shellWindows.myAccount.server.plex.connectDifferent', {
                defaultValue: 'Connect a different Plex account',
              })
            : i18nT('shellWindows.myAccount.server.plex.connect', {
                defaultValue: 'Connect with Plex',
              })
        }</button>
        ${
          s.plexLinkedUser
            ? `<button type="button" class="ma-btn ma-btn-quiet" data-ma="plex-unlink">${i18nT('shellWindows.myAccount.server.useAppAccount', { defaultValue: 'Use app account' })}</button>`
            : ''
        }
      </div>`;
    const who = users.length
      ? `
        <div class="ma-divider"></div>
        <p class="ma-panel-text">${i18nT('shellWindows.myAccount.server.plex.pickHomeUser', {
          defaultValue: 'Or pick a Plex Home user on this server.',
        })}</p>
        ${_maField(
          'ma-plex-user',
          i18nT('shellWindows.myAccount.server.plex.homeUserLabel', {
            defaultValue: 'Plex Home user',
          }),
          `<select class="ma-input" id="ma-plex-user">${_maOptions(
            users.map((u) => ({
              value: String(u.id),
              label:
                u.title +
                (u.protected
                  ? i18nT('shellWindows.myAccount.server.plex.pinSuffix', {
                      defaultValue: ' (PIN)',
                    })
                  : ''),
            })),
            s.plexHomeUserId || '',
            i18nT('shellWindows.myAccount.server.plex.useAppAccountOption', {
              defaultValue: "Use the app's account",
            }),
          )}</select>`,
        )}
        <div class="ma-field" id="ma-plex-pin-field"${picked?.protected ? '' : ' hidden'}>
          <label for="ma-plex-pin">${i18nT('shellWindows.myAccount.server.plex.pinLabel', { defaultValue: 'Plex profile PIN' })}</label>
          <input class="ma-input" id="ma-plex-pin" type="password" inputmode="numeric" autocomplete="off" placeholder="${i18nT('shellWindows.myAccount.server.plex.pinPlaceholder', { defaultValue: 'Used once to link, never saved' })}">
        </div>
        <div class="ma-actions">
          <button type="button" class="ma-btn ma-btn-quiet" data-ma="plex-link">${i18nT('shellWindows.myAccount.server.plex.linkHomeUser', { defaultValue: 'Link Home user' })}</button>
        </div>`
      : '';
    return `
      <p class="ma-panel-text">${i18nT('shellWindows.myAccount.server.plex.panelText', {
        defaultValue:
          'Connect your own Plex account. The playlists you sync belong to you there, and what you play on Plex stays in your own listening history.',
      })}</p>
      ${connect}
      ${who}
      <div class="ma-divider"></div>
      ${_maField(
        'ma-plex-lib',
        i18nT('shellWindows.myAccount.server.musicLibrary', { defaultValue: 'Music library' }),
        `<select class="ma-input" id="ma-plex-lib">${_maOptions(
          (s.plexLibraries || []).map((l) => ({ value: l, label: l })),
          s.plexLibrary || '',
          i18nT('shellWindows.myAccount.server.adminDefault', { defaultValue: "Admin's default" }),
        )}</select>`,
      )}
      <div class="ma-actions"><button type="button" class="ma-btn ma-btn-quiet" data-ma="plex-lib-save">${i18nT('shellWindows.myAccount.server.saveLibrary', { defaultValue: 'Save library' })}</button></div>`;
  }
  return `
    <p class="ma-panel-text">${i18nT('shellWindows.myAccount.server.jellyfin.panelText', {
      defaultValue: 'Choose which Jellyfin user and library your playlists sync to.',
    })}</p>
    ${
      (s.jellyUsers || []).length
        ? _maField(
            'ma-jf-user',
            i18nT('shellWindows.myAccount.server.jellyfin.userLabel', { defaultValue: 'User' }),
            `<select class="ma-input" id="ma-jf-user">${_maOptions(
              (s.jellyUsers || []).map((u) => ({ value: u.id, label: u.name })),
              s.jellyUser || '',
              i18nT('shellWindows.myAccount.server.adminDefault', {
                defaultValue: "Admin's default",
              }),
            )}</select>`,
          )
        : ''
    }
    ${_maField(
      'ma-jf-lib',
      i18nT('shellWindows.myAccount.server.musicLibrary', { defaultValue: 'Music library' }),
      `<select class="ma-input" id="ma-jf-lib">${_maOptions(
        (s.jellyLibraries || []).map((l) => ({ value: l.id, label: l.name })),
        s.jellyLibrary || '',
        i18nT('shellWindows.myAccount.server.adminDefault', { defaultValue: "Admin's default" }),
      )}</select>`,
    )}
    <div class="ma-actions"><button type="button" class="ma-btn ma-btn-primary" data-ma="jf-save">${i18nT('shellWindows.myAccount.server.save', { defaultValue: 'Save' })}</button></div>`;
}

/** an own library on navidrome (#2031): the library this profile's scans,
 * downloads and playlists use, picked from what its own login can see.
 * nothing for a profile on the shared library. */
function _maNavidromeLibraryForm(s: ServerModel): string {
  if (!s.navidromeOwn) return '';
  const libs = s.navidromeLibraries || [];
  if (!s.navidromeOwnSupported || !libs.length) {
    const why =
      s.navidromeOwnMessage ||
      i18nT('shellWindows.myAccount.navidrome.noLibrary', {
        defaultValue: 'Your Navidrome login sees no library yet. Ask your admin.',
      });
    return `
      <div class="ma-divider"></div>
      <p class="ma-panel-text">${i18nT('shellWindows.myAccount.navidrome.ownLibrary', { defaultValue: 'You have your own library.' })}</p>
      <div class="ma-hint" id="ma-nd-lib-note">${escapeHtml(why)}</div>`;
  }
  return `
    <div class="ma-divider"></div>
    <p class="ma-panel-text">${i18nT('shellWindows.myAccount.navidrome.ownLibraryPick', {
      defaultValue:
        'You have your own library. Pick the Navidrome library that is yours: its scans, your downloads and your playlists use it.',
    })}</p>
    ${_maField(
      'ma-nd-lib',
      i18nT('shellWindows.myAccount.navidrome.yourLibrary', { defaultValue: 'Your library' }),
      `<select class="ma-input" id="ma-nd-lib">${_maOptions(
        libs.map((l) => ({
          value: l.id,
          label: l.shared
            ? i18nT('shellWindows.myAccount.navidrome.sharedLibrary', {
                defaultValue: '{{name}} (shared)',
                name: l.name,
              })
            : l.name,
        })),
        s.navidromeLibrary || '',
        i18nT('shellWindows.myAccount.navidrome.pickLibrary', {
          defaultValue: 'Pick your library',
        }),
      )}</select>`,
    )}
    <div class="ma-actions"><button type="button" class="ma-btn ma-btn-quiet" data-ma="nd-lib-save">${i18nT('shellWindows.myAccount.server.saveLibrary', { defaultValue: 'Save library' })}</button></div>`;
}

/** listening that isn't a music-service row: a linked media-server user */
const _MA_SOURCE_NAMES: Record<string, string> = { plex: 'Plex', jellyfin: 'Jellyfin' };

/** scrobbling your own plays: a switch for listenbrainz (it reuses the
 * token), sign in for last.fm (writing scrobbles takes a session). nothing
 * when the server can't do it for you */
function _maScrobbleLine(svc: MaService): string {
  const sc = _ma.scrobbling;
  if (!sc || sc.managed_in_settings) return '';
  if (svc.id === 'listenbrainz') {
    if (!sc.listenbrainz?.available) return '';
    const on = !!sc.listenbrainz.enabled;
    return `
      <div class="ma-scrobble">
        <span>${
          on
            ? i18nT('shellWindows.myAccount.scrobble.listenbrainzOn', {
                defaultValue: 'Scrobbling your plays to ListenBrainz',
              })
            : i18nT('shellWindows.myAccount.scrobble.listenbrainzOff', {
                defaultValue: 'Scrobble your plays to ListenBrainz',
              })
        }</span>
        <label class="ma-switch" title="${i18nT('shellWindows.myAccount.scrobble.listenbrainzTitle', { defaultValue: 'Send what you play from now on to your ListenBrainz' })}">
          <input type="checkbox" data-ma-scrobble="listenbrainz" aria-label="${i18nT('shellWindows.myAccount.scrobble.listenbrainzOff', { defaultValue: 'Scrobble your plays to ListenBrainz' })}"${on ? ' checked' : ''}>
          <span></span>
        </label>
      </div>`;
  }
  if (svc.id === 'lastfm') {
    if (!sc.lastfm?.available) return '';
    if (sc.lastfm.connected) {
      return `
        <div class="ma-scrobble">
          <span>${i18nT('shellWindows.myAccount.scrobble.lastfmOn', {
            defaultValue: 'Scrobbling your plays to <b>{{user}}</b>',
            user: escapeHtml(
              sc.lastfm.user ||
                i18nT('shellWindows.myAccount.scrobble.yourLastfm', {
                  defaultValue: 'your Last.fm',
                }),
            ),
          })}</span>
          <button type="button" class="ma-btn ma-btn-quiet" data-ma="scrobble-stop">${i18nT('shellWindows.myAccount.scrobble.stop', { defaultValue: 'Stop' })}</button>
        </div>`;
    }
    return `
      <div class="ma-scrobble">
        <span>${i18nT('shellWindows.myAccount.scrobble.lastfmOff', { defaultValue: 'Scrobble your plays to Last.fm' })}</span>
        <button type="button" class="ma-btn ma-btn-outline" data-ma="scrobble-signin">${i18nT('shellWindows.myAccount.scrobble.signIn', { defaultValue: 'Sign in' })}</button>
      </div>`;
  }
  return '';
}

function _maServiceRow(svc: MaService): string {
  const c = _ma.data?.connections?.[svc.id] || {};
  const connected = !!c.connected;
  const open = _ma.open === svc.id;
  const sub = connected
    ? `${escapeHtml(
        c.account ||
          i18nT('shellWindows.myAccount.service.connected', { defaultValue: 'Connected' }),
      )}${
        svc.history
          ? i18nT('shellWindows.myAccount.service.listeningHistorySuffix', {
              defaultValue: ' · listening history',
            })
          : i18nT('shellWindows.myAccount.service.yourPlaylistsSuffix', {
              defaultValue: ' · your playlists',
            })
      }`
    : escapeHtml(svc.blurb);

  let trailing: string;
  if (connected) {
    trailing = `
      <button type="button" class="ma-state" data-ma="toggle" data-id="${svc.id}" aria-expanded="${open}"
        aria-label="${i18nT('shellWindows.myAccount.service.connectedAria', {
          defaultValue: '{{name}} connected, show options',
          name: svc.name,
        })}">
        <span class="ma-dot"></span>${i18nT('shellWindows.myAccount.service.connected', { defaultValue: 'Connected' })}
      </button>`;
  } else if (open) {
    trailing = '';
  } else {
    const connectLabel = i18nT('shellWindows.myAccount.service.connect', {
      defaultValue: 'Connect',
    });
    trailing =
      svc.kind === 'oauth'
        ? `<button type="button" class="ma-btn ma-btn-outline" data-ma="oauth" data-id="${svc.id}">${connectLabel}</button>`
        : `<button type="button" class="ma-btn ma-btn-outline" data-ma="toggle" data-id="${svc.id}" aria-expanded="false">${connectLabel}</button>`;
  }

  let panel = '';
  if (open && connected) {
    panel = `
      <div class="ma-panel ma-panel-row">
        ${
          svc.history
            ? `<button type="button" class="ma-btn ma-btn-quiet" data-ma="sync" data-id="${svc.id}">${i18nT('shellWindows.myAccount.service.syncNow', { defaultValue: 'Sync now' })}</button>`
            : ''
        }
        <button type="button" class="ma-btn ma-btn-danger" data-ma="disconnect" data-id="${svc.id}">${i18nT('shellWindows.myAccount.service.disconnect', { defaultValue: 'Disconnect' })}</button>
      </div>`;
  } else if (open) {
    const type = svc.kind === 'username' ? 'text' : 'password';
    panel = `
      <div class="ma-panel">
        ${_maField(
          `ma-in-${svc.id}`,
          svc.label || svc.name,
          `<input class="ma-input" id="ma-in-${svc.id}" type="${type}" autocomplete="off" spellcheck="false"
             placeholder="${escapeHtml(svc.placeholder || '')}" data-submit="${svc.id}">`,
          escapeHtml(svc.help || ''),
        )}
        <div class="ma-actions">
          <button type="button" class="ma-btn ma-btn-quiet" data-ma="toggle" data-id="${svc.id}">${i18nT('shellWindows.myAccount.service.cancel', { defaultValue: 'Cancel' })}</button>
          <button type="button" class="ma-btn ma-btn-primary" data-ma="save" data-id="${svc.id}">${i18nT('shellWindows.myAccount.service.connect', { defaultValue: 'Connect' })}</button>
        </div>
      </div>`;
  }

  return `
    <div class="ma-row${open ? ' is-open' : ''}${!connected && open ? ' is-connecting' : ''}" style="--ma-brand-soft:${_maBrandSoft(svc.id)}">
      <div class="ma-row-main">
        ${_maLogo(svc.logo)}
        <div class="ma-row-text">
          <div class="ma-row-name">${svc.name}</div>
          <div class="ma-row-sub" id="ma-sub-${svc.id}">${sub}</div>
        </div>
        ${trailing}
      </div>
      ${svc.history ? `<div class="ma-import" id="ma-import-${svc.id}" hidden></div>` : ''}
      ${_maScrobbleLine(svc)}
      ${panel}
    </div>`;
}

function _maBrandSoft(id: ServiceId): string {
  return {
    spotify: 'rgba(29,185,84,0.06)',
    tidal: 'rgba(0,207,232,0.06)',
    listenbrainz: 'rgba(235,116,59,0.06)',
    lastfm: 'rgba(213,16,7,0.06)',
  }[id];
}

/** the import line and bar, patched in place so a poll never wipes what
 * someone is typing in another row */
function _maPaintImport(s: 'listenbrainz' | 'lastfm'): void {
  const box = document.getElementById(`ma-import-${s}`);
  const subEl = document.getElementById(`ma-sub-${s}`);
  const st = _ma.imports[s];
  const account = _ma.data?.connections?.[s]?.account || '';
  if (!box || !subEl) return;
  if (!st) {
    box.hidden = true;
    return;
  }
  if (st.running) {
    const pct = Math.max(0, Math.min(100, Math.round(Number(st.progress) || 0)));
    const done = st.imported || 0;
    const total = st.total_scrobbles || 0;
    subEl.textContent = i18nT('shellWindows.myAccount.import.importing', {
      defaultValue: '{{account}} · importing your history',
      account,
    });
    box.hidden = false;
    box.innerHTML = `
      <div class="ma-bar" role="progressbar" aria-label="${i18nT('shellWindows.myAccount.import.progressAria', { defaultValue: 'Import progress' })}" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct}">
        <span style="width:${pct}%"></span>
      </div>
      <div class="ma-import-text"><span>${
        total
          ? i18nT('shellWindows.myAccount.import.plays', {
              defaultValue: '{{done}} of {{total}} plays',
              done: done.toLocaleString(),
              total: total.toLocaleString(),
            })
          : i18nT('shellWindows.myAccount.import.starting', { defaultValue: 'Getting started' })
      }${i18nT('shellWindows.myAccount.import.fillsIn', { defaultValue: '. Your stats fill in as it goes.' })}</span><span class="ma-pct">${pct}%</span></div>`;
    return;
  }
  box.hidden = true;
  if (st.status === 'error') {
    subEl.innerHTML = `${escapeHtml(account)} · <span class="ma-warn">${i18nT('shellWindows.myAccount.import.error', { defaultValue: 'last import hit a problem, it tries again hourly' })}</span>`;
  } else {
    const when = _maAgo(st.last_success_at);
    subEl.textContent = `${i18nT('shellWindows.myAccount.import.history', {
      defaultValue: '{{account}} · listening history',
      account,
    })}${when ? i18nT('shellWindows.myAccount.import.synced', { defaultValue: ', synced {{when}}', when }) : ''}`;
  }
}

function _maAgo(stamp: string | null | undefined): string {
  if (!stamp) return '';
  // importer stamps are utc without a zone
  const t = Date.parse(`${stamp.replace(' ', 'T')}Z`);
  if (Number.isNaN(t)) return '';
  const mins = Math.max(0, Math.round((Date.now() - t) / 60000));
  if (mins < 1) return i18nT('shellWindows.myAccount.ago.justNow', { defaultValue: 'just now' });
  if (mins < 60)
    return i18nT('shellWindows.myAccount.ago.minutes', {
      defaultValue: '{{mins}} min ago',
      mins,
    });
  const hours = Math.round(mins / 60);
  if (hours < 24)
    return i18nT('shellWindows.myAccount.ago.hours', {
      defaultValue: '{{hours}} hr ago',
      hours,
    });
  const days = Math.round(hours / 24);
  return i18nT('shellWindows.myAccount.ago.days', {
    count: days,
    defaultValue_one: '{{count}} day ago',
    defaultValue_other: '{{count}} days ago',
  });
}

// ── events ──────────────────────────────────────────────────────────────────

/** ask an admin to switch a feature on (#2304) */
async function askForFeature(feature: string): Promise<void> {
  try {
    const res = await fetch('/api/profiles/me/feature-requests', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ feature }),
    });
    const data = (await res.json()) as { success?: boolean; error?: string };
    if (!res.ok || !data.success) {
      toast(
        data.error ||
          i18nT('shellWindows.myAccount.feature.sendFailed', {
            defaultValue: 'Could not send that. Try again.',
          }),
        'error',
      );
      return;
    }
    if (_ma.features && !_ma.features.pending.includes(feature)) _ma.features.pending.push(feature);
    toast(
      i18nT('shellWindows.myAccount.feature.asked', {
        defaultValue: "Asked {{who}}. You'll hear when it's answered.",
        who:
          _ma.adminName ||
          i18nT('shellWindows.myAccount.yourAdmin', { defaultValue: 'your admin' }),
      }),
      'success',
    );
    _maRender();
  } catch {
    toast(
      i18nT('shellWindows.myAccount.feature.sendFailed', {
        defaultValue: 'Could not send that. Try again.',
      }),
      'error',
    );
  }
}

function _maOnClick(e: Event): void {
  const overlay = e.currentTarget as HTMLElement;
  if (e.target === overlay) {
    closeMyAccountsModal();
    return;
  }
  const btn = (e.target as HTMLElement).closest<HTMLElement>('[data-ma]');
  if (!btn) return;
  const id = btn.dataset.id || '';
  switch (btn.dataset.ma) {
    case 'close':
      closeMyAccountsModal();
      break;
    case 'toggle':
      _ma.open = _ma.open === id ? null : id;
      _maRender();
      break;
    case 'oauth':
      connectMyAccount(id);
      break;
    case 'ask-feature':
      void askForFeature(id);
      break;
    case 'save':
      void saveMyAccountToken(id);
      break;
    case 'disconnect':
      void disconnectMyAccount(id);
      break;
    case 'sync':
      void _maSyncNow(id as 'listenbrainz' | 'lastfm');
      break;
    case 'nd-save':
      void _maNavidromeSave();
      break;
    case 'nd-clear':
      void _maServerCall(
        '/api/profiles/me/navidrome-login',
        'DELETE',
        null,
        i18nT('shellWindows.myAccount.toast.navidromeCleared', {
          defaultValue: "Navidrome login removed, using the app's account",
        }),
      );
      break;
    case 'plex-link':
      void _maPlexLink();
      break;
    case 'plex-connect':
      void _maPlexConnect(btn);
      break;
    case 'oidc-connect':
      // a page navigation: the provider sends the browser back here after.
      // appURL: location.assign gets no sub-path from url-base.js
      // connecting asks you to confirm it's you first (src/shell/step-up.ts)
      void confirmThenGo(appURL(OIDC_CONNECT_URL));
      break;
    case 'oidc-disconnect':
      void _maServerCall(
        '/api/profiles/me/oidc',
        'DELETE',
        null,
        i18nT('shellWindows.myAccount.toast.disconnected', { defaultValue: 'Disconnected' }),
      );
      break;
    case 'key-make':
      void _maMakeKey();
      break;
    case 'key-revoke':
      void _maRevokeKey(id);
      break;
    case 'plex-unlink':
      void _maServerCall(
        '/api/profiles/me/plex-home-user',
        'DELETE',
        null,
        i18nT('shellWindows.myAccount.toast.plexUnlinked', {
          defaultValue: "Plex user unlinked, using the app's account",
        }),
      );
      break;
    case 'nd-lib-save':
      if (!_maValue('ma-nd-lib')) {
        toast(
          i18nT('shellWindows.myAccount.toast.pickLibrary', {
            defaultValue: 'Pick your library first',
          }),
          'error',
        );
        break;
      }
      void _maServerCall(
        '/api/profiles/me/server-library',
        'POST',
        { server_type: 'navidrome', library_id: _maValue('ma-nd-lib') },
        i18nT('shellWindows.myAccount.toast.navidromeLibrarySaved', {
          defaultValue: 'Navidrome library saved',
        }),
      );
      break;
    case 'plex-lib-save':
      void _maServerCall(
        '/api/profiles/me/server-library',
        'POST',
        {
          server_type: 'plex',
          library_id: _maValue('ma-plex-lib') || null,
        },
        i18nT('shellWindows.myAccount.toast.plexLibrarySaved', {
          defaultValue: 'Plex library saved',
        }),
      );
      break;
    case 'scrobble-signin':
      void _maLastfmScrobbleSignIn(btn);
      break;
    case 'wx-save': {
      const place = _maValue('ma-wx-loc');
      if (!place) {
        toast(
          i18nT('shellWindows.myAccount.weather.typePlace', {
            defaultValue: 'Type your town or ZIP first',
          }),
          'info',
        );
        break;
      }
      void _maWeatherCall('/location', { location: place }, (w) =>
        w.location?.name
          ? i18nT('shellWindows.myAccount.weather.toastSet', {
              defaultValue: 'Weather set to {{name}}',
              name: w.location.name,
            })
          : i18nT('shellWindows.myAccount.weather.toastSaved', {
              defaultValue: 'Weather saved',
            }),
      );
      break;
    }
    case 'wx-clear':
      void _maWeatherCall('/location', { location: '' }, () =>
        i18nT('shellWindows.myAccount.weather.toastOff', {
          defaultValue: 'Sidebar weather turned off',
        }),
      );
      break;
    case 'scrobble-stop':
      void _maScrobbleCall(
        '/api/profiles/me/lastfm/scrobble',
        'DELETE',
        null,
        i18nT('shellWindows.myAccount.scrobble.stoppedLastfm', {
          defaultValue: 'Stopped scrobbling to Last.fm',
        }),
      );
      break;
    case 'jf-save':
      void _maServerCall(
        '/api/profiles/me/server-library',
        'POST',
        {
          server_type: 'jellyfin',
          user_id: _maValue('ma-jf-user') || null,
          library_id: _maValue('ma-jf-lib') || null,
        },
        i18nT('shellWindows.myAccount.toast.jellyfinSaved', {
          defaultValue: 'Jellyfin settings saved',
        }),
      );
      break;
  }
}

function _maOnChange(e: Event): void {
  const el = e.target as HTMLElement;
  if (el instanceof HTMLInputElement && el.dataset.maPrivacy) {
    const on = el.checked;
    if (el.dataset.maPrivacy === 'share') {
      void _maPrivacyCall({ share_listening: on }, () =>
        on
          ? i18nT('shellWindows.myAccount.privacy.toast.shareOn', {
              defaultValue: 'Sharing your listening for blends',
            })
          : i18nT('shellWindows.myAccount.privacy.toast.shareOff', {
              defaultValue: 'Your listening is just yours now',
            }),
      );
    } else if (el.dataset.maPrivacy === 'plays') {
      void _maPrivacyCall({ share_plays: on }, () =>
        on
          ? i18nT('shellWindows.myAccount.privacy.toast.playsOn', {
              defaultValue: 'People here can see what you play',
            })
          : i18nT('shellWindows.myAccount.privacy.toast.playsOff', {
              defaultValue: "What you've played is just yours now",
            }),
      );
    } else {
      void _maPrivacyCall({ private_session: on }, (p) => {
        const ends = _maPrivateUntil(p.private_until);
        return on
          ? ends
            ? i18nT('shellWindows.myAccount.privacy.toast.privateOnUntil', {
                defaultValue: 'Private session on until {{until}}',
                until: ends,
              })
            : i18nT('shellWindows.myAccount.privacy.toast.privateOn', {
                defaultValue: 'Private session on',
              })
          : i18nT('shellWindows.myAccount.privacy.toast.privateOff', {
              defaultValue: 'Private session off',
            });
      });
    }
    return;
  }
  if (el instanceof HTMLInputElement && el.dataset.maWeather) {
    const on = el.checked;
    if (el.dataset.maWeather === 'celsius') {
      void _maWeatherCall(
        '/units',
        { use_celsius: on },
        () =>
          i18nT('shellWindows.myAccount.weather.toastUnits', {
            defaultValue: 'Using °{{unit}}',
            unit: on ? 'C' : 'F',
          }),
        true,
      );
    } else {
      void _maWeatherCall(
        '/holidays',
        { enabled: on },
        () =>
          on
            ? i18nT('shellWindows.myAccount.weather.toastHolidaysOn', {
                defaultValue: 'Holiday decorations on',
              })
            : i18nT('shellWindows.myAccount.weather.toastHolidaysOff', {
                defaultValue: 'Holiday decorations off',
              }),
        true,
      );
    }
    return;
  }
  if (el instanceof HTMLInputElement && el.dataset.maScrobble === 'listenbrainz') {
    void _maScrobbleCall(
      '/api/profiles/me/listenbrainz/scrobble',
      'POST',
      { enabled: el.checked },
      el.checked
        ? i18nT('shellWindows.myAccount.scrobble.startedListenbrainz', {
            defaultValue: 'Scrobbling to ListenBrainz',
          })
        : i18nT('shellWindows.myAccount.scrobble.stoppedListenbrainz', {
            defaultValue: 'Stopped scrobbling to ListenBrainz',
          }),
    );
    return;
  }
  if (el.id !== 'ma-plex-user') return;
  const users = _ma.server?.plexHomeUsers || [];
  const picked = users.find((u) => String(u.id) === (el as HTMLSelectElement).value);
  const pin = document.getElementById('ma-plex-pin-field');
  if (pin) pin.hidden = !picked?.protected;
}

/** enter in a connect box connects */
function _maOnFieldKey(e: KeyboardEvent): void {
  const el = e.target as HTMLElement;
  if (e.key !== 'Enter' || !el.dataset.submit) return;
  e.preventDefault();
  if (el.dataset.submit === 'weather') {
    (document.querySelector('[data-ma="wx-save"]') as HTMLElement | null)?.click();
    return;
  }
  void saveMyAccountToken(el.dataset.submit);
}

function _maValue(id: string): string {
  const el = document.getElementById(id) as HTMLInputElement | HTMLSelectElement | null;
  return (el?.value || '').trim();
}

// ── actions ─────────────────────────────────────────────────────────────────

export function connectMyAccount(serviceId: string): void {
  const svc = _MA_SERVICES.find((s) => s.id === serviceId);
  if (!svc || !svc.connect) return;
  const popup = window.open(
    svc.connect(_maProfile().id),
    'soulsync-connect-' + serviceId,
    'width=560,height=720,menubar=no,toolbar=no',
  );
  // reload once the popup closes, give the callback a moment to persist
  const timer = setInterval(() => {
    if (!popup || popup.closed) {
      clearInterval(timer);
      setTimeout(() => void _maLoad(), 600);
    }
  }, 800);
}

export async function saveMyAccountToken(serviceId: string): Promise<void> {
  const svc = _MA_SERVICES.find((s) => s.id === serviceId);
  if (!svc || !svc.saveUrl) return;
  const value = _maValue(`ma-in-${serviceId}`);
  if (!value) {
    toast(
      svc.kind === 'username'
        ? i18nT('shellWindows.myAccount.service.typeUsername', {
            defaultValue: 'Type your username first',
          })
        : i18nT('shellWindows.myAccount.service.pasteToken', {
            defaultValue: 'Paste your token first',
          }),
      'info',
    );
    return;
  }
  const btn = document.querySelector<HTMLButtonElement>(`[data-ma="save"][data-id="${serviceId}"]`);
  if (btn) {
    btn.disabled = true;
    btn.textContent = i18nT('shellWindows.myAccount.service.connecting', {
      defaultValue: 'Connecting…',
    });
  }
  try {
    const res = await fetch(svc.saveUrl, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(svc.kind === 'username' ? { username: value } : { token: value }),
    });
    const data = (await res.json()) as { success?: boolean; error?: string };
    if (data.success) {
      toast(
        svc.history
          ? i18nT('shellWindows.myAccount.service.connectedHistory', {
              defaultValue: '{{name}} connected, importing your listening history',
              name: svc.name,
            })
          : i18nT('shellWindows.myAccount.service.connectedToast', {
              defaultValue: '{{name}} connected',
              name: svc.name,
            }),
        'success',
      );
      if (serviceId === 'listenbrainz') window._invalidateListenBrainzCache?.();
      _ma.open = null;
      await _maLoad();
      return;
    }
    toast(
      data.error ||
        i18nT('shellWindows.myAccount.service.connectFailed', {
          defaultValue: 'Could not connect',
        }),
      'error',
    );
  } catch {
    toast(
      i18nT('shellWindows.myAccount.service.connectFailed', {
        defaultValue: 'Could not connect',
      }),
      'error',
    );
  }
  if (btn) {
    btn.disabled = false;
    btn.textContent = i18nT('shellWindows.myAccount.service.connect', { defaultValue: 'Connect' });
  }
}

export async function disconnectMyAccount(serviceId: string): Promise<void> {
  const svc = _MA_SERVICES.find((s) => s.id === serviceId);
  const name = svc?.name || serviceId;
  const ok = window.showConfirmDialog
    ? await window.showConfirmDialog({
        title: i18nT('shellWindows.myAccount.service.disconnectTitle', {
          defaultValue: 'Disconnect {{name}}?',
          name,
        }),
        message: svc?.history
          ? i18nT('shellWindows.myAccount.service.disconnectHistoryMessage', {
              defaultValue:
                'Your stats go back to the shared history unless your other service is still connected. Plays already imported stay put if you reconnect.',
            })
          : i18nT('shellWindows.myAccount.service.disconnectMessage', {
              defaultValue: 'Playlists go back to the app account.',
            }),
        confirmText: i18nT('shellWindows.myAccount.service.disconnectConfirm', {
          defaultValue: 'Disconnect',
        }),
        destructive: true,
      })
    : true;
  if (!ok) return;
  try {
    const res = await fetch(`/api/profiles/me/connections/${serviceId}/disconnect`, {
      method: 'POST',
    });
    const data = (await res.json()) as { success?: boolean; error?: string };
    if (data.success) {
      toast(
        i18nT('shellWindows.myAccount.service.disconnectedToast', {
          defaultValue: '{{name}} disconnected',
          name,
        }),
        'success',
      );
      if (serviceId === 'listenbrainz') window._invalidateListenBrainzCache?.();
      _ma.open = null;
      delete _ma.imports[serviceId as 'listenbrainz' | 'lastfm'];
      await _maLoad();
    } else {
      toast(
        data.error ||
          i18nT('shellWindows.myAccount.service.disconnectFailed', {
            defaultValue: 'Disconnect failed',
          }),
        'error',
      );
    }
  } catch {
    toast(
      i18nT('shellWindows.myAccount.service.disconnectFailed', {
        defaultValue: 'Disconnect failed',
      }),
      'error',
    );
  }
}

async function _maReloadKeys(): Promise<void> {
  _ma.keys = await _maJson<MyKeys>('/api/profiles/me/api-keys');
  _maRender();
}

async function _maMakeKey(): Promise<void> {
  const label = _maValue('ma-key-label');
  const scope = _maValue('ma-key-scope');
  if (!scope) return;
  const raw = await makeKey(label, scope, toast);
  if (!raw) return;
  _ma.madeKey = raw;
  await _maReloadKeys();
  document.getElementById('ma-key-made')?.focus();
}

async function _maRevokeKey(id: string): Promise<void> {
  if (!id) return;
  const ok =
    typeof window.showConfirmDialog === 'function'
      ? await window.showConfirmDialog({
          title: i18nT('shellWindows.myAccount.apiKey.revokeTitle', {
            defaultValue: 'Revoke this key?',
          }),
          message: i18nT('shellWindows.myAccount.apiKey.revokeMessage', {
            defaultValue: 'Anything using it stops working right away.',
          }),
          confirmText: i18nT('shellWindows.myAccount.apiKey.revokeConfirm', {
            defaultValue: 'Revoke',
          }),
          destructive: true,
        })
      : true;
  if (!ok || !(await revokeKey(id, toast))) return;
  _ma.madeKey = null;
  await _maReloadKeys();
}

async function _maSyncNow(service: 'listenbrainz' | 'lastfm'): Promise<void> {
  try {
    const res = await fetch(`/api/${service}/listening-import/run`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
    });
    const data = (await res.json()) as { success?: boolean; error?: string; status?: string };
    if (!data.success) {
      toast(
        data.error ||
          i18nT('shellWindows.myAccount.import.syncFailed', {
            defaultValue: 'Could not start the sync',
          }),
        'error',
      );
      return;
    }
    toast(
      data.status === 'skipped'
        ? i18nT('shellWindows.myAccount.import.alreadySyncing', {
            defaultValue: 'Already syncing',
          })
        : i18nT('shellWindows.myAccount.import.syncing', {
            defaultValue: 'Syncing your listening history',
          }),
      'info',
    );
    _ma.open = null;
    _maRender();
    await _maLoadImports();
  } catch {
    toast(
      i18nT('shellWindows.myAccount.import.syncFailed', {
        defaultValue: 'Could not start the sync',
      }),
      'error',
    );
  }
}

async function _maServerCall(
  url: string,
  method: string,
  body: unknown,
  done: string,
): Promise<boolean> {
  try {
    const res = await fetch(url, {
      method,
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
    const data = (await res.json()) as { success?: boolean; error?: string };
    if (data.success === false) {
      toast(
        data.error ||
          i18nT('shellWindows.myAccount.toast.saveFailed', {
            defaultValue: 'Could not save that',
          }),
        'error',
      );
      return false;
    }
    toast(done, 'success');
    _ma.open = null;
    await _maLoad();
    return true;
  } catch {
    toast(
      i18nT('shellWindows.myAccount.toast.saveFailed', { defaultValue: 'Could not save that' }),
      'error',
    );
    return false;
  }
}

async function _maNavidromeSave(): Promise<void> {
  const username = _maValue('ma-nd-user');
  const password = (document.getElementById('ma-nd-pass') as HTMLInputElement | null)?.value || '';
  if (!username || !password) {
    toast(
      i18nT('shellWindows.myAccount.toast.navidromeCredentials', {
        defaultValue: 'Enter your Navidrome username and password',
      }),
      'error',
    );
    return;
  }
  await _maServerCall(
    '/api/profiles/me/navidrome-login',
    'POST',
    { username, password },
    i18nT('shellWindows.myAccount.toast.navidromeSaved', {
      defaultValue: 'Playlists you sync will belong to {{username}} in Navidrome',
      username,
    }),
  );
}

async function _maPlexLink(): Promise<void> {
  const userId = _maValue('ma-plex-user');
  if (!userId) {
    toast(
      i18nT('shellWindows.myAccount.toast.pickPlexUser', {
        defaultValue: 'Pick your Plex user first',
      }),
      'error',
    );
    return;
  }
  const pin = (document.getElementById('ma-plex-pin') as HTMLInputElement | null)?.value || '';
  await _maServerCall(
    '/api/profiles/me/plex-home-user',
    'POST',
    { user_id: userId, pin },
    i18nT('shellWindows.myAccount.toast.plexLinked', {
      defaultValue: 'Plex user linked, the playlists you sync belong to you there',
    }),
  );
}

const _MA_PLEX_POLL_MS = 1500;
const _MA_PLEX_GIVE_UP_MS = 4 * 60_000;

async function _maPost(
  url: string,
): Promise<{ ok: boolean; body: Record<string, unknown> } | null> {
  try {
    const res = await fetch(url, { method: 'POST', headers: { Accept: 'application/json' } });
    let body: Record<string, unknown> = {};
    try {
      body = (await res.json()) as Record<string, unknown>;
    } catch {
      // the status says enough
    }
    return { ok: res.ok, body };
  } catch {
    return null;
  }
}

/** the server's error message, or the fallback when it sent none */
function _maError(body: Record<string, unknown> | undefined, fallback: string): string {
  return typeof body?.error === 'string' && body.error ? body.error : fallback;
}

/**
 * connect with plex: plex's own page in a popup (opened straight from the
 * click so a blocker lets it through), then poll until plex says yes
 */
export async function _maPlexConnect(
  button: HTMLElement | null,
  openPopup: () => Window | null = () =>
    window.open('', 'soulsync-plex-connect', 'width=520,height=720'),
  sleep: (ms: number) => Promise<void> = (ms) => new Promise((r) => setTimeout(r, ms)),
): Promise<boolean> {
  const btn = button instanceof HTMLButtonElement ? button : null;
  const label = btn?.textContent || '';
  if (btn) {
    btn.disabled = true;
    btn.textContent = i18nT('shellWindows.myAccount.plex.waiting', {
      defaultValue: 'Waiting for Plex...',
    });
  }
  const popup = openPopup();
  try {
    const start = await _maPost('/api/profiles/me/plex-connect/start');
    const url = start?.body.url;
    if (!start?.ok || typeof url !== 'string') {
      popup?.close();
      toast(
        _maError(
          start?.body,
          i18nT('shellWindows.myAccount.plex.unreachable', {
            defaultValue: "Couldn't reach Plex. Try again in a moment.",
          }),
        ),
        'error',
      );
      return false;
    }
    if (popup) popup.location.href = url;
    else window.open(url, '_blank', 'noopener');
    const until = Date.now() + _MA_PLEX_GIVE_UP_MS;
    while (Date.now() < until) {
      await sleep(_MA_PLEX_POLL_MS);
      const check = await _maPost('/api/profiles/me/plex-connect/check');
      if (!check) continue; // a blip; keep waiting
      if (!check.ok) {
        popup?.close();
        toast(
          _maError(
            check.body,
            i18nT('shellWindows.myAccount.plex.failed', {
              defaultValue: 'Connecting with Plex failed. Try again.',
            }),
          ),
          'error',
        );
        return false;
      }
      if (check.body.pending) {
        if (popup?.closed) {
          // closed without approving: one last look, then stop
          const last = await _maPost('/api/profiles/me/plex-connect/check');
          if (!(last?.ok && last.body.pending === false)) {
            toast(
              i18nT('shellWindows.myAccount.plex.cancelled', {
                defaultValue: 'Connecting with Plex was cancelled',
              }),
              'info',
            );
            return false;
          }
          check.body = last.body;
        } else {
          continue;
        }
      }
      popup?.close();
      const who =
        typeof check.body.title === 'string' && check.body.title
          ? check.body.title
          : i18nT('shellWindows.myAccount.plex.you', { defaultValue: 'you' });
      toast(
        i18nT('shellWindows.myAccount.plex.connectedAs', {
          defaultValue: 'Connected to Plex as {{who}}',
          who,
        }),
        'success',
      );
      _ma.open = null;
      await _maLoad();
      return true;
    }
    popup?.close();
    toast(
      i18nT('shellWindows.myAccount.plex.timedOut', {
        defaultValue: 'Connecting with Plex timed out. Try again.',
      }),
      'error',
    );
    return false;
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = label;
    }
  }
}

/**
 * change your own sidebar weather, then redraw the row from what the server
 * holds and let the sidebar pick it up without a reload. keepOpen leaves the
 * panel open (a switch flipped inside it).
 */
async function _maWeatherCall(
  path: string,
  body: Record<string, unknown>,
  done: (w: MaWeather) => string,
  keepOpen = false,
): Promise<boolean> {
  let ok = false;
  try {
    const res = await fetch('/api/weather' + path, {
      method: 'PUT',
      headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    const data = (await res.json().catch(() => ({}))) as MaWeather & {
      success?: boolean;
      error?: string;
    };
    if (!res.ok || data.success === false) {
      toast(
        _maError(
          data as Record<string, unknown>,
          i18nT('shellWindows.myAccount.weather.saveFailed', {
            defaultValue: "Couldn't save the weather",
          }),
        ),
        'error',
      );
    } else {
      ok = true;
      if (!keepOpen) _ma.open = null;
      _ma.weather = (await _maJson<MaWeather>('/api/weather')) || _ma.weather;
      toast(done(_ma.weather || data), 'success');
    }
  } catch {
    toast(
      i18nT('shellWindows.myAccount.weather.saveFailed', {
        defaultValue: "Couldn't save the weather",
      }),
      'error',
    );
  }
  _maRender();
  try {
    void Promise.resolve(window.bootSidebarWeather?.()).catch(() => {});
  } catch {
    // the sidebar catches up on the next page load
  }
  return ok;
}

/** change where your plays scrobble, then redraw from what the server says */
async function _maScrobbleCall(
  url: string,
  method: 'POST' | 'DELETE',
  body: Record<string, unknown> | null,
  done: string,
): Promise<void> {
  try {
    const res = await fetch(url, {
      method,
      headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
      body: body ? JSON.stringify(body) : undefined,
    });
    const data = (await res.json().catch(() => ({}))) as Record<string, unknown>;
    if (!res.ok || data.success === false)
      toast(
        _maError(
          data,
          i18nT('shellWindows.myAccount.scrobble.saveFailed', {
            defaultValue: "Couldn't change scrobbling",
          }),
        ),
        'error',
      );
    else toast(done, 'success');
  } catch {
    toast(
      i18nT('shellWindows.myAccount.scrobble.saveFailed', {
        defaultValue: "Couldn't change scrobbling",
      }),
      'error',
    );
  }
  _ma.scrobbling = await _maJson<MaScrobbling>('/api/profiles/me/scrobbling');
  _maRender();
}

const _MA_LASTFM_POLL_MS = 2000;
const _MA_LASTFM_GIVE_UP_MS = 5 * 60 * 1000;

/**
 * sign in to last.fm for scrobbling: last.fm's page in a popup (opened
 * straight from the click so a blocker lets it through), then wait until
 * the callback has saved the session
 */
export async function _maLastfmScrobbleSignIn(
  button: HTMLElement | null,
  openPopup: () => Window | null = () =>
    window.open('', 'soulsync-lastfm-connect', 'width=520,height=720'),
  sleep: (ms: number) => Promise<void> = (ms) => new Promise((r) => setTimeout(r, ms)),
): Promise<boolean> {
  const btn = button instanceof HTMLButtonElement ? button : null;
  const label = btn?.textContent || '';
  if (btn) {
    btn.disabled = true;
    btn.textContent = i18nT('shellWindows.myAccount.lastfm.waiting', {
      defaultValue: 'Waiting for Last.fm...',
    });
  }
  const popup = openPopup();
  try {
    let start: { url?: string; error?: string } | null = null;
    try {
      const res = await fetch('/api/profiles/me/lastfm/scrobble/auth-url');
      start = (await res.json()) as { url?: string; error?: string };
    } catch {
      start = null;
    }
    if (!start?.url) {
      popup?.close();
      toast(
        start?.error ||
          i18nT('shellWindows.myAccount.lastfm.unreachable', {
            defaultValue: "Couldn't reach Last.fm. Try again in a moment.",
          }),
        'error',
      );
      return false;
    }
    if (popup) popup.location.href = start.url;
    else window.open(start.url, '_blank', 'noopener');
    const until = Date.now() + _MA_LASTFM_GIVE_UP_MS;
    while (Date.now() < until) {
      await sleep(_MA_LASTFM_POLL_MS);
      const sc = await _maJson<MaScrobbling>('/api/profiles/me/scrobbling');
      if (sc?.lastfm?.connected) {
        popup?.close();
        _ma.scrobbling = sc;
        toast(
          i18nT('shellWindows.myAccount.scrobble.scrobblingTo', {
            defaultValue: 'Scrobbling to {{user}}',
            user: sc.lastfm.user || 'Last.fm',
          }),
          'success',
        );
        _maRender();
        return true;
      }
      if (popup?.closed) {
        // closed without finishing: one last look, then stop
        const last = await _maJson<MaScrobbling>('/api/profiles/me/scrobbling');
        _ma.scrobbling = last || _ma.scrobbling;
        _maRender();
        if (last?.lastfm?.connected) return true;
        toast(
          i18nT('shellWindows.myAccount.lastfm.cancelled', {
            defaultValue: 'Signing in to Last.fm was cancelled',
          }),
          'info',
        );
        return false;
      }
    }
    popup?.close();
    toast(
      i18nT('shellWindows.myAccount.lastfm.timedOut', {
        defaultValue: 'Signing in to Last.fm timed out. Try again.',
      }),
      'error',
    );
    return false;
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = label;
    }
  }
}
