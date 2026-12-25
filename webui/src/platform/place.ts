/**
 * A friend's place in the web player (core/friends/place.py on the server).
 *
 * Visiting a friend's server, the player's calls for titles and streams go to
 * /api/friends/<id>/api/... and this server answers them from the friend. Your
 * own settings, notifications and home layout stay here. Only the player is a
 * visit: anywhere else in SoulSync is always this server.
 *
 * The visit lasts as long as the tab: a new tab starts at home.
 */

const KEY = 'soulsync.place';

export interface Place {
  id: number;
  name: string;
}

/** the player's own things, never the friend's. what's playing (presence,
 * the queue, watch parties, the remote) is not among them: those name a title
 * by its id, and the friend's ids mean other titles here */
const LOCAL = [
  /^\/api\/player\/(settings|setup|notifications|home-layout|page-layout)(\/|\?|$)/,
  // a play already in your own history, counted there
  /^\/api\/library\/log-play\/eligible$/,
];

/** what names a title or a song by its number: the friend's while visiting */
const THEIRS = /^\/api\/(player|video|library|analysis|user-playlists)(\/|\?|$)/;

export function currentPlace(): Place | null {
  try {
    const raw = sessionStorage.getItem(KEY);
    const place = raw ? (JSON.parse(raw) as Place) : null;
    return place && Number.isInteger(place.id) ? place : null;
  } catch {
    return null;
  }
}

export function setPlace(place: Place | null): void {
  try {
    if (place) sessionStorage.setItem(KEY, JSON.stringify({ id: place.id, name: place.name }));
    else sessionStorage.removeItem(KEY);
  } catch {
    // no storage: there's no visit to keep
  }
}

function inPlayer(): boolean {
  if (typeof location === 'undefined') return false;
  return /(^|\/)player(\/|$)/.test(location.pathname);
}

/** a path as the player asks for it, while visiting: the friend's */
export function placePath(path: string, place = currentPlace(), player = inPlayer()): string {
  if (!place || !player) return path;
  if (!THEIRS.test(path)) return path;
  if (LOCAL.some((re) => re.test(path))) return path;
  return `/api/friends/${place.id}${path}`;
}
