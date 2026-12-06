import { describe, expect, it, vi } from 'vitest';

import type { YearInListening } from './-year.types';

import {
  DEFAULT_YEAR_CARD_OPTIONS,
  YEAR_CARD_LAYOUT_KEYS,
  YEAR_CARD_THEMES,
  buildYearCardModel,
} from './-year.card';
import { buildYearSlides } from './-year.helpers';
import {
  SLIDE_MOODS,
  beatPulseAt,
  buildSongQuiz,
  buildTradingCards,
  deriveListeningAge,
  deriveListeningPersona,
  describeTimeComparison,
  summarizeClock,
  summarizeSeasons,
} from './-year.persona';
import { StorySoundtrack } from './-year.soundtrack';
import { buildReelScenes } from './-year.video';

function baseYear(over: Partial<YearInListening> = {}): YearInListening {
  return {
    period: { start: '2026-01-01', end: '2026-12-06', label: 'Jan 2026 — Dec 2026', months: 12 },
    has_data: true,
    totals: { plays: 600, minutes: 2400, artists: 40, albums: 30, tracks: 220, active_days: 120 },
    months: [
      { month: '2026-01', label: 'Jan 2026', plays: 120, minutes: 480, top_artist: 'Frost' },
      { month: '2026-04', label: 'Apr 2026', plays: 150, minutes: 600, top_artist: 'Bloom' },
      { month: '2026-07', label: 'Jul 2026', plays: 200, minutes: 800, top_artist: 'Solar' },
      { month: '2026-10', label: 'Oct 2026', plays: 130, minutes: 520, top_artist: 'Amber' },
    ],
    top_artists: [
      { name: 'Solar', plays: 100, months_on_top: 4, image_url: '/a1.jpg' },
      { name: 'Bloom', plays: 80, months_on_top: 3, image_url: '/a2.jpg' },
      { name: 'Frost', plays: 70, months_on_top: 2, image_url: '/a3.jpg' },
    ],
    top_albums: [{ name: 'Solstice', artist: 'Solar', plays: 45, image_url: '/al1.jpg' }],
    top_tracks: [
      {
        name: 'Track One',
        artist: 'Solar',
        album: 'Solstice',
        plays: 35,
        first_played: null,
        last_played: null,
      },
      {
        name: 'Track Two',
        artist: 'Bloom',
        album: 'Petals',
        plays: 28,
        first_played: null,
        last_played: null,
      },
    ],
    discoveries: [{ name: 'Fresh Act', first_played: '2026-03-01', plays: 20 }],
    peak_day: { date: '2026-07-14', plays: 42, minutes: 160, top_artist: 'Solar' },
    top_hour: { hour: 17, plays: 90 },
    days: [{ date: '2026-07-14', plays: 42, minutes: 160 }],
    streak: { days: 8, start: '2026-07-01', end: '2026-07-08' },
    top_genres: [{ genre: 'drum and bass', plays: 300, share: 0.6 }],
    hours: Array.from({ length: 24 }, (_, h) => (h === 17 ? 90 : 10)),
    weekdays: [70, 80, 75, 85, 95, 110, 85],
    ...over,
  };
}

describe('year cinema persona & mood engine', () => {
  it('assigns distinct visual moods to every slide kind', () => {
    const slides = buildYearSlides(baseYear());
    expect(slides).toContain('song-countdown');
    expect(slides).toContain('persona');
    for (const kind of slides) {
      expect(SLIDE_MOODS[kind].accent).toMatch(/^#[0-9a-f]{6}$/i);
      expect(SLIDE_MOODS[kind].label.length).toBeGreaterThan(0);
    }
  });

  it('derives accurate listening archetypes from real listening shapes', () => {
    expect(
      deriveListeningPersona(
        baseYear({ streak: { days: 30, start: '2026-01-01', end: '2026-01-30' } }),
      ).id,
    ).toBe('iron-streaker');
    expect(
      deriveListeningPersona(
        baseYear({ top_artists: [{ name: 'Obsession', plays: 300, months_on_top: 8 }] }),
      ).id,
    ).toBe('loop-alchemist');
    expect(
      deriveListeningPersona(
        baseYear({
          hours: Array.from({ length: 24 }, (_, h) => (h === 23 || h === 0 || h === 1 ? 120 : 2)),
          top_hour: { hour: 23, plays: 120 },
        }),
      ).id,
    ).toBe('midnight-devotee');
    expect(
      deriveListeningPersona(
        baseYear({
          discoveries: Array.from({ length: 10 }, (_, i) => ({
            name: `New ${i}`,
            first_played: '2026-02-01',
            plays: 25,
          })),
        }),
      ).id,
    ).toBe('first-listen-scout');
    expect(
      deriveListeningPersona(
        baseYear({
          totals: {
            plays: 600,
            minutes: 2400,
            artists: 120,
            albums: 100,
            tracks: 500,
            active_days: 120,
          },
        }),
      ).id,
    ).toBe('sonic-nomad');
    expect(
      deriveListeningPersona(
        baseYear({
          hours: Array.from({ length: 24 }, (_, h) => (h === 7 || h === 8 ? 140 : 4)),
          top_hour: { hour: 7, plays: 140 },
        }),
      ).id,
    ).toBe('dawn-chaser');
  });

  it('groups months into four seasonal eras with top artists', () => {
    const seasons = summarizeSeasons(baseYear().months);
    expect(seasons.map((s) => [s.key, s.topArtist])).toEqual([
      ['winter', 'Frost'],
      ['spring', 'Bloom'],
      ['summer', 'Solar'],
      ['autumn', 'Amber'],
    ]);
  });

  it('summarises the 24-hour clock and weekday peaks cleanly', () => {
    const summary = summarizeClock(baseYear().hours, baseYear().weekdays, 17);
    expect(summary.peakHour).toBe(17);
    expect(summary.maxHourPlays).toBe(90);
    expect(summary.peakDayName).toBe('Saturday');
    expect(summary.dayparts).toHaveLength(4);
    expect(summary.weekendShare).toBeGreaterThan(20);
  });

  it('formats real-world time comparisons and beat pulses cleanly', () => {
    expect(describeTimeComparison(30)).toBe('');
    expect(describeTimeComparison(2400)).toContain('albums');
    expect(describeTimeComparison(20000)).toContain('New York to Tokyo');
    expect(beatPulseAt(0, 120, 0)).toBeCloseTo(1, 3);
    expect(beatPulseAt(0.25, 120, 0)).toBeLessThan(0.2);
    expect(beatPulseAt(0.5, 120, 0)).toBeCloseTo(1, 3);
  });

  it('adds months, top5, and persona scenes to the video reel for enriched years', () => {
    const kinds = buildReelScenes(baseYear()).map((s) => s.kind);
    expect(kinds).toContain('months');
    expect(kinds).toContain('top5');
    expect(kinds).toContain('persona');
    expect(kinds[kinds.length - 1]).toBe('card');
  });

  it('lets StorySoundtrack skip cleanly to the next owned track', async () => {
    const audio = {
      src: '/s1',
      currentSrc: '/s1',
      volume: 1,
      muted: false,
      paused: false,
      readyState: 2,
      duration: 200,
      currentTime: 0,
      pause: vi.fn(),
      addEventListener: vi.fn(),
    } as unknown as HTMLAudioElement;
    const played: string[] = [];
    let now = 0;
    const ctl = new StorySoundtrack({
      play: async (tracks) => {
        const t = (tracks as { title: string }[])[0];
        played.push(t.title);
        return { status: 'played' };
      },
      audio: () => audio,
      setTimer: () => 1,
      clearTimer: () => {},
      frame: (fn) => {
        now += 2000;
        fn(now);
        return 1;
      },
      cancelFrame: () => {},
    });
    const list = [
      {
        id: 1,
        title: 'Song A',
        artist: 'A',
        album: 'X',
        file_path: '/a.flac',
        start_ms: 0,
        duration_ms: 180000,
      },
      {
        id: 2,
        title: 'Song B',
        artist: 'B',
        album: 'Y',
        file_path: '/b.flac',
        start_ms: 0,
        duration_ms: 180000,
      },
    ];
    await ctl.start(list);
    expect(ctl.count).toBe(2);
    expect(ctl.current?.title).toBe('Song A');
    await ctl.nextTrack();
    expect(ctl.current?.title).toBe('Song B');
    await ctl.nextTrack();
    expect(ctl.current?.title).toBe('Song A');
    expect(played).toEqual(['Song A', 'Song B', 'Song A']);
  });

  it('builds deterministic song quizzes, holographic trading cards, listening age, and 8 studio layouts', () => {
    const rich = baseYear({
      top_artists: [
        {
          name: 'Solar',
          plays: 300,
          months_on_top: 6,
          top_track: 'Track One',
          image_url: '/a1.jpg',
        },
        {
          name: 'Bloom',
          plays: 180,
          months_on_top: 3,
          top_track: 'Track Two',
          image_url: '/a2.jpg',
        },
        {
          name: 'Frost',
          plays: 90,
          months_on_top: 1,
          top_track: 'Track Three',
          image_url: '/a3.jpg',
        },
      ],
      top_tracks: [
        {
          name: 'Track One',
          artist: 'Solar',
          album: 'Solstice',
          plays: 88,
          first_played: null,
          last_played: null,
        },
        {
          name: 'Track Two',
          artist: 'Bloom',
          album: 'Petals',
          plays: 52,
          first_played: null,
          last_played: null,
        },
        {
          name: 'Track Three',
          artist: 'Frost',
          album: 'Glacier',
          plays: 41,
          first_played: null,
          last_played: null,
        },
      ],
      artist_sprint: [
        {
          month: '2026-01',
          label: 'Jan 2026',
          entries: [
            { name: 'Solar', monthly: 50, cumulative: 50 },
            { name: 'Bloom', monthly: 60, cumulative: 60 },
          ],
        },
        {
          month: '2026-06',
          label: 'Jun 2026',
          entries: [
            { name: 'Solar', monthly: 120, cumulative: 170 },
            { name: 'Bloom', monthly: 40, cumulative: 100 },
          ],
        },
      ],
      decades: [
        { decade: 2000, label: '2000s', plays: 400, share: 0.7 },
        { decade: 2020, label: '2020s', plays: 170, share: 0.3 },
      ],
      release_year_avg: 2006,
      intro_track: { name: 'First Spin', artist: 'Solar', album: 'Solstice', date: '2026-01-01' },
    });

    const slides = buildYearSlides(rich);
    expect(slides).toContain('artist-sprint');
    expect(slides).toContain('trading-cards');
    expect(slides).toContain('song-quiz');
    expect(slides).toContain('listening-age');
    expect(slides).toContain('receipt');

    const quiz = buildSongQuiz(rich);
    expect(quiz).not.toBeNull();
    expect(quiz!.options[quiz!.winnerIndex].name).toBe('Track One');

    const cards = buildTradingCards(rich);
    expect(cards).toHaveLength(3);
    expect(cards[0].rarity).toBe('MYTHIC');
    expect(cards[0].topTrack).toBe('Track One');
    expect(cards[1].rarity).toBe('DIAMOND');

    const age = deriveListeningAge(rich);
    expect(age).not.toBeNull();
    expect(age!.releaseYear).toBe(2006);
    expect(age!.eraTitle).toBe('Y2K Time Traveler');
    expect(age!.listeningAge).toBeGreaterThanOrEqual(30);

    expect(YEAR_CARD_LAYOUT_KEYS).toHaveLength(8);
    expect(YEAR_CARD_THEMES).toHaveLength(10);
    const vinylModel = buildYearCardModel(rich, {
      ...DEFAULT_YEAR_CARD_OPTIONS,
      layout: 'festival',
      theme: 'neon',
      texture: 'topo',
      headline: 'My 2026 Lineup',
      showBadge: true,
    });
    expect(vinylModel.layout).toBe('festival');
    expect(vinylModel.titleLines).toEqual(['My 2026 Lineup']);
    expect(vinylModel.festivalLineup?.headliner).toBe('Solar');
    expect(vinylModel.badgeText).toContain('Listening Age');
  });
});
