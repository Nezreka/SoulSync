/**
 * how now playing looks: a small file of names and colours, nothing that
 * runs. the phone, the tv and this player read the same one. what a player
 * doesn't know (a newer stage, say) it says no to, it doesn't guess.
 */

export interface SkinBack {
  /** blur: the cover, out of focus. cover: the cover itself. flat, fade, glow: only ``colors`` */
  kind: string;
  colors: string[];
  /** how much of the first colour lies over a cover, 0 to 1 */
  dim: number;
  /** film grain */
  grain: boolean;
}

export interface Skin {
  id: string;
  name: string;
  by: string;
  /** the format's version, not the skin's */
  v: number;
  /** what's in the middle: one of STAGES */
  stage: string;
  back: SkinBack;
  /** text and buttons */
  ink: string;
  /** the played part, and whatever is switched on */
  accent: string;
  /** the seek bar: one of SEEKS */
  seek: string;
  /** one of FONTS, for the title */
  font: string;
  /** the cover's corners */
  corner: number;
  /** the stage's own colours, by part: "shell", "label", "plate" */
  parts: Record<string, string>;
}

export const VERSION = 1;
export const MOST_LETTERS = 20_000;
const ID = /^[a-z0-9][a-z0-9-]{0,39}$/;
export const STAGES = [
  'cover',
  'poster',
  'polaroid',
  'vinyl',
  'cassette',
  'reel',
  'disc',
  'meters',
  'tuner',
  'orbit',
  'type',
  'globe',
  'desktop',
  'pocket',
  'rack',
] as const;
/** these are the whole player, buttons and all, not only what's in the middle */
export const WHOLE: ReadonlySet<string> = new Set(['desktop', 'pocket', 'rack']);
export const SEEKS = ['wave', 'line', 'dots', 'ticks'] as const;
export const FONTS = ['sans', 'condensed', 'serif', 'mono', 'hand', 'script'] as const;
export const BACKS = ['blur', 'cover', 'flat', 'fade', 'glow'] as const;

type Loose = Partial<Omit<Skin, 'back'>> & { back?: Partial<SkinBack> };

/** a skin from the few things that are its own. the rest is as the app has it */
export function skin(own: Loose & { id: string; name: string }): Skin {
  return {
    by: 'SoulSync',
    v: VERSION,
    stage: 'cover',
    ink: '#FFFFFF',
    accent: '$main+0.25',
    seek: 'wave',
    font: 'sans',
    corner: 22,
    parts: {},
    ...own,
    back: { kind: 'blur', colors: ['#07080E'], dim: 0.62, grain: false, ...own.back },
  };
}

const SHAPE = /^(#[0-9a-fA-F]{6}|\$main|\$accent)((?:[*+@](?:0(?:\.\d+)?|1(?:\.0+)?|\.\d+))*)$/;

/** is ``text`` a colour as a skin writes it */
export function isColor(text: string): boolean {
  return SHAPE.test(text);
}

const has = (list: readonly string[], one: string) => list.includes(one);

/** what's wrong with it, in words for whoever made it. null: nothing */
export function problem(s: Skin): string | null {
  if (s.v > VERSION) return 'It was made for a newer SoulSync.';
  if (!ID.test(s.id)) return 'The id may only have small letters, numbers and dashes, 40 at most.';
  if (!s.name.trim() || s.name.length > 40) return 'The name has to be 1 to 40 letters long.';
  if (s.by.length > 40) return '"by" can be 40 letters at most.';
  if (!has(STAGES, s.stage)) return `There's no stage called "${s.stage.slice(0, 24)}".`;
  if (!has(SEEKS, s.seek)) return `There's no seek bar called "${s.seek.slice(0, 24)}".`;
  if (!has(FONTS, s.font)) return `There's no font called "${s.font.slice(0, 24)}".`;
  if (!(s.corner >= 0 && s.corner <= 200)) return 'Corners go from 0 to 200.';
  if (!has(BACKS, s.back.kind))
    return `There's no background called "${s.back.kind.slice(0, 24)}".`;
  if (!s.back.colors.length || s.back.colors.length > 4) return 'A background has 1 to 4 colours.';
  if (!(s.back.dim >= 0 && s.back.dim <= 1)) return '"dim" goes from 0 to 1.';
  if (Object.keys(s.parts).length > 24) return "That's too many parts, 24 at most.";
  const wrong = [s.ink, s.accent, ...s.back.colors, ...Object.values(s.parts)].find(
    (c) => !isColor(c),
  );
  return wrong === undefined ? null : `"${wrong.slice(0, 24)}" isn't a colour.`;
}

const isText = (v: unknown): v is string => typeof v === 'string';
const isPlain = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);

/** json as a skin, only the fields a skin has. null: it isn't one */
function shaped(raw: unknown): Skin | null {
  if (!isPlain(raw) || !isText(raw.id) || !isText(raw.name)) return null;
  const texts = ['by', 'stage', 'ink', 'accent', 'seek', 'font'] as const;
  const own: Record<string, unknown> = { id: raw.id, name: raw.name };
  for (const key of texts) {
    if (raw[key] === undefined) continue;
    if (!isText(raw[key])) return null;
    own[key] = raw[key];
  }
  for (const key of ['v', 'corner'] as const) {
    if (raw[key] === undefined) continue;
    if (!Number.isInteger(raw[key])) return null;
    own[key] = raw[key];
  }
  if (raw.parts !== undefined) {
    if (!isPlain(raw.parts) || !Object.values(raw.parts).every(isText)) return null;
    own.parts = { ...raw.parts };
  }
  if (raw.back !== undefined) {
    const b = raw.back;
    if (!isPlain(b)) return null;
    const back: Record<string, unknown> = {};
    if (b.kind !== undefined) {
      if (!isText(b.kind)) return null;
      back.kind = b.kind;
    }
    if (b.colors !== undefined) {
      if (!Array.isArray(b.colors) || !b.colors.every(isText)) return null;
      back.colors = [...b.colors];
    }
    if (b.dim !== undefined) {
      if (typeof b.dim !== 'number') return null;
      back.dim = b.dim;
    }
    if (b.grain !== undefined) {
      if (typeof b.grain !== 'boolean') return null;
      back.grain = b.grain;
    }
    own.back = back;
  }
  return skin(own as unknown as Skin);
}

/** a skin somebody made, or the words to show */
export function readSkin(text: string): Skin | string {
  if (text.length > MOST_LETTERS) return 'That file is too big for a skin.';
  let raw: unknown;
  try {
    raw = JSON.parse(text);
  } catch {
    return "That isn't a skin file.";
  }
  return takeSkin(raw) ?? "That isn't a skin file.";
}

/** the same for something already parsed. null: not a skin at all */
export function takeSkin(raw: unknown): Skin | string | null {
  const s = shaped(raw);
  return s && (problem(s) ?? s);
}

export function writeSkin(s: Skin): string {
  return JSON.stringify(s, null, 2);
}
