/**
 * Remote Play Bridge API helpers (PC/Steam Moonlight & PS5/PS4 Chiaki).
 * Kept in its own module so the lazy-loaded RemoteBridgeCard chunk stays
 * completely out of the first-load WebUI bundle.
 */

import { apiClient, readJson } from '@/app/api-client';

export type RemoteHostKind = 'moonlight' | 'chiaki';

export interface RemoteBridgeStatus {
  installed: boolean;
  path: string | null;
  fingerprint: string;
  installed_fingerprint: string | null;
  outdated: boolean;
  can_install: boolean;
  platform: string | null;
  caps: { webrtc: boolean; moonlight: boolean; chiaki: boolean; hevc?: boolean };
  download_url: string;
  /** a tv or phone on an admin's profile may play the paired consoles and PCs */
  devices_can_play?: boolean;
}

export interface RemoteGameHost {
  id: string;
  kind: RemoteHostKind;
  name: string;
  host: string;
  port: number;
  mac_address: string;
  paired: boolean;
  metadata: Record<string, unknown>;
  last_seen_at?: string | null;
}

export interface RemoteDiscoveredHost {
  kind: RemoteHostKind;
  name: string;
  host: string;
  port: number;
  mac_address?: string;
  host_type?: string;
  status?: string;
  paired?: boolean;
  saved_id?: string;
}

export interface RemoteApp {
  id: string;
  title: string;
  hdr_supported?: boolean;
}

export interface RemotePlaySession {
  session_id: string;
  host_id: string;
  kind: RemoteHostKind;
  host_name: string;
  app_id: string | null;
  app_title: string;
  host_profile_id: number;
  width: number;
  height: number;
  fps: number;
  bitrate_kbps: number;
  native_bridge: boolean;
  unavailable_reason?: string | null;
  /** the console's own reason a stream ended (chiaki), and its code:
   *  login_pin_required / login_pin_incorrect when the PS5 user has a passcode */
  quit_reason?: string | null;
  quit_reason_code?: string | null;
  upstream_connected?: boolean;
  can_request_control: boolean;
  can_join_coop: boolean;
  created_at: string;
}

export function fetchRemoteBridgeStatus(): Promise<RemoteBridgeStatus> {
  return readJson(apiClient.get('games/remote/bridge'));
}

export function setRemotePlayDevices(on: boolean): Promise<unknown> {
  return readJson(apiClient.post('games/settings', { json: { remote_play_devices: on } }));
}

export function installRemoteBridge(): Promise<RemoteBridgeStatus> {
  return readJson(apiClient.post('games/remote/bridge/install', { timeout: 300_000 }));
}

export function fetchRemoteHosts(): Promise<{ hosts: RemoteGameHost[] }> {
  return readJson(apiClient.get('games/remote/hosts'));
}

export function addRemoteHost(body: {
  kind: RemoteHostKind;
  host: string;
  name?: string;
  port?: number;
  mac_address?: string;
  metadata?: Record<string, unknown>;
}): Promise<{ host: RemoteGameHost }> {
  return readJson(apiClient.post('games/remote/hosts', { json: body }));
}

export function deleteRemoteHost(hostId: string): Promise<{ deleted: boolean; id: string }> {
  return readJson(apiClient.delete(`games/remote/hosts/${encodeURIComponent(hostId)}`));
}

export function discoverRemoteHosts(
  kind: 'all' | RemoteHostKind = 'all',
  timeout = 1.5,
): Promise<{ discovered: RemoteDiscoveredHost[] }> {
  return readJson(apiClient.post('games/remote/discover', { json: { kind, timeout } }));
}

export function pairRemoteHost(
  hostId: string,
  body: { pin: string; psn_account_id?: string; host_type?: string },
): Promise<{ host: RemoteGameHost }> {
  return readJson(
    apiClient.post(`games/remote/hosts/${encodeURIComponent(hostId)}/pair`, {
      json: body,
      // a PC answers once its PIN is typed on Sunshine's or Apollo's own page
      timeout: 150_000,
    }),
  );
}

export function wakeRemoteHost(hostId: string): Promise<{ ok: boolean; method: string }> {
  return readJson(
    apiClient.post(`games/remote/hosts/${encodeURIComponent(hostId)}/wake`, { json: {} }),
  );
}

export function fetchRemoteHostApps(hostId: string): Promise<{ apps: RemoteApp[] }> {
  return readJson(apiClient.get(`games/remote/hosts/${encodeURIComponent(hostId)}/apps`));
}

export function startRemoteSession(
  hostId: string,
  body: {
    app_id?: string;
    app_title?: string;
    wake?: boolean;
    height?: number;
    fps?: number;
    prefer_hevc?: boolean;
    /** the PS5 user's sign-in passcode: kept with the pairing; '' clears it */
    login_pin?: string;
  } = {},
): Promise<{ session: RemotePlaySession }> {
  return readJson(
    apiClient.post(`games/remote/hosts/${encodeURIComponent(hostId)}/sessions`, {
      json: body,
      // a PS5 in rest mode is woken and waited for (up to 35 s) first
      timeout: 90_000,
    }),
  );
}
