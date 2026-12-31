/**
 * explore: corners of music to walk into. a scene, a label, a producer, the
 * artists around one you play. the closest to what you play come first, and a
 * card opens as a mix like any other: your songs, and the best known of the
 * ones you don't have.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';

import { MoreButton, openContextMenu, type ContextMenuTarget } from '../context-menu';
import { XIcon } from '../icons';
import { CardPlay, Empty, PlayerLink, Rail, styles as k } from '../kit';
import { longPress } from '../long-press';
import { notify } from '../notice';
import { usePlayCard } from '../playback/play-card';
import { discoverHref } from './discover-card';
import {
  EXPLORE_KEY,
  exploreQuery,
  hideCard,
  saySeen,
  type ExploreCard as Card,
  type Ring,
} from './explore-api';
import s from './explore.module.css';
import { PlaylistCover } from './playlist-cover';

const RINGS: { id: Ring; pick: string; title: string }[] = [
  { id: 'near', pick: 'Close to you', title: 'Close to what you play' },
  { id: 'step', pick: 'A step away', title: 'A step away from it' },
  { id: 'new', pick: 'New ground', title: 'New ground' },
];

const SEEN_AFTER_MS = 1200;
const SAY_AFTER_MS = 2500;

/** which cards were really on the screen for a moment, told in one go: a card
 *  passed by for days steps back */
function useShown() {
  const [eyes] = useState(() => {
    const looks = new Map<Element, number>();
    const waiting = new Set<string>();
    const told = new Set<string>();
    let timer = 0;
    const say = () => {
      window.clearTimeout(timer);
      const shown = [...waiting];
      waiting.clear();
      if (shown.length) void saySeen({ shown }).catch(() => undefined);
    };
    const seen = (id: string) => {
      if (told.has(id)) return;
      told.add(id);
      waiting.add(id);
      window.clearTimeout(timer);
      timer = window.setTimeout(say, SAY_AFTER_MS);
    };
    const eye =
      typeof IntersectionObserver === 'undefined'
        ? null
        : new IntersectionObserver(
            (entries) => {
              for (const e of entries) {
                window.clearTimeout(looks.get(e.target));
                looks.delete(e.target);
                const id = (e.target as HTMLElement).dataset.card;
                if (e.isIntersecting && id)
                  looks.set(
                    e.target,
                    window.setTimeout(() => seen(id), SEEN_AFTER_MS),
                  );
              }
            },
            { threshold: 0.6 },
          );
    const watch = (el: HTMLElement | null) => {
      if (!el || !eye) return undefined;
      eye.observe(el);
      return () => {
        window.clearTimeout(looks.get(el));
        looks.delete(el);
        eye.unobserve(el);
      };
    };
    return { watch, say };
  });
  // leaving the page says what's left
  useEffect(() => eyes.say, [eyes]);
  return eyes.watch;
}

function have(card: Card): string {
  if (card.have >= card.artist_count) return 'All in your library';
  return card.have ? `${card.have} of ${card.artist_count} in your library` : 'None here yet';
}

function ExploreCard({
  card,
  watch,
}: {
  card: Card;
  watch: (el: HTMLElement | null) => (() => void) | undefined;
}) {
  const queryClient = useQueryClient();
  const play = usePlayCard();
  const opened = () => void saySeen({ opened: card.id }).catch(() => undefined);
  const hide = () =>
    hideCard(queryClient, card)
      .then(() =>
        notify(`${card.title} is gone for a month.`, 'info', {
          label: 'Undo',
          run: () =>
            void saySeen({ back: card.id })
              .then(() => queryClient.invalidateQueries({ queryKey: EXPLORE_KEY }))
              .catch(() => notify('Couldn’t bring it back. Try again in a moment.', 'error')),
        }),
      )
      .catch(() => notify('Couldn’t save that. Try again in a moment.', 'error'));
  const target = (): Omit<ContextMenuTarget, 'x' | 'y'> => ({
    kind: 'other',
    kindLabel: card.kind_label,
    title: card.title,
    subtitle: card.artists.slice(0, 3).join(', '),
    href: discoverHref(card.key),
    onPlay: () => {
      opened();
      void play({ kind: 'discover', key: card.key })
        .catch(() => false)
        .then((ok) => {
          if (!ok) notify('Nothing here you can play');
        });
    },
    // the ones drawn for you change by themselves
    extraActions:
      card.kind === 'yours'
        ? []
        : [{ label: 'Hide for a month', icon: <XIcon />, onSelect: () => void hide() }],
  });
  const openMenu = (at: { clientX: number; clientY: number }) =>
    openContextMenu({ ...target(), x: at.clientX, y: at.clientY });
  return (
    <div
      {...longPress(openMenu)}
      ref={watch}
      data-card={card.id}
      className={k.cardWrap}
      data-shape="square"
      onContextMenu={(e) => {
        e.preventDefault();
        openMenu(e);
      }}
    >
      <PlayerLink href={discoverHref(card.key)} className={k.card} onClick={opened} data-nav>
        <div className={k.art}>
          <PlaylistCover
            playlist={{
              name: card.title,
              image_url: null,
              cover_tiles: card.tiles,
              liked: false,
            }}
          />
          {card.kind === 'yours' ? null : <span className={s.kind}>{card.kind_label}</span>}
        </div>
        <div className={k.cardText}>
          <div className={k.cardTitle} title={card.title}>
            {card.title}
          </div>
          <div className={s.blurb} title={card.artists.join(', ')}>
            {card.blurb}
          </div>
          <div className={k.cardSub}>{have(card)}</div>
        </div>
      </PlayerLink>
      <div className={k.cardPlaySlot} onClickCapture={opened}>
        <CardPlay target={{ kind: 'discover', key: card.key }} title={card.title} />
      </div>
      <MoreButton className={k.cardMenuBtn} label={card.title} target={target} />
    </div>
  );
}

const NOW = {
  morning: 'Good for a morning',
  afternoon: 'Good for an afternoon',
  evening: 'Good for the evening',
  night: 'Good for late',
} as const;

/** the Music page's Explore tab */
export function MusicExplore() {
  const explore = useQuery(exploreQuery());
  const [genre, setGenre] = useState<string | null>(null);
  const [ring, setRing] = useState<Ring | null>(null);
  const watch = useShown();
  if (explore.isLoading) return <div className={k.skeleton} style={{ height: '40vh' }} />;
  if (!explore.data) return <Empty title="Could not load Explore">Try again in a moment.</Empty>;
  const { cards, genres, knows_you: knowsYou, day_part: part, weekend } = explore.data;
  const card = (c: Card) => <ExploreCard key={c.id} card={c} watch={watch} />;
  const yours = cards.filter((c) => c.kind === 'yours');
  const others = cards.filter((c) => c.kind !== 'yours');
  // for now: the first few that fit the hour, near or not
  const now = others.filter((c) => c.suits_now).slice(0, 12);
  const picked = cards.filter(
    (c) => (!genre || c.genres.includes(genre)) && (!ring || c.ring === ring),
  );
  return (
    <>
      <div className={s.picks} role="group" aria-label="Which music">
        <button
          type="button"
          className={k.filterPill}
          aria-pressed={!genre && !ring}
          onClick={() => {
            setGenre(null);
            setRing(null);
          }}
          data-nav
        >
          Everything
        </button>
        {knowsYou
          ? RINGS.map((r) => (
              <button
                key={r.id}
                type="button"
                className={k.filterPill}
                aria-pressed={ring === r.id}
                onClick={() => setRing(ring === r.id ? null : r.id)}
                data-nav
              >
                {r.pick}
              </button>
            ))
          : null}
        <span className={s.between} aria-hidden="true" />
        {genres.map((g) => (
          <button
            key={g.id}
            type="button"
            className={k.filterPill}
            aria-pressed={genre === g.id}
            onClick={() => setGenre(genre === g.id ? null : g.id)}
            data-nav
          >
            {g.name}
          </button>
        ))}
      </div>
      {genre || ring ? (
        picked.length ? (
          <div className={k.grid} data-shape="square">
            {picked.map(card)}
          </div>
        ) : (
          <Empty title="Nothing like that">Pick another genre, or look at everything.</Empty>
        )
      ) : (
        <>
          {yours.length ? <Rail title="Drawn from what you play">{yours.map(card)}</Rail> : null}
          {now.length ? (
            <Rail title={weekend && part !== 'night' ? 'Good for a weekend' : NOW[part]}>
              {now.map(card)}
            </Rail>
          ) : null}
          {knowsYou ? (
            RINGS.map((r) => {
              const mine = others.filter((c) => c.ring === r.id);
              return mine.length ? (
                <Rail key={r.id} title={r.title}>
                  {mine.map(card)}
                </Rail>
              ) : null;
            })
          ) : (
            <>
              <p className={s.hint}>
                Play some music and this page puts what’s closest to you in front.
              </p>
              <div className={k.grid} data-shape="square">
                {others.map(card)}
              </div>
            </>
          )}
        </>
      )}
    </>
  );
}
