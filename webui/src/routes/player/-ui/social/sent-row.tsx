/**
 * Home's "Sent to you": what people sent you and you haven't watched yet,
 * newest first. wide cards with who sent it on the picture, their
 * reaction in the corner and their note under the title; one you haven't
 * opened yet has the accent ring. nothing at all when there's nothing.
 */

import { useQuery } from '@tanstack/react-query';

import { remoteImage } from '../../-lib/images';
import { inboxQuery } from '../../-player.api';
import { Rail, PlayerLink } from '../kit';
import { AnimatedEmoji } from './animated-emoji';
import { Avatar } from './avatar';
import { ago, moment, reaction, useSocial } from './reactions';
import e from './social.module.css';

export function SentToYouRow() {
  const social = useSocial();
  const inbox = useQuery({ ...inboxQuery(), enabled: !!social, retry: false });
  const shares = inbox.data?.shares ?? [];
  if (!social || !shares.length) return null;
  return (
    <Rail title="Sent to you">
      {shares.map((sh) => {
        const art = remoteImage(sh.artwork, 'card');
        const from = sh.from.name || 'Someone';
        return (
          <PlayerLink
            key={sh.id}
            href={`/player/shares/${sh.id}`}
            className={e.sentCard}
            data-unseen={sh.seen ? undefined : 'true'}
            aria-label={`${sh.title}, sent by ${from}${sh.seen ? '' : ', new'}`}
            data-nav
          >
            <span className={e.sentArt}>
              {art ? (
                <img src={art} alt="" loading="lazy" decoding="async" />
              ) : (
                <span className={e.shareArtBlank} />
              )}
              <span className={e.sentFrom}>
                <Avatar who={sh.from} size={24} />
                <span>{from}</span>
              </span>
              {sh.at != null && sh.at > 1 ? (
                <span className={e.sentMoment}>{moment(sh.at)}</span>
              ) : null}
              {sh.emoji && reaction(sh.emoji) ? (
                <span className={e.sentEmoji}>
                  <AnimatedEmoji id={sh.emoji} size={40} play="once" />
                </span>
              ) : null}
            </span>
            <span className={e.sentText}>
              <span className={e.sentCardTitle}>{sh.title}</span>
              {sh.message ? (
                <span className={e.sentNote}>“{sh.message}”</span>
              ) : (
                <span className={e.sentWhen}>
                  {sh.subtitle ? `${sh.subtitle} · ` : ''}
                  {ago(sh.created_at)}
                </span>
              )}
            </span>
          </PlayerLink>
        );
      })}
    </Rail>
  );
}
