import { dateLocale, t as i18nT } from '@/i18n';

import type {
  VideoDiagnostics,
  VideoEpisode,
  VideoMedia,
  VideoMovieItem,
  VideoShowItem,
  VideoWishRowBase,
  VideoWishWho,
} from './-video.types';

import { shortStamp } from './-wishlist.helpers';

/*
 * Ports of the vanilla video wishlist's pure functions. Each one is checked
 * against the frozen original in -video.helpers.differential.test.ts, so the
 * wording and the edge cases are the old page's, not a re-reading of it.
 */

/** the pill label per status (the vanilla STATUS map's labels). */
export const VIDEO_STATUS: Record<string, string> = {
  get wanted() {
    return i18nT('wishlist.common.wanted', { defaultValue: 'Wanted' });
  },
  get searching() {
    return i18nT('wishlist.videoHelpers.statusSearching', { defaultValue: 'Searching' });
  },
  get downloading() {
    return i18nT('wishlist.common.downloading', { defaultValue: 'Downloading' });
  },
  get downloaded() {
    return i18nT('wishlist.videoHelpers.statusDone', { defaultValue: 'Done' });
  },
  get failed() {
    return i18nT('wishlist.common.failed', { defaultValue: 'Failed' });
  },
  get monitored() {
    return i18nT('wishlist.videoHelpers.statusNotOutYet', { defaultValue: 'Not out yet' });
  },
  get upgrade() {
    return i18nT('wishlist.videoHelpers.statusUpgrading', { defaultValue: '⇪ Upgrading' });
  },
  get muted() {
    return i18nT('wishlist.videoHelpers.statusMuted', { defaultValue: 'Muted' });
  },
};

/**
 * the status that's actually true: an active download wins, then the upgrade
 * watch, then a muted show (its episodes aren't searched), then the column.
 */
export function liveStatus(it: VideoWishRowBase, showMuted?: boolean): string {
  if (it.downloading) return 'downloading';
  if (it.upgrade_from) return 'upgrade';
  if ((showMuted || it.muted) && (!it.status || it.status === 'wanted')) return 'muted';
  return it.status && VIDEO_STATUS[it.status] ? it.status : 'wanted';
}

type SourceOutcomeKind = 'unran' | 'nothing' | 'accepted' | 'rejected';

interface SourceOutcome {
  kind: SourceOutcomeKind;
  name: string;
  results?: number;
  accepted?: number;
  reason?: string | null;
}

/** what each source did on the last search, in chain order, as data. */
function sourceOutcomes(row: VideoWishRowBase | null | undefined): SourceOutcome[] {
  const snap = row && row.search_snapshot;
  if (!snap || !snap.sources) return [];
  const order = snap.chain && snap.chain.length ? snap.chain : Object.keys(snap.sources);
  const out: SourceOutcome[] = [];
  for (const name of order) {
    const s = snap.sources[name];
    if (!s) continue;
    if (!s.ran) out.push({ kind: 'unran', name, reason: s.reason });
    else if (!s.results) out.push({ kind: 'nothing', name });
    else if (s.accepted)
      out.push({ kind: 'accepted', name, results: s.results, accepted: s.accepted });
    else out.push({ kind: 'rejected', name, results: s.results, reason: s.reason });
  }
  return out;
}

/** one source's last-search story, without its bullet. */
function sourceOutcomeText(o: SourceOutcome): string {
  if (o.kind === 'unran') {
    return i18nT('wishlist.videoHelpers.source.couldNotSearch', {
      defaultValue: '{{name}}: could not search — {{reason}}',
      name: o.name,
      reason:
        o.reason || i18nT('wishlist.videoHelpers.source.unknown', { defaultValue: 'unknown' }),
    });
  }
  if (o.kind === 'nothing') {
    return i18nT('wishlist.videoHelpers.source.foundNothing', {
      defaultValue: '{{name}}: found nothing',
      name: o.name,
    });
  }
  if (o.kind === 'accepted') {
    return i18nT('wishlist.videoHelpers.source.usableOf', {
      defaultValue: '{{name}}: {{accepted}} usable of {{results}}',
      name: o.name,
      accepted: o.accepted,
      results: o.results,
    });
  }
  return o.reason
    ? i18nT('wishlist.videoHelpers.source.foundNoneAcceptedReason', {
        defaultValue: '{{name}}: {{results}} found, none accepted — {{reason}}',
        name: o.name,
        results: o.results,
        reason: o.reason,
      })
    : i18nT('wishlist.videoHelpers.source.foundNoneAccepted', {
        defaultValue: '{{name}}: {{results}} found, none accepted',
        name: o.name,
        results: o.results,
      });
}

/** what each source did on the last search, one line each, in chain order. */
export function sourceLines(row: VideoWishRowBase | null | undefined): string[] {
  return sourceOutcomes(row).map((o) => `• ${sourceOutcomeText(o)}`);
}

/** why a row keeps coming back empty: the count, then the per-source story. */
export function failWhy(row: VideoWishRowBase | null | undefined, fails: number): string {
  let out = i18nT('wishlist.videoHelpers.failWhy.searchesWithoutGrab', {
    count: fails,
    defaultValue: '{{count}} searches without a grab',
  });
  if (row && row.last_search_at) {
    out = i18nT('wishlist.videoHelpers.failWhy.lastTried', {
      defaultValue: '{{base}} · last tried {{when}}',
      base: out,
      when: row.last_search_at,
    });
  }
  const per = sourceLines(row);
  if (per.length) {
    return i18nT('wishlist.videoHelpers.failWhy.withSources', {
      defaultValue: '{{base}}\n\n{{sources}}',
      base: out,
      sources: per.join('\n'),
    });
  }
  if (row && row.last_refusal) {
    return i18nT('wishlist.videoHelpers.failWhy.withRefusal', {
      defaultValue: '{{base}}\n{{reason}}',
      base: out,
      reason: row.last_refusal,
    });
  }
  return i18nT('wishlist.videoHelpers.failWhy.hint', {
    defaultValue: '{{base}} — try Search now, or a different quality profile',
    base: out,
  });
}

/** repeated searches without a grab, and only while it's still being hunted. */
export function isFailingItem(x: VideoWishRowBase, showMuted?: boolean): boolean {
  const st = liveStatus(x, showMuted);
  return (Number(x.search_attempts) || 0) >= 3 && (st === 'wanted' || st === 'upgrade');
}

/**
 * ask for a right-sized image: ?w= on the poster proxy, a small /t/p/ bucket
 * on TMDB. full-size art behind 110px orbs was the old wishlist lag.
 */
export function sized<T extends string | null | undefined>(url: T, w: number): T {
  if (!url) return url;
  if (url.indexOf('/api/video/poster/') !== -1) {
    return `${url}${url.indexOf('?') === -1 ? '?' : '&'}w=${w}` as T;
  }
  if (url.indexOf('image.tmdb.org') !== -1) {
    const b = w <= 185 ? 185 : w <= 342 ? 342 : w <= 500 ? 500 : 780;
    return url.replace(/\/t\/p\/[^/]+\//, `/t/p/w${b}/`) as T;
  }
  return url;
}

/** youtube cdn art goes through our proxy (port of VideoYoutube.img). */
export function ytImg<T extends string | null | undefined>(url: T): T {
  if (!url) return url;
  let u: string = url;
  if (u.indexOf('//') === 0) u = `https:${u}`;
  if (/^https:\/\/([\w-]+\.)*(ytimg\.com|ggpht\.com|googleusercontent\.com)\//i.test(u))
    return `/api/video/img?u=${encodeURIComponent(u)}` as T;
  return u as T;
}

/** "Mar 4" from an iso date, no timezone games (air dates are calendar dates). */
export function fmtDate(iso: string | null | undefined): string {
  const p = String(iso || '').split('-');
  if (p.length < 3) return '';
  const month = +p[1] || 1;
  const day = +p[2] || 1;
  // a month outside the calendar has no name: the old month table printed
  // "undefined" there and the differential test pins that byte for byte.
  if (month < 1 || month > 12) return `undefined ${day}`;
  return new Intl.DateTimeFormat(dateLocale(), {
    month: 'short',
    day: 'numeric',
    timeZone: 'UTC',
  }).format(new Date(Date.UTC(2000, month - 1, day)));
}

export function initials(s: string | null | undefined): string {
  const w = String(s || '')
    .replace(/[^A-Za-z0-9 ]/g, '')
    .split(' ')
    .filter(Boolean);
  const i = w
    .slice(0, 2)
    .map((x) => x[0])
    .join('');
  return (i || String(s || '?').slice(0, 2)).toUpperCase();
}

/** mm:ss / h:mm:ss (port of VideoYoutube.fmtDuration). */
export function fmtDuration(secIn: unknown): string {
  const sec = parseInt(String(secIn), 10);
  if (!sec || sec < 0) return '';
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = sec % 60;
  const mm = h && m < 10 ? `0${m}` : `${m}`;
  const ss = s < 10 ? `0${s}` : `${s}`;
  return `${h ? `${h}:${mm}` : `${m}`}:${ss}`;
}

/** 1.2K / 3.4M (port of VideoYoutube.compactCount). */
export function compactCount(nIn: unknown): string {
  const n = parseInt(String(nIn), 10);
  if (!n && n !== 0) return '';
  if (n >= 1e9)
    return i18nT('wishlist.videoHelpers.compactCount.billion', {
      defaultValue: '{{value}}B',
      value: (n / 1e9).toFixed(1).replace(/\.0$/, ''),
    });
  if (n >= 1e6)
    return i18nT('wishlist.videoHelpers.compactCount.million', {
      defaultValue: '{{value}}M',
      value: (n / 1e6).toFixed(1).replace(/\.0$/, ''),
    });
  if (n >= 1e3)
    return i18nT('wishlist.videoHelpers.compactCount.thousand', {
      defaultValue: '{{value}}K',
      value: (n / 1e3).toFixed(1).replace(/\.0$/, ''),
    });
  return `${n}`;
}

/* ── the diagnostics drawer, as data ─────────────────────────────────────── */

export interface DiagLine {
  k: string;
  v: string;
  /** '' | 'gap' (a missing id) | 'live' (already downloading) */
  tone: '' | 'gap' | 'live';
}

export interface DiagSource {
  head: string;
  releases: { title: string; verdict: string; ok: boolean }[];
}

/** the drawer's facts and per-source releases (port of diagRowsHTML). */
export function diagModel(d: VideoDiagnostics): { lines: DiagLine[]; sources: DiagSource[] } {
  const row = d.row || {};
  const ids = d.ids || {};
  const dash = (v: string | number | null | undefined) => (v == null || v === '' ? '—' : String(v));
  const lines: DiagLine[] = [
    {
      k: i18nT('wishlist.videoHelpers.diag.attempts', { defaultValue: 'Attempts' }),
      v: dash(
        i18nT('wishlist.videoHelpers.diag.searches', {
          count: Number(row.search_attempts) || 0,
          defaultValue: '{{count}} searches',
        }),
      ),
      tone: '',
    },
    {
      k: i18nT('wishlist.videoHelpers.diag.lastTried', { defaultValue: 'Last tried' }),
      v: dash(row.last_search_at),
      tone: '',
    },
    {
      k: i18nT('wishlist.videoHelpers.diag.latestReason', { defaultValue: 'Latest reason' }),
      v: dash(row.last_refusal),
      tone: '',
    },
    { k: 'TMDB', v: dash(ids.tmdb_id), tone: '' },
    { k: 'TVDB', v: dash(ids.tvdb_id), tone: ids.tvdb_id ? '' : 'gap' },
    { k: 'IMDb', v: dash(ids.imdb_id), tone: ids.imdb_id ? '' : 'gap' },
    {
      k: i18nT('wishlist.videoHelpers.diag.wouldLandIn', { defaultValue: 'Would land in' }),
      v: dash(d.target_dir),
      tone: '',
    },
  ];
  for (const dl of d.downloads || []) {
    lines.push({
      k: i18nT('wishlist.videoHelpers.diag.inFlight', { defaultValue: 'In flight' }),
      v: dash(
        (dl.status || '?') +
          (dl.progress ? ` · ${Math.round(dl.progress)}%` : '') +
          (dl.release_title ? ` · ${dl.release_title}` : ''),
      ),
      tone: 'live',
    });
  }
  const snap = row.search_snapshot || {};
  const srcs = snap.sources || {};
  const order = snap.chain && snap.chain.length ? snap.chain : Object.keys(srcs);
  const sources: DiagSource[] = [];
  for (const name of order) {
    const s = srcs[name];
    if (!s) continue;
    sources.push({
      head: !s.ran
        ? i18nT('wishlist.videoHelpers.diag.sourceHeadFailed', {
            defaultValue: '{{name}} — could not search: {{reason}}',
            name,
            reason:
              s.reason ||
              i18nT('wishlist.videoHelpers.source.unknown', { defaultValue: 'unknown' }),
          })
        : i18nT('wishlist.videoHelpers.diag.sourceHeadCounts', {
            defaultValue: '{{name}} — {{found}} found, {{usable}} usable',
            name,
            found: s.results || 0,
            usable: s.accepted || 0,
          }),
      releases: (s.samples || []).map((x) => ({
        title: x.title || '?',
        verdict: x.accepted
          ? i18nT('wishlist.videoHelpers.diag.verdictUsable', { defaultValue: 'usable' })
          : x.rejected || '—',
        ok: !!x.accepted,
      })),
    });
  }
  return { lines, sources };
}

/* ── zones: the music page's grouping, fed by video's own facts ──────────── */

export type VideoZoneKind =
  | 'unavailable'
  | 'refused'
  | 'notfound'
  | 'unsearchable'
  | 'failed'
  | 'downloading'
  | 'held'
  | 'awaiting'
  | 'hunting'
  | 'upgrade'
  | 'notyet'
  | 'muted'
  | 'done';

/** worst first: the order zones render in and the order a show is filed by. */
export const VIDEO_ZONE_ORDER: VideoZoneKind[] = [
  'unavailable',
  'refused',
  'notfound',
  'unsearchable',
  'failed',
  'downloading',
  'held',
  'awaiting',
  'hunting',
  'upgrade',
  'notyet',
  'muted',
  'done',
];

/** the zones that mean something is wrong, for the stuck count and the callout. */
export const VIDEO_STUCK_ZONES: ReadonlySet<VideoZoneKind> = new Set([
  'unavailable',
  'refused',
  'notfound',
  'unsearchable',
  'failed',
]);

/** the heading of a zone. */
function zoneTitle(kind: VideoZoneKind): string {
  switch (kind) {
    case 'unavailable':
      return i18nT('wishlist.common.unavailable', { defaultValue: 'Unavailable' });
    case 'refused':
      return i18nT('wishlist.videoHelpers.zone.refusedTitle', {
        defaultValue: 'Found, but turned down',
      });
    case 'notfound':
      return i18nT('wishlist.videoHelpers.zone.notfoundTitle', { defaultValue: 'Nothing found' });
    case 'unsearchable':
      return i18nT('wishlist.videoHelpers.zone.unsearchableTitle', {
        defaultValue: "Couldn't search",
      });
    case 'failed':
      return i18nT('wishlist.videoHelpers.zone.failedTitle', {
        defaultValue: 'Keeps coming back empty',
      });
    case 'downloading':
      return i18nT('wishlist.common.downloadingNow', { defaultValue: 'Downloading now' });
    case 'held':
      return i18nT('wishlist.videoHelpers.zone.heldTitle', {
        defaultValue: 'Waiting for a pick',
      });
    case 'awaiting':
      return i18nT('wishlist.videoHelpers.zone.awaitingTitle', { defaultValue: 'Not posted yet' });
    case 'hunting':
      return i18nT('wishlist.common.stillHunting', { defaultValue: 'Still hunting' });
    case 'upgrade':
      return i18nT('wishlist.videoHelpers.zone.upgradeTitle', { defaultValue: 'Upgrading' });
    case 'notyet':
      return i18nT('wishlist.videoHelpers.zone.notyetTitle', { defaultValue: 'Not out yet' });
    case 'muted':
      return i18nT('wishlist.videoHelpers.zone.mutedTitle', { defaultValue: 'Not followed' });
    case 'done':
      return i18nT('wishlist.videoHelpers.zone.doneTitle', { defaultValue: 'Done' });
  }
}

/** the one line under a zone's heading. */
function zoneSub(kind: VideoZoneKind): string {
  switch (kind) {
    case 'unavailable':
      return i18nT('wishlist.videoHelpers.zone.unavailableSub', {
        defaultValue: 'deleted, private or members-only',
      });
    case 'refused':
      return i18nT('wishlist.videoHelpers.zone.refusedSub', {
        defaultValue: 'a rule of yours refused every release',
      });
    case 'notfound':
      return i18nT('wishlist.videoHelpers.zone.notfoundSub', {
        defaultValue: 'no source had a release yet',
      });
    case 'unsearchable':
      return i18nT('wishlist.videoHelpers.zone.unsearchableSub', {
        defaultValue: "a source isn't set up or is down",
      });
    case 'failed':
      return i18nT('wishlist.videoHelpers.zone.failedSub', {
        defaultValue: 'searched three times or more',
      });
    case 'downloading':
      return i18nT('wishlist.videoHelpers.zone.downloadingSub', { defaultValue: 'on the way' });
    case 'held':
      return i18nT('wishlist.videoHelpers.zone.heldSub', {
        defaultValue: 'approved, a release gets picked by hand',
      });
    case 'awaiting':
      return i18nT('wishlist.videoHelpers.zone.awaitingSub', {
        defaultValue: "the title is out there, this one isn't yet",
      });
    case 'hunting':
      return i18nT('wishlist.videoHelpers.zone.huntingSub', {
        defaultValue: 'in line for the next pass',
      });
    case 'upgrade':
      return i18nT('wishlist.videoHelpers.zone.upgradeSub', {
        defaultValue: 'owned, watching for a better copy',
      });
    case 'notyet':
      return i18nT('wishlist.videoHelpers.zone.notyetSub', {
        defaultValue: "grabs automatically once it's released",
      });
    case 'muted':
      return i18nT('wishlist.videoHelpers.zone.mutedSub', {
        defaultValue: "the show is muted, so it isn't searched",
      });
    case 'done':
      return i18nT('wishlist.videoHelpers.zone.doneSub', { defaultValue: 'downloaded' });
  }
}

export function videoZoneCopy(kind: VideoZoneKind): { title: string; sub: string } {
  return { title: zoneTitle(kind), sub: zoneSub(kind) };
}

const TROUBLE_ZONE: Record<string, VideoZoneKind> = {
  refused: 'refused',
  notfound: 'notfound',
  unsearchable: 'unsearchable',
  awaiting: 'awaiting',
};

/** which zone one movie / episode / video belongs in. */
export function rowZone(
  row: VideoWishRowBase & { unavailable?: boolean },
  opts: { muted?: boolean; youtube?: boolean } = {},
): VideoZoneKind {
  const st = liveStatus(row, opts.muted);
  if (st === 'downloading') return 'downloading';
  // #2199/#2517: held for a release pick, nothing searches it on its own
  if (row.awaiting_selection && st !== 'downloaded') return 'held';
  if (opts.youtube && row.unavailable) return 'unavailable';
  if (isFailingItem(row, opts.muted)) {
    return (row.trouble && TROUBLE_ZONE[row.trouble]) || 'failed';
  }
  if (st === 'upgrade') return 'upgrade';
  if (st === 'monitored') return 'notyet';
  if (st === 'muted') return 'muted';
  if (st === 'downloaded') return 'done';
  return 'hunting';
}

export function showEpisodes(show: VideoShowItem): VideoEpisode[] {
  return (show.seasons || []).flatMap((season) => season.episodes || []);
}

/** a show / channel is filed under its worst episode. */
export function showZone(show: VideoShowItem): VideoZoneKind {
  const youtube = show.source === 'youtube';
  let worst = VIDEO_ZONE_ORDER.length - 1;
  for (const ep of showEpisodes(show)) {
    const z = rowZone(ep, { muted: show.muted, youtube });
    worst = Math.min(worst, VIDEO_ZONE_ORDER.indexOf(z));
  }
  return VIDEO_ZONE_ORDER[worst];
}

export function movieZone(movie: VideoMovieItem): VideoZoneKind {
  return rowZone(movie);
}

export interface VideoZone<T> {
  kind: VideoZoneKind;
  title: string;
  sub: string;
  items: T[];
}

/** the count line above a zone's items: "3 movies · …" ("1 movie · …"). */
function zoneCountLine(media: VideoMedia, count: number, sub: string): string {
  switch (media) {
    case 'movies':
      return i18nT('wishlist.videoHelpers.zone.subMovies', {
        count,
        sub,
        defaultValue_one: '{{count}} movie · {{sub}}',
        defaultValue_other: '{{count}} movies · {{sub}}',
      });
    case 'tv':
      return i18nT('wishlist.videoHelpers.zone.subShows', {
        count,
        sub,
        defaultValue_one: '{{count}} show · {{sub}}',
        defaultValue_other: '{{count}} shows · {{sub}}',
      });
    case 'anime':
      return i18nT('wishlist.videoHelpers.zone.subAnimeShows', {
        count,
        sub,
        defaultValue_one: '{{count}} anime show · {{sub}}',
        defaultValue_other: '{{count}} anime shows · {{sub}}',
      });
    case 'youtube':
      return i18nT('wishlist.videoHelpers.zone.subChannels', {
        count,
        sub,
        defaultValue_one: '{{count}} channel · {{sub}}',
        defaultValue_other: '{{count}} channels · {{sub}}',
      });
  }
}

/** split items into zones, worst first, keeping the server's order inside each. */
export function videoZones<T>(
  items: T[],
  zoneOf: (item: T) => VideoZoneKind,
  media: VideoMedia,
): VideoZone<T>[] {
  const buckets = new Map<VideoZoneKind, T[]>();
  for (const item of items) {
    const kind = zoneOf(item);
    const list = buckets.get(kind) ?? [];
    list.push(item);
    buckets.set(kind, list);
  }
  return VIDEO_ZONE_ORDER.filter((kind) => buckets.has(kind)).map((kind) => {
    const zoneItems = buckets.get(kind)!;
    return {
      kind,
      title: zoneTitle(kind),
      sub: zoneCountLine(media, zoneItems.length, zoneSub(kind)),
      items: zoneItems,
    };
  });
}

/* ── words for one row ───────────────────────────────────────────────────── */

/** the panel headline for a zone; most zones reuse their heading. */
function zoneHeadline(zone: VideoZoneKind): string {
  switch (zone) {
    case 'unavailable':
      return i18nT('wishlist.videoHelpers.headline.unavailableYoutube', {
        defaultValue: 'Unavailable on YouTube',
      });
    case 'done':
      return i18nT('wishlist.videoHelpers.headline.downloaded', { defaultValue: 'Downloaded' });
    case 'hunting':
      return i18nT('wishlist.common.wanted', { defaultValue: 'Wanted' });
    default:
      return zoneTitle(zone);
  }
}

/**
 * the panel's sentence for one row: a headline from its zone, then the
 * evidence the drain kept (the refusal line, or what each source did).
 */
export function describeVideoRow(
  row: VideoWishRowBase & { unavailable?: boolean },
  opts: { muted?: boolean; youtube?: boolean } = {},
): { zone: VideoZoneKind; headline: string; detail: string } {
  const zone = rowZone(row, opts);
  const fails = Number(row.search_attempts) || 0;
  const last = shortStamp(row.last_search_at || '');
  const tries = fails
    ? last
      ? i18nT('wishlist.videoHelpers.describeRow.triesLast', {
          count: fails,
          last,
          defaultValue_one: '{{count}} search, last {{last}}.',
          defaultValue_other: '{{count}} searches, last {{last}}.',
        })
      : i18nT('wishlist.videoHelpers.describeRow.tries', {
          count: fails,
          defaultValue_one: '{{count}} search.',
          defaultValue_other: '{{count}} searches.',
        })
    : '';
  let detail = '';
  if (zone === 'unavailable') {
    detail =
      row.last_refusal ||
      i18nT('wishlist.videoHelpers.describeRow.unavailableDetail', {
        defaultValue: 'Deleted, private or members-only.',
      });
  } else if (zone === 'unsearchable') {
    const lines = sourceOutcomes(row)
      .filter((o) => o.kind === 'unran')
      .map(sourceOutcomeText);
    detail = lines.length ? lines.join('. ') : row.last_refusal || '';
  } else if (VIDEO_STUCK_ZONES.has(zone) || zone === 'awaiting') {
    detail =
      row.last_refusal ||
      (zone === 'notfound'
        ? i18nT('wishlist.videoHelpers.describeRow.notfoundDetail', {
            defaultValue: 'None of your sources had a release yet.',
          })
        : i18nT('wishlist.videoHelpers.describeRow.stuckHint', {
            defaultValue: 'Try Search now, or a different quality profile.',
          }));
  } else if (zone === 'upgrade') {
    detail = i18nT('wishlist.videoHelpers.describeRow.upgradeDetail', {
      defaultValue: 'Own it in {{from}}, watching for a better copy.',
      from: row.upgrade_from,
    });
  } else if (zone === 'notyet') {
    detail = i18nT('wishlist.videoHelpers.describeRow.notyetDetail', {
      defaultValue: "Not released yet, grabs automatically once it's out.",
    });
  } else if (zone === 'held') {
    detail = i18nT('wishlist.videoHelpers.describeRow.heldDetail', {
      defaultValue: 'Approved to be picked by hand: open Requests to pick a release.',
    });
  } else if (zone === 'muted') {
    detail = i18nT('wishlist.videoHelpers.describeRow.mutedDetail', {
      defaultValue: "The show isn't followed, so its episodes aren't searched.",
    });
  } else if (zone === 'hunting') {
    detail = fails
      ? ''
      : i18nT('wishlist.videoHelpers.describeRow.notSearchedYet', {
          defaultValue: 'Not searched yet.',
        });
  }
  return {
    zone,
    headline: zoneHeadline(zone),
    detail: [
      detail,
      VIDEO_STUCK_ZONES.has(zone) || zone === 'awaiting' || zone === 'hunting' ? tries : '',
    ]
      .filter(Boolean)
      .join(' ')
      .trim(),
  };
}

/* ── toasts, lifted out of the vanilla click handlers ────────────────────── */

export function searchNowToast(res: {
  queued?: number;
  total?: number;
  missing_target?: string | null;
}): { message: string; type: 'success' | 'info' | 'error' } {
  if (res.missing_target) {
    return {
      message: i18nT('wishlist.videoHelpers.toasts.setLibraryFolder', {
        defaultValue: 'Set the {{library}} library folder in Video Settings first',
        library:
          res.missing_target === 'movie'
            ? i18nT('wishlist.common.movies', { defaultValue: 'Movies' })
            : i18nT('wishlist.videoHelpers.toasts.libraryTv', { defaultValue: 'TV' }),
      }),
      type: 'error',
    };
  }
  if (res.queued) {
    return {
      message: i18nT('wishlist.videoHelpers.toasts.searchingCount', {
        count: res.queued,
        defaultValue_one: 'Searching for {{count}} item… grabs land in Downloads',
        defaultValue_other: 'Searching for {{count}} items… grabs land in Downloads',
      }),
      type: 'success',
    };
  }
  return {
    message: res.total
      ? i18nT('wishlist.videoHelpers.toasts.alreadySearching', {
          defaultValue: 'Already downloading or being searched',
        })
      : i18nT('wishlist.videoHelpers.toasts.nothingForThat', {
          defaultValue: 'Nothing on the wishlist for that',
        }),
    type: 'info',
  };
}

export function retryToast(res: { queued?: number }): {
  message: string;
  type: 'success' | 'info';
} {
  return res.queued
    ? {
        message: i18nT('wishlist.videoHelpers.toasts.retryingAllSources', {
          defaultValue: 'Retrying with all sources — grabs land in Downloads',
        }),
        type: 'success',
      }
    : {
        message: i18nT('wishlist.videoHelpers.toasts.nothingQueuedRetry', {
          defaultValue: 'Nothing queued for retry',
        }),
        type: 'info',
      };
}

export function searchAllToast(kinds: { movie?: string; episode?: string } = {}): {
  message: string;
  type: 'success' | 'info' | 'error';
} {
  const going: string[] = [];
  const missing: string[] = [];
  if (kinds.movie === 'started')
    going.push(i18nT('wishlist.videoHelpers.toasts.kindMovies', { defaultValue: 'movies' }));
  if (kinds.episode === 'started')
    going.push(i18nT('wishlist.videoHelpers.toasts.kindEpisodes', { defaultValue: 'episodes' }));
  if (kinds.movie === 'unconfigured')
    missing.push(i18nT('wishlist.common.movies', { defaultValue: 'Movies' }));
  if (kinds.episode === 'unconfigured')
    missing.push(i18nT('wishlist.videoHelpers.toasts.libraryTv', { defaultValue: 'TV' }));
  if (going.length) {
    return {
      message: i18nT('wishlist.videoHelpers.toasts.searchAllStarted', {
        defaultValue:
          'Searching wishlist {{kinds}} now — up to your Max downloads per run land in Downloads',
        kinds: going.join(' + '),
      }),
      type: 'success',
    };
  }
  if (missing.length === 1) {
    return {
      message: i18nT('wishlist.videoHelpers.toasts.setLibraryFolder', {
        defaultValue: 'Set the {{library}} library folder in Video Settings first',
        library: missing[0],
      }),
      type: 'error',
    };
  }
  if (missing.length > 1) {
    return {
      message: i18nT('wishlist.videoHelpers.toasts.setLibraryFoldersTwo', {
        defaultValue: 'Set the {{a}} and {{b}} library folders in Video Settings first',
        a: missing[0],
        b: missing[1],
      }),
      type: 'error',
    };
  }
  return {
    message:
      kinds.movie === 'busy' || kinds.episode === 'busy'
        ? i18nT('wishlist.videoHelpers.toasts.searchAlreadyRunning', {
            defaultValue: 'A wishlist search is already running',
          })
        : i18nT('wishlist.videoHelpers.toasts.nothingEligible', {
            defaultValue: 'Nothing eligible to search right now',
          }),
    type: 'info',
  };
}

export function downloadAllToast(res: {
  queued?: number;
  started?: number;
  refused?: number;
  already?: number;
  unavailable?: number;
}): { message: string; type: 'success' | 'info' } {
  let message: string;
  if (res.queued) {
    message = i18nT('wishlist.videoHelpers.toasts.queuedVideos', {
      count: res.queued,
      started: res.started,
      defaultValue_one:
        'Queued {{count}} video — {{started}} downloading now, the rest drain automatically',
      defaultValue_other:
        'Queued {{count}} videos — {{started}} downloading now, the rest drain automatically',
    });
  } else if (res.refused) {
    message = i18nT('wishlist.videoHelpers.toasts.heldByDiskGuard', {
      defaultValue: 'Nothing queued — the disk-space guard held {{count}} back',
      count: res.refused,
    });
  } else if (res.already) {
    message = i18nT('wishlist.videoHelpers.toasts.alreadyDownloadingCount', {
      defaultValue: '{{count}} already downloading',
      count: res.already,
    });
  } else if (res.unavailable) {
    message = i18nT('wishlist.videoHelpers.toasts.unavailableVideos', {
      defaultValue:
        'Nothing to queue — {{count}} video(s) are unavailable (deleted, private or members-only)',
      count: res.unavailable,
    });
  } else {
    message = i18nT('wishlist.videoHelpers.toasts.nothingWaiting', {
      defaultValue: 'Nothing waiting to download',
    });
  }
  return { message, type: res.queued ? 'success' : 'info' };
}

/** "Movies" / "TV episodes" / "anime episodes" / "YouTube videos" for the clear-all confirm. */
export function clearLabel(media: VideoMedia): string {
  if (media === 'movies')
    return i18nT('wishlist.videoHelpers.clearLabel.movies', { defaultValue: 'movies' });
  if (media === 'tv')
    return i18nT('wishlist.videoHelpers.clearLabel.tvEpisodes', { defaultValue: 'TV episodes' });
  if (media === 'anime')
    return i18nT('wishlist.videoHelpers.clearLabel.animeEpisodes', {
      defaultValue: 'anime episodes',
    });
  return i18nT('wishlist.videoHelpers.clearLabel.youtubeVideos', {
    defaultValue: 'YouTube videos',
  });
}

/** the empty-state title per tab (the vanilla page's wording). */
export function emptyTitle(media: VideoMedia, searching: boolean): string {
  if (searching)
    return i18nT('wishlist.videoHelpers.empty.noMatches', { defaultValue: 'No matches' });
  if (media === 'movies')
    return i18nT('wishlist.videoHelpers.empty.noMovies', {
      defaultValue: 'No movies on your wishlist yet',
    });
  if (media === 'tv')
    return i18nT('wishlist.videoHelpers.empty.noTvEpisodes', {
      defaultValue: 'No TV episodes on your wishlist yet',
    });
  if (media === 'anime')
    return i18nT('wishlist.videoHelpers.empty.noAnimeEpisodes', {
      defaultValue: 'No anime episodes on your wishlist yet',
    });
  return i18nT('wishlist.videoHelpers.empty.noChannels', {
    defaultValue: 'No channels followed yet — paste a channel link on the Search page',
  });
}

/** whether a show still needs its art backfilled (the vanilla rule). */
export function showsNeedArt(items: VideoShowItem[]): boolean {
  return items.some((sh) =>
    (sh.seasons || []).some(
      (se) => !se.poster_url || (se.episodes || []).some((e) => !e.still_url || !e.overview),
    ),
  );
}

export function moviesNeedArt(items: VideoMovieItem[]): boolean {
  return items.some((it) => !it.poster_url);
}

/* ── captions under an orb or poster ─────────────────────────────────────── */

function latestStamp(rows: VideoWishRowBase[]): string {
  let best = '';
  for (const r of rows) {
    const s = r.last_search_at || '';
    if (s > best) best = s;
  }
  return shortStamp(best);
}

/** the quiet line under a show / channel orb: what's wrong, else how much is wanted. */
/** #2517: a show card's line, then who it's for. */
export function showCardMeta(show: VideoShowItem): string {
  const meta = showMeta(show);
  const who = show.source === 'youtube' ? '' : whoLine(show);
  return who ? `${meta} · ${who}` : meta;
}

export function showMeta(show: VideoShowItem): string {
  const youtube = show.source === 'youtube';
  const eps = showEpisodes(show);
  const stuck = eps.filter((e) =>
    VIDEO_STUCK_ZONES.has(rowZone(e, { muted: show.muted, youtube })),
  );
  if (stuck.length) {
    const head =
      eps.length === 1
        ? stuck[0].unavailable && youtube
          ? i18nT('wishlist.videoHelpers.showMeta.unavailable', { defaultValue: 'unavailable' })
          : i18nT('wishlist.videoHelpers.showMeta.tries', {
              count: Number(stuck[0].search_attempts) || 0,
              defaultValue: '{{count}} tries',
            })
        : i18nT('wishlist.videoHelpers.showMeta.stuckOf', {
            defaultValue: '{{stuck}} of {{total}} stuck',
            stuck: stuck.length,
            total: eps.length,
          });
    const when = latestStamp(stuck);
    return when
      ? i18nT('wishlist.videoHelpers.line.withWhen', {
          defaultValue: '{{head}} · {{when}}',
          head,
          when,
        })
      : head;
  }
  const zone = showZone(show);
  const noun = youtube ? 'video' : 'episode';
  if (zone === 'downloading') {
    const n = eps.filter((e) => liveStatus(e, show.muted) === 'downloading').length;
    return i18nT('wishlist.videoHelpers.showMeta.downloading', {
      count: n,
      defaultValue: '{{count}} downloading',
    });
  }
  if (zone === 'notyet')
    return i18nT('wishlist.videoHelpers.showMeta.notOutYet', { defaultValue: 'not out yet' });
  if (zone === 'muted')
    return i18nT('wishlist.videoHelpers.showMeta.notFollowed', { defaultValue: 'not followed' });
  if (zone === 'done')
    return i18nT('wishlist.videoHelpers.showMeta.allDone', { defaultValue: 'all done' });
  const wanted = show.wanted || eps.length;
  const counted =
    noun === 'video'
      ? i18nT('wishlist.videoHelpers.showMeta.wantedVideos', {
          count: wanted,
          defaultValue_one: '{{count}} video',
          defaultValue_other: '{{count}} videos',
        })
      : i18nT('wishlist.videoHelpers.showMeta.wantedEpisodes', {
          count: wanted,
          defaultValue_one: '{{count}} episode',
          defaultValue_other: '{{count}} episodes',
        });
  return show.done
    ? i18nT('wishlist.videoHelpers.line.withDone', {
        defaultValue: '{{head}} · {{done}} done',
        head: counted,
        done: show.done,
      })
    : counted;
}

/** the line under a movie poster. */
/**
 * #2029: a movie card's action target. A row the server named a library for
 * (null = the title's own row, a number = a copy wanted in another library)
 * acts on that row alone; a row without the field acts as it always did.
 */
export function movieTarget(movie: VideoMovieItem): {
  scope: 'movie';
  tmdb_id: number;
  video_library_id?: number;
} {
  const base = { scope: 'movie' as const, tmdb_id: movie.tmdb_id };
  return movie.video_library_id === undefined
    ? base
    : { ...base, video_library_id: movie.video_library_id ?? 0 };
}

const SOURCE_WORDS: Record<string, string> = { seerr: 'Seerr' };

/**
 * #2517: who it's for, in words. "asked by Maya via Seerr" from the approved
 * requests behind it; in everyone's view, whose wishlists it's on when no
 * request explains it. '' when there's nothing to say.
 */
export function whoLine(item: VideoWishWho): string {
  const reqs = item.requests ?? [];
  if (reqs.length) {
    const people = [...new Set(reqs.map((r) => r.requester).filter(Boolean))] as string[];
    const sources = [...new Set(reqs.map((r) => r.source || 'soulsync'))];
    const viaSource =
      sources.length === 1 && sources[0] !== 'soulsync'
        ? (SOURCE_WORDS[sources[0]] ?? sources[0])
        : '';
    if (people.length) {
      return viaSource
        ? i18nT('wishlist.videoHelpers.who.askedByVia', {
            defaultValue: 'asked by {{people}} via {{source}}',
            people: people.join(', '),
            source: viaSource,
          })
        : i18nT('wishlist.videoHelpers.who.askedBy', {
            defaultValue: 'asked by {{people}}',
            people: people.join(', '),
          });
    }
    return viaSource
      ? i18nT('wishlist.videoHelpers.who.requestedVia', {
          defaultValue: 'requested via {{source}}',
          source: viaSource,
        })
      : i18nT('wishlist.videoHelpers.who.requested', { defaultValue: 'requested' });
  }
  const names = item.wanted_by_names ?? [];
  if (names.length > 1)
    return i18nT('wishlist.videoHelpers.who.wantedBy', {
      defaultValue: 'wanted by {{names}}',
      names: names.join(', '),
    });
  if (names.length === 1)
    return i18nT('wishlist.videoHelpers.who.oneOwner', {
      defaultValue: "{{name}}'s",
      name: names[0],
    });
  return '';
}

/** #2029: the card line, with a copy's library first; #2517: then who it's for. */
export function movieCardMeta(movie: VideoMovieItem): string {
  const { status, who } = movieCardLines(movie);
  return who ? `${status} · ${who}` : status;
}

/** #2559: the same, as the card's two lines, so neither gets cut off */
export function movieCardLines(movie: VideoMovieItem): { status: string; who: string } {
  const meta = movieMeta(movie);
  return {
    status: movie.video_library_name ? `${movie.video_library_name} · ${meta}` : meta,
    who: whoLine(movie),
  };
}

export function movieMeta(movie: VideoMovieItem): string {
  const zone = movieZone(movie);
  let tail: string;
  if (VIDEO_STUCK_ZONES.has(zone)) {
    const when = shortStamp(movie.last_search_at || '');
    const tries = i18nT('wishlist.videoHelpers.movieMeta.tries', {
      count: Number(movie.search_attempts) || 0,
      defaultValue: '{{count}} tries',
    });
    tail = when
      ? i18nT('wishlist.videoHelpers.line.withWhen', {
          defaultValue: '{{head}} · {{when}}',
          head: tries,
          when,
        })
      : tries;
  } else if (zone === 'downloading')
    tail = i18nT('wishlist.videoHelpers.movieMeta.downloading', { defaultValue: 'downloading' });
  else if (zone === 'upgrade')
    tail = i18nT('wishlist.videoHelpers.movieMeta.upgradeFrom', {
      defaultValue: '⇪ from {{from}}',
      from: movie.upgrade_from,
    });
  else if (zone === 'notyet')
    tail = i18nT('wishlist.videoHelpers.movieMeta.notOutYet', { defaultValue: 'not out yet' });
  else if (zone === 'held')
    tail = i18nT('wishlist.videoHelpers.movieMeta.waitingForPick', {
      defaultValue: 'waiting for a pick',
    });
  else if (zone === 'done')
    tail = i18nT('wishlist.videoHelpers.movieMeta.done', { defaultValue: 'done' });
  else
    tail =
      movie.library_id != null
        ? i18nT('wishlist.videoHelpers.movieMeta.inLibrary', { defaultValue: 'in library' })
        : i18nT('wishlist.videoHelpers.movieMeta.wanted', { defaultValue: 'wanted' });
  return movie.year ? `${movie.year} · ${tail}` : tail;
}

/** "keep only the stuck bits": the failing filter, as the vanilla page applied it. */
export function failingOnlyMovies(items: VideoMovieItem[]): VideoMovieItem[] {
  return items.filter((it) => isFailingItem(it));
}

export function failingOnlyShows(items: VideoShowItem[]): VideoShowItem[] {
  return items
    .map((sh) => {
      const seasons = (sh.seasons || [])
        .map((se) => {
          const eps = (se.episodes || []).filter((e) => isFailingItem(e, sh.muted));
          return eps.length ? { ...se, episodes: eps } : null;
        })
        .filter((se): se is NonNullable<typeof se> => se !== null);
      return seasons.length ? { ...sh, seasons } : null;
    })
    .filter((sh): sh is VideoShowItem => sh !== null);
}
