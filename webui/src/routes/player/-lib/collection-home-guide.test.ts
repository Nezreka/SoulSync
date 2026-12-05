import { describe, expect, it } from 'vitest';

import type { StudioCollection } from '../-player.api';
import type { CatalogMovie, CatalogShow, VideoCatalog } from '../-player.types';

import { applyLineup, studioCollectionChannels } from './channels';
import {
  guideCollections,
  HOME_ROW_MIN,
  homeCollectionRows,
  parseCollectionRow,
  placementActions,
  placementNote,
} from './collections';

const movie = (id: number) =>
  ({
    id,
    title: `M${id}`,
    year: 2000,
    runtime_seconds: 5400,
    content_rating: 'PG',
    rating: 7,
    genres: [],
    added_at: '2026-01-01',
    has_poster: true,
    has_backdrop: false,
    tmdb_id: null,
  }) as unknown as CatalogMovie;
const show = (id: number) =>
  ({
    id,
    title: `S${id}`,
    year: 2000,
    content_rating: 'TV-PG',
    rating: 7,
    genres: [],
    added_at: '2026-01-01',
    has_poster: true,
    has_backdrop: false,
    episode_count: 1,
    episodes: [[id * 10, 1, 1, 1500, 'a']],
    tmdb_id: null,
  }) as unknown as CatalogShow;
const col = (id: number, members: number[], patch: Partial<StudioCollection> = {}) =>
  ({ id, name: `C${id}`, media_type: 'movie', members, ...patch }) as StudioCollection;

const movies = [1, 2, 3, 4, 5].map(movie);
const shows = [1, 2, 3].map(show);

describe('collection home rows', () => {
  it('one row a home collection, posters in its own order, titled by the server', () => {
    const rows = homeCollectionRows(
      [
        col(7, [3, 1, 2], { home: true, home_title: 'Trending movies this week' }),
        col(8, [1, 2, 3], { home: false }),
        col(9, [1, 2, 3], { home: true, media_type: 'show', home_title: null, name: 'Pixar' }),
      ],
      movies,
      shows,
    );
    expect([...rows.keys()]).toEqual(['collection:7', 'collection:9']);
    const trending = rows.get('collection:7')!;
    expect(trending.title).toBe('Trending movies this week');
    expect(trending.cards.map((c) => c.title)).toEqual(['M3', 'M1', 'M2']);
    expect(trending.more).toEqual({ to: '/player/collections/7' });
    expect(rows.get('collection:9')!.title).toBe('Pixar');
  });

  it('a row needs a few titles the profile can see', () => {
    expect(HOME_ROW_MIN).toBe(3);
    // members 4 and 99: 99 is hidden from this profile (kids cap), so 2 left
    const rows = homeCollectionRows([col(1, [4, 5, 99], { home: true })], movies, shows);
    expect(rows.size).toBe(0);
    expect(homeCollectionRows([col(1, [3, 4, 5], { home: true })], movies, shows).size).toBe(1);
    // no movies section for this profile: nothing at all
    expect(homeCollectionRows([col(1, [3, 4, 5], { home: true })], undefined, shows).size).toBe(0);
  });

  it('reads its layout row ids', () => {
    expect(parseCollectionRow('collection:12')).toBe(12);
    expect(parseCollectionRow('collections')).toBeNull();
    expect(parseCollectionRow('collection:x')).toBeNull();
  });
});

describe('collection guide channels', () => {
  const catalog = {
    movies,
    shows,
    youtube: [],
    recent_episodes: [],
    kinds: { movies: true, shows: true, youtube: false },
  } as unknown as VideoCatalog;

  it('only the collections switched to the guide, in the server order', () => {
    const channels = studioCollectionChannels(
      [
        col(3, [1, 2, 3, 4], { guide: true }),
        col(4, [1, 2, 3, 4], { guide: false, pinned: true }),
        col(5, [1, 2, 3], { guide: true, media_type: 'show' }),
      ],
      catalog,
    );
    expect(channels.map((c) => c.id)).toEqual(['studio-col-3', 'studio-col-5']);
  });

  it('an older server with no switch: pinned ones, like the app had', () => {
    expect(guideCollections([col(1, [1], { pinned: true }), col(2, [1])]).map((c) => c.id)).toEqual(
      [1],
    );
  });

  it('a lineup entry for a collection switched off is just gone', () => {
    const channels = studioCollectionChannels([col(3, [1, 2, 3, 4], { guide: true })], catalog);
    const shown = applyLineup(channels, [
      { channel_id: 'studio-col-4', name: 'my old one', hidden: false },
      { channel_id: 'studio-col-3', name: '', hidden: false },
    ] as never);
    expect(shown.map((c) => c.id)).toEqual(['studio-col-3']);
  });
});

describe('admin switches', () => {
  it('offers the flip and, when chosen, the way back to the default', () => {
    expect(
      placementActions({ home: false, guide: true, home_default: false, guide_default: true }),
    ).toEqual([
      { label: 'Show on Home', body: { home: true } },
      { label: 'Take out of the Guide', body: { guide: false } },
    ]);
    const chosen = placementActions({
      home: true,
      guide: false,
      home_explicit: true,
      guide_explicit: true,
      home_default: false,
      guide_default: true,
    });
    expect(chosen.map((a) => a.label)).toEqual([
      'Take off Home',
      'Show in the Guide',
      'Home: back to default (off)',
      'Guide: back to default (on)',
    ]);
    expect(chosen[2].body).toEqual({ home: null });
    expect(placementNote({ home: true, guide: true })).toBe('On Home · In the Guide');
    expect(placementNote({ home: false, guide: false })).toBe('');
  });
});
