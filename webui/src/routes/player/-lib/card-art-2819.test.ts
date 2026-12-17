/**
 * #2819: a card shows the picture made for its shape. a wide card takes the
 * server's landscape pick (the episode's still, a film's backdrop); with only
 * a poster it shows the poster whole, never stretched. a poster row keeps
 * the poster and a wide row of the same cards swaps to the still.
 */

import { describe, expect, it } from 'vitest';

import type { CatalogRecentEpisode, CatalogShow, ProgressRow } from '../-player.types';

import { toWide } from '../-ui/page-rows';
import { episodeItems } from './channels';
import { continueRails, recentEpisodeCards, serverResumeCard, wideArt } from './rails';

const row = (over: Partial<ProgressRow>): ProgressRow => ({
  item_type: 'episode',
  item_id: '7',
  position_seconds: 120,
  duration_seconds: 1200,
  finished: false,
  meta: { title: 'Pilot', artwork: '/api/video/poster/season/3?w=342' },
  updated_at: '2026-12-17T10:00:00Z',
  ...over,
});

describe('card art by shape', () => {
  it('takes the landscape pick, else fits the poster whole', () => {
    expect(wideArt('/api/video/poster/episode/7?w=500')?.art).toBe(
      '/api/video/poster/episode/7?w=500',
    );
    expect(wideArt('/api/video/poster/episode/7?w=500')?.fit).toBeUndefined();
    expect(wideArt('/api/video/poster/episode/7?w=500')?.artSet).toContain(
      '/api/video/poster/episode/7?w=780 780w',
    );
    expect(wideArt(null, '/api/video/poster/show/2?w=342')).toMatchObject({
      art: '/api/video/poster/show/2?w=342',
      fit: 'contain',
    });
    expect(wideArt(undefined, undefined)).toBeNull();
  });

  it("continue watching shows the episode's still, not the season poster it was saved with", () => {
    const [watching] = continueRails([
      row({ landscape_url: '/api/video/poster/episode/7?w=500', poster_url: null }),
    ]);
    expect(watching.cards[0].art).toBe('/api/video/poster/episode/7?w=500');
    expect(watching.cards[0].shape).toBe('wide');
  });

  it('an older server keeps what the player saved', () => {
    const [watching] = continueRails([row({})]);
    expect(watching.cards[0].art).toBe('/api/video/poster/season/3?w=342');
  });

  it("the media server's resume row takes the landscape pick too", () => {
    const card = serverResumeCard({
      kind: 'show',
      id: 7,
      show_id: 2,
      title: 'Show',
      image_url: '/api/video/poster/show/2',
      landscape_url: null,
      poster_url: '/api/video/poster/show/2?w=342',
    });
    expect(card?.fit).toBe('contain');
  });

  it('recently added episodes: a poster in a poster row, the still in a wide one', () => {
    const ep: CatalogRecentEpisode = {
      id: 7,
      show_id: 2,
      show_title: 'Show',
      season_number: 1,
      episode_number: 1,
      title: 'Pilot',
      has_still: true,
      added_at: null,
      season_id: 3,
      has_season_poster: true,
      landscape_url: '/api/video/poster/episode/7?w=500',
      poster_url: '/api/video/poster/season/3?w=342',
    };
    const [card] = recentEpisodeCards([ep]);
    expect(card.shape).toBe('poster');
    expect(card.art).toContain('/api/video/poster/season/3');
    const wide = toWide(card);
    expect(wide.shape).toBe('wide');
    expect(wide.art).toBe('/api/video/poster/episode/7?w=500');
  });

  it('a live episode airs with its own still when it has one', () => {
    const show = {
      id: 2,
      title: 'Show',
      has_poster: true,
      has_backdrop: true,
      episodes: [
        [7, 1, 1, 1200, 'Pilot', 1],
        [8, 1, 2, 1200, 'Two', 0],
        [9, 1, 3, 1200, 'Three'],
      ],
    } as unknown as CatalogShow;
    const items = episodeItems(show);
    expect(items[0].wide).toBe('/api/video/poster/episode/7?w=500');
    expect(items[1].wide).toBe('/api/video/backdrop/show/2?w=780');
    expect(items[2].wide).toBe('/api/video/backdrop/show/2?w=780');
  });
});
