// The Settings page's part two (Library, Discovery and People) in another
// language: the tab labels and their pills, the option tables, the heading the
// search lands on, the plural families and the catalogs themselves.

import { describe, expect, it, vi } from 'vitest';

type Tree = Record<string, unknown>;

// a page has the language it was opened in
await vi.hoisted(async () => {
  const mergeIn = (into: Tree, from: Tree): Tree => {
    for (const [key, value] of Object.entries(from)) {
      const here = into[key];
      if (
        value &&
        typeof value === 'object' &&
        !Array.isArray(value) &&
        here &&
        typeof here === 'object' &&
        !Array.isArray(here)
      ) {
        mergeIn(here as Tree, value as Tree);
      } else {
        into[key] = value;
      }
    }
    return into;
  };
  const [common, nav, ui, page, library, discovery, people, shared] = (
    await Promise.all([
      import('@/i18n/locales/ru/common.json'),
      import('@/i18n/locales/ru/nav.json'),
      import('@/i18n/locales/ru/ui.json'),
      import('@/i18n/locales/ru/settings.page.json'),
      import('@/i18n/locales/ru/settings.library.json'),
      import('@/i18n/locales/ru/settings.discovery.json'),
      import('@/i18n/locales/ru/settings.people.json'),
      import('@/i18n/locales/ru/settings.common.json'),
    ])
  ).map((mod) => mod.default as Tree);
  const resources: Tree = {};
  for (const catalog of [common, nav, ui]) mergeIn(resources, catalog);
  const settings: Tree = (resources.settings ??= {}) as Tree;
  for (const catalog of [page, library, discovery, people, shared]) {
    for (const [area, tree] of Object.entries((catalog.settings ?? {}) as Tree)) {
      mergeIn((settings[area] ??= {}) as Tree, tree as Tree);
    }
  }
  Object.assign(window, {
    __I18N__: { language: 'ru', languages: ['en', 'ru'], resources },
  });
});

import { i18next, t as i18nT } from '@/i18n';
import enDiscovery from '@/i18n/locales/en/settings.discovery.json';
import enLibrary from '@/i18n/locales/en/settings.library.json';
import enPeople from '@/i18n/locales/en/settings.people.json';
import ruDiscovery from '@/i18n/locales/ru/settings.discovery.json';
import ruLibrary from '@/i18n/locales/ru/settings.library.json';
import ruPeople from '@/i18n/locales/ru/settings.people.json';

import { TABS } from './nav';
import { findAnchor } from './search-entries';
import { ABOUT } from './tabs/about';
import { LOOKBACK_PERIODS, POOL_KEEP_DAYS, SYNC_MODES, poolKeepChoices } from './tabs/discovery';
import { listWords, numberWord } from './tabs/people/model';

describe('the library, discovery and people tabs speak Russian', () => {
  it('names the tabs, their subtitles and their pills', () => {
    const library = TABS.find((tab) => tab.key === 'library')!;
    expect(library.label).toBe('Библиотека');
    expect(library.title).toBe('Библиотека');
    expect(library.sub).toContain('Где лежат ваши файлы');
    expect(library.views.map((view) => view.label)).toEqual([
      'Папки',
      'Именование',
      'Теги и обложки',
      'Импорт и файлы',
      'Субтитры',
      'Эмуляция и BIOS',
    ]);

    const discovery = TABS.find((tab) => tab.key === 'discovery')!;
    expect(discovery.label).toBe('Находки');
    expect(discovery.views.map((view) => view.label)).toEqual([
      'Рекомендации',
      'Плейлисты',
      'Списки импорта',
    ]);

    const people = TABS.find((tab) => tab.key === 'people')!;
    expect(people.label).toBe('Пользователи');
    expect(people.sub).toContain('Кто пользуется SoulSync');
  });

  it('says what each pill is for, in Russian', () => {
    expect(ABOUT['library/folders/music']).toBe(
      'Куда попадают загрузки музыки и где живёт ваша библиотека.',
    );
    expect(ABOUT['discovery/playlists']).toBe(
      'Как плейлисты синхронизируются с вашим сервером и файлы M3U.',
    );
  });

  it('lists the discovery options in Russian', () => {
    expect(SYNC_MODES.map((mode) => mode.label)).toEqual(['Заменить', 'Сверять', 'Дополнять']);
    expect(SYNC_MODES[1].say).toContain('Правит плейлист на месте');
    expect(LOOKBACK_PERIODS.map((period) => period.label)).toEqual([
      'Последние 7 дней',
      'Последние 30 дней (по умолчанию)',
      'Последние 90 дней',
      'Последние 6 месяцев',
      'Вся дискография',
    ]);
    expect(POOL_KEEP_DAYS[0].label).toBe('30 дней');
    // a day count set by hand is not in the list: it joins it, inflected
    const custom = poolKeepChoices(45).find((choice) => choice.value === '45');
    expect(custom?.label).toBe('45 дней');
  });

  it('speaks Russian in the people helpers', () => {
    expect(numberWord(2)).toBe('два');
    expect(numberWord(2, true)).toBe('Два');
    expect(listWords(['кино', 'музыка'])).toBe('кино и музыка');
  });

  it('lands the search on a translated heading', () => {
    document.body.innerHTML = '<div id="settings-page"><h3>Статистика прослушиваний</h3></div>';
    const found = findAnchor({
      heading: 'Listening stats',
      key: 'settings.page.headings.listeningStats',
    });
    expect(found?.tagName).toBe('H3');
    document.body.innerHTML = '';
  });

  it('counts in Russian', () => {
    const ago = (count: number) =>
      i18nT('settings.people.model.agoDays', {
        count,
        defaultValue: '{{count}} days ago',
      });
    expect(ago(1)).toBe('1 день назад');
    expect(ago(2)).toBe('2 дня назад');
    expect(ago(5)).toBe('5 дней назад');

    const systems = (count: number) =>
      i18nT('settings.common.games.lib.datSystemsLoaded', {
        count,
        defaultValue: '{{count}} systems loaded',
      });
    expect(systems(2)).toBe('2 системы загружены');
    expect(systems(5)).toBe('5 систем загружено');
  });

  it('reads the option getters in the language of the moment, not of the import', async () => {
    expect(SYNC_MODES[0].label).toBe('Заменить');
    // no English bundle is loaded in this page, so the call's default answers
    await i18next.changeLanguage('en');
    expect(SYNC_MODES[0].label).toBe('Replace');
    await i18next.changeLanguage('ru');
    expect(SYNC_MODES[0].label).toBe('Заменить');
  });
});

describe('the part two catalogs', () => {
  const flat = (node: unknown, prefix = ''): Record<string, string> => {
    const out: Record<string, string> = {};
    if (!node || typeof node !== 'object') return out;
    for (const [key, value] of Object.entries(node as Record<string, unknown>)) {
      const path = prefix ? `${prefix}.${key}` : key;
      if (value && typeof value === 'object') {
        Object.assign(out, flat(value, path));
      } else {
        out[path] = String(value);
      }
    }
    return out;
  };
  const parts: Array<[string, unknown, unknown]> = [
    ['settings.library', enLibrary, ruLibrary],
    ['settings.discovery', enDiscovery, ruDiscovery],
    ['settings.people', enPeople, ruPeople],
  ];

  it('has every English key in Russian too', () => {
    const stem = (key: string) => key.replace(/_(one|few|many|other)$/, '');
    for (const [name, enTree, ruTree] of parts) {
      const en = flat(enTree);
      const ru = flat(ruTree);
      const ruStems = new Set(Object.keys(ru).map(stem));
      for (const key of Object.keys(en).map(stem)) {
        expect(ruStems.has(key), `${name}: ${key}`).toBe(true);
      }
    }
  });

  it('keeps the four Russian plural forms beside each English pair', () => {
    for (const [name, enTree, ruTree] of parts) {
      const en = flat(enTree);
      const ru = flat(ruTree);
      const bases = new Set(
        Object.keys(en)
          .filter((key) => key.endsWith('_one'))
          .map((key) => key.slice(0, -'_one'.length)),
      );
      for (const base of bases) {
        for (const form of ['_one', '_few', '_many', '_other']) {
          expect(typeof ru[base + form], `${name}: ${base}${form}`).toBe('string');
        }
      }
    }
  });

  it('keeps the placeholders of both languages the same', () => {
    const holes = (text: string) =>
      [...text.matchAll(/\{\{\s*(\w+)\s*\}\}/g)].map((m) => m[1]).sort();
    for (const [name, enTree, ruTree] of parts) {
      const en = flat(enTree);
      const ru = flat(ruTree);
      for (const [key, value] of Object.entries(en)) {
        const ruValue = ru[key] ?? ru[`${key}_other`];
        if (ruValue === undefined) continue;
        expect(holes(ruValue), `${name}: ${key}`).toEqual(holes(value));
      }
    }
  });

  it('actually translates the words (only brands and units stay the same)', () => {
    // values that are technical tokens, brands or placeholders only
    const neutral = new Set([
      'Docker:',
      'PIN',
      'Plex',
      'Jellyfin',
      'Navidrome',
      'Emby',
      'Soulseek',
      'Usenet',
      'EXT.to',
      'YouTube',
      '4K',
      'IGDB',
      '{{head}}, {{last}}{{pending}}.',
      ' ({{message}})',
      '{{count}} {{word}}',
      ' ({{reasons}})',
      '{{label}} {{amount}}',
      '{{label}} {{amount}} {{period}}',
    ]);
    // a lowercase word nobody would leave untranslated; names keep a capital
    const wordy = (value: string) =>
      /[a-z]{4,}/.test(value.replace(/\{\{\s*\w+\s*\}\}/g, '').replace(/\b[A-Z][a-z]+/g, ''));
    const untranslated: string[] = [];
    for (const [name, enTree, ruTree] of parts) {
      const en = flat(enTree);
      const ru = flat(ruTree);
      for (const [key, value] of Object.entries(en)) {
        if (neutral.has(value) || value.includes('{{')) continue;
        const ruValue = ru[key] ?? ru[`${key}_other`];
        if (ruValue === undefined) continue;
        if (ruValue === value && wordy(value)) untranslated.push(`${name}: ${key}`);
      }
    }
    expect(untranslated).toEqual([]);
  });
});
