import type { AnyRouter } from '@tanstack/react-router';

import { appURL } from '@/platform/url-base';

import {
  getShellRouteByPageId,
  normalizeShellPath,
  resolveShellPageFromPath,
  shellRouteManifest,
  type ShellPageId,
  type ShellRouteDefinition,
} from './route-manifest';

export interface ShellProfileContext {
  profileId: number;
  isAdmin: boolean;
  name?: string;
  avatarColor?: string;
  avatarUrl?: string;
}

export interface ShellContext {
  bridge: ShellBridge;
  profile: ShellProfileContext;
}

export type ShellBridge = NonNullable<typeof window.SoulSyncWebShellBridge>;

export const SHELL_BRIDGE_READY_EVENT = 'ss:webui-shell-bridge-ready';
export const SHELL_PROFILE_CONTEXT_CHANGED_EVENT = 'ss:webui-profile-context-changed';
/** The header's library switcher picked another library (#1199). What every
 *  page lists and where downloads land changed with it. */
export const SHELL_LIBRARY_SCOPE_CHANGED_EVENT = 'ss:webui-library-scope-changed';

export function getShellBridge(): ShellBridge | null {
  return window.SoulSyncWebShellBridge ?? null;
}

export function getShellProfileContext(bridge = getShellBridge()): ShellProfileContext | null {
  return bridge?.getCurrentProfileContext() ?? null;
}

export function getShellContext(bridge = getShellBridge()): ShellContext | null {
  const profile = getShellProfileContext(bridge);
  if (!bridge || !profile) return null;

  return { bridge, profile };
}

/** Detail routes need an entity id in the URL, so they are never a landing page. */
const HOME_FALLBACK_EXCLUDED: ReadonlySet<ShellPageId> = new Set([
  'artist-detail',
  'label-detail',
  // the player app is somewhere you go, never where the manager lands you
  'player',
]);

export function getProfileHomePath(bridge = getShellBridge()): `/${string}` {
  const home = bridge?.getProfileHomePage() ?? 'discover';
  // a video landing (no music page opens for them, or their home is a video
  // page): the page's own url. the catch-all route hands it to the video
  // side, which knows where each of its pages lives
  if (isVideoPageId(home)) return `/${home}`;
  const pageId = home;
  const isAllowed = (id: ShellPageId) => bridge?.isPageAllowed(id) ?? true;

  // iss29-B10: every route guard redirects here when it denies access, so a
  // home page the profile may not open hands the router straight back to the
  // page that just refused it — that is an endless redirect, not a bounce. The
  // vanilla shell has always checked this (`navigateToPage` in init.js); the
  // React guards inherited the version that does not. Newly reachable because
  // the legacy `library-v2` page id normalizes to `library`, so a profile whose
  // home is the old id lands on a page its allowed_pages need not contain.
  if (isAllowed(pageId)) {
    return getShellRouteByPageId(pageId)?.path ?? '/discover';
  }

  const reachable = shellRouteManifest.find(
    (route) => !HOME_FALLBACK_EXCLUDED.has(route.pageId) && isAllowed(route.pageId),
  );
  // `help` needs no permission in the shell's own gate, so it is the one path
  // that stays truthful even for a profile allowed nothing else.
  return reachable?.path ?? '/help';
}

/** A video side page id (video-discover). The landing can be one. */
export type VideoPageId = `video-${string}`;

function isVideoPageId(pageId: string): pageId is VideoPageId {
  return pageId.startsWith('video-');
}

/** the player's first page, before the manager's scripts are in: the profile
 *  the page was sent for (app/player-first.ts). null for every other page, and
 *  once the shell can say it itself */
export function earlyShellContext(pathname: string): ShellContext | null {
  const profile = window.SOULSYNC_PLAYER_FIRST ? window.SOULSYNC_BOOT_PROFILE : null;
  if (!profile || getShellContext()) return null;
  if (!/^\/player(\/|$)/.test(normalizeShellPath(pathname))) return null;
  return {
    // nothing in /player asks the bridge, and who does looks whether it's there
    bridge: null as unknown as ShellBridge,
    profile: { profileId: Number(profile.id), isAdmin: Boolean(profile.is_admin) },
  };
}

export async function waitForShellContext(): Promise<ShellContext> {
  const currentContext = getShellContext();
  if (currentContext) return currentContext;
  // back from the player before the manager's scripts were asked for
  void window.SoulSyncManagerScripts?.now();

  return await new Promise<ShellContext>((resolve) => {
    const cleanup = () => {
      window.removeEventListener(SHELL_BRIDGE_READY_EVENT, handleReady);
      window.removeEventListener(SHELL_PROFILE_CONTEXT_CHANGED_EVENT, handleProfileChange);
    };

    const settleIfReady = () => {
      const shell = getShellContext();
      if (!shell) return;
      cleanup();
      resolve(shell);
    };

    const handleReady = () => {
      settleIfReady();
    };

    const handleProfileChange = () => {
      settleIfReady();
    };

    window.addEventListener(SHELL_BRIDGE_READY_EVENT, handleReady);
    window.addEventListener(SHELL_PROFILE_CONTEXT_CHANGED_EVENT, handleProfileChange);

    settleIfReady();
  });
}

/** `begun`: the app is on the page. asked to go somewhere before that, it goes then */
export function bindWindowWebRouter(router: AnyRouter, begun?: Promise<void>) {
  let waiting = begun;
  void begun?.then(() => (waiting = undefined));
  window.SoulSyncWebRouter = {
    routeManifest: [...shellRouteManifest],
    getCurrentPath() {
      return normalizeShellPath(window.location.pathname);
    },
    getRouterPath() {
      return normalizeShellPath(router.state.location.pathname);
    },
    resolvePageId(pathname: string) {
      return resolveShellPageFromPath(pathname);
    },
    async navigateToPage(pageId, options) {
      const route = getShellRouteByPageId(pageId);
      if (!route) return false;
      if (pageId === 'artist-detail' && !options?.artistId) {
        return false;
      }
      if (pageId === 'label-detail' && !options?.labelId) {
        return false;
      }

      let href: `/${string}` = route.path;
      // A query the caller wants appended (e.g. the downloads page's
      // ?media=video) — the manifest only carries paths.
      if (options?.query) {
        const params = new URLSearchParams();
        for (const [key, value] of Object.entries(options.query)) {
          if (value !== undefined && value !== null) params.set(key, String(value));
        }
        const qs = params.toString();
        if (qs) href = `${href}?${qs}` as `/${string}`;
      }
      if (pageId === 'artist-detail' && options?.artistId) {
        const source = String(options.artistSource || 'library').toLowerCase();
        const artistParams = new URLSearchParams({ view: 'discovery', immersive: 'true' });
        if (source === 'library' && /^\d+$/.test(String(options.artistId))) {
          artistParams.set('artist', String(options.artistId));
        } else {
          artistParams.set('discover', `${source}:${options.artistId}`);
          if (options.artistName) artistParams.set('discoverName', String(options.artistName));
        }
        if (options.focusAlbumId) artistParams.set('album', String(options.focusAlbumId));
        href = `/library?${artistParams}` as `/${string}`;
      }
      if (pageId === 'label-detail' && options?.labelId) {
        href = `/label-detail/${encodeURIComponent(String(options.labelId))}` as `/${string}`;
        // The display name travels with the URL so a refresh has something to
        // show before the catalog fetch resolves the canonical name.
        if (options.labelName) {
          href = `${href}?name=${encodeURIComponent(options.labelName)}` as `/${string}`;
        }
      }

      if (waiting) await waiting;
      await router.navigate({ href: appURL(href), replace: options?.replace === true });
      return true;
    },
    async navigateToHref(href, options) {
      // Only same-origin app paths; anything else belongs to the browser.
      if (!href.startsWith('/') || href.startsWith('//')) return false;
      const pageId = resolveShellPageFromPath(new URL(href, window.location.origin).pathname);
      if (!pageId || getShellRouteByPageId(pageId)?.kind !== 'react') return false;
      if (waiting) await waiting;
      await router.navigate({ href: href as `/${string}`, replace: options?.replace === true });
      return true;
    },
  };
}

export type { ShellPageId, ShellRouteDefinition };
