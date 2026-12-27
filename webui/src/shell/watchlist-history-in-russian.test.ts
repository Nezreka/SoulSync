// Scan history in Russian: the modal header and the run counters bend their
// noun — «1 артист», «2 артиста», «5 артистов», «0 артистов».

import { HttpResponse, http } from 'msw';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { server } from '@/test/msw';

const ru = await vi.hoisted(async () => {
  const words = (await import('@/i18n/locales/ru/sync.json')).default;
  Object.assign(window, {
    __I18N__: { language: 'ru', languages: ['en', 'ru'], resources: words },
  });
  return words.sync;
});

import { openWatchlistHistoryModal } from './watchlist-history';

const settle = () => new Promise((r) => setTimeout(r, 20));

// the modal element is cached by the module, so it stays attached between tests

afterEach(() => {
  server.resetHandlers();
});

describe('scan history in russian', () => {
  it('names the modal in russian', async () => {
    server.use(
      http.get('/api/watchlist/scan/history', () => HttpResponse.json({ success: true, runs: [] })),
    );
    openWatchlistHistoryModal();
    await settle();
    expect(document.querySelector('.origin-modal-title')?.textContent).toBe(
      ru.origins.scanHistoryTitle,
    );
    expect(document.querySelector('.origin-modal-sub')?.textContent).toBe(
      'Каждое сканирование Списка просмотра и треки, добавленные в ваш Список желаний.',
    );
  });

  it('bends the artists counter of every run', async () => {
    server.use(
      http.get('/api/watchlist/scan/history', () =>
        HttpResponse.json({
          success: true,
          runs: [
            {
              run_id: 'r1',
              started_at: '2026-10-25T13:11:00Z',
              artists_scanned: 1,
              tracks_found: 0,
              tracks_added: 0,
            },
            {
              run_id: 'r2',
              started_at: '2026-10-24T12:57:00Z',
              artists_scanned: 2,
              tracks_found: 12,
              tracks_added: 12,
            },
            {
              run_id: 'r3',
              started_at: '2026-10-23T12:41:00Z',
              artists_scanned: 5,
              tracks_found: 0,
              tracks_added: 0,
            },
            {
              run_id: 'r4',
              started_at: '2026-10-22T12:24:00Z',
              artists_scanned: 19,
              tracks_found: 0,
              tracks_added: 0,
            },
          ],
        }),
      ),
    );
    openWatchlistHistoryModal();
    await settle();
    const labels = [...document.querySelectorAll('.wlh-run')].map(
      (run) => run.querySelector('.wlh-run-stat i')?.textContent,
    );
    expect(labels).toEqual(['артист', 'артиста', 'артистов', 'артистов']);
    expect(document.querySelectorAll('.wlh-run-stat')).toHaveLength(12);
  });
});
