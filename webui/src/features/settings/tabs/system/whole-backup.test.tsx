import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';

import {
  type BundlePlan,
  type BundleStatus,
  WholeBackup,
  confirmText,
  dbLine,
} from './whole-backup';

afterEach(() => {
  Reflect.deleteProperty(window, 'showConfirmDialog');
  Reflect.deleteProperty(window, 'showToast');
  vi.restoreAllMocks();
});

const PLAN: BundlePlan = {
  kind: 'bundle',
  created: '2026-11-30T10:00:00+00:00',
  app_version: '3.7.1+abc1234',
  this_version: '3.7.1+def5678',
  databases: [
    {
      name: 'music',
      label: 'Music',
      incoming: { size: 1024 ** 3, schema_version: 31 },
      current: { size: 2 * 1024 ** 3, schema_version: 31, modified: '2026-12-01T10:00:00+00:00' },
    },
    {
      name: 'video',
      label: 'Video',
      incoming: { size: 5 * 1024 ** 2, schema_version: 80 },
      current: null,
    },
  ],
  artwork: [{ name: 'avatars', label: 'Profile pictures', incoming: 2, current: 1 }],
  key: { status: 'matches', message: "This server's key opens the logins saved in the backup." },
  size: 1024 ** 3,
};

function base(): BundleStatus {
  return {
    success: true,
    export: null,
    upload: null,
    staged: null,
    last_restore: null,
    key_file: true,
    chunk_size: 4,
  };
}

/** the server, with its state in reach of the test */
function serve(state: BundleStatus) {
  const calls: { method: string; path: string; body?: unknown }[] = [];
  let received = 0;
  let dropOnce = true;
  server.use(
    http.get('*/api/database/bundle', () => HttpResponse.json(state)),
    http.post('*/api/database/bundle/export', async ({ request }) => {
      calls.push({ method: 'POST', path: 'export', body: await request.json() });
      state.export = {
        id: 'abc',
        state: 'preparing',
        stage: 'Copying the music database',
        done: 50,
        total: 100,
        error: null,
        size: 100,
      };
      return HttpResponse.json({ success: true, export: state.export }, { status: 202 });
    }),
    http.post('*/api/database/bundle/upload', async ({ request }) => {
      calls.push({ method: 'POST', path: 'upload', body: await request.json() });
      return HttpResponse.json({
        success: true,
        upload: { id: 'up1', chunk_size: 4, received: 0 },
      });
    }),
    http.put('*/api/database/bundle/upload/up1', async ({ request }) => {
      const offset = Number(new URL(request.url).searchParams.get('offset'));
      const size = (await request.arrayBuffer()).byteLength;
      calls.push({ method: 'PUT', path: `offset=${offset}`, body: size });
      // the first piece is lost on the way: the server says where it is
      if (offset !== received || (offset === 4 && dropOnce)) {
        dropOnce = false;
        return HttpResponse.json({ success: false, received }, { status: 409 });
      }
      received += size;
      return HttpResponse.json({ success: true, upload: { id: 'up1', received } });
    }),
    http.post('*/api/database/bundle/upload/up1/check', () => {
      calls.push({ method: 'POST', path: 'check' });
      state.upload = {
        id: 'up1',
        state: 'ready',
        size: 10,
        received: 10,
        filename: 'b.zip',
        stage: 'Checked',
        done: 10,
        total: 10,
        error: null,
        plan: PLAN,
      };
      return HttpResponse.json({ success: true, upload: state.upload }, { status: 202 });
    }),
    http.post('*/api/database/bundle/upload/up1/apply', async ({ request }) => {
      calls.push({ method: 'POST', path: 'apply', body: await request.json() });
      state.upload = null;
      return HttpResponse.json({ success: true, staged: true, restart_needed: true });
    }),
    http.delete('*/api/database/bundle/staged', () => {
      calls.push({ method: 'DELETE', path: 'staged' });
      state.staged = null;
      return HttpResponse.json({ success: true });
    }),
  );
  return calls;
}

describe('everything in one file', () => {
  it('downloads everything: the key only when ticked, progress, then the browser saves it', async () => {
    const state = base();
    const calls = serve(state);
    const clicked: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(
      function (this: HTMLAnchorElement) {
        clicked.push(this.getAttribute('href') ?? '');
      },
    );
    window.showToast = vi.fn() as never;
    render(<WholeBackup shown />);
    const key = await screen.findByRole('switch', { name: /encryption key/ });
    fireEvent.click(key);
    expect(screen.getByText(/Keep this file like a password/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Download' }));
    await waitFor(() =>
      expect(calls[0]).toEqual({ method: 'POST', path: 'export', body: { include_key: true } }),
    );
    expect(await screen.findByText(/Copying the music database… 50%/)).toBeInTheDocument();
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '50');
    state.export = { ...state.export!, state: 'ready', done: 100 };
    await waitFor(() => expect(clicked).toEqual(['/api/database/bundle/export/abc/download']));
    expect(screen.getByRole('link', { name: 'Download' })).toHaveAttribute(
      'href',
      '/api/database/bundle/export/abc/download',
    );
  });

  it('a download being prepared can be cancelled (#2589)', async () => {
    const state = base();
    const calls = serve(state);
    let deleted = 0;
    server.use(
      http.delete('*/api/database/bundle/export', () => {
        deleted += 1;
        state.export = {
          ...state.export!,
          state: 'cancelling',
          stage: 'Stopping once the database check that is running is done',
        };
        return HttpResponse.json({ success: true, discarded: true });
      }),
    );
    window.showToast = vi.fn() as never;
    render(<WholeBackup shown />);
    fireEvent.click(await screen.findByRole('button', { name: 'Download' }));
    await waitFor(() => expect(calls).toHaveLength(1));
    fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(deleted).toBe(1));
    expect(await screen.findByText(/Stopping once the database check/)).toBeInTheDocument();
    // it's gone: the page goes back to offering a download
    state.export = null;
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Cancel' })).toBeNull());
  });

  it('the key stays out unless the switch is on, and there is no switch without a key', async () => {
    const state = { ...base(), key_file: false };
    const calls = serve(state);
    render(<WholeBackup shown />);
    expect(await screen.findByRole('switch', { name: /encryption key/ })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Download' }));
    await waitFor(() => expect(calls[0]?.body).toEqual({ include_key: false }));
  });

  it('uploads in pieces, carries on from where the server is, shows the plan, asks, then stages', async () => {
    const state = base();
    const calls = serve(state);
    const ask = vi.fn(async () => true);
    window.showConfirmDialog = ask as never;
    window.showToast = vi.fn() as never;
    const { container } = render(<WholeBackup shown />);
    await screen.findByRole('button', { name: 'Choose a file' });
    const input = container.querySelector('input[type="file"]') as HTMLInputElement;
    const file = new File([new Uint8Array(10)], 'b.zip', { type: 'application/zip' });
    fireEvent.change(input, { target: { files: [file] } });

    expect(await screen.findByLabelText('What the restore changes')).toBeInTheDocument();
    expect(calls.find((c) => c.path === 'upload')?.body).toEqual({ size: 10, filename: 'b.zip' });
    expect(calls.filter((c) => c.method === 'PUT').map((c) => c.path)).toEqual([
      'offset=0',
      'offset=4',
      'offset=4',
      'offset=8',
    ]);
    expect(calls.filter((c) => c.method === 'PUT').map((c) => c.body)).toEqual([4, 4, 4, 2]);
    expect(screen.getByText(/Every file checked out/)).toBeInTheDocument();
    expect(
      screen.getByText(/backup 1.00 GB, version 31 · now 2.00 GB, version 31/),
    ).toBeInTheDocument();
    expect(screen.getByText(/Not on this server yet/)).toBeInTheDocument();
    expect(screen.getByText('backup 2 files · now 1')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Restore' }));
    await waitFor(() =>
      expect(calls.find((c) => c.path === 'apply')?.body).toEqual({ confirm: true }),
    );
    const asked = ask.mock.calls[0] as unknown as [
      { title: string; message: string; destructive: boolean },
    ];
    expect(asked[0].title).toBe('Restore everything');
    expect(asked[0].destructive).toBe(true);
    expect(asked[0].message).toMatch(/Puts back: music, video, profile pictures/);
    await waitFor(() =>
      expect(window.showToast).toHaveBeenCalledWith(
        'Ready. Restart SoulSync to finish the restore.',
        'success',
      ),
    );
  });

  it('says what happens to the in-game saves', async () => {
    const games = {
      name: 'games',
      label: 'Games',
      incoming: { size: 1024, schema_version: 24 },
      current: null,
    };
    const saves = {
      name: 'game_saves',
      label: 'In-game saves',
      incoming: 12,
      current: 3,
      note: 'They go in /data/games_saves: the folder picked in the backup (/nas) is not on this server.',
    };
    const upload = (plan: BundlePlan) => ({
      id: 'up1',
      state: 'ready' as const,
      size: 10,
      received: 10,
      filename: 'b.zip',
      stage: 'Checked',
      done: 10,
      total: 10,
      error: null,
      plan,
    });
    const plan = { ...PLAN, databases: [...PLAN.databases, games], saves };
    expect(confirmText(plan)).toMatch(/games, in-game saves, profile pictures\./);
    const state = base();
    state.upload = upload(plan);
    serve(state);
    const page = render(<WholeBackup shown />);
    expect(await screen.findByText('backup 12 files · now 3')).toBeInTheDocument();
    // "they" are the saves: right under them, not under the pictures
    const note = screen.getByText(/They go in \/data\/games_saves/);
    const after = (el: HTMLElement) =>
      note.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING;
    expect(after(screen.getByText('In-game saves'))).toBeFalsy();
    expect(after(screen.getByText('Profile pictures'))).toBeTruthy();
    expect(screen.queryByText(/The ones on this server stay/)).toBeNull();
    page.unmount();

    // one whose saves couldn't be read, and one from before games were in it
    state.upload = upload({ ...plan, saves: null });
    const without = render(<WholeBackup shown />);
    expect(await screen.findByText(/The ones on this server stay as they are/)).toBeInTheDocument();
    without.unmount();
    state.upload = upload(PLAN);
    render(<WholeBackup shown />);
    expect(await screen.findByText('backup 2 files · now 1')).toBeInTheDocument();
    expect(screen.queryByText(/in-game saves\. The ones/)).toBeNull();
  });

  it('a download says which saves are not in it', async () => {
    const state = base();
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    state.export = {
      id: 'abc',
      state: 'ready',
      stage: 'Ready',
      done: 1,
      total: 1,
      error: null,
      size: 100,
      note: "The in-game saves aren't in it: the games saves folder (/nas) can't be reached.",
    };
    serve(state);
    render(<WholeBackup shown />);
    expect(await screen.findByText(/The in-game saves aren't in it/)).toBeInTheDocument();
  });

  it('nothing is put back when the answer is no', async () => {
    const state = base();
    state.upload = {
      id: 'up1',
      state: 'ready',
      size: 10,
      received: 10,
      filename: 'b.zip',
      stage: 'Checked',
      done: 10,
      total: 10,
      error: null,
      plan: PLAN,
    };
    const calls = serve(state);
    window.showConfirmDialog = vi.fn(async () => false) as never;
    render(<WholeBackup shown />);
    fireEvent.click(await screen.findByRole('button', { name: 'Restore' }));
    await new Promise((r) => setTimeout(r, 50));
    expect(calls.find((c) => c.path === 'apply')).toBeUndefined();
  });

  it('a refused file says why', async () => {
    const state = base();
    state.upload = {
      id: 'up1',
      state: 'refused',
      size: 10,
      received: 10,
      filename: 'b.zip',
      stage: null,
      done: 0,
      total: 0,
      error: "databases/music.db doesn't match its checksum: the file was damaged on the way.",
      plan: null,
    };
    serve(state);
    render(<WholeBackup shown />);
    expect(await screen.findByText(/doesn't match its checksum/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Restore' })).toBeNull();
  });

  it('a missing key is said before the restore, in the plan and the confirm', async () => {
    const plan: BundlePlan = {
      ...PLAN,
      key: { status: 'missing', warn: true, message: 'They will need entering again in Settings.' },
    };
    expect(confirmText(plan)).toMatch(/need entering again/);
    const state = base();
    state.upload = {
      id: 'up1',
      state: 'ready',
      size: 10,
      received: 10,
      filename: 'b.zip',
      stage: null,
      done: 0,
      total: 0,
      error: null,
      plan,
    };
    serve(state);
    render(<WholeBackup shown />);
    const note = await screen.findByText(/need entering again/);
    expect(note.closest('[role="note"]')).not.toBeNull();
  });

  it('a staged restore says a restart finishes it, and can be cancelled', async () => {
    const state = base();
    state.staged = {
      created: '2026-11-30T10:00:00+00:00',
      app_version: '3.7.1',
      staged_at: '2026-12-02T10:00:00+00:00',
      summary: { databases: ['Music'] },
    };
    const calls = serve(state);
    window.showConfirmDialog = vi.fn(async () => true) as never;
    render(<WholeBackup shown />);
    expect(await screen.findByText(/Restart SoulSync to finish/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Cancel it' }));
    await waitFor(() => expect(calls).toContainEqual({ method: 'DELETE', path: 'staged' }));
  });

  it('says what the last start put back', async () => {
    const state = base();
    state.last_restore = {
      ok: true,
      at: new Date().toISOString(),
      created: '2026-11-30T10:00:00+00:00',
      kept: ['music_library.db.pre-restore_20261202_100000'],
    };
    serve(state);
    render(<WholeBackup shown />);
    expect(await screen.findByText(/The last start put back the backup/)).toHaveTextContent(
      'music_library.db.pre-restore_20261202_100000',
    );
  });

  it('a database line reads both sides', () => {
    expect(dbLine(PLAN.databases[1])).toBe('backup 5.0 MB, version 80. Not on this server yet.');
  });
});
