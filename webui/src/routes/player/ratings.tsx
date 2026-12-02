/**
 * Your ratings: everything you've rated, in the player or a music app
 * (songs and albums share their stars), newest first or by your stars,
 * narrowed to one kind. each row opens its page; a review you wrote shows
 * its first line.
 */

import { useQuery } from '@tanstack/react-query';
import { createFileRoute, useNavigate } from '@tanstack/react-router';

import { remoteImage } from './-lib/images';
import { Empty, PageTitle, PlayerLink, styles as s } from './-ui/kit';
import { myRatingsQuery, type RateKind } from './-ui/ratings/ratings-api';
import r from './-ui/ratings/ratings.module.css';
import { Stars } from './-ui/ratings/stars';
import { ago } from './-ui/social/reactions';

const KINDS: { value: RateKind | ''; label: string }[] = [
  { value: '', label: 'Everything' },
  { value: 'movie', label: 'Movies' },
  { value: 'show', label: 'Shows' },
  { value: 'season', label: 'Seasons' },
  { value: 'episode', label: 'Episodes' },
  { value: 'album', label: 'Albums' },
  { value: 'track', label: 'Songs' },
  { value: 'audiobook', label: 'Audiobooks' },
  { value: 'podcast_episode', label: 'Podcasts' },
  { value: 'youtube', label: 'YouTube' },
];

const SORTS = [
  { value: 'recent', label: 'Newest' },
  { value: 'rating', label: 'Highest' },
  { value: 'lowest', label: 'Lowest' },
] as const;

type Sort = (typeof SORTS)[number]['value'];

const SQUARE = new Set(['album', 'track', 'audiobook', 'podcast_episode']);

export const Route = createFileRoute('/player/ratings')({
  validateSearch: (search: Record<string, unknown>): { kind?: RateKind; sort?: Sort } => {
    const out: { kind?: RateKind; sort?: Sort } = {};
    if (KINDS.some((k) => k.value && k.value === search.kind)) out.kind = search.kind as RateKind;
    if (SORTS.some((x) => x.value === search.sort)) out.sort = search.sort as Sort;
    return out;
  },
  component: RatingsPage,
});

function RatingsPage() {
  const { kind = '', sort = 'recent' } = Route.useSearch();
  const navigate = useNavigate({ from: '/player/ratings' });
  const q = useQuery(myRatingsQuery(kind, sort));
  // the kind pills count from the unfiltered list, so they don't vanish when one is picked
  const all = useQuery(myRatingsQuery('', 'recent'));
  const counts = all.data?.counts ?? {};
  const rows = q.data?.ratings ?? [];
  const go = (next: { kind?: RateKind | ''; sort?: Sort }) =>
    void navigate({
      search: (prev) => {
        const k = 'kind' in next ? next.kind || undefined : prev.kind;
        return { ...prev, kind: k, sort: next.sort ?? prev.sort };
      },
      replace: true,
    });
  return (
    <>
      <PageTitle>Your ratings</PageTitle>
      <div className={r.filters}>
        <div className={r.sorts} role="group" aria-label="Show">
          {KINDS.filter((k) => !k.value || counts[k.value]).map((k) => (
            <button
              key={k.value || 'all'}
              type="button"
              className={r.sortPill}
              aria-pressed={kind === k.value}
              onClick={() => go({ kind: k.value })}
              data-nav
            >
              {k.label}
              {k.value && counts[k.value] ? ` · ${counts[k.value]}` : ''}
            </button>
          ))}
        </div>
        <div className={r.sorts} role="group" aria-label="Sort">
          {SORTS.map((x) => (
            <button
              key={x.value}
              type="button"
              className={r.sortPill}
              aria-pressed={sort === x.value}
              onClick={() => go({ sort: x.value })}
              data-nav
            >
              {x.label}
            </button>
          ))}
        </div>
      </div>
      {q.isLoading ? <div className={s.skeleton} style={{ height: '40vh' }} /> : null}
      {q.data && !rows.length ? (
        <Empty title={kind ? 'Nothing rated here yet' : 'Nothing rated yet'}>
          Rate anything from its page, or when it finishes. Songs and albums you rate in a music app
          show up here too.
        </Empty>
      ) : null}
      {rows.length ? (
        <ol className={r.mineList}>
          {rows.map((row) => {
            const art = remoteImage(row.artwork, 'card');
            const inner = (
              <>
                <span
                  className={r.mineArt}
                  data-square={SQUARE.has(row.item_type) ? 'true' : undefined}
                >
                  {art ? <img src={art} alt="" loading="lazy" decoding="async" /> : null}
                </span>
                <span className={r.mineText}>
                  <span className={r.mineTitle}>{row.title}</span>
                  <span className={r.mineSub}>
                    {[row.subtitle, KINDS.find((k) => k.value === row.item_type)?.label]
                      .filter(Boolean)
                      .join(' · ')}
                  </span>
                  {row.review?.body && !row.review.spoiler ? (
                    <span className={r.mineSub}>“{row.review.body}”</span>
                  ) : null}
                </span>
                <span className={r.mineStars}>
                  <Stars value={row.rating} size={14} />
                  <span className={r.summaryCount}>{row.rated_at ? ago(row.rated_at) : ''}</span>
                </span>
              </>
            );
            return (
              <li key={`${row.item_type}:${row.item_id}`}>
                {row.href ? (
                  <PlayerLink href={row.href} className={r.mineRow} data-nav>
                    {inner}
                  </PlayerLink>
                ) : (
                  <div className={r.mineRow}>{inner}</div>
                )}
              </li>
            );
          })}
        </ol>
      ) : null}
    </>
  );
}
