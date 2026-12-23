/**
 * A side that's off for the whole server takes its settings along (#2973):
 * the pills, the kinds a page switches between and what the search finds.
 * They used to stay, and opened on "Loading…" or "Games is off on this
 * server."
 */

import { act, cleanup, render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { KindSwitch } from './kinds';
import { nav } from './nav';
import { SettingsPage } from './settings-page';
import { createSettingsStore } from './settings-store';
import { buildIndex } from './shell/search';
import { LibraryPage } from './tabs/library/library-page';

const ALL = ['video', 'audiobooks', 'podcasts', 'games'];

beforeEach(() => {
  nav.reset();
  vi.stubGlobal(
    'fetch',
    vi.fn(() => Promise.resolve(new Response(JSON.stringify({ success: true })))),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  delete window.SOULSYNC_SIDES_OFF;
  document.body.innerHTML = '';
});

const pills = () =>
  [...document.querySelectorAll('[id^="stg-pill-"]')].map((pill) => pill.textContent);

describe('the pills', () => {
  const open = (tab: string, view?: string) => {
    act(() => nav.go(tab, view));
    return pills();
  };

  it('with music only, what is left is what music has', () => {
    window.SOULSYNC_SIDES_OFF = ALL;
    render(<SettingsPage tabs={{}} />);
    expect(open('connections')).toEqual(['Servers and services', 'MetaSync', 'Give back']);
    // one kind left: nothing to pick
    expect(open('quality')).toEqual([]);
    expect(open('library')).toEqual([
      'Folders',
      'Naming',
      'Tags and artwork',
      'Import and files',
      'Subtitles',
    ]);
    expect(open('discovery')).toEqual(['Recommendations', 'Playlists']);
  });

  it('one side off takes only its own', () => {
    window.SOULSYNC_SIDES_OFF = ['games'];
    render(<SettingsPage tabs={{}} />);
    expect(open('quality')).toEqual(['Music', 'Audiobooks', 'Movies and TV', 'YouTube']);
    expect(open('connections')).toContain('Notifications');
    expect(open('connections')).not.toContain('Games');
  });

  it('every side on, nothing goes', () => {
    render(<SettingsPage tabs={{}} />);
    expect(open('quality')).toEqual(['Music', 'Audiobooks', 'Movies and TV', 'YouTube', 'Games']);
    expect(open('library')).toContain('Emulation & BIOS');
  });

  it('a link to one still lands on it, and it says where you are', () => {
    window.SOULSYNC_SIDES_OFF = ALL;
    render(<SettingsPage tabs={{}} />);
    expect(open('quality', 'video')).toEqual(['Music', 'Movies and TV']);
    expect(nav.get().view).toBe('video');
  });
});

describe('the switch between kinds', () => {
  const options = [
    { value: 'music', label: 'Music' },
    { value: 'video', label: 'Video' },
    { value: 'games', label: 'Games' },
  ];
  const draw = (value: string) =>
    render(<KindSwitch label="Kind" value={value} options={options} onChange={() => undefined} />);
  const words = () => [...document.querySelectorAll('[role="radio"]')].map((o) => o.textContent);

  it('has the kinds this server runs, and the open one', () => {
    window.SOULSYNC_SIDES_OFF = ['games'];
    draw('music');
    expect(words()).toEqual(['Music', 'Video']);
    cleanup();
    draw('games');
    expect(words()).toEqual(['Music', 'Video', 'Games']);
  });

  it('is gone when music is all there is', () => {
    window.SOULSYNC_SIDES_OFF = ALL;
    draw('music');
    expect(document.querySelector('[role="radiogroup"]')).toBeNull();
  });

  it('on the Library pages too, podcasts included', () => {
    window.SOULSYNC_SIDES_OFF = ['podcasts', 'games'];
    act(() => nav.go('library', 'folders'));
    const store = createSettingsStore({ post: () => Promise.resolve({ success: true }), delay: 0 });
    render(<LibraryPage store={store} opened={1} active />);
    const kinds = [...document.querySelectorAll('#stg-library-folders-kind [role="tab"]')];
    expect(kinds.map((k) => k.textContent)).toEqual(['Music', 'Audiobooks', 'Video']);
  });
});

describe('the search', () => {
  const PAGE = `<div id="settings-page">
    <div data-stg-tab="quality" data-stg-view="video"><label>Made-up movie size</label></div>
    <div data-stg-tab="library" data-stg-view="folders">
      <div role="tabpanel" data-kind="music"><label>Made-up music folder</label></div>
      <div role="tabpanel" data-kind="games"><label>Made-up rom folder</label></div>
    </div>
    <div data-stg-react="connections"><div data-video-service="tmdb"><label>Made-up movie key</label></div>
    <label>Made-up server name</label></div>
  </div>`;
  const found = (off?: string[]) =>
    buildIndex('music', document, off)
      .map((hit) => hit.label)
      .filter((label) => label.startsWith('Made-up'));

  it('finds nothing of a side that is off', () => {
    document.body.innerHTML = PAGE;
    expect(found()).toHaveLength(5);
    expect(found(ALL)).toEqual(['Made-up music folder', 'Made-up server name']);
    expect(found(['games'])).not.toContain('Made-up rom folder');
    expect(found(['games'])).toContain('Made-up movie size');
  });

  it('the listed settings too: a movie folder is no answer with movies off', () => {
    document.body.innerHTML = `<div id="settings-page"><div data-stg-tab="library" data-stg-view="folders">
      <div role="tabpanel" data-kind="audiobooks"><input id="audiobooks-path"></div></div></div>`;
    const has = (off?: string[]) =>
      buildIndex('music', document, off).some(
        (hit) => hit.entry && 'id' in hit.entry.anchor && hit.entry.anchor.id === 'audiobooks-path',
      );
    expect(has()).toBe(true);
    expect(has(['audiobooks'])).toBe(false);
  });
});
