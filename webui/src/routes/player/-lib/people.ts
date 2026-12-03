/** person pages: a filmography read for people, not for a database */

import type { PersonCredit } from '../-player.types';

/** one card per title: a person can be in a show as several roles */
export function dedupeCredits(credits: PersonCredit[]): PersonCredit[] {
  const seen = new Map<string, PersonCredit>();
  for (const c of credits) {
    const key = `${c.kind}:${c.tmdb_id}`;
    const prev = seen.get(key);
    if (!prev) {
      seen.set(key, { ...c });
      continue;
    }
    if (c.role && !(prev.role ?? '').includes(c.role))
      prev.role = [prev.role, c.role].filter(Boolean).join(', ');
    if (c.jobs?.length) prev.jobs = [...(prev.jobs ?? []), ...c.jobs];
  }
  return [...seen.values()];
}

export function yearOf(c: { year?: number | string | null }): number {
  return Number.parseInt(String(c.year ?? ''), 10) || 0;
}

/** every department a credit is in: Acting, Directing, Writing, Production... */
export function departmentsOf(c: PersonCredit): string[] {
  const out = (c.jobs ?? []).map((j) => j.department).filter(Boolean);
  if (!out.length) out.push(c.department ?? 'Acting');
  return [...new Set(out)];
}

/** what they did in one department, for the card's subtitle */
export function roleIn(c: PersonCredit, department: string | null): string | null {
  if (!department) return c.role ?? null;
  const roles = (c.jobs ?? []).filter((j) => j.department === department).map((j) => j.role);
  const words = [...new Set(roles.filter(Boolean))].join(', ');
  return words || (c.department === department ? (c.role ?? null) : null);
}

/** the department tabs, biggest first, acting always first when it's there */
export function departmentTabs(credits: PersonCredit[]): { department: string; count: number }[] {
  const counts = new Map<string, number>();
  for (const c of credits)
    for (const d of departmentsOf(c)) counts.set(d, (counts.get(d) ?? 0) + 1);
  return [...counts.entries()]
    .map(([department, count]) => ({ department, count }))
    .sort(
      (a, b) =>
        Number(b.department === 'Acting') - Number(a.department === 'Acting') ||
        b.count - a.count ||
        a.department.localeCompare(b.department),
    );
}

export type CreditSort = 'newest' | 'oldest' | 'popular' | 'rated';
export type CreditShow = 'all' | 'owned' | 'missing' | 'movie' | 'show';

/** a score worth comparing: a 10 from four votes isn't their best work */
export const RATED_MIN_VOTES = 50;

function dateKey(c: PersonCredit): string {
  // no date yet sorts as the newest thing: it hasn't come out
  return c.date ?? (c.year ? `${c.year}-00-00` : '9999-99-99');
}

function ratedScore(c: PersonCredit): number {
  return (c.votes ?? 0) >= RATED_MIN_VOTES ? (c.rating ?? 0) : 0;
}

export function sortCredits(credits: PersonCredit[], sort: CreditSort): PersonCredit[] {
  const out = credits.slice();
  if (sort === 'popular') out.sort((a, b) => (b.popularity ?? 0) - (a.popularity ?? 0));
  else if (sort === 'rated')
    out.sort((a, b) => ratedScore(b) - ratedScore(a) || (b.votes ?? 0) - (a.votes ?? 0));
  else if (sort === 'oldest') out.sort((a, b) => dateKey(a).localeCompare(dateKey(b)));
  else out.sort((a, b) => dateKey(b).localeCompare(dateKey(a)));
  return out;
}

export function filterCredits(
  credits: PersonCredit[],
  department: string | null,
  show: CreditShow,
): PersonCredit[] {
  return credits.filter((c) => {
    if (department && !departmentsOf(c).includes(department)) return false;
    if (show === 'owned') return !!c.library_id;
    if (show === 'missing') return !c.library_id;
    if (show === 'movie' || show === 'show') return c.kind === show;
    return true;
  });
}

/** age at death, or today. null without a birthday */
export function ageOf(birthday?: string | null, deathday?: string | null, now = new Date()) {
  if (!birthday) return null;
  const [by, bm, bd] = birthday.split('-').map(Number);
  const end = deathday ? deathday.split('-').map(Number) : null;
  const [ey, em, ed] = end ?? [now.getFullYear(), now.getMonth() + 1, now.getDate()];
  if (!by || !ey) return null;
  let age = ey - by;
  if ((em ?? 0) < (bm ?? 0) || ((em ?? 0) === (bm ?? 0) && (ed ?? 0) < (bd ?? 0))) age -= 1;
  return age >= 0 ? age : null;
}

/** career at a glance, from the filmography alone */
export function careerOf(credits: PersonCredit[]) {
  const released = credits.filter((c) => !c.upcoming);
  const years = released.map(yearOf).filter((y) => y > 1800);
  const best = released
    .filter((c) => (c.votes ?? 0) >= RATED_MIN_VOTES && (c.rating ?? 0) > 0)
    .sort((a, b) => (b.rating ?? 0) - (a.rating ?? 0) || (b.votes ?? 0) - (a.votes ?? 0))[0];
  return {
    first: years.length ? Math.min(...years) : null,
    last: years.length ? Math.max(...years) : null,
    movies: credits.filter((c) => c.kind === 'movie').length,
    shows: credits.filter((c) => c.kind === 'show').length,
    upcoming: credits.filter((c) => c.upcoming).length,
    best: best ?? null,
  };
}

/** "1994–2024", or "1994–now" for someone still working */
export function yearsActive(
  first: number | null,
  last: number | null,
  alive = true,
  now = new Date(),
) {
  if (!first || !last) return null;
  if (first === last) return String(first);
  return alive && last >= now.getFullYear() - 1 ? `${first}–now` : `${first}–${last}`;
}
