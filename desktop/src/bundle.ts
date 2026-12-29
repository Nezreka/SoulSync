// the server's own files: fetched once for each version, checked against the
// sum that was built into this app, and put in place in one step.
import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { createReadStream, createWriteStream, existsSync, mkdirSync, readFileSync, readdirSync, renameSync, rmSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { Readable, Transform } from 'node:stream';
import { pipeline } from 'node:stream/promises';

/** resources/server.json, written when the app is built */
export interface Bundle {
  version: string;
  file: string;
  url: string;
  sha256: string;
  size: number;
}

export class BundleError extends Error {}

export function bundleFrom(file: string): Bundle | null {
  try {
    const it = JSON.parse(readFileSync(file, 'utf8')) as Bundle;
    return /^[0-9a-f]{64}$/.test(it.sha256) && /^[\w.+-]+$/.test(it.version) && /^[\w.+-]+$/.test(it.file) && it.size > 0
      ? it
      : null;
  } catch {
    return null;
  }
}

async function sumOf(file: string): Promise<string> {
  const sum = createHash('sha256');
  await pipeline(createReadStream(file), sum);
  return sum.digest('hex');
}

/** the download, going on where the last try stopped */
async function download(
  bundle: Bundle,
  file: string,
  progress: (share: number) => void,
  signal: AbortSignal,
  ask: typeof fetch,
): Promise<void> {
  let have = existsSync(file) ? statSync(file).size : 0;
  if (have === bundle.size && (await sumOf(file)) === bundle.sha256) return;
  if (have >= bundle.size) {
    rmSync(file, { force: true });
    have = 0;
  }
  const res = await ask(bundle.url, { signal, headers: have ? { Range: `bytes=${have}-` } : {} });
  if (!res.ok || !res.body)
    throw new BundleError(
      res.status === 404
        ? "GitHub doesn't have the server for this version yet. Try again in a while."
        : `GitHub answered ${res.status}. Try again in a while.`,
    );
  if (res.status !== 206) have = 0;
  const count = new Transform({
    transform(chunk: Buffer, _encoding, done) {
      have += chunk.length;
      if (have > bundle.size) return done(new BundleError("The download is bigger than it should be, so it wasn't used."));
      progress(have / bundle.size);
      done(null, chunk);
    },
  });
  await pipeline(
    Readable.fromWeb(res.body as Parameters<typeof Readable.fromWeb>[0]),
    count,
    createWriteStream(file, { flags: have ? 'a' : 'w' }),
    { signal },
  );
  if ((await sumOf(file)) !== bundle.sha256) {
    rmSync(file, { force: true });
    throw new BundleError("The download isn't the file it should be, so it wasn't used. Try again.");
  }
}

function unpack(file: string, into: string): Promise<void> {
  // windows has its own tar since 2018; a gnu one from git takes c: for a computer
  const tar = process.platform === 'win32' ? join(process.env.SystemRoot ?? 'C:\\Windows', 'System32', 'tar.exe') : 'tar';
  return new Promise((ok, no) => {
    const child = spawn(tar, ['-xzf', file, '-C', into], { windowsHide: true, stdio: ['ignore', 'ignore', 'pipe'] });
    let said = '';
    child.stderr.on('data', (d: Buffer) => (said = (said + String(d)).slice(-400)));
    child.on('error', (err) => no(new BundleError(`Couldn't unpack the server: ${err.message}`)));
    child.on('close', (code) => (code === 0 ? ok() : no(new BundleError(`Couldn't unpack the server: ${said.trim() || `tar ended with ${code}`}`))));
  });
}

export interface Step {
  what: 'download' | 'unpack';
  share: number;
}

/** the folder this version's server is in, fetched when it isn't there yet */
export async function serverFolder(
  bundle: Bundle,
  root: string,
  step: (at: Step) => void,
  signal: AbortSignal,
  ask: typeof fetch = fetch,
): Promise<string> {
  const place = join(root, bundle.version);
  if (existsSync(join(place, 'soulsync', 'web_server.py'))) return place;
  mkdirSync(root, { recursive: true });
  // for a test, or a computer that can't reach github: the file from elsewhere
  const local = process.env.SOULSYNC_SERVER_FILE;
  const file = local || join(root, bundle.file);
  if (!local) await download(bundle, file, (share) => step({ what: 'download', share }), signal, ask);
  else if ((await sumOf(local)) !== bundle.sha256) throw new BundleError("That server file isn't the one for this version.");
  step({ what: 'unpack', share: 0 });
  const half = `${place}.half`;
  rmSync(half, { recursive: true, force: true });
  mkdirSync(half, { recursive: true });
  await unpack(file, half);
  rmSync(place, { recursive: true, force: true });
  renameSync(half, place);
  if (!local) rmSync(file, { force: true });
  return place;
}

/** once the new one runs: the versions before it only take up room */
export function dropOthers(bundle: Bundle, root: string) {
  for (const name of existsSync(root) ? readdirSync(root) : []) {
    if (name === bundle.version || name === bundle.file) continue;
    try {
      rmSync(join(root, name), { recursive: true, force: true, maxRetries: 2 });
    } catch {
      // still open somewhere: the next start gets it
    }
  }
}
