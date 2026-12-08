import { createMemoryHistory } from '@tanstack/react-router';
import { render, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppRouterProvider, createAppRouter } from '@/app/router';
import { getShellRouteByPageId } from '@/platform/shell/route-manifest';
import { createTestQueryClient } from '@/test/query-client';
import { createShellBridge } from '@/test/shell-bridge';

function renderRoute(entries = ['/chat']) {
  const queryClient = createTestQueryClient();
  const history = createMemoryHistory({ initialEntries: entries });
  const router = createAppRouter({ history, queryClient });
  return render(<AppRouterProvider router={router} queryClient={queryClient} />);
}

describe('chat route', () => {
  beforeEach(() => {
    window.SoulSyncWebShellBridge = createShellBridge();
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } }),
      ),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    delete window.SoulSyncWebShellBridge;
  });

  it('is still chat.js until the manifest hands it over', () => {
    expect(getShellRouteByPageId('chat')?.kind).toBe('legacy');
  });

  it('while legacy, /chat hands the page to chat.js and draws nothing itself', async () => {
    const { container } = renderRoute();
    await waitFor(() => {
      expect(window.SoulSyncWebShellBridge!.activateLegacyPath).toHaveBeenCalledWith('/chat');
    });
    expect(container.querySelector('.chat-shell')).toBeNull();
    expect(window.SoulSyncWebShellBridge!.showReactHost).not.toHaveBeenCalled();
  });
});
