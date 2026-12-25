/**
 * Remote Play Bridge API helpers (PC/Steam Moonlight & PS5/PS4 Chiaki).
 * Kept in its own module so the lazy-loaded RemoteBridgeCard chunk stays
 * completely out of the first-load WebUI bundle.
 */

import { apiClient, readJson } from '@/app/api-client';
import { appURL } from '@/platform/url-base';

export type RemoteHostKind = 'moonlight' | 'chiaki';

export interface RemoteBridgeStatus {
  installed: boolean;
  path: string | null;
  fingerprint: string;
  installed_fingerprint: string | null;
  outdated: boolean;
  can_install: boolean;
  platform: string | null;
  caps: {
    webrtc: boolean;
    moonlight: boolean;
    chiaki: boolean;
    hevc?: boolean;
    hdr?: boolean;
    surround?: boolean;
    rest?: boolean;
    /** still coming off a busy drive: the rest isn't known yet */
    loading?: boolean;
  };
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

export interface RemoteStreamStats {
  video_codec: string | null;
  /** what it was asked for (the play page adds these) */
  width?: number;
  height?: number;
  hdr?: boolean;
  channels?: number;
  upstream_rtt_ms: number | null;
  /** what the PC takes to capture and encode a frame (Sunshine and Apollo say) */
  host_latency_ms: number | null;
  upstream_frames_lost: number | null;
  sent_kbps: number | null;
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
  hdr?: boolean;
  /** a PC's surround sound; null: two channels */
  sound?: { channels: number } | null;
  /** a PlayStation that can be put in rest mode on the way out */
  can_rest?: boolean;
  /** a PC that can be told a controller is a PlayStation one */
  pad_kinds?: boolean;
  /** the way from the PC or console to the server, which the player can't measure */
  stream?: RemoteStreamStats | null;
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
  body: {
    pin: string;
    psn_account_id?: string;
    host_type?: string;
    /** what to call the PSN account */
    account_name?: string;
    /** a second account for a console that's paired already */
    another?: boolean;
  },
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
    /** what this screen, browser and speakers take (stream-ask.ts) */
    prefer_hevc?: boolean;
    screen_height?: number;
    hdr?: boolean;
    audio_channels?: number;
    /** the PS5 user's sign-in passcode: kept with the pairing; '' clears it */
    login_pin?: string;
    /** an admin's: end whoever is playing on it */
    take_over?: boolean;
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

/** what a start that hasn't answered yet is waiting for; '' when none is under way */
export interface HostStarting {
  stage: '' | 'loading' | 'waking' | 'connecting' | 'letting_go' | 'opening';
  for_s: number;
}

export function fetchHostStarting(hostId: string): Promise<HostStarting> {
  return readJson(apiClient.get(`games/remote/hosts/${encodeURIComponent(hostId)}/starting`));
}

/** a paired console or PC as the person playing sees it: no address */
export interface PlayHost {
  id: string;
  kind: RemoteHostKind;
  name: string;
  /** PS5 | PS4 | PC */
  model: string;
  can_play: boolean;
  /** who they sign in as, when it's paired for more than one */
  account?: string;
  playing?: { by: string; me: boolean; title: string; since: string; session_id?: string };
}

export function fetchPlayHosts(): Promise<{
  hosts: PlayHost[];
  can_manage?: boolean;
  hevc?: boolean;
}> {
  return readJson(apiClient.get('games/remote/player'));
}

export interface HostState {
  state: 'awake' | 'standby' | 'off';
  /** the game that's on, when it says */
  running: string;
}

export function fetchHostStates(): Promise<{ states: Record<string, HostState> }> {
  return readJson(apiClient.get('games/remote/player/state'));
}

export const appArtURL = (hostId: string, appId: string) =>
  appURL(
    `/api/games/remote/hosts/${encodeURIComponent(hostId)}/apps/${encodeURIComponent(appId)}/art`,
  );

export function endRemoteSession(sessionId: string): Promise<unknown> {
  return readJson(
    apiClient.post(`games/remote/sessions/${encodeURIComponent(sessionId)}/end`, { json: {} }),
  );
}

export interface HostAccess {
  /** '' is the first pairing */
  accounts: { id: string; name: string }[];
  profiles: {
    id: number;
    name: string;
    avatar_color?: string | null;
    avatar_url?: string | null;
    is_admin: boolean;
    allowed: boolean;
    account_id: string;
  }[];
}

const access = (hostId: string) => `games/remote/hosts/${encodeURIComponent(hostId)}/access`;

export function fetchHostAccess(hostId: string): Promise<HostAccess> {
  return readJson(apiClient.get(access(hostId)));
}

export function saveHostAccess(
  hostId: string,
  body: {
    players?: { profile_id: number; account_id: string }[];
    accounts?: { id: string; name: string }[];
  },
): Promise<HostAccess> {
  return readJson(apiClient.put(access(hostId), { json: body }));
}

export function removeHostAccount(hostId: string, accountId: string): Promise<HostAccess> {
  return readJson(
    apiClient.delete(
      `games/remote/hosts/${encodeURIComponent(hostId)}/accounts/${encodeURIComponent(accountId)}`,
    ),
  );
}
