/**
 * Every route Settings > Devices reads and writes (api/devices.py).
 * Errors come back as values, never throws, so each part can say what
 * happened in words.
 */

import { t as i18nT } from '@/i18n';
import { appURL } from '@/platform/url-base';

export type Result<T> = { ok: true; data: T } | { ok: false; status: number; message: string };

const FALLBACK: Record<number, string> = {
  get 0() {
    return i18nT('settings.devices.api.fallbackUnreachable', {
      defaultValue: "Couldn't reach SoulSync. Check the connection and try again.",
    });
  },
  get 403() {
    return i18nT('settings.devices.api.fallbackAdmins', {
      defaultValue: 'Devices are for admins.',
    });
  },
};

export async function call<T>(path: string, init?: RequestInit): Promise<Result<T>> {
  let response: Response;
  try {
    response = await fetch(appURL(path), {
      credentials: 'same-origin',
      ...init,
      headers: {
        Accept: 'application/json',
        ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
      },
    });
  } catch (error) {
    if ((error as Error)?.name === 'AbortError') throw error;
    return { ok: false, status: 0, message: FALLBACK[0] };
  }
  let body: Record<string, unknown> = {};
  try {
    body = ((await response.json()) ?? {}) as Record<string, unknown>;
  } catch {
    body = {};
  }
  if (!response.ok || body.success === false) {
    // the pairing routes send a name for the machine and the words beside it
    const message =
      (typeof body.message === 'string' && body.message) ||
      (typeof body.error === 'string' && body.error) ||
      FALLBACK[response.status] ||
      i18nT('settings.devices.api.fallbackUnknown', {
        defaultValue: "That didn't work.",
      });
    return { ok: false, status: response.status, message };
  }
  return { ok: true, data: body as T };
}

export interface ServerIdentity {
  lookup_id: string;
  fingerprint: string;
  public_key: string;
}

export const getIdentity = (signal?: AbortSignal) =>
  call<ServerIdentity>('/api/devices/identity', { signal });

const json = (method: string, body: unknown): RequestInit => ({
  method,
  body: JSON.stringify(body),
});

// ── paired devices ──

export type DeviceState = 'live' | 'unprofiled' | 'expired' | 'revoked';

export interface Device {
  id: number;
  name: string;
  platform: string;
  app: string;
  kind: string;
  profile_id: number | null;
  profile_name: string | null;
  created_at: string;
  last_seen_at: string | null;
  last_ip: string | null;
  state: DeviceState;
  pick_seconds_left: number | null;
}

export const getDevices = (signal?: AbortSignal) =>
  call<{ devices: Device[] }>('/api/devices', { signal });

export const revokeDevice = (id: number) =>
  call<unknown>(`/api/devices/${id}`, { method: 'DELETE' });

/** several at once; `revoked` leaves out ones that were already gone */
export const unpairDevices = (ids: number[]) =>
  call<{ revoked: number }>('/api/devices/unpair', json('POST', { ids }));

export const renameDevice = (id: number, name: string) =>
  call<unknown>(`/api/devices/${id}`, json('PATCH', { name }));

// ── invite codes ──

export interface LiveCode {
  id: number;
  note: string | null;
  created_at: string;
  expires_at: number;
  seconds_left: number;
  wrong_tries: number;
}

export interface Address {
  kind: 'local' | 'remote' | 'custom';
  url: string;
}

/** where pairing stands (#2328): can a phone find this server right now */
export interface PairingTarget {
  ip: string;
  port: number;
  /** a home address; the others are for away from home */
  home: boolean;
}

export interface PairingStatus {
  state: 'connected' | 'connecting' | 'setting_up' | 'displaced' | 'off';
  ready: boolean;
  words: string;
  error: string | null;
  /** the https port the app connects to is open on this machine */
  listening: boolean;
  listener_error: string | null;
  tls_port: number | null;
  /** a phone at home can pair right now, straight to this server */
  home_ready?: boolean;
  /** what the https port serves: the public certificate, or the local one until it's issued */
  certificate?: 'public' | 'local' | null;
  /** while a Let's Encrypt (or pairing service) rate limit is waited out: when it asks again */
  public_wait_until?: number | null;
  /** a browser away from home gets in: Require sign-in is on and the public certificate is served */
  browser_ready?: boolean;
  targets: PairingTarget[];
  upnp?: UpnpStatus;
}

export interface NewCode {
  id: number;
  code: string;
  code_hash: string;
  expires_at: number;
  seconds_left: number;
  payload: Record<string, unknown>;
  payload_text: string;
  /** what the QR shows: a soulsync://pair link (older servers: missing) */
  qr_text?: string;
  warnings: string[];
  /** older servers: missing */
  connect?: PairingStatus;
}

export const getCodes = (signal?: AbortSignal) =>
  call<{ codes: LiveCode[] }>('/api/devices/codes', { signal });

export const createCode = (note: string) =>
  call<NewCode>('/api/devices/codes', json('POST', { note }));

export const cancelCode = (id: number) =>
  call<unknown>(`/api/devices/codes/${id}`, { method: 'DELETE' });

// ── a device that shows a short code (ABC-123) ──

export interface LinkStatus {
  available: boolean;
  allowed: boolean;
  /** why it's not available, in the server's words */
  words: string | null;
  fingerprint: string | null;
  own_devices: boolean;
}

export interface LinkClaim {
  claim_id: string;
  device_name: string;
  app: string;
  app_version: string;
  /** it joins as you, instead of picking its profile itself */
  binds_profile: boolean;
}

export const getLinking = (signal?: AbortSignal) =>
  call<LinkStatus>('/api/devices/link', { signal });

export const claimLink = (code: string) =>
  call<{ claim: LinkClaim; profile_name: string | null }>(
    '/api/devices/link/claim',
    json('POST', { code }),
  );

export const approveLink = (claimId: string) =>
  call<{ device_name: string; binds_profile: boolean }>(
    `/api/devices/link/${encodeURIComponent(claimId)}/approve`,
    { method: 'POST' },
  );

export const denyLink = (claimId: string) =>
  call<unknown>(`/api/devices/link/${encodeURIComponent(claimId)}/deny`, { method: 'POST' });

export const setOwnDevices = (own_devices: boolean) =>
  call<{ own_devices: boolean }>('/api/devices/link/settings', json('PUT', { own_devices }));

// ── this server: addresses and reachability ──

export interface Hit {
  ip: string;
  at: number;
  via: 'self' | 'outside';
  from_home: boolean;
}

export interface Probe {
  nonce: string;
  path: string;
  url: string | null;
  seconds_left: number;
  hits: Hit[];
}

export interface Guidance {
  id: string;
  title: string;
  body: string;
}

export interface UpnpStatus {
  enabled: boolean;
  active: boolean;
  method: 'upnp' | 'natpmp' | null;
  external_ip: string | null;
  external_port: number | null;
  internal_port: number;
  /** turned on, but the router port waits for the public certificate */
  waiting_for_certificate?: boolean;
}

export interface ServerInfo extends ServerIdentity {
  addresses: Address[];
  remote_url: string | null;
  custom_urls: string[];
  warnings: string[];
  probe: Probe | null;
  guidance: Guidance[];
  upnp?: UpnpStatus;
  connect?: PairingStatus;
}

export interface CheckResult {
  ok: boolean;
  code: string;
  words: string;
}

export const getServer = (signal?: AbortSignal) =>
  call<ServerInfo>('/api/devices/server', { signal });

export const saveAddresses = (remote_url: string, custom_urls: string[]) =>
  call<ServerInfo>('/api/devices/addresses', json('PUT', { remote_url, custom_urls }));

export const setUpnpEnabled = (enabled: boolean) =>
  call<ServerInfo>('/api/devices/upnp', json('PUT', { enabled }));

export const checkReachability = () =>
  call<{ result: CheckResult | null; probe: Probe; guidance: Guidance[] }>(
    '/api/devices/reachability',
    json('POST', {}),
  );

export const getProbe = (signal?: AbortSignal) =>
  call<{ probe: Probe | null }>('/api/devices/reachability', { signal });

// ── music apps (the Subsonic api at /rest) ──

export interface BridgeServer {
  id: 'plex' | 'jellyfin' | 'navidrome';
  name: string;
  on: boolean;
  active: boolean;
}

export interface MusicApps {
  profiles: { id: number; name: string }[];
  addresses: Address[];
  bridge: BridgeServer[];
  transcode_format: string;
  /** how many songs convert at once; a song past that waits its turn */
  transcode_slots: number;
  slots_range: [number, number];
  formats: string[];
  ffmpeg: boolean;
  on_the_fly_enabled?: boolean;
  on_the_fly_ttl_days?: number;
  on_the_fly_promote_wishlist?: boolean;
  /** the Daily Mixes listed as playlists in music apps (on unless turned off) */
  show_daily_mixes?: boolean;
  /** #2563: an album's missing tracks show, streamed on the fly */
  show_missing_album_tracks?: boolean;
  /** #2564: artists and albums you don't own, in search and on artist pages */
  show_unowned_catalogue?: boolean;
}

export interface NewMusicApp {
  device_id: number;
  name: string;
  server: string;
  addresses: Address[];
  username: string;
  password: string;
  api_key: string;
  qr_text: string;
}

export const getMusicApps = (signal?: AbortSignal) =>
  call<MusicApps>('/api/devices/music-apps', { signal });

export const setUpMusicApp = (profile_id: number, name: string) =>
  call<NewMusicApp>('/api/devices/music-apps', json('POST', { profile_id, name }));

export const saveMusicAppSettings = (body: {
  bridge?: Partial<Record<BridgeServer['id'], boolean>>;
  transcode_format?: string;
  transcode_slots?: number;
  on_the_fly_enabled?: boolean;
  on_the_fly_ttl_days?: number;
  on_the_fly_promote_wishlist?: boolean;
  show_daily_mixes?: boolean;
  /** #2563: an album's missing tracks show, streamed on the fly */
  show_missing_album_tracks?: boolean;
  /** #2564: artists and albums you don't own, in search and on artist pages */
  show_unowned_catalogue?: boolean;
}) => call<MusicApps>('/api/devices/music-apps/settings', json('PUT', body));
