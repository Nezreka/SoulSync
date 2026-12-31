import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { earlyShellContext } from '@/platform/shell/bridge';

import { onceParsed, openTheGate, playerComesFirst, whenThere } from './player-first';

const BOOT = { id: 3, is_admin: false, allowed_sides: 'both' };
let state: DocumentReadyState = 'loading';
let held = true;
let after: (() => void)[] = [];

beforeEach(() => {
  state = 'loading';
  held = true;
  after = [];
  window.SoulSyncManagerScripts = {
    held: () => held,
    now: async () => {},
    here: async () => {},
    before: (run) => void after.push(run),
  };
  vi.spyOn(document, 'readyState', 'get').mockImplementation(() => state);
  window.SOULSYNC_PLAYER_FIRST = true;
  window.SOULSYNC_BOOT_PROFILE = BOOT;
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
  delete window.SOULSYNC_PLAYER_FIRST;
  delete window.SOULSYNC_BOOT_PROFILE;
  delete window.SoulSyncManagerScripts;
  delete window.SoulSyncProfileGate;
  delete window.SoulSyncWebShellBridge;
  document.body.innerHTML = '';
});

describe('the player ahead of the manager', () => {
  it('only when the page says so, for somebody it knows, while the manager waits', () => {
    expect(playerComesFirst()).toBe(true);
    window.SOULSYNC_PLAYER_FIRST = false;
    expect(playerComesFirst()).toBe(false);
    window.SOULSYNC_PLAYER_FIRST = true;
    window.SOULSYNC_BOOT_PROFILE = null;
    expect(playerComesFirst()).toBe(false);
    window.SOULSYNC_BOOT_PROFILE = BOOT;
    held = false;
    expect(playerComesFirst()).toBe(false);
  });

  it("the manager's part comes after its scripts, ahead of what they start", () => {
    const run = vi.fn();
    onceParsed(run);
    state = 'complete';
    document.dispatchEvent(new Event('readystatechange'));
    expect(run).not.toHaveBeenCalled();
    expect(after).toEqual([run]);
  });

  it('calls are judged by that profile before they go out (#1763)', () => {
    const said: unknown[] = [];
    window.SoulSyncProfileGate = {
      setProfile: (p) => said.push(p),
      open: () => said.push('open'),
    };
    openTheGate();
    expect(said).toEqual([BOOT, 'open']);
  });

  it('without anything held it waits for the markup, and runs once', () => {
    held = false;
    const run = vi.fn();
    onceParsed(run);
    expect(run).not.toHaveBeenCalled();
    state = 'interactive';
    document.dispatchEvent(new Event('readystatechange'));
    state = 'complete';
    document.dispatchEvent(new Event('readystatechange'));
    expect(run).toHaveBeenCalledTimes(1);
    onceParsed(run);
    expect(run).toHaveBeenCalledTimes(2);
  });

  it('starts when the browser has read as far as its place', async () => {
    vi.useFakeTimers();
    const there = vi.fn();
    void whenThere('webui-react-root').then(there);
    await vi.advanceTimersByTimeAsync(100);
    expect(there).not.toHaveBeenCalled();
    document.body.innerHTML = '<div id="webui-react-root"></div>';
    await vi.advanceTimersByTimeAsync(20);
    expect(there).toHaveBeenCalled();
  });

  it('knows the profile in /player alone, until the shell can say it', () => {
    expect(earlyShellContext('/player/tv/42')?.profile).toEqual({ profileId: 3, isAdmin: false });
    expect(earlyShellContext('/player')).not.toBeNull();
    expect(earlyShellContext('/playlist-explorer')).toBeNull();
    expect(earlyShellContext('/library')).toBeNull();
    window.SoulSyncWebShellBridge = {
      getCurrentProfileContext: () => ({ profileId: 3, isAdmin: false, name: 'Kim' }),
    } as never;
    expect(earlyShellContext('/player')).toBeNull();
  });
});
