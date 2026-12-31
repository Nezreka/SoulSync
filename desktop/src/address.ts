// what somebody types becomes a server: which address answers, and is it the
// same SoulSync as last time.
import { createHash, createPublicKey, randomBytes, verify } from 'node:crypto';

export interface Server {
  /** the server's own fingerprint, the same at every address it has */
  id: string;
  name: string;
  /** the address at home, tried first */
  home: string;
  /** the address for everywhere else */
  away?: string;
  /** its public key (base64url), known once somebody has signed in */
  key?: string;
}

export type Look =
  | { ok: true; base: string; id: string; away: string; signed: boolean }
  | { ok: false; code: 'empty' | 'nobody' | 'gate' | 'cert' | 'other'; base?: string };

/** what's needed of fetch, so that tests bring their own */
export type Ask = (
  url: string,
  init: { signal: AbortSignal; redirect: 'manual'; headers: Record<string, string> },
) => Promise<{ status: number; text(): Promise<string> }>;

const WHOAMI = '/api/devices/whoami';

/** an address only somebody on the same network can mean */
export function isPrivate(host: string): boolean {
  const name = host.replace(/^\[|\]$/g, '').toLowerCase();
  if (name === 'localhost' || name === '::1' || (!name.includes('.') && !name.includes(':'))) return true;
  if (/\.(local|lan|home|internal|home\.arpa)$/.test(name)) return true;
  if (/^(fe[89ab]|f[cd])/.test(name) && name.includes(':')) return true;
  const part = name.match(/^(\d{1,3})\.(\d{1,3})\.\d{1,3}\.\d{1,3}$/);
  if (!part) return false;
  const [a, b] = [Number(part[1]), Number(part[2])];
  return (
    a === 10 ||
    a === 127 ||
    (a === 192 && b === 168) ||
    (a === 172 && b >= 16 && b <= 31) ||
    (a === 169 && b === 254) ||
    (a === 100 && b >= 64 && b <= 127) // tailscale
  );
}

/** every address worth asking, the likeliest first */
export function candidates(typed: string): string[] {
  const text = typed.trim();
  if (!text) return [];
  const scheme = text.match(/^(https?):\/\//i)?.[1]?.toLowerCase();
  if (!scheme && /^[a-z][a-z0-9+.-]*:\/\//i.test(text)) return [];
  let url: URL;
  try {
    url = new URL(scheme ? text : `http://${text}`);
  } catch {
    return [];
  }
  if (!url.hostname) return [];
  const hosts: string[] = [];
  const add = (kind: string, host: string) => hosts.push(`${kind}://${host}`);
  // `new URL` drops a port that is the scheme's own
  const port = url.port || text.match(/^(?:https?:\/\/)?(?:\[[^\]]+\]|[^/:]+):(80|443)(?:\/|$)/i)?.[1];
  const host = port && !url.port ? `${url.hostname}:${port}` : url.host;
  if (scheme) {
    add(scheme, url.host);
    if (!port && scheme === 'http' && isPrivate(url.hostname)) add('http', `${url.hostname}:8008`);
  } else if (isPrivate(url.hostname)) {
    if (!port) add('http', `${url.hostname}:8008`);
    add('http', host);
    add('https', host);
  } else {
    // over plain http a password can be read on the way: only when it's
    // typed with http:// by somebody who knows
    add('https', host);
  }
  // a page of it was pasted, or it sits under a folder of its own
  const parts = url.pathname.split('/').filter(Boolean).slice(0, 4);
  const folders = ['', ...parts.map((_, i) => `/${parts.slice(0, i + 1).join('/')}`)];
  return hosts.flatMap((base) => folders.map((folder) => base + folder));
}

function signedBy(key: string, challenge: string, away: string, sig: string): boolean {
  try {
    const raw = Buffer.from(key, 'base64url');
    const der = Buffer.concat([Buffer.from('302a300506032b6570032100', 'hex'), raw]);
    return verify(
      null,
      Buffer.from(`soulsync-whoami-v1\n${challenge}\n${away}`),
      createPublicKey({ key: der, format: 'der', type: 'spki' }),
      Buffer.from(sig, 'base64url'),
    );
  } catch {
    return false;
  }
}

/** the fingerprint a key has: a key that doesn't fit the server is no use */
export function fingerprintOf(key: string): string {
  return createHash('sha256').update(Buffer.from(key, 'base64url')).digest('hex').slice(0, 12);
}

export async function lookAt(base: string, ask: Ask, wait = 4000, key?: string): Promise<Look> {
  const challenge = randomBytes(24).toString('base64url');
  let res;
  try {
    res = await ask(`${base}${WHOAMI}?c=${challenge}`, {
      signal: AbortSignal.timeout(wait),
      redirect: 'manual',
      headers: { Accept: 'application/json' },
    });
  } catch (err) {
    return { ok: false, code: /CERT|SSL|certificate/i.test(String(err)) ? 'cert' : 'nobody', base };
  }
  // electron answers a redirect it wasn't to follow with status 0
  if (res.status === 0 || (res.status >= 300 && res.status < 400) || res.status === 401 || res.status === 403)
    return { ok: false, code: 'gate', base };
  let body: Record<string, unknown> = {};
  try {
    body = JSON.parse(await res.text()) as Record<string, unknown>;
  } catch {
    return { ok: false, code: 'other', base };
  }
  const id = body?.fingerprint;
  if (body?.soulsync_whoami !== 1 || body.c !== challenge || typeof id !== 'string' || !/^[0-9a-f]{12}$/.test(id))
    return { ok: false, code: 'other', base };
  const away = typeof body.public_url === 'string' ? body.public_url.replace(/\/+$/, '') : '';
  const signed = !!key && fingerprintOf(key) === id && signedBy(key, challenge, away, String(body.sig ?? ''));
  return { ok: true, base, id, away, signed };
}

/** the server behind what somebody typed, or the best reason there isn't one */
export async function find(typed: string, ask: Ask, wait = 4000): Promise<Look> {
  const list = candidates(typed);
  if (!list.length) return { ok: false, code: 'empty' };
  const looks = list.map((base) => lookAt(base, ask, wait));
  let worst: Look = { ok: false, code: 'nobody', base: list[0] };
  const rank = { empty: 0, nobody: 0, other: 1, cert: 2, gate: 3 };
  for (const look of looks) {
    const found = await look;
    if (found.ok) return found;
    if (rank[found.code] > rank[worst.ok ? 'nobody' : worst.code]) worst = found;
  }
  return worst;
}

/** the address to use right now. home gets a head start, and an address is
 *  only taken by itself when the server behind it signs for it: the same
 *  numbers in somebody else's network are somebody else's computer. */
export async function reach(server: Server, ask: Ask, head = 1500, wait = 6000): Promise<string | null> {
  const right = async (base: string) => {
    const look = await lookAt(base, ask, wait, server.key);
    if (!look.ok || look.id !== server.id || (server.key && !look.signed)) throw new Error('not it');
    return base;
  };
  if (!server.away || server.away === server.home) return right(server.home).catch(() => null);
  const away = server.away;
  // without the key there's nothing to check a second address with
  if (!server.key) return right(server.home).catch(() => right(away).catch(() => null));
  const home = right(server.home);
  const later = new Promise<void>((go) => {
    const timer = setTimeout(go, head);
    home.then(
      () => clearTimeout(timer),
      () => (clearTimeout(timer), go()),
    );
  });
  return Promise.any([home, later.then(() => right(away))]).catch(() => null);
}
