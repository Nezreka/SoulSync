import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { LibraryAlbumHit, LibraryHits } from '../-search.library';
import type { LibrarySong } from '../../library/-library-v2.songs';

import { LibrarySection } from './library-section';
import { EMPTY_OWNERSHIP, SearchResults } from './search-results';

const albums = (n: number): LibraryAlbumHit[] =>
  Array.from({ length: n }, (_, i) => ({
    id: i + 1,
    title: `Album ${i + 1}`,
    album_type: 'album',
    year: 1990 + i,
    image_url: `/api/library/v2/artwork/album/${i + 1}`,
    remote_image_url: `https://cdn/${i + 1}.jpg`,
    artist_id: 7,
    artist_name: 'Radiohead',
    track_count: 10,
    tracks_present: i === 0 ? 4 : 10,
  }));

const songs = (n: number): LibrarySong[] =>
  Array.from({ length: n }, (_, i) => ({
    id: i + 1,
    track_id: i + 1,
    file_ids: [i + 1],
    title: `Song ${i + 1}`,
    artist_name: 'Radiohead',
    artist_id: 7,
    album_id: 1,
    album_title: 'Album 1',
    duration: 200_000,
    format: 'FLAC',
    file_path: `/m/${i + 1}.flac`,
    play_count: 0,
    copies: 1,
  }));

const show = (hits: LibraryHits, props: Partial<Parameters<typeof LibrarySection>[0]> = {}) =>
  render(<LibrarySection hits={hits} all query="radiohead" {...props} />);

afterEach(() => {
  cleanup();
  delete window.playTrackList;
});

describe('In your library', () => {
  it('is not there when you own nothing that matches', () => {
    show({ albums: [], songs: [] });
    expect(document.getElementById('enh-library-section')).toBeNull();
  });

  it('shows four of each and offers the rest', () => {
    const onShowAll = vi.fn();
    show({ albums: albums(6), songs: songs(9) }, { onShowAll });
    expect(
      within(screen.getByRole('list', { name: 'Your albums' })).getAllByRole('listitem'),
    ).toHaveLength(4);
    expect(
      within(screen.getByRole('list', { name: 'Your songs' })).getAllByRole('listitem'),
    ).toHaveLength(4);
    fireEvent.click(screen.getByRole('button', { name: 'Show all 15' }));
    expect(onShowAll).toHaveBeenCalledTimes(1);
  });

  it('lists everything on its own pill, and links on when the server stopped at the cap', () => {
    show({ albums: albums(24), songs: songs(12) }, { all: false });
    expect(screen.getAllByRole('listitem')).toHaveLength(36);
    expect(screen.queryByRole('button', { name: /Show all/ })).toBeNull();
    expect(screen.getByRole('link', { name: 'More albums in your library' })).toHaveAttribute(
      'href',
      '/library?section=albums&q=radiohead',
    );
    expect(screen.queryByRole('link', { name: 'More songs in your library' })).toBeNull();
  });

  it('opens the album and the artist in the library, and says what is missing', () => {
    show({ albums: albums(2), songs: [] });
    const [part, whole] = screen.getAllByRole('listitem');
    expect(within(part).getByRole('link', { name: 'Album 1' })).toHaveAttribute(
      'href',
      '/library?album=1',
    );
    expect(within(part).getByRole('link', { name: 'Radiohead' }).getAttribute('href')).toContain(
      '/library?artist=7',
    );
    expect(part.textContent).toContain('4 of 10 tracks');
    expect(whole.textContent).toContain('10 tracks');
    expect(whole.textContent).not.toContain(' of ');
  });

  it('plays a song from its cover or its name', () => {
    window.playTrackList = vi.fn();
    show({ albums: [], songs: songs(1) });
    fireEvent.click(screen.getByRole('button', { name: 'Play Song 1' }));
    fireEvent.click(screen.getByRole('button', { name: 'Song 1' }));
    expect(window.playTrackList).toHaveBeenCalledTimes(2);
  });

  it('uses the source’s cover until ours is cached', () => {
    show({ albums: albums(1), songs: [] });
    const img = () => document.querySelector('img');
    expect(img()?.getAttribute('src')).toBe('/api/library/v2/artwork/album/1');
    fireEvent.error(img()!);
    expect(img()?.getAttribute('src')).toBe('https://cdn/1.jpg');
    fireEvent.error(img()!);
    expect(img()).toBeNull();
  });
});

describe('next to what the source found', () => {
  const results = (props: Partial<Parameters<typeof SearchResults>[0]> = {}) =>
    render(
      <SearchResults
        activeSource="spotify"
        library={{ albums: albums(2), songs: songs(1) }}
        dbArtists={[]}
        artists={[]}
        albums={[
          {
            id: 'x',
            name: 'Album 2',
            artist: 'Radiohead',
            album_type: 'album',
            release_date: '1991',
            total_tracks: 10,
          },
          { id: 'y', name: 'Album 9', artist: 'Radiohead', album_type: 'album' },
        ]}
        tracks={[
          { id: 't1', name: 'Song 1', artist: 'Radiohead', album: 'Album 1' },
          { id: 't2', name: 'Song 7', artist: 'Radiohead', album: 'Album 1' },
        ]}
        labels={[]}
        videos={[]}
        videoProgress={{}}
        ownership={EMPTY_OWNERSHIP}
        artistImages={{}}
        onArtistHref={() => ''}
        onLabelHref={() => ''}
        onAlbumClick={vi.fn()}
        onTrackClick={vi.fn()}
        onTrackPlay={vi.fn()}
        {...props}
      />,
    );
  const text = (id: string) => document.getElementById(id)?.textContent ?? '';

  it('comes first, and what it lists is not listed again below', () => {
    results();
    const ids = [...document.querySelectorAll('section[id]')].map((s) => s.id);
    expect(ids[0]).toBe('enh-library-section');
    expect(text('enh-albums-section')).toContain('Album 9');
    expect(text('enh-albums-section')).not.toContain('Album 2');
    expect(text('enh-tracks-section')).toContain('Song 7');
    expect(text('enh-tracks-section')).not.toContain('Song 1');
  });

  it('a kind’s own pill stays complete', () => {
    results({ filter: 'albums' });
    expect(document.getElementById('enh-library-section')).toBeNull();
    expect(text('enh-albums-section')).toContain('Album 2');
  });

  it('its own pill shows it alone', () => {
    results({ filter: 'library' });
    expect([...document.querySelectorAll('section[id]')].map((s) => s.id)).toEqual([
      'enh-library-section',
    ]);
  });
});
