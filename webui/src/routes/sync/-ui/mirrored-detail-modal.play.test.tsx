/**
 * the playlist detail modal, round two: play / shuffle / queue, sort, add
 * songs, copy a mirror to My Playlists, and the Liked Songs cover.
 */

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { MirroredTrack } from '../-sync.mirrored';

import { MirroredDetailModal, sortedOrder, sortTracks, TRACK_SORTS } from './mirrored-detail-modal';
import { undoOrder } from '../../../features/playlists/user-playlists';
import { LikedArt } from './playlist-art';

const playPlaylist = vi.hoisted(() => vi.fn(async () => true));
vi.mock('../../../features/playlists/play-playlist', () => ({ playPlaylist }));

// the panel has its own tests; here it only matters that it opens and with what
const panelProps = vi.hoisted(() => [] as Record<string, unknown>[]);
vi.mock('../../../features/playlists/add-songs-panel', () => ({
  AddSongsPanel: (props: Record<string, unknown>) => {
    panelProps.push(props);
    return <div data-testid="add-songs-panel" />;
  },
}));

afterEach(() => {
  playPlaylist.mockClear();
  panelProps.length = 0;
});

const TRACKS: MirroredTrack[] = [
  {
    position: 1,
    track_name: 'Charlie',
    artist_name: 'B',
    album_name: 'Z',
    duration_ms: 200000,
    added_at: '2026-01-02 00:00:00',
  },
  {
    position: 2,
    track_name: 'alpha',
    artist_name: 'C',
    album_name: 'X',
    duration_ms: 100000,
    added_at: null,
  },
  {
    position: 3,
    track_name: 'Bravo',
    artist_name: 'A',
    album_name: 'Y',
    duration_ms: 300000,
    added_at: '2026-03-01 00:00:00',
  },
];

function renderModal(data: Record<string, unknown>, on: Record<string, unknown> = {}) {
  const handlers = {
    onClose: vi.fn(),
    onDelete: vi.fn(),
    onEditSource: vi.fn(),
    onRunPipeline: vi.fn(),
    onDiscover: vi.fn(),
    onRefresh: vi.fn(),
    ...on,
  };
  render(<MirroredDetailModal playlistId={3} data={data as never} now={0} {...handlers} />);
  return handlers;
}

const MINE = { name: 'Late night', source: 'soulsync', tracks: TRACKS };
const EDITS = { onRemoveTrack: vi.fn(), onReorder: vi.fn() };
const titles = () => [...document.querySelectorAll('.mm-row-title')].map((e) => e.textContent);

describe('play, shuffle, queue', () => {
  it.each([
    ['Play Late night', 'play'],
    ['Shuffle play', 'shuffle'],
    ['Add to queue', 'queue'],
  ])('%s hands the playlist over as %s', async (label, mode) => {
    renderModal(MINE, EDITS);
    fireEvent.click(screen.getByLabelText(label));
    await waitFor(() => expect(playPlaylist).toHaveBeenCalledTimes(1));
    const [tracks, name, how] = playPlaylist.mock.calls[0] as unknown as [
      MirroredTrack[],
      string,
      string,
    ];
    expect(tracks.map((t) => t.track_name)).toEqual(['Charlie', 'alpha', 'Bravo']);
    expect(name).toBe('Late night');
    expect(how).toBe(mode);
  });

  it('a mirror plays too, not only your own', () => {
    renderModal({ name: 'Radar', source: 'spotify', tracks: TRACKS });
    expect(screen.getByLabelText('Play Radar')).not.toBeDisabled();
  });

  it('a sorted view plays in the order you see', async () => {
    renderModal(MINE, EDITS);
    fireEvent.change(screen.getByLabelText('Sort tracks'), { target: { value: 'title' } });
    fireEvent.click(screen.getByLabelText('Play Late night'));
    await waitFor(() => expect(playPlaylist).toHaveBeenCalled());
    const [tracks] = playPlaylist.mock.calls[0] as unknown as [MirroredTrack[]];
    expect(tracks.map((t) => t.track_name)).toEqual(['alpha', 'Bravo', 'Charlie']);
  });

  it('nothing to play, nothing to press', () => {
    renderModal({ name: 'Empty', source: 'spotify', tracks: [] });
    expect(screen.getByLabelText('Play Empty')).toBeDisabled();
    expect(screen.getByLabelText('Shuffle play')).toBeDisabled();
  });
});

describe('sort', () => {
  it('re-orders the rows and stops the drag while sorted', () => {
    renderModal(MINE, EDITS);
    expect(titles()).toEqual(['Charlie', 'alpha', 'Bravo']);
    expect(document.querySelector('.mm-row')).toHaveAttribute('draggable', 'true');
    fireEvent.change(screen.getByLabelText('Sort tracks'), { target: { value: 'artist' } });
    expect(titles()).toEqual(['Bravo', 'Charlie', 'alpha']);
    expect(document.querySelector('.mm-row')).not.toHaveAttribute('draggable');
    expect(screen.getByText('Back to custom order to drag tracks around')).toBeInTheDocument();
  });

  it('#2511: reopening the playlist keeps the last sort', () => {
    renderModal(MINE, EDITS);
    fireEvent.change(screen.getByLabelText('Sort tracks'), { target: { value: 'artist' } });
    cleanup();
    renderModal(MINE, EDITS);
    expect(screen.getByLabelText('Sort tracks')).toHaveValue('artist');
    expect(titles()).toEqual(['Bravo', 'Charlie', 'alpha']);
  });

  it('#2511: a kept filter with nothing left in it is dropped, never an empty list', () => {
    // a filter kept from before, for a status no row has any more
    window.sessionStorage.setItem('soulsync.mirrored.filter.3', 'missing');
    renderModal(MINE, EDITS);
    expect(titles()).toEqual(['Charlie', 'alpha', 'Bravo']);
    expect(window.sessionStorage.getItem('soulsync.mirrored.filter.3')).toBeNull();
  });

  it('remove still takes the right track out of a sorted view', () => {
    const onRemoveTrack = vi.fn();
    renderModal(MINE, { ...EDITS, onRemoveTrack });
    fireEvent.change(screen.getByLabelText('Sort tracks'), { target: { value: 'title' } });
    // alpha is shown first but sits at position 2
    fireEvent.click(screen.getByLabelText('Remove alpha from this playlist'));
    expect(onRemoveTrack).toHaveBeenCalledWith(2);
  });

  it('#2374: a sorted view saves as the playlist order', () => {
    const onReorder = vi.fn();
    renderModal(MINE, { ...EDITS, onReorder });
    fireEvent.change(screen.getByLabelText('Sort tracks'), { target: { value: 'title' } });
    fireEvent.click(screen.getByText('Save as playlist order'));
    // alpha sits at 2, Bravo at 3, Charlie at 1
    expect(onReorder).toHaveBeenCalledWith([2, 3, 1]);
    expect(screen.getByLabelText('Sort tracks')).toHaveValue('custom');
  });

  it('#2374: a mirror has nothing to save', () => {
    renderModal({ name: 'Radar', source: 'spotify', tracks: TRACKS }, EDITS);
    fireEvent.change(screen.getByLabelText('Sort tracks'), { target: { value: 'title' } });
    expect(screen.queryByText('Save as playlist order')).toBeNull();
  });

  it('#2374: shuffled holds still for one seed and keeps every track once', () => {
    const a = sortTracks(TRACKS, 'shuffle', 42).map((t) => t.track_name);
    expect(sortTracks(TRACKS, 'shuffle', 42).map((t) => t.track_name)).toEqual(a);
    const byText = (x?: string, y?: string) => String(x).localeCompare(String(y));
    expect([...a].sort(byText)).toEqual(TRACKS.map((t) => t.track_name).sort(byText));
    expect([...sortedOrder(TRACKS, 'shuffle', 7)].sort((x, y) => x - y)).toEqual([1, 2, 3]);
  });

  it('Liked Songs opens newest first', () => {
    renderModal({ ...MINE, name: 'Liked Songs', source_playlist_id: 'liked' }, EDITS);
    expect(screen.getByLabelText('Sort tracks')).toHaveValue('added');
    expect(titles()).toEqual(['Bravo', 'Charlie', 'alpha']);
  });

  it('sortTracks: date added is newest first, undated rows last in their own order', () => {
    expect(sortTracks(TRACKS, 'added').map((t) => t.track_name)).toEqual([
      'Bravo',
      'Charlie',
      'alpha',
    ]);
    expect(sortTracks(TRACKS, 'duration').map((t) => t.track_name)).toEqual([
      'alpha',
      'Charlie',
      'Bravo',
    ]);
    expect(sortTracks(TRACKS, 'album').map((t) => t.track_name)).toEqual([
      'alpha',
      'Bravo',
      'Charlie',
    ]);
    // custom is the playlist's own order, on a copy
    const custom = sortTracks(TRACKS, 'custom');
    expect(custom).toEqual(TRACKS);
    expect(custom).not.toBe(TRACKS);
  });

  it('TRACK_SORTS offers every sort, custom first', () => {
    expect(TRACK_SORTS.map((o) => o.value)).toEqual([
      'custom',
      'added',
      'title',
      'artist',
      'album',
      'duration',
      'flow',
      'shuffle',
    ]);
  });
});

describe('by sound', () => {
  const answer = { success: true, order: [1, 3, 2], analysed: 3, total: 3, changed: true };
  const stub = (body: unknown, status = 200) =>
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify(body), { status })),
    );
  afterEach(() => {
    vi.unstubAllGlobals();
    delete window.showToast;
  });
  const pick = () =>
    fireEvent.change(screen.getByLabelText('Sort tracks'), { target: { value: 'flow' } });

  it('shows and plays the order the server worked out', async () => {
    stub(answer);
    renderModal({ name: 'Radar', source: 'spotify', tracks: TRACKS });
    pick();
    expect(screen.getByRole('status')).toHaveTextContent('Working out the best order…');
    await waitFor(() => expect(titles()).toEqual(['Charlie', 'Bravo', 'alpha']));
    expect(vi.mocked(fetch).mock.calls[0][0]).toBe('/api/mirrored-playlists/3/flow-order');
    expect(screen.getByRole('status')).toHaveTextContent('Each song leads into the next');
  });

  it('saves as the playlist order, and undo puts the old one back', async () => {
    stub(answer);
    const showToast = vi.fn();
    window.showToast = showToast;
    const onReorder = vi.fn(async () => true);
    renderModal(MINE, { ...EDITS, onReorder });
    pick();
    // nothing to save until there's an order
    expect(screen.queryByText('Save as playlist order')).toBeNull();
    fireEvent.click(await screen.findByText('Save as playlist order'));
    expect(onReorder).toHaveBeenCalledWith([1, 3, 2]);
    await waitFor(() => expect(showToast).toHaveBeenCalled());
    showToast.mock.calls[0][3].action.run();
    expect(onReorder).toHaveBeenLastCalledWith([1, 3, 2]);
    expect(screen.getByLabelText('Sort tracks')).toHaveValue('custom');
  });

  it('says nothing was saved when it wasn’t', async () => {
    stub(answer);
    const showToast = vi.fn();
    window.showToast = showToast;
    const onReorder = vi.fn(async () => false);
    renderModal(MINE, { ...EDITS, onReorder });
    pick();
    fireEvent.click(await screen.findByText('Save as playlist order'));
    await waitFor(() => expect(onReorder).toHaveBeenCalled());
    expect(showToast).not.toHaveBeenCalled();
  });

  it('keeps the playlist’s own order when there is no answer', async () => {
    stub({ error: 'nope' }, 500);
    renderModal(MINE, EDITS);
    pick();
    expect(await screen.findByText(/Couldn’t work out an order/)).toBeInTheDocument();
    expect(titles()).toEqual(['Charlie', 'alpha', 'Bravo']);
    expect(screen.queryByText('Save as playlist order')).toBeNull();
  });

  it('an order for another version of the list places nothing', () => {
    expect(sortTracks(TRACKS, 'flow', 1, [2, 1])).toEqual(TRACKS);
    expect(sortTracks(TRACKS, 'flow', 1, [1, 2, 9])).toEqual(TRACKS);
    expect(sortTracks(TRACKS, 'flow')).toEqual(TRACKS);
  });

  it('undoOrder is the way back', () => {
    const order = [3, 1, 4, 2];
    const now = order.map((p) => 'abcd'[p - 1]);
    expect(undoOrder(order).map((p) => now[p - 1])).toEqual(['a', 'b', 'c', 'd']);
  });
});

describe('add songs', () => {
  it('is yours only, and opens the panel for this playlist', () => {
    const onRefresh = vi.fn();
    renderModal(MINE, { ...EDITS, onRefresh });
    fireEvent.click(screen.getByRole('button', { name: 'Add songs' }));
    expect(screen.getByTestId('add-songs-panel')).toBeInTheDocument();
    const props = panelProps[panelProps.length - 1];
    expect(props.playlistId).toBe(3);
    expect(props.playlistName).toBe('Late night');
    expect(props.existing).toEqual(TRACKS);
    expect(props.onAdded).toBe(onRefresh);
  });

  it('a mirror has no Add songs: its tracks are its source’s', () => {
    renderModal({ name: 'Radar', source: 'spotify', tracks: TRACKS });
    expect(screen.queryByRole('button', { name: 'Add songs' })).toBeNull();
  });
});

describe('copy to My Playlists', () => {
  it('a mirror offers it, and says so while it runs', async () => {
    let finish: () => void = () => {};
    const onMakeMine = vi.fn(() => new Promise<void>((r) => (finish = r)));
    renderModal({ name: 'Radar', source: 'spotify', tracks: TRACKS }, { onMakeMine });
    fireEvent.click(screen.getByLabelText('More actions'));
    fireEvent.click(screen.getByRole('menuitem', { name: /Copy to My Playlists/ }));
    expect(onMakeMine).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByLabelText('More actions'));
    expect(screen.getByRole('menuitem', { name: /Copying…/ })).toBeDisabled();
    finish();
    await waitFor(() =>
      expect(screen.getByRole('menuitem', { name: /Copy to My Playlists/ })).not.toBeDisabled(),
    );
  });

  it('your own playlist does not', () => {
    renderModal(MINE, { ...EDITS, onMakeMine: vi.fn() });
    fireEvent.click(screen.getByLabelText('More actions'));
    expect(screen.queryByText('Copy to My Playlists')).toBeNull();
  });
});

describe('Liked Songs', () => {
  it('wears the heart cover until you give it one of your own', () => {
    renderModal({ ...MINE, name: 'Liked Songs', source_playlist_id: 'liked' }, EDITS);
    expect(document.querySelector('.mm-cover-liked .playlist-liked-art')).not.toBeNull();
  });

  it('LikedArt is decorative', () => {
    const { container } = render(<LikedArt />);
    expect(container.querySelector('.playlist-liked-art')).toHaveAttribute('aria-hidden', 'true');
  });
});

describe('play from a row', () => {
  it('plays from that song on, in the order shown', async () => {
    renderModal(MINE, EDITS);
    fireEvent.click(screen.getByLabelText('Play from alpha'));
    await waitFor(() => expect(playPlaylist).toHaveBeenCalled());
    const [tracks, , mode] = playPlaylist.mock.calls[0] as unknown as [
      MirroredTrack[],
      string,
      string,
    ];
    expect(tracks.map((t) => t.track_name)).toEqual(['alpha', 'Bravo']);
    expect(mode).toBe('play');
  });
});
