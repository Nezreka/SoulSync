import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({
  detectGamesPlatforms: vi.fn(),
  saveGamesSettings: vi.fn(),
  syncGamesDats: vi.fn(),
  indexGamesInPlace: vi.fn(),
}));
vi.mock('../-games.api', () => api);

import { CollectionPanel } from './collection-panel';

describe('a collection used in place (#2738 #2739 #2740 #2742)', () => {
  it('detects platform folders, keeps a changed mapping and indexes in place', async () => {
    api.detectGamesPlatforms.mockResolvedValue({
      root: '/roms',
      systems: ['genesis'],
      folders: [
        {
          folder: 'megadrive',
          path: '/roms/megadrive',
          system: 'genesis',
          options: ['genesis'],
          state: 'mapped',
          chosen: false,
        },
        {
          folder: 'mystuff',
          path: '/roms/mystuff',
          system: null,
          options: [],
          state: 'unknown',
          chosen: false,
        },
        {
          folder: 'xbox',
          path: '/roms/xbox',
          system: null,
          options: [],
          state: 'unsupported',
          chosen: false,
        },
      ],
    });
    api.saveGamesSettings.mockResolvedValue({});
    api.indexGamesInPlace.mockResolvedValue({
      root: '/roms',
      indexed: 7,
      forgotten: 0,
      skipped_folders: ['xbox'],
      systems: [
        { folder: 'megadrive', system: 'genesis', indexed: 7, kept: 0, unverified: 1, error: null },
      ],
    });
    render(<CollectionPanel defaultRoot="/roms" savedMap={{}} />);
    fireEvent.click(screen.getByRole('button', { name: 'Detect consoles' }));
    expect(await screen.findByText('Not supported')).toBeTruthy();
    fireEvent.change(screen.getByLabelText('Console for mystuff'), { target: { value: 'snes' } });
    expect(api.saveGamesSettings).toHaveBeenCalledWith({
      platform_folder_map: { mystuff: 'snes' },
    });
    expect(screen.getByRole('button', { name: /Sync catalogs for these \(2\)/ })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Index in place' }));
    await waitFor(() => expect(screen.getByText(/Indexed 7 game file/)).toBeTruthy());
    expect(api.indexGamesInPlace.mock.calls[0][0]).toBe('/roms');
  });
});
