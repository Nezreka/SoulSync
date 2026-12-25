import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useSearch } from '@tanstack/react-router';
import { useState } from 'react';

import { useTranslation } from '@/i18n';
import { useMusicGet } from '@/platform/shell/download-rights';

import {
  LIBRARY_V2_QUERY_KEY,
  libraryV2EnabledQueryOptions,
  libraryV2EnhanceQueryOptions,
  startLibraryV2Enhance,
} from '../-library-v2.api';
import { EnhanceQualityModal } from './enhance-quality-modal';
import styles from './library-v2-page.module.css';

// dev's album "upgrade n": the album's files below their quality profile,
// picked in the same enhance modal the artist toolbar uses. on an artist's
// page it reads the artist's enhance list (already fetched for the toolbar)
// so a page of albums costs no extra requests. on the album's own page there
// is no artist list to read, and the button was simply not there (#2287): it
// asks for the album's own list.

export function AlbumUpgradeButton({
  albumId,
  albumTitle,
}: {
  albumId: number;
  albumTitle: string;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const search = useSearch({ strict: false }) as { artist?: number };
  const artistId = typeof search.artist === 'number' ? search.artist : null;
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const enabled = useQuery(libraryV2EnabledQueryOptions()).data;
  const canWish = enabled?.canWish === true;
  const canWrite = enabled?.canWrite === true;
  // #2173: an upgrade searches and downloads. a profile that asks first (or
  // can't get music) never sees it; the server refuses it the same way
  const live = useMusicGet().mode === 'download';
  const canUpgrade = canWish && enabled?.canDownload === true && live;
  const enhance = useQuery({
    ...(artistId != null
      ? libraryV2EnhanceQueryOptions('artists', artistId)
      : libraryV2EnhanceQueryOptions('albums', albumId)),
    enabled: canUpgrade,
  });
  const tracks = (enhance.data?.tracks ?? []).filter(
    (track) => artistId == null || track.album_id === albumId,
  );
  if (!canUpgrade || tracks.length === 0) return null;
  return (
    <>
      <button
        type="button"
        className={styles.btnGhost}
        title={t('library.albumUpgrade.upgradeHint', {
          defaultValue: 'Files on this album below their quality profile — pick which to upgrade',
        })}
        disabled={busy}
        onClick={(e) => {
          e.stopPropagation();
          setOpen(true);
        }}
      >
        {t('library.albumUpgrade.upgradeCount', {
          defaultValue: 'Upgrade {{n}}',
          n: tracks.length,
        })}
      </button>
      {open ? (
        <EnhanceQualityModal
          title={albumTitle}
          tracks={tracks}
          scope={
            artistId != null
              ? { entity: 'artists', id: artistId, albumId }
              : { entity: 'albums', id: albumId }
          }
          canChooseTarget={canWrite}
          onClose={() => setOpen(false)}
          onEnhance={(trackIds, targetProfileId) => {
            setOpen(false);
            setBusy(true);
            void startLibraryV2Enhance('albums', albumId, trackIds, targetProfileId)
              .then(() => {
                window.showToast?.(
                  t('library.albumUpgrade.upgrading', {
                    defaultValue: 'Upgrading {{n}} track(s) on {{album}}',
                    n: trackIds.length,
                    album: albumTitle,
                  }),
                  'success',
                );
                void queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
              })
              .catch((error: Error) =>
                window.showToast?.(
                  error.message ||
                    t('library.albumUpgrade.upgradeFailed', { defaultValue: 'Upgrade failed' }),
                  'error',
                ),
              )
              .finally(() => setBusy(false));
          }}
        />
      ) : null}
    </>
  );
}
