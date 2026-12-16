/**
 * the saver's holiday calendar: pure date math over the local date,
 * data-driven so a new holiday is a new table row plus whatever the
 * scenes and engine do with its id. a holiday is a set of month-day
 * ranges; a range may wrap the year boundary (a start after its end
 * runs into january). the first matching row wins.
 */

export type HolidayId = 'christmas' | 'halloween' | 'fireworks' | 'thanksgiving';

interface HolidayDef {
  id: HolidayId;
  /** [start, end] month-day pairs, inclusive; md = month * 100 + day */
  ranges: [number, number][];
}

export const HOLIDAYS: HolidayDef[] = [
  // the christmas stretch: the sleigh flies, the street wears its
  // lights, snow falls whether the weather set up or not
  { id: 'christmas', ranges: [[1218, 1226]] },
  // halloween: an orange moon, bats, a greener sea
  { id: 'halloween', ranges: [[1029, 1031]] },
  // fireworks nights: new year and the fourth of july
  {
    id: 'fireworks',
    ranges: [
      [1231, 1231],
      [101, 101],
      [704, 704],
    ],
  },
];

const mdOf = (date: Date) => (date.getMonth() + 1) * 100 + date.getDate();

function inRange(md: number, [start, end]: [number, number]): boolean {
  // a range whose start falls after its end wraps the year boundary
  return start <= end ? md >= start && md <= end : md >= start || md <= end;
}

/** the holiday a local date falls in, or null on an ordinary day */
export function holidayFor(date: Date): HolidayId | null {
  // US Thanksgiving is the fourth Thursday of November.
  const md = mdOf(date);
  if (md >= 1122 && md <= 1128 && date.getDay() === 4) return 'thanksgiving';
  for (const h of HOLIDAYS) {
    if (h.ranges.some((r) => inRange(md, r))) return h.id;
  }
  return null;
}
