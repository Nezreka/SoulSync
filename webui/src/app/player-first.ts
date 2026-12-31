import type { AnyRouter } from '@tanstack/react-router';

import { waitForShellContext } from '@/platform/shell/bridge';

/**
 * opening /player: the server knows who it is and that nothing comes before
 * it (setup, a sign-in, a pin), so index.html starts the app right away. the
 * manager lies underneath with some forty scripts of its own. they wait until
 * the player has what it shows, or until somebody goes back to the manager
 * (static/page-ready.js).
 */
export function playerComesFirst(): boolean {
  return (
    window.SOULSYNC_PLAYER_FIRST === true &&
    Boolean(window.SOULSYNC_BOOT_PROFILE) &&
    window.SoulSyncManagerScripts?.held() === true
  );
}

/** the page's calls go out now, judged by the profile it was sent for. init.js
 *  says the same once it has asked */
export function openTheGate(): void {
  window.SoulSyncProfileGate?.setProfile(window.SOULSYNC_BOOT_PROFILE ?? null);
  window.SoulSyncProfileGate?.open();
}

/** once the page's markup and the manager's scripts are all there: right away
 *  when they are */
export function onceParsed(run: () => void): void {
  if (window.SoulSyncManagerScripts?.held()) return window.SoulSyncManagerScripts.before(run);
  if (document.readyState !== 'loading') return run();
  document.addEventListener('readystatechange', run, { once: true });
}

/** the element, as soon as the browser has read that far down the page */
export function whenThere(id: string): Promise<void> {
  return new Promise((resolve) => {
    const look = () => {
      if (document.getElementById(id) || document.readyState !== 'loading') resolve();
      else setTimeout(look, 16);
    };
    look();
  });
}

/** the player began with what the page said about the profile. when the manager
 *  has caught up, its own answer (the name, the picture) takes over */
export async function catchUp(router: AnyRouter): Promise<void> {
  await window.SoulSyncManagerScripts?.here();
  await waitForShellContext();
  await router.invalidate();
}
