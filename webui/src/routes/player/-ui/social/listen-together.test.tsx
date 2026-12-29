/**
 * listening together on the page: starting it (from what plays, or a card's
 * More menu), the room's sheet for a host and for a guest, the queue panel's
 * tools in a room, and the parties on "Watching now".
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { PlayerState } from '../../-engine/engine';
import type { PlayItem } from '../../-engine/types';
import type { PartySong, WatchParty } from '../../-player.api';

const h = vi.hoisted(() => ({
  state: {} as Record<string, unknown>,
  api: {} as Record<string, ReturnType<typeof vi.fn>>,
  said: [] as { text: string; act?: { label: string; run: () => void } }[],
  people: [] as { id: number; name: string }[],
  social: true,
  link: vi.fn(),
  endLink: vi.fn(),
  pin: vi.fn(),
  engine: {} as Record<string, ReturnType<typeof vi.fn>>,
}));

vi.mock('../playback/use-player', () => ({
  usePlayer: () => h.state,
  getEngine: () => h.engine,
}));
vi.mock('../notice', () => ({
  notify: (text: string, _k?: string, act?: { label: string; run: () => void }) =>
    void h.said.push({ text, act }),
}));
vi.mock('./reactions', () => ({ useSocial: () => (h.social ? {} : null) }));
vi.mock('../../-player.api', async (original) => ({
  ...(await original<object>()),
  socialPeopleQuery: () => ({ queryKey: ['people'], queryFn: async () => h.people }),
  watchPartyApi: new Proxy({}, { get: (_t, k: string) => h.api[k] }),
}));

vi.mock('../../-lib/share-links', async (original) => ({
  ...(await original<object>()),
  createShareLink: (ask: object) => h.link(ask),
  endShareLink: (id: number) => h.endLink(id),
  setPartyPin: (id: number, on: boolean) => h.pin(id, on),
}));

import {
  joinListening,
  leaveListening,
  listeningRoom,
  showListeningRoom,
} from '../../-lib/listening';
import { QueuePanel } from '../playback/queue-panel';
import { JukeboxBar, useJukebox } from './jukebox-bar';
import { ListenTogetherButton, ListenTogetherHost, openListenTogether } from './listen-together';
import { ListeningParties } from './listening-parties';

const song = (id: number, more: Partial<PartySong> = {}): PartySong => ({
  id,
  track_id: id * 10,
  title: `Song ${id}`,
  artist: 'Someone',
  album: null,
  album_id: null,
  artwork: null,
  duration_ms: 100_000,
  added_by: 1,
  profile: { name: 'Ana' },
  may_play: true,
  ...more,
});
const track = (id: string): PlayItem => ({ type: 'track', id, title: `t${id}` });
const now = () => Date.now() / 1000;

function party(over: Partial<WatchParty> = {}, music: Partial<WatchParty['music']> = {}) {
  const host = over.is_host ?? true;
  const person = (profile_id: number, name: string, seen: number, you: boolean) => ({
    profile_id,
    profile: { name },
    is_host: profile_id === 1,
    seen_at: now() - seen,
    you,
    ready: true,
    state: 'in',
  });
  return {
    id: 'room',
    item_type: 'track',
    title: 'Friday',
    status: 'playing',
    position: 5,
    position_at: now(),
    server_now: now(),
    is_host: host,
    control_mode: 'host',
    host_profile: { name: 'Ana' },
    members: [person(1, 'Ana', 2, host), person(2, 'Ben', 3, !host), person(3, 'Cleo', 900, false)],
    messages: [{ id: 1, kind: 'chat', body: 'hello', profile: { name: 'Ben' }, you: false }],
    ...over,
    music: {
      song_id: 1,
      adds: 'suggest',
      can_add: host ? 'yes' : 'suggest',
      finished: false,
      rev: 1,
      songs: [song(1), song(2, { added_by: 2, profile: { name: 'Ben' } }), song(3)],
      suggestions: [],
      ...music,
    },
  } as unknown as WatchParty;
}

function show(ui: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

async function inRoom(p: WatchParty) {
  h.api.join.mockResolvedValue(p);
  h.api.get.mockResolvedValue(p);
  await act(async () => void (await joinListening('room')));
}

beforeEach(() => {
  sessionStorage.clear();
  h.said.length = 0;
  h.people = [
    { id: 2, name: 'Ben' },
    { id: 3, name: 'Cleo' },
  ];
  h.social = true;
  const items = [track('1'), track('2')];
  h.state = {
    queue: { items, index: 1 },
    item: items[1],
    position: 42,
    status: 'playing',
    duration: 100,
  };
  h.engine = {};
  for (const k of ['asRoom', 'setRoom', 'roomQueue', 'roomSong', 'nudge', 'move', 'remove'])
    h.engine[k] = vi.fn();
  h.engine.getState = vi.fn(() => h.state);
  h.engine.place = vi.fn(() => 5);
  for (const k of [
    'listen',
    'join',
    'get',
    'state',
    'changeSong',
    'leave',
    'remove',
    'chat',
    'invite',
    'putGuestOut',
  ])
    h.api[k] = vi.fn(async () => party());
});
afterEach(async () => {
  await act(async () => {
    openListenTogether(null);
    await leaveListening();
  });
});

describe('starting one', () => {
  it('from what plays: the queue goes on where it is, for who you pick', async () => {
    show(
      <>
        <ListenTogetherButton />
        <ListenTogetherHost />
      </>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Listen together' }));
    const sheet = screen.getByRole('dialog', { name: 'Listen together' });
    fireEvent.change(within(sheet).getByLabelText('Name'), { target: { value: ' Friday ' } });
    const adds = within(sheet).getByRole('radiogroup', { name: 'Who adds songs' });
    fireEvent.click(within(adds).getByRole('radio', { name: 'Everyone' }));
    fireEvent.click(await within(sheet).findByRole('checkbox', { name: /Ben/ }));
    fireEvent.click(within(sheet).getByRole('button', { name: 'Start listening' }));
    await waitFor(() => expect(h.api.listen).toHaveBeenCalledTimes(1));
    expect(h.api.listen.mock.calls[0][0]).toEqual({
      tracks: [1, 2],
      index: 1,
      position: 42,
      title: 'Friday',
      adds: 'everyone',
      control_mode: 'host',
      invite: [2],
    });
    // the room opens, and the button is the way back to it
    expect(await screen.findByRole('dialog', { name: 'Friday' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Together · 2' })).toBeInTheDocument();
  });

  it("says the server's reason when it can't, and stays open", async () => {
    h.api.listen.mockRejectedValue(new Error('You already have three rooms open'));
    show(<ListenTogetherHost />);
    act(() => openListenTogether({ items: [track('1')], index: 0 }));
    fireEvent.click(screen.getByRole('button', { name: 'Start listening' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('You already have three rooms open');
    expect(listeningRoom()).toBeNull();
  });

  it('is only there for music', () => {
    h.state = { ...h.state, item: { type: 'movie', id: '1', title: 'x' } };
    show(<ListenTogetherButton />);
    expect(screen.queryByRole('button')).toBeNull();
  });
});

describe('a jukebox', () => {
  const Bar = () => {
    const room = useJukebox();
    return room ? <JukeboxBar room={room} /> : null;
  };
  const asked = [
    song(1, { asked: 0 }),
    song(4, { added_by: 2, asked: 1, profile: { name: 'Ben' } }),
    song(5, { added_by: 3, asked: 1, profile: { name: 'Cleo' } }),
    song(2, { asked: 0 }),
  ];
  const jukebox = (over: Partial<WatchParty> = {}, music: Partial<WatchParty['music']> = {}) =>
    party(
      { is_host: false, ...over },
      { sound: 'host', plays: false, adds: 'everyone', can_add: 'yes', songs: asked, ...music },
    );
  const open = async (p: WatchParty) => {
    show(
      <>
        <Bar />
        <ListenTogetherHost />
      </>,
    );
    await inRoom(p);
    fireEvent.click(screen.getByRole('button', { name: /^Jukebox/ }));
    return screen.getByRole('dialog', { name: 'Friday' });
  };

  it('is started from the same sheet, on this device', async () => {
    h.api.listen.mockResolvedValue(party({}, { sound: 'host', plays: true }));
    show(<ListenTogetherHost />);
    act(() => openListenTogether({ items: [track('1')], index: 0 }));
    fireEvent.click(screen.getByRole('radio', { name: 'One device' }));
    const adds = screen.getByRole('radiogroup', { name: 'Who adds songs' });
    expect(within(adds).getByRole('radio', { name: 'Everyone' })).toBeChecked();
    fireEvent.click(screen.getByRole('button', { name: 'Start the jukebox' }));
    await waitFor(() => expect(h.api.listen).toHaveBeenCalledTimes(1));
    expect(h.api.listen.mock.calls[0][0]).toMatchObject({ sound: 'host', adds: 'everyone' });
    // it plays here, so the player is the room's
    await waitFor(() => expect(h.engine.setRoom).toHaveBeenCalledWith(expect.any(Function)));
  });

  it("leaves everybody else's player alone", async () => {
    await open(jukebox());
    expect(h.engine.setRoom).not.toHaveBeenCalled();
    expect(h.engine.roomQueue).not.toHaveBeenCalled();
    expect(h.engine.roomSong).not.toHaveBeenCalled();
    await act(() => leaveListening());
    expect(h.engine.setRoom).not.toHaveBeenCalled();
  });

  it('shows who picked what, and only your own is yours to take back', async () => {
    const sheet = await open(jukebox());
    const next = within(sheet).getByRole('list', { name: 'Next up' });
    expect(
      within(next)
        .getAllByRole('listitem')
        .map((x) => x.textContent),
    ).toEqual([
      expect.stringContaining('Someone · you picked it'),
      expect.stringContaining('Someone · Cleo picked it'),
      expect.stringMatching(/Song 2Someone$/),
    ]);
    expect(within(next).queryByRole('button', { name: /Song 5|Song 2/ })).toBeNull();
    fireEvent.click(within(next).getByRole('button', { name: 'Take back Song 4' }));
    expect(h.api.changeSong).toHaveBeenCalledWith('room', 4, 'remove', undefined);
    // no buttons to steer it, on the bar or in the sheet
    expect(screen.queryByRole('button', { name: /^(Pause|Next|Previous)$/ })).toBeNull();
  });

  it('is steered from here by who may', async () => {
    show(<Bar />);
    await inRoom(jukebox({ control_mode: 'everyone' }));
    const bar = screen.getByRole('region', { name: "Ana's jukebox" });
    fireEvent.click(within(bar).getByRole('button', { name: 'Next' }));
    expect(h.api.state).toHaveBeenLastCalledWith('room', { action: 'next', song_id: 1 });
    fireEvent.click(within(bar).getByRole('button', { name: 'Pause' }));
    expect(h.api.state).toHaveBeenLastCalledWith('room', {
      action: 'pause',
      position: expect.closeTo(5, 0),
    });
  });

  it("moves to this device from another of the host's own", async () => {
    const sheet = await open(jukebox({ is_host: true }));
    h.api.state.mockResolvedValue(jukebox({ is_host: true }, { plays: true }));
    await act(async () => {
      fireEvent.click(within(sheet).getByRole('button', { name: 'Play it here' }));
    });
    expect(h.api.state).toHaveBeenCalledWith('room', { player: expect.stringMatching(/^web-/) });
    expect(h.engine.setRoom).toHaveBeenCalledWith(expect.any(Function));
    expect(h.engine.roomQueue).toHaveBeenCalledTimes(1);
  });

  it('goes quiet here once the host makes a jukebox of the party', async () => {
    await inRoom(party({ is_host: false }));
    h.engine.setRoom.mockClear();
    h.engine.asRoom.mockImplementation((run: () => void) => run());
    h.engine.pause = vi.fn();
    h.api.chat.mockResolvedValue(undefined);
    h.api.changeSong.mockResolvedValue(jukebox());
    const { changeRoomSong } = await import('../../-lib/listening');
    await act(async () => void (await changeRoomSong(3, 'remove')));
    expect(h.engine.pause).toHaveBeenCalledTimes(1);
    expect(h.engine.setRoom).toHaveBeenCalledWith(null);
  });
});

describe('the room', () => {
  const open = async (p: WatchParty) => {
    show(
      <>
        <ListenTogetherButton />
        <ListenTogetherHost />
      </>,
    );
    await inRoom(p);
    fireEvent.click(screen.getByRole('button', { name: /^Together/ }));
    return screen.getByRole('dialog', { name: 'Friday' });
  };

  it('the host sees who is here, decides on suggestions, and changes the rules', async () => {
    const asked = song(9, { added_by: 2, profile: { name: 'Ben' } });
    const sheet = await open(party({}, { suggestions: [asked] }));
    expect(within(sheet).getByText('2 listening')).toBeInTheDocument();
    expect(within(sheet).queryByText('Cleo', { selector: 'li *' })).toBeNull();
    expect(within(sheet).getByText('Someone · from Ben')).toBeInTheDocument();
    fireEvent.click(within(sheet).getByRole('button', { name: 'Add Song 9 to the queue' }));
    fireEvent.click(within(sheet).getByRole('button', { name: 'Turn down Song 9' }));
    expect(h.api.changeSong.mock.calls).toEqual([
      ['room', 9, 'accept', undefined],
      ['room', 9, 'dismiss', undefined],
    ]);
    const who = within(sheet).getByRole('radiogroup', { name: 'Who adds songs' });
    fireEvent.click(within(who).getByRole('radio', { name: 'Host' }));
    expect(h.api.state).toHaveBeenLastCalledWith('room', { adds: 'host' });
    await act(async () => {
      fireEvent.click(within(sheet).getByRole('button', { name: 'End for everyone' }));
    });
    expect(h.api.remove).toHaveBeenCalledWith('room');
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('anyone asks more people along, each of them once', async () => {
    const sheet = await open(party({ is_host: false }));
    const faces = await within(sheet).findByRole('group', { name: 'Invite more people' });
    // Ben is here already
    expect(within(faces).queryByText('Ben')).toBeNull();
    const cleo = within(faces).getByRole('checkbox', { name: 'Cleo' });
    fireEvent.click(cleo);
    fireEvent.click(cleo);
    await waitFor(() => expect(cleo).toBeChecked());
    expect(h.api.invite.mock.calls).toEqual([['room', [3]]]);
  });

  it("an invite that didn't go out can be sent again", async () => {
    h.api.invite.mockRejectedValueOnce(new Error('No connection'));
    const sheet = await open(party());
    const cleo = await within(sheet).findByRole('checkbox', { name: 'Cleo' });
    fireEvent.click(cleo);
    await waitFor(() => expect(h.said.at(-1)?.text).toBe('No connection'));
    expect(cleo).not.toBeChecked();
    fireEvent.click(cleo);
    await waitFor(() => expect(cleo).toBeChecked());
    expect(h.api.invite).toHaveBeenCalledTimes(2);
  });

  it('a guest can take back their own, talk and leave, and no more', async () => {
    const mine = song(8, { added_by: 2, profile: { name: 'Ben' } });
    const others = song(9, { added_by: 3, profile: { name: 'Cleo' } });
    const sheet = await open(party({ is_host: false }, { suggestions: [mine, others] }));
    expect(within(sheet).getByText('Hosted by Ana')).toBeInTheDocument();
    expect(within(sheet).queryByRole('radiogroup')).toBeNull();
    expect(within(sheet).queryByRole('button', { name: /End for everyone|Add Song/ })).toBeNull();
    expect(within(sheet).queryByRole('button', { name: /Song 9/ })).toBeNull();
    fireEvent.click(within(sheet).getByRole('button', { name: 'Take back Song 8' }));
    expect(h.api.changeSong).toHaveBeenCalledWith('room', 8, 'dismiss', undefined);
    fireEvent.change(within(sheet).getByLabelText('Say something'), { target: { value: 'hi' } });
    fireEvent.click(within(sheet).getByRole('button', { name: 'Send' }));
    expect(h.api.chat).toHaveBeenCalledWith('room', 'chat', 'hi');
    await act(async () => {
      fireEvent.click(within(sheet).getByRole('button', { name: 'Leave' }));
    });
    expect(h.api.leave).toHaveBeenCalledWith('room');
  });

  it('the host makes a link for people with no account, and turns it off', async () => {
    h.link.mockResolvedValue({
      link: { id: 7, kind: 'party', title: 'Friday' },
      url: 'https://music.example/share/tok',
      reach: 'home',
      no_login: false,
    });
    h.endLink.mockResolvedValue({ success: true });
    show(<ListenTogetherHost />);
    await inRoom(party({ guest_link: 'off' }));
    act(() => showListeningRoom());
    fireEvent.click(await screen.findByRole('button', { name: 'Make a link' }));
    expect(await screen.findByRole('textbox', { name: 'The link' })).toHaveValue(
      'https://music.example/share/tok',
    );
    expect(h.link).toHaveBeenCalledWith({ kind: 'party', id: 'room', title: 'Friday' });
    expect(screen.getByRole('img', { name: 'A code to scan, for the same link' })).toBeTruthy();
    expect(screen.getByText(/only opens on your home network/)).toBeTruthy();
    // a PIN besides it, another one, and none again
    h.pin.mockResolvedValueOnce({ link: { id: 7, pin: '0412' } });
    fireEvent.click(screen.getByRole('button', { name: 'Ask for a PIN' }));
    expect(await screen.findByText('0412')).toBeTruthy();
    expect(h.pin).toHaveBeenLastCalledWith(7, true);
    h.pin.mockResolvedValueOnce({ link: { id: 7, pin: '7700' } });
    fireEvent.click(screen.getByRole('button', { name: 'New PIN' }));
    expect(await screen.findByText('7700')).toBeTruthy();
    h.pin.mockResolvedValueOnce({ link: { id: 7, pin: null } });
    fireEvent.click(screen.getByRole('button', { name: 'No PIN' }));
    expect(await screen.findByRole('button', { name: 'Ask for a PIN' })).toBeTruthy();
    expect(h.pin).toHaveBeenLastCalledWith(7, false);
    fireEvent.click(screen.getByRole('button', { name: 'Turn the link off' }));
    await waitFor(() => expect(h.endLink).toHaveBeenCalledWith(7));
    expect(await screen.findByRole('button', { name: /Make a link/ })).toBeTruthy();
  });

  it.each([
    ['the host may not share', { guest_link: 'no' as const }],
    ["an older server doesn't say", {}],
    ['a member', { is_host: false, guest_link: 'on' as const }],
  ])('no link for people without an account: %s', async (_, over) => {
    show(<ListenTogetherHost />);
    await inRoom(party(over));
    act(() => showListeningRoom());
    expect(await screen.findByText('Chat')).toBeTruthy();
    expect(screen.queryByText('People without an account')).toBeNull();
  });

  it('only the host can ask someone who came by link to go', async () => {
    const guest = (you: boolean) => {
      const p = party({ is_host: !you });
      p.members.push({
        ...p.members[1],
        profile_id: -9,
        you: false,
        profile: { name: 'Ann (guest)', guest: true, guest_id: 31 },
      });
      return p;
    };
    show(<ListenTogetherHost />);
    await inRoom(guest(false));
    act(() => showListeningRoom());
    const putOut = await screen.findByRole('button', { name: 'Ask Ann (guest) to leave' });
    // opening the room doesn't put a finger on it
    expect(putOut).not.toHaveFocus();
    fireEvent.click(putOut);
    await waitFor(() => expect(h.api.putGuestOut).toHaveBeenCalledWith('room', 31));
    expect(screen.queryByRole('button', { name: 'Ask Ben to leave' })).toBeNull();
    await act(async () => leaveListening());
    await inRoom(guest(true));
    act(() => showListeningRoom());
    expect(await screen.findByText('Ann (guest)')).toBeTruthy();
    expect(screen.queryByRole('button', { name: /Ask .* to leave/ })).toBeNull();
  });

  it("a song that isn't for them is not named", async () => {
    const barred = song(1, { may_play: false, title: null, artist: null, track_id: null });
    const sheet = await open(party({ is_host: false }, { songs: [barred, song(2)] }));
    expect(within(sheet).getByText("A song that isn't for this profile")).toBeInTheDocument();
    expect(within(sheet).getByText("It's quiet here until the next one")).toBeInTheDocument();
  });

  it('is offered again after a reload, unless it is over', async () => {
    sessionStorage.setItem('ss-player:listening', 'room');
    h.api.get.mockResolvedValue(party());
    show(<ListenTogetherHost />);
    await waitFor(() => expect(h.said[0]?.text).toBe('Friday is still playing'));
    h.api.join.mockResolvedValue(party());
    await act(async () => h.said[0].act!.run());
    expect(listeningRoom()?.party.id).toBe('room');
  });

  it('is forgotten after a reload when it is over', async () => {
    sessionStorage.setItem('ss-player:listening', 'room');
    h.api.get.mockResolvedValue(party({ status: 'ended' }));
    show(<ListenTogetherHost />);
    await waitFor(() => expect(sessionStorage.getItem('ss-player:listening')).toBeNull());
    expect(h.said).toEqual([]);
  });
});

describe('the queue in a room', () => {
  const panel = async (p: WatchParty) => {
    await inRoom(p);
    const items = p.music!.songs!.map((x) => ({
      ...track(String(x.track_id)),
      title: x.title!,
      roomSong: x.id,
    }));
    show(
      <QueuePanel
        state={
          {
            ...h.state,
            room: true,
            queue: { items, index: 0, repeat: 'off' },
          } as unknown as PlayerState
        }
        onClose={() => {}}
      />,
    );
  };
  const tools = () =>
    screen
      .getAllByRole('button', { name: /^(Move|Remove)/ })
      .map((b) => b.getAttribute('aria-label'));

  it('a guest moves nothing, and removes only their own', async () => {
    await panel(party({ is_host: false }));
    expect(tools()).toEqual(['Remove Song 2']);
  });

  it('with everyone in control they do it all', async () => {
    await panel(party({ is_host: false, control_mode: 'everyone' }));
    expect(tools()).toEqual(['Move Song 2', 'Remove Song 2', 'Move Song 3', 'Remove Song 3']);
  });
});

describe('on "Watching now"', () => {
  it('says what plays and joins, and your own opens', async () => {
    h.api.join.mockResolvedValue(party({ is_host: false }));
    show(
      <>
        <ListeningParties
          parties={[party({ is_host: false }, { song: song(1) } as Partial<WatchParty['music']>)]}
        />
        <ListenTogetherHost />
      </>,
    );
    expect(screen.getByText('Song 1 · Someone')).toBeInTheDocument();
    expect(screen.getByText('2 listening')).toBeInTheDocument();
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Listen with Ana' }));
    });
    expect(h.api.join).toHaveBeenCalledWith('room', { ready: true });
    expect(await screen.findByRole('dialog', { name: 'Friday' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Open' })).toBeInTheDocument();
  });
});
