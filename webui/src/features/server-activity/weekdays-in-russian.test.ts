// the short weekday names on the Stats heatmap and day chart. they come from the
// browser, not from the word files, so no check of those would miss them.

import { expect, it, vi } from 'vitest';

vi.hoisted(() => {
  Object.assign(window, {
    __I18N__: { language: 'ru', languages: ['en', 'ru'], resources: {} },
  });
});

import { weekdayMon } from './format';

it('names the week in Russian, Monday first', () => {
  expect([0, 1, 2, 3, 4, 5, 6].map(weekdayMon)).toEqual(['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']);
});
