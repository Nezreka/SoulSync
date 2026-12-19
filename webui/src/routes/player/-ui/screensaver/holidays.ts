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

// each holiday runs about two weeks with the day in the middle (Boulder,
// Dec 16). christmas and new year would overlap, so christmas keeps
// dec 18-28 and the new year fireworks take dec 29-jan 4. the shield
// (CityLogic.season) and the roku (cySeason) use these same windows
export const HOLIDAYS: HolidayDef[] = [
  // the christmas stretch: the sleigh flies, the street wears its
  // lights, snow falls whether the weather set up or not
  { id: 'christmas', ranges: [[1218, 1228]] },
  // halloween: an orange moon, bats, a greener sea
  { id: 'halloween', ranges: [[1024, 1107]] },
  // fireworks nights: new year and the fourth of july
  {
    id: 'fireworks',
    ranges: [
      [1229, 104],
      [627, 711],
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
  // US Thanksgiving is the fourth Thursday of November: the week before
  // it through the week after
  const md = mdOf(date);
  if (md >= 1101 && md <= 1231) {
    const first = new Date(date.getFullYear(), 10, 1).getDay();
    const day = 1 + ((4 - first + 7) % 7) + 21;
    const at = new Date(date.getFullYear(), 10, day);
    const today = new Date(date.getFullYear(), date.getMonth(), date.getDate());
    const off = Math.round((today.getTime() - at.getTime()) / 86400000);
    if (off >= -7 && off <= 7) return 'thanksgiving';
  }
  for (const h of HOLIDAYS) {
    if (h.ranges.some((r) => inRange(md, r))) return h.id;
  }
  return null;
}
