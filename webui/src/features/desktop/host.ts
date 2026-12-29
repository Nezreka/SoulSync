/**
 * the main window's half of the desktop app's mini player: it hears what to
 * play and says what comes next. whatever is asked for plays in the player
 * app's engine, which plays on in the manager too.
 */

import type { QueryClient } from '@tanstack/react-query';

import { desktop, type DesktopAsk, type DesktopNext, type DesktopQueue } from '@/platform/desktop';
import { upcoming } from '@/routes/player/-engine/queue';
import { artistItems, songItems } from '@/routes/player/-lib/play-items';
import { artistQueue } from '@/routes/player/-player.api';
import { fetchAlbumQueue } from '@/routes/player/-ui/playback/album-queue';
import { getEngine, playItems } from '@/routes/player/-ui/playback/use-player';

import { onSides } from '../playback/one-at-a-time';

/** as many as the mini player has room for */
const NEXT = 8;
const COLOURS = ['--accent-rgb', '--accent-light-rgb', '--accent-neon-rgb', '--on-accent-rgb'];

const absolute = (art?: string | null) => {
  try {
    return art ? new URL(art, window.location.href).href : '';
  } catch {
    return '';
  }
};

async function itemsOf(ask: DesktopAsk, client: QueryClient) {
  if ('song' in ask) return songItems([ask.song as Parameters<typeof songItems>[0][number]]);
  if ('album' in ask) return (await fetchAlbumQueue(client, Number(ask.album))).items;
  if ('artist' in ask) return artistItems((await artistQueue(Number(ask.artist))).rows);
  return [];
}

export async function take(ask: DesktopAsk, client: QueryClient): Promise<void> {
  if ('jump' in ask) {
    if (ask.side === 'manager') window.npQueueJump?.(ask.jump);
    else getEngine().jump(ask.jump);
    return;
  }
  const items = await itemsOf(ask, client).catch(() => []);
  if (!items.length) {
    window.showToast?.("There's nothing of it to play yet", 'info');
    return;
  }
  if (ask.after && getEngine().getState().item) getEngine().playNext(items);
  else playItems(items);
}

/** what the mini player gets to know, apart from the song itself */
export function queueNow(side: DesktopQueue['side'] | null): DesktopQueue {
  let next: DesktopNext[] = [];
  if (side === 'player')
    next = upcoming(getEngine().getState().queue)
      .slice(0, NEXT)
      .map(({ item, index }) => ({
        title: item.title,
        artist: item.subtitle ?? '',
        art: absolute(item.artwork),
        index,
      }));
  else if (side === 'manager')
    next = (window.npQueueNext?.(NEXT) ?? []).map((x) => ({ ...x, art: absolute(x.art) }));
  const root = document.documentElement;
  const style = getComputedStyle(root);
  return {
    side: side ?? 'player',
    next,
    theme: root.dataset.theme ?? 'dark',
    colours: Object.fromEntries(
      COLOURS.map((name) => [name, style.getPropertyValue(name).trim()]).filter(([, v]) => v),
    ),
  };
}

export function installDesktop(client: QueryClient): () => void {
  const app = desktop();
  if (!app?.onAsk) return () => undefined;
  const off = app.onAsk((ask) => void take(ask, client));
  let side: DesktopQueue['side'] | null = null;
  let last = '';
  let soon: number | undefined;
  const say = () => {
    // both players tell about every change, the position too
    if (soon !== undefined) return;
    soon = window.setTimeout(() => {
      soon = undefined;
      const now = queueNow(side);
      const text = JSON.stringify(now);
      if (text !== last) void app.call('queue', now);
      last = text;
    }, 400);
  };
  let engine = () => {};
  const offSides = onSides((now) => {
    side = now;
    if (now === 'player') {
      engine();
      engine = getEngine().subscribe(say);
    }
    say();
  });
  window.addEventListener('soulsync-dock-queue', say);
  // another theme or accent
  const looks = new MutationObserver(say);
  looks.observe(document.documentElement, { attributeFilter: ['data-theme', 'style'] });
  say();
  return () => {
    off();
    offSides();
    engine();
    looks.disconnect();
    window.clearTimeout(soon);
    window.removeEventListener('soulsync-dock-queue', say);
  };
}
