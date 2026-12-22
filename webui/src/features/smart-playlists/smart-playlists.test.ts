import { describe, expect, it } from 'vitest';

import { OPTIONS } from './smart-options.fixture';
import {
  askable,
  changeOp,
  daysInWords,
  emptySpec,
  freshRule,
  howLong,
  isBlank,
  isEmptySpec,
  isSmartPlaylist,
  type SmartRule,
  type SmartSpec,
  specInWords,
  splitDays,
  STARTERS,
  suggestedName,
} from './smart-playlists';

const rule = (field: string, op: string, value: SmartRule['value']): SmartRule => ({
  field,
  op,
  value,
});
const spec = (change: Partial<SmartSpec>): SmartSpec => ({ ...emptySpec(), ...change });

describe('saying the rules', () => {
  it.each<[Partial<SmartSpec>, string]>([
    [
      {
        rules: [
          rule('genre', 'is', ['Rock', 'Metal']),
          rule('year', 'between', [1990, 1999]),
          rule('last_played', 'not_within', 180),
        ],
      },
      'Rock or Metal, from the 1990s, not played in the last 6 months',
    ],
    [{ rules: [rule('year', 'between', [1994, 1997])] }, 'From 1994 to 1997'],
    [{ rules: [rule('last_played', 'never', null)] }, 'Never played'],
    [{ rules: [rule('plays', 'at_most', 0)] }, 'Never played'],
    [{ rules: [rule('plays', 'at_least', 1)] }, 'Played at least once'],
    [{ rules: [rule('liked', 'is', false)] }, 'Not liked'],
    [{ rules: [rule('rating', 'at_least', 4)] }, 'Rating 4 stars or more'],
    [{ rules: [rule('playlist', 'not_in', [7])] }, 'Not in Late night'],
    [{ rules: [rule('playlist', 'in', [99])] }, 'In a playlist'],
    [{ rules: [rule('added', 'after', '2026-01-02')] }, 'Added since 2026-01-02'],
    [
      {
        match: 'any',
        rules: [rule('liked', 'is', true), rule('rating', 'at_least', 5)],
      },
      'Liked, or Rating 5 stars or more',
    ],
    [
      {
        rules: [
          { match: 'any', rules: [rule('genre', 'is', ['Rock']), rule('liked', 'is', true)] },
        ],
        sounds_like: [1, 2],
      },
      'Rock or liked, sounds like 2 songs you picked',
    ],
  ])('%j', (given, words) => expect(specInWords(spec(given), OPTIONS)).toBe(words));

  it('names one from its first two rules', () => {
    const three = spec({
      rules: [
        rule('genre', 'is', ['Rock']),
        rule('liked', 'is', true),
        rule('last_played', 'never', null),
      ],
    });
    expect(suggestedName(three, OPTIONS)).toBe('Rock, liked');
  });

  it('counts days the way people do', () => {
    expect([1, 7, 45, 30, 180, 365, 730].map(daysInWords)).toEqual([
      '1 day',
      '1 week',
      '45 days',
      '1 month',
      '6 months',
      '1 year',
      '2 years',
    ]);
    expect(splitDays(90)).toEqual({ count: 3, unit: 'months' });
  });

  it('says how long it is', () => {
    expect([null, 48 * 60000, 60 * 60000, 27 * 3600000].map(howLong)).toEqual([
      '0 min',
      '48 min',
      '1 hour',
      '27 hours',
    ]);
  });
});

describe('a rule being filled in', () => {
  it('stays out of the preview until it says something', () => {
    const given = spec({
      rules: [
        rule('genre', 'is', []),
        rule('year', 'between', [1990, '']),
        rule('plays', 'at_least', ''),
        rule('last_played', 'never', null),
        rule('liked', 'is', false),
        rule('plays', 'at_most', 0),
        { match: 'any', rules: [rule('title', 'has', [])] },
        { match: 'any', rules: [rule('title', 'has', []), rule('title', 'has', ['love'])] },
      ],
    });
    expect(askable(given).rules).toEqual([
      rule('last_played', 'never', null),
      rule('liked', 'is', false),
      rule('plays', 'at_most', 0),
      { match: 'any', rules: [rule('title', 'has', ['love'])] },
    ]);
    // and the editor keeps its half-written ones
    expect(given.rules).toHaveLength(8);
    expect(isEmptySpec(askable(spec({ rules: [rule('genre', 'is', [])] })))).toBe(true);
  });

  it('keeps what fits when you ask another way', () => {
    expect(changeOp(rule('year', 'between', [1990, 1999]), 'at_least').value).toBe(1990);
    expect(changeOp(rule('year', 'at_least', 1990), 'between').value).toEqual([1990, 1990]);
    expect(changeOp(rule('added', 'within', 30), 'after').value).toBe('');
    expect(changeOp(rule('added', 'after', '2026-01-02'), 'within').value).toBe(30);
    expect(changeOp(rule('last_played', 'within', 30), 'never').value).toBeNull();
    expect(changeOp(rule('last_played', 'never', null), 'within').value).toBe(30);
    expect(changeOp(rule('genre', 'is', ['Rock']), 'is_not').value).toEqual(['Rock']);
  });

  it('starts every field as something its own choices allow', () => {
    for (const field of OPTIONS.fields) expect(field.ops).toContain(freshRule(field).op);
  });
});

describe('the ideas', () => {
  it('are whole: nothing blank, and only fields and orders the server has', () => {
    for (const { spec: s } of STARTERS) {
      for (const r of s.rules as SmartRule[]) {
        expect(isBlank(r)).toBe(false);
        expect(OPTIONS.fields.map((f) => f.id)).toContain(r.field);
      }
    }
  });
});

it('knows a smart one by its source', () => {
  expect(isSmartPlaylist({ source: 'soulsync_smart' })).toBe(true);
  expect(isSmartPlaylist({ source: 'soulsync' })).toBe(false);
  expect(isSmartPlaylist(null)).toBe(false);
});
