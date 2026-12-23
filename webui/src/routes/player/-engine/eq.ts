/**
 * Wave 4: 10-band parametric EQ with per-device profiles (headphones / speakers /
 * car / studio), preamp clipping prevention, and bundled open AutoEQ headphone
 * presets. Applies live through Web Audio BiquadFilterNodes.
 */

import { useSyncExternalStore } from 'react';

import { outputInUse, subscribeOutput } from '@/platform/audio-output';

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

const clamp = (n: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, n));

function defaultProfile(): EqProfile {
  return {
    enabled: false,
    presetId: 'flat',
    preampDb: 0,
    autoPreamp: true,
    gains: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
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
  return {
    enabled: Boolean(raw.enabled),
    presetId: typeof raw.presetId === 'string' ? raw.presetId : 'custom',
    preampDb: clamp(Number(raw.preampDb) || 0, MIN_PREAMP_DB, MAX_PREAMP_DB),
    autoPreamp: raw.autoPreamp !== false,
    gains,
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

export function getEqState(): EqState {
  return (current ??= read());
}

export function getActiveEqProfile(st: EqState = getEqState()): EqProfile {
  return st.profiles[st.device];
}

export function subscribeEq(fn: () => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function useEqState(): EqState {
  return useSyncExternalStore(subscribeEq, getEqState, defaultState);
}

/**
 * Effective preamp gain in dB. When ``autoPreamp`` is enabled, caps preamp at
 * ``-max(0, ...gains)`` so boosting any frequency band never drives Web Audio
 * past 0 dBFS into digital clipping.
 */
export function effectivePreampDb(profile: EqProfile): number {
  if (!profile.enabled) return 0;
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

export function setEqAutoPreamp(autoPreamp: boolean) {
  const st = getEqState();
  const prof = st.profiles[st.device];
  save({ ...st, profiles: { ...st.profiles, [st.device]: { ...prof, autoPreamp } } });
}

export function setEqPreamp(preampDb: number) {
  const st = getEqState();
  const prof = st.profiles[st.device];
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
      },
    },
  });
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

// ── Web Audio BiquadFilterNode Chain ────────────────────────────────────────

export interface EqAudioChain {
  input: GainNode;
  output: BiquadFilterNode;
  filters: BiquadFilterNode[];
}

export function buildEqChain(ctx: AudioContext): EqAudioChain {
  const preamp = ctx.createGain();
  const filters: BiquadFilterNode[] = EQ_BANDS.map((freq, i) => {
    const f = ctx.createBiquadFilter();
    f.type = i === 0 ? 'lowshelf' : i === EQ_BANDS.length - 1 ? 'highshelf' : 'peaking';
    f.frequency.value = freq;
    if (f.type === 'peaking') f.Q.value = 1.4;
    f.gain.value = 0;
    return f;
  });

  let prev: AudioNode = preamp;
  for (const f of filters) {
    prev.connect(f);
    prev = f;
  }
  return { input: preamp, output: filters[filters.length - 1], filters };
}

export function applyEqToChain(
  chain: EqAudioChain,
  ctx: AudioContext,
  profile: EqProfile = getActiveEqProfile(),
  instant = false,
) {
  const now = ctx.currentTime;
  const ramp = 0.04;
  const preampLin = Math.pow(10, effectivePreampDb(profile) / 20);
  if (instant || ctx.state !== 'running') {
    chain.input.gain.setValueAtTime(preampLin, now);
  } else {
    chain.input.gain.setTargetAtTime(preampLin, now, ramp);
  }
  for (let i = 0; i < chain.filters.length; i++) {
    const g = profile.enabled ? (profile.gains[i] ?? 0) : 0;
    const param = chain.filters[i].gain;
    if (instant || ctx.state !== 'running') {
      param.setValueAtTime(g, now);
    } else {
      param.setTargetAtTime(g, now, ramp);
    }
  }
}

export function formatBandFreq(hz: number): string {
  return hz >= 1000 ? `${hz / 1000}k` : String(hz);
}
