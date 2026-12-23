/**
 * The discovery inbox: one place for things worth coming back to.
 *
 * The server keeps it (core/discovery/inbox.py): watchlist releases, what's
 * coming out, recommendations saved from their ⋯ menu, concerts when
 * Ticketmaster is set up, and artist news from registered providers. It
 * refreshes in the background, and when a source doesn't answer it says so
 * and shows the rest, so this never renders blank.
 */

import { t as i18nT } from '@/i18n';

import type { Explanation } from './-discover.explanation';
import type { RecentAlbum } from './-discover.recent-releases';

import { explanationLine } from './-discover.explanation';
import { dateLocale } from './-discover.locale';

export type InboxKind = 'new_release' | 'upcoming' | 'saved_rec' | 'concert' | 'artist_news';
export type InboxView = 'new' | 'saved';

export interface InboxItem {
  id: number;
  /** An InboxKind; typed wide because it arrives as JSON. */
  kind: string;
  title: string;
  artist_name?: string;
  image_url?: string;
  item_date?: string;
  state?: string;
  payload?: {
    ids?: Record<string, string>;
    source?: string;
    url?: string;
    entity_type?: string;
    explanation?: Explanation | null;
    /** artist news: the site it's from (Pitchfork, NME) */
    site?: string | null;
  };
}

export interface InboxPayload {
  success?: boolean;
  view?: InboxView;
  items?: InboxItem[];
  counts?: { unread?: number };
  unanswered?: string[];
  refreshing?: boolean;
}

/** How many rows show before "Show all". */
export const INBOX_PREVIEW = 6;

export const INBOX_EMPTY: Record<InboxView, string> = {
  get new() {
    return i18nT('discover.inbox.emptyNew', {
      defaultValue:
        'Nothing new. Releases and news from artists you watch land here, and so does anything you save.',
    });
  },
  get saved() {
    return i18nT('discover.inbox.emptySaved', {
      defaultValue: 'Nothing saved. Use ⋯ → Save for later on any recommendation.',
    });
  },
};

const KIND_LABEL: Record<InboxKind, string> = {
  get new_release() {
    return i18nT('discover.inbox.kindNewRelease', { defaultValue: 'New release' });
  },
  get upcoming() {
    return i18nT('discover.inbox.kindUpcoming', { defaultValue: 'Coming soon' });
  },
  get saved_rec() {
    return i18nT('discover.inbox.kindSaved', { defaultValue: 'Saved' });
  },
  get concert() {
    return i18nT('discover.inbox.kindConcert', { defaultValue: 'Live' });
  },
  get artist_news() {
    return i18nT('discover.inbox.kindArtistNews', { defaultValue: 'Artist news' });
  },
};

export function inboxKindLabel(kind: string): string {
  return KIND_LABEL[kind as InboxKind] ?? '';
}

const SOURCE_NAME: Record<string, string> = {
  get releases() {
    return i18nT('discover.inbox.sourceReleases', { defaultValue: 'Your release scan' });
  },
  concerts: 'Ticketmaster',
  get news() {
    return i18nT('discover.inbox.sourceNews', { defaultValue: 'Artist news' });
  },
};

/** "Ticketmaster didn't answer, showing the rest" - never a blank inbox. */
export function unansweredLine(sources: string[] | undefined): string {
  const names = (sources ?? []).map((s) => SOURCE_NAME[s] ?? s);
  if (!names.length) return '';
  if (names.length === 1) {
    return i18nT('discover.inbox.unansweredOne', {
      source: names[0],
      defaultValue: "{{source}} didn't answer, showing the rest",
    });
  }
  return i18nT('discover.inbox.unansweredMany', {
    others: names.slice(0, -1).join(', '),
    last: names.at(-1),
    defaultValue: "{{others}} and {{last}} didn't answer, showing the rest",
  });
}

function parseDay(value: string | undefined): Date | null {
  if (!value || !/^\d{4}-\d{2}-\d{2}/.test(value)) return null;
  const d = new Date(`${value.slice(0, 10)}T00:00:00`);
  return Number.isNaN(d.getTime()) ? null : d;
}

function dayDiff(from: Date, to: Date): number {
  return Math.round((to.getTime() - from.getTime()) / 86_400_000);
}

function shortDate(d: Date): string {
  return d.toLocaleDateString(dateLocale(), { month: 'short', day: 'numeric' });
}

/** The line under the title: when, and for a saved rec, why. */
export function inboxWhen(item: InboxItem, today: Date = new Date()): string {
  const day = parseDay(item.item_date);
  const midnight = new Date(today.getFullYear(), today.getMonth(), today.getDate());
  switch (item.kind) {
    case 'new_release': {
      if (!day) return i18nT('discover.inbox.kindNewRelease', { defaultValue: 'New release' });
      const ago = dayDiff(day, midnight);
      if (ago <= 0) return i18nT('discover.inbox.outToday', { defaultValue: 'Out today' });
      return ago === 1
        ? i18nT('discover.inbox.outYesterday', { defaultValue: 'Out yesterday' })
        : i18nT('discover.inbox.outDaysAgo', {
            count: ago,
            defaultValue: 'Out {{count}} days ago',
          });
    }
    case 'upcoming': {
      if (!day) return i18nT('discover.inbox.kindUpcoming', { defaultValue: 'Coming soon' });
      const until = dayDiff(midnight, day);
      if (until <= 0) return i18nT('discover.inbox.outToday', { defaultValue: 'Out today' });
      if (until === 1) return i18nT('discover.inbox.outTomorrow', { defaultValue: 'Out tomorrow' });
      return until < 14
        ? i18nT('discover.inbox.outInDays', {
            count: until,
            defaultValue: 'Out in {{count}} days',
          })
        : i18nT('discover.inbox.outOnDate', {
            date: shortDate(day),
            defaultValue: 'Out {{date}}',
          });
    }
    case 'concert':
      return day
        ? i18nT('discover.inbox.liveOnDate', {
            date: shortDate(day),
            defaultValue: 'Live {{date}}',
          })
        : i18nT('discover.inbox.kindConcert', { defaultValue: 'Live' });
    case 'artist_news': {
      // the site says more than the word news does
      const from =
        item.payload?.site || i18nT('discover.inbox.newsFallback', { defaultValue: 'News' });
      return day
        ? i18nT('discover.inbox.newsWithDate', {
            source: from,
            date: shortDate(day),
            defaultValue: '{{source}} · {{date}}',
          })
        : from;
    }
    case 'saved_rec':
      return (
        explanationLine(item.payload?.explanation ?? undefined) ||
        i18nT('discover.inbox.kindSaved', { defaultValue: 'Saved' })
      );
    default:
      return '';
  }
}

/** A release item in the shape the album opener already takes. */
export function inboxReleaseAlbum(item: InboxItem): RecentAlbum {
  const ids = item.payload?.ids ?? {};
  return {
    album_name: item.title,
    artist_name: item.artist_name ?? '',
    album_cover_url: item.image_url ?? '',
    source: item.payload?.source ?? '',
    album_spotify_id: ids.spotify,
    album_deezer_id: ids.deezer,
    album_itunes_id: ids.itunes,
  };
}

export function isRelease(item: InboxItem): boolean {
  return item.kind === 'new_release' || item.kind === 'upcoming';
}

/** A saved artist's first provider id, for its artist page. */
export function inboxArtistRef(item: InboxItem): { id: string; source: string } | null {
  if (item.kind !== 'saved_rec' || item.payload?.entity_type !== 'artist') return null;
  const [source, id] = Object.entries(item.payload?.ids ?? {}).find(([, v]) => Boolean(v)) ?? [];
  return source && id ? { id, source } : null;
}
