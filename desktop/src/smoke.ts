// github starts the real app with this, on windows, a mac and linux: a server
// on this computer comes up, the player opens, the song gets through, and
// nothing is left when it quits. only with SOULSYNC_DESKTOP_SMOKE=<folder>.
import { type BrowserWindow, app } from 'electron';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

import type { TrayPlayer } from './tray';

interface Parts {
  window(): BrowserWindow | null;
  state(): { start: { view: string; words: string; detail?: string }; here: { on: boolean } };
  press(action: string): void;
  tray: TrayPlayer;
  call(name: string, value?: unknown): unknown;
}

// words somebody can read in there. innerText alone counts a page that lies
// under a rule hiding it: this said "drawn" to a logo that never went away
const readable = (where: string, letters = 40) => `(() => {
  const seen = { opacityProperty: true, visibilityProperty: true, contentVisibilityAuto: true };
  return [...document.querySelectorAll('${where} :is(h1, h2, h3, p, button, a)')]
    .filter((el) => el.checkVisibility(seen)).map((el) => el.innerText.trim()).join(' ').length > ${letters};
})()`;

const wait = (ms: number) => new Promise<void>((ok) => setTimeout(ok, ms));

export async function smoke(parts: Parts) {
  const folder = process.env.SOULSYNC_DESKTOP_SMOKE as string;
  mkdirSync(folder, { recursive: true });
  const lines: string[] = [];
  const note = (text: string) => {
    lines.push(`${(process.uptime()).toFixed(1)}s ${text}`);
    writeFileSync(join(folder, 'log.txt'), `${lines.join('\n')}\n`);
    console.log(lines.at(-1));
  };
  const shot = async (name: string, from = parts.window()) => {
    if (from) writeFileSync(join(folder, `${name}.png`), (await from.webContents.capturePage()).toPNG());
  };
  const until = async (what: string, there: () => unknown, seconds: number) => {
    const end = Date.now() + seconds * 1000;
    while (Date.now() < end) {
      if (await there()) return note(what);
      await wait(300);
    }
    throw new Error(`waited ${seconds}s for: ${what}`);
  };
  const run = (code: string) => parts.window()?.webContents.executeJavaScript(code, true);
  let failed = '';
  // the other start: no server on this computer, and it still has to quit
  if (process.env.SOULSYNC_DESKTOP_SMOKE_QUIT) {
    await wait(3000);
    note('quits');
    return app.quit();
  }
  try {
    await wait(1500);
    note(`start page: ${parts.state().start.view}`);
    await shot('1-start');
    parts.call('here');
    await wait(1200);
    await shot('2-busy');
    await until('the server is up', () => {
      const { view, words, detail } = parts.state().start;
      if (view === 'failed') throw new Error(`${words} ${detail ?? ''}`);
      return parts.window()?.webContents.getURL().startsWith('http://127.0.0.1:');
    }, 420);
    // a new server's first page is its setup, and the player comes after it
    await until('the setup is there to see', () => run(readable('[data-onboarding-step]')), 90);
    await wait(1500);
    await shot('3-setup');
    await run('window.closeSetupWizard()');
    // a new server has the admin and a guest. picking one loads the page again,
    // and the setup stays put off
    await until('who is here', () => run(readable('#profile-picker-overlay', 15)), 60);
    await run(`document.querySelector('#profile-picker-overlay .pf-tile').click()`);
    await until('the player is there to see', () => run(readable('[data-player-root]')), 90);
    await wait(9000);
    await shot('3-first-page');
    note(`page: ${await run('location.pathname')} "${await run('document.title')}"`);
    note(`secure: ${await run('isSecureContext')}, bridge: ${await run('typeof window.soulsyncDesktop?.call')}`);
    for (const type of ['audio/flac', 'audio/mp4; codecs="mp4a.40.2"', 'audio/mp4; codecs="ec-3"', 'video/mp4; codecs="avc1.640028"', 'video/mp4; codecs="hvc1.1.6.L120.90"', 'video/mp4; codecs="av01.0.08M.08"'])
      note(`plays ${type}: ${(await run(`document.createElement('video').canPlayType(${JSON.stringify(type)})`)) || 'no'}`);
    // they come after the start, into folders that were empty until then
    await until('the pictures are there', () => run(`fetch('/static/screensaver/journey.json').then((r) => r.ok)`), 120);
    // a second of silence, said to be a song: the way a real one goes
    await run(`(async () => {
      const rate = 8000, n = rate * 20, v = new DataView(new ArrayBuffer(44 + n));
      const s = (at, t) => [...t].forEach((c, i) => v.setUint8(at + i, c.charCodeAt(0)));
      s(0, 'RIFF'); v.setUint32(4, 36 + n, true); s(8, 'WAVEfmt '); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
      v.setUint32(24, rate, true); v.setUint32(28, rate, true); v.setUint16(32, 1, true); v.setUint16(34, 8, true); s(36, 'data'); v.setUint32(40, n, true);
      for (let i = 0; i < n; i++) v.setUint8(44 + i, 128);
      const a = (window.__smoke = new Audio(URL.createObjectURL(new Blob([v.buffer], { type: 'audio/wav' }))));
      navigator.mediaSession.metadata = new MediaMetadata({ title: 'Smoke', artist: 'The Testers', album: 'One' });
      navigator.mediaSession.setActionHandler('pause', () => a.pause());
      navigator.mediaSession.setActionHandler('play', () => a.play());
      navigator.mediaSession.setActionHandler('nexttrack', () => { navigator.mediaSession.metadata = new MediaMetadata({ title: 'Second', artist: 'The Testers', album: 'One' }); });
      await a.play();
    })()`);
    await until('the song is known', () => parts.tray.now?.title === 'Smoke' && parts.tray.now.playing, 10);
    parts.press('toggle');
    await until('pause gets through', () => parts.tray.now?.playing === false, 10);
    parts.press('nexttrack');
    await until('next gets through', () => parts.tray.now?.title === 'Second', 10);
    // the mini player beside the clock: its page comes from the server
    parts.tray.open();
    await until('the mini player is there', () => parts.tray.shown, 20);
    await wait(1200);
    await shot('4-mini', parts.tray.shown);
    parts.window()?.close();
    await wait(500);
    note(`closed to the tray: ${parts.window() !== null && !parts.window()?.isVisible()}`);
  } catch (err) {
    failed = err instanceof Error ? err.message : String(err);
    note(`FAILED: ${failed}`);
    await shot('failed').catch(() => undefined);
  }
  writeFileSync(join(folder, failed ? 'failed.txt' : 'ok.txt'), failed || 'ok');
  app.quit();
}
