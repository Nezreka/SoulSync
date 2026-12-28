/** the clocks */

/** "1:47", and "1:02:47" for a long one. what isn't known is dashes */
export function clockWords(seconds: number): string {
  if (!(seconds >= 0) || !Number.isFinite(seconds)) return '-:--';
  const s = Math.floor(seconds);
  const two = (n: number) => String(n).padStart(2, '0');
  const hours = Math.floor(s / 3600);
  const minutes = Math.floor(s / 60) % 60;
  return hours ? `${hours}:${two(minutes)}:${two(s % 60)}` : `${minutes}:${two(s % 60)}`;
}

/** a number on a glass display: which of its seven bars are lit, from the top,
 *  clockwise, the middle one last */
const LIT = [
  'ABCDEF',
  'BC',
  'ABGED',
  'ABGCD',
  'FGBC',
  'AFGCD',
  'AFGEDC',
  'ABC',
  'ABCDEFG',
  'AFGBCD',
];
export const litBars = (c: string) => (c === '-' ? 'G' : (LIT['0123456789'.indexOf(c)] ?? ''));
