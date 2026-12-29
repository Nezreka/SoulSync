// the one thing the page may see of the app. main.ts looks at who asks: only
// the server that's open and the app's own start page get an answer.
import { contextBridge, ipcRenderer } from 'electron';

const heard = (channel: string) => (hear: (value: unknown) => void) => {
  const listener = (_event: unknown, value: unknown) => hear(value);
  ipcRenderer.on(channel, listener);
  return () => void ipcRenderer.removeListener(channel, listener);
};

contextBridge.exposeInMainWorld('soulsyncDesktop', {
  platform: process.platform,
  /** ask the app for something: the names are in main.ts */
  call: (name: string, value?: unknown) => ipcRenderer.invoke('app', String(name), value),
  /** the song in the main window, for the mini player */
  onSong: heard('song'),
  /** a button of the mini player, the tray or the taskbar */
  onPress: heard('press'),
  /** settings, updates and the server on this computer */
  onState: heard('state'),
  /** something to play, asked for in the mini player */
  onAsk: heard('ask'),
  /** what comes next, for the mini player */
  onQueue: heard('queue'),
});

// both players (the manager's and /player) tell the browser what's on and how
// to steer it, so this works on every page, also of an older server
contextBridge.exposeInMainWorld('__soulsyncSong', (song: unknown) => ipcRenderer.send('song', song));
contextBridge.exposeInMainWorld('__soulsyncPress', (hear: (value: unknown) => void) => void heard('press')(hear));

function listenIn() {
  const w = window as unknown as {
    __soulsyncSong(song: unknown): void;
    __soulsyncPress(hear: (value: { action: string; seek?: number }) => void): void;
  };
  const say = w.__soulsyncSong;
  const press = w.__soulsyncPress;
  const session = navigator.mediaSession;
  if (!session || !say || !press) return;
  const does = new Map<string, MediaSessionActionHandler>();
  // /player leaves it to the browser to notice that something plays, and its
  // elements aren't in the page: whatever was started is remembered here
  const started = new Set<HTMLMediaElement>();
  const start = HTMLMediaElement.prototype.play;
  HTMLMediaElement.prototype.play = function play(this: HTMLMediaElement) {
    started.add(this);
    return start.call(this);
  };
  const running = () => {
    if (session.playbackState !== 'none') return session.playbackState === 'playing';
    for (const it of started) {
      if (it.ended || (!it.src && !it.srcObject && !it.currentSrc)) started.delete(it);
      else if (!it.paused && !it.muted) return true;
    }
    return false;
  };
  let place: MediaPositionState | undefined;
  let placed = 0;
  let last = '';
  let ran = false;
  const now = () => {
    const runs = running();
    if (runs !== ran) {
      // stopped or going on: the clock counts from here
      if (place && ran) place = { ...place, position: Math.min(place.duration ?? Infinity, (place.position ?? 0) + ((Date.now() - placed) / 1000) * (place.playbackRate ?? 1)) };
      placed = Date.now();
      ran = runs;
    }
    const about = session.metadata;
    const art = about?.artwork?.at(-1)?.src ?? '';
    const song = about?.title
      ? {
          title: about.title,
          artist: about.artist,
          album: about.album,
          art: /^(https?|data):/.test(art) ? art : '',
          playing: runs,
          position: place?.position ?? 0,
          duration: Number.isFinite(place?.duration) ? place?.duration : 0,
          rate: place?.playbackRate ?? 1,
          at: placed,
          can: [...does.keys()],
        }
      : null;
    const text = JSON.stringify(song);
    if (text !== last) say(song);
    last = text;
  };
  const set = session.setActionHandler.bind(session);
  session.setActionHandler = (action: MediaSessionAction, handler: MediaSessionActionHandler | null) => {
    if (handler) does.set(action, handler);
    else does.delete(action);
    set(action, handler);
  };
  const move = session.setPositionState.bind(session);
  session.setPositionState = (state?: MediaPositionState) => {
    // told every second while it plays: only a jump is news
    const guess = place ? (place.position ?? 0) + ((Date.now() - placed) / 1000) * (running() ? (place.playbackRate ?? 1) : 0) : -1;
    if (!state || !place || state.duration !== place.duration || state.playbackRate !== place.playbackRate || Math.abs((state.position ?? 0) - guess) > 1.5) {
      place = state;
      placed = Date.now();
    }
    move(state);
  };
  setInterval(now, 400);
  press(({ action, seek }) => {
    const wanted = action === 'toggle' ? (running() ? 'pause' : 'play') : action;
    const handler = does.get(wanted);
    try {
      handler?.({ action: wanted as MediaSessionAction, ...(seek === undefined ? {} : { seekTime: seek }) });
    } catch {
      // the page went on to something else
    }
    setTimeout(now, 60);
  });
}

if (/^https?:$/.test(location.protocol)) contextBridge.executeInMainWorld({ func: listenIn });
