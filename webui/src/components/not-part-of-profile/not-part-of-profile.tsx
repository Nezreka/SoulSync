import type { ReactNode } from 'react';

import { useSideOff } from '@/platform/features';
import {
  type PermMedia,
  hasAccessTo,
  offTitle,
  stillYours,
  useAdminName,
  useMyPermissions,
} from '@/platform/shell/my-permissions';

import { ICONS } from './icons';
import styles from './not-part-of-profile.module.css';
import { SideTurnedOff, sideOfMedia } from './side-turned-off';

/**
 * The calm card for something that isn't part of this profile (#2166):
 * "Audiobooks aren't part of your profile. Ask Boulder if you'd like them.
 * Music and movies are all still yours." Never a dead button, never a 403.
 */
export function NotPartOfProfile({
  media,
  message,
  children,
}: {
  media: PermMedia;
  /** the server's own words, when it refused something */
  message?: string;
  /** an action under the text, e.g. Close in a dialog */
  children?: ReactNode;
}) {
  const perms = useMyPermissions();
  const admin = useAdminName();
  // a side off for the whole server says so, not "ask for it" (#2783)
  const side = sideOfMedia(media);
  const sideOff = useSideOff(side);
  if (sideOff && side && !message) return <SideTurnedOff side={side} />;
  const title = message || offTitle(perms, media);
  const rest = stillYours(perms, media);
  // "Audiobooks aren't ... if you'd like them"; "Getting books isn't ... it"
  const them = !message && media !== 'music' && !hasAccessTo(perms, media);
  return (
    <div className={styles.calm} role="status" data-testid="not-part-of-profile">
      <div className={styles.icon}>{ICONS[media]}</div>
      <h3 className={styles.title}>{title}</h3>
      <p className={styles.text}>
        Ask {admin || 'your admin'} if you’d like {them ? 'them' : 'it'}.{rest ? ` ${rest}` : ''}
      </p>
      {children ? <div className={styles.actions}>{children}</div> : null}
    </div>
  );
}
