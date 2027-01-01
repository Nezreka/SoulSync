/**
 * /releases: what your artists put out lately and what's coming, on the
 * calendar's week, agenda and month (the video calendar's own views).
 *
 * Releases come from your library's catalogue and a daily MusicBrainz sweep;
 * each is owned, wanted (the wishlist gets it on release day), upcoming or
 * missing. Watchlist shows only the artists you watch.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import clsx from 'clsx';
import { useCallback, useEffect, useMemo, useState } from 'react';

import { useTranslation } from '@/i18n';

import type { AcqState, CalendarRelease, CalendarView } from '../../calendar/-calendar.types';

import {
  RELEASES_QUERY_KEY,
  refreshReleases,
  releasesQueryOptions,
  withAcq,
  type ReleaseScope,
} from '../-releases.api';
import { releaseStateWord } from '../-releases.state';
import {
  addDays,
  isoOf,
  orderedCounts,
  stepAnchor,
  timeAgo,
  windowFor,
  windowRange,
  windowTitle,
} from '../../calendar/-calendar.model';
import { AgendaView, MonthView, WeekView } from '../../calendar/-ui/calendar-views';
import styles from '../../calendar/-ui/calendar.module.css';
import { ReleaseModal } from './release-modal';

export interface ReleasesSearch {
  view?: CalendarView;
  date?: string;
}

function readPref<T extends string>(key: string, allowed: readonly T[], fallback: T): T {
  try {
    const v = localStorage.getItem(key);
    return v && (allowed as readonly string[]).includes(v) ? (v as T) : fallback;
  } catch {
    return fallback;
  }
}

function writePref(key: string, value: string) {
  try {
    localStorage.setItem(key, value);
  } catch {
    /* private mode */
  }
}

export function ReleasesPage({
  profileId,
  search,
  onSearch,
}: {
  profileId: number;
  search: ReleasesSearch;
  onSearch: (next: Partial<ReleasesSearch>) => void;
}) {
  const { t } = useTranslation();
  // the state words in the interface language; the calendar views print the
  // release chips, so they get this instead of their own English words
  const stateLabelOf = (state: AcqState): string => releaseStateWord(t, state);
  // one heading per state: a label dropped into a sentence reads badly in Russian
  const emptyStateLabel = (state: AcqState): string => {
    if (state === 'owned') {
      return t('releases.empty.nothingOwned', { defaultValue: 'Nothing owned' });
    }
    if (state === 'wanted') {
      return t('releases.empty.nothingWanted', { defaultValue: 'Nothing wanted' });
    }
    if (state === 'unaired') {
      return t('releases.empty.nothingUpcoming', { defaultValue: 'Nothing upcoming' });
    }
    return t('releases.empty.nothingMissing', { defaultValue: 'Nothing missing' });
  };
  const [now] = useState(() => Date.now());
  const clientToday = isoOf(new Date(now));
  const view: CalendarView =
    search.view ?? readPref('mcalView', ['week', 'agenda', 'month'], 'month');
  const anchor = search.date ?? clientToday;
  const [scope, setScopeState] = useState<ReleaseScope>(() =>
    readPref('mcalScope', ['all', 'watchlist'], 'all'),
  );
  const [filter, setFilter] = useState<'all' | AcqState>('all');
  const [open, setOpen] = useState<CalendarRelease | null>(null);
  const [checking, setChecking] = useState(false);

  const win = windowFor(view, anchor);
  const query = useQuery(
    releasesQueryOptions(profileId, { start: win.start, days: win.days, scope }),
  );
  const qc = useQueryClient();
  const data = query.data;
  const today = data?.today ?? clientToday;
  const releases = useMemo(() => (data?.releases ?? []).map(withAcq), [data]);
  const visible = filter === 'all' ? releases : releases.filter((r) => r.acq === filter);
  const counts = orderedCounts(releases);
  const currentWindow = today >= win.start && today <= addDays(win.start, win.days - 1);

  const reload = useCallback(() => {
    void qc.invalidateQueries({ queryKey: RELEASES_QUERY_KEY });
  }, [qc]);

  // keep an open release on its freshest copy (a want changes its state)
  const modal = open ? (releases.find((r) => r.id === open.id) ?? open) : null;

  const setView = (v: CalendarView) => {
    writePref('mcalView', v);
    onSearch({ view: v });
  };
  const setScope = (s: ReleaseScope) => {
    writePref('mcalScope', s);
    setScopeState(s);
  };
  const go = (dir: -1 | 1) => onSearch({ date: stepAnchor(view, anchor, dir) });
  const goToday = () => onSearch({ date: undefined });

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (open || e.metaKey || e.ctrlKey || e.altKey) return;
      const t = e.target as HTMLElement | null;
      if (t && (/^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) || t.isContentEditable)) return;
      if (e.key === 'ArrowLeft') go(-1);
      else if (e.key === 'ArrowRight') go(1);
      else if (e.key === 't' || e.key === 'T') goToday();
      else return;
      e.preventDefault();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  });

  const checkNow = async () => {
    setChecking(true);
    try {
      await refreshReleases();
      window.showToast?.(
        t('releases.toast.checkStarted', {
          defaultValue:
            'Asking MusicBrainz about your artists. New releases appear as they come in.',
        }),
        'info',
      );
      reload();
    } catch {
      window.showToast?.(
        t('releases.toast.checkFailed', { defaultValue: 'Couldn’t start the check' }),
        'error',
      );
    } finally {
      setChecking(false);
    }
  };

  const sweep = data?.sweep;
  const swept = timeAgo(sweep?.swept_at?.replace('T', ' ').slice(0, 19), now);

  return (
    <div className={styles.page} data-testid="music-releases">
      <header className={styles.top}>
        <div>
          <h1 className={styles.title}>{windowTitle(view, anchor, today)}</h1>
          <div className={styles.range}>
            {t('releases.page.range', {
              defaultValue: 'Releases · {{range}}',
              range: windowRange(view, anchor),
            })}
          </div>
        </div>
        <div className={styles.tools}>
          <div
            className={styles.seg}
            role="group"
            aria-label={
              view === 'month'
                ? t('calendar.view.month', { defaultValue: 'Month' })
                : t('calendar.view.week', { defaultValue: 'Week' })
            }
          >
            <button
              type="button"
              className={styles.segIcon}
              onClick={() => go(-1)}
              aria-label={t('calendar.controls.previous', { defaultValue: 'Previous' })}
            >
              ‹
            </button>
            <button type="button" onClick={goToday} disabled={currentWindow && !search.date}>
              {t('calendar.controls.today', { defaultValue: 'Today' })}
            </button>
            <button
              type="button"
              className={styles.segIcon}
              onClick={() => go(1)}
              aria-label={t('calendar.controls.next', { defaultValue: 'Next' })}
            >
              ›
            </button>
          </div>
          <div
            className={styles.seg}
            role="group"
            aria-label={t('calendar.controls.view', { defaultValue: 'View' })}
          >
            {(['week', 'agenda', 'month'] as const).map((v) => (
              <button
                key={v}
                type="button"
                className={clsx(v === view && styles.segOn)}
                aria-pressed={v === view}
                onClick={() => setView(v)}
              >
                {v === 'week'
                  ? t('calendar.view.week', { defaultValue: 'Week' })
                  : v === 'agenda'
                    ? t('calendar.view.agenda', { defaultValue: 'Agenda' })
                    : t('calendar.view.month', { defaultValue: 'Month' })}
              </button>
            ))}
          </div>
          <div
            className={styles.seg}
            role="group"
            aria-label={t('releases.scope.group', { defaultValue: 'Artists' })}
          >
            <button
              type="button"
              className={clsx(scope === 'all' && styles.segOn)}
              aria-pressed={scope === 'all'}
              title={t('releases.scope.allTitle', {
                defaultValue: 'Every artist you have something by, and your watchlist',
              })}
              onClick={() => setScope('all')}
            >
              {t('releases.scope.all', { defaultValue: 'My artists' })}
            </button>
            <button
              type="button"
              className={clsx(scope === 'watchlist' && styles.segOn)}
              aria-pressed={scope === 'watchlist'}
              title={t('releases.scope.watchlistTitle', {
                defaultValue: 'Only the artists on your watchlist',
              })}
              onClick={() => setScope('watchlist')}
            >
              {t('releases.scope.watchlist', { defaultValue: 'Watchlist' })}
            </button>
          </div>
          <button
            type="button"
            className={styles.btnGhost}
            disabled={checking || !!sweep?.running}
            onClick={() => void checkNow()}
            title={t('releases.page.checkTitle', {
              defaultValue: 'Ask MusicBrainz about your artists now',
            })}
          >
            {sweep?.running
              ? t('releases.page.checking', { defaultValue: 'Checking…' })
              : t('releases.page.checkNow', { defaultValue: 'Check now' })}
          </button>
        </div>
      </header>

      <div className={styles.pulse}>
        <div
          className={styles.chips}
          role="group"
          aria-label={t('releases.filter.label', { defaultValue: 'Filter by state' })}
        >
          <button
            type="button"
            className={clsx(styles.chip, filter === 'all' && styles.chipOn)}
            aria-pressed={filter === 'all'}
            onClick={() => setFilter('all')}
          >
            {t('releases.filter.all', { defaultValue: 'All' })} <b>{releases.length}</b>
          </button>
          {counts.map(([state, n]) => (
            <button
              key={state}
              type="button"
              className={clsx(styles.chip, filter === state && styles.chipOn)}
              data-state={state}
              aria-pressed={filter === state}
              onClick={() => setFilter(filter === state ? 'all' : state)}
            >
              <span className={styles.dot} aria-hidden />
              {stateLabelOf(state)} <b>{n}</b>
            </button>
          ))}
        </div>
        <div className={styles.health} data-sweep="">
          <span
            className={clsx(sweep?.last_error && styles.warn)}
            title={t('releases.page.healthTitle', {
              defaultValue:
                "Your artists' new and announced releases are asked of MusicBrainz once a day",
            })}
          >
            {sweep?.running
              ? t('releases.page.checkingMb', {
                  defaultValue: 'Checking MusicBrainz for new releases…',
                })
              : swept
                ? t('releases.page.checked', {
                    defaultValue: 'Checked MusicBrainz {{when}}',
                    when: swept,
                  })
                : t('releases.page.notChecked', { defaultValue: 'MusicBrainz not checked yet' })}
            {sweep?.last_error && !sweep.running
              ? t('releases.page.lastCheckFailed', {
                  defaultValue: ' · the last check didn’t finish',
                })
              : ''}
          </span>
        </div>
      </div>

      <div
        className={clsx(styles.body, query.isFetching && query.isPlaceholderData && styles.fading)}
      >
        {query.isError && !data ? (
          <div className={styles.empty}>
            <h3>
              {t('releases.page.loadFailedTitle', { defaultValue: "Couldn't load the releases" })}
            </h3>
            <p>
              {t('releases.page.loadFailedBody', {
                defaultValue: "The server didn't answer. It tries again on its own, or try now.",
              })}
            </p>
            <button type="button" className={styles.btn} onClick={reload}>
              {t('releases.page.tryAgain', { defaultValue: 'Try again' })}
            </button>
          </div>
        ) : !data ? (
          <div className={styles.loading} aria-busy="true">
            {t('releases.page.loading', { defaultValue: 'Loading releases…' })}
          </div>
        ) : visible.length === 0 ? (
          <div className={styles.empty}>
            <h3>
              {filter === 'all'
                ? t('releases.empty.noReleases', { defaultValue: 'No releases' })
                : emptyStateLabel(filter)}
            </h3>
            <p>
              {filter !== 'all'
                ? t('releases.empty.stateBody', {
                    defaultValue: 'Nothing in this window is in that state.',
                  })
                : scope === 'watchlist'
                  ? t('releases.empty.watchlistBody', {
                      defaultValue:
                        'None of your watchlist artists has a release in this window. Try My artists.',
                    })
                  : sweep?.running
                    ? t('releases.empty.checkingBody', {
                        defaultValue:
                          'MusicBrainz is being asked about your artists now. Releases appear as they come in.',
                      })
                    : t('releases.empty.body', {
                        defaultValue: 'None of your artists has a release in this window.',
                      })}
            </p>
            {filter !== 'all' && (
              <button type="button" className={styles.btn} onClick={() => setFilter('all')}>
                {t('releases.empty.showAll', { defaultValue: 'Show everything' })}
              </button>
            )}
          </div>
        ) : view === 'week' ? (
          <WeekView
            start={win.start}
            today={today}
            now={now}
            episodes={[]}
            movies={[]}
            releases={visible}
            autoOn
            onOpen={() => undefined}
            onOpenRelease={setOpen}
            stateText={stateLabelOf}
          />
        ) : view === 'agenda' ? (
          <AgendaView
            start={win.start}
            days={win.days}
            today={today}
            episodes={[]}
            movies={[]}
            releases={visible}
            autoOn
            onOpen={() => undefined}
            onOpenRelease={setOpen}
            stateText={stateLabelOf}
          />
        ) : (
          <MonthView
            start={win.start}
            anchor={anchor}
            today={today}
            episodes={[]}
            movies={[]}
            releases={visible}
            onPickDay={(day) => onSearch({ view: 'agenda', date: day })}
          />
        )}
      </div>

      {modal && (
        <ReleaseModal
          release={modal}
          today={today}
          onClose={() => setOpen(null)}
          onChanged={reload}
        />
      )}
    </div>
  );
}
