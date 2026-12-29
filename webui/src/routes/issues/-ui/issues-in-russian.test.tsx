// The Issues page in another language: the category table, the statuses and
// priorities, the relative times, the "hit this too" line, the toasts and the
// keys the page asks for.

import { createMemoryHistory } from '@tanstack/react-router';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { AppRouterProvider, createAppRouter } from '@/app/router';
import { createTestQueryClient } from '@/test/query-client';
import { createShellBridge } from '@/test/shell-bridge';

// a page has the language it was opened in
await vi.hoisted(async () => {
  const page = (await import('@/i18n/locales/ru/issues.json')).default;
  const common = (await import('@/i18n/locales/ru/common.json')).default;
  Object.assign(window, {
    __I18N__: { language: 'ru', languages: ['en', 'ru'], resources: { ...common, ...page } },
  });
  return page.issues;
});

import enCatalog from '@/i18n/locales/en/issues.json';
import ruCatalog from '@/i18n/locales/ru/issues.json';

import { bulkResultToast, createIssueToast } from '../-issues.api';
import {
  ISSUE_CATEGORY_META,
  ISSUE_PRIORITY_META,
  ISSUE_PRIORITY_TITLES,
  ISSUE_STATUS_META,
  createDefaultIssueTitle,
  formatFollowers,
  formatIssueAgo,
  formatStatusLabel,
  getEntityLabel,
} from '../-issues.helpers';

const NOW = Date.parse('2026-07-27T12:00:00Z');
const ago = (seconds: number) =>
  new Date(NOW - seconds * 1000).toISOString().replace('T', ' ').slice(0, 19);

describe('the issue words speak Russian', () => {
  it('names the categories and their hints', () => {
    expect(ISSUE_CATEGORY_META.wrong_track.label).toBe('Не тот трек');
    expect(ISSUE_CATEGORY_META.wrong_track.description).toBe(
      'В файле звучит другая песня, не та, что ожидалась',
    );
    expect(ISSUE_CATEGORY_META.wrong_metadata.label).toBe('Неверные метаданные');
    expect(ISSUE_CATEGORY_META.wont_start.label).toBe('Не запускается');
    expect(ISSUE_CATEGORY_META.other.label).toBe('Другое');
  });

  it('names the item kinds, the statuses and the priorities', () => {
    expect(getEntityLabel('track')).toBe('Трек');
    expect(getEntityLabel('album')).toBe('Альбом');
    expect(getEntityLabel('artist')).toBe('Артист');
    expect(getEntityLabel('game')).toBe('Игра');
    expect(ISSUE_STATUS_META.open.label).toBe('Открыто');
    expect(ISSUE_STATUS_META.in_progress.label).toBe('В работе');
    expect(ISSUE_STATUS_META.resolved.label).toBe('Исправлено');
    expect(ISSUE_STATUS_META.dismissed.label).toBe('Отклонено');
    expect(formatStatusLabel('resolved')).toBe('Исправлено');
    // an unknown status is still readable rather than a raw token
    expect(formatStatusLabel('held_over')).toBe('held over');
    expect(ISSUE_PRIORITY_META.high.label).toBe('Высокий');
    expect(ISSUE_PRIORITY_META.low.label).toBe('Низкий');
    expect(ISSUE_PRIORITY_TITLES.high.label).toBe('высокий приоритет');
  });

  it('counts time in Russian', () => {
    expect(formatIssueAgo(ago(30), NOW)).toBe('только что');
    expect(formatIssueAgo(ago(5 * 60), NOW)).toBe('5 мин назад');
    expect(formatIssueAgo(ago(3 * 3600), NOW)).toBe('3 ч назад');
    expect(formatIssueAgo(ago(2 * 86400), NOW)).toBe('2 дн назад');
  });

  it('says who else hit this, in the right plural', () => {
    expect(formatFollowers(['Kim'])).toBe('Kim тоже столкнулся с этим');
    expect(formatFollowers(['Kim', 'Tom'])).toBe('Kim и ещё 1: та же проблема');
    expect(formatFollowers(['Kim', 'Tom'])).toBe('Kim и ещё 1: та же проблема');
    expect(formatFollowers(['A', 'B', 'C'])).toBe('A и ещё 2: та же проблема');
    expect(formatFollowers(['A', 'B', 'C', 'D', 'E', 'F'])).toBe('A и ещё 5: та же проблема');
    expect(formatFollowers([])).toBe('');
  });

  it('suggests a title a reader can edit', () => {
    expect(createDefaultIssueTitle('wrong_track', 'Song')).toBe('Не тот трек: Song');
    expect(createDefaultIssueTitle('wrong_track', '')).toBe('Не тот трек: Неизвестно');
    expect(createDefaultIssueTitle('not_a_category', 'Song')).toBe('Проблема: Song');
  });

  it('reports what happened when a report lands', () => {
    expect(createIssueToast({ id: 1, already: true, merged: false })).toEqual({
      message: 'Вы уже сообщали об этом. Проблема всё ещё открыта.',
      type: 'info',
    });
    expect(createIssueToast({ id: 1, already: false, merged: true }).message).toBe(
      'Об этом уже кто-то сообщил. Вы узнаете, когда исправят.',
    );
    expect(createIssueToast({ id: 1, already: false, merged: false })).toEqual({
      message: 'Сообщение отправлено',
      type: 'success',
    });
  });

  it('sums up a bulk change with the name of the change', () => {
    expect(bulkResultToast({ status: 'resolved' }, { done: 3, failed: 0 })).toEqual({
      message: 'Исправлено: 3',
      type: 'success',
    });
    expect(bulkResultToast({ status: 'resolved' }, { done: 3, failed: 1 }).message).toBe(
      'Исправлено: 3, не изменилось: 1',
    );
    expect(bulkResultToast({ delete: true }, { done: 5, failed: 0 }).message).toBe('Удалено: 5');
    expect(bulkResultToast({ priority: 'high' }, { done: 2, failed: 0 }).message).toBe(
      'Приоритет «Высокий»: 2',
    );
    expect(bulkResultToast({ priority: 'low' }, { done: 2, failed: 0 }).message).toBe(
      'Приоритет «Низкий»: 2',
    );
    expect(bulkResultToast({ status: 'dismissed' }, { done: 1, failed: 0 }).message).toBe(
      'Закрыто: 1',
    );
  });
});

describe('the issues catalog', () => {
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
  const en = flat(enCatalog.issues);
  const ru = flat(ruCatalog.issues);

  it('has every English key in Russian too', () => {
    const stems = (keys: string[]) =>
      new Set(keys.map((key) => key.replace(/_(one|few|many|other)$/, '')));
    const ruStems = stems(Object.keys(ru));
    for (const key of stems(Object.keys(en))) {
      expect(ruStems.has(key), key).toBe(true);
    }
  });

  it('actually translates the words (only the neutrals stay the same)', () => {
    const neutral = new Set([
      'BPM',
      'EP',
      '{{label}}: {{name}}',
      '{{entity}} #{{id}}',
      '{{service}} {{type}}: {{id}}',
    ]);
    const untranslated = Object.entries(en)
      .filter(([, value]) => !neutral.has(value))
      .filter(([key, value]) => {
        const ruKey = key in ru ? key : `${key}_other`;
        const ruValue = ru[ruKey];
        if (ruValue === undefined) return false;
        return ruValue === value && !value.includes('{{');
      })
      .map(([key]) => key);
    expect(untranslated).toEqual([]);
  });

  it('keeps both plural families in Russian', () => {
    for (const base of ['detail.trackCount', 'helpers.followersMany']) {
      for (const form of ['one', 'few', 'many', 'other']) {
        expect(typeof ru[`${base}_${form}`], `${base}_${form}`).toBe('string');
      }
      for (const form of ['one', 'other']) {
        expect(typeof en[`${base}_${form}`], `${base}_${form}`).toBe('string');
      }
    }
  });
});

describe('the report dialog speaks Russian', () => {
  it('names this track, its fields and its buttons', async () => {
    window.SoulSyncWebShellBridge = createShellBridge();
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response(JSON.stringify({ success: true, counts: {}, issues: [], total: 0 })),
      ),
    );
    const queryClient = createTestQueryClient();
    const router = createAppRouter({
      history: createMemoryHistory({ initialEntries: ['/issues'] }),
      queryClient,
    });
    render(<AppRouterProvider router={router} queryClient={queryClient} />);
    await waitFor(() => expect(window.SoulSyncIssueDomain?.openReportIssue).toBeTypeOf('function'));
    act(() => {
      window.SoulSyncIssueDomain!.openReportIssue({
        entityType: 'track',
        entityId: 7,
        entityName: 'Song',
        artistName: 'Artist',
      });
    });
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Сообщить о проблеме с этим треком')).toBeTruthy();
    expect(within(dialog).getByText('В чём проблема?')).toBeTruthy();
    expect(within(dialog).getByRole('button', { name: 'Отмена' })).toBeTruthy();
    expect(within(dialog).getByRole('button', { name: 'Отправить сообщение' })).toBeTruthy();
    // picking a category shows the fields and suggests a Russian title
    act(() => {
      within(dialog).getByText('Не тот трек').click();
    });
    expect(await within(dialog).findByText('Заголовок')).toBeTruthy();
    expect(within(dialog).getByText('Подробности')).toBeTruthy();
    expect((within(dialog).getByDisplayValue('Не тот трек: Song') as HTMLInputElement).value).toBe(
      'Не тот трек: Song',
    );
  });
});
