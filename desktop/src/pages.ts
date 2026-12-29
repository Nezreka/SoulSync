// what a page may do in the app: where it can go, what opens in the browser,
// which certificate is good and which devices it may use.
import { type Session, type WebContents, BrowserWindow, app, shell } from 'electron';

const WEB = /^https?:/;
const MAY = new Set([
  'media',
  'fullscreen',
  'notifications',
  'pointerLock',
  'keyboardLock',
  'clipboard-read',
  'clipboard-sanitized-write',
  'speaker-selection',
  'screen-wake-lock',
  'background-sync',
]);

export const originOf = (url: string) => {
  try {
    const it = new URL(url);
    return WEB.test(it.protocol) ? it.origin : '';
  } catch {
    return '';
  }
};

/** a link somebody clicked: the browser they're signed in with has it */
export function outside(url: string) {
  if (/^(https?|mailto):/.test(url)) void shell.openExternal(url).catch(() => undefined);
}

/** a sign-in opens as a small window of its own, everything else outside */
export function openings(page: WebContents, home: () => string) {
  page.setWindowOpenHandler(({ url, features, disposition }) => {
    const small = /\b(width|height)=/.test(features) || disposition === 'new-window';
    const mine = originOf(url) === home();
    if (WEB.test(url) && !small && !mine) {
      outside(url);
      return { action: 'deny' };
    }
    if (!WEB.test(url) && url !== '' && url !== 'about:blank') return { action: 'deny' };
    return {
      action: 'allow',
      overrideBrowserWindowOptions: {
        autoHideMenuBar: true,
        backgroundColor: '#101010',
        ...(small ? {} : { width: 720, height: 820 }),
        // it's a page like in any browser: nothing of the app in it
        webPreferences: { preload: undefined, sandbox: true, contextIsolation: true, nodeIntegration: false },
      },
    };
  });
  page.on('did-create-window', (window) => {
    window.setMenuBarVisibility(false);
    openings(window.webContents, home);
  });
}

/** the main window stays with soulsync. a sign-in page in front of it
 *  (authelia, cloudflare access) sends you there and back by itself */
export function stays(page: WebContents, home: () => string) {
  page.on('will-navigate', (event) => {
    const [from, to] = [originOf(page.getURL()), originOf(event.url)];
    if (event.url.startsWith('file:') || (to && to === home())) return;
    // from a page that isn't soulsync: the sign-in is still going on
    if (to && from && from !== home()) return;
    event.preventDefault();
    outside(event.url);
  });
}

export function permissions(session: Session, home: () => string) {
  const allowed = (origin: string, what: string) => MAY.has(what) && originOf(origin) === home();
  session.setPermissionRequestHandler((page, what, say, details) => say(allowed(details.requestingUrl || page.getURL(), what)));
  session.setPermissionCheckHandler((_page, what, origin) => allowed(origin, what) || (['hid', 'usb'].includes(what) && originOf(origin) === home()));
  // a dualsense's light, triggers and rumble: the page asked for that one kind
  session.setDevicePermissionHandler(({ deviceType, origin }) => (deviceType === 'hid' || deviceType === 'usb') && originOf(origin) === home());
  session.on('select-hid-device', (event, { deviceList }, say) => {
    event.preventDefault();
    say(deviceList[0]?.deviceId);
  });
  session.on('select-usb-device', (event, { deviceList }, say) => {
    event.preventDefault();
    say(deviceList[0]?.deviceId);
  });
}

/** a home server's own certificate, once somebody said yes to it. it's
 *  remembered by its fingerprint: another one is asked about again */
export class Certificates {
  /** the last one that wasn't trusted, by host */
  readonly unknown = new Map<string, string>();

  constructor(private readonly trusted: () => Record<string, string>) {}

  watch(session: Session) {
    session.setCertificateVerifyProc((request, say) => {
      if (request.errorCode === 0) return say(-3);
      if (this.trusted()[request.hostname] === request.certificate.fingerprint) return say(0);
      this.unknown.set(request.hostname, request.certificate.fingerprint);
      return say(-3);
    });
  }
}

/** f5, zoom, back and the page's tools, without a menu bar in the way */
export function keys(window: BrowserWindow) {
  const page = window.webContents;
  window.on('app-command', (event, command) => {
    if (command === 'browser-backward' && page.navigationHistory.canGoBack()) {
      event.preventDefault();
      page.navigationHistory.goBack();
    } else if (command === 'browser-forward' && page.navigationHistory.canGoForward()) {
      event.preventDefault();
      page.navigationHistory.goForward();
    }
  });
  page.on('before-input-event', (event, input) => {
    if (input.type !== 'keyDown') return;
    const ctrl = process.platform === 'darwin' ? input.meta : input.control;
    if (input.key === 'F5' || (ctrl && !input.shift && input.key.toLowerCase() === 'r')) page.reload();
    else if (input.key === 'F12' || (ctrl && input.shift && input.key.toLowerCase() === 'i')) page.toggleDevTools();
    else if (input.key === 'F11') window.setFullScreen(!window.isFullScreen());
    else return;
    event.preventDefault();
  });
}

export const quitting = { now: false };
app.on('before-quit', () => {
  quitting.now = true;
});
