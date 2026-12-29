import type { AnyRouter } from '@tanstack/react-router';

import { waitForShellContext } from '@/platform/shell/bridge';

/**
 * opening /player: the server knows who it is and that nothing comes before
 * it (setup, a sign-in, a pin), so index.html starts the app right away. the
 * manager lies underneath with some seventy scripts of its own, and the player
 * used to wait for the last of them. now they come in behind it, for the way
 * back to the manager.
 */
export function playerComesFirst(): boolean {
  return (
    window.SOULSYNC_PLAYER_FIRST === true &&
    Boolean(window.SOULSYNC_BOOT_PROFILE) &&
    document.readyState === 'loading'
  );
}

/** the page's calls go out now, judged by the profile it was sent for. init.js
 *  says the same once it has asked */
export function openTheGate(): void {
  window.SoulSyncProfileGate?.setProfile(window.SOULSYNC_BOOT_PROFILE ?? null);
  window.SoulSyncProfileGate?.open();
}

/** once the page's markup is all there: right away when it is */
export function onceParsed(run: () => void): void {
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
  await waitForShellContext();
  await router.invalidate();
}
