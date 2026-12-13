import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ScanDialog } from './manager-scan';

const calls: { url: string; body?: unknown }[] = [];

function mockServer() {
  calls.length = 0;
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
      if (url.endsWith('/scan/libraries')) {
        return new Response(
          JSON.stringify({
            libraries: [
              { kind: 'movie', title: 'Movies' },
              { kind: 'movie', title: 'Stand-Up Comedy' },
              { kind: 'show', title: 'TV Shows' },
            ],
          }),
        );
      }
      return new Response(JSON.stringify({ status: 'started' }));
    }),
  );
}

afterEach(() => vi.unstubAllGlobals());

describe('scanning one library (#2655)', () => {
  it('picks the filtered library, names the scan, and asks for that library alone', async () => {
    mockServer();
    const onClose = vi.fn();
    render(<ScanDialog kind="movie" prefer="Stand-Up Comedy" onClose={onClose} />);
    await waitFor(() =>
      expect((screen.getByLabelText('What to scan') as HTMLSelectElement).value).toBe(
        'Stand-Up Comedy',
      ),
    );
    // a tv library is not offered on the movie side
    expect(screen.queryByRole('option', { name: 'TV Shows' })).toBeNull();
    fireEvent.click(screen.getByRole('radio', { name: /Deep scan/ }));
    expect(screen.getByText(/Other libraries are left alone/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Deep scan Stand-Up Comedy' }));
    await waitFor(() =>
      expect(calls.find((c) => c.url.endsWith('/scan/request'))?.body).toEqual({
        mode: 'deep',
        media_type: 'movie',
        library: 'Stand-Up Comedy',
      }),
    );
    expect(onClose).toHaveBeenCalled();
  });
});
