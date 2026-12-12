/**
 * #2506: a curated mirror. the switch lives in the mirror's settings (never
 * on a playlist of your own, those are always yours), "keep songs the source
 * drops" only shows once it's curated, and the add-songs panel can add a
 * song nobody's catalogue has, by its name.
 */

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { MirroredPlaylistRow } from '../-sync.mirrored';

import { AddSongsPanel } from '../../../features/playlists/add-songs-panel';
import { PlaylistSettingsSheet } from './playlist-settings-sheet';

vi.mock('@/routes/search/-search.api', () => ({ fetchEnhancedSearch: vi.fn() }));
vi.mock('@/routes/search/-search.actions', () => ({ streamSearchTrack: vi.fn() }));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function sheet(over: Partial<MirroredPlaylistRow>) {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) }));
  const onToggleCurated = vi.fn();
  const onToggleKeepRemoved = vi.fn();
  render(
    <PlaylistSettingsSheet
      row={{ id: 7, name: 'Mix', source: 'apple_music', ...over }}
      name="Mix"
      sourceLabel="Apple Music"
      scheduleLabel="Not scheduled"
      onRename={vi.fn()}
      onToggleOrganize={vi.fn()}
      onToggleCurated={onToggleCurated}
      onToggleKeepRemoved={onToggleKeepRemoved}
      onSetSyncMode={vi.fn()}
      onDelete={vi.fn()}
      onClose={vi.fn()}
    />,
  );
  return { onToggleCurated, onToggleKeepRemoved };
}

describe('curated mirror settings', () => {
  it('a mirror can be arranged yourself, and keep-removed shows once it is', () => {
    const { onToggleCurated } = sheet({ curated: false });
    expect(screen.queryByLabelText('Keep songs the source drops')).toBeNull();
    fireEvent.click(screen.getByLabelText('Arrange it yourself'));
    expect(onToggleCurated).toHaveBeenCalledWith(true);
  });

  it('keep-removed is offered on a curated mirror', () => {
    const { onToggleKeepRemoved } = sheet({ curated: true });
    fireEvent.click(screen.getByLabelText('Keep songs the source drops'));
    expect(onToggleKeepRemoved).toHaveBeenCalledWith(true);
  });

  it('is never offered on a playlist of your own', () => {
    sheet({ source: 'soulsync' });
    expect(screen.queryByLabelText('Arrange it yourself')).toBeNull();
  });
});

describe('adding a song by name', () => {
  it('posts the artist and title as a placeholder and tells the playlist to refetch', async () => {
    const posts: { url: string; body: unknown }[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        if (init?.method === 'POST') {
          posts.push({ url, body: JSON.parse(init.body as string) });
          return new Response(JSON.stringify({ success: true, added: 1, duplicates: [] }));
        }
        return new Response(JSON.stringify({ success: true, tracks: [] }));
      }),
    );
    window.showToast = vi.fn();
    const onAdded = vi.fn();
    render(
      <AddSongsPanel
        playlistId={7}
        playlistName="Mix"
        existing={[]}
        onAdded={onAdded}
        onClose={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByText('Can’t find it? Add it by name'));
    const add = screen.getByRole('button', { name: 'Add it' });
    expect(add).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Artist'), { target: { value: 'Gone Band' } });
    fireEvent.change(screen.getByLabelText('Title'), { target: { value: 'Lost Song' } });
    fireEvent.click(add);
    await waitFor(() => expect(onAdded).toHaveBeenCalledTimes(1));
    expect(posts[0].url).toBe('/api/user-playlists/7/tracks');
    expect(posts[0].body).toMatchObject({
      tracks: [{ track_name: 'Lost Song', artist_name: 'Gone Band' }],
    });
  });
});
