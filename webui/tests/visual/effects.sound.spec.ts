import { expect, type Page, test } from '@playwright/test';
import { resolve } from 'node:path';
import { build } from 'rolldown';

/**
 * the dials beside the equalizer, in a real browser: what comes out is
 * measured. jsdom has no sound at all. the app's own tests ask the same of
 * its dials (EffectsTest.kt), so the two sound alike.
 */

const RATE = 48_000;
type Set = Partial<Record<'bass' | 'punch' | 'air' | 'width' | 'room' | 'balance', number>>;
interface Measured {
  loudest: number;
  rms: { left: number; right: number; mid: number; side: number };
  at: Record<number, { left: number; mid: number; side: number }>;
  /** the biggest step from one sample to the next */
  step: number;
  parts: number[];
  bad: boolean;
}

let code = '';
test.beforeAll(async () => {
  const { output } = await build({
    input: resolve(process.cwd(), 'src/routes/player/-engine/effects.ts'),
    write: false,
    output: { format: 'iife', name: 'Dials' },
  });
  code = output[0].code;
});
test.beforeEach(async ({ page }) => {
  await page.addScriptTag({ content: code });
});

/**
 * a song through the dials. ``song`` is the body of a function of t (seconds)
 * that gives [left, right]; ``turns`` are dials turned while it plays
 */
async function heard(
  page: Page,
  set: Set,
  o: {
    song: string;
    seconds?: number;
    skip?: number;
    tones?: number[];
    turns?: [number, Set][];
    parts?: [number, number][];
    without?: boolean;
  },
): Promise<Measured> {
  await page.addScriptTag({ content: `window.song = (t, i, mem) => { ${o.song} };` });
  return page.evaluate(
    async ({ set, o, rate }) => {
      const { seconds = 1.4, skip = 0.4, tones = [], turns = [], parts = [] } = o;
      const { buildEffects, NO_EFFECTS } = (window as any).Dials;
      const ctx = new OfflineAudioContext(2, Math.floor(seconds * rate), rate);
      const song = ctx.createBuffer(2, ctx.length, rate);
      const mem = {};
      for (let i = 0; i < ctx.length; i++) {
        const [l, r] = (window as any).song(i / rate, i, mem);
        song.getChannelData(0)[i] = l;
        song.getChannelData(1)[i] = r;
      }
      const from = ctx.createBufferSource();
      from.buffer = song;
      if (o.without) from.connect(ctx.destination);
      else {
        const rack = buildEffects(ctx);
        rack.turn({ ...NO_EFFECTS, ...set }, true);
        from.connect(rack.input);
        rack.output.connect(ctx.destination);
        for (const [at, to] of turns)
          void ctx.suspend(at).then(() => {
            rack.turn({ ...NO_EFFECTS, ...to });
            return ctx.resume();
          });
      }
      from.start();
      const out = await ctx.startRendering();
      const first = Math.floor(skip * rate);
      const l = out.getChannelData(0).slice(first);
      const r = out.getChannelData(1).slice(first);
      const mid = l.map((v, i) => (v + r[i]) / 2);
      const side = l.map((v, i) => (v - r[i]) / 2);
      const rms = (x: Float32Array) => Math.sqrt(x.reduce((a, v) => a + v * v, 0) / x.length);
      const at = (x: Float32Array, hz: number) => {
        let [a, b] = [0, 0];
        for (let i = 0; i < x.length; i++) {
          const w = 0.5 - 0.5 * Math.cos((2 * Math.PI * i) / x.length);
          a += x[i] * w * Math.cos((2 * Math.PI * hz * i) / rate);
          b += x[i] * w * Math.sin((2 * Math.PI * hz * i) / rate);
        }
        return (Math.hypot(a, b) * 4) / x.length;
      };
      return {
        loudest: Math.max(
          l.reduce((a, v) => Math.max(a, Math.abs(v)), 0),
          r.reduce((a, v) => Math.max(a, Math.abs(v)), 0),
        ),
        rms: { left: rms(l), right: rms(r), mid: rms(mid), side: rms(side) },
        at: Object.fromEntries(
          tones.map((hz) => [hz, { left: at(l, hz), mid: at(mid, hz), side: at(side, hz) }]),
        ),
        step: l.reduce((a, v, i) => (i ? Math.max(a, Math.abs(v - l[i - 1])) : 0), 0),
        parts: parts.map(([a, b]) => rms(l.slice(Math.floor(a * rate), Math.floor(b * rate)))),
        bad: l.some(Number.isNaN) || r.some(Number.isNaN),
      };
    },
    { set, o, rate: RATE },
  );
}

const db = (k: number) => 20 * Math.log10(Math.max(k, 1e-12));
const between = (got: number, least: number, most: number, what: string) => {
  expect(got, what).toBeGreaterThanOrEqual(least);
  expect(got, what).toBeLessThanOrEqual(most);
};
const tone = (hz: number, k = 0.1) =>
  `const v = ${k} * Math.sin(2 * Math.PI * ${hz} * t); return [v, v];`;

test('with every dial at zero the song is what it was', async ({ page }) => {
  const m = await heard(page, {}, { song: tone(440, 0.5), tones: [440, 880, 1320] });
  between(db(m.at[440].left / 0.5), -0.05, 0.05, 'as loud');
  expect(db(m.at[1320].left / 0.5), 'clean').toBeLessThan(-90);
});

test('deep bass lifts the bottom, leaves the rest, and gives small speakers its overtones', async ({
  page,
}) => {
  const gain = async (hz: number, bass = 100) =>
    db((await heard(page, { bass }, { song: tone(hz), tones: [hz] })).at[hz].left / 0.1);
  between(await gain(40), 4.5, 7.5, '40 Hz');
  between(await gain(1000), -0.4, 0.4, '1 kHz');
  between(await gain(6000), -0.1, 0.1, '6 kHz');
  between(await gain(40, 50), 2, 4.3, 'half the dial is about half of it');
  const low = await heard(page, { bass: 100 }, { song: tone(50, 0.4), tones: [150] });
  expect(db(low.at[150].left / 0.4), 'overtones').toBeGreaterThan(-26);
});

test('punch is for what starts, a held note stays as it was', async ({ page }) => {
  for (const hz of [50, 220, 3000]) {
    const m = await heard(page, { punch: 100 }, { song: tone(hz, 0.3), tones: [hz, hz * 3] });
    between(db(m.at[hz].left / 0.3), -0.7, 0.7, `${hz} Hz held`);
    expect(db(m.at[hz * 3].left / m.at[hz].left), `clean at ${hz}`).toBeLessThan(-55);
  }
  // a hit four times a second
  const o = {
    song: 'const v = 0.35 * Math.sin(2 * Math.PI * 180 * t) * Math.exp(-(t % 0.25) * 22); return [v, v];',
    seconds: 2.025,
    skip: 0.525,
    parts: Array.from(
      { length: 5 },
      (_, i) => [i * 0.25 + 0.15, i * 0.25 + 0.2] as [number, number],
    ),
  };
  const plain = await heard(page, {}, o);
  const hard = await heard(page, { punch: 100 }, o);
  between(db(hard.loudest / plain.loudest), 1.5, 5, 'the hit');
  hard.parts.forEach((v, i) => between(db(v / plain.parts[i]), -0.8, 0.8, 'what comes after it'));
});

test('air makes a top where there was none', async ({ page }) => {
  const air = async (hz: number, at: number, k = 0.05) =>
    db((await heard(page, { air: 100 }, { song: tone(hz, k), tones: [at] })).at[at].left / k);
  between(await air(7000, 14_000), -20, -4, 'an octave up');
  between(await air(14_000, 14_000), 1, 5, 'the top itself');
  between(await air(300, 300, 0.1), -0.3, 0.3, '300 Hz');
  // nothing gets folded down into the song from what's too high for the file
  expect(await air(20_000, 8000), 'folded down').toBeLessThan(-40);
});

test('width spreads the sides, keeps the bass in the middle, and is gone in mono', async ({
  page,
}) => {
  const song = `const a = 0.2 * Math.sin(2 * Math.PI * 900 * t);
    const b = 0.08 * Math.sin(2 * Math.PI * 1500 * t); return [a + b, a - b];`;
  const wide = await heard(page, { width: 100 }, { song, tones: [900, 1500] });
  between(db(wide.at[1500].side / 0.08), 4, 6.5, 'the sides');
  between(db(wide.at[900].mid / 0.2), -1.2, -0.6, 'the middle');
  expect(wide.at[1500].mid, 'in mono nothing new is left').toBeLessThan(1e-5);
  const one = await heard(page, { width: 100 }, { song: tone(900, 0.2) });
  between(db(one.rms.side / one.rms.mid), -16, -7, 'a mono song gets sides');
  const low = await heard(page, { width: 100 }, { song: tone(60, 0.2) });
  expect(db(low.rms.side / low.rms.mid), "its bass doesn't").toBeLessThan(-24);
});

test('a room answers, and falls quiet in a second', async ({ page }) => {
  const clap = await heard(
    page,
    { room: 100 },
    {
      song: 'const v = i < 48 ? 0.8 : 0; return [v, v];',
      seconds: 3,
      skip: 0,
      parts: [
        [0.05, 0.15],
        [0.45, 0.55],
        [2.5, 3],
      ],
    },
  );
  const [early, later, gone] = clap.parts.map(db);
  expect(early, "it's there").toBeGreaterThan(-52);
  between(early - later, 17, 45, '0.4 s later');
  expect(gone, 'and then gone').toBeLessThan(-100);
  // about as loud under a song as a room is: what the song hasn't got is the room
  const noise = `mem.s = (Math.imul(mem.s ?? 7, 1664525) + 1013904223) | 0;
    const v = (mem.s / 2 ** 31) * 0.2; return [v, v];`;
  const wet = await heard(page, { room: 100 }, { song: noise, seconds: 2 });
  const dry = await heard(page, {}, { song: noise, seconds: 2 });
  const room = Math.sqrt(wet.rms.left ** 2 - dry.rms.left ** 2);
  between(db(room / dry.rms.left), -13, -5, 'the room alone');
});

test('the balance turns the other side down and leaves its own', async ({ page }) => {
  const m = await heard(page, { balance: 50 }, { song: tone(440, 0.4) });
  between(db(m.rms.left / (0.4 / Math.SQRT2)), -6.2, -5.9, 'left');
  between(db(m.rms.right / (0.4 / Math.SQRT2)), -0.1, 0.1, 'right');
});

test("however far they're turned nothing clips, and nothing goes wild", async ({ page }) => {
  const all = { bass: 100, punch: 100, air: 100, width: 100, room: 100 };
  for (const song of [
    'const v = Math.sin(2 * Math.PI * 55 * t) > 0 ? 1 : -1; return [v, -v];',
    'const v = Math.sin(2 * Math.PI * (30 + 9000 * (t % 1)) * t); return [v, v];',
    `const n = () => (mem.s = (Math.imul(mem.s ?? 7, 1664525) + 1013904223) | 0) / 2 ** 31;
     return t < 2 ? [n(), n()] : [0, 0];`,
  ]) {
    const m = await heard(page, all, { song, seconds: 5, skip: 0, parts: [[4.5, 5]] });
    expect(m.bad).toBe(false);
    expect(m.loudest).toBeLessThanOrEqual(0.9851);
    if (song.includes('mem')) expect(m.parts[0], 'silence is silent again').toBeLessThan(1e-5);
  }
});

test('turning a dial is heard without a click', async ({ page }) => {
  const m = await heard(
    page,
    {},
    {
      song: tone(220, 0.27),
      seconds: 1.4,
      skip: 0.02,
      turns: [
        [0.2, { bass: 100 }],
        [0.4, { bass: 100, room: 100 }],
        [0.6, { width: 100, air: 100 }],
        [0.8, {}],
      ],
    },
  );
  // a 220 hz tone at most 2.2 times as loud moves this much from one sample to the next
  expect(m.step).toBeLessThan(((0.27 * 2 * Math.PI * 220) / RATE) * 2.2);
});
