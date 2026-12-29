/**
 * the looks of a profile page. the page is the same for everybody: a template
 * only dresses it (a banner, colours, the card's edges, a heading font), so
 * everything here is a set of css variables the page reads. what travels is a
 * name (core/social/looks.py has the same two lists); a name nobody here knows
 * is Midnight.
 *
 * the banners are rendered by scripts/profile_banners.py.
 */

import type { CSSProperties } from 'react';

import cleanLightSmall from './banners/clean-light-small.webp';
import cleanLight from './banners/clean-light.webp';
import midnightSmall from './banners/midnight-small.webp';
import midnight from './banners/midnight.webp';
import monoSmall from './banners/mono-small.webp';
import mono from './banners/mono.webp';
import neonNightsSmall from './banners/neon-nights-small.webp';
import neonNights from './banners/neon-nights.webp';
import paperSmall from './banners/paper-small.webp';
import paper from './banners/paper.webp';
import sunsetVinylSmall from './banners/sunset-vinyl-small.webp';
import sunsetVinyl from './banners/sunset-vinyl.webp';

export const TEMPLATE_IDS = [
  'midnight',
  'sunset_vinyl',
  'clean_light',
  'neon_nights',
  'paper',
  'mono',
] as const;
export type TemplateId = (typeof TEMPLATE_IDS)[number];

export const ACCENT_KEYS = [
  'green',
  'purple',
  'blue',
  'cyan',
  'orange',
  'pink',
  'red',
  'yellow',
  'white',
] as const;
export type AccentKey = (typeof ACCENT_KEYS)[number];

type Rgb = readonly [number, number, number];

interface Shades {
  /** behind everything */
  page: Rgb;
  /** what a card is filled with; null: the page shows through (paper) */
  card: Rgb | null;
  /** the words */
  ink: Rgb;
  /** the words on the banner, and the shade laid under them */
  bannerInk: Rgb;
  scrim: Rgb;
  accent: Rgb;
  /** buttons run from the accent to this one */
  accentTo?: Rgb;
  /** how strong a hairline is, of the ink */
  line: number;
}

export interface Look {
  id: TemplateId;
  name: string;
  about: string;
  banner: string;
  /** for the picker and a friend's card */
  small: string;
  /** what of the banner stays in view on a narrow screen */
  focus: string;
  light: boolean;
  shades: Shades;
  /** the css the colours don't cover */
  dress: Record<`--${'pf' | 'radius'}-${string}`, string>;
}

const SANS = 'var(--font-sans)';

export const LOOKS: Record<TemplateId, Look> = {
  midnight: {
    id: 'midnight',
    name: 'Midnight',
    about: 'City lights, deep green',
    banner: midnight,
    small: midnightSmall,
    focus: '66% 50%',
    light: false,
    shades: {
      page: [6, 13, 11],
      card: [13, 24, 20],
      ink: [240, 248, 244],
      bannerInk: [246, 252, 249],
      scrim: [6, 13, 11],
      accent: [30, 215, 96],
      line: 0.1,
    },
    dress: { '--radius-look': 'var(--radius-xl)', '--pf-head': SANS },
  },
  sunset_vinyl: {
    id: 'sunset_vinyl',
    name: 'Sunset Vinyl',
    about: 'A record shop at golden hour',
    banner: sunsetVinyl,
    small: sunsetVinylSmall,
    focus: '70% 60%',
    light: true,
    shades: {
      page: [248, 236, 214],
      card: [255, 249, 237],
      ink: [58, 27, 12],
      bannerInk: [255, 242, 219],
      scrim: [58, 20, 4],
      accent: [190, 62, 12],
      accentTo: [214, 92, 14],
      line: 0.16,
    },
    dress: {
      '--radius-look': 'var(--radius-sheet)',
      '--pf-head': "'SoulSync Retro', Georgia, serif",
      '--pf-head-weight': '400',
      '--pf-head-track': '0',
      // it ends in stripes instead of melting into the page
      '--pf-melt': '0.72',
      '--pf-mid': '0.34',
      '--pf-edge':
        'linear-gradient(180deg, rgb(120 34 6) 0 33%, rgb(206 84 14) 33% 66%, rgb(240 164 62) 66%)',
    },
  },
  clean_light: {
    id: 'clean_light',
    name: 'Clean Light',
    about: 'White and soft grey',
    banner: cleanLight,
    small: cleanLightSmall,
    focus: '72% 50%',
    light: true,
    shades: {
      page: [243, 244, 247],
      card: [255, 255, 255],
      ink: [22, 26, 34],
      bannerInk: [22, 26, 34],
      scrim: [243, 244, 247],
      accent: [58, 88, 132],
      line: 0.1,
    },
    dress: {
      '--radius-look': 'var(--radius-xl)',
      '--pf-head': SANS,
      '--pf-shadow': '0 8px 28px rgb(30 45 80 / 0.07)',
    },
  },
  neon_nights: {
    id: 'neon_nights',
    name: 'Neon Nights',
    about: 'Purple and cyan, glowing',
    banner: neonNights,
    small: neonNightsSmall,
    focus: '69% 50%',
    light: false,
    shades: {
      page: [9, 6, 24],
      card: [22, 16, 50],
      ink: [244, 240, 255],
      bannerInk: [250, 247, 255],
      scrim: [9, 6, 24],
      accent: [184, 112, 255],
      accentTo: [48, 212, 240],
      line: 0.16,
    },
    dress: {
      '--radius-look': 'var(--radius-lg)',
      '--pf-head': SANS,
      '--pf-glow': '0 0 22px rgba(var(--accent-rgb), 0.45)',
    },
  },
  paper: {
    id: 'paper',
    name: 'Paper',
    about: 'Cream, serif, hairlines',
    banner: paper,
    small: paperSmall,
    focus: '64% 45%',
    light: true,
    shades: {
      page: [247, 241, 227],
      card: null,
      ink: [44, 34, 24],
      bannerInk: [44, 34, 24],
      scrim: [247, 241, 227],
      accent: [122, 70, 38],
      line: 0.26,
    },
    dress: {
      '--radius-look': '0',
      '--pf-head': "'SoulSync Editorial', Georgia, serif",
      '--pf-head-weight': '500',
      '--pf-head-track': '-0.01em',
      // a rule over each part instead of a box around it
      '--pf-card-border': '1px 0 0',
      '--pf-card-side': '0',
    },
  },
  mono: {
    id: 'mono',
    name: 'Mono',
    about: 'Black and white, nothing else',
    banner: mono,
    small: monoSmall,
    focus: '66% 60%',
    light: false,
    shades: {
      page: [0, 0, 0],
      card: [10, 10, 10],
      ink: [255, 255, 255],
      bannerInk: [255, 255, 255],
      scrim: [0, 0, 0],
      accent: [255, 255, 255],
      line: 0.24,
    },
    dress: {
      '--radius-look': 'var(--radius-xs)',
      '--pf-head': SANS,
      '--pf-head-weight': '800',
      '--pf-head-track': '-0.03em',
      // covers and faces too: nothing on this page has a colour
      '--pf-filter': 'grayscale(1) contrast(1.06)',
    },
  },
};

/** an accent, and the shade of it that can be read on a light page */
export const ACCENTS: Record<AccentKey, { name: string; dark: Rgb; light: Rgb }> = {
  green: { name: 'Green', dark: [30, 215, 96], light: [16, 122, 52] },
  purple: { name: 'Purple', dark: [176, 124, 255], light: [112, 48, 200] },
  blue: { name: 'Blue', dark: [92, 156, 255], light: [28, 84, 200] },
  cyan: { name: 'Cyan', dark: [56, 206, 236], light: [8, 108, 132] },
  orange: { name: 'Orange', dark: [255, 146, 48], light: [172, 72, 4] },
  pink: { name: 'Pink', dark: [255, 122, 182], light: [186, 28, 104] },
  red: { name: 'Red', dark: [255, 104, 96], light: [186, 28, 28] },
  yellow: { name: 'Yellow', dark: [245, 200, 60], light: [128, 88, 0] },
  // white on white is nothing: a light page takes its ink instead
  white: { name: 'White', dark: [255, 255, 255], light: [32, 36, 44] },
};

/** what an accent is called: white is ink on a light page */
export const accentName = (key: AccentKey, light: boolean) =>
  key === 'white' && light ? 'Black' : ACCENTS[key].name;

export const templateOf = (raw: unknown): TemplateId =>
  (TEMPLATE_IDS as readonly unknown[]).includes(raw) ? (raw as TemplateId) : 'midnight';
export const accentOf = (raw: unknown): AccentKey | null =>
  (ACCENT_KEYS as readonly unknown[]).includes(raw) ? (raw as AccentKey) : null;

export interface LookChoice {
  template_id?: string | null;
  accent?: string | null;
}

const linear = (c: number) =>
  c / 255 <= 0.04045 ? c / 255 / 12.92 : ((c / 255 + 0.055) / 1.055) ** 2.4;
const brightness = ([r, g, b]: Rgb) => 0.2126 * linear(r) + 0.7152 * linear(g) + 0.0722 * linear(b);
/** how far apart two colours are, the way WCAG counts */
export function contrast(a: Rgb, b: Rgb): number {
  const [hi, lo] = [brightness(a), brightness(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

const NIGHT: Rgb = [8, 10, 14];
const DAY: Rgb = [255, 255, 255];

/** the colours a page ends up with, template and accent together */
export function coloursOf(choice: LookChoice) {
  const look = LOOKS[templateOf(choice.template_id)];
  // mono has no colour, whatever was picked
  const picked = look.id === 'mono' ? null : accentOf(choice.accent);
  const accent = picked ? ACCENTS[picked][look.light ? 'light' : 'dark'] : look.shades.accent;
  const accentTo = picked ? accent : (look.shades.accentTo ?? accent);
  // the words on an accent button: whichever of the two reads better on both ends
  const reads = (ink: Rgb) => Math.min(contrast(ink, accent), contrast(ink, accentTo));
  const onAccent = reads(NIGHT) >= reads(DAY) ? NIGHT : DAY;
  return { look, accent, accentTo, onAccent };
}

const triplet = (c: Rgb) => c.join(', ');
const solid = (c: Rgb) => `rgb(${triplet(c)})`;
const faint = (c: Rgb, alpha: number) => `rgba(${triplet(c)}, ${alpha})`;

/** the player's lifted surfaces, made of the page's own ink */
const LIFTS = [2, 4, 5, 6, 8, 10, 12, 14, 16] as const;
const LINES = [8, 12, 14, 24, 25] as const;

/** everything a page (or a small picture of one) is dressed with */
export function dressOf(choice: LookChoice): CSSProperties {
  const { look, accent, accentTo, onAccent } = coloursOf(choice);
  const { page, card, ink, bannerInk, scrim, line } = look.shades;
  const soft = look.light ? 0.78 : 0.74;
  const vars: Record<string, string> = {
    // the player's own names, so its cards, lists and buttons follow
    '--pl-bg': solid(page),
    '--pl-ink-rgb': triplet(page),
    '--pl-panel': solid(card ?? page),
    '--pl-panel-solid': solid(card ?? page),
    '--pl-line': faint(ink, line),
    '--pl-text': solid(ink),
    '--pl-text-2': faint(ink, soft),
    '--pl-text-3': faint(ink, look.light ? 0.68 : 0.6),
    '--text-1': solid(ink),
    '--accent': solid(accent),
    '--accent-rgb': triplet(accent),
    '--accent-light': solid(accentTo),
    '--accent-light-rgb': triplet(accentTo),
    '--pl-focus': solid(accent),
    // the page's own
    '--pf-card': card ? solid(card) : 'transparent',
    '--pf-ink-rgb': triplet(ink),
    '--pf-banner-ink': solid(bannerInk),
    '--pf-banner-ink-2': faint(bannerInk, look.light && bannerInk === ink ? 0.8 : 0.86),
    '--pf-banner-rgb': triplet(bannerInk),
    '--pf-scrim': triplet(scrim),
    '--pf-accent-to': solid(accentTo),
    '--pf-on-accent': solid(onAccent),
    '--pf-focus-at': look.focus,
    // the dot in front of what's playing, on the banner
    '--pf-live': solid(contrast(accent, scrim) >= 3 ? accent : bannerInk),
    // a picture inside a card
    '--radius-look-in': 'min(var(--radius-look), var(--radius-lg))',
    ...look.dress,
  };
  for (const n of LIFTS) vars[`--elev-a${String(n).padStart(2, '0')}`] = faint(ink, n / 100);
  for (const n of LINES) vars[`--line-a${String(n).padStart(2, '0')}`] = faint(ink, n / 100);
  if (look.light) {
    // a black shadow of 60% is for black pages
    vars['--shadow-a40'] = faint(ink, 0.16);
    vars['--shadow-a60'] = faint(ink, 0.24);
    vars['--shadow-a70'] = faint(ink, 0.28);
  }
  return vars as CSSProperties;
}
