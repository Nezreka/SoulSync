// The watchlist in another language: a scan's age and the countdown, the
// artist pills and auto-download wording, the completion sentence, and the
// scan card rendered in Russian.

import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import {
  artistPills,
  describeAutoDownload,
  formatArtistCount,
  formatCountdown,
  formatRelativeScanTime,
  formatSince,
} from '../-watchlist.helpers';
import { prettyScanPhase, scanCompletionMessage } from '../-watchlist.scan';
import { WatchlistScanDeck } from './watchlist-scan-deck';

// a page has the language it was opened in
const ru = await vi.hoisted(async () => {
  const words = (await import('@/i18n/locales/ru/watchlist.json')).default;
  Object.assign(window, {
    __I18N__: { language: 'ru', languages: ['en', 'ru'], resources: words },
  });
  return words.watchlist;
});

const DAY = 86_400_000;
const now = Date.UTC(2026, 10, 20, 12);
const ago = (ms: number) => new Date(now - ms).toISOString();

describe('the watchlist in russian', () => {
  it('bends its counts', () => {
    expect(formatArtistCount(1)).toBe('1 артист');
    expect(formatArtistCount(2)).toBe('2 артиста');
    expect(formatArtistCount(5)).toBe('5 артистов');
  });

  it('says when an artist was last scanned', () => {
    expect(formatRelativeScanTime(ago(30_000), now)).toBe('Сканирован только что');
    expect(formatRelativeScanTime(ago(2 * 60_000), now)).toBe('Сканирован 2 мин назад');
    expect(formatRelativeScanTime(ago(3 * DAY), now)).toBe('Сканирован 3 дн. назад');
    expect(formatRelativeScanTime(null, now)).toBe('Ещё не сканировался');
  });

  it('counts down to the next automatic scan', () => {
    expect(formatCountdown(0)).toBe('Следующее автосканирование: --');
    expect(formatCountdown(3660)).toBe('Следующее автосканирование: 1 ч 01 мин');
    expect(formatCountdown(75)).toBe('Следующее автосканирование: 1 мин 15 с');
    expect(formatCountdown(42)).toBe('Следующее автосканирование: 42 с');
  });

  it('writes how long an artist has been watched', () => {
    expect(formatSince(new Date(now - 3 * DAY).toISOString(), now)).toBe('3 дня назад');
    expect(formatSince(new Date(now - 1 * DAY).toISOString(), now)).toBe('вчера');
    expect(formatSince(new Date(now - 10 * DAY).toISOString(), now)).toBe('10 дней назад');
    expect(formatSince(new Date(now - 20 * DAY).toISOString(), now)).toBe('2 недели назад');
  });

  it('names the artist pills in russian', () => {
    const pills = artistPills({
      include_albums: true,
      include_eps: true,
      include_singles: false,
      include_live: false,
      include_live_tracks: false,
      include_remixes: false,
      include_acoustic: true,
      include_compilations: false,
    } as never);
    expect(pills.map((p) => p.label)).toEqual(['Альбомы', 'EP', 'Акустика']);
  });

  it('explains the auto-download setting', () => {
    expect(describeAutoDownload(null, true)).toMatch(/^Действует глобальное значение.*ВКЛЮЧЕНО/);
    expect(describeAutoDownload(0, true)).toMatch(
      /^Задано для этого артиста — только отслеживание/,
    );
    expect(describeAutoDownload(1, false)).toMatch(/^Задано для этого артиста — скачивается/);
  });

  it('says what a scan is doing and what it did', () => {
    expect(prettyScanPhase('scanning_labels')).toBe('Сканирование лейблов…');
    expect(prettyScanPhase('checking_album_2_of_5')).toBe('Проверка альбома 2 из 5');
    expect(
      scanCompletionMessage({
        total_artists: 5,
        successful_scans: 5,
        new_tracks_found: 3,
        tracks_added_to_wishlist: 2,
      }),
    ).toBe(
      'Сканирование завершено: просканировано артистов 5/5, найдено 3 новых трека, в список желаний добавлено 2',
    );
  });

  it('draws the scan card in russian', () => {
    render(<WatchlistScanDeck frame={null} lastRun={null} nextScan="" onOpenHistory={() => {}} />);
    expect(screen.getByText('Сканирований ещё не было')).toBeInTheDocument();
    expect(
      screen.getByText('«Сканировать сейчас» проверяет у каждого артиста новые релизы.'),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: ru.scanDeck.scanHistory })).toBeInTheDocument();
  });

  // "3 of 3 artists" takes the genitive after "of": «3 из 3 артистов», «1 из 1 артиста»
  it.each([
    [
      '3 of 3 with a new track',
      3,
      3,
      1,
      1,
      /: проверено 3 из 3 артистов, найдено: 1 новый трек; добавлено в список желаний: 1\.$/,
    ],
    [
      '1 of 1 with a new track',
      1,
      1,
      1,
      1,
      /: проверено 1 из 1 артиста, найдено: 1 новый трек; добавлено в список желаний: 1\.$/,
    ],
    [
      '2 of 5 with nothing new',
      5,
      2,
      0,
      0,
      /: проверено 2 из 5 артистов, нового ничего не найдено\.$/,
    ],
    [
      '3 of 3 with nothing new',
      3,
      3,
      0,
      0,
      /: проверены все артисты \(3 артиста\), нового ничего не найдено\.$/,
    ],
  ])(
    'says how many artists the last scan went through: %s',
    (_name, total, scanned, found, added, line) => {
      const finished = new Date(Date.now() - 3 * DAY).toISOString();
      const lastRun = {
        run_id: 'r1',
        status: 'completed',
        started_at: finished,
        completed_at: finished,
        total_artists: total,
        artists_scanned: scanned,
        tracks_found: found,
        tracks_added: added,
      };
      render(
        <WatchlistScanDeck
          frame={null}
          lastRun={lastRun as never}
          nextScan=""
          onOpenHistory={() => {}}
        />,
      );
      expect(screen.getByText(line)).toBeInTheDocument();
    },
  );
});
