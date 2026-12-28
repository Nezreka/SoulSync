/** a skin with the song's own colours filled in: what the screens draw with */

import type { AmbientColors } from '@/lib/visualizer';

import type { Skin } from './skin';

import { alpha, BLACK, contrast, mix, readable, readColor, solid, type Rgba } from './color';

const FAMILIES: Record<string, string> = {
  condensed:
    "'Roboto Condensed', 'Arial Narrow', 'Avenir Next Condensed', 'Liberation Sans Narrow', sans-serif",
  serif: "Georgia, 'Iowan Old Style', 'Times New Roman', serif",
  mono: "ui-monospace, 'Cascadia Mono', Consolas, Menlo, monospace",
  hand: "'Segoe Print', 'Bradley Hand', 'Chalkboard SE', 'Comic Sans MS', cursive",
  script: "'Segoe Script', 'Snell Roundhand', 'Brush Script MT', cursive",
};

/** the computer's own fonts: nothing to load, and other alphabets work */
export function family(font: string): string {
  return FAMILIES[font] ?? "'Inter', system-ui, sans-serif";
}

export interface Look {
  skin: Skin;
  cover: AmbientColors;
  /** the background's colours, first to last */
  back: Rgba[];
  /** about what the title and the buttons sit on */
  ground: Rgba;
  ink: Rgba;
  faint: Rgba;
  hair: Rgba;
  accent: Rgba;
  /** for a button that's on: never dimmer than the ones that are off */
  bright: Rgba;
  /** on a button filled with the ink */
  onInk: Rgba;
  /** dark words on a light ground */
  light: boolean;
  font: string;
  /** one text for everything above, to know when a drawing is out of date */
  key: string;
  /** a part's colour, or ``otherwise`` */
  part(name: string, otherwise: string): Rgba;
}

/** words on one of the parts */
export const on = (ground: Rgba, ink: Rgba): Rgba => readable(ink, ground);

export function lookOf(skin: Skin, cover: AmbientColors): Look {
  const read = (text: string) => readColor(text, cover);
  const back = skin.back.colors.map(read);
  const first = back[0];
  const ground = solid(
    skin.back.kind === 'fade'
      ? mix(first, back[back.length - 1], 0.7)
      : skin.back.kind === 'glow'
        ? mix(first, back[1] ?? first, 0.25)
        : first,
  );
  const ink = readable(read(skin.ink), ground, 7);
  const accent = read(skin.accent);
  const { main: m, accent: a } = cover;
  return {
    skin,
    cover,
    back,
    ground,
    ink,
    faint: alpha(ink, 0.24),
    hair: alpha(ink, 0.1),
    accent: readable(accent, ground, 3),
    bright: readable(accent, ground, 6),
    onInk: readable(ground, ink),
    light: contrast(ground, BLACK) > 10,
    font: family(skin.font),
    key: `${JSON.stringify(skin)}|${m.r},${m.g},${m.b}|${a.r},${a.g},${a.b}`,
    part: (name, otherwise) => read(skin.parts[name] ?? otherwise),
  };
}

/** for a song without a cover: the two colours its place is filled with */
export const blank = (look: Look): { from: Rgba; to: Rgba } => ({
  from: [look.cover.main.r, look.cover.main.g, look.cover.main.b, 1],
  to: [look.cover.accent.r, look.cover.accent.g, look.cover.accent.b, 1],
});

const rgb = (c: Rgba) => `${c[0]}, ${c[1]}, ${c[2]}`;

/** the look as the css reads it (skins.module.css, .skinned) */
export function lookStyle(look: Look): Record<string, string> {
  return {
    '--sk-ink': rgb(look.ink),
    '--sk-ground': rgb(look.ground),
    '--sk-accent': rgb(look.accent),
    '--sk-bright': rgb(look.bright),
    '--sk-on-ink': rgb(look.onInk),
    // menus and panels: the ground, a step towards the ink
    '--sk-raise': rgb(mix(look.ground, look.ink, look.light ? 0.05 : 0.09)),
    '--sk-font': look.font,
    '--amb-rgb': rgb([look.cover.main.r, look.cover.main.g, look.cover.main.b, 1]),
    '--amb2-rgb': rgb([look.cover.accent.r, look.cover.accent.g, look.cover.accent.b, 1]),
    // on paper a glow is a smudge, and a shadow is grey
    '--glow': look.light ? '0' : '0.55',
    '--shadow-a60': `rgba(0, 0, 0, ${look.light ? 0.24 : 0.6})`,
  };
}
