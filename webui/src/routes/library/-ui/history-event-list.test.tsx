import type { ReactElement } from 'react';

import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';

import { LIBRARY_V2_QUERY_KEY, type LibraryV2HistoryEntry } from '../-library-v2.api';
import { HistoryUndo } from './history-event-list';

const healed: LibraryV2HistoryEntry = {
  date: '2026-12-09T10:00:00Z',
  event_type: 'title_healed',
  category: 'maintenance',
  title: 'Title taken back from the file',
  detail: 'Song → Song (Instrumental)',
  source: 'maintenance',
  heal_id: 4,
};

function access(canWrite: boolean) {
  server.use(
    http.get('/api/library/v2/enabled', () =>
      HttpResponse.json({ success: true, enabled: true, can_write: canWrite }),
    ),
  );
}

function renderUndo(ui: ReactElement) {
  const queryClient = createTestQueryClient();
  const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
  const view = render(<QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>);
  const accessKnown = () =>
    waitFor(() =>
      expect(queryClient.getQueryState([...LIBRARY_V2_QUERY_KEY, 'enabled'])?.status).toBe(
        'success',
      ),
    );
  return { ...view, invalidate, accessKnown };
}

describe('a title the scan took back from its file (#2549)', () => {
  it('undoes it with one click and refreshes the library views', async () => {
    access(true);
    let undone: string | undefined;
    server.use(
      http.post('/api/library/v2/title-heals/4/undo', ({ request }) => {
        undone = new URL(request.url).pathname;
        return HttpResponse.json({ success: true });
      }),
    );
    const { invalidate } = renderUndo(<HistoryUndo entry={healed} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Undo' }));
    await waitFor(() => expect(screen.getByText('undone')).toBeTruthy());
    expect(undone).toBe('/api/library/v2/title-heals/4/undo');
    expect(invalidate).toHaveBeenCalledWith({ queryKey: LIBRARY_V2_QUERY_KEY });
  });

  it("shows the server's reason when the undo is refused", async () => {
    access(true);
    server.use(
      http.post('/api/library/v2/title-heals/4/undo', () =>
        HttpResponse.json(
          { success: false, error: 'the title changed since; nothing undone' },
          { status: 400 },
        ),
      ),
    );
    const { invalidate } = renderUndo(<HistoryUndo entry={healed} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Undo' }));
    expect((await screen.findByRole('alert')).textContent).toBe(
      'the title changed since; nothing undone',
    );
    expect(screen.getByRole('button', { name: 'Try again' })).toBeTruthy();
    expect(invalidate).not.toHaveBeenCalled();
  });

  it('offers no undo to a profile that cannot write', async () => {
    access(false);
    const { container, accessKnown } = renderUndo(<HistoryUndo entry={healed} />);
    // the access answer is in, and still no button
    await accessKnown();
    expect(screen.queryByRole('button')).toBeNull();
    expect(container.textContent).toBe('');
  });

  it('shows no button once undone', () => {
    access(true);
    const { container } = renderUndo(<HistoryUndo entry={{ ...healed, undone: true }} />);
    expect(container.textContent).toBe('undone');
  });

  it('shows nothing on any other event', () => {
    access(true);
    const { container } = renderUndo(
      <HistoryUndo entry={{ ...healed, event_type: 'file_moved' }} />,
    );
    expect(container.textContent).toBe('');
  });
});

describe('metadata that was replaced', () => {
  const changed: LibraryV2HistoryEntry = {
    date: '2026-12-24T10:00:00Z',
    event_type: 'metadata_changed',
    category: 'maintenance',
    title: 'Metadata changed',
    detail: 'Title: Song → Song (Remix) · from itunes',
    source: 'library retag',
    change_ids: [7, 8],
  };

  it('puts the old values back with one click', async () => {
    access(true);
    let sent: unknown;
    server.use(
      http.post('/api/library/v2/metadata-history/revert', async ({ request }) => {
        sent = await request.json();
        return HttpResponse.json({ success: true });
      }),
    );
    const { invalidate } = renderUndo(<HistoryUndo entry={changed} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Undo' }));
    await waitFor(() => expect(screen.getByText('undone')).toBeTruthy());
    expect(sent).toEqual({ change_ids: [7, 8], dry_run: false });
    expect(invalidate).toHaveBeenCalledWith({ queryKey: LIBRARY_V2_QUERY_KEY });
  });

  it('offers nothing for a change that has no undo', async () => {
    access(true);
    const { accessKnown } = renderUndo(<HistoryUndo entry={{ ...changed, change_ids: [] }} />);
    await accessKnown();
    expect(screen.queryByRole('button')).toBeNull();
  });
});
