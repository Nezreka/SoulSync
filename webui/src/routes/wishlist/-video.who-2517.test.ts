import { describe, expect, it } from 'vitest';

import type { VideoMovieItem, VideoShowItem } from './-video.types';

import {
  describeVideoRow,
  movieCardMeta,
  movieZone,
  showCardMeta,
  whoLine,
} from './-video.helpers';

/**
 * #2517: the video wishlist says whose a title is and why it's there. an
 * approved request names who asked and through what; everyone's view names
 * whose wishlists it's on; a request held for a release pick has its own
 * zone instead of reading as still hunting.
 */

const movie = (extra: Partial<VideoMovieItem> = {}): VideoMovieItem => ({
  tmdb_id: 1,
  title: 'Romancing the Stone',
  year: 1984,
  status: 'wanted',
  ...extra,
});

describe('who a title is for', () => {
  it('names who asked, and Seerr when that is where they asked', () => {
    expect(whoLine({ requests: [{ id: 1, requester: 'Maya', source: 'seerr' }] })).toBe(
      'asked by Maya via Seerr',
    );
    expect(
      whoLine({
        requests: [
          { id: 1, requester: 'Maya', source: 'soulsync' },
          { id: 2, requester: 'Sam', source: 'soulsync' },
        ],
      }),
    ).toBe('asked by Maya, Sam');
  });

  it('falls back to whose wishlists it is on in everyone view', () => {
    expect(whoLine({ wanted_by_names: ['Maya', 'Sam'] })).toBe('wanted by Maya, Sam');
    expect(whoLine({ wanted_by_names: ['Maya'] })).toBe("Maya's");
    expect(whoLine({})).toBe('');
  });

  it('rides on the card lines, never on a youtube channel', () => {
    expect(
      movieCardMeta(movie({ requests: [{ id: 1, requester: 'Maya', source: 'seerr' }] })),
    ).toBe('1984 · wanted · asked by Maya via Seerr');
    const show: VideoShowItem = {
      tmdb_id: 9,
      title: 'Show',
      wanted: 1,
      seasons: [{ season_number: 1, episodes: [{ episode_number: 1, status: 'wanted' }] }],
      wanted_by_names: ['Maya'],
    } as VideoShowItem;
    expect(showCardMeta(show).endsWith(" · Maya's")).toBe(true);
    expect(showCardMeta({ ...show, source: 'youtube' }).includes('Maya')).toBe(false);
  });
});

describe('a request held for a release pick', () => {
  it('has its own zone and words', () => {
    const held = movie({ awaiting_selection: true });
    expect(movieZone(held)).toBe('held');
    expect(describeVideoRow(held).headline).toBe('Waiting for a pick');
    expect(movieCardMeta(held)).toBe('1984 · waiting for a pick');
  });

  it('still reads as downloading while its picked release downloads', () => {
    expect(movieZone(movie({ awaiting_selection: true, downloading: true }))).toBe('downloading');
  });
});
