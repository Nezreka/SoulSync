// the icon beside the clock: what's on, its buttons, and the mini player.
import { BrowserWindow, Menu, type Session, Tray, type WebContents, app, nativeImage, screen } from 'electron';
import { join } from 'node:path';

export interface Song {
  title: string;
  artist: string;
  album: string;
  art: string;
  playing: boolean;
  position: number;
  duration: number;
  rate: number;
  at: number;
  can: string[];
}

export interface Hands {
  press(action: string): void;
  show(): void;
  quit(): void;
  /** the address of the mini player, or nothing when no server is open */
  mini(): string;
  preload: string;
  session(): Session;
  /** the page can't go anywhere from there */
  guard(page: WebContents): void;
}

const ART = join(__dirname, '..', '..', 'assets');
const WIDTH = 380;

const short = (text: string, most = 48) => (text.length > most ? `${text.slice(0, most - 1).trimEnd()}…` : text);

export class TrayPlayer {
  private tray: Tray | null = null;
  private window: BrowserWindow | null = null;
  private song: Song | null = null;
  private queue: unknown = null;
  private hidden = 0;
  private height = 180;
  /** the page behind the mini player said it is one: an older server has none */
  private ready = false;

  constructor(private readonly hands: Hands) {}

  start() {
    const file = process.platform === 'darwin' ? 'trayTemplate.png' : 'tray.png';
    this.tray = new Tray(nativeImage.createFromPath(join(ART, file)));
    this.tray.setToolTip('SoulSync');
    this.tray.on('click', () => this.toggle());
    this.tray.on('right-click', () => this.tray?.popUpContextMenu(this.menu()));
    // a linux desktop shows a menu or nothing at all
    if (process.platform === 'linux') this.tray.setContextMenu(this.menu());
  }

  /** the mini player's window, once its page said that it is one */
  get shown() {
    return this.ready ? this.window : null;
  }

  get there() {
    return !!this.tray && !this.tray.isDestroyed();
  }

  private menu() {
    const song = this.song;
    const can = (action: string) => !!song && song.can.includes(action);
    return Menu.buildFromTemplate([
      ...(song
        ? [{ label: short(song.artist ? `${song.title} · ${song.artist}` : song.title), enabled: false }, { type: 'separator' as const }]
        : []),
      { label: song?.playing ? 'Pause' : 'Play', enabled: !!song, click: () => this.hands.press('toggle') },
      { label: 'Next', enabled: can('nexttrack'), click: () => this.hands.press('nexttrack') },
      { label: 'Previous', enabled: can('previoustrack'), click: () => this.hands.press('previoustrack') },
      { type: 'separator' },
      { label: 'Mini player', enabled: !!this.hands.mini(), click: () => this.open() },
      { label: 'Open SoulSync', click: () => this.hands.show() },
      { label: 'Quit SoulSync', click: () => this.hands.quit() },
    ]);
  }

  say(song: Song | null) {
    this.song = song;
    this.tray?.setToolTip(song ? short(song.artist ? `${song.title} · ${song.artist}` : song.title, 60) : 'SoulSync');
    if (process.platform === 'linux') this.tray?.setContextMenu(this.menu());
    this.window?.webContents.send('song', song);
  }

  get now() {
    return this.song;
  }

  isMini(id: number) {
    return this.window?.webContents.id === id;
  }

  arrived() {
    this.ready = true;
  }

  size(height: number) {
    if (!this.window || !Number.isFinite(height)) return;
    this.height = Math.round(Math.min(640, Math.max(120, height)));
    this.place();
  }

  hide() {
    this.window?.hide();
  }

  /** another server: the old page has nothing to say anymore */
  drop() {
    this.window?.destroy();
    this.window = null;
    this.ready = false;
    this.queue = null;
  }

  private toggle() {
    if (this.window?.isVisible()) return this.window.hide();
    // the click that closed it (it lost the focus) doesn't open it again
    if (Date.now() - this.hidden < 300) return;
    this.open();
  }

  open() {
    const page = this.hands.mini();
    if (!page) return this.hands.show();
    if (!this.window) {
      const window = new BrowserWindow({
        width: WIDTH,
        height: this.height,
        show: false,
        frame: false,
        resizable: false,
        maximizable: false,
        minimizable: false,
        fullscreenable: false,
        skipTaskbar: true,
        alwaysOnTop: true,
        backgroundColor: '#141414',
        title: 'SoulSync',
        // the main window's session: it's signed in there
        webPreferences: { preload: this.hands.preload, session: this.hands.session(), sandbox: true, contextIsolation: true, nodeIntegration: false },
      });
      this.window = window;
      this.hands.guard(window.webContents);
      window.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });
      window.on('blur', () => {
        this.hidden = Date.now();
        window.hide();
      });
      window.on('closed', () => {
        if (this.window === window) this.window = null;
      });
      const late = setTimeout(() => {
        if (this.ready || this.window !== window) return;
        this.drop();
        this.hands.show();
      }, 8000);
      window.once('closed', () => clearTimeout(late));
      void window.loadURL(page).catch(() => undefined);
      window.webContents.once('did-finish-load', () => this.window === window && this.appear());
      return;
    }
    this.appear();
  }

  private appear() {
    this.place();
    this.window?.show();
    this.window?.focus();
    this.window?.webContents.send('song', this.song);
    this.window?.webContents.send('queue', this.queue);
  }

  /** what comes next, from the main window */
  next(queue: unknown) {
    this.queue = queue;
    this.window?.webContents.send('queue', queue);
  }

  /** beside the icon, wherever the bar is */
  private place() {
    const window = this.window;
    if (!window) return;
    const icon = this.tray?.getBounds();
    const known = icon && icon.width > 0;
    const spot = known ? { x: icon.x + icon.width / 2, y: icon.y + icon.height / 2 } : screen.getCursorScreenPoint();
    const area = screen.getDisplayNearestPoint({ x: Math.round(spot.x), y: Math.round(spot.y) }).workArea;
    const x = Math.min(Math.max(spot.x - WIDTH / 2, area.x + 8), area.x + area.width - WIDTH - 8);
    const above = spot.y > area.y + area.height / 2;
    const y = above
      ? Math.min(spot.y - this.height - 12, area.y + area.height - this.height - 8)
      : Math.max(spot.y + 14, area.y + 8);
    window.setBounds({ x: Math.round(x), y: Math.round(Math.max(area.y + 8, y)), width: WIDTH, height: this.height });
  }

  end() {
    this.drop();
    this.tray?.destroy();
    this.tray = null;
  }
}

/** previous, play and next under the window's picture in the windows taskbar */
export function taskbar(window: BrowserWindow, song: Song | null, press: (action: string) => void) {
  if (process.platform !== 'win32') return;
  const icon = (name: string) => nativeImage.createFromPath(join(ART, `bar-${name}.png`));
  const button = (name: string, tooltip: string, action: string, on = true) => ({
    icon: icon(name),
    tooltip,
    click: () => press(action),
    ...(on ? {} : { flags: ['disabled' as const] }),
  });
  window.setThumbarButtons(
    song
      ? [
          button('previous', 'Previous', 'previoustrack', song.can.includes('previoustrack')),
          button(song.playing ? 'pause' : 'play', song.playing ? 'Pause' : 'Play', 'toggle'),
          button('next', 'Next', 'nexttrack', song.can.includes('nexttrack')),
        ]
      : [],
  );
}

export const version = () => app.getVersion();
