// The Releases page in another language: the shared calendar words, the
// relative times, the state labels, the release reasons and the modal.

import { QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';

const ru = await vi.hoisted(async () => {
  const page = (await import('@/i18n/locales/ru/releases.json')).default;
  const calendar = (await import('@/i18n/locales/ru/calendar.json')).default;
  const common = (await import('@/i18n/locales/ru/common.json')).default;
  Object.assign(window, {
    __I18N__: {
      language: 'ru',
      languages: ['en', 'ru'],
      resources: { ...common, ...page, ...calendar },
    },
  });
  return { releases: page.releases, calendar: calendar.calendar };
});

import { t as i18nT } from '@/i18n';
import enCalendar from '@/i18n/locales/en/calendar.json';
import enReleases from '@/i18n/locales/en/releases.json';
import ruCalendar from '@/i18n/locales/ru/calendar.json';
import ruReleases from '@/i18n/locales/ru/releases.json';

import type { ReleasesPayload } from '../-releases.api';

import { stateLabel, timeAgo, windowRange, windowTitle } from '../../calendar/-calendar.model';
import { RELEASE_WHY, releaseTypeLabel } from '../../calendar/-ui/calendar-views';
import { ReleasesPage } from './releases-page';

const NOW = Date.parse('2026-10-28T05:00:00Z');

const RELEASES: ReleasesPayload['releases'] = [
  {
    id: 1,
    title: 'Views',
    type: 'album',
    date: '2026-11-25',
    image_url: null,
    artist_id: 7,
    artist_name: 'Drake',
    on_watchlist: true,
    state: 'owned',
  },
  {
    id: 2,
    title: 'Ringer LP',
    type: 'album',
    date: '2026-12-11',
    image_url: null,
    artist_id: 8,
    artist_name: 'Four Tet',
    on_watchlist: false,
    state: 'upcoming',
  },
];

function payload(): ReleasesPayload {
  return {
    success: true,
    today: '2026-12-01',
    start: '2026-11-30',
    end: '2027-01-10',
    days: 42,
    scope: 'all',
    total: RELEASES.length,
    counts: {},
    releases: RELEASES,
    sweep: { swept_at: '2026-12-01T09:00:00+00:00', running: false, last_error: null },
  };
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date(2026, 11, 1, 12, 0));
  window.showToast = vi.fn();
  try {
    localStorage.clear();
  } catch {
    /* jsdom */
  }
  server.use(http.get('/api/library/v2/release-calendar', () => HttpResponse.json(payload())));
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('the calendar words speak Russian', () => {
  it('names the states and release types', () => {
    // the shared model keeps its words English: the video calendar and the
    // player's calendar build English sentences around them
    expect(stateLabel('owned')).toBe('In library');
    expect(stateLabel('missing')).toBe('Missing');
    expect(stateLabel('unaired')).toBe('Upcoming');
    expect(releaseTypeLabel('album')).toBe('Альбом');
    expect(releaseTypeLabel('single')).toBe('Сингл');
    expect(releaseTypeLabel('ep')).toBe('EP');
    expect(RELEASE_WHY.owned).toBe('В вашей библиотеке');
    expect(RELEASE_WHY.upcoming).toBe('Скоро выйдет');
    expect(RELEASE_WHY.missing).toBe('Вышел, а у вас его нет');
  });

  it('names the weeks and the range in Russian', () => {
    expect(windowTitle('week', '2026-10-27', '2026-10-27')).toBe('Эта неделя');
    expect(windowTitle('week', '2026-11-03', '2026-10-27')).toBe('Следующая неделя');
    expect(windowTitle('week', '2026-10-06', '2026-10-27')).toBe('3 недели назад');
    expect(windowTitle('week', '2026-11-10', '2026-10-27')).toBe('Через 2 недели');
    expect(windowTitle('month', '2026-10-27', '2026-10-27')).toBe('Октябрь');
    expect(windowRange('week', '2026-10-27')).toBe('25–31 окт. 2026');
    expect(windowRange('week', '2026-10-01')).toBe('27 сент. – 3 окт. 2026');
  });

  it('writes the time ago in Russian, with the right plural', () => {
    expect(timeAgo('2026-10-28 04:59:30', NOW)).toBe('только что');
    expect(timeAgo('2026-10-28 04:30:00', NOW)).toBe('30 мин назад');
    expect(timeAgo('2026-10-27 23:00:00', NOW)).toBe('6 ч назад');
    expect(timeAgo('2026-10-24 05:00:00', NOW)).toBe('4 дня назад');
    expect(timeAgo('2026-10-22 05:00:00', NOW)).toBe('6 дней назад');
    expect(timeAgo(null, NOW)).toBeNull();
  });

  it('bends the calendar counts with their number', () => {
    const items = (count: number) =>
      i18nT('calendar.agenda.itemCount', {
        count,
        defaultValue_one: '{{count}} item',
        defaultValue_other: '{{count}} items',
      });
    expect(items(1)).toBe('1 событие');
    expect(items(2)).toBe('2 события');
    expect(items(5)).toBe('5 событий');
    expect(items(21)).toBe('21 событие');
  });
});

describe('the releases catalog', () => {
  const flat = (node: Record<string, unknown>, prefix = ''): Record<string, string> => {
    const out: Record<string, string> = {};
    for (const [key, value] of Object.entries(node)) {
      const path = prefix ? `${prefix}.${key}` : key;
      if (value && typeof value === 'object') {
        Object.assign(out, flat(value as Record<string, unknown>, path));
      } else {
        out[path] = String(value);
      }
    }
    return out;
  };
  const en = flat(enReleases.releases);
  const ruFlat = flat(ruReleases.releases);
  const enCal = flat(enCalendar.calendar);
  const ruCal = flat(ruCalendar.calendar);
  const stems = (keys: string[]) =>
    new Set(keys.map((key) => key.replace(/_(one|few|many|other)$/, '')));

  it('has every English key in Russian too', () => {
    for (const [name, enFlat, ruKeys] of [
      ['releases', en, ruFlat],
      ['calendar', enCal, ruCal],
    ] as const) {
      const ruStems = stems(Object.keys(ruKeys));
      for (const key of stems(Object.keys(enFlat))) {
        expect(ruStems.has(key), `${name}: ${key}`).toBe(true);
      }
    }
  });

  it('actually translates the words (only the neutrals stay the same)', () => {
    const neutralReleases = new Set(['EP']);
    const untranslatedReleases = Object.entries(en)
      .filter(([, value]) => !neutralReleases.has(value))
      .filter(([key, value]) => {
        const ruKey = key in ruFlat ? key : `${key}_other`;
        const ruValue = ruFlat[ruKey];
        if (ruValue === undefined) return false;
        return ruValue === value && !value.includes('{{');
      })
      .map(([key]) => key);
    expect(untranslatedReleases).toEqual([]);

    const untranslatedCalendar = Object.entries(enCal)
      .filter(([key, value]) => {
        const ruKey = key in ruCal ? key : `${key}_other`;
        const ruValue = ruCal[ruKey];
        if (ruValue === undefined) return false;
        return ruValue === value && !value.includes('{{');
      })
      .map(([key]) => key);
    expect(untranslatedCalendar).toEqual([]);
  });

  it('keeps both plural families in Russian', () => {
    const bases = [
      'time.minutesAgo',
      'time.hoursAgo',
      'time.daysAgo',
      'window.inWeeks',
      'window.weeksAgo',
      'agenda.earlier',
      'agenda.itemCount',
      'month.dayAria',
    ];
    for (const base of bases) {
      for (const form of ['one', 'few', 'many', 'other']) {
        expect(typeof ruCal[`${base}_${form}`], `${base}_${form}`).toBe('string');
      }
      for (const form of ['one', 'other']) {
        expect(typeof enCal[`${base}_${form}`], `${base}_${form}`).toBe('string');
      }
    }
  });

  it('carries the page copy in Russian', () => {
    expect(ru.releases.page.range).toBe('Релизы · {{range}}');
    expect(ru.releases.page.checkNow).toBe('Проверить сейчас');
    expect(ru.releases.scope.watchlist).toBe('Список просмотра');
    expect(ru.releases.state.owned).toBe('В библиотеке');
    expect(ru.releases.modal.openRelease).toBe('Открыть релиз');
    expect(ru.releases.modal.getWhenOut).toBe('Получить, когда выйдет');
    expect(ru.calendar.view.week).toBe('Неделя');
    expect(ru.calendar.range.sameMonth).toBe('{{start}}–{{end}} {{month}} {{year}}');
  });
});

describe('the releases page speaks Russian', () => {
  it('shows the Russian controls, states and release modal', async () => {
    const queryClient = createTestQueryClient();
    render(
      <QueryClientProvider client={queryClient}>
        <ReleasesPage
          profileId={1}
          search={{ view: 'week', date: '2026-12-11' }}
          onSearch={() => undefined}
        />
      </QueryClientProvider>,
    );
    await waitFor(() => expect(document.querySelector('[data-release="2"]')).not.toBeNull());
    expect(screen.getByText(/^Релизы · /)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Мои артисты' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Список просмотра' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Проверить сейчас' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Сегодня' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Неделя' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Список' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Месяц' })).toBeInTheDocument();

    const chips = screen.getByRole('group', { name: 'Фильтр по состоянию' });
    expect(within(chips).getByRole('button', { name: /В библиотеке 1/ })).toBeInTheDocument();
    expect(within(chips).getByRole('button', { name: /Ожидается 1/ })).toBeInTheDocument();
    expect(screen.getByText(/MusicBrainz проверен/)).toBeInTheDocument();

    const tile = document.querySelector('[data-release="2"]') as HTMLElement;
    expect(tile.textContent).toContain('Four Tet · Альбом');
    fireEvent.click(tile);
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Ringer LP')).toBeInTheDocument();
    expect(within(dialog).getByRole('link', { name: 'Открыть Four Tet' })).toHaveAttribute(
      'href',
      '/library?artist=8',
    );
    expect(within(dialog).getByRole('link', { name: 'Открыть релиз' })).toHaveAttribute(
      'href',
      '/library?album=2',
    );
    expect(
      within(dialog).getByRole('button', { name: 'Получить, когда выйдет' }),
    ).toBeInTheDocument();
    expect(within(dialog).getByText('Ожидается')).toBeInTheDocument();
    expect(within(dialog).getByText('Скоро выйдет')).toBeInTheDocument();
    expect(within(dialog).getByText(/Выйдет: /)).toBeInTheDocument();
  });
});
