import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

/**
 * the room's bus off the chat page. chat.js's page used to sit hidden behind
 * every other page and keep answering its room: a share offered to you, a
 * challenge, an opponent's sync, a battleship shot at your fleet. the React
 * page unmounts, so chat.js does it again, app-wide (core.js hands it every
 * chat:room_protocol push), and stands down while the page is up. the real
 * chat.js runs here; the game fold is a stand-in so each case is exact.
 */

const JS = readFileSync(resolve(process.cwd(), 'static/chat.js'), 'utf8');

type Ev = { username: string; timestamp: string; p: Record<string, unknown> };
type ChatJs = {
  setSelfName: (n: string) => void;
  setRoom: (room: string | null, canSend: boolean, viewing: boolean) => void;
  setPageUp: (up: boolean) => void;
  onRoomProtocol: (d: { room: string; events: Ev[] }) => void;
  onRoomMessages: (d: { room: string; messages: { username: string; message: string }[] }) => void;
  takePendingShare: () => { room: string; from: string; p: Record<string, unknown> } | null;
};

let toast: ReturnType<typeof vi.fn>;
let posts: { url: string; body: Record<string, unknown> }[];
let roomLog: unknown;
let cj: ChatJs;

beforeAll(() => {
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  new Function(JS)();
  cj = (window as unknown as { ChatPage: ChatJs }).ChatPage;
});

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  toast = vi.fn();
  (window as unknown as { showToast: unknown }).showToast = toast;
  posts = [];
  roomLog = { protocol: [] };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: { method?: string; body?: string }) => {
      if (init?.method === 'POST') {
        posts.push({ url, body: JSON.parse(init.body ?? '{}') as Record<string, unknown> });
        return new Response(JSON.stringify({ ok: true, queued: 1 }), { status: 200 });
      }
      if (url.startsWith('/api/chat/room?')) return new Response(JSON.stringify(roomLog));
      return new Response('{}');
    }),
  );
  cj.setSelfName('me');
  cj.setRoom('SoulSync', true, true);
  cj.setPageUp(false);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  delete (window as unknown as { ChatGames?: unknown }).ChatGames;
});

let seq = 0;
const ev = (username: string, p: Record<string, unknown>): Ev => ({
  username,
  timestamp: `2026-12-15T10:00:${String(seq++ % 60).padStart(2, '0')}.${seq}`,
  p,
});
const push = (events: Ev[], room = 'SoulSync') => cj.onRoomProtocol({ room, events });
const flush = () => new Promise((r) => setTimeout(r, 0));

describe('a share offered to us, off the page', () => {
  it('pings, says so with a link to the room, and waits for the page to show it', () => {
    push([ev('amy', { k: 'want.share', to: 'ME', t: 'Agaetis byrjun', tr: ['a.flac|10'] })]);
    expect(toast).toHaveBeenCalledWith(
      expect.stringContaining('@amy offered you "Agaetis byrjun"'),
      'info',
      null,
      expect.objectContaining({ action: expect.objectContaining({ label: 'Open' }) }),
    );
    const pending = cj.takePendingShare();
    expect(pending).toMatchObject({ room: 'SoulSync', from: 'amy', p: { t: 'Agaetis byrjun' } });
    expect(cj.takePendingShare()).toBeNull(); // taken once
  });

  it('is accepted at once when the auto-accept setting says so', async () => {
    localStorage.setItem('chat_autoshare', '1');
    push([ev('amy', { k: 'want.share', to: 'me', t: 'Takk', a: 'Sigur Rós', tr: ['t.flac|10'] })]);
    await vi.waitFor(() =>
      expect(posts.map((p) => p.url)).toContain('/api/chat/user/amy/download'),
    );
    expect(posts.find((p) => p.url.endsWith('/download'))!.body).toEqual({
      files: [{ filename: 't.flac', size: 10 }],
    });
    await vi.waitFor(() =>
      expect(posts.find((p) => p.url === '/api/chat/room/protocol')?.body).toEqual({
        room: 'SoulSync',
        p: { k: 'want.accept', to: 'amy', t: 'Takk', a: 'Sigur Rós' },
      }),
    );
    expect(cj.takePendingShare()).toBeNull();
  });

  it('"@x accepted your share" says so', () => {
    push([ev('amy', { k: 'want.accept', to: 'me', t: 'Takk' })]);
    expect(toast).toHaveBeenCalledWith('🎉 @amy accepted your share of "Takk"!', 'success');
  });

  it('a challenge says so with a link into the room', () => {
    push([ev('amy', { k: 'gm.new', g: 'abcd1234', v: 'othello', o: 'me', c: 'w' })]);
    expect(toast).toHaveBeenCalledWith(
      "⚔ amy challenged you to Othello: it's waiting in the Arcade",
      'info',
      null,
      expect.objectContaining({ action: expect.objectContaining({ label: 'Open' }) }),
    );
  });

  it('stands down while the page is up, and ignores another room and ourselves', () => {
    cj.setPageUp(true);
    push([ev('amy', { k: 'want.share', to: 'me', t: 'A' })]);
    cj.setPageUp(false);
    push([ev('amy', { k: 'want.share', to: 'me', t: 'B' })], 'Elsewhere');
    push([ev('me', { k: 'want.share', to: 'me', t: 'C' })]);
    push([ev('amy', { k: 'want.share', to: 'bob', t: 'D' })]);
    expect(toast).not.toHaveBeenCalled();
    expect(cj.takePendingShare()).toBeNull();
  });
});

describe("an opponent's game, off the page", () => {
  const fold = (games: Record<string, unknown>) => {
    (window as unknown as { ChatGames: unknown }).ChatGames = {
      STATE_QUORUM: 2,
      reduceGames: () => ({ games, order: Object.keys(games) }),
      previewMove: (_g: unknown, uci: string) => ({ fen: `after ${uci}` }),
    };
  };

  it("answers a sync we're ahead of, at our own moment, with the position we hold", async () => {
    vi.useFakeTimers({ toFake: ['setTimeout'] });
    fold({
      g1: { id: 'g1', status: 'live', ply: 5, fen: 'F5', answers: {}, white: 'me', black: 'amy' },
    });
    push([ev('amy', { k: 'gm.sync', g: 'g1', n: 3 })]);
    await vi.advanceTimersByTimeAsync(7000);
    expect(posts.map((p) => p.body)).toContainEqual({
      room: 'SoulSync',
      p: { k: 'gm.state', g: 'g1', n: 5, f: 'F5' },
    });
  });

  it("stays quiet when the room already agrees, or they aren't behind", async () => {
    vi.useFakeTimers({ toFake: ['setTimeout'] });
    fold({
      g1: {
        id: 'g1',
        status: 'live',
        ply: 5,
        fen: 'F5',
        answers: { F5: { by: { bob: 1, cat: 1 } } },
      },
      g2: { id: 'g2', status: 'live', ply: 2, fen: 'F2', answers: {} },
    });
    push([ev('amy', { k: 'gm.sync', g: 'g1', n: 3 }), ev('amy', { k: 'gm.sync', g: 'g2', n: 2 })]);
    await vi.advanceTimersByTimeAsync(7000);
    expect(posts.filter((p) => (p.body.p as { k?: string })?.k === 'gm.state')).toEqual([]);
  });

  it('answers a battleship shot at our fleet, truthfully, from the board only we hold', async () => {
    const board = '11111' + '.'.repeat(95);
    localStorage.setItem('chat_bs_g3', JSON.stringify({ board, salt: 's' }));
    const fen = JSON.stringify({ pending: 'w', shots: { b: [2] }, reveal: {} });
    fold({
      g3: {
        id: 'g3',
        variant: 'battleship',
        status: 'live',
        ply: 7,
        fen,
        white: 'me',
        black: 'amy',
      },
    });
    push([ev('amy', { k: 'gm.move', g: 'g3', n: 6, m: '2' })]);
    await flush();
    await vi.waitFor(() =>
      expect(posts.map((p) => p.body)).toContainEqual({
        room: 'SoulSync',
        p: { k: 'gm.move', g: 'g3', v: 'battleship', n: 7, m: 'r:hit', f: 'after r:hit' },
      }),
    );
  });
});

describe('mention toasts and the room badge', () => {
  beforeEach(() => {
    document.body.innerHTML = '<div id="chat-page"></div>';
    Object.defineProperty(HTMLElement.prototype, 'offsetParent', {
      configurable: true,
      get: () => document.body,
    });
  });
  afterEach(() => {
    delete (HTMLElement.prototype as { offsetParent?: unknown }).offsetParent;
    document.body.innerHTML = '';
  });

  const mention = (room: string) =>
    cj.onRoomMessages({ room, messages: [{ username: 'amy', message: 'hey @me' }] });

  it('stay quiet only while that room itself is on screen', () => {
    cj.setPageUp(true);
    mention('SoulSync');
    expect(toast).not.toHaveBeenCalled();
  });

  it('in a DM, or for another room, the mention still says so', () => {
    cj.setPageUp(true);
    cj.setRoom('SoulSync', true, false); // a DM is the view
    mention('SoulSync');
    expect(toast).toHaveBeenCalledTimes(1);
    cj.setRoom('SoulSync', true, true);
    mention('Elsewhere');
    expect(toast).toHaveBeenCalledTimes(2);
    expect(toast.mock.calls[1]![3]).toMatchObject({ action: { label: 'Open' } });
  });
});
