/**
 * the ask for a title you don't own, through soulsync's own request system:
 * a profile that may download gets it straight away, one that asks files a
 * request for whoever approves, and one that may do neither sees nothing.
 * every rule (quotas, ratings, qualities) is the server's, not ours.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import {
  requestOptionsQuery,
  requestTitle,
  titleStandingQuery,
  type RequestResult,
} from '../-player.api';
import { styles as s } from './kit';

export function RequestButton({
  kind,
  tmdbId,
  title,
  year,
  poster,
}: {
  kind: 'movie' | 'show';
  tmdbId: number;
  title: string;
  year?: number | string | null;
  poster?: string | null;
}) {
  const options = useQuery(requestOptionsQuery());
  // already wanted, by you or anyone: the server's word before any click
  const standing = useQuery({ ...titleStandingQuery(kind, tmdbId), enabled: tmdbId > 0 }).data;
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<RequestResult | null>(null);
  const mode = options.data?.[kind] ?? 'none';
  if (mode === 'none') return null;

  const known = result
    ? null
    : standing?.request === 'available'
      ? 'Already in your library'
      : standing?.request === 'mine'
        ? 'Requested'
        : standing?.request === 'on_the_way'
          ? standing.status === 'downloading'
            ? 'Downloading'
            : 'On your wishlist'
          : null;
  const done = (result && result.state !== 'error') || !!known;
  const label = known
    ? known
    : busy
      ? mode === 'download'
        ? 'Adding…'
        : 'Asking…'
      : result?.state === 'got'
        ? 'On your wishlist'
        : result?.state === 'asked'
          ? result.already
            ? 'Already requested'
            : 'Requested'
          : result?.state === 'on-the-way'
            ? 'Already on the way'
            : result?.state === 'owned'
              ? 'Already in your library'
              : mode === 'download'
                ? 'Request'
                : 'Request';

  return (
    <span className={s.requestWrap}>
      <button
        type="button"
        className={s.btnPrimary}
        disabled={busy || !!done}
        onClick={async () => {
          setBusy(true);
          const r = await requestTitle({
            kind,
            tmdb_id: tmdbId,
            title,
            year,
            poster_url: poster,
            get: mode === 'download',
          });
          setBusy(false);
          setResult(r);
          if (r.state === 'got' || r.state === 'owned')
            void queryClient.invalidateQueries({ queryKey: ['player', 'video-catalog'] });
          if (r.state !== 'error')
            void queryClient.invalidateQueries({
              queryKey: ['player', 'title-standing', kind, tmdbId],
            });
        }}
        data-nav
      >
        {label}
      </button>
      {result?.state === 'error' ? (
        <span className={s.requestError} role="alert">
          {result.message}
        </span>
      ) : !result && !known && standing?.request === 'others' ? (
        <span className={s.notYet}>Someone already asked: yours joins that request</span>
      ) : mode === 'ask' && !result && !known ? (
        <span className={s.notYet}>Sent to whoever approves requests</span>
      ) : null}
    </span>
  );
}
