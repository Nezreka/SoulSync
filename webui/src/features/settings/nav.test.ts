/** where on the page: the address and back, and the old tab keys */

import { beforeEach, describe, expect, it, vi } from 'vitest';

import {
  TABS,
  legacyKey,
  nav,
  navFromSearch,
  navToSearch,
  resolveTab,
  tabDef,
  viewsFor,
} from './nav';

beforeEach(() => nav.reset());

describe('the tabs', () => {
  it('are ten, in setup order (Devices after People)', () => {
    expect(TABS.map((tab) => tab.label)).toEqual([
      'Connections',
      'Downloads',
      'Quality',
      'Library',
      'Discovery',
      'People',
      'Devices',
      'Plugins',
      'Appearance',
      'System',
    ]);
  });
  it('old tab keys land where their content went', () => {
    expect(resolveTab('sources')).toEqual({ tab: 'downloads', view: 'sources' });
    expect(resolveTab('logs')).toEqual({ tab: 'advanced', view: 'logs' });
    expect(resolveTab('advanced')).toEqual({ tab: 'advanced', view: 'general' });
    expect(resolveTab('system')).toEqual({ tab: 'advanced', view: 'general' });
    // System's pills (settings-bic phase 6); Server Activity kept its own
    expect(resolveTab('server-activity')).toEqual({ tab: 'advanced', view: 'activity' });
    expect(resolveTab('security')).toEqual({ tab: 'advanced', view: 'security' });
    expect(resolveTab('library-folders')).toEqual({ tab: 'library', view: 'folders' });
    expect(resolveTab('system', 'maintenance')).toEqual({ tab: 'advanced', view: 'maintenance' });
    // an old address's view=system is the first pill
    expect(resolveTab('system', 'system')).toEqual({ tab: 'advanced', view: 'general' });
    expect(resolveTab('downloads')).toEqual({ tab: 'downloads', view: 'sources' });
    // nonsense is the first tab, never a blank page
    expect(resolveTab('nope')).toEqual({ tab: 'connections', view: 'services' });
    // Connections has its pills now (settings-bic phase 2)
    expect(resolveTab('connections', 'metasync')).toEqual({ tab: 'connections', view: 'metasync' });
    expect(resolveTab('downloads', 'nope')).toEqual({ tab: 'downloads', view: 'sources' });
    // Server Activity moved from Connections to its own System pill (phase 3)
    expect(resolveTab('server-activity')).toEqual({ tab: 'advanced', view: 'activity' });
    expect(resolveTab('system', 'activity')).toEqual({ tab: 'advanced', view: 'activity' });
    expect(navToSearch({ tab: 'advanced', view: 'activity', kind: null, open: null })).toEqual({
      tab: 'system',
      view: 'activity',
    });
  });
  it('Quality has a pill per kind; each side shows its own first and opens on it', () => {
    const quality = tabDef('quality');
    expect(viewsFor(quality, 'music').map((v) => v.label)).toEqual([
      'Music',
      'Audiobooks',
      'Movies and TV',
      'YouTube',
      'Games',
    ]);
    expect(viewsFor(quality, 'video').map((v) => v.label)).toEqual([
      'Movies and TV',
      'YouTube',
      'Music',
      'Audiobooks',
      'Games',
    ]);
    expect(viewsFor(quality, 'games').map((v) => v.label)).toEqual([
      'Music',
      'Audiobooks',
      'Movies and TV',
      'YouTube',
      'Games',
    ]);
    expect(viewsFor(tabDef('connections'), 'games').at(-1)?.key).toBe('games');
    expect(viewsFor(tabDef('library'), 'games').at(-1)?.key).toBe('emulation');
    expect(resolveTab('quality')).toEqual({ tab: 'quality', view: 'music' });
    document.body.setAttribute('data-side', 'video');
    try {
      expect(resolveTab('quality')).toEqual({ tab: 'quality', view: 'video' });
      // a pill named outright still wins
      expect(resolveTab('quality', 'music')).toEqual({ tab: 'quality', view: 'music' });
    } finally {
      document.body.removeAttribute('data-side');
    }
    document.body.setAttribute('data-side', 'games');
    try {
      expect(resolveTab('quality')).toEqual({ tab: 'quality', view: 'games' });
      expect(resolveTab('connections')).toEqual({ tab: 'connections', view: 'games' });
      expect(resolveTab('downloads')).toEqual({ tab: 'downloads', view: 'sources' });
    } finally {
      document.body.removeAttribute('data-side');
    }
  });
  it('the tabs not rebuilt yet still answer to their old key', () => {
    expect(legacyKey({ tab: 'advanced', view: 'system' })).toBe('advanced');
    expect(legacyKey({ tab: 'advanced', view: 'logs' })).toBe('logs');
    // its own pill: none of System's old blocks show on it
    expect(legacyKey({ tab: 'advanced', view: 'activity' })).toBe('server-activity');
    expect(legacyKey({ tab: 'library', view: 'all' })).toBe('library');
  });
});

describe('the address', () => {
  it('reads tab, view, kind and open, and ignores what is not a plain word', () => {
    expect(
      navFromSearch({ tab: 'downloads', view: 'behaviour', kind: 'video', open: 'soulseek' }),
    ).toEqual({ tab: 'downloads', view: 'policies', kind: 'video', open: 'soulseek' });
    expect(navFromSearch({ tab: 'downloads', view: 'libraries' })).toEqual({
      tab: 'downloads',
      view: 'libraries',
      kind: null,
      open: null,
    });
    expect(navFromSearch({ tab: 'system', view: 'logs' })).toMatchObject({
      tab: 'advanced',
      view: 'logs',
    });
    expect(navFromSearch({ open: '<script>', kind: 7 })).toEqual({
      tab: 'connections',
      view: 'services',
      kind: null,
      open: null,
    });
  });
  it('writes only what is needed', () => {
    expect(navToSearch({ tab: 'people', view: 'all', kind: null, open: null })).toEqual({
      tab: 'people',
    });
    expect(navToSearch({ tab: 'library', view: 'naming', kind: 'podcasts', open: null })).toEqual({
      tab: 'library',
      view: 'naming',
      kind: 'podcasts',
    });
    expect(
      navToSearch({ tab: 'connections', view: 'notifications', kind: null, open: null }),
    ).toEqual({ tab: 'connections', view: 'notifications' });
    expect(navToSearch({ tab: 'advanced', view: 'logs', kind: null, open: null })).toEqual({
      tab: 'system',
      view: 'logs',
    });
    expect(
      navToSearch({ tab: 'downloads', view: 'sources', kind: 'video', open: 'torrent' }),
    ).toEqual({ tab: 'downloads', view: 'sources', kind: 'video', open: 'torrent' });
  });
});

describe('moving', () => {
  it('a tab or a pill is a new place; the kind and the sheet refine the same one', () => {
    const heard = vi.fn();
    nav.subscribe(heard);
    nav.go('sources');
    expect(nav.get()).toEqual({ tab: 'downloads', view: 'sources', kind: null, open: null });
    expect(heard).toHaveBeenLastCalledWith(nav.get(), 'push');
    nav.patch({ open: 'soulseek' });
    expect(heard).toHaveBeenLastCalledWith(nav.get(), 'replace');
    nav.view('filtering');
    expect(nav.get()).toEqual({ tab: 'downloads', view: 'filtering', kind: null, open: null });
    expect(heard).toHaveBeenLastCalledWith(nav.get(), 'push');
  });
  it('asking for the open tab again keeps its pill', () => {
    nav.go('downloads', 'behaviour');
    const heard = vi.fn();
    nav.subscribe(heard);
    nav.go('downloads');
    expect(nav.get().view).toBe('policies');
    expect(heard).not.toHaveBeenCalled();
    // an old key that names a pill goes to that pill
    nav.go('sources');
    expect(nav.get().view).toBe('sources');
    // the Help coverage fix lands on Folders from another Library pill
    nav.go('library', 'naming');
    nav.go('library-folders');
    expect(nav.get()).toMatchObject({ tab: 'library', view: 'folders' });
  });
  it('the address changing is heard as the address, so it is not written back', () => {
    const heard = vi.fn();
    nav.subscribe(heard);
    nav.fromAddress({ tab: 'library' });
    expect(heard).toHaveBeenLastCalledWith(nav.get(), 'address');
    nav.fromAddress({ tab: 'library' });
    expect(heard).toHaveBeenCalledTimes(1);
  });
});

describe('pills both sides need', () => {
  it('shows Library > Subtitles on the music side too: Whisper lyrics use its models (#2442)', () => {
    const library = TABS.find((t) => t.key === 'library')!;
    const subtitles = library.views.find((v) => v.key === 'subtitles');
    expect(subtitles).toBeDefined();
    expect(subtitles!.side).toBeUndefined();
  });
});
