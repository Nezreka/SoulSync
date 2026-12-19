/**
 * how the header search ranks what it finds. everything is matched on a
 * folded form (no accents, no punctuation, "&" is "and"), so "amelie"
 * finds "Amélie", "spiderman" finds "Spider-Man", and "jay z" finds
 * "JAY-Z". a leading "the" never matters.
 *
 * best to worst: the whole title, the start of the title, the start of a
 * word, all of the words anywhere, a run inside, then a typo or two away.
 * a year in the query ("alien 1979") counts toward the title that has it.
 */

export interface Query {
  /** the folded words without the year */
  text: string;
  words: string[];
  year: number | null;
}

// a title is folded once, not once a keystroke: search scored every field of
// every movie, show, song and game on each key, and folding (a unicode
// normalize and four regexes) was most of the 140-600 ms a key took on a
// big library. bounded: past the limit it starts over
const FOLD_CACHE_MAX = 150_000;
const foldCache = new Map<string, string>();
const wordsCache = new Map<string, { words: string[]; squashed: string; masks: number[] }>();

/** the letters (and digits) a word has, as bits: a cheap test for "too far
 *  apart to be a typo" before the edit distance */
function letterMask(word: string): number {
  let m = 0;
  for (let i = 0; i < word.length; i++) {
    const c = word.charCodeAt(i);
    if (c >= 97 && c <= 122) m |= 1 << (c - 97);
    else if (c >= 48 && c <= 57) m |= 1 << (26 + ((c - 48) % 6));
    else m |= 1 << 31;
  }
  return m;
}

function bits(n: number): number {
  let x = n - ((n >>> 1) & 0x55555555);
  x = (x & 0x33333333) + ((x >>> 2) & 0x33333333);
  return (((x + (x >>> 4)) & 0x0f0f0f0f) * 0x01010101) >>> 24;
}

/** lowercase, accents off, punctuation to spaces, "&" to "and", no leading "the" */
export function fold(value: string | null | undefined): string {
  if (!value) return '';
  const hit = foldCache.get(value);
  if (hit !== undefined) return hit;
  if (foldCache.size >= FOLD_CACHE_MAX) foldCache.clear();
  const out = foldNow(value);
  foldCache.set(value, out);
  return out;
}

function foldNow(value: string): string {
  return value
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .replace(/&/g, ' and ')
    .replace(/['’`]/g, '')
    .replace(/[^\p{L}\p{N}]+/gu, ' ')
    .trim()
    .replace(/^the /, '');
}

/** the same text with its spaces gone: "spider man" matches "spiderman" */
const squash = (value: string) => value.replace(/ /g, '');

/** a folded title's words and squashed form, worked out once */
function shape(folded: string): { words: string[]; squashed: string; masks: number[] } {
  const hit = wordsCache.get(folded);
  if (hit) return hit;
  if (wordsCache.size >= FOLD_CACHE_MAX) wordsCache.clear();
  const words = folded.split(' ');
  const out = { words, squashed: squash(folded), masks: words.map(letterMask) };
  wordsCache.set(folded, out);
  return out;
}

export function parseQuery(raw: string): Query {
  const folded = fold(raw);
  const match = /(?:^| )((?:18|19|20)\d\d)$/.exec(folded);
  const year = match && folded !== match[1] ? Number(match[1]) : null;
  const text = year ? folded.slice(0, match!.index).trim() : folded;
  return { text, words: text ? text.split(' ') : [], year };
}

/** levenshtein with an early exit once it's past max */
export function editDistance(a: string, b: string, max = 2): number {
  if (Math.abs(a.length - b.length) > max) return max + 1;
  let prev = Array.from({ length: b.length + 1 }, (_, i) => i);
  for (let i = 1; i <= a.length; i++) {
    const row = [i];
    let best = i;
    for (let j = 1; j <= b.length; j++) {
      const cost = a[i - 1] === b[j - 1] ? 0 : 1;
      row[j] = Math.min(prev[j] + 1, row[j - 1] + 1, prev[j - 1] + cost);
      best = Math.min(best, row[j]);
    }
    if (best > max) return max + 1;
    prev = row;
  }
  return prev[b.length];
}

/** a word in the query is "close" to a word in the title: a typo away.
 *  each letter of the query a word lacks costs at least one edit, so a word
 *  missing more of them than the typos allowed is skipped unmeasured */
function closeWord(q: string, words: string[], masks?: number[]): boolean {
  if (q.length < 4) return false;
  const max = q.length >= 8 ? 2 : 1;
  const qm = letterMask(q);
  return words.some((w, i) => {
    const missing = bits(qm & ~(masks ? masks[i] : letterMask(w)));
    return (
      (missing <= max && editDistance(q, w, max) <= max) ||
      (missing <= 1 && w.length > q.length && editDistance(q, w.slice(0, q.length), 1) <= 1)
    );
  });
}

/**
 * how well one field matches, 0 for no match. 100 is the whole title.
 */
export function scoreText(value: string | null | undefined, q: Query): number {
  if (!q.text) return 0;
  const t = fold(value);
  if (!t) return 0;
  const { words, squashed } = shape(t);
  const qSquashed = shape(q.text).squashed;
  if (t === q.text || squashed === qSquashed) return 100;
  if (t.startsWith(q.text)) return 80;
  if (words.some((w) => w.startsWith(q.text))) return 65;
  if (q.words.length > 1 && q.words.every((qw) => words.some((w) => w.startsWith(qw)))) return 55;
  if (t.includes(q.text) || squashed.includes(qSquashed)) return 45;
  const { masks } = shape(t);
  if (q.words.every((qw) => words.some((w) => w.startsWith(qw)) || closeWord(qw, words, masks)))
    return 25;
  return 0;
}

/**
 * a hit's score from its fields: the main one counts in full, the others
 * (an artist on an album, a channel on a video) a little less. a matching
 * year lifts it; a different year for a query that names one sinks it.
 */
export function scoreHit(
  q: Query,
  main: string | null | undefined,
  others: (string | null | undefined)[] = [],
  year?: number | string | null,
): number {
  let best = scoreText(main, q);
  for (const other of others) best = Math.max(best, scoreText(other, q) * 0.7);
  // Multi-word cross-field queries (e.g. "aether virtual mage" or "virtual mage aether"):
  // match when all words appear across title + artist/album/channel combined.
  if (q.words.length > 1 && others.length > 0) {
    const combined = [main, ...others].filter(Boolean).join(' ');
    best = Math.max(best, scoreText(combined, q) * 0.85);
  }
  if (!best) return 0;
  // among equals, the shorter title is the closer one ("Alien" before "Alien Nation")
  best -= Math.min(fold(main).length / 200, 0.9);
  if (q.year) {
    const y = Number(year);
    if (y === q.year) best += 30;
    else if (y) best -= 20;
  }
  return best;
}

/** best first; ties keep their order (the caller's own ranking: popularity, recency) */
export function rank<T>(items: readonly T[], score: (item: T) => number, limit = Infinity): T[] {
  return items
    .map((item, i) => ({ item, i, s: score(item) }))
    .filter((x) => x.s > 0)
    .sort((a, b) => b.s - a.s || a.i - b.i)
    .slice(0, limit)
    .map((x) => x.item);
}
