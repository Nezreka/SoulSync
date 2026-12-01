/** a person's circle: their picture, else their initial on their colour */

import type { SocialWho } from '../../-player.types';

import { remoteImage } from '../../-lib/images';
import e from './social.module.css';

export function Avatar({
  who,
  size = 40,
  className,
}: {
  who: SocialWho | null | undefined;
  size?: number;
  className?: string;
}) {
  const name = who?.name || 'Someone';
  const img = who?.avatar_url ? remoteImage(who.avatar_url) : null;
  return (
    <span
      className={className ? `${e.avatar} ${className}` : e.avatar}
      style={
        {
          '--avatar-size': `${size}px`,
          ...(who?.avatar_color ? { background: who.avatar_color } : {}),
        } as React.CSSProperties
      }
      aria-hidden="true"
    >
      {img ? (
        <img src={img} alt="" loading="lazy" decoding="async" />
      ) : (
        name.charAt(0).toUpperCase()
      )}
    </span>
  );
}
