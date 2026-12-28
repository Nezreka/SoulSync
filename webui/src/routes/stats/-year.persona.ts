import { dateLocale, t as i18nT } from '@/i18n';

import type { YearInListening, YearMonth, YearSlideKind } from './-year.types';

/**
 * Per-chapter visual moods, deterministic listening archetypes, seasonal eras,
 * 24-hour clock analytics, and beat-reactive pulse math for Your Year in Listening.
 *
 * Everything here is pure and deterministic from the user's real listening data.
 */

export interface SlideMood {
  /** Primary vibrant glow color (hex) */
  accent: string;
  /** Secondary ambient orb color (hex) */
  secondary: string;
  /** Tertiary highlight tint (hex) */
  tertiary: string;
  /** Deep backdrop gradient stops */
  bgFrom: string;
  bgMid: string;
  bgTo: string;
  /** Short chapter name shown on hover over progress pips */
  label: string;
}

export const SLIDE_MOODS: Record<YearSlideKind, SlideMood> = {
  opening: {
    accent: '#22c55e',
    secondary: '#a855f7',
    tertiary: '#06b6d4',
    bgFrom: '#070b0f',
    bgMid: '#0e1726',
    bgTo: '#090d12',
    get label() {
      return i18nT('stats.year.persona.mood.opening', {
        defaultValue: 'Opening',
      });
    },
  },
  totals: {
    accent: '#38bdf8',
    secondary: '#6366f1',
    tertiary: '#34d399',
    bgFrom: '#060c18',
    bgMid: '#0d1b38',
    bgTo: '#070c16',
    get label() {
      return i18nT('stats.year.persona.mood.totals', {
        defaultValue: 'Your Volume',
      });
    },
  },
  months: {
    accent: '#f59e0b',
    secondary: '#ec4899',
    tertiary: '#fb7185',
    bgFrom: '#160912',
    bgMid: '#24101e',
    bgTo: '#0e070c',
    get label() {
      return i18nT('stats.year.persona.mood.months', {
        defaultValue: 'Musical Eras',
      });
    },
  },
  'artist-sprint': {
    accent: '#38bdf8',
    secondary: '#f43f5e',
    tertiary: '#facc15',
    bgFrom: '#060c1b',
    bgMid: '#121d3c',
    bgTo: '#050812',
    get label() {
      return i18nT('stats.year.persona.mood.artistSprint', {
        defaultValue: 'Artist Race',
      });
    },
  },
  'top-artist': {
    accent: '#f43f5e',
    secondary: '#f97316',
    tertiary: '#eab308',
    bgFrom: '#1a070d',
    bgMid: '#2f0e1b',
    bgTo: '#0f060a',
    get label() {
      return i18nT('stats.year.persona.mood.topArtist', {
        defaultValue: 'Number One',
      });
    },
  },
  'artist-countdown': {
    accent: '#a855f7',
    secondary: '#ec4899',
    tertiary: '#38bdf8',
    bgFrom: '#11081e',
    bgMid: '#1e1036',
    bgTo: '#0a0614',
    get label() {
      return i18nT('stats.year.persona.mood.artistCountdown', {
        defaultValue: 'Top Artists',
      });
    },
  },
  'trading-cards': {
    accent: '#facc15',
    secondary: '#a855f7',
    tertiary: '#38bdf8',
    bgFrom: '#0c081a',
    bgMid: '#1d1338',
    bgTo: '#070512',
    get label() {
      return i18nT('stats.year.persona.mood.tradingCards', {
        defaultValue: 'Trading Cards',
      });
    },
  },
  'top-albums': {
    accent: '#eab308',
    secondary: '#f97316',
    tertiary: '#fde047',
    bgFrom: '#171005',
    bgMid: '#271b09',
    bgTo: '#0d0904',
    get label() {
      return i18nT('stats.year.persona.mood.topAlbums', {
        defaultValue: 'Top Albums',
      });
    },
  },
  'song-quiz': {
    accent: '#c084fc',
    secondary: '#38bdf8',
    tertiary: '#22c55e',
    bgFrom: '#0d071d',
    bgMid: '#1a1138',
    bgTo: '#070514',
    get label() {
      return i18nT('stats.year.persona.mood.songQuiz', {
        defaultValue: 'Top Song Quiz',
      });
    },
  },
  'top-track': {
    accent: '#10b981',
    secondary: '#06b6d4',
    tertiary: '#a3e635',
    bgFrom: '#051612',
    bgMid: '#0b2a22',
    bgTo: '#040e0c',
    get label() {
      return i18nT('stats.year.persona.mood.topTrack', {
        defaultValue: 'On Repeat',
      });
    },
  },
  'song-countdown': {
    accent: '#06b6d4',
    secondary: '#3b82f6',
    tertiary: '#2dd4bf',
    bgFrom: '#05121a',
    bgMid: '#0a2233',
    bgTo: '#040b11',
    get label() {
      return i18nT('stats.year.persona.mood.songCountdown', {
        defaultValue: 'Top Songs',
      });
    },
  },
  'top-genre': {
    accent: '#ec4899',
    secondary: '#8b5cf6',
    tertiary: '#fb923c',
    bgFrom: '#180717',
    bgMid: '#2c0f2b',
    bgTo: '#0e0510',
    get label() {
      return i18nT('stats.year.persona.mood.topGenre', {
        defaultValue: 'Your Sound',
      });
    },
  },
  'listening-age': {
    accent: '#fb923c',
    secondary: '#f43f5e',
    tertiary: '#facc15',
    bgFrom: '#160a08',
    bgMid: '#2a130e',
    bgTo: '#0c0605',
    get label() {
      return i18nT('stats.year.persona.mood.listeningAge', {
        defaultValue: 'Time Machine',
      });
    },
  },
  discoveries: {
    accent: '#14b8a6',
    secondary: '#22c55e',
    tertiary: '#38bdf8',
    bgFrom: '#051515',
    bgMid: '#0b2827',
    bgTo: '#040d0e',
    get label() {
      return i18nT('stats.year.persona.mood.discoveries', {
        defaultValue: 'Discoveries',
      });
    },
  },
  streak: {
    accent: '#fb923c',
    secondary: '#ef4444',
    tertiary: '#facc15',
    bgFrom: '#1b0b05',
    bgMid: '#311509',
    bgTo: '#100704',
    get label() {
      return i18nT('stats.year.persona.mood.streak', {
        defaultValue: 'Streak',
      });
    },
  },
  'busiest-day': {
    accent: '#e879f9',
    secondary: '#6366f1',
    tertiary: '#f43f5e',
    bgFrom: '#15081d',
    bgMid: '#261136',
    bgTo: '#0c0512',
    get label() {
      return i18nT('stats.year.persona.mood.busiestDay', {
        defaultValue: 'Biggest Day',
      });
    },
  },
  calendar: {
    accent: '#34d399',
    secondary: '#10b981',
    tertiary: '#38bdf8',
    bgFrom: '#05130e',
    bgMid: '#0b241b',
    bgTo: '#040c09',
    get label() {
      return i18nT('stats.year.persona.mood.calendar', {
        defaultValue: 'Year Calendar',
      });
    },
  },
  when: {
    accent: '#818cf8',
    secondary: '#38bdf8',
    tertiary: '#c084fc',
    bgFrom: '#080b1c',
    bgMid: '#131838',
    bgTo: '#060814',
    get label() {
      return i18nT('stats.year.persona.mood.when', {
        defaultValue: 'Sound Clock',
      });
    },
  },
  'listening-place': {
    accent: '#22d3ee',
    secondary: '#f43f5e',
    tertiary: '#a855f7',
    bgFrom: '#050816',
    bgMid: '#111632',
    bgTo: '#04060f',
    get label() {
      return i18nT('stats.year.persona.mood.listeningPlace', {
        defaultValue: 'Listening Place',
      });
    },
  },
  'sound-status': {
    accent: '#fb7185',
    secondary: '#facc15',
    tertiary: '#c084fc',
    bgFrom: '#1a0612',
    bgMid: '#300b22',
    bgTo: '#0f040b',
    get label() {
      return i18nT('stats.year.persona.mood.soundStatus', {
        defaultValue: 'Sound Status',
      });
    },
  },
  'year-book': {
    accent: '#f59e0b',
    secondary: '#fb7185',
    tertiary: '#38bdf8',
    bgFrom: '#140c06',
    bgMid: '#26170c',
    bgTo: '#0b0704',
    get label() {
      return i18nT('stats.year.persona.mood.yearBook', {
        defaultValue: 'Your Year as a Book',
      });
    },
  },
  persona: {
    accent: '#facc15',
    secondary: '#ec4899',
    tertiary: '#38bdf8',
    bgFrom: '#140b1c',
    bgMid: '#251434',
    bgTo: '#0c0612',
    get label() {
      return i18nT('stats.year.persona.mood.persona', {
        defaultValue: 'Listening DNA',
      });
    },
  },
  receipt: {
    accent: '#34d399',
    secondary: '#facc15',
    tertiary: '#38bdf8',
    bgFrom: '#090e0e',
    bgMid: '#111d1d',
    bgTo: '#060a0a',
    get label() {
      return i18nT('stats.year.persona.mood.receipt', {
        defaultValue: 'Your Receipt',
      });
    },
  },
  card: {
    accent: '#22c55e',
    secondary: '#8b5cf6',
    tertiary: '#38bdf8',
    bgFrom: '#080c10',
    bgMid: '#101820',
    bgTo: '#06090c',
    get label() {
      return i18nT('stats.year.persona.mood.card', {
        defaultValue: 'Keepsake Studio',
      });
    },
  },
};

export type PersonaCrest =
  | 'moon'
  | 'sun'
  | 'flame'
  | 'vinyl'
  | 'compass'
  | 'prism'
  | 'stack'
  | 'pulse';

export interface ListeningPersona {
  id: string;
  title: string;
  tagline: string;
  description: string;
  crest: PersonaCrest;
  accent: string;
  secondary: string;
  soundStatus: string;
  listeningPlace: string;
  traits: { label: string; value: string }[];
}

export interface SongQuizOption {
  name: string;
  artist: string;
  album: string | null;
  plays: number;
  imageUrl: string | null;
  isWinner: boolean;
}

export interface SongQuiz {
  options: SongQuizOption[];
  winnerIndex: number;
  clue: string;
}

export type CardRarity = 'MYTHIC' | 'DIAMOND' | 'GOLD' | 'SILVER' | 'FOIL';

export interface ArtistTradingCard {
  rank: number;
  name: string;
  plays: number;
  sharePct: number;
  monthsOnTop: number;
  power: number;
  rarity: CardRarity;
  topTrack: string | null;
  imageUrl: string | null;
  accent: string;
  secondary: string;
  edition: string;
}

export interface ListeningAgeSummary {
  releaseYear: number;
  listeningAge: number;
  eraTitle: string;
  eraBlurb: string;
  dominantDecade: string;
  decades: { decade: number; label: string; plays: number; share: number }[];
}

export type SoundStatusKind =
  | 'devoted'
  | 'triangle'
  | 'explorer'
  | 'situationship'
  | 'committed'
  | 'nomad';

export interface SoundStatusDetail {
  kind: SoundStatusKind;
  label: string;
  headline: string;
  description: string;
  featured: { name: string; imageUrl: string | null; plays: number }[];
}

export type DioramaSceneId =
  | 'neon-rain'
  | 'rooftop-sunset'
  | 'vinyl-lounge'
  | 'sunrise-cafe'
  | 'backstage-strobe';

export interface ListeningPlaceDetail {
  scene: DioramaSceneId;
  title: string;
  subtitle: string;
  atmosphere: string;
  coordinates: string;
  palette: [string, string, string];
}

export interface YearBookDetail {
  title: string;
  subtitle: string;
  edition: string;
  chapters: number;
  genreTag: string;
  blurb: string;
  coverFrom: string;
  coverTo: string;
  foilColor: string;
}

export interface SeasonEra {
  key: 'winter' | 'spring' | 'summer' | 'autumn';
  label: string;
  plays: number;
  topArtist: string | null;
}

export interface ClockSummary {
  hours: number[];
  maxHourPlays: number;
  peakHour: number | null;
  dayparts: { label: string; share: number }[];
  weekendShare: number;
  peakDayName: string | null;
}

function daypartLabel(id: 'morning' | 'afternoon' | 'evening' | 'lateNight'): string {
  if (id === 'morning')
    return i18nT('stats.year.persona.daypart.morning', { defaultValue: 'Morning' });
  if (id === 'afternoon')
    return i18nT('stats.year.persona.daypart.afternoon', { defaultValue: 'Afternoon' });
  if (id === 'evening')
    return i18nT('stats.year.persona.daypart.evening', { defaultValue: 'Evening' });
  return i18nT('stats.year.persona.daypart.lateNight', { defaultValue: 'Late Night' });
}

/** Monday-based weekday index -> the day name in the current language. */
function weekdayName(index: number): string {
  return new Intl.DateTimeFormat(dateLocale() ?? 'en-US', {
    weekday: 'long',
    timeZone: 'UTC',
  }).format(new Date(Date.UTC(2024, 0, 1 + index)));
}

/** Real-world perspective for total minutes listened. */
export function describeTimeComparison(minutes: number): string {
  if (!Number.isFinite(minutes) || minutes < 60) return '';
  const albums = Math.round(minutes / 42);
  const flights = Math.round((minutes / 60 / 13) * 10) / 10;
  if (minutes >= 14_400) {
    return i18nT('stats.year.persona.timeComparison.flights', {
      albums: albums.toLocaleString(dateLocale()),
      flights: flights.toLocaleString(dateLocale()),
      defaultValue:
        'Roughly {{albums}} full vinyl albums spun front to back, or {{flights}} nonstop flights from New York to Tokyo.',
    });
  }
  if (minutes >= 1_440) {
    return i18nT('stats.year.persona.timeComparison.albums', {
      albums: albums.toLocaleString(dateLocale()),
      defaultValue: 'Enough music to spin roughly {{albums}} full albums back to back.',
    });
  }
  const hours = Math.round(minutes / 60);
  return i18nT('stats.year.persona.timeComparison.hours', {
    count: hours,
    formatted: hours.toLocaleString(dateLocale()),
    defaultValue_one: 'That is {{formatted}} full hour with music in the room.',
    defaultValue_other: 'That is {{formatted}} full hours with music in the room.',
  });
}

/** Group the 12-month strip into four seasonal eras with each season's #1 artist. */
export function summarizeSeasons(months: YearMonth[]): SeasonEra[] {
  const buckets: Record<
    SeasonEra['key'],
    { label: string; plays: number; artists: Map<string, number> }
  > = {
    winter: {
      label: i18nT('stats.year.persona.season.winter', { defaultValue: 'Winter' }),
      plays: 0,
      artists: new Map(),
    },
    spring: {
      label: i18nT('stats.year.persona.season.spring', { defaultValue: 'Spring' }),
      plays: 0,
      artists: new Map(),
    },
    summer: {
      label: i18nT('stats.year.persona.season.summer', { defaultValue: 'Summer' }),
      plays: 0,
      artists: new Map(),
    },
    autumn: {
      label: i18nT('stats.year.persona.season.autumn', { defaultValue: 'Autumn' }),
      plays: 0,
      artists: new Map(),
    },
  };
  for (const m of months ?? []) {
    const mm = Number(String(m.month || '').slice(5, 7));
    if (!Number.isInteger(mm) || mm < 1 || mm > 12) continue;
    const key: SeasonEra['key'] =
      mm === 12 || mm <= 2 ? 'winter' : mm <= 5 ? 'spring' : mm <= 8 ? 'summer' : 'autumn';
    buckets[key].plays += m.plays || 0;
    if (m.top_artist && m.plays > 0) {
      buckets[key].artists.set(
        m.top_artist,
        (buckets[key].artists.get(m.top_artist) ?? 0) + m.plays,
      );
    }
  }
  const order: SeasonEra['key'][] = ['winter', 'spring', 'summer', 'autumn'];
  return order
    .map((key) => {
      const b = buckets[key];
      let topArtist: string | null = null;
      let best = 0;
      for (const [name, count] of b.artists.entries()) {
        if (count > best) {
          best = count;
          topArtist = name;
        }
      }
      return { key, label: b.label, plays: b.plays, topArtist };
    })
    .filter((s) => s.plays > 0);
}

/** Summarise 24-hour and day-of-week listening rhythm for the Sound Clock slide. */
export function summarizeClock(
  hoursRaw: number[] | undefined,
  weekdaysRaw: number[] | undefined,
  fallbackTopHour: number | null | undefined,
): ClockSummary {
  const hours = Array.from({ length: 24 }, (_, i) => Math.max(0, Number(hoursRaw?.[i] ?? 0)));
  const totalH = hours.reduce((a, b) => a + b, 0);
  const maxHourPlays = hours.reduce((m, v) => (v > m ? v : m), 0);
  let peakHour: number | null =
    fallbackTopHour !== null && fallbackTopHour !== undefined ? fallbackTopHour : null;
  if (maxHourPlays > 0) {
    peakHour = hours.indexOf(maxHourPlays);
  }
  const sumRange = (indices: number[]) => indices.reduce((s, h) => s + hours[h], 0);
  const late = sumRange([22, 23, 0, 1, 2, 3]);
  const morning = sumRange([4, 5, 6, 7, 8, 9, 10, 11]);
  const afternoon = sumRange([12, 13, 14, 15, 16, 17]);
  const evening = sumRange([18, 19, 20, 21]);
  const denom = totalH || 1;
  const dayparts = [
    { label: daypartLabel('morning'), share: Math.round((morning / denom) * 100) },
    { label: daypartLabel('afternoon'), share: Math.round((afternoon / denom) * 100) },
    { label: daypartLabel('evening'), share: Math.round((evening / denom) * 100) },
    { label: daypartLabel('lateNight'), share: Math.round((late / denom) * 100) },
  ];

  const wd = Array.from({ length: 7 }, (_, i) => Math.max(0, Number(weekdaysRaw?.[i] ?? 0)));
  const totalW = wd.reduce((a, b) => a + b, 0);
  const weekendShare = totalW > 0 ? Math.round(((wd[5] + wd[6]) / totalW) * 100) : 0;
  const maxW = wd.reduce((m, v) => (v > m ? v : m), 0);
  const peakDayName = maxW > 0 ? weekdayName(wd.indexOf(maxW)) : null;

  return { hours, maxHourPlays, peakHour, dayparts, weekendShare, peakDayName };
}

/** Deterministic, honest listening archetype derived from the year's real numbers. */
export function deriveListeningPersona(year: YearInListening): ListeningPersona {
  const plays = Math.max(1, year.totals?.plays ?? 0);
  const artists = Math.max(1, year.totals?.artists ?? 0);
  const albums = Math.max(1, year.totals?.albums ?? 0);
  const activeDays = year.totals?.active_days ?? 0;
  const topArtist = year.top_artists?.[0];
  const topTrack = year.top_tracks?.[0];
  const topAlbum = year.top_albums?.[0];
  const streakDays = year.streak?.days ?? 0;
  const discoveries = year.discoveries ?? [];
  const discoveryPlays = discoveries.reduce((s, d) => s + (d.plays ?? 0), 0);

  const loyaltyPct = topArtist ? Math.round((topArtist.plays / plays) * 100) : 0;
  const discoveryPct = Math.round((discoveryPlays / plays) * 100);
  const playsPerArtist = Math.round((plays / artists) * 10) / 10;
  const playsPerAlbum = Math.round((plays / albums) * 10) / 10;

  const clock = summarizeClock(year.hours, year.weekdays, year.top_hour?.hour);
  const lateShare = clock.dayparts.find((d) => d.label === daypartLabel('lateNight'))?.share ?? 0;
  const morningShare = clock.dayparts.find((d) => d.label === daypartLabel('morning'))?.share ?? 0;
  const peakH = clock.peakHour;
  const isNightOwl = lateShare >= 28 || (peakH !== null && (peakH >= 22 || peakH <= 3));
  const isEarlyBird = morningShare >= 34 || (peakH !== null && peakH >= 5 && peakH <= 9);

  const traits: { label: string; value: string }[] = [
    {
      label: i18nT('stats.year.persona.trait.loyalty', { defaultValue: 'Top Artist Loyalty' }),
      value: `${loyaltyPct}%`,
    },
    {
      label: i18nT('stats.year.persona.trait.discovery', { defaultValue: 'Discovery Spark' }),
      value: i18nT('stats.year.persona.trait.discoveryValue', {
        n: discoveries.length,
        defaultValue: '{{n}} new acts',
      }),
    },
    {
      label: i18nT('stats.year.persona.trait.rhythm', { defaultValue: 'Daily Rhythm' }),
      value:
        activeDays > 0
          ? i18nT('stats.year.persona.trait.rhythmPerDay', {
              n: Math.round(plays / activeDays),
              defaultValue: '{{n}} plays/day',
            })
          : i18nT('stats.year.persona.trait.rhythmPlays', {
              n: plays,
              defaultValue: '{{n}} plays',
            }),
    },
  ];

  const soundStatus =
    loyaltyPct >= 35
      ? i18nT('stats.year.persona.soundStatus.hopelesslyDevoted', {
          defaultValue: 'Hopelessly Devoted',
        })
      : discoveries.length >= 8
        ? i18nT('stats.year.persona.soundStatus.explorer', { defaultValue: 'Serial Explorer' })
        : isNightOwl
          ? i18nT('stats.year.persona.soundStatus.situationship', {
              defaultValue: 'In a Midnight Situationship',
            })
          : streakDays >= 14
            ? i18nT('stats.year.persona.soundStatus.committed', {
                defaultValue: 'In a Serious Commitment',
              })
            : artists >= 60
              ? i18nT('stats.year.persona.soundStatus.options', {
                  defaultValue: 'Keeping Options Open',
                })
              : i18nT('stats.year.persona.soundStatus.loyal', {
                  defaultValue: 'Loyal to the Groove',
                });

  const listeningPlace = isNightOwl
    ? i18nT('stats.year.persona.placeShort.neonRain', {
        defaultValue: 'Neon Rain-Lit Late Night Drive',
      })
    : isEarlyBird
      ? i18nT('stats.year.persona.placeShort.sunlitCounter', {
          defaultValue: 'Sunlit Coffee Counter at 7 AM',
        })
      : streakDays >= 21
        ? i18nT('stats.year.persona.placeShort.backstage', {
            defaultValue: 'Backstage Soundcheck Lounge',
          })
        : discoveries.length >= 8
          ? i18nT('stats.year.persona.placeShort.vinylCrate', {
              defaultValue: 'Underground Vinyl Crate Shop',
            })
          : loyaltyPct >= 30
            ? i18nT('stats.year.persona.placeShort.frontRow', {
                defaultValue: 'Front Row Center Under the Strobes',
              })
            : i18nT('stats.year.persona.placeShort.rooftop', {
                defaultValue: 'Golden-Hour Rooftop Listening Room',
              });

  if (streakDays >= 21 || activeDays >= 260) {
    return {
      id: 'iron-streaker',
      title: i18nT('stats.year.persona.ironStreaker.title', {
        defaultValue: 'The Unstoppable Rhythm',
      }),
      tagline: i18nT('stats.year.persona.ironStreaker.tagline', {
        defaultValue: 'Music is not background noise to you. It is the pulse of the day.',
      }),
      description:
        streakDays >= 2
          ? i18nT('stats.year.persona.ironStreaker.descStreak', {
              days: activeDays.toLocaleString(dateLocale()),
              streak: streakDays,
              defaultValue:
                'You kept the needle down for {{days}} days this year, peaking with a {{streak}}-day unbroken streak.',
            })
          : i18nT('stats.year.persona.ironStreaker.desc', {
              days: activeDays.toLocaleString(dateLocale()),
              defaultValue: 'You kept the needle down for {{days}} days this year.',
            }),
      crest: 'flame',
      accent: '#fb923c',
      secondary: '#ef4444',
      soundStatus,
      listeningPlace,
      traits,
    };
  }

  if (loyaltyPct >= 30 || (topTrack && topTrack.plays >= 60)) {
    return {
      id: 'loop-alchemist',
      title: i18nT('stats.year.persona.loopAlchemist.title', { defaultValue: 'The True Devotee' }),
      tagline: i18nT('stats.year.persona.loopAlchemist.tagline', {
        defaultValue: 'When a record hits your soul, you live inside it.',
      }),
      description: topArtist
        ? topTrack
          ? i18nT('stats.year.persona.loopAlchemist.descTrack', {
              artist: topArtist.name,
              pct: loyaltyPct,
              track: topTrack.name,
              plays: topTrack.plays.toLocaleString(dateLocale()),
              defaultValue:
                '{{artist}} claimed {{pct}}% of your entire year, with "{{track}}" spun {{plays}} times.',
            })
          : i18nT('stats.year.persona.loopAlchemist.descArtist', {
              artist: topArtist.name,
              pct: loyaltyPct,
              defaultValue: '{{artist}} claimed {{pct}}% of your entire year.',
            })
        : i18nT('stats.year.persona.loopAlchemist.descFallback', {
            defaultValue: 'You go deep on the songs that matter most.',
          }),
      crest: 'vinyl',
      accent: '#f43f5e',
      secondary: '#f97316',
      soundStatus,
      listeningPlace,
      traits,
    };
  }

  if (isNightOwl) {
    return {
      id: 'midnight-devotee',
      title: i18nT('stats.year.persona.midnightDevotee.title', {
        defaultValue: 'The Midnight Architect',
      }),
      tagline: i18nT('stats.year.persona.midnightDevotee.tagline', {
        defaultValue: 'Your best records come alive after the rest of the world signs off.',
      }),
      description: topArtist
        ? i18nT('stats.year.persona.midnightDevotee.descArtist', {
            artist: topArtist.name,
            defaultValue:
              'Late-night hours carried your soundtrack, with {{artist}} guiding the after-hours sessions.',
          })
        : i18nT('stats.year.persona.midnightDevotee.desc', {
            defaultValue: 'Late-night hours carried your soundtrack.',
          }),
      crest: 'moon',
      accent: '#818cf8',
      secondary: '#c084fc',
      soundStatus,
      listeningPlace,
      traits,
    };
  }

  if (discoveryPct >= 22 || discoveries.length >= 8) {
    return {
      id: 'first-listen-scout',
      title: i18nT('stats.year.persona.firstListenScout.title', {
        defaultValue: 'The Crate-Digging Scout',
      }),
      tagline: i18nT('stats.year.persona.firstListenScout.tagline', {
        defaultValue: 'Always chasing the next obsession before anyone else catches on.',
      }),
      description: i18nT('stats.year.persona.firstListenScout.desc', {
        n: discoveries.length,
        pct: discoveryPct,
        defaultValue:
          "You welcomed {{n}} brand-new artists into your listening history, feeding {{pct}}% of your year's plays.",
      }),
      crest: 'compass',
      accent: '#14b8a6',
      secondary: '#38bdf8',
      soundStatus,
      listeningPlace,
      traits,
    };
  }

  if (artists >= 80 && playsPerArtist < 12) {
    return {
      id: 'sonic-nomad',
      title: i18nT('stats.year.persona.sonicNomad.title', { defaultValue: 'The Sonic Nomad' }),
      tagline: i18nT('stats.year.persona.sonicNomad.tagline', {
        defaultValue: 'No single lane can hold your taste for long.',
      }),
      description: i18nT('stats.year.persona.sonicNomad.desc', {
        artists: artists.toLocaleString(dateLocale()),
        albums: albums.toLocaleString(dateLocale()),
        defaultValue:
          'You wandered across {{artists}} distinct artists and {{albums}} albums without ever getting stuck in a rut.',
      }),
      crest: 'prism',
      accent: '#ec4899',
      secondary: '#8b5cf6',
      soundStatus,
      listeningPlace,
      traits,
    };
  }

  if (isEarlyBird) {
    return {
      id: 'dawn-chaser',
      title: i18nT('stats.year.persona.dawnChaser.title', { defaultValue: 'The Dawn Chaser' }),
      tagline: i18nT('stats.year.persona.dawnChaser.tagline', {
        defaultValue: 'You set the tone of the day before the first coffee cools.',
      }),
      description: topArtist
        ? i18nT('stats.year.persona.dawnChaser.descArtist', {
            artist: topArtist.name,
            defaultValue:
              'Morning sessions led your clock, with {{artist}} soundtracking your starts.',
          })
        : i18nT('stats.year.persona.dawnChaser.desc', {
            defaultValue: 'Morning sessions led your clock.',
          }),
      crest: 'sun',
      accent: '#facc15',
      secondary: '#fb923c',
      soundStatus,
      listeningPlace,
      traits,
    };
  }

  if (topAlbum && (topAlbum.plays >= 60 || playsPerAlbum >= 10)) {
    return {
      id: 'album-purist',
      title: i18nT('stats.year.persona.albumPurist.title', { defaultValue: 'The Album Purist' }),
      tagline: i18nT('stats.year.persona.albumPurist.tagline', {
        defaultValue:
          'Track one to the closing fade. You listen the way records were meant to be heard.',
      }),
      description: i18nT('stats.year.persona.albumPurist.desc', {
        album: topAlbum.name,
        plays: topAlbum.plays.toLocaleString(dateLocale()),
        defaultValue: '"{{album}}" anchored your shelves with {{plays}} plays across your year.',
      }),
      crest: 'stack',
      accent: '#eab308',
      secondary: '#f59e0b',
      soundStatus,
      listeningPlace,
      traits,
    };
  }

  return {
    id: 'golden-hour',
    title: i18nT('stats.year.persona.goldenHour.title', {
      defaultValue: 'The Curated Collector',
    }),
    tagline: i18nT('stats.year.persona.goldenHour.tagline', {
      defaultValue: 'A balanced shelf, owned on your own terms, played with intent.',
    }),
    description: i18nT('stats.year.persona.goldenHour.desc', {
      plays: plays.toLocaleString(dateLocale()),
      artists: artists.toLocaleString(dateLocale()),
      defaultValue:
        '{{plays}} plays across {{artists}} artists, every song living right in your own library.',
    }),
    crest: 'pulse',
    accent: '#22c55e',
    secondary: '#06b6d4',
    soundStatus,
    listeningPlace,
    traits,
  };
}

/** Deterministic "Guess Your #1 Song" quiz from top_tracks (up to 4 options). */
export function buildSongQuiz(year: YearInListening): SongQuiz | null {
  const pool = (year.top_tracks ?? []).slice(0, 6);
  if (pool.length < 3) return null;
  const winner = pool[0];
  const contenders = pool.slice(1, 4);
  const raw: SongQuizOption[] = [winner, ...contenders].map((t, idx) => ({
    name: t.name,
    artist: t.artist ?? '',
    album: t.album ?? null,
    plays: t.plays,
    imageUrl: t.image_url ?? null,
    isWinner: idx === 0,
  }));
  // Deterministic shuffle seeded by winner name length + plays so option 0 isn't always the answer
  const seed = (winner.name.length * 7 + winner.plays * 13) % raw.length;
  const options = raw.map((_, i) => raw[(i + seed) % raw.length]);
  const winnerIndex = options.findIndex((o) => o.isWinner);
  const clue = winner.album
    ? i18nT('stats.year.persona.quiz.clueAlbum', {
        plays: winner.plays.toLocaleString(dateLocale()),
        album: winner.album,
        defaultValue: 'Hint: You pressed play {{plays}} times from "{{album}}".',
      })
    : i18nT('stats.year.persona.quiz.clue', {
        plays: winner.plays.toLocaleString(dateLocale()),
        defaultValue: 'Hint: You pressed play {{plays}} times.',
      });
  return { options, winnerIndex, clue };
}

const CARD_PALETTES: [string, string][] = [
  ['#facc15', '#f43f5e'],
  ['#38bdf8', '#a855f7'],
  ['#34d399', '#06b6d4'],
  ['#fb923c', '#ec4899'],
  ['#c084fc', '#6366f1'],
];

/** Build collectible Top 5 Artist Trading Cards with rarity, power rating, and top track. */
export function buildTradingCards(year: YearInListening): ArtistTradingCard[] {
  const totalPlays = Math.max(1, year.totals?.plays ?? 0);
  const artists = (year.top_artists ?? []).slice(0, 5);
  const topPlays = Math.max(1, artists[0]?.plays ?? 1);
  const yr = (year.period?.end ?? '').slice(0, 4) || String(new Date().getFullYear());
  return artists.map((artist, idx) => {
    const rank = idx + 1;
    const sharePct = Math.max(1, Math.round((artist.plays / totalPlays) * 100));
    const ratio = artist.plays / topPlays;
    const power = Math.min(
      99,
      Math.max(58, Math.round(62 + ratio * 30 + artist.months_on_top * 2)),
    );
    const rarity: CardRarity =
      rank === 1
        ? 'MYTHIC'
        : rank === 2
          ? 'DIAMOND'
          : rank === 3
            ? 'GOLD'
            : rank === 4
              ? 'SILVER'
              : 'FOIL';
    const [accent, secondary] = CARD_PALETTES[idx % CARD_PALETTES.length];
    return {
      rank,
      name: artist.name,
      plays: artist.plays,
      sharePct,
      monthsOnTop: artist.months_on_top ?? 0,
      power,
      rarity,
      topTrack: artist.top_track ?? null,
      imageUrl: artist.image_url ?? null,
      accent,
      secondary,
      edition: `${yr} · #0${rank}/0${artists.length}`,
    };
  });
}

/** Compute Listening Age and Musical Time Machine era summary from album release decades. */
export function deriveListeningAge(year: YearInListening): ListeningAgeSummary | null {
  const decades = (year.decades ?? []).filter((d) => d.plays > 0);
  const avg = year.release_year_avg;
  if (!decades.length || !avg || !Number.isFinite(avg)) return null;
  const refYear = Number((year.period?.end ?? '').slice(0, 4)) || new Date().getFullYear();
  // Anchor: someone whose weighted average track is from today reads as 19; every
  // year back in catalog history adds ~0.9 years of musical age (clamped 16..88).
  const yearsBack = Math.max(0, refYear - avg);
  const listeningAge = Math.min(88, Math.max(16, Math.round(19 + yearsBack * 0.9)));
  const topDecade = decades.reduce(
    (best, cur) => (cur.plays > best.plays ? cur : best),
    decades[0],
  );

  let eraTitle = i18nT('stats.year.persona.age.now.title', { defaultValue: 'Right-Now Wave' });
  let eraBlurb = i18nT('stats.year.persona.age.now.blurb', {
    defaultValue: 'Your ears live on the bleeding edge of brand-new releases.',
  });
  if (avg < 1980) {
    eraTitle = i18nT('stats.year.persona.age.analog.title', {
      defaultValue: 'Analog Vinyl Legend',
    });
    eraBlurb = i18nT('stats.year.persona.age.analog.blurb', {
      defaultValue: 'Warm tape saturation, timeless grooves, and golden-era studio craft.',
    });
  } else if (avg < 1990) {
    eraTitle = i18nT('stats.year.persona.age.eighty.title', {
      defaultValue: 'Neon Cassette Classic',
    });
    eraBlurb = i18nT('stats.year.persona.age.eighty.blurb', {
      defaultValue: 'Big synths, iconic hooks, and high-voltage eighties energy.',
    });
  } else if (avg < 2000) {
    eraTitle = i18nT('stats.year.persona.age.nineties.title', {
      defaultValue: '90s Golden Era Soul',
    });
    eraBlurb = i18nT('stats.year.persona.age.nineties.blurb', {
      defaultValue: 'Your soundtrack is anchored in raw, era-defining nineties records.',
    });
  } else if (avg < 2010) {
    eraTitle = i18nT('stats.year.persona.age.y2k.title', { defaultValue: 'Y2K Time Traveler' });
    eraBlurb = i18nT('stats.year.persona.age.y2k.blurb', {
      defaultValue: 'Burned CDs, iconic 2000s anthems, and zero skips from that decade.',
    });
  } else if (avg < 2020) {
    eraTitle = i18nT('stats.year.persona.age.tens.title', {
      defaultValue: '2010s Peak Nostalgia',
    });
    eraBlurb = i18nT('stats.year.persona.age.tens.blurb', {
      defaultValue: 'Festival peaks, genre-blending classics, and peak 2010s replay value.',
    });
  }

  return {
    releaseYear: avg,
    listeningAge,
    eraTitle,
    eraBlurb,
    dominantDecade: topDecade.label,
    decades,
  };
}

/** Spotify-2026-inspired Sound Status: your listening relationship status. */
export function deriveSoundStatusDetail(year: YearInListening): SoundStatusDetail {
  const plays = Math.max(1, year.totals?.plays ?? 0);
  const artists = year.top_artists ?? [];
  const top1 = artists[0];
  const top2 = artists[1];
  const loyaltyPct = top1 ? Math.round((top1.plays / plays) * 100) : 0;
  const closeRivals = Boolean(top1 && top2 && top2.plays / Math.max(1, top1.plays) >= 0.52);
  const discoveries = (year.discoveries ?? []).length;
  const clock = summarizeClock(year.hours, year.weekdays, year.top_hour?.hour);
  const lateShare = clock.dayparts.find((d) => d.label === daypartLabel('lateNight'))?.share ?? 0;

  if (closeRivals && top1 && top2) {
    return {
      kind: 'triangle',
      label: i18nT('stats.year.persona.soundStatusDetail.triangle.label', {
        defaultValue: 'Love Triangle',
      }),
      headline: i18nT('stats.year.persona.soundStatusDetail.triangle.headline', {
        artist: top1.name,
        rival: top2.name,
        defaultValue: 'Torn between {{artist}} & {{rival}}',
      }),
      description: i18nT('stats.year.persona.soundStatusDetail.triangle.description', {
        plays: top1.plays.toLocaleString(dateLocale()),
        rivalPlays: top2.plays.toLocaleString(dateLocale()),
        defaultValue:
          'You kept bouncing back and forth all year — {{plays}} plays vs. {{rivalPlays}} plays, and neither would let go.',
      }),
      featured: [top1, top2].map((a) => ({
        name: a.name,
        imageUrl: a.image_url ?? null,
        plays: a.plays,
      })),
    };
  }

  if (loyaltyPct >= 30 && top1) {
    return {
      kind: 'devoted',
      label: i18nT('stats.year.persona.soundStatus.hopelesslyDevoted', {
        defaultValue: 'Hopelessly Devoted',
      }),
      headline: i18nT('stats.year.persona.soundStatusDetail.devoted.headline', {
        artist: top1.name,
        defaultValue: 'All in on {{artist}}',
      }),
      description: i18nT('stats.year.persona.soundStatusDetail.devoted.description', {
        pct: loyaltyPct,
        defaultValue:
          '{{pct}}% of your entire year belonged to one artist. When you fall for a sound, nobody else even comes close.',
      }),
      featured: [{ name: top1.name, imageUrl: top1.image_url ?? null, plays: top1.plays }],
    };
  }

  if (discoveries >= 8) {
    return {
      kind: 'explorer',
      label: i18nT('stats.year.persona.soundStatusDetail.explorer.label', {
        defaultValue: 'Single & Exploring',
      }),
      headline: i18nT('stats.year.persona.soundStatusDetail.explorer.headline', {
        n: discoveries,
        defaultValue: '{{n}} brand-new obsessions',
      }),
      description: i18nT('stats.year.persona.soundStatusDetail.explorer.description', {
        n: discoveries,
        defaultValue:
          'You refused to settle down — welcoming {{n}} new artists into your library history for the very first time.',
      }),
      featured: artists.slice(0, 2).map((a) => ({
        name: a.name,
        imageUrl: a.image_url ?? null,
        plays: a.plays,
      })),
    };
  }

  if (
    lateShare >= 28 ||
    (clock.peakHour !== null && (clock.peakHour >= 22 || clock.peakHour <= 3))
  ) {
    return {
      kind: 'situationship',
      label: i18nT('stats.year.persona.soundStatusDetail.situationship.label', {
        defaultValue: 'Midnight Situationship',
      }),
      headline: i18nT('stats.year.persona.soundStatusDetail.situationship.headline', {
        defaultValue: 'Only texting back after 10pm',
      }),
      description: top1
        ? i18nT('stats.year.persona.soundStatusDetail.situationship.descArtist', {
            artist: top1.name,
            defaultValue:
              'Your real soundtrack wakes up when the city goes quiet, usually with {{artist}} on repeat.',
          })
        : i18nT('stats.year.persona.soundStatusDetail.situationship.desc', {
            defaultValue: 'Your real soundtrack wakes up when the city goes quiet.',
          }),
      featured: top1
        ? [{ name: top1.name, imageUrl: top1.image_url ?? null, plays: top1.plays }]
        : [],
    };
  }

  if ((year.totals?.artists ?? 0) >= 65) {
    return {
      kind: 'nomad',
      label: i18nT('stats.year.persona.soundStatus.options', {
        defaultValue: 'Keeping Options Open',
      }),
      headline: i18nT('stats.year.persona.soundStatusDetail.nomad.headline', {
        n: (year.totals?.artists ?? 0).toLocaleString(dateLocale()),
        defaultValue: '{{n}} artists in rotation',
      }),
      description: i18nT('stats.year.persona.soundStatusDetail.nomad.description', {
        defaultValue:
          'Every week had a different vibe, a different lane, and zero fear of switching moods mid-commute.',
      }),
      featured: artists.slice(0, 2).map((a) => ({
        name: a.name,
        imageUrl: a.image_url ?? null,
        plays: a.plays,
      })),
    };
  }

  return {
    kind: 'committed',
    label: i18nT('stats.year.persona.soundStatus.committed', {
      defaultValue: 'In a Serious Commitment',
    }),
    headline: top1
      ? i18nT('stats.year.persona.soundStatusDetail.committed.headlineArtist', {
          artist: top1.name,
          defaultValue: 'Steady all year with {{artist}}',
        })
      : i18nT('stats.year.persona.soundStatusDetail.committed.headline', {
          defaultValue: 'Steady with your favorites',
        }),
    description: i18nT('stats.year.persona.soundStatusDetail.committed.description', {
      n: (year.totals?.active_days ?? 0).toLocaleString(dateLocale()),
      defaultValue: '{{n}} days of showing up and pressing play on the shelf you actually own.',
    }),
    featured: top1
      ? [{ name: top1.name, imageUrl: top1.image_url ?? null, plays: top1.plays }]
      : [],
  };
}

/** Atmospheric Listening Place scene matched to your clock, loyalty, and discovery rhythm. */
export function deriveListeningPlaceDetail(year: YearInListening): ListeningPlaceDetail {
  const clock = summarizeClock(year.hours, year.weekdays, year.top_hour?.hour);
  const lateShare = clock.dayparts.find((d) => d.label === daypartLabel('lateNight'))?.share ?? 0;
  const morningShare = clock.dayparts.find((d) => d.label === daypartLabel('morning'))?.share ?? 0;
  const peakH = clock.peakHour;
  const topGenre =
    year.top_genres?.[0]?.genre ??
    i18nT('stats.year.persona.placeDetail.fallbackGenre', {
      defaultValue: 'your favorite records',
    });
  const topArtist =
    year.top_artists?.[0]?.name ??
    i18nT('stats.year.persona.placeDetail.fallbackArtist', { defaultValue: 'your #1 artist' });
  const discoveries = (year.discoveries ?? []).length;
  const streak = year.streak?.days ?? 0;

  if (lateShare >= 26 || (peakH !== null && (peakH >= 22 || peakH <= 3))) {
    return {
      scene: 'neon-rain',
      title: i18nT('stats.year.persona.placeDetail.neonRain.title', {
        defaultValue: 'Midnight Rain-Lit Highway',
      }),
      subtitle: i18nT('stats.year.persona.placeDetail.neonRain.subtitle', {
        defaultValue: 'Wet asphalt, neon reflections, and zero speed limits.',
      }),
      atmosphere: i18nT('stats.year.persona.placeDetail.neonRain.atmosphere', {
        genre: topGenre,
        artist: topArtist,
        defaultValue:
          'Your after-hours rotation of {{genre}} and {{artist}} sounds like cruising through sodium streetlights at 1 AM.',
      }),
      coordinates: i18nT('stats.year.persona.placeDetail.neonRain.coordinates', {
        defaultValue: '35.6762° N · AFTER HOURS',
      }),
      palette: ['#060b1f', '#22d3ee', '#f43f5e'],
    };
  }

  if (morningShare >= 30 || (peakH !== null && peakH >= 5 && peakH <= 10)) {
    return {
      scene: 'sunrise-cafe',
      title: i18nT('stats.year.persona.placeDetail.sunriseCafe.title', {
        defaultValue: 'Sunlit Corner Café at 7 AM',
      }),
      subtitle: i18nT('stats.year.persona.placeDetail.sunriseCafe.subtitle', {
        defaultValue: 'Warm espresso steam, golden window rays, and fresh momentum.',
      }),
      atmosphere: i18nT('stats.year.persona.placeDetail.sunriseCafe.atmosphere', {
        artist: topArtist,
        defaultValue:
          'You set the tone early — kicking off mornings with {{artist}} before the rest of the world hits play.',
      }),
      coordinates: i18nT('stats.year.persona.placeDetail.sunriseCafe.coordinates', {
        defaultValue: '48.8566° N · GOLDEN MORNING',
      }),
      palette: ['#24130a', '#facc15', '#fb923c'],
    };
  }

  if (discoveries >= 8) {
    return {
      scene: 'vinyl-lounge',
      title: i18nT('stats.year.persona.placeDetail.vinylLounge.title', {
        defaultValue: 'Underground Crate-Digger Lounge',
      }),
      subtitle: i18nT('stats.year.persona.placeDetail.vinylLounge.subtitle', {
        defaultValue: 'Warm tube amps, hidden B-sides, and stacks of fresh wax.',
      }),
      atmosphere: i18nT('stats.year.persona.placeDetail.vinylLounge.atmosphere', {
        n: discoveries,
        defaultValue:
          '{{n}} brand-new artists joined your rotation this year — pure late-evening record-shop discovery energy.',
      }),
      coordinates: i18nT('stats.year.persona.placeDetail.vinylLounge.coordinates', {
        defaultValue: '51.5072° N · DEEP CUTS',
      }),
      palette: ['#180c1f', '#a855f7', '#14b8a6'],
    };
  }

  if (streak >= 14) {
    return {
      scene: 'backstage-strobe',
      title: i18nT('stats.year.persona.placeDetail.backstageStrobe.title', {
        defaultValue: 'Backstage Soundcheck Arena',
      }),
      subtitle: i18nT('stats.year.persona.placeDetail.backstageStrobe.subtitle', {
        defaultValue: 'Sub-bass rumbling through the floor, lasers cutting the haze.',
      }),
      atmosphere: i18nT('stats.year.persona.placeDetail.backstageStrobe.atmosphere', {
        streak,
        artist: topArtist,
        defaultValue:
          'A {{streak}}-day unbroken streak with {{artist}} headlining — pure front-row mainstage devotion.',
      }),
      coordinates: i18nT('stats.year.persona.placeDetail.backstageStrobe.coordinates', {
        defaultValue: '34.0522° N · MAIN STAGE',
      }),
      palette: ['#1a0614', '#f43f5e', '#38bdf8'],
    };
  }

  return {
    scene: 'rooftop-sunset',
    title: i18nT('stats.year.persona.placeDetail.rooftopSunset.title', {
      defaultValue: 'Golden-Hour Rooftop Terrace',
    }),
    subtitle: i18nT('stats.year.persona.placeDetail.rooftopSunset.subtitle', {
      defaultValue: 'City skyline glowing violet, speakers wide open at dusk.',
    }),
    atmosphere: i18nT('stats.year.persona.placeDetail.rooftopSunset.atmosphere', {
      genre: topGenre,
      artist: topArtist,
      defaultValue:
        'Anchored by {{genre}} and {{artist}}, your year lived in that sweet spot where afternoon turns to electric evening.',
    }),
    coordinates: i18nT('stats.year.persona.placeDetail.rooftopSunset.coordinates', {
      defaultValue: '40.7128° N · GOLDEN HOUR',
    }),
    palette: ['#1b0b22', '#f97316', '#ec4899'],
  };
}

/** Spotify-2026-inspired "Your Year as a Book": generates a custom hardcover book from your year. */
export function deriveYearBook(year: YearInListening): YearBookDetail {
  const persona = deriveListeningPersona(year);
  const age = deriveListeningAge(year);
  const topArtist =
    year.top_artists?.[0]?.name ??
    i18nT('stats.year.persona.book.fallbackArtist', { defaultValue: 'Sound' });
  const topTrack = year.top_tracks?.[0]?.name;
  const topGenre =
    year.top_genres?.[0]?.genre ??
    i18nT('stats.year.persona.book.fallbackGenre', { defaultValue: 'Eclectic Cuts' });
  const yr = (year.period?.end ?? '').slice(0, 4) || String(new Date().getFullYear());
  const chapters = Math.max(1, (year.months ?? []).filter((m) => m.plays > 0).length);

  const titleByPersona: Record<string, [string, string]> = {
    'iron-streaker': [
      i18nT('stats.year.persona.book.ironStreaker.title', { defaultValue: 'Never Off Air' }),
      i18nT('stats.year.persona.book.ironStreaker.subtitle', {
        n: year.streak?.days ?? chapters,
        defaultValue: 'A {{n}}-Day Unbroken Signal',
      }),
    ],
    'loop-alchemist': [
      i18nT('stats.year.persona.book.loopAlchemist.title', {
        artist: topArtist,
        defaultValue: 'The Gospel of {{artist}}',
      }),
      i18nT('stats.year.persona.book.loopAlchemist.subtitle', {
        defaultValue: 'And Other Songs You Refused to Skip',
      }),
    ],
    'midnight-devotee': [
      i18nT('stats.year.persona.book.midnightDevotee.title', {
        defaultValue: 'Notes After Midnight',
      }),
      i18nT('stats.year.persona.book.midnightDevotee.subtitle', {
        genre: topGenre,
        defaultValue: 'Late-Night Frequencies in {{genre}}',
      }),
    ],
    'first-listen-scout': [
      i18nT('stats.year.persona.book.firstListenScout.title', {
        defaultValue: "The Crate Digger's Almanac",
      }),
      i18nT('stats.year.persona.book.firstListenScout.subtitle', {
        n: (year.discoveries ?? []).length,
        defaultValue: '{{n}} New Worlds Discovered',
      }),
    ],
    'sonic-nomad': [
      i18nT('stats.year.persona.book.sonicNomad.title', { defaultValue: 'Passport to Nowhere' }),
      i18nT('stats.year.persona.book.sonicNomad.subtitle', {
        n: (year.totals?.artists ?? 0).toLocaleString(dateLocale()),
        defaultValue: '{{n}} Voices in One Year',
      }),
    ],
    'dawn-chaser': [
      i18nT('stats.year.persona.book.dawnChaser.title', {
        defaultValue: 'First Light, Loud Speakers',
      }),
      i18nT('stats.year.persona.book.dawnChaser.subtitle', {
        artist: topArtist,
        defaultValue: 'Morning Rituals & {{artist}}',
      }),
    ],
    'album-purist': [
      i18nT('stats.year.persona.book.albumPurist.title', {
        defaultValue: 'Side A to the Run-Out Groove',
      }),
      i18nT('stats.year.persona.book.albumPurist.subtitle', {
        defaultValue: 'Living Inside Full Records',
      }),
    ],
    'golden-hour': [
      i18nT('stats.year.persona.book.goldenHour.title', { defaultValue: 'The Curated Shelf' }),
      i18nT('stats.year.persona.book.goldenHour.subtitle', {
        defaultValue: 'Owned, Played, and Remembered',
      }),
    ],
  };

  const [title, subtitle] = titleByPersona[persona.id] ?? [
    i18nT('stats.year.persona.book.fallbackTitle', {
      year: yr,
      defaultValue: 'The Sound of {{year}}',
    }),
    i18nT('stats.year.persona.book.fallbackSubtitle', {
      artist: topArtist,
      defaultValue: 'Featuring {{artist}}',
    }),
  ];

  const blurbValues = {
    plays: (year.totals?.plays ?? 0).toLocaleString(dateLocale()),
    chapters,
    year: yr,
    artist: topArtist,
    track: topTrack ?? '',
    decade: age?.dominantDecade ?? '',
    era: age?.eraTitle ?? '',
  };
  const blurb =
    topTrack && age
      ? i18nT('stats.year.persona.book.blurbTrackEra', {
          ...blurbValues,
          defaultValue:
            'Spanning {{plays}} plays across {{chapters}} active chapters, this {{year}} edition chronicles a year defined by {{artist}} and the undeniable pull of "{{track}}". Its ears stayed tuned to the {{decade}} ({{era}}).',
        })
      : topTrack
        ? i18nT('stats.year.persona.book.blurbTrack', {
            ...blurbValues,
            defaultValue:
              'Spanning {{plays}} plays across {{chapters}} active chapters, this {{year}} edition chronicles a year defined by {{artist}} and the undeniable pull of "{{track}}".',
          })
        : age
          ? i18nT('stats.year.persona.book.blurbEra', {
              ...blurbValues,
              defaultValue:
                'Spanning {{plays}} plays across {{chapters}} active chapters, this {{year}} edition chronicles a year defined by {{artist}}. Its ears stayed tuned to the {{decade}} ({{era}}).',
            })
          : i18nT('stats.year.persona.book.blurb', {
              ...blurbValues,
              defaultValue:
                'Spanning {{plays}} plays across {{chapters}} active chapters, this {{year}} edition chronicles a year defined by {{artist}}.',
            });

  return {
    title,
    subtitle,
    edition: i18nT('stats.year.persona.book.edition', {
      year: yr,
      defaultValue: 'FIRST EDITION · {{year}}',
    }),
    chapters,
    genreTag: topGenre.toUpperCase(),
    blurb,
    coverFrom: persona.accent,
    coverTo: persona.secondary,
    foilColor: '#fde68a',
  };
}

/**
 * Smooth exponential beat pulse (0..1) at timestamp `timeSec` for a given BPM & phase offset.
 * Peaks sharply to 1 on every beat and decays smoothly, powering beat-synced rings and glow.
 */
export function beatPulseAt(timeSec: number, bpm = 118, offsetSec = 0): number {
  const safeBpm = Number.isFinite(bpm) && bpm > 40 && bpm < 240 ? bpm : 118;
  const period = 60 / safeBpm;
  const phase = ((((timeSec - offsetSec) % period) + period) % period) / period;
  return Math.pow(1 - phase, 2.8);
}
