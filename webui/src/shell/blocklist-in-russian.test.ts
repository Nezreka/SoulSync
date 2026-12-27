// The blocklist modal in Russian: tab labels, per-tab placeholders and empty
// lines, the block/unblock toasts, and the match tag title bending its count.

import { HttpResponse, http } from 'msw';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { server } from '@/test/msw';

const ru = await vi.hoisted(async () => {
  const words = (await import('@/i18n/locales/ru/blocklist.json')).default;
  Object.assign(window, {
    __I18N__: { language: 'ru', languages: ['en', 'ru'], resources: words },
  });
  return words.blocklist;
});

import {
  blockFromSearch,
  onBlocklistSearchInput,
  openBlocklistModal,
  switchBlocklistTab,
  unblockEntry,
} from './blocklist';

let toasts: string[] = [];

const settle = () => new Promise((r) => setTimeout(r, 20));

beforeEach(() => {
  document.body.innerHTML = '';
  toasts = [];
  window.showToast = (m: string) => {
    toasts.push(m);
  };
  window.escapeHtml = (text: unknown) => {
    const div = document.createElement('div');
    div.textContent = String(text ?? '');
    return div.innerHTML;
  };
  server.use(http.get('/api/blocklist', () => HttpResponse.json({ success: true, entries: [] })));
});

afterEach(() => {
  server.resetHandlers();
  delete window.showToast;
  delete window.escapeHtml;
  document.getElementById('blocklist-modal-overlay')?.remove();
});

describe('the blocklist modal in russian', () => {
  it('opens with russian title, tabs, placeholder and empty line', async () => {
    openBlocklistModal('artist');
    await settle();
    expect(document.querySelector('.blocklist-modal-title')?.textContent).toBe(ru.title);
    expect(document.querySelector('.blocklist-modal-sub')?.textContent).toContain(
      'Запретить скачивание артиста, альбома или трека',
    );
    expect([...document.querySelectorAll('.blocklist-tab')].map((b) => b.textContent)).toEqual([
      'Артисты',
      'Альбомы',
      'Треки',
    ]);
    expect(document.querySelector('.blocklist-current-label')?.textContent).toBe(
      'Сейчас заблокировано',
    );
    const input = document.getElementById('blocklist-search-input') as HTMLInputElement;
    expect(input.placeholder).toBe('Искать артистов для блокировки…');
    expect(document.getElementById('blocklist-current')!.textContent).toBe(
      'Пока нет заблокированных артистов.',
    );
  });

  it('names the placeholder and the empty line after the active tab', async () => {
    openBlocklistModal('artist');
    await settle();
    const input = document.getElementById('blocklist-search-input') as HTMLInputElement;
    switchBlocklistTab('album');
    await settle();
    expect(input.placeholder).toBe('Искать альбомы для блокировки…');
    expect(document.getElementById('blocklist-current')!.textContent).toBe(
      'Пока нет заблокированных альбомов.',
    );
    switchBlocklistTab('track');
    await settle();
    expect(input.placeholder).toBe('Искать треки для блокировки…');
    expect(document.getElementById('blocklist-current')!.textContent).toBe(
      'Пока нет заблокированных треков.',
    );
  });

  it('draws the search result with a russian block button', async () => {
    server.use(
      http.get('/api/blocklist/search', () =>
        HttpResponse.json({
          success: true,
          source: 'deezer',
          results: [{ id: 7, name: 'Кино', extra: 'Группа' }],
        }),
      ),
    );
    openBlocklistModal('artist');
    await settle();
    const input = document.getElementById('blocklist-search-input') as HTMLInputElement;
    input.value = 'кино';
    onBlocklistSearchInput();
    await new Promise((r) => setTimeout(r, 350));
    const button = document.querySelector('.blocklist-block-btn');
    expect(button?.textContent).toBe('Заблокировать');
  });

  it('says there are no matches in russian', async () => {
    server.use(
      http.get('/api/blocklist/search', () => HttpResponse.json({ success: true, results: [] })),
    );
    openBlocklistModal('artist');
    await settle();
    const input = document.getElementById('blocklist-search-input') as HTMLInputElement;
    input.value = 'нет такого';
    onBlocklistSearchInput();
    await new Promise((r) => setTimeout(r, 350));
    expect(document.getElementById('blocklist-search-results')!.textContent).toBe(
      'Ничего не найдено.',
    );
  });

  it('toasts a fresh ban in russian, by entity type', async () => {
    server.use(
      http.post('/api/blocklist', () => HttpResponse.json({ success: true })),
      http.get('/api/blocklist', () => HttpResponse.json({ success: true, entries: [] })),
    );
    openBlocklistModal('artist');
    await settle();
    await blockFromSearch(encodeURIComponent(JSON.stringify({ name: 'Кино', source_id: 1 })));
    switchBlocklistTab('album');
    await settle();
    await blockFromSearch(
      encodeURIComponent(JSON.stringify({ name: 'Группа крови', source_id: 2 })),
    );
    switchBlocklistTab('track');
    await settle();
    await blockFromSearch(encodeURIComponent(JSON.stringify({ name: 'Звезда', source_id: 3 })));
    expect(toasts).toContain('Артист заблокирован: Кино');
    expect(toasts).toContain('Альбом заблокирован: Группа крови');
    expect(toasts).toContain('Трек заблокирован: Звезда');
  });

  it('bends the match tag count and toasts an unblock in russian', async () => {
    server.use(
      http.get('/api/blocklist', () =>
        HttpResponse.json({
          success: true,
          entries: [
            { id: 1, name: 'Один', match_status: 'matched', spotify_id: 's1' },
            { id: 2, name: 'Два', match_status: 'matched', spotify_id: 's1', itunes_id: 'i1' },
          ],
        }),
      ),
      http.delete('/api/blocklist/:id', () => HttpResponse.json({ success: true })),
    );
    openBlocklistModal('artist');
    await settle();
    const titles = [...document.querySelectorAll('.blocklist-match.matched')].map((m) =>
      m.getAttribute('title'),
    );
    expect(titles).toEqual(['Совпадает по 1 источнику', 'Совпадает по 2 источникам']);
    expect(document.querySelector('.blocklist-unblock-btn')?.getAttribute('title')).toBe('Удалить');
    await unblockEntry(1);
    expect(toasts).toContain('Удалено из чёрного списка');
  });
});
