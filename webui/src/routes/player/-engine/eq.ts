/**
 * the equalizer of both web players, /player and the dock: ten sliders or a
 * curve of one's own (./peq.ts), per device (headphones, speakers, car,
 * studio), with a preamp that gives back what the bands add. it's heard live,
 * through web audio.
 */

import { useSyncExternalStore } from 'react';

import { outputInUse, subscribeOutput } from '@/platform/audio-output';

import {
  anyEffect,
  buildEffects,
  cleanEffects,
  type EffectRack,
  type Effects,
  NO_EFFECTS,
} from './effects';
import {
  cleanCurve,
  deleteCurve,
  type EqCurve,
  keepCurve,
  loadCurves,
  newCurveId,
} from './eq-curves';
import {
  cleanFilters,
  coefficients,
  type EqFilter,
  type EqKind,
  peakDb,
  PREAMP_MAX,
  PREAMP_MIN,
  responseDb,
  SHELF_Q,
} from './peq';

export const EQ_BANDS = [32, 64, 125, 250, 500, 1000, 2000, 4000, 8000, 16000] as const;
export type EqBandFreq = (typeof EQ_BANDS)[number];

export type EqDeviceId = 'headphones' | 'speakers' | 'car' | 'studio';

export const EQ_DEVICES: readonly { id: EqDeviceId; label: string }[] = [
  { id: 'headphones', label: 'Headphones' },
  { id: 'speakers', label: 'Speakers' },
  { id: 'car', label: 'Car' },
  { id: 'studio', label: 'Studio' },
] as const;

export interface EqPreset {
  id: string;
  label: string;
  group: 'General' | 'AutoEQ Headphones';
  preampDb: number;
  gains: readonly [number, number, number, number, number, number, number, number, number, number];
}

/** Built-in curves + bundled free AutoEQ headphone targets (Harman over-ear / in-ear). */
export const EQ_PRESETS: readonly EqPreset[] = [
  {
    id: 'flat',
    label: 'Flat',
    group: 'General',
    preampDb: 0,
    gains: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
  },
  {
    id: 'bass',
    label: 'Bass Boost',
    group: 'General',
    preampDb: -4.5,
    gains: [4.5, 4, 3, 1.5, 0, 0, 0, 0.5, 1, 1],
  },
  {
    id: 'vocal',
    label: 'Vocal Clarity',
    group: 'General',
    preampDb: -3,
    gains: [-2, -1, 0, 1, 2.5, 3, 2.5, 1, 0, -0.5],
  },
  {
    id: 'warm',
    label: 'Warm',
    group: 'General',
    preampDb: -2.5,
    gains: [2.5, 2, 1.5, 1, 0.5, 0, -1, -1.5, -2, -2],
  },
  {
    id: 'acoustic',
    label: 'Acoustic',
    group: 'General',
    preampDb: -2.5,
    gains: [1, 1.5, 1, 0, 1, 1.5, 2.5, 2, 1.5, 1],
  },
  {
    id: 'electronic',
    label: 'Electronic',
    group: 'General',
    preampDb: -4,
    gains: [4, 3.5, 1.5, 0, -1, 0.5, 1.5, 2.5, 3.5, 3],
  },
  {
    id: 'late_night',
    label: 'Late Night',
    group: 'General',
    preampDb: -2,
    gains: [-3, -1.5, 0.5, 1.5, 2, 2, 1.5, 0, -1.5, -2.5],
  },
  {
    id: 'treble',
    label: 'Treble Boost',
    group: 'General',
    preampDb: -5,
    gains: [-1, 0, 0, 0, 0, 1, 2, 3, 4, 5],
  },
  {
    id: 'dance',
    label: 'Dance',
    group: 'General',
    preampDb: -5,
    gains: [5, 4, 3, 1, 0, -1, 1, 2, 3, 4],
  },
  {
    id: 'rock',
    label: 'Rock',
    group: 'General',
    preampDb: -4,
    gains: [4, 3, 2, 1, 0, 0, 1, 2, 3, 4],
  },
  {
    id: 'jazz',
    label: 'Jazz',
    group: 'General',
    preampDb: -3,
    gains: [3, 2, 1, 0, 0, 0, 1, 2, 3, 2],
  },
  {
    id: 'classical',
    label: 'Classical',
    group: 'General',
    preampDb: -3,
    gains: [3, 2, 1, 0, 0, 0, -1, 1, 2, 3],
  },
  {
    id: 'podcast',
    label: 'Podcast',
    group: 'General',
    preampDb: -3,
    gains: [-3, -2, -1, 0, 2, 3, 3, 2, 0, -2],
  },
  // Open-data AutoEQ headphone compensation targets (10-band graphic approximation)
  {
    id: 'autoeq_airpods_pro_2',
    label: 'AirPods Pro 2',
    group: 'AutoEQ Headphones',
    preampDb: -2.5,
    gains: [-1.2, -0.8, -0.4, 0.2, 0.6, 0.4, 1.6, 2.2, -1.4, 0.8],
  },
  {
    id: 'autoeq_sony_xm5',
    label: 'Sony WH-1000XM5',
    group: 'AutoEQ Headphones',
    preampDb: -4.2,
    gains: [-4.5, -4.2, -2.8, -1.2, 0.8, 1.4, 2.6, 3.8, 1.2, 2.4],
  },
  {
    id: 'autoeq_hd650',
    label: 'Sennheiser HD 650',
    group: 'AutoEQ Headphones',
    preampDb: -4.8,
    gains: [4.8, 2.6, -1.4, -1.6, 0.2, 0.4, -0.8, 1.4, 1.8, 2.2],
  },
  {
    id: 'autoeq_m50x',
    label: 'Audio-Technica ATH-M50x',
    group: 'AutoEQ Headphones',
    preampDb: -3.2,
    gains: [1.5, -1.8, -2.2, 0.6, 1.4, 0.8, -0.6, 2.8, -1.8, 1.2],
  },
  {
    id: 'autoeq_qc45',
    label: 'Bose QuietComfort 45',
    group: 'AutoEQ Headphones',
    preampDb: -3.4,
    gains: [-1.5, -0.6, -1.2, 0.4, 1.2, 0.8, 1.8, -2.2, -2.8, 1.6],
  },
  {
    id: 'autoeq_dt770',
    label: 'Beyerdynamic DT 770 Pro',
    group: 'AutoEQ Headphones',
    preampDb: -4.0,
    gains: [2.4, 0.8, -1.6, 2.6, 1.4, -0.4, 1.8, -2.4, -4.2, 1.2],
  },
] as const;

export interface EqProfile {
  enabled: boolean;
  presetId: string;
  preampDb: number;
  autoPreamp: boolean;
  gains: number[]; // length 10, clamped to [-12, +12]
  /** a curve instead of the ten sliders: its own copy, so it plays whatever
   *  the list on the server says */
  curve?: EqCurve | null;
  /** the dials beside it. they work with the bands off too */
  effects: Effects;
}

export interface EqState {
  device: EqDeviceId;
  profiles: Record<EqDeviceId, EqProfile>;
  /** the profile each output was last heard with, by its id ('' the default) */
  outputs: Record<string, EqDeviceId>;
}

const STORAGE_KEY = 'ss-player:eq_v1';
const MIN_GAIN_DB = -12;
const MAX_GAIN_DB = 12;
const MIN_PREAMP_DB = -12;
const MAX_PREAMP_DB = 6;

const CURVE = 'curve:';
export const curvePresetId = (id: string) => CURVE + id;

const clamp = (n: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, n));

function defaultProfile(): EqProfile {
  return {
    enabled: false,
    presetId: 'flat',
    preampDb: 0,
    autoPreamp: true,
    gains: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
    effects: NO_EFFECTS,
  };
}

function defaultState(): EqState {
  return {
    device: 'headphones',
    profiles: {
      headphones: defaultProfile(),
      speakers: defaultProfile(),
      car: defaultProfile(),
      studio: defaultProfile(),
    },
    outputs: {},
  };
}

function sanitizeProfile(raw: Partial<EqProfile> | undefined): EqProfile {
  const base = defaultProfile();
  if (!raw) return base;
  const gains =
    Array.isArray(raw.gains) && raw.gains.length === EQ_BANDS.length
      ? raw.gains.map((g) => clamp(Number(g) || 0, MIN_GAIN_DB, MAX_GAIN_DB))
      : base.gains;
  const curve = String(raw.presetId).startsWith(CURVE) ? cleanCurve(raw.curve) : null;
  let presetId = typeof raw.presetId === 'string' ? raw.presetId : 'custom';
  if (presetId.startsWith(CURVE)) presetId = curve ? curvePresetId(curve.id) : 'custom';
  return {
    curve,
    enabled: Boolean(raw.enabled),
    presetId,
    preampDb: clamp(Number(raw.preampDb) || 0, MIN_PREAMP_DB, MAX_PREAMP_DB),
    autoPreamp: raw.autoPreamp !== false,
    gains,
    effects: cleanEffects(raw.effects),
  };
}

let current: EqState | null = null;
const listeners = new Set<() => void>();

function read(): EqState {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return defaultState();
    const parsed = JSON.parse(raw) as Partial<EqState>;
    const dev: EqDeviceId =
      parsed.device && parsed.device in defaultState().profiles ? parsed.device : 'headphones';
    return {
      device: dev,
      profiles: {
        headphones: sanitizeProfile(parsed.profiles?.headphones),
        speakers: sanitizeProfile(parsed.profiles?.speakers),
        car: sanitizeProfile(parsed.profiles?.car),
        studio: sanitizeProfile(parsed.profiles?.studio),
      },
      outputs: Object.fromEntries(
        Object.entries(parsed.outputs ?? {}).filter(([, d]) => EQ_DEVICES.some((x) => x.id === d)),
      ),
    };
  } catch {
    return defaultState();
  }
}

function save(next: EqState) {
  current = next;
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
  } catch {
    /* private mode */
  }
  for (const fn of listeners) fn();
}

// the dock and /player can be open in two tabs: one equalizer for both
if (typeof window !== 'undefined')
  window.addEventListener('storage', (e) => {
    if (e.key !== STORAGE_KEY) return;
    current = null;
    for (const fn of listeners) fn();
  });

export function getEqState(): EqState {
  return (current ??= read());
}

export function getActiveEqProfile(st: EqState = getEqState()): EqProfile {
  return st.profiles[st.device];
}

/** is there anything of it to hear? */
export const eqHeard = (profile: EqProfile = getActiveEqProfile()): boolean =>
  profile.enabled || anyEffect(profile.effects);

export function subscribeEq(fn: () => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function useEqState(): EqState {
  return useSyncExternalStore(subscribeEq, getEqState, defaultState);
}

const peaks = new WeakMap<readonly EqFilter[], number>();
function peakOf(filters: readonly EqFilter[]): number {
  let peak = peaks.get(filters);
  if (peak === undefined) peaks.set(filters, (peak = peakDb(filters)));
  return peak;
}

/**
 * the preamp that's heard, in dB. with ``autoPreamp`` it goes at least as far
 * down as the bands go up, so the loudest song can't clip.
 */
export function effectivePreampDb(profile: EqProfile): number {
  if (!profile.enabled) return 0;
  if (profile.curve) {
    const { preampDb, filters } = profile.curve;
    const most = profile.autoPreamp ? Math.min(preampDb, -peakOf(filters)) : preampDb;
    return Math.round(most * 10) / 10 || 0;
  }
  const maxBoost = Math.max(0, ...profile.gains);
  const manual = clamp(profile.preampDb, MIN_PREAMP_DB, MAX_PREAMP_DB);
  if (profile.autoPreamp && maxBoost > 0) {
    return Math.round(Math.min(manual, -maxBoost) * 10) / 10;
  }
  return Math.round(manual * 10) / 10;
}

export function setEqDevice(device: EqDeviceId) {
  const st = getEqState();
  save({ ...st, device });
}

// other speakers or headphones: the profile they were last heard with. ones
// that are new keep the one that's on
let output = outputInUse();
subscribeOutput(() => {
  const now = outputInUse();
  if (now === output) return;
  const st = getEqState();
  const outputs = { ...st.outputs, [output]: st.device };
  output = now;
  save({ ...st, outputs, device: outputs[now] ?? st.device });
});

export function setEqEnabled(enabled: boolean) {
  const st = getEqState();
  const prof = st.profiles[st.device];
  save({ ...st, profiles: { ...st.profiles, [st.device]: { ...prof, enabled } } });
}

/** turn a dial of the effects, or a few at once */
export function setEffects(change: Partial<Effects>) {
  const st = getEqState();
  const prof = st.profiles[st.device];
  const effects = cleanEffects({ ...prof.effects, ...change });
  save({ ...st, profiles: { ...st.profiles, [st.device]: { ...prof, effects } } });
}

export function setEqAutoPreamp(autoPreamp: boolean) {
  const st = getEqState();
  const prof = st.profiles[st.device];
  save({ ...st, profiles: { ...st.profiles, [st.device]: { ...prof, autoPreamp } } });
}

export function setEqPreamp(preampDb: number) {
  const st = getEqState();
  const prof = st.profiles[st.device];
  if (prof.curve) {
    editCurve({ preampDb: clamp(preampDb, PREAMP_MIN, PREAMP_MAX) });
    return;
  }
  save({
    ...st,
    profiles: {
      ...st.profiles,
      [st.device]: { ...prof, preampDb: clamp(preampDb, MIN_PREAMP_DB, MAX_PREAMP_DB) },
    },
  });
}

export function setEqBand(index: number, gainDb: number) {
  if (index < 0 || index >= EQ_BANDS.length) return;
  const st = getEqState();
  const prof = st.profiles[st.device];
  const gains = [...prof.gains];
  gains[index] = Math.round(clamp(gainDb, MIN_GAIN_DB, MAX_GAIN_DB) * 10) / 10;
  save({
    ...st,
    profiles: {
      ...st.profiles,
      [st.device]: { ...prof, enabled: true, presetId: 'custom', gains },
    },
  });
}

/** where the ten sliders stand: for a curve, what it does at each of them */
export function slidersOf(profile: EqProfile = getActiveEqProfile()): number[] {
  const { curve } = profile;
  if (!curve) return profile.gains;
  const filters = curve.filters.filter((f) => f.on);
  return EQ_BANDS.map((hz) => {
    const db = clamp(responseDb(filters, hz), MIN_GAIN_DB, MAX_GAIN_DB);
    return Math.round(db * 2) / 2 || 0;
  });
}

/** one of the ten, whatever is on: a curve's shape goes on as ten sliders */
export function slideEqBand(index: number, gainDb: number) {
  const st = getEqState();
  const prof = st.profiles[st.device];
  if (prof.curve) {
    const gains = slidersOf(prof);
    save({
      ...st,
      profiles: { ...st.profiles, [st.device]: { ...prof, curve: null, preampDb: 0, gains } },
    });
  }
  setEqBand(index, gainDb);
}

export function applyEqPreset(presetId: string) {
  const preset = EQ_PRESETS.find((p) => p.id === presetId);
  if (!preset) return;
  const st = getEqState();
  const prof = st.profiles[st.device];
  save({
    ...st,
    profiles: {
      ...st.profiles,
      [st.device]: {
        ...prof,
        enabled: presetId !== 'flat' ? true : prof.enabled,
        presetId: preset.id,
        preampDb: preset.preampDb,
        gains: [...preset.gains],
        curve: null,
      },
    },
  });
}

/** the ten sliders as bands: what they do now, to go on from */
export function bandsOfGains(gains: readonly number[]): EqFilter[] {
  return EQ_BANDS.map((freq, i) => {
    const kind: EqKind = i === 0 ? 'lowshelf' : i === EQ_BANDS.length - 1 ? 'highshelf' : 'peak';
    return { on: true, kind, freq, gain: gains[i] ?? 0, q: kind === 'peak' ? 1.4 : SHELF_Q };
  });
}

/** play this curve on the device that's on */
export function playCurve(curve: EqCurve) {
  const st = getEqState();
  save({
    ...st,
    profiles: {
      ...st.profiles,
      [st.device]: {
        ...st.profiles[st.device],
        enabled: true,
        presetId: curvePresetId(curve.id),
        curve,
      },
    },
  });
}

/** a new curve in the list, and on: from a file, or from what plays now */
export function addCurve(name: string, preampDb: number, filters: EqFilter[]): EqCurve {
  const curve: EqCurve = {
    id: newCurveId(),
    name: name.trim().replace(/\s+/g, ' ').slice(0, 80) || 'My curve',
    preampDb: clamp(preampDb, PREAMP_MIN, PREAMP_MAX),
    filters: cleanFilters(filters),
  };
  keepCurve(curve);
  playCurve(curve);
  return curve;
}

/** every device that plays this curve hears the change */
function spread(curve: EqCurve) {
  const st = getEqState();
  const profiles = { ...st.profiles };
  for (const d of EQ_DEVICES)
    if (profiles[d.id].curve?.id === curve.id) profiles[d.id] = { ...profiles[d.id], curve };
  save({ ...st, profiles });
}

/** a change to the curve that's on */
export function editCurve(change: Partial<Omit<EqCurve, 'id'>>) {
  const have = getActiveEqProfile().curve;
  if (!have) return;
  const curve = { ...have, ...change };
  if (change.filters) curve.filters = cleanFilters(change.filters);
  keepCurve(curve);
  spread(curve);
}

/** the curve that's on, out of the list for good */
export function dropCurve() {
  const st = getEqState();
  const id = st.profiles[st.device].curve?.id;
  if (!id) return;
  const profiles = { ...st.profiles };
  for (const d of EQ_DEVICES)
    if (profiles[d.id].curve?.id === id)
      profiles[d.id] = { ...defaultProfile(), autoPreamp: profiles[d.id].autoPreamp };
  save({ ...st, profiles });
  void deleteCurve(id);
}

/** the list from the server. a curve changed on another device is that one now */
export async function refreshCurves() {
  const list = await loadCurves();
  const st = getEqState();
  for (const d of EQ_DEVICES) {
    const mine = st.profiles[d.id].curve;
    const theirs = mine && list.find((c) => c.id === mine.id);
    if (theirs && JSON.stringify(theirs) !== JSON.stringify(mine)) spread(theirs);
  }
}

/**
 * the dock had an equalizer of its own: its sliders, once, unless this one
 * was already used here
 */
export function adoptEqualizer(old: { on: boolean; gains: number[] }) {
  try {
    if (localStorage.getItem(STORAGE_KEY)) return;
  } catch {
    return;
  }
  if (old.gains.length !== EQ_BANDS.length || !old.gains.some(Boolean)) return;
  const st = getEqState();
  const gains = old.gains.map((g) => clamp(Number(g) || 0, MIN_GAIN_DB, MAX_GAIN_DB));
  const same = EQ_PRESETS.find((p) => p.gains.every((g, i) => g === gains[i]));
  const profile = {
    ...st.profiles[st.device],
    enabled: old.on,
    presetId: same?.id ?? 'custom',
    preampDb: same?.preampDb ?? 0,
    gains,
  };
  save({ ...st, profiles: { ...st.profiles, [st.device]: profile } });
}

/** what the profile is set to, in a word or two */
export function eqName(profile: EqProfile = getActiveEqProfile()): string {
  if (profile.curve) return profile.curve.name;
  return EQ_PRESETS.find((p) => p.id === profile.presetId)?.label ?? 'Custom';
}

export function resetEqForTests(clearStorage = true) {
  current = null;
  if (clearStorage) {
    try {
      localStorage.removeItem(STORAGE_KEY);
    } catch {
      /* ignore */
    }
  }
}

// ── what's heard ────────────────────────────────────────────────────────────

/** a preamp and its bands in a row. ``end`` fades it in and out */
interface Strip {
  /** what it's made of: another shape needs another strip */
  shape: string;
  preamp: GainNode;
  bands: AudioNode[];
  end: GainNode;
}

export interface EqAudioChain {
  input: GainNode;
  output: GainNode;
  /** the bands that play now */
  filters: AudioNode[];
  strip: Strip;
  /** the song as the bands leave it */
  bands: GainNode;
  /** past the effects. it's how the song goes while every dial is at zero */
  past: GainNode;
  effects: { rack: EffectRack; heard: GainNode; off?: ReturnType<typeof setTimeout> } | null;
}

const SLIDERS = 'sliders';
const BIQUAD: Record<EqKind, BiquadFilterType> = {
  peak: 'peaking',
  lowshelf: 'lowshelf',
  highshelf: 'highshelf',
  lowpass: 'lowpass',
  highpass: 'highpass',
  notch: 'notch',
};

/** the browser's own shelves have one width only. any other is given as the
 *  numbers it's calculated with, which can't be changed once it plays */
const ownShelf = (f: EqFilter) => f.kind.endsWith('shelf') && Math.abs(f.q - SHELF_Q) > 0.01;

const shapeOf = (filters: readonly EqFilter[]) =>
  filters.map((f) => (ownShelf(f) ? `${f.kind} ${f.freq} ${f.gain} ${f.q}` : f.kind)).join('|');

/** a low or high pass takes its width in dB */
const widthOf = (f: EqFilter) => (f.kind.endsWith('pass') ? 20 * Math.log10(f.q) : f.q);

function bandNode(ctx: AudioContext, f: EqFilter): AudioNode {
  if (ownShelf(f)) {
    const { b, a } = coefficients(f, ctx.sampleRate);
    return ctx.createIIRFilter(b, a);
  }
  const node = ctx.createBiquadFilter();
  node.type = BIQUAD[f.kind];
  node.frequency.value = f.freq;
  node.Q.value = widthOf(f);
  node.gain.value = f.gain;
  return node;
}

function makeStrip(ctx: AudioContext, shape: string, bands: AudioNode[]): Strip {
  const preamp = ctx.createGain();
  const end = ctx.createGain();
  let prev: AudioNode = preamp;
  for (const b of bands) {
    prev.connect(b);
    prev = b;
  }
  prev.connect(end);
  return { shape, preamp, bands, end };
}

function sliders(ctx: AudioContext): Strip {
  const bands = EQ_BANDS.map((freq, i) => {
    const f = ctx.createBiquadFilter();
    f.type = i === 0 ? 'lowshelf' : i === EQ_BANDS.length - 1 ? 'highshelf' : 'peaking';
    f.frequency.value = freq;
    if (f.type === 'peaking') f.Q.value = 1.4;
    f.gain.value = 0;
    return f;
  });
  return makeStrip(ctx, SLIDERS, bands);
}

export function buildEqChain(ctx: AudioContext): EqAudioChain {
  const input = ctx.createGain();
  const output = ctx.createGain();
  const strip = sliders(ctx);
  const bands = ctx.createGain();
  const past = ctx.createGain();
  input.connect(strip.preamp);
  strip.end.connect(bands);
  bands.connect(past);
  past.connect(output);
  return { input, output, filters: strip.bands, strip, bands, past, effects: null };
}

const RAMP = 0.04;
const SWAP = 0.012;

function to(param: AudioParam, value: number, ctx: AudioContext, instant: boolean) {
  if (instant || ctx.state !== 'running') param.setValueAtTime(value, ctx.currentTime);
  else param.setTargetAtTime(value, ctx.currentTime, RAMP);
}

/** the new strip in and the old one out, over each other: no click */
function swap(chain: EqAudioChain, ctx: AudioContext, next: Strip, instant: boolean) {
  const old = chain.strip;
  const now = ctx.currentTime;
  chain.strip = next;
  chain.filters = next.bands;
  chain.input.connect(next.preamp);
  next.end.connect(chain.bands);
  const gone = () => {
    chain.input.disconnect(old.preamp);
    old.end.disconnect();
  };
  if (instant || ctx.state !== 'running') {
    gone();
    return;
  }
  next.end.gain.setValueAtTime(0, now);
  next.end.gain.setTargetAtTime(1, now, SWAP);
  old.end.gain.setTargetAtTime(0, now, SWAP);
  setTimeout(gone, SWAP * 16 * 1000);
}

/** the effects come in and go out over the plain song. they're not there at
 *  all while every dial is at zero */
function applyEffects(chain: EqAudioChain, ctx: AudioContext, set: Effects, instant: boolean) {
  const any = anyEffect(set);
  if (!any && !chain.effects) return;
  const now = ctx.currentTime;
  const quick = instant || ctx.state !== 'running';
  const fade = (node: GainNode, value: number) =>
    quick ? node.gain.setValueAtTime(value, now) : node.gain.setTargetAtTime(value, now, SWAP);
  if (!chain.effects) {
    const heard = ctx.createGain();
    heard.gain.setValueAtTime(0, now);
    const rack = buildEffects(ctx);
    rack.turn(set, true);
    chain.bands.connect(rack.input);
    rack.output.connect(heard).connect(chain.output);
    chain.effects = { rack, heard };
  } else chain.effects.rack.turn(set, quick);
  const { effects } = chain;
  clearTimeout(effects.off);
  effects.off = undefined;
  fade(chain.past, any ? 0 : 1);
  fade(effects.heard, any ? 1 : 0);
  if (any) return;
  const gone = () => {
    chain.bands.disconnect(effects.rack.input);
    effects.heard.disconnect();
    chain.effects = null;
  };
  if (quick) gone();
  else effects.off = setTimeout(gone, SWAP * 16 * 1000);
}

export function applyEqToChain(
  chain: EqAudioChain,
  ctx: AudioContext,
  profile: EqProfile = getActiveEqProfile(),
  instant = false,
) {
  applyEffects(chain, ctx, profile.effects, instant);
  const preamp = Math.pow(10, effectivePreampDb(profile) / 20);
  const bands = profile.enabled && profile.curve ? profile.curve.filters.filter((f) => f.on) : null;
  const shape = bands ? shapeOf(bands) : SLIDERS;
  if (shape !== chain.strip.shape) {
    const next = bands
      ? makeStrip(
          ctx,
          shape,
          bands.map((f) => bandNode(ctx, f)),
        )
      : sliders(ctx);
    // it starts as it should be, and is faded in
    next.preamp.gain.setValueAtTime(preamp, ctx.currentTime);
    if (!bands)
      next.bands.forEach((n, i) => {
        (n as BiquadFilterNode).gain.value = profile.enabled ? (profile.gains[i] ?? 0) : 0;
      });
    swap(chain, ctx, next, instant);
    return;
  }
  to(chain.strip.preamp.gain, preamp, ctx, instant);
  chain.strip.bands.forEach((n, i) => {
    const node = n as BiquadFilterNode;
    if (!bands) {
      to(node.gain, profile.enabled ? (profile.gains[i] ?? 0) : 0, ctx, instant);
      return;
    }
    const f = bands[i];
    if (ownShelf(f)) return; // the same numbers, or it would be another shape
    to(node.frequency, f.freq, ctx, instant);
    to(node.Q, widthOf(f), ctx, instant);
    to(node.gain, f.gain, ctx, instant);
  });
}

export function formatBandFreq(hz: number): string {
  return hz >= 1000 ? `${hz / 1000}k` : String(hz);
}
