/**
 * Home's "Reviewed on your server": what people here said lately about
 * things you can watch or hear, one card per title, newest first. quiet:
 * nothing at all when nobody reviewed anything.
 */

import { useQuery } from '@tanstack/react-query';

import { remoteImage } from '../../-lib/images';
import { Rail, PlayerLink } from '../kit';
import { ago } from '../social/reactions';
import { recentReviewsQuery } from './ratings-api';
import r from './ratings.module.css';
import { Stars } from './stars';

export function ReviewedRow() {
  const q = useQuery(recentReviewsQuery());
  const rows = (q.data ?? []).filter((x) => x.title.href);
  if (!rows.length) return null;
  return (
    <Rail title="Reviewed on your server">
      {rows.map((rv) => {
        const art = remoteImage(rv.title.artwork, 'card');
        const href = rv.title.href!;
        return (
          <PlayerLink
            key={rv.id}
            href={`${href}${href.includes('?') ? '&' : '?'}review=${rv.id}`}
            className={r.homeCard}
            aria-label={`${rv.profile.name} reviewed ${rv.title.title}`}
            data-nav
          >
            <span className={r.homeTop}>
              <span className={r.homeArt}>
                {art ? <img src={art} alt="" loading="lazy" decoding="async" /> : null}
              </span>
              <span className={r.mineText}>
                <span className={r.mineTitle}>{rv.title.title}</span>
                {rv.rating ? <Stars value={rv.rating} size={12} /> : null}
              </span>
            </span>
            {rv.spoiler ? (
              <p className={r.homeQuote}>Has spoilers. Open it to read.</p>
            ) : rv.body ? (
              <p className={r.homeQuote}>“{rv.body}”</p>
            ) : null}
            <span className={r.homeWho}>
              {rv.profile.name} · {ago(rv.created_at)}
            </span>
          </PlayerLink>
        );
      })}
    </Rail>
  );
}
