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
let refuse = 0;
let statusFails = 0;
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
  refuse = 0;
  statusFails = 0;
  roomLog = { protocol: [] };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: { method?: string; body?: string }) => {
      if (init?.method === 'POST') {
        posts.push({ url, body: JSON.parse(init.body ?? '{}') as Record<string, unknown> });
        if (refuse > 0) {
          refuse--;
          return new Response(JSON.stringify({ error: 'busy' }), { status: 503 });
        }
        return new Response(JSON.stringify({ ok: true, queued: 1 }), { status: 200 });
      }
      if (url.startsWith('/api/chat/room?')) return new Response(JSON.stringify(roomLog));
      if (url === '/api/chat/status' && statusFails > 0) {
        statusFails--;
        throw new TypeError('offline');
      }
      if (url === '/api/chat/status')
        return new Response(JSON.stringify({ username: 'me', room: 'SoulSync', can_send: true }));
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

  it('stands down while the page shows the room, and ignores another room and ourselves', () => {
    cj.setPageUp(true);
    cj.setRoom('SoulSync', true, true);
    push([ev('amy', { k: 'want.share', to: 'me', t: 'A' })]);
    cj.setPageUp(false);
    push([ev('amy', { k: 'want.share', to: 'me', t: 'B' })], 'Elsewhere');
    push([ev('me', { k: 'want.share', to: 'me', t: 'C' })]);
    push([ev('amy', { k: 'want.share', to: 'bob', t: 'D' })]);
    expect(toast).not.toHaveBeenCalled();
    expect(cj.takePendingShare()).toBeNull();
  });

  it('while the page boots (no view yet) it is still ours', () => {
    cj.setPageUp(true);
    push([ev('amy', { k: 'want.share', to: 'me', t: 'Heim', tr: ['h.flac|1'] })]);
    expect(cj.takePendingShare()).toMatchObject({ from: 'amy', p: { t: 'Heim' } });
  });

  it('an offer left half an hour goes stale', () => {
    sessionStorage.setItem(
      'chat_pending_share',
      JSON.stringify({
        room: 'SoulSync',
        from: 'amy',
        p: { t: 'old' },
        at: Date.now() - 31 * 60_000,
      }),
    );
    expect(cj.takePendingShare()).toBeNull();
  });

  it('with the page on a DM it is ours: the page has no bus there', () => {
    cj.setPageUp(true);
    cj.setRoom('SoulSync', true, false);
    push([ev('amy', { k: 'want.share', to: 'me', t: 'Valtari', tr: ['v.flac|1'] })]);
    push([ev('amy', { k: 'gm.new', g: 'dm000001', v: 'chess', o: 'me', c: 'w' })]);
    expect(toast).toHaveBeenCalledWith(
      expect.stringContaining('@amy offered you "Valtari"'),
      'info',
      null,
      expect.anything(),
    );
    expect(toast).toHaveBeenCalledWith(
      "⚔ amy challenged you to chess: it's waiting in the Arcade",
      'info',
      null,
      expect.anything(),
    );
    expect(cj.takePendingShare()).toMatchObject({ room: 'SoulSync', from: 'amy' });
  });

  it("a push that lands before we know who we are waits for it, it isn't lost", async () => {
    const shared = cj;
    const w = window as unknown as { ChatPage: ChatJs; __ssNowPlaying: unknown };
    const np = w.__ssNowPlaying;
    // a fresh chat.js: the page never opened, nobody has told it who we are
    // eslint-disable-next-line @typescript-eslint/no-implied-eval
    new Function(JS)();
    const fresh = (window as unknown as { ChatPage: ChatJs }).ChatPage;
    try {
      fresh.onRoomProtocol({
        room: 'SoulSync',
        events: [ev('amy', { k: 'want.accept', to: 'me', t: 'Kveikur' })],
      });
      await vi.waitFor(() =>
        expect(toast).toHaveBeenCalledWith('🎉 @amy accepted your share of "Kveikur"!', 'success'),
      );
    } finally {
      w.ChatPage = shared;
      w.__ssNowPlaying = np;
    }
  });

  it('a held push replayed after the page mounted is still ours: the page has no view yet', async () => {
    const shared = cj;
    const w = window as unknown as { ChatPage: ChatJs; __ssNowPlaying: unknown };
    const np = w.__ssNowPlaying;
    // eslint-disable-next-line @typescript-eslint/no-implied-eval
    new Function(JS)();
    const fresh = w.ChatPage;
    try {
      // the page showed the room earlier this session, then went away
      fresh.setRoom('SoulSync', true, true);
      fresh.setPageUp(false);
      fresh.onRoomProtocol({
        room: 'SoulSync',
        events: [ev('amy', { k: 'want.accept', to: 'me', t: 'Route One' })],
      });
      fresh.setPageUp(true); // back on the page before chat.js knows who we are
      await vi.waitFor(() =>
        expect(toast).toHaveBeenCalledWith(
          '🎉 @amy accepted your share of "Route One"!',
          'success',
        ),
      );
    } finally {
      w.ChatPage = shared;
      w.__ssNowPlaying = np;
    }
  });

  it('when asking who we are fails, the next push asks again', async () => {
    const shared = cj;
    const w = window as unknown as { ChatPage: ChatJs; __ssNowPlaying: unknown };
    const np = w.__ssNowPlaying;
    // eslint-disable-next-line @typescript-eslint/no-implied-eval
    new Function(JS)();
    const fresh = w.ChatPage;
    try {
      statusFails = 1;
      const accept = (t: string) =>
        fresh.onRoomProtocol({
          room: 'SoulSync',
          events: [ev('amy', { k: 'want.accept', to: 'me', t })],
        });
      accept('Lost');
      await flush();
      await flush();
      accept('Found');
      await vi.waitFor(() =>
        expect(toast).toHaveBeenCalledWith('🎉 @amy accepted your share of "Found"!', 'success'),
      );
    } finally {
      w.ChatPage = shared;
      w.__ssNowPlaying = np;
    }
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

  it('answers the shot with the page on a DM too, and tries again when the send is refused', async () => {
    const board = '.'.repeat(100);
    localStorage.setItem('chat_bs_g4', JSON.stringify({ board, salt: 's' }));
    const fen = JSON.stringify({ pending: 'w', shots: { b: [9] }, reveal: {} });
    fold({
      g4: {
        id: 'g4',
        variant: 'battleship',
        status: 'live',
        ply: 3,
        fen,
        white: 'me',
        black: 'amy',
      },
    });
    cj.setPageUp(true);
    cj.setRoom('SoulSync', true, false);
    refuse = 1;
    const answers = () =>
      posts.filter(
        (p) =>
          (p.body.p as { m?: string })?.m === 'r:miss' && (p.body.p as { g?: string }).g === 'g4',
      );
    push([ev('amy', { k: 'gm.move', g: 'g4', n: 2, m: '9' })]);
    await vi.waitFor(() => expect(answers()).toHaveLength(1));
    await flush();
    await flush();
    // the refused answer isn't counted as sent: the next push sends it again
    push([ev('amy', { k: 'gm.seen', g: 'g4', n: 3 })]);
    await vi.waitFor(() => expect(answers()).toHaveLength(2));
    // ...and once it went through, it's done
    push([ev('amy', { k: 'gm.seen', g: 'g4', n: 4 })]);
    await flush();
    await flush();
    await flush();
    expect(answers()).toHaveLength(2);
  });
});

describe("openChat (a toast's Open, message-this-user)", () => {
  afterEach(() => {
    delete (window as { SoulSyncWebRouter?: unknown }).SoulSyncWebRouter;
    delete (window as { __ssChatOpen?: unknown }).__ssChatOpen;
    document.body.removeAttribute('data-side');
  });

  it('the music side goes by the url alone: one open, not two', () => {
    const go = vi.fn();
    (window as { SoulSyncWebRouter?: unknown }).SoulSyncWebRouter = { navigateToHref: go };
    const heard = vi.fn();
    window.addEventListener('ss:chat-open', heard);
    (cj as unknown as { openChat: (t: unknown) => void }).openChat({ pm: 'zed q' });
    window.removeEventListener('ss:chat-open', heard);
    expect(go).toHaveBeenCalledWith('/chat?pm=zed%20q');
    expect(heard).not.toHaveBeenCalled();
    expect((window as { __ssChatOpen?: unknown }).__ssChatOpen).toBeUndefined();
  });

  it('the video side hands the target over through its nav', () => {
    document.body.setAttribute('data-side', 'video');
    const heard = vi.fn();
    window.addEventListener('ss:chat-open', heard);
    (cj as unknown as { openChat: (t: unknown) => void }).openChat({ room: 'Other' });
    window.removeEventListener('ss:chat-open', heard);
    expect((window as { __ssChatOpen?: unknown }).__ssChatOpen).toEqual({ room: 'Other' });
    expect(heard).toHaveBeenCalledTimes(1);
  });
});

describe('presence after the page', () => {
  it('leaving the page from a DM goes back to following the last room', async () => {
    localStorage.setItem('chat_np', '1');
    cj.setPageUp(true);
    cj.setRoom('SoulSync', true, false); // a DM: presence stops
    cj.setPageUp(false);
    (window as unknown as { __ssNowPlaying: (t: unknown) => void }).__ssNowPlaying({
      title: `Svefn-g-englar ${seq++}`,
      artist: 'Sigur Rós',
    });
    await vi.waitFor(() =>
      expect(posts.map((p) => (p.body.p as { k?: string })?.k)).toContain('np.set'),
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
    cj.setRoom('SoulSync', true, true);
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
