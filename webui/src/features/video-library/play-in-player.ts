/**
 * Play in soulsync's player from the manager's React pages (#2525): the
 * Library grid's cards, a season's Play (its first unwatched episode) and an
 * episode's thumbnail. a button shows once the server says this profile can
 * play the title (/api/player/playable: a file on disk, the kind on, the
 * rating cap and hidden libraries) and reads Resume when it is part way in.
 */

import { useEffect, useMemo, useState } from 'react';

declare global {
  interface Window {
    VideoPlay?: { go?: (href: string) => void };
  }
}

export type PlayKind = 'movie' | 'show';
export interface PlayAnswer {
  play: boolean;
  resume: boolean;
}

// keyed by profile, kind and id: another profile has its own kids rules,
// libraries and places
const known = new Map<string, PlayAnswer & { at: number }>();
const asking = new Map<string, Promise<void>>();
// short: a play in the player turns Play into Resume
const CACHE_MS = 15_000;
const MAX_IDS = 200;

function profileKey(): string {
  try {
    return String(window.getCurrentProfileContext?.()?.profileId ?? '');
  } catch {
    return '';
  }
}

function keyOf(kind: PlayKind, id: number): string {
  return `${profileKey()}:${kind}:${id}`;
}

export function movieHref(movieId: number): string {
  return `/player/movies/${movieId}?play=1`;
}

export function showHref(showId: number): string {
  return `/player/tv/${showId}?play=1`;
}

export function seasonHref(showId: number, season: number): string {
  return `/player/tv/${showId}?play=1&season=${season}`;
}

export function episodeHref(showId: number, episodeId: number): string {
  return `/player/tv/${showId}/episode/${episodeId}?play=1`;
}

/** open the player in the app (the manager's router), else a full load */
export function openInPlayer(href: string) {
  if (window.VideoPlay?.go) window.VideoPlay.go(href);
  else window.location.assign(href);
}

async function ask(movies: number[], shows: number[]): Promise<void> {
  const r = await fetch('/api/player/playable', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ movies, shows }),
  }).catch(() => null);
  const d = (r && r.ok ? await r.json().catch(() => null) : null) as {
    success?: boolean;
    movies?: number[];
    shows?: number[];
    resume?: { movies?: number[]; shows?: number[] };
  } | null;
  if (!d || d.success !== true) return; // not remembered: asked again next time
  const at = Date.now();
  const playM = new Set((d.movies ?? []).map(Number));
  const playS = new Set((d.shows ?? []).map(Number));
  const resM = new Set((d.resume?.movies ?? []).map(Number));
  const resS = new Set((d.resume?.shows ?? []).map(Number));
  for (const id of movies)
    known.set(keyOf('movie', id), { play: playM.has(id), resume: resM.has(id), at });
  for (const id of shows)
    known.set(keyOf('show', id), { play: playS.has(id), resume: resS.has(id), at });
}

function cached(kind: PlayKind, id: number): PlayAnswer | undefined {
  const hit = known.get(keyOf(kind, id));
  return hit && Date.now() - hit.at < CACHE_MS ? hit : undefined;
}

/** ask about every title not known yet, in as few requests as fit */
export async function checkPlayable(items: { kind: PlayKind; id: number }[]): Promise<void> {
  const waits: Promise<void>[] = [];
  const movies: number[] = [];
  const shows: number[] = [];
  for (const { kind, id } of items) {
    if (cached(kind, id)) continue;
    const inFlight = asking.get(keyOf(kind, id));
    if (inFlight) waits.push(inFlight);
    else (kind === 'movie' ? movies : shows).push(id);
  }
  for (let at = 0; at < Math.max(movies.length, shows.length); at += MAX_IDS) {
    const m = movies.slice(at, at + MAX_IDS);
    const sh = shows.slice(at, at + MAX_IDS);
    const p = ask(m, sh).finally(() => {
      for (const id of m) asking.delete(keyOf('movie', id));
      for (const id of sh) asking.delete(keyOf('show', id));
    });
    for (const id of m) asking.set(keyOf('movie', id), p);
    for (const id of sh) asking.set(keyOf('show', id), p);
    waits.push(p);
  }
  await Promise.all(waits);
}

export async function showPlayable(showId: number): Promise<boolean> {
  await checkPlayable([{ kind: 'show', id: showId }]);
  return cached('show', showId)?.play ?? false;
}

/** forget the answers (a watch, a delete, tests) */
export function resetPlayable() {
  known.clear();
  asking.clear();
}

// a watch or a delete on the detail page (video-play.js forget)
if (typeof window !== 'undefined')
  window.addEventListener('soulsync:video-play-forget', resetPlayable);

/** may this profile play the show here: false until the server says so */
export function useShowPlayable(showId: number | null): boolean {
  const answers = usePlayable(showId == null ? [] : [{ kind: 'show', id: showId }]);
  return showId == null ? false : (answers.get(`show:${showId}`)?.play ?? false);
}

/** the answers for these titles, keyed "kind:id"; empty until the server says */
export function usePlayable(items: { kind: PlayKind; id: number }[]): Map<string, PlayAnswer> {
  const sig = items.map((x) => `${x.kind}:${x.id}`).join(',');
  const list = useMemo(() => items, [sig]); // eslint-disable-line react-hooks/exhaustive-deps
  const [answers, setAnswers] = useState<Map<string, PlayAnswer>>(() => new Map());
  useEffect(() => {
    let live = true;
    if (!list.length) {
      setAnswers(new Map());
      return;
    }
    void checkPlayable(list).then(() => {
      if (!live) return;
      const out = new Map<string, PlayAnswer>();
      for (const { kind, id } of list) {
        const a = cached(kind, id);
        if (a) out.set(`${kind}:${id}`, { play: a.play, resume: a.resume });
      }
      setAnswers(out);
    });
    return () => {
      live = false;
    };
  }, [list]);
  return answers;
}
