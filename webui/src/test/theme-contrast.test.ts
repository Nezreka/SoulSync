import { describe, expect, it } from 'vitest';

import { readCss } from './css-files';

/**
 * Contrast guard for the themes in tokens.css (light-mode-design prototype).
 * Every text token must read on every surface token it is used on, in every
 * theme: WCAG AA, 4.5:1 for body text, 3:1 for the quiet tier (text-3 is
 * meta copy at 12px+, held to AA too). A theme edit that drops a pair below
 * fails here before anyone sees it.
 */

type Vars = Record<string, string>;

const css = readCss('static/tokens.css');

function block(selector: string): Vars {
  const vars: Vars = {};
  // a selector list may hold the one asked for; read every block that names it
  const re = /([^{}]+)\{([^{}]*)\}/g;
  for (const [, sel, body] of css.matchAll(re)) {
    if (!sel.split(',').some((s) => s.trim() === selector)) continue;
    for (const [, name, value] of body.matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g))
      vars[name] = value.trim();
  }
  return vars;
}

const ROOT = block(':root');
const THEMES: Record<string, Vars> = {
  dark: ROOT,
  light: { ...ROOT, ...block(':root[data-theme="light"]') },
  oled: { ...ROOT, ...block(':root[data-theme="oled"]') },
  dim: { ...ROOT, ...block(':root[data-theme="dim"]') },
  nord: { ...ROOT, ...block(':root[data-theme="nord"]') },
  catppuccin: { ...ROOT, ...block(':root[data-theme="catppuccin"]') },
  forest: { ...ROOT, ...block(':root[data-theme="forest"]') },
  'high-contrast': { ...ROOT, ...block(':root[data-theme="high-contrast"]') },
  synthwave: { ...ROOT, ...block(':root[data-theme="synthwave"]') },
  terminal: { ...ROOT, ...block(':root[data-theme="terminal"]') },
  amber: { ...ROOT, ...block(':root[data-theme="amber"]') },
  paper: { ...ROOT, ...block(':root[data-theme="paper"]') },
  brutalist: { ...ROOT, ...block(':root[data-theme="brutalist"]') },
  aero: { ...ROOT, ...block(':root[data-theme="aero"]') },
  retro: { ...ROOT, ...block(':root[data-theme="retro"]') },
  gameboy: { ...ROOT, ...block(':root[data-theme="gameboy"]') },
};

function resolveVar(vars: Vars, value: string, depth = 0): string {
  if (depth > 12) throw new Error(`var loop: ${value}`);
  return value.replace(
    /var\(\s*(--[\w-]+)\s*(?:,\s*([^()]*(?:\([^()]*\))?[^()]*))?\)/g,
    (_, name, fallback) => {
      const next = vars[name] ?? fallback;
      if (next === undefined) throw new Error(`undefined ${name}`);
      return resolveVar(vars, next, depth + 1);
    },
  );
}

type RGBA = [number, number, number, number];

function color(vars: Vars, name: string): RGBA {
  const value = resolveVar(vars, `var(${name})`).trim();
  const hex = value.match(/^#([0-9a-f]{3,8})$/i);
  if (hex) {
    let h = hex[1];
    if (h.length <= 4)
      h = h
        .split('')
        .map((c) => c + c)
        .join('');
    const n = (i: number) => parseInt(h.slice(i, i + 2), 16);
    return [n(0), n(2), n(4), h.length === 8 ? n(6) / 255 : 1];
  }
  const fn = value.match(/^rgba?\(([^)]+)\)$/);
  if (fn) {
    const p = fn[1]
      .split(/[\s,/]+/)
      .filter(Boolean)
      .map(Number);
    return [p[0], p[1], p[2], p[3] ?? 1];
  }
  throw new Error(`${name}: can't read ${value}`);
}

const over = (top: RGBA, under: RGBA): RGBA => [
  top[0] * top[3] + under[0] * (1 - top[3]),
  top[1] * top[3] + under[1] * (1 - top[3]),
  top[2] * top[3] + under[2] * (1 - top[3]),
  1,
];

function luminance([r, g, b]: RGBA) {
  const f = (c: number) => {
    c /= 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
}

function ratio(a: RGBA, b: RGBA) {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

/** the page canvas each theme paints first (body and main content) */
const CANVAS = '--n12-rgb';

const TEXT = [
  '--text-1',
  '--text-2',
  '--text-3',
  '--text-secondary',
  '--text-soft',
  '--fg-a60',
  '--fg-a50',
];
const STATUS = ['--success', '--danger', '--warning', '--info'];
const SURFACES = ['--bg-primary', '--bg-surface', '--bg-raised', '--bg-secondary'];

describe.each(Object.keys(THEMES))('%s theme', (theme) => {
  const vars = THEMES[theme];
  const canvasRgb = resolveVar(vars, `var(${CANVAS})`);
  const canvas: RGBA = [...(canvasRgb.split(',').map(Number) as [number, number, number]), 1];

  it.each(SURFACES.flatMap((s) => TEXT.map((t) => [t, s])))('%s reads on %s', (text, surface) => {
    const bg = over(color(vars, surface), canvas);
    const fg = over(color(vars, text), bg);
    expect(ratio(fg, bg), `${text} on ${surface}`).toBeGreaterThanOrEqual(4.5);
  });

  it.each(STATUS)('%s reads on the raised surface', (text) => {
    const bg = over(color(vars, '--bg-raised'), canvas);
    expect(
      ratio(over(color(vars, text), bg), bg),
      `${text} on ${theme} raised`,
    ).toBeGreaterThanOrEqual(4.5);
  });
});
