/**
 * The number at Social, in all three menus: messages from friends nobody has
 * read yet. Somebody without messages (no MetaSync, turned off, not allowed)
 * is asked about once, and again when the manager comes back on screen.
 */

import { managerRests, whenManagerIsBack } from './manager-rest';
import { whenPageReady } from './when-page-ready';

export const SOCIAL_UNREAD_EVENT = 'ss:social-unread';
export const SOCIAL_BADGE_POLL_MS = 60_000;

let quiet = false;

function show(n: number): void {
  document.querySelectorAll('[data-social-badge]').forEach((badge) => {
    badge.textContent = String(n);
    badge.classList.toggle('hidden', !n);
  });
}

export async function refreshSocialBadge(): Promise<void> {
  try {
    const r = await fetch('/api/social/messages/unread', {
      headers: { Accept: 'application/json' },
    });
    if (!r.ok) {
      quiet = r.status === 401 || r.status === 403 || r.status === 404;
      if (quiet) show(0);
      return;
    }
    const said = (await r.json()) as { on?: boolean; unread?: number };
    quiet = !said.on;
    show(said.unread ?? 0);
  } catch {
    /* the number stays as it was */
  }
}

export function startSocialBadge(): void {
  // the page itself knows first: what's read is off the menu at once
  window.addEventListener(SOCIAL_UNREAD_EVENT, (e) => {
    const n = (e as CustomEvent<number>).detail;
    quiet = false;
    show(Number.isFinite(n) ? n : 0);
  });
  whenPageReady(() => {
    setTimeout(() => {
      if (!managerRests()) void refreshSocialBadge();
    }, 5000);
    setInterval(() => {
      if (!quiet && !managerRests()) void refreshSocialBadge();
    }, SOCIAL_BADGE_POLL_MS);
    whenManagerIsBack(() => void refreshSocialBadge());
  });
}
