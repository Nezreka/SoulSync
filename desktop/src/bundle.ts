// the server's own files. three parts, each fetched once and kept while it
// stays the same: python with its libraries, soulsync itself, and the big
// pictures, which nobody has to wait for. a new version mostly brings only the
// middle one.
import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { createReadStream, createWriteStream, existsSync, lstatSync, mkdirSync, readFileSync, readdirSync, renameSync, rmSync, statSync, symlinkSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { Readable, Transform } from 'node:stream';
import { pipeline } from 'node:stream/promises';
import { constants, createZstdDecompress } from 'node:zlib';

const NAMES = ['python', 'soulsync', 'pictures'] as const;

export interface Part {
  name: (typeof NAMES)[number];
  /** the same key is the same content: what's here already stays */
  key: string;
  file: string;
  url: string;
  sha256: string;
  size: number;
  /** folders of this part that belong into soulsync's */
  links?: string[];
}

/** resources/server.json, written when the app is built */
export interface Bundle {
  version: string;
  parts: Part[];
}

export interface Places {
  python: string;
  soulsync: string;
}

export class BundleError extends Error {}

const plain = (it: unknown) => typeof it === 'string' && /^\w[\w.+-]*$/.test(it);
const inside = (it: string) => /^\w[\w-]*(\/\w[\w-]*)*$/.test(it);

export function bundleFrom(file: string): Bundle | null {
  try {
    const it = JSON.parse(readFileSync(file, 'utf8')) as Bundle;
    const good =
      plain(it.version) &&
      NAMES.every((name) => it.parts.filter((p) => p.name === name).length === 1) &&
      it.parts.length === NAMES.length &&
      it.parts.every((p) => plain(p.key) && plain(p.file) && /^[0-9a-f]{64}$/.test(p.sha256) && p.size > 0 && (p.links ?? []).every(inside));
    return good ? it : null;
  } catch {
    return null;
  }
}

const part = (bundle: Bundle, name: Part['name']) => bundle.parts.find((it) => it.name === name) as Part;
const folderOf = (it: Part, root: string) => join(root, `${it.name}-${it.key}`);
/** it's put in place with a rename, so a folder with this name is whole */
const isHere = (it: Part, root: string) => existsSync(folderOf(it, root));

/** what has to be fetched before the server can start */
export function toFetch(bundle: Bundle, root: string): number {
  return bundle.parts.filter((it) => it.name !== 'pictures' && !isHere(it, root)).reduce((sum, it) => sum + it.size, 0);
}

/** what comes after that, while soulsync already runs */
export function toFetchLater(bundle: Bundle, root: string): number {
  const it = part(bundle, 'pictures');
  return isHere(it, root) ? 0 : it.size;
}

async function sumOf(file: string): Promise<string> {
  const sum = createHash('sha256');
  await pipeline(createReadStream(file), sum);
  return sum.digest('hex');
}

/** the download, going on where the last try stopped */
async function download(
  part: Part,
  file: string,
  progress: (share: number) => void,
  signal: AbortSignal,
  ask: typeof fetch,
): Promise<void> {
  let have = existsSync(file) ? statSync(file).size : 0;
  if (have === part.size && (await sumOf(file)) === part.sha256) return;
  if (have >= part.size) {
    rmSync(file, { force: true });
    have = 0;
  }
  const res = await ask(part.url, { signal, headers: have ? { Range: `bytes=${have}-` } : {} });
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
      if (have > part.size) return done(new BundleError("The download is bigger than it should be, so it wasn't used."));
      progress(have / part.size);
      done(null, chunk);
    },
  });
  await pipeline(
    Readable.fromWeb(res.body as Parameters<typeof Readable.fromWeb>[0]),
    count,
    createWriteStream(file, { flags: have ? 'a' : 'w' }),
    { signal },
  );
  if ((await sumOf(file)) !== part.sha256) {
    rmSync(file, { force: true });
    throw new BundleError("The download isn't the file it should be, so it wasn't used. Try again.");
  }
}

const TAR_WAS_DONE = new Set(['ERR_STREAM_PREMATURE_CLOSE', 'EPIPE', 'ECONNRESET', 'EOF']);

async function unpack(file: string, into: string): Promise<void> {
  // windows has its own tar since 2018; a gnu one from git takes c: for a computer
  const tar = process.platform === 'win32' ? join(process.env.SystemRoot ?? 'C:\\Windows', 'System32', 'tar.exe') : 'tar';
  const child = spawn(tar, ['-xf', '-', '-C', into], { windowsHide: true, stdio: ['pipe', 'ignore', 'pipe'] });
  let said = '';
  child.stderr.on('data', (d: Buffer) => (said = (said + String(d)).slice(-400)));
  const ended = new Promise<string>((ok) => {
    child.on('error', (err) => ok(err.message));
    child.on('close', (code) => ok(code === 0 ? '' : said.trim() || `tar ended with ${code}`));
  });
  let broken = '';
  try {
    // that windows tar can't read zstd, this can
    const open = file.endsWith('.zst') ? [createZstdDecompress({ params: { [constants.ZSTD_d_windowLogMax]: 27 } })] : [];
    await pipeline([createReadStream(file), ...open, child.stdin]);
  } catch (err) {
    // tar stops reading at the archive's end mark, and on linux it was often
    // gone before the few bytes after that were through. it had unpacked it
    // all, so its own word counts then
    if (!TAR_WAS_DONE.has((err as NodeJS.ErrnoException).code ?? '')) {
      broken = (err as Error).message;
      child.kill();
    }
  }
  const why = (await ended) || broken;
  if (why) throw new BundleError(`Couldn't unpack the server: ${why}`);
}

async function place(it: Part, root: string, got: (bytes: number) => void, unpacking: () => void, signal: AbortSignal, ask: typeof fetch): Promise<string> {
  const to = folderOf(it, root);
  if (existsSync(to)) return to;
  mkdirSync(root, { recursive: true });
  // for a test, or a computer that can't reach github: the files from a folder
  const near = process.env.SOULSYNC_SERVER_PARTS;
  const file = join(near || root, it.file);
  if (!near) await download(it, file, (share) => got(share * it.size), signal, ask);
  else if ((await sumOf(file)) !== it.sha256) throw new BundleError(`${it.file} isn't the one for this version.`);
  if (signal.aborted) throw new BundleError('stopped');
  unpacking();
  const half = `${to}.half`;
  rmSync(half, { recursive: true, force: true });
  mkdirSync(half, { recursive: true });
  await unpack(file, half);
  renameSync(half, to);
  if (!near) rmSync(file, { force: true });
  return to;
}

export interface Step {
  what: 'download' | 'unpack';
  /** in bytes, over everything that has to be here first */
  done: number;
  all: number;
}

/** where python and soulsync are, fetched when they aren't here yet */
export async function serverPlaces(
  bundle: Bundle,
  root: string,
  step: (at: Step) => void,
  signal: AbortSignal,
  ask: typeof fetch = fetch,
): Promise<Places> {
  const all = toFetch(bundle, root);
  let before = 0;
  const get = async (name: Part['name']) => {
    const it = part(bundle, name);
    const missing = !isHere(it, root);
    const at = await place(
      it,
      root,
      (bytes) => step({ what: 'download', done: before + bytes, all }),
      () => step({ what: 'unpack', done: before + it.size, all }),
      signal,
      ask,
    );
    if (missing) before += it.size;
    return at;
  };
  const python = await get('python');
  const soulsync = await get('soulsync');
  // the pictures' folders are linked before they are there: soulsync finds
  // them the moment they arrive
  const pictures = part(bundle, 'pictures');
  for (const link of pictures.links ?? []) {
    const from = join(soulsync, 'soulsync', link);
    const to = join(folderOf(pictures, root), link);
    if (lstatSync(from, { throwIfNoEntry: false })?.isSymbolicLink()) rmSync(from);
    mkdirSync(dirname(from), { recursive: true });
    symlinkSync(to, from, 'junction');
  }
  return { python, soulsync };
}

/** the big pictures, while soulsync already runs. missing ones are only empty places */
export async function fetchPictures(bundle: Bundle, root: string, signal: AbortSignal, ask: typeof fetch = fetch): Promise<void> {
  const none = () => undefined;
  await place(part(bundle, 'pictures'), root, none, none, signal, ask);
}

/** once the new one runs: what no part of it is only takes up room */
export function dropOthers(bundle: Bundle, root: string) {
  const mine = new Set(bundle.parts.flatMap((it) => [`${it.name}-${it.key}`, `${it.name}-${it.key}.half`, it.file]));
  for (const name of existsSync(root) ? readdirSync(root) : []) {
    if (mine.has(name)) continue;
    try {
      drop(join(root, name));
    } catch {
      // still open somewhere: the next start gets it
    }
  }
}

function drop(place: string) {
  // a link goes alone, never what it leads to
  if (lstatSync(place).isSymbolicLink()) rmSync(place);
  else rmSync(place, { recursive: true, force: true, maxRetries: 2 });
}
