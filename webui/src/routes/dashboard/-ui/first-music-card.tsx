/**
 * "Get your first music": the ways to start, on a library without a song.
 *
 * The server says whether it's the first day (core/onboarding/first_music.py);
 * not being sure means no card. It goes away by itself once a song is there,
 * and each profile only sees the ways it may use.
 */

import { type ReactNode, useCallback, useEffect, useState } from 'react';

import { apiClient, readJson } from '@/app/api-client';
import { doneTours } from '@/features/help/tours/engine';
import { askForAddPlaylist } from '@/features/onboarding/handoff';
import { useTranslation } from '@/i18n';
import { useFeatureOn } from '@/platform/features';
import { getShellBridge, type ShellPageId } from '@/platform/shell/bridge';
import { usePermMode, usePermNotOff } from '@/platform/shell/my-permissions';

import { useDashboardDbStatsEvent } from '../-dash.events';
import f from './first-music-card.module.css';

interface FirstMusic {
  show: boolean;
  /** nothing yet, but a scan is running or due */
  wait: boolean;
}

const TOUR = 'first-download';

function Icon({ size = 24, children }: { size?: number; children: ReactNode }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {children}
    </svg>
  );
}

const pageAllowed = (id: ShellPageId) => getShellBridge()?.isPageAllowed(id) ?? true;

export function FirstMusicCard() {
  const { t } = useTranslation();
  const [state, setState] = useState<FirstMusic | null>(null);
  const [toured, setToured] = useState(() => doneTours().includes(TOUR));
  const mode = usePermMode('music');
  const playlists = useFeatureOn('playlists');
  const sync = usePermNotOff('music.playlist_sync');
  const imports = usePermNotOff('music.import');
  const watchlist = usePermNotOff('music.watchlist');

  const ask = useCallback(
    () =>
      readJson<FirstMusic>(apiClient.get('onboarding/first-music'))
        .then((next) => {
          setState(next);
          setToured(doneTours().includes(TOUR));
        })
        .catch(() => undefined),
    [],
  );

  // asked again when the tab comes back: the first download may have landed
  useEffect(() => {
    const onVisible = () => {
      if (document.visibilityState === 'visible') void ask();
    };
    void ask();
    document.addEventListener('visibilitychange', onVisible);
    return () => document.removeEventListener('visibilitychange', onVisible);
  }, [ask]);

  // and when the library's numbers change while it matters
  const open = !!state && (state.show || state.wait);
  useDashboardDbStatsEvent(
    useCallback(() => {
      if (open) void ask();
    }, [open, ask]),
  );

  if (!state?.show) return null;

  const go = (page: ShellPageId) => void window.navigateToPage?.(page);
  const ways = [
    {
      id: 'search',
      on: mode !== 'none' && pageAllowed('search'),
      icon: (
        <>
          <circle cx="11" cy="11" r="7" />
          <path d="M20 20l-3.8-3.8" />
        </>
      ),
      title: t('dashboard.first.searchTitle', { defaultValue: 'Search for something' }),
      text:
        mode === 'ask'
          ? t('dashboard.first.searchAsk', {
              defaultValue: 'An artist, an album or a song. Ask for what you would like to have.',
            })
          : t('dashboard.first.searchText', {
              defaultValue:
                'An artist, an album or a song. What you download lands in your library.',
            }),
      action: t('dashboard.first.searchGo', { defaultValue: 'Search' }),
      run: () => go('search'),
    },
    {
      id: 'link',
      on: playlists && sync && pageAllowed('sync'),
      icon: (
        <>
          <path d="M10 13.5a4 4 0 0 0 6 .5l3-3a4 4 0 0 0-5.7-5.7l-1.3 1.3" />
          <path d="M14 10.5a4 4 0 0 0-6-.5l-3 3a4 4 0 0 0 5.7 5.7l1.3-1.3" />
        </>
      ),
      title: t('dashboard.first.linkTitle', { defaultValue: 'Paste a playlist link' }),
      text: t('dashboard.first.linkText', {
        defaultValue:
          'From Spotify, YouTube, Tidal, Deezer and others. SoulSync finds its songs and shows which ones are missing.',
      }),
      action: t('dashboard.first.linkGo', { defaultValue: 'Paste a link' }),
      run: () => {
        askForAddPlaylist();
        go('sync');
      },
    },
    {
      id: 'import',
      on: imports && pageAllowed('import'),
      icon: (
        <path d="M3 7a2 2 0 0 1 2-2h4l2 2.5h8a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" />
      ),
      title: t('dashboard.first.importTitle', { defaultValue: 'Add music you have' }),
      text: t('dashboard.first.importText', {
        defaultValue:
          'Drop or choose your files on the Import page. SoulSync tags them and moves them into your library.',
      }),
      action: t('dashboard.first.importGo', { defaultValue: 'Open Import' }),
      run: () => go('import'),
    },
    {
      id: 'watch',
      on: watchlist && pageAllowed('watchlist'),
      icon: (
        <>
          <path d="M1.5 12S5.5 5 12 5s10.5 7 10.5 7-4 7-10.5 7S1.5 12 1.5 12z" />
          <circle cx="12" cy="12" r="3" />
        </>
      ),
      title: t('dashboard.first.watchTitle', { defaultValue: 'Keep up with artists' }),
      text: t('dashboard.first.watchText', {
        defaultValue: 'Put them on your Watchlist and SoulSync looks for their new releases.',
      }),
      action: t('dashboard.first.watchGo', { defaultValue: 'Pick artists' }),
      run: () => go('watchlist'),
    },
  ].filter((way) => way.on);
  if (!ways.length) return null;

  const hide = async () => {
    setState({ show: false, wait: false });
    try {
      await readJson(apiClient.post('onboarding/first-music'));
    } catch {
      window.showToast?.(
        t('dashboard.year.hideFailed', { defaultValue: "Couldn't hide that. Try again." }),
        'error',
      );
      setState(state);
    }
  };

  return (
    <section className={f.card} aria-labelledby="first-music-title">
      <div className={f.head}>
        <div className={f.titles}>
          <h2 id="first-music-title">
            {t('dashboard.first.title', { defaultValue: 'Get your first music' })}
          </h2>
          <p>
            {t('dashboard.first.sub', {
              defaultValue: 'Pick a way to start. This goes away once there is music here.',
            })}
          </p>
        </div>
        {!toured && window.SoulSyncTours && mode === 'download' && pageAllowed('search') ? (
          <button
            type="button"
            className={f.tour}
            onClick={() => window.SoulSyncTours?.start(TOUR)}
          >
            {t('dashboard.first.tour', { defaultValue: 'Show me how, 1 minute' })}
          </button>
        ) : null}
        <button
          type="button"
          className={f.close}
          aria-label={t('dashboard.first.hide', { defaultValue: 'Hide this' })}
          title={t('dashboard.first.hide', { defaultValue: 'Hide this' })}
          onClick={() => void hide()}
        >
          <Icon size={16}>
            <path d="M6 6l12 12M18 6L6 18" />
          </Icon>
        </button>
      </div>
      <ul className={f.ways}>
        {ways.map((way, i) => (
          <li key={way.id} className={f.way}>
            <span className={f.icon}>
              <Icon>{way.icon}</Icon>
            </span>
            <h3>{way.title}</h3>
            <p>{way.text}</p>
            <button type="button" className={i === 0 ? f.primary : f.go} onClick={way.run}>
              {way.action}
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
