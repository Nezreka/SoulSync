import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

/**
 * A removal waits on its Undo for some seconds, and the server takes it off
 * the list of whoever is signed in when it arrives. So everything that changes
 * who that is sends the waiting ones first.
 */
const read = (p: string) => readFileSync(resolve(process.cwd(), p), 'utf8').replace(/\r\n/g, '\n');

function sendsFirst(source: string, call: RegExp, finish: string): boolean[] {
  return [...source.matchAll(call)].map((m) =>
    source.slice(Math.max(0, m.index - 160), m.index).includes(finish),
  );
}

describe('what waits on Undo is sent before the profile changes', () => {
  it.each([
    ['static/init.js', /fetch\('\/api\/(profiles\/select|auth\/logout)'/g, 'pfFinishRemovals()', 3],
    ['src/routes/player/-player.api.ts', /post\('profiles\/select'/g, 'finishRemovals?.()', 1],
    ['src/routes/player/-ui/profiles.tsx', /\/api\/auth\/logout/g, 'finishRemovals?.()', 1],
  ])('%s', (file, call, finish, places) => {
    expect(sendsFirst(read(file), call, finish)).toEqual(Array(places).fill(true));
  });
});
