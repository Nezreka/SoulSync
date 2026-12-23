import { QueryClientContext } from '@tanstack/react-query';
import { useContext, useState } from 'react';

import { useTranslation } from '@/i18n';

import type { BlacklistEntry, BlacklistSearchArtist } from '../-discover.blacklist';

import { resetDiscoverTaste } from '../-discover.api';
import { blacklistEntryDate } from '../-discover.blacklist';
import { BlockedGenres } from './blocked-genres';
import { LeftOutList } from './left-out-list';

/**
 * The Blocked Artists modal.
 *
 * Transcribed from `openDiscoveryBlacklistModal` + `_dblSearch` + `_dblLoadList`
 * (discover.js 5058-5186). Controlled: the page hook owns the fetches, the
 * 300ms debounce and the min-length gate (`blacklistQueryTooShort` — checked
 * BEFORE the debounce), plus the block/unblock effects.
 *
 * List states: the vanilla seeds `#dbl-list` with "Loading..." inside the
 * `.discover-blacklist-empty` styling and reuses that same class for the
 * empty and failed copy — one class, three texts.
 */

export interface BlacklistModalProps {
  query: string;
  /** null = the dropdown is hidden (short query / blurred / fetch error). */
  results: BlacklistSearchArtist[] | null;
  entries: BlacklistEntry[];
  listPhase: 'loading' | 'error' | 'ready';
  onQueryChange: (query: string) => void;
  onBlock: (artistName: string) => void;
  onUnblock: (entry: BlacklistEntry) => void;
  onClose: () => void;
}

export function BlacklistModal({
  query,
  results,
  entries,
  listPhase,
  onQueryChange,
  onBlock,
  onUnblock,
  onClose,
}: BlacklistModalProps) {
  const { t } = useTranslation();
  return (
    <div
      id="discovery-blacklist-modal-overlay"
      className="modal-overlay"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="discover-blacklist-modal">
        <div className="discover-blacklist-modal-header">
          <h2>{t('discover.blacklist.title', { defaultValue: 'Blocked Artists' })}</h2>
          <p>
            {t('discover.blacklist.subtitle', {
              defaultValue:
                "These artists won't appear in any discovery playlist across all sources",
            })}
          </p>
          <button
            type="button"
            className="watch-all-close"
            aria-label={t('discover.blacklist.closeAria', {
              defaultValue: 'Close blocked artists',
            })}
            onClick={onClose}
          >
            &times;
          </button>
        </div>
        <div className="discover-blacklist-modal-body">
          <div className="discover-blacklist-modal-search">
            <input
              type="text"
              id="dbl-search-input"
              placeholder={t('discover.blacklist.searchPlaceholder', {
                defaultValue: 'Search for an artist to block...',
              })}
              autoComplete="off"
              value={query}
              onChange={(e) => onQueryChange(e.target.value)}
            />
            {results !== null && (
              <div id="dbl-search-results" className="dbl-search-results">
                {results.length === 0 ? (
                  <div className="dbl-search-empty">
                    {t('discover.blacklist.noResults', { defaultValue: 'No artists found' })}
                  </div>
                ) : (
                  results.map((a, i) => (
                    <div
                      key={`${a.name ?? ''}-${i}`}
                      className="dbl-search-item"
                      onClick={() => onBlock(a.name ?? '')}
                    >
                      {a.image_url ? (
                        <img src={a.image_url} className="dbl-search-img" alt="" />
                      ) : (
                        <div className="dbl-search-img-placeholder">🎤</div>
                      )}
                      <span className="dbl-search-name">{a.name ?? ''}</span>
                      <span className="dbl-search-action">
                        {t('discover.blacklist.block', { defaultValue: 'Block' })}
                      </span>
                    </div>
                  ))
                )}
              </div>
            )}
          </div>
          <div className="discover-blacklist-modal-list" id="dbl-list">
            {listPhase === 'loading' ? (
              <div className="discover-blacklist-empty">
                {t('discover.blacklist.loading', { defaultValue: 'Loading...' })}
              </div>
            ) : listPhase === 'error' ? (
              <div className="discover-blacklist-empty">
                {t('discover.blacklist.loadFailed', { defaultValue: 'Failed to load' })}
              </div>
            ) : entries.length === 0 ? (
              <div className="discover-blacklist-empty">
                {t('discover.blacklist.empty', {
                  defaultValue: 'No blocked artists yet — search above to block one',
                })}
              </div>
            ) : (
              entries.map((e) => (
                <div key={String(e.id ?? e.artist_name)} className="discover-blacklist-item">
                  <span className="discover-blacklist-name">{e.artist_name ?? ''}</span>
                  <span className="discover-blacklist-date">
                    {blacklistEntryDate(e.created_at)}
                  </span>
                  <button
                    type="button"
                    className="discover-blacklist-remove"
                    title={t('discover.blacklist.unblock', { defaultValue: 'Unblock' })}
                    onClick={() => onUnblock(e)}
                  >
                    ✕
                  </button>
                </div>
              ))
            )}
          </div>
          <LeftOutIfQueries />
          <BlockedGenresIfQueries />
        </div>
        <div className="discover-blacklist-modal-footer">
          <ResetTaste />
          <button type="button" className="watch-all-btn watch-all-btn-cancel" onClick={onClose}>
            {t('discover.blacklist.close', { defaultValue: 'Close' })}
          </button>
        </div>
      </div>
    </div>
  );
}

function LeftOutIfQueries() {
  return useContext(QueryClientContext) ? <LeftOutList /> : null;
}

/** the genres section reads its own list, so it needs the page's query client */
function BlockedGenresIfQueries() {
  return useContext(QueryClientContext) ? <BlockedGenres /> : null;
}

export const RESET_TASTE_HINT =
  'Forget every more, less and not now you told discovery. Blocks stay.';

/**
 * Reset taste: clears the ⋯ answers (more / less like this, not now). It sits
 * with the blocks because that's where you manage what discovery avoids, and
 * it says so, because it deliberately leaves them alone.
 */
export function ResetTaste() {
  const { t } = useTranslation();
  const queryClient = useContext(QueryClientContext);
  const [armed, setArmed] = useState(false);
  const [busy, setBusy] = useState(false);

  const reset = () => {
    setBusy(true);
    resetDiscoverTaste()
      .then((res) => {
        if (res.success === false) throw new Error(res.error || 'not reset');
        const n = res.cleared ?? 0;
        const message = n
          ? t('discover.blacklist.resetToast', {
              count: n,
              defaultValue: 'Reset {{count}} answers. Blocks kept.',
              defaultValue_one: 'Reset {{count}} answer. Blocks kept.',
            })
          : t('discover.blacklist.nothingToReset', { defaultValue: 'Nothing to reset' });
        window.showToast?.(message, 'success');
        void queryClient?.invalidateQueries({ queryKey: ['discover'] });
      })
      .catch(() =>
        window.showToast?.(
          t('discover.blacklist.resetFailed', {
            defaultValue: "Couldn't reset. Try again in a moment.",
          }),
          'error',
        ),
      )
      .finally(() => {
        setBusy(false);
        setArmed(false);
      });
  };

  return (
    <button
      type="button"
      className={`watch-all-btn discover-reset-taste-btn${armed ? ' armed' : ''}`}
      title={t('discover.blacklist.resetTasteHint', {
        defaultValue: 'Forget every more, less and not now you told discovery. Blocks stay.',
      })}
      disabled={busy}
      onClick={() => (armed ? reset() : setArmed(true))}
      onBlur={() => setArmed(false)}
    >
      {busy
        ? t('discover.blacklist.resetting', { defaultValue: 'Resetting…' })
        : armed
          ? t('discover.blacklist.resetArmed', { defaultValue: 'Reset taste? Blocks stay' })
          : t('discover.blacklist.resetTaste', { defaultValue: 'Reset taste' })}
    </button>
  );
}
