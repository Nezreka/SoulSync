import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  fetchSaverWeather,
  WEATHER_FETCH_TIMEOUT_MS,
  weatherSceneFrom,
  localWeather,
} from './weather';

const liveRain = {
  success: true,
  enabled: true,
  location: { query: 'Medford', name: 'Medford', latitude: 42.3, longitude: -122.8 },
  units: 'fahrenheit',
  snapshot: {
    fetched_at: '2026-12-13T18:00:00Z',
    utc_offset_seconds: -28800,
    current: { temp: 48, weather_code: 61, condition: 'Rain', wind_speed: 6 },
    daily: [],
  },
  scene: 'rain',
};

describe('the saver weather gate', () => {
  it('takes the server-computed scene when the feature is live', () => {
    expect(weatherSceneFrom(liveRain)).toBe('rain');
    expect(weatherSceneFrom({ ...liveRain, scene: 'snow' })).toBe('snow');
    expect(weatherSceneFrom({ ...liveRain, scene: 'wind' })).toBe('wind');
    expect(weatherSceneFrom({ ...liveRain, scene: 'clear' })).toBe('clear');
  });

  it('is silent when weather is not set up, mirroring the shell gate', () => {
    // disabled in settings
    expect(weatherSceneFrom({ ...liveRain, enabled: false })).toBeNull();
    // enabled but no location chosen yet
    expect(weatherSceneFrom({ ...liveRain, location: null })).toBeNull();
    // located but no snapshot has ever landed
    expect(weatherSceneFrom({ ...liveRain, snapshot: null })).toBeNull();
    // the disabled payload the server sends wholesale
    expect(
      weatherSceneFrom({
        success: true,
        enabled: false,
        location: null,
        snapshot: null,
        scene: null,
      }),
    ).toBeNull();
  });

  it('shrugs off junk payloads', () => {
    expect(weatherSceneFrom(null)).toBeNull();
    expect(weatherSceneFrom('rain')).toBeNull();
    expect(weatherSceneFrom({})).toBeNull();
    expect(weatherSceneFrom({ ...liveRain, scene: 'hail' })).toBeNull();
    expect(weatherSceneFrom({ ...liveRain, scene: null })).toBeNull();
    expect(weatherSceneFrom({ ...liveRain, scene: 61 })).toBeNull();
  });
});

it('only shows configured weather with known units and local daylight times', () => {
  expect(localWeather({ ...liveRain, enabled: false })).toBeNull();
  expect(localWeather({ ...liveRain, units: undefined })?.temperature).toBe('');
  expect(
    localWeather({
      ...liveRain,
      snapshot: {
        ...liveRain.snapshot,
        daily: [{ date: '2026-12-13', sunrise: '2026-12-13T07:30', sunset: '2026-12-13T16:30' }],
      },
    }),
  ).toMatchObject({ temperature: '48°F', condition: 'Rain', days: [{ rise: 7.5, set: 16.5 }] });
});

describe('fetching the saver weather', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it('returns the scene from a live payload', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({ ok: true, json: async () => liveRain })),
    );
    await expect(fetchSaverWeather()).resolves.toBe('rain');
  });

  it('gives up on a hung request instead of stacking pending loads', async () => {
    vi.useFakeTimers();
    // a fetch that only ever settles when its signal aborts
    vi.stubGlobal(
      'fetch',
      vi.fn(
        (_url: unknown, init?: { signal?: AbortSignal }) =>
          new Promise((_resolve, reject) => {
            init?.signal?.addEventListener('abort', () => reject(new Error('aborted')));
          }),
      ),
    );
    const pending = fetchSaverWeather();
    await vi.advanceTimersByTimeAsync(WEATHER_FETCH_TIMEOUT_MS);
    await expect(pending).resolves.toBeNull();
  });
});
