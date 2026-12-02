/**
 * shared playlists in the playlists page (core/playlists/collab.py): what each
 * role sees in the detail, the share sheet's calls, the "don't count plays"
 * switch, and the card line.
 */

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { MirroredPlaylistRow, MirroredTrack } from '../-sync.mirrored';

import { withPlayContext } from '../../../features/playlists/play-playlist';
import { MirroredDetailModal } from './mirrored-detail-modal';
import { cardWhen } from './mirrored-tab';
import { PlaylistSettingsSheet } from './playlist-settings-sheet';
import { ShareSheet } from './share-sheet';

const playPlaylist = vi.hoisted(() => vi.fn(async () => true));
vi.mock('../../../features/playlists/play-playlist', async (orig) => ({
  ...(await orig<typeof import('../../../features/playlists/play-playlist')>()),
  playPlaylist,
}));

afterEach(() => {
  playPlaylist.mockClear();
  vi.unstubAllGlobals();
  delete (window as { showConfirmDialog?: unknown }).showConfirmDialog;
});

const KIM = { id: 2, name: 'kim', avatar_color: '#ff0066', avatar_url: null };
const SAM = { id: 3, name: 'sam', avatar_color: null, avatar_url: null, role: 'editor' as const };
const ANN = { id: 4, name: 'ann', avatar_color: null, avatar_url: null, role: 'viewer' as const };

const TRACKS: MirroredTrack[] = [
  { position: 1, track_name: 'One', artist_name: 'A', added_by_profile_id: 2 },
  { position: 2, track_name: 'Two', artist_name: 'B', added_by_profile_id: 3 },
  { position: 3, track_name: 'Gone', artist_name: 'C', added_by_profile_id: 99 },
];

function detail(role: 'owner' | 'editor' | 'viewer', me: number) {
  return {
    name: 'Road trip',
    source: 'soulsync',
    source_playlist_id: 'abc',
    my_role: role,
    tracks: TRACKS,
    sharing: {
      me,
      owner: KIM,
      members: [SAM, ANN],
      activity: [
        {
          actor_id: 3,
          actor: 'sam',
          action: 'added',
          count: 3,
          text: 'sam added 3 songs',
          at: '2026-12-01 10:00:00',
        },
      ],
    },
  };
}

function renderDetail(role: 'owner' | 'editor' | 'viewer', me: number, on = {}) {
  const handlers = {
    onClose: vi.fn(),
    onDelete: vi.fn(),
    onEditSource: vi.fn(),
    onRunPipeline: vi.fn(),
    onDiscover: vi.fn(),
    onRefresh: vi.fn(),
    onRemoveTrack: vi.fn(),
    onReorder: vi.fn(),
    onDuplicate: vi.fn(async () => {}),
    onOpenSettings: vi.fn(),
    onLeft: vi.fn(),
    ...on,
  };
  render(
    <MirroredDetailModal
      playlistId={9}
      data={detail(role, me)}
      now={Date.UTC(2026, 11, 2)}
      {...handlers}
    />,
  );
  return handlers;
}

function moreItems() {
  fireEvent.click(screen.getByLabelText('More actions'));
  return screen.getAllByRole('menuitem').map((el) => el.textContent ?? '');
}

describe('a shared playlist in the detail', () => {
  it('a viewer plays it and nothing else', () => {
    renderDetail('viewer', 4);
    expect(screen.getByText('Shared by kim')).toBeInTheDocument();
    expect(screen.queryByText('Add songs')).toBeNull();
    expect(screen.queryByLabelText(/^Remove .* from this playlist$/)).toBeNull();
    expect(screen.queryByText('Sync & download')).toBeNull();
    expect(screen.queryByText('Identify')).toBeNull();
    expect(screen.queryByLabelText('Playlist settings')).toBeNull();
    expect(screen.queryByText('Add a description')).toBeNull();
    const items = moreItems();
    expect(items.some((t) => t.startsWith('Copy to My Playlists'))).toBe(true);
    expect(items.some((t) => t.startsWith('Leave playlist'))).toBe(true);
    expect(items.some((t) => t.startsWith('Delete'))).toBe(false);
    expect(items.some((t) => t.startsWith('Generate cover art'))).toBe(false);
  });

  it('an editor changes the songs, not the playlist', () => {
    renderDetail('editor', 3);
    expect(screen.getByText('Add songs')).toBeInTheDocument();
    expect(screen.getAllByLabelText(/^Remove .* from this playlist$/)).toHaveLength(3);
    expect(screen.queryByText('Sync & download')).toBeNull();
    expect(screen.queryByLabelText('Playlist settings')).toBeNull();
  });

  it('the owner keeps everything and gets Share', () => {
    renderDetail('owner', 2);
    expect(screen.getByText('Your Playlist')).toBeInTheDocument();
    expect(screen.getByText('Sync & download')).toBeInTheDocument();
    expect(screen.getByLabelText('Playlist settings')).toBeInTheDocument();
    expect(screen.getByText('Share')).toBeInTheDocument();
    expect(moreItems().some((t) => t.startsWith('Delete playlist'))).toBe(true);
  });

  it('each song shows who added it, and the latest change', () => {
    renderDetail('viewer', 4);
    expect(screen.getByTitle('Added by kim')).toBeInTheDocument();
    expect(screen.getByTitle('Added by sam')).toBeInTheDocument();
    expect(screen.getByTitle('Added by someone who left')).toBeInTheDocument();
    expect(screen.getByText('sam added 3 songs')).toBeInTheDocument();
  });

  it('play carries the playlist, so its "don\'t count plays" switch is checked', async () => {
    renderDetail('viewer', 4);
    fireEvent.click(screen.getByLabelText('Play Road trip'));
    await waitFor(() => expect(playPlaylist).toHaveBeenCalled());
    expect((playPlaylist.mock.calls[0] as unknown[])[3]).toBe(9);
  });

  it('leaving asks first, then takes you off', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ success: true, left: true }),
    });
    vi.stubGlobal('fetch', fetchMock);
    window.showConfirmDialog = vi.fn(async () => true) as typeof window.showConfirmDialog;
    const on = renderDetail('viewer', 4);
    fireEvent.click(screen.getByLabelText('More actions'));
    fireEvent.click(screen.getByText('Leave playlist'));
    await waitFor(() => expect(on.onLeft).toHaveBeenCalled());
    expect(fetchMock.mock.calls[0][0]).toBe('/api/user-playlists/9/members/4');
    expect(fetchMock.mock.calls[0][1]).toMatchObject({ method: 'DELETE' });
  });
});

describe('the share sheet', () => {
  const payload = (over = {}) => ({
    success: true,
    me: 2,
    role: 'owner',
    refusal: null,
    owner: KIM,
    members: [SAM],
    activity: [],
    lists_profiles: true,
    candidates: [{ id: 5, name: 'bob' }],
    ...over,
  });

  function stub(...bodies: object[]) {
    const fetchMock = vi.fn();
    for (const body of bodies)
      fetchMock.mockResolvedValueOnce({ ok: true, json: async () => body });
    vi.stubGlobal('fetch', fetchMock);
    return fetchMock;
  }

  it('the owner adds someone from the list as a viewer', async () => {
    const fetchMock = stub(payload(), payload({ members: [SAM, { ...ANN, id: 5, name: 'bob' }] }));
    const onChanged = vi.fn();
    render(<ShareSheet playlistId={9} name="Road trip" onClose={vi.fn()} onChanged={onChanged} />);
    await screen.findByText('sam');
    fireEvent.change(screen.getByLabelText('Profile to add'), { target: { value: '5' } });
    fireEvent.change(screen.getByLabelText('What they can do'), { target: { value: 'viewer' } });
    fireEvent.click(screen.getByText('Add'));
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(fetchMock.mock.calls[1][0]).toBe('/api/user-playlists/9/members');
    expect(JSON.parse(fetchMock.mock.calls[1][1].body as string)).toEqual({
      profile_id: 5,
      role: 'viewer',
    });
  });

  it('the owner changes a role', async () => {
    const fetchMock = stub(payload(), payload({ members: [{ ...SAM, role: 'viewer' }] }));
    render(<ShareSheet playlistId={9} name="Road trip" onClose={vi.fn()} onChanged={vi.fn()} />);
    await screen.findByText('sam');
    fireEvent.change(screen.getByLabelText('What sam can do'), { target: { value: 'viewer' } });
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(fetchMock.mock.calls[1][0]).toBe('/api/user-playlists/9/members/3');
    expect(fetchMock.mock.calls[1][1]).toMatchObject({ method: 'PATCH' });
  });

  it('where the profile list is private, the owner types a name', async () => {
    const fetchMock = stub(payload({ lists_profiles: false, candidates: [] }), payload());
    render(<ShareSheet playlistId={9} name="Road trip" onClose={vi.fn()} onChanged={vi.fn()} />);
    const input = await screen.findByLabelText('Profile name');
    expect(screen.queryByLabelText('Profile to add')).toBeNull();
    fireEvent.change(input, { target: { value: 'bob' } });
    fireEvent.click(screen.getByText('Add'));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(JSON.parse(fetchMock.mock.calls[1][1].body as string)).toEqual({
      name: 'bob',
      role: 'editor',
    });
  });

  it('a member sees who has it and can leave, nothing to manage', async () => {
    stub(payload({ me: 3, role: 'editor', candidates: undefined, lists_profiles: undefined }));
    render(<ShareSheet playlistId={9} name="Road trip" onClose={vi.fn()} onChanged={vi.fn()} />);
    const row = (await screen.findByText(/sam/)).closest('div') as HTMLElement;
    expect(within(row.parentElement as HTMLElement).getByText('Leave')).toBeInTheDocument();
    expect(screen.queryByText('Add someone')).toBeNull();
    expect(screen.queryByLabelText('What sam can do')).toBeNull();
  });

  it("says why a playlist can't be shared", async () => {
    stub(payload({ refusal: 'Liked Songs is yours alone', members: [] }));
    render(<ShareSheet playlistId={9} name="Liked Songs" onClose={vi.fn()} onChanged={vi.fn()} />);
    expect(await screen.findByText('Liked Songs is yours alone')).toBeInTheDocument();
    expect(screen.queryByText('Add someone')).toBeNull();
  });
});

describe("don't count plays", () => {
  function sheet(over: Partial<MirroredPlaylistRow> = {}) {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) }));
    const onTogglePrivatePlays = vi.fn();
    render(
      <PlaylistSettingsSheet
        row={{ id: 7, name: 'Sleep', source: 'spotify', ...over }}
        name="Sleep"
        sourceLabel="Spotify"
        scheduleLabel="Not scheduled"
        onRename={vi.fn()}
        onToggleOrganize={vi.fn()}
        onTogglePrivatePlays={onTogglePrivatePlays}
        onSetSyncMode={vi.fn()}
        onDelete={vi.fn()}
        onClose={vi.fn()}
      />,
    );
    return onTogglePrivatePlays;
  }

  it('is a switch in the playlist settings, mirrors included', () => {
    const toggle = sheet();
    const sw = screen.getByLabelText("Don't count plays from this playlist");
    expect(sw).not.toBeChecked();
    fireEvent.click(sw);
    expect(toggle).toHaveBeenCalledWith(true);
  });

  it('shows what is saved', () => {
    sheet({ private_plays: true });
    expect(screen.getByLabelText("Don't count plays from this playlist")).toBeChecked();
  });

  it('every row played from the playlist says where it came from', () => {
    expect(withPlayContext([{ title: 'a' }, { title: 'b' }], 9)).toEqual([
      { title: 'a', play_context: { type: 'playlist', id: 9 } },
      { title: 'b', play_context: { type: 'playlist', id: 9 } },
    ]);
    expect(withPlayContext([{ title: 'a' }], undefined)).toEqual([{ title: 'a' }]);
  });
});

describe('the card line', () => {
  const NOW = Date.UTC(2026, 11, 2, 12);
  it('says who shared it with you and what you can do', () => {
    expect(
      cardWhen({ id: 1, my_role: 'viewer', owner_profile: { id: 2, name: 'kim' } }, true, NOW),
    ).toBe('Shared by kim · you can play');
    expect(cardWhen({ id: 1, my_role: 'editor', owner_profile: null }, true, NOW)).toBe(
      'Shared with you · you can edit',
    );
  });

  it('says how many have your playlist', () => {
    expect(cardWhen({ id: 1, member_count: 2, updated_at: '2026-12-02 11:00:00' }, true, NOW)).toBe(
      'Shared with 2 · Edited 1h ago',
    );
    expect(cardWhen({ id: 1, updated_at: '2026-12-02 11:00:00' }, true, NOW)).toBe('Edited 1h ago');
  });
});
