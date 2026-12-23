/**
 * Download Origins modal - ported from webui/static/origin-history.js.
 *
 * "What did the watchlist / playlist syncs download?" One modal, two tabs,
 * opened from the Watchlist page (watchlist tab) and the Sync page (playlists
 * tab). Entries come from library_history rows stamped with origin provenance
 * at the import chokepoint (core/downloads/origin.py). Delete removes the
 * file on disk, the library track row, and the history entries.
 *
 * NOTE: keeps the vanilla's native confirm() for the delete prompt - a 1:1
 * port does not smuggle in a UX change. Converting it to showConfirmDialog is
 * its own follow-up.
 */

import { getLanguage, t as i18nT } from '@/i18n';

import { escapeHtml, toast } from './html';

type OriginTab = 'watchlist' | 'playlist';

interface OriginEntry {
  id: number;
  title?: string;
  artist_name?: string;
  album_name?: string;
  quality?: string;
  thumb_url?: string;
  file_path?: string;
  created_at?: string;
  origin_context?: string;
}

let _originModalEl: HTMLDivElement | null = null;
let _originActiveTab: OriginTab = 'watchlist';
let _originEntries: OriginEntry[] = [];
let _originSelected = new Set<number>();

export function openDownloadOriginsModal(tab?: string): void {
  _originActiveTab = tab === 'playlist' ? 'playlist' : 'watchlist';
  _originSelected = new Set();
  if (!_originModalEl) {
    _originModalEl = document.createElement('div');
    _originModalEl.className = 'modal-overlay origin-modal-overlay';
    const cleanerLink = `<a href="/tools?job=expired_download_cleaner" class="origin-modal-link">${escapeHtml(
      i18nT('sync.origins.expiredDownloadCleaner', { defaultValue: 'Expired Download Cleaner' }),
    )}</a>`;
    const cleanerHint = i18nT('sync.origins.cleanerHint', {
      defaultValue:
        'Want these cleaned up automatically? The {{link}} removes ones nobody played or favourited, after a retention window you set.',
      link: cleanerLink,
    });
    _originModalEl.innerHTML = `
            <div class="origin-modal">
                <div class="origin-modal-head">
                    <div>
                        <h2 class="origin-modal-title">${i18nT('sync.origins.title', { defaultValue: 'Download Origins' })}</h2>
                        <p class="origin-modal-sub">${i18nT('sync.origins.subtitle', { defaultValue: 'What your watchlist and playlist syncs have downloaded.' })}</p>
                        <!-- Anyone reading this list is already asking "do these
                             stay forever?" — and the answer is a repair job that
                             ships disabled and is buried among ~20 others, which
                             is why the feature keeps getting requested as if it
                             did not exist. A plain href because Tools is a React
                             route and this modal is vanilla; a full load is
                             heavier than a soft nav but cannot break. -->
                        <p class="origin-modal-sub origin-modal-hint">
                            ${cleanerHint}
                        </p>
                    </div>
                    <button class="origin-modal-close" onclick="closeDownloadOriginsModal()" aria-label="${i18nT('sync.origins.close', { defaultValue: 'Close' })}">✕</button>
                </div>
                <div class="origin-modal-tabs">
                    <button class="origin-tab" data-tab="watchlist" onclick="switchDownloadOriginTab('watchlist')">
                        ${i18nT('sync.origins.tabWatchlist', { defaultValue: 'Watchlist' })} <span class="origin-tab-count" id="origin-count-watchlist"></span>
                    </button>
                    <button class="origin-tab" data-tab="playlist" onclick="switchDownloadOriginTab('playlist')">
                        ${i18nT('sync.origins.tabPlaylists', { defaultValue: 'Playlists' })} <span class="origin-tab-count" id="origin-count-playlist"></span>
                    </button>
                    <div class="origin-toolbar">
                        <label class="origin-select-all">
                            <input type="checkbox" id="origin-select-all" onchange="toggleAllOriginEntries(this.checked)"> ${i18nT('sync.origins.selectAll', { defaultValue: 'All' })}
                        </label>
                        <button class="origin-delete-btn" id="origin-delete-selected"
                                onclick="deleteSelectedOriginEntries()" disabled>${i18nT('sync.origins.deleteSelected', { defaultValue: 'Delete Selected' })}</button>
                    </div>
                </div>
                <div class="origin-modal-body" id="origin-modal-body"></div>
            </div>`;
    _originModalEl.addEventListener('click', (e) => {
      if (e.target === _originModalEl) closeDownloadOriginsModal();
    });
    document.body.appendChild(_originModalEl);
  }
  _originModalEl.classList.remove('hidden');
  _refreshOriginTabs();
  void _loadOriginEntries();
}

export function closeDownloadOriginsModal(): void {
  if (_originModalEl) _originModalEl.classList.add('hidden');
}

export function switchDownloadOriginTab(tab: string): void {
  if (tab === _originActiveTab) return;
  _originActiveTab = tab as OriginTab;
  _originSelected = new Set();
  _refreshOriginTabs();
  void _loadOriginEntries();
}

function _refreshOriginTabs(): void {
  _originModalEl!.querySelectorAll<HTMLElement>('.origin-tab').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.tab === _originActiveTab);
  });
  const selAll = document.getElementById('origin-select-all') as HTMLInputElement | null;
  if (selAll) selAll.checked = false;
  _updateOriginDeleteButton();
}

async function _loadOriginEntries(): Promise<void> {
  const body = document.getElementById('origin-modal-body')!;
  body.innerHTML = `<div class="origin-modal-loading">${i18nT('sync.origins.loading', { defaultValue: 'Loading…' })}</div>`;
  try {
    const resp = await fetch(`/api/download-origins?origin=${_originActiveTab}&limit=500`);
    const data = (await resp.json()) as {
      success?: boolean;
      error?: string;
      entries?: OriginEntry[];
      total?: number;
    };
    if (!data.success)
      throw new Error(
        data.error || i18nT('sync.origins.failedToLoad', { defaultValue: 'Failed to load' }),
      );
    _originEntries = data.entries || [];
    const countEl = document.getElementById(`origin-count-${_originActiveTab}`);
    if (countEl) countEl.textContent = data.total ? `(${data.total})` : '';
    _renderOriginEntries();
  } catch (err) {
    body.innerHTML = `<div class="origin-modal-empty">${i18nT('sync.origins.couldNotLoad', {
      defaultValue: "Couldn't load: {{message}}",
      message: escapeHtml((err as Error).message),
    })}</div>`;
  }
}

function _renderOriginEntries(): void {
  const body = document.getElementById('origin-modal-body')!;
  if (!_originEntries.length) {
    const what =
      _originActiveTab === 'watchlist'
        ? i18nT('sync.origins.emptyWatchlist', {
            defaultValue:
              'No watchlist-triggered downloads recorded yet. New watchlist downloads will appear here.',
          })
        : i18nT('sync.origins.emptyPlaylist', {
            defaultValue:
              'No playlist-triggered downloads recorded yet. New playlist sync downloads will appear here.',
          });
    body.innerHTML = `<div class="origin-modal-empty">${what}</div>`;
    return;
  }
  const ctxLabel =
    _originActiveTab === 'watchlist'
      ? i18nT('sync.origins.contextWatchlistArtist', { defaultValue: 'Watchlist artist' })
      : i18nT('sync.origins.contextPlaylist', { defaultValue: 'Playlist' });

  const entryRow = (e: OriginEntry) => {
    const checked = _originSelected.has(e.id) ? 'checked' : '';
    const thumb = e.thumb_url
      ? `<img class="library-history-thumb" src="${escapeHtml(e.thumb_url)}" alt="" loading="lazy"
                    onerror="this.outerHTML='<div class=\\'library-history-thumb-placeholder\\'>🎵</div>'">`
      : '<div class="library-history-thumb-placeholder">🎵</div>';
    const fname = (e.file_path || '').split(/[\\/]/).pop();
    return `<div class="library-history-entry origin-entry" data-id="${e.id}">
            <input type="checkbox" class="origin-entry-check" ${checked}
                   onchange="toggleOriginEntry(${e.id}, this.checked)">
            ${thumb}
            <div class="library-history-entry-content">
                <div class="library-history-entry-row1">
                    <div class="library-history-entry-text">
                        <div class="library-history-entry-title">${escapeHtml(e.title || i18nT('sync.origins.unknownTitle', { defaultValue: 'Unknown' }))}</div>
                        <div class="library-history-entry-meta">${escapeHtml(e.artist_name || '')}${e.album_name ? ' — ' + escapeHtml(e.album_name) : ''}</div>
                    </div>
                    ${e.quality ? `<span class="library-history-badge">${escapeHtml(e.quality)}</span>` : ''}
                    <div class="library-history-entry-time">${escapeHtml(_originFormatTime(e.created_at))}</div>
                    <button class="lh-audit-btn origin-row-delete" title="${i18nT('sync.origins.deleteFileTitle', { defaultValue: 'Delete this file + entry' })}"
                            onclick="deleteSelectedOriginEntries(${e.id})">${i18nT('sync.origins.deleteAction', { defaultValue: 'Delete' })}</button>
                    <button class="lh-audit-btn origin-row-remove" title="${i18nT('sync.origins.removeEntryTitle', { defaultValue: 'Remove entry, keep the file' })}"
                            onclick="removeSelectedOriginEntries(${e.id})">${i18nT('sync.origins.removeAction', { defaultValue: 'Remove' })}</button>
                </div>
                ${fname ? `<div class="library-history-entry-source"><span class="lh-prov-label">${i18nT('sync.origins.fileLabel', { defaultValue: 'File:' })}</span> ${escapeHtml(fname)}</div>` : ''}
            </div>
        </div>`;
  };

  // #831: group entries by what triggered them (watchlist artist / playlist
  // name) instead of a flat list with a per-row badge. Entries arrive
  // newest-first, so groups order themselves by their newest download.
  const groups = new Map<string, OriginEntry[]>();
  for (const e of _originEntries) {
    const key = e.origin_context || '—';
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(e);
  }

  body.innerHTML = Array.from(groups.entries())
    .map(
      ([ctx, entries]) => `
        <div class="origin-group">
            <button type="button" class="origin-group-header" onclick="toggleOriginGroup(this)" title="${ctxLabel}">
                <span class="origin-group-caret">▾</span>
                <span class="origin-group-name">${escapeHtml(ctx)}</span>
                <span class="origin-group-count">${i18nT('sync.origins.groupTrackCount', {
                  count: entries.length,
                  defaultValue_one: '{{count}} track',
                  defaultValue_other: '{{count}} tracks',
                })}</span>
            </button>
            <div class="origin-group-body">${entries.map(entryRow).join('')}</div>
        </div>`,
    )
    .join('');
  _updateOriginDeleteButton();
}

export function toggleOriginGroup(btn: HTMLElement): void {
  const bodyEl = btn.parentElement!.querySelector('.origin-group-body') as HTMLElement | null;
  const caret = btn.querySelector('.origin-group-caret');
  if (!bodyEl) return;
  const open = bodyEl.style.display !== 'none';
  bodyEl.style.display = open ? 'none' : '';
  if (caret) caret.textContent = open ? '▸' : '▾';
}

export function toggleOriginEntry(id: number, on: boolean): void {
  if (on) _originSelected.add(id);
  else _originSelected.delete(id);
  _updateOriginDeleteButton();
}

export function toggleAllOriginEntries(on: boolean): void {
  _originSelected = on ? new Set(_originEntries.map((e) => e.id)) : new Set();
  _originModalEl!.querySelectorAll<HTMLInputElement>('.origin-entry-check').forEach((cb) => {
    cb.checked = on;
  });
  _updateOriginDeleteButton();
}

function _updateOriginDeleteButton(): void {
  const btn = document.getElementById('origin-delete-selected') as HTMLButtonElement | null;
  if (!btn) return;
  btn.disabled = _originSelected.size === 0;
  btn.textContent = _originSelected.size
    ? i18nT('sync.origins.deleteSelectedCount', {
        count: _originSelected.size,
        defaultValue: 'Delete Selected ({{count}})',
      })
    : i18nT('sync.origins.deleteSelected', { defaultValue: 'Delete Selected' });
}

export async function deleteSelectedOriginEntries(singleId?: number): Promise<void> {
  const ids = singleId !== undefined ? [singleId] : [..._originSelected];
  if (!ids.length) return;
  if (
    !confirm(
      i18nT('sync.origins.deleteConfirm', {
        count: ids.length,
        defaultValue_one:
          'Delete this track? This removes the audio file(s) from disk and the library entry.',
        defaultValue_other:
          'Delete these {{count}} tracks? This removes the audio file(s) from disk and the library entry.',
      }),
    )
  )
    return;
  try {
    const resp = await fetch('/api/download-origins/delete', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ids, delete_files: true }),
    });
    const data = (await resp.json()) as {
      success?: boolean;
      error?: string;
      removed?: number;
      files_deleted?: number;
      files_missing?: number;
      errors?: unknown[];
    };
    if (!data.success)
      throw new Error(
        data.error || i18nT('sync.origins.deleteFailed', { defaultValue: 'Delete failed' }),
      );
    let msg = i18nT('sync.origins.removedEntriesToast', {
      count: data.removed,
      defaultValue_one: 'Removed {{count}} entry',
      defaultValue_other: 'Removed {{count}} entries',
    });
    if (data.files_deleted)
      msg += i18nT('sync.origins.removedFilesSuffix', {
        count: data.files_deleted,
        defaultValue: ', deleted {{count}} file(s)',
      });
    if (data.files_missing)
      msg += i18nT('sync.origins.removedMissingSuffix', {
        count: data.files_missing,
        defaultValue: ' ({{count}} already gone)',
      });
    toast(msg, data.errors && data.errors.length ? 'warning' : 'success');
    if (data.errors && data.errors.length) console.warn('Origin delete errors:', data.errors);
    _originSelected = new Set();
    void _loadOriginEntries();
  } catch (err) {
    toast(
      i18nT('sync.origins.deleteFailedWithMessage', {
        defaultValue: 'Delete failed: {{message}}',
        message: (err as Error).message,
      }),
      'error',
    );
  }
}

export async function removeSelectedOriginEntries(singleId?: number): Promise<void> {
  const ids = singleId !== undefined ? [singleId] : [..._originSelected];
  if (!ids.length) return;
  if (
    !confirm(
      i18nT('sync.origins.removeConfirm', {
        count: ids.length,
        defaultValue_one:
          'Remove this track from download origins? The audio file(s) stay on disk.',
        defaultValue_other:
          'Remove these {{count}} tracks from download origins? The audio file(s) stay on disk.',
      }),
    )
  )
    return;
  try {
    const resp = await fetch('/api/download-origins/delete', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ids, delete_files: false }),
    });
    const data = (await resp.json()) as {
      success?: boolean;
      error?: string;
      removed?: number;
      errors?: unknown[];
    };
    if (!data.success)
      throw new Error(
        data.error || i18nT('sync.origins.removeFailed', { defaultValue: 'Remove failed' }),
      );
    toast(
      i18nT('sync.origins.removedEntriesKeptToast', {
        count: data.removed,
        defaultValue_one: 'Removed {{count}} entry (files kept)',
        defaultValue_other: 'Removed {{count}} entries (files kept)',
      }),
      data.errors && data.errors.length ? 'warning' : 'success',
    );
    if (data.errors && data.errors.length) console.warn('Origin remove errors:', data.errors);
    _originSelected = new Set();
    void _loadOriginEntries();
  } catch (err) {
    toast(
      i18nT('sync.origins.removeFailedWithMessage', {
        defaultValue: 'Remove failed: {{message}}',
        message: (err as Error).message,
      }),
      'error',
    );
  }
}

function _uiLocale(): string {
  const language = getLanguage();
  const tag = language && language !== 'en' ? language : 'en-US';
  try {
    new Intl.DateTimeFormat(tag);
    return tag;
  } catch {
    return 'en-US';
  }
}

function _originFormatTime(ts: string | undefined): string {
  if (!ts) return '';
  try {
    // SQLite CURRENT_TIMESTAMP is UTC without a zone marker.
    const d = new Date(String(ts).includes('T') ? ts : ts.replace(' ', 'T') + 'Z');
    if (isNaN(d.getTime())) return ts;
    return d.toLocaleString(_uiLocale(), {
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    });
  } catch {
    return ts;
  }
}
