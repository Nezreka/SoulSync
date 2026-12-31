/**
 * a parametric equalizer: bands with a kind, a frequency, a gain and a width
 * each, and the text files the headphone sites hand out for them (AutoEq,
 * PEQdB, squig.link, Equalizer APO, REW). no web audio in here, only numbers.
 */

export const EQ_KINDS = ['peak', 'lowshelf', 'highshelf', 'lowpass', 'highpass', 'notch'] as const;
export type EqKind = (typeof EQ_KINDS)[number];

export interface EqFilter {
  on: boolean;
  kind: EqKind;
  freq: number;
  gain: number;
  q: number;
}

export const MAX_FILTERS = 32;
export const FILTER_GAIN = 30;
export const PREAMP_MIN = -40;
export const PREAMP_MAX = 12;
/** the width of a shelf nobody gave one: the steepest without a bump */
export const SHELF_Q = Math.SQRT1_2;

const clamp = (n: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, n));
const round = (n: number, digits: number) => Number(n.toFixed(digits));

export const hasGain = (kind: EqKind) =>
  kind === 'peak' || kind === 'lowshelf' || kind === 'highshelf';

/** a band from anywhere (a file, storage, a typed number), within what can be played */
export function cleanFilter(raw: Partial<EqFilter> | null | undefined): EqFilter | null {
  const freq = Number(raw?.freq);
  if (!raw || !Number.isFinite(freq) || freq <= 0) return null;
  const kind = EQ_KINDS.find((k) => k === raw.kind) ?? 'peak';
  const q = Number(raw.q);
  return {
    on: raw.on !== false,
    kind,
    freq: round(clamp(freq, 10, 22000), 1),
    gain: hasGain(kind) ? round(clamp(Number(raw.gain) || 0, -FILTER_GAIN, FILTER_GAIN), 2) : 0,
    q: round(clamp(Number.isFinite(q) && q > 0 ? q : kind === 'peak' ? 1.41 : SHELF_Q, 0.1, 20), 3),
  };
}

export function cleanFilters(raw: unknown): EqFilter[] {
  if (!Array.isArray(raw)) return [];
  return raw
    .map((f) => cleanFilter(f as Partial<EqFilter>))
    .filter((f): f is EqFilter => f !== null)
    .slice(0, MAX_FILTERS);
}

// ── what a band does ────────────────────────────────────────────────────────

export interface Coefficients {
  b: [number, number, number];
  a: [number, number, number];
}

/** the audio eq cookbook's biquads (rbj), which every one of those files means */
export function coefficients(f: EqFilter, rate: number): Coefficients {
  const w = (2 * Math.PI * Math.min(f.freq, rate * 0.495)) / rate;
  const cos = Math.cos(w);
  const alpha = Math.sin(w) / (2 * f.q);
  const A = Math.pow(10, f.gain / 40);
  const s = 2 * Math.sqrt(A) * alpha;
  switch (f.kind) {
    case 'lowshelf':
      return {
        b: [
          A * (A + 1 - (A - 1) * cos + s),
          2 * A * (A - 1 - (A + 1) * cos),
          A * (A + 1 - (A - 1) * cos - s),
        ],
        a: [A + 1 + (A - 1) * cos + s, -2 * (A - 1 + (A + 1) * cos), A + 1 + (A - 1) * cos - s],
      };
    case 'highshelf':
      return {
        b: [
          A * (A + 1 + (A - 1) * cos + s),
          -2 * A * (A - 1 + (A + 1) * cos),
          A * (A + 1 + (A - 1) * cos - s),
        ],
        a: [A + 1 - (A - 1) * cos + s, 2 * (A - 1 - (A + 1) * cos), A + 1 - (A - 1) * cos - s],
      };
    case 'lowpass':
      return {
        b: [(1 - cos) / 2, 1 - cos, (1 - cos) / 2],
        a: [1 + alpha, -2 * cos, 1 - alpha],
      };
    case 'highpass':
      return {
        b: [(1 + cos) / 2, -(1 + cos), (1 + cos) / 2],
        a: [1 + alpha, -2 * cos, 1 - alpha],
      };
    case 'notch':
      return { b: [1, -2 * cos, 1], a: [1 + alpha, -2 * cos, 1 - alpha] };
    default:
      return {
        b: [1 + alpha * A, -2 * cos, 1 - alpha * A],
        a: [1 + alpha / A, -2 * cos, 1 - alpha / A],
      };
  }
}

const RATE = 48000;

/** how much louder (dB) the bands make a tone of ``hz``, all together */
export function responseDb(filters: readonly EqFilter[], hz: number, rate = RATE): number {
  const w = (2 * Math.PI * hz) / rate;
  const power = ([x, y, z]: [number, number, number]) => {
    const re = x + y * Math.cos(w) + z * Math.cos(2 * w);
    const im = y * Math.sin(w) + z * Math.sin(2 * w);
    return re * re + im * im;
  };
  let db = 0;
  for (const f of filters) {
    if (!f.on) continue;
    const { b, a } = coefficients(f, rate);
    db += 10 * Math.log10(Math.max(1e-12, power(b)) / Math.max(1e-12, power(a)));
  }
  return db;
}

/** ``count`` tones from 20 Hz to 20 kHz, as far apart as they sound */
export function tones(count: number): number[] {
  return Array.from({ length: count }, (_, i) => 20 * Math.pow(1000, i / (count - 1)));
}

const PEAK_TONES = tones(240);

/**
 * the most any tone is turned up: what the preamp has to give back. a narrow
 * band can sit between two of the tones, so its own is asked for too
 */
export function peakDb(filters: readonly EqFilter[]): number {
  let most = 0;
  const own = filters.filter((f) => f.on).map((f) => clamp(f.freq, 20, 20000));
  for (const hz of [...PEAK_TONES, ...own]) most = Math.max(most, responseDb(filters, hz));
  return most;
}

// ── the files ───────────────────────────────────────────────────────────────

export interface PeqFile {
  preampDb: number;
  filters: EqFilter[];
  /** lines that asked for something this can't play */
  skipped: number;
}

const KIND_OF: Record<string, EqKind> = {
  PK: 'peak',
  PEQ: 'peak',
  MODAL: 'peak',
  LS: 'lowshelf',
  LSC: 'lowshelf',
  LSQ: 'lowshelf',
  LSF: 'lowshelf',
  HS: 'highshelf',
  HSC: 'highshelf',
  HSQ: 'highshelf',
  HSF: 'highshelf',
  LP: 'lowpass',
  LPQ: 'lowpass',
  HP: 'highpass',
  HPQ: 'highpass',
  NO: 'notch',
  NOTCH: 'notch',
};

/** "1,5" is one and a half, "1,000 Hz" is a thousand */
function number(text: string | undefined, thousands = false): number {
  if (!text) return NaN;
  const t = thousands && /^\d{1,3}(,\d{3})+(\.\d+)?$/.test(text) ? text.replace(/,/g, '') : text;
  return Number(t.replace(',', '.'));
}

/** a width in octaves as the Q the bands are kept in */
const qOfOctaves = (bw: number) => Math.sqrt(Math.pow(2, bw)) / (Math.pow(2, bw) - 1);

/** how steep a shelf is (1: 12 dB an octave) as a Q */
function qOfSlope(slope: number, gain: number) {
  const A = Math.pow(10, gain / 40);
  return 1 / Math.sqrt(Math.max(0.01, (A + 1 / A) * (1 / slope - 1) + 2));
}

function parseLine(line: string): EqFilter | 'skip' | null {
  const m = /^filter\s*\d*\s*:?\s*(on|off)\s+([a-z]+)\b(.*)$/i.exec(line);
  if (!m) return null;
  const type = m[2].toUpperCase();
  if (type === 'NONE') return null; // REW lists its empty slots
  const kind: EqKind | undefined = KIND_OF[type];
  const rest = m[3];
  const fc = /\bfc\s+([\d.,]+)\s*(k?)/i.exec(rest);
  if (!kind || !fc) return 'skip';
  const gain = /\bgain\s+([-+\u2212]?[\d.,]+)/i.exec(rest);
  const q = /\bq\s+([\d.,]+)/i.exec(rest);
  const bw = /\bbw\s+(?:oct\s+)?([\d.,]+)/i.exec(rest);
  const db = number(gain?.[1].replace('\u2212', '-')) || 0;
  let freq = number(fc[1], true) * (fc[2] ? 1000 : 1);
  let width = q ? number(q[1]) : bw ? qOfOctaves(number(bw[1])) : undefined;
  // "LSC 10.8 dB Fc ...": a slope instead of a width
  const steep = /^\s*([\d.,]+)\s*db\b/i.exec(rest);
  if (steep && kind.endsWith('shelf')) {
    const slope = clamp(number(steep[1]) / 12, 0.05, 1);
    width = qOfSlope(slope, db);
    // "LS 6dB" says where the shelf begins, the others where its middle is
    const half = Math.pow(2, Math.abs(db) / (24 * slope));
    if (type === 'LS') freq *= half;
    if (type === 'HS') freq /= half;
  }
  return cleanFilter({ on: m[1].toLowerCase() === 'on', kind, freq, gain: db, q: width }) ?? 'skip';
}

/** a curve of many points ("GraphicEQ: 20 -6.5; 21 -6.4; ...") as ten bands */
function fromPoints(line: string): PeqFile | null {
  const points = line
    .replace(/^graphiceq\s*:/i, '')
    .split(';')
    .map((p) => p.trim().split(/\s+/).map(Number))
    .filter((p) => p.length === 2 && p.every(Number.isFinite) && p[0] > 0)
    .sort((x, y) => x[0] - y[0]);
  if (points.length < 2) return null;
  const at = (hz: number) => {
    const next = points.findIndex((p) => p[0] >= hz);
    if (next <= 0) return points[next < 0 ? points.length - 1 : 0][1];
    const [x0, y0] = points[next - 1];
    const [x1, y1] = points[next];
    return y0 + ((y1 - y0) * Math.log(hz / x0)) / Math.log(x1 / x0);
  };
  const centres = Array.from({ length: 10 }, (_, i) => 31.25 * Math.pow(2, i));
  const wanted = centres.map(at);
  const base = Math.max(...wanted);
  const want = wanted.map((v) => v - base);
  // neighbours reach into each other: turn each down by what the rest already does
  const filters = centres.map(
    (freq, i) => cleanFilter({ on: true, kind: 'peak', freq, gain: want[i], q: 1.41 })!,
  );
  for (let turn = 0; turn < 12; turn++) {
    const off = centres.map((hz, i) => want[i] - responseDb(filters, hz));
    filters.forEach((f, i) => (f.gain = round(clamp(f.gain + off[i] * 0.6, -24, 24), 2)));
  }
  return { preampDb: round(clamp(base, PREAMP_MIN, PREAMP_MAX), 2), filters, skipped: 0 };
}

/** what a headphone site's text file says, null when it isn't one */
export function parsePeq(text: string): PeqFile | null {
  const lines = text
    .replace(/^\ufeff/, '')
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter((l) => l && !l.startsWith('#'));
  const points = lines.find((l) => /^graphiceq\s*:/i.test(l));
  if (points) return fromPoints(points);
  const out: PeqFile = { preampDb: 0, filters: [], skipped: 0 };
  for (const line of lines) {
    const pre = /^preamp\s*:?\s*([-+\u2212]?[\d.,]+)/i.exec(line);
    if (pre) {
      out.preampDb += number(pre[1].replace('\u2212', '-')) || 0;
      continue;
    }
    const band = parseLine(line);
    if (band === 'skip') out.skipped++;
    else if (band && out.filters.length < MAX_FILTERS) out.filters.push(band);
    else if (band) out.skipped++;
  }
  if (!out.filters.length) return null;
  out.preampDb = round(clamp(out.preampDb, PREAMP_MIN, PREAMP_MAX), 2);
  return out;
}

const CODE_OF: Record<EqKind, string> = {
  peak: 'PK',
  lowshelf: 'LSC',
  highshelf: 'HSC',
  lowpass: 'LPQ',
  highpass: 'HPQ',
  notch: 'NO',
};

/** the same file the other way, for another player */
export function peqText(preampDb: number, filters: readonly EqFilter[]): string {
  const bands = filters.map((f, i) => {
    const gain = hasGain(f.kind) ? ` Gain ${f.gain.toFixed(2)} dB` : '';
    return `Filter ${i + 1}: ${f.on ? 'ON' : 'OFF'} ${CODE_OF[f.kind]} Fc ${f.freq} Hz${gain} Q ${f.q.toFixed(3)}`;
  });
  return [`Preamp: ${preampDb.toFixed(1)} dB`, ...bands, ''].join('\n');
}
