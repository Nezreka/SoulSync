/**
 * The organize-by-playlist toggle for the discovery modal footer — the
 * spotify_public-only control the vanilla renders via
 * discoveryModalOrganizeFooterHtml + playlistOrganizeToggleHtml
 * (sync-services.js 9578-9611, shared-helpers.js 1312-1330): reads the
 * mirrored playlist's preference on mount, PATCHes on change.
 *
 * Declared divergence: the vanilla leaves the checkbox at the NEW value when
 * the write fails (1514-1520) — this reverts it, which reflects reality; the
 * failure toast keeps the vanilla's mirror-first hint. The vanilla's
 * quality-profile select in this footer is a P5 item (it needs the profiles
 * api + hydration protocol).
 */

import { useEffect, useState } from 'react';

import { useTranslation } from '@/i18n';

import { fetchOrganizePreference, setOrganizePreference } from '../-sync.fix';

export interface OrganizeToggleProps {
  /**
   * The mirror-resolution ref — the BARE source id, NOT the prefixed vpid.
   * The vanilla builds spotify_public_<hash> (sync-services.js 9583) and then
   * normalizePlaylistOrganizeRef strips it straight back off
   * (shared-helpers.js 1113-1115), so the backend only ever matches the bare
   * hash. Sending the prefixed form was the P4b review's caught bug.
   */
  playlistRef: string;
  /** The mirror source hint ('spotify_public'). */
  source: string;
}

export function OrganizeToggle({ playlistRef, source }: OrganizeToggleProps) {
  const { t } = useTranslation();
  const [enabled, setEnabled] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    void fetchOrganizePreference(playlistRef, source).then((value) => {
      if (!cancelled) setEnabled(value);
    });
    return () => {
      cancelled = true;
    };
  }, [playlistRef, source]);

  const onChange = async (next: boolean) => {
    setEnabled(next);
    setBusy(true);
    const ok = await setOrganizePreference(playlistRef, source, next);
    setBusy(false);
    if (!ok) {
      setEnabled(!next);
      window.showToast?.(
        t('sync.playlist.organizeSaveFailed', {
          defaultValue: 'Could not save playlist folder preference (mirror this playlist first)',
        }),
        'warning',
      );
    }
  };

  return (
    <div className="modal-footer-organize">
      <label
        className="playlist-modal-organize-toggle"
        title={t('sync.playlist.organizeToggleTitle', {
          defaultValue:
            'Download into a playlist-named folder (Artist - Track) in your music library folder',
        })}
      >
        <input
          type="checkbox"
          checked={enabled}
          disabled={busy}
          onChange={(e) => void onChange(e.target.checked)}
        />
        <span>
          {t('sync.playlist.organizeByPlaylist', { defaultValue: 'Organize by playlist' })}
        </span>
      </label>
    </div>
  );
}
