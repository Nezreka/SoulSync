/**
 * What "Install" and "Add to Home Screen" make of this page. The manager's
 * icon opens the manager; installed from the player it's the player that
 * opens, as an app of its own (static/player-manifest.json).
 */

const MANAGER = 'manifest.json';
const PLAYER = 'player-manifest.json';

/** the player is on screen: install that. answers with the way back */
export function installAsPlayer(): () => void {
  const link = document.querySelector<HTMLLinkElement>('link[rel="manifest"]');
  const before = link?.getAttribute('href');
  if (!link || !before) return () => undefined;
  link.setAttribute('href', before.replace(MANAGER, PLAYER));
  return () => link.setAttribute('href', before);
}
