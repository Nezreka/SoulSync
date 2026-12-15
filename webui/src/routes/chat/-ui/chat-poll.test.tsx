import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import type { ChatApi } from '../-chat.api';
import type { ChatProtocolEvent } from '../-chat.types';

import protocolSrc from '../../../../static/chat-protocol.js?raw';
import { ChatView } from './chat-page';
import { pollStartEvent } from './chat-poll';

// eslint-disable-next-line @typescript-eslint/no-explicit-any -- fakes take any shape
type FakeFn = ReturnType<typeof vi.fn<(...args: any[]) => Promise<any>>>;

// the real fold every client runs
beforeAll(() => {
  new Function(protocolSrc)();
});
afterAll(() => {
  delete (globalThis as { ChatProtocol?: unknown }).ChatProtocol;
});

const iso = (ms: number) => new Date(ms).toISOString();
const ev = (username: string, p: ChatProtocolEvent['p'], ts: string): ChatProtocolEvent => ({
  username,
  timestamp: ts,
  p,
});

function renderAs(self: string, protocol: ChatProtocolEvent[]) {
  const api: Record<keyof ChatApi, FakeFn> = {
    status: vi.fn(async () => ({
      configured: true,
      room: 'SoulSync',
      can_send: true,
      is_admin: true,
      username: self,
    })),
    rooms: vi.fn(async () => ({ home: 'SoulSync', rooms: [] })),
    room: vi.fn(async () => ({
      room: 'SoulSync',
      joined: true,
      messages: [{ username: 'amy', timestamp: '2026-12-08T10:00:00', message: 'hi', rich: true }],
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
  render(<ChatView options={{ api: api as unknown as ChatApi, pollMs: 0 }} />);
  return api;
}

const start = (by: string, ts: string, extra: Record<string, unknown> = {}) =>
  ev(
    by,
    {
      k: 'poll.start',
      q: 'Best Sigur Rós album?',
      o1: 'Takk',
      o2: 'Ágætis byrjun',
      o3: '()',
      ...extra,
    },
    ts,
  );

beforeEach(() => {
  localStorage.clear();
  Object.defineProperty(HTMLElement.prototype, 'scrollTo', { configurable: true, value() {} });
});

describe('starting a poll', () => {
  it('drops blank options, renumbers the rest, needs a question and two options', () => {
    expect(pollStartEvent(' Q ', ['a', '', ' b ', ''], 300, true)).toEqual({
      k: 'poll.start',
      q: 'Q',
      o1: 'a',
      o2: 'b',
      dur: 300,
      sv: 1,
    });
    expect(pollStartEvent('Q', ['a', ''], 0, false)).toBeNull();
    expect(pollStartEvent('', ['a', 'b'], 0, false)).toBeNull();
  });

  it('the composer pop sends poll.start', async () => {
    const api = renderAs('amy', []);
    const box = await screen.findByRole('textbox', { name: /Message #/ });
    await waitFor(() => expect((box as HTMLTextAreaElement).disabled).toBe(false));
    fireEvent.click(screen.getByRole('button', { name: 'Start a room poll' }));
    const pop = screen.getByRole('dialog', { name: 'Start a room poll' });
    fireEvent.click(within(pop).getByRole('button', { name: 'Start poll' }));
    expect(within(pop).getByRole('alert').textContent).toMatch(/at least 2 options/);
    fireEvent.change(within(pop).getByRole('textbox', { name: 'Poll question' }), {
      target: { value: 'Tonight?' },
    });
    fireEvent.change(within(pop).getByRole('textbox', { name: 'Option 1' }), {
      target: { value: 'yes' },
    });
    fireEvent.change(within(pop).getByRole('textbox', { name: 'Option 3' }), {
      target: { value: 'no' },
    });
    fireEvent.change(within(pop).getByRole('combobox', { name: 'Poll duration' }), {
      target: { value: '900' },
    });
    fireEvent.click(within(pop).getByRole('button', { name: 'Start poll' }));
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith('SoulSync', {
        k: 'poll.start',
        q: 'Tonight?',
        o1: 'yes',
        o2: 'no',
        dur: 900,
      }),
    );
  });
});

describe('the poll card', () => {
  it('counts votes, marks yours, and sends a vote', async () => {
    const api = renderAs('amy', [
      start('mira', 'a'),
      ev('bob', { k: 'poll.vote', o: '2' }, 'b'),
      ev('amy', { k: 'poll.vote', o: '2' }, 'c'),
    ]);
    const card = await screen.findByRole('region', { name: 'Poll: Best Sigur Rós album?' });
    expect(within(card).getByText(/2 votes · by mira/)).toBeTruthy();
    const mine = within(card).getByRole('button', { name: /Ágætis byrjun/ });
    expect(mine.getAttribute('aria-pressed')).toBe('true');
    expect(within(card).getAllByText(/100%/)).toHaveLength(1);
    fireEvent.click(within(card).getByRole('button', { name: 'Takk' }));
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith('SoulSync', { k: 'poll.vote', o: '1' }),
    );
  });

  it('only the starter (or a moderator) can end it', async () => {
    renderAs('amy', [start('mira', 'a')]);
    const card = await screen.findByRole('region', { name: /Poll:/ });
    expect(within(card).queryByRole('button', { name: 'End poll' })).toBeNull();
  });

  it('the starter ends it', async () => {
    const api = renderAs('mira', [start('mira', 'a')]);
    const card = await screen.findByRole('region', { name: /Poll:/ });
    fireEvent.click(within(card).getByRole('button', { name: 'End poll' }));
    await waitFor(() => expect(api.protocol).toHaveBeenCalledWith('SoulSync', { k: 'poll.end' }));
  });

  it('a closed poll shows the result, no vote buttons, and dismissing it sticks', async () => {
    renderAs('amy', [
      start('mira', 'a'),
      ev('bob', { k: 'poll.vote', o: '1' }, 'b'),
      ev('mira', { k: 'poll.end' }, 'c'),
    ]);
    const card = await screen.findByRole('region', { name: /Poll:/ });
    expect(within(card).getByText(/final/)).toBeTruthy();
    expect(within(card).queryByRole('button', { name: 'Takk' })).toBeNull();
    expect(card.querySelector('.chat-poll-opt--win')?.textContent).toContain('Takk');
    fireEvent.click(within(card).getByRole('button', { name: 'Dismiss the poll' }));
    expect(screen.queryByRole('region', { name: /Poll:/ })).toBeNull();
    // the same key chat.js reads, so it stays dismissed on either page
    expect(Object.keys(localStorage).some((k) => k.startsWith('chat_poll_dismissed:'))).toBe(true);
  });

  it('a timed poll counts down', async () => {
    renderAs('amy', [start('mira', iso(Date.now() - 10_000), { dur: 300 })]);
    const card = await screen.findByRole('region', { name: /Poll:/ });
    expect(within(card).getByTitle('Time remaining').textContent).toMatch(/⏱ 4:[45]\d/);
  });

  it('voters show only when the poll says so', async () => {
    renderAs('amy', [start('mira', 'a', { sv: 1 }), ev('bob', { k: 'poll.vote', o: '3' }, 'b')]);
    const card = await screen.findByRole('region', { name: /Poll:/ });
    expect(within(card).getByTitle('bob')).toBeTruthy();
  });
});
