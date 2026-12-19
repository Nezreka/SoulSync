import { describe, expect, it } from 'vitest';

import { availableCommands, parseSlash, slashMatches } from './-chat.slash';

describe('slash commands', () => {
  it('reads a command and its words', () => {
    expect(parseSlash('/topic  new music friday ')).toEqual({
      cmd: 'topic',
      arg: 'new music friday',
    });
    expect(parseSlash('/np')).toEqual({ cmd: 'np', arg: '' });
    expect(parseSlash('hello /np')).toBeNull();
    expect(parseSlash('/R')).toBeNull();
  });

  it('offers only what the page can run, while a single word is typed', () => {
    const some = availableCommands(new Set(['np', 'poll', 'pin']));
    expect(some.map((c) => c.c)).toEqual(['/np', '/poll', '/pin']);
    expect(slashMatches('/p', some).map((c) => c.c)).toEqual(['/poll', '/pin']);
    expect(slashMatches('/poll x', some)).toEqual([]);
    expect(slashMatches('hi', some)).toEqual([]);
  });
});
