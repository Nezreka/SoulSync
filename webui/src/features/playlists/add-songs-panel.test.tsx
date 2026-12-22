import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AddSongsPanel } from './add-songs-panel';

const fetchEnhancedSearch = vi.hoisted(() => vi.fn());
vi.mock('@/routes/search/-search.api', () => ({ fetchEnhancedSearch }));
const streamSearchTrack = vi.hoisted(() => vi.fn());
vi.mock('@/routes/search/-search.actions', () => ({ streamSearchTrack }));

let posts: { url: string; body: unknown }[] = [];
let addReply: unknown = { success: true, added: 1, duplicates: [], track_count: 2 };
let suggestReply: unknown = { success: true, tracks: [], based_on: [] };
const RECENT = [
  { title: 'Played Song', artist: 'Recent Artist', image_url: '/r.jpg' },
  { title: 'Already Here', artist: 'In Playlist' },
];

beforeEach(() => {
  posts = [];
  addReply = { success: true, added: 1, duplicates: [], track_count: 2 };
  suggestReply = { success: true, tracks: [], based_on: [] };
  fetchEnhancedSearch.mockReset().mockResolvedValue({
    spotify_tracks: [
      { name: 'Found Song', artists: ['Search Artist'], album: 'Alb', duration_ms: 200000 },
    ],
  });
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === 'POST') {
        posts.push({ url, body: JSON.parse(init.body as string) });
        return new Response(JSON.stringify(addReply));
      }
      if (url.includes('/suggestions')) return new Response(JSON.stringify(suggestReply));
      return new Response(JSON.stringify({ success: true, tracks: RECENT }));
    }),
  );
  window.showToast = vi.fn();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function setup() {
  const props = {
    playlistId: 7,
    playlistName: 'Vibes',
    existing: [{ track_name: 'Already Here', artist_name: 'In Playlist' }],
    onAdded: vi.fn(),
    onClose: vi.fn(),
  };
  render(<AddSongsPanel {...props} />);
  return props;
}

describe('AddSongsPanel', () => {
  it('opens on your recent plays, with the box focused', async () => {
    setup();
    expect(screen.getByText('Let’s find something for Vibes')).toBeInTheDocument();
    expect(screen.getByLabelText('Search for songs')).toHaveFocus();
    expect(await screen.findByText('Played Song')).toBeInTheDocument();
    expect(screen.getByText('From your recent plays')).toBeInTheDocument();
  });

  it('the cover plays a sample without adding it (#1933)', async () => {
    const props = setup();
    fireEvent.change(screen.getByLabelText('Search for songs'), { target: { value: 'found' } });

    fireEvent.click(await screen.findByLabelText('Play a sample of Found Song'));

    expect(streamSearchTrack).toHaveBeenCalledWith({
      name: 'Found Song',
      artist: 'Search Artist',
      album: 'Alb',
      duration_ms: 200000,
    });
    expect(posts).toEqual([]);
    expect(props.onAdded).not.toHaveBeenCalled();
  });

  it('marks a song the playlist already has instead of offering it again', async () => {
    setup();
    expect(await screen.findByLabelText('Already Here is in this playlist')).toBeDisabled();
  });

  it('adds with one tap, says Added, and tells the playlist to refetch', async () => {
    const props = setup();
    fireEvent.click(await screen.findByLabelText('Add Played Song to this playlist'));
    await waitFor(() => expect(screen.getByText('Added')).toBeInTheDocument());
    expect(posts[0].url).toBe('/api/user-playlists/7/tracks');
    expect(posts[0].body).toMatchObject({
      tracks: [{ track_name: 'Played Song', artist_name: 'Recent Artist', image_url: '/r.jpg' }],
    });
    expect(props.onAdded).toHaveBeenCalledTimes(1);
  });

  it('a song the server says is already there reads as in the playlist, no refetch', async () => {
    addReply = { success: true, added: 0, duplicates: [{}], track_count: 1 };
    const props = setup();
    fireEvent.click(await screen.findByLabelText('Add Played Song to this playlist'));
    await waitFor(() => expect(screen.getAllByText('In playlist')).toHaveLength(2));
    expect(props.onAdded).not.toHaveBeenCalled();
  });

  it('searches every source after a pause, and shows the results', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    setup();
    fireEvent.change(screen.getByLabelText('Search for songs'), { target: { value: 'found' } });
    expect(fetchEnhancedSearch).not.toHaveBeenCalled();
    await act(async () => {
      vi.advanceTimersByTime(400);
    });
    expect(fetchEnhancedSearch).toHaveBeenCalledWith('found', 'auto', expect.any(AbortSignal));
    expect(await screen.findByText('Found Song')).toBeInTheDocument();
    expect(screen.getByText('Results')).toBeInTheDocument();
    vi.useRealTimers();
  });

  it('says so when a search finds nothing, or fails', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    fetchEnhancedSearch.mockResolvedValueOnce({ spotify_tracks: [] });
    setup();
    fireEvent.change(screen.getByLabelText('Search for songs'), { target: { value: 'zzz' } });
    await act(async () => {
      vi.advanceTimersByTime(400);
    });
    expect(await screen.findByText('Nothing found for “zzz”.')).toBeInTheDocument();
    fetchEnhancedSearch.mockRejectedValueOnce(new Error('down'));
    fireEvent.change(screen.getByLabelText('Search for songs'), { target: { value: 'yyy' } });
    await act(async () => {
      vi.advanceTimersByTime(400);
    });
    expect(
      await screen.findByText('The search didn’t come back. Try again in a moment.'),
    ).toBeInTheDocument();
    vi.useRealTimers();
  });

  it('a failed add puts the button back and says why', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) =>
        init?.method === 'POST'
          ? new Response(JSON.stringify({ error: 'nope' }), { status: 500 })
          : new Response(JSON.stringify({ success: true, tracks: RECENT })),
      ),
    );
    setup();
    fireEvent.click(await screen.findByLabelText('Add Played Song to this playlist'));
    await waitFor(() => expect(window.showToast).toHaveBeenCalledWith('nope', 'error'));
    expect(screen.getByLabelText('Add Played Song to this playlist')).not.toBeDisabled();
  });

  it('closes from its own button', () => {
    const props = setup();
    fireEvent.click(screen.getByLabelText('Close add songs'));
    expect(props.onClose).toHaveBeenCalled();
  });
});

// #2550: songs like the playlist's, in your library and out of it
describe('suggestions', () => {
  it('says when an empty playlist is suggested from what you play (#2726)', async () => {
    suggestReply = {
      success: true,
      based_on: ['Massive Attack'],
      from_listening: true,
      tracks: [{ track_name: 'La Femme', artist_name: 'Air', in_library: true, lib2_track_id: 4 }],
    };
    setup();
    await screen.findByLabelText('Suggested songs');
    expect(screen.getByText('Suggested from what you play')).toHaveAttribute(
      'title',
      'Based on Massive Attack',
    );
  });

  it('shows them above recent plays, says which you own, and adds one', async () => {
    suggestReply = {
      success: true,
      based_on: ['Massive Attack'],
      tracks: [
        { track_name: 'La Femme', artist_name: 'Air', in_library: true, lib2_track_id: 4 },
        {
          track_name: 'Kelly',
          artist_name: 'Air',
          in_library: false,
          source: 'spotify',
          source_id: 'sp9',
        },
        { track_name: 'Already Here', artist_name: 'In Playlist', in_library: true },
      ],
    };
    setup();
    const list = await screen.findByLabelText('Suggested songs');
    expect(screen.getByText('Suggested for this playlist')).toHaveAttribute(
      'title',
      'Based on Massive Attack',
    );
    expect(list).toHaveTextContent('La Femme');
    expect(list).toHaveTextContent('In your library');
    expect(list).not.toHaveTextContent('Already Here'); // the playlist has it
    fireEvent.click(screen.getByLabelText('Add Kelly to this playlist'));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toEqual({
      url: '/api/user-playlists/7/tracks',
      body: {
        tracks: [{ track_name: 'Kelly', artist_name: 'Air', source: 'spotify', source_id: 'sp9' }],
        allow_duplicates: false,
      },
    });
  });

  it('says why each one is there, and goes on when there are more', async () => {
    suggestReply = {
      success: true,
      based_on: ['Air'],
      more: true,
      tracks: [
        {
          track_name: 'Les Nuits',
          artist_name: 'Nightmares',
          in_library: true,
          reason: 'Sounds like Teardrop',
        },
        { track_name: 'Kelly', artist_name: 'Air', in_library: false, reason: 'More from Air' },
      ],
    };
    setup();
    const list = await screen.findByLabelText('Suggested songs');
    expect(list).toHaveTextContent('Sounds like Teardrop · In your library');
    expect(list).toHaveTextContent('More from Air');
    suggestReply = {
      success: true,
      based_on: ['Air'],
      more: false,
      tracks: [{ track_name: 'Destiny', artist_name: 'Zero 7', in_library: false }],
    };
    fireEvent.click(screen.getByRole('button', { name: 'More suggestions' }));
    await waitFor(() => expect(list).toHaveTextContent('Destiny'));
    expect(list).toHaveTextContent('Les Nuits');
    expect(screen.queryByRole('button', { name: 'More suggestions' })).toBeNull();
    fireEvent.click(screen.getByLabelText('Add Les Nuits to this playlist'));
    await waitFor(() => expect(posts).toHaveLength(1));
    // the reason is for you, not for the playlist
    expect(posts[0].body).toEqual({
      tracks: [{ track_name: 'Les Nuits', artist_name: 'Nightmares' }],
      allow_duplicates: false,
    });
  });

  it('a search hides them', async () => {
    suggestReply = {
      success: true,
      based_on: ['Air'],
      tracks: [{ track_name: 'La Femme', artist_name: 'Air', in_library: true }],
    };
    setup();
    await screen.findByLabelText('Suggested songs');
    fireEvent.change(screen.getByLabelText('Search for songs'), { target: { value: 'found' } });
    await waitFor(() => expect(screen.queryByLabelText('Suggested songs')).toBeNull());
  });
});
