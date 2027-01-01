/**
 * One release on the calendar: its cover, artist, date and where it stands,
 * and what you can do about it. A release the library knows can be wanted
 * (the wishlist gets it, on release day for one that isn't out) or opened;
 * one only MusicBrainz has can be wanted too, and opens its artist and
 * MusicBrainz.
 */

import { useState } from 'react';

import { DialogFrame } from '@/components/dialog';
import { dateLocale, useTranslation } from '@/i18n';
import { daysUntil } from '@/lib/out-in';

import type { CalendarRelease } from '../../calendar/-calendar.types';

import { setReleaseWanted, wantAnnounced } from '../-releases.api';
import { releaseStateWord } from '../-releases.state';
import { parseISO } from '../../calendar/-calendar.model';
import { Art } from '../../calendar/-ui/art';
import { RELEASE_WHY, releaseTypeLabel } from '../../calendar/-ui/calendar-views';
import styles from '../../calendar/-ui/calendar.module.css';
import { StatePill } from '../../calendar/-ui/state-pill';

const toast = (message: string, type: string) => window.showToast?.(message, type);

function longDate(iso: string): string {
  const d = parseISO(iso);
  return new Intl.DateTimeFormat(dateLocale(), {
    weekday: 'long',
    month: 'long',
    day: 'numeric',
    year: 'numeric',
  }).format(d);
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
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const known = typeof release.id === 'number';
  const out = release.date <= today;
  // "Out tomorrow" / "Out in 14 days" / "Out Nov 25": the words are the page's
  // (lib/out-in.ts keeps them English for the player's own pages)
  const until = (() => {
    const days = daysUntil(release.date);
    if (!days) return '';
    if (days === 1) return t('releases.modal.outTomorrow', { defaultValue: 'Out tomorrow' });
    if (days <= 60) {
      return t('releases.modal.outInDays', {
        count: days,
        defaultValue_one: 'Out in {{count}} day',
        defaultValue_other: 'Out in {{count}} days',
      });
    }
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(release.date ?? '');
    if (!m) return '';
    const day = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
    const shown: Intl.DateTimeFormatOptions = { month: 'short', day: 'numeric' };
    if (day.getFullYear() !== new Date().getFullYear()) shown.year = 'numeric';
    return t('releases.modal.outDate', {
      defaultValue: 'Out {{date}}',
      date: day.toLocaleDateString(dateLocale(), shown),
    });
  })();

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
            ? t('releases.modal.wantedOut', {
                defaultValue: 'Wanted: {{title}} goes on the wishlist',
                title: release.title,
              })
            : t('releases.modal.wantedUpcoming', {
                defaultValue: "Wanted: the wishlist gets {{title}} when it's out",
                title: release.title,
              })
          : t('releases.modal.unwanted', {
              defaultValue: 'No longer wanted: {{title}}',
              title: release.title,
            }),
        'success',
      );
      onChanged();
    } catch {
      toast(t('releases.modal.changeFailed', { defaultValue: 'Couldn’t change it' }), 'error');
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
        <button
          type="button"
          className={styles.modalClose}
          aria-label={t('releases.modal.close', { defaultValue: 'Close' })}
          onClick={onClose}
        >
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
                {out
                  ? t('releases.modal.out', {
                      defaultValue: 'Out {{date}}',
                      date: longDate(release.date),
                    })
                  : t('releases.modal.outOn', {
                      defaultValue: 'Out on {{date}}',
                      date: longDate(release.date),
                    })}
                {until ? <strong> · {until}</strong> : null}
              </div>
              <div className={styles.modalState}>
                <StatePill state={release.acq} large label={releaseStateWord(t, release.acq)} />
                <span className={styles.why}>{RELEASE_WHY[release.state]}</span>
              </div>
              {release.on_watchlist && (
                <div className={styles.modalTags}>
                  <span>
                    {t('releases.modal.onWatchlist', { defaultValue: 'On your watchlist' })}
                  </span>
                </div>
              )}
              {!known && (
                <p className={styles.modalOvNone}>
                  {t('releases.modal.fromMb', {
                    defaultValue:
                      "From MusicBrainz. Your library doesn't list it yet; wanting it adds it.",
                  })}
                </p>
              )}
            </div>
          </div>
        </div>
        <div className={styles.modalActions}>
          <a className={styles.btnGhost} href={`/library?artist=${release.artist_id}`}>
            {t('releases.modal.openArtist', {
              defaultValue: 'Open {{name}}',
              name: release.artist_name,
            })}
          </a>
          {known ? (
            <a className={styles.btnGhost} href={`/library?album=${release.id}`}>
              {t('releases.modal.openRelease', { defaultValue: 'Open the release' })}
            </a>
          ) : release.musicbrainz_release_group_id ? (
            <a
              className={styles.btnGhost}
              href={`https://musicbrainz.org/release-group/${release.musicbrainz_release_group_id}`}
              target="_blank"
              rel="noreferrer"
            >
              {t('releases.modal.onMusicBrainz', { defaultValue: 'On MusicBrainz' })}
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
                {t('releases.modal.dontWant', { defaultValue: "Don't want it" })}
              </button>
            ) : (
              <button
                type="button"
                className={styles.btnPrimary}
                disabled={busy}
                onClick={() => void want(true)}
              >
                {busy
                  ? t('releases.modal.saving', { defaultValue: 'Saving…' })
                  : out
                    ? t('releases.modal.want', { defaultValue: 'Want it' })
                    : t('releases.modal.getWhenOut', { defaultValue: 'Get it when it’s out' })}
              </button>
            )
          ) : null}
        </div>
      </div>
    </DialogFrame>
  );
}
