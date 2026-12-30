// The Settings page's part one (Connections, Downloads, Quality and the page
// frame) in another language: the tab labels and their pills, the help search
// entries, the heading the search lands on, the plural families and the
// catalogs themselves.

import { fireEvent, render, screen } from '@testing-library/react';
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
  const [common, nav, ui, page, connections, downloads, quality, shared] = (
    await Promise.all([
      import('@/i18n/locales/ru/common.json'),
      import('@/i18n/locales/ru/nav.json'),
      import('@/i18n/locales/ru/ui.json'),
      import('@/i18n/locales/ru/settings.page.json'),
      import('@/i18n/locales/ru/settings.connections.json'),
      import('@/i18n/locales/ru/settings.downloads.json'),
      import('@/i18n/locales/ru/settings.quality.json'),
      import('@/i18n/locales/ru/settings.common.json'),
    ])
  ).map((mod) => mod.default as Tree);
  const resources: Tree = {};
  for (const catalog of [common, nav, ui]) mergeIn(resources, catalog);
  const settings: Tree = (resources.settings ??= {}) as Tree;
  for (const catalog of [page, connections, downloads, quality, shared]) {
    for (const [area, tree] of Object.entries((catalog.settings ?? {}) as Tree)) {
      mergeIn((settings[area] ??= {}) as Tree, tree as Tree);
    }
  }
  Object.assign(window, {
    __I18N__: { language: 'ru', languages: ['en', 'ru'], resources },
  });
});

import { i18next, t as i18nT } from '@/i18n';
import enShared from '@/i18n/locales/en/settings.common.json';
import enConnections from '@/i18n/locales/en/settings.connections.json';
import enDownloads from '@/i18n/locales/en/settings.downloads.json';
import enPage from '@/i18n/locales/en/settings.page.json';
import enQuality from '@/i18n/locales/en/settings.quality.json';
import ruShared from '@/i18n/locales/ru/settings.common.json';
import ruConnections from '@/i18n/locales/ru/settings.connections.json';
import ruDownloads from '@/i18n/locales/ru/settings.downloads.json';
import ruPage from '@/i18n/locales/ru/settings.page.json';
import ruQuality from '@/i18n/locales/ru/settings.quality.json';

import { TABS } from './nav';
import { SETTINGS_ENTRIES, findAnchor, tabTitle } from './search-entries';
import { SettingsSearch } from './shell/search';
import { ABOUT } from './tabs/about';

describe('the settings tabs speak Russian', () => {
  it('names the tabs, their subtitles and their pills', () => {
    const connections = TABS.find((tab) => tab.key === 'connections')!;
    expect(connections.label).toBe('Подключения');
    expect(connections.title).toBe('Подключения');
    expect(connections.sub).toContain('Ваш медиа-сервер');
    expect(connections.views.map((view) => view.label)).toContain('Серверы и службы');

    const downloads = TABS.find((tab) => tab.key === 'downloads')!;
    expect(downloads.label).toBe('Загрузки');
    expect(downloads.views.map((view) => view.label)).toContain('Источники');

    const quality = TABS.find((tab) => tab.key === 'quality')!;
    expect(quality.label).toBe('Качество');
    expect(quality.views.map((view) => view.label)).toContain('Музыка');
  });

  it('names the tab the shell shows above the page', () => {
    expect(tabTitle('connections')).toBe('Подключения');
    expect(tabTitle('downloads')).toBe('Загрузки');
    expect(tabTitle('quality')).toBe('Качество');
  });

  it('says what each pill is for, in Russian', () => {
    expect(ABOUT['connections/services']).toBe(
      'Выберите источник метаданных и проверьте каждое подключение.',
    );
    expect(ABOUT['downloads/policies']).toBe(
      'Правила повторов, зависаний, целей раздачи и очистки после импорта.',
    );
  });

  it('lists the help search entries in Russian', () => {
    const url = SETTINGS_ENTRIES.find((entry) => entry.id === 'setting:connections:plex-url:music');
    expect(url?.label).toBe('URL сервера Plex');
    const media = SETTINGS_ENTRIES.find(
      (entry) => entry.id === 'setting:connections:server-connections:music',
    );
    expect(media?.label).toBe('Медиасервер');
    expect(media?.hint).toBe('Plex, Jellyfin, Navidrome или ничего');
  });

  it('lands the search on a translated heading', () => {
    document.body.innerHTML = '<div id="settings-page"><h3>Подключения к серверам</h3></div>';
    const found = findAnchor({
      heading: 'Server connections',
      key: 'settings.page.headings.serverConnections',
    });
    expect(found?.tagName).toBe('H3');
  });

  it('finds the Russian labels while typing', () => {
    render(<SettingsSearch side="music" />);
    const box = screen.getByRole('combobox', { name: 'Поиск настроек' });
    expect(box).toHaveProperty('placeholder', 'Поиск по всем настройкам');
    fireEvent.focus(box);
    fireEvent.change(box, { target: { value: 'Plex' } });
    const hits = screen.getAllByRole('option');
    expect(hits.some((hit) => hit.textContent?.includes('URL сервера Plex'))).toBe(true);
  });

  it('counts in Russian', () => {
    const say = (count: number) =>
      i18nT('settings.connections.metasync.chartsThreshold', {
        count,
        defaultValue: 'An album charts once {{count}} installs report it in a week.',
      });
    expect(say(1)).toContain('1 установка');
    expect(say(2)).toContain('2 установки');
    expect(say(5)).toContain('5 установок');

    expect(
      i18nT('settings.common.games.coresInstalled', {
        count: 5,
        defaultValue: '{{count}} cores installed.',
      }),
    ).toBe('Установлено 5 ядер.');
  });

  it('reads the entry getters in the language of the moment, not of the import', async () => {
    const entry = SETTINGS_ENTRIES.find((e) => e.id === 'setting:connections:plex-url:music')!;
    expect(entry.label).toBe('URL сервера Plex');
    // no English bundle is loaded in this page, so the call's default answers
    await i18next.changeLanguage('en');
    expect(entry.label).toBe('Plex server URL');
    await i18next.changeLanguage('ru');
    expect(entry.label).toBe('URL сервера Plex');
  });
});

describe('the settings catalogs', () => {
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
    ['settings.page', enPage, ruPage],
    ['settings.connections', enConnections, ruConnections],
    ['settings.downloads', enDownloads, ruDownloads],
    ['settings.quality', enQuality, ruQuality],
    ['settings.common', enShared, ruShared],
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
      'usenet',
      'Usenet',
      'Stable',
      'Cookies',
      'JioSaavn, Bandcamp',
      'ListenBrainz',
      'OpenSubtitles',
      'qBittorrent, Transmission, Deluge',
      'slskd',
      'SoundCloud',
      'Remux · 1080p',
      'Remux · 4K',
      'Hyperpop -> Pop\nPhonk -> Hip Hop',
      'Trakt Client ID',
      'Genius API Clients',
      'Music Assistant',
      'Plex Watchlist',
      'YouTube: SponsorBlock',
      'Personal Media Shows',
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
