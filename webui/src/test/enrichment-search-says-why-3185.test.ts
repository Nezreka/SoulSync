import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { extractFunction } from './vanilla-extract';

/**
 * the enrichment manager's own match window is a classic script: a refused
 * search says why there too, and its link works on a server under a path (#3185).
 */
const SOURCE = readFileSync(resolve(process.cwd(), 'static/enrichment-manager.js'), 'utf8');

type Search = (
  service: string,
  type: string,
  id: number,
  query: string,
  box: HTMLElement,
  overlay: HTMLElement,
) => Promise<void>;

async function search(answer: object): Promise<HTMLElement> {
  vi.stubGlobal('fetch', async () => new Response(JSON.stringify(answer)));
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  const run = new Function(
    `${extractFunction('_emEscape', SOURCE)}\n${extractFunction('_emRunMatchSearch', SOURCE)}\nreturn _emRunMatchSearch;`,
  )() as Search;
  const box = document.createElement('div');
  await run('discogs', 'artist', 1, 'I Marc 4', box, document.createElement('div'));
  return box;
}

const refused = { success: false, why: 'not_set_up', error: "Discogs isn't set up yet." };

afterEach(() => vi.unstubAllGlobals());

describe("the enrichment manager's search", () => {
  it('says why it could not ask and links to the settings', async () => {
    const box = await search(refused);
    expect(box.textContent).toContain("Discogs isn't set up yet.");
    expect(box.textContent).not.toContain('No results');
    expect(box.querySelector('a')?.getAttribute('href')).toBe(
      '/settings?tab=connections&view=services&open=discogs',
    );
  });

  it('keeps the path the server lives under in the link', async () => {
    vi.stubGlobal('SoulSyncURL', { resolve: (path: string) => `/soulsync${path}` });
    const box = await search(refused);
    expect(box.querySelector('a')?.getAttribute('href')).toBe(
      '/soulsync/settings?tab=connections&view=services&open=discogs',
    );
  });

  it('has no link when the service is only down', async () => {
    const box = await search({ success: false, why: 'down', error: "Discogs didn't answer." });
    expect(box.textContent).toContain("Discogs didn't answer.");
    expect(box.querySelector('a')).toBeNull();
  });
});
