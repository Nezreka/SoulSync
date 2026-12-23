/**
 * "how was it?" on the player's own end screen: small stars at the bottom
 * when the credits start (a marker says where) or when it ends, never over
 * the last scene. one click saves. with something up next the stars sit
 * small beside it and the countdown keeps going: rating never holds the
 * next one.
 *
 * the server decides whether to ask (POST /api/player/ratings/prompt with
 * at_end), the same once-per-title rule as the corner card. rated already:
 * "You gave it ★ 4", click to change. nothing for the guest, a watch party,
 * a profile that can't rate, or "Don't ask me".
 *
 * a title asked here is noted, so the corner card (rate-prompt.tsx) doesn't
 * ask again when it finishes. it lives 30 seconds unless someone's using it
 * (prompt-life.ts); running out counts as "not now" for that title.
 */

import { useQuery } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';

import { visiting } from '@/platform/share-visit';

import type { PlayerState } from '../../-engine/engine';
import type { PlayItem } from '../../-engine/types';

import { creditsStart } from '../../-engine/timeline';
import { socialQuery } from '../../-player.api';
import { PlayerLink } from '../kit';
import { useActiveWatchPartyId } from '../playback/party-reactions';
import { usePromptLife } from './prompt-life';
import { rateEdits, ratingQuery, starsText } from './ratings-api';
import r from './ratings.module.css';
import { StarPicker } from './stars';
import { useRate } from './title-rating';

/** what the end screen asks about: the rest keep the corner card */
export const END_KINDS: ReadonlySet<string> = new Set(['movie', 'episode']);

const askedHere = new Set<string>();
/** titles the server said yes to: a yes holds even when the end asks again */
const saidYes = new Set<string>();
/** ran out with nobody using it: "not now", not asked again this sitting */
const timedOut = new Set<string>();

/** the end screen asked about this one: the corner card stays out of it */
export function askedAtEnd(kind: string, id: string): boolean {
  return askedHere.has(`${kind}:${id}`);
}

/** tests */
export function resetAskedAtEnd() {
  askedHere.clear();
  saidYes.clear();
  timedOut.clear();
}

/**
 * is now the moment: into the credits (by the marker, and not the scene
 * after them) or played to the end. near the end with no marker is the
 * last scene for all we know, so not then.
 */
export function rateMoment(state: PlayerState): boolean {
  const item = state.item;
  if (!item || !END_KINDS.has(item.type) || state.live || state.stillWatching) return false;
  if (state.status === 'ended') return true;
  const markers = state.tracks?.markers;
  const start = creditsStart(markers);
  if (start === null || state.position < start - 0.5) return false;
  const scene = (markers ?? []).find((m) => m.kind === 'credits')?.post_credits ?? null;
  return !(scene && state.position >= scene.start - 0.5);
}

type Mode = ({ kind: 'ask' } | { kind: 'rated'; stars: number }) & { review: boolean };

function useEndRating(item: PlayItem | null, on: boolean, ended: boolean): Mode | null {
  const party = useActiveWatchPartyId();
  const kind = item?.type ?? '';
  const id = item?.id ?? '';
  const eligible = on && !!item && END_KINDS.has(kind) && !party;
  const social = useQuery({ ...socialQuery(), enabled: eligible });
  const allowed =
    eligible && !!social.data && social.data.enabled && social.data.prefs.rate_prompt !== false;
  const rating = useQuery({ ...ratingQuery(kind, id), enabled: allowed });
  const can = !!rating.data?.can.rate;
  const stars = rating.data?.rating ?? null;
  const key = `${kind}:${id}`;
  const prompt = useQuery({
    // a no at the credits (not enough of it saved as watched yet) is asked
    // again at the end. the server says yes once per title, so a yes is kept
    queryKey: ['player', 'rate-at-end', kind, id, ended ? 'end' : 'credits'],
    queryFn: async () => {
      const got = await rateEdits.prompt(
        kind,
        id,
        {
          title: item?.title,
          subtitle: item?.subtitle ?? undefined,
          artwork: item?.artwork ?? undefined,
          href: item?.href,
        },
        { atEnd: true },
      );
      if (got.ask) saidYes.add(key);
      return got;
    },
    enabled: allowed && can && !!rating.data && !stars && !saidYes.has(key),
    staleTime: Infinity,
    gcTime: 60 * 60_000,
    retry: false,
  });
  useEffect(() => {
    if (eligible) askedHere.add(`${kind}:${id}`);
  }, [eligible, kind, id]);
  if (!allowed || !can) return null;
  const review = !!rating.data?.can.review;
  if (stars) return { kind: 'rated', stars, review };
  return prompt.data?.ask || saidYes.has(key) ? { kind: 'ask', review } : null;
}

/** the stars at the end, for someone with a profile to give them from */
export function RateAtEnd(props: { state: PlayerState; small?: boolean }) {
  return visiting() ? null : <EndStars {...props} />;
}

function EndStars({ state, small }: { state: PlayerState; small?: boolean }) {
  const item = state.item;
  const mode = useEndRating(item, rateMoment(state), state.status === 'ended');
  const [changing, setChanging] = useState(false);
  const [justRated, setJustRated] = useState(false);
  const kind = item?.type ?? '';
  const id = item?.id ?? '';
  const rate = useRate(kind, id, {
    title: item?.title,
    subtitle: item?.subtitle ?? undefined,
    artwork: item?.artwork ?? undefined,
    href: item?.href,
  });
  // started by asking: the stars stay the stars after a rating, so the
  // focused row (keys, a remote) isn't swapped out from under you
  const [asking, setAsking] = useState(false);
  if (mode?.kind === 'ask' && !asking) setAsking(true);
  const starsBox = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (changing) starsBox.current?.querySelector<HTMLElement>('[role=slider]')?.focus();
  }, [changing]);
  const key = `${kind}:${id}`;
  const [, gone] = useState(0);
  const showing = !!item && !!mode && !timedOut.has(key);
  const life = usePromptLife(showing ? key : null, () => {
    timedOut.add(key);
    gone((n) => n + 1);
  });
  if (!item || !mode || !showing) return null;
  const pick = (v: number | null) => {
    if (!v) return;
    setJustRated(true);
    rate.mutate(v);
  };
  const stars = mode.kind === 'rated' ? mode.stars : null;
  const review =
    mode.review && item.href && (asking || justRated) ? (
      <PlayerLink href={item.href} hash="server-reviews" className={r.endReview} data-nav>
        Write a review
      </PlayerLink>
    ) : null;
  return (
    <div
      className={r.endRate}
      data-small={small ? 'true' : undefined}
      data-leaving={life.leaving ? 'true' : undefined}
      role="group"
      {...life.handlers}
    >
      {stars && !asking && !changing ? (
        <button
          type="button"
          className={r.endGave}
          onClick={() => setChanging(true)}
          aria-label={`You gave ${item.title} ${starsText(stars)} stars. Change it`}
          title="Change your rating"
          data-nav
        >
          You gave it <span className={r.endGaveStar}>★</span> {starsText(stars)}
        </button>
      ) : (
        <>
          <span className={r.endAsk}>
            {stars ? (
              <>
                You gave it <span className={r.endGaveStar}>★</span> {starsText(stars)}
              </>
            ) : (
              `How was ${item.title}?`
            )}
          </span>
          <span ref={starsBox}>
            <StarPicker
              value={stars}
              onChange={pick}
              size={small ? 18 : 22}
              label={`Rate ${item.title}`}
            />
          </span>
        </>
      )}
      {review}
    </div>
  );
}
