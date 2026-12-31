/**
 * Pure helpers for the video downloads view — a straight port of the logic
 * that lived in webui/static/video/video-downloads-page.js, so the React
 * rewrite behaves identically and every branch is unit-testable.
 */

import type { TFunction } from 'i18next';

import { t as i18nT } from '@/i18n';

import type {
  VdlBlockEntry,
  VdlDownload,
  VdlFilter,
  VdlReleaseLangs,
  VdlSearchCtx,
  VdlView,
} from './-vdl.types';

import { VDL_ACTIVE_STATUSES, VDL_FAILED_STATUSES, VDL_REMOVABLE_STATUSES } from './-vdl.types';

/* ── kinds / statuses ──────────────────────────────────────────────────── */

/** Collapse the kinds into the three colour groups (movie / tv / youtube). */
export function vdlType(kind: string | null | undefined): 'movie' | 'tv' | 'youtube' {
  const k = (kind || '').toLowerCase();
  return k === 'youtube' ? 'youtube' : k === 'movie' ? 'movie' : 'tv';
}

/**
 * The row's real type. a YouTube video grabbed from the download panel is
 * saved with kind 'movie' (the grab form's default), so kind alone called it
 * a movie and its card offered "Open movie". the source says youtube.
 */
export function vdlRowType(
  d: Pick<VdlDownload, 'kind' | 'media_source' | 'source'>,
): 'movie' | 'tv' | 'youtube' {
  if (d.media_source === 'youtube' || d.source === 'youtube') return 'youtube';
  return vdlType(d.kind);
}

export const VDL_KIND_ICON: Record<string, string> = {
  movie: '🎬',
  show: '📺',
  episode: '📺',
  season: '📺',
  series: '📺',
  youtube: '▶️',
};

export function vdlKindIcon(kind: string | null | undefined): string {
  return VDL_KIND_ICON[(kind || '').toLowerCase()] || '🎬';
}

/** Status → label + the music .adl-row-/.adl-status-dot class it reuses. */
export const VDL_STATUS: Record<string, { label: string; cls: string }> = {
  downloading: { label: 'Downloading', cls: 'active' },
  queued: { label: 'Queued', cls: 'queued' },
  searching: { label: 'Searching', cls: 'active' },
  importing: { label: 'Importing', cls: 'active' },
  completed: { label: 'Completed', cls: 'completed' },
  failed: { label: 'Failed', cls: 'failed' },
  import_failed: { label: 'Import failed', cls: 'failed' },
  cancelled: { label: 'Cancelled', cls: 'cancelled' },
};

const VDL_STATUS_KEY: Record<string, string> = {
  downloading: 'downloads.vdlHelpers.statusDownloading',
  queued: 'downloads.vdlHelpers.statusQueued',
  searching: 'downloads.vdlHelpers.statusSearching',
  importing: 'downloads.vdlHelpers.statusImporting',
  completed: 'downloads.vdlHelpers.statusCompleted',
  failed: 'downloads.vdlHelpers.statusFailed',
  import_failed: 'downloads.vdlHelpers.statusImportFailed',
  cancelled: 'downloads.vdlHelpers.statusCancelled',
};

export function vdlStatusOf(
  status: string | null | undefined,
  t: TFunction = i18nT,
): { label: string; cls: string } {
  const key = status || '';
  const entry = VDL_STATUS[key] || VDL_STATUS.downloading;
  const id = VDL_STATUS_KEY[key] || VDL_STATUS_KEY.downloading;
  return { label: t(id, { defaultValue: entry.label }), cls: entry.cls };
}

export function vdlIsActive(status: string | null | undefined): boolean {
  return (VDL_ACTIVE_STATUSES as readonly string[]).includes(status || '');
}

export function vdlIsFail(status: string | null | undefined): boolean {
  return (VDL_FAILED_STATUSES as readonly string[]).includes(status || '');
}

/** A failed or cancelled row: 'Remove from list' and 'Clear failed' take it. */
export function vdlIsRemovable(status: string | null | undefined): boolean {
  return (VDL_REMOVABLE_STATUSES as readonly string[]).includes(status || '');
}

/** The old page's pill matching: 'all' | 'active' | 'completed' | 'failed'. */
export function vdlMatchesFilter(status: string | null | undefined, filter: VdlFilter): boolean {
  return (
    filter === 'all' ||
    (filter === 'active' && vdlIsActive(status)) ||
    (filter === 'completed' && status === 'completed') ||
    (filter === 'failed' && vdlIsFail(status))
  );
}

/** Which of the three top-level views a value belongs to. */
export function vdlViewOf(view: VdlView): VdlView {
  return view;
}

/* ── search_ctx ────────────────────────────────────────────────────────── */

/** The download's search_ctx (peer/season/episode/channel/…) — string or object. */
export function vdlParseCtx(d: Pick<VdlDownload, 'search_ctx'>): VdlSearchCtx {
  try {
    const raw = d.search_ctx;
    if (!raw) return {};
    const parsed = (typeof raw === 'string' ? JSON.parse(raw) : raw) as Record<string, unknown>;
    const num = (v: unknown): number | null => {
      if (v == null || v === '') return null;
      const n = Number(v);
      return Number.isFinite(n) ? n : null;
    };
    return {
      season: num(parsed.season),
      episode: num(parsed.episode),
      scope: typeof parsed.scope === 'string' ? parsed.scope : null,
      peer: (parsed.peer as VdlSearchCtx['peer']) ?? null,
      channel: typeof parsed.channel === 'string' ? parsed.channel : null,
      channel_title: typeof parsed.channel_title === 'string' ? parsed.channel_title : null,
      channel_id: typeof parsed.channel_id === 'string' ? parsed.channel_id : null,
      published_at: typeof parsed.published_at === 'string' ? parsed.published_at : null,
      description: typeof parsed.description === 'string' ? parsed.description : null,
      tmdb_id: num(parsed.tmdb_id),
    };
  } catch {
    return {};
  }
}

/* ── season-pack grouping ───────────────────────────────────────────────── */

/**
 * A season PACK belongs to the same group as the episodes it produces: it is
 * the batch. `is_pack` comes from the server; the search_ctx fallback only
 * covers a payload from an older build.
 */
export function vdlIsPackRow(d: VdlDownload): boolean {
  if (typeof d.is_pack === 'boolean') return d.is_pack;
  const c = vdlParseCtx(d);
  const scope = (c.scope || '').toLowerCase();
  if (scope === 'season' || scope === 'series') return true;
  return (d.kind || '').toLowerCase() === 'show' && c.season != null && c.episode == null;
}

/** Downloads of the same show + season (or whole-series pack) collapse into one parent card. */
export function vdlGroupKey(d: VdlDownload): string | null {
  const k = (d.kind || '').toLowerCase();
  if (k !== 'show' && k !== 'series' && k !== 'season') return null;
  const c = vdlParseCtx(d);
  if (c.season == null) {
    if (vdlIsPackRow(d) || k === 'series') {
      return `g:${d.media_id ?? d.title ?? '?'}:series`;
    }
    return null;
  }
  if (c.episode == null && !vdlIsPackRow(d)) return null;
  return `g:${d.media_id ?? d.title ?? '?'}:s${c.season}`;
}

/**
 * Split a group's rows into its batch head (the pack, if any), the episode
 * cards, and any other packs of the same season.
 *
 * A season can hold more than one pack: a cancelled or failed grab and the one
 * that replaced it. The live one is the head. The others are rows of their own,
 * not episodes: counted as episodes, a failed old pack read "0 of 1 imported,
 * 1 failed" while the new one downloaded with no row saying so (#2397).
 */
export function vdlSplitGroup(members: VdlDownload[]): {
  pack: VdlDownload | null;
  episodes: VdlDownload[];
  otherPacks: VdlDownload[];
} {
  const packs: VdlDownload[] = [];
  const episodes: VdlDownload[] = [];
  for (const d of members || []) {
    if (vdlIsPackRow(d)) packs.push(d);
    else episodes.push(d);
  }
  const pack = packs.find((d) => vdlIsActive(d.status)) ?? packs[0] ?? null;
  return { pack, episodes, otherPacks: packs.filter((d) => d !== pack) };
}

/**
 * One row per episode for a group's tally: the live grab, else the finished
 * one, else the newest. A cancelled episode grabbed again is one episode, not
 * one failed and one downloading (#2397). Every row still lists.
 */
export function vdlTallyEpisodes(
  episodes: VdlDownload[],
  pack: VdlDownload | null = null,
): VdlDownload[] {
  const rank = (d: VdlDownload) => (vdlIsActive(d.status) ? 2 : d.status === 'completed' ? 1 : 0);
  // a live pack replaces the episodes that were cancelled or failed before it:
  // they are not this season's failures any more (#2749)
  const packLive = Boolean(pack && vdlIsActive(pack.status));
  // import_failed is a file waiting for a hand, never replaced by the pack
  const replaced = (d: VdlDownload) =>
    packLive && (d.status === 'failed' || d.status === 'cancelled');
  const best = new Map<number, VdlDownload>();
  for (const d of episodes) {
    if (replaced(d)) continue;
    const n = vdlParseCtx(d).episode;
    if (n == null) continue;
    const had = best.get(n);
    if (!had || rank(d) > rank(had)) best.set(n, d);
  }
  return episodes.filter((d) => {
    if (replaced(d)) return false;
    const n = vdlParseCtx(d).episode;
    return n == null || best.get(n) === d;
  });
}

/**
 * The rows a group's body lists: the pack while it has no episodes or isn't
 * done, then its episodes, then any other packs of the season.
 *
 * A finished pack's episodes are its own rows, so it steps back. One still
 * downloading next to episodes grabbed before it (cancelled to take the pack
 * instead) was listed nowhere: the season read as its cancelled episodes
 * while the pack downloaded unseen (#2749).
 */
export function vdlGroupRows(members: VdlDownload[]): VdlDownload[] {
  const { pack, episodes, otherPacks } = vdlSplitGroup(members);
  const head = pack && (!episodes.length || pack.status !== 'completed') ? [pack] : [];
  return [...head, ...episodes, ...otherPacks];
}

/**
 * A group is worth drawing when it has ≥2 rows, OR when a pack is present —
 * a pack that has downloaded but imported nothing yet is still a batch, and
 * showing it as a bare card was the bug this fixes.
 */
export function vdlGroupWorthy(members: VdlDownload[]): boolean {
  return members.length >= 2 || vdlSplitGroup(members).pack !== null;
}

/* ── formatting ────────────────────────────────────────────────────────── */

/** where a download comes from: a friend's name says it all */
export function vdlFrom(
  d: { username?: string | null; source?: string | null },
  t: TFunction = i18nT,
): string {
  if (d.source === 'friend')
    return (
      d.username || t('downloads.vdlHelpers.friendServer', { defaultValue: "A friend's server" })
    );
  return [d.username, d.source].filter(Boolean).join(' · ');
}

export function vdlFmtSize(bytes: number | null | undefined): string {
  const gb = (bytes || 0) / (1024 * 1024 * 1024);
  return gb >= 0.1
    ? `${Math.round(gb * 10) / 10} GB`
    : `${Math.round((bytes || 0) / (1024 * 1024))} MB`;
}

export function vdlFmtElapsed(ms: number | null | undefined): string {
  const total = Math.floor((ms || 0) / 1000);
  const m = Math.floor(total / 60);
  const s = total % 60;
  return m ? `${m}m${s < 10 ? '0' : ''}${s}s` : `${s}s`;
}

export function vdlFmtRuntime(minutes: number | null | undefined): string {
  const m = parseInt(String(minutes), 10);
  if (!m) return '';
  const h = Math.floor(m / 60);
  const mm = m % 60;
  return h ? `${h}h${mm ? ` ${mm}m` : ''}` : `${mm}m`;
}

export function vdlFmtViews(n: number | null | undefined): string {
  const v = Number(n) || 0;
  if (v >= 1e6) return `${Math.round(v / 1e5) / 10}M`;
  if (v >= 1e3) return `${Math.round(v / 100) / 10}K`;
  return String(v);
}

export function vdlFmtSpeed(bps: number | null | undefined): string {
  const b = Number(bps) || 0;
  if (!b) return '';
  return b >= 1e6 ? `${Math.round(b / 1e5) / 10} MB/s` : `${Math.max(1, Math.round(b / 1e3))} KB/s`;
}

/** Remaining-time estimate from the monitor (slskd averageSpeed / client eta). */
export function vdlFmtEta(secs: number | null | undefined, t: TFunction = i18nT): string {
  const s = parseInt(String(secs), 10);
  if (!s || s <= 0 || Number.isNaN(s)) return '';
  if (s < 60)
    return t('downloads.vdlHelpers.etaSeconds', { defaultValue: '~{{secs}}s left', secs: s });
  if (s < 3600)
    return t('downloads.vdlHelpers.etaMinutes', {
      defaultValue: '~{{mins}}m left',
      mins: Math.round(s / 60),
    });
  return t('downloads.vdlHelpers.etaHours', {
    defaultValue: '~{{hours}}h {{mins}}m left',
    hours: Math.floor(s / 3600),
    mins: Math.round((s % 3600) / 60),
  });
}

export function vdlPad2(n: number | null | undefined): string {
  const v = parseInt(String(n), 10) || 0;
  return (v < 10 ? '0' : '') + v;
}

/** Human age for the recycle bin ("age_seconds" → "3h ago"). */
export function vdlFmtAge(sec: number | null | undefined, t: TFunction = i18nT): string {
  if (sec == null) return t('downloads.vdlHelpers.ageUnknown', { defaultValue: 'age unknown' });
  const s = Number(sec);
  if (s < 3600)
    return t('downloads.vdlHelpers.ageMinutes', {
      count: Math.max(1, Math.round(s / 60)),
      defaultValue_one: '{{count}}m ago',
      defaultValue_other: '{{count}}m ago',
    });
  if (s < 86400)
    return t('downloads.vdlHelpers.ageHours', {
      count: Math.round(s / 3600),
      defaultValue_one: '{{count}}h ago',
      defaultValue_other: '{{count}}h ago',
    });
  return t('downloads.vdlHelpers.ageDays', {
    count: Math.round(s / 86400),
    defaultValue_one: '{{count}}d ago',
    defaultValue_other: '{{count}}d ago',
  });
}

/** Byte size with units, for the recycle bin ("—" when unknown). */
export function vdlFmtBytes(bytes: number | null | undefined): string {
  const b = Number(bytes) || 0;
  if (b <= 0) return '';
  const u = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  let v = b;
  while (v >= 1024 && i < u.length - 1) {
    v /= 1024;
    i += 1;
  }
  return `${v.toFixed(v >= 10 || i === 0 ? 0 : 1)} ${u[i]}`;
}

/** The bin's count line: "3 files", or "1 folder · 2 files" once a whole
 *  title folder (Delete Show / Delete Movie) is in it. */
export function vdlBinCountLabel(
  items: { is_folder?: boolean | null }[],
  t: TFunction = i18nT,
): string {
  const folders = items.filter((e) => e.is_folder).length;
  const files = items.length - folders;
  const part = (n: number, key: string, one: string, other: string) =>
    t(key, { count: n, defaultValue_one: one, defaultValue_other: other });
  const filePart = part(
    files,
    'downloads.vdlHelpers.binFiles',
    '{{count}} file',
    '{{count}} files',
  );
  if (!folders) return filePart;
  const folderPart = part(
    folders,
    'downloads.vdlHelpers.binFolders',
    '{{count}} folder',
    '{{count}} folders',
  );
  return files ? `${folderPart} · ${filePart}` : folderPart;
}

/* ── meta URLs ─────────────────────────────────────────────────────────── */

/**
 * The lazy detail URL for an expanded card: TMDB for movie/TV, the cached
 * YouTube metadata for youtube rows. media_id is a TMDB id only when
 * media_source says 'tmdb'. Anything else (an owned re-grab, or a row with no
 * media_source, which is a library id too) uses the TMDB id the grab put in
 * its search context, or null: the drawer then renders the download facts
 * without it. Reading a library id as a TMDB id showed a different show
 * (library show 37 is TMDB's Seven of One, #2176).
 */
export function vdlMetaURL(d: VdlDownload): string | null {
  const t = vdlRowType(d);
  if (t === 'youtube')
    return `/api/video/downloads/yt-meta/${encodeURIComponent(String(d.media_id))}`;
  const c = vdlParseCtx(d);
  const tmdb = d.media_source === 'tmdb' ? d.media_id : c.tmdb_id;
  if (tmdb == null || tmdb === '') return null;
  const kind = t === 'movie' ? 'movie' : 'show';
  let url = `/api/video/downloads/meta/${kind}/${encodeURIComponent(String(tmdb))}`;
  if (d.kind === 'episode') {
    if (c.season != null && c.episode != null)
      url += `?season=${encodeURIComponent(c.season)}&episode=${encodeURIComponent(c.episode)}`;
  }
  return url;
}

/* ── history modal formatting ──────────────────────────────────────────── */

/** History-row size: 1 decimal only at GB and up (the history modal's rule). */
export function vdlFmtHistorySize(b: number | null | undefined): string {
  const v = Number(b) || 0;
  if (v <= 0) return '';
  const u = ['B', 'KB', 'MB', 'GB', 'TB'];
  const i = Math.min(u.length - 1, Math.floor(Math.log(v) / Math.log(1024)));
  return `${(v / Math.pow(1024, i)).toFixed(i >= 3 ? 1 : 0)} ${u[i]}`;
}

const VDL_MONTHS = [
  'Jan',
  'Feb',
  'Mar',
  'Apr',
  'May',
  'Jun',
  'Jul',
  'Aug',
  'Sep',
  'Oct',
  'Nov',
  'Dec',
];

/** "2026-10-11 14:30:00" → "Oct 11, 2026 · 14:30". */
export function vdlFmtWhen(iso: string | null | undefined): string {
  if (!iso) return '';
  const p = String(iso).replace('T', ' ').split(/[- :]/);
  if (p.length < 3) return String(iso);
  const mo = VDL_MONTHS[(+p[1] || 1) - 1];
  const t = p.length >= 5 ? ` · ${p[3]}:${p[4]}` : '';
  return `${mo} ${+p[2]}, ${p[0]}${t}`;
}

/** "2026-10-11" — the day-grouping key for the timeline. */
export function vdlDayKey(iso: string | null | undefined): string {
  const p = String(iso || '')
    .replace('T', ' ')
    .split(/[- :]/);
  if (p.length < 3) return '';
  return `${p[0]}-${p[1]}-${p[2]}`;
}

/** "2026-10-11 14:30:00" → "Oct 11, 2026" (the day header). */
export function vdlDayLabel(iso: string | null | undefined, t: TFunction = i18nT): string {
  const p = String(iso || '')
    .replace('T', ' ')
    .split(/[- :]/);
  if (p.length < 3) return t('downloads.vdlHelpers.dayEarlier', { defaultValue: 'Earlier' });
  return `${VDL_MONTHS[(+p[1] || 1) - 1]} ${+p[2]}, ${p[0]}`;
}

/** History outcome → [label, css class]. */
export function vdlHistoryOutcome(
  outcome: string | null | undefined,
  t: TFunction = i18nT,
): [string, string] {
  switch (outcome) {
    case 'import_failed':
      return [
        t('downloads.vdlHelpers.outcomeNeedsImport', { defaultValue: 'Needs import' }),
        'vdh-oc--warn',
      ];
    case 'failed':
      return [t('downloads.vdlHelpers.outcomeFailed', { defaultValue: 'Failed' }), 'vdh-oc--fail'];
    case 'cancelled':
      return [
        t('downloads.vdlHelpers.outcomeCancelled', { defaultValue: 'Cancelled' }),
        'vdh-oc--muted',
      ];
    default:
      return [
        t('downloads.vdlHelpers.outcomeImported', { defaultValue: 'Imported' }),
        'vdh-oc--ok',
      ];
  }
}

/* ── row text ──────────────────────────────────────────────────────────── */

/** The collapsed card's title — episodes disambiguate with SxxExx. */
export function vdlCardTitle(d: VdlDownload, t: TFunction = i18nT): string {
  const ctx = vdlParseCtx(d);
  const base =
    d.title ||
    d.release_title ||
    t('downloads.vdlHelpers.cardDownload', { defaultValue: 'Download' });
  if (ctx.season != null && ctx.episode != null) {
    const episode =
      d.title ||
      d.release_title ||
      t('downloads.vdlHelpers.cardEpisode', { defaultValue: 'Episode' });
    return `${episode} · S${vdlPad2(ctx.season)}E${vdlPad2(ctx.episode)}`;
  }
  return base + (d.year ? `  (${d.year})` : '');
}

/** "Movies" etc. can't be re-grabbed when cancelled deliberately / import-failed / YouTube. */
export function vdlIsRetryable(d: VdlDownload): boolean {
  return d.status === 'failed' && Boolean(d.username) && Boolean(d.filename);
}

/** The block-release button: failed/import_failed, not YouTube, known release. */
export function vdlCanBlock(d: VdlDownload): boolean {
  return (
    (d.status === 'failed' || d.status === 'import_failed') &&
    vdlType(d.kind) !== 'youtube' &&
    Boolean(d.username) &&
    Boolean(d.filename)
  );
}

/** Strip the timestamp prefix the bin names carry ("20260101_120000_(1)_name" → "name"). */
export function vdlBinDisplayName(name: string): string {
  return name.replace(/^\d{8}_\d{6}_(\(\d+\)_)?/, '');
}

/** Blocklist row's "what" line: release title, filename, uploader, or unknown. */
export function vdlBlockWhat(b: VdlBlockEntry, t: TFunction = i18nT): string {
  return (
    b.release_title ||
    b.filename ||
    b.username ||
    t('downloads.vdlHelpers.unknownRelease', { defaultValue: 'Unknown release' })
  );
}

/** Blocklist row's "S01E02"-style suffix. */
export function vdlBlockSxe(b: VdlBlockEntry): string {
  return b.season_number != null && b.episode_number != null
    ? `S${vdlPad2(b.season_number)}E${vdlPad2(b.episode_number)}`
    : '';
}

/* ── languages (#2120) ─────────────────────────────────────────────────── */

/**
 * The release's languages in scene shorthand, for the tag under the quality
 * one: "MULTi FR · FR subs", "FR", "EN subs", "subs". Empty when the name tags
 * nothing, which usually means the original audio only.
 */
export function vdlLangLabel(l: VdlReleaseLangs | null | undefined): string {
  if (!l) return '';
  const up = (codes: string[] | undefined) => (codes ?? []).map((c) => c.toUpperCase()).join(' ');
  const audio = up(l.audio);
  const parts: string[] = [];
  if (l.multi) parts.push(audio ? `MULTi ${audio}` : 'MULTi');
  else if (audio) parts.push(audio);
  const subs = up(l.subs);
  if (subs) parts.push(`${subs} subs`);
  else if (l.subbed) parts.push('subs');
  return parts.join(' · ');
}
