import { HttpResponse, http } from 'msw';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { openWrongSongSearch } from '@/routes/library/-ui/interactive-search-host';
import { server } from '@/test/msw';

import type { AdlDownload, AdlQuarantineEntry } from './-adl.types';

import { QUARANTINE_KINDS } from './-adl.helpers';
import {
  approveAllQuarantine,
  approveAllUnverified,
  cleanOrphans,
  clearAllQuarantine,
  deleteAllUnverified,
  deleteQuarantineKind,
  LIBRARY_CHECK_SIZE,
  quarantineApproveEntry,
  quarantineAudit,
  quarantineCompare,
  quarantineDeleteEntry,
  quarantineDeleteGroup,
  quarantinePlayEntry,
  quarantineRecoverEntry,
  reviewableHistoryIds,
  unverifiedApprove,
  unverifiedAudit,
  unverifiedCompare,
  unverifiedDelete,
  unverifiedPlay,
  unverifiedWrongSong,
} from './-adl.verif-actions';

vi.mock('@/routes/library/-ui/interactive-search-host', () => ({ openWrongSongSearch: vi.fn() }));

let toasts: { message: string; type?: string }[] = [];
let confirmCalls: Record<string, unknown>[] = [];
let confirmAnswer = true;
let said: string[] = [];
let stillOpen = () => true;

beforeEach(() => {
  toasts = [];
  confirmCalls = [];
  confirmAnswer = true;
  said = [];
  stillOpen = () => true;
  window.showToast = vi.fn((message: string, type?: string) => {
    toasts.push({ message, type });
  });
  window.showConfirmDialog = vi.fn((options?: Record<string, unknown>) => {
    confirmCalls.push(options ?? {});
    return Promise.resolve(confirmAnswer);
  });
  // core.js: opens at once, and the answer only counts when the check found something
  window.showConfirmAfterCheck = vi.fn(async (options, check) => {
    const found = await check({
      say: (message: string) => said.push(message),
      open: () => stillOpen(),
    });
    confirmCalls.push({ ...options, ...found, asked: Boolean(found) });
    return Boolean(found) && confirmAnswer;
  });
  window.setTrackInfo = vi.fn();
  window.showLoadingAnimation = vi.fn();
  window.hideLoadingAnimation = vi.fn();
  window.startAudioPlayback = vi.fn();
  window.startStream = vi.fn();
  window.openDownloadAuditModal = vi.fn();
});

afterEach(() => {
  for (const key of [
    'showToast',
    'showConfirmDialog',
    'showConfirmAfterCheck',
    'setTrackInfo',
    'showLoadingAnimation',
    'hideLoadingAnimation',
    'startAudioPlayback',
    'startStream',
    'openDownloadAuditModal',
  ] as const) {
    delete window[key];
  }
});

const entry = (over: Partial<AdlQuarantineEntry> = {}): AdlQuarantineEntry =>
  ({
    id: 'q1',
    expected_track: 'Xtal',
    expected_artist: 'Aphex Twin',
    original_filename: 'x.flac',
    has_full_context: true,
    ...over,
  }) as AdlQuarantineEntry;

const dl = (over: Partial<AdlDownload> = {}): AdlDownload =>
  ({
    task_id: 'history-42',
    title: 'Xtal',
    artist: 'Aphex Twin',
    album: 'SAW',
    artwork: '/art.jpg',
    status: 'completed',
    verification_status: 'unverified',
    is_persistent_history: true,
    ...over,
  }) as AdlDownload;

const ok = (
  path: string,
  body: Record<string, unknown> = { success: true },
  method: 'post' | 'get' | 'delete' = 'post',
) => {
  const calls: unknown[] = [];
  server.use(
    http[method](path, async ({ request }) => {
      calls.push(request.method === 'POST' ? await request.text() : null);
      return HttpResponse.json(body);
    }),
  );
  return calls;
};

// ── Destructive actions must confirm FIRST ────────────────────────────────

describe('nothing destructive happens without a confirmation', () => {
  it('does not delete an unverified file when the dialog is declined', async () => {
    confirmAnswer = false;
    const calls = ok('/api/verification/:id/delete');
    const onDone = vi.fn();

    await unverifiedDelete('42', onDone);

    expect(confirmCalls).toHaveLength(1);
    expect(calls).toHaveLength(0);
    expect(onDone).not.toHaveBeenCalled();
  });

  it('does not delete a quarantined file when declined', async () => {
    confirmAnswer = false;
    const calls = ok('/api/quarantine/:id', { success: true }, 'delete');
    await quarantineDeleteEntry(entry(), vi.fn());
    expect(calls).toHaveLength(0);
  });

  it('does not delete ALL unverified files when declined', async () => {
    confirmAnswer = false;
    const calls = ok('/api/verification/:id/delete');
    await deleteAllUnverified(['1', '2', '3'], vi.fn());
    expect(calls).toHaveLength(0);
  });

  it('does not clear the quarantine when declined', async () => {
    confirmAnswer = false;
    const calls = ok('/api/quarantine/clear');
    await clearAllQuarantine([entry()], vi.fn());
    expect(calls).toHaveLength(0);
  });

  it('does not approve everything when declined', async () => {
    confirmAnswer = false;
    const unv = ok('/api/verification/:id/approve');
    await approveAllUnverified(['1'], vi.fn());
    expect(unv).toHaveLength(0);
  });

  it('does not clean orphans when declined', async () => {
    confirmAnswer = false;
    const calls = ok('/api/verification/clean-orphans');
    await cleanOrphans(vi.fn());
    expect(calls).toHaveLength(0);
  });

  it('marks the file-destroying dialogs as destructive', async () => {
    // The destructive flag is what makes the confirm button read as dangerous.
    confirmAnswer = false;
    await unverifiedDelete('42', vi.fn());
    await quarantineDeleteEntry(entry(), vi.fn());
    await deleteAllUnverified(['1'], vi.fn());
    await clearAllQuarantine([entry()], vi.fn());
    expect(confirmCalls.map((c) => c.destructive)).toEqual([true, true, true, true]);
  });

  it('does NOT mark the non-destructive ones destructive', async () => {
    // Approving and cleaning log rows destroy nothing; a red button there
    // trains people to click through the red buttons that matter.
    confirmAnswer = false;
    await approveAllUnverified(['1'], vi.fn());
    await cleanOrphans(vi.fn());
    ok('/api/quarantine/ids', { success: true, ids: ['q1'] }, 'get');
    await approveAllQuarantine(vi.fn());
    expect(confirmCalls.map((c) => c.destructive)).toEqual([undefined, undefined, undefined]);
  });

  it('names the count in the bulk dialogs, so the scale is visible', async () => {
    confirmAnswer = false;
    await deleteAllUnverified(['1', '2', '3'], vi.fn());
    expect(String(confirmCalls[0].message)).toContain('3');
    confirmCalls = [];
    await clearAllQuarantine([entry(), entry({ id: 'q2' })], vi.fn());
    expect(String(confirmCalls[0].message)).toContain('2');
  });
});

// ── Single actions ────────────────────────────────────────────────────────

describe('single unverified actions', () => {
  it('fills the player before requesting playback and tags review plays so stats ignore them', async () => {
    ok('/api/verification/:id/play');
    await unverifiedPlay(dl(), '42');
    expect(window.setTrackInfo).toHaveBeenCalledWith(
      expect.objectContaining({
        title: 'Xtal',
        artist: 'Aphex Twin',
        is_library: true,
        play_context: { type: 'review' },
      }),
    );
    expect(window.startAudioPlayback).toHaveBeenCalled();
  });

  it('omits review play_context when playing a normal verified download row', async () => {
    ok('/api/verification/:id/play');
    await unverifiedPlay(dl(), '42', { review: false });
    const info = vi.mocked(window.setTrackInfo!).mock.calls[0]?.[0] as Record<string, unknown>;
    expect(info.play_context).toBeUndefined();
  });

  it('hides the loader and says so when playback fails', async () => {
    ok('/api/verification/:id/play', { success: false, error: 'file gone' });
    await unverifiedPlay(dl(), '42');
    expect(window.hideLoadingAnimation).toHaveBeenCalled();
    expect(window.startAudioPlayback).not.toHaveBeenCalled();
    expect(toasts[0].message).toContain('file gone');
  });

  it('names an untitled row rather than showing a blank player', async () => {
    ok('/api/verification/:id/play');
    await unverifiedPlay(undefined, '42');
    expect(window.setTrackInfo).toHaveBeenCalledWith(
      expect.objectContaining({ title: 'Review track' }),
    );
  });

  it('streams a comparison candidate with review context and releases the busy flag', async () => {
    ok('/api/verification/:id/compare-stream', { success: true, result: { filename: 'a.mp3' } });
    const setBusy = vi.fn();
    await unverifiedCompare('42', setBusy);
    expect(window.startStream).toHaveBeenCalledWith({
      filename: 'a.mp3',
      play_context: { type: 'review' },
    });
    expect(setBusy).toHaveBeenNthCalledWith(1, true);
    expect(setBusy).toHaveBeenLastCalledWith(false);
  });

  it('releases the busy flag even when the comparison finds nothing', async () => {
    // Otherwise the button stays disabled forever.
    ok('/api/verification/:id/compare-stream', { success: false, error: 'no candidate' });
    const setBusy = vi.fn();
    await unverifiedCompare('42', setBusy);
    expect(setBusy).toHaveBeenLastCalledWith(false);
    expect(toasts.some((t) => t.message === 'no candidate')).toBe(true);
  });

  it('opens the audit modal with the entry', async () => {
    ok('/api/verification/:id/entry', { success: true, entry: { id: 42 } }, 'get');
    await unverifiedAudit('42');
    expect(window.openDownloadAuditModal).toHaveBeenCalledWith({ id: 42 });
  });

  it('refreshes after a successful approve, not after a failed one', async () => {
    ok('/api/verification/:id/approve');
    const onDone = vi.fn();
    await unverifiedApprove('42', onDone);
    expect(onDone).toHaveBeenCalled();

    ok('/api/verification/:id/approve', { success: false, error: 'nope' });
    const onDone2 = vi.fn();
    await unverifiedApprove('42', onDone2);
    expect(onDone2).not.toHaveBeenCalled();
  });
});

describe('single quarantine actions', () => {
  it('marks the player title as quarantined and tags quarantine play_context so stats ignore it', async () => {
    // So it cannot be mistaken for the imported copy.
    ok('/api/quarantine/:id/play');
    await quarantinePlayEntry(entry());
    expect(window.setTrackInfo).toHaveBeenCalledWith(
      expect.objectContaining({
        title: 'Xtal (quarantined)',
        play_context: { type: 'quarantine' },
      }),
    );
  });

  it('names the track it is searching for and tags quarantine compare stream context', async () => {
    ok('/api/quarantine/:id/compare-stream', { success: true, result: { filename: 'cmp.flac' } });
    await quarantineCompare(entry(), vi.fn());
    expect(toasts[0].message).toContain('Xtal');
    expect(window.startStream).toHaveBeenCalledWith({
      filename: 'cmp.flac',
      play_context: { type: 'quarantine' },
    });
  });

  it('opens the audit modal for a never-imported file', async () => {
    ok('/api/quarantine/:id/entry', { success: true, entry: { synthesised: true } }, 'get');
    await quarantineAudit(entry());
    expect(window.openDownloadAuditModal).toHaveBeenCalledWith({ synthesised: true });
  });

  it('reports how many duplicate candidates the approve removed', async () => {
    ok('/api/quarantine/:id/approve', { success: true, removed_siblings: ['a', 'b'] });
    await quarantineApproveEntry(entry(), vi.fn());
    expect(toasts[0].message).toContain('2 duplicate candidates removed');
  });

  // #3040: the song has a file by now, so the approve asks what becomes of it
  it.each([
    ['confirm' as const, 'replace'],
    ['alt' as const, 'keep_both'],
  ])('asks about the copy in the library: %s sends %s', async (picked, sent) => {
    const bodies: Record<string, unknown>[] = [];
    server.use(
      http.post('/api/quarantine/:id/approve', async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        bodies.push(body);
        return HttpResponse.json(
          body.ask
            ? {
                success: false,
                needs_choice: true,
                library_copy: { quality: 'AAC 128kbps', duration_ms: 256000, size: 4206589 },
                this_copy: { quality: 'FLAC 16-bit/44kHz', duration_ms: 252467 },
              }
            : { success: true },
        );
      }),
    );
    window.showChoiceDialog = vi.fn().mockResolvedValue(picked);
    const onDone = vi.fn();
    await quarantineApproveEntry(entry(), onDone);
    const message = vi.mocked(window.showChoiceDialog).mock.calls[0]![0].message;
    expect(message).toContain('In your library: AAC 128kbps, 4:16, 4.0 MB');
    expect(message).toContain('This copy: FLAC 16-bit/44kHz, 4:12');
    expect(bodies).toEqual([
      { remove_siblings: true, ask: true },
      { remove_siblings: true, library_copy: sent },
    ]);
    expect(onDone).toHaveBeenCalled();

    window.showChoiceDialog = vi.fn().mockResolvedValue(null);
    toasts = [];
    onDone.mockClear();
    await quarantineApproveEntry(entry(), onDone);
    expect(bodies).toHaveLength(3);
    expect(toasts).toHaveLength(0);
    expect(onDone).not.toHaveBeenCalled();
  });

  it('singularises that count', async () => {
    ok('/api/quarantine/:id/approve', { success: true, removed_siblings: ['a'] });
    await quarantineApproveEntry(entry(), vi.fn());
    expect(toasts[0].message).toContain('1 duplicate candidate removed');
  });

  it('says nothing about siblings when none were removed', async () => {
    ok('/api/quarantine/:id/approve', { success: true, removed_siblings: [] });
    await quarantineApproveEntry(entry(), vi.fn());
    expect(toasts[0].message).not.toContain('duplicate');
  });

  it('points recovery at the Import page', async () => {
    ok('/api/quarantine/:id/recover');
    await quarantineRecoverEntry(entry({ has_full_context: false }), vi.fn());
    expect(toasts[0].message).toContain('Import page');
  });

  // #3182: "Request timed out" for an approve that went through a second later
  it.each([
    [[], 'success'],
    [['q1', 'q2'], 'error'],
  ])('a timeout only fails while the file is still held: %j', async (held, type) => {
    vi.useFakeTimers();
    try {
      const never = (request: Request) =>
        new Promise<Response>((_resolve, reject) => {
          request.signal.addEventListener('abort', () => reject(request.signal.reason as Error));
        });
      vi.stubGlobal(
        'fetch',
        vi.fn((request: Request) =>
          request.url.includes('/approve')
            ? never(request)
            : Promise.resolve(HttpResponse.json({ success: true, ids: held })),
        ),
      );
      const onDone = vi.fn();
      const approve = quarantineApproveEntry(entry({ id: 'q1' }), onDone);
      await vi.advanceTimersByTimeAsync(30_000);
      expect(toasts).toHaveLength(0);
      await vi.advanceTimersByTimeAsync(31_000);
      await approve;
      expect(toasts.map((said) => said.type)).toEqual([type]);
      expect(onDone).toHaveBeenCalledTimes(type === 'success' ? 1 : 0);
    } finally {
      vi.useRealTimers();
      vi.unstubAllGlobals();
    }
  });

  it('surfaces the server error message when approve returns HTTP 4xx/5xx', async () => {
    server.use(
      http.post('/api/quarantine/:id/approve', () =>
        HttpResponse.json({ success: false, error: 'Admin access required' }, { status: 403 }),
      ),
    );
    const onDone = vi.fn();
    await quarantineApproveEntry(entry(), onDone);
    expect(onDone).not.toHaveBeenCalled();
    expect(toasts[0]).toEqual({ message: 'Admin access required', type: 'error' });
  });
});

// ── Bulk ──────────────────────────────────────────────────────────────────

describe('bulk actions', () => {
  it('selects exactly the rows the review filter shows', async () => {
    const ids = reviewableHistoryIds([
      dl({ task_id: 'history-1', status: 'completed', verification_status: 'unverified' }),
      dl({ task_id: 'history-2', status: 'skipped', verification_status: 'force_imported' }),
      dl({ task_id: 'history-3', status: 'completed', verification_status: 'verified' }),
      dl({ task_id: 'history-4', status: 'downloading', verification_status: 'unverified' }),
      // No id to act on — must not produce an undefined entry.
      dl({ task_id: 'live', is_persistent_history: false, history_id: null }),
    ]);
    expect(ids).toEqual(['1', '2']);
  });

  it('keeps going when one row fails, and reports the tally', async () => {
    let n = 0;
    server.use(
      http.post('/api/verification/:id/approve', () => {
        n += 1;
        return HttpResponse.json(n === 2 ? { success: false } : { success: true });
      }),
    );
    const onDone = vi.fn();
    await approveAllUnverified(['1', '2', '3'], onDone);
    expect(n).toBe(3);
    expect(toasts[0].message).toContain('Approved 2/3');
    expect(toasts[0].type).toBe('error');
    expect(onDone).toHaveBeenCalled();
  });

  it('does nothing at all for an empty selection', async () => {
    const calls = ok('/api/verification/:id/approve');
    await approveAllUnverified([], vi.fn());
    expect(confirmCalls).toHaveLength(0);
    expect(calls).toHaveLength(0);
  });

  it('skips legacy quarantine sidecars and explains why', async () => {
    const calls = ok('/api/quarantine/:id/approve');
    // the server leaves them out of what one click can approve
    ok('/api/quarantine/ids', { success: true, ids: [] }, 'get');
    await approveAllQuarantine(vi.fn());
    expect(calls).toHaveLength(0);
    expect(toasts[0].message).toContain('legacy sidecars need Recover');
    // Never even asked — there was nothing it could do.
    expect(confirmCalls[0].asked).toBe(false);
  });

  it('asks nobody in bulk, and says which ones stay behind (#3040)', async () => {
    let n = 0;
    server.use(
      http.post('/api/quarantine/:id/approve', async ({ request }) => {
        expect(await request.json()).toEqual({ remove_siblings: true });
        n += 1;
        return HttpResponse.json(
          n === 1 ? { success: false, kept_library_copy: true } : { success: true },
        );
      }),
    );
    ok('/api/quarantine/ids', { success: true, ids: ['q1', 'q2'] }, 'get');
    await approveAllQuarantine(vi.fn(), async () => {});
    expect(toasts[0].message).toContain('Approved 1/2');
    expect(toasts[0].message).toContain("1 stays here, your library's copy is as good");
    expect(toasts[0].type).toBe('success');
  });

  it('staggers bulk quarantine approvals', async () => {
    // Each approve spawns a server-side re-import thread; firing fifty at once
    // is a stampede.
    ok('/api/quarantine/:id/approve');
    const sleeps: number[] = [];
    ok('/api/quarantine/ids', { success: true, ids: ['q1', 'q2', 'q3'] }, 'get');
    await approveAllQuarantine(vi.fn(), async (ms) => {
      sleeps.push(ms);
    });
    expect(sleeps).toEqual([500, 500, 500]);
  });

  // #3030: the entry's own file was replaced, and the new one is never deleted
  it('says so when the file was gone already, and which file is named first', async () => {
    ok('/api/verification/:id/delete', {
      success: true,
      file_deleted: false,
      other_file: '/m/Song.flac',
    });
    await unverifiedDelete('42', vi.fn(), '/data/music/A/01 - Song.m4a');
    expect(JSON.stringify(confirmCalls.at(-1))).toContain('01 - Song.m4a');
    expect(JSON.stringify(toasts.at(-1))).toContain('The song has another file now, and it stays.');
  });

  it('counts only the files it really deleted', async () => {
    ok('/api/verification/:id/delete', { success: true, file_deleted: false });
    await deleteAllUnverified(['1', '2'], vi.fn());
    expect(JSON.stringify(toasts.at(-1))).toContain('Deleted 0/2 files (2 were gone already)');
  });

  it('pluralises the clean-orphans result correctly', async () => {
    ok('/api/verification/clean-orphans', { success: true, removed: 1, checked: 10 });
    await cleanOrphans(vi.fn());
    expect(toasts[0].message).toBe('Removed 1 orphaned entry (checked 10)');

    toasts = [];
    ok('/api/verification/clean-orphans', { success: true, removed: 4, checked: 10 });
    await cleanOrphans(vi.fn());
    expect(toasts[0].message).toBe('Removed 4 orphaned entries (checked 10)');
  });

  it('does not clear an already-empty quarantine', async () => {
    const calls = ok('/api/quarantine/clear');
    await clearAllQuarantine([], vi.fn());
    expect(confirmCalls).toHaveLength(0);
    expect(calls).toHaveLength(0);
  });

  it('uses totalCount for the clear dialog count', async () => {
    confirmAnswer = false;
    ok('/api/quarantine/clear');
    await clearAllQuarantine([entry()], vi.fn(), 42);
    expect(confirmCalls).toHaveLength(1);
    expect(String(confirmCalls[0].message)).toContain('42');
    expect(String(confirmCalls[0].message)).not.toContain('all 1 ');
  });

  it('still clears when entries are empty but totalCount is positive', async () => {
    const calls = ok('/api/quarantine/clear');
    const onDone = vi.fn();
    await clearAllQuarantine([], onDone, 7);
    expect(confirmCalls).toHaveLength(1);
    expect(String(confirmCalls[0].message)).toContain('7');
    expect(calls).toHaveLength(1);
    expect(onDone).toHaveBeenCalled();
  });

  it('is a no-op for empty entries with no totalCount', async () => {
    const calls = ok('/api/quarantine/clear');
    await clearAllQuarantine([], vi.fn(), undefined);
    expect(confirmCalls).toHaveLength(0);
    expect(calls).toHaveLength(0);
  });

  it('delete-group with an unknown (null) count confirms without a number and still deletes siblings', async () => {
    const urls: string[] = [];
    server.use(
      http.delete('/api/quarantine/:id', ({ request }) => {
        urls.push(request.url);
        return HttpResponse.json({ success: true, deleted: 4 });
      }),
    );
    const onDone = vi.fn();
    await quarantineDeleteGroup(entry(), null, onDone);
    expect(confirmCalls).toHaveLength(1);
    expect(String(confirmCalls[0].message)).toContain('every quarantined candidate');
    expect(String(confirmCalls[0].message)).not.toMatch(/all \d/);
    expect(confirmCalls[0].confirmText).toBe('Delete all');
    expect(urls).toHaveLength(1);
    expect(urls[0]).toContain('siblings=1');
    expect(onDone).toHaveBeenCalled();
    // The toast uses the server's tally, not an invented local one.
    expect(toasts[0].message).toContain('4');
  });
});

// ── Wrong song ────────────────────────────────────────────────────────────

describe('delete all of one kind', () => {
  const notConfirmed = QUARANTINE_KINDS.find((kind) => kind.key === 'acoustid_unverified')!;
  const inLibrary = QUARANTINE_KINDS.find((kind) => kind.key === 'in_library')!;
  /** the server's side: what each question to it answers, and what was asked */
  const held = (ids: string[], present: string[] = []) => {
    const asked: string[] = [];
    const batches: string[][] = [];
    server.use(
      http.get('/api/quarantine/ids', ({ request }) => {
        asked.push(new URL(request.url).search);
        return HttpResponse.json({ success: true, ids });
      }),
      http.post('/api/quarantine/in-library', async ({ request }) => {
        const batch = ((await request.json()) as { ids: string[] }).ids;
        batches.push(batch);
        return HttpResponse.json({ success: true, ids: batch.filter((i) => present.includes(i)) });
      }),
    );
    return { asked, batches };
  };
  const sent = (calls: unknown[]) => calls.map((body) => JSON.parse(String(body)));

  it('confirms the count, then sends exactly the ids of that kind', async () => {
    const { asked, batches } = held(['a', 'c']);
    const calls = ok('/api/quarantine/delete', { success: true, deleted: 2, missing: 0 });
    const onDone = vi.fn();
    await deleteQuarantineKind(notConfirmed, onDone);
    expect(asked).toEqual(['?trigger=acoustid_unverified']);
    // only "in your library" needs the library
    expect(batches).toEqual([]);
    expect(String(confirmCalls[0].message)).toContain('the 2 quarantined files tagged');
    expect(confirmCalls[0].confirmText).toBe('Delete 2');
    expect(sent(calls)).toEqual([{ ids: ['a', 'c'] }]);
    expect(toasts.at(-1)?.message).toBe('Deleted 2 quarantined files');
    expect(onDone).toHaveBeenCalled();
  });

  it('counts along while it asks the library a few at a time (#3104)', async () => {
    const all = Array.from({ length: LIBRARY_CHECK_SIZE + 3 }, (_, i) => `q${i}`);
    const { batches } = held(all, ['q1', `q${LIBRARY_CHECK_SIZE}`]);
    const calls = ok('/api/quarantine/delete', { success: true, deleted: 2, missing: 0 });
    await deleteQuarantineKind(inLibrary, vi.fn());
    expect(batches.map((batch) => batch.length)).toEqual([LIBRARY_CHECK_SIZE, 3]);
    expect(said).toEqual([
      'Checking your library: 0 of 103 files…',
      'Checking your library: 100 of 103 files…',
    ]);
    expect(sent(calls)).toEqual([{ ids: ['q1', 'q100'] }]);
  });

  it('stops asking the library, and says nothing, once it was cancelled', async () => {
    const all = Array.from({ length: LIBRARY_CHECK_SIZE * 4 }, (_, i) => `q${i}`);
    const { batches } = held(all, all);
    const calls = ok('/api/quarantine/delete');
    stillOpen = () => batches.length < 2;
    await deleteQuarantineKind(inLibrary, vi.fn());
    expect(batches).toHaveLength(2);
    expect(calls).toHaveLength(0);
    expect(toasts).toEqual([]);
  });

  it('deletes nothing when the confirm is declined', async () => {
    confirmAnswer = false;
    held(['a']);
    const calls = ok('/api/quarantine/delete');
    await deleteQuarantineKind(notConfirmed, vi.fn());
    expect(confirmCalls).toHaveLength(1);
    expect(calls).toHaveLength(0);
  });

  it('deletes nothing when the server cannot say what is held', async () => {
    server.use(http.get('/api/quarantine/ids', () => new HttpResponse(null, { status: 500 })));
    const calls = ok('/api/quarantine/delete');
    await deleteQuarantineKind(notConfirmed, vi.fn());
    expect(confirmCalls[0].asked).toBe(false);
    expect(calls).toHaveLength(0);
    expect(toasts[0].message).toContain('nothing was deleted');
  });

  it('asks nothing when none of that kind is left', async () => {
    held([]);
    const calls = ok('/api/quarantine/delete');
    const onDone = vi.fn();
    await deleteQuarantineKind(notConfirmed, onDone);
    expect(confirmCalls[0].asked).toBe(false);
    expect(calls).toHaveLength(0);
    expect(toasts[0].message).toContain('is left');
    expect(onDone).toHaveBeenCalled();
  });
});

describe('wrong song', () => {
  it('rejects the file, refreshes, and opens a search for what was asked for', async () => {
    // TheHomeGuy: deleting a wrong grab told SoulSync nothing about which
    // song he meant. now the asked-for song goes back on the wishlist and
    // the interactive search opens on it.
    vi.mocked(openWrongSongSearch).mockClear();
    const track = { id: 'sp-1', name: 'Dead or Alive', artist: 'Lil Yee', album: 'Alive' };
    const calls = ok('/api/verification/:id/wrong-song', { success: true, wishlist_track: track });
    const onDone = vi.fn();

    await unverifiedWrongSong('42', '"Dead or Alive" by Lil Yee', onDone);

    expect(confirmCalls).toHaveLength(1);
    expect(String(confirmCalls[0].message)).toContain('"Dead or Alive" by Lil Yee');
    expect(calls).toHaveLength(1);
    expect(onDone).toHaveBeenCalledTimes(1);
    expect(openWrongSongSearch).toHaveBeenCalledWith(track);
  });

  it('does nothing when the dialog is declined', async () => {
    vi.mocked(openWrongSongSearch).mockClear();
    confirmAnswer = false;
    const calls = ok('/api/verification/:id/wrong-song');
    await unverifiedWrongSong('42', 'it', vi.fn());
    expect(calls).toHaveLength(0);
    expect(openWrongSongSearch).not.toHaveBeenCalled();
  });

  it('does not claim a file was deleted when the recorded one was already gone', async () => {
    const track = { id: 'sp-1', name: 'Dead or Alive' };
    ok('/api/verification/:id/wrong-song', {
      success: true,
      file_deleted: false,
      wishlist_track: track,
    });

    await unverifiedWrongSong('42', 'it', vi.fn());

    expect(toasts.at(-1)?.message).toBe(
      'The recorded file was already gone, so no file was deleted. Pick the right one, or close and the wishlist keeps looking.',
    );
  });

  it('says why when the server refuses, and opens no search', async () => {
    vi.mocked(openWrongSongSearch).mockClear();
    server.use(
      http.post('/api/verification/:id/wrong-song', () =>
        HttpResponse.json(
          { success: false, error: "There's no record of which song was asked for" },
          { status: 400 },
        ),
      ),
    );
    const onDone = vi.fn();
    await unverifiedWrongSong('42', 'it', onDone);
    expect(toasts.at(-1)).toEqual({
      message: "There's no record of which song was asked for",
      type: 'error',
    });
    expect(onDone).not.toHaveBeenCalled();
    expect(openWrongSongSearch).not.toHaveBeenCalled();
  });
});
