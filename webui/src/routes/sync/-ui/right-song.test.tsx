/** putting a wrong song right on the playlist's own page. it took three menus:
 *  the server playlists, their compare view, its search (reddit, Dec 2026) */

import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { MirroredPlaylistDetail } from '../-sync.api';

import { MirroredDetailModal } from './mirrored-detail-modal';

const track = (n: number, more = {}) => ({
  id: 100 + n,
  position: n,
  track_name: `Song ${n}`,
  artist_name: 'Band',
  source_track_id: `k${n}`,
  status: 'in_library' as const,
  ...more,
});
const MIX: MirroredPlaylistDetail = {
  name: 'Hot Hits',
  source: 'spotify_public',
  server_type: 'plex',
  tracks: [
    track(1),
    track(2, { server_placement: 'not_on_server' as const }),
    track(3, { status: 'missing' as const }),
    track(4, { source_track_id: null, status: 'missing' as const }),
  ],
};
const FOUND = { id: 598236, title: 'Go Easy', artist_name: 'Dua Lipa', album_title: 'GTA VI' };

const posts: { url: string; body: unknown }[] = [];
let saved: unknown = { success: true };
const toast = vi.fn();
const onRefresh = vi.fn();
const onSyncOnly = vi.fn();

beforeEach(() => {
  posts.length = 0;
  saved = { success: true };
  for (const fn of [toast, onRefresh, onSyncOnly]) fn.mockClear();
  window.showToast = toast as typeof window.showToast;
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === 'POST') posts.push({ url, body: JSON.parse(String(init.body)) });
      return new Response(
        JSON.stringify(
          String(url).includes('search-tracks') ? { success: true, tracks: [FOUND] } : saved,
        ),
      );
    }),
  );
});
afterEach(() => vi.unstubAllGlobals());

function open(more = {}) {
  render(
    <MirroredDetailModal
      playlistId={7}
      data={{ ...MIX, ...more }}
      now={Date.UTC(2026, 11, 25)}
      onClose={vi.fn()}
      onDelete={vi.fn()}
      onEditSource={vi.fn()}
      onRunPipeline={vi.fn()}
      onSyncOnly={onSyncOnly}
      onDiscover={vi.fn()}
      onRefresh={onRefresh}
    />,
  );
}
const button = (name: string | RegExp) => screen.getByRole('button', { name });
const pickIt = async () => fireEvent.click(await screen.findByText('Go Easy'));

describe('the right song, from the row', () => {
  it('opens on "Not on Plex yet", saves the pick on that song and offers the sync', async () => {
    open();
    fireEvent.click(button('Not on Plex yet'));
    expect(screen.getByText('Pick the right song')).toBeTruthy();
    expect(screen.getByDisplayValue('Song 2')).toBeTruthy();
    await pickIt();

    await waitFor(() => expect(onRefresh).toHaveBeenCalledTimes(1));
    expect(posts).toEqual([
      {
        url: '/api/mirrored-playlists/7/presync/match',
        body: { mirror_track_id: 102, track_id: '598236', track_title: 'Go Easy' },
      },
    ]);
    expect(screen.queryByText('Pick the right song')).toBeNull();
    const { action } = toast.mock.calls[0][3];
    expect(action.label).toBe('Sync now');
    action.run();
    expect(onSyncOnly).toHaveBeenCalledTimes(1);
  });

  it('is on every song: a wrong one can look fine', () => {
    open();
    fireEvent.click(button('Pick the right song for Song 1'));
    expect(screen.getByDisplayValue('Song 1')).toBeTruthy();
  });

  it('keeps the search open when it was not saved', async () => {
    saved = { success: false, error: 'Playlist not found' };
    open();
    fireEvent.click(button('Not downloaded'));
    await pickIt();
    await waitFor(() => expect(toast).toHaveBeenCalledWith('Playlist not found', 'error'));
    expect(screen.getByText('Pick the right song')).toBeTruthy();
    expect(onRefresh).not.toHaveBeenCalled();
  });

  it('is reached from Select on a phone, with one song ticked', () => {
    open();
    fireEvent.click(screen.getByRole('checkbox', { name: /Song 1$/ }));
    fireEvent.click(button('Pick the right song'));
    expect(screen.getByDisplayValue('Song 1')).toBeTruthy();
  });

  it('a song without an id of its own only says how it stands', () => {
    open();
    expect(screen.queryByRole('button', { name: 'Pick the right song for Song 4' })).toBeNull();
    // Song 3's word is a button, Song 4's is text
    expect(screen.getAllByText('Not downloaded')).toHaveLength(2);
    expect(screen.getAllByRole('button', { name: 'Not downloaded' })).toHaveLength(1);
  });

  it("somebody else's playlist can't be changed", () => {
    open({ my_role: 'viewer' });
    expect(screen.getByText('Not on Plex yet').tagName).toBe('SPAN');
    expect(screen.queryByRole('button', { name: /Pick the right song/ })).toBeNull();
  });
});
