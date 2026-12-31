/** a conversation as it's drawn: days, runs of one person, and what stands under the last one */

import type { ChatMessage, OutState } from './-messages.api';

/** what one person writes in this time hangs together */
const RUN = 5 * 60;

export type Line =
  | { kind: 'day'; key: string; at: number }
  | { kind: 'new'; key: string }
  | { kind: 'key'; key: string; at: number }
  | { kind: 'message'; key: string; message: ChatMessage; first: boolean; last: boolean };

const dayOf = (at: number) => new Date(at * 1000).toDateString();

export function linesOf(
  messages: ChatMessage[],
  /** the first one that was unread when it was opened */
  newFrom?: number | null,
  keyChangedAt?: number | null,
): Line[] {
  const out: Line[] = [];
  let keyLeft = keyChangedAt ?? null;
  messages.forEach((m, i) => {
    const before = messages[i - 1];
    const after = messages[i + 1];
    const newDay = !before || dayOf(before.at) !== dayOf(m.at);
    if (keyLeft !== null && m.at >= keyLeft) {
      if (before) out.push({ kind: 'key', key: 'key', at: keyLeft });
      keyLeft = null;
    }
    if (newDay) out.push({ kind: 'day', key: `day-${m.id}`, at: m.at });
    if (newFrom && m.n === newFrom) out.push({ kind: 'new', key: 'new' });
    const joins = (a: ChatMessage, b: ChatMessage) =>
      a.mine === b.mine && dayOf(a.at) === dayOf(b.at) && Math.abs(b.at - a.at) < RUN;
    out.push({
      kind: 'message',
      key: m.id,
      message: m,
      first: !before || !joins(before, m) || m.n === newFrom,
      last: !after || !joins(m, after) || after.n === newFrom,
    });
  });
  if (keyLeft !== null && messages.length) out.push({ kind: 'key', key: 'key', at: keyLeft });
  return out;
}

/** newest wins, in the order they stand on the server. what's still being sent goes last */
export function together(...lists: ChatMessage[][]): ChatMessage[] {
  const all = new Map<string, ChatMessage>();
  for (const list of lists) for (const m of list) all.set(m.id, m);
  return [...all.values()].sort((a, b) => a.n - b.n || a.at - b.at);
}

export const STATE_WORDS: Record<OutState, string> = {
  waiting: 'Waiting to be sent',
  sent: 'Sent',
  delivered: 'Delivered',
  read: 'Read',
  failed: 'Not sent',
  gone: "Not delivered. They haven't been online for 30 days",
};

export function dayName(at: number, now = Date.now()): string {
  const day = new Date(at * 1000);
  const start = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const ago = Math.round((start(new Date(now)) - start(day)) / 86_400_000);
  if (ago === 0) return 'Today';
  if (ago === 1) return 'Yesterday';
  if (ago > 1 && ago < 7) return day.toLocaleDateString(undefined, { weekday: 'long' });
  return day.toLocaleDateString(undefined, {
    weekday: 'short',
    day: 'numeric',
    month: 'long',
    ...(day.getFullYear() === new Date(now).getFullYear() ? {} : { year: 'numeric' }),
  });
}

export const timeOf = (at: number) =>
  new Date(at * 1000).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });

/** in the list: the time today, the day before that */
export const whenOf = (at: number, now = Date.now()) =>
  dayName(at, now) === 'Today' ? timeOf(at) : dayName(at, now);

export interface Piece {
  text: string;
  href?: string;
}

/** web addresses in what somebody wrote. only http and https ever become a link */
export function pieces(text: string): Piece[] {
  const out: Piece[] = [];
  let at = 0;
  for (const found of text.matchAll(/https?:\/\/[^\s<>"]+/gi)) {
    // the full stop after an address belongs to the sentence
    const href = found[0].replace(/[.,;:!?)\]}'’]+$/, '');
    let ok = false;
    try {
      ok = /^https?:$/.test(new URL(href).protocol);
    } catch {
      ok = false;
    }
    if (!ok) continue;
    if (found.index > at) out.push({ text: text.slice(at, found.index) });
    out.push({ text: href, href });
    at = found.index + href.length;
  }
  if (at < text.length) out.push({ text: text.slice(at) });
  return out;
}

/** only emoji, and a few of them: they're shown big */
export function onlyEmoji(text: string): boolean {
  const t = text.replace(/\s/g, '');
  if (!t || /[\p{L}\p{N}\p{P}]/u.test(t)) return false;
  if (!/^[\p{Extended_Pictographic}\p{Emoji_Component}\p{Emoji_Presentation}]+$/u.test(t))
    return false;
  return [...new Intl.Segmenter(undefined, { granularity: 'grapheme' }).segment(t)].length <= 3;
}
