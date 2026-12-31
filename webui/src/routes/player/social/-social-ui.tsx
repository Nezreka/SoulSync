/** shared bits of the Social pages: a person's circle, the match badge, Now Playing */

import { useQuery } from '@tanstack/react-query';
import { useEffect, useState, type CSSProperties } from 'react';

import type { FriendCard, PublicCard, SocialPresence } from './-social.types';

import { MessageIcon } from '../-ui/icons';
import { PlayerLink } from '../-ui/kit';
import { dressOf, LOOKS, templateOf } from './-looks';
import { unreadQuery } from './-messages.api';
import s from './-social.module.css';

/** presence counts only while it is fresh: the SIN row lives for 5 minutes.
 * an unparseable timestamp is stale, never fresh — and so is one far in
 * the future (a skewed clock on the other server must not pin a presence
 * line on forever) */
export function freshPresence(p: SocialPresence | null | undefined): SocialPresence | null {
  if (!p) return null;
  const raw = p.updated_at;
  const ms = typeof raw === 'number' ? (raw < 1e12 ? raw * 1000 : raw) : Date.parse(raw);
  if (!Number.isFinite(ms)) return null;
  const age = Date.now() - ms;
  if (age < -60_000) return null;
  return age <= 5 * 60_000 ? p : null;
}

/** re-render on an interval so a presence line ages out on screen
 * instead of waiting for the next data refetch */
export function useNowTick(intervalMs: number): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(id);
  }, [intervalMs]);
  return now;
}

export function SocialAvatar({
  card,
  size,
}: {
  card: Pick<PublicCard, 'display_name' | 'avatar_data_url' | 'avatar_color'>;
  /** in pixels. left out: what the page around it says (--avatar-size) */
  size?: number;
}) {
  const name = card.display_name || 'Someone';
  return (
    <span
      className={s.avatar}
      style={
        {
          ...(size ? { '--avatar-size': `${size}px` } : {}),
          ...(card.avatar_color ? { background: card.avatar_color } : {}),
        } as CSSProperties
      }
      aria-hidden="true"
    >
      {card.avatar_data_url ? (
        <img src={card.avatar_data_url} alt="" loading="lazy" decoding="async" />
      ) : (
        name.charAt(0).toUpperCase()
      )}
    </span>
  );
}

export function TasteBadge({ match }: { match: number | null | undefined }) {
  if (match === null || match === undefined || !Number.isFinite(match)) return null;
  // 0 to 100 already: 0.8 is less than one percent, not eighty
  return <span className={s.matchBadge}>{Math.round(match)}% match</span>;
}

export function PresenceLine({ presence }: { presence: SocialPresence | null | undefined }) {
  useNowTick(30_000);
  const fresh = freshPresence(presence);
  if (!fresh) return null;
  return (
    <span className={s.presence}>
      <span className={s.presenceDot} aria-hidden="true" />
      <span>
        {fresh.paused ? 'Paused: ' : 'Now playing: '}
        {fresh.track_title}
        {fresh.artist_name ? ` · ${fresh.artist_name}` : ''}
      </span>
    </span>
  );
}

/** both of you have messages on */
export function useCanWrite(friend: Pick<FriendCard, 'enc_public_key'> | undefined): boolean {
  const key = !!friend?.enc_public_key;
  return !!useQuery({ ...unreadQuery(), enabled: key }).data?.on && key;
}

/** a friend's card, with a strip of the page it opens */
export function FriendCardView({
  friend,
  write,
}: {
  friend: FriendCard;
  /** a friend on another server, not you or somebody in this house */
  write?: boolean;
}) {
  const card = <CardLink friend={friend} />;
  if (!useCanWrite(write ? friend : undefined)) return card;
  return (
    <div className={s.cardBox}>
      {card}
      <PlayerLink
        href={`/player/social/messages/${encodeURIComponent(friend.handle)}`}
        className={s.write}
        aria-label={`Message ${friend.display_name}`}
        title="Message"
        data-nav
      >
        <MessageIcon />
      </PlayerLink>
    </div>
  );
}

function CardLink({ friend }: { friend: FriendCard }) {
  const look = LOOKS[templateOf(friend.template_id)];
  return (
    <PlayerLink
      href={`/player/social/${encodeURIComponent(friend.handle)}`}
      className={`${s.card} ${s.friend}`}
      data-nav
    >
      <span className={s.strip} style={dressOf(friend)} aria-hidden="true">
        <img src={look.small} alt="" loading="lazy" decoding="async" />
      </span>
      <span className={s.cardTop}>
        <span className={s.ring} style={dressOf(friend)}>
          <SocialAvatar card={friend} />
        </span>
        <span className={s.who}>
          <span className={s.name}>{friend.display_name}</span>
          <span className={s.handle}>@{friend.handle}</span>
        </span>
        <TasteBadge match={friend.taste_match} />
      </span>
      {friend.bio ? <span className={s.bio}>{friend.bio}</span> : null}
      <PresenceLine presence={friend.presence} />
    </PlayerLink>
  );
}
