import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import type { ChatApi } from '../-chat.api';
import type { ChatProtocolEvent } from '../-chat.types';

import {
  attachSlot,
  resetJukeboxPlayer,
  startPlayer,
  stopPlayer,
  syncPlayer,
  tunedRoom,
} from '../-chat.jukebox-player';
import protocolSrc from '../../../../static/chat-protocol.js?raw';
import { ChatView } from './chat-page';
import { ChatText, JukeboxAdd } from './chat-text';

// eslint-disable-next-line @typescript-eslint/no-explicit-any -- fakes take any shape
type FakeFn = ReturnType<typeof vi.fn<(...args: any[]) => Promise<any>>>;

beforeAll(() => {
  new Function(protocolSrc)();
});
afterAll(() => {
  delete (globalThis as { ChatProtocol?: unknown }).ChatProtocol;
});

const A = 'aaaaaaaaaaa';
const B = 'bbbbbbbbbbb';
const C = 'ccccccccccc';
const ev = (username: string, p: ChatProtocolEvent['p'], ts: string): ChatProtocolEvent => ({
  username,
  timestamp: ts,
  p,
});

function renderAs(
  self: string,
  protocol: ChatProtocolEvent[],
  users = ['amy', 'bob', self],
  home = 'SoulSync',
) {
  const api: Record<keyof ChatApi, FakeFn> = {
    status: vi.fn(async () => ({
      configured: true,
      room: home,
      can_send: true,
      is_admin: false,
      username: self,
    })),
    rooms: vi.fn(async () => ({ home: 'SoulSync', rooms: [] })),
    room: vi.fn(async () => ({
      room: home,
      joined: true,
      messages: [{ username: 'amy', timestamp: '2026-12-08T10:00:00', message: 'hi', rich: true }],
      users: users.map((username) => ({ username })),
      can_send: true,
      protocol,
    })),
    history: vi.fn(async () => ({ messages: [], done: true })),
    search: vi.fn(async () => ({ messages: [] })),
    send: vi.fn(async () => ({ ok: true })),
    react: vi.fn(async () => ({ ok: true })),
    protocol: vi.fn(async () => ({ ok: true })),
    conversations: vi.fn(async () => ({ conversations: [] })),
    conversation: vi.fn(async () => ({ username: 'x', messages: [], can_send: true })),
    sendPm: vi.fn(async () => ({ ok: true })),
    user: vi.fn(async () => ({})),
    saveNote: vi.fn(async () => ({ ok: true })),
    resolveShare: vi.fn(async () => ({ found: false })),
    downloadFrom: vi.fn(async () => ({ queued: 0 })),
    shareFolder: vi.fn(async () => ({ files: [] })),
    shares: vi.fn(async () => ({ directories: [] })),
    settings: vi.fn(async () => ({})),
    saveSettings: vi.fn(async () => ({ ok: true })),
    roomsAvailable: vi.fn(async () => ({ rooms: [], joined: [] })),
    joinRoom: vi.fn(async () => ({ ok: true })),
    leaveRoom: vi.fn(async () => ({ ok: true })),
    jukeboxResolve: vi.fn(async () => ({
      results: [{ id: C, title: 'Björk - Jóga', duration: 305 }],
    })),
    jukeboxRadio: vi.fn(async () => ({ query: null })),
    arcadeBank: vi.fn(async () => ({ balance: 500 })),
    arcadeBankDelta: vi.fn(async () => ({ balance: 500 })),
    watchLibrary: vi.fn(async () => ({ results: [] })),
    watchOwned: vi.fn(async () => ({ owned: {}, art: {} })),
    watchPlayable: vi.fn(async () => ({ verdict: 'yes' })),
    watchGrab: vi.fn(async () => ({ success: true })),
    metaSearch: vi.fn(async () => ({})),
  };
  render(<ChatView options={{ api: api as unknown as ChatApi, pollMs: 0 }} />);
  return api;
}

const playing = (at = Math.floor(Date.now() / 1000) - 20) => [
  ev('bob', { k: 'jbx.sub', id: A, ti: 'Sigur Rós - Hoppípolla', d: 268 }, '2026-12-08T10:00:01'),
  ev('amy', { k: 'jbx.sub', id: B, ti: 'Björk - Hunter', d: 250 }, '2026-12-08T10:00:02'),
  ev(
    'bob',
    { k: 'jbx.now', id: A, ti: 'Sigur Rós - Hoppípolla', d: 268, at },
    '2026-12-08T10:00:03',
  ),
  ev('amy', { k: 'jbx.tune', on: 1 }, '2026-12-08T10:00:04'),
];

async function openPanel() {
  fireEvent.click(await screen.findByRole('button', { name: /♫ Jukebox/ }));
  return screen.findByLabelText('Room jukebox');
}

describe('the room jukebox', () => {
  beforeEach(() => localStorage.clear());
  afterEach(() => {
    vi.useRealTimers();
    resetJukeboxPlayer();
    delete (window as { YT?: unknown }).YT;
  });

  it("shows what's playing, who's listening, the queue, and votes", async () => {
    const api = renderAs('zed', playing());
    expect(await screen.findByText('♪ 1 listening')).toBeTruthy();
    const panel = await openPanel();
    expect(within(panel).getByText('Sigur Rós - Hoppípolla')).toBeTruthy();
    expect(within(panel).getByText(/added by bob/)).toBeTruthy();
    expect(within(panel).getByText('Björk - Hunter')).toBeTruthy();
    fireEvent.click(within(panel).getByRole('button', { name: /Vote for Björk - Hunter/ }));
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith('SoulSync', { k: 'jbx.vote', o: B }),
    );
    fireEvent.click(within(panel).getByRole('button', { name: /⏭ Skip/ }));
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith('SoulSync', { k: 'jbx.skip', o: A }),
    );
  });

  it('a link goes straight into the queue; words open the picker', async () => {
    const api = renderAs('zed', []);
    const box = await screen.findByRole('textbox', { name: 'Add a song or paste a YouTube link' });
    fireEvent.change(box, { target: { value: 'https://youtu.be/ccccccccccc' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add' }));
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith('SoulSync', {
        k: 'jbx.sub',
        id: C,
        ti: 'Björk - Jóga',
        d: 305,
      }),
    );
    api.jukeboxResolve.mockResolvedValueOnce({
      results: [
        { id: A, title: 'One', views: 1500 },
        { id: B, title: 'Two', duration: 61 },
      ],
    });
    fireEvent.change(box, { target: { value: 'something' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add' }));
    const picker = await screen.findByRole('dialog', { name: 'Add to the jukebox' });
    expect(within(picker).getByText('1.5K views')).toBeTruthy();
    fireEvent.click(within(picker).getByRole('button', { name: 'Add Two' }));
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith('SoulSync', {
        k: 'jbx.sub',
        id: B,
        ti: 'Two',
        d: 61,
      }),
    );
    expect(screen.queryByRole('dialog', { name: 'Add to the jukebox' })).toBeNull();
  });

  it('a search with nothing says so under the box', async () => {
    const api = renderAs('zed', []);
    api.jukeboxResolve.mockRejectedValueOnce(
      new Error('Search is unavailable, paste a YouTube link'),
    );
    const box = await screen.findByRole('textbox', { name: 'Add a song or paste a YouTube link' });
    fireEvent.change(box, { target: { value: 'words' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add' }));
    expect(await screen.findByText('Search is unavailable, paste a YouTube link')).toBeTruthy();
  });

  it('the DJ (first name among bus speakers) starts a waiting queue', async () => {
    vi.useFakeTimers({ toFake: ['setInterval'] });
    // 'aaron' sorts first, and has spoken on the bus
    const api = renderAs('aaron', [
      ev('aaron', { k: 'hello' }, '2026-12-08T09:59:00'),
      ev('bob', { k: 'jbx.sub', id: B, ti: 'Björk - Hunter', d: 250 }, '2026-12-08T10:00:02'),
    ]);
    await screen.findByText('hi');
    act(() => {
      vi.advanceTimersByTime(5000);
    });
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith(
        'SoulSync',
        expect.objectContaining({ k: 'jbx.now', id: B, ti: 'Björk - Hunter', d: 250 }),
      ),
    );
  });

  it('someone who is not the DJ leaves it to the DJ', async () => {
    vi.useFakeTimers({ toFake: ['setInterval'] });
    const api = renderAs('zed', [
      ev('amy', { k: 'hello' }, '2026-12-08T09:59:00'),
      ev('bob', { k: 'jbx.sub', id: B, ti: 'Björk - Hunter', d: 250 }, '2026-12-08T10:00:02'),
    ]);
    await screen.findByText('hi');
    act(() => {
      vi.advanceTimersByTime(5000);
    });
    expect(api.protocol).not.toHaveBeenCalledWith(
      'SoulSync',
      expect.objectContaining({ k: 'jbx.now' }),
    );
  });

  it('tuning in plays the track at the live position; tuning out says so and stops', async () => {
    const made: { id: string; start: number; destroy: ReturnType<typeof vi.fn> }[] = [];
    (window as { YT?: unknown }).YT = {
      PlayerState: { ENDED: 0, PLAYING: 1, PAUSED: 2 },
      Player: class {
        destroy = vi.fn();
        constructor(_el: HTMLElement, o: { videoId: string; playerVars: { start: number } }) {
          made.push({ id: o.videoId, start: o.playerVars.start, destroy: this.destroy });
        }
        setVolume() {}
        getDuration() {
          return 268;
        }
        getPlayerState() {
          return 1;
        }
        loadVideoById() {}
      },
    };
    const api = renderAs('zed', playing(Math.floor(Date.now() / 1000) - 42));
    const panel = await openPanel();
    fireEvent.click(within(panel).getByRole('button', { name: '▶ Tune in' }));
    await waitFor(() => expect(made).toHaveLength(1));
    expect(made[0]!.id).toBe(A);
    expect(made[0]!.start).toBeGreaterThanOrEqual(42);
    expect(made[0]!.start).toBeLessThan(46);
    expect(api.protocol).toHaveBeenCalledWith('SoulSync', { k: 'jbx.tune', on: 1 });
    fireEvent.click(within(panel).getByRole('button', { name: 'Tune out' }));
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith('SoulSync', { k: 'jbx.tune', on: 0 }),
    );
    expect(made[0]!.destroy).toHaveBeenCalled();
  });

  it('the player outlives the page: it keeps playing and follows the room, until the room changes', async () => {
    const made: {
      id: string;
      destroy: ReturnType<typeof vi.fn>;
      load: ReturnType<typeof vi.fn>;
    }[] = [];
    (window as { YT?: unknown }).YT = {
      PlayerState: { ENDED: 0, PLAYING: 1, PAUSED: 2 },
      Player: class {
        destroy = vi.fn();
        loadVideoById = vi.fn();
        constructor(_el: HTMLElement, o: { videoId: string; events: { onReady: () => void } }) {
          made.push({ id: o.videoId, destroy: this.destroy, load: this.loadVideoById });
          setTimeout(() => o.events.onReady(), 0);
        }
        setVolume() {}
        getDuration() {
          return 268;
        }
        getPlayerState() {
          return 1;
        }
      },
    };
    const api = renderAs('zed', playing());
    const panel = await openPanel();
    fireEvent.click(within(panel).getByRole('button', { name: '▶ Tune in' }));
    await waitFor(() => expect(made).toHaveLength(1));
    // the player isn't in the page: it sits in a host on the body
    expect(document.getElementById('chat-jbx-host')?.querySelector('div')).toBeTruthy();
    await act(async () => {
      await new Promise((r) => setTimeout(r, 5));
    });

    // leave the page: no tune-out, the player stays
    cleanup();
    expect(made[0]!.destroy).not.toHaveBeenCalled();
    expect(api.protocol).not.toHaveBeenCalledWith('SoulSync', { k: 'jbx.tune', on: 0 });
    expect(tunedRoom()).toBe('SoulSync');

    // off the page the room moves on: the player follows its next track
    act(() => {
      window.dispatchEvent(
        new CustomEvent('ss:chat-room-protocol', {
          detail: {
            room: 'SoulSync',
            events: [ev('bob', { k: 'jbx.now', id: B, ti: 'Björk - Hunter', d: 250 }, 'x')],
          },
        }),
      );
    });
    expect(made[0]!.load).toHaveBeenCalledWith(expect.objectContaining({ videoId: B }));
    // ...but not another room's
    act(() => {
      window.dispatchEvent(
        new CustomEvent('ss:chat-room-protocol', {
          detail: { room: 'Elsewhere', events: [ev('x', { k: 'jbx.now', id: C, ti: 'c' }, 'y')] },
        }),
      );
    });
    expect(made[0]!.load).not.toHaveBeenCalledWith(expect.objectContaining({ videoId: C }));

    // back on the page: still tuned in, so the panel is open on its own and
    // offers Tune out
    renderAs('zed', playing());
    const again = await screen.findByLabelText('Room jukebox');
    expect(await within(again).findByRole('button', { name: 'Tune out' })).toBeTruthy();
    cleanup();

    // a page in another room: we leave SoulSync's party, and say so there
    renderAs('zed', [], ['amy', 'zed'], 'Other');
    await screen.findByText('hi');
    await waitFor(() => expect(made[0]!.destroy).toHaveBeenCalled());
    expect(tunedRoom()).toBeNull();
    expect(api.protocol).toHaveBeenCalledWith('SoulSync', { k: 'jbx.tune', on: 0 });
  });

  it('on a DM the player follows the room from its pushes, and a track end asks the room', async () => {
    const made: {
      load: ReturnType<typeof vi.fn>;
      change: (e: { data: number }) => void;
    }[] = [];
    (window as { YT?: unknown }).YT = {
      PlayerState: { ENDED: 0, PLAYING: 1, PAUSED: 2 },
      Player: class {
        loadVideoById = vi.fn();
        constructor(
          _el: HTMLElement,
          o: { events: { onReady: () => void; onStateChange: (e: { data: number }) => void } },
        ) {
          made.push({ load: this.loadVideoById, change: o.events.onStateChange });
          setTimeout(() => o.events.onReady(), 0);
        }
        destroy() {}
        setVolume() {}
        getDuration() {
          return 268;
        }
        getPlayerState() {
          return 1;
        }
      },
    };
    const api = renderAs('zed', playing());
    const panel = await openPanel();
    fireEvent.click(within(panel).getByRole('button', { name: '▶ Tune in' }));
    await waitFor(() => expect(made).toHaveLength(1));
    await act(async () => {
      await new Promise((r) => setTimeout(r, 5));
    });

    // a DM is the view: the page keeps no bus for the room there
    act(() => {
      (window as { __ssChatOpen?: unknown }).__ssChatOpen = { pm: 'amy' };
      window.dispatchEvent(new CustomEvent('ss:chat-open'));
    });
    await waitFor(() => expect(api.conversation).toHaveBeenCalled());
    act(() => {
      window.dispatchEvent(
        new CustomEvent('ss:chat-room-protocol', {
          detail: {
            room: 'SoulSync',
            events: [ev('bob', { k: 'jbx.now', id: B, ti: 'Björk - Hunter', d: 250 }, 'x')],
          },
        }),
      );
    });
    expect(made[0]!.load).toHaveBeenCalledWith(expect.objectContaining({ videoId: B }));

    // the track ends: the room's own answer moves the queue, not the page's
    // stale one
    api.room.mockClear();
    act(() => made[0]!.change({ data: 0 }));
    await waitFor(() => expect(api.room).toHaveBeenCalled());
  });

  it('the panel costs nothing per frame while nobody is tuned in', async () => {
    (window as { YT?: unknown }).YT = {
      PlayerState: { ENDED: 0, PLAYING: 1, PAUSED: 2 },
      Player: class {
        destroy() {}
        setVolume() {}
      },
    };
    const deps = { protocol: vi.fn(async () => ({})), room: vi.fn(async () => ({})), self: 'zed' };
    const now = { id: A, ti: 'a', d: 268, by: 'bob', at: Math.floor(Date.now() / 1000) };
    // tuned in once and out again: the app's player host stays on the body
    await startPlayer('SoulSync', deps, now);
    stopPlayer();
    const raf = vi.spyOn(window, 'requestAnimationFrame');
    const slot = document.createElement('div');
    document.body.append(slot);
    try {
      attachSlot(slot);
      expect(raf).not.toHaveBeenCalled();
      await startPlayer('SoulSync', deps, now);
      expect(raf).toHaveBeenCalled();
    } finally {
      attachSlot(null);
      slot.remove();
      raf.mockRestore();
    }
  });

  it('a track change while the player boots is caught up once it is ready', async () => {
    let ready: () => void = () => undefined;
    const load = vi.fn();
    (window as { YT?: unknown }).YT = {
      PlayerState: { ENDED: 0, PLAYING: 1, PAUSED: 2 },
      Player: class {
        loadVideoById = load;
        constructor(_el: HTMLElement, o: { events: { onReady: () => void } }) {
          ready = o.events.onReady;
        }
        destroy() {}
        setVolume() {}
      },
    };
    const deps = {
      protocol: vi.fn(async () => ({ ok: true })),
      room: vi.fn(async () => ({})),
      self: 'zed',
    };
    const at = Math.floor(Date.now() / 1000);
    await startPlayer('SoulSync', deps, { id: A, ti: 'a', d: 268, by: 'bob', at });
    syncPlayer({ id: B, ti: 'b', d: 250, by: 'bob', at });
    expect(load).not.toHaveBeenCalled();
    ready();
    expect(load).toHaveBeenCalledWith(expect.objectContaining({ videoId: B }));
  });

  it('the player stays inside its scrolling card, clipped like the panel would clip it', async () => {
    (window as { YT?: unknown }).YT = {
      PlayerState: { ENDED: 0, PLAYING: 1, PAUSED: 2 },
      Player: class {
        destroy() {}
        setVolume() {}
      },
    };
    const rect = (top: number, left: number, w: number, h: number) =>
      ({ top, left, width: w, height: h, bottom: top + h, right: left + w }) as DOMRect;
    const card = document.createElement('div');
    card.style.overflowY = 'auto';
    card.getBoundingClientRect = () => rect(100, 10, 200, 300);
    const slot = document.createElement('div');
    card.append(slot);
    document.body.append(card);
    await startPlayer(
      'SoulSync',
      { protocol: vi.fn(async () => ({})), room: vi.fn(async () => ({})), self: 'zed' },
      { id: A, ti: 'a', d: 268, by: 'bob', at: Math.floor(Date.now() / 1000) },
    );
    const host = () => document.getElementById('chat-jbx-host')!;
    try {
      // the slot runs 58px past the card's bottom: that part is cut off
      slot.getBoundingClientRect = () => rect(300, 10, 200, 158);
      attachSlot(slot);
      expect(host().style.top).toBe('300px');
      expect(host().style.clipPath).toBe('inset(0px 0px 58px 0px)');
      expect(host().style.visibility).toBe('');
      // scrolled out of the card entirely: hidden, still there and playing
      slot.getBoundingClientRect = () => rect(500, 10, 200, 158);
      attachSlot(slot);
      expect(host().style.visibility).toBe('hidden');
      expect(host().querySelector('div')).toBeTruthy();
    } finally {
      attachSlot(null);
      card.remove();
    }
  });

  it('/skip and /tune work from the composer', async () => {
    localStorage.setItem('chat_ss_only', '1');
    const api = renderAs('zed', playing());
    const box = (await screen.findByRole('textbox', { name: /Message #/ })) as HTMLTextAreaElement;
    await waitFor(() => expect(box.disabled).toBe(false));
    fireEvent.change(box, { target: { value: '/skip' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith('SoulSync', { k: 'jbx.skip', o: A }),
    );
  });
});

describe('the 🎵 chip in a message', () => {
  afterEach(() => {
    delete (globalThis as { ChatPage?: unknown }).ChatPage;
  });

  it("goes through chat.js's embed handler to this page's jukebox", () => {
    const embedAction = vi.fn((target: Element, onJukebox?: (id: string) => void) => {
      const id = target.closest('[data-chat-jbx-add]')?.getAttribute('data-chat-jbx-add');
      if (id) onJukebox?.(id);
      return !!id;
    });
    (globalThis as { ChatPage?: unknown }).ChatPage = {
      renderRich: () => `<button type="button" data-chat-jbx-add="${C}">🎵 jukebox</button>`,
      embedAction,
    };
    const add = vi.fn();
    render(
      <JukeboxAdd.Provider value={add}>
        <ChatText text="https://youtu.be/ccccccccccc" rich selfName="zed" />
      </JukeboxAdd.Provider>,
    );
    fireEvent.click(screen.getByRole('button', { name: '🎵 jukebox' }));
    expect(add).toHaveBeenCalledWith(C);
  });
});
