import { createMemoryHistory } from '@tanstack/react-router';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { AppRouterProvider, createAppRouter } from '@/app/router';
import { createTestQueryClient } from '@/test/query-client';
import { createShellBridge } from '@/test/shell-bridge';

// Report a problem on a game opens the report with the games' categories
describe('reporting a problem with a game', () => {
  beforeEach(() => {
    window.SoulSyncWebShellBridge = createShellBridge();
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response(JSON.stringify({ success: true, counts: {}, issues: [], total: 0 })),
      ),
    );
  });

  it('opens the report with the game categories', async () => {
    const queryClient = createTestQueryClient();
    const router = createAppRouter({
      history: createMemoryHistory({ initialEntries: ['/issues'] }),
      queryClient,
    });
    render(<AppRouterProvider router={router} queryClient={queryClient} />);
    await waitFor(() => expect(window.SoulSyncIssueDomain?.openReportIssue).toBeTypeOf('function'));
    act(() => {
      window.SoulSyncIssueDomain!.openReportIssue({
        entityType: 'game',
        entityId: 5,
        entityName: 'Zelda',
      });
    });
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText("Won't Start")).toBeTruthy();
    expect(within(dialog).queryByText('Wrong Track')).toBeNull();
  });
});
