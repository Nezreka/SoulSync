/** the lists of the pocket player and the way through them */

/** a line in the menus */
export interface PocketRow {
  id: string;
  title: string;
  about?: string | null;
  /** its cover */
  art?: string | null;
  /** what it's set to */
  value?: string | null;
  /** it's the one of several that's on */
  tick?: boolean;
  /** it only says something */
  note?: boolean;
  /** a song in a list: names need the room a cover beside them would take */
  song?: boolean;
  /** what its page is called, when that's something else */
  page?: string;
  /** a list of its own behind it, and how its lines come. true: they're made here */
  open?: true | (() => Promise<PocketRow[]>);
  /** a press plays it, and the song page comes. false: there was nothing to play */
  play?: () => unknown;
  /** a press does this, and the list stays */
  act?: () => void;
}

/** a list and the line you're on */
export interface PocketPage {
  id: string;
  title: string;
  /** null: they're being fetched, or made on the spot */
  rows: readonly PocketRow[] | null;
  load?: () => Promise<PocketRow[]>;
  at: number;
  /** the first line on the glass */
  top: number;
}

export const pageOf = (id: string, title: string, load?: PocketPage['load']): PocketPage => ({
  id,
  title,
  load,
  rows: null,
  at: 0,
  top: 0,
});

const within = (v: number, low: number, high: number) => Math.max(low, Math.min(high, v));

/** the line moves over the glass, and only at its edge the list does */
const seen = (at: number, top: number, fits: number, count: number) =>
  within(at < top ? at : at > top + fits - 1 ? at - fits + 1 : top, 0, Math.max(0, count - fits));

export function turned(page: PocketPage, by: number, fits: number, count: number): PocketPage {
  if (!count) return page;
  const at = within(page.at + by, 0, count - 1);
  return { ...page, at, top: seen(at, page.top, fits, count) };
}

/** on a line that's there, whatever the list has become */
export const settled = (page: PocketPage, fits: number, count: number): PocketPage => {
  const at = within(page.at, 0, Math.max(0, count - 1));
  const top = seen(at, page.top, fits, count);
  return at === page.at && top === page.top ? page : { ...page, at, top };
};

/** a finger pushes the list itself, and the line stays on the glass */
export function slid(page: PocketPage, by: number, fits: number, count: number): PocketPage {
  const top = within(page.top + by, 0, Math.max(0, count - fits));
  return { ...page, top, at: within(page.at, top, Math.max(top, Math.min(count, top + fits) - 1)) };
}

/** a page is in there once: two of them would turn together */
export function opened(way: readonly PocketPage[], page: PocketPage): PocketPage[] {
  const at = way.findIndex((p) => p.id === page.id);
  return [...(at < 0 ? way : at ? way.slice(0, at) : way.slice(0, 1)), page];
}
