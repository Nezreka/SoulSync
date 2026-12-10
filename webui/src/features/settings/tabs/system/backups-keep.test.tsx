import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';

import { KeepBackups } from './backups-view';

/** #2587: one number of backups kept, for manual and scheduled backups alike */
describe('KeepBackups', () => {
  it('shows the number kept and saves a new one', async () => {
    const posted: unknown[] = [];
    server.use(
      http.get('/api/database/backups/keep', () =>
        HttpResponse.json({ success: true, keep: 5, min: 1, max: 50 }),
      ),
      http.post('/api/database/backups/keep', async ({ request }) => {
        const body = (await request.json()) as { keep: number };
        posted.push(body);
        return HttpResponse.json({ success: true, keep: body.keep, min: 1, max: 50 });
      }),
    );
    let told = 0;
    render(<KeepBackups shown onSaved={(n) => (told = n)} />);
    const field = await screen.findByLabelText('Backups kept of each database');
    expect(field).toHaveValue(5);
    fireEvent.change(field, { target: { value: '3' } });
    fireEvent.blur(field);
    await waitFor(() => expect(posted).toEqual([{ keep: 3 }]));
    await waitFor(() => expect(told).toBe(3));
    expect(await screen.findByText('Saved')).toBeInTheDocument();
  });

  it('puts the saved number back when the server refuses', async () => {
    server.use(
      http.get('/api/database/backups/keep', () =>
        HttpResponse.json({ success: true, keep: 5, min: 1, max: 50 }),
      ),
      http.post('/api/database/backups/keep', () =>
        HttpResponse.json({ success: false, error: 'Keep between 1 and 50.' }, { status: 400 }),
      ),
    );
    render(<KeepBackups shown />);
    const field = await screen.findByLabelText('Backups kept of each database');
    fireEvent.change(field, { target: { value: '99' } });
    fireEvent.blur(field);
    await waitFor(() => expect(field).toHaveValue(5));
  });
});
