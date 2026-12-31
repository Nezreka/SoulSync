// The Chat page in another language: the helper words the page hands out
// (dev titles, slash descriptions, typing line, channel categories, the
// badge check, the source pills), the room browser rendered on screen, and
// the chat catalog's own parity.

import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

// a page has the language it was opened in
await vi.hoisted(async () => {
  const page = (await import('@/i18n/locales/ru/chat.json')).default;
  const common = (await import('@/i18n/locales/ru/common.json')).default;
  Object.assign(window, {
    __I18N__: { language: 'ru', languages: ['en', 'ru'], resources: { ...common, ...page } },
  });
  return page.chat;
});

import enCatalog from '@/i18n/locales/en/chat.json';
import ruCatalog from '@/i18n/locales/ru/chat.json';

import { devTitle } from '../-chat.devs';
import { CHAT_CHANNELS, typingLine } from '../-chat.logic';
import { wantSources } from '../-chat.music';
import { badgeProblem } from '../-chat.settings';
import { SLASH_COMMANDS, SHRUG } from '../-chat.slash';
import { stageWarning } from '../-chat.watch';
import { ChatRoomBrowser } from './chat-rooms';

describe('the chat words speak Russian', () => {
  it('names the dev tags', () => {
    expect(devTitle('boulderbadgedad')).toBe('Создатель и ведущий разработчик SoulSync');
    expect(devTitle('someone')).toBe('Разработчик SoulSync');
  });

  it('describes the slash commands in Russian, keeping the commands', () => {
    const cut = (c: string) => SLASH_COMMANDS.find((sc) => sc.c === c)!.d;
    expect(cut('/topic')).toBe('задать тему комнаты');
    expect(cut('/poll')).toBe('запустить опрос в комнате');
    expect(cut('/shrug')).toContain(SHRUG);
    expect(SLASH_COMMANDS.map((sc) => sc.c)).toContain('/play');
  });

  it('translates the wanted source pill, leaving the brands', () => {
    expect(wantSources()[0]).toEqual(['auto', 'Все источники']);
    expect(wantSources().map(([k]) => k)).toEqual([
      'auto',
      'spotify',
      'deezer',
      'itunes',
      'discogs',
      'musicbrainz',
    ]);
  });

  it('explains a rejected badge in Russian', () => {
    expect(badgeProblem('<b>')).toBe('Только обычный текст');
    expect(badgeProblem('admin')).toBe(
      'Слова вроде «admin» или «dev», а также нецензурная лексика запрещены',
    );
    expect(badgeProblem('vinyl nerd')).toBeNull();
    expect(badgeProblem('')).toBeNull();
  });

  it('names the channel categories', () => {
    expect(CHAT_CHANNELS.map((c) => c.cat)).toEqual(['Сообщество', 'Поддержка']);
    expect(CHAT_CHANNELS[0].items[0].slug).toBe('general');
  });

  it('counts who is typing in the right plural', () => {
    expect(typingLine(['bob'])).toBe('bob печатает…');
    expect(typingLine(['bob', 'alice'])).toBe('alice и bob печатают…');
    expect(typingLine(['a', 'b', 'c'])).toBe('3 человека печатают…');
    expect(typingLine(['a', 'b', 'c', 'd', 'e'])).toBe('5 человек печатают…');
    expect(typingLine([])).toBe('');
  });

  it('says a refused video in Russian', () => {
    expect(stageWarning(null, 'boom')).toEqual({
      text: 'Браузер отказался воспроизвести этот файл. boom',
      hard: false,
    });
  });
});

describe('the room browser speaks Russian', () => {
  it('names the dialog, the rows and the buttons', async () => {
    const api = {
      roomsAvailable: () => Promise.resolve({ rooms: [{ name: 'music', users: 12 }], joined: [] }),
    };
    render(
      <ChatRoomBrowser
        api={api as never}
        canManage
        onJoin={async () => undefined}
        onClose={() => undefined}
      />,
    );
    expect(screen.getByRole('dialog', { name: 'Обзор комнат Soulseek' })).toBeTruthy();
    expect(screen.getByText('Комнаты Soulseek')).toBeTruthy();
    expect(screen.getByPlaceholderText('Поиск комнат…')).toBeTruthy();
    expect(await screen.findByText('# music')).toBeTruthy();
    expect(screen.getByText('В сети: 12')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Войти в комнату music' })).toBeTruthy();
    expect(screen.getByText('Войти')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Закрыть' })).toBeTruthy();
  });
});

describe('the chat catalog', () => {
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
  const en = flat(enCatalog.chat);
  const ru = flat(ruCatalog.chat);

  it('has every English key in Russian too', () => {
    const stems = (keys: string[]) =>
      new Set(keys.map((key) => key.replace(/_(one|few|many|other)$/, '')));
    const ruStems = stems(Object.keys(ru));
    for (const key of stems(Object.keys(en))) {
      expect(ruStems.has(key), key).toBe(true);
    }
  });

  it('keeps the Russian plural families complete', () => {
    const families = Object.keys(ru)
      .filter((key) => key.endsWith('_one'))
      .map((key) => key.slice(0, -'_one'.length));
    expect(families.length).toBeGreaterThan(10);
    for (const base of families) {
      for (const form of ['one', 'few', 'many', 'other']) {
        expect(typeof ru[`${base}_${form}`], `${base}_${form}`).toBe('string');
      }
    }
  });

  it('actually translated the interface words', () => {
    const same = Object.entries(ru).filter(([key, value]) => {
      const stem = key.replace(/_(one|few|many|other)$/, '');
      return en[stem] === value && !value.includes('{{') && /[A-Za-z]{4}/.test(value);
    });
    // only brand and token names are allowed to match
    const allowed = same.filter(([, value]) => {
      const word = value.replace(/^[^A-Za-z0-9]+/, '');
      return !/^(SoulSync|Soulseek|slskd|GIF|PGN|IPFS|www|filepost\.dev|Spotify|Deezer|Discogs|MusicBrainz|Apple Music|YouTube|Lichess|Connect 4|FLAC|MP3|WAV|AAC|Vinyl|Auto-DJ|Wanted|ISO)$/i.test(
        word,
      );
    });
    expect(allowed).toEqual([]);
  });
});
