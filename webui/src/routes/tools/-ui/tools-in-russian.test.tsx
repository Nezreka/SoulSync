// The Tools page in another language: the label tables, the helper sentences,
// the plural forms that bend with their number, and the words living in the
// catalog rather than only in the code.

import { describe, expect, it, vi } from 'vitest';

// a page has the language it was opened in
const ru = await vi.hoisted(async () => {
  const page = (await import('@/i18n/locales/ru/tools.json')).default;
  const common = (await import('@/i18n/locales/ru/common.json')).default;
  Object.assign(window, {
    __I18N__: { language: 'ru', languages: ['en', 'ru'], resources: { ...common, ...page } },
  });
  return page.tools;
});

import { t as i18nT } from '@/i18n';

import {
  FINDING_ACTION_LABELS,
  FINDING_TYPE_LABELS,
  findingFixLabel,
  findingRowFixLabel,
  findingStatusBadge,
  findingTypeLabel,
} from '../-tools.core';
import { healthBandLabel } from '../-tools.groups';
import { CATEGORY_LABELS, categoryLabel, cadenceLabel } from '../-tools.ops';
import { LEAVING_ACTIONS } from '../-video-tools.api';

describe('the tools label tables speak Russian', () => {
  it('names the finding types', () => {
    expect(FINDING_TYPE_LABELS.dead_file).toBe('Недоступный файл');
    expect(findingTypeLabel('missing_cover_art')).toBe('Нет обложки');
    expect(findingTypeLabel('dead_file')).toBe('Недоступный файл');
    // an unknown type still falls back to its id, de-underscored
    expect(findingTypeLabel('some_new_type')).toBe('some new type');
  });

  it('names what each fix does', () => {
    expect(findingFixLabel('native_duplicate_tracks')).toBe('Оставить лучшую');
    expect(findingFixLabel('track_number_mismatch')).toBe('Исправить');
    expect(findingFixLabel('suspect_album_tag', 'album')).toBe('Открыть альбом');
    expect(
      findingRowFixLabel({ finding_type: 'fake_lossless', entity_type: 'file', entity_id: null }),
    ).toBe('Удалить файл');
  });

  it('names what happened to a finding', () => {
    expect(FINDING_ACTION_LABELS.deleted_file).toBe('Файл удалён');
    expect(findingStatusBadge('resolved', 'deleted_file')).toBe('Файл удалён');
  });

  it('names the job families', () => {
    expect(CATEGORY_LABELS['Files & storage']).toBe('Файлы и хранилище');
    expect(categoryLabel('Audio quality')).toBe('Качество звука');
    // a family the backend invents keeps its own name
    expect(categoryLabel('New family')).toBe('New family');
  });

  it('names how often a job runs', () => {
    expect(cadenceLabel(24)).toBe('ежедневно');
    expect(cadenceLabel(168)).toBe('еженедельно');
    expect(cadenceLabel(1)).toBe('ежечасно');
    expect(cadenceLabel(6)).toBe('каждые 6 ч');
    expect(cadenceLabel(48)).toBe('каждые 2 дн.');
    expect(cadenceLabel(null)).toBe('собственное расписание');
  });

  it('names the library health bands', () => {
    expect(healthBandLabel('healthy')).toBe('В порядке');
    expect(healthBandLabel('attention')).toBe('Требует внимания');
    expect(healthBandLabel('unhealthy')).toBe('Не в порядке');
  });

  it('names what a leaving-soon rule does', () => {
    expect(LEAVING_ACTIONS.recycle).toBe('Удалить в корзину');
    expect(LEAVING_ACTIONS.unmonitor).toBe('Перестать отслеживать');
    expect(LEAVING_ACTIONS.unwish).toBe('Убрать из списка желаний');
  });
});

describe('the tools plurals bend with their number', () => {
  const tracks = (count: number) =>
    i18nT('tools.copy.comma.sub', {
      count,
      defaultValue_one: '{{count}} track',
      defaultValue_other: '{{count}} tracks',
    });

  it('picks the Russian form for the count', () => {
    expect(tracks(1)).toBe('1 трек');
    expect(tracks(2)).toBe('2 трека');
    expect(tracks(5)).toBe('5 треков');
    expect(tracks(21)).toBe('21 трек');
  });

  it('keeps the count when the English never inflected', () => {
    // the rows are a plural family of their own here
    const rows = (count: number) =>
      i18nT('tools.scanning.doneRows', {
        count,
        defaultValue_one: '{{count}} row',
        defaultValue_other: '{{count}} rows',
      });
    expect(rows(1)).toBe('1 строка');
    expect(rows(2)).toBe('2 строки');
    expect(rows(5)).toBe('5 строк');
  });
});

describe('the words live in the catalog', () => {
  it('carries the section in the ru catalog', () => {
    expect(ru.page.tabFindings).toBe('Замечания');
    expect(ru.page.tabJobs).toBe('Задачи');
    expect(ru.page.tabHistory).toBe('История');
    expect(ru.page.tabTools).toBe('Инструменты');
    expect(ru.ops.categoryLabels.filesStorage).toBe('Файлы и хранилище');
  });
});
