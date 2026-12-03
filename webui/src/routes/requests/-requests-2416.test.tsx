import { createMemoryHistory } from '@tanstack/react-router';
import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppRouterProvider, createAppRouter } from '@/app/router';
import { createTestQueryClient } from '@/test/query-client';
import { createShellBridge } from '@/test/shell-bridge';

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

const enrichedPayload = {
  success: true,
  asks_first: false,
  counts: { pending: 2, approved: 1, available: 1 },
  pending: [
    {
      key: 'album:blue',
      profile_id: 2,
      requester_name: 'Alex',
      requester_avatar_color: '#3b82f6',
      kind: 'album',
      title: 'Blue',
      artist: 'Joni Mitchell',
      album: 'Blue',
      image_url: null,
      track_ids: ['1'],
      tracks: [{ id: '1', title: 'All I Want' }],
      track_count: 1,
      created_at: '2026-11-28 10:00:00',
      status: 'pending',
      target_library_name: 'Music',
      quality_profile_name: 'FLAC Lossless',
      source: 'soulsync',
      source_label: 'SoulSync',
      history: [
        {
          event_type: 'submitted',
          actor_id: 2,
          actor_name: 'Alex',
          source: 'soulsync',
          created_at: '2026-11-28 10:00:00',
        },
      ],
    },
  ],
  pending_media: [
    {
      id: 42,
      profile_id: 3,
      requester_name: 'Kim',
      requester_avatar_color: '#ec4899',
      kind: 'audiobook',
      item_key: 'asin:B001',
      title: 'Dune',
      subtitle: 'Frank Herbert',
      image_url: null,
      status: 'pending',
      created_at: '2026-12-01 14:30:00',
      target_library_name: 'Audiobooks',
      quality_profile_name: 'M4B High',
      source: 'soulsync',
      source_label: 'SoulSync',
      history: [
        {
          event_type: 'submitted',
          actor_id: 3,
          actor_name: 'Kim',
          source: 'soulsync',
          created_at: '2026-12-01 14:30:00',
        },
      ],
    },
  ],
  history: [
    {
      id: 9,
      profile_id: 2,
      requester_name: 'Alex',
      group_key: 'album:court',
      kind: 'album',
      title: 'Court and Spark',
      artist: 'Joni Mitchell',
      tracks: [],
      track_count: 11,
      status: 'available',
      created_at: '2026-11-20 09:00:00',
      resolved_at: '2026-11-21 11:00:00',
      available_at: '2026-11-22 16:00:00',
      approved_by_name: 'Administrator',
      last_modified_at: '2026-11-22 16:00:00',
      last_modified_by_name: 'System',
      target_library_name: 'Music',
      quality_profile_name: 'FLAC Lossless',
      source: 'soulsync',
      source_label: 'SoulSync',
      history: [
        {
          event_type: 'submitted',
          actor_id: 2,
          actor_name: 'Alex',
          created_at: '2026-11-20 09:00:00',
        },
        {
          event_type: 'approved',
          actor_id: 1,
          actor_name: 'Administrator',
          created_at: '2026-11-21 11:00:00',
        },
        {
          event_type: 'available',
          actor_name: 'System',
          source: 'system',
          details: 'Available in Music',
          created_at: '2026-11-22 16:00:00',
        },
      ],
    },
  ],
  pending_videos: [],
  video_history: [],
  media_history: [],
};

function renderRequests(entry = '/requests?tab=all') {
  window.SoulSyncWebShellBridge = createShellBridge({
    getCurrentProfileContext: vi.fn(() => ({ profileId: 1, isAdmin: true })),
  });
  const queryClient = createTestQueryClient();
  const history = createMemoryHistory({ initialEntries: [entry] });
  const router = createAppRouter({ history, queryClient });
  return render(<AppRouterProvider router={router} queryClient={queryClient} />);
}

describe('requests page enhancements (#2416)', () => {
  beforeEach(() => {
    window.refreshMusicRequestsBadge = vi.fn();
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url =
          input instanceof Request ? input.url : input instanceof URL ? input.href : String(input);
        if (url.includes('/api/requests/music')) return json(enrichedPayload);
        if (url.includes('/api/issues/counts')) {
          return json({
            success: true,
            counts: { open: 0, in_progress: 0, resolved: 0, dismissed: 0, total: 0 },
          });
        }
        return json({ success: true });
      }),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    window.SoulSyncWebShellBridge = undefined;
    window.refreshMusicRequestsBadge = undefined;
  });

  it('shows metadata grid, filters by library/requester/quality, and expands request history', async () => {
    renderRequests('/requests?tab=all');

    expect(await screen.findByText('Blue')).toBeInTheDocument();
    expect(screen.getByText('Dune')).toBeInTheDocument();
    expect(screen.getByText('Court and Spark')).toBeInTheDocument();

    // Quality profiles & target libraries rendered on cards + filter dropdowns
    expect(screen.getAllByText('FLAC Lossless').length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText('M4B High').length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText('Administrator')).toBeInTheDocument();

    // Expand history on Court and Spark (3 events)
    const toggles = screen.getAllByRole('button', { name: /View request history/i });
    fireEvent.click(toggles[2]!);
    expect(screen.getByText('Request submitted')).toBeInTheDocument();
    expect(screen.getByText('Request approved')).toBeInTheDocument();
    expect(screen.getByText('Available in library')).toBeInTheDocument();

    // Filter by library = Audiobooks
    fireEvent.change(screen.getByLabelText('Filter by library'), {
      target: { value: 'Audiobooks' },
    });
    expect(screen.getByText('Dune')).toBeInTheDocument();
    expect(screen.queryByText('Blue')).not.toBeInTheDocument();

    // Reset filters
    fireEvent.click(screen.getByRole('button', { name: /Reset/i }));
    expect(screen.getByText('Blue')).toBeInTheDocument();
  });
});
