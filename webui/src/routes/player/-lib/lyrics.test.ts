import { describe, expect, it } from 'vitest';

import {
  activeLine,
  applyPreviewOffset,
  hasNonLatinScript,
  hasSubLines,
  hasWordSync,
  parseLrc,
  stanzas,
  wordProgress,
} from './lyrics';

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

describe('enhanced karaoke lyrics (Wave 1)', () => {
  it('parses word timestamps, duet agents, and background vocals', () => {
    const lines = parseLrc(
      [
        '[00:10.00]v1:<00:10.00>Hello <00:10.80>world <00:11.60> [bg:<00:11.00>ooh <00:11.40>yeah]',
        '[00:13.00]v2:<00:13.00>Answer <00:13.50>me',
      ].join('\n'),
    );
    expect(hasWordSync(lines)).toBe(true);
    expect(lines[0].agent).toBe('v1');
    expect(lines[0].text).toBe('Hello world');
    expect(lines[0].words?.length).toBe(2);
    expect(lines[0].words?.[0]).toEqual({ time: 10, end: 10.8, text: 'Hello ' });
    expect(lines[0].bg?.text).toBe('ooh yeah');
    expect(lines[0].bg?.words?.length).toBe(2);
    expect(lines[1].agent).toBe('v2');
    expect(lines[1].text).toBe('Answer me');
  });

  it('computes karaoke word fill progress and live offset preview', () => {
    const w = { time: 10, end: 12, text: 'glow' };
    expect(wordProgress(w, 12, 9.5)).toBe(0);
    expect(wordProgress(w, 12, 11)).toBeCloseTo(0.5);
    expect(wordProgress(w, 12, 12.5)).toBe(1);

    const parsed = parseLrc('[00:10.00]<00:10.00>Hello <00:10.50>world');
    const shifted = applyPreviewOffset(parsed, 500);
    expect(shifted[0].time).toBeCloseTo(9.5);
    expect(shifted[0].words?.[0].time).toBeCloseTo(9.5);
    expect(shifted[0].words?.[1].time).toBeCloseTo(10.0);

    expect(hasNonLatinScript(parseLrc('[00:01.00]사랑해'))).toBe(true);
    expect(hasNonLatinScript(parseLrc('[00:01.00]hello'))).toBe(false);
  });
});
