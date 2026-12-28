import { dateLocale, t as i18nT } from '@/i18n';

import type { YearInListening, YearTotals } from './-year.types';

import { describeListeningTime } from './-year.helpers';
import { buildTradingCards, deriveListeningAge, deriveListeningPersona } from './-year.persona';

/**
 * The card studio: a PURE MODEL and a draw pass.
 *
 * Everything about what the card says, how big it is, which art it uses and
 * which layout it takes is decided here, where it can be tested without a
 * rendering context. `drawYearCard` only decides where things sit.
 *
 * WHY THIS IS A STUDIO AND NOT A TEMPLATE — Spotify's Wrapped card is one
 * fixed composition you cannot touch, because they are rendering the same
 * thing for half a billion people. We are rendering it for one person who
 * owns their music, which means we can offer real choices AND use the actual
 * album art off their disk. That is the whole advantage; a single fixed
 * template throws it away.
 */

// ── shape ────────────────────────────────────────────────────────────────────

export const YEAR_CARD_ASPECTS = {
  post: {
    width: 1080,
    height: 1350,
    get label() {
      return i18nT('stats.year.card.aspect.post', { defaultValue: 'Post' });
    },
    ratio: '4:5',
  },
  square: {
    width: 1080,
    height: 1080,
    get label() {
      return i18nT('stats.year.card.aspect.square', { defaultValue: 'Square' });
    },
    ratio: '1:1',
  },
  story: {
    width: 1080,
    height: 1920,
    get label() {
      return i18nT('stats.year.card.aspect.story', { defaultValue: 'Story' });
    },
    ratio: '9:16',
  },
} as const;

export type YearCardAspect = keyof typeof YEAR_CARD_ASPECTS;
export const YEAR_CARD_ASPECT_KEYS = Object.keys(YEAR_CARD_ASPECTS) as YearCardAspect[];

/**
 * The four compositions.
 *
 * They are genuinely different shapes of card, not restyles: `poster` is one
 * hero image, `mosaic` is a wall of covers, `stack` is the balanced default,
 * `minimal` is type only. A "layout" picker whose options all look the same
 * is worse than no picker.
 */
export const YEAR_CARD_LAYOUTS = {
  stack: {
    get label() {
      return i18nT('stats.year.card.layout.stack.label', { defaultValue: 'Stack' });
    },
    artSlots: 4,
    get blurb() {
      return i18nT('stats.year.card.layout.stack.blurb', {
        defaultValue: 'Art grid over your numbers',
      });
    },
  },
  poster: {
    get label() {
      return i18nT('stats.year.card.layout.poster.label', { defaultValue: 'Poster' });
    },
    artSlots: 1,
    get blurb() {
      return i18nT('stats.year.card.layout.poster.blurb', {
        defaultValue: 'One cover, full bleed',
      });
    },
  },
  mosaic: {
    get label() {
      return i18nT('stats.year.card.layout.mosaic.label', { defaultValue: 'Mosaic' });
    },
    artSlots: 9,
    get blurb() {
      return i18nT('stats.year.card.layout.mosaic.blurb', { defaultValue: 'A wall of everything' });
    },
  },
  minimal: {
    get label() {
      return i18nT('stats.year.card.layout.minimal.label', { defaultValue: 'Minimal' });
    },
    artSlots: 0,
    get blurb() {
      return i18nT('stats.year.card.layout.minimal.blurb', { defaultValue: 'Type only, no art' });
    },
  },
  vinyl: {
    get label() {
      return i18nT('stats.year.card.layout.vinyl.label', { defaultValue: 'Vinyl' });
    },
    artSlots: 1,
    get blurb() {
      return i18nT('stats.year.card.layout.vinyl.blurb', {
        defaultValue: '12-inch vinyl record peeking out of your #1 sleeve',
      });
    },
  },
  trading: {
    get label() {
      return i18nT('stats.year.card.layout.trading.label', { defaultValue: 'Holo Card' });
    },
    artSlots: 1,
    get blurb() {
      return i18nT('stats.year.card.layout.trading.blurb', {
        defaultValue: 'Collectible foil artist trading card',
      });
    },
  },
  festival: {
    get label() {
      return i18nT('stats.year.card.layout.festival.label', { defaultValue: 'Festival' });
    },
    artSlots: 1,
    get blurb() {
      return i18nT('stats.year.card.layout.festival.blurb', {
        defaultValue: 'Music festival headliner lineup poster',
      });
    },
  },
  receipt: {
    get label() {
      return i18nT('stats.year.card.layout.receipt.label', { defaultValue: 'Receipt' });
    },
    artSlots: 0,
    get blurb() {
      return i18nT('stats.year.card.layout.receipt.blurb', {
        defaultValue: 'Itemized thermal-paper listening receipt',
      });
    },
  },
} as const;

export type YearCardLayout = keyof typeof YEAR_CARD_LAYOUTS;
export const YEAR_CARD_LAYOUT_KEYS = Object.keys(YEAR_CARD_LAYOUTS) as YearCardLayout[];

export const YEAR_CARD_TEXTURES = ['smooth', 'topo', 'halftone', 'grid'] as const;
export type YearCardTexture = (typeof YEAR_CARD_TEXTURES)[number];

export const YEAR_CARD_TEXTURE_LABELS: Record<YearCardTexture, string> = {
  get smooth() {
    return i18nT('stats.year.card.texture.smooth', { defaultValue: 'Smooth' });
  },
  get topo() {
    return i18nT('stats.year.card.texture.topo', { defaultValue: 'Topographic' });
  },
  get halftone() {
    return i18nT('stats.year.card.texture.halftone', { defaultValue: 'Halftone' });
  },
  get grid() {
    return i18nT('stats.year.card.texture.grid', { defaultValue: 'Studio Grid' });
  },
};

// ── palette ──────────────────────────────────────────────────────────────────

export const YEAR_CARD_THEMES = [
  'midnight',
  'ink',
  'sunset',
  'paper',
  'aurora',
  'vinyl',
  'crimson',
  'neon',
  'chrome',
  'editorial',
] as const;
export type YearCardTheme = (typeof YEAR_CARD_THEMES)[number];

export interface YearCardPalette {
  label: string;
  from: string;
  to: string;
  accent: string;
  text: string;
  muted: string;
  /** Behind art tiles, so a blocked image is a tile rather than a hole. */
  tile: string;
  /** Scrim over a full-bleed image so text stays readable on any cover. */
  scrim: string;
}

export const YEAR_CARD_PALETTES: Record<YearCardTheme, YearCardPalette> = {
  midnight: {
    get label() {
      return i18nT('stats.year.card.palette.midnight', { defaultValue: 'Midnight' });
    },
    from: '#0b0f0c',
    to: '#10231a',
    accent: '#1db954',
    text: '#ffffff',
    muted: 'rgba(255,255,255,0.55)',
    tile: 'rgba(255,255,255,0.07)',
    scrim: 'rgba(6,10,8,0.72)',
  },
  ink: {
    get label() {
      return i18nT('stats.year.card.palette.ink', { defaultValue: 'Ink' });
    },
    from: '#111113',
    to: '#000000',
    accent: '#e7e7ea',
    text: '#ffffff',
    muted: 'rgba(255,255,255,0.5)',
    tile: 'rgba(255,255,255,0.06)',
    scrim: 'rgba(0,0,0,0.68)',
  },
  sunset: {
    get label() {
      return i18nT('stats.year.card.palette.sunset', { defaultValue: 'Sunset' });
    },
    from: '#2a0f2e',
    to: '#7a2233',
    accent: '#ffb057',
    text: '#fff6ef',
    muted: 'rgba(255,246,239,0.6)',
    tile: 'rgba(255,255,255,0.08)',
    scrim: 'rgba(28,8,20,0.66)',
  },
  // A light card exists because every dark card looks the same in a feed.
  paper: {
    get label() {
      return i18nT('stats.year.card.palette.paper', { defaultValue: 'Paper' });
    },
    from: '#f6f4ef',
    to: '#e7e2d8',
    accent: '#0f7a3d',
    text: '#14150f',
    muted: 'rgba(20,21,15,0.55)',
    tile: 'rgba(20,21,15,0.08)',
    scrim: 'rgba(246,244,239,0.74)',
  },
  aurora: {
    get label() {
      return i18nT('stats.year.card.palette.aurora', { defaultValue: 'Aurora' });
    },
    from: '#090d22',
    to: '#1f1142',
    accent: '#38bdf8',
    text: '#f8fafc',
    muted: 'rgba(226,232,240,0.62)',
    tile: 'rgba(255,255,255,0.08)',
    scrim: 'rgba(9,13,34,0.72)',
  },
  vinyl: {
    get label() {
      return i18nT('stats.year.card.palette.vinyl', { defaultValue: 'Vinyl Gold' });
    },
    from: '#161108',
    to: '#2c1d0a',
    accent: '#facc15',
    text: '#fffbeb',
    muted: 'rgba(254,243,199,0.62)',
    tile: 'rgba(250,204,21,0.1)',
    scrim: 'rgba(20,14,6,0.74)',
  },
  crimson: {
    get label() {
      return i18nT('stats.year.card.palette.crimson', { defaultValue: 'Crimson' });
    },
    from: '#1e0810',
    to: '#4c1026',
    accent: '#fb7185',
    text: '#fff1f2',
    muted: 'rgba(255,228,230,0.62)',
    tile: 'rgba(255,255,255,0.08)',
    scrim: 'rgba(26,7,14,0.7)',
  },
  neon: {
    get label() {
      return i18nT('stats.year.card.palette.neon', { defaultValue: 'Cyber Neon' });
    },
    from: '#07061a',
    to: '#1a0938',
    accent: '#22d3ee',
    text: '#f5f3ff',
    muted: 'rgba(221,214,254,0.66)',
    tile: 'rgba(34,211,238,0.12)',
    scrim: 'rgba(9,6,26,0.76)',
  },
  chrome: {
    get label() {
      return i18nT('stats.year.card.palette.chrome', { defaultValue: 'Liquid Chrome' });
    },
    from: '#14171c',
    to: '#262d38',
    accent: '#e2e8f0',
    text: '#ffffff',
    muted: 'rgba(226,232,240,0.64)',
    tile: 'rgba(255,255,255,0.1)',
    scrim: 'rgba(15,18,24,0.74)',
  },
  editorial: {
    get label() {
      return i18nT('stats.year.card.palette.editorial', { defaultValue: 'Editorial Cream' });
    },
    from: '#f2ece1',
    to: '#dfd5c3',
    accent: '#c2410c',
    text: '#1c1917',
    muted: 'rgba(28,25,23,0.62)',
    tile: 'rgba(28,25,23,0.09)',
    scrim: 'rgba(242,236,225,0.78)',
  },
};

// ── stats ────────────────────────────────────────────────────────────────────

export type YearCardStatKey = 'plays' | 'minutes' | 'artists' | 'albums' | 'tracks' | 'active_days';

/** Every stat the card CAN show, with how to render it. Order is the order
 *  they appear; the user chooses which, not where. */
export const YEAR_CARD_STAT_DEFS: {
  key: YearCardStatKey;
  label: string;
  format: (totals: YearTotals) => string;
}[] = [
  {
    key: 'plays',
    get label() {
      return i18nT('stats.year.card.stat.plays', { defaultValue: 'Plays' });
    },
    format: (t) => (t.plays ?? 0).toLocaleString(dateLocale()),
  },
  {
    key: 'minutes',
    get label() {
      return i18nT('stats.year.card.stat.minutes', { defaultValue: 'Listening time' });
    },
    format: (t) => describeListeningTime(t.minutes ?? 0),
  },
  {
    key: 'artists',
    get label() {
      return i18nT('stats.year.card.stat.artists', { defaultValue: 'Artists' });
    },
    format: (t) => (t.artists ?? 0).toLocaleString(dateLocale()),
  },
  {
    key: 'albums',
    get label() {
      return i18nT('stats.year.card.stat.albums', { defaultValue: 'Albums' });
    },
    format: (t) => (t.albums ?? 0).toLocaleString(dateLocale()),
  },
  {
    key: 'tracks',
    get label() {
      return i18nT('stats.year.card.stat.tracks', { defaultValue: 'Tracks' });
    },
    format: (t) => (t.tracks ?? 0).toLocaleString(dateLocale()),
  },
  {
    key: 'active_days',
    get label() {
      return i18nT('stats.year.card.stat.activeDays', { defaultValue: 'Days with music' });
    },
    format: (t) => (t.active_days ?? 0).toLocaleString(dateLocale()),
  },
];

export const DEFAULT_YEAR_CARD_STATS: YearCardStatKey[] = [
  'plays',
  'minutes',
  'artists',
  'active_days',
];

/** More than this and the rows get too tight to read at any aspect. */
export const MAX_YEAR_CARD_STATS = 5;

// ── options ──────────────────────────────────────────────────────────────────

export interface YearCardOptions {
  theme: YearCardTheme;
  layout: YearCardLayout;
  aspect: YearCardAspect;
  artwork: boolean;
  stats: YearCardStatKey[];
  showRunnersUp: boolean;
  texture?: YearCardTexture;
  showBadge?: boolean;
  headline?: string;
}

export const DEFAULT_YEAR_CARD_OPTIONS: YearCardOptions = {
  theme: 'midnight',
  layout: 'stack',
  aspect: 'post',
  artwork: true,
  stats: DEFAULT_YEAR_CARD_STATS,
  showRunnersUp: true,
  texture: 'topo',
  showBadge: true,
  headline: '',
};

// ── model ────────────────────────────────────────────────────────────────────

export interface YearCardStat {
  label: string;
  value: string;
}

export interface YearCardModel {
  palette: YearCardPalette;
  layout: YearCardLayout;
  texture: YearCardTexture;
  width: number;
  height: number;
  /** Type scale, so a story card is not a post card with more empty space. */
  scale: number;
  period: string;
  titleLines: string[];
  badgeText: string | null;
  stats: YearCardStat[];
  highlight: { label: string; name: string; sub: string } | null;
  runnersUp: string[];
  artUrls: string[];
  receiptTracks: { name: string; artist: string; plays: number }[];
  festivalLineup: { headliner: string; subhead: string[]; undercard: string[] } | null;
  tradingCard: {
    rarity: string;
    power: number;
    edition: string;
    topTrack: string | null;
    sharePct: number;
    monthsOnTop: number;
  } | null;
  filename: string;
}

/**
 * Build the card.
 *
 * The stat grid is label/value pairs rather than sentences: split, the draw
 * pass can set them in different weights and align the numbers, which is most
 * of what makes a generated card look designed rather than dumped.
 */
export function buildYearCardModel(
  year: YearInListening,
  options: YearCardOptions = DEFAULT_YEAR_CARD_OPTIONS,
): YearCardModel {
  const palette = YEAR_CARD_PALETTES[options.theme] ?? YEAR_CARD_PALETTES.midnight;
  const layout: YearCardLayout = YEAR_CARD_LAYOUTS[options.layout] ? options.layout : 'stack';
  const aspect = YEAR_CARD_ASPECTS[options.aspect] ?? YEAR_CARD_ASPECTS.post;
  const totals: YearTotals = year.totals ?? {
    plays: 0,
    minutes: 0,
    artists: 0,
    albums: 0,
    tracks: 0,
    active_days: 0,
  };

  // Selection is honoured in DEFINITION order, not click order — a card whose
  // rows reshuffle as you tick boxes feels broken rather than configurable.
  const chosen = new Set(options.stats ?? []);
  const stats = YEAR_CARD_STAT_DEFS.filter((d) => chosen.has(d.key))
    .slice(0, MAX_YEAR_CARD_STATS)
    .map((d) => ({ label: d.label, value: d.format(totals) }));

  const artists = year.top_artists ?? [];
  const top = artists[0];
  const track = (year.top_tracks ?? [])[0];

  const highlight = top
    ? {
        label: i18nT('stats.year.card.highlight.label', { defaultValue: 'Your number one' }),
        name: top.name,
        sub: track
          ? i18nT('stats.year.card.highlight.onRepeat', {
              track: track.name,
              defaultValue: 'On repeat: {{track}}',
            })
          : i18nT('stats.year.card.highlight.plays', {
              count: top.plays,
              formatted: top.plays.toLocaleString(dateLocale()),
              defaultValue_one: '{{formatted}} play',
              defaultValue_other: '{{formatted}} plays',
            }),
      }
    : null;

  const runnersUp = options.showRunnersUp ? artists.slice(1, 4).map((a) => a.name) : [];

  // Deduped: the top artist and the top track's album commonly resolve to the
  // same file, and a wall showing one square twice reads as a bug.
  const slots = options.artwork ? YEAR_CARD_LAYOUTS[layout].artSlots : 0;
  const artUrls = slots
    ? Array.from(
        new Set(
          [
            ...artists.map((a) => a.image_url),
            ...(year.top_albums ?? []).map((a) => a.image_url),
            ...(year.top_tracks ?? []).map((t) => t.image_url),
            ...(year.discoveries ?? []).map((d) => d.image_url),
          ].filter((url): url is string => Boolean(url)),
        ),
      ).slice(0, slots)
    : [];

  const texture: YearCardTexture =
    options.texture && YEAR_CARD_TEXTURES.includes(options.texture) ? options.texture : 'smooth';

  const customTitle = (options.headline ?? '').trim();
  let titleLines = [
    i18nT('stats.year.card.title.line1', { defaultValue: 'Your Year' }),
    i18nT('stats.year.card.title.line2', { defaultValue: 'in Listening' }),
  ];
  if (customTitle) {
    const words = customTitle.split(/\s+/);
    if (words.length >= 3 && customTitle.length > 16) {
      const mid = Math.ceil(words.length / 2);
      titleLines = [words.slice(0, mid).join(' '), words.slice(mid).join(' ')];
    } else {
      titleLines = [customTitle];
    }
  }

  let badgeText: string | null = null;
  if (options.showBadge && year.has_data) {
    const persona = deriveListeningPersona(year);
    const age = deriveListeningAge(year);
    badgeText = age
      ? i18nT('stats.year.card.badge.withAge', {
          persona: persona.title,
          age: age.listeningAge,
          defaultValue: '{{persona}}  ·  Listening Age {{age}}',
        })
      : i18nT('stats.year.card.badge.withStatus', {
          persona: persona.title,
          status: persona.soundStatus,
          defaultValue: '{{persona}}  ·  {{status}}',
        });
  }

  const receiptTracks = (year.top_tracks ?? []).slice(0, 6).map((t) => ({
    name: t.name,
    artist: t.artist ?? '',
    plays: t.plays,
  }));

  const festivalLineup = top
    ? {
        headliner: top.name,
        subhead: artists.slice(1, 5).map((a) => a.name),
        undercard: [
          ...(year.discoveries ?? []).slice(0, 6).map((d) => d.name),
          ...(year.top_tracks ?? []).slice(0, 4).map((t) => t.name),
        ].slice(0, 9),
      }
    : null;

  const firstCard = buildTradingCards(year)[0] ?? null;
  const tradingCard = firstCard
    ? {
        rarity: firstCard.rarity,
        power: firstCard.power,
        edition: firstCard.edition,
        topTrack: firstCard.topTrack ?? track?.name ?? null,
        sharePct: firstCard.sharePct,
        monthsOnTop: firstCard.monthsOnTop,
      }
    : null;

  return {
    palette,
    layout,
    texture,
    width: aspect.width,
    height: aspect.height,
    // 1350 is the reference height the type was drawn against.
    scale: aspect.height / 1350,
    period: year.period?.label ?? '',
    titleLines,
    badgeText,
    stats,
    highlight,
    runnersUp,
    artUrls,
    receiptTracks,
    festivalLineup,
    tradingCard,
    filename: cardFilename(year, options),
  };
}

function cardFilename(year: YearInListening, options: YearCardOptions): string {
  const label = (year.period?.label ?? '').replace(/[^a-z0-9]+/gi, '-').replace(/^-|-$/g, '');
  const stem = label.toLowerCase() || 'in-listening';
  return `soulsync-year-${stem}-${options.layout ?? 'stack'}.png`;
}

/** Toggle a stat, refusing to leave the card with none and capping the max. */
export function toggleCardStat(
  current: YearCardStatKey[],
  key: YearCardStatKey,
): YearCardStatKey[] {
  const has = current.includes(key);
  // A card with zero stats is not a minimal card, it is a broken one.
  if (has && current.length === 1) return current;
  if (has) return current.filter((k) => k !== key);
  if (current.length >= MAX_YEAR_CARD_STATS) return current;
  return [...current, key];
}

// ── draw ─────────────────────────────────────────────────────────────────────

/**
 * Draw the model. `images` is positional against `model.artUrls`; a null entry
 * means that image did not load (or would taint the canvas) and its tile is
 * drawn flat, so a grid never collapses.
 */
export function drawYearCard(
  ctx: CanvasRenderingContext2D,
  model: YearCardModel,
  images: (CanvasImageSource | null)[] = [],
): void {
  const { palette, width: W, height: H } = model;

  const bg = ctx.createLinearGradient(0, 0, W * 0.6, H);
  bg.addColorStop(0, palette.from);
  bg.addColorStop(1, palette.to);
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, W, H);

  const isLight = palette === YEAR_CARD_PALETTES.paper || palette === YEAR_CARD_PALETTES.editorial;
  // Subtle studio radial spotlight behind the layout (skip on light paper so it stays crisp)
  if (!isLight) {
    const glow = ctx.createRadialGradient(W * 0.78, H * 0.14, 0, W * 0.78, H * 0.14, W * 0.76);
    glow.addColorStop(0, palette.accent);
    glow.addColorStop(1, 'transparent');
    ctx.save();
    ctx.globalAlpha = 0.16;
    ctx.fillStyle = glow;
    ctx.fillRect(0, 0, W, H);
    ctx.restore();
  }

  drawCardTexture(ctx, model, isLight);

  ctx.textBaseline = 'alphabetic';
  ctx.textAlign = 'left';

  if (model.layout === 'poster') drawPoster(ctx, model, images);
  else if (model.layout === 'mosaic') drawMosaic(ctx, model, images);
  else if (model.layout === 'vinyl') drawVinylGatefold(ctx, model, images);
  else if (model.layout === 'trading') drawTradingCardPoster(ctx, model, images);
  else if (model.layout === 'festival') drawFestivalPoster(ctx, model, images);
  else if (model.layout === 'receipt') drawReceiptPoster(ctx, model);
  else drawStack(ctx, model, images); // stack + minimal share a composition
}

/** Optional high-res vector background texture (Topographic, Halftone, Studio Grid). */
function drawCardTexture(
  ctx: CanvasRenderingContext2D,
  model: YearCardModel,
  isLight: boolean,
): void {
  if (model.texture === 'smooth' || model.layout === 'receipt') return;
  const { palette, width: W, height: H, scale: s } = model;
  ctx.save();
  if (model.texture === 'topo') {
    ctx.strokeStyle = palette.accent;
    ctx.globalAlpha = isLight ? 0.12 : 0.11;
    ctx.lineWidth = Math.max(1.2, 1.8 * s);
    for (let ring = 0; ring < 9; ring += 1) {
      const rx = W * (0.2 + ring * 0.11);
      const ry = H * (0.14 + ring * 0.09);
      ctx.beginPath();
      for (let a = 0; a <= Math.PI * 2 + 0.05; a += 0.12) {
        const wobble = Math.sin(a * 3 + ring * 0.9) * 38 * s + Math.cos(a * 2 - ring) * 26 * s;
        const x = W * 0.68 + Math.cos(a) * (rx + wobble);
        const y = H * 0.34 + Math.sin(a) * (ry + wobble);
        if (a === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.closePath();
      ctx.stroke();
    }
  } else if (model.texture === 'halftone') {
    ctx.fillStyle = palette.accent;
    ctx.globalAlpha = isLight ? 0.11 : 0.09;
    const step = Math.round(32 * s);
    for (let y = step; y < H; y += step) {
      const r = (1.5 + (y / H) * 3.2) * s;
      for (let x = step; x < W; x += step) {
        ctx.beginPath();
        ctx.arc(x, y, r, 0, Math.PI * 2);
        ctx.fill();
      }
    }
  } else if (model.texture === 'grid') {
    ctx.strokeStyle = isLight ? 'rgba(20,21,15,0.08)' : 'rgba(255,255,255,0.06)';
    ctx.lineWidth = Math.max(1, 1.2 * s);
    const step = Math.round(72 * s);
    for (let x = step; x < W; x += step) {
      ctx.beginPath();
      ctx.moveTo(x, 0);
      ctx.lineTo(x, H);
      ctx.stroke();
    }
    for (let y = step; y < H; y += step) {
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(W, y);
      ctx.stroke();
    }
  }
  ctx.restore();
}

function drawBadgePill(
  ctx: CanvasRenderingContext2D,
  model: YearCardModel,
  x: number,
  y: number,
  maxW: number,
): number {
  if (!model.badgeText) return y;
  const { palette, scale: s } = model;
  ctx.save();
  ctx.font = font(700, 21, s);
  const text = ellipsize(ctx, model.badgeText, maxW - 36 * s);
  const w = Math.min(maxW, ctx.measureText(text).width + 36 * s);
  const h = 42 * s;
  roundedRect(ctx, x, y - 30 * s, w, h, h / 2);
  ctx.fillStyle = palette.tile;
  ctx.fill();
  ctx.strokeStyle = palette.accent;
  ctx.lineWidth = Math.max(1, 1.6 * s);
  ctx.stroke();
  ctx.fillStyle = palette.accent;
  ctx.textAlign = 'left';
  ctx.fillText(text, x + 18 * s, y - 2 * s);
  ctx.restore();
  return y + 40 * s;
}

/** Layout 5: 12-inch Vinyl Gatefold Poster. */
function drawVinylGatefold(
  ctx: CanvasRenderingContext2D,
  model: YearCardModel,
  images: (CanvasImageSource | null)[],
): void {
  const { palette, width: W, height: H, scale: s } = model;
  const M = Math.round(90 * s);

  ctx.fillStyle = palette.accent;
  ctx.font = font(700, 25, s);
  ctx.fillText(spaced(model.period.toUpperCase()), M, 120 * s);

  ctx.fillStyle = palette.text;
  ctx.font = font(800, 74, s);
  model.titleLines.forEach((line, i) => {
    ctx.fillText(ellipsize(ctx, line, W - M * 2), M, (206 + i * 82) * s);
  });

  // Vinyl disc peeking right behind the square album sleeve
  const sleeveSize = Math.round(Math.min(W * 0.48, 430 * s));
  const sleeveX = M;
  const sleeveY = Math.round((model.titleLines.length > 1 ? 326 : 254) * s);
  const discR = sleeveSize * 0.48;
  const discCx = sleeveX + sleeveSize * 0.94;
  const discCy = sleeveY + sleeveSize * 0.5;

  ctx.save();
  ctx.shadowColor = 'rgba(0,0,0,0.55)';
  ctx.shadowBlur = 32 * s;
  ctx.beginPath();
  ctx.arc(discCx, discCy, discR, 0, Math.PI * 2);
  ctx.fillStyle = '#0c0c0f';
  ctx.fill();
  ctx.restore();

  // Realistic vinyl grooves + specular light reflection
  ctx.save();
  for (let r = discR * 0.42; r < discR * 0.95; r += 8 * s) {
    ctx.strokeStyle = 'rgba(255,255,255,0.065)';
    ctx.lineWidth = Math.max(1, 1.2 * s);
    ctx.beginPath();
    ctx.arc(discCx, discCy, r, 0, Math.PI * 2);
    ctx.stroke();
  }
  const sheen = ctx.createLinearGradient(
    discCx - discR,
    discCy - discR,
    discCx + discR,
    discCy + discR,
  );
  sheen.addColorStop(0, 'rgba(255,255,255,0.16)');
  sheen.addColorStop(0.5, 'rgba(255,255,255,0)');
  sheen.addColorStop(1, 'rgba(255,255,255,0.12)');
  ctx.fillStyle = sheen;
  ctx.beginPath();
  ctx.arc(discCx, discCy, discR, 0, Math.PI * 2);
  ctx.fill();

  // Center vinyl label + spindle hole
  ctx.beginPath();
  ctx.arc(discCx, discCy, discR * 0.34, 0, Math.PI * 2);
  ctx.fillStyle = palette.accent;
  ctx.fill();
  ctx.beginPath();
  ctx.arc(discCx, discCy, discR * 0.075, 0, Math.PI * 2);
  ctx.fillStyle = palette.from;
  ctx.fill();
  ctx.restore();

  // Front square sleeve
  drawTile(ctx, images[0], sleeveX, sleeveY, sleeveSize, palette, 18 * s);

  let y = sleeveY + sleeveSize + 58 * s;
  y = drawBadgePill(ctx, model, M, y, W - M * 2);
  y = drawHighlight(ctx, model, y + 10 * s, M);
  drawStatRows(ctx, model, y, M);
  drawFooter(ctx, model, M, H);
}

/** Layout 6: Collectible Holographic Artist Trading Card. */
function drawTradingCardPoster(
  ctx: CanvasRenderingContext2D,
  model: YearCardModel,
  images: (CanvasImageSource | null)[],
): void {
  const { palette, width: W, height: H, scale: s } = model;
  const pad = Math.round(54 * s);
  const M = Math.round(92 * s);
  const tc = model.tradingCard;

  // Metallic double collector bezel + holo foil diagonal sheen
  ctx.save();
  const foil = ctx.createLinearGradient(0, 0, W, H);
  foil.addColorStop(0, palette.accent);
  foil.addColorStop(0.35, '#a855f7');
  foil.addColorStop(0.7, '#38bdf8');
  foil.addColorStop(1, palette.accent);
  roundedRect(ctx, pad, pad, W - pad * 2, H - pad * 2, 34 * s);
  ctx.strokeStyle = foil;
  ctx.lineWidth = 6 * s;
  ctx.stroke();

  roundedRect(
    ctx,
    pad + 14 * s,
    pad + 14 * s,
    W - (pad + 14 * s) * 2,
    H - (pad + 14 * s) * 2,
    24 * s,
  );
  ctx.strokeStyle = 'rgba(255,255,255,0.18)';
  ctx.lineWidth = 1.8 * s;
  ctx.stroke();

  // Diagonal holographic glare stripe across the card
  const glare = ctx.createLinearGradient(0, 0, W, H * 0.75);
  glare.addColorStop(0.28, 'rgba(255,255,255,0)');
  glare.addColorStop(0.45, 'rgba(255,255,255,0.09)');
  glare.addColorStop(0.62, 'rgba(255,255,255,0)');
  ctx.fillStyle = glare;
  roundedRect(ctx, pad, pad, W - pad * 2, H - pad * 2, 34 * s);
  ctx.fill();
  ctx.restore();

  // Top collector header: Rarity badge + Power score
  const topY = pad + 62 * s;
  ctx.fillStyle = palette.accent;
  ctx.font = font(800, 26, s);
  ctx.textAlign = 'left';
  ctx.fillText(
    i18nT('stats.year.card.trading.rarityEdition', {
      rarity: tc?.rarity ?? 'MYTHIC',
      defaultValue: '★  {{rarity}} EDITION',
    }),
    M,
    topY,
  );

  ctx.textAlign = 'right';
  ctx.fillStyle = palette.text;
  ctx.font = font(800, 32, s);
  ctx.fillText(
    i18nT('stats.year.card.trading.power', {
      power: tc?.power ?? 99,
      defaultValue: 'PWR {{power}}',
    }),
    W - M,
    topY,
  );
  ctx.textAlign = 'left';

  // Framed artist portrait
  const artW = W - M * 2;
  const artH = Math.round(Math.min(artW * 0.76, H * 0.36));
  const artY = topY + 28 * s;
  ctx.save();
  roundedRect(ctx, M, artY, artW, artH, 24 * s);
  ctx.clip();
  ctx.fillStyle = palette.tile;
  ctx.fillRect(M, artY, artW, artH);
  const hero = images[0];
  if (hero) {
    const cover = Math.max(artW, artH);
    ctx.drawImage(hero, M + (artW - cover) / 2, artY + (artH - cover) / 2, cover, cover);
  }
  const vig = ctx.createLinearGradient(0, artY + artH * 0.5, 0, artY + artH);
  vig.addColorStop(0, 'rgba(0,0,0,0)');
  vig.addColorStop(1, 'rgba(0,0,0,0.72)');
  ctx.fillStyle = vig;
  ctx.fillRect(M, artY, artW, artH);
  ctx.restore();

  ctx.save();
  roundedRect(ctx, M, artY, artW, artH, 24 * s);
  ctx.strokeStyle = palette.accent;
  ctx.lineWidth = 2.5 * s;
  ctx.stroke();
  ctx.restore();

  // Nameplate + signature song
  let y = artY + artH + 64 * s;
  ctx.fillStyle = palette.text;
  ctx.font = font(800, 58, s);
  ctx.fillText(ellipsize(ctx, model.highlight?.name ?? model.titleLines[0], artW), M, y);
  y += 42 * s;

  ctx.fillStyle = palette.accent;
  ctx.font = font(700, 25, s);
  ctx.fillText(
    ellipsize(
      ctx,
      tc?.topTrack
        ? i18nT('stats.year.card.trading.signatureTrack', {
            track: tc.topTrack.toUpperCase(),
            defaultValue: 'SIGNATURE TRACK: {{track}}',
          })
        : model.period.toUpperCase(),
      artW,
    ),
    M,
    y,
  );
  y += 44 * s;

  y = drawBadgePill(ctx, model, M, y, artW);
  drawStatRows(ctx, model, y + 6 * s, M);

  // Edition serial footer
  ctx.fillStyle = palette.muted;
  ctx.font = font(700, 20, s);
  ctx.textAlign = 'left';
  ctx.fillText(
    i18nT('stats.year.card.trading.footer', {
      edition: tc?.edition ?? '#01',
      defaultValue: 'SOULSYNC COLLECTOR SERIES  ·  {{edition}}',
    }),
    M,
    H - pad - 28 * s,
  );
}

/** Layout 7: Music Festival Lineup Poster (Headliner / Sub-headliners / Undercard). */
function drawFestivalPoster(
  ctx: CanvasRenderingContext2D,
  model: YearCardModel,
  images: (CanvasImageSource | null)[],
): void {
  const { palette, width: W, height: H, scale: s } = model;
  const M = Math.round(84 * s);
  const cx = W / 2;

  // Optional soft hero backdrop at the very top
  if (images[0]) {
    ctx.save();
    ctx.globalAlpha = 0.16;
    const side = Math.max(W, H);
    ctx.drawImage(images[0], (W - side) / 2, (H - side) / 2, side, side);
    ctx.restore();
  }

  // Ornamental poster border
  ctx.save();
  roundedRect(ctx, 44 * s, 44 * s, W - 88 * s, H - 88 * s, 18 * s);
  ctx.strokeStyle = palette.accent;
  ctx.globalAlpha = 0.55;
  ctx.lineWidth = 2.5 * s;
  ctx.stroke();
  ctx.restore();

  ctx.textAlign = 'center';
  ctx.fillStyle = palette.accent;
  ctx.font = font(800, 24, s);
  ctx.fillText(
    spaced(i18nT('stats.year.card.festival.presents', { defaultValue: 'SOULSYNC PRESENTS' })),
    cx,
    118 * s,
  );

  ctx.fillStyle = palette.text;
  ctx.font = font(800, 56, s);
  ctx.fillText(ellipsize(ctx, model.titleLines.join(' ').toUpperCase(), W - M * 2), cx, 186 * s);

  ctx.fillStyle = palette.muted;
  ctx.font = font(700, 22, s);
  ctx.fillText(model.period.toUpperCase(), cx, 226 * s);

  // Divider rule
  ctx.strokeStyle = palette.accent;
  ctx.lineWidth = 2 * s;
  ctx.beginPath();
  ctx.moveTo(M * 1.6, 258 * s);
  ctx.lineTo(W - M * 1.6, 258 * s);
  ctx.stroke();

  const lineup = model.festivalLineup;
  let y = 368 * s;

  if (lineup) {
    // Tier 1: MASSIVE HEADLINER
    ctx.fillStyle = palette.accent;
    ctx.font = font(800, 22, s);
    ctx.fillText(
      i18nT('stats.year.card.festival.headliner', { defaultValue: '★  HEADLINING ALL YEAR  ★' }),
      cx,
      y - 68 * s,
    );

    ctx.fillStyle = palette.text;
    ctx.font = font(900, 88, s);
    ctx.fillText(ellipsize(ctx, lineup.headliner.toUpperCase(), W - M * 1.6), cx, y);
    y += 78 * s;

    // Tier 2: SUB-HEADLINERS
    if (lineup.subhead.length) {
      ctx.fillStyle = palette.text;
      ctx.font = font(800, 40, s);
      const rowA = lineup.subhead.slice(0, 2).join('  •  ').toUpperCase();
      ctx.fillText(ellipsize(ctx, rowA, W - M * 1.6), cx, y);
      y += 56 * s;
      if (lineup.subhead.length > 2) {
        ctx.font = font(700, 34, s);
        ctx.fillStyle = palette.muted;
        const rowB = lineup.subhead.slice(2).join('  •  ').toUpperCase();
        ctx.fillText(ellipsize(ctx, rowB, W - M * 1.6), cx, y);
        y += 58 * s;
      }
    }

    // Tier 3: UNDERCARD (Discoveries + Songs)
    if (lineup.undercard.length) {
      ctx.fillStyle = palette.accent;
      ctx.font = font(700, 20, s);
      ctx.fillText(
        i18nT('stats.year.card.festival.guests', {
          defaultValue: 'WITH SPECIAL GUESTS & ANTHEMS',
        }),
        cx,
        y + 12 * s,
      );
      y += 52 * s;
      ctx.fillStyle = palette.muted;
      ctx.font = font(600, 26, s);
      for (let i = 0; i < lineup.undercard.length; i += 3) {
        const line = lineup.undercard
          .slice(i, i + 3)
          .join('  ·  ')
          .toUpperCase();
        ctx.fillText(ellipsize(ctx, line, W - M * 1.6), cx, y);
        y += 40 * s;
      }
    }
  }

  // Bottom stat strip across the festival poster
  const stripY = H - 220 * s;
  ctx.strokeStyle = palette.tile;
  ctx.lineWidth = 2 * s;
  ctx.beginPath();
  ctx.moveTo(M, stripY - 46 * s);
  ctx.lineTo(W - M, stripY - 46 * s);
  ctx.stroke();

  const cols = model.stats.slice(0, 4);
  if (cols.length) {
    const colW = (W - M * 2) / cols.length;
    cols.forEach((st, idx) => {
      const colX = M + colW * (idx + 0.5);
      ctx.fillStyle = palette.text;
      ctx.font = font(800, 34, s);
      ctx.fillText(ellipsize(ctx, st.value, colW - 14 * s), colX, stripY);
      ctx.fillStyle = palette.muted;
      ctx.font = font(600, 19, s);
      ctx.fillText(st.label.toUpperCase(), colX, stripY + 30 * s);
    });
  }

  if (model.badgeText) {
    ctx.fillStyle = palette.accent;
    ctx.font = font(700, 21, s);
    ctx.fillText(ellipsize(ctx, model.badgeText.toUpperCase(), W - M * 2), cx, H - 118 * s);
  }

  ctx.textAlign = 'left';
  drawFooter(ctx, model, M, H);
}

/** Layout 8: Thermal Paper Listening Receipt Poster. */
function drawReceiptPoster(ctx: CanvasRenderingContext2D, model: YearCardModel): void {
  const { palette, width: W, height: H, scale: s } = model;
  const rx = Math.round(W * 0.11);
  const rw = W - rx * 2;
  const ry = Math.round(78 * s);
  const rh = H - ry * 2;
  const pad = Math.round(52 * s);
  const mono = '"JetBrains Mono", "Cascadia Mono", Consolas, monospace';

  // Crisp paper slip with zigzag perforated top & bottom edges
  ctx.save();
  ctx.shadowColor = 'rgba(0,0,0,0.45)';
  ctx.shadowBlur = 38 * s;
  ctx.shadowOffsetY = 14 * s;
  ctx.fillStyle = '#f8f5ec';
  ctx.beginPath();
  const teeth = 26;
  const toothW = rw / teeth;
  const toothH = 14 * s;
  ctx.moveTo(rx, ry + toothH);
  for (let i = 0; i < teeth; i += 1) {
    ctx.lineTo(rx + (i + 0.5) * toothW, ry);
    ctx.lineTo(rx + (i + 1) * toothW, ry + toothH);
  }
  ctx.lineTo(rx + rw, ry + rh - toothH);
  for (let i = teeth; i > 0; i -= 1) {
    ctx.lineTo(rx + (i - 0.5) * toothW, ry + rh);
    ctx.lineTo(rx + (i - 1) * toothW, ry + rh - toothH);
  }
  ctx.closePath();
  ctx.fill();
  ctx.restore();

  const ink = '#191919';
  const dim = '#5c5a52';
  const left = rx + pad;
  const right = rx + rw - pad;
  const cx = W / 2;

  ctx.fillStyle = ink;
  ctx.textAlign = 'center';
  ctx.font = `800 ${Math.round(38 * s)}px ${mono}`;
  ctx.fillText(
    i18nT('stats.year.card.receipt.records', { defaultValue: 'SOULSYNC RECORDS' }),
    cx,
    ry + 84 * s,
  );
  ctx.fillStyle = dim;
  ctx.font = `600 ${Math.round(20 * s)}px ${mono}`;
  ctx.fillText(model.titleLines.join(' ').toUpperCase(), cx, ry + 118 * s);
  ctx.fillText(model.period.toUpperCase(), cx, ry + 148 * s);

  const dashLine = (yy: number) => {
    ctx.save();
    ctx.strokeStyle = '#c4bfb2';
    ctx.setLineDash([7 * s, 6 * s]);
    ctx.lineWidth = Math.max(1.5, 2 * s);
    ctx.beginPath();
    ctx.moveTo(left, yy);
    ctx.lineTo(right, yy);
    ctx.stroke();
    ctx.restore();
  };

  let y = ry + 180 * s;
  dashLine(y);
  y += 42 * s;

  // Column headers
  ctx.fillStyle = dim;
  ctx.font = `700 ${Math.round(18 * s)}px ${mono}`;
  ctx.textAlign = 'left';
  ctx.fillText(i18nT('stats.year.card.receipt.columns', { defaultValue: 'QTY  ITEM' }), left, y);
  ctx.textAlign = 'right';
  ctx.fillText(i18nT('stats.year.card.receipt.playsColumn', { defaultValue: 'PLAYS' }), right, y);
  y += 38 * s;

  // Itemized top songs
  const items = model.receiptTracks.slice(0, 6);
  items.forEach((tr, idx) => {
    ctx.fillStyle = ink;
    ctx.font = `700 ${Math.round(23 * s)}px ${mono}`;
    ctx.textAlign = 'left';
    ctx.fillText(
      ellipsize(ctx, `0${idx + 1}   ${tr.name.toUpperCase()}`, rw - pad * 2 - 120 * s),
      left,
      y,
    );
    ctx.textAlign = 'right';
    ctx.fillText(tr.plays.toLocaleString(dateLocale()), right, y);
    y += 26 * s;
    ctx.fillStyle = dim;
    ctx.font = `500 ${Math.round(18 * s)}px ${mono}`;
    ctx.textAlign = 'left';
    ctx.fillText(ellipsize(ctx, `     ${tr.artist}`, rw - pad * 2 - 40 * s), left, y);
    y += 36 * s;
  });

  dashLine(y);
  y += 42 * s;

  // Summary stats
  model.stats.forEach((st) => {
    ctx.fillStyle = dim;
    ctx.font = `600 ${Math.round(21 * s)}px ${mono}`;
    ctx.textAlign = 'left';
    ctx.fillText(st.label.toUpperCase(), left, y);
    ctx.fillStyle = ink;
    ctx.font = `800 ${Math.round(23 * s)}px ${mono}`;
    ctx.textAlign = 'right';
    ctx.fillText(st.value.toUpperCase(), right, y);
    y += 38 * s;
  });

  if (model.highlight) {
    dashLine(y - 6 * s);
    y += 36 * s;
    ctx.fillStyle = dim;
    ctx.font = `600 ${Math.round(18 * s)}px ${mono}`;
    ctx.textAlign = 'left';
    ctx.fillText(
      i18nT('stats.year.card.receipt.topArtist', { defaultValue: '#1 ARTIST' }),
      left,
      y,
    );
    ctx.fillStyle = ink;
    ctx.font = `800 ${Math.round(24 * s)}px ${mono}`;
    ctx.textAlign = 'right';
    ctx.fillText(ellipsize(ctx, model.highlight.name.toUpperCase(), rw * 0.56), right, y);
    y += 38 * s;
  }

  // Stylized barcode along the bottom of the receipt
  const barY = ry + rh - 148 * s;
  const barH = 66 * s;
  const barCount = 46;
  const barSpan = rw - pad * 2.4;
  const bx0 = cx - barSpan / 2;
  ctx.fillStyle = ink;
  for (let i = 0; i < barCount; i += 1) {
    const w = ((i * 17 + 7) % 4 === 0 ? 5.5 : (i * 11) % 3 === 0 ? 3.5 : 2) * s;
    const x = bx0 + (i / barCount) * barSpan;
    ctx.fillRect(x, barY, w, barH);
  }

  ctx.textAlign = 'center';
  ctx.fillStyle = dim;
  ctx.font = `600 ${Math.round(17 * s)}px ${mono}`;
  ctx.fillText(
    ellipsize(
      ctx,
      model.badgeText?.toUpperCase() ??
        i18nT('stats.year.card.receipt.thanks', { defaultValue: 'THANK YOU FOR LISTENING' }),
      rw - pad * 2,
    ),
    cx,
    ry + rh - 44 * s,
  );
  ctx.textAlign = 'left';
  void palette;
}

const FONT = 'system-ui, -apple-system, "Segoe UI", sans-serif';
const font = (weight: number, size: number, scale: number) =>
  `${weight} ${Math.round(size * scale)}px ${FONT}`;

function drawStack(
  ctx: CanvasRenderingContext2D,
  model: YearCardModel,
  images: (CanvasImageSource | null)[],
): void {
  const { palette, width: W, height: H, scale: s } = model;
  const M = Math.round(96 * s);

  ctx.fillStyle = palette.accent;
  ctx.font = font(700, 26, s);
  ctx.fillText(spaced(model.period.toUpperCase()), M, 138 * s);

  ctx.fillStyle = palette.text;
  ctx.font = font(800, 80, s);
  model.titleLines.forEach((line, i) => {
    ctx.fillText(line, M, (230 + i * 88) * s);
  });

  let y = 356 * s;
  if (model.artUrls.length) {
    const count = Math.min(model.artUrls.length, 4);
    const gap = Math.round(14 * s);
    const availableW = W - M * 2;
    const tileW = Math.min(
      Math.floor((availableW - (count - 1) * gap) / count),
      Math.floor(220 * s),
    );
    const totalW = count * tileW + (count - 1) * gap;
    const startX = M + Math.floor((availableW - totalW) / 2);
    model.artUrls.slice(0, count).forEach((_, index) => {
      const x = startX + index * (tileW + gap);
      drawTile(ctx, images[index], x, y, tileW, palette, 16 * s);
    });
    y += tileW + 42 * s;
  } else {
    y += 20 * s;
  }

  y = drawHighlight(ctx, model, y, M);
  y = drawStatRows(ctx, model, y, M);
  drawFooter(ctx, model, M, H);
}

/** One cover, full bleed, text over a scrim. The most "shareable" of the four. */
function drawPoster(
  ctx: CanvasRenderingContext2D,
  model: YearCardModel,
  images: (CanvasImageSource | null)[],
): void {
  const { palette, width: W, height: H, scale: s } = model;
  const M = Math.round(96 * s);
  const hero = images[0];

  if (hero) {
    // Cover-fit a square source into the card without squashing it.
    const side = Math.max(W, H);
    ctx.drawImage(hero, (W - side) / 2, (H - side) / 2, side, side);
  }

  // Scrim: bottom-heavy so the type sits on solid ground whatever the cover.
  const scrim = ctx.createLinearGradient(0, 0, 0, H);
  scrim.addColorStop(0, hero ? 'rgba(0,0,0,0.2)' : 'rgba(0,0,0,0)');
  scrim.addColorStop(0.36, hero ? 'rgba(0,0,0,0.45)' : 'rgba(0,0,0,0)');
  scrim.addColorStop(1, palette.scrim);
  ctx.fillStyle = scrim;
  ctx.fillRect(0, 0, W, H);

  ctx.fillStyle = palette.accent;
  ctx.font = font(700, 26, s);
  ctx.fillText(spaced(model.period.toUpperCase()), M, 138 * s);

  // Type is bottom-anchored here, not top — a poster reads up from its base.
  const rows = model.stats.length;
  const highlightHeight = model.highlight ? (model.runnersUp.length ? 180 * s : 144 * s) : 0;
  let y = H - 90 * s - rows * 66 * s - highlightHeight;

  ctx.fillStyle = palette.text;
  ctx.font = font(800, 80, s);
  model.titleLines.forEach((line, i) => {
    ctx.fillText(line, M, y - (model.titleLines.length - i) * 88 * s + 32 * s);
  });

  y = drawHighlight(ctx, model, y, M);
  drawStatRows(ctx, model, y, M);
  drawFooter(ctx, model, M, H);
}

/** A wall of covers with a text panel over the lower half. */
function drawMosaic(
  ctx: CanvasRenderingContext2D,
  model: YearCardModel,
  images: (CanvasImageSource | null)[],
): void {
  const { palette, width: W, height: H, scale: s } = model;
  const M = Math.round(80 * s);
  const cols = 3;
  const tile = W / cols;
  const rowsNeeded = Math.ceil(Math.max(model.artUrls.length, 1) / cols);

  for (let i = 0; i < rowsNeeded * cols; i += 1) {
    const x = (i % cols) * tile;
    const ty = Math.floor(i / cols) * tile;
    ctx.save();
    ctx.beginPath();
    ctx.rect(x, ty, tile, tile);
    ctx.clip();
    ctx.fillStyle = palette.tile;
    ctx.fillRect(x, ty, tile, tile);
    const img = images[i];
    if (img) ctx.drawImage(img, x, ty, tile, tile);
    ctx.restore();
  }

  const panelTop = Math.min(rowsNeeded * tile, H * 0.42);
  const panel = ctx.createLinearGradient(0, panelTop - 140 * s, 0, panelTop + 100 * s);
  panel.addColorStop(0, 'rgba(0,0,0,0)');
  panel.addColorStop(1, palette.from);
  ctx.fillStyle = panel;
  ctx.fillRect(0, panelTop - 140 * s, W, 240 * s);
  ctx.fillStyle = palette.from;
  ctx.fillRect(0, panelTop + 98 * s, W, H - panelTop);

  let y = panelTop + 72 * s;
  ctx.fillStyle = palette.accent;
  ctx.font = font(700, 26, s);
  ctx.fillText(spaced(model.period.toUpperCase()), M, y);
  y += 58 * s;

  ctx.fillStyle = palette.text;
  ctx.font = font(800, 68, s);
  ctx.fillText(model.titleLines.join(' '), M, y);
  y += 48 * s;

  y = drawHighlight(ctx, model, y, M);
  drawStatRows(ctx, model, y, M);
  drawFooter(ctx, model, M, H);
}

function drawHighlight(
  ctx: CanvasRenderingContext2D,
  model: YearCardModel,
  yIn: number,
  M: number,
): number {
  if (!model.highlight) return yIn;
  const { palette, width: W, scale: s } = model;
  let y = yIn;

  ctx.textAlign = 'left';
  ctx.fillStyle = palette.accent;
  ctx.font = font(700, 24, s);
  ctx.fillText(spaced(model.highlight.label.toUpperCase()), M, y);
  y += 44 * s;

  ctx.fillStyle = palette.text;
  ctx.font = font(800, 50, s);
  ctx.fillText(ellipsize(ctx, model.highlight.name, W - M * 2), M, y);
  y += 38 * s;

  ctx.fillStyle = palette.muted;
  ctx.font = font(500, 28, s);
  ctx.fillText(ellipsize(ctx, model.highlight.sub, W - M * 2), M, y);
  y += 28 * s;

  if (model.runnersUp.length) {
    y += 26 * s;
    ctx.fillStyle = palette.muted;
    ctx.font = font(500, 24, s);
    ctx.fillText(ellipsize(ctx, model.runnersUp.join('  ·  '), W - M * 2), M, y);
  }
  return y + 40 * s;
}

/** Labels left, values right, a hairline under each — the aligned numbers are
 *  what stop this reading as a dumped list. */
function drawStatRows(
  ctx: CanvasRenderingContext2D,
  model: YearCardModel,
  yIn: number,
  M: number,
): number {
  const { palette, width: W, scale: s } = model;
  let y = yIn;
  model.stats.forEach((stat) => {
    ctx.fillStyle = palette.muted;
    ctx.font = font(500, 28, s);
    ctx.textAlign = 'left';
    ctx.fillText(stat.label, M, y);

    ctx.fillStyle = palette.text;
    ctx.font = font(700, 32, s);
    ctx.textAlign = 'right';
    ctx.fillText(stat.value, W - M, y);

    ctx.textAlign = 'left';
    ctx.strokeStyle = palette.tile;
    ctx.lineWidth = Math.max(1, 1.5 * s);
    ctx.beginPath();
    ctx.moveTo(M, y + 20 * s);
    ctx.lineTo(W - M, y + 20 * s);
    ctx.stroke();
    y += 66 * s;
  });
  return y;
}

function drawFooter(
  ctx: CanvasRenderingContext2D,
  model: YearCardModel,
  M: number,
  H: number,
): void {
  const { palette, width: W, scale: s } = model;
  const y = H - 72 * s;

  // Watermark brand
  ctx.fillStyle = palette.accent;
  ctx.font = font(800, 26, s);
  ctx.textAlign = 'left';
  ctx.fillText('SoulSync', M, y);

  // Period on right
  if (model.period) {
    ctx.fillStyle = palette.muted;
    ctx.font = font(600, 20, s);
    ctx.textAlign = 'right';
    ctx.fillText(model.period, W - M, y);
    ctx.textAlign = 'left';
  }
}

function drawTile(
  ctx: CanvasRenderingContext2D,
  img: CanvasImageSource | null | undefined,
  x: number,
  y: number,
  size: number,
  palette: YearCardPalette,
  radius: number,
): void {
  ctx.save();
  // Drop shadow behind tile
  ctx.shadowColor = 'rgba(0, 0, 0, 0.4)';
  ctx.shadowBlur = 16;
  ctx.shadowOffsetY = 6;
  roundedRect(ctx, x, y, size, size, radius);
  ctx.fillStyle = palette.tile;
  ctx.fill();
  ctx.restore();

  ctx.save();
  roundedRect(ctx, x, y, size, size, radius);
  ctx.clip();
  ctx.fillStyle = palette.tile;
  ctx.fillRect(x, y, size, size);
  if (img) ctx.drawImage(img, x, y, size, size);
  ctx.restore();

  // Crisp hairline outline
  ctx.save();
  roundedRect(ctx, x, y, size, size, radius);
  ctx.strokeStyle = 'rgba(255, 255, 255, 0.14)';
  ctx.lineWidth = Math.max(1, 1.5);
  ctx.stroke();
  ctx.restore();
}

function roundedRect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number,
): void {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
}

/** Letter-spacing for the small-caps rows — canvas letterSpacing is not
 *  available everywhere we run, so it is done by hand. */
function spaced(text: string): string {
  return text.split('').join(' ');
}

/** A long artist name must not run off the card. */
function ellipsize(ctx: CanvasRenderingContext2D, text: string, maxWidth: number): string {
  if (ctx.measureText(text).width <= maxWidth) return text;
  let out = text;
  while (out.length > 1 && ctx.measureText(`${out}…`).width > maxWidth) {
    out = out.slice(0, -1);
  }
  return `${out}…`;
}
