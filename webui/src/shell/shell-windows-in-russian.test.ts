// The shell windows (My Account, the track detail card, the game host panel,
// library switch, the router's error screens…) and their catalogs in Russian:
// a handful of live lookups through i18next plus the catalog invariants the
// whole namespace is held to (every English stem has a Russian twin, every
// placeholder survives).

import { describe, expect, it, vi } from 'vitest';

await vi.hoisted(async () => {
  const words = (await import('@/i18n/locales/ru/shellWindows.json')).default;
  const common = (await import('@/i18n/locales/ru/common.json')).default;
  Object.assign(window, {
    __I18N__: { language: 'ru', languages: ['en', 'ru'], resources: { ...common, ...words } },
  });
});

import { t as i18nT } from '@/i18n';
import enCatalog from '@/i18n/locales/en/shellWindows.json';
import ruCatalog from '@/i18n/locales/ru/shellWindows.json';

type Tree = Record<string, unknown>;

const flat = (node: Tree, prefix = ''): Record<string, string> => {
  const out: Record<string, string> = {};
  for (const [key, value] of Object.entries(node)) {
    const path = prefix ? `${prefix}.${key}` : key;
    if (value && typeof value === 'object') {
      Object.assign(out, flat(value as Tree, path));
    } else {
      out[path] = String(value);
    }
  }
  return out;
};

const en = flat(enCatalog.shellWindows as Tree);
const ru = flat(ruCatalog.shellWindows as Tree);
const stem = (key: string) => key.replace(/_(one|few|many|other)$/, '');
const placeholders = (text: string) => [...text.matchAll(/\{\{(\w+)\}\}/g)].map((m) => m[1]).sort();

describe('the shell windows speak Russian', () => {
  it('titles and lines read in Russian', () => {
    expect(i18nT('shellWindows.myAccount.title', { defaultValue: 'My Account' })).toBe(
      'Мой аккаунт',
    );
    expect(i18nT('shellWindows.myAccount.loading', { defaultValue: 'x' })).toBe(
      'Загрузка вашего аккаунта…',
    );
    expect(i18nT('shellWindows.apiKeys.title', { defaultValue: 'x' })).toBe('API-ключи');
    expect(i18nT('shellWindows.gamesStatus.gameHost', { defaultValue: 'x' })).toBe('Игровой хост');
    expect(i18nT('shellWindows.librarySwitch.chooseLibrary', { defaultValue: 'x' })).toBe(
      'Выберите библиотеку',
    );
    expect(i18nT('shellWindows.features.offerTitle', { defaultValue: 'x' })).toBe(
      'Используете только часть SoulSync?',
    );
    expect(i18nT('shellWindows.router.errorTitle', { defaultValue: 'x' })).toBe(
      'Что-то пошло не так',
    );
  });

  it('bends the library size: one, two, five', () => {
    const at = (n: number) =>
      i18nT('shellWindows.librarySwitch.files', {
        count: n,
        formatted: n,
        defaultValue_one: '{{formatted}} file',
        defaultValue_other: '{{formatted}} files',
      });
    expect(at(1)).toBe('1 файл');
    expect(at(2)).toBe('2 файла');
    expect(at(5)).toBe('5 файлов');
  });

  it('fills the placeholders', () => {
    expect(
      i18nT('shellWindows.discography.noReleases', {
        artist: 'Depeche Mode',
        defaultValue: 'x',
      }),
    ).toBe('У исполнителя "Depeche Mode" нет релизов');
    expect(
      i18nT('shellWindows.librarySwitch.foot', {
        name: 'Music',
        defaultValue: 'x',
      }),
    ).toContain('<strong>Music</strong>');
  });
});

describe('the shellWindows catalog', () => {
  it('has every English stem in Russian too', () => {
    const ruStems = new Set(Object.keys(ru).map(stem));
    for (const key of new Set(Object.keys(en).map(stem))) {
      expect(ruStems.has(key), key).toBe(true);
    }
  });

  it('keeps every placeholder of the English line', () => {
    for (const [key, value] of Object.entries(en)) {
      const twin = ru[key] ?? ru[`${stem(key)}_few`] ?? ru[`${stem(key)}_other`];
      expect(twin, key).toBeTruthy();
      expect(placeholders(twin ?? ''), key).toEqual(placeholders(value));
    }
  });

  it('gives every Russian plural stem all four forms', () => {
    for (const base of new Set(Object.keys(ru).map(stem))) {
      const enHas = Object.keys(en).some((k) => stem(k) === base && k !== base);
      if (!enHas) continue;
      for (const suffix of ['_one', '_few', '_many', '_other']) {
        expect(ru[`${base}${suffix}`], `${base}${suffix}`).toBeTruthy();
      }
    }
  });
});
