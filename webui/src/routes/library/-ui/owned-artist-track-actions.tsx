import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { apiClient, readJson } from '@/app/api-client';
import { useLeftOut } from '@/features/left-out/left-out';
import { t as i18nT, useTranslation } from '@/i18n';
import { getShellProfileContext } from '@/platform/shell/bridge';

import type { LibraryV2Track } from '../-library-v2.types';

import { LIBRARY_V2_QUERY_KEY, materializeLibraryV2MissingTrack } from '../-library-v2.api';
import { albumQueueRows } from '../-library-v2.play';
import { ActionMenu, type ActionMenuItem } from '../../artist-detail/-ui/action-menu';
import { HaveTrackModal } from '../../artist-detail/-ui/missing-track-modals';
import { ReidentifyModal } from '../../artist-detail/-ui/reidentify-modal';
import styles from './library-v2-page.module.css';
import { UseFileModal } from './use-file-modal';

// the per-track extras dev's artist page had and the owned view lost:
// play next, add to queue, re-identify, and "i have this" on a missing slot.

function isAdmin(): boolean {
  return getShellProfileContext()?.isAdmin === true;
}

export function ownedTrackQueueRow(
  track: LibraryV2Track,
  albumId: number | undefined,
  albumTitle: string,
  artistName: string,
) {
  return albumQueueRows(
    { id: albumId ?? 0, title: albumTitle, image_url: null, tracks: [track] },
    artistName,
  )[0];
}

/** #2094: each row with no file whose position is held by exactly one row
 *  that has the file. that row is a leftover (a retag or re-identify moved
 *  its file over) and can be folded into the one that kept it. */
export function leftoverSlotKeepers(
  tracks: LibraryV2Track[],
): Map<number, { id: number; title: string }> {
  const slot = (t: LibraryV2Track) => `${t.disc_number ?? 1}:${t.track_number}`;
  const filed = new Map<string, LibraryV2Track[]>();
  for (const t of tracks) {
    if (t.id == null || t.track_number == null) continue;
    if (t.file_status === 'missing' || !t.file?.path) continue;
    filed.set(slot(t), [...(filed.get(slot(t)) ?? []), t]);
  }
  const keepers = new Map<number, { id: number; title: string }>();
  for (const t of tracks) {
    if (t.id == null || t.track_number == null || t.file_status !== 'missing') continue;
    const there = filed.get(slot(t)) ?? [];
    if (there.length === 1)
      keepers.set(t.id, { id: there[0].id as number, title: there[0].title ?? '' });
  }
  return keepers;
}

export function OwnedTrackMoreMenu({
  track,
  albumId,
  albumTitle,
  artistName,
  slotKeeper,
}: {
  track: LibraryV2Track;
  albumId: number | undefined;
  albumTitle: string;
  artistName: string;
  slotKeeper?: { id: number; title: string };
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [dialog, setDialog] = useState<'reidentify' | 'have' | 'move' | 'replace' | null>(null);
  // the missing row's catalogue id; a slot only the tracklist knows gets one
  // when the move opens (the monitor toggle does the same)
  const [slotId, setSlotId] = useState<number | null>(track.id ?? null);
  const hasFile = Boolean(track.file?.path);
  const admin = isAdmin();
  const label = track.title || 'Unknown Track';
  const refresh = () => void queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
  const taste = useLeftOut(hasFile ? { kind: 'track', name: label, artist: artistName } : null);

  const items: ActionMenuItem[] = [];
  if (hasFile) {
    const row = ownedTrackQueueRow(track, albumId, albumTitle, artistName);
    items.push(
      {
        key: 'next',
        label: t('library.artistTrackActions.playNext', { defaultValue: 'Play next' }),
        onSelect: () => window.playNext?.(row),
      },
      {
        key: 'queue',
        label: t('library.artistTrackActions.addToQueue', { defaultValue: 'Add to queue' }),
        onSelect: () => window.addToQueue?.(row),
      },
    );
    if (admin && track.id != null)
      items.push({
        key: 'reidentify',
        label: t('library.artistTrackActions.reidentify', { defaultValue: 'Re-identify…' }),
        title: t('library.artistTrackActions.reidentifyHint', {
          defaultValue: 'Re-file this track under a different release',
        }),
        onSelect: () => setDialog('reidentify'),
      });
    if (admin && track.id != null)
      items.push({
        key: 'replace',
        label: t('library.artistTrackActions.replaceFile', {
          defaultValue: 'Use my own file instead…',
        }),
        title: t('library.artistTrackActions.replaceFileHint', {
          defaultValue: 'Put a file from this computer or your folders in place of this one',
        }),
        onSelect: () => setDialog('replace'),
      });
    if (taste.offered)
      items.push({ key: 'left-out', label: taste.label, onSelect: () => void taste.toggle() });
  } else if (admin && albumId) {
    items.push({
      key: 'move',
      label: t('library.artistTrackActions.useFile', { defaultValue: 'Use a file I have…' }),
      title: t('library.artistTrackActions.useFileHint', {
        defaultValue:
          'Fill this slot from a file you already have, in your library, your folders or on this computer, instead of downloading it',
      }),
      onSelect: () => void openMove(),
    });
    // #2241: both fill the slot from a track you have. Use a file moves it
    // out of its old album; Copy keeps it there too (a song on a single and
    // on the album), so the menu says which one does which.
    items.push({
      key: 'have',
      label: t('library.artistTrackActions.copyTrack', { defaultValue: 'Copy a track here…' }),
      title: t('library.artistTrackActions.copyTrackHint', {
        defaultValue:
          'Copy a track you already have into this slot: the original stays where it is',
      }),
      onSelect: () => setDialog('have'),
    });
    if (slotKeeper && track.id != null) {
      const trackId = track.id;
      items.push({
        key: 'remove-leftover',
        label: t('library.artistTrackActions.removeRow', { defaultValue: 'Remove This Row…' }),
        title: t('library.artistTrackActions.removeRowHint', {
          defaultValue: 'Fold this row into "{{title}}", which has the file at this position',
          title: slotKeeper.title,
        }),
        onSelect: () => void removeLeftover(trackId, label, slotKeeper.title, refresh),
      });
    }
  }
  if (!items.length) return null;

  async function openMove() {
    if (slotId != null) {
      setDialog('move');
      return;
    }
    if (!albumId || track.track_number == null) {
      window.showToast?.(
        t('library.artistTrackActions.noTrackNumber', {
          defaultValue: 'This slot has no track number to link a file to',
        }),
        'error',
      );
      return;
    }
    try {
      const created = await materializeLibraryV2MissingTrack(albumId, {
        track_number: Number(track.track_number),
        disc_number: track.disc_number ?? 1,
        title: track.title ?? undefined,
      });
      setSlotId(created.track_id);
      setDialog('move');
    } catch (error) {
      window.showToast?.(
        (error as Error).message ||
          t('library.artistTrackActions.openMoveFailed', {
            defaultValue: 'Could not open the move',
          }),
        'error',
      );
    }
  }

  return (
    <>
      <ActionMenu
        heading={<strong>{label}</strong>}
        items={items}
        trigger={(props) => (
          <button
            type="button"
            {...props}
            className={styles.iconAction}
            aria-label={t('library.artistTrackActions.moreFor', {
              defaultValue: 'More for {{label}}',
              label,
            })}
            title={t('library.artistTrackActions.more', { defaultValue: 'More' })}
            onClick={(e) => {
              e.stopPropagation();
              props.onClick(e);
            }}
          >
            ⋯
          </button>
        )}
      />
      {dialog === 'reidentify' ? (
        <ReidentifyModal
          trackId={track.id}
          trackTitle={label}
          artistName={artistName}
          albumTitle={albumTitle}
          imageUrl=""
          onApplied={(message) => {
            window.showToast?.(message, 'success');
            refresh();
          }}
          onClose={() => setDialog(null)}
        />
      ) : null}
      {(dialog === 'move' || dialog === 'replace') && slotId != null ? (
        <UseFileModal
          trackId={slotId}
          replacing={dialog === 'replace'}
          title={track.title ?? ''}
          trackNumber={track.track_number ?? null}
          albumTitle={albumTitle}
          artistName={artistName}
          onLinked={refresh}
          onClose={() => setDialog(null)}
        />
      ) : null}
      {dialog === 'have' && albumId ? (
        <HaveTrackModal
          track={{
            id: track.id,
            title: track.title ?? '',
            track_number: track.track_number,
            disc_number: track.disc_number ?? 1,
            duration: track.duration ?? undefined,
            artists: track.artists?.map((a) => ({ name: a.name })) ?? [],
          }}
          album={{ id: albumId, title: albumTitle }}
          artist={{ id: null, name: artistName, imageUrl: '' }}
          // the copy modal toasts its own result
          onImported={refresh}
          onClose={() => setDialog(null)}
        />
      ) : null}
    </>
  );
}

async function removeLeftover(
  trackId: number,
  label: string,
  keptTitle: string,
  refresh: () => void,
): Promise<void> {
  if (typeof window.showConfirmDialog !== 'function') return;
  const ok = await window.showConfirmDialog({
    title: i18nT('library.artistTrackActions.removeRowTitle', { defaultValue: 'Remove this row' }),
    message: i18nT('library.artistTrackActions.removeRowMessage', {
      defaultValue:
        '"{{label}}" has no file, and "{{keptTitle}}" has the file at the same position. The row is removed and its plays and history move to "{{keptTitle}}". No files are touched.',
      label,
      keptTitle,
    }),
    confirmText: i18nT('library.artistTrackActions.removeConfirm', { defaultValue: 'Remove' }),
    destructive: true,
  });
  if (!ok) return;
  try {
    await readJson(apiClient.post(`library/v2/tracks/${trackId}/remove-leftover`));
    window.showToast?.(
      i18nT('library.artistTrackActions.removed', {
        defaultValue: 'Removed "{{label}}"',
        label,
      }),
      'success',
    );
    refresh();
  } catch (error) {
    window.showToast?.(
      (error as Error).message ||
        i18nT('library.artistTrackActions.removeRowFailed', {
          defaultValue: 'Could not remove the row',
        }),
      'error',
    );
  }
}

/** "unlock hand-tagged details" for the album menu. renders only for an
 *  album that was tagged by hand from basic search. */
export function AlbumUnlockMenuItem({
  albumId,
  className,
  onDone,
}: {
  albumId: number;
  className?: string;
  onDone?: () => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const lockQuery = useQuery({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'manual-lock', albumId],
    queryFn: () =>
      readJson<{ metadata_locked?: boolean }>(apiClient.get(`album/${albumId}/metadata-lock`)),
    enabled: isAdmin(),
    staleTime: 60_000,
  });
  if (!lockQuery.data?.metadata_locked) return null;
  return (
    <button
      type="button"
      className={className}
      title={t('library.artistTrackActions.unlockHint', {
        defaultValue:
          'It was tagged by hand. Unlocking lets enrichment and the maintenance jobs rematch it.',
      })}
      onClick={async () => {
        try {
          await readJson(apiClient.delete(`album/${albumId}/metadata-lock`));
          window.showToast?.(
            t('library.artistTrackActions.unlocked', {
              defaultValue: 'Album unlocked, enrichment may rematch it',
            }),
            'success',
          );
          void queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
        } catch (error) {
          window.showToast?.(
            (error as Error).message ||
              t('library.artistTrackActions.unlockFailed', { defaultValue: 'Unlock failed' }),
            'error',
          );
        }
        onDone?.();
      }}
    >
      {t('library.artistTrackActions.unlockButton', { defaultValue: 'Unlock hand-tagged details' })}
    </button>
  );
}
