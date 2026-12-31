/**
 * a listening party by link: a name at the door, then the room. the guest
 * hears what the others hear, asks for songs if the host lets them, and has
 * none of the buttons that need an account.
 */

import { QueryClientProvider } from '@tanstack/react-query';
import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { PartyAdds } from '@/routes/player/-player.api';

import * as visit from '@/platform/share-visit';
import { getEngine } from '@/routes/player/-ui/playback/use-player';
import { createTestQueryClient } from '@/test/query-client';

import { SharePage } from './share-page';

const DOOR = {
  success: true,
  kind: 'party',
  title: 'Friday',
  subtitle: 'Listening party',
  overview: '',
  count: 0,
  art: null,
  wide: null,
  by: 'Ada',
};
const now = () => Date.now() / 1000;
const song = (id: number, title: string, yours = false) => ({
  id,
  track_id: id * 10,
  title,
  artist: 'Share Band',
  album: 'Share Album',
  album_id: 3,
  artwork: '/api/library/v2/artwork/album/3?size=thumb&share_pic=pics',
  duration_ms: 200_000,
  added_by: 0,
  yours,
  may_play: true,
  profile: { name: yours ? 'Ann (guest)' : 'Ada' },
});
const person = (n: number, name: string, you: boolean) => ({
  profile_id: n,
  profile: { name },
  is_host: n === 0,
  you,
  ready: true,
  status: 'joined',
  joined_at: now(),
  seen_at: now(),
});

let songs: (ReturnType<typeof song> & { asked?: number })[];
let suggestions: ReturnType<typeof song>[];
let canAdd: 'yes' | 'suggest' | 'no';
const room = (more: object = {}) => ({
  id: 'room1',
  title: 'Friday',
  status: 'playing',
  position: 5,
  position_at: now(),
  server_now: now(),
  item_type: 'track',
  item_id: '',
  // everyone steers here, and a guest still doesn't
  control_mode: 'everyone',
  can_control: false,
  is_host: false,
  is_member: true,
  host_profile_id: 0,
  host_profile: { name: 'Ada' },
  members: [person(0, 'Ada', false), person(1, 'Ann (guest)', true)],
  messages: [
    {
      id: 1,
      profile_id: 0,
      kind: 'chat',
      body: 'hi there',
      created_at: now(),
      you: false,
      profile: { name: 'Ada' },
    },
  ],
  music: {
    song_id: songs[0].id,
    adds: (canAdd === 'no' ? 'host' : 'suggest') as PartyAdds,
    can_add: canAdd,
    finished: false,
    rev: songs.length,
    songs,
    suggestions,
  },
  ...more,
});

let asked: { how: string; path: string; key: string | null; body: unknown }[];
let answers: Record<string, (body: never) => [number, unknown]>;

beforeEach(() => {
  asked = [];
  songs = [song(1, 'First'), song(2, 'Second')];
  suggestions = [];
  canAdd = 'suggest';
  sessionStorage.clear();
  localStorage.clear();
  const inside = () => ({
    ...DOOR,
    pictures: 'pics',
    watch_until: now() + 86_400,
    items: [],
    party: room(),
  });
  answers = {
    'GET /api/shared/tok': () => [200, DOOR],
    'POST /api/shared/tok/open': () => [200, { ...inside(), key: 'the-key' }],
    'GET /api/shared/visit': () => [200, inside()],
    'GET /api/shared/party': () => [200, { success: true, party: room() }],
    'GET /api/shared/party/find': () => [
      200,
      {
        success: true,
        songs: [
          {
            track_id: 77,
            title: 'Third',
            artist: 'Share Band',
            album: null,
            artwork: null,
            duration_ms: 1000,
          },
        ],
      },
    ],
    'GET /api/shared/party/events': () => [503, { success: false, error: 'busy' }],
    'GET /api/shared/party/browse?page=1': () => [
      200,
      { success: true, artists: [{ id: 5, name: 'Share Band', artwork: null }], more: true },
    ],
    'GET /api/shared/party/browse?page=2': () => [
      200,
      { success: true, artists: [{ id: 6, name: 'Zebra', artwork: null }], more: false },
    ],
    'GET /api/shared/party/browse?artist=5': () => [
      200,
      {
        success: true,
        artist: { id: 5, name: 'Share Band' },
        albums: [{ id: 3, title: 'Share Album', artist: 'Share Band', year: 1999, artwork: null }],
      },
    ],
    'GET /api/shared/party/browse?album=3': () => [
      200,
      {
        success: true,
        album: { id: 3, title: 'Share Album' },
        songs: [
          {
            track_id: 78,
            title: 'Deep Cut',
            artist: 'Share Band',
            album: 'Share Album',
            artwork: null,
            duration_ms: 1000,
          },
        ],
      },
    ],
    'POST /api/shared/party/songs': () => {
      suggestions = [song(9, 'Third', true)];
      return [200, { success: true, added: 'suggested', party: room() }];
    },
  };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: Request | string, init?: RequestInit) => {
      const req = new Request(new URL(typeof input === 'string' ? input : input.url, 'http://x'), {
        method: init?.method ?? (typeof input === 'string' ? 'GET' : input.method),
        headers: init?.headers ?? (typeof input === 'string' ? undefined : input.headers),
      });
      const { pathname: path, search } = new URL(req.url);
      const body = typeof init?.body === 'string' ? JSON.parse(init.body) : null;
      asked.push({ how: `${req.method} ${path}`, path, key: req.headers.get('X-Share-Key'), body });
      const [status, answer] = (
        answers[`${req.method} ${path}${search}`] ?? answers[`${req.method} ${path}`]
      )?.(body as never) ?? [
        200,
        path.includes('/playable/')
          ? {
              success: true,
              mode: 'direct',
              url: '/api/player/token-stream/track/10?ct=x',
              duration: 200,
            }
          : { success: true },
      ];
      return new Response(JSON.stringify(answer), {
        status,
        headers: { 'content-type': 'application/json' },
      });
    }),
  );
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue();
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockReturnValue();
  vi.spyOn(HTMLMediaElement.prototype, 'load').mockReturnValue();
  visit.startShareVisit({ key: '', pictures: '' });
});

afterEach(async () => {
  const { leaveListening } = await import('@/routes/player/-lib/listening');
  await leaveListening();
  getEngine().stop?.();
  visit.startShareVisit(null);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function open() {
  const router = createRouter({
    routeTree: createRootRoute({ component: () => <SharePage token="tok" /> }),
    history: createMemoryHistory(),
  });
  return render(
    <QueryClientProvider client={createTestQueryClient()}>
      <RouterProvider router={router as never} />
    </QueryClientProvider>,
  );
}

async function comeIn(name = 'Ann') {
  open();
  fireEvent.change(await screen.findByRole('textbox', { name: 'Your name' }), {
    target: { value: name },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Join' }));
  await screen.findByRole('heading', { name: 'First' });
}
const did = (how: string) => asked.filter((a) => a.how === how);

describe('a listening party by link', () => {
  it('asks for a name first, and says nothing about what is on', async () => {
    open();
    expect(await screen.findByText('Ada invited you to listen together')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Join' })).toBeDisabled();
    expect(asked.map((a) => a.how)).toEqual(['GET /api/shared/tok']);
  });

  it('comes in by that name and hears the song that is on', async () => {
    await comeIn(' Ann ');
    expect(did('POST /api/shared/tok/open')[0].body).toEqual({ name: 'Ann' });
    await waitFor(() => expect(did('GET /api/player/playable/track/10')[0]?.key).toBe('the-key'));
    expect(screen.getByText('2 listening')).toBeTruthy();
    expect(screen.getByText('hi there', { exact: false })).toBeTruthy();
    expect(
      getEngine()
        .getState()
        .queue.items.map((i) => [i.title, i.href]),
    ).toEqual([
      ['First', undefined],
      ['Second', undefined],
    ]);
    // the next time they open a link their name is there already
    expect(localStorage.getItem('soulsync.share.name')).toBe('Ann');
  });

  it('never steers, not even where everyone does, and has no buttons for an account', async () => {
    await comeIn();
    expect(screen.queryAllByRole('button', { name: /^Move / })).toEqual([]);
    for (const name of [/listen together/i, /^together/i, /report/i, /ask .* to leave/i, /link/i])
      expect(screen.queryAllByRole('button', { name })).toEqual([]);
    getEngine().next();
    expect(await screen.findByText('Only the host can control the music here')).toBeTruthy();
    expect(
      asked.every((a) => a.path.startsWith('/api/shared/') || a.path.startsWith('/api/player/')),
    ).toBe(true);
    expect(asked.some((a) => a.path.startsWith('/api/player/parties'))).toBe(false);
    expect(document.querySelectorAll('a[href]')).toHaveLength(0);
  });

  it('finds a song, suggests it and can take it back', async () => {
    await comeIn();
    fireEvent.change(screen.getByRole('searchbox', { name: 'Suggest a song' }), {
      target: { value: 'thi' },
    });
    fireEvent.click(await screen.findByRole('button', { name: 'Suggest Third' }));
    expect(await screen.findByRole('button', { name: 'Take back Third' })).toBeTruthy();
    expect(did('POST /api/shared/party/songs')[0]).toMatchObject({
      key: 'the-key',
      body: { tracks: [77] },
    });
    expect(screen.getByRole('button', { name: 'Suggest Third' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Take back Third' }));
    await waitFor(() =>
      expect(did('POST /api/shared/party/songs/9')[0].body).toEqual({ action: 'dismiss' }),
    );
  });

  it('has no search and nothing to look through where only the host adds', async () => {
    canAdd = 'no';
    await comeIn();
    expect(screen.getByText('The host picks the songs.')).toBeTruthy();
    expect(screen.queryByRole('searchbox')).toBeNull();
    expect(did('GET /api/shared/party/browse')).toEqual([]);
  });

  it("looks through the host's artists to an album's song, and back", async () => {
    await comeIn();
    fireEvent.click(await screen.findByRole('button', { name: 'More artists' }));
    expect(await screen.findByRole('button', { name: 'Zebra' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'More artists' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Share Band' }));
    fireEvent.click(await screen.findByRole('button', { name: /Share Album/ }));
    fireEvent.click(await screen.findByRole('button', { name: 'Suggest Deep Cut' }));
    await waitFor(() =>
      expect(did('POST /api/shared/party/songs')[0]?.body).toMatchObject({ tracks: [78] }),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Back' }));
    expect(await screen.findByRole('button', { name: /Share Album/ })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Back' }));
    expect(await screen.findByRole('button', { name: 'Share Band' })).toBeTruthy();
    // a search is in its place, not under it
    fireEvent.change(screen.getByRole('searchbox', { name: 'Suggest a song' }), {
      target: { value: 'thi' },
    });
    expect(screen.queryByText('Or look through the artists')).toBeNull();
  });

  it('types the PIN of a party that has one, and may try again', async () => {
    answers['GET /api/shared/tok'] = () => [200, { ...DOOR, title: 'Listening party', pin: true }];
    const plain = answers['POST /api/shared/tok/open'];
    answers['POST /api/shared/tok/open'] = (b) =>
      (b as { pin?: string }).pin === '0412'
        ? plain(b)
        : [403, { success: false, error: 'pin', message: "That's not the PIN. Try again." }];
    open();
    fireEvent.change(await screen.findByRole('textbox', { name: 'Your name' }), {
      target: { value: 'Ann' },
    });
    const join = screen.getByRole('button', { name: 'Join' });
    expect(join).toBeDisabled();
    const pin = screen.getByRole('textbox', { name: 'PIN' });
    fireEvent.change(pin, { target: { value: '04x' } });
    expect(pin).toHaveValue('04');
    expect(join).toBeDisabled();
    fireEvent.change(pin, { target: { value: '9999' } });
    fireEvent.click(join);
    expect(await screen.findByText("That's not the PIN. Try again.")).toBeTruthy();
    fireEvent.change(pin, { target: { value: '0412' } });
    fireEvent.click(join);
    expect(await screen.findByRole('heading', { name: 'First' })).toBeTruthy();
  });

  it('shows the field when the PIN came after the page did', async () => {
    answers['POST /api/shared/tok/open'] = () => [
      403,
      { success: false, error: 'pin', message: 'This party has a PIN.' },
    ];
    open();
    fireEvent.change(await screen.findByRole('textbox', { name: 'Your name' }), {
      target: { value: 'Ann' },
    });
    expect(screen.queryByRole('textbox', { name: 'PIN' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Join' }));
    expect(await screen.findByRole('textbox', { name: 'PIN' })).toBeTruthy();
  });

  it('says something', async () => {
    await comeIn();
    fireEvent.change(screen.getByRole('textbox', { name: 'Say something' }), {
      target: { value: 'hey' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    await waitFor(() =>
      expect(did('POST /api/shared/party/chat')[0]?.body).toEqual({ kind: 'chat', body: 'hey' }),
    );
  });

  it('only picks for a jukebox: nothing plays here, and picking comes first', async () => {
    canAdd = 'yes';
    songs = [song(1, 'First'), { ...song(4, 'Mine', true), asked: 1 }, song(2, 'Second')];
    const plain = answers['POST /api/shared/tok/open'];
    const quiet = (r: ReturnType<typeof room>) => ({
      ...r,
      music: { ...r.music, sound: 'host', plays: false },
    });
    answers['POST /api/shared/tok/open'] = (b) => {
      const [status, body] = plain(b) as [number, object];
      return [status, { ...body, party: quiet(room()) }];
    };
    answers['GET /api/shared/party'] = () => [200, { success: true, party: quiet(room()) }];
    await comeIn();
    expect(screen.getByText("It plays on Ada's device. You pick.")).toBeTruthy();
    expect(screen.queryByRole('button', { name: /^(Listen|Open the full player)$/ })).toBeNull();
    expect(getEngine().getState().queue.items).toEqual([]);
    expect(did('GET /api/player/playable/track/10')).toEqual([]);
    const side = within(screen.getByRole('region', { name: 'The room' }));
    expect(side.getAllByRole('heading').map((x) => x.textContent)).toEqual([
      'Add a song',
      'Or look through the artists',
      'Next up · 2',
      'Chat',
    ]);
    fireEvent.click(side.getByRole('button', { name: 'Take back Mine' }));
    await waitFor(() =>
      expect(did('POST /api/shared/party/songs/4')[0].body).toEqual({ action: 'remove' }),
    );
    expect(side.queryByRole('button', { name: /Second/ })).toBeNull();
  });

  it('leaves to the door, and the key is forgotten', async () => {
    await comeIn();
    fireEvent.click(screen.getByRole('button', { name: 'Leave' }));
    expect(await screen.findByRole('textbox', { name: 'Your name' })).toHaveValue('Ann');
    expect(did('POST /api/shared/party/leave')).toHaveLength(1);
    expect(sessionStorage.getItem('soulsync.share.tok')).toBeNull();
    expect(getEngine().getState().item).toBeNull();
  });

  it.each([
    [404, 'gone', 'This listening party is over.', 'The listening party is over'],
    [
      410,
      'over',
      "You're not in this listening party any more.",
      "You're not in this listening party any more.",
    ],
  ])('stops and says why when it is over for them (%s)', async (status, error, message, shown) => {
    await comeIn();
    answers['GET /api/shared/party'] = () => [status, { success: false, error, message }];
    expect(await screen.findByRole('heading', { name: shown }, { timeout: 4000 })).toBeTruthy();
    expect(getEngine().getState().item).toBeNull();
  });

  it('is still in after a refresh, and a full room keeps the door', async () => {
    sessionStorage.setItem('soulsync.share.tok', 'the-key');
    const page = open();
    expect(await screen.findByRole('heading', { name: 'First' })).toBeTruthy();
    expect(did('POST /api/shared/tok/open')).toHaveLength(0);
    page.unmount();
    sessionStorage.clear();
    answers['POST /api/shared/tok/open'] = () => [
      429,
      { success: false, error: 'full', message: 'The room is full right now. Try again in a bit.' },
    ];
    open();
    fireEvent.change(await screen.findByRole('textbox', { name: 'Your name' }), {
      target: { value: 'Bob' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Join' }));
    expect(await screen.findByText(/room is full/)).toBeTruthy();
    expect(within(document.body).getByRole('button', { name: 'Join' })).toBeEnabled();
  });
});
