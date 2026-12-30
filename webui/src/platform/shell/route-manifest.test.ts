import { describe, expect, it } from 'vitest';

import {
  getShellRouteByPageId,
  legacyShellRoutes,
  normalizeShellPath,
  reactShellRoutes,
  resolveLegacyShellPageFromPath,
  resolveShellNavPage,
  resolveShellPageFromPath,
  shellRouteManifest,
} from './route-manifest';

describe('shellRouteManifest', () => {
  it('resolves page ids from explicit paths', () => {
    expect(resolveShellPageFromPath('/issues')).toBe('issues');
    expect(resolveShellPageFromPath('/discover')).toBe('discover');
    expect(resolveShellPageFromPath('/watchlist')).toBe('watchlist');
    expect(resolveShellPageFromPath('/active-downloads')).toBe('active-downloads');
    expect(resolveShellPageFromPath('/artist-detail')).toBeNull();
    expect(resolveShellPageFromPath('/artist-detail/spotify/2YZyLoL8N0Wb9xBt1NhZWg')).toBe(
      'artist-detail',
    );
    expect(resolveShellPageFromPath('/artists')).toBeNull();
  });

  it('treats the root path as unresolved so the shell can redirect to the profile home', () => {
    expect(resolveShellPageFromPath('/')).toBeNull();
  });

  it('normalizes trailing slashes before resolving', () => {
    expect(normalizeShellPath('/issues/')).toBe('/issues');
    expect(resolveShellPageFromPath('/issues/')).toBe('issues');
  });

  it('resolves nested React route paths to their shell page', () => {
    expect(resolveShellPageFromPath('/import/album')).toBe('import');
    expect(resolveShellPageFromPath('/import/auto')).toBe('import');
    expect(resolveShellPageFromPath('/import/singles')).toBe('import');
    expect(resolveLegacyShellPageFromPath('/import/album')).toBeNull();
  });

  it('keeps a route entry for every manifest page id', () => {
    expect(shellRouteManifest).not.toHaveLength(0);
    expect(getShellRouteByPageId('dashboard')?.path).toBe('/dashboard');
    expect(getShellRouteByPageId('hydrabase')?.path).toBe('/hydrabase');
    expect(getShellRouteByPageId('watchlist')?.path).toBe('/watchlist');
    expect(getShellRouteByPageId('tools')?.path).toBe('/tools');
    expect(getShellRouteByPageId('artist-detail')?.path).toBe('/artist-detail');
  });

  it('tracks whether a route is rendered by React or the legacy shell', () => {
    expect(getShellRouteByPageId('dashboard')?.kind).toBe('react');
    expect(getShellRouteByPageId('issues')?.kind).toBe('react');
    expect(getShellRouteByPageId('stats')?.kind).toBe('react');
    expect(getShellRouteByPageId('import')?.kind).toBe('react');
    expect(getShellRouteByPageId('discover')?.kind).toBe('react');
    expect(getShellRouteByPageId('watchlist')?.kind).toBe('react');
    // Order follows the manifest array, not the migration order.
    expect(getShellRouteByPageId('wishlist')?.kind).toBe('react');
    expect(getShellRouteByPageId('automations')?.kind).toBe('react');
    expect(getShellRouteByPageId('library')?.kind).toBe('react');
    expect(getShellRouteByPageId('artist-detail')?.kind).toBe('react');
    expect(getShellRouteByPageId('label-detail')?.kind).toBe('react');
    expect(getShellRouteByPageId('active-downloads')?.kind).toBe('react');
    expect(getShellRouteByPageId('playlist-explorer')?.kind).toBe('react');
    expect(getShellRouteByPageId('tools')?.kind).toBe('react');
    expect(getShellRouteByPageId('sync')?.kind).toBe('react');
    // chat went React with its handover (scrap/CHAT_REACT_PORT.md)
    expect(getShellRouteByPageId('chat')?.kind).toBe('react');
    expect(reactShellRoutes.map((route) => route.pageId)).toEqual([
      'dashboard',
      'sync',
      'search',
      'discover',
      'playlist-explorer',
      'watchlist',
      'wishlist',
      'automations',
      'active-downloads',
      'import',
      'library',
      'tools',
      'artist-detail',
      'label-detail',
      'stats',
      'settings',
      'issues',
      'requests',
      'chat',
      'social',
      'podcasts',
      'audiobooks',
      'sample-studio',
      'calendar',
      'releases',
      'charts',
      'shows',
      'news',
      'player',
      'games',
    ]);
    // Sync was the 13th and last big music page; Settings went React last
    // (SETTINGS_PORT.md step V4c). `help` stands in as a route that genuinely
    // still is legacy.
    expect(legacyShellRoutes.some((route) => route.pageId === 'dashboard')).toBe(false);
    expect(legacyShellRoutes.some((route) => route.pageId === 'sync')).toBe(false);
    expect(legacyShellRoutes.some((route) => route.pageId === 'settings')).toBe(false);
    expect(legacyShellRoutes.some((route) => route.pageId === 'help')).toBe(true);
  });

  it('only resolves legacy page ids for legacy-owned paths', () => {
    expect(resolveLegacyShellPageFromPath('/help')).toBe('help');
    // React owns /settings now (SETTINGS_PORT.md step V4c)
    expect(resolveLegacyShellPageFromPath('/settings')).toBeNull();
    // React owns /sync now — resolving it as legacy would show the vanilla
    // page underneath the React one.
    expect(resolveLegacyShellPageFromPath('/sync')).toBeNull();
    // React owns /tools and /dashboard now.
    expect(resolveLegacyShellPageFromPath('/tools')).toBeNull();
    expect(resolveLegacyShellPageFromPath('/dashboard')).toBeNull();
    expect(resolveLegacyShellPageFromPath('/artist-detail')).toBeNull();
    expect(resolveLegacyShellPageFromPath('/artist-detail/deezer/12345')).toBe('artist-detail');
    expect(resolveLegacyShellPageFromPath('/issues')).toBeNull();
    // React owns /search and /active-downloads now; resolving either as legacy
    // would show the vanilla page underneath the React one.
    expect(resolveLegacyShellPageFromPath('/search')).toBeNull();
    expect(resolveLegacyShellPageFromPath('/active-downloads')).toBeNull();
    // and /chat: chat.js's #chat-page markup is gone, nothing legacy to show
    expect(resolveLegacyShellPageFromPath('/chat')).toBeNull();
    expect(resolveLegacyShellPageFromPath('/does-not-exist')).toBeNull();
  });

  it('maps contextual pages to the nav chrome they belong under', () => {
    expect(resolveShellNavPage('artist-detail')).toBe('library');
    expect(resolveShellNavPage('stats')).toBe('stats');
  });
});
