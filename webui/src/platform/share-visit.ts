/**
 * a one-time share link's visitor (core/player/share_links.py on the server).
 *
 * the share page (src/share) runs the real player for someone with no account.
 * it starts a visit here before anything plays; everywhere else in SoulSync
 * there is no visit and nothing in this file does anything. while there is one,
 * every api call carries the visit's key, and a call for anything the link
 * doesn't cover is stopped here (the server refuses it as well).
 */

export interface ShareVisit {
  /** opens the link's titles: sent as a header, so it is in no address */
  key: string;
  /** opens their pictures only: an <img> can't send a header */
  pictures: string;
}

export const SHARE_HEADER = 'X-Share-Key';

let visit: ShareVisit | null = null;

export function startShareVisit(next: ShareVisit | null): void {
  visit = next;
}

/** is this page a visitor's (never true in SoulSync itself) */
export function visiting(): boolean {
  return visit !== null;
}

const THEIRS =
  /\/api\/(shared\/|player\/(playable|tracks|subtitle|lyrics\/track)\/|player\/speedtest)/;

/** the headers a visitor's call needs; throws for a call that isn't theirs to make */
export function shareHeaders(url: string): Record<string, string> {
  if (!visit) return {};
  if (!THEIRS.test(new URL(url, 'http://localhost').pathname)) {
    throw new Error("That isn't part of a shared link.");
  }
  return { [SHARE_HEADER]: visit.key };
}

/** a picture's address with what opens it */
export function sharePicture(url: string): string {
  if (!visit) return url;
  return `${url}${url.includes('?') ? '&' : '?'}share_pic=${encodeURIComponent(visit.pictures)}`;
}
