// The Label page in another language: the hero counts and watch controls, the
// filter/sort toolbar, the release card overlays, the empty states, the toasts
// and the keys the page asks for.

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

// a page has the language it was opened in
const ru = await vi.hoisted(async () => {
  const page = (await import('@/i18n/locales/ru/label.json')).default;
  const common = (await import('@/i18n/locales/ru/common.json')).default;
  Object.assign(window, {
    __I18N__: { language: 'ru', languages: ['en', 'ru'], resources: { ...common, ...page } },
  });
  return page.label;
});

import { t as i18nT } from '@/i18n';
import enCatalog from '@/i18n/locales/en/label.json';
import ruCatalog from '@/i18n/locales/ru/label.json';

import { catalogMetaLine, emptyStateText, releaseKey } from '../-label-detail.helpers';
import { LabelHero } from './label-hero';
import { LabelReleaseCard } from './label-release-card';
import { LabelToolbar } from './label-toolbar';

const release = {
  album: 'Drukqs',
  artist: 'Aphex Twin',
  artist_id: 'mb-artist',
  year: '2001',
};

afterEach(cleanup);

describe('the label words speak Russian', () => {
  it('pluralises the catalog counts', () => {
    expect(catalogMetaLine(1, 1)).toBe('1 релиз · 1 артист');
    expect(catalogMetaLine(2, 3)).toBe('2 релиза · 3 артиста');
    expect(catalogMetaLine(5, 0)).toBe('5 релизов · 0 артистов');
  });

  it('names the empty catalog and the excluding filter', () => {
    expect(emptyStateText(0, 'all')).toBe('Пока нет релизов.');
    expect(emptyStateText(40, 'owned')).toBe('В этом лейбле нет релизов из библиотеки.');
    expect(emptyStateText(40, 'missing')).toBe(
      'В этом лейбле нет релизов, отсутствующих в библиотеке.',
    );
  });

  it('translates the page chrome and toasts', () => {
    expect(i18nT('label.page.back', { defaultValue: '← Back' })).toBe('← Назад');
    expect(i18nT('label.page.loading', { defaultValue: 'Loading label catalog…' })).toBe(
      'Загружаем каталог лейбла…',
    );
    expect(
      i18nT('label.page.loadFailed', { defaultValue: 'Could not load this label’s catalog.' }),
    ).toBe('Не удалось загрузить каталог этого лейбла.');
    expect(i18nT('label.page.loadingMore', { defaultValue: 'Loading more…' })).toBe(
      'Загружаем ещё…',
    );
    expect(i18nT('label.watch.failed', { defaultValue: 'Could not update watchlist' })).toBe(
      'Не удалось обновить список просмотра',
    );
    expect(i18nT('label.release.openLoading', { defaultValue: 'Loading album...' })).toBe(
      'Загружаем альбом…',
    );
    expect(
      i18nT('label.release.openNoTracks', {
        defaultValue: 'No tracks found for this release',
      }),
    ).toBe('Для этого релиза не найдено треков');
    expect(i18nT('label.release.openFailed', { defaultValue: 'Could not open this release' })).toBe(
      'Не удалось открыть этот релиз',
    );
  });
});

describe('the label hero and toolbar speak Russian', () => {
  it('renders the hero eyebrow, counts and unwatched button', () => {
    render(
      <LabelHero
        name="Warp Records"
        total={2}
        artistCount={1}
        watch={{ watching: false, backlog: false }}
        ready
        busy={false}
        onToggleWatch={() => {}}
        onSetBacklog={() => {}}
      />,
    );
    expect(screen.getByText('Лейбл звукозаписи')).toBeTruthy();
    expect(screen.getByText('2 релиза · 1 артист')).toBeTruthy();
    expect(screen.getByRole('button', { name: /Добавить в список просмотра/ })).toBeTruthy();
  });

  it('renders the watched controls in Russian', () => {
    render(
      <LabelHero
        name="Warp Records"
        total={0}
        artistCount={0}
        watch={{ watching: true, backlog: false }}
        ready
        busy={false}
        onToggleWatch={() => {}}
        onSetBacklog={() => {}}
      />,
    );
    expect(screen.getByRole('button', { name: /Отслеживается…/ })).toBeTruthy();
    expect(screen.getByText('Отслеживание')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Новые релизы' })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Весь архив' })).toBeTruthy();
  });

  it('renders the fallback heading in Russian', () => {
    render(
      <LabelHero
        name="Label"
        total={0}
        artistCount={0}
        watch={{ watching: false, backlog: false }}
        ready
        busy={false}
        onToggleWatch={() => {}}
        onSetBacklog={() => {}}
      />,
    );
    expect(screen.getByRole('heading', { name: 'Лейбл' })).toBeTruthy();
  });

  it('names the filter pills and the sort options in Russian', () => {
    render(
      <LabelToolbar
        filter="all"
        sort="newest"
        counts={{ all: 3, owned: 1, missing: 2 }}
        onFilter={() => {}}
        onSort={() => {}}
      />,
    );
    expect(screen.getByRole('button', { name: /Все/ })).toBeTruthy();
    expect(screen.getByRole('button', { name: /Отсутствует/ })).toBeTruthy();
    expect(screen.getByRole('button', { name: /В библиотеке/ })).toBeTruthy();
    expect(screen.getByRole('option', { name: 'Сначала новые' })).toBeTruthy();
    expect(screen.getByRole('option', { name: 'Сначала старые' })).toBeTruthy();
    expect(screen.getByRole('option', { name: 'Артист А–Я' })).toBeTruthy();
  });
});

describe('the release card speaks Russian', () => {
  const key = releaseKey(release);

  it('marks an owned release and the artist button', () => {
    render(
      <LabelReleaseCard
        release={release}
        owned={new Set([key])}
        checked={new Set([key])}
        resolvedCover=""
        onVisible={() => () => {}}
        onOpen={() => {}}
        onOpenArtist={() => {}}
      />,
    );
    expect(screen.getByText('✓ В библиотеке')).toBeTruthy();
    expect(screen.getByRole('button', { name: '👤' }).getAttribute('title')).toBe(
      'Перейти к артисту',
    );
  });

  it('marks a checked release that is missing', () => {
    render(
      <LabelReleaseCard
        release={release}
        owned={new Set()}
        checked={new Set([key])}
        resolvedCover=""
        onVisible={() => () => {}}
        onOpen={() => {}}
        onOpenArtist={() => {}}
      />,
    );
    expect(screen.getByText('Отсутствует')).toBeTruthy();
  });
});

describe('the label catalog', () => {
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
  const en = flat(enCatalog.label);
  const ruFlat = flat(ruCatalog.label);

  it('has every English key in Russian too', () => {
    const stems = (keys: string[]) =>
      new Set(keys.map((key) => key.replace(/_(one|few|many|other)$/, '')));
    const ruStems = stems(Object.keys(ruFlat));
    for (const key of stems(Object.keys(en))) {
      expect(ruStems.has(key), key).toBe(true);
    }
  });

  it('actually translates the words', () => {
    const same = Object.entries(en)
      .filter(([key, value]) => {
        const ruKey = key in ruFlat ? key : `${key}_other`;
        const ruValue = ruFlat[ruKey];
        if (ruValue === undefined) return false;
        return ruValue === value && !value.includes('{{');
      })
      .map(([key]) => key);
    expect(same).toEqual([]);
  });

  it('keeps both plural families in Russian', () => {
    for (const base of ['hero.metaReleases', 'hero.metaArtists']) {
      for (const form of ['one', 'few', 'many', 'other']) {
        expect(typeof ruFlat[`${base}_${form}`], `${base}_${form}`).toBe('string');
      }
      for (const form of ['one', 'other']) {
        expect(typeof en[`${base}_${form}`], `${base}_${form}`).toBe('string');
      }
    }
  });

  it('loads the Russian copy from the catalog', () => {
    expect(ru.page.back).toBe('← Назад');
    expect(ru.hero.eyebrow).toBe('Лейбл звукозаписи');
    expect(ru.catalog.filterOwned).toBe('В библиотеке');
    expect(ru.release.owned).toBe('✓ В библиотеке');
    expect(ru.watch.fullBacklog).toBe('Весь архив');
  });
});
