/**
 * synced lyrics (LRC & enhanced LRC): the lines and their times, word-by-word
 * karaoke timings, duet vocal agents (v1/v2), background vocals ([bg:...]),
 * bilingual sub-lines, and live offset previews. pure.
 */

export interface LyricWord {
  time: number;
  end?: number;
  text: string;
}

export interface LyricBackground {
  text: string;
  words?: LyricWord[];
}

export interface LyricLine {
  time: number;
  text: string;
  /** word-by-word karaoke timings from enhanced LRC (<mm:ss.xx>) */
  words?: LyricWord[];
  /** duet vocal agent (v1 = lead, v2 = second singer) */
  agent?: 'v1' | 'v2';
  /** background vocal line/span ([bg:...]) */
  bg?: LyricBackground;
  /** more lines on the same stamp: a translation, a romanisation */
  sub?: string[];
}

/** two stamps this close are the same moment (LRC writes hundredths) */
const SAME_STAMP = 0.005;

const STAMP = /\[(\d+):(\d+(?:\.\d+)?)\]/g;
const WORD_STAMP = /<(\d+):(\d+(?:\.\d+)?)>/g;
const AGENT_PREFIX = /^(v[12])\s*:\s*/i;
const BG_SPAN = /\[bg:\s*(.*?)\]\s*$/i;
const NON_LATIN =
  /[\u3040-\u309F\u30A0-\u30FF\u3400-\u4DBF\u4E00-\u9FFF\uAC00-\uD7AF\u0400-\u04FF\u0370-\u03FF\u0600-\u06FF\u0E00-\u0E7F]/;

function parseWords(body: string): { text: string; words?: LyricWord[] } {
  const matches = [...body.matchAll(WORD_STAMP)];
  if (!matches.length) return { text: body.trim() };

  const words: LyricWord[] = [];
  const prefix = body.slice(0, matches[0].index ?? 0);
  for (let i = 0; i < matches.length; i += 1) {
    const m = matches[i];
    const start = Number.parseInt(m[1], 10) * 60 + Number.parseFloat(m[2]);
    if (!Number.isFinite(start)) continue;
    const contentStart = (m.index ?? 0) + m[0].length;
    const contentEnd = i + 1 < matches.length ? (matches[i + 1].index ?? body.length) : body.length;
    let chunk = body.slice(contentStart, contentEnd);
    if (i === 0 && prefix.trim()) chunk = prefix + chunk;

    if (!chunk) {
      if (words.length && words[words.length - 1].end === undefined) {
        words[words.length - 1].end = start;
      }
      continue;
    }
    if (words.length && words[words.length - 1].end === undefined) {
      words[words.length - 1].end = start;
    }
    words.push({ time: start, text: chunk });
  }

  const text = words
    .map((w) => w.text)
    .join('')
    .trim();
  return words.length ? { text, words } : { text: body.trim() };
}

export function parseLrc(synced: string | null | undefined): LyricLine[] {
  const out: LyricLine[] = [];
  if (!synced) return out;
  for (const raw of synced.split(/\r?\n/)) {
    const stamps: number[] = [];
    for (const m of raw.matchAll(STAMP)) {
      const minutes = Number.parseInt(m[1], 10);
      const seconds = Number.parseFloat(m[2]);
      if (Number.isFinite(minutes) && Number.isFinite(seconds)) stamps.push(minutes * 60 + seconds);
    }
    if (!stamps.length) continue;
    let body = raw.replace(STAMP, '').trim();

    let agent: 'v1' | 'v2' | undefined;
    const mAgent = AGENT_PREFIX.exec(body);
    if (mAgent) {
      agent = mAgent[1].toLowerCase() as 'v1' | 'v2';
      body = body.slice(mAgent[0].length).trim();
    }

    let bg: LyricBackground | undefined;
    const mBg = BG_SPAN.exec(body);
    if (mBg) {
      const bgParsed = parseWords(mBg[1].trim());
      body = body.slice(0, mBg.index).trim();
      if (bgParsed.text) {
        bg = bgParsed.words
          ? { text: bgParsed.text, words: bgParsed.words }
          : { text: bgParsed.text };
      }
    }

    const parsed = parseWords(body);
    for (const time of stamps) {
      const line: LyricLine = { time, text: parsed.text };
      if (parsed.words) line.words = parsed.words;
      if (agent) line.agent = agent;
      if (bg) line.bg = bg;
      out.push(line);
    }
  }
  out.sort((a, b) => a.time - b.time); // stable: a file's own order stays
  const grouped: LyricLine[] = [];
  for (const line of out) {
    const last = grouped[grouped.length - 1];
    if (last && Math.abs(line.time - last.time) < SAME_STAMP) {
      if (!line.text && !line.bg) continue;
      if (!last.text && line.text) {
        last.text = line.text;
        if (line.words) last.words = line.words;
        if (line.agent && !last.agent) last.agent = line.agent;
      } else if (line.text && line.text !== last.text) {
        last.sub = [...(last.sub ?? []), line.text];
      }
      if (line.bg && !last.bg) last.bg = line.bg;
      continue;
    }
    grouped.push({ ...line });
  }
  return grouped;
}

/** any line carries a translation */
export function hasSubLines(lines: readonly LyricLine[]): boolean {
  return lines.some((l) => !!l.sub?.length);
}

/** any line carries word-by-word karaoke timing */
export function hasWordSync(lines: readonly LyricLine[]): boolean {
  return lines.some((l) => !!l.words?.length);
}

/** any line contains non-Latin script (Japanese, Korean, Chinese, Cyrillic, etc.) */
export function hasNonLatinScript(lines: readonly LyricLine[]): boolean {
  return lines.some((l) => NON_LATIN.test(l.text));
}

/** the line being sung at ``t`` (the last one started), or -1 before the first */
export function activeLine(lines: readonly LyricLine[], t: number): number {
  let lo = 0;
  let hi = lines.length - 1;
  let found = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (lines[mid].time <= t) {
      found = mid;
      lo = mid + 1;
    } else hi = mid - 1;
  }
  return found;
}

/** fill progress (0..1) of a single karaoke word at playback time ``now`` */
export function wordProgress(word: LyricWord, fallbackEnd: number, now: number): number {
  if (now <= word.time) return 0;
  const end = word.end !== undefined && word.end > word.time ? word.end : fallbackEnd;
  const dur = Math.max(0.08, end - word.time);
  if (now >= word.time + dur) return 1;
  return (now - word.time) / dur;
}

/** shift all line and word timestamps for a live timing-offset preview (positive = earlier) */
export function applyPreviewOffset(lines: readonly LyricLine[], offsetMs: number): LyricLine[] {
  if (!offsetMs) return lines as LyricLine[];
  const shift = offsetMs / 1000;
  const clamp = (t: number) => Math.max(0, t - shift);
  return lines.map((line) => {
    const next: LyricLine = { ...line, time: clamp(line.time) };
    if (line.words) {
      next.words = line.words.map((w) => ({
        ...w,
        time: clamp(w.time),
        end: w.end !== undefined ? clamp(w.end) : undefined,
      }));
    }
    if (line.bg) {
      next.bg = {
        ...line.bg,
        words: line.bg.words?.map((w) => ({
          ...w,
          time: clamp(w.time),
          end: w.end !== undefined ? clamp(w.end) : undefined,
        })),
      };
    }
    return next;
  });
}

/** plain lyrics as stanzas: blank lines split them */
export function stanzas(plain: string | null | undefined): string[][] {
  if (!plain) return [];
  return plain
    .split(/\r?\n\s*\r?\n/)
    .map((block) =>
      block
        .split(/\r?\n/)
        .map((l) => l.trim())
        .filter(Boolean),
    )
    .filter((block) => block.length > 0);
}
