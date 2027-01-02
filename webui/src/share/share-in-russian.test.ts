// The share pages (a shared playlist link, the listening party room, the
// host's library) in Russian: live lookups through i18next plus the catalog
// invariants (every key, every placeholder).

import { describe, expect, it, vi } from 'vitest';

await vi.hoisted(async () => {
  const words = (await import('@/i18n/locales/ru/share.json')).default;
  const common = (await import('@/i18n/locales/ru/common.json')).default;
  Object.assign(window, {
    __I18N__: { language: 'ru', languages: ['en', 'ru'], resources: { ...common, ...words } },
  });
});

import { t as i18nT } from '@/i18n';
import enCatalog from '@/i18n/locales/en/share.json';
import ruCatalog from '@/i18n/locales/ru/share.json';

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

const en = flat(enCatalog.share as Tree);
const ru = flat(ruCatalog.share as Tree);
const placeholders = (text: string) => [...text.matchAll(/\{\{(\w+)\}\}/g)].map((m) => m[1]).sort();

describe('the share pages speak Russian', () => {
  it('reads the buttons and the room in Russian', () => {
    expect(i18nT('share.page.play', { defaultValue: 'Play' })).toBe('Воспроизвести');
    expect(i18nT('share.page.join', { defaultValue: 'Join' })).toBe('Присоединиться');
    expect(i18nT('share.page.download', { defaultValue: 'Download' })).toBe('Скачать');
    expect(i18nT('share.party.suggest', { defaultValue: 'x' })).toBe('Предложить');
    expect(i18nT('share.party.roomLabel', { defaultValue: 'x' })).toBe('Комната');
    expect(i18nT('share.host.artistsLabel', { defaultValue: 'x' })).toBe('Исполнители');
  });

  it('says what went wrong in Russian', () => {
    expect(i18nT('share.api.offline', { defaultValue: 'x' })).toBe(
      'Сейчас не удаётся связаться с сервером. Попробуйте через минуту.',
    );
  });
});

describe('the share catalog', () => {
  it('has every English key in Russian too', () => {
    for (const key of Object.keys(en)) {
      expect(ru[key], key).toBeTruthy();
    }
    expect(Object.keys(ru).sort()).toEqual(Object.keys(en).sort());
  });

  it('keeps every placeholder and every leading or trailing space', () => {
    for (const [key, value] of Object.entries(en)) {
      const twin = ru[key] ?? '';
      expect(placeholders(twin), key).toEqual(placeholders(value));
      expect(twin.startsWith(' '), `${key}: leading space`).toBe(value.startsWith(' '));
      expect(twin.endsWith(' '), `${key}: trailing space`).toBe(value.endsWith(' '));
    }
  });
});
