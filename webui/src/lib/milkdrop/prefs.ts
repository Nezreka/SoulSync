// what a listener set for milkdrop, kept on this screen like the visual itself.

/** seconds between presets; 'song' changes with each song, 0 stays put */
export type Every = 0 | 15 | 30 | 60 | 'song';
export const EVERY: readonly Every[] = [0, 15, 30, 60, 'song'];

export interface Prefs {
  every: Every;
  /** the preset showing last time */
  last: string;
  favourites: string[];
  onlyFavourites: boolean;
}

const KEY = 'ss-milkdrop';

export function readPrefs(): Prefs {
  let raw: Partial<Prefs> = {};
  try {
    raw = (JSON.parse(localStorage.getItem(KEY) ?? '{}') ?? {}) as Partial<Prefs>;
  } catch {
    /* unreadable or no storage: the defaults */
  }
  const favourites = Array.isArray(raw.favourites)
    ? raw.favourites.filter((n): n is string => typeof n === 'string')
    : [];
  return {
    every: EVERY.includes(raw.every as Every) ? (raw.every as Every) : 30,
    last: typeof raw.last === 'string' ? raw.last : '',
    favourites,
    onlyFavourites: raw.onlyFavourites === true && favourites.length > 0,
  };
}

export function writePrefs(prefs: Prefs): void {
  try {
    localStorage.setItem(KEY, JSON.stringify(prefs));
  } catch {
    /* private window: it lasts the visit */
  }
}
