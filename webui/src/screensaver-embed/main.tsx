/**
 * The screensaver alone, full screen, for the apps (/player/screensaver-embed).
 *
 * The Android app shows this page in a web view when it's been quiet a
 * while: the scenes, their art and any new scene all come from this server,
 * drawn by the same renderer as the web player. The app passes the scene
 * and sound in the address (?scene=city&audio=1); anything that closes the
 * saver here (its X, a click on the scene) tells the app through its
 * bridge (window.SoulSyncHost.close), and a scene picked on the strip is
 * handed back (window.SoulSyncHost.prefs) so the app remembers it.
 */
import '@vitejs/plugin-react/preamble';
import { useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';

import { ScreensaverOverlay } from '@/routes/player/-ui/screensaver/overlay';
import {
  openScreensaver,
  type ScreensaverPrefs,
  useScreensaverOpen,
} from '@/routes/player/-ui/screensaver/store';

interface Host {
  close?: () => void;
  prefs?: (json: string) => void;
}

const host = (): Host | undefined => (window as unknown as { SoulSyncHost?: Host }).SoulSyncHost;

// the player's own sizing and surfaces, without the whole player's sheets
const THEME: Record<string, string> = {
  '--u': '1rem',
  '--pl-bg': 'black',
  '--pl-text': 'white',
  '--pl-line': 'rgba(255, 255, 255, 0.08)',
  '--pl-panel-solid': 'rgba(18, 20, 28, 0.92)',
  '--elev-a05': 'rgba(255, 255, 255, 0.05)',
  '--elev-a10': 'rgba(255, 255, 255, 0.10)',
  '--radius-pill': '999px',
  '--z-modal': '10000',
};

function readQuery(): ScreensaverPrefs {
  const q = new URLSearchParams(window.location.search);
  return {
    sceneId: q.get('scene') || null,
    idleMinutes: Number(q.get('idle') || 5),
    audio: q.get('audio') === '1',
  };
}

function Embed() {
  const open = useScreensaverOpen();
  const [prefs, setPrefs] = useState<ScreensaverPrefs>(readQuery);
  const [started, setStarted] = useState(false);
  useEffect(() => {
    setStarted(openScreensaver());
  }, []);
  useEffect(() => {
    if (started && !open) host()?.close?.();
  }, [open, started]);
  if (!open) return null;
  return (
    <ScreensaverOverlay
      prefs={prefs}
      onPrefs={(patch) => {
        const next = { ...prefs, ...patch };
        setPrefs(next);
        host()?.prefs?.(JSON.stringify(next));
      }}
    />
  );
}

for (const [k, v] of Object.entries(THEME)) document.documentElement.style.setProperty(k, v);
document.body.style.margin = '0';
document.body.style.background = 'black';
document.body.style.overflow = 'hidden';
const root =
  document.getElementById('screensaver-root') ??
  document.body.appendChild(document.createElement('div'));
createRoot(root).render(<Embed />);
