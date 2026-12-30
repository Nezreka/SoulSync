/**
 * The manager rests while the player lies over it.
 *
 * The player is one layer on top of everything, and the manager stays in the
 * page under it: its menu, its badges, its clocks. Nobody sees any of that
 * then, so it stops asking, drawing and listening until it's back.
 *
 * index.html marks a /player load before the first paint and the player's
 * shell takes the mark away again when it closes. This only watches that
 * mark: there's one answer to "is it covered", whoever opened the player.
 */

export const MANAGER_COVERED_EVENT = 'ss:manager-covered';
const MARK = 'ss-player-boot';

export function managerCovered(): boolean {
  return document.documentElement.classList.contains(MARK);
}

/** nobody sees the manager: the player is over it, or the tab is in the back */
export function managerRests(): boolean {
  return document.hidden || managerCovered();
}

/** run once each time the manager is back on screen */
export function whenManagerIsBack(catchUp: () => void): () => void {
  const heard = (e: Event) => {
    if (!(e as CustomEvent<boolean>).detail) catchUp();
  };
  window.addEventListener(MANAGER_COVERED_EVENT, heard);
  return () => window.removeEventListener(MANAGER_COVERED_EVENT, heard);
}

export function installManagerRest(): () => void {
  let before = managerCovered();
  // <html> carries plenty of other classes: only the mark counts
  const watch = new MutationObserver(() => {
    const now = managerCovered();
    if (now === before) return;
    before = now;
    window.dispatchEvent(new CustomEvent(MANAGER_COVERED_EVENT, { detail: now }));
  });
  watch.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
  return () => watch.disconnect();
}
