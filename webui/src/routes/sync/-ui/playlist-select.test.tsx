/** ticking several songs on a playlist's page, and what can be done with them */

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { MirroredPlaylistDetail } from '../-sync.api';

import { AddToPlaylistHost } from '../../../features/playlists/add-to-playlist';
import { MirroredDetailModal } from './mirrored-detail-modal';

const playPlaylist = vi.hoisted(() => vi.fn(async () => true));
vi.mock('../../../features/playlists/play-playlist', async (orig) => ({
  ...(await orig<typeof import('../../../features/playlists/play-playlist')>()),
  playPlaylist,
}));

const track = (n: number, more = {}) => ({
  id: 100 + n,
  position: n,
  track_name: `Song ${n}`,
  artist_name: 'Band',
  source_track_id: `k${n}`,
  ...more,
});
const MINE: MirroredPlaylistDetail = {
  name: 'Mix',
  source: 'soulsync',
  source_playlist_id: 'abc',
  tracks: [1, 2, 3, 4, 5].map((n) => track(n)),
};

const calls: { url: string; method: string; body: unknown }[] = [];
let answer: (url: string) => unknown = () => ({ success: true });
const toast = vi.fn();
const onRefresh = vi.fn();

beforeEach(() => {
  calls.length = 0;
  toast.mockClear();
  onRefresh.mockClear();
  playPlaylist.mockClear();
  window.showToast = toast as typeof window.showToast;
  answer = () => ({
    success: true,
    songs: [],
    counts: { removed: 2 },
    track_count: 3,
    undo: 'tok',
  });
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({
        url,
        method: init?.method ?? 'GET',
        body: init?.body ? JSON.parse(String(init.body)) : null,
      });
      return new Response(JSON.stringify(answer(url)));
    }),
  );
});
afterEach(() => vi.unstubAllGlobals());

function open(data: MirroredPlaylistDetail = MINE, editable = true) {
  return render(
    <>
      <MirroredDetailModal
        playlistId={7}
        data={data}
        now={Date.UTC(2026, 11, 22)}
        onClose={vi.fn()}
        onDelete={vi.fn()}
        onEditSource={vi.fn()}
        onRunPipeline={vi.fn()}
        onDiscover={vi.fn()}
        onRefresh={onRefresh}
        {...(editable ? { onRemoveTrack: vi.fn(), onReorder: vi.fn() } : {})}
      />
      <AddToPlaylistHost />
    </>,
  );
}
const box = (n: number) =>
  screen.getByRole<HTMLInputElement>('checkbox', { name: `Select Song ${n}` });
const bar = () => screen.getByRole('toolbar', { name: 'Selected songs' });
const press = (name: string) => fireEvent.click(within(bar()).getByRole('button', { name }));
const batches = () => calls.filter((c) => c.url.endsWith('/tracks/batch'));

describe('ticking songs on a playlist', () => {
  it('has a bar only while songs are ticked, and shift takes the ones between', () => {
    open();
    expect(screen.queryByRole('toolbar')).toBeNull();
    fireEvent.click(box(2));
    fireEvent.click(box(4), { shiftKey: true });
    expect(within(bar()).getByRole('status').textContent).toBe('3 selected');
    expect([1, 2, 3, 4, 5].map((n) => box(n).checked)).toEqual([false, true, true, true, false]);
    press('Select all');
    expect(within(bar()).getByRole('status').textContent).toBe('5 selected');
    press('Done');
    expect(screen.queryByRole('toolbar')).toBeNull();
    expect(box(2).checked).toBe(false);
  });

  it('Select turns a click on a row into a tick, its own buttons aside', () => {
    open();
    fireEvent.click(screen.getByText('Song 3'));
    expect(screen.queryByRole('toolbar')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Select' }));
    expect(within(bar()).getByRole('status').textContent).toBe('Pick songs');
    fireEvent.click(screen.getByText('Song 3'));
    expect(box(3).checked).toBe(true);
    fireEvent.click(screen.getByLabelText('Play from Song 1'));
    expect(box(1).checked).toBe(false);
  });

  it('takes them out in one go, with an undo in the toast', async () => {
    open();
    fireEvent.click(box(4));
    fireEvent.click(box(2));
    press('Remove');
    await waitFor(() => expect(onRefresh).toHaveBeenCalled());
    expect(batches()).toEqual([
      {
        url: '/api/user-playlists/7/tracks/batch',
        method: 'POST',
        body: {
          action: 'remove',
          songs: [
            { position: 2, key: 'k2' },
            { position: 4, key: 'k4' },
          ],
        },
      },
    ]);
    expect(toast).toHaveBeenCalledWith('Took out 2 songs', 'success', null, {
      action: expect.objectContaining({ label: 'Undo' }),
    });
    await waitFor(() => expect(screen.queryByRole('toolbar')).toBeNull());
    toast.mock.calls[0][3].action.run();
    await waitFor(() =>
      expect(calls.at(-1)).toEqual({
        url: '/api/user-playlists/undo',
        method: 'POST',
        body: { undo: 'tok' },
      }),
    );
  });

  it.each([
    ['To the top', 'top'],
    ['To the end', 'bottom'],
  ])('%s moves them', async (label, action) => {
    open();
    fireEvent.click(box(3));
    press(label);
    await waitFor(() => expect(batches()).toHaveLength(1));
    expect(batches()[0].body).toEqual({ action, songs: [{ position: 3, key: 'k3' }] });
  });

  it('copies them to a playlist picked from the list, and never offers this one', async () => {
    answer = (url) =>
      url.endsWith('/tracks/batch')
        ? {
            success: true,
            songs: [],
            counts: { copied: 1 },
            track_count: 5,
            undo: 'tok',
            to: { id: 9, name: 'Road trip', track_count: 4 },
          }
        : {
            success: true,
            playlists: [
              { id: 7, name: 'Mix', track_count: 5 },
              { id: 9, name: 'Road trip', track_count: 3 },
            ],
            membership: {},
          };
    open();
    fireEvent.click(box(1));
    press('Copy to…');
    const picker = await screen.findByRole('dialog', { name: 'Copy to playlist' });
    const other = await within(picker).findByText('Road trip');
    expect(within(picker).queryByText('Mix')).toBeNull();
    fireEvent.click(other);
    await waitFor(() => expect(batches()).toHaveLength(1));
    expect(batches()[0].body).toEqual({
      action: 'copy',
      songs: [{ position: 1, key: 'k1' }],
      to: 9,
    });
    expect(within(document.body).queryByText('Copy to playlist')).toBeNull();
  });

  it('plays and queues only the ticked ones, in the order shown', async () => {
    open();
    fireEvent.click(box(5));
    fireEvent.click(box(2));
    press('Add to queue');
    await waitFor(() => expect(playPlaylist).toHaveBeenCalledTimes(1));
    const [songs, name, mode, id] = playPlaylist.mock.calls[0] as unknown as [
      { track_name: string }[],
      string,
      string,
      number,
    ];
    expect(songs.map((t) => t.track_name)).toEqual(['Song 2', 'Song 5']);
    expect([name, mode, id]).toEqual(['Mix', 'queue', 7]);
  });

  it('a mirror gives copies and plays, and offers no edits', () => {
    open({ ...MINE, source: 'spotify' }, false);
    fireEvent.click(box(1));
    expect(
      within(bar())
        .getAllByRole('button')
        .map((b) => b.textContent),
    ).toEqual(['Select all', 'Play', 'Add to queue', 'Copy to…', 'Pick the right song', 'Done']);
  });

  it("a song hidden from this profile can't be ticked", () => {
    open({
      ...MINE,
      tracks: [track(1), track(2, { hidden: 'explicit', source_track_id: null })],
    });
    expect(screen.getAllByRole('checkbox')).toHaveLength(1);
    fireEvent.click(box(1));
    expect(within(bar()).getByRole('button', { name: 'Select none' })).toBeInTheDocument();
  });

  it('shows when songs were added, and nothing for one nobody kept a date for', () => {
    open({
      ...MINE,
      tracks: [track(1, { added_at: '2026-12-01 10:00:00' }), track(2, { added_at: null })],
    });
    expect(
      [...document.querySelectorAll('.mm-row .mm-row-added')].map((c) => c.textContent),
    ).toEqual(['Dec 1, 2026', '']);
  });

  it('has no Added column when no song has a date', () => {
    open();
    expect(document.querySelector('.mm-row-added')).toBeNull();
  });
});

describe('getting another copy of a song', () => {
  const songs = [track(1, { status: 'in_library' }), track(2, { status: 'missing' }), track(3)];
  const as = (isAdmin: boolean) => {
    window.getCurrentProfileContext = () => ({ profileId: 1, isAdmin }) as never;
  };
  afterEach(() => {
    delete window.getCurrentProfileContext;
  });

  it('is on every song that may have a file, for an admin', async () => {
    as(true);
    open({ ...MINE, tracks: songs });
    expect(screen.queryByRole('button', { name: 'Get another copy of Song 2' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Get another copy of Song 3' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Get another copy of Song 1' }));
    expect((await screen.findByRole('dialog', { name: 'Get another copy' })).textContent).toContain(
      '“Song 1” keeps its place',
    );
  });

  it('is with the ticked songs too, one at a time', async () => {
    as(true);
    open({ ...MINE, tracks: songs });
    fireEvent.click(box(1));
    fireEvent.click(box(3));
    expect(within(bar()).queryByRole('button', { name: 'Get another copy' })).toBeNull();
    fireEvent.click(box(3));
    press('Get another copy');
    expect(await screen.findByRole('dialog', { name: 'Get another copy' })).toBeTruthy();
  });

  it("isn't for anyone else", () => {
    as(false);
    open({ ...MINE, tracks: songs });
    fireEvent.click(box(1));
    expect(screen.queryByRole('button', { name: /^Get another copy/ })).toBeNull();
  });
});
