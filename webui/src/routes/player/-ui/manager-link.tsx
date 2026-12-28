/**
 * back to the manager, which is still there under the player: no new page
 * load, so the music goes on. to the page the player was opened from, or the
 * start page. a new tab (ctrl, the middle button) is still a new tab.
 */

import { useRouter, useRouterState } from '@tanstack/react-router';
import { useEffect, useRef, type ComponentProps } from 'react';

import { appURL } from '@/platform/url-base';

const PLAYER = /^\/player(\/|$)/;

/** the manager's page in this tab's history, when the player was opened from one */
let from: number | null = null;

/** which entry of the tab's history this is, as the router counts them */
function entry(): number | null {
  const at = (window.history.state as { __TSR_index?: unknown } | null)?.__TSR_index;
  return typeof at === 'number' ? at : null;
}

/** in the page's root: it has to see the player being opened */
export function useWayBack() {
  const { href, inPlayer } = useRouterState({
    select: (r) => ({ href: r.location.href, inPlayer: PLAYER.test(r.location.pathname) }),
    structuralSharing: true,
  });
  const was = useRef<{ inPlayer: boolean; at: number | null } | null>(null);
  useEffect(() => {
    const at = entry();
    if (!inPlayer) from = null;
    // opened, and not come to with the browser's back or forward
    else if (was.current && !was.current.inPlayer)
      from = was.current.at !== null && at === was.current.at + 1 ? was.current.at : null;
    was.current = { inPlayer, at };
  }, [href, inPlayer]);
}

/** where a load of / would land: the side you were on last has its own */
function home() {
  // static/init.js and video/video-side.js: they mark the page in the sidebar too
  const { side } = document.body.dataset;
  const page = side === 'games' ? 'games' : window.getProfileHomePage?.();
  if (side === 'video' && window.SoulSyncVideo?.openPage)
    window.SoulSyncVideo.openPage('video-dashboard');
  else if (page && window.openProfileHomePage) window.openProfileHomePage(page);
  else window.location.assign(appURL('/'));
}

export function ManagerLink(props: Omit<ComponentProps<'a'>, 'href' | 'onClick'>) {
  const router = useRouter();
  return (
    <a
      {...props}
      href={appURL('/')}
      onClick={(e) => {
        if (e.button || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
        e.preventDefault();
        const at = entry();
        if (from === null || at === null || at <= from) home();
        else router.history.go(from - at);
      }}
    />
  );
}
