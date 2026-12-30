import { describe, expect, it } from 'vitest';

import {
  ACCENT_KEYS,
  accentOf,
  ACCENTS,
  coloursOf,
  contrast,
  dressOf,
  LOOKS,
  TEMPLATE_IDS,
  templateOf,
} from './-looks';

type Rgb = [number, number, number];
/** a colour laid over another */
const over = (top: readonly number[], alpha: number, under: readonly number[]) =>
  top.map((c, i) => c * alpha + under[i] * (1 - alpha)) as Rgb;
const alphaOf = (value: unknown) => Number(/, ([\d.]+)\)$/.exec(String(value))?.[1] ?? 1);

describe('the looks of a profile page', () => {
  it('measures the way WCAG does', () => {
    expect(contrast([0, 0, 0], [255, 255, 255])).toBeCloseTo(21, 5);
    expect(contrast([118, 118, 118], [255, 255, 255])).toBeCloseTo(4.54, 2);
    // the bright green is for dark pages: this is why there are two of each
    expect(contrast(ACCENTS.green.dark, [255, 255, 255])).toBeLessThan(3);
  });

  it('a name nobody knows is midnight, and a colour nobody knows is none', () => {
    for (const raw of [
      'rainbow',
      '',
      null,
      undefined,
      7,
      {},
      ['paper'],
      '__proto__',
      'constructor',
    ])
      expect(templateOf(raw)).toBe('midnight');
    for (const raw of ['#ff0000', 'url(//e.x)', '', null, undefined, 7, 'toString'])
      expect(accentOf(raw)).toBeNull();
    expect(dressOf({ template_id: 'x"; background: url(//e.x)', accent: 'red;' })).toEqual(
      dressOf({}),
    );
  });

  it('everything is there for each of the six', () => {
    expect(Object.keys(LOOKS)).toEqual([...TEMPLATE_IDS]);
    expect(Object.keys(ACCENTS)).toEqual([...ACCENT_KEYS]);
    const names = Object.keys(dressOf({}));
    for (const id of TEMPLATE_IDS) {
      expect(LOOKS[id].id).toBe(id);
      expect(LOOKS[id].banner).toBeTruthy();
      expect(LOOKS[id].small).not.toBe(LOOKS[id].banner);
      const vars = Object.keys(dressOf({ template_id: id }));
      // a variable one look leaves out would come from the page around it
      expect(names.filter((n) => !vars.includes(n))).toEqual([]);
    }
  });

  const pairs = TEMPLATE_IDS.flatMap((id) => [null, ...ACCENT_KEYS].map((a) => [id, a] as const));

  it.each(pairs)('%s with %s can be read', (template_id, accent) => {
    const { look, accent: main, accentTo, onAccent } = coloursOf({ template_id, accent });
    const { page, card, ink, bannerInk, scrim } = look.shades;
    const vars = dressOf({ template_id, accent }) as Record<string, string>;
    for (const ground of [page, card ?? page]) {
      expect(contrast(ink, ground)).toBeGreaterThan(7);
      // small print, and the accent as words ("Show all 16")
      expect(contrast(over(ink, alphaOf(vars['--pl-text-3']), ground), ground)).toBeGreaterThan(
        4.5,
      );
      expect(contrast(main, ground)).toBeGreaterThan(4.5);
      // a bar's other end only has to be seen
      expect(contrast(accentTo, ground)).toBeGreaterThan(3);
    }
    expect(contrast(bannerInk, scrim)).toBeGreaterThan(7);
    expect(
      contrast(over(bannerInk, alphaOf(vars['--pf-banner-ink-2']), scrim), scrim),
    ).toBeGreaterThan(4.5);
    // the words on a button that runs from one colour to the other
    expect(contrast(onAccent, main)).toBeGreaterThan(4.5);
    expect(contrast(onAccent, accentTo)).toBeGreaterThan(3.8);
  });

  it('mono stays without a colour', () => {
    expect(dressOf({ template_id: 'mono', accent: 'pink' })).toEqual(
      dressOf({ template_id: 'mono' }),
    );
    expect(dressOf({ template_id: 'paper', accent: 'pink' })).not.toEqual(
      dressOf({ template_id: 'paper' }),
    );
  });
});
