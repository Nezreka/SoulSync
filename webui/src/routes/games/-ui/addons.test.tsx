import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';

import { apiClient } from '@/app/api-client';
import { createTestQueryClient } from '@/test/query-client';

import { GameAddons } from './addons';
import { scanStatusBadge } from './import-page';

vi.mock('@/app/api-client', () => ({
  apiClient: { get: vi.fn(), delete: vi.fn(), post: vi.fn() },
  readJson: (result: unknown) => Promise.resolve(result),
}));

it('labels add-ons during import', () => {
  expect(scanStatusBadge('addon').label).toBe('Add-on');
});

it('shows installed content and removes only the selected package', async () => {
  const data = {
    can_manage: true,
    title_id: '4D5307E6',
    update_version: '4',
    dlc_count: 1,
    items: [{ id: 9, kind: 'dlc', name: 'Map pack', version: '1', size: 512, installed: true }],
  };
  vi.mocked(apiClient.get).mockReturnValue(data as never);
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <GameAddons gameId={8} system="xbox360" title="Quest" />
    </QueryClientProvider>,
  );
  expect(await screen.findByText('Installed update v4')).toBeTruthy();
  expect(screen.getByText(/Map pack/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Remove' }));
  await waitFor(() =>
    expect(apiClient.delete).toHaveBeenCalledWith('games/8/addons/9', expect.anything()),
  );
});

it('offers no install control on original Xbox', () => {
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <GameAddons gameId={5} system="xbox" title="Quest" />
    </QueryClientProvider>,
  );
  expect(screen.getByText(/Xbox games/)).toBeTruthy();
  expect(screen.queryByRole('button')).toBeNull();
});
