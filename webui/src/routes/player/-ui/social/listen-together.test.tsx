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

import { joinListening, leaveListening, listeningRoom } from '../../-lib/listening';
import { QueuePanel } from '../playback/queue-panel';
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
