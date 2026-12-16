import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import type { ChatApi } from '../-chat.api';
import type { ChatProtocolEvent } from '../-chat.types';

import protocolSrc from '../../../../static/chat-protocol.js?raw';
import { ChatView } from './chat-page';

// eslint-disable-next-line @typescript-eslint/no-explicit-any -- fakes take any shape
type FakeFn = ReturnType<typeof vi.fn<(...args: any[]) => Promise<any>>>;

beforeAll(() => {
  new Function(protocolSrc)();
});
afterAll(() => {
  delete (globalThis as { ChatProtocol?: unknown }).ChatProtocol;
  delete (globalThis as { ChatPage?: unknown }).ChatPage;
});

const WANT = '[wanted] Takk by Sigur Rós';

function renderAs(self: string, protocol: ChatProtocolEvent[] = []) {
  // chat.js draws the wanted card; a stand-in with its data attributes
  (globalThis as { ChatPage?: unknown }).ChatPage = {
    wantCardHtml: (m: { message?: string }) =>
      m.message === WANT
        ? '<div class="chat-wanted-card" data-wanted-title="Takk" data-wanted-artist="Sigur Rós" data-wanted-type="album" data-wanted-year="2005">' +
          '<button data-chat-wanted-share data-wanted-user="amy" data-wanted-title="Takk" data-wanted-artist="Sigur Rós">⚡ Share</button></div>'
        : null,
    setProtocolLog: vi.fn(),
    ping: vi.fn(),
  };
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
      messages: [{ username: 'amy', timestamp: '2026-12-08T10:00:00', message: WANT, rich: true }],
      users: [],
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
    resolveShare: vi.fn(async () => ({
      found: true,
      title: 'Takk...',
      tracks: [{ filename: 'Takk/01 Takk.flac', size: 3_000_000, bitrate: 900, title: 'Takk' }],
      total_size: 3_000_000,
    })),
    downloadFrom: vi.fn(async () => ({ queued: 1 })),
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
    watchLibrary: vi.fn(async () => ({ results: [] })),
    watchOwned: vi.fn(async () => ({ owned: {}, art: {} })),
    watchPlayable: vi.fn(async () => ({ verdict: 'yes' })),
    watchGrab: vi.fn(async () => ({ success: true })),
    metaSearch: vi.fn(async () => ({})),
  };
  render(<ChatView options={{ api: api as unknown as ChatApi, pollMs: 0 }} />);
  return api;
}

const offer = (from: string, to: string, ts: string): ChatProtocolEvent => ({
  username: from,
  timestamp: ts,
  p: {
    k: 'want.share',
    to,
    t: 'Takk',
    a: 'Sigur Rós',
    cnt: 1,
    tr: ['Takk/01 Takk.flac|3000000|900|Takk'],
  },
});

beforeEach(() => {
  localStorage.clear();
  Object.defineProperty(HTMLElement.prototype, 'scrollTo', { configurable: true, value() {} });
});

describe('offering a wanted release from our library', () => {
  it('looks the release up, shows what goes, and sends the offer to the asker', async () => {
    const api = renderAs('boulder');
    fireEvent.click(await screen.findByText('⚡ Share'));
    await waitFor(() =>
      expect(api.resolveShare).toHaveBeenCalledWith({
        title: 'Takk',
        artist: 'Sigur Rós',
        album: '',
        type: 'album',
      }),
    );
    expect(await screen.findByText('01 Takk.flac')).toBeTruthy();
    fireEvent.click(screen.getByText('🚀 Send Share Offer'));
    await waitFor(() => expect(api.protocol).toHaveBeenCalled());
    const [room, p] = api.protocol.mock.calls[0]!;
    expect(room).toBe('SoulSync');
    expect(p).toMatchObject({
      k: 'want.share',
      to: 'amy',
      t: 'Takk...',
      tr: ['Takk/01 Takk.flac|3000000|900|Takk'],
    });
    await waitFor(() => expect(screen.queryByText('🚀 Send Share Offer')).toBeNull());
  });

  it('never offers our own wanted card back to us', async () => {
    const api = renderAs('amy');
    fireEvent.click(await screen.findByText('⚡ Share'));
    expect(api.resolveShare).not.toHaveBeenCalled();
  });
});

describe('an offer made to us', () => {
  it('opens when it arrives live, and accepting downloads it and tells the sharer', async () => {
    const api = renderAs('boulder');
    await screen.findByText('⚡ Share');
    act(() => {
      window.dispatchEvent(
        new CustomEvent('ss:chat-room-protocol', {
          detail: { room: 'SoulSync', events: [offer('zed', 'Boulder', '2026-12-15T09:00:00')] },
        }),
      );
    });
    fireEvent.click(await screen.findByText('📥 Accept & Start Download'));
    await waitFor(() =>
      expect(api.downloadFrom).toHaveBeenCalledWith('zed', [
        { filename: 'Takk/01 Takk.flac', size: 3000000 },
      ]),
    );
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith('SoulSync', {
        k: 'want.accept',
        to: 'zed',
        t: 'Takk',
        a: 'Sigur Rós',
      }),
    );
  });

  it("an offer already in the room's history doesn't pop up", async () => {
    renderAs('boulder', [offer('zed', 'boulder', '2026-12-14T09:00:00')]);
    await screen.findByText('⚡ Share');
    expect(screen.queryByText('📥 Accept & Start Download')).toBeNull();
  });

  it('an offer to someone else stays theirs', async () => {
    renderAs('boulder');
    await screen.findByText('⚡ Share');
    act(() => {
      window.dispatchEvent(
        new CustomEvent('ss:chat-room-protocol', {
          detail: { room: 'SoulSync', events: [offer('zed', 'amy', '2026-12-15T09:00:00')] },
        }),
      );
    });
    expect(screen.queryByText('📥 Accept & Start Download')).toBeNull();
  });
});
