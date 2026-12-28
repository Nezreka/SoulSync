/** how many colours the picture gets, as you'd set it on a computer of 1995.
 *  a colour here is a plain 0xRRGGBB */

export const COLOURS = [
  { key: '2', label: '2 colors' },
  { key: '16', label: '16 colors' },
  { key: '256', label: '256 colors' },
  { key: 'all', label: 'All colors' },
] as const;
export type Colours = (typeof COLOURS)[number]['key'];

export const coloursOf = (key: unknown): Colours =>
  COLOURS.find((c) => c.key === key)?.key ?? '256';

export const BLACK = 0x000000;
export const WHITE = 0xffffff;

/** the sixteen every screen had */
export const SCREEN = [
  0x000000, 0x800000, 0x008000, 0x808000, 0x000080, 0x800080, 0x008080, 0xc0c0c0, 0x808080,
  0xff0000, 0x00ff00, 0xffff00, 0x0000ff, 0xff00ff, 0x00ffff, 0xffffff,
];

/** the order the dots of a square come on in (bayer) */
const GRID = Array.from({ length: 64 }, (_, i) => {
  let a = (i & 7) ^ (i >> 3);
  let b = i >> 3;
  let v = 0;
  for (let n = 0; n < 3; n++) {
    v = (v << 2) | ((a & 1) << 1) | (b & 1);
    a >>= 1;
    b >>= 1;
  }
  return v;
});

const light = (c: number) =>
  (((c >> 16) & 255) * 299 + ((c >> 8) & 255) * 587 + (c & 255) * 114) / 255_000;

/** six steps of each colour, 51 apart: 216 in all, what a browser of the time kept to */
const step = (v: number, dot: number) =>
  Math.min(5, Math.max(0, Math.trunc(v / 51 + dot + 0.5))) * 51;

function nearest(r: number, g: number, b: number) {
  let best = 0;
  let least = Infinity;
  for (const c of SCREEN) {
    const dr = (c >> 16) - r;
    const dg = ((c >> 8) & 255) - g;
    const db = (c & 255) - b;
    const far = dr * dr * 3 + dg * dg * 6 + db * db;
    if (far < least) {
      least = far;
      best = c;
    }
  }
  return best;
}

/** a dark cover would be one black square: its own darkest and lightest are the ends */
function spread(px: Uint32Array): [number, number] {
  if (!px.length) return [0, 1];
  const all = Float32Array.from(px, light).toSorted();
  const low = all[Math.trunc((all.length * 3) / 100)];
  const high = all[Math.min(all.length - 1, Math.trunc((all.length * 97) / 100))];
  return high - low < 0.08 ? [0, 1] : [low, high];
}

/** the nearest thing this screen could show, dotted so that far away it looks
 *  like more. ``px`` is changed in place */
export function paint(colours: Colours, px: Uint32Array, width: number) {
  if (colours === 'all') return;
  const [low, high] = colours === '2' ? spread(px) : [0, 1];
  for (let i = 0; i < px.length; i++) {
    // -0.5 to 0.5, another one for every dot of an 8 x 8 square
    const dot = (GRID[(((i / width) & 7) << 3) | ((i % width) & 7)] + 0.5) / 64 - 0.5;
    const c = px[i];
    const r = (c >> 16) & 255;
    const g = (c >> 8) & 255;
    const b = c & 255;
    if (colours === '2')
      px[i] = (light(c) - low) / (high - low) + dot * 0.95 >= 0.5 ? WHITE : BLACK;
    else if (colours === '16') {
      const by = Math.trunc(dot * 96);
      px[i] = nearest(r + by, g + by, b + by);
    } else px[i] = (step(r, dot) << 16) | (step(g, dot) << 8) | step(b, dot);
  }
}

/** two colours that move: the ends stay where they are, or a dark moment would flicker */
export function glass(px: Uint32Array, width: number, dark: number, lit: number) {
  for (let i = 0; i < px.length; i++) {
    const dot = (GRID[(((i / width) & 7) << 3) | ((i % width) & 7)] + 0.5) / 64;
    px[i] = light(px[i]) * 1.35 > dot * 0.9 + 0.05 ? lit : dark;
  }
}

/** ``c`` at ``k`` of its light, 1 is as it is */
export function dim(c: number, k: number) {
  const m = Math.min(256, Math.max(0, Math.trunc(k * 256)));
  return (
    (((((c >> 16) & 255) * m) >> 8) << 16) |
    (((((c >> 8) & 255) * m) >> 8) << 8) |
    (((c & 255) * m) >> 8)
  );
}

/** onto a canvas' own numbers, red first */
export function toImage(px: Uint32Array, out: Uint8ClampedArray) {
  for (let i = 0, o = 0; i < px.length; i++) {
    const c = px[i];
    out[o++] = c >> 16;
    out[o++] = (c >> 8) & 255;
    out[o++] = c & 255;
    out[o++] = 255;
  }
}

/** and back: a cover as the browser gives it */
export const fromImage = (data: Uint8ClampedArray) =>
  Uint32Array.from(
    { length: data.length >> 2 },
    (_, i) => (data[i * 4] << 16) | (data[i * 4 + 1] << 8) | data[i * 4 + 2],
  );
