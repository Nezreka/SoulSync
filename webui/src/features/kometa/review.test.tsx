import { render, screen, fireEvent } from '@testing-library/react';
import { it, expect, vi, afterEach } from 'vitest';

import { analyze } from './analysis';
import { Review } from './review';

afterEach(() => vi.unstubAllGlobals());
it('only contacts Plex on request and preserves the report after a failed refresh', async () => {
  const fetcher = vi
    .fn()
    .mockResolvedValueOnce({
      ok: true,
      json: () => ({
        ok: true,
        server: 'plex',
        collections: [{ section: 'Films', name: 'Action', server_id: '42', count: 3 }],
      }),
    })
    .mockRejectedValueOnce(new Error());
  vi.stubGlobal('fetch', fetcher);
  const report = analyze([
    { path: 'config.yml', text: 'libraries: {Movies: {collection_files: [{file: films}]}}' },
    { path: 'films.yml', text: 'collections: {Action: {plex_all: true}}' },
  ]);
  vi.stubGlobal(
    'Worker',
    class {
      terminate() {}
      onmessage?: (e: unknown) => void;
      postMessage() {
        this.onmessage?.({ data: { report } });
      }
    },
  );
  render(<Review close={() => {}} />);
  const input = document.querySelector('input[accept]')!;
  fireEvent.change(input, { target: { files: [new File(['dummy'], 'config.yml')] } });
  expect(await screen.findByText('Action')).toBeTruthy();
  expect(fetcher).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('Compare with Plex'));
  const select = await screen.findByLabelText('Plex section for Movies');
  expect(fetcher.mock.calls[0][0]).toBe('/api/video/collections/server');
  expect(Object.keys(fetcher.mock.calls[0][1])).toEqual(['signal']);
  fireEvent.change(select, { target: { value: 'Films' } });
  expect(screen.getByText(/Possible match.*#42/)).toBeTruthy();
  fireEvent.click(screen.getByText('Refresh Plex comparison'));
  expect(await screen.findByText(/Could not read Plex/)).toBeTruthy();
  expect(screen.getByText('Action')).toBeTruthy();
  expect(screen.queryByText(/Possible match.*#42/)).toBeNull();
});
