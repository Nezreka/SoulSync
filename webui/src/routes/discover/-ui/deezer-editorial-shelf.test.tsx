/**
 * The Deezer editorial shelf on Discover: genre row, playlist search, and a
 * card click that opens the playlist to look at first (#2555).
 * the api module is mocked; its own wire shapes are pinned in
 * -discover.deezer-editorial.test.ts.
 */

import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { DeezerEditorialPlaylist } from '../-discover.deezer-editorial';

import * as api from '../-discover.deezer-editorial';
import { DeezerEditorialShelf } from './deezer-editorial-shelf';

vi.mock('../-discover.deezer-editorial', () => ({
  fetchDeezerEditorial: vi.fn(),
  fetchDeezerEditorialGenres: vi.fn(),
  searchDeezerPlaylists: vi.fn(),
}));

const previewProps: Array<Record<string, unknown>> = [];
vi.mock('@/routes/search/-ui/playlist-preview-modal', () => ({
  PlaylistPreviewModal: ({
    playlist,
    onClose,
  }: {
    playlist: Record<string, unknown>;
    onClose: () => void;
  }) => {
    previewProps.push(playlist);
    return (
      <div role="dialog">
        {String(playlist.name)}
        <button type="button" onClick={onClose}>
          close preview
        </button>
      </div>
    );
  },
}));

function playlist(id: string, title: string, tracks = 50): DeezerEditorialPlaylist {
  return {
    id,
    title,
    creator: 'Deezer Editors',
    track_count: tracks,
    image_url: '',
    link: `https://www.deezer.com/playlist/${id}`,
    source: 'deezer',
  };
}

const TOP = [playlist('1', 'Top Worldwide'), playlist('2', 'Hits of the Moment')];
const ROCK = [playlist('9', 'Rock Classics')];

beforeEach(() => {
  vi.mocked(api.fetchDeezerEditorialGenres).mockResolvedValue([
    { id: 0, name: 'All' },
    { id: 152, name: 'Rock' },
  ]);
  vi.mocked(api.fetchDeezerEditorial).mockImplementation(async (genre: number) =>
    genre === 152 ? ROCK : TOP,
  );
  vi.mocked(api.searchDeezerPlaylists).mockResolvedValue([]);
});

afterEach(() => {
  vi.clearAllMocks();
  vi.useRealTimers();
});

describe('DeezerEditorialShelf', () => {
  it("opens on Deezer's everything chart", async () => {
    render(<DeezerEditorialShelf />);
    expect(await screen.findByText('Top Worldwide')).toBeInTheDocument();
    expect(api.fetchDeezerEditorial).toHaveBeenCalledWith(0);
    expect(screen.getByRole('tab', { name: 'All' })).toHaveAttribute('aria-selected', 'true');
  });

  it('switches the row when a genre is picked', async () => {
    render(<DeezerEditorialShelf />);
    await screen.findByText('Top Worldwide');

    fireEvent.click(screen.getByRole('tab', { name: 'Rock' }));

    expect(await screen.findByText('Rock Classics')).toBeInTheDocument();
    expect(screen.queryByText('Top Worldwide')).toBeNull();
    expect(screen.getByRole('tab', { name: 'Rock' })).toHaveAttribute('aria-selected', 'true');
  });

  it('searches once typing settles, not per keystroke', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.mocked(api.searchDeezerPlaylists).mockResolvedValue([playlist('7', 'Lo-fi Beats')]);
    render(<DeezerEditorialShelf />);
    await screen.findByText('Top Worldwide');

    const box = screen.getByRole('searchbox', { name: 'Search Deezer playlists' });
    // a typist's pause between keystrokes, shorter than the debounce
    fireEvent.change(box, { target: { value: 'lo' } });
    await act(async () => {
      vi.advanceTimersByTime(100);
    });
    fireEvent.change(box, { target: { value: 'lofi' } });
    await act(async () => {
      vi.advanceTimersByTime(400);
    });

    expect(await screen.findByText('Lo-fi Beats')).toBeInTheDocument();
    expect(api.searchDeezerPlaylists).toHaveBeenCalledTimes(1);
    expect(api.searchDeezerPlaylists).toHaveBeenCalledWith('lofi');
    // a search is not a genre: no tab claims to be selected
    expect(screen.getByRole('tab', { name: 'All' })).toHaveAttribute('aria-selected', 'false');
  });

  it('says so when a search finds nothing', async () => {
    render(<DeezerEditorialShelf />);
    await screen.findByText('Top Worldwide');
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'zzzz' } });
    expect(await screen.findByText(/No Deezer playlists match “zzzz”/)).toBeInTheDocument();
  });

  it('says when Deezer could not be reached', async () => {
    vi.mocked(api.fetchDeezerEditorial).mockResolvedValue([]);
    render(<DeezerEditorialShelf />);
    expect(await screen.findByText('Could not reach Deezer just now.')).toBeInTheDocument();
  });

  // #2555: it used to start adding the playlist straight away, unseen
  it('a card click opens the playlist to look at first', async () => {
    render(<DeezerEditorialShelf />);
    const card = await screen.findByRole('button', { name: /Top Worldwide by Deezer Editors/ });

    fireEvent.click(card);
    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveTextContent('Top Worldwide');
    expect(previewProps.at(-1)).toMatchObject({ id: '1', name: 'Top Worldwide', source: 'deezer' });

    fireEvent.click(screen.getByRole('button', { name: 'close preview' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  });
});
