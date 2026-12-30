// The Settings page's part three (Devices, Plugins, Appearance and System) in
// another language: the tab labels and their pills, the option tables, the
// headings the search lands on, the plural families and the catalogs themselves.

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
  const [common, nav, ui, page, devices, plugins, appearance, system, shared, server] = (
    await Promise.all([
      import('@/i18n/locales/ru/common.json'),
      import('@/i18n/locales/ru/nav.json'),
      import('@/i18n/locales/ru/ui.json'),
      import('@/i18n/locales/ru/settings.page.json'),
      import('@/i18n/locales/ru/settings.devices.json'),
      import('@/i18n/locales/ru/settings.plugins.json'),
      import('@/i18n/locales/ru/settings.appearance.json'),
      import('@/i18n/locales/ru/settings.system.json'),
      import('@/i18n/locales/ru/settings.common.json'),
      import('@/i18n/locales/ru/settings.server.json'),
    ])
  ).map((mod) => mod.default as Tree);
  const resources: Tree = {};
  for (const catalog of [common, nav, ui]) mergeIn(resources, catalog);
  const settings: Tree = (resources.settings ??= {}) as Tree;
  for (const catalog of [page, devices, plugins, appearance, system, shared, server]) {
    for (const [area, tree] of Object.entries((catalog.settings ?? {}) as Tree)) {
      mergeIn((settings[area] ??= {}) as Tree, tree as Tree);
    }
  }
  Object.assign(window, {
    __I18N__: { language: 'ru', languages: ['en', 'ru'], resources },
  });
});

import { i18next, t as i18nT } from '@/i18n';
import enAppearance from '@/i18n/locales/en/settings.appearance.json';
import enDevices from '@/i18n/locales/en/settings.devices.json';
import enPlugins from '@/i18n/locales/en/settings.plugins.json';
import enSystem from '@/i18n/locales/en/settings.system.json';
import ruAppearance from '@/i18n/locales/ru/settings.appearance.json';
import ruDevices from '@/i18n/locales/ru/settings.devices.json';
import ruPlugins from '@/i18n/locales/ru/settings.plugins.json';
import ruSystem from '@/i18n/locales/ru/settings.system.json';

import { TABS } from './nav';
import { findAnchor } from './search-entries';
import { ACCENT_PRESETS, VISUALIZERS } from './tabs/appearance';
import { COPY_SPEEDS, SPEEDS } from './tabs/devices/friend-share';
import { LOG_LEVELS } from './tabs/logs';
import { RETENTION } from './tabs/server-activity-settings';
import { WORK_MODES } from './tabs/system/background-work-card';
import { LOG_LEVEL_WORDS } from './tabs/system/words';

describe('the devices, plugins, appearance and system tabs speak Russian', () => {
  it('names the tabs, their subtitles and their pills', () => {
    const devices = TABS.find((tab) => tab.key === 'devices')!;
    expect(devices.label).toBe('Устройства');
    expect(devices.sub).toContain('Телефоны, телевизоры и музыкальные приложения');
    expect(devices.views.map((view) => view.label)).toEqual([
      'Сопряжённые устройства',
      'Доступ извне',
      'Музыкальные приложения',
      'Серверы друзей',
      'Обработчики',
    ]);

    const plugins = TABS.find((tab) => tab.key === 'plugins')!;
    expect(plugins.label).toBe('Плагины');
    expect(plugins.views.map((view) => view.label)).toEqual(['Все']);

    const appearance = TABS.find((tab) => tab.key === 'appearance')!;
    expect(appearance.label).toBe('Оформление');
    expect(appearance.sub).toContain('Акцентный цвет, эффекты');

    const system = TABS.find((tab) => tab.key === 'advanced')!;
    expect(system.label).toBe('Система');
    expect(system.views.map((view) => view.label)).toEqual(
      expect.arrayContaining(['Общие', 'Безопасность', 'Обслуживание', 'Логи', 'Задачи']),
    );
  });

  it('lists the devices option tables in Russian', () => {
    expect(SPEEDS.map(([, label]) => label)).toEqual([
      '3 Мбит/с (720p)',
      '8 Мбит/с (1080p)',
      '20 Мбит/с (1080p высокого качества)',
      '40 Мбит/с (4K)',
      'Без ограничения',
    ]);
    expect(COPY_SPEEDS.map(([, label]) => label)).toEqual([
      '5 Мбит/с',
      '10 Мбит/с',
      '20 Мбит/с',
      '40 Мбит/с',
      '80 Мбит/с',
      'Без ограничения',
    ]);
  });

  it('lists the appearance colours and visualizers in Russian', () => {
    expect(ACCENT_PRESETS.map((preset) => preset.label)).toEqual([
      'Зелёный Spotify',
      'Синий океан',
      'Фиолетовый',
      'Фиолетовый Боулдер',
      'Оранжевый закат',
      'Розовый',
      'Бирюзовый',
      'Свой цвет',
    ]);
    expect(VISUALIZERS.map((one) => one.label)).toEqual([
      'Столбики',
      'Волна',
      'Спектр',
      'Зеркало',
      'Эквалайзер',
      'Нет',
    ]);
  });

  it('lists the system option tables in Russian', () => {
    expect(WORK_MODES.map((mode) => mode.label)).toEqual([
      'Умно: уступает потокам',
      'Когда никто не слушает',
      'Только ночью (с 1 до 7 утра)',
      'Всегда',
    ]);
    expect(LOG_LEVELS.map((level) => level.label)).toEqual([
      'Все',
      'Отладка',
      'Информация',
      'Предупреждения',
      'Ошибки',
    ]);
    expect(LOG_LEVEL_WORDS.DEBUG.label).toBe('Отладка');
    expect(LOG_LEVEL_WORDS.WARNING.shows).toBe('только предупреждения и ошибки');
    expect(RETENTION.map((choice) => choice.label)).toEqual([
      'Всегда',
      '30 дней',
      '90 дней',
      '6 месяцев',
      '1 год',
      '2 года',
    ]);
    // the level codes and the values the server reads stay as they are
    expect(LOG_LEVELS.map((level) => level.level)).toEqual([
      '',
      'DEBUG',
      'INFO',
      'WARNING',
      'ERROR',
    ]);
    expect(RETENTION.map((choice) => choice.value)).toEqual([0, 30, 90, 180, 365, 730]);
  });

  it('speaks Russian in the task groups and their controls', () => {
    const group = (key: string) => i18nT(key, { defaultValue: 'x' });
    expect(group('settings.system.tasks.groups.downloads')).toBe('Загрузки');
    expect(group('settings.system.tasks.groups.enrichment')).toBe('Обогащение');
    expect(group('settings.system.tasks.groups.processes')).toBe('Процессы');
    // the server's control captions come from the same catalog
    expect(group('settings.server.tasks.controls.stop')).toBe('Остановить');
    expect(group('settings.server.tasks.controls.clearStuck')).toBe('Сбросить зависшее');
  });

  it('lands the search on a translated heading', () => {
    document.body.innerHTML = '<div id="settings-page"><h3>Вход</h3></div>';
    const found = findAnchor({ heading: 'Sign-in', key: 'settings.page.headings.signIn' });
    expect(found?.tagName).toBe('H3');

    document.body.innerHTML = '<div id="settings-page"><h3>Внешние сервисы</h3></div>';
    const services = findAnchor({
      heading: 'Outside services',
      key: 'settings.page.headings.outsideServices',
    });
    expect(services?.tagName).toBe('H3');
    document.body.innerHTML = '';
  });

  it('counts in Russian', () => {
    const devices = (count: number) =>
      i18nT('settings.devices.list.words.devices', {
        count,
        defaultValue_one: '{{count}} device',
        defaultValue_other: '{{count}} devices',
      });
    expect(devices(1)).toBe('1 устройство');
    expect(devices(2)).toBe('2 устройства');
    expect(devices(5)).toBe('5 устройств');

    const looks = (count: number) =>
      i18nT('settings.system.tasks.list.needLook', {
        count,
        defaultValue_one: ', {{count}} needs a look',
        defaultValue_other: ', {{count}} need a look',
      });
    expect(looks(1)).toBe(', требует внимания: 1');
    expect(looks(3)).toBe(', требуют внимания: 3');
  });

  it('reads the option getters in the language of the moment, not of the import', async () => {
    expect(ACCENT_PRESETS[0].label).toBe('Зелёный Spotify');
    // no English bundle is loaded in this page, so the call's default answers
    await i18next.changeLanguage('en');
    expect(ACCENT_PRESETS[0].label).toBe('Spotify Green');
    await i18next.changeLanguage('ru');
    expect(ACCENT_PRESETS[0].label).toBe('Зелёный Spotify');
    expect(LOG_LEVEL_WORDS.DEBUG.label).toBe('Отладка');
  });
});

describe('the part three catalogs', () => {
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
    ['settings.devices', enDevices, ruDevices],
    ['settings.plugins', enPlugins, ruPlugins],
    ['settings.appearance', enAppearance, ruAppearance],
    ['settings.system', enSystem, ruSystem],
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
      'PIN',
      'API',
      'URL',
      'Docker:',
      'GitHub',
      'Tailscale',
      'Mbps',
      'Lookup ID {{id}}',
      ' , ',
      '.',
      ' · v{{version}}',
      'Pocket ID: ',
      '{{what}}: {{error}}',
      '{{stage}}… {{percent}}%',
      'github.com/someone/their-plugin',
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
