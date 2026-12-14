/**
 * the saver's weather: the server already knows the sky (the sidebar
 * weather setup — api/sidebar_weather.py), and GET /api/weather hands
 * back a ready-made scene name computed by the server's own scene_for,
 * so the saver consumes that field instead of re-deriving it from WMO
 * codes here. the gate mirrors the shell's shouldRenderWeather: the
 * weather only exists for the saver when the feature is enabled, a
 * location is set, and a snapshot exists. anything else — disabled,
 * unconfigured, a failed fetch — and the saver behaves exactly as it
 * always has.
 */

import { appURL } from '@/platform/url-base';

export type SaverWeather = 'rain' | 'snow' | 'wind' | 'clear';
export interface LocalWeather {
  mode: SaverWeather;
  temperature: string;
  condition: string;
  offset?: number;
  clouds?: number;
  wind?: number;
  days: { date: string; rise: number; set: number }[];
}

export function localWeather(data: unknown): LocalWeather | null {
  const mode = weatherSceneFrom(data);
  if (!mode) return null;
  const { snapshot, units } = data as {
    units?: string;
    snapshot: {
      utc_offset_seconds?: number;
      current?: {
        temp?: number;
        condition?: string;
        cloud_cover?: number;
        wind_direction?: number;
      };
      daily?: { date?: string; sunrise?: string; sunset?: string }[];
    };
  };
  const current = snapshot.current;
  const hour = (s?: string) => {
    const m = typeof s === 'string' && /T([01]\d|2[0-3]):([0-5]\d)/.exec(s);
    return m ? Number(m[1]) + Number(m[2]) / 60 : NaN;
  };
  const days: LocalWeather['days'] = [];
  if (Array.isArray(snapshot.daily))
    for (const d of snapshot.daily) {
      const rise = hour(d?.sunrise),
        set = hour(d?.sunset);
      if (typeof d?.date === 'string' && rise < set) days.push({ date: d.date, rise, set });
    }
  const offset = snapshot.utc_offset_seconds;
  return {
    mode,
    days,
    offset: typeof offset === 'number' && Math.abs(offset) <= 50400 ? offset : undefined,
    temperature:
      typeof current?.temp === 'number' &&
      Number.isFinite(current.temp) &&
      (units === 'celsius' || units === 'fahrenheit')
        ? Math.round(current.temp) + '°' + (units === 'celsius' ? 'C' : 'F')
        : '',
    condition: typeof current?.condition === 'string' ? current.condition : '',
    clouds:
      typeof current?.cloud_cover === 'number'
        ? Math.min(100, Math.max(0, current.cloud_cover)) / 100
        : undefined,
    wind: typeof current?.wind_direction === 'number' ? current.wind_direction : undefined,
  };
}

/** how often the saver re-reads the sky while it stays open */
export const WEATHER_REFRESH_MS = 15 * 60_000;

const SCENES: readonly string[] = ['rain', 'snow', 'wind', 'clear'];

/**
 * a /api/weather payload -> the saver's weather, or null when the
 * feature is off, unlocated, snapshot-less, or the scene is unusable.
 */
export function weatherSceneFrom(data: unknown): SaverWeather | null {
  if (!data || typeof data !== 'object') return null;
  const d = data as {
    enabled?: unknown;
    location?: unknown;
    snapshot?: unknown;
    scene?: unknown;
  };
  if (d.enabled !== true || !d.location || !d.snapshot) return null;
  return typeof d.scene === 'string' && SCENES.includes(d.scene) ? (d.scene as SaverWeather) : null;
}

/** give up on a hung /api/weather instead of stacking pending loads */
export const WEATHER_FETCH_TIMEOUT_MS = 8000;

/** the current weather for the saver; null on any failure, by design */
export async function fetchLocalWeather(): Promise<LocalWeather | null> {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), WEATHER_FETCH_TIMEOUT_MS);
  try {
    const res = await fetch(appURL('/api/weather'), {
      headers: { Accept: 'application/json' },
      signal: ctl.signal,
    });
    if (!res.ok) return null;
    return localWeather(await res.json());
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

export async function fetchSaverWeather(): Promise<SaverWeather | null> {
  return (await fetchLocalWeather())?.mode ?? null;
}
