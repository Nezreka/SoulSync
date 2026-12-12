import { describe, expect, it } from 'vitest';

import type { YearInListening } from '../-year.types';

import { stageVideoFor } from './year-story';

const year = {
  top_artists: [{ name: 'Bad Bunny', plays: 10, top_track: 'DtMF' }],
  top_tracks: [{ name: 'Espresso', artist: 'Sabrina Carpenter', plays: 9 }],
} as unknown as YearInListening;

describe('the music video behind the story', () => {
  it('plays the #1 artist with their most played song', () => {
    expect(stageVideoFor('top-artist', year, null)).toEqual({ artist: 'Bad Bunny', title: 'DtMF' });
  });

  it('plays the #1 song on its own slide', () => {
    expect(stageVideoFor('top-track', year, null)).toEqual({
      artist: 'Sabrina Carpenter',
      title: 'Espresso',
    });
  });

  it('plays the card you picked on the trading cards, nothing until you pick', () => {
    expect(stageVideoFor('trading-cards', year, null)).toBeNull();
    const pick = { artist: 'Katy Perry', title: 'Roar' };
    expect(stageVideoFor('trading-cards', year, pick)).toEqual(pick);
  });

  it('plays nothing behind any other slide, even with a card picked', () => {
    const pick = { artist: 'Katy Perry', title: 'Roar' };
    expect(stageVideoFor('totals', year, pick)).toBeNull();
    expect(stageVideoFor('artist-countdown', year, pick)).toBeNull();
  });

  it('plays nothing for a #1 song with no artist to search by', () => {
    const noArtist = { ...year, top_tracks: [{ name: 'Untitled', artist: null, plays: 1 }] };
    expect(stageVideoFor('top-track', noArtist as unknown as YearInListening, null)).toBeNull();
  });
});
