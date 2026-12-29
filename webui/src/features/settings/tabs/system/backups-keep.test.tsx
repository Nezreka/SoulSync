import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';

import { BackupFolder, CompressBackups, KeepBackups } from './backups-view';

/** #2587: one number of backups kept, for manual and scheduled backups alike */
describe('KeepBackups', () => {
  it('shows the number kept and saves a new one', async () => {
    const posted: unknown[] = [];
    server.use(
      http.get('/api/database/backups/keep', () =>
        HttpResponse.json({ success: true, keep: 5, min: 1, max: 50 }),
      ),
      http.get('/api/database/backups/compress', () =>
        HttpResponse.json({ success: true, compress: false }),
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
      http.get('/api/database/backups/compress', () =>
        HttpResponse.json({ success: true, compress: false }),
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

/** #2588: where new backups go; empty is beside each database, as before */
describe('BackupFolder', () => {
  it('saves a folder, and shows why the server refused one', async () => {
    const posted: unknown[] = [];
    server.use(
      http.get('/api/database/backups/folder', () =>
        HttpResponse.json({ success: true, folder: '', beside: '/app/database' }),
      ),
      http.post('/api/database/backups/folder', async ({ request }) => {
        const body = (await request.json()) as { folder: string };
        posted.push(body);
        if (body.folder === '/nope')
          return HttpResponse.json(
            { success: false, error: "That folder doesn't exist." },
            { status: 400 },
          );
        return HttpResponse.json({ success: true, folder: body.folder });
      }),
    );
    render(<BackupFolder shown />);
    const field = await screen.findByLabelText('Backup folder');
    expect(field).toHaveAttribute('placeholder', 'Beside each database');
    expect(screen.getByText(/\/app\/database/)).toBeInTheDocument();
    fireEvent.change(field, { target: { value: '/nope' } });
    fireEvent.blur(field);
    expect(await screen.findByText("That folder doesn't exist.")).toBeInTheDocument();
    fireEvent.change(field, { target: { value: '/backups' } });
    fireEvent.blur(field);
    await waitFor(() => expect(posted).toEqual([{ folder: '/nope' }, { folder: '/backups' }]));
    expect(await screen.findByText('Saved')).toBeInTheDocument();
  });
});

/** compress the older backups: off unless asked, saved when switched */
describe('CompressBackups', () => {
  it('shows the setting and saves it when switched on', async () => {
    const posted: unknown[] = [];
    server.use(
      http.get('/api/database/backups/compress', () =>
        HttpResponse.json({ success: true, compress: false }),
      ),
      http.post('/api/database/backups/compress', async ({ request }) => {
        const body = (await request.json()) as { compress: boolean };
        posted.push(body);
        return HttpResponse.json({ success: true, compress: body.compress });
      }),
    );
    render(<CompressBackups shown />);
    const toggle = await screen.findByLabelText('Compress older music backups');
    expect(toggle).not.toBeChecked();
    fireEvent.click(toggle);
    await waitFor(() => expect(posted).toEqual([{ compress: true }]));
    await waitFor(() => expect(toggle).toBeChecked());
    expect(await screen.findByText('Saved')).toBeInTheDocument();
  });
});
