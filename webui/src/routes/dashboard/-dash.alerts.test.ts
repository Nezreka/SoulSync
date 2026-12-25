/** The Alerts band's pure core — fires exactly when the retired Services
 *  card's indicators left 'connected', via the same -dash.services views. */

import { describe, expect, it } from 'vitest';

import type { ServiceStatusPayload } from './-dash.api';

import { serviceAlerts } from './-dash.alerts';

const HEALTHY = {
  metadata_source: { source: 'spotify', connected: true },
  spotify: { authenticated: true },
  media_server: { connected: true },
  soulseek: { connected: true },
} as unknown as ServiceStatusPayload;

describe('serviceAlerts', () => {
  it('is silent before the first payload and while healthy', () => {
    expect(serviceAlerts(null)).toEqual([]);
    expect(serviceAlerts(HEALTHY)).toEqual([]);
  });

  it('fires one row per disconnected core service', () => {
    const alerts = serviceAlerts({
      ...HEALTHY,
      media_server: { connected: false },
      soulseek: { connected: false },
    } as unknown as ServiceStatusPayload);
    expect(alerts.map((a) => a.key)).toEqual(['server', 'download']);
    expect(alerts[0].detail).toBe('Disconnected');
    expect(alerts.every((a) => a.severity === 'warn')).toBe(true);
  });

  it('a logged-out Soulseek says the downloads are waiting, not just Disconnected', () => {
    const alerts = serviceAlerts({
      ...HEALTHY,
      soulseek: { connected: false, logged_out: true, login_wait_minutes: 45 },
    } as unknown as ServiceStatusPayload);
    expect(alerts.map((a) => a.key)).toEqual(['soulseek-login']);
    expect(alerts[0].label).toMatch(/^Soulseek logged out/);
    expect(alerts[0].detail).toMatch(/wait for it/);
    expect(alerts[0].detail).toMatch(/After 45 min/);
  });

  it('a rate-limited Spotify is attention-worthy too, with the countdown', () => {
    const alerts = serviceAlerts({
      ...HEALTHY,
      spotify: {
        authenticated: true,
        rate_limited: true,
        rate_limit: { remaining_seconds: 120 },
      },
    } as unknown as ServiceStatusPayload);
    expect(alerts.map((a) => a.key)).toEqual(['metadata']);
    expect(alerts[0].detail).toBe('Spotify paused — 2m 0s');
  });

  it('a payload with no metadata source at all alerts as disconnected', () => {
    const alerts = serviceAlerts({
      ...HEALTHY,
      metadata_source: {},
      spotify: {},
    } as unknown as ServiceStatusPayload);
    expect(alerts.map((a) => a.key)).toEqual(['metadata']);
    expect(alerts[0].detail).toBe('Disconnected');
  });

  it('leads to the setting that fixes it, not the front of Settings', () => {
    const at = (over: Record<string, unknown>) =>
      serviceAlerts({ ...HEALTHY, ...over } as unknown as ServiceStatusPayload).map((a) => [
        a.action,
        a.href,
      ]);
    expect(at({ metadata_source: { source: 'deezer', connected: false } })).toEqual([
      ['Deezer settings', '/settings?tab=connections&view=services&open=deezer'],
    ]);
    // Settings has one Spotify card
    expect(at({ metadata_source: { source: 'spotify_free', connected: false } })[0][1]).toBe(
      '/settings?tab=connections&view=services&open=spotify',
    );
    expect(at({ media_server: { connected: false, type: 'plex' } })).toEqual([
      ['Server settings', '/settings?tab=connections&view=services'],
    ]);
    expect(at({ soulseek: { connected: false, source: 'tidal' } })).toEqual([
      ['Tidal settings', '/settings?tab=downloads&view=sources&open=tidal'],
    ]);
    expect(at({ soulseek: { connected: false, source: 'hybrid' } })[0][1]).toBe(
      '/settings?tab=downloads&view=sources',
    );
    expect(at({ soulseek: { connected: false, logged_out: true } })[0][1]).toBe(
      '/settings?tab=downloads&view=sources&open=soulseek',
    );
  });
});
