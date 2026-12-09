import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';

import type { LibraryV2HistoryEntry } from '../-library-v2.api';

import { TitleHealUndo } from './history-event-list';

const healed: LibraryV2HistoryEntry = {
  date: '2026-12-09T10:00:00Z',
  event_type: 'title_healed',
  category: 'maintenance',
  title: 'Title taken back from the file',
  detail: 'Song → Song (Instrumental)',
  source: 'maintenance',
  heal_id: 4,
};

describe('a title the scan took back from its file (#2549)', () => {
  it('undoes it with one click', async () => {
    let undone: string | undefined;
    server.use(
      http.post('/api/library/v2/title-heals/4/undo', ({ request }) => {
        undone = new URL(request.url).pathname;
        return HttpResponse.json({ success: true });
      }),
    );
    render(<TitleHealUndo entry={healed} />);
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    await waitFor(() => expect(screen.getByText('undone')).toBeTruthy());
    expect(undone).toBe('/api/library/v2/title-heals/4/undo');
  });

  it('shows no button once undone', () => {
    const { container } = render(<TitleHealUndo entry={{ ...healed, undone: true }} />);
    expect(container.textContent).toBe('undone');
  });

  it('shows nothing on any other event', () => {
    const { container } = render(<TitleHealUndo entry={{ ...healed, event_type: 'file_moved' }} />);
    expect(container.textContent).toBe('');
  });
});
