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

import type { MirroredPlaylistRow } from '../-sync.mirrored';

import {
  fetchRotationPreview,
  rotationStatus,
  rotationSummary,
  type RotationPreview,
} from '../-sync.rotation';
import { KEEP_OUT, useLeftOut } from '../../../features/left-out/left-out';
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
  const taste = useLeftOut({ kind: 'playlist', name, key: playlistId });
  if (!taste.offered) return null;
  return (
    <div className={styles.row}>
      <div className={styles.rowText}>
        <div className={styles.rowTitle}>{KEEP_OUT}</div>
        <div className={styles.rowDesc}>
          Songs you play from here still count in your history, stats and scrobbles. They don&apos;t
          shape your mixes, radio or recommendations
        </div>
      </div>
      <label className={styles.switch}>
        <input
          type="checkbox"
          aria-label={KEEP_OUT}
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
      title: `Remove ${wishCount} songs from your wishlist?`,
      message: `Every song "${name}" put on your wishlist comes off it, and its syncs won't add them again for a while. Songs that already downloaded stay.`,
      confirmText: 'Remove',
      destructive: true,
    });
    if (!ok) return;
    setWishBusy(true);
    try {
      const removed = await removePlaylistWishlist(rowId);
      window.showToast?.(`Removed ${removed} songs from your wishlist`, 'success');
      setWishCount(await fetchPlaylistWishlistCount(rowId));
    } catch (err) {
      window.showToast?.(`Error: ${err instanceof Error ? err.message : String(err)}`, 'error');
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
        aria-label="Close settings"
        tabIndex={-1}
        onClick={onClose}
      />
      <div
        className={`playlist-settings-sheet ${styles.sheet}`}
        role="dialog"
        aria-modal="true"
        aria-label={`Settings for ${name}`}
      >
        <div className={styles.sheetHead}>
          <div>
            <h2 className={styles.sheetTitle}>Settings</h2>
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
            Done
          </button>
        </div>

        <div className={styles.group}>
          <div className={styles.row}>
            <div className={styles.rowText}>
              <div className={styles.rowTitle}>Name</div>
              <div className={styles.rowDesc}>
                {own ? 'Shown here and on your server' : `Leave blank to use “${row.name ?? ''}”`}
              </div>
            </div>
            <input
              className={styles.field}
              aria-label="Name"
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
                <div className={styles.rowTitle}>Cover art</div>
                <div className={styles.rowDesc}>A new cover from its genres and mood</div>
              </div>
              <button type="button" className={styles.link} onClick={onGenerateCover}>
                Generate cover art
              </button>
            </div>
          ) : null}
          {onUploadCover ? (
            <div className={styles.row}>
              <div className={styles.rowText}>
                <div className={styles.rowTitle}>Your own cover</div>
                <div className={styles.rowDesc}>A JPG, PNG or WebP from this device</div>
              </div>
              {/* the cover menu on the playlist had this; Settings, where the
                  other two cover actions are, did not */}
              <label className={styles.link}>
                Upload artwork
                <input
                  type="file"
                  accept="image/jpeg,image/png,image/webp"
                  hidden
                  aria-label="Upload artwork"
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
                  {row.source_image_url ? 'Original cover' : 'Your cover'}
                </div>
                <div className={styles.rowDesc}>
                  {row.source_image_url
                    ? 'Put back the cover it came with'
                    : 'Back to the collage of its songs'}
                </div>
              </div>
              <button type="button" className={styles.link} onClick={onRestoreCover}>
                {row.source_image_url ? 'Restore original' : 'Remove cover'}
              </button>
            </div>
          ) : null}
        </div>

        {onTogglePrivatePlays && !row.is_request_list ? (
          <>
            <div className={styles.groupLabel}>Listening</div>
            <div className={styles.group}>
              <TasteRow playlistId={row.id} name={name} silent={Boolean(row.private_plays)} />
              <div className={styles.row}>
                <div className={styles.rowText}>
                  <div className={styles.rowTitle}>Don&apos;t count plays from this playlist</div>
                  <div className={styles.rowDesc}>
                    For sleep or kids playlists. Songs you play from here stay out of your history,
                    stats, mixes and scrobbles
                  </div>
                </div>
                <label className={styles.switch}>
                  <input
                    type="checkbox"
                    aria-label="Don't count plays from this playlist"
                    checked={Boolean(row.private_plays)}
                    onChange={(e) => onTogglePrivatePlays(e.target.checked)}
                  />
                  <span />
                </label>
              </div>
            </div>
          </>
        ) : null}

        <div className={styles.groupLabel}>Syncing</div>
        <div className={styles.group}>
          <div className={styles.row}>
            <div className={styles.rowText}>
              <div className={styles.rowTitle}>Schedule</div>
              <div className={styles.rowDesc}>
                {onSchedule ? scheduleLabel : 'Auto-Sync cannot refresh this source'}
              </div>
            </div>
            {onSchedule ? (
              <button
                type="button"
                className={styles.link}
                onClick={(e) => onSchedule(e.currentTarget)}
              >
                Change
              </button>
            ) : (
              <span className={styles.rowDesc}>Can’t be scheduled</span>
            )}
          </div>
          <div className={styles.row}>
            <div className={styles.rowText}>
              <div className={styles.rowTitle}>Sync mode</div>
              <div className={styles.rowDesc}>
                What happens on your server when the source changes
              </div>
            </div>
            <select
              className={styles.field}
              aria-label="Sync mode"
              value={row.sync_mode ?? ''}
              onChange={(e) => onSetSyncMode(e.target.value)}
            >
              <option value="">Use global setting</option>
              <option value="reconcile">Reconcile (match the source)</option>
              <option value="append">Append only (never remove tracks)</option>
              <option value="replace">Replace (delete and recreate)</option>
            </select>
          </div>
          {showWish && wishCount > 0 ? (
            <div className={styles.row}>
              <div className={styles.rowText}>
                <div className={styles.rowTitle}>On your wishlist from this playlist</div>
                <div className={styles.rowDesc}>
                  {wishCount} {wishCount === 1 ? 'song' : 'songs'} its syncs added, still waiting
                </div>
              </div>
              <button
                type="button"
                className={styles.link}
                disabled={wishBusy}
                onClick={() => void removeWish()}
              >
                {wishBusy ? 'Removing' : 'Remove them'}
              </button>
            </div>
          ) : null}
          {onToggleAutoSync && !row.is_request_list ? (
            <div className={styles.row}>
              <div className={styles.rowText}>
                <div className={styles.rowTitle}>Sync with all my playlists</div>
                <div className={styles.rowDesc}>
                  {row.auto_sync === 0 || row.auto_sync === false
                    ? 'Left out: this mirror was made when you identified the playlist. Turn on to sync it, and get its missing songs, with the rest'
                    : 'Sync all playlists includes this one, and wishlists its missing songs'}
                </div>
              </div>
              <label className={styles.switch}>
                <input
                  type="checkbox"
                  aria-label="Sync with all my playlists"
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
                <div className={styles.rowTitle}>Keep changes made in your music apps</div>
                <div className={styles.rowDesc}>
                  Songs added to or removed from this playlist on your server come back here on the
                  next sync, instead of being undone
                </div>
              </div>
              <label className={styles.switch}>
                <input
                  type="checkbox"
                  aria-label="Keep changes made in your music apps"
                  checked={Boolean(row.keep_server_edits)}
                  onChange={(e) => onToggleKeepServerEdits(e.target.checked)}
                />
                <span />
              </label>
            </div>
          ) : null}
        </div>

        <div className={styles.groupLabel}>Downloads</div>
        <div className={styles.group}>
          {profileHtml ? (
            <div className={styles.row}>
              <div className={styles.rowText}>
                <div className={styles.rowTitle}>Quality profile</div>
              </div>
              <span className={styles.profileSlot} dangerouslySetInnerHTML={profileMarkup} />
            </div>
          ) : null}
          <div className={styles.row}>
            <div className={styles.rowText}>
              <div className={styles.rowTitle}>Organize by playlist</div>
              <div className={styles.rowDesc}>
                Downloads go into a folder named after this playlist. Missed tracks download
                directly instead of going to the wishlist
              </div>
            </div>
            <label className={styles.switch}>
              <input
                type="checkbox"
                aria-label="Organize by playlist"
                checked={Boolean(row.organize_by_playlist)}
                onChange={(e) => onToggleOrganize(e.target.checked)}
              />
              <span />
            </label>
          </div>
          {canRotate ? (
            <div className={styles.row}>
              <div className={styles.rowText}>
                <div className={styles.rowTitle}>Rotating</div>
                <div className={styles.rowDesc}>
                  Removes a song this playlist downloaded once it leaves the playlist. Songs you
                  played, favourited or still have in another playlist stay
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
                      Cleaner settings
                    </a>
                  </div>
                ) : null}
              </div>
              <label className={styles.switch}>
                <input
                  type="checkbox"
                  aria-label="Rotating"
                  checked={Boolean(row.rotating)}
                  onChange={(e) => onToggleRotating?.(e.target.checked)}
                />
                <span />
              </label>
            </div>
          ) : null}
          {onToggleCurated && !own ? (
            <div className={styles.row}>
              <div className={styles.rowText}>
                <div className={styles.rowTitle}>Arrange it yourself</div>
                <div className={styles.rowDesc}>
                  Add songs from your library or by name, put them anywhere and reorder the list.
                  Refreshing keeps your songs and your order, and still brings in what the source
                  adds. Your server playlist follows this order in any sync mode; with Append only,
                  songs you add on the server stay next to the song they followed
                </div>
              </div>
              <label className={styles.switch}>
                <input
                  type="checkbox"
                  aria-label="Arrange it yourself"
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
                <div className={styles.rowTitle}>Keep songs the source drops</div>
                <div className={styles.rowDesc}>
                  A song that leaves the source, or goes missing from its catalogue, stays here
                  until you remove it
                </div>
              </div>
              <label className={styles.switch}>
                <input
                  type="checkbox"
                  aria-label="Keep songs the source drops"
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
                <div className={styles.rowTitle}>Find uncatalogued tracks</div>
                <div className={styles.rowDesc}>
                  Searches for bootlegs, edits and unofficial remixes by this playlist&apos;s own
                  artist and title when no catalog has them. A file is only taken when its name says
                  it is that exact version, and it is tagged from the playlist
                </div>
              </div>
              <label className={styles.switch}>
                <input
                  type="checkbox"
                  aria-label="Find uncatalogued tracks"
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
                <div className={styles.rowTitle}>Auto-remove fulfilled</div>
                <div className={styles.rowDesc}>
                  Removes a track from the Spotify playlist once it’s in your library
                </div>
              </div>
              <label className={styles.switch}>
                <input
                  type="checkbox"
                  aria-label="Auto-remove fulfilled"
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
            <div className={styles.groupLabel}>Source</div>
            <div className={styles.group}>
              <div className={styles.row}>
                <div className={styles.rowText}>
                  <div className={styles.rowTitle}>{sourceLabel} playlist</div>
                  <div className={styles.rowDesc}>The playlist this one follows</div>
                </div>
                <button type="button" className={styles.link} onClick={onEditSource}>
                  Edit source link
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
              Clear &amp; re-identify
            </button>
          ) : (
            <span />
          )}
          <button
            type="button"
            className={`${styles.link} ${styles.linkDanger}`}
            onClick={onDelete}
          >
            {own ? 'Delete playlist' : 'Delete mirror'}
          </button>
        </div>
      </div>
    </>
  );
}
