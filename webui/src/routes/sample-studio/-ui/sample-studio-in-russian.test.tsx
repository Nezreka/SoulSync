// Sample Studio in another language: the label tables, the helper sentences,
// the plural forms that bend with their number, and the words living in the
// catalog rather than only in the code.

import { describe, expect, it, vi } from 'vitest';

// a page has the language it was opened in
const ru = await vi.hoisted(async () => {
  const page = (await import('@/i18n/locales/ru/sampleStudio.json')).default;
  const common = (await import('@/i18n/locales/ru/common.json')).default;
  Object.assign(window, {
    __I18N__: { language: 'ru', languages: ['en', 'ru'], resources: { ...common, ...page } },
  });
  return page.sampleStudio;
});

import { t as i18nT } from '@/i18n';

import {
  QUALITY_TIER_LABEL,
  describeRenderParams,
  formatKeyBpm,
  suggestChopName,
  suggestChops,
} from '../-sample-studio.helpers';
import {
  DEFAULT_FX,
  DEFAULT_FILTERS,
  STASH_FORMAT_LABEL,
  STEM_LABEL,
  STEM_NAMES,
  analysisErrorMessage,
  analysisLoadError,
} from '../-sample-studio.types';

describe('the sample studio label tables speak Russian', () => {
  it('names the stems', () => {
    expect(STEM_LABEL.drums).toBe('Барабаны');
    expect(STEM_LABEL.vocals).toBe('Вокал');
    expect(STEM_LABEL.bass).toBe('Бас');
    expect(STEM_LABEL.other).toBe('Прочее');
    expect(STEM_NAMES.map((s) => STEM_LABEL[s])).toEqual(['Барабаны', 'Вокал', 'Бас', 'Прочее']);
  });

  it('names the stash formats', () => {
    expect(STASH_FORMAT_LABEL.wav16).toBe('WAV 16-бит');
    expect(STASH_FORMAT_LABEL.wav24).toBe('WAV 24-бит');
    expect(STASH_FORMAT_LABEL.flac).toBe('FLAC 24-бит');
  });

  it('names the quality badges', () => {
    expect(QUALITY_TIER_LABEL.hires).toBe('Hi-Res 24-бит');
    expect(QUALITY_TIER_LABEL.lossless).toBe('Без потерь, 16 бит+');
    expect(QUALITY_TIER_LABEL.other).toBe('Стандарт');
    // 320 kbps+ is a technical token and stays as it is
    expect(QUALITY_TIER_LABEL.high).toBe('320 kbps+');
  });

  it('explains an analysis failure', () => {
    expect(analysisErrorMessage('error:')).toBe('Анализ не удался');
    expect(analysisErrorMessage('error: boom')).toBe('boom');
    expect(analysisLoadError(new TypeError('failed'))).toContain('Не удалось связаться с SoulSync');
  });
});

describe('the sample studio helpers speak Russian', () => {
  it('names a suggested chop after the track and the cut point', () => {
    expect(suggestChopName('Track Title', 12)).toBe('Track Title · 0:12 нарезка');
    expect(suggestChopName('', 5)).toBe('Без названия · 0:05 нарезка');
  });

  it('writes the key as uncertain when the confidence is low', () => {
    expect(formatKeyBpm({ name: 'C minor', confidence: 0.3 }, null)).toBe(
      'тональность не определена',
    );
    expect(formatKeyBpm({ name: 'C minor', confidence: 0.9 }, 99.4)).toBe('C minor · 99.4 BPM');
  });

  it('labels the suggested chops in bars', () => {
    const [first] = suggestChops({ bpm: 120, durationS: 16, peaks: null, onsets: [], count: 1 });
    expect(first.label).toBe('Такты 1–2');
  });

  it('describes the render recipe in Russian', () => {
    expect(describeRenderParams(DEFAULT_FX)).toEqual(['затухание 5 мс']);
    expect(
      describeRenderParams({
        normalize: true,
        reverse: true,
        fadeMs: 10,
        space: 0.5,
        delay: { time: '1/8', feedback: 0.35, mix: 0.25 },
      }),
    ).toEqual([
      'нормализация пика',
      'реверс',
      'затухание 10 мс',
      'пространство 0.5 с',
      'задержка 1/8 (обр. связь 35%, микс 25%)',
    ]);
  });
});

describe('counts bend with their number', () => {
  it('picks the Russian plural form of tracks in the library panel', () => {
    const tracks = (count: number) =>
      i18nT('sampleStudio.library.resultCount', { count, defaultValue: '{{count}} tracks' });
    expect(tracks(1)).toBe('1 трек');
    expect(tracks(2)).toBe('2 трека');
    expect(tracks(5)).toBe('5 треков');
    expect(tracks(21)).toBe('21 трек');
  });

  it('picks the Russian plural form of the loop bar buttons', () => {
    const bars = (count: number) =>
      i18nT('sampleStudio.editor.loopBars', {
        count,
        defaultValue_one: '{{count}} bar',
        defaultValue_other: '{{count}} bars',
      });
    expect(bars(1)).toBe('1 такт');
    expect(bars(2)).toBe('2 такта');
    expect(bars(4)).toBe('4 такта');
    expect(bars(5)).toBe('5 тактов');
  });
});

describe('the words live in the catalog', () => {
  it('carries the page copy in Russian', () => {
    expect(ru.editor.play).toBe('Воспроизвести');
    expect(ru.editor.trim).toBe('Обрезать тишину');
    expect(ru.stems.title).toBe('Стемы');
    expect(ru.stash.title).toBe('Коллекция сэмплов');
    expect(ru.common.saveChop).toBe('Сохранить нарезку');
    expect(ru.pitchTempo.title).toBe('Тон и темп');
    expect(ru.fx.delay).toBe('Задержка');
    expect(ru.fx.space).toBe('Пространство');
    expect(ru.library.tempoAll).toBe('Темп');
    expect(DEFAULT_FILTERS.quality).toBe('all');
  });

  it('keeps the server sentences with their path placeholder', () => {
    expect(ru.server.unreachable).toContain('{{path}}');
    expect(ru.server.stem.drums).toBe('Барабаны');
  });
});
