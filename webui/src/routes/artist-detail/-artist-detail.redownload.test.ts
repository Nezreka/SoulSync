import { afterEach, describe, expect, it, vi } from 'vitest';

import type { InspectorCandidate } from '../../features/downloads/inspector';
import type { EnhancedAlbum } from './-artist-detail.enhanced';

import { decisionPill, rejectionSummary } from '../../features/downloads/decisions';
import {
  bestCandidateIndex,
  msClock,
  overrideBlockedReason,
  overrideConfirm,
  scoreClass,
} from '../../features/downloads/inspector';
import {
  startRedownloadRequest,
  followRedownload,
  redownloadAlbumFlow,
  stopRedownloadProgress,
  streamRedownloadSources,
  sureMatch,
  trackFormatBadge,
} from './-artist-detail.redownload';

/**
 * The redownload layer: the pure label helpers, the NDJSON source stream, the
 * 1.5s progress poller, and the #911 canonical-source album flow.
 */

afterEach(() => {
  stopRedownloadProgress();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  delete window.showToast;
  delete window.openDownloadMissingModalForArtistAlbum;
  delete window.registerArtistDownload;
});

describe('pure helpers', () => {
  it('badges only known audio extensions', () => {
    expect(trackFormatBadge('/music/a.flac')).toBe('FLAC');
    expect(trackFormatBadge('/music/a.mp3')).toBe('MP3');
    expect(trackFormatBadge('/music/a.txt')).toBe('');
    expect(trackFormatBadge(undefined)).toBe('');
  });

  it('bands scores at 90/70 and formats m:ss', () => {
    expect(scoreClass(95)).toBe('high');
    expect(scoreClass(70)).toBe('medium');
    expect(scoreClass(69)).toBe('low');
    expect(msClock(83_000)).toBe('1:23');
    expect(msClock(0)).toBe('');
    expect(msClock(undefined)).toBe('');
  });

  it('the best candidate is the highest-confidence NON-blacklisted one', () => {
    const candidates = [
      { confidence: 0.99, blacklisted: true, _globalIdx: 0 },
      { confidence: 0.7, _globalIdx: 1 },
      { confidence: 0.9, _globalIdx: 2 },
    ] as InspectorCandidate[];
    expect(bestCandidateIndex(candidates)).toBe(2);
    expect(bestCandidateIndex([])).toBe(-1);
  });
});

describe('the source stream', () => {
  function ndjsonResponse(chunks: string[]) {
    const encoder = new TextEncoder();
    let i = 0;
    const body = new ReadableStream({
      pull(controller) {
        if (i < chunks.length) controller.enqueue(encoder.encode(chunks[i++]));
        else controller.close();
      },
    });
    return new Response(body);
  }

  it('parses per-source lines, assigns global indices, skips junk', async () => {
    // The second line is split across chunks to exercise the buffer stitch.
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        ndjsonResponse([
          '{"source":"soulseek","candidates":[{"display_name":"a"},{"display_name":"b"}]}\n',
          'not json\n{"source":"tidal","candi',
          'dates":[{"display_name":"c"}]}\n{"done":true}\n',
        ]),
      ),
    );
    const seen: [string, number][] = [];
    const all = await streamRedownloadSources(9, {}, (source, candidates) => {
      seen.push([source, candidates.length]);
    });
    expect(seen).toEqual([
      ['soulseek', 2],
      ['tidal', 1],
    ]);
    expect(all.map((c) => c._globalIdx)).toEqual([0, 1, 2]);
    expect(all[2].display_name).toBe('c');
  });
});

describe('following a redownload', () => {
  const follow = (answers: (Record<string, unknown> | number)[]) => {
    vi.useFakeTimers();
    window.showToast = vi.fn() as never;
    const asked: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        asked.push(String(input));
        const next = answers.length > 1 ? answers.shift()! : answers[0];
        return typeof next === 'number'
          ? new Response('{}', { status: next })
          : new Response(JSON.stringify({ phase: 'downloading', tasks: [next] }));
      }),
    );
    const seen = {
      asked,
      ticks: [] as string[],
      onComplete: vi.fn(),
      onFailed: vi.fn(),
      onTimeout: vi.fn(),
    };
    followRedownload('redownload_batch_1', { ...seen, onTick: (p) => seen.ticks.push(p.text) });
    return seen;
  };

  it('asks about its own batch only, and says where it is until it is done', async () => {
    const seen = follow([
      { status: 'searching' },
      { status: 'downloading', progress: 40.4 },
      { status: 'post_processing', progress: 95 },
      { status: 'completed', progress: 100 },
    ]);
    await vi.advanceTimersByTimeAsync(4500);
    expect(seen.onComplete).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1500);
    expect(seen.ticks).toEqual([
      'Looking for the file...',
      'Downloading... 40%',
      'Checking it and putting it in your library...',
      'Done. The new file took the old one’s place.',
    ]);
    expect(seen.onComplete).toHaveBeenCalledTimes(1);
    expect(window.showToast).toHaveBeenCalledTimes(1);
    // over: nobody asks again
    await vi.advanceTimersByTimeAsync(10_000);
    expect(seen.asked).toEqual(Array(4).fill('/api/playlists/redownload_batch_1/download_status'));
  });

  it('a download that failed is never called done', async () => {
    for (const status of ['failed', 'not_found', 'cancelled']) {
      const seen = follow([{ status, error_message: 'the peer left' }]);
      await vi.advanceTimersByTimeAsync(1500);
      expect(seen.onFailed).toHaveBeenCalledWith('the peer left');
      expect(seen.onComplete).not.toHaveBeenCalled();
      expect(window.showToast).not.toHaveBeenCalled();
      vi.useRealTimers();
    }
  });

  it('stops after five minutes, or when the batch was cleared away', async () => {
    const slow = follow([{ status: 'queued' }]);
    await vi.advanceTimersByTimeAsync(300_000);
    expect(slow.onTimeout).toHaveBeenCalledTimes(1);
    vi.useRealTimers();
    const gone = follow([404]);
    await vi.advanceTimersByTimeAsync(3000);
    expect(gone.onTimeout).toHaveBeenCalledTimes(1);
    expect(gone.onComplete).not.toHaveBeenCalled();
  });
});

describe('taking a song as known', () => {
  const data = (best: Record<string, unknown>) => ({
    best_match: { source: 'itunes' },
    metadata_results: { itunes: [best], spotify: [{ name: 'Other', match_score: 0.99 }] },
  });
  it('its own match, or one nearly the same', () => {
    expect(sureMatch(data({ name: 'A', match_score: 0.4, is_current_match: true }))).toEqual({
      name: 'A',
      match_score: 0.4,
      is_current_match: true,
      _source: 'itunes',
    });
    expect(sureMatch(data({ name: 'A', match_score: 0.9 }))?._source).toBe('itunes');
    expect(sureMatch(data({ name: 'A', match_score: 0.89 }))).toBeNull();
    expect(sureMatch({ metadata_results: {}, best_match: null })).toBeNull();
  });
});

describe('redownloadAlbumFlow (#911)', () => {
  it('pulls the canonical edition and hands off to the shared modal', async () => {
    const fetchSpy = vi.fn(
      async (_input: RequestInfo | URL, _init?: RequestInit) =>
        new Response(
          JSON.stringify({
            success: true,
            album: { id: 'dz7', name: 'Selected Ambient Works' },
            tracks: [
              { id: 't1', name: 'Xtal' },
              { id: 't2', name: 'Tha' },
            ],
          }),
        ),
    );
    vi.stubGlobal('fetch', fetchSpy);
    const openModal = vi.fn();
    const register = vi.fn();
    window.openDownloadMissingModalForArtistAlbum = openModal as never;
    window.registerArtistDownload = register as never;

    // deezer_id only — canonical resolution must pick deezer, not Spotify.
    await redownloadAlbumFlow(
      { id: 7, title: 'Selected Ambient Works', deezer_id: 'dz7' } as EnhancedAlbum,
      'Aphex Twin',
    );

    const url = String(fetchSpy.mock.calls[0]?.[0]);
    expect(url).toContain('/api/album/dz7/tracks');
    expect(url).toContain('source=deezer');
    expect(openModal).toHaveBeenCalledTimes(1);
    const args = openModal.mock.calls[0];
    expect(args?.[0]).toBe('library_redownload_dz7');
    expect(args?.[1]).toBe('[Aphex Twin] Selected Ambient Works');
    // Every track carries the album context the modal needs.
    expect((args?.[2] as { album: { name: string } }[])[0].album.name).toBe(
      'Selected Ambient Works',
    );
    expect(register).toHaveBeenCalledWith(
      expect.objectContaining({ name: 'Aphex Twin' }),
      expect.objectContaining({ id: 'dz7' }),
      'library_redownload_dz7',
      'album',
    );
  });

  it('refuses outright when there is nothing to identify the album by', async () => {
    const fetchSpy = vi.fn(
      async (_input: RequestInfo | URL, _init?: RequestInit) => new Response('{}'),
    );
    vi.stubGlobal('fetch', fetchSpy);
    window.showToast = vi.fn() as never;
    await redownloadAlbumFlow({ id: 7, title: '' } as EnhancedAlbum, '');
    expect(window.showToast).toHaveBeenCalledWith(
      'No album ID or name available for redownload',
      'warning',
    );
    expect(fetchSpy).not.toHaveBeenCalled();
  });
});

describe('rejected candidates', () => {
  const rej = (code: string, stage: string, detail = '', extra: Partial<InspectorCandidate> = {}) =>
    ({
      _globalIdx: -1,
      decision: { accepted: false, code, stage, detail, score: 0.4 },
      ...extra,
    }) as InspectorCandidate;

  it('keeps rejected rows out of the selectable list', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response(
            `${JSON.stringify({
              source: 'soulseek',
              candidates: [{ display_name: 'ok', confidence: 0.9 }],
              rejected: [{ display_name: 'live', confidence: 0.99 }],
              rejected_total: 7,
              rejected_counts: { version_conflict: 5, match_weak: 2 },
            })}\n{"done":true}\n`,
          ),
      ),
    );
    let summary: {
      total: number;
      rows: InspectorCandidate[];
      counts: Record<string, number>;
    } | null = null;
    const all = await streamRedownloadSources(1, {}, (_source, _fresh, _all, rejected) => {
      summary = rejected;
    });
    expect(all.map((c) => c.display_name)).toEqual(['ok']);
    // A rejected row can outscore everything and still never be the pick.
    expect(bestCandidateIndex(all)).toBe(0);
    expect(summary!.total).toBe(7);
    expect(summary!.rows[0]._globalIdx).toBe(-1);
    expect(rejectionSummary(summary!.counts)).toBe('5 wrong version · 2 weak match');
  });

  it('an old-shape line with no rejected fields still parses', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('{"source":"tidal","candidates":[]}\n')),
    );
    let total = -1;
    await streamRedownloadSources(1, {}, (_s, _f, _a, rejected) => {
      total = rejected.total;
    });
    expect(total).toBe(0);
  });

  it('turns codes into short pills', () => {
    expect(
      decisionPill(
        rej(
          'version_conflict',
          'version',
          'live version, asked for the original (match 0.58 before the penalty)',
        ),
      ),
    ).toBe('version: live');
    expect(
      decisionPill(
        rej('version_conflict', 'version', "asked for the live version, this isn't marked live"),
      ),
    ).toBe('not live');
    expect(
      decisionPill(rej('duration_mismatch', 'duration', '', { duration: 30_000 }), 238_000),
    ).toBe('too short');
    expect(
      decisionPill(rej('duration_mismatch', 'duration', '', { duration: 400_000 }), 238_000),
    ).toBe('too long');
    expect(decisionPill(rej('below_profile', 'quality'))).toBe('below your profile');
    expect(decisionPill(rej('some_future_code', 'policy'))).toBe('some future code');
    expect(decisionPill({})).toBe('');
  });

  it('refuses overrides the pipeline would undo anyway', () => {
    expect(overrideBlockedReason(rej('preview', 'preview'))).toMatch(/preview clips/);
    expect(overrideBlockedReason(rej('duration_mismatch', 'duration'))).toMatch(/length/);
    expect(overrideBlockedReason(rej('blacklisted', 'policy'))).toMatch(/blacklist/);
    expect(overrideBlockedReason(rej('match_weak', 'identity'))).toBeNull();
    expect(overrideBlockedReason(rej('below_profile', 'quality'))).toBeNull();
  });

  it('warns harder about identity than quality', () => {
    const want = { name: 'Fade Into You', artist: 'Mazzy Star' };
    const identity = overrideConfirm(
      rej('artist_mismatch', 'identity', 'Hope Sandoval vs Mazzy Star'),
      want,
    );
    expect(identity.destructive).toBe(true);
    expect(identity.message).toContain('"Fade Into You" by Mazzy Star');
    expect(identity.message).toContain('AcoustID');
    const version = overrideConfirm(
      rej('version_conflict', 'version', 'live version, asked for the original'),
      want,
    );
    expect(version.destructive).toBe(true);
    const quality = overrideConfirm(
      rej('below_profile', 'quality', "MP3 320 doesn't meet the quality profile"),
      want,
    );
    expect(quality.destructive).toBe(false);
    expect(quality.message).toContain('quality check after download is skipped for this one file');
    for (const opts of [identity, version, quality]) {
      expect(opts.message).toContain('Your settings stay as they are');
    }
  });

  it('sends the overridden rule with the start request, and nothing for a normal pick', async () => {
    const fetchSpy = vi.fn(
      async () => new Response(JSON.stringify({ success: true, task_id: 't', batch_id: 'b' })),
    );
    vi.stubGlobal('fetch', fetchSpy);
    expect(await startRedownloadRequest(1, {}, rej('below_profile', 'quality'), true)).toBe('b');
    await startRedownloadRequest(
      1,
      {},
      {
        _globalIdx: 0,
        decision: { accepted: true, code: 'accepted', stage: 'decision', detail: '', score: 1 },
      },
      true,
    );
    const bodies = fetchSpy.mock.calls.map((call) =>
      JSON.parse(String((call as unknown as [string, RequestInit])[1].body)),
    );
    expect(bodies[0].override).toEqual({ code: 'below_profile', stage: 'quality' });
    expect(bodies[1].override).toBeUndefined();
  });

  it('without a pick it asks the server to find one', async () => {
    const fetchSpy = vi.fn(async () => new Response(JSON.stringify({ success: true })));
    vi.stubGlobal('fetch', fetchSpy);
    await startRedownloadRequest(1, { name: 'Song' }, null, true);
    const [url, init] = fetchSpy.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe('/api/library/track/1/redownload/start');
    expect(JSON.parse(String(init.body))).toEqual({
      metadata: { name: 'Song' },
      auto: true,
      delete_old_file: true,
    });
  });
});
