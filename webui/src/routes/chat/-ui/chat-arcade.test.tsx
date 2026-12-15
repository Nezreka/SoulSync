import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import type { ChatApi } from '../-chat.api';
import type { ChatProtocolEvent } from '../-chat.types';

import gamesSrc from '../../../../static/chat-games.js?raw';
import hashSrc from '../../../../static/chat-hash.js?raw';
import protocolSrc from '../../../../static/chat-protocol.js?raw';
import enginesrc from '../../../../static/chess-engine.js?raw';
import { ChatView } from './chat-page';

// eslint-disable-next-line @typescript-eslint/no-explicit-any -- fakes take any shape
type FakeFn = ReturnType<typeof vi.fn<(...args: any[]) => Promise<any>>>;

// the real folds every client runs
beforeAll(() => {
  new Function(protocolSrc)();
  new Function(enginesrc)();
  new Function(gamesSrc)();
  new Function(hashSrc)();
});
afterAll(() => {
  for (const k of ['ChatProtocol', 'ChessEngine', 'ChatGames', 'ChatHash'])
    delete (globalThis as Record<string, unknown>)[k];
});

let clock = Date.now() - 60_000;
const ev = (u: string, p: Record<string, unknown>): ChatProtocolEvent => ({
  username: u,
  timestamp: new Date((clock += 1000)).toISOString(),
  p: p as ChatProtocolEvent['p'],
});

function renderAs(self: string, bus: ChatProtocolEvent[]) {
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
    arcadeBank: vi.fn(async () => ({ balance: 1234 })),
    arcadeBankDelta: vi.fn(async (d: number) => ({ balance: 1234 + d })),
    watchLibrary: vi.fn(async () => ({ results: [] })),
    watchOwned: vi.fn(async () => ({ owned: {}, art: {} })),
    watchPlayable: vi.fn(async () => ({ verdict: 'yes' })),
    watchGrab: vi.fn(async () => ({ success: true })),
    metaSearch: vi.fn(async () => ({})),
  };
  render(<ChatView options={{ api: api as unknown as ChatApi, pollMs: 0 }} />);
  return api;
}

async function openArcade() {
  fireEvent.click(await screen.findByRole('button', { name: /arcade/ }));
  return screen.findByText('The Arcade');
}

describe('the Arcade', () => {
  beforeEach(() => localStorage.clear());

  it('opens beside the channels: purse, tiles, and no composer', async () => {
    renderAs('zed', []);
    await openArcade();
    expect(await screen.findByText('1,234')).toBeTruthy();
    expect(screen.queryByRole('textbox', { name: /Message #/ })).toBeNull();
    expect(
      screen.getByText(
        'Nothing on the tables yet. Start something and it shows up for everyone in the room.',
      ),
    ).toBeTruthy();
    // a channel leaves it
    fireEvent.click(screen.getByRole('button', { name: /^#\s*general/ }));
    expect(await screen.findByRole('textbox', { name: /Message #/ })).toBeTruthy();
  });

  it('every tile opens its own variant; the stake rides a two-player table', async () => {
    const api = renderAs('zed', []);
    await openArcade();
    fireEvent.click(screen.getByRole('button', { name: '🪙25' }));
    fireEvent.click(screen.getByRole('button', { name: /Othello/ }));
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith(
        'SoulSync',
        expect.objectContaining({ k: 'gm.new', v: 'othello', c: 'w', w: 25 }),
      ),
    );
    fireEvent.click(screen.getByRole('button', { name: /You vs the room/ }));
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith(
        'SoulSync',
        expect.objectContaining({ k: 'gm.new', v: 'chess', r: 1 }),
      ),
    );
    // never a stake against the room
    const roomGame = api.protocol.mock.calls.map((c) => c[1]).find((p) => p.r === 1);
    expect(roomGame).not.toHaveProperty('w');
  });

  it('plays a chess move as the seat to move, and the move goes out with its position', async () => {
    const api = renderAs('zed', [
      ev('zed', { k: 'gm.new', g: 'game0001', v: 'chess', c: 'w' }),
      ev('amy', { k: 'gm.join', g: 'game0001' }),
    ]);
    await openArcade();
    expect(screen.getByText('Your games')).toBeTruthy();
    expect(screen.getByText('your move')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /Open Chess: zed vs amy/ }));
    expect(await screen.findByText('Your move.')).toBeTruthy();
    fireEvent.click(screen.getByRole('gridcell', { name: 'e2 P' }));
    // the legal squares light up
    expect(screen.getByRole('gridcell', { name: 'e4' }).className).toMatch(/chat-arc-sq--dest/);
    fireEvent.click(screen.getByRole('gridcell', { name: 'e4' }));
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith(
        'SoulSync',
        expect.objectContaining({
          k: 'gm.move',
          g: 'game0001',
          v: 'chess',
          n: 0,
          m: 'e2e4',
          f: expect.stringContaining('4P3'),
        }),
      ),
    );
  });

  it("someone else's game: the watcher can't move a piece", async () => {
    const api = renderAs('zed', [
      ev('amy', { k: 'gm.new', g: 'game0002', v: 'chess', c: 'w' }),
      ev('bob', { k: 'gm.join', g: 'game0002' }),
    ]);
    await openArcade();
    fireEvent.click(screen.getByRole('button', { name: /Open Chess: amy vs bob/ }));
    expect(await screen.findByText('Waiting on amy.')).toBeTruthy();
    fireEvent.click(screen.getByRole('gridcell', { name: 'e2 P' }));
    fireEvent.click(screen.getByRole('gridcell', { name: 'e4' }));
    expect(api.protocol).not.toHaveBeenCalledWith(
      'SoulSync',
      expect.objectContaining({ k: 'gm.move' }),
    );
  });

  it('an open table: anyone else may join, its maker may withdraw', async () => {
    const api = renderAs('zed', [ev('amy', { k: 'gm.new', g: 'game0003', v: 'connect4', c: 'w' })]);
    await openArcade();
    expect(screen.getByText('Looking for an opponent')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Join' }));
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith('SoulSync', { k: 'gm.join', g: 'game0003' }),
    );
    expect(screen.queryByRole('button', { name: 'Withdraw' })).toBeNull();
  });

  it('a won stake is booked to our bank once, and only once', async () => {
    const bus = [
      ev('zed', { k: 'gm.new', g: 'game0004', v: 'chess', c: 'w', w: 25 }),
      ev('amy', { k: 'gm.join', g: 'game0004' }),
      ev('amy', { k: 'gm.res', g: 'game0004' }),
    ];
    const api = renderAs('zed', bus);
    await waitFor(() => expect(api.arcadeBankDelta).toHaveBeenCalledWith(25));
    expect(JSON.parse(localStorage.getItem('chatWagerSettled') ?? '{}')).toHaveProperty('game0004');
    await openArcade();
    expect(api.arcadeBankDelta).toHaveBeenCalledTimes(1);
  });

  it('a moderator gets the 🛑 on every card; nobody else does', async () => {
    renderAs('zed', [ev('amy', { k: 'gm.new', g: 'game0005', v: 'chess', c: 'w' })]);
    await openArcade();
    expect(screen.queryByRole('button', { name: 'End this game for everyone' })).toBeNull();
  });
});

describe('the grid games', () => {
  beforeEach(() => localStorage.clear());
  const seated = (v: string, gid: string) => [
    ev('zed', { k: 'gm.new', g: gid, v, c: 'w' }),
    ev('amy', { k: 'gm.join', g: gid }),
  ];

  it('Connect 4: a column is the target, and the drop goes out with its position', async () => {
    const api = renderAs('zed', seated('connect4', 'c4game01'));
    await openArcade();
    fireEvent.click(screen.getByRole('button', { name: /Open Connect 4: zed vs amy/ }));
    expect(await screen.findByText('Your move: pick a column.')).toBeTruthy();
    fireEvent.click(screen.getAllByRole('button', { name: 'Drop in column 4' })[0]!);
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith(
        'SoulSync',
        expect.objectContaining({ k: 'gm.move', g: 'c4game01', v: 'connect4', n: 0, m: '3' }),
      ),
    );
  });

  it('Othello: only the legal squares glow and play', async () => {
    const api = renderAs('zed', seated('othello', 'othgame1'));
    await openArcade();
    fireEvent.click(screen.getByRole('button', { name: /Open Othello: zed vs amy/ }));
    expect(await screen.findByText('Your move: pick a glowing square.')).toBeTruthy();
    const live = screen.getAllByRole('button', { name: /^Play square/ });
    // the opening position has exactly four legal moves
    expect(live).toHaveLength(4);
    fireEvent.click(live[0]!);
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith(
        'SoulSync',
        expect.objectContaining({ k: 'gm.move', v: 'othello', n: 0 }),
      ),
    );
    expect(screen.getByText(/⚫ 2 · 2 ⚪/)).toBeTruthy();
  });

  it('Gomoku: any empty point takes a stone; a keyboard press does too', async () => {
    const api = renderAs('zed', seated('gomoku', 'gmkgame1'));
    await openArcade();
    fireEvent.click(screen.getByRole('button', { name: /Open Gomoku: zed vs amy/ }));
    await screen.findByText('Your move: place a stone.');
    fireEvent.keyDown(screen.getByRole('button', { name: 'Place a stone, row 8 column 8' }), {
      key: 'Enter',
    });
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith(
        'SoulSync',
        expect.objectContaining({ k: 'gm.move', v: 'gomoku', m: '112' }),
      ),
    );
  });

  it("a watcher's grid has nothing to play", async () => {
    renderAs('zed', [
      ev('amy', { k: 'gm.new', g: 'c4game02', v: 'connect4', c: 'w' }),
      ev('bob', { k: 'gm.join', g: 'c4game02' }),
    ]);
    await openArcade();
    fireEvent.click(screen.getByRole('button', { name: /Open Connect 4: amy vs bob/ }));
    await screen.findByText('Waiting on amy.');
    expect(screen.queryByRole('button', { name: /Drop in column/ })).toBeNull();
  });
});

describe('battleship', () => {
  beforeEach(() => localStorage.clear());

  it('lays out a fleet, then commits only its fingerprint; the layout stays here', async () => {
    const api = renderAs('zed', [
      ev('zed', { k: 'gm.new', g: 'bsgame01', v: 'battleship', c: 'w' }),
      ev('amy', { k: 'gm.join', g: 'bsgame01' }),
    ]);
    await openArcade();
    fireEvent.click(screen.getByRole('button', { name: /Open Battleship: zed vs amy/ }));
    expect(await screen.findByText('Lay out your fleet')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'a1' }));
    expect(screen.getByText(/Place your Battleship/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '🎲 Random' }));
    fireEvent.click(screen.getByRole('button', { name: 'Commit fleet' }));
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith(
        'SoulSync',
        expect.objectContaining({
          k: 'gm.move',
          g: 'bsgame01',
          v: 'battleship',
          m: expect.stringMatching(/^c:[0-9a-f]{32}$/),
        }),
      ),
    );
    const secret = JSON.parse(localStorage.getItem('chat_bs_bsgame01') ?? 'null') as {
      salt: string;
      board: string;
    };
    expect(secret.board.replaceAll('.', '')).toHaveLength(17);
    // the layout itself never went out
    const sent = JSON.stringify(api.protocol.mock.calls);
    expect(sent).not.toContain(secret.board);
  });

  it('answers a shot at our fleet by itself, from the board only we hold', async () => {
    const board = `11111${'.'.repeat(95)}`;
    localStorage.setItem('chat_bs_bsgame02', JSON.stringify({ salt: 'abcd', board }));
    const H = (globalThis as unknown as { ChatHash: { commit: (s: string, b: string) => string } })
      .ChatHash;
    const api = renderAs('zed', [
      ev('amy', { k: 'gm.new', g: 'bsgame02', v: 'battleship', c: 'w' }),
      ev('zed', { k: 'gm.join', g: 'bsgame02' }),
      ev('amy', {
        k: 'gm.move',
        g: 'bsgame02',
        v: 'battleship',
        n: 0,
        m: `c:${H.commit('x', `2222${'.'.repeat(96)}`)}`,
      }),
      ev('zed', {
        k: 'gm.move',
        g: 'bsgame02',
        v: 'battleship',
        n: 1,
        m: `c:${H.commit('abcd', board)}`,
      }),
      ev('amy', { k: 'gm.move', g: 'bsgame02', v: 'battleship', n: 2, m: 's:c1' }),
    ]);
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith(
        'SoulSync',
        expect.objectContaining({ k: 'gm.move', g: 'bsgame02', m: 'r:hit' }),
      ),
    );
  });
});

describe('slots', () => {
  beforeEach(() => localStorage.clear());

  it('debits the stake, tumbles, then credits a win to the bank', async () => {
    const api = renderAs('zed', []);
    await openArcade();
    fireEvent.click(screen.getByRole('button', { name: /Slots/ }));
    expect(await screen.findByText('pull to play')).toBeTruthy();
    // the reels land on three diamonds
    const rand = vi.spyOn(Math, 'random').mockReturnValue(0.9999);
    fireEvent.click(screen.getByRole('button', { name: 'Pull' }));
    await waitFor(() => expect(api.arcadeBankDelta).toHaveBeenCalledWith(-25));
    expect(await screen.findByText('+5,000', undefined, { timeout: 3000 })).toBeTruthy();
    await waitFor(() => expect(api.arcadeBankDelta).toHaveBeenCalledWith(5000));
    rand.mockRestore();
    // back to the lobby from the head
    fireEvent.click(screen.getByRole('button', { name: 'Back to the Arcade' }));
    expect(await screen.findByText('The Arcade')).toBeTruthy();
  });

  it("won't pull past what's in the bank", async () => {
    const api = renderAs('zed', []);
    api.arcadeBank.mockResolvedValue({ balance: 10 });
    await openArcade();
    fireEvent.click(screen.getByRole('button', { name: /Slots/ }));
    await screen.findByText('10');
    fireEvent.click(screen.getByRole('button', { name: 'Pull' }));
    expect(api.arcadeBankDelta).not.toHaveBeenCalled();
  });
});

describe('trivia and challenges', () => {
  beforeEach(() => localStorage.clear());
  const H = () =>
    (globalThis as unknown as { ChatHash: { sha256: (s: string) => string } }).ChatHash;
  const norm = (s: string) =>
    (
      globalThis as unknown as { ChatProtocol: { normalizeTriviaAnswer: (s: string) => string } }
    ).ChatProtocol.normalizeTriviaAnswer(s);

  it('asks from the arcade: only the fingerprint of the answer goes out', async () => {
    const api = renderAs('zed', []);
    await openArcade();
    fireEvent.click(screen.getByRole('button', { name: /Trivia/ }));
    const ask = screen.getByRole('dialog', { name: 'Ask the room' });
    fireEvent.change(within(ask).getByPlaceholderText(/Aphex Twin/), {
      target: { value: 'Aphex Twin, 1992?' },
    });
    fireEvent.change(within(ask).getByPlaceholderText('Selected Ambient Works 85-92'), {
      target: { value: 'Selected Ambient Works 85-92' },
    });
    fireEvent.change(within(ask).getByPlaceholderText('0'), { target: { value: '900' } });
    fireEvent.click(within(ask).getByRole('button', { name: 'Ask the room' }));
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith(
        'SoulSync',
        expect.objectContaining({
          k: 'trv.ask',
          q: 'Aphex Twin, 1992?',
          h: H().sha256(norm('Selected Ambient Works 85-92')),
          pot: 500,
        }),
      ),
    );
    expect(JSON.stringify(api.protocol.mock.calls)).not.toContain('Selected Ambient');
    // back in the room for the card
    expect(screen.queryByText('The Arcade')).toBeNull();
  });

  it('the card takes a guess; a won pot is booked once', async () => {
    const h = H().sha256(norm('Homogenic'));
    const api = renderAs('zed', [
      ev('amy', { k: 'trv.ask', id: 'trivq0001', q: 'Björk, 1997?', h, pot: 50 }),
      ev('zed', { k: 'trv.guess', id: 'trivq0001', a: 'homogenic!' }),
    ]);
    await waitFor(() =>
      expect(document.querySelector('.chat-triv-winline')?.textContent).toMatch(
        /zed takes the 🪙50 pot/,
      ),
    );
    await waitFor(() => expect(api.arcadeBankDelta).toHaveBeenCalledWith(50));
    expect(api.arcadeBankDelta).toHaveBeenCalledTimes(1);
  });

  it('an open question takes our answer', async () => {
    const api = renderAs('zed', [
      ev('amy', {
        k: 'trv.ask',
        id: 'trivq0002',
        q: 'Björk, 1997?',
        h: H().sha256(norm('Homogenic')),
        pot: 0,
      }),
    ]);
    fireEvent.change(await screen.findByRole('textbox', { name: 'Your answer' }), {
      target: { value: 'Post' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Answer' }));
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith('SoulSync', {
        k: 'trv.guess',
        id: 'trivq0002',
        a: 'Post',
      }),
    );
  });

  it("a challenge from someone's card is a private table with them in the other seat", async () => {
    const api = renderAs('zed', []);
    await screen.findByText('hi');
    fireEvent.click(
      within(document.querySelector('.chat-users') as HTMLElement).getByRole('button', {
        name: 'amy',
      }),
    );
    fireEvent.click(await screen.findByRole('button', { name: '⚔ Challenge' }));
    fireEvent.click(screen.getByRole('button', { name: '⚪ Gomoku' }));
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith(
        'SoulSync',
        expect.objectContaining({ k: 'gm.new', v: 'gomoku', o: 'amy', c: 'w' }),
      ),
    );
  });
});
