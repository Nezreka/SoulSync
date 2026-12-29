/**
 * The Rotating row in a playlist's settings (#2039).
 *
 * The row is the only way in to a setting that deletes files, so the tests
 * pin where it is offered, that it shows what it will do, and that flipping
 * it only asks the tab (which owns the confirm).
 */

import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { MirroredPlaylistRow } from '../-sync.mirrored';

import { PlaylistSettingsSheet } from './playlist-settings-sheet';

const preview = {
  rotating: true,
  allowed: true,
  cleaner_enabled: true,
  maintenance_enabled: true,
  dry_run: true,
  rotation_grace: '1d',
  membership_known: true,
  downloads: 20,
  left: 14,
  removing: 9,
  kept: 5,
  kept_reasons: { played: 5 },
};

function stubPreview(body: object = preview) {
  const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => body });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function renderSheet(over: Partial<MirroredPlaylistRow> = {}, withRotating = true) {
  const onToggleRotating = vi.fn();
  const onToggleUncatalogued = vi.fn();
  const onToggleApart = vi.fn();
  const row: MirroredPlaylistRow = { id: 7, name: 'Mix', source: 'spotify', ...over };
  render(
    <PlaylistSettingsSheet
      row={row}
      name="Mix"
      sourceLabel="Spotify"
      scheduleLabel="Not scheduled"
      onRename={vi.fn()}
      onToggleOrganize={vi.fn()}
      onToggleRotating={withRotating ? onToggleRotating : undefined}
      onToggleApart={withRotating ? onToggleApart : undefined}
      onToggleUncatalogued={withRotating ? onToggleUncatalogued : undefined}
      onSetSyncMode={vi.fn()}
      onDelete={vi.fn()}
      onClose={vi.fn()}
    />,
  );
  return { onToggleRotating, onToggleUncatalogued, onToggleApart };
}

afterEach(() => vi.unstubAllGlobals());

describe('Keep out of the library', () => {
  const box = () => screen.getByLabelText('Keep out of the library') as HTMLInputElement;

  it('says what is kept apart, and only asks the tab', async () => {
    const fetchMock = stubPreview({ on: true, refused: null, songs: 12, bytes: 3 * 1024 ** 3 });
    const { onToggleApart } = renderSheet({ kept_apart: true });
    expect(box().checked).toBe(true);
    await waitFor(() =>
      expect(screen.getByTestId('apart-holds').textContent).toBe('12 songs kept apart, 3 GB'),
    );
    expect(fetchMock).toHaveBeenCalledWith('/api/mirrored-playlists/7/apart');
    fireEvent.click(box());
    expect(onToggleApart).toHaveBeenCalledWith(false);
  });

  it('is not for a request list, and one at a time with its own folder', () => {
    stubPreview();
    renderSheet({ is_request_list: true });
    expect(screen.queryByLabelText('Keep out of the library')).toBeNull();
    renderSheet({ organize_by_playlist: true });
    expect(box().disabled).toBe(true);
    expect(screen.getByText('Turn off “Organize by playlist” first')).toBeTruthy();
  });
});

describe('the Rotating row', () => {
  it('shows what has left and what will be removed', async () => {
    const fetchMock = stubPreview();
    renderSheet({ rotating: true });
    const toggle = screen.getByLabelText('Rotating') as HTMLInputElement;
    expect(toggle.checked).toBe(true);
    await waitFor(() =>
      expect(screen.getByTestId('rotation-summary').textContent).toBe(
        '14 downloaded songs have left · 9 will be removed · 5 kept (played)',
      ),
    );
    expect(fetchMock).toHaveBeenCalledWith('/api/mirrored-playlists/7/rotation');
    expect(screen.getByTestId('rotation-status').textContent).toMatch(/Dry run is on/);
    expect(screen.getByText('Cleaner settings').getAttribute('href')).toBe(
      '/tools?job=expired_download_cleaner',
    );
  });

  it('previews before it is on, with no status line', async () => {
    stubPreview({ ...preview, rotating: false });
    renderSheet({ rotating: false });
    expect((screen.getByLabelText('Rotating') as HTMLInputElement).checked).toBe(false);
    await waitFor(() =>
      expect(screen.getByTestId('rotation-summary').textContent).toContain('9 would be removed'),
    );
    expect(screen.queryByTestId('rotation-status')).toBeNull();
  });

  it('hands the flip to the tab and does not move on its own', () => {
    stubPreview();
    const { onToggleRotating } = renderSheet({ rotating: false });
    const toggle = screen.getByLabelText('Rotating') as HTMLInputElement;
    fireEvent.click(toggle);
    expect(onToggleRotating).toHaveBeenCalledWith(true);
    // the row drives it: a cancelled confirm leaves it off
    expect(toggle.checked).toBe(false);
  });

  it('still renders when the preview fails', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')));
    renderSheet({ rotating: true });
    expect(screen.getByLabelText('Rotating')).toBeTruthy();
    await Promise.resolve();
    expect(screen.queryByTestId('rotation-summary')).toBeNull();
  });

  it('is not offered on a request list', () => {
    const fetchMock = stubPreview();
    renderSheet({ is_request_list: true });
    expect(screen.queryByLabelText('Rotating')).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('is not offered on Liked Songs, but is on any other playlist of yours', () => {
    stubPreview();
    renderSheet({ source: 'soulsync', source_playlist_id: 'liked' });
    expect(screen.queryByLabelText('Rotating')).toBeNull();
  });

  it('is offered on a playlist you made', () => {
    stubPreview();
    renderSheet({ source: 'soulsync', source_playlist_id: 'mine-1' });
    expect(screen.getByLabelText('Rotating')).toBeTruthy();
  });

  it('is absent when the page gives it no handler', () => {
    stubPreview();
    renderSheet({}, false);
    expect(screen.queryByLabelText('Rotating')).toBeNull();
  });
});

describe('the Find uncatalogued tracks row (#2097)', () => {
  it("shows the playlist's setting and hands a flip to the tab", () => {
    stubPreview();
    const { onToggleUncatalogued } = renderSheet({ allow_uncatalogued: true });
    const toggle = screen.getByLabelText('Find uncatalogued tracks') as HTMLInputElement;
    expect(toggle.checked).toBe(true);
    fireEvent.click(toggle);
    expect(onToggleUncatalogued).toHaveBeenCalledWith(false);
  });

  it('is off unless the playlist turned it on, and absent without a handler', () => {
    stubPreview();
    renderSheet({});
    expect((screen.getByLabelText('Find uncatalogued tracks') as HTMLInputElement).checked).toBe(
      false,
    );
  });

  it('is not offered where nothing can set it', () => {
    stubPreview();
    renderSheet({}, false);
    expect(screen.queryByLabelText('Find uncatalogued tracks')).toBeNull();
  });
});

// #2281: restore the original cover from the playlist's settings
describe('the cover restore row', () => {
  function renderWithRestore(over: Partial<MirroredPlaylistRow>) {
    stubPreview();
    const onRestoreCover = vi.fn();
    render(
      <PlaylistSettingsSheet
        row={{ id: 7, name: 'Mix', source: 'spotify', ...over }}
        name="Mix"
        sourceLabel="Spotify"
        scheduleLabel="Daily"
        onRename={vi.fn()}
        onToggleOrganize={vi.fn()}
        onSetSyncMode={vi.fn()}
        onRestoreCover={onRestoreCover}
        onDelete={vi.fn()}
        onClose={vi.fn()}
      />,
    );
    return onRestoreCover;
  }

  it('uploads a photo of your own from Settings (#2280)', () => {
    stubPreview();
    const onUploadCover = vi.fn();
    render(
      <PlaylistSettingsSheet
        row={{ id: 7, name: 'Mix', source: 'spotify' }}
        name="Mix"
        sourceLabel="Spotify"
        scheduleLabel="Daily"
        onRename={vi.fn()}
        onToggleOrganize={vi.fn()}
        onSetSyncMode={vi.fn()}
        onUploadCover={onUploadCover}
        onDelete={vi.fn()}
        onClose={vi.fn()}
      />,
    );
    const file = new File(['x'], 'cover.png', { type: 'image/png' });
    fireEvent.change(screen.getByLabelText('Upload artwork'), { target: { files: [file] } });
    expect(onUploadCover).toHaveBeenCalledWith(file);
  });

  it('has no upload row when it is not offered', () => {
    renderWithRestore({ custom_cover: false });
    expect(screen.queryByLabelText('Upload artwork')).toBeNull();
  });

  it('is hidden while the playlist has its original cover', () => {
    renderWithRestore({ custom_cover: false, source_image_url: 'https://src/a.jpg' });
    expect(screen.queryByRole('button', { name: 'Restore original' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Remove cover' })).toBeNull();
  });

  it('restores the original when there is one', () => {
    const onRestore = renderWithRestore({
      custom_cover: true,
      source_image_url: 'https://src/a.jpg',
    });
    fireEvent.click(screen.getByRole('button', { name: 'Restore original' }));
    expect(onRestore).toHaveBeenCalledTimes(1);
  });

  it('removes the cover when the source never had one', () => {
    renderWithRestore({ custom_cover: true, source_image_url: null });
    expect(screen.getByRole('button', { name: 'Remove cover' })).toBeInTheDocument();
    expect(screen.getByText('Back to the collage of its songs')).toBeInTheDocument();
  });
});

// #2561: a My Playlist can keep what a music app changed on the server
describe('the keep changes made in your music apps row', () => {
  function renderEdits(over: Partial<MirroredPlaylistRow>) {
    stubPreview();
    const onToggleKeepServerEdits = vi.fn();
    render(
      <PlaylistSettingsSheet
        row={{ id: 7, name: 'Mine', source: 'soulsync', ...over }}
        name="Mine"
        sourceLabel="SoulSync"
        scheduleLabel="Daily"
        onRename={vi.fn()}
        onToggleOrganize={vi.fn()}
        onSetSyncMode={vi.fn()}
        onToggleKeepServerEdits={onToggleKeepServerEdits}
        onDelete={vi.fn()}
        onClose={vi.fn()}
      />,
    );
    return onToggleKeepServerEdits;
  }

  it('flips on your own playlist', () => {
    const toggle = renderEdits({ keep_server_edits: false });
    const box = screen.getByLabelText('Keep changes made in your music apps') as HTMLInputElement;
    expect(box.checked).toBe(false);
    fireEvent.click(box);
    expect(toggle).toHaveBeenCalledWith(true);
  });

  it('is not offered on a mirror or a request list', () => {
    renderEdits({ source: 'spotify' });
    expect(screen.queryByLabelText('Keep changes made in your music apps')).toBeNull();
  });
});

describe('the sync with all my playlists row', () => {
  function renderAuto(over: Partial<MirroredPlaylistRow>) {
    stubPreview();
    const onToggleAutoSync = vi.fn();
    render(
      <PlaylistSettingsSheet
        row={{ id: 9, name: 'Favorite Tracks', source: 'tidal', ...over }}
        name="Favorite Tracks"
        sourceLabel="Tidal"
        scheduleLabel="Daily"
        onRename={vi.fn()}
        onToggleOrganize={vi.fn()}
        onSetSyncMode={vi.fn()}
        onToggleAutoSync={onToggleAutoSync}
        onDelete={vi.fn()}
        onClose={vi.fn()}
      />,
    );
    return onToggleAutoSync;
  }

  it('says a mirror identify made is left out, and turns it on', () => {
    // a Favorite Tracks of 5000 went to a wishlist through "sync all"
    const toggle = renderAuto({ auto_sync: 0 });
    const box = screen.getByLabelText('Sync with all my playlists') as HTMLInputElement;
    expect(box.checked).toBe(false);
    expect(screen.getByText(/made when you identified the playlist/)).toBeTruthy();
    fireEvent.click(box);
    expect(toggle).toHaveBeenCalledWith(true);
  });

  it('is on for a mirror you made', () => {
    renderAuto({ auto_sync: 1 });
    expect((screen.getByLabelText('Sync with all my playlists') as HTMLInputElement).checked).toBe(
      true,
    );
  });
});

describe('the on your wishlist from this playlist row', () => {
  it('shows what its syncs added and takes it all off after asking', async () => {
    let left = 5000;
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      if (String(url).startsWith('/api/wishlist/from-playlist/9')) {
        if (init?.method === 'POST') {
          const removed = left;
          left = 0;
          return { ok: true, json: async () => ({ success: true, removed }) };
        }
        return { ok: true, json: async () => ({ success: true, count: left }) };
      }
      return { ok: true, json: async () => preview };
    });
    vi.stubGlobal('fetch', fetchMock);
    const confirm = vi.fn().mockResolvedValue(true);
    const toast = vi.fn();
    Object.assign(window, { showConfirmDialog: confirm, showToast: toast });
    render(
      <PlaylistSettingsSheet
        row={{ id: 9, name: 'Favorite Tracks', source: 'tidal' }}
        name="Favorite Tracks"
        sourceLabel="Tidal"
        scheduleLabel="Daily"
        onRename={vi.fn()}
        onToggleOrganize={vi.fn()}
        onSetSyncMode={vi.fn()}
        onDelete={vi.fn()}
        onClose={vi.fn()}
      />,
    );
    expect(await screen.findByText('5000 songs its syncs added, still waiting')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Remove them' }));
    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith('Removed 5000 songs from your wishlist', 'success'),
    );
    expect(confirm).toHaveBeenCalledOnce();
    await waitFor(() => expect(screen.queryByText(/its syncs added/)).toBeNull());
  });
});
