/**
 * "rate it?": a small card in the corner after a film, an episode, a book
 * or a whole album was played through. never a modal, never in the way:
 * it fades by itself after 30 seconds nobody's using it (prompt-life.ts),
 * "Not now" closes it, "Don't ask me" turns it off for good (Settings,
 * Reactions and sharing, puts it back). the server decides whether to ask
 * (played through, not rated yet, once per title, the guest never), so
 * every screen asks the same way.
 */

import { useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState, useSyncExternalStore } from 'react';

import type { PlayItem } from '../../-engine/types';
import type { RateKind, TitleDress } from './ratings-api';

import { FINISHED_EVENT } from '../../-engine/browser';
import { remoteImage } from '../../-lib/images';
import { saveSocialPrefs, socialQuery } from '../../-player.api';
import { PlayerLink } from '../kit';
import { notifyError } from '../notice';
import { usePromptLife } from './prompt-life';
import { askedAtEnd } from './rate-at-end';
import { rateEdits, starsText } from './ratings-api';
import r from './ratings.module.css';
import { StarPicker } from './stars';
import { Thumb } from './thumb';
import { invalidateRatings } from './title-rating';

// a youtube video has no Rate button anywhere, so finishing one never asks
const ASK_KINDS = new Set(['movie', 'episode', 'audiobook', 'podcast_episode']);

export interface RateAsk extends TitleDress {
  item_type: RateKind;
  item_id: string;
}

let pending: RateAsk | null = null;
const listeners = new Set<() => void>();
const emit = () => listeners.forEach((l) => l());

export function showRatePrompt(ask: RateAsk | null) {
  pending = ask;
  emit();
}

function useAsk(): RateAsk | null {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => pending,
    () => null,
  );
}

/**
 * a song ended: was that its album, listened through? the last of the
 * album's songs in the queue, three or more of them, and most of them
 * played to their end here (not skipped)
 */
export function albumFinished(
  ended: ReadonlySet<string>,
  item: PlayItem,
  queue: readonly PlayItem[],
): string | null {
  if (item.type !== 'track' || !item.parentId) return null;
  const album = queue.filter((q) => q.type === 'track' && q.parentId === item.parentId);
  if (album.length < 3 || album[album.length - 1]?.id !== item.id) return null;
  const heard = album.filter((q) => ended.has(q.id)).length;
  return heard >= Math.ceil(album.length * 0.7) ? item.parentId : null;
}

const heardTracks = new Set<string>();

async function ask(kind: string, id: string, meta: Record<string, unknown>) {
  const got = await rateEdits.prompt(kind, id, meta);
  if (got.ask) showRatePrompt(got);
}

function onFinished(e: Event) {
  const detail = (e as CustomEvent<{ item: PlayItem; queue: readonly PlayItem[] }>).detail;
  const item = detail?.item;
  if (!item) return;
  if (item.type === 'track') {
    heardTracks.add(item.id);
    const album = albumFinished(heardTracks, item, detail.queue ?? []);
    if (album) {
      void ask('album', album, {
        title: item.parentTitle,
        artwork: item.artwork ?? undefined,
        href: `/player/music/album/${album}`,
      });
    }
    return;
  }
  if (!ASK_KINDS.has(item.type)) return;
  // the end screen asked already (rate-at-end.tsx): one ask per title
  if (askedAtEnd(item.type, item.id)) return;
  void ask(item.type, item.id, {
    title: item.title,
    subtitle: item.subtitle,
    artwork: item.artwork ?? undefined,
    href: item.href,
  });
}

export function RatePromptHost() {
  const queryClient = useQueryClient();
  const asked = useAsk();
  const [rated, setRated] = useState<number | null>(null);
  const timer = useRef<number | null>(null);

  useEffect(() => {
    window.addEventListener(FINISHED_EVENT, onFinished);
    return () => window.removeEventListener(FINISHED_EVENT, onFinished);
  }, []);

  const stopTimer = () => {
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = null;
  };
  useEffect(() => {
    setRated(null);
    stopTimer();
    return stopTimer;
  }, [asked]);
  // 30 seconds unless someone's using it; running out is "not now" (the
  // server asks once per title, so it won't come back for this one)
  const life = usePromptLife(
    asked && rated === null ? `${asked.item_type}:${asked.item_id}` : null,
    () => showRatePrompt(null),
  );

  if (!asked) return null;
  const art = remoteImage(asked.artwork, 'card');
  const close = () => showRatePrompt(null);
  const rate = (stars: number | null) => {
    if (!stars) return;
    stopTimer();
    setRated(stars);
    rateEdits
      .set(asked.item_type, asked.item_id, stars, {
        title: asked.title,
        artwork: asked.artwork,
        href: asked.href ?? undefined,
      })
      .then(() => {
        invalidateRatings(queryClient, asked.item_type, asked.item_id);
        // a moment to see it took, then out of the way
        timer.current = window.setTimeout(close, 6000);
      })
      .catch((err: unknown) => {
        setRated(null);
        notifyError("That rating didn't save")(err);
      });
  };
  const neverAsk = () => {
    close();
    void saveSocialPrefs({ rate_prompt: false })
      .then(() => queryClient.invalidateQueries({ queryKey: socialQuery().queryKey }))
      .catch(notifyError("Couldn't save that"));
  };
  return (
    <div
      className={r.prompt}
      role="status"
      aria-live="polite"
      aria-label={`Rate ${asked.title}`}
      data-leaving={life.leaving ? 'true' : undefined}
      {...life.handlers}
    >
      <Thumb className={r.promptArt} src={art} />
      <div className={r.promptText}>
        {/* always what just finished, by name and with its page: never read as the page you're on */}
        <span className={r.promptKicker}>
          {rated ? 'Thanks' : 'You just finished'}
          {asked.subtitle ? ` · ${asked.subtitle}` : ''}
        </span>
        {asked.href ? (
          <PlayerLink href={asked.href} className={r.promptTitle} onClick={close} data-nav>
            {rated ? `You gave ${asked.title} ${starsText(rated)}` : `Rate ${asked.title}?`}
          </PlayerLink>
        ) : (
          <span className={r.promptTitle}>
            {rated ? `You gave ${asked.title} ${starsText(rated)}` : `Rate ${asked.title}?`}
          </span>
        )}
        <StarPicker value={rated} onChange={rate} size={22} label={`Rate ${asked.title}`} />
        <span className={r.promptLinks}>
          {rated && asked.href ? (
            <PlayerLink
              href={asked.href}
              hash="server-reviews"
              className={r.linkBtn}
              onClick={close}
            >
              Write a review
            </PlayerLink>
          ) : null}
          {!rated ? (
            <>
              <button type="button" className={r.linkBtn} onClick={close} data-nav>
                Not now
              </button>
              <button type="button" className={r.linkBtn} onClick={neverAsk} data-nav>
                Don&apos;t ask me
              </button>
            </>
          ) : null}
        </span>
      </div>
      <button type="button" className={r.promptClose} onClick={close} aria-label="Close" data-nav>
        ×
      </button>
    </div>
  );
}
