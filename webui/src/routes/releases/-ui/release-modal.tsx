/**
 * One release on the calendar: its cover, artist, date and where it stands,
 * and what you can do about it. A release the library knows can be wanted
 * (the wishlist gets it, on release day for one that isn't out) or opened;
 * one only MusicBrainz has can be wanted too, and opens its artist and
 * MusicBrainz.
 */

import { useState } from 'react';

import { DialogFrame } from '@/components/dialog';
import { outIn } from '@/lib/out-in';

import type { CalendarRelease } from '../../calendar/-calendar.types';

import { setReleaseWanted, wantAnnounced } from '../-releases.api';
import { MO_FULL, WD_FULL, parseISO } from '../../calendar/-calendar.model';
import { Art } from '../../calendar/-ui/art';
import { RELEASE_WHY, releaseTypeLabel } from '../../calendar/-ui/calendar-views';
import styles from '../../calendar/-ui/calendar.module.css';
import { StatePill } from '../../calendar/-ui/state-pill';

const toast = (message: string, type: string) => window.showToast?.(message, type);

function longDate(iso: string): string {
  const d = parseISO(iso);
  return `${WD_FULL[d.getDay()]}, ${MO_FULL[d.getMonth()]} ${d.getDate()}, ${d.getFullYear()}`;
}

export function ReleaseModal({
  release,
  today,
  onClose,
  onChanged,
}: {
  release: CalendarRelease;
  today: string;
  onClose: () => void;
  onChanged: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const known = typeof release.id === 'number';
  const out = release.date <= today;

  const wantable = known || !!release.musicbrainz_release_group_id;

  const want = async (wanted: boolean) => {
    setBusy(true);
    try {
      const r =
        typeof release.id === 'number'
          ? await setReleaseWanted(release.id, wanted)
          : await wantAnnounced(release.musicbrainz_release_group_id ?? '');
      if (r.success === false) throw new Error(r.error || 'failed');
      toast(
        wanted
          ? out
            ? `Wanted: ${release.title} goes on the wishlist`
            : `Wanted: the wishlist gets ${release.title} when it's out`
          : `No longer wanted: ${release.title}`,
        'success',
      );
      onChanged();
    } catch {
      toast('Couldn’t change it', 'error');
    } finally {
      setBusy(false);
    }
  };

  return (
    <DialogFrame
      open
      onOpenChange={(o) => !o && onClose()}
      aria-label={`${release.artist_name}: ${release.title}`}
      viewportClassName={styles.modalViewport}
      className={styles.modal}
    >
      <div data-release-modal="">
        <button type="button" className={styles.modalClose} aria-label="Close" onClick={onClose}>
          ×
        </button>
        <div className={styles.modalBody}>
          <div className={styles.modalEp}>
            <div className={styles.modalStill}>
              {release.image_url && <Art src={release.image_url} lazy={false} />}
            </div>
            <div className={styles.modalEpMain}>
              <div className={styles.modalSe}>
                {releaseTypeLabel(release.type)} · {release.artist_name}
              </div>
              <h3 className={styles.modalEpTitle}>{release.title}</h3>
              <div className={styles.modalWhen}>
                {out ? 'Out ' : 'Out on '}
                {longDate(release.date)}
                {outIn(release.date) ? <strong> · {outIn(release.date)}</strong> : null}
              </div>
              <div className={styles.modalState}>
                <StatePill state={release.acq} large />
                <span className={styles.why}>{RELEASE_WHY[release.state]}</span>
              </div>
              {release.on_watchlist && (
                <div className={styles.modalTags}>
                  <span>On your watchlist</span>
                </div>
              )}
              {!known && (
                <p className={styles.modalOvNone}>
                  From MusicBrainz. Your library doesn&apos;t list it yet; wanting it adds it.
                </p>
              )}
            </div>
          </div>
        </div>
        <div className={styles.modalActions}>
          <a className={styles.btnGhost} href={`/library?artist=${release.artist_id}`}>
            Open {release.artist_name}
          </a>
          {known ? (
            <a className={styles.btnGhost} href={`/library?album=${release.id}`}>
              Open the release
            </a>
          ) : release.musicbrainz_release_group_id ? (
            <a
              className={styles.btnGhost}
              href={`https://musicbrainz.org/release-group/${release.musicbrainz_release_group_id}`}
              target="_blank"
              rel="noreferrer"
            >
              On MusicBrainz
            </a>
          ) : null}
          {wantable && release.state !== 'owned' ? (
            release.state === 'wanted' ? (
              <button
                type="button"
                className={styles.btnGhost}
                disabled={busy}
                onClick={() => void want(false)}
              >
                Don&apos;t want it
              </button>
            ) : (
              <button
                type="button"
                className={styles.btnPrimary}
                disabled={busy}
                onClick={() => void want(true)}
              >
                {busy ? 'Saving…' : out ? 'Want it' : 'Get it when it’s out'}
              </button>
            )
          ) : null}
        </div>
      </div>
    </DialogFrame>
  );
}
