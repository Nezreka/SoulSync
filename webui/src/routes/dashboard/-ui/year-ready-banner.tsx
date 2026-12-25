/**
 * YearReadyBanner: "Your <year> is ready", Dec 1 to Jan 15.
 *
 * The server decides the season, whether this profile has a year to show and
 * whether it dismissed this year's banner (core/stats/year_extras.py), so the
 * same answer holds on every device. Renders nothing otherwise.
 */

import { useEffect, useState } from 'react';

import { useTranslation } from '@/i18n';

import { dismissYearBanner, fetchYearBanner, type YearBanner } from '../../stats/-year.api';

export const YEAR_STORY_HREF = '/stats?story=year';

export function YearReadyBanner() {
  const { t } = useTranslation();
  const [banner, setBanner] = useState<YearBanner | null>(null);

  useEffect(() => {
    let cancelled = false;
    void fetchYearBanner().then((data) => {
      if (!cancelled && data?.show && data.year) setBanner(data);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  if (!banner?.show || !banner.year) return null;

  const open = () => {
    const router = window.SoulSyncWebRouter;
    if (router?.navigateToHref) void router.navigateToHref(YEAR_STORY_HREF);
    else window.location.assign(YEAR_STORY_HREF);
  };

  const dismiss = async () => {
    setBanner(null);
    if (!(await dismissYearBanner())) {
      window.showToast?.(
        t('dashboard.year.hideFailed', { defaultValue: "Couldn't hide that. Try again." }),
        'error',
      );
      setBanner(banner);
    }
  };

  return (
    <section
      className="year-ready"
      aria-label={t('dashboard.year.title', {
        defaultValue: 'Your {{year}} is ready',
        year: banner.year,
      })}
    >
      <span className="year-ready-glow" aria-hidden="true" />
      <span className="year-ready-glow-secondary" aria-hidden="true" />
      <div className="year-ready-lead">
        <span className="year-ready-emblem" aria-hidden="true">
          <span className="year-ready-emblem-ring" />
          <span className="year-ready-emblem-core" />
        </span>
        <div className="year-ready-text">
          <span className="year-ready-kicker">
            <span className="year-ready-eq" aria-hidden="true">
              <i />
              <i />
              <i />
            </span>
            {t('dashboard.year.kicker', { defaultValue: 'Your Year in Listening' })}
          </span>
          <strong className="year-ready-title">
            {t('dashboard.year.title', {
              defaultValue: 'Your {{year}} is ready',
              year: banner.year,
            })}
          </strong>
          <span className="year-ready-sub">
            {t('dashboard.year.sub', {
              defaultValue:
                'Your listening DNA, beat-synced highlight reel, sound clock and top songs playing along.',
            })}
          </span>
        </div>
      </div>
      <div className="year-ready-actions">
        <button type="button" className="year-ready-open" onClick={open}>
          {t('dashboard.year.open', { defaultValue: 'Open your year' })}
        </button>
        <button
          type="button"
          className="year-ready-dismiss"
          aria-label={t('dashboard.year.hide', { defaultValue: 'Hide this' })}
          title={t('dashboard.year.hideTitle', { defaultValue: 'Hide until next year' })}
          onClick={() => void dismiss()}
        >
          ×
        </button>
      </div>
    </section>
  );
}
