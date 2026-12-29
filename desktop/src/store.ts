// what the app remembers, one small json file. a half written one never
// replaces a good one.
import { mkdirSync, readFileSync, renameSync, writeFileSync } from 'node:fs';
import { dirname } from 'node:path';

import type { Server } from './address';

export const HERE = 'here';

export interface Settings {
  servers: Server[];
  /** a server's id, or 'here' for the one on this computer */
  current: string | null;
  closeToTray: boolean;
  openAtLogin: boolean;
  /** the song on the Discord profile, when it's turned on in the player */
  discord: boolean;
  here: { on: boolean; port: number; share: boolean; data?: string };
  /** certificates somebody said yes to, by host */
  certs: Record<string, string>;
  window: { width: number; height: number; x?: number; y?: number; full?: boolean };
  /** the page that was open last */
  page: string;
  /** the version somebody doesn't want to hear about again */
  skip?: string;
}

const FRESH: Settings = {
  servers: [],
  current: null,
  closeToTray: true,
  openAtLogin: false,
  discord: true,
  here: { on: false, port: 8008, share: false },
  certs: {},
  window: { width: 1320, height: 860 },
  page: '/player',
};

const isObject = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v);

export function clean(raw: unknown): Settings {
  const out = structuredClone(FRESH) as unknown as Record<string, unknown>;
  if (!isObject(raw)) return out as unknown as Settings;
  for (const [key, was] of Object.entries(out)) {
    const now = raw[key];
    if (isObject(was) && isObject(now)) out[key] = { ...was, ...now };
    else if (Array.isArray(was) ? Array.isArray(now) : was !== null && typeof was === typeof now) out[key] = now;
  }
  const s = out as unknown as Settings;
  s.servers = s.servers.filter(
    (it) => isObject(it) && typeof it.id === 'string' && /^https?:\/\//.test(String(it.home)),
  );
  if (typeof raw.skip === 'string') s.skip = raw.skip;
  const known = typeof raw.current === 'string' && (raw.current === HERE ? s.here.on : s.servers.some((it) => it.id === raw.current));
  s.current = known ? (raw.current as string) : null;
  if (!Number.isInteger(s.here.port) || s.here.port < 1024 || s.here.port > 65535) s.here.port = FRESH.here.port;
  if (!s.page.startsWith('/') || s.page.startsWith('//')) s.page = FRESH.page;
  return s;
}

export class Store {
  value: Settings;

  constructor(private readonly file: string) {
    let raw: unknown;
    try {
      raw = JSON.parse(readFileSync(file, 'utf8'));
    } catch {
      raw = undefined;
    }
    this.value = clean(raw);
  }

  change(change: Partial<Settings>) {
    this.value = clean({ ...this.value, ...change });
    mkdirSync(dirname(this.file), { recursive: true });
    const next = `${this.file}.new`;
    writeFileSync(next, JSON.stringify(this.value, null, 2));
    renameSync(next, this.file);
  }

  server(id = this.value.current): Server | undefined {
    return this.value.servers.find((it) => it.id === id);
  }

  keep(server: Server) {
    const others = this.value.servers.filter((it) => it.id !== server.id);
    this.change({ servers: [...others, server] });
  }

  forget(id: string) {
    this.change({
      servers: this.value.servers.filter((it) => it.id !== id),
      current: this.value.current === id ? null : this.value.current,
    });
  }
}
