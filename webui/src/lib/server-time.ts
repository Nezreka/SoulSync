/**
 * The server's times. SQLite writes UTC without saying so ("2026-12-23 19:44:01"),
 * and a browser takes such a text for its own time: hours off for most people.
 */
export function parseUtc(value: string | null | undefined): Date | null {
  if (!value) return null;
  const naive = NO_ZONE.exec(value);
  const d = new Date(naive ? `${naive[1]}T${naive[2]}Z` : value);
  return Number.isNaN(d.getTime()) ? null : d;
}

const NO_ZONE = /^(\d{4}-\d\d-\d\d)[ T](\d\d:\d\d(?::\d\d(?:\.\d+)?)?)$/;

/** "Dec 23, 11:44 AM" where the viewer is, with the year when it's another one */
export function stampText(value: string | null | undefined, now = new Date()): string {
  const d = parseUtc(value);
  if (!d) return '—';
  return d.toLocaleString([], {
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
    ...(d.getFullYear() === now.getFullYear() ? {} : { year: 'numeric' as const }),
  });
}
