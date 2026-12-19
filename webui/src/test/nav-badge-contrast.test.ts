import { runInNewContext } from 'node:vm';
import { describe, expect, it } from 'vitest';

import { ACCENT_PRESETS } from '@/features/settings/tabs/appearance';

import { read, readCss } from './css-files';

/**
 * #2822: the sidebar counts were white text on the accent, 2.6:1 on the
 * default green and no better on most presets. The badge now reads
 * --on-accent-rgb (black or white per accent, init.js accentInk) and the
 * amber ones --on-warning-rgb. Worked out from the tokens in every theme,
 * every preset and a sweep of custom accents: 4.5:1 or it fails here.
 */

type Vars = Record<string, string>;
type RGB = [number, number, number];

const tokens = readCss('static/tokens.css');
const style = readCss('static/style.css');

function block(selector: string): Vars {
  const vars: Vars = {};
  for (const [, sel, body] of tokens.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    if (!sel.split(',').some((s) => s.trim() === selector)) continue;
    for (const [, name, value] of body.matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g))
      vars[name] = value.trim();
  }
  return vars;
}

const ROOT = block(':root');
const THEME_NAMES = [...tokens.matchAll(/:root\[data-theme="([\w-]+)"\]\s*\{/g)].map((m) => m[1]);
const THEMES: Record<string, Vars> = Object.fromEntries([
  ['dark', ROOT],
  ...THEME_NAMES.map((t) => [t, { ...ROOT, ...block(`:root[data-theme="${t}"]`) }]),
]);

function triplet(vars: Vars, name: string): RGB {
  let value: string | undefined = vars[name];
  for (let i = 0; value?.startsWith('var(') && i < 8; i++) {
    const m: RegExpMatchArray | null = value.match(/^var\(\s*(--[\w-]+)\s*(?:,\s*(.+))?\)$/);
    value = m ? (vars[m[1]] ?? m[2]) : undefined;
  }
  const parts = (value ?? '').split(',').map((p) => Number(p.trim()));
  if (parts.length !== 3 || parts.some((p) => !Number.isFinite(p)))
    throw new Error(`${name} is not an rgb triplet: ${value}`);
  return parts as RGB;
}

function lum([r, g, b]: RGB): number {
  const lin = (c: number) => {
    const v = c / 255;
    return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
}

function contrast(a: RGB, b: RGB): number {
  const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

// the live rule, straight out of init.js, so this tests what ships
const initJs = read('static/init.js');
const inkSource = initJs.match(/function accentInk\(r, g, b\) \{[\s\S]*?\n\}/)?.[0];
const sandbox: { accentInk?: (r: number, g: number, b: number) => RGB } = {};
runInNewContext(`${inkSource}; this.accentInk = accentInk;`, sandbox);
const accentInk = (r: number, g: number, b: number): RGB => [...sandbox.accentInk!(r, g, b)] as RGB;

function hexRgb(hex: string): RGB {
  return [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)) as RGB;
}

function rule(selector: string): string {
  const esc = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const m = style.match(new RegExp(`(?:^|\\})\\s*${esc}\\s*\\{([^}]*)\\}`));
  if (!m) throw new Error(`no rule ${selector}`);
  return m[1];
}

describe('sidebar count badges read on every accent and theme (#2822)', () => {
  it('finds the themes and the live ink rule', () => {
    expect(THEME_NAMES.length).toBeGreaterThanOrEqual(15);
    expect(inkSource).toBeTruthy();
  });

  it('paints with the ink tokens, at a size and weight you can read', () => {
    const badge = rule('.dl-nav-badge');
    expect(badge).toMatch(/background:\s*rgb\(var\(--accent-rgb\)\)/);
    expect(badge).toMatch(/color:\s*rgb\(var\(--on-accent-rgb\)\)/);
    expect(badge).toMatch(/tabular-nums/);
    for (const sel of ['.dl-nav-badge', '.issues-nav-badge']) {
      const body = rule(sel);
      expect(Number(body.match(/font-size:\s*(\d+)px/)?.[1])).toBeGreaterThanOrEqual(11);
      expect(Number(body.match(/font-weight:\s*(\d+)/)?.[1])).toBeGreaterThanOrEqual(700);
    }
    const amber = rule(
      '.dl-nav-badge.dl-nav-badge--review,\n.dl-nav-badge.dl-nav-badge--attention',
    );
    expect(amber).toMatch(/background:\s*rgb\(var\(--warning-rgb\)\)/);
    expect(amber).toMatch(/color:\s*rgb\(var\(--on-warning-rgb\)\)/);
    expect(rule('.issues-nav-badge')).toMatch(/color:\s*rgb\(var\(--on-warning-rgb\)\)/);
  });

  it('the default accent and its ink clear 4.5:1 in every theme', () => {
    for (const [name, vars] of Object.entries(THEMES)) {
      const ratio = contrast(triplet(vars, '--accent-rgb'), triplet(vars, '--on-accent-rgb'));
      expect(ratio, name).toBeGreaterThanOrEqual(4.5);
      // the default ink is what the rule picks for the default accent
      expect(triplet(vars, '--on-accent-rgb'), name).toEqual(
        accentInk(...triplet(vars, '--accent-rgb')),
      );
    }
  });

  it('the amber badges clear 4.5:1 in every theme', () => {
    for (const [name, vars] of Object.entries(THEMES)) {
      const ratio = contrast(triplet(vars, '--warning-rgb'), triplet(vars, '--on-warning-rgb'));
      expect(ratio, name).toBeGreaterThanOrEqual(4.5);
    }
  });

  it('every preset accent and any custom one clears 4.5:1', () => {
    const accents: RGB[] = ACCENT_PRESETS.filter((p) => p.value.startsWith('#')).map((p) =>
      hexRgb(p.value),
    );
    for (let r = 0; r <= 255; r += 17)
      for (let g = 0; g <= 255; g += 17) for (let b = 0; b <= 255; b += 17) accents.push([r, g, b]);
    for (const a of accents) {
      expect(contrast(a, accentInk(...a)), a.join(',')).toBeGreaterThanOrEqual(4.5);
    }
  });
});
