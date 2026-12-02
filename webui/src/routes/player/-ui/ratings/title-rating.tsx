/**
 * a title page's stars: "On your server" beside the outside scores (the
 * average of everyone here who rated it), and yours, set in one click.
 * the guest sees the server's score and nothing to set.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import type { RateMeta, TitleRating } from './ratings-api';

import { styles as s } from '../kit';
import { notifyError } from '../notice';
import { rateEdits, ratingQuery, starsText } from './ratings-api';
import r from './ratings.module.css';
import { StarPicker } from './stars';

/** after any rating change: the title's numbers, its reviews, your list, the libraries */
export function invalidateRatings(
  queryClient: ReturnType<typeof useQueryClient>,
  kind: string,
  id: string,
) {
  void queryClient.invalidateQueries({ queryKey: ['player', 'rating', kind, id] });
  void queryClient.invalidateQueries({ queryKey: ['player', 'reviews', kind, id] });
  void queryClient.invalidateQueries({ queryKey: ['player', 'my-ratings'] });
  void queryClient.invalidateQueries({ queryKey: ['player', 'ratings-lookup', kind] });
}

/**
 * one title's saves go out one after another, and only the newest answer
 * is drawn: a quick 5 then 4½ (keys, a remote) must end on 4½, whatever
 * order the server answers in. shared by the page, a sheet and the card
 */
const chains = new Map<string, Promise<unknown>>();
const latest = new Map<string, number>();

export function saveInOrder(kind: string, id: string, stars: number | null, meta?: RateMeta) {
  const k = `${kind}:${id}`;
  const n = (latest.get(k) ?? 0) + 1;
  latest.set(k, n);
  const run = (chains.get(k) ?? Promise.resolve()).then(() => rateEdits.set(kind, id, stars, meta));
  chains.set(
    k,
    run.catch(() => undefined),
  );
  return run.then((got) => ({ ...got, stale: latest.get(k) !== n }));
}

export function useRate(kind: string, id: string, meta?: RateMeta) {
  const queryClient = useQueryClient();
  const key = ratingQuery(kind, id).queryKey;
  return useMutation({
    mutationFn: (stars: number | null) => saveInOrder(kind, id, stars, meta),
    onMutate: (stars) => {
      queryClient.setQueryData<TitleRating>(key, (old) => (old ? { ...old, rating: stars } : old));
    },
    onSuccess: (got) => {
      if (got.stale) return;
      queryClient.setQueryData<TitleRating>(key, (old) =>
        old ? { ...old, rating: got.rating, server: got.server } : old,
      );
      invalidateRatings(queryClient, kind, id);
    },
    onError: (err) => {
      void queryClient.invalidateQueries({ queryKey: key });
      notifyError("That rating didn't save")(err);
    },
  });
}

/** the server's score, drawn like the outside scores beside it */
export function ServerScore({ kind, id }: { kind: string; id: string }) {
  const q = useQuery(ratingQuery(kind, id));
  const server = q.data?.server;
  if (!server?.count || server.average === null) return null;
  return (
    <a
      href="#server-reviews"
      className={`${s.rating} ${r.serverChip}`}
      title={`${server.count} ${server.count === 1 ? 'person' : 'people'} on this server rated it`}
      onClick={(e) => {
        const to = document.getElementById('server-reviews');
        if (!to) return;
        e.preventDefault();
        to.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }}
    >
      <span className={s.ratingValue}>
        <span className={r.serverStar} aria-hidden="true">
          ★
        </span>
        {server.average.toFixed(1)}
      </span>
      <span className={s.ratingLabel}>On your server · {server.count}</span>
    </a>
  );
}

/** your stars on a title page; nothing for the guest */
export function YourRating({
  kind,
  id,
  meta,
  size = 24,
  label = 'Your rating',
}: {
  kind: string;
  id: string;
  meta?: RateMeta;
  size?: number;
  label?: string;
}) {
  const q = useQuery(ratingQuery(kind, id));
  const rate = useRate(kind, id, meta);
  if (!q.data?.can.rate) return null;
  const v = q.data.rating;
  return (
    <div className={r.yours}>
      <span className={r.yoursLabel}>{label}</span>
      <StarPicker value={v} onChange={(next) => rate.mutate(next)} size={size} label={label} />
      <span className={r.yoursValue} aria-hidden="true">
        {v ? starsText(v) : 'Rate it'}
      </span>
    </div>
  );
}

/**
 * both, for a page without an outside scores strip (an album, an episode,
 * an audiobook): the server's score, then yours
 */
export function HeroRating({ kind, id, meta }: { kind: string; id: string; meta?: RateMeta }) {
  return (
    <div className={r.heroRow}>
      <div className={s.ratings}>
        <ServerScore kind={kind} id={id} />
      </div>
      <YourRating kind={kind} id={id} meta={meta} />
    </div>
  );
}
