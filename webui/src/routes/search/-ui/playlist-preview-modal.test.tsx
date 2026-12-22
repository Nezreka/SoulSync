import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { SearchPlaylist } from '../-search.types';

import { PlaylistPreviewModal, previewTrackForDownload } from './playlist-preview-modal';

const mockFetchDeezerLinkPlaylist = vi.fn();
const mockPostMirrorPlaylist = vi.fn();
const mockFetchSpotifyPlaylistTracks = vi.fn();
const mockStreamSearchTrack = vi.fn();
vi.mock('../-search.actions', () => ({
  streamSearchTrack: (...args: unknown[]) => mockStreamSearchTrack(...args),
}));
const mockBuildMirrorPayload = vi.fn();

vi.mock('@/routes/sync/-sync.api', () => ({
  fetchDeezerLinkPlaylist: (...args: unknown[]) => mockFetchDeezerLinkPlaylist(...args),
  fetchSpotifyPlaylistTracks: (...args: unknown[]) => mockFetchSpotifyPlaylistTracks(...args),
  postMirrorPlaylist: (...args: unknown[]) => mockPostMirrorPlaylist(...args),
}));

vi.mock('@/routes/sync/-sync.import', () => ({
  buildMirrorPayload: (...args: unknown[]) => mockBuildMirrorPayload(...args),
}));

const mockKeepAsMine = vi.fn();
vi.mock('@/routes/sync/-sync.importer', () => ({
  keepAsMine: (...args: unknown[]) => mockKeepAsMine(...args),
}));

const samplePlaylist: SearchPlaylist = {
  id: '3155776842',
  name: 'Top Deezer Hits',
  creator: 'Deezer Editor',
  track_count: 2,
  image_url: 'https://e-cdns-images.dzcdn.net/images/playlist/cover.jpg',
  source: 'deezer',
  link: 'https://www.deezer.com/playlist/3155776842',
};

const sampleTracks = [
  {
    id: 1,
    name: 'Hit Track 1',
    artist: 'Artist One',
    album: 'Album One',
    cover: 'https://cover1.jpg',
    durationMs: 180000,
  },
  {
    id: 2,
    name: 'Hit Track 2',
    artist: 'Artist Two',
    album: 'Album Two',
    cover: 'https://cover2.jpg',
    durationMs: 200000,
  },
];

describe('PlaylistPreviewModal', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockFetchDeezerLinkPlaylist.mockResolvedValue({
      id: '3155776842',
      name: 'Top Deezer Hits',
      creator: 'Deezer Editor',
      tracks: sampleTracks,
    });
    mockBuildMirrorPayload.mockReturnValue({
      source: 'deezer',
      source_id: '3155776842',
      playlist_name: 'Top Deezer Hits',
    });
    mockPostMirrorPlaylist.mockResolvedValue({ success: true });
    window.showToast = vi.fn();
  });

  it('renders loading state initially and then displays tracks', async () => {
    render(<PlaylistPreviewModal playlist={samplePlaylist} onClose={vi.fn()} />);

    expect(screen.getByText('Top Deezer Hits')).toBeInTheDocument();
    expect(screen.getByText(/Deezer Editor/)).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByText('Hit Track 1')).toBeInTheDocument();
      expect(screen.getByText('Hit Track 2')).toBeInTheDocument();
    });

    expect(mockFetchDeezerLinkPlaylist).toHaveBeenCalledWith('3155776842');
  });

  it('adds it to My Playlists as your own, without mirroring it (#2921)', async () => {
    window.showToast = vi.fn();
    mockKeepAsMine.mockResolvedValue(12);
    render(<PlaylistPreviewModal playlist={samplePlaylist} onClose={() => {}} />);
    await screen.findByText('Hit Track 1');
    fireEvent.click(screen.getByRole('button', { name: '+ My Playlists' }));
    await screen.findByRole('button', { name: 'In My Playlists ✓' });
    expect(mockKeepAsMine).toHaveBeenCalledTimes(1);
    expect(mockPostMirrorPlaylist).not.toHaveBeenCalled();
  });

  it('mirrors playlist when "+ Mirrored" button is clicked', async () => {
    render(<PlaylistPreviewModal playlist={samplePlaylist} onClose={vi.fn()} />);

    await waitFor(() => {
      expect(screen.getByText('Hit Track 1')).toBeInTheDocument();
    });

    const addBtn = screen.getByRole('button', { name: /\+ Mirrored/i });
    expect(addBtn).not.toBeDisabled();

    fireEvent.click(addBtn);

    await waitFor(() => {
      expect(mockBuildMirrorPayload).toHaveBeenCalledWith(
        'deezer',
        '3155776842',
        'Top Deezer Hits',
        sampleTracks,
        expect.objectContaining({
          owner: 'Deezer Editor',
          image_url: samplePlaylist.image_url,
        }),
      );
      expect(mockPostMirrorPlaylist).toHaveBeenCalled();
      expect(screen.getByText('Added ✓')).toBeInTheDocument();
      expect(window.showToast).toHaveBeenCalledWith(
        expect.stringContaining('Added "Top Deezer Hits" to Playlists!'),
        'success',
      );
    });
  });

  it('closes when close button is clicked', async () => {
    const onClose = vi.fn();
    render(<PlaylistPreviewModal playlist={samplePlaylist} onClose={onClose} />);

    await waitFor(() => {
      expect(screen.getByText('Hit Track 1')).toBeInTheDocument();
    });

    const closeBtn = screen.getByRole('button', { name: 'Close' });
    fireEvent.click(closeBtn);

    expect(onClose).toHaveBeenCalled();
  });
});

afterEach(cleanup);

it('loads Spotify playlists from Spotify and never sends their IDs to Deezer', async () => {
  vi.clearAllMocks();
  mockFetchSpotifyPlaylistTracks.mockResolvedValue({
    tracks: [{ name: 'Spotify Song', artists: ['Artist'] }],
  });
  render(
    <PlaylistPreviewModal
      playlist={{ ...samplePlaylist, source: 'spotify', id: 'spotify-id' }}
      onClose={vi.fn()}
    />,
  );
  await screen.findByText('Spotify Song');
  expect(mockFetchSpotifyPlaylistTracks).toHaveBeenCalledWith('spotify-id');
  expect(mockFetchDeezerLinkPlaylist).not.toHaveBeenCalled();
});

it('streams real Deezer artist-array payloads through the search player', async () => {
  vi.clearAllMocks();
  mockFetchDeezerLinkPlaylist.mockResolvedValue({
    tracks: [
      {
        id: '1',
        name: 'Real Song',
        artists: ['Real Artist'],
        album: 'Real Album',
        duration_ms: 180000,
      },
    ],
  });
  render(<PlaylistPreviewModal playlist={samplePlaylist} onClose={vi.fn()} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Play Real Song' }));
  await waitFor(() =>
    expect(mockStreamSearchTrack).toHaveBeenCalledWith(
      expect.objectContaining({
        name: 'Real Song',
        artist: 'Real Artist',
        album: 'Real Album',
        duration_ms: 180000,
      }),
    ),
  );
});

// #2554: songs in the preview can be downloaded or wishlisted, picked or all
describe('getting songs from the preview', () => {
  const deezerSongs = [
    {
      id: '11',
      name: 'Christmas Canon',
      artists: ['Trans-Siberian Orchestra'],
      album: 'The Christmas Attic',
      album_cover_url: 'https://cover/a.jpg',
      duration_ms: 257000,
    },
    {
      id: '12',
      name: 'Carol of the Drum',
      artists: ['José Carreras'],
      album: 'Christmas',
      album_cover_url: '',
      duration_ms: 181000,
    },
  ];

  beforeEach(() => {
    vi.clearAllMocks();
    mockFetchDeezerLinkPlaylist.mockResolvedValue({ tracks: deezerSongs });
    window.openDownloadMissingModalForYouTube = vi.fn(async () => {});
  });

  it('ticked songs open the download dialog with only those, shaped for it', async () => {
    const onClose = vi.fn();
    render(<PlaylistPreviewModal playlist={samplePlaylist} onClose={onClose} />);
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Select Carol of the Drum' }));
    fireEvent.click(screen.getByRole('button', { name: 'Download selected (1)' }));

    const open = vi.mocked(window.openDownloadMissingModalForYouTube!);
    expect(open).toHaveBeenCalledTimes(1);
    const [virtualId, name, tracks] = open.mock.calls[0];
    expect(virtualId).toMatch(/^preview_deezer_3155776842_/);
    expect(name).toBe('Top Deezer Hits (1 selected)');
    expect(tracks).toEqual([
      {
        id: '12',
        name: 'Carol of the Drum',
        artists: ['José Carreras'],
        album: { name: 'Christmas', images: [] },
        duration_ms: 181000,
      },
    ]);
    expect(onClose).toHaveBeenCalled();
  });

  it('the header button takes every song', async () => {
    render(<PlaylistPreviewModal playlist={samplePlaylist} onClose={vi.fn()} />);
    await screen.findByText('Christmas Canon');
    fireEvent.click(screen.getByRole('button', { name: 'Download or wishlist' }));
    const [, name, tracks] = vi.mocked(window.openDownloadMissingModalForYouTube!).mock.calls[0];
    expect(name).toBe('Top Deezer Hits');
    expect((tracks as Array<{ album: unknown }>).map((t) => t.album)).toEqual([
      { name: 'The Christmas Attic', images: [{ url: 'https://cover/a.jpg' }] },
      { name: 'Christmas', images: [] },
    ]);
  });

  it('select all ticks every song, clear unticks them', async () => {
    render(<PlaylistPreviewModal playlist={samplePlaylist} onClose={vi.fn()} />);
    await screen.findByText('Christmas Canon');
    fireEvent.click(document.getElementById('preview-select-all')!);
    expect(screen.getByRole('button', { name: 'Download selected (2)' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Clear' }));
    expect(screen.queryByRole('button', { name: /Download selected/ })).toBeNull();
  });
});

describe('previewTrackForDownload', () => {
  it('keeps an album object as it is and names it', () => {
    expect(
      previewTrackForDownload({
        id: 3,
        title: 'Song',
        artists: [{ name: 'A' }],
        album: { id: 'al', title: 'Album' },
        duration_ms: 1000,
      }),
    ).toEqual({
      id: '3',
      name: 'Song',
      artists: ['A'],
      album: { id: 'al', title: 'Album', name: 'Album' },
      duration_ms: 1000,
    });
  });
});
