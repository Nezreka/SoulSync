import { describe, expect, it } from 'vitest';

import type { ChatMessage } from './-messages.api';

import { dayName, linesOf, onlyEmoji, pieces, together } from './-talk';

const NOON = new Date(2026, 11, 30, 12, 0).getTime() / 1000;
const msg = (n: number, more: Partial<ChatMessage> = {}): ChatMessage => ({
  id: `m${n}`,
  n,
  mine: false,
  kind: 'text',
  text: String(n),
  at: NOON + n,
  state: null,
  why_not: null,
  ...more,
});

describe('a conversation as it is drawn', () => {
  it('names each day once, and holds together what one person wrote in a row', () => {
    const lines = linesOf([
      msg(1, { at: NOON - 86_400 }),
      msg(2),
      msg(3),
      msg(4, { mine: true }),
      msg(5, { mine: true, at: NOON + 3600 }),
    ]);
    expect(lines.map((l) => (l.kind === 'message' ? l.message.n : l.kind))).toEqual([
      'day',
      1,
      'day',
      2,
      3,
      4,
      5,
    ]);
    const runs = lines.flatMap((l) => (l.kind === 'message' ? [[l.first, l.last]] : []));
    expect(runs).toEqual([
      [true, true],
      [true, false],
      [false, true],
      [true, true],
      [true, true],
    ]);
  });

  it('says where the new ones start, and when a safety code changed', () => {
    const kinds = (lines: ReturnType<typeof linesOf>) =>
      lines.map((l) => (l.kind === 'message' ? l.message.n : l.kind));
    expect(kinds(linesOf([msg(1), msg(2)], 2))).toEqual(['day', 1, 'new', 2]);
    expect(kinds(linesOf([msg(1), msg(5)], null, NOON + 3))).toEqual(['day', 1, 'key', 5]);
    expect(kinds(linesOf([msg(1)], null, NOON + 3))).toEqual(['day', 1, 'key']);
    // before anything that's still here: nothing to say
    expect(kinds(linesOf([msg(1)], null, NOON - 3))).toEqual(['day', 1]);
  });

  it('the newest word on a message wins, in the order of the server', () => {
    const all = together(
      [msg(1), msg(3, { mine: true, state: 'sent' })],
      [msg(3, { mine: true, state: 'read' }), msg(2)],
    );
    expect(all.map((m) => [m.n, m.state])).toEqual([
      [1, null],
      [2, null],
      [3, 'read'],
    ]);
  });

  it('days the way you say them', () => {
    const now = NOON * 1000;
    expect(dayName(NOON, now)).toBe('Today');
    expect(dayName(NOON - 86_400, now)).toBe('Yesterday');
    expect(dayName(NOON - 3 * 86_400, now)).toMatch(/^\p{L}+$/u);
    expect(dayName(NOON - 400 * 86_400, now)).toContain('2025');
  });
});

describe('what somebody else wrote is text', () => {
  it('only http and https become a link', () => {
    expect(pieces('see https://a.example/x?y=1. ok')).toEqual([
      { text: 'see ' },
      { text: 'https://a.example/x?y=1', href: 'https://a.example/x?y=1' },
      { text: '. ok' },
    ]);
    for (const bad of [
      'javascript:alert(1)',
      'data:text/html,x',
      'file:///etc/passwd',
      '<a href="x">',
      'https://',
    ])
      expect(pieces(bad)).toEqual([{ text: bad }]);
    // nothing gets lost or doubled around them
    const text = '(http://b.example) https://c.example/<b> and http://d.example!';
    expect(
      pieces(text)
        .map((p) => p.text)
        .join(''),
    ).toBe(text);
  });

  it('a few emoji alone are big, everything else is a sentence', () => {
    for (const big of ['🎵', '👍🏽', '👨‍👩‍👧', '🎵 🎶', '❤️']) expect(onlyEmoji(big)).toBe(true);
    for (const not of ['', 'hi 🎵', '123', '#', '…', '🎵🎵🎵🎵'])
      expect(onlyEmoji(not)).toBe(false);
  });
});
