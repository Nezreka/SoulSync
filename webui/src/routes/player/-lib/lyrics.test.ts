import { describe, expect, it } from 'vitest';

import { activeLine, hasSubLines, parseLrc, stanzas } from './lyrics';

describe('lyrics', () => {
  it('reads stamped lines, one per stamp, in order; tags are not lyrics', () => {
    const lines = parseLrc('[ti:Song]\n[00:12.50]second\n[00:01.00][01:00.00]chorus\n[00:05]third');
    expect(lines).toEqual([
      { time: 1, text: 'chorus' },
      { time: 5, text: 'third' },
      { time: 12.5, text: 'second' },
      { time: 60, text: 'chorus' },
    ]);
    expect(parseLrc(null)).toEqual([]);
  });

  it('knows the line being sung', () => {
    const lines = parseLrc('[00:01.00]a\n[00:05.00]b\n[00:09.00]c');
    expect(activeLine(lines, 0.5)).toBe(-1);
    expect(activeLine(lines, 1)).toBe(0);
    expect(activeLine(lines, 7)).toBe(1);
    expect(activeLine(lines, 99)).toBe(2);
  });

  it('splits plain lyrics into stanzas', () => {
    expect(stanzas('one\ntwo\n\nthree\r\n\r\nfour')).toEqual([['one', 'two'], ['three'], ['four']]);
  });
});

describe('bilingual lines', () => {
  it('lines on the same stamp are one line, the rest under it', () => {
    const lines = parseLrc(
      [
        '[00:10.00]君の名前',
        '[00:10.00]your name',
        '[00:12.50]また明日',
        '[00:12.50]see you tomorrow',
      ].join('\n'),
    );
    expect(lines).toEqual([
      { time: 10, text: '君の名前', sub: ['your name'] },
      { time: 12.5, text: 'また明日', sub: ['see you tomorrow'] },
    ]);
    expect(hasSubLines(lines)).toBe(true);
  });

  it('keeps a chorus on several stamps as separate lines, and plain files untouched', () => {
    const lines = parseLrc('[00:01.00][00:30.00]la la\n[00:05.00]verse');
    expect(lines.map((l) => [l.time, l.text, l.sub])).toEqual([
      [1, 'la la', undefined],
      [5, 'verse', undefined],
      [30, 'la la', undefined],
    ]);
    expect(hasSubLines(lines)).toBe(false);
  });

  it('a blank on the same stamp adds nothing, and a repeat is not its own translation', () => {
    expect(parseLrc('[00:02.00]\n[00:02.00]hello\n[00:02.00]hello')).toEqual([
      { time: 2, text: 'hello' },
    ]);
  });
});
