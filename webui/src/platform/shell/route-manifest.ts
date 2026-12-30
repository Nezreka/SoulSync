export const shellPageIds = [
  'dashboard',
  'sync',
  'search',
  'discover',
  'playlist-explorer',
  'watchlist',
  'wishlist',
  'automations',
  'active-downloads',
  'library',
  'tools',
  'artist-detail',
  'label-detail',
  'stats',
  'import',
  'settings',
  'issues',
  'requests',
  'help',
  'hydrabase',
  'chat',
  // friends, the playlist catalog and your links (/social)
  'social',
  'podcasts',
  'audiobooks',
  'sample-studio',
  // the video calendar (/calendar?media=video); the vanilla shell hands
  // /video-calendar off to it
  'calendar',
  // the music release calendar (/releases): your artists' releases around today
  'releases',
  // a country's most played songs and albums (/charts)
  'charts',
  // concerts near you by artists you care about (/shows)
  'shows',
  // music news, the stories about your artists (/news)
  'news',
  // the player app (/player): its own full-screen shell over the manager
  'player',
  // the games section (/games): the third side in the shell switcher
  'games',
] as const;

export type ShellPageId = (typeof shellPageIds)[number];
export type ShellRouteKind = 'legacy' | 'react';

export interface ShellRouteDefinition {
  pageId: ShellPageId;
  path: `/${string}`;
  kind: ShellRouteKind;
}

export const shellRouteManifest: readonly ShellRouteDefinition[] = [
  { pageId: 'dashboard', path: '/dashboard', kind: 'react' },
  { pageId: 'sync', path: '/sync', kind: 'react' },
  { pageId: 'search', path: '/search', kind: 'react' },
  { pageId: 'discover', path: '/discover', kind: 'react' },
  { pageId: 'playlist-explorer', path: '/playlist-explorer', kind: 'react' },
  { pageId: 'watchlist', path: '/watchlist', kind: 'react' },
  { pageId: 'wishlist', path: '/wishlist', kind: 'react' },
  { pageId: 'automations', path: '/automations', kind: 'react' },
  { pageId: 'active-downloads', path: '/active-downloads', kind: 'react' },
  { pageId: 'import', path: '/import', kind: 'react' },
  { pageId: 'library', path: '/library', kind: 'react' },
  { pageId: 'tools', path: '/tools', kind: 'react' },
  { pageId: 'artist-detail', path: '/artist-detail', kind: 'react' },
  { pageId: 'label-detail', path: '/label-detail', kind: 'react' },
  { pageId: 'stats', path: '/stats', kind: 'react' },
  { pageId: 'settings', path: '/settings', kind: 'react' },
  { pageId: 'issues', path: '/issues', kind: 'react' },
  { pageId: 'requests', path: '/requests', kind: 'react' },
  { pageId: 'help', path: '/help', kind: 'legacy' },
  { pageId: 'hydrabase', path: '/hydrabase', kind: 'legacy' },
  { pageId: 'chat', path: '/chat', kind: 'react' },
  { pageId: 'social', path: '/social', kind: 'react' },
  { pageId: 'podcasts', path: '/podcasts', kind: 'react' },
  { pageId: 'audiobooks', path: '/audiobooks', kind: 'react' },
  { pageId: 'sample-studio', path: '/sample-studio', kind: 'react' },
  { pageId: 'calendar', path: '/calendar', kind: 'react' },
  { pageId: 'releases', path: '/releases', kind: 'react' },
  { pageId: 'charts', path: '/charts', kind: 'react' },
  { pageId: 'shows', path: '/shows', kind: 'react' },
  { pageId: 'news', path: '/news', kind: 'react' },
  { pageId: 'player', path: '/player', kind: 'react' },
  { pageId: 'games', path: '/games', kind: 'react' },
] as const;

const routeByPageId = new Map(shellRouteManifest.map((route) => [route.pageId, route]));
const routeByPath = new Map(shellRouteManifest.map((route) => [route.path, route]));

export const reactShellRoutes = shellRouteManifest.filter((route) => route.kind === 'react');
export const legacyShellRoutes = shellRouteManifest.filter((route) => route.kind === 'legacy');

export function normalizeShellPath(pathname: string): string {
  const base =
    document.querySelector<HTMLMetaElement>('meta[name="soulsync-url-base"]')?.content || '';
  if (base && (pathname === base || pathname.startsWith(base + '/')))
    pathname = pathname.slice(base.length) || '/';
  if (!pathname) return '/';
  if (pathname === '/') return '/';
  const normalized = pathname.endsWith('/') ? pathname.slice(0, -1) : pathname;
  return normalized || '/';
}

export function getShellRouteByPageId(pageId: ShellPageId): ShellRouteDefinition | undefined {
  return routeByPageId.get(pageId);
}

export function getShellRouteByPath(pathname: string): ShellRouteDefinition | undefined {
  const normalized = normalizeShellPath(pathname);
  const exactRoute = routeByPath.get(normalized as `/${string}`);
  if (exactRoute) return exactRoute;

  return reactShellRoutes.find((route) => normalized.startsWith(`${route.path}/`));
}

export function resolveShellPageFromPath(pathname: string): ShellPageId | null {
  const normalized = normalizeShellPath(pathname);
  if (normalized === '/artist-detail' || normalized === '/label-detail') {
    return null;
  }
  if (normalized.startsWith('/artist-detail/')) {
    return 'artist-detail';
  }
  if (normalized.startsWith('/label-detail/')) {
    return 'label-detail';
  }
  return getShellRouteByPath(pathname)?.pageId ?? null;
}

export function resolveLegacyShellPageFromPath(pathname: string): ShellPageId | null {
  const normalized = normalizeShellPath(pathname);
  if (normalized === '/artist-detail' || normalized === '/label-detail') {
    return null;
  }
  if (normalized.startsWith('/artist-detail/')) {
    return 'artist-detail';
  }
  if (normalized.startsWith('/label-detail/')) {
    return 'label-detail';
  }
  const route = getShellRouteByPath(pathname);
  return route?.kind === 'legacy' ? route.pageId : null;
}

export function resolveShellNavPage(pageId: ShellPageId): ShellPageId | '' {
  if (pageId === 'artist-detail') return 'library';
  // Label detail is reached from search + the watchlist; keep the Watchlist
  // nav entry lit while viewing a label (its natural home).
  if (pageId === 'label-detail') return 'watchlist';
  return pageId;
}
