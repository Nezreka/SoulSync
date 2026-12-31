// The import page in another language: counts that bend with their number,
// status labels, method labels and relative times in the reader's own words,
// and the words coming from the catalog rather than only from the code.

import { describe, expect, it, vi } from 'vitest';

// a page has the language it was opened in
const ru = await vi.hoisted(async () => {
  const words = (await import('@/i18n/locales/ru/import.json')).default;
  Object.assign(window, {
    __I18N__: { language: 'ru', languages: ['en', 'ru'], resources: words },
  });
  return words.import;
});

import type { ImportInboxItem, ImportInboxStatus } from '../-import.types';

import {
  formatImportBytes,
  getImportSourceBadgeText,
  getImportSourceLabel,
  getQueueStatusText,
  getTrackDisplayInfo,
} from '../-import.helpers';
import {
  describeFile,
  describeImportOutcome,
  describeItemFiles,
  describeItemMatch,
  importOutcomeLines,
  INBOX_STATUS_META,
  methodLabel,
  timeAgo,
  TRACK_OUTCOME_META,
} from '../-import.inbox';
import { summarizeQueueEntry } from './import-shared';

function item(over: Partial<ImportInboxItem> & { status: ImportInboxStatus }): ImportInboxItem {
  return {
    key: over.status,
    kind: 'album',
    name: 'Album',
    guessed_name: null,
    artist: 'Artist',
    folder_name: 'Artist - Album',
    folder_path: '/Staging/Artist - Album',
    rel_path: 'Artist - Album',
    in_staging: true,
    files: [],
    file_count: 12,
    total_duration_ms: 0,
    total_size: 0,
    formats: ['FLAC'],
    confidence: null,
    match: null,
    history_id: null,
    live: null,
    ...over,
  };
}

describe('the import page in russian', () => {
  it('bends the track count by the number beside it', () => {
    expect(describeItemFiles(item({ status: 'waiting', file_count: 1, formats: [] }))).toBe(
      '1 трек',
    );
    expect(describeItemFiles(item({ status: 'waiting', file_count: 3, formats: [] }))).toBe(
      '3 трека',
    );
    expect(describeItemFiles(item({ status: 'waiting', file_count: 5, formats: [] }))).toBe(
      '5 треков',
    );
    expect(describeItemFiles(item({ status: 'waiting', kind: 'single', file_count: 1 }))).toBe(
      '1 файл · FLAC',
    );
  });

  it('writes file facts and sizes in russian units', () => {
    expect(
      describeFile({
        filename: 'a.flac',
        full_path: '/a.flac',
        rel_path: 'a.flac',
        title: '',
        artist: '',
        album: '',
        extension: '.flac',
        format: 'FLAC',
        duration_ms: 221_000,
        bitrate: 1_013_000,
        size: 32_505_856,
      }),
    ).toBe('FLAC · 3:41 · 1,013 kbps · 31 МБ');
    expect(formatImportBytes(432_013_312)).toBe('412 МБ');
    expect(formatImportBytes(2_147_483_648)).toBe('2.0 ГБ');
  });

  it('declines the match count and the outcome counters', () => {
    const stored = item({
      status: 'importing',
      match: { matched_count: 9, total_tracks: 12, matches: [] },
    });
    expect(describeItemMatch(stored)).toBe('9/12 треков сопоставлено');
    expect(
      describeItemMatch({
        ...stored,
        live: { track_index: 3, track_total: 12, track_name: 'Three' },
      }),
    ).toBe('Трек 3/12: Three');

    const row = item({
      status: 'imported',
      match: {
        matched_count: 61,
        total_tracks: 61,
        matches: [],
        summary: { imported: 12, upgraded: 2, skipped_owned: 47, failed: 0 },
      },
    });
    expect(describeImportOutcome(row)).toBe('12 импортировано · 47 уже в библиотеке · 2 улучшено');
  });

  it('writes relative times in russian', () => {
    const now = Date.parse('2026-09-16T12:00:00Z');
    expect(timeAgo('2026-09-16T11:59:40Z', now)).toBe('только что');
    expect(timeAgo('2026-09-16T11:48:00Z', now)).toBe('12 мин назад');
    expect(timeAgo('2026-09-16T09:00:00Z', now)).toBe('3 ч назад');
    expect(timeAgo('2026-09-13T12:00:00Z', now)).toBe('3 дн. назад');
    expect(timeAgo(null, now)).toBe('');
  });

  it('names statuses, outcomes and identification methods in russian', () => {
    expect(INBOX_STATUS_META.needs_review.label).toBe('Нужна проверка');
    expect(INBOX_STATUS_META.needs_review.hint).toBe('Вероятное совпадение, стоит взглянуть');
    expect(INBOX_STATUS_META.partial.label).toBe('Импортировано частично');
    expect(TRACK_OUTCOME_META.skipped_owned.label).toBe('Уже в библиотеке');
    // the method keys are passed to t() by variable: the catalog still carries them
    expect(methodLabel('tags')).toBe('из тегов');
    expect(methodLabel('acoustid')).toBe('по отпечатку');
    expect(methodLabel('some_new_method')).toBe('some new method');
  });

  it('says why a file was left in the folder', () => {
    const row = item({
      status: 'failed',
      match: {
        matched_count: 1,
        total_tracks: 15,
        matches: [
          {
            track_name: 'First',
            track_number: 1,
            file: '1.flac',
            file_path: '/Staging/1.flac',
            confidence: 1,
            import_status: 'completed',
          },
        ],
        left_behind: [{ file: '17 - Other.flac', why: '' }],
      },
    });
    expect(importOutcomeLines(row).map((l) => l.why)).toEqual([
      '',
      'не сопоставлено с треком этого релиза',
    ]);
  });

  it('summarizes the queue and its status in russian', () => {
    expect(summarizeQueueEntry(5, [], 3)).toBe('3 из 5 импортировано');
    const dispositions = [
      { decision: 'imported' },
      { decision: 'imported' },
      { decision: 'upgraded' },
      { decision: 'skipped_owned' },
    ] as never;
    expect(summarizeQueueEntry(4, dispositions, 3)).toBe(
      '2 импортировано · 1 улучшено · 1 уже есть',
    );

    const base = {
      id: 1,
      type: 'album' as const,
      label: 'Job',
      sublabel: '',
      status: 'done' as const,
      processed: 5,
      total: 5,
      errors: [] as string[],
      dispositions: [],
    };
    expect(getQueueStatusText(base)).toBe('Готово');
    expect(getQueueStatusText({ ...base, errors: ['a', 'b'] })).toBe('5/5 (2 ошиб.)');
    expect(getQueueStatusText({ ...base, status: 'error' })).toBe('Ошибка');
  });

  it('names the search sources and the track fallback in russian', () => {
    expect(getImportSourceLabel('soulseek')).toBe('Базовый поиск');
    expect(getImportSourceLabel('playlist')).toBe('Плейлист');
    expect(getImportSourceLabel('spotify')).toBe('Spotify');
    expect(getImportSourceBadgeText('deezer', 'spotify')).toBe('через Deezer');
    expect(getTrackDisplayInfo({} as never, 0).name).toBe('Трек 1');
  });

  it('ships the words in the catalog, not only in the code', () => {
    expect(ru.inbox.status.needsReview.label).toBe('Нужна проверка');
    expect(ru.inbox.method.tags).toBe('из тегов');
    expect(ru.helpers.sourceBasicSearch).toBe('Базовый поиск');
    expect(ru.page.title).toBe('Импорт');
    expect(ru.matcher.search).toBe('Поиск');
    expect(ru.settings.title).toBe('Настройки автоимпорта');
    expect(ru.upload.addFiles).toBe('Добавить файлы');
    expect(ru.jobs.title).toBe('Импортируем');
    expect(ru.shared.unknownError).toBe('Неизвестная ошибка');
    expect(ru.api.uploadFailed).toBe('Не удалось загрузить');
  });
});
