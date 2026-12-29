/**
 * how long until a release: "Out tomorrow", "Out in 14 days", and the day
 * itself when it's further off. empty once it's out, or when its day isn't
 * known: a year alone counts down to nothing.
 */

const DAY = 86_400_000;
const FAR = 60;

function parsed(date: string | null | undefined): Date | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(date ?? '');
  return m ? new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3])) : null;
}

/** whole days from today, 0 for one that's out or has no day */
export function daysUntil(date: string | null | undefined, now: Date = new Date()): number {
  const day = parsed(date);
  if (!day) return 0;
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  // rounded: a clock change makes a day an hour short
  const days = Math.round((day.getTime() - today.getTime()) / DAY);
  return Number.isFinite(days) ? Math.max(0, days) : 0;
}

export function outIn(date: string | null | undefined, now: Date = new Date()): string {
  const days = daysUntil(date, now);
  if (!days) return '';
  if (days === 1) return 'Out tomorrow';
  if (days <= FAR) return `Out in ${days} days`;
  const day = parsed(date)!;
  const shown: Intl.DateTimeFormatOptions = { month: 'short', day: 'numeric' };
  if (day.getFullYear() !== now.getFullYear()) shown.year = 'numeric';
  return `Out ${day.toLocaleDateString(undefined, shown)}`;
}
