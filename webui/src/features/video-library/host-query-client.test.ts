import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

// #2363: these islands mount outside the app's router; a hook that reads the
// query client (the AI subtitles dialog) threw and the file cards vanished.
// every render here goes through the island's own provider.
describe('video library islands', () => {
  it('render every root inside a query client provider', () => {
    const src = readFileSync(resolve(process.cwd(), 'src/features/video-library/host.tsx'), 'utf8');
    const renders = src.match(/root\.render\(/g) ?? [];
    const wrapped = src.match(/root\.render\(\s*withQueries\(/g) ?? [];
    expect(renders.length).toBeGreaterThan(0);
    expect(wrapped.length).toBe(renders.length);
    expect(src).toMatch(/<QueryClientProvider client=/);
  });
});
