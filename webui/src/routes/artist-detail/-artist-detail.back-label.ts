/**
 * The Back button's label, from _updateArtistDetailBackButtonLabel
 * (library.js:464).
 *
 * The vanilla kept a stack of where you came from — a page id, or the name of
 * the previous artist when you chained artist → similar artist → artist — and
 * labelled the button from its top entry. Arrivals from a still-vanilla page
 * (search, label detail, enrichment) go through navigateToArtistDetail, which
 * pushes onto that stack, so React reads the SAME array rather than guessing.
 */

import { t as i18nT } from '@/i18n';
import {
  getShellRouteByPageId,
  getShellRouteByPath,
  normalizeShellPath,
  type ShellPageId,
} from '@/platform/shell/route-manifest';

export interface BackLabelEntry {
  type: 'page' | 'artist';
  pageId?: string;
  name?: string;
  /** where the library's artist page goes back to for this entry */
  href?: string;
}

/** Mirrors _ARTIST_DETAIL_BACK_LABELS; unknown pages fall back to Library. */
const FALLBACK_LABELS: Record<string, string> = {
  library: 'Back to Library',
  search: 'Back to Search',
  discover: 'Back to Discover',
  watchlist: 'Back to Watchlist',
  wishlist: 'Back to Wishlist',
  stats: 'Back to Stats',
  'playlist-explorer': 'Back to Explorer',
  automations: 'Back to Automations',
  dashboard: 'Back to Dashboard',
  sync: 'Back to Sync',
  'active-downloads': 'Back to Downloads',
  podcasts: 'Back to Podcasts',
};

function labels(): Record<string, string> {
  return (
    (window as { artistDetailBackLabels?: Record<string, string> }).artistDetailBackLabels ??
    FALLBACK_LABELS
  );
}

/** The page's label, in the interface language.
 *
 * The shell exports its own copy of this English map, so the exported label is
 * translated through the key; a label the shell renamed (or a page it knows
 * better) is shown as it came.
 */
function pageLabel(pageId: string): string {
  const english = FALLBACK_LABELS[pageId] ?? FALLBACK_LABELS.library;
  const label = labels()[pageId] ?? labels().library ?? english;
  if (label !== english) return label;
  switch (pageId) {
    case 'search':
      return i18nT('artist.back.search', { defaultValue: 'Back to Search' });
    case 'discover':
      return i18nT('artist.back.discover', { defaultValue: 'Back to Discover' });
    case 'watchlist':
      return i18nT('artist.back.watchlist', { defaultValue: 'Back to Watchlist' });
    case 'wishlist':
      return i18nT('artist.back.wishlist', { defaultValue: 'Back to Wishlist' });
    case 'stats':
      return i18nT('artist.back.stats', { defaultValue: 'Back to Stats' });
    case 'playlist-explorer':
      return i18nT('artist.back.explorer', { defaultValue: 'Back to Explorer' });
    case 'automations':
      return i18nT('artist.back.automations', { defaultValue: 'Back to Automations' });
    case 'dashboard':
      return i18nT('artist.back.dashboard', { defaultValue: 'Back to Dashboard' });
    case 'sync':
      return i18nT('artist.back.sync', { defaultValue: 'Back to Sync' });
    case 'active-downloads':
      return i18nT('artist.back.activeDownloads', { defaultValue: 'Back to Downloads' });
    case 'podcasts':
      return i18nT('artist.back.podcasts', { defaultValue: 'Back to Podcasts' });
    default:
      return i18nT('artist.back.library', { defaultValue: 'Back to Library' });
  }
}

export function backLabelStack(): BackLabelEntry[] {
  // created when missing, so a push before the vanilla globals load isn't
  // made on a throwaway array
  const w = window as { artistDetailLabelStack?: BackLabelEntry[] };
  w.artistDetailLabelStack ??= [];
  return w.artistDetailLabelStack;
}

/**
 * "← Back to Search" / "← Back to Aphex Twin" / "← Back".
 *
 * An empty stack gives the plain "← Back", which is what the vanilla showed on
 * a cold load straight onto an artist url.
 */
export function backButtonLabel(stack: BackLabelEntry[] = backLabelStack()): string {
  const top = stack[stack.length - 1];
  if (!top) return i18nT('artist.back.plain', { defaultValue: '← Back' });
  if (top.type === 'artist')
    return i18nT('artist.back.toArtist', {
      defaultValue: '← Back to {{name}}',
      name: top.name,
    });
  return `← ${pageLabel(top.pageId ?? '')}`;
}

/**
 * Mirrors the vanilla's _artistDetailGoingBack.
 *
 * Going back re-renders the page with the PREVIOUS artist, which looks exactly
 * like a forward hop to the effect below. Without this flag the pop and the
 * push cancel out and the label never changes.
 */
let goingBack = false;

export function markGoingBack(): void {
  goingBack = true;
}

/**
 * Record an artist → artist hop, as navigateToArtistDetail did for the vanilla.
 *
 * Similar-artist bubbles are plain links, and with artist-detail React-owned
 * they route through TanStack without ever reaching navigateToArtistDetail — so
 * nothing else pushes for these hops, and after three of them the button would
 * still be offering the page you originally came from.
 */
export function pushArtistOrigin(
  previousArtistName: string | null | undefined,
  href?: string,
): void {
  if (goingBack) {
    goingBack = false;
    return;
  }
  if (!previousArtistName) return;
  const stack = backLabelStack();
  const top = stack.at(-1);
  if (top?.type === 'artist' && top.name === previousArtistName) return;
  stack.push({ type: 'artist', name: previousArtistName, href });
}

/**
 * Record the PAGE you arrived from, when nothing else did.
 *
 * `navigateToArtistDetail` pushes this entry, and search/label-detail/
 * enrichment all still go through it. React pages do not: the Library card is
 * a plain `<a href="/artist-detail/library/42">` that routes through TanStack,
 * so the stack stayed empty and the button read a bare "← Back" instead of
 * "← Back to Library". That has been true since the Library page was ported —
 * it is not something the vanilla cleanup broke, but the cleanup is what
 * removed the last reason to keep relying on the vanilla path.
 *
 * Fixing it here rather than in each page means every React entry point —
 * Library, Wishlist, Watchlist, Discover — is covered by one rule.
 *
 * Only fills an EMPTY stack: an artist → artist hop is pushArtistOrigin's job,
 * and a chain already under way must not be rewritten. An unmappable path
 * (or a cold load, where there is no previous location at all) leaves the
 * stack empty, which is exactly what "← Back" means.
 */
export function pushPageOrigin(pathname: string | undefined | null): void {
  if (!pathname) return;
  if (backLabelStack().length) return;
  if (normalizeShellPath(pathname).startsWith('/artist-detail')) return;
  const route = getShellRouteByPath(pathname);
  if (!route) return;
  backLabelStack().push({ type: 'page', pageId: route.pageId });
}

/** Put the route that started this artist chain at its base. Re-reading the
 * same origin after a redirect or an album hop keeps artist steps above it. */
export function ensurePageOrigin(pathname: string, searchStr = ''): void {
  const query = searchStr.replace(/^\?/, '');
  const href = query ? `${pathname}?${query}` : pathname;
  const stack = backLabelStack();
  if (stack.length > 0 && backOriginHref(stack[0]) === href) return;
  stack.length = 0;
  pushPageOrigin(pathname);
  const first = stack[0];
  if (first) first.href = href;
}

/** Back navigation pops, so the label follows you back down the chain. */
export function popBackOrigin(): BackLabelEntry | undefined {
  const entry = backLabelStack().pop();
  if (entry?.type === 'artist') markGoingBack();
  else goingBack = false;
  return entry;
}

/** The exact URL named by a Back entry, with Library as the cold-load fallback. */
export function backOriginHref(entry: BackLabelEntry | undefined): `/${string}` {
  const page =
    entry?.type === 'page' && entry.pageId
      ? getShellRouteByPageId(entry.pageId as ShellPageId)?.path
      : undefined;
  return (entry?.href ?? page ?? '/library') as `/${string}`;
}

/** Test seam: the flag is module state and has to be resettable. */
export function resetGoingBackForTests(): void {
  goingBack = false;
}
