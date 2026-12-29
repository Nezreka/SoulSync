/** shared bits of the Social pages: a person's circle, the match badge, Now Playing */

import type { CSSProperties } from 'react';

import { Link } from '@tanstack/react-router';

import type { FriendCard, PublicCard, SocialPresence } from './-social.types';

import s from './-social.module.css';

/** presence counts only while it is fresh: the SIN row lives for 5 minutes */
export function freshPresence(p: SocialPresence | null | undefined): SocialPresence | null {
  if (!p) return null;
  const raw = p.updated_at;
  const ms = typeof raw === 'number' ? (raw < 1e12 ? raw * 1000 : raw) : Date.parse(raw);
  if (!Number.isFinite(ms)) return p;
  return Date.now() - ms <= 5 * 60_000 ? p : null;
}

export function SocialAvatar({
  card,
  size = 44,
}: {
  card: Pick<PublicCard, 'display_name' | 'avatar_data_url' | 'avatar_color'>;
  size?: number;
}) {
  const name = card.display_name || 'Someone';
  return (
    <span
      className={s.avatar}
      style={
        {
          '--avatar-size': `${size}px`,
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
  const pct = match <= 1 ? Math.round(match * 100) : Math.round(match);
  return <span className={s.matchBadge}>{pct}% Taste Match</span>;
}

export function PresenceLine({ presence }: { presence: SocialPresence | null | undefined }) {
  const fresh = freshPresence(presence);
  if (!fresh) return null;
  return (
    <span className={s.presence}>
      <span className={s.presenceDot} aria-hidden="true" />
      <span>
        {fresh.paused ? 'Paused: ' : 'Now playing: '}
        {fresh.track_title}
        {fresh.artist_name ? ` — ${fresh.artist_name}` : ''}
      </span>
    </span>
  );
}

/** a friend's card; the whole card opens their page */
export function FriendCardView({ friend }: { friend: FriendCard }) {
  return (
    <Link
      to="/player/social/$handle"
      params={{ handle: friend.handle }}
      className={s.card}
      data-nav
    >
      <span className={s.cardTop}>
        <SocialAvatar card={friend} />
        <span className={s.who}>
          <span className={s.name}>{friend.display_name}</span>
          <span className={s.handle}>@{friend.handle}</span>
        </span>
        <TasteBadge match={friend.taste_match} />
      </span>
      {friend.bio ? <span className={s.bio}>{friend.bio}</span> : null}
      <PresenceLine presence={friend.presence} />
    </Link>
  );
}
