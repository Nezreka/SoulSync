// The Activity drawer in Russian: the title, the job states, the controls and
// the confirm dialog, with the server's job data left as it came.

import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// the page has the language it was opened in
await vi.hoisted(async () => {
  const page = (await import('@/i18n/locales/ru/activity.json')).default;
  const common = (await import('@/i18n/locales/ru/common.json')).default;
  Object.assign(window, {
    __I18N__: { language: 'ru', languages: ['en', 'ru'], resources: { ...common, ...page } },
  });
  return page.activity;
});

import enCatalog from '@/i18n/locales/en/activity.json';
import ruCatalog from '@/i18n/locales/ru/activity.json';
import { HttpResponse, http, server } from '@/test/msw';

import type { ActivityJob, ActivityPayload } from './api';

import { JobsActivityHost, installJobsApi } from './host';

const NOW = Date.now() / 1000;

function job(over: Partial<ActivityJob> = {}): ActivityJob {
  return {
    key: 'games:abc',
    source: 'games',
    id: 'abc',
    type: 'Game indexing',
    title: 'Index Batocera',
    scope: 'Batocera',
    state: 'running',
    phase: 'Hashing SNES',
    started_at: NOW - 600,
    finished_at: null,
    elapsed_s: 600,
    progress: { done: 40, total: 100, unit: 'files' },
    summary: '',
    error: null,
    link: null,
    owner: null,
    controls: ['pause', 'cancel'],
    ...over,
  };
}

function payload(over: Partial<ActivityPayload> = {}): ActivityPayload {
  const active = over.active ?? [job()];
  const waiting = active.filter((a) => a.state === 'paused' || a.state === 'interrupted').length;
  return {
    success: true,
    running: active.length - waiting,
    waiting,
    active,
    sources: [{ key: 'games', label: 'Games' }],
    is_admin: true,
    days: 7,
    ...over,
  };
}

beforeEach(() => window.sessionStorage.clear());
afterEach(() => {
  delete window.SoulSyncJobs;
  Reflect.deleteProperty(window, 'showConfirmDialog');
  window.sessionStorage.clear();
});

describe('the Activity drawer speaks Russian', () => {
  it('names the drawer, the job state, the controls and the cancel dialog', async () => {
    server.use(
      http.get('*/api/jobs', ({ request }) => {
        const url = new URL(request.url);
        const body = payload();
        if (url.searchParams.get('history') === '0') {
          const { history: _drop, ...rest } = body;
          return HttpResponse.json(rest);
        }
        return HttpResponse.json({ history: [], ...body });
      }),
    );
    const confirm = vi.fn(
      async (_opts?: {
        title?: string;
        message?: string;
        confirmText?: string;
        cancelText?: string;
        destructive?: boolean;
      }) => false,
    );
    window.showConfirmDialog = confirm;
    installJobsApi();
    render(<JobsActivityHost />);
    act(() => window.SoulSyncJobs!.open());

    const dialog = await screen.findByRole('dialog', { name: 'Активность' });
    expect(within(dialog).getByRole('button', { name: 'Закрыть' })).toBeInTheDocument();
    const row = await within(dialog).findByText('Index Batocera');
    const item = row.closest('li')!;
    expect(within(item).getByText('Выполняется')).toBeInTheDocument();
    expect(within(item).getByText(/Начато/)).toBeInTheDocument();
    expect(within(item).getByText(/выполняется/)).toBeInTheDocument();
    expect(within(item).getByText(/40 из 100 files/)).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /Выполняются\s*1/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Обновить' })).toBeInTheDocument();

    fireEvent.click(within(item).getByRole('button', { name: 'Отменить' }));
    await waitFor(() => expect(confirm).toHaveBeenCalledTimes(1));
    expect(confirm.mock.calls[0][0]).toEqual(
      expect.objectContaining({
        title: 'Отменить эту задачу?',
        message:
          '«Index Batocera» остановится после текущего шага. Всё, что уже сделано, останется.',
        confirmText: 'Отменить задачу',
        cancelText: 'Оставить',
      }),
    );
  });

  it('shows the empty state in Russian', async () => {
    server.use(http.get('*/api/jobs', () => HttpResponse.json(payload({ active: [] }))));
    installJobsApi();
    render(<JobsActivityHost />);
    act(() => window.SoulSyncJobs!.open());
    expect(await screen.findByText('Ничего не выполняется')).toBeInTheDocument();
  });
});

describe('the activity catalog', () => {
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
  const en = flat(enCatalog.activity);
  const ru = flat(ruCatalog.activity);

  it('has every English key in Russian too', () => {
    const stems = (keys: string[]) =>
      new Set(keys.map((key) => key.replace(/_(one|few|many|other)$/, '')));
    const ruStems = stems(Object.keys(ru));
    for (const key of stems(Object.keys(en))) {
      expect(ruStems.has(key), key).toBe(true);
    }
  });
});
