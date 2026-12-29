/**
 * A playlist's settings, in one place.
 *
 * These used to sit in the card's ⋯ menu beside the actions: organize, the
 * quality profile, the sync mode, auto-remove, the source link, cover art and
 * rename. A menu is for doing things; these are how a playlist BEHAVES, and
 * mixing the two made a thirteen-item menu nobody could scan. Every control
 * here calls the same handler the menu did, so nothing about what they do
 * changed, only where they live.
 */

import { useEffect, useMemo, useRef, useState } from 'react';

import { useTranslation } from '@/i18n';

import type { MirroredPlaylistRow } from '../-sync.mirrored';

import { apartLine, type ApartState, fetchApart } from '../-sync.apart';
import {
  fetchRotationPreview,
  rotationStatus,
  rotationSummary,
  type RotationPreview,
} from '../-sync.rotation';
import { useLeftOut } from '../../../features/left-out/left-out';
import {
  fetchPlaylistWishlistCount,
  isUserPlaylist,
  LIKED_SOURCE_ID,
  removePlaylistWishlist,
} from '../../../features/playlists/user-playlists';
import { isMadeHere } from '../../../features/smart-playlists/smart-playlists';
import styles from './playlists.module.css';

export interface PlaylistSettingsSheetProps {
  row: MirroredPlaylistRow;
  /** the shown name, which may be a rename */
  name: string;
  /** the source, as people say it */
  sourceLabel: string;
  /** the current cadence, as the card shows it */
  scheduleLabel: string;
  /** opens the card's schedule picker at this button; absent when it can't be scheduled */
  onSchedule?: (anchor: HTMLElement) => void;
  /** '' clears the rename */
  onRename: (customName: string) => void;
  onToggleOrganize: (enabled: boolean) => void;
  /** rotating (#2039); absent hides the row */
  onToggleRotating?: (enabled: boolean) => void;
  /** kept out of the library (#3121); absent hides the row */
  onToggleApart?: (enabled: boolean) => void;
  /** curated (#2506), a mirror only; absent hides the rows */
  onToggleCurated?: (enabled: boolean) => void;
  onToggleKeepRemoved?: (enabled: boolean) => void;
  /** "don't count plays from this playlist"; absent hides the row */
  onTogglePrivatePlays?: (enabled: boolean) => void;
  /** a My Playlist takes back edits made on the server (#2561); absent hides the row */
  onToggleKeepServerEdits?: (enabled: boolean) => void;
  /** in "Sync all playlists" or left out; absent hides the row */
  onToggleAutoSync?: (enabled: boolean) => void;
  /** find uncatalogued tracks (#2097); absent hides the row */
  onToggleUncatalogued?: (enabled: boolean) => void;
  /** '' = back to the global mode */
  onSetSyncMode: (mode: string) => void;
  onToggleAutoRemove?: () => void;
  onEditSource?: () => void;
  onGenerateCover?: () => void;
  /** a photo of your own as the cover; absent hides the row (#2280) */
  onUploadCover?: (file: File) => void;
  /** back to the source's cover (or the collage); absent hides the row (#2281) */
  onRestoreCover?: () => void;
  onClear?: () => void;
  onDelete: () => void;
  onClose: () => void;
}

/** its plays count, they just don't shape what you're recommended. not with
 *  "don't count plays" on: then there is nothing left to keep out */
function TasteRow({
  playlistId,
  name,
  silent,
}: {
  playlistId: number;
  name: string;
  silent: boolean;
}) {
  const { t } = useTranslation();
  const taste = useLeftOut({ kind: 'playlist', name, key: playlistId });
  if (!taste.offered) return null;
  return (
    <div className={styles.row}>
      <div className={styles.rowText}>
        <div className={styles.rowTitle}>{taste.label}</div>
        <div className={styles.rowDesc}>
          {t('sync.playlist.tasteRowDesc', {
            defaultValue:
              "Songs you play from here still count in your history, stats and scrobbles. They don't shape your mixes, radio or recommendations",
          })}
        </div>
      </div>
      <label className={styles.switch}>
        <input
          type="checkbox"
          aria-label={taste.label}
          checked={taste.out || silent}
          disabled={taste.busy || silent}
          onChange={() => void taste.toggle()}
        />
        <span />
      </label>
    </div>
  );
}

export function PlaylistSettingsSheet({
  row,
  name,
  sourceLabel,
  scheduleLabel,
  onSchedule,
  onRename,
  onToggleOrganize,
  onToggleRotating,
  onToggleApart,
  onToggleCurated,
  onToggleKeepRemoved,
  onTogglePrivatePlays,
  onToggleKeepServerEdits,
  onToggleUncatalogued,
  onToggleAutoSync,
  onSetSyncMode,
  onToggleAutoRemove,
  onEditSource,
  onGenerateCover,
  onUploadCover,
  onRestoreCover,
  onClear,
  onDelete,
  onClose,
}: PlaylistSettingsSheetProps) {
  const { t } = useTranslation();
  const own = isUserPlaylist(row);
  const [draft, setDraft] = useState(row.custom_name ?? '');
  // what was last saved from here: a rename then a clear in one sitting must
  // both save, and the row only catches up after its reload
  const committed = useRef((row.custom_name ?? '').trim());

  // The quality profile select is markup from a legacy global, hydrated after
  // mount, because its options come from a store React does not own. Same
  // contract the card menu used. Absent global, absent control.
  const profileHtml =
    typeof window.playlistQualityProfileSelectHtml === 'function'
      ? window.playlistQualityProfileSelectHtml(row.source_playlist_id, row.source, true)
      : '';
  // one object per html string: react rewrites dangerouslySetInnerHTML whenever
  // the prop OBJECT changes, which would wipe the hydrated options
  const profileMarkup = useMemo(() => ({ __html: profileHtml }), [profileHtml]);
  const { source_playlist_id: sourcePlaylistId, source, quality_profile_id: profileId } = row;
  useEffect(() => {
    if (!profileHtml) return;
    if (typeof window.hydratePlaylistQualityProfileSelects !== 'function') return;
    void window.hydratePlaylistQualityProfileSelects(sourcePlaylistId, source, profileId);
  }, [profileHtml, sourcePlaylistId, source, profileId]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [onClose]);

  const commitName = () => {
    const next = draft.trim();
    if (next === committed.current) return;
    committed.current = next;
    onRename(next);
  };

  const spotifyRequest =
    Boolean(row.is_request_list) && (row.source === 'spotify' || row.source === 'spotify_public');

  // a request list drops a track once it downloads, and Liked Songs is not a
  // rotation. the server refuses both, so the row is not offered
  const canRotate =
    Boolean(onToggleRotating) &&
    !row.is_request_list &&
    !(own && row.source_playlist_id === LIKED_SOURCE_ID);
  // what rotating does for THIS playlist right now, read again whenever the
  // toggle lands so the words follow it
  const [rotation, setRotation] = useState<RotationPreview | null>(null);
  const { id: rowId, rotating: rowRotating } = row;
  useEffect(() => {
    if (!canRotate) return;
    let live = true;
    void fetchRotationPreview(rowId).then((preview) => {
      if (live) setRotation(preview);
    });
    return () => {
      live = false;
    };
  }, [canRotate, rowId, rowRotating]);
  const rotationLine = rotationSummary(rotation);

  // the same two can't be kept out of the library either
  const canApart =
    Boolean(onToggleApart) &&
    !row.is_request_list &&
    !(own && row.source_playlist_id === LIKED_SOURCE_ID);
  const [apart, setApart] = useState<ApartState | null>(null);
  const { kept_apart: rowApart } = row;
  useEffect(() => {
    if (!canApart || !rowApart) {
      setApart(null);
      return;
    }
    let live = true;
    void fetchApart(rowId).then((state) => {
      if (live) setApart(state);
    });
    return () => {
      live = false;
    };
  }, [canApart, rowId, rowApart]);
  const apartNote = apartLine(apart);

  // what this playlist's syncs put on the wishlist, and a way to take it all
  // back off (a Favorite Tracks of 5000 had no way back but one at a time)
  const [wishCount, setWishCount] = useState(0);
  const [wishBusy, setWishBusy] = useState(false);
  const showWish = !row.is_request_list;
  useEffect(() => {
    if (!showWish) return;
    let live = true;
    void fetchPlaylistWishlistCount(rowId)
      .then((n) => {
        if (live) setWishCount(n);
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [showWish, rowId]);
  const removeWish = async () => {
    const ok = await window.showConfirmDialog?.({
      title: t('sync.playlist.removeFromWishlistTitle', {
        defaultValue: 'Remove {{count}} songs from your wishlist?',
        count: wishCount,
        hasCount: true,
      }),
      message: t('sync.playlist.removeFromWishlistMessage', {
        defaultValue:
          'Every song "{{name}}" put on your wishlist comes off it, and its syncs won\'t add them again for a while. Songs that already downloaded stay.',
        name,
      }),
      confirmText: t('sync.playlist.remove', { defaultValue: 'Remove' }),
      destructive: true,
    });
    if (!ok) return;
    setWishBusy(true);
    try {
      const removed = await removePlaylistWishlist(rowId);
      window.showToast?.(
        t('sync.playlist.removedFromWishlist', {
          defaultValue: 'Removed {{count}} songs from your wishlist',
          count: removed,
          hasCount: true,
        }),
        'success',
      );
      setWishCount(await fetchPlaylistWishlistCount(rowId));
    } catch (err) {
      window.showToast?.(
        t('sync.playlist.errorPrefix', {
          defaultValue: 'Error: {{message}}',
          message: err instanceof Error ? err.message : String(err),
        }),
        'error',
      );
    } finally {
      setWishBusy(false);
    }
  };
  const rotationState = rotationStatus(rotation);

  return (
    <>
      <button
        type="button"
        className={styles.scrim}
        aria-label={t('sync.playlist.closeSettings', { defaultValue: 'Close settings' })}
        tabIndex={-1}
        onClick={onClose}
      />
      <div
        className={`playlist-settings-sheet ${styles.sheet}`}
        role="dialog"
        aria-modal="true"
        aria-label={t('sync.playlist.settingsFor', {
          defaultValue: 'Settings for {{name}}',
          name,
        })}
      >
        <div className={styles.sheetHead}>
          <div>
            <h2 className={styles.sheetTitle}>
              {t('sync.playlist.settings', { defaultValue: 'Settings' })}
            </h2>
            <p className={styles.sheetSub}>{name}</p>
          </div>
          <button
            type="button"
            className={styles.done}
            onClick={() => {
              commitName();
              onClose();
            }}
          >
            {t('sync.playlist.done', { defaultValue: 'Done' })}
          </button>
        </div>

        <div className={styles.group}>
          <div className={styles.row}>
            <div className={styles.rowText}>
              <div className={styles.rowTitle}>
                {t('sync.playlist.name', { defaultValue: 'Name' })}
              </div>
              <div className={styles.rowDesc}>
                {own
                  ? t('sync.playlist.nameShownHereAndServer', {
                      defaultValue: 'Shown here and on your server',
                    })
                  : t('sync.playlist.nameLeaveBlank', {
                      defaultValue: 'Leave blank to use “{{name}}”',
                      name: row.name ?? '',
                    })}
              </div>
            </div>
            <input
              className={styles.field}
              aria-label={t('sync.playlist.name', { defaultValue: 'Name' })}
              value={draft}
              placeholder={row.name ?? ''}
              onChange={(e) => setDraft(e.target.value)}
              onBlur={commitName}
              onKeyDown={(e) => {
                if (e.key === 'Enter') commitName();
              }}
            />
          </div>
          {onGenerateCover ? (
            <div className={styles.row}>
              <div className={styles.rowText}>
                <div className={styles.rowTitle}>
                  {t('sync.playlist.coverArt', { defaultValue: 'Cover art' })}
                </div>
                <div className={styles.rowDesc}>
                  {t('sync.playlist.coverArtDesc', {
                    defaultValue: 'A new cover from its genres and mood',
                  })}
                </div>
              </div>
              <button type="button" className={styles.link} onClick={onGenerateCover}>
                {t('sync.playlist.generateCoverArt', { defaultValue: 'Generate cover art' })}
              </button>
            </div>
          ) : null}
          {onUploadCover ? (
            <div className={styles.row}>
              <div className={styles.rowText}>
                <div className={styles.rowTitle}>
                  {t('sync.playlist.yourOwnCover', { defaultValue: 'Your own cover' })}
                </div>
                <div className={styles.rowDesc}>
                  {t('sync.playlist.yourOwnCoverDesc', {
                    defaultValue: 'A JPG, PNG or WebP from this device',
                  })}
                </div>
              </div>
              {/* the cover menu on the playlist had this; Settings, where the
                  other two cover actions are, did not */}
              <label className={styles.link}>
                {t('sync.playlist.uploadArtwork', { defaultValue: 'Upload artwork' })}
                <input
                  type="file"
                  accept="image/jpeg,image/png,image/webp"
                  hidden
                  aria-label={t('sync.playlist.uploadArtwork', {
                    defaultValue: 'Upload artwork',
                  })}
                  onChange={(event) => {
                    const file = event.target.files?.[0];
                    event.target.value = '';
                    if (file) onUploadCover(file);
                  }}
                />
              </label>
            </div>
          ) : null}
          {onRestoreCover && row.custom_cover ? (
            <div className={styles.row}>
              <div className={styles.rowText}>
                <div className={styles.rowTitle}>
                  {row.source_image_url
                    ? t('sync.playlist.originalCover', { defaultValue: 'Original cover' })
                    : t('sync.playlist.yourCover', { defaultValue: 'Your cover' })}
                </div>
                <div className={styles.rowDesc}>
                  {row.source_image_url
                    ? t('sync.playlist.restoreOriginalDesc', {
                        defaultValue: 'Put back the cover it came with',
                      })
                    : t('sync.playlist.removeCoverDesc', {
                        defaultValue: 'Back to the collage of its songs',
                      })}
                </div>
              </div>
              <button type="button" className={styles.link} onClick={onRestoreCover}>
                {row.source_image_url
                  ? t('sync.playlist.restoreOriginal', { defaultValue: 'Restore original' })
                  : t('sync.playlist.removeCover', { defaultValue: 'Remove cover' })}
              </button>
            </div>
          ) : null}
        </div>

        {onTogglePrivatePlays && !row.is_request_list ? (
          <>
            <div className={styles.groupLabel}>
              {t('sync.playlist.listening', { defaultValue: 'Listening' })}
            </div>
            <div className={styles.group}>
              <TasteRow playlistId={row.id} name={name} silent={Boolean(row.private_plays)} />
              <div className={styles.row}>
                <div className={styles.rowText}>
                  <div className={styles.rowTitle}>
                    {t('sync.playlist.dontCountPlays', {
                      defaultValue: "Don't count plays from this playlist",
                    })}
                  </div>
                  <div className={styles.rowDesc}>
                    {t('sync.playlist.dontCountPlaysDesc', {
                      defaultValue:
                        'For sleep or kids playlists. Songs you play from here stay out of your history, stats, mixes and scrobbles',
                    })}
                  </div>
                </div>
                <label className={styles.switch}>
                  <input
                    type="checkbox"
                    aria-label={t('sync.playlist.dontCountPlays', {
                      defaultValue: "Don't count plays from this playlist",
                    })}
                    checked={Boolean(row.private_plays)}
                    onChange={(e) => onTogglePrivatePlays(e.target.checked)}
                  />
                  <span />
                </label>
              </div>
            </div>
          </>
        ) : null}

        <div className={styles.groupLabel}>
          {t('sync.playlist.syncing', { defaultValue: 'Syncing' })}
        </div>
        <div className={styles.group}>
          <div className={styles.row}>
            <div className={styles.rowText}>
              <div className={styles.rowTitle}>
                {t('sync.playlist.schedule', { defaultValue: 'Schedule' })}
              </div>
              <div className={styles.rowDesc}>
                {onSchedule
                  ? scheduleLabel
                  : t('sync.playlist.autoSyncCannotRefresh', {
                      defaultValue: 'Auto-Sync cannot refresh this source',
                    })}
              </div>
            </div>
            {onSchedule ? (
              <button
                type="button"
                className={styles.link}
                onClick={(e) => onSchedule(e.currentTarget)}
              >
                {t('sync.playlist.change', { defaultValue: 'Change' })}
              </button>
            ) : (
              <span className={styles.rowDesc}>
                {t('sync.playlist.cantBeScheduled', { defaultValue: 'Can’t be scheduled' })}
              </span>
            )}
          </div>
          <div className={styles.row}>
            <div className={styles.rowText}>
              <div className={styles.rowTitle}>
                {t('sync.playlist.syncMode', { defaultValue: 'Sync mode' })}
              </div>
              <div className={styles.rowDesc}>
                {t('sync.playlist.syncModeDesc', {
                  defaultValue: 'What happens on your server when the source changes',
                })}
              </div>
            </div>
            <select
              className={styles.field}
              aria-label={t('sync.playlist.syncMode', { defaultValue: 'Sync mode' })}
              value={row.sync_mode ?? ''}
              onChange={(e) => onSetSyncMode(e.target.value)}
            >
              <option value="">
                {t('sync.playlist.syncModeGlobal', { defaultValue: 'Use global setting' })}
              </option>
              <option value="reconcile">
                {t('sync.playlist.syncModeReconcile', {
                  defaultValue: 'Reconcile (match the source)',
                })}
              </option>
              <option value="append">
                {t('sync.playlist.syncModeAppend', {
                  defaultValue: 'Append only (never remove tracks)',
                })}
              </option>
              <option value="replace">
                {t('sync.playlist.syncModeReplace', {
                  defaultValue: 'Replace (delete and recreate)',
                })}
              </option>
            </select>
          </div>
          {showWish && wishCount > 0 ? (
            <div className={styles.row}>
              <div className={styles.rowText}>
                <div className={styles.rowTitle}>
                  {t('sync.playlist.onWishlistFromPlaylist', {
                    defaultValue: 'On your wishlist from this playlist',
                  })}
                </div>
                <div className={styles.rowDesc}>
                  {t('sync.playlist.wishlistWaiting', {
                    count: wishCount,
                    defaultValue_one: '{{count}} song its syncs added, still waiting',
                    defaultValue_other: '{{count}} songs its syncs added, still waiting',
                  })}
                </div>
              </div>
              <button
                type="button"
                className={styles.link}
                disabled={wishBusy}
                onClick={() => void removeWish()}
              >
                {wishBusy
                  ? t('sync.playlist.removing', { defaultValue: 'Removing' })
                  : t('sync.playlist.removeThem', { defaultValue: 'Remove them' })}
              </button>
            </div>
          ) : null}
          {onToggleAutoSync && !row.is_request_list ? (
            <div className={styles.row}>
              <div className={styles.rowText}>
                <div className={styles.rowTitle}>
                  {t('sync.playlist.syncWithAll', {
                    defaultValue: 'Sync with all my playlists',
                  })}
                </div>
                <div className={styles.rowDesc}>
                  {row.auto_sync === 0 || row.auto_sync === false
                    ? t('sync.playlist.leftOutDesc', {
                        defaultValue:
                          'Left out: this mirror was made when you identified the playlist. Turn on to sync it, and get its missing songs, with the rest',
                      })
                    : t('sync.playlist.syncWithAllDesc', {
                        defaultValue:
                          'Sync all playlists includes this one, and wishlists its missing songs',
                      })}
                </div>
              </div>
              <label className={styles.switch}>
                <input
                  type="checkbox"
                  aria-label={t('sync.playlist.syncWithAll', {
                    defaultValue: 'Sync with all my playlists',
                  })}
                  checked={!(row.auto_sync === 0 || row.auto_sync === false)}
                  onChange={(e) => onToggleAutoSync(e.target.checked)}
                />
                <span />
              </label>
            </div>
          ) : null}
          {onToggleKeepServerEdits && own && !row.is_request_list ? (
            <div className={styles.row}>
              <div className={styles.rowText}>
                <div className={styles.rowTitle}>
                  {t('sync.playlist.keepServerEdits', {
                    defaultValue: 'Keep changes made in your music apps',
                  })}
                </div>
                <div className={styles.rowDesc}>
                  {t('sync.playlist.keepServerEditsDesc', {
                    defaultValue:
                      'Songs added to or removed from this playlist on your server come back here on the next sync, instead of being undone',
                  })}
                </div>
              </div>
              <label className={styles.switch}>
                <input
                  type="checkbox"
                  aria-label={t('sync.playlist.keepServerEdits', {
                    defaultValue: 'Keep changes made in your music apps',
                  })}
                  checked={Boolean(row.keep_server_edits)}
                  onChange={(e) => onToggleKeepServerEdits(e.target.checked)}
                />
                <span />
              </label>
            </div>
          ) : null}
        </div>

        <div className={styles.groupLabel}>
          {t('sync.playlist.downloads', { defaultValue: 'Downloads' })}
        </div>
        <div className={styles.group}>
          {profileHtml ? (
            <div className={styles.row}>
              <div className={styles.rowText}>
                <div className={styles.rowTitle}>
                  {t('sync.playlist.qualityProfile', { defaultValue: 'Quality profile' })}
                </div>
              </div>
              <span className={styles.profileSlot} dangerouslySetInnerHTML={profileMarkup} />
            </div>
          ) : null}
          <div className={styles.row}>
            <div className={styles.rowText}>
              <div className={styles.rowTitle}>
                {t('sync.playlist.organizeByPlaylist', {
                  defaultValue: 'Organize by playlist',
                })}
              </div>
              <div className={styles.rowDesc}>
                {t('sync.playlist.organizeByPlaylistDesc', {
                  defaultValue:
                    'Downloads go into a folder named after this playlist. Missed tracks download directly instead of going to the wishlist',
                })}
              </div>
            </div>
            <label className={styles.switch}>
              <input
                type="checkbox"
                aria-label={t('sync.playlist.organizeByPlaylist', {
                  defaultValue: 'Organize by playlist',
                })}
                checked={Boolean(row.organize_by_playlist)}
                disabled={Boolean(rowApart) && !row.organize_by_playlist}
                onChange={(e) => onToggleOrganize(e.target.checked)}
              />
              <span />
            </label>
          </div>
          {canRotate ? (
            <div className={styles.row}>
              <div className={styles.rowText}>
                <div className={styles.rowTitle}>
                  {t('sync.playlist.rotating', { defaultValue: 'Rotating' })}
                </div>
                <div className={styles.rowDesc}>
                  {t('sync.playlist.rotatingDesc', {
                    defaultValue:
                      'Removes a song this playlist downloaded once it leaves the playlist. Songs you played, favourited or still have in another playlist stay',
                  })}
                </div>
                {rotationLine ? (
                  <div className={styles.rowNote} data-testid="rotation-summary">
                    {rotationLine}
                  </div>
                ) : null}
                {rotationState ? (
                  <div className={styles.rowNote} data-testid="rotation-status">
                    {rotationState}{' '}
                    <a className={styles.rowNoteLink} href="/tools?job=expired_download_cleaner">
                      {t('sync.playlist.cleanerSettings', { defaultValue: 'Cleaner settings' })}
                    </a>
                  </div>
                ) : null}
              </div>
              <label className={styles.switch}>
                <input
                  type="checkbox"
                  aria-label={t('sync.playlist.rotating', { defaultValue: 'Rotating' })}
                  checked={Boolean(row.rotating)}
                  onChange={(e) => onToggleRotating?.(e.target.checked)}
                />
                <span />
              </label>
            </div>
          ) : null}
          {canApart ? (
            <div className={styles.row}>
              <div className={styles.rowText}>
                <div className={styles.rowTitle}>
                  {t('sync.playlist.apart', { defaultValue: 'Keep out of the library' })}
                </div>
                <div className={styles.rowDesc}>
                  {t('sync.playlist.apartDesc', {
                    defaultValue:
                      'New downloads play from this playlist only, in the player and in music apps. A song comes into the library when you like it or add it, and is deleted a day after it leaves the playlist',
                  })}
                </div>
                {apartNote ? (
                  <div className={styles.rowNote} data-testid="apart-holds">
                    {apartNote}
                  </div>
                ) : null}
                {row.organize_by_playlist && !rowApart ? (
                  <div className={styles.rowNote}>
                    {t('sync.playlist.apartNotOrganized', {
                      defaultValue: 'Turn off “Organize by playlist” first',
                    })}
                  </div>
                ) : null}
              </div>
              <label className={styles.switch}>
                <input
                  type="checkbox"
                  aria-label={t('sync.playlist.apart', { defaultValue: 'Keep out of the library' })}
                  checked={Boolean(rowApart)}
                  disabled={Boolean(row.organize_by_playlist) && !rowApart}
                  onChange={(e) => onToggleApart?.(e.target.checked)}
                />
                <span />
              </label>
            </div>
          ) : null}
          {onToggleCurated && !own ? (
            <div className={styles.row}>
              <div className={styles.rowText}>
                <div className={styles.rowTitle}>
                  {t('sync.playlist.arrangeYourself', { defaultValue: 'Arrange it yourself' })}
                </div>
                <div className={styles.rowDesc}>
                  {t('sync.playlist.arrangeYourselfDesc', {
                    defaultValue:
                      'Add songs from your library or by name, put them anywhere and reorder the list. Refreshing keeps your songs and your order, and still brings in what the source adds. Your server playlist follows this order in any sync mode; with Append only, songs you add on the server stay next to the song they followed',
                  })}
                </div>
              </div>
              <label className={styles.switch}>
                <input
                  type="checkbox"
                  aria-label={t('sync.playlist.arrangeYourself', {
                    defaultValue: 'Arrange it yourself',
                  })}
                  checked={Boolean(row.curated)}
                  onChange={(e) => onToggleCurated(e.target.checked)}
                />
                <span />
              </label>
            </div>
          ) : null}
          {onToggleKeepRemoved && !own && row.curated ? (
            <div className={styles.row}>
              <div className={styles.rowText}>
                <div className={styles.rowTitle}>
                  {t('sync.playlist.keepSourceDrops', {
                    defaultValue: 'Keep songs the source drops',
                  })}
                </div>
                <div className={styles.rowDesc}>
                  {t('sync.playlist.keepSourceDropsDesc', {
                    defaultValue:
                      'A song that leaves the source, or goes missing from its catalogue, stays here until you remove it',
                  })}
                </div>
              </div>
              <label className={styles.switch}>
                <input
                  type="checkbox"
                  aria-label={t('sync.playlist.keepSourceDrops', {
                    defaultValue: 'Keep songs the source drops',
                  })}
                  checked={Boolean(row.keep_removed)}
                  onChange={(e) => onToggleKeepRemoved(e.target.checked)}
                />
                <span />
              </label>
            </div>
          ) : null}
          {onToggleUncatalogued ? (
            <div className={styles.row}>
              <div className={styles.rowText}>
                <div className={styles.rowTitle}>
                  {t('sync.playlist.findUncatalogued', {
                    defaultValue: 'Find uncatalogued tracks',
                  })}
                </div>
                <div className={styles.rowDesc}>
                  {t('sync.playlist.findUncataloguedDesc', {
                    defaultValue:
                      "Searches for bootlegs, edits and unofficial remixes by this playlist's own artist and title when no catalog has them. A file is only taken when its name says it is that exact version, and it is tagged from the playlist",
                  })}
                </div>
              </div>
              <label className={styles.switch}>
                <input
                  type="checkbox"
                  aria-label={t('sync.playlist.findUncatalogued', {
                    defaultValue: 'Find uncatalogued tracks',
                  })}
                  checked={Boolean(row.allow_uncatalogued)}
                  onChange={(e) => onToggleUncatalogued(e.target.checked)}
                />
                <span />
              </label>
            </div>
          ) : null}
          {spotifyRequest && onToggleAutoRemove ? (
            <div className={styles.row}>
              <div className={styles.rowText}>
                <div className={styles.rowTitle}>
                  {t('sync.playlist.autoRemoveFulfilled', {
                    defaultValue: 'Auto-remove fulfilled',
                  })}
                </div>
                <div className={styles.rowDesc}>
                  {t('sync.playlist.autoRemoveFulfilledDesc', {
                    defaultValue:
                      'Removes a track from the Spotify playlist once it’s in your library',
                  })}
                </div>
              </div>
              <label className={styles.switch}>
                <input
                  type="checkbox"
                  aria-label={t('sync.playlist.autoRemoveFulfilled', {
                    defaultValue: 'Auto-remove fulfilled',
                  })}
                  checked={Boolean(row.auto_remove_fulfilled)}
                  onChange={onToggleAutoRemove}
                />
                <span />
              </label>
            </div>
          ) : null}
        </div>

        {!own && !isMadeHere(row) && onEditSource ? (
          <>
            <div className={styles.groupLabel}>
              {t('sync.playlist.source', { defaultValue: 'Source' })}
            </div>
            <div className={styles.group}>
              <div className={styles.row}>
                <div className={styles.rowText}>
                  <div className={styles.rowTitle}>
                    {t('sync.playlist.sourcePlaylist', {
                      defaultValue: '{{source}} playlist',
                      source: sourceLabel,
                    })}
                  </div>
                  <div className={styles.rowDesc}>
                    {t('sync.playlist.sourcePlaylistDesc', {
                      defaultValue: 'The playlist this one follows',
                    })}
                  </div>
                </div>
                <button type="button" className={styles.link} onClick={onEditSource}>
                  {t('sync.playlist.editSourceLink', { defaultValue: 'Edit source link' })}
                </button>
              </div>
            </div>
          </>
        ) : null}

        <div className={styles.foot}>
          {onClear ? (
            <button
              type="button"
              className={`${styles.link} ${styles.linkQuiet}`}
              onClick={onClear}
            >
              {t('sync.playlist.clearReidentify', { defaultValue: 'Clear & re-identify' })}
            </button>
          ) : (
            <span />
          )}
          <button
            type="button"
            className={`${styles.link} ${styles.linkDanger}`}
            onClick={onDelete}
          >
            {own
              ? t('sync.playlist.deletePlaylist', { defaultValue: 'Delete playlist' })
              : t('sync.playlist.deleteMirror', { defaultValue: 'Delete mirror' })}
          </button>
        </div>
      </div>
    </>
  );
}
