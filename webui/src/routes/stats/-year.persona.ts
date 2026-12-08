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
    label: 'Opening',
  },
  totals: {
    accent: '#38bdf8',
    secondary: '#6366f1',
    tertiary: '#34d399',
    bgFrom: '#060c18',
    bgMid: '#0d1b38',
    bgTo: '#070c16',
    label: 'Your Volume',
  },
  months: {
    accent: '#f59e0b',
    secondary: '#ec4899',
    tertiary: '#fb7185',
    bgFrom: '#160912',
    bgMid: '#24101e',
    bgTo: '#0e070c',
    label: 'Musical Eras',
  },
  'artist-sprint': {
    accent: '#38bdf8',
    secondary: '#f43f5e',
    tertiary: '#facc15',
    bgFrom: '#060c1b',
    bgMid: '#121d3c',
    bgTo: '#050812',
    label: 'Artist Race',
  },
  'top-artist': {
    accent: '#f43f5e',
    secondary: '#f97316',
    tertiary: '#eab308',
    bgFrom: '#1a070d',
    bgMid: '#2f0e1b',
    bgTo: '#0f060a',
    label: 'Number One',
  },
  'artist-countdown': {
    accent: '#a855f7',
    secondary: '#ec4899',
    tertiary: '#38bdf8',
    bgFrom: '#11081e',
    bgMid: '#1e1036',
    bgTo: '#0a0614',
    label: 'Top Artists',
  },
  'trading-cards': {
    accent: '#facc15',
    secondary: '#a855f7',
    tertiary: '#38bdf8',
    bgFrom: '#0c081a',
    bgMid: '#1d1338',
    bgTo: '#070512',
    label: 'Trading Cards',
  },
  'top-albums': {
    accent: '#eab308',
    secondary: '#f97316',
    tertiary: '#fde047',
    bgFrom: '#171005',
    bgMid: '#271b09',
    bgTo: '#0d0904',
    label: 'Top Albums',
  },
  'song-quiz': {
    accent: '#c084fc',
    secondary: '#38bdf8',
    tertiary: '#22c55e',
    bgFrom: '#0d071d',
    bgMid: '#1a1138',
    bgTo: '#070514',
    label: 'Top Song Quiz',
  },
  'top-track': {
    accent: '#10b981',
    secondary: '#06b6d4',
    tertiary: '#a3e635',
    bgFrom: '#051612',
    bgMid: '#0b2a22',
    bgTo: '#040e0c',
    label: 'On Repeat',
  },
  'song-countdown': {
    accent: '#06b6d4',
    secondary: '#3b82f6',
    tertiary: '#2dd4bf',
    bgFrom: '#05121a',
    bgMid: '#0a2233',
    bgTo: '#040b11',
    label: 'Top Songs',
  },
  'top-genre': {
    accent: '#ec4899',
    secondary: '#8b5cf6',
    tertiary: '#fb923c',
    bgFrom: '#180717',
    bgMid: '#2c0f2b',
    bgTo: '#0e0510',
    label: 'Your Sound',
  },
  'listening-age': {
    accent: '#fb923c',
    secondary: '#f43f5e',
    tertiary: '#facc15',
    bgFrom: '#160a08',
    bgMid: '#2a130e',
    bgTo: '#0c0605',
    label: 'Time Machine',
  },
  discoveries: {
    accent: '#14b8a6',
    secondary: '#22c55e',
    tertiary: '#38bdf8',
    bgFrom: '#051515',
    bgMid: '#0b2827',
    bgTo: '#040d0e',
    label: 'Discoveries',
  },
  streak: {
    accent: '#fb923c',
    secondary: '#ef4444',
    tertiary: '#facc15',
    bgFrom: '#1b0b05',
    bgMid: '#311509',
    bgTo: '#100704',
    label: 'Streak',
  },
  'busiest-day': {
    accent: '#e879f9',
    secondary: '#6366f1',
    tertiary: '#f43f5e',
    bgFrom: '#15081d',
    bgMid: '#261136',
    bgTo: '#0c0512',
    label: 'Biggest Day',
  },
  calendar: {
    accent: '#34d399',
    secondary: '#10b981',
    tertiary: '#38bdf8',
    bgFrom: '#05130e',
    bgMid: '#0b241b',
    bgTo: '#040c09',
    label: 'Year Calendar',
  },
  when: {
    accent: '#818cf8',
    secondary: '#38bdf8',
    tertiary: '#c084fc',
    bgFrom: '#080b1c',
    bgMid: '#131838',
    bgTo: '#060814',
    label: 'Sound Clock',
  },
  'listening-place': {
    accent: '#22d3ee',
    secondary: '#f43f5e',
    tertiary: '#a855f7',
    bgFrom: '#050816',
    bgMid: '#111632',
    bgTo: '#04060f',
    label: 'Listening Place',
  },
  'sound-status': {
    accent: '#fb7185',
    secondary: '#facc15',
    tertiary: '#c084fc',
    bgFrom: '#1a0612',
    bgMid: '#300b22',
    bgTo: '#0f040b',
    label: 'Sound Status',
  },
  'year-book': {
    accent: '#f59e0b',
    secondary: '#fb7185',
    tertiary: '#38bdf8',
    bgFrom: '#140c06',
    bgMid: '#26170c',
    bgTo: '#0b0704',
    label: 'Your Year as a Book',
  },
  persona: {
    accent: '#facc15',
    secondary: '#ec4899',
    tertiary: '#38bdf8',
    bgFrom: '#140b1c',
    bgMid: '#251434',
    bgTo: '#0c0612',
    label: 'Listening DNA',
  },
  receipt: {
    accent: '#34d399',
    secondary: '#facc15',
    tertiary: '#38bdf8',
    bgFrom: '#090e0e',
    bgMid: '#111d1d',
    bgTo: '#060a0a',
    label: 'Your Receipt',
  },
  card: {
    accent: '#22c55e',
    secondary: '#8b5cf6',
    tertiary: '#38bdf8',
    bgFrom: '#080c10',
    bgMid: '#101820',
    bgTo: '#06090c',
    label: 'Keepsake Studio',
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

const WEEKDAY_NAMES = [
  'Monday',
  'Tuesday',
  'Wednesday',
  'Thursday',
  'Friday',
  'Saturday',
  'Sunday',
];

/** Real-world perspective for total minutes listened. */
export function describeTimeComparison(minutes: number): string {
  if (!Number.isFinite(minutes) || minutes < 60) return '';
  const albums = Math.round(minutes / 42);
  const flights = Math.round((minutes / 60 / 13) * 10) / 10;
  if (minutes >= 14_400) {
    return `Roughly ${albums.toLocaleString()} full vinyl albums spun front to back, or ${flights.toLocaleString()} nonstop flights from New York to Tokyo.`;
  }
  if (minutes >= 1_440) {
    return `Enough music to spin roughly ${albums.toLocaleString()} full albums back to back.`;
  }
  const hours = Math.round(minutes / 60);
  return `That is ${hours.toLocaleString()} full ${hours === 1 ? 'hour' : 'hours'} with music in the room.`;
}

/** Group the 12-month strip into four seasonal eras with each season's #1 artist. */
export function summarizeSeasons(months: YearMonth[]): SeasonEra[] {
  const buckets: Record<
    SeasonEra['key'],
    { label: string; plays: number; artists: Map<string, number> }
  > = {
    winter: { label: 'Winter', plays: 0, artists: new Map() },
    spring: { label: 'Spring', plays: 0, artists: new Map() },
    summer: { label: 'Summer', plays: 0, artists: new Map() },
    autumn: { label: 'Autumn', plays: 0, artists: new Map() },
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
    { label: 'Morning', share: Math.round((morning / denom) * 100) },
    { label: 'Afternoon', share: Math.round((afternoon / denom) * 100) },
    { label: 'Evening', share: Math.round((evening / denom) * 100) },
    { label: 'Late Night', share: Math.round((late / denom) * 100) },
  ];

  const wd = Array.from({ length: 7 }, (_, i) => Math.max(0, Number(weekdaysRaw?.[i] ?? 0)));
  const totalW = wd.reduce((a, b) => a + b, 0);
  const weekendShare = totalW > 0 ? Math.round(((wd[5] + wd[6]) / totalW) * 100) : 0;
  const maxW = wd.reduce((m, v) => (v > m ? v : m), 0);
  const peakDayName = maxW > 0 ? WEEKDAY_NAMES[wd.indexOf(maxW)] : null;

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
  const lateShare = clock.dayparts.find((d) => d.label === 'Late Night')?.share ?? 0;
  const morningShare = clock.dayparts.find((d) => d.label === 'Morning')?.share ?? 0;
  const peakH = clock.peakHour;
  const isNightOwl = lateShare >= 28 || (peakH !== null && (peakH >= 22 || peakH <= 3));
  const isEarlyBird = morningShare >= 34 || (peakH !== null && peakH >= 5 && peakH <= 9);

  const traits: { label: string; value: string }[] = [
    { label: 'Top Artist Loyalty', value: `${loyaltyPct}%` },
    { label: 'Discovery Spark', value: `${discoveries.length} new acts` },
    {
      label: 'Daily Rhythm',
      value: activeDays > 0 ? `${Math.round(plays / activeDays)} plays/day` : `${plays} plays`,
    },
  ];

  const soundStatus =
    loyaltyPct >= 35
      ? 'Hopelessly Devoted'
      : discoveries.length >= 8
        ? 'Serial Explorer'
        : isNightOwl
          ? 'In a Midnight Situationship'
          : streakDays >= 14
            ? 'In a Serious Commitment'
            : artists >= 60
              ? 'Keeping Options Open'
              : 'Loyal to the Groove';

  const listeningPlace = isNightOwl
    ? 'Neon Rain-Lit Late Night Drive'
    : isEarlyBird
      ? 'Sunlit Coffee Counter at 7 AM'
      : streakDays >= 21
        ? 'Backstage Soundcheck Lounge'
        : discoveries.length >= 8
          ? 'Underground Vinyl Crate Shop'
          : loyaltyPct >= 30
            ? 'Front Row Center Under the Strobes'
            : 'Golden-Hour Rooftop Listening Room';

  if (streakDays >= 21 || activeDays >= 260) {
    return {
      id: 'iron-streaker',
      title: 'The Unstoppable Rhythm',
      tagline: 'Music is not background noise to you. It is the pulse of the day.',
      description: `You kept the needle down for ${activeDays.toLocaleString()} days this year${
        streakDays >= 2 ? `, peaking with a ${streakDays}-day unbroken streak` : ''
      }.`,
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
      title: 'The True Devotee',
      tagline: 'When a record hits your soul, you live inside it.',
      description: topArtist
        ? `${topArtist.name} claimed ${loyaltyPct}% of your entire year${
            topTrack
              ? `, with "${topTrack.name}" spun ${topTrack.plays.toLocaleString()} times`
              : ''
          }.`
        : 'You go deep on the songs that matter most.',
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
      title: 'The Midnight Architect',
      tagline: 'Your best records come alive after the rest of the world signs off.',
      description: `Late-night hours carried your soundtrack${
        topArtist ? `, with ${topArtist.name} guiding the after-hours sessions` : ''
      }.`,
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
      title: 'The Crate-Digging Scout',
      tagline: 'Always chasing the next obsession before anyone else catches on.',
      description: `You welcomed ${discoveries.length} brand-new artists into your listening history, feeding ${discoveryPct}% of your year's plays.`,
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
      title: 'The Sonic Nomad',
      tagline: 'No single lane can hold your taste for long.',
      description: `You wandered across ${artists.toLocaleString()} distinct artists and ${albums.toLocaleString()} albums without ever getting stuck in a rut.`,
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
      title: 'The Dawn Chaser',
      tagline: 'You set the tone of the day before the first coffee cools.',
      description: `Morning sessions led your clock${
        topArtist ? `, with ${topArtist.name} soundtracking your starts` : ''
      }.`,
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
      title: 'The Album Purist',
      tagline: 'Track one to the closing fade. You listen the way records were meant to be heard.',
      description: `"${topAlbum.name}" anchored your shelves with ${topAlbum.plays.toLocaleString()} plays across your year.`,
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
    title: 'The Curated Collector',
    tagline: 'A balanced shelf, owned on your own terms, played with intent.',
    description: `${plays.toLocaleString()} plays across ${artists.toLocaleString()} artists, every song living right in your own library.`,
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
  const clue = `Hint: You pressed play ${winner.plays.toLocaleString()} times${
    winner.album ? ` from "${winner.album}"` : ''
  }.`;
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

  let eraTitle = 'Right-Now Wave';
  let eraBlurb = 'Your ears live on the bleeding edge of brand-new releases.';
  if (avg < 1980) {
    eraTitle = 'Analog Vinyl Legend';
    eraBlurb = 'Warm tape saturation, timeless grooves, and golden-era studio craft.';
  } else if (avg < 1990) {
    eraTitle = 'Neon Cassette Classic';
    eraBlurb = 'Big synths, iconic hooks, and high-voltage eighties energy.';
  } else if (avg < 2000) {
    eraTitle = '90s Golden Era Soul';
    eraBlurb = 'Your soundtrack is anchored in raw, era-defining nineties records.';
  } else if (avg < 2010) {
    eraTitle = 'Y2K Time Traveler';
    eraBlurb = 'Burned CDs, iconic 2000s anthems, and zero skips from that decade.';
  } else if (avg < 2020) {
    eraTitle = '2010s Peak Nostalgia';
    eraBlurb = 'Festival peaks, genre-blending classics, and peak 2010s replay value.';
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
  const lateShare = clock.dayparts.find((d) => d.label === 'Late Night')?.share ?? 0;

  if (closeRivals && top1 && top2) {
    return {
      kind: 'triangle',
      label: 'Love Triangle',
      headline: `Torn between ${top1.name} & ${top2.name}`,
      description: `You kept bouncing back and forth all year — ${top1.plays.toLocaleString()} plays vs. ${top2.plays.toLocaleString()} plays, and neither would let go.`,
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
      label: 'Hopelessly Devoted',
      headline: `All in on ${top1.name}`,
      description: `${loyaltyPct}% of your entire year belonged to one artist. When you fall for a sound, nobody else even comes close.`,
      featured: [{ name: top1.name, imageUrl: top1.image_url ?? null, plays: top1.plays }],
    };
  }

  if (discoveries >= 8) {
    return {
      kind: 'explorer',
      label: 'Single & Exploring',
      headline: `${discoveries} brand-new obsessions`,
      description: `You refused to settle down — welcoming ${discoveries} new artists into your library history for the very first time.`,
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
      label: 'Midnight Situationship',
      headline: 'Only texting back after 10pm',
      description: `Your real soundtrack wakes up when the city goes quiet${top1 ? `, usually with ${top1.name} on repeat` : ''}.`,
      featured: top1
        ? [{ name: top1.name, imageUrl: top1.image_url ?? null, plays: top1.plays }]
        : [],
    };
  }

  if ((year.totals?.artists ?? 0) >= 65) {
    return {
      kind: 'nomad',
      label: 'Keeping Options Open',
      headline: `${(year.totals?.artists ?? 0).toLocaleString()} artists in rotation`,
      description:
        'Every week had a different vibe, a different lane, and zero fear of switching moods mid-commute.',
      featured: artists.slice(0, 2).map((a) => ({
        name: a.name,
        imageUrl: a.image_url ?? null,
        plays: a.plays,
      })),
    };
  }

  return {
    kind: 'committed',
    label: 'In a Serious Commitment',
    headline: top1 ? `Steady all year with ${top1.name}` : 'Steady with your favorites',
    description: `${(year.totals?.active_days ?? 0).toLocaleString()} days of showing up and pressing play on the shelf you actually own.`,
    featured: top1
      ? [{ name: top1.name, imageUrl: top1.image_url ?? null, plays: top1.plays }]
      : [],
  };
}

/** Atmospheric Listening Place scene matched to your clock, loyalty, and discovery rhythm. */
export function deriveListeningPlaceDetail(year: YearInListening): ListeningPlaceDetail {
  const clock = summarizeClock(year.hours, year.weekdays, year.top_hour?.hour);
  const lateShare = clock.dayparts.find((d) => d.label === 'Late Night')?.share ?? 0;
  const morningShare = clock.dayparts.find((d) => d.label === 'Morning')?.share ?? 0;
  const peakH = clock.peakHour;
  const topGenre = year.top_genres?.[0]?.genre ?? 'your favorite records';
  const topArtist = year.top_artists?.[0]?.name ?? 'your #1 artist';
  const discoveries = (year.discoveries ?? []).length;
  const streak = year.streak?.days ?? 0;

  if (lateShare >= 26 || (peakH !== null && (peakH >= 22 || peakH <= 3))) {
    return {
      scene: 'neon-rain',
      title: 'Midnight Rain-Lit Highway',
      subtitle: 'Wet asphalt, neon reflections, and zero speed limits.',
      atmosphere: `Your after-hours rotation of ${topGenre} and ${topArtist} sounds like cruising through sodium streetlights at 1 AM.`,
      coordinates: '35.6762° N · AFTER HOURS',
      palette: ['#060b1f', '#22d3ee', '#f43f5e'],
    };
  }

  if (morningShare >= 30 || (peakH !== null && peakH >= 5 && peakH <= 10)) {
    return {
      scene: 'sunrise-cafe',
      title: 'Sunlit Corner Café at 7 AM',
      subtitle: 'Warm espresso steam, golden window rays, and fresh momentum.',
      atmosphere: `You set the tone early — kicking off mornings with ${topArtist} before the rest of the world hits play.`,
      coordinates: '48.8566° N · GOLDEN MORNING',
      palette: ['#24130a', '#facc15', '#fb923c'],
    };
  }

  if (discoveries >= 8) {
    return {
      scene: 'vinyl-lounge',
      title: 'Underground Crate-Digger Lounge',
      subtitle: 'Warm tube amps, hidden B-sides, and stacks of fresh wax.',
      atmosphere: `${discoveries} brand-new artists joined your rotation this year — pure late-evening record-shop discovery energy.`,
      coordinates: '51.5072° N · DEEP CUTS',
      palette: ['#180c1f', '#a855f7', '#14b8a6'],
    };
  }

  if (streak >= 14) {
    return {
      scene: 'backstage-strobe',
      title: 'Backstage Soundcheck Arena',
      subtitle: 'Sub-bass rumbling through the floor, lasers cutting the haze.',
      atmosphere: `A ${streak}-day unbroken streak with ${topArtist} headlining — pure front-row mainstage devotion.`,
      coordinates: '34.0522° N · MAIN STAGE',
      palette: ['#1a0614', '#f43f5e', '#38bdf8'],
    };
  }

  return {
    scene: 'rooftop-sunset',
    title: 'Golden-Hour Rooftop Terrace',
    subtitle: 'City skyline glowing violet, speakers wide open at dusk.',
    atmosphere: `Anchored by ${topGenre} and ${topArtist}, your year lived in that sweet spot where afternoon turns to electric evening.`,
    coordinates: '40.7128° N · GOLDEN HOUR',
    palette: ['#1b0b22', '#f97316', '#ec4899'],
  };
}

/** Spotify-2026-inspired "Your Year as a Book": generates a custom hardcover book from your year. */
export function deriveYearBook(year: YearInListening): YearBookDetail {
  const persona = deriveListeningPersona(year);
  const age = deriveListeningAge(year);
  const topArtist = year.top_artists?.[0]?.name ?? 'Sound';
  const topTrack = year.top_tracks?.[0]?.name;
  const topGenre = year.top_genres?.[0]?.genre ?? 'Eclectic Cuts';
  const yr = (year.period?.end ?? '').slice(0, 4) || String(new Date().getFullYear());
  const chapters = Math.max(1, (year.months ?? []).filter((m) => m.plays > 0).length);

  const titleByPersona: Record<string, [string, string]> = {
    'iron-streaker': [`Never Off Air`, `A ${year.streak?.days ?? chapters}-Day Unbroken Signal`],
    'loop-alchemist': [`The Gospel of ${topArtist}`, `And Other Songs You Refused to Skip`],
    'midnight-devotee': [`Notes After Midnight`, `Late-Night Frequencies in ${topGenre}`],
    'first-listen-scout': [
      `The Crate Digger's Almanac`,
      `${(year.discoveries ?? []).length} New Worlds Discovered`,
    ],
    'sonic-nomad': [
      `Passport to Nowhere`,
      `${(year.totals?.artists ?? 0).toLocaleString()} Voices in One Year`,
    ],
    'dawn-chaser': [`First Light, Loud Speakers`, `Morning Rituals & ${topArtist}`],
    'album-purist': [`Side A to the Run-Out Groove`, `Living Inside Full Records`],
    'golden-hour': [`The Curated Shelf`, `Owned, Played, and Remembered`],
  };

  const [title, subtitle] = titleByPersona[persona.id] ?? [
    `The Sound of ${yr}`,
    `Featuring ${topArtist}`,
  ];

  const blurb = `Spanning ${(year.totals?.plays ?? 0).toLocaleString()} plays across ${chapters} active chapters, this ${yr} edition chronicles a year defined by ${topArtist}${
    topTrack ? ` and the undeniable pull of "${topTrack}"` : ''
  }${age ? `. Its ears stayed tuned to the ${age.dominantDecade} (${age.eraTitle}).` : '.'}`;

  return {
    title,
    subtitle,
    edition: `FIRST EDITION · ${yr}`,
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
