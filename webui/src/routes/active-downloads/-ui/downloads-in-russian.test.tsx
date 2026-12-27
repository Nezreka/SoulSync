// The downloads page in another language: counts that bend with their number,
// timestamps in the reader's own words, and the catalog the page is served.

import { describe, expect, it, vi } from 'vitest';

// a page has the language it was opened in
const ru = await vi.hoisted(async () => {
  const words = (await import('@/i18n/locales/ru/downloads.json')).default;
  Object.assign(window, {
    __I18N__: { language: 'ru', languages: ['en', 'ru'], resources: words },
  });
  return words.downloads;
});

import { phaseDisplay } from '../-adl.batch';
import { formatDuration, statusLabel } from '../-adl.helpers';
import { dayLabel, relTime } from '../-dl.format';
import { vdlBinCountLabel, vdlFmtEta, vdlStatusOf } from '../-vdl.helpers';
import { quarantineSummary } from './adl-review';

const batch = (over: Record<string, unknown> = {}) => ({
  batch_id: 'b1',
  playlist_id: 'p1',
  batch_name: 'Batch',
  source_page: 'wishlist',
  phase: 'complete',
  total: 5,
  completed: 1,
  failed: 0,
  active: 0,
  queued: 0,
  ...over,
});

describe('the downloads page in russian', () => {
  it('bends its counts', () => {
    expect(quarantineSummary(1, 1)).toBe('1 файл');
    expect(quarantineSummary(3, 3)).toBe('3 файла');
    expect(quarantineSummary(5, 5)).toBe('5 файлов');
    expect(quarantineSummary(2, 5)).toBe('2 трека · 5 файлов');
  });

  it('says what a row is doing', () => {
    expect(statusLabel('downloading').text).toBe('Скачивается');
    expect(statusLabel('waiting').text).toBe('Ожидание');
  });

  it('writes times in russian', () => {
    const now = Date.UTC(2026, 9, 21, 12);
    expect(relTime(now - 30_000, now)).toBe('только что');
    expect(relTime(now - 12 * 60_000, now)).toBe('12 мин назад');
    expect(dayLabel(now, now)).toBe('Сегодня');
    expect(dayLabel(now - 86_400_000, now)).toBe('Вчера');
    expect(dayLabel(null, now)).toBe('Ранее');
  });

  it('ships the words in the catalog, not only in the code', () => {
    expect(ru.games.emptyNothingFilteredTitle).toBe('Сейчас ничего {{status}} нет');
    expect(ru.vdlHelpers.dayEarlier).toBe('Ранее');
    expect(ru.format.dayToday).toBe('Сегодня');
  });

  it('declines the batch unit by the number that sits beside it', () => {
    expect(phaseDisplay(batch({ completed: 1 }) as never).text).toBe('Готово — 1 трек');
    expect(phaseDisplay(batch({ completed: 3 }) as never).text).toBe('Готово — 3 трека');
    expect(phaseDisplay(batch({ completed: 5 }) as never).text).toBe('Готово — 5 треков');
    expect(phaseDisplay(batch({ completed: 5, batch_type: 'audiobook' }) as never).text).toBe(
      'Готово — 5 книг',
    );
  });

  it('names the video statuses and the bin count from the catalog', () => {
    // the keys are passed to t() by variable, so the collector cannot see them
    expect(vdlStatusOf('importing').label).toBe('Импорт');
    expect(vdlStatusOf('failed').label).toBe('С ошибкой');
    expect(vdlBinCountLabel([{}, { is_folder: true }])).toBe('1 папка · 1 файл');
    expect(vdlBinCountLabel([{}, {}, {}])).toBe('3 файла');
  });

  it('keeps the ~ where the "about" wrap looks for it', () => {
    // the row shows the eta as it is; in a sentence the ~ becomes "около"
    expect(vdlFmtEta(600)).toBe('~10 мин осталось');
    expect(vdlFmtEta(600).replace(/^~/, '')).toBe('10 мин осталось');
  });

  it('writes durations in russian units', () => {
    expect(formatDuration(45)).toBe('45 с');
    expect(formatDuration(300)).toBe('5 мин');
    expect(formatDuration(3700)).toBe('1 ч 2 мин');
  });
});
