import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import type { ChatApi } from '../-chat.api';
import type { ChatProtocolEvent } from '../-chat.types';

import { ChatFailure } from '../-chat.api';
import protocolSrc from '../../../../static/chat-protocol.js?raw';
import { ChatView } from './chat-page';

// eslint-disable-next-line @typescript-eslint/no-explicit-any -- fakes take any shape
type FakeFn = ReturnType<typeof vi.fn<(...args: any[]) => Promise<any>>>;

beforeAll(() => {
  new Function(protocolSrc)();
});
afterAll(() => {
  delete (globalThis as { ChatProtocol?: unknown }).ChatProtocol;
});

let clock = Date.parse('2026-12-08T10:00:00Z');
const stamp = () => new Date((clock += 1000)).toISOString();
const nom = (by: string, p: Record<string, unknown>): ChatProtocolEvent => ({
  username: by,
  timestamp: stamp(),
  p: { k: 'watch.nom', ...p } as ChatProtocolEvent['p'],
});

/** a room whose bus echoes what we send, as slskd does */
function renderAs(self: string, bus: ChatProtocolEvent[], owned: Record<string, boolean>) {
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
      users: [{ username: 'amy' }, { username: self }],
      can_send: true,
      protocol: [...bus],
    })),
    history: vi.fn(async () => ({ messages: [], done: true })),
    search: vi.fn(async () => ({ messages: [] })),
    send: vi.fn(async () => ({ ok: true })),
    react: vi.fn(async () => ({ ok: true })),
    protocol: vi.fn(async (_room: string, p: ChatProtocolEvent['p']) => {
      bus.push({ username: self, timestamp: stamp(), p });
      return { ok: true };
    }),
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
    jukeboxResolve: vi.fn(async () => ({ results: [] })),
    jukeboxRadio: vi.fn(async () => ({ query: null })),
    arcadeBank: vi.fn(async () => ({ balance: 500 })),
    arcadeBankDelta: vi.fn(async () => ({ balance: 500 })),
    watchLibrary: vi.fn(async () => ({
      results: [
        {
          kind: 'movie',
          tmdb_id: 603,
          title: 'The Matrix',
          year: 1999,
          rating: 8.2,
          art: '/api/video/poster/movie/9?w=185',
          po: 'https://image.tmdb.org/t/p/w185/m.jpg',
        },
        {
          kind: 'show',
          tmdb_id: 1396,
          title: 'Breaking Bad',
          year: 2008,
          owned_count: 40,
          episode_count: 62,
        },
      ],
    })),
    watchOwned: vi.fn(async () => ({ owned, art: { 'm:603': '/api/video/poster/movie/9?w=185' } })),
    watchPlayable: vi.fn(async () => ({ verdict: 'no', reasons: ['AC3 audio'] })),
    watchGrab: vi.fn(async () => ({ success: true })),
    metaSearch: vi.fn(async () => ({})),
  };
  render(<ChatView options={{ api: api as unknown as ChatApi, pollMs: 0 }} />);
  return api;
}

const card = () => screen.findByLabelText('Watch Together');

describe('Watch Together', () => {
  beforeEach(() => localStorage.clear());

  it('shows the ballot with what this library has, and grabs what it lacks', async () => {
    const api = renderAs(
      'zed',
      [
        nom('amy', { id: '603', kd: 'm', ti: 'The Matrix', y: '1999' }),
        nom('amy', { id: '1396', kd: 't', s: 1, e: 1, ti: 'Breaking Bad' }),
      ],
      {
        'm:603': true,
        't:1396:1x1': false,
      },
    );
    const c = await card();
    expect(within(c).getByText('2 nominated · 0 votes')).toBeTruthy();
    expect(await within(c).findByText('✓ you have this')).toBeTruthy();
    expect(api.watchOwned).toHaveBeenCalledWith([
      { kd: 'm', id: '603' },
      { kd: 't', id: '1396', s: 1, e: 1 },
    ]);
    // our own poster for the one we have
    expect(c.querySelector('img')?.getAttribute('src')).toBe('/api/video/poster/movie/9?w=185');
    fireEvent.click(within(c).getByRole('button', { name: 'Grab' }));
    await waitFor(() =>
      expect(api.watchGrab).toHaveBeenCalledWith({
        kd: 't',
        id: '1396',
        ti: 'Breaking Bad',
        s: 1,
        e: 1,
      }),
    );
    expect(await within(c).findByText('grabbing…')).toBeTruthy();
    fireEvent.click(within(c).getByRole('button', { name: 'Vote for The Matrix' }));
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith('SoulSync', { k: 'watch.vote', o: 'm:603' }),
    );
  });

  it('▶ Play starts the showing and, with a copy here, joins it: our stream, the warning shown', async () => {
    const api = renderAs('zed', [nom('amy', { id: '603', kd: 'm', ti: 'The Matrix', y: '1999' })], {
      'm:603': true,
    });
    const c = await card();
    await within(c).findByText('✓ you have this');
    fireEvent.click(within(c).getByRole('button', { name: 'Play The Matrix' }));
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith('SoulSync', { k: 'watch.start', o: 'm:603' }),
    );
    const video = await waitFor(() => {
      const v = document.querySelector('video');
      expect(v).not.toBeNull();
      return v!;
    });
    expect(video.getAttribute('src')).toBe('/api/video/watch/stream?kd=m&id=603');
    expect(await screen.findByText('⚠ AC3 audio')).toBeTruthy();
    // the starter runs it
    expect(within(c).getByRole('button', { name: '⏸ Pause' })).toBeTruthy();
    fireEvent.click(within(c).getByRole('button', { name: '⏏ Leave' }));
    await waitFor(() => expect(document.querySelector('video')).toBeNull());
  });

  it("someone else's showing: the verdict is on the Join button before the click", async () => {
    const bus = [nom('amy', { id: '603', kd: 'm', ti: 'The Matrix' })];
    bus.push({
      username: 'amy',
      timestamp: stamp(),
      p: { k: 'watch.start', o: 'm:603' } as ChatProtocolEvent['p'],
    });
    renderAs('zed', bus, { 'm:603': true });
    const c = await card();
    expect(await within(c).findByRole('button', { name: '▶ Join anyway' })).toBeTruthy();
    expect(within(c).getByText("⚠ won't play here")).toBeTruthy();
    // not ours to pause
    expect(within(c).queryByRole('button', { name: '⏸ Pause' })).toBeNull();
  });

  it('nominates from the library: a movie at once, an episode after picking S and E', async () => {
    const api = renderAs('zed', [], {});
    fireEvent.click(await screen.findByRole('button', { name: '🎬 Watch Together' }));
    const picker = screen.getByRole('dialog', { name: 'Nominate for Watch Together' });
    fireEvent.change(within(picker).getByRole('textbox'), { target: { value: 'ma' } });
    fireEvent.click(
      await within(picker).findByRole('button', { name: 'Pick an episode of Breaking Bad' }),
    );
    fireEvent.change(within(picker).getByRole('spinbutton', { name: /Season/ }), {
      target: { value: '2' },
    });
    fireEvent.change(within(picker).getByRole('spinbutton', { name: /Episode/ }), {
      target: { value: '5' },
    });
    fireEvent.click(within(picker).getByRole('button', { name: 'Nominate S·E' }));
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith('SoulSync', {
        k: 'watch.nom',
        id: '1396',
        kd: 't',
        ti: 'Breaking Bad',
        y: '2008',
        s: 2,
        e: 5,
      }),
    );
    expect(screen.queryByRole('dialog', { name: 'Nominate for Watch Together' })).toBeNull();
  });

  it('Start now nominates and starts as soon as the room has it', async () => {
    const api = renderAs('zed', [], {});
    fireEvent.click(await screen.findByRole('button', { name: '🎬 Watch Together' }));
    const picker = screen.getByRole('dialog', { name: 'Nominate for Watch Together' });
    fireEvent.change(within(picker).getByRole('textbox'), { target: { value: 'ma' } });
    fireEvent.click(await within(picker).findByRole('button', { name: 'Start The Matrix now' }));
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith(
        'SoulSync',
        expect.objectContaining({ k: 'watch.nom', po: 'https://image.tmdb.org/t/p/w185/m.jpg' }),
      ),
    );
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith('SoulSync', { k: 'watch.start', o: 'm:603' }),
    );
  });

  it('a profile without the video side sees the ballot, no ownership', async () => {
    const api = renderAs('zed', [nom('amy', { id: '603', kd: 'm', ti: 'The Matrix' })], {});
    api.watchOwned.mockRejectedValue(new ChatFailure('no', 403));
    const c = await card();
    await waitFor(() => expect(api.watchOwned).toHaveBeenCalled());
    expect(within(c).queryByText('✓ you have this')).toBeNull();
    expect(within(c).queryByRole('button', { name: 'Grab' })).toBeNull();
  });
});
