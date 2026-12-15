import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import type { ChatApi } from '../-chat.api';
import type { ChatProtocolEvent } from '../-chat.types';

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

function renderAs(self: string, protocol: ChatProtocolEvent[], users = ['amy', 'bob', self]) {
  const api: Record<keyof ChatApi, FakeFn> = {
    status: vi.fn(async () => ({
      configured: true,
      room: 'SoulSync',
      can_send: true,
      is_admin: false,
      username: self,
    })),
    rooms: vi.fn(async () => ({ home: 'SoulSync', rooms: [] })),
    room: vi.fn(async () => ({
      room: 'SoulSync',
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
