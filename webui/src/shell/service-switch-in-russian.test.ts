// The Active Sources (quick-switch) modal in Russian: title, tabs, the hero
// line and the three panels (metadata, server, download chain), the plural
// on the chain length, and the catalog parity.

import { HttpResponse, http } from 'msw';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { server } from '@/test/msw';

const ru = await vi.hoisted(async () => {
  const words = (await import('@/i18n/locales/ru/serviceSwitch.json')).default;
  const common = (await import('@/i18n/locales/ru/common.json')).default;
  Object.assign(window, {
    __I18N__: { language: 'ru', languages: ['en', 'ru'], resources: { ...common, ...words } },
  });
  return words.serviceSwitch;
});

import { t as i18nT } from '@/i18n';
import enCatalog from '@/i18n/locales/en/serviceSwitch.json';
import ruCatalog from '@/i18n/locales/ru/serviceSwitch.json';

import {
  closeServiceSwitchModal,
  openServiceSwitchModal,
  switchServiceSwitchTab,
} from './service-switch';

const settle = () => new Promise((r) => setTimeout(r, 20));

const ACTIVE = {
  success: true,
  editable: true,
  metadata: {
    active: 'deezer',
    options: [
      { id: 'spotify', available: true },
      { id: 'deezer', available: true },
    ],
  },
  server: {
    active: 'navidrome',
    options: [
      { id: 'navidrome', available: true },
      { id: 'plex', available: true },
    ],
  },
  download: {
    mode: 'hybrid',
    chain: [
      { id: 'soulseek', ready: true },
      { id: 'tidal', ready: false },
    ],
  },
};

const text = (sel: string) => document.querySelector(sel)?.textContent ?? '';

beforeEach(() => {
  document.body.innerHTML = '';
  delete (window as unknown as { _lastStatusPayload?: unknown })._lastStatusPayload;
  server.use(http.get('/api/profiles/me/active-sources', () => HttpResponse.json(ACTIVE)));
});

afterEach(() => {
  closeServiceSwitchModal();
  server.resetHandlers();
  document.body.innerHTML = '';
});

describe('the Active Sources modal speaks Russian', () => {
  it('names the window, the tabs and the metadata panel', async () => {
    openServiceSwitchModal('metadata');
    await settle();

    expect(text('.ss-topbar-title')).toBe('Активные источники');
    expect(text('#ss-topbar-sub')).toBe(ru.sub);
    expect(document.querySelector('.ss-modal')?.getAttribute('aria-label')).toBe(
      'Активные источники',
    );
    expect(text('.ss-icon-btn--close')).toBe('×');
    expect(document.querySelector('.ss-icon-btn--close')?.getAttribute('title')).toBe('Закрыть');

    expect([...document.querySelectorAll('.ss-tab-cat')].map((b) => b.textContent)).toEqual([
      'Метаданные',
      'Сервер',
      'Загрузка',
    ]);
    expect(text('.ss-hero-eyebrow')).toBe('Активный источник метаданных');
    expect(text('.ss-hero-pill')).toBe('Активен');
    expect(text('.ss-hero-sub')).toBe('Откуда берутся артисты, альбомы и треки.');
    expect(text('.ss-section-title')).toBe('Выберите источник');
  });

  it('draws the server panel in Russian', async () => {
    openServiceSwitchModal('server');
    await settle();

    expect(text('.ss-hero-eyebrow')).toBe('Активный медиасервер');
    expect(text('.ss-hero-pill')).toBe('Проверка');
    expect([...document.querySelectorAll('.ss-fact-k')].map((b) => b.textContent)).toEqual([
      'Состояние',
      'Также настроены',
    ]);
    expect(text('.ss-facts')).toContain('Ждём следующей проверки состояния');
    expect(text('.ss-facts')).toContain('Plex');
    expect(text('.ss-foot-note')).toBe(ru.server.switchNote);
    expect(text('.ss-cta')).toContain('Изменить в Настройках');
  });

  it('draws the download panel and the chain in Russian', async () => {
    openServiceSwitchModal('download');
    await settle();

    expect(text('.ss-tab.active .ss-tab-cur')).toBe('Гибрид');
    expect(text('.ss-hero-eyebrow')).toBe('Активный источник загрузки');
    expect(text('.ss-hero-pill')).toBe('2 источника');
    expect(text('.ss-hero-sub')).toBe(ru.download.triedTopDown);
    expect(text('.ss-section-title')).toBe('Цепочка загрузки');
    expect([...document.querySelectorAll('.ss-chip')].map((b) => b.textContent)).toEqual([
      'Готов',
      'Нужна настройка',
    ]);
    expect(text('.ss-foot-note')).toBe(ru.download.chainNote);
    expect(text('.ss-cta')).toContain('Настроить в Настройках');
  });

  it('bends the chain length: one, two, five', async () => {
    const at = (n: number) =>
      i18nT('serviceSwitch.download.sources', {
        count: n,
        defaultValue_one: '{{count}} source',
        defaultValue_other: '{{count}} sources',
      });
    expect(at(1)).toBe('1 источник');
    expect(at(2)).toBe('2 источника');
    expect(at(5)).toBe('5 источников');
  });

  it('switches the rail and the panel when the tab changes', async () => {
    openServiceSwitchModal('metadata');
    await settle();
    switchServiceSwitchTab('download');
    await settle();
    expect(text('.ss-hero-eyebrow')).toBe('Активный источник загрузки');
  });
});

describe('the serviceSwitch catalog', () => {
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
  const en = flat(enCatalog.serviceSwitch);
  const ruFlat = flat(ruCatalog.serviceSwitch);

  it('has every English key in Russian too', () => {
    const stems = (keys: string[]) =>
      new Set(keys.map((key) => key.replace(/_(one|few|many|other)$/, '')));
    const ruStems = stems(Object.keys(ruFlat));
    for (const key of stems(Object.keys(en))) {
      expect(ruStems.has(key), key).toBe(true);
    }
  });
});
