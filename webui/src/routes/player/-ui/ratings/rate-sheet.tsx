/**
 * "Rate…" from a menu: a song (which has no page of its own), an album, or
 * anything else the player rates. one sheet with the stars; a song's or an
 * album's stars are the ones your music apps show. opened from anywhere
 * (the More menu), drawn once by RateSheetHost in the shell.
 */

import { useQuery } from '@tanstack/react-query';
import { useSyncExternalStore } from 'react';

import type { RateKind, RateMeta } from './ratings-api';

import { homeOnly } from '../home-only';
import { styles as k } from '../kit';
import { Sheet } from '../sheet';
import { ratingQuery, starsText } from './ratings-api';
import r from './ratings.module.css';
import { StarPicker } from './stars';
import { useRate } from './title-rating';

export interface RateAskSheet {
  kind: RateKind;
  id: string;
  meta: RateMeta & { title: string };
}

export const RATEABLE: ReadonlySet<string> = new Set([
  'movie',
  'show',
  'season',
  'episode',
  'album',
  'track',
  'audiobook',
  'podcast_episode',
]);

let pending: RateAskSheet | null = null;
const listeners = new Set<() => void>();
const emit = () => listeners.forEach((l) => l());

export function openRateSheet(ask: RateAskSheet) {
  pending = ask;
  emit();
}

export function closeRateSheet() {
  pending = null;
  emit();
}

function useAsk(): RateAskSheet | null {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => pending,
    () => null,
  );
}

const WHAT: Record<string, string> = {
  track: 'This song',
  album: 'This album',
};

function RateSheet({ ask }: { ask: RateAskSheet }) {
  const q = useQuery(ratingQuery(ask.kind, ask.id));
  const rate = useRate(ask.kind, ask.id, ask.meta);
  const v = q.data?.rating ?? null;
  const music = ask.kind === 'track' || ask.kind === 'album';
  return (
    <Sheet
      title={`Rate ${ask.meta.title}`}
      subtitle={ask.meta.subtitle ?? WHAT[ask.kind]}
      onClose={closeRateSheet}
    >
      <div className={r.sheetBody}>
        <StarPicker
          value={v}
          onChange={(next) => rate.mutate(next)}
          size={34}
          label={`Rate ${ask.meta.title}`}
          disabled={q.isLoading || !q.data?.can.rate}
        />
        <span className={r.yoursValue}>{v ? `${starsText(v)} stars` : 'Tap a star'}</span>
        {q.data?.server.count && q.data.server.average !== null ? (
          <span className={r.summaryCount}>
            {q.data.server.average.toFixed(1)} on your server ({q.data.server.count})
          </span>
        ) : null}
        {music ? (
          <span className={r.summaryCount}>The same stars your music apps show.</span>
        ) : null}
      </div>
    </Sheet>
  );
}

export function RateSheetHost() {
  const ask = useAsk();
  return ask ? <RateSheet key={`${ask.kind}:${ask.id}`} ask={ask} /> : null;
}

/** 4.5 -> "4½", 0.5 -> "½", 4 -> "4" */
export function halfText(v: number): string {
  const whole = Math.floor(v);
  return `${whole || ''}${v % 1 ? '½' : ''}`;
}

/**
 * Rate, with the main buttons on a title page (beside Watchlist). it says
 * your rating once there is one ("★ 4½") and opens the star sheet. the
 * guest gets no button
 */
export const RateButton = homeOnly(RateButtonHere);

function RateButtonHere({
  kind,
  id,
  meta,
  small,
}: {
  kind: RateKind;
  id: string;
  meta: RateMeta & { title: string };
  /** a row's quieter pill (a season's head), not a hero button */
  small?: boolean;
}) {
  const q = useQuery(ratingQuery(kind, id));
  if (!q.data?.can.rate) return null;
  const v = q.data.rating;
  return (
    <button
      type="button"
      className={small ? k.filterPill : k.btn}
      aria-pressed={!!v}
      aria-label={v ? `Your rating: ${starsText(v)} stars. Change it` : `Rate ${meta.title}`}
      title={v ? 'Your rating. Click to change it.' : 'Rate it'}
      onClick={(e) => {
        e.preventDefault();
        e.stopPropagation();
        openRateSheet({ kind, id, meta });
      }}
      data-nav
    >
      <span className={r.rateBtnStar} data-on={v ? 'true' : undefined} aria-hidden="true">
        {v ? '★' : '☆'}
      </span>
      {v ? halfText(v) : small ? 'Rate season' : 'Rate'}
    </button>
  );
}
