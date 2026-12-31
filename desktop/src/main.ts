// soulsync on a computer: a window for the server you have, or one that runs
// right here. closing the window leaves it playing beside the clock.
import { BrowserWindow, Menu, Notification, type Session, app, ipcMain, net, powerMonitor, screen, session as sessions, shell } from 'electron';
import { existsSync, mkdirSync, rmSync, writeFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';

import { type Ask, type Server, find, fingerprintOf, reach } from './address';
import { type Bundle, bundleFrom, dropOthers, fetchPictures, serverPlaces, toFetch, toFetchLater } from './bundle';
import { Discord, type Song as DiscordSong, Status } from './discord';
import { Certificates, keys, openings, originOf, permissions, quitting, stays } from './pages';
import { type Folders, LocalServer, lanAddress } from './server';
import { HERE, Store } from './store';
import { type Song, TrayPlayer, taskbar } from './tray';
import { Updates } from './updates';

const PRELOAD = join(__dirname, 'preload.js');
const START = join(__dirname, '..', '..', 'ui', 'start.html');
const ICON = join(__dirname, '..', '..', 'assets', 'icon.png');

// a test brings its own folder, so it never meets the real one
if (process.env.SOULSYNC_DESKTOP_HOME) app.setPath('userData', process.env.SOULSYNC_DESKTOP_HOME);
app.setAppUserModelId('net.ssync.desktop');
const store = new Store(join(app.getPath('userData'), 'settings.json'));

// the microphone, controllers and a few more only work on https, or on an
// address the person has chosen themselves: their own server at home
const plain = store.value.servers.map((it) => originOf(it.home)).filter((it) => it.startsWith('http://'));
if (plain.length) app.commandLine.appendSwitch('unsafely-treat-insecure-origin-as-secure', plain.join(','));
app.commandLine.appendSwitch('autoplay-policy', 'no-user-gesture-required');

let window: BrowserWindow | null = null;
/** the address that's open, without a slash at its end */
let base = '';
let session: Session;
/** what the start page shows */
let start: { view: 'choose' | 'busy' | 'failed'; words: string; detail?: string; share?: number; cert?: { host: string; print: string } } = {
  view: 'choose',
  words: '',
};
let work: AbortController | null = null;
let discordLink: { url: string; status: Status } | null = null;
let told = false;
/** how often the page didn't open, one after the other */
let fails = 0;

const ask: Ask = (url, init) => session.fetch(url, { ...init, bypassCustomProtocolHandlers: true, credentials: 'omit' });
const certificates = new Certificates(() => store.value.certs);
const updates = new Updates(() => tell());
const here = new LocalServer(
  (url, init) => net.fetch(url, init),
  (said) => {
    if (store.value.current !== HERE || quitting.now) return;
    showStart({ view: 'failed', words: 'The server on this computer stopped, and starting it again three times didn\'t help.', detail: said });
  },
);
const tray = new TrayPlayer({
  press,
  show,
  quit: () => app.quit(),
  mini: () => (base ? `${base}/player/mini` : ''),
  preload: PRELOAD,
  session: () => session,
  guard: (page) => {
    openings(page, () => originOf(base));
    stays(page, () => originOf(base));
  },
});

// ── where things are ────────────────────────────────────────────────────

const bundle = (): Bundle | null =>
  bundleFrom(process.env.SOULSYNC_SERVER_INFO || join(app.isPackaged ? process.resourcesPath : join(__dirname, '..', '..', 'build'), 'server.json'));

function dataFolder(): string {
  if (store.value.here.data) return store.value.here.data;
  if (process.env.SOULSYNC_DESKTOP_HOME) return join(process.env.SOULSYNC_DESKTOP_HOME, 'soulsync');
  // big databases don't belong in the part of a windows profile that travels
  if (process.platform === 'win32' && process.env.LOCALAPPDATA) return join(process.env.LOCALAPPDATA, 'SoulSync', 'data');
  return join(app.getPath('userData'), 'soulsync');
}

const programs = () =>
  process.platform === 'win32' && process.env.LOCALAPPDATA && !process.env.SOULSYNC_DESKTOP_HOME
    ? join(process.env.LOCALAPPDATA, 'SoulSync', 'server')
    : join(app.getPath('userData'), 'server');

const musicFolder = () => join(process.env.SOULSYNC_DESKTOP_HOME ?? app.getPath('music'), 'SoulSync');

// ── the window ──────────────────────────────────────────────────────────

function makeWindow(hidden: boolean): BrowserWindow {
  const was = store.value.window;
  const seen =
    was.x !== undefined &&
    was.y !== undefined &&
    screen.getAllDisplays().some(({ workArea: a }) => was.x! > a.x - was.width + 120 && was.x! < a.x + a.width - 120 && was.y! > a.y - 20 && was.y! < a.y + a.height - 80);
  const made = new BrowserWindow({
    width: was.width,
    height: was.height,
    ...(seen ? { x: was.x, y: was.y } : {}),
    minWidth: 380,
    minHeight: 520,
    show: false,
    autoHideMenuBar: true,
    backgroundColor: '#101010',
    title: 'SoulSync',
    icon: ICON,
    webPreferences: {
      preload: PRELOAD,
      session,
      sandbox: true,
      contextIsolation: true,
      nodeIntegration: false,
      // a hidden window has to notice that a song is over
      backgroundThrottling: false,
    },
  });
  if (was.full) made.maximize();
  if (!hidden) made.once('ready-to-show', () => made.show());
  openings(made.webContents, () => originOf(base));
  stays(made.webContents, () => originOf(base));
  keys(made);
  const remember = () => {
    if (made.isDestroyed() || made.isMinimized() || made.isFullScreen()) return;
    store.change({ window: { ...made.getNormalBounds(), full: made.isMaximized() } });
  };
  let soon: NodeJS.Timeout | undefined;
  for (const what of ['resize', 'move'] as const)
    made.on(what as 'resize', () => {
      clearTimeout(soon);
      soon = setTimeout(remember, 600);
    });
  made.on('close', (event) => {
    if (quitting.now || !store.value.closeToTray || !tray.there) return;
    event.preventDefault();
    made.hide();
    if (told || !Notification.isSupported()) return;
    told = true;
    new Notification({ title: 'SoulSync is still here', body: 'It goes on beside the clock. Quit it from its icon there.', icon: ICON, silent: true }).show();
  });
  made.on('closed', () => {
    window = null;
    if (process.platform !== 'darwin') app.quit();
  });
  made.webContents.on('did-fail-load', (_event, code, _words, url, main) => {
    // -3: another page took over
    if (!main || code === -3 || url.startsWith('file:') || !base) return;
    void again(true);
  });
  made.webContents.on('did-navigate', (_event, url, status) => {
    if (originOf(url) !== originOf(base)) return;
    if (status >= 200 && status < 400) fails = 0;
    void learnKey();
  });
  const place = (url: string) => {
    if (!base || !url.startsWith(base)) return;
    const page = url.slice(base.length).split('#')[0] || '/';
    if (/^\/(player|dashboard|library|discover|search|video|games|audiobooks|sync)/.test(page)) store.change({ page });
  };
  made.webContents.on('did-navigate-in-page', (_event, url, main) => main && place(url));
  made.webContents.on('page-title-updated', (event) => event.preventDefault());
  return made;
}

function show() {
  if (!window) {
    window = makeWindow(false);
    void go();
    return;
  }
  if (window.isMinimized()) window.restore();
  window.show();
  window.focus();
}

function showStart(next: typeof start) {
  start = next;
  if (next.view !== 'busy') base = '';
  tray.drop();
  heard(null);
  tell();
  if (!window || window.webContents.getURL().startsWith('file:')) return;
  void window.loadFile(START).catch(() => undefined);
}

// ── which server ────────────────────────────────────────────────────────

/** open what was open last, or ask */
async function go() {
  const { current } = store.value;
  if (!current) {
    start = { view: 'choose', words: '' };
    await window?.loadFile(START).catch(() => undefined);
    return;
  }
  if (current === HERE) return runHere();
  await openServer(current);
}

async function openServer(id: string) {
  const server = store.server(id);
  if (!server || !window) return showStart({ view: 'choose', words: '' });
  work?.abort();
  const mine = (work = new AbortController());
  showStart({ view: 'busy', words: `Looking for ${server.name}` });
  const found = await reach(server, ask);
  if (mine.signal.aborted) return;
  if (!found) {
    const host = new URL(server.home).hostname;
    const print = certificates.unknown.get(host);
    return showStart(
      print
        ? { view: 'failed', words: `${server.name} has another certificate now.`, cert: { host, print } }
        : { view: 'failed', words: server.away ? `${server.name} doesn't answer, not at home and not at its other address.` : `${server.name} doesn't answer. Is it on, and are you on the same network?` },
    );
  }
  store.change({ current: id });
  await load(found);
}

async function load(at: string) {
  base = at;
  heard(null);
  tray.drop();
  tell();
  await window?.loadURL(at + store.value.page).catch(() => undefined);
}

/** the page didn't load, or the computer woke up somewhere else */
async function again(failed = false) {
  const id = store.value.current;
  if (!id || !base) return;
  if (failed && ++fails > 4) {
    fails = 0;
    return showStart({ view: 'failed', words: "SoulSync answers, but its page doesn't open. Try again in a moment." });
  }
  if (failed) await new Promise((ok) => setTimeout(ok, 800 * fails));
  if (id === HERE) {
    if (failed && base) await load(base);
    return;
  }
  const server = store.server(id);
  if (!server || !base) return;
  const found = await reach(server, ask);
  if (!found) return openServer(id);
  if (failed || found !== base) await load(found);
}

/** the server's public key, once somebody is signed in: with it another
 *  address is only taken when this very server answers there */
async function learnKey() {
  const server = store.server();
  if (!server || server.key || !base) return;
  const at = base;
  try {
    const res = await session.fetch(`${at}/api/health/bootstrap`, { headers: { Accept: 'application/json' } });
    const key = ((await res.json()) as { server?: { key?: unknown } })?.server?.key;
    if (typeof key !== 'string' || fingerprintOf(key) !== server.id) return;
    const look = await find(at, ask);
    store.keep({ ...server, key, away: server.away || (look.ok && look.away !== server.home ? look.away : undefined) || undefined });
  } catch {
    // not signed in yet, or an older server
  }
}

async function addServer(typed: string, trust = false): Promise<{ ok: boolean; words: string; cert?: { host: string; print: string } }> {
  if (trust) {
    const [host, print] = typed.split('\n');
    if (host && print && certificates.unknown.get(host) === print) store.change({ certs: { ...store.value.certs, [host]: print } });
    // a refused certificate is remembered for a while
    await session.clearHostResolverCache();
    await session.closeAllConnections();
    return { ok: true, words: '' };
  }
  const look = await find(typed, ask);
  if (!look.ok) {
    const host = look.base ? new URL(look.base).hostname : '';
    const print = certificates.unknown.get(host);
    if (look.code === 'cert' && print)
      return { ok: false, words: `${host} has a certificate nobody vouches for. That's normal for one you made yourself.`, cert: { host, print } };
    if (look.code === 'gate' && look.base) {
      // something else asks for a sign-in first: it's shown, like in a browser
      return enter({ id: `gate-${host}`, name: host, home: look.base });
    }
    return {
      ok: false,
      words: {
        empty: 'Type the address you open SoulSync with, like 192.168.1.20:8008.',
        nobody: 'Nothing answers there. Check the address, and that SoulSync is running.',
        other: "Something answers there, but it isn't SoulSync, or it's older than 3.7.4.",
        cert: "The secure connection didn't work. Try the address with http:// if it's at home.",
        gate: '',
      }[look.code],
    };
  }
  const known = store.server(look.id);
  const away = look.away && look.away !== look.base ? look.away : undefined;
  return enter({ ...known, id: look.id, name: known?.name ?? new URL(look.base).hostname, home: look.base, away: known?.away ?? away });
}

async function enter(server: Server) {
  store.keep(server);
  store.change({ current: server.id });
  // a plain http address gets its rights when the app starts
  if (server.home.startsWith('http://') && !plain.includes(originOf(server.home)) && app.isPackaged) {
    app.relaunch();
    app.exit(0);
    return { ok: true, words: '' };
  }
  void openServer(server.id);
  return { ok: true, words: '' };
}

// ── the server on this computer ─────────────────────────────────────────

async function runHere() {
  const what = bundle();
  if (!what || !window) return showStart({ view: 'failed', words: "This copy of the app can't run a server itself. Open the one you have." });
  work?.abort();
  const mine = (work = new AbortController());
  const said = (words: string, share?: number, detail?: string) => showStart({ view: 'busy', words, share, detail });
  try {
    said('Getting ready');
    let last = -1;
    const places = await serverPlaces(
      what,
      programs(),
      (at) => {
        const percent = Math.floor((at.done / at.all) * 100);
        if (at.what === 'download' && percent === last) return;
        last = percent;
        if (at.what === 'unpack') said('Unpacking');
        else said(`Downloading SoulSync ${what.version}`, at.done / at.all, `${Math.round(at.done / 1e6)} of ${Math.round(at.all / 1e6)} MB`);
      },
      mine.signal,
    );
    if (mine.signal.aborted) return;
    said('Starting SoulSync', undefined, 'The first start takes a minute.');
    const folders: Folders = { ...places, data: dataFolder(), music: musicFolder() };
    const { port } = await here.start(folders, store.value.here.port, store.value.here.share, mine.signal);
    if (mine.signal.aborted) return;
    store.change({ current: HERE, here: { ...store.value.here, on: true, port } });
    dropOthers(what, programs());
    await load(here.base);
    // the screensaver's art and the help's pictures. what doesn't come now is
    // asked for again at the next start
    fetchPictures(what, programs(), mine.signal).catch((err: unknown) => console.log('pictures:', err));
  } catch (err) {
    if (mine.signal.aborted) return;
    await here.stop(3000);
    showStart({ view: 'failed', words: "SoulSync didn't start on this computer.", detail: err instanceof Error ? err.message : String(err) });
  }
}

// ── what the pages get to know ──────────────────────────────────────────

function state() {
  const { value } = store;
  const what = bundle();
  return {
    version: app.getVersion(),
    platform: process.platform,
    current: value.current,
    servers: value.servers.map(({ id, name, home, away }) => ({ id, name, home, away: away ?? '' })),
    here: {
      possible: !!what,
      size: what ? toFetch(what, programs()) : 0,
      later: what ? toFetchLater(what, programs()) : 0,
      on: value.here.on,
      share: value.here.share,
      address: value.here.share && here.running ? lanAddress(value.here.port) : null,
      data: dataFolder(),
    },
    closeToTray: value.closeToTray,
    openAtLogin: value.openAtLogin,
    discord: { on: value.discord, there: !!discordLink?.status.there },
    update: updates.now,
    start,
  };
}

function tell() {
  window?.webContents.send('state', state());
}

function heard(song: Song | null) {
  tray.say(song);
  if (window && !window.isDestroyed()) {
    taskbar(window, song, press);
    window.setTitle(song?.playing ? `${song.title}${song.artist ? ` · ${song.artist}` : ''}` : 'SoulSync');
  }
}

function press(action: string, seek?: number) {
  window?.webContents.send('press', { action, seek });
}

function atLogin(on: boolean) {
  if (process.platform !== 'linux') {
    app.setLoginItemSettings({ openAtLogin: on, args: ['--hidden'], openAsHidden: true } as Electron.Settings);
    return;
  }
  const folder = join(process.env.XDG_CONFIG_HOME || join(homedir(), '.config'), 'autostart');
  const file = join(folder, 'soulsync.desktop');
  if (!on) return rmSync(file, { force: true });
  mkdirSync(folder, { recursive: true });
  const program = process.env.APPIMAGE || process.execPath;
  writeFileSync(file, `[Desktop Entry]\nType=Application\nName=SoulSync\nExec="${program}" --hidden\nTerminal=false\n`);
}

let asked = 0;

/** whose status it is: whoever is signed in here, if it's on for them. somebody
 *  else may sign in any time, so it's asked again every minute */
async function askDiscord() {
  if (!base || !store.value.discord) return;
  asked = Date.now();
  try {
    const res = await session.fetch(`${base}/api/player/discord/link`, { signal: AbortSignal.timeout(8000) });
    if (res.ok) await watchDiscord(await res.json());
    else if ([401, 403, 404].includes(res.status)) await watchDiscord(null);
  } catch {
    // away for a moment
  }
}

async function watchDiscord(value: unknown) {
  const { path, app: id } = (value ?? {}) as { path?: unknown; app?: unknown };
  const url = typeof path === 'string' && path.startsWith('/api/player/discord/link/') && base ? base + path : '';
  if (discordLink?.url === url) return;
  await discordLink?.status.clear();
  discordLink = url && /^\d{17,20}$/.test(String(id)) ? { url, status: new Status(new Discord(String(id))) } : null;
}

async function tickDiscord() {
  if (Date.now() - asked > 60_000) await askDiscord();
  const link = discordLink;
  if (!link) return;
  if (!store.value.discord) return link.status.clear();
  try {
    const res = await session.fetch(link.url, { signal: AbortSignal.timeout(4000) });
    if (res.status === 404) return watchDiscord(null);
    const said = (await res.json()) as { song?: DiscordSong | null; playing?: DiscordSong | null } & DiscordSong;
    await link.status.tick(said.song ?? said.playing ?? (said.title ? said : null));
  } catch {
    // the server is busy or away: the profile keeps what it has for now
  }
}

// ── asked by a page ─────────────────────────────────────────────────────

type Answer = (value: unknown, from: number) => unknown;

/** only the app's own start page */
const FROM_START: Record<string, Answer> = {
  find: (typed) => addServer(String(typed ?? '')),
  trust: (what) => addServer(String(what ?? ''), true),
  open: (id) => void openServer(String(id)),
  here: () => void runHere(),
  back: () => {
    work?.abort();
    void here.stop(3000);
    showStart({ view: 'choose', words: '' });
  },
  again: () => void go(),
};

const FROM_BOTH: Record<string, Answer> = {
  state: () => state(),
  forget: (id) => {
    if (id !== store.value.current) store.forget(String(id));
    tell();
  },
  folder: (which) => {
    const at = which === 'log' ? join(dataFolder(), 'logs') : dataFolder();
    if (existsSync(at)) void shell.openPath(at);
  },
};

/** the server that's open */
const FROM_SERVER: Record<string, Answer> = {
  song: () => tray.now,
  press: (value) => {
    const { action, seek } = (value ?? {}) as { action?: unknown; seek?: unknown };
    press(String(action), typeof seek === 'number' ? seek : undefined);
  },
  mini: (value, from) => {
    if (!tray.isMini(from)) return;
    const { height, close } = (value ?? {}) as { height?: unknown; close?: unknown };
    tray.arrived();
    if (close) tray.hide();
    else tray.size(Number(height));
  },
  play: (value, from) => {
    if (tray.isMini(from)) window?.webContents.send('ask', value);
  },
  queue: (value, from) => {
    if (from === window?.webContents.id) tray.next(value);
  },
  show: () => show(),
  choose: () => {
    store.change({ current: null });
    if (here.running) void here.stop();
    showStart({ view: 'choose', words: '' });
  },
  open: (id) => void openServer(String(id)),
  address: (value) => {
    // home and away of one server, from the settings
    const { id, name, home, away } = (value ?? {}) as Record<string, unknown>;
    const server = store.server(String(id));
    if (!server) return false;
    const tidy = (text: unknown, was: string) => (/^https?:\/\/[^\s/]+/.test(String(text ?? '')) ? String(text).replace(/\/+$/, '') : was);
    store.keep({ ...server, name: String(name || server.name).slice(0, 60), home: tidy(home, server.home), away: away === '' ? undefined : tidy(away, server.away ?? '') || undefined });
    tell();
    return true;
  },
  set: (value) => {
    const it = (value ?? {}) as Record<string, unknown>;
    if (typeof it.closeToTray === 'boolean') store.change({ closeToTray: it.closeToTray });
    if (typeof it.discord === 'boolean') {
      store.change({ discord: it.discord });
      void askDiscord();
    }
    if (typeof it.openAtLogin === 'boolean') {
      store.change({ openAtLogin: it.openAtLogin });
      atLogin(it.openAtLogin);
    }
    if (typeof it.share === 'boolean' && store.value.current === HERE && it.share !== store.value.here.share) {
      store.change({ here: { ...store.value.here, share: it.share } });
      // the port has to be opened anew
      void runHere();
    }
    tell();
  },
  /** it was turned on or off in the player */
  discord: () => askDiscord(),
  look: () => updates.look(true),
  update: () => updates.get(),
  install: () => updates.install(),
};

function listen() {
  ipcMain.handle('app', (event, name: string, value: unknown) => {
    const url = event.senderFrame?.url ?? '';
    const starts = url.startsWith('file:');
    if (!starts && (!base || originOf(url) !== originOf(base))) return undefined;
    const answers = starts ? FROM_START : FROM_SERVER;
    const answer = Object.hasOwn(answers, name) ? answers[name] : Object.hasOwn(FROM_BOTH, name) ? FROM_BOTH[name] : undefined;
    return answer?.(value, event.sender.id);
  });
  ipcMain.on('song', (event, song: Song | null) => {
    if (event.sender !== window?.webContents || !base || originOf(event.senderFrame?.url ?? '') !== originOf(base)) return;
    const good = song && typeof song === 'object' && typeof song.title === 'string' && Array.isArray(song.can);
    heard(good ? song : null);
  });
}

function menu() {
  if (process.platform !== 'darwin') return Menu.setApplicationMenu(null);
  // a mac without one can't copy and paste
  Menu.setApplicationMenu(Menu.buildFromTemplate([{ role: 'appMenu' }, { role: 'editMenu' }, { role: 'viewMenu' }, { role: 'windowMenu' }]));
}

// ── on and off ──────────────────────────────────────────────────────────

if (!app.requestSingleInstanceLock()) app.quit();
else {
  app.on('second-instance', () => show());
  app.on('activate', () => show());
  app.on('window-all-closed', () => undefined);

  let ended = false;
  app.on('will-quit', (event) => {
    if (ended) return;
    event.preventDefault();
    tray.end();
    // the server puts its things away before the app is gone
    void Promise.all([here.stop(), discordLink?.status.clear()]).finally(() => {
      ended = true;
      // not from within this event: without a server here there's nothing to
      // wait for, electron still held the first quit and ignored this one. the
      // window was gone and the program stayed
      setTimeout(() => app.quit(), 0);
    });
  });

  void app.whenReady().then(async () => {
    session = sessions.fromPartition('persist:soulsync');
    certificates.watch(session);
    permissions(session, () => originOf(base));
    menu();
    listen();
    tray.start();
    const hidden = process.argv.includes('--hidden') && store.value.current !== null;
    window = makeWindow(hidden);
    setInterval(() => void tickDiscord(), 5000);
    setInterval(() => void updates.look(), 6 * 3600_000);
    setTimeout(() => void updates.look(), 20_000);
    powerMonitor.on('resume', () => setTimeout(() => void again(), 4000));
    await go();
    if (process.env.SOULSYNC_DESKTOP_SMOKE) {
      const { smoke } = await import('./smoke.js');
      await smoke({ window: () => window, state, press, tray, call: (name, value) => (FROM_START[name] ?? FROM_SERVER[name])?.(value, 0) });
    }
  });
}
