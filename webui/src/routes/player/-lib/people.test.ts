/**
 * the person page's filmography logic: department tabs from every job a
 * person had (an actor who produced files under both), the sorts, the
 * filters, career at a glance and an age that doesn't round up early.
 */

import { describe, expect, it } from 'vitest';

import type { PersonCredit } from '../-player.types';

import {
  ageOf,
  careerOf,
  dedupeCredits,
  departmentTabs,
  filterCredits,
  roleIn,
  sortCredits,
  yearsActive,
} from './people';

const c = (over: Partial<PersonCredit>): PersonCredit => ({
  kind: 'movie',
  tmdb_id: 1,
  title: 'T',
  ...over,
});

const fight = c({
  tmdb_id: 550,
  title: 'Fight Club',
  date: '1999-10-15',
  year: '1999',
  role: 'Tyler',
  department: 'Acting',
  jobs: [
    { department: 'Acting', role: 'Tyler' },
    { department: 'Production', role: 'Producer' },
  ],
  rating: 8.4,
  votes: 30000,
  popularity: 50,
  library_id: 7,
});
const moneyball = c({
  tmdb_id: 60308,
  title: 'Moneyball',
  date: '2011-09-22',
  year: '2011',
  department: 'Production',
  role: 'Producer',
  jobs: [{ department: 'Production', role: 'Producer' }],
  rating: 7.2,
  votes: 5000,
  popularity: 90,
});
const friends = c({
  kind: 'show',
  tmdb_id: 1668,
  title: 'Friends',
  date: '1994-09-22',
  year: '1994',
  role: 'Will',
  department: 'Acting',
  rating: 9.9,
  votes: 3,
  popularity: 10,
});
const later = c({ tmdb_id: 9, title: 'Later', date: '2099-01-01', year: '2099', upcoming: true });
const all = [fight, moneyball, friends, later];

describe('person filmography', () => {
  it('tabs count every job a title has, acting first', () => {
    expect(departmentTabs(all)).toEqual([
      { department: 'Acting', count: 3 },
      { department: 'Production', count: 2 },
    ]);
  });

  it('filters by department and by owned, missing, movies, tv', () => {
    expect(filterCredits(all, 'Production', 'all').map((x) => x.title)).toEqual([
      'Fight Club',
      'Moneyball',
    ]);
    expect(filterCredits(all, null, 'owned').map((x) => x.title)).toEqual(['Fight Club']);
    expect(filterCredits(all, null, 'missing')).toHaveLength(3);
    expect(filterCredits(all, null, 'show').map((x) => x.title)).toEqual(['Friends']);
  });

  it('names the job for the tab it sits in', () => {
    expect(roleIn(fight, 'Production')).toBe('Producer');
    expect(roleIn(fight, 'Acting')).toBe('Tyler');
    expect(roleIn(fight, null)).toBe('Tyler');
  });

  it('sorts newest with the undated and upcoming first, and by score on real votes only', () => {
    expect(sortCredits(all, 'newest').map((x) => x.title)).toEqual([
      'Later',
      'Moneyball',
      'Fight Club',
      'Friends',
    ]);
    expect(sortCredits(all, 'oldest')[0].title).toBe('Friends');
    expect(sortCredits(all, 'popular')[0].title).toBe('Moneyball');
    // friends' 9.9 is three votes: it doesn't beat fight club
    expect(
      sortCredits(all, 'rated')
        .map((x) => x.title)
        .slice(0, 2),
    ).toEqual(['Fight Club', 'Moneyball']);
  });

  it('career: years from released work, counts, best rated on real votes', () => {
    const k = careerOf(all);
    expect([k.first, k.last, k.movies, k.shows, k.upcoming]).toEqual([1994, 2011, 3, 1, 1]);
    expect(k.best?.title).toBe('Fight Club');
  });

  it('dedupe keeps every job of a title listed twice', () => {
    const twice = dedupeCredits([
      c({ tmdb_id: 5, role: 'A', jobs: [{ department: 'Acting', role: 'A' }] }),
      c({ tmdb_id: 5, role: 'B', jobs: [{ department: 'Writing', role: 'B' }] }),
    ]);
    expect(twice).toHaveLength(1);
    expect(departmentTabs(twice).map((t) => t.department)).toEqual(['Acting', 'Writing']);
  });

  it('age turns over on the birthday, not before', () => {
    const now = new Date(2026, 11, 2);
    expect(ageOf('1963-12-18', null, now)).toBe(62);
    expect(ageOf('1963-12-02', null, now)).toBe(63);
    expect(ageOf('1955-02-24', '2011-10-05', now)).toBe(56);
    expect(ageOf(null)).toBeNull();
  });

  it('years active says now for someone still working', () => {
    const now = new Date(2026, 11, 2);
    expect(yearsActive(1987, 2026, true, now)).toBe('1987–now');
    expect(yearsActive(1987, 2011, false, now)).toBe('1987–2011');
    expect(yearsActive(2001, 2001, true, now)).toBe('2001');
    expect(yearsActive(null, null)).toBeNull();
  });
});
