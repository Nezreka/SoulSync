// The feature picker in Russian: the window, the server section, the always-on
// chips, and that the choice still goes to the server as a feature id.

import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

// the page has the language it was opened in
await vi.hoisted(async () => {
  const page = (await import('@/i18n/locales/ru/customize.json')).default;
  const common = (await import('@/i18n/locales/ru/common.json')).default;
  Object.assign(window, {
    __I18N__: { language: 'ru', languages: ['en', 'ru'], resources: { ...common, ...page } },
  });
  return page.customize;
});

import enCatalog from '@/i18n/locales/en/customize.json';
import ruCatalog from '@/i18n/locales/ru/customize.json';
import { installFeatures } from '@/shell/features';
import { HttpResponse, http, server } from '@/test/msw';

import { FeaturePicker } from './feature-picker';

const FEATURES = [
  { id: 'discover', label: 'Discover', desc: 'Picks.', group: 'music', pages: ['discover'] },
  { id: 'podcasts', label: 'Podcasts', desc: 'Shows.', group: 'more', pages: ['podcasts'] },
];

function payload(off: string[] = []) {
  return {
    success: true,
    features: FEATURES,
    groups: [
      { id: 'music', label: 'Music' },
      { id: 'more', label: 'More than music' },
    ],
    presets: [{ id: 'full', label: 'Everything', desc: 'All of it.', off: [] }],
    off,
    preset: 'custom',
    hidden_pages: FEATURES.filter((f) => off.includes(f.id)).flatMap((f) => f.pages),
    background: {
      music: { paused: false, everyone_hid: false, off: false, others: 0 },
      podcasts: { paused: false, everyone_hid: false, off: false, others: 0 },
    },
    music_only: { on: false, fixed: false, others: 0 },
  };
}

let posts: unknown[] = [];

beforeEach(() => {
  posts = [];
  localStorage.clear();
  document.body.innerHTML =
    '<nav class="sidebar-nav"><a class="nav-button" data-page="podcasts"></a></nav>';
  server.use(
    http.get('*/api/profiles/me/features', () => HttpResponse.json(payload())),
    http.post('*/api/profiles/me/features', async ({ request }) => {
      const body = (await request.json()) as { off?: string[] };
      posts.push(body);
      return HttpResponse.json(payload(body.off ?? []));
    }),
  );
  installFeatures();
  return window.SoulSyncFeatures?.load().then(() => undefined);
});

describe('the feature picker speaks Russian', () => {
  it('draws the window in Russian and sends the feature id, not the label', async () => {
    render(<FeaturePicker />);
    await act(async () => window.openFeaturePicker?.());
    expect(await screen.findByText('Настройте SoulSync под себя')).toBeInTheDocument();
    expect(
      screen.getByText(
        'Показывайте только то, что вам нужно. Скрытое возвращается одним переключателем.',
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Закрыть' })).toBeInTheDocument();

    const server = screen.getByRole('region', { name: 'Для всего сервера' });
    expect(within(server).getByText('Музыка')).toBeInTheDocument();
    expect(within(server).getByText('Подкасты')).toBeInTheDocument();

    expect(screen.getByText('Всегда на месте')).toBeInTheDocument();
    expect(screen.getByText('Список желаний')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Сбросить по умолчанию' })).toBeInTheDocument();
    // the payload's words are drawn as they arrive; the server relabels them
    // in the request's language (core/ui_features_i18n.py), the stub is English
    expect(screen.getByRole('radio', { name: /Everything/ })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('switch', { name: 'Discover' }));
    await waitFor(() => expect(posts).toEqual([{ off: ['discover'] }]));
  });
});

describe('the customize catalog', () => {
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
  const en = flat(enCatalog.customize);
  const ru = flat(ruCatalog.customize);

  it('has every English key in Russian too', () => {
    const stems = (keys: string[]) =>
      new Set(keys.map((key) => key.replace(/_(one|few|many|other)$/, '')));
    const ruStems = stems(Object.keys(ru));
    for (const key of stems(Object.keys(en))) {
      expect(ruStems.has(key), key).toBe(true);
    }
  });
});
