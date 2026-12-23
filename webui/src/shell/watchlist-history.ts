/**
 * Watchlist Scan History modal (#831 round 2) - ported from
 * webui/static/watchlist-history.js.
 *
 * Every scan run is persisted server-side (watchlist_scan_runs) with its full
 * track ledger - the tracks the run ADDED to the wishlist plus the found-but-
 * skipped ones. This modal lists past runs (newest first) and expands each
 * into its ledger. Note: this is what the watchlist PUT IN THE WISHLIST - the
 * watchlist never downloads; downloaded tracks live in Download Origins.
 */

import { getLanguage, t as i18nT } from '@/i18n';

import { escapeHtml } from './html';

interface WlhRun {
  run_id: string;
  status?: string;
  started_at?: string;
  completed_at?: string;
  artists_scanned?: number;
  tracks_found?: number;
  tracks_added?: number;
}

interface WlhEvent {
  status?: string;
  track_name?: string;
  artist_name?: string;
  album_name?: string;
  album_image_url?: string;
}

let _wlhModalEl: HTMLDivElement | null = null;
let _wlhRuns: WlhRun[] = [];
const _wlhEventsCache = new Map<string, WlhEvent[]>();

export function openWatchlistHistoryModal(): void {
  if (!_wlhModalEl) {
    _wlhModalEl = document.createElement('div');
    _wlhModalEl.className = 'modal-overlay origin-modal-overlay';
    _wlhModalEl.innerHTML = `
            <div class="origin-modal">
                <div class="origin-modal-head">
                    <div>
                        <h2 class="origin-modal-title">${i18nT('sync.origins.scanHistoryTitle', { defaultValue: 'Scan History' })}</h2>
                        <p class="origin-modal-sub">${i18nT('sync.origins.scanHistorySubtitle', { defaultValue: 'Every watchlist scan and the tracks it added to your wishlist.' })}</p>
                    </div>
                    <button class="origin-modal-close" onclick="closeWatchlistHistoryModal()" aria-label="${i18nT('sync.origins.close', { defaultValue: 'Close' })}">✕</button>
                </div>
                <div class="origin-modal-body" id="wlh-modal-body"></div>
            </div>`;
    _wlhModalEl.addEventListener('click', (e) => {
      if (e.target === _wlhModalEl) closeWatchlistHistoryModal();
    });
    document.body.appendChild(_wlhModalEl);
  }
  _wlhModalEl.classList.remove('hidden');
  void _wlhLoadRuns();
}

export function closeWatchlistHistoryModal(): void {
  if (_wlhModalEl) _wlhModalEl.classList.add('hidden');
}

async function _wlhLoadRuns(): Promise<void> {
  const body = document.getElementById('wlh-modal-body')!;
  body.innerHTML = `<div class="origin-modal-loading">${i18nT('sync.origins.loading', { defaultValue: 'Loading…' })}</div>`;
  try {
    const resp = await fetch('/api/watchlist/scan/history?limit=50');
    const data = (await resp.json()) as { success?: boolean; error?: string; runs?: WlhRun[] };
    if (!data.success)
      throw new Error(
        data.error || i18nT('sync.origins.failedToLoad', { defaultValue: 'Failed to load' }),
      );
    _wlhRuns = data.runs || [];
    _wlhRenderRuns();
  } catch (err) {
    body.innerHTML = `<div class="origin-modal-empty">${i18nT('sync.origins.couldNotLoad', {
      defaultValue: "Couldn't load: {{message}}",
      message: escapeHtml((err as Error).message),
    })}</div>`;
  }
}

function _wlhRenderRuns(): void {
  const body = document.getElementById('wlh-modal-body')!;
  if (!_wlhRuns.length) {
    body.innerHTML = `<div class="origin-modal-empty">${i18nT('sync.origins.noScansYet', {
      defaultValue: 'No scans recorded yet. Run a watchlist scan and it will appear here.',
    })}</div>`;
    return;
  }
  body.innerHTML = _wlhRuns
    .map((r) => {
      const when = _wlhFormatDate(r.completed_at || r.started_at);
      const cancelled = r.status === 'cancelled';
      return `<div class="wlh-run" data-run="${escapeHtml(r.run_id)}">
            <button type="button" class="wlh-run-header" onclick="toggleWatchlistHistoryRun('${escapeHtml(r.run_id)}', this)">
                <span class="origin-group-caret">▸</span>
                <span class="wlh-run-when">${escapeHtml(when)}</span>
                ${cancelled ? `<span class="wlh-run-status cancelled">${i18nT('sync.origins.statusCancelled', { defaultValue: 'cancelled' })}</span>` : ''}
                <span class="wlh-run-stats">
                    <span class="wlh-run-stat">${r.artists_scanned || 0}<i>${i18nT('sync.origins.statArtists', { defaultValue: 'artists' })}</i></span>
                    <span class="wlh-run-stat">${r.tracks_found || 0}<i>${i18nT('sync.origins.statFound', { defaultValue: 'found' })}</i></span>
                    <span class="wlh-run-stat added">${r.tracks_added || 0}<i>${i18nT('sync.origins.statAdded', { defaultValue: 'added' })}</i></span>
                </span>
            </button>
            <div class="wlh-run-body" style="display: none;"></div>
        </div>`;
    })
    .join('');
}

export async function toggleWatchlistHistoryRun(runId: string, btn: HTMLElement): Promise<void> {
  const runEl = btn.closest('.wlh-run')!;
  const bodyEl = runEl.querySelector('.wlh-run-body') as HTMLElement;
  const caret = btn.querySelector('.origin-group-caret');
  const open = bodyEl.style.display !== 'none';
  if (open) {
    bodyEl.style.display = 'none';
    if (caret) caret.textContent = '▸';
    return;
  }
  bodyEl.style.display = '';
  if (caret) caret.textContent = '▾';

  if (!_wlhEventsCache.has(runId)) {
    bodyEl.innerHTML = `<div class="origin-modal-loading">${i18nT('sync.origins.loading', { defaultValue: 'Loading…' })}</div>`;
    try {
      const resp = await fetch(`/api/watchlist/scan/history/${encodeURIComponent(runId)}/tracks`);
      const data = (await resp.json()) as { success?: boolean; events?: WlhEvent[] };
      _wlhEventsCache.set(runId, data.success ? data.events || [] : []);
    } catch {
      _wlhEventsCache.set(runId, []);
    }
  }
  bodyEl.innerHTML = _wlhRenderEvents(_wlhEventsCache.get(runId)!);
}

function _wlhRenderEvents(events: WlhEvent[]): string {
  if (!events.length) {
    return `<div class="origin-modal-empty wlh-empty">${i18nT('sync.origins.noNewTracks', { defaultValue: 'No new tracks were found by this scan.' })}</div>`;
  }
  const added = events.filter((e) => e.status === 'added');
  const skipped = events.filter((e) => e.status !== 'added');

  const row = (e: WlhEvent) => `
        <div class="watchlist-live-addition-item wlh-track">
            <img src="${escapeHtml(e.album_image_url || '')}" alt="" onerror="this.style.display='none';" />
            <div class="watchlist-live-addition-item-info">
                <div class="watchlist-live-addition-item-track">${escapeHtml(e.track_name || '')}</div>
                <div class="watchlist-live-addition-item-artist">${escapeHtml(e.artist_name || '')}${e.album_name ? ' — ' + escapeHtml(e.album_name) : ''}</div>
            </div>
            ${
              e.status === 'added'
                ? `<span class="watchlist-scan-track-badge added">${i18nT('sync.origins.badgeAdded', { defaultValue: 'added' })}</span>`
                : `<span class="watchlist-scan-track-badge skipped">${i18nT('sync.origins.badgeSkipped', { defaultValue: 'skipped' })}</span>`
            }
        </div>`;

  const section = (label: string, list: WlhEvent[]) =>
    list.length
      ? `<div class="watchlist-scan-tracks-section">${label} (${list.length})</div>${list.map(row).join('')}`
      : '';

  return (
    section(i18nT('sync.origins.sectionAdded', { defaultValue: 'Added to wishlist' }), added) +
    section(
      i18nT('sync.origins.sectionSkipped', {
        defaultValue: 'Found but skipped — already queued or blocklisted',
      }),
      skipped,
    )
  );
}

function _wlhLocale(): string {
  const language = getLanguage();
  const tag = language && language !== 'en' ? language : 'en-US';
  try {
    new Intl.DateTimeFormat(tag);
    return tag;
  } catch {
    return 'en-US';
  }
}

function _wlhFormatDate(ts: string | undefined): string {
  if (!ts) return i18nT('sync.origins.unknownTime', { defaultValue: 'Unknown time' });
  try {
    const d = new Date(ts);
    if (isNaN(d.getTime())) return ts;
    return d.toLocaleString(_wlhLocale(), {
      month: 'short',
      day: 'numeric',
      hour: 'numeric',
      minute: '2-digit',
    });
  } catch {
    return ts;
  }
}
