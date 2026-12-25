import { beforeEach, describe, expect, it, vi } from 'vitest';

import { loadDock, row, settle } from './dock-player';

// a song of a queue that isn't in the library: found online and played in
// full, or its 30 second clip, or passed over
const missing = (title: string, over: Record<string, unknown> = {}) => ({
  title,
  artist: `${title} artist`,
  album: 'An album',
  duration_ms: 200_000,
  file_path: '',
  ...over,
});
const whole = (title: string) => ({
  success: true,
  key: title,
  url: `/heard/${title}`,
  clip: false,
});
const FIND = '/api/player/music/missing';

type Answer = (title: string) => unknown;

async function playing(list: unknown[], found: Answer = whole, more?: (url: string) => unknown) {
  const dock = loadDock((url, init) =>
    url === FIND ? found(JSON.parse(String(init?.body)).title) : more?.(url),
  );
  const result = await dock.run('playTrackList')(list, 'Test');
  await settle();
  return { ...dock, result };
}

const asked = (dock: { fetch: ReturnType<typeof vi.fn> }) =>
  dock.fetch.mock.calls.filter(([url]) => url === FIND).map(([, init]) => JSON.parse(init.body));
const badge = () => document.getElementById('player-preview-badge')!;
const getIt = () => document.getElementById('np-get-it') as HTMLButtonElement;
const src = (dock: { run: (code: string) => unknown }) => dock.run('audioPlayer.src');

beforeEach(() => {
  localStorage.clear();
  delete window.SoulSyncPerms;
});

describe("a queued song that isn't in the library", () => {
  it('is found by its name and length and plays, and says where it is from', async () => {
    const dock = await playing([missing('blue')]);
    expect(dock.result).toEqual({ status: 'played' });
    expect(asked(dock)[0]).toEqual({
      title: 'blue',
      artist: 'blue artist',
      album: 'An album',
      duration_ms: 200_000,
    });
    expect(src(dock)).toBe('/heard/blue');
    expect([badge().hidden, badge().textContent]).toEqual([false, 'Not in your library']);
    expect(getIt().classList.contains('hidden')).toBe(false);
  });

  it('is got ready while the song before it plays', async () => {
    const dock = await playing([row({ title: 'mine', id: 1 }), missing('blue'), missing('red')]);
    expect(asked(dock).map((b) => b.title)).toEqual(['blue']);
    await dock.end();
    expect([dock.now(), src(dock)]).toEqual(['blue', '/heard/blue']);
    // asked once each, and the one after it is on its way
    expect(asked(dock).map((b) => b.title)).toEqual(['blue', 'red']);
  });

  it('a clip says so, and is no play', async () => {
    const dock = await playing([missing('blue')], (t) => ({ ...whole(t), clip: true }));
    expect(badge().textContent).toBe('30 s clip');
    dock.run('audioPlayer.currentTime = 20; npMaybeLogPlay()');
    expect(dock.fetch.mock.calls.some(([url]) => url === '/api/library/log-play')).toBe(false);
  });

  it('a whole one counts as a play', async () => {
    const dock = await playing([missing('blue')]);
    dock.run('audioPlayer.currentTime = 20; npMaybeLogPlay()');
    expect(dock.fetch.mock.calls.some(([url]) => url === '/api/library/log-play')).toBe(true);
  });

  it('is passed over when nobody has it', async () => {
    const dock = await playing([missing('blue'), row({ title: 'mine', id: 1 })], () => ({
      success: false,
      error: 'not_found',
    }));
    expect(dock.result.status).toBe('skipped');
    expect(dock.toasts).toEqual(["Skipping track: blue isn't in your library"]);
    await vi.waitFor(() => expect(dock.now()).toBe('mine'));
    expect(badge().hidden).toBe(true);
    expect(getIt().classList.contains('hidden')).toBe(true);
  });

  it('is passed over when no answer comes, and the song before it falls silent', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    try {
      const dock = loadDock((url, init) =>
        url === FIND
          ? new Promise((_, no) =>
              init!.signal!.addEventListener('abort', () => no(new Error('gone'))),
            )
          : undefined,
      );
      dock.run('audioPlayer.play()');
      const result = dock.run('playTrackList')(
        [missing('blue'), row({ title: 'mine', id: 1 })],
        'T',
      );
      await vi.advanceTimersByTimeAsync(24_000);
      expect(dock.run('audioPlayer.paused')).toBe(true);
      expect(dock.toasts).toEqual([]);
      await vi.advanceTimersByTimeAsync(2_000);
      expect((await result).status).toBe('skipped');
    } finally {
      vi.useRealTimers();
    }
  });

  it('waits for its download instead while queue auto-download is on', async () => {
    const dock = loadDock();
    dock.run('npAutoDownloadQueue = true');
    void dock.run('playTrackList')([missing('blue')], 'Test');
    await settle();
    expect(asked(dock)).toEqual([]);
    expect(dock.fetch.mock.calls.some(([url]) => url === '/api/playback/queue/prefetch')).toBe(
      true,
    );
  });

  it('the one before it fades into it', async () => {
    const dock = await playing([row({ title: 'mine', id: 1 }), missing('blue')]);
    dock.run('npCrossfadeOn = true; audioPlayer.currentTime = 197; npCrossfadeTick()');
    expect(dock.run("document.getElementById('audio-player-xfade').src")).toBe('/heard/blue');
  });

  it('an address that no longer works is looked up again next time', async () => {
    const dock = await playing([row({ title: 'mine', id: 1 }), missing('blue')]);
    dock.run('audioPlayer.play = async () => { throw new Error("dead"); }');
    await dock.run('playQueueItem(1)');
    dock.run('npFindMissingSong(npQueue[1])');
    expect(asked(dock).map((b) => b.title)).toEqual(['blue', 'blue']);
  });
});

describe('get it', () => {
  const ask = async (answer: unknown) => {
    const dock = await playing([missing('blue')], whole, (url) =>
      url.endsWith('request-track') ? answer : undefined,
    );
    getIt().click();
    await settle();
    return dock;
  };

  it('puts the song on the wishlist, once', async () => {
    const dock = await ask({ success: true, mode: 'download' });
    const [, init] = dock.fetch.mock.calls.find(([url]) => String(url).endsWith('request-track'))!;
    expect(JSON.parse(init.body)).toMatchObject({
      title: 'blue',
      artist: 'blue artist',
      duration_ms: 200_000,
    });
    expect(dock.toasts).toEqual(['blue is on your wishlist']);
    dock.run('updateNpTrackInfo()');
    expect(getIt().disabled).toBe(true);
  });

  it('says it asked, for a profile that asks', async () => {
    expect((await ask({ success: true, mode: 'ask' })).toasts).toEqual(['Asked for blue']);
  });

  it('can be tried again after an error', async () => {
    const dock = await ask({ success: false, error: 'No room' });
    expect(dock.toasts).toEqual(['No room']);
    expect(getIt().disabled).toBe(false);
  });

  it("isn't there for a profile that may not get music", async () => {
    window.SoulSyncPerms = { mode: () => 'none' } as unknown as typeof window.SoulSyncPerms;
    await playing([missing('blue')]);
    expect(getIt().classList.contains('hidden')).toBe(true);
  });
});

describe('the setting', () => {
  const toggle = () => document.getElementById('np-v2-missing-toggle') as HTMLInputElement;

  it('shows what /player has, and saves there', async () => {
    const dock = loadDock((url) =>
      url === '/api/player/settings'
        ? { success: true, settings: { play_missing_songs: false } }
        : undefined,
    );
    dock.run("npv2SelectTab('settings')");
    await settle();
    expect(toggle().checked).toBe(false);
    toggle().click();
    await settle();
    const saved = dock.fetch.mock.calls.filter(([, init]) => init?.method === 'PUT');
    expect(saved.map(([url, init]) => [url, JSON.parse(init.body)])).toEqual([
      ['/api/player/settings', { play_missing_songs: true }],
    ]);
  });

  it('goes back when it was not saved', async () => {
    const dock = loadDock(() => ({ success: false }));
    toggle().click();
    await settle();
    expect(toggle().checked).toBe(true);
    expect(dock.toasts).toEqual(["Couldn't save that"]);
  });
});
