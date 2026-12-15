import { describe, expect, it } from 'vitest';

import type { Channel } from './channels';
import type { GuideProgram, LiveFacts } from './schedule';

import {
  airingMatches,
  categoryTone,
  channelPassesLive,
  liveBadges,
  NO_LIVE_FILTERS,
  stationText,
} from './live-marks';

const facts = (over: Partial<LiveFacts> = {}): LiveFacts => ({
  categories: [],
  live: false,
  isNew: false,
  repeat: false,
  premiere: false,
  ...over,
});

describe('the feed’s marks as badges (#2693)', () => {
  it('a live HD game shows LIVE and HD; a rerun airing now shows REPEAT', () => {
    expect(liveBadges(facts({ live: true, quality: 'HD' }))).toEqual(['live', 'hd']);
    expect(liveBadges(facts({ repeat: true }))).toEqual(['repeat']);
  });

  it('leaves an unknown mark blank: no NEW never means REPEAT, nothing means nothing', () => {
    expect(liveBadges(facts())).toEqual([]);
    expect(liveBadges(facts({ quality: null, rating: null }))).toEqual([]);
    expect(liveBadges(undefined)).toEqual([]);
  });

  it('never contradicts itself: a premiere is not also NEW, NEW is not REPEAT, LIVE is not REPEAT', () => {
    expect(liveBadges(facts({ premiere: true, isNew: true }))).toEqual(['premiere']);
    expect(liveBadges(facts({ isNew: true, repeat: true }))).toEqual(['new']);
    expect(liveBadges(facts({ live: true, repeat: true }))).toEqual(['live']);
    expect(liveBadges(facts({ quality: 'UHD' }))).toEqual(['uhd']);
  });

  it('a placeholder for a channel with no guide data has no marks', () => {
    expect(liveBadges(facts({ live: true, placeholder: true }))).toEqual([]);
  });

  it('does not repeat a mark the title already says', () => {
    expect(liveBadges(facts({ live: true, quality: 'HD' }), 'NFL Football (LIVE)')).toEqual(['hd']);
    expect(liveBadges(facts({ isNew: true }), 'Survivor [NEW]')).toEqual([]);
    expect(liveBadges(facts({ live: true }), 'Live with Kelly')).toEqual(['live']);
  });
});

describe('category colours (#2694)', () => {
  it('names a family from the first category that has one, in the feed’s order', () => {
    expect(categoryTone(['Sports', 'Baseball'])).toBe('sports');
    expect(categoryTone(['Movie', 'Comedy'])).toBe('movie');
    expect(categoryTone(['Children', 'Animation'])).toBe('kids');
    expect(categoryTone(['News'])).toBe('news');
    expect(categoryTone(['Drama'])).toBe('other');
    expect(categoryTone([])).toBe('other');
    expect(categoryTone(undefined)).toBe('other');
  });

  it('several categories always land the same way: the first that names one', () => {
    expect(categoryTone(['Documentary', 'Sports', 'News'])).toBe('sports');
    expect(categoryTone(['News', 'Sports'])).toBe('news');
  });
});

describe('a station without a logo (#2691)', () => {
  it('is its call sign or a short name', () => {
    expect(stationText('KDFW')).toBe('KDFW');
    expect(stationText('HGTV East')).toBe('HGTV');
    expect(stationText('Investigation Discovery')).toBe('INVES');
  });
});

describe('the guide’s live filters (#2695)', () => {
  const ch = (id: string, groups: string[], live = true): Channel =>
    ({
      id,
      name: id,
      kind: live ? 'live' : 'genre',
      blurb: '',
      pool: [],
      groups,
      liveChannelId: live ? id : undefined,
    }) as unknown as Channel;
  const air = (f: Partial<LiveFacts>): GuideProgram =>
    ({ key: 'k', title: 't', seconds: 60, start: 0, end: 1, live: facts(f) }) as GuideProgram;

  it('MLB and NBA, then only live HD games', () => {
    const mlb = ch('mlb', ['MLB']);
    const nba = ch('nba', ['NBA']);
    const news = ch('news', ['National']);
    const f = { groups: ['mlb', 'NBA'], genre: '', marks: ['live', 'hd'] as const };
    const games = [air({ live: true, quality: 'HD', categories: ['Sports'] })];
    const replay = [air({ repeat: true, quality: 'HD', categories: ['Sports'] })];
    expect(channelPassesLive(mlb, games, { ...f, marks: [...f.marks] })).toBe(true);
    expect(channelPassesLive(nba, replay, { ...f, marks: [...f.marks] })).toBe(false);
    expect(channelPassesLive(news, games, { ...f, marks: [...f.marks] })).toBe(false);
  });

  it('4K counts as HD, a genre matches any of an airing’s categories', () => {
    expect(airingMatches(air({ quality: 'UHD' }), { ...NO_LIVE_FILTERS, marks: ['hd'] })).toBe(
      true,
    );
    expect(
      airingMatches(air({ categories: ['Documentary', 'Sports'] }), {
        ...NO_LIVE_FILTERS,
        genre: 'sport',
      }),
    ).toBe(true);
  });

  it('no filter keeps every channel; a filter drops channels that are not live tv', () => {
    const own = ch('horror', [], false);
    expect(channelPassesLive(own, [], NO_LIVE_FILTERS)).toBe(true);
    expect(channelPassesLive(own, [], { ...NO_LIVE_FILTERS, groups: ['MLB'] })).toBe(false);
  });
});
