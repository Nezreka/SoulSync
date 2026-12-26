import type { PermMedia } from '@/platform/shell/my-permissions';

import { Button } from '@/components/form';
import { SIDE_LABELS, type SideId, openFeaturePicker } from '@/platform/features';
import { useMyPermissions } from '@/platform/shell/my-permissions';

import { ICONS } from './icons';
import styles from './not-part-of-profile.module.css';

const ICON_FOR: Record<SideId, PermMedia> = {
  music: 'music',
  video: 'movies',
  audiobooks: 'books',
  podcasts: 'podcasts',
  games: 'games',
};

/** what a media permission belongs to: movies and tv are the video side */
export function sideOfMedia(media: PermMedia): SideId | null {
  if (media === 'movies' || media === 'tv') return 'video';
  if (media === 'books') return 'audiobooks';
  if (media === 'music' || media === 'podcasts' || media === 'games') return media;
  return null;
}

/** /video, a video page (/video-library) or a video detail link */
export function isVideoSidePath(pathname: string): boolean {
  return /^\/video(-[a-z0-9-]+)?(\/.*)?$/.test(pathname.replace(/\/+$/, ''));
}

/**
 * A page of a side that's off for the whole server (#2783): a link or a
 * bookmark lands here, never on an error. An admin gets the way back on.
 */
export function SideTurnedOff({ side }: { side: SideId }) {
  const { isAdmin } = useMyPermissions();
  const label = SIDE_LABELS[side];
  return (
    <div className={styles.calm} role="status" data-testid="side-turned-off">
      <div className={styles.icon}>{ICONS[ICON_FOR[side]]}</div>
      <h3 className={styles.title}>{label} is turned off on this server</h3>
      <p className={styles.text}>
        {isAdmin
          ? 'It was turned off for everyone. Turn it back on and everything comes back as it was.'
          : 'An admin turned it off for everyone. Everything comes back as it was when it’s turned on again.'}
      </p>
      {isAdmin ? (
        <div className={styles.actions}>
          <Button variant="primary" onClick={() => openFeaturePicker()}>
            Turn it back on
          </Button>
        </div>
      ) : null}
    </div>
  );
}
