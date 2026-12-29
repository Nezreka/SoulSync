/**
 * "Coming soon": what this artist has announced, how long until it's out, and
 * a button that gets it on the day. the release calendar's own releases, for
 * one artist. renders nothing when there's nothing ahead.
 */

import { useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import type { CalendarRelease } from '@/routes/calendar/-calendar.types';

import { dateLocale, useTranslation } from '@/i18n';
import { daysUntil } from '@/lib/out-in';
import { usePermMode } from '@/platform/shell/my-permissions';
import { setReleaseWanted, wantAnnounced } from '@/routes/releases/-releases.api';

import { LIBRARY_V2_QUERY_KEY } from '../-library-v2.api';
import styles from './coming-releases.module.css';

export type Coming = Pick<
  CalendarRelease,
  'id' | 'title' | 'date' | 'state' | 'type' | 'musicbrainz_release_group_id'
>;

const toast = (message: string, type: string) => window.showToast?.(message, type);

export function ComingReleases({ releases }: { releases: Coming[] | undefined }) {
  const { t } = useTranslation();
  const mode = usePermMode('music');
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState<Coming['id'] | null>(null);
  const ahead = (releases ?? []).filter((r) => daysUntil(r.date) > 0);
  if (!ahead.length) return null;

  const change = async (release: Coming) => {
    const wanted = release.state !== 'wanted';
    setBusy(release.id);
    try {
      const r =
        typeof release.id === 'number'
          ? await setReleaseWanted(release.id, wanted)
          : await wantAnnounced(release.musicbrainz_release_group_id ?? '');
      if (r.success === false) throw new Error(r.error);
      toast(
        wanted
          ? t('artist.coming.wanted', {
              title: release.title,
              defaultValue: "The wishlist gets {{title}} when it's out",
            })
          : t('artist.coming.notWanted', {
              title: release.title,
              defaultValue: 'No longer wanted: {{title}}',
            }),
        'success',
      );
      await queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
    } catch {
      toast(t('artist.coming.failed', { defaultValue: "Couldn't change it" }), 'error');
    } finally {
      setBusy(null);
    }
  };

  const when = (date: string) => {
    const days = daysUntil(date);
    return days === 1
      ? t('discover.inbox.outTomorrow', { defaultValue: 'Out tomorrow' })
      : t('discover.inbox.outInDays', { count: days, defaultValue: 'Out in {{count}} days' });
  };

  return (
    <section className={styles.section} data-artist-coming="">
      <h3 className="artist-concerts-title">
        {t('artist.coming.title', { defaultValue: 'Coming soon' })}
      </h3>
      <ul className="artist-concerts-list">
        {ahead.map((r) => (
          <li className="artist-concert-row" key={r.id}>
            <span className={styles.when}>{when(r.date)}</span>
            <span className={styles.what} title={r.title}>
              {r.title}
              <small>
                {new Date(`${r.date}T12:00:00`).toLocaleDateString(dateLocale(), {
                  day: 'numeric',
                  month: 'long',
                  year: 'numeric',
                })}
              </small>
            </span>
            {mode === 'none' || r.state === 'owned' ? null : (
              <button
                type="button"
                className={styles.button}
                data-wanted={r.state === 'wanted' || undefined}
                disabled={busy !== null}
                onClick={() => void change(r)}
              >
                {r.state === 'wanted'
                  ? t('artist.coming.stop', { defaultValue: "Don't get it" })
                  : t('artist.coming.get', { defaultValue: "Get it when it's out" })}
              </button>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
