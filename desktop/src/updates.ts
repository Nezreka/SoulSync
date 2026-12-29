// a newer app: looked for now and then, fetched when somebody says so.
import { app, net, shell } from 'electron';

export interface Update {
  /** the version that's out, when it's newer than this one */
  version: string;
  state: 'none' | 'looking' | 'there' | 'fetching' | 'ready' | 'failed';
  share: number;
  words: string;
}

const PAGE = 'https://github.com/Nezreka/SoulSync/releases/latest';
const LATEST = 'https://api.github.com/repos/Nezreka/SoulSync/releases/latest';

/** 3.7.10 is newer than 3.7.9 */
export function newer(a: string, b: string): boolean {
  const parts = (v: string) => v.replace(/^v/, '').split(/[.+-]/).slice(0, 3).map((n) => Number.parseInt(n, 10) || 0);
  const [x, y] = [parts(a), parts(b)];
  for (let i = 0; i < 3; i++) if ((x[i] ?? 0) !== (y[i] ?? 0)) return (x[i] ?? 0) > (y[i] ?? 0);
  return false;
}

/** the file of a release that belongs on this computer */
export function fileFor(names: string[], platform = process.platform, arch = process.arch): string | undefined {
  const end = platform === 'win32' ? '.exe' : platform === 'darwin' ? '.dmg' : '.AppImage';
  const mine = names.filter((n) => /^SoulSync-/.test(n) && n.endsWith(end));
  return mine.find((n) => n.includes(arch)) ?? (platform === 'win32' ? mine[0] : undefined);
}

export class Updates {
  now: Update = { version: '', state: 'none', share: 0, words: '' };

  constructor(private readonly changed: () => void) {}

  private say(change: Partial<Update>) {
    this.now = { ...this.now, ...change };
    this.changed();
  }

  /** this copy can put a new one in its own place */
  private get byItself() {
    // a mac only takes that from an app apple has signed
    return app.isPackaged && process.platform !== 'darwin' && (process.platform !== 'linux' || !!process.env.APPIMAGE);
  }

  async look(asked = false) {
    if (['looking', 'fetching', 'ready'].includes(this.now.state)) return;
    this.say({ state: 'looking', words: '' });
    try {
      const res = await net.fetch(LATEST, { headers: { Accept: 'application/vnd.github+json' } });
      if (!res.ok) throw new Error(`GitHub answered ${res.status}`);
      const release = (await res.json()) as { tag_name?: string; assets?: { name: string }[] };
      const version = String(release.tag_name ?? '').replace(/^v/, '');
      const file = fileFor((release.assets ?? []).map((it) => it.name));
      const there = !!version && !!file && newer(version, app.getVersion());
      this.say({ state: there ? 'there' : 'none', version: there ? version : '', words: there || !asked ? '' : 'This is the newest version.' });
    } catch {
      this.say({ state: asked ? 'failed' : 'none', words: asked ? "Couldn't ask GitHub for a new version." : '' });
    }
  }

  async get() {
    if (this.now.state !== 'there' && this.now.state !== 'failed') return;
    if (!this.byItself) {
      void shell.openExternal(PAGE);
      return;
    }
    this.say({ state: 'fetching', share: 0, words: '' });
    try {
      // only loaded when it's needed: it takes a moment
      const { autoUpdater } = (await import('electron-updater')).default;
      autoUpdater.autoDownload = false;
      autoUpdater.autoInstallOnAppQuit = true;
      autoUpdater.logger = null;
      autoUpdater.removeAllListeners('download-progress');
      autoUpdater.on('download-progress', (at) => this.say({ share: at.percent / 100 }));
      const found = await autoUpdater.checkForUpdates();
      if (!found?.isUpdateAvailable) throw new Error('nothing there');
      await autoUpdater.downloadUpdate();
      this.say({ state: 'ready', share: 1 });
    } catch {
      this.say({ state: 'failed', words: "The new version couldn't be fetched. Try again, or get it from GitHub." });
    }
  }

  async install() {
    if (this.now.state !== 'ready') return;
    const { autoUpdater } = (await import('electron-updater')).default;
    autoUpdater.quitAndInstall(true, true);
  }
}
