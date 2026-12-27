/**
 * what this tab calls itself in a listening party. a jukebox plays on one
 * device: the server remembers which, and the host's others stay quiet.
 */

const KEY = 'ss-player:room-player';
let mine: string | null = null;

export function roomPlayer(): string {
  if (mine) return mine;
  try {
    mine = sessionStorage.getItem(KEY);
  } catch {
    /* no storage: a reload is another player then */
  }
  if (!mine) {
    // randomUUID isn't there on plain http
    const parts = crypto.getRandomValues(new Uint32Array(4));
    mine = `web-${[...parts].map((n) => n.toString(36)).join('')}`;
    try {
      sessionStorage.setItem(KEY, mine);
    } catch {
      /* as above */
    }
  }
  return mine;
}

export const asRoomPlayer = () => ({ 'X-Room-Player': roomPlayer() });
