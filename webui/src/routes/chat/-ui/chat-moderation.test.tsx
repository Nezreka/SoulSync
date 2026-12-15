import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import type { ChatApi } from '../-chat.api';
import type { ChatMessage, ChatProtocolEvent } from '../-chat.types';

import { mergeProtocol, PROTOCOL_KEEP } from '../-chat.protocol';
import protocolSrc from '../../../../static/chat-protocol.js?raw';
import { ChatView } from './chat-page';

// eslint-disable-next-line @typescript-eslint/no-explicit-any -- fakes take any shape
type FakeFn = ReturnType<typeof vi.fn<(...args: any[]) => Promise<any>>>;

// the real chat-protocol.js, so these test the folds every client runs
beforeAll(() => {
  new Function(protocolSrc)();
});
afterAll(() => {
  delete (globalThis as { ChatProtocol?: unknown }).ChatProtocol;
});

const MOD = 'BoulderBadgeDad'; // chat-protocol.js CHAT_MODERATORS (any case)
const msgs: ChatMessage[] = [
  { username: 'troll', timestamp: '2026-12-08T10:00:00', message: 'spam spam', rich: true },
  { username: 'amy', timestamp: '2026-12-08T10:01:00', message: 'a good tip', rich: true },
];

function fakeApi(self: string, protocol: ChatProtocolEvent[] = []) {
  const api: Record<keyof ChatApi, FakeFn> = {
    status: vi.fn(async () => ({
      configured: true,
      room: 'SoulSync',
      can_send: true,
      is_admin: true,
      username: self,
    })),
    rooms: vi.fn(async () => ({ home: 'SoulSync', rooms: [{ name: 'SoulSync', home: true }] })),
    room: vi.fn(async () => ({
      room: 'SoulSync',
      joined: true,
      messages: msgs,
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
    watchLibrary: vi.fn(async () => ({ results: [] })),
    watchOwned: vi.fn(async () => ({ owned: {}, art: {} })),
    watchPlayable: vi.fn(async () => ({ verdict: 'yes' })),
    watchGrab: vi.fn(async () => ({ success: true })),
    metaSearch: vi.fn(async () => ({})),
  };
  return api;
}

function renderAs(self: string, protocol: ChatProtocolEvent[] = []) {
  const api = fakeApi(self, protocol);
  render(<ChatView options={{ api: api as unknown as ChatApi, pollMs: 0 }} />);
  return api;
}

const ev = (username: string, p: ChatProtocolEvent['p'], ts = 't1'): ChatProtocolEvent => ({
  username,
  timestamp: ts,
  p,
});

beforeEach(() => {
  localStorage.clear();
  Object.defineProperty(HTMLElement.prototype, 'scrollTo', { configurable: true, value() {} });
});

describe('bus log', () => {
  it('drops repeats and junk, keeps the newest past the cap', () => {
    const a = ev('amy', { k: 'typ' }, '1');
    let r = mergeProtocol(
      [],
      [a, a, null as unknown as ChatProtocolEvent, { username: 'x', p: {} } as ChatProtocolEvent],
      null,
    );
    expect(r.log).toEqual([a]);
    expect(r.fresh).toEqual([a]);
    r = mergeProtocol(r.log, [a], null);
    expect(r.fresh).toEqual([]);
    const many = Array.from({ length: PROTOCOL_KEEP + 5 }, (_, i) =>
      ev('amy', { k: 'typ' }, String(i)),
    );
    const big = mergeProtocol([], many, null).log;
    expect(big).toHaveLength(PROTOCOL_KEEP);
    expect(big[big.length - 1]!.timestamp).toBe(String(PROTOCOL_KEEP + 4));
  });

  it('game carriers are kept longer than the rest', () => {
    const games = Array.from({ length: PROTOCOL_KEEP + 5 }, (_, i) =>
      ev('amy', { k: 'gm.move' }, `g${i}`),
    );
    expect(mergeProtocol([], games, null).log).toHaveLength(PROTOCOL_KEEP + 5);
  });

  it('hostile payloads are refused by the real parser', () => {
    const cp = (globalThis as { ChatProtocol?: { parseProtocol: (e: { p: unknown }) => unknown } })
      .ChatProtocol!;
    const r = mergeProtocol(
      [],
      [ev('x', { k: 'NOT A KIND' }), ev('x', { k: 'pin.add', u: 'a', ts: '1' })],
      cp as never,
    );
    expect(r.log.map((e) => e.p.k)).toEqual(['pin.add']);
  });
});

describe('moderation', () => {
  it("a moderator's hide collapses the message for everyone; a reader can still look", async () => {
    renderAs('amy', [ev(MOD, { k: 'mod.hide', u: 'troll', ts: '2026-12-08T10:00:00' })]);
    expect(await screen.findByText(/hidden by a moderator/)).toBeTruthy();
    expect(screen.queryByText('spam spam')).toBeNull();
    // not a moderator: no unhide
    expect(screen.queryByRole('button', { name: 'unhide' })).toBeNull();
    fireEvent.click(screen.getByText(/hidden by a moderator/));
    expect(await screen.findByText('spam spam')).toBeTruthy();
  });

  it("anyone else's hide does nothing (the fold only trusts moderators)", async () => {
    renderAs('amy', [ev('troll', { k: 'mod.hide', u: 'amy', ts: '2026-12-08T10:01:00' })]);
    expect(await screen.findByText('a good tip')).toBeTruthy();
    expect(screen.queryByText(/hidden by a moderator/)).toBeNull();
  });

  it('a moderator gets pin and hide on lines, and unhide on a hidden one', async () => {
    const api = renderAs(MOD, [ev(MOD, { k: 'mod.hide', u: 'troll', ts: '2026-12-08T10:00:00' })]);
    await screen.findByText('a good tip');
    fireEvent.click(screen.getByRole('button', { name: 'unhide' }));
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith('SoulSync', {
        k: 'mod.unhide',
        u: 'troll',
        ts: '2026-12-08T10:00:00',
      }),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Pin to the room board' }));
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith('SoulSync', {
        k: 'pin.add',
        u: 'amy',
        ts: '2026-12-08T10:01:00',
        x: 'a good tip',
      }),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Hide for everyone' }));
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith('SoulSync', {
        k: 'mod.hide',
        u: 'amy',
        ts: '2026-12-08T10:01:00',
      }),
    );
  });

  it('nobody else sees pin or hide', async () => {
    renderAs('amy');
    await screen.findByText('spam spam');
    expect(screen.queryByRole('button', { name: 'Pin to the room board' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Hide for everyone' })).toBeNull();
  });

  it('the pin board lists moderator pins, newest first; a moderator can unpin', async () => {
    const api = renderAs(MOD, [
      ev(MOD, { k: 'pin.add', u: 'amy', ts: '1', x: 'first tip' }, 'a'),
      ev('troll', { k: 'pin.add', u: 'troll', ts: '2', x: 'fake pin' }, 'b'),
      ev(MOD, { k: 'pin.add', u: 'amy', ts: '3', x: 'second tip' }, 'c'),
    ]);
    await screen.findByText('a good tip');
    fireEvent.click(screen.getByRole('button', { name: 'Pinned messages, 2' }));
    const board = screen.getByRole('region', { name: 'Pinned messages' });
    const rows = [...board.querySelectorAll('.chat-pin-text')].map((n) => n.textContent);
    expect(rows).toEqual(['amy second tip', 'amy first tip']);
    expect(within(board).queryByText(/fake pin/)).toBeNull();
    fireEvent.click(within(board).getAllByRole('button', { name: "Unpin amy's message" })[0]!);
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith('SoulSync', { k: 'pin.del', u: 'amy', ts: '3' }),
    );
  });

  it('the topic shows in the head and anyone who can send can set it', async () => {
    const api = renderAs('amy', [ev('mira', { k: 'topic.set', t: 'listening party at 9' }, 'a')]);
    const topic = await screen.findByText('listening party at 9');
    expect(topic.getAttribute('title')).toBe('topic set by mira');
    fireEvent.click(screen.getByRole('button', { name: 'Set the room topic' }));
    const input = screen.getByRole('textbox', { name: 'Room topic' });
    fireEvent.change(input, { target: { value: 'new topic' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith('SoulSync', { k: 'topic.set', t: 'new topic' }),
    );
  });

  it('a live push of a hide folds in without waiting for the poll', async () => {
    renderAs('amy');
    await screen.findByText('spam spam');
    act(() => {
      window.dispatchEvent(
        new CustomEvent('ss:chat-room-protocol', {
          detail: {
            room: 'SoulSync',
            events: [ev(MOD, { k: 'mod.hide', u: 'troll', ts: '2026-12-08T10:00:00' }, 'z')],
          },
        }),
      );
    });
    expect(await screen.findByText(/hidden by a moderator/)).toBeTruthy();
  });
});
