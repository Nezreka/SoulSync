import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';

import { installAsPlayer } from './install-as';

const manifest = (name: string) =>
  JSON.parse(readFileSync(resolve(process.cwd(), 'static', name), 'utf8')) as {
    start_url: string;
    scope: string;
    icons: { src: string }[];
  };
const href = () => document.querySelector('link[rel="manifest"]')?.getAttribute('href');

afterEach(() => document.querySelector('link[rel="manifest"]')?.remove());

describe('what an install opens', () => {
  it('is the player while the player is on screen, and the manager after', () => {
    document.head.insertAdjacentHTML(
      'beforeend',
      '<link rel="manifest" href="/music/static/manifest.json?v=12">',
    );
    const back = installAsPlayer();
    expect(href()).toBe('/music/static/player-manifest.json?v=12');
    back();
    expect(href()).toBe('/music/static/manifest.json?v=12');
  });

  it('does nothing on a page without one', () => {
    expect(() => installAsPlayer()()).not.toThrow();
  });

  it.each([
    ['manifest.json', '/music/'],
    ['player-manifest.json', '/music/player'],
  ])('%s starts inside what it covers, also under a path', (name, start) => {
    const file = new URL(`http://host/music/static/${name}`);
    const m = manifest(name);
    const opens = new URL(m.start_url, file).pathname;
    expect(opens).toBe(start);
    expect(opens.startsWith(new URL(m.scope, file).pathname)).toBe(true);
    for (const icon of m.icons) readFileSync(resolve(process.cwd(), 'static', icon.src));
  });
});
