// The Automations page in another language: the trigger and action label maps,
// the last-run sentences, the schedule words, the collection sidebar and the
// plural forms that bend with their number.

import { describe, expect, it, vi } from 'vitest';

// a page has the language it was opened in
const ru = await vi.hoisted(async () => {
  const page = (await import('@/i18n/locales/ru/automations.json')).default;
  const common = (await import('@/i18n/locales/ru/common.json')).default;
  const toolsPage = (await import('@/i18n/locales/ru/tools.json')).default;
  Object.assign(window, {
    __I18N__: {
      language: 'ru',
      languages: ['en', 'ru'],
      resources: { ...common, ...toolsPage, ...page },
    },
  });
  return page.automations;
});

import { automationGroupName } from '@/features/automations/names';
import { t as i18nT } from '@/i18n';

import {
  automationOutcome,
  automationSchedule,
  displayName,
  formatAction,
  formatInterval,
  formatTrigger,
  timeAgo,
  timeUntil,
} from '../-automations.format';
import { attentionItems, buildCollections } from '../-automations.helpers';
import { type Automation } from '../-automations.types';

const NOW = Date.parse('2026-07-27T12:00:00Z');

function auto(over: Partial<Automation> & { id: number }): Automation {
  return { name: `auto-${over.id}`, ...over };
}

describe('the automations label tables speak Russian', () => {
  it('names the triggers', () => {
    expect(formatTrigger('app_started', null)).toBe('Приложение запущено');
    expect(formatTrigger('wishlist_item_added', null)).toBe('Элемент добавлен в «Список желаний»');
    // a type the maps cover keeps the map label over the server block label
    expect(formatTrigger('webhook_received', null, () => 'WRONG')).toBe('Получен вебхук');
  });

  it('names the actions', () => {
    expect(formatAction('process_wishlist')).toBe('Обработать «Список желаний»');
    expect(formatAction('backup_database')).toBe('Сделать резервную копию базы данных');
  });

  it('names how often a timer fires', () => {
    expect(formatInterval(1, 'hours')).toBe('Каждый час');
    expect(formatInterval(6, 'hours')).toBe('Каждые 6 часов');
    expect(formatInterval(2, 'days')).toBe('Каждые 2 дня');
    expect(formatInterval(1, 'minutes')).toBe('Каждую минуту');
    expect(formatInterval(3, 'weeks')).toBe('Каждые 3 недели');
  });

  it('names a daily, weekly and signal trigger', () => {
    expect(formatTrigger('daily_time', { time: '03:00' })).toBe('Ежедневно в 03:00');
    expect(formatTrigger('weekly_time', { days: ['mon', 'tue'], time: '03:00' })).toBe(
      'Пн, Вт в 03:00',
    );
    expect(formatTrigger('weekly_time', {})).toBe('Ежедневно в 00:00');
    expect(formatTrigger('signal_received', { signal_name: 'refresh' })).toBe('Сигнал: refresh');
  });

  it('names what the side is doing', () => {
    expect(automationSchedule(auto({ id: 1, enabled: 0 }), NOW).label).toBe('Выключена');
    expect(automationSchedule(auto({ id: 1, enabled: 1 }), NOW, true).label).toBe('На паузе');
    expect(automationSchedule(auto({ id: 1, enabled: 1 }), NOW, false, true).label).toBe(
      'Выполняется',
    );
    expect(
      automationSchedule(auto({ id: 1, enabled: 1, trigger_type: 'app_started' }), NOW).label,
    ).toBe('Ожидает событий');
  });

  it('keeps the bare countdown for the card tag', () => {
    const soon = new Date(NOW + 2 * 3600 * 1000).toISOString();
    const waiting = automationSchedule(
      auto({ id: 1, enabled: 1, trigger_type: 'schedule', next_run: soon }),
      NOW,
    );
    expect(waiting.state).toBe('waiting');
    expect(waiting.label).toBe('Следующий запуск через 2 ч');
    expect(waiting.countdown).toBe('через 2 ч');
  });

  it('counts time the Russian way', () => {
    expect(timeAgo(new Date(NOW - 5 * 60 * 1000).toISOString(), NOW)).toBe('5 мин назад');
    expect(timeAgo(null, NOW)).toBe('Никогда');
    expect(timeUntil(new Date(NOW + 2 * 3600 * 1000).toISOString(), NOW)).toBe('через 2 ч');
  });
});

describe('the last-run sentence speaks Russian', () => {
  it('joins what a watchlist scan checked and wishlisted', () => {
    expect(
      automationOutcome('scan_watchlist', { artists_scanned: 3, tracks_added_to_wishlist: 2 }),
    ).toEqual({
      text: 'Проверено 3 исполнителя, добавлено в «Список желаний» 2 трека',
      kind: 'ok',
    });
  });

  it('picks the singular form for one', () => {
    expect(automationOutcome('scan_watchlist', { artists_scanned: 1 })).toEqual({
      text: 'Проверен 1 исполнитель, ничего нового',
      kind: 'ok',
    });
  });

  it('says the schedule handed off without inventing a result', () => {
    expect(automationOutcome('scan_library', { status: 'running' })).toEqual({
      text: 'Запущено в фоне, ещё выполняется',
      kind: 'skipped',
    });
  });
});

describe('the collection sidebar speaks Russian', () => {
  it('names the smart collections', () => {
    const labels = buildCollections([auto({ id: 1 })]).map((c) => c.label);
    expect(labels).toContain('Все автоматизации');
    expect(labels).toContain('Требует внимания');
    expect(labels).toContain('Обслуживание');
    expect(labels).toContain('Мои автоматизации');
  });

  it('describes a user group by its name', () => {
    const group = buildCollections([auto({ id: 1, group_name: 'Ночные' })]).find(
      (c) => c.kind === 'group',
    );
    expect(group?.label).toBe('Ночные');
    expect(group?.description).toBe('Автоматизации в группе «Ночные»');
  });

  it('says what wants a person', () => {
    const items = attentionItems([
      auto({ id: 1, enabled: 1, last_error: 'boom' }),
      auto({ id: 2, enabled: 1 }),
    ]);
    expect(items.map((i) => i.text)).toEqual([
      'Ошибка: boom',
      'Включена, но ни разу не запускалась',
    ]);
  });

  it('counts how many of the last runs failed, with the right case', () => {
    const [item] = attentionItems(
      [auto({ id: 1, enabled: 1, last_run: '2026-07-27 11:00:00' })],
      [
        {
          automation_id: 1,
          name: 'auto-1',
          runs: 10,
          failed: 1,
          skipped: 0,
          avg_seconds: 2,
          last_error: 'boom',
        },
      ],
    );
    expect(item.text).toBe('Сбоев 1 за последние 10 запусков. boom');
  });
});

describe('the activity totals decline with their number', () => {
  const runs = (count: number) =>
    i18nT('automations.activity.totals.runs', {
      count,
      defaultValue_one: 'runs in the last 24 hours',
      defaultValue_other: 'runs in the last 24 hours',
    });
  const ran = (count: number) =>
    i18nT('automations.activity.totals.automationsRan', {
      count,
      defaultValue_one: 'automations ran',
      defaultValue_other: 'automations ran',
    });
  const failed = (count: number) =>
    i18nT('automations.activity.totals.failed', {
      count,
      defaultValue_one: 'failed',
      defaultValue_other: 'failed',
    });

  it('picks the Russian form for the count beside it', () => {
    expect(runs(1)).toBe('запуск за последние 24 часа');
    expect(runs(2)).toBe('запуска за последние 24 часа');
    expect(runs(5)).toBe('запусков за последние 24 часа');
    expect(runs(21)).toBe('запуск за последние 24 часа');
    // zero takes the many form: «0 запусков»
    expect(runs(0)).toBe('запусков за последние 24 часа');
  });

  it('declines the automations that ran', () => {
    expect(ran(1)).toBe('автоматизация запускалась');
    expect(ran(2)).toBe('автоматизации запускались');
    expect(ran(5)).toBe('автоматизаций запускалось');
    expect(ran(0)).toBe('автоматизаций запускалось');
  });

  it('says one failure with a single error', () => {
    expect(failed(1)).toBe('с ошибкой');
    expect(failed(3)).toBe('с ошибками');
  });
});

describe('the built-in automation names speak Russian', () => {
  it('translates the names the engine seeds', () => {
    expect(displayName({ name: 'Auto-Process Wishlist' })).toBe('Автообработка списка желаний');
    expect(displayName({ name: 'Auto-Update Database (Hourly)' })).toBe(
      'Автообновление базы (ежечасно)',
    );
    expect(displayName({ name: 'Auto-Process Games Wishlist' })).toBe(
      'Автообработка списка желаний игр',
    );
  });

  it('translates a repair-job row by its job name and keeps the [System] prefix off', () => {
    expect(displayName({ name: '[System] AcoustID Scanner' })).toBe('Сканер AcoustID');
    expect(displayName({ name: '[System] Metadata Check' })).toBe('Проверка метаданных');
  });

  it('leaves a renamed or user-built name as typed', () => {
    expect(displayName({ name: 'Мои ночные сканирования' })).toBe('Мои ночные сканирования');
    expect(displayName({ name: 'My own cleanup' })).toBe('My own cleanup');
    // an Auto-Sync row shows its playlist, which is data
    expect(displayName({ name: 'Auto-Sync: Fresh House' })).toBe('Fresh House');
  });

  it('names the app-made group and leaves a renamed one alone', () => {
    expect(automationGroupName('Playlist Auto-Sync')).toBe('Автосинхронизация плейлистов');
    expect(automationGroupName('Мои ночные')).toBe('Мои ночные');
    expect(automationGroupName('Playlist Auto-Sync 2')).toBe('Playlist Auto-Sync 2');
  });

  it('names the three audiobook actions the block catalog never listed', () => {
    expect(formatAction('audiobook_process_wishlist')).toBe(
      'Обработать «Список желаний» аудиокниг',
    );
    expect(formatAction('audiobook_scan_watchlist')).toBe(
      'Просканировать «Список просмотра» аудиокниг',
    );
    expect(formatAction('audiobook_purge_recycle')).toBe('Опустошить корзину аудиокниг');
  });
});

describe('the words live in the catalog', () => {
  it('carries the section in the ru catalog', () => {
    expect(ru.page.title).toBe('Автоматизации');
    expect(ru.helpers.collections.allLabel).toBe('Все автоматизации');
    expect(ru.dialog.title).toBe('Удалить группу «{{name}}»');
    expect(ru.names.autoProcessWishlist).toBe('Автообработка списка желаний');
    expect(ru.format.actionLabels.audiobookPurgeRecycle).toBe('Опустошить корзину аудиокниг');
  });
});
