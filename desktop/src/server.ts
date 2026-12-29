// a whole soulsync on this computer: its process, its port, its log.
import { type ChildProcess, spawn } from 'node:child_process';
import { createWriteStream, existsSync, mkdirSync, renameSync, statSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:net';
import { networkInterfaces } from 'node:os';
import { delimiter, join } from 'node:path';

import { type Ask, isPrivate, lookAt } from './address';

export interface Folders {
  /** python, its libraries, and ffmpeg */
  python: string;
  /** soulsync itself */
  soulsync: string;
  /** databases, settings, log: stays when the app goes */
  data: string;
  /** where new music goes, until somebody picks another folder in soulsync */
  music: string;
}

export interface Started {
  base: string;
  id: string;
}

/** it needs longer than this only when something is wrong */
const PATIENCE = 15 * 60_000;
/** ends this often within ten minutes: it isn't coming up */
const FALLS = 3;

export const pythonOf = (place: string) =>
  process.platform === 'win32' ? join(place, 'python', 'python.exe') : join(place, 'python', 'bin', 'python3');

/** is this port free on every address of this computer? */
export function isFree(port: number): Promise<boolean> {
  return new Promise((say) => {
    const probe = createServer();
    probe.once('error', () => say(false));
    probe.listen({ port, host: '0.0.0.0', exclusive: true }, () => probe.close(() => say(true)));
  });
}

export async function portNear(wanted: number, free = isFree): Promise<number> {
  for (let port = wanted; port < wanted + 40 && port < 65536; port++) if (await free(port)) return port;
  throw new Error('No free port for the server.');
}

/** the address other devices at home use for this computer */
export function lanAddress(port: number, nets = networkInterfaces()): string | null {
  const all = Object.entries(nets).flatMap(([name, list]) =>
    (list ?? [])
      .filter((it) => it.family === 'IPv4' && !it.internal && isPrivate(it.address) && !it.address.startsWith('169.254.'))
      // docker, wsl, virtual machines and vpns have addresses nobody else can use
      .map((it) => ({ it, odd: /docker|veth|br-|vethernet|virtualbox|vmware|wsl|hyper-v|tailscale|utun|tun|zt/i.test(name) })),
  );
  const best = all.find((x) => !x.odd) ?? null;
  return best ? `http://${best.it.address}:${port}` : null;
}

/** the first start's settings. later ones are soulsync's own, in its database */
export function firstSettings(folders: Folders): Record<string, unknown> {
  return {
    soulseek: { download_path: join(folders.data, 'downloads'), transfer_path: folders.music },
    import: { staging_path: join(folders.data, 'import') },
  };
}

export function environment(folders: Folders, port: number, share: boolean, base = process.env): NodeJS.ProcessEnv {
  const env: NodeJS.ProcessEnv = {};
  // a python of the person's own must not mix into this one
  for (const [name, value] of Object.entries(base))
    if (!/^(PYTHON|VIRTUAL_ENV|CONDA|SOULSYNC_|ELECTRON_|DATABASE_PATH$|LD_LIBRARY_PATH$|DYLD_)/i.test(name)) env[name] = value;
  const path = Object.keys(env).find((k) => k.toUpperCase() === 'PATH') ?? 'PATH';
  env[path] = [join(folders.python, 'bin'), env[path]].filter(Boolean).join(delimiter);
  return {
    ...env,
    PYTHONNOUSERSITE: '1',
    PYTHONUTF8: '1',
    PYTHONUNBUFFERED: '1',
    DATABASE_PATH: join(folders.data, 'music_library.db'),
    SOULSYNC_CONFIG_PATH: join(folders.data, 'config.json'),
    SOULSYNC_LOG_FILE: join(folders.data, 'logs', 'app.log'),
    SOULSYNC_LEGACY_DATA_DIRS: '',
    SOULSYNC_WEB_BIND_HOST: share ? '0.0.0.0' : '127.0.0.1',
    SOULSYNC_WEB_BIND_PORT: String(port),
    // it goes when this app goes, however that happens
    SOULSYNC_STOP_WITH_PARENT: '1',
  };
}

export class LocalServer {
  private child: ChildProcess | null = null;
  private falls: number[] = [];
  private stopping = false;
  private tail = '';
  base = '';

  constructor(
    private readonly ask: Ask,
    /** it ended by itself, too often: nothing more is tried */
    private readonly gone: (said: string) => void,
  ) {}

  get running() {
    return !!this.child && this.child.exitCode === null && !this.child.killed;
  }

  /** the last lines it said, for the page that says it didn't start */
  get lastWords() {
    return this.tail.split(/\r?\n/).filter(Boolean).slice(-12).join('\n');
  }

  async start(folders: Folders, wanted: number, share: boolean, signal: AbortSignal): Promise<Started & { port: number }> {
    await this.stop();
    this.stopping = false;
    this.tail = '';
    for (const dir of [folders.data, join(folders.data, 'logs'), folders.music]) mkdirSync(dir, { recursive: true });
    const seed = join(folders.data, 'config.json');
    if (!existsSync(seed) && !existsSync(join(folders.data, 'music_library.db')))
      writeFileSync(seed, JSON.stringify(firstSettings(folders), null, 2));
    const port = await portNear(wanted);
    this.run(folders, port, share);
    this.base = `http://127.0.0.1:${port}`;
    const until = Date.now() + PATIENCE;
    while (Date.now() < until) {
      if (signal.aborted) throw new Error('stopped');
      if (!this.running && !this.falls.length) throw new Error(this.lastWords || 'The server ended right away.');
      const look = await lookAt(this.base, this.ask, 3000);
      if (look.ok) return { base: this.base, id: look.id, port };
      await new Promise((ok) => setTimeout(ok, 400));
      if (this.falls.length >= FALLS) throw new Error(this.lastWords || 'The server ended right away.');
    }
    throw new Error("The server didn't answer in fifteen minutes.");
  }

  private run(folders: Folders, port: number, share: boolean) {
    const file = join(folders.data, 'logs', 'desktop-server.log');
    if (existsSync(file) && statSync(file).size > 4_000_000) renameSync(file, `${file}.1`);
    const log = createWriteStream(file, { flags: 'a' });
    const child = spawn(pythonOf(folders.python), [join(folders.soulsync, 'soulsync', 'web_server.py')], {
      cwd: folders.data,
      env: environment(folders, port, share),
      stdio: ['pipe', 'pipe', 'pipe'],
      windowsHide: true,
    });
    this.child = child;
    const hear = (d: Buffer) => {
      this.tail = (this.tail + String(d)).slice(-8000);
      log.write(d);
    };
    child.stdout.on('data', hear);
    child.stderr.on('data', hear);
    child.on('error', (err) => hear(Buffer.from(`${err.message}\n`)));
    child.on('close', () => {
      log.end();
      if (this.child !== child) return;
      this.child = null;
      if (this.stopping) return;
      const now = Date.now();
      this.falls = [...this.falls.filter((at) => now - at < 600_000), now];
      if (this.falls.length >= FALLS) this.gone(this.lastWords);
      else setTimeout(() => !this.stopping && !this.child && this.run(folders, port, share), 1000 * this.falls.length);
    });
  }

  /** closing its stdin asks it to stop: it puts its things away first */
  async stop(wait = 20_000): Promise<void> {
    this.stopping = true;
    this.falls = [];
    const child = this.child;
    if (!child || child.exitCode !== null) return;
    const ended = new Promise<void>((ok) => child.once('close', () => ok()));
    child.stdin?.end();
    let timer: NodeJS.Timeout | undefined;
    const late = new Promise<'late'>((ok) => (timer = setTimeout(() => ok('late'), wait)));
    if ((await Promise.race([ended, late])) === 'late') {
      child.kill('SIGKILL');
      await Promise.race([ended, new Promise((ok) => setTimeout(ok, 3000))]);
    }
    clearTimeout(timer);
    this.child = null;
  }
}
