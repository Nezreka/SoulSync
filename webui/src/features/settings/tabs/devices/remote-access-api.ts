/**
 * Reach from anywhere (api/remote_access.py): whether the outside can get to
 * this server, why not, and the tailscale / cloudflare tunnel guides.
 */

import { call } from './api';

export type VerdictState = 'direct' | 'via' | 'blocked' | 'unknown';

export interface Verdict {
  state: VerdictState;
  title: string;
  words: string;
  reasons: { id: string; words: string }[];
  via: ('tailscale' | 'tunnel')[];
}

export interface TailscalePeer {
  name: string;
  os: string;
  online: boolean;
  handheld: boolean;
}

export interface Tailscale {
  state: 'running' | 'needs_login' | 'stopped' | 'missing';
  ips: string[];
  dns_name: string;
  source: 'cli' | 'interface' | 'none';
  cli: boolean;
  peers: TailscalePeer[];
  peer_count: number;
  urls: string[];
}

export interface TunnelCheck {
  url: string;
  ok: boolean;
  at: number | null;
  words: string;
}

export interface ProbeHit {
  ip: string;
  at: number;
  via: 'self' | 'outside';
  from_home: boolean;
  tailnet: boolean;
}

export interface PhoneProbe {
  nonce: string;
  seconds_left: number;
  hits: ProbeHit[];
  urls: { tailscale?: string; tunnel?: string; direct?: string };
}

export interface RemoteAccess {
  verdict: Verdict;
  router: { ip: string | null; method: string | null; kind: string };
  public_ip: string | null;
  /** upnp_status(): the same as /api/devices/server's (older servers: the first three only) */
  upnp: {
    enabled: boolean;
    active: boolean;
    internal_port: number;
    method?: 'upnp' | 'natpmp' | null;
    external_ip?: string | null;
    external_port?: number | null;
    waiting_for_certificate?: boolean;
  };
  tailscale: Tailscale;
  tunnel: { url: string; check: TunnelCheck | null };
  require_login: boolean;
  env: { docker: boolean; os: string };
  web_port: number;
  tls_port: number;
  probe: PhoneProbe | null;
}

export interface CheckOutcome {
  ok: boolean;
  code: string;
  words: string;
}

const json = (method: string, body: unknown): RequestInit => ({
  method,
  body: JSON.stringify(body),
});

export const getRemoteAccess = (fresh = false, signal?: AbortSignal) =>
  call<RemoteAccess>(`/api/devices/remote-access${fresh ? '?fresh=1' : ''}`, { signal });

export const checkTunnel = (url: string) =>
  call<RemoteAccess & { result: CheckOutcome; saved: boolean }>(
    '/api/devices/remote-access/tunnel',
    json('POST', { url }),
  );

export const forgetTunnel = () =>
  call<RemoteAccess>('/api/devices/remote-access/tunnel', { method: 'DELETE' });

export const startPhoneTest = () =>
  call<{ probe: PhoneProbe }>('/api/devices/remote-access/phone-test', json('POST', {}));
