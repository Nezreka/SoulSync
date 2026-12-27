/**
 * Blocklist modal - ported from webui/static/blocklist.js (first TS shell port).
 *
 * A proper artist/album/track blacklist. Search the active metadata source,
 * block by ID (cross-source matched in the background so a ban survives a
 * source switch), and manage existing bans. Opened from the Watchlist page.
 * Distinct from the download-source blacklist.
 *
 * Behavior is a 1:1 transcription of the vanilla file. DOM lookups the
 * vanilla assumed non-null keep that assumption (`!`), so a missing element
 * still throws instead of silently doing nothing. escapeHtml/showToast are
 * consumed through window at call time, exactly as the classic script
 * resolved them through the global scope chain.
 */

import { t as i18nT } from '@/i18n';

import { escapeHtml as _esc, toast as _toast } from './html';

type BlocklistEntityType = 'artist' | 'album' | 'track';

interface BlocklistSearchResult {
  id?: string | number;
  name?: string;
  image?: string;
  extra?: string;
  provider?: string;
}

interface BlocklistSearchResponse {
  success?: boolean;
  error?: string;
  source?: string;
  results?: BlocklistSearchResult[];
}

interface BlocklistEntry {
  id: number;
  name: string;
  parent_name?: string;
  match_status?: string;
  spotify_id?: string | null;
  itunes_id?: string | null;
  deezer_id?: string | null;
  musicbrainz_id?: string | null;
}

interface BlocklistListResponse {
  success?: boolean;
  error?: string;
  entries?: BlocklistEntry[];
}

let _blEntityType: BlocklistEntityType = 'artist'; // active tab
let _blSearchSeq = 0; // guards against out-of-order search results

/** The search box placeholder for the active tab. */
function _blSearchPlaceholder(): string {
  if (_blEntityType === 'album')
    return i18nT('blocklist.searchPlaceholder.album', {
      defaultValue: 'Search albums to block…',
    });
  if (_blEntityType === 'track')
    return i18nT('blocklist.searchPlaceholder.track', {
      defaultValue: 'Search tracks to block…',
    });
  return i18nT('blocklist.searchPlaceholder.artist', {
    defaultValue: 'Search artists to block…',
  });
}

/** The empty current-list line for the active tab. */
function _blEmptyCurrent(): string {
  if (_blEntityType === 'album')
    return i18nT('blocklist.emptyCurrent.album', {
      defaultValue: 'No blocked albums yet.',
    });
  if (_blEntityType === 'track')
    return i18nT('blocklist.emptyCurrent.track', {
      defaultValue: 'No blocked tracks yet.',
    });
  return i18nT('blocklist.emptyCurrent.artist', {
    defaultValue: 'No blocked artists yet.',
  });
}

/** The success toast for a fresh ban on the active tab. */
function _blBlockedToast(name: string): string {
  if (_blEntityType === 'album')
    return i18nT('blocklist.blocked.album', {
      defaultValue: 'Blocked album: {{name}}',
      name,
    });
  if (_blEntityType === 'track')
    return i18nT('blocklist.blocked.track', {
      defaultValue: 'Blocked track: {{name}}',
      name,
    });
  return i18nT('blocklist.blocked.artist', {
    defaultValue: 'Blocked artist: {{name}}',
    name,
  });
}

export function openBlocklistModal(initialType?: string): void {
  _blEntityType = (['artist', 'album', 'track'] as const).includes(
    initialType as BlocklistEntityType,
  )
    ? (initialType as BlocklistEntityType)
    : 'artist';
  let overlay = document.getElementById('blocklist-modal-overlay');
  if (!overlay) {
    overlay = document.createElement('div');
    overlay.id = 'blocklist-modal-overlay';
    overlay.className = 'modal-overlay blocklist-modal-overlay';
    overlay.innerHTML = `
            <div class="blocklist-modal">
                <div class="blocklist-modal-head">
                    <div>
                        <h2 class="blocklist-modal-title">${i18nT('blocklist.title', { defaultValue: 'Blocklist' })}</h2>
                        <p class="blocklist-modal-sub">${i18nT('blocklist.sub', {
                          defaultValue:
                            'Block an artist, album, or track from ever being downloaded. Matched across all your metadata sources.',
                        })}</p>
                    </div>
                    <button class="blocklist-modal-close" onclick="closeBlocklistModal()" aria-label="${i18nT(
                      'blocklist.close',
                      { defaultValue: 'Close' },
                    )}">✕</button>
                </div>
                <div class="blocklist-tabs">
                    <button class="blocklist-tab" data-bl="artist" onclick="switchBlocklistTab('artist')">${i18nT(
                      'blocklist.tabs.artist',
                      { defaultValue: 'Artists' },
                    )}</button>
                    <button class="blocklist-tab" data-bl="album" onclick="switchBlocklistTab('album')">${i18nT(
                      'blocklist.tabs.album',
                      { defaultValue: 'Albums' },
                    )}</button>
                    <button class="blocklist-tab" data-bl="track" onclick="switchBlocklistTab('track')">${i18nT(
                      'blocklist.tabs.track',
                      { defaultValue: 'Tracks' },
                    )}</button>
                </div>
                <div class="blocklist-search-row">
                    <input type="text" id="blocklist-search-input" class="blocklist-search-input"
                           placeholder="${i18nT('blocklist.searchPlaceholder.any', {
                             defaultValue: 'Search to block…',
                           })}" oninput="onBlocklistSearchInput()">
                    <div class="blocklist-search-spinner" id="blocklist-search-spinner"></div>
                </div>
                <div class="blocklist-search-results" id="blocklist-search-results"></div>
                <div class="blocklist-current-label">${i18nT('blocklist.currentlyBlocked', {
                  defaultValue: 'Currently blocked',
                })}</div>
                <div class="blocklist-current" id="blocklist-current"></div>
            </div>`;
    overlay.addEventListener('click', (e) => {
      if (e.target === overlay) closeBlocklistModal();
    });
    document.body.appendChild(overlay);
  }
  overlay.classList.remove('hidden');
  _blRefreshTabs();
  void _blLoadCurrent();
  const input = document.getElementById('blocklist-search-input') as HTMLInputElement | null;
  if (input) {
    input.value = '';
    input.focus();
  }
  document.getElementById('blocklist-search-results')!.innerHTML = '';
}

export function closeBlocklistModal(): void {
  const o = document.getElementById('blocklist-modal-overlay');
  if (o) o.classList.add('hidden');
}

export function switchBlocklistTab(type: string): void {
  if (type === _blEntityType) return;
  _blEntityType = type as BlocklistEntityType;
  _blRefreshTabs();
  const input = document.getElementById('blocklist-search-input') as HTMLInputElement | null;
  if (input) input.value = '';
  document.getElementById('blocklist-search-results')!.innerHTML = '';
  void _blLoadCurrent();
}

function _blRefreshTabs(): void {
  document
    .querySelectorAll<HTMLElement>('.blocklist-tab')
    .forEach((b) => b.classList.toggle('active', b.dataset.bl === _blEntityType));
  const input = document.getElementById('blocklist-search-input') as HTMLInputElement | null;
  if (input) input.placeholder = _blSearchPlaceholder();
}

let _blSearchTimer: ReturnType<typeof setTimeout> | null = null;
export function onBlocklistSearchInput(): void {
  if (_blSearchTimer) clearTimeout(_blSearchTimer);
  _blSearchTimer = setTimeout(() => void _blRunSearch(), 300); // debounce
}

async function _blRunSearch(): Promise<void> {
  const input = document.getElementById('blocklist-search-input') as HTMLInputElement;
  const box = document.getElementById('blocklist-search-results')!;
  const spinner = document.getElementById('blocklist-search-spinner')!;
  const q = (input.value || '').trim();
  if (!q) {
    box.innerHTML = '';
    return;
  }
  const seq = ++_blSearchSeq;
  spinner.classList.add('spinning');
  try {
    const res = await fetch(
      `/api/blocklist/search?type=${_blEntityType}&q=${encodeURIComponent(q)}`,
    );
    const data = (await res.json()) as BlocklistSearchResponse;
    if (seq !== _blSearchSeq) return; // a newer search superseded this
    if (!data.success)
      throw new Error(
        data.error || i18nT('blocklist.searchFailed', { defaultValue: 'Search failed' }),
      );
    const results = data.results || [];
    if (!results.length) {
      box.innerHTML = `<div class="blocklist-empty">${i18nT('blocklist.noMatches', {
        defaultValue: 'No matches.',
      })}</div>`;
      return;
    }
    box.innerHTML = results
      .map((r) => {
        const img = r.image
          ? `<img class="blocklist-row-img${_blEntityType === 'artist' ? ' artist' : ''}" src="${_esc(r.image)}" alt="" loading="lazy" onerror="this.style.visibility='hidden'">`
          : `<div class="blocklist-row-img${_blEntityType === 'artist' ? ' artist' : ''} placeholder">🎵</div>`;
        // the name travels to the server, so the fallback stays english there
        const payload = encodeURIComponent(
          JSON.stringify({
            name: r.name || 'Unknown',
            source: r.provider || data.source,
            source_id: r.id,
            parent_name: r.extra || '',
          }),
        );
        const shownName = r.name || i18nT('blocklist.unknownName', { defaultValue: 'Unknown' });
        return `<div class="blocklist-row">
                ${img}
                <div class="blocklist-row-info">
                    <div class="blocklist-row-name">${_esc(shownName)}</div>
                    ${r.extra ? `<div class="blocklist-row-extra">${_esc(r.extra)}</div>` : ''}
                </div>
                <button class="blocklist-block-btn" onclick="blockFromSearch('${payload}')">${i18nT(
                  'blocklist.block',
                  { defaultValue: 'Block' },
                )}</button>
            </div>`;
      })
      .join('');
  } catch (e) {
    if (seq === _blSearchSeq)
      box.innerHTML = `<div class="blocklist-empty">${i18nT('blocklist.searchError', {
        defaultValue: "Couldn't search: {{message}}",
        message: _esc((e as Error).message),
      })}</div>`;
  } finally {
    if (seq === _blSearchSeq) spinner.classList.remove('spinning');
  }
}

export async function blockFromSearch(payloadEnc: string): Promise<void> {
  let p: { name?: string; source?: string; source_id?: string | number; parent_name?: string };
  try {
    p = JSON.parse(decodeURIComponent(payloadEnc)) as typeof p;
  } catch {
    return;
  }
  try {
    const res = await fetch('/api/blocklist', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ entity_type: _blEntityType, ...p }),
    });
    const data = (await res.json()) as { success?: boolean; error?: string };
    if (data.success) {
      _toast(_blBlockedToast(p.name ?? ''), 'success');
      const input = document.getElementById('blocklist-search-input') as HTMLInputElement | null;
      if (input) input.value = '';
      document.getElementById('blocklist-search-results')!.innerHTML = '';
      void _blLoadCurrent();
    } else {
      _toast(
        data.error || i18nT('blocklist.blockFailed', { defaultValue: 'Failed to block' }),
        'error',
      );
    }
  } catch {
    _toast(i18nT('blocklist.blockError', { defaultValue: 'Error blocking item' }), 'error');
  }
}

async function _blLoadCurrent(): Promise<void> {
  const box = document.getElementById('blocklist-current')!;
  box.innerHTML = `<div class="blocklist-empty">${i18nT('blocklist.loading', { defaultValue: 'Loading…' })}</div>`;
  try {
    const res = await fetch(`/api/blocklist?entity_type=${_blEntityType}`);
    const data = (await res.json()) as BlocklistListResponse;
    if (!data.success)
      throw new Error(
        data.error || i18nT('blocklist.failedToLoad', { defaultValue: 'Failed to load' }),
      );
    const entries = data.entries || [];
    if (!entries.length) {
      box.innerHTML = `<div class="blocklist-empty">${_blEmptyCurrent()}</div>`;
      return;
    }
    box.innerHTML = entries
      .map((e) => {
        const sources = (
          ['spotify_id', 'itunes_id', 'deezer_id', 'musicbrainz_id'] as const
        ).filter((k) => e[k]).length;
        const matchTag =
          e.match_status === 'matched' || sources >= 2
            ? `<span class="blocklist-match matched" title="${i18nT('blocklist.matchedAcross', {
                count: sources,
                defaultValue_one: 'Matched across {{count}} source',
                defaultValue_other: 'Matched across {{count}} sources',
              })}">${sources}★</span>`
            : `<span class="blocklist-match pending" title="${i18nT('blocklist.matchingSources', {
                defaultValue: 'Matching other sources…',
              })}">●</span>`;
        return `<div class="blocklist-current-row">
                <div class="blocklist-row-info">
                    <div class="blocklist-row-name">${_esc(e.name)}</div>
                    ${e.parent_name ? `<div class="blocklist-row-extra">${_esc(e.parent_name)}</div>` : ''}
                </div>
                ${matchTag}
                <button class="blocklist-unblock-btn" onclick="unblockEntry(${e.id})" title="${i18nT(
                  'blocklist.remove',
                  { defaultValue: 'Remove' },
                )}">✕</button>
            </div>`;
      })
      .join('');
  } catch (e) {
    box.innerHTML = `<div class="blocklist-empty">${i18nT('blocklist.loadError', {
      defaultValue: "Couldn't load: {{message}}",
      message: _esc((e as Error).message),
    })}</div>`;
  }
}

export async function unblockEntry(id: number): Promise<void> {
  try {
    const res = await fetch(`/api/blocklist/${id}`, { method: 'DELETE' });
    const data = (await res.json()) as { success?: boolean; error?: string };
    if (data.success) {
      _toast(i18nT('blocklist.removed', { defaultValue: 'Removed from blocklist' }), 'success');
      void _blLoadCurrent();
    } else {
      _toast(
        data.error || i18nT('blocklist.removeFailed', { defaultValue: 'Failed to remove' }),
        'error',
      );
    }
  } catch {
    _toast(i18nT('blocklist.removeError', { defaultValue: 'Error removing entry' }), 'error');
  }
}
