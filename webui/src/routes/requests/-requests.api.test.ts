import { describe, expect, it } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';

import type { MusicRequestGroup, MusicRequestRow } from './-requests.types';

import {
  approveAllMusicRequests,
  approveMusicRequest,
  declineMusicRequest,
  deleteMusicRequest,
  fetchAcquisitionModes,
  fetchMusicRequestCounts,
  fetchMusicRequestQuota,
  fetchAwaitingQueue,
  fetchMusicRequests,
  markMediaRequestPicked,
  markMusicRequestsSeen,
  normalizeCounts,
  normalizeModes,
  saveAcquisitionModes,
  normalizeQuota,
  withdrawMusicRequest,
} from './-requests.api';

const group: MusicRequestGroup = {
  key: 'album:abc',
  profile_id: 3,
  requester_name: 'Kim',
  kind: 'album',
  title: 'Blue',
  artist: 'Joni Mitchell',
  album: 'Blue',
  image_url: null,
  track_ids: ['t1', 't2'],
  tracks: [
    { id: 't1', title: 'All I Want' },
    { id: 't2', title: 'My Old Man' },
  ],
  track_count: 2,
  created_at: '2026-09-24 10:00:00',
  status: 'pending',
};

const row: MusicRequestRow = {
  id: 9,
  profile_id: 3,
  requester_name: 'Kim',
  group_key: 'album:def',
  kind: 'album',
  title: 'Court and Spark',
  artist: 'Joni Mitchell',
  tracks: [],
  track_count: 0,
  status: 'approved',
};

describe('music requests api', () => {
  it('loads every status and maps asks_first', async () => {
    server.use(
      http.get('/api/requests/music', ({ request }) => {
        const url = new URL(request.url);
        expect(url.searchParams.get('status')).toBe('all');
        expect(request.headers.get('X-Profile-Id')).toBe('3');
        return HttpResponse.json({
          success: true,
          pending: [group],
          history: [row],
          counts: { pending: 1, approved: 1 },
          asks_first: true,
        });
      }),
    );

    await expect(fetchMusicRequests(3)).resolves.toEqual({
      pending: [group],
      history: [row],
      pendingVideos: [],
      videoHistory: [],
      pendingMedia: [],
      mediaHistory: [],
      counts: { pending: 1, approved: 1, available: 0, declined: 0, removed: 0 },
      asksFirst: true,
      quota: null,
      acquisition: { music: 'auto', movie: 'auto', tv: 'auto', anime: 'auto', audiobook: 'auto' },
      animeSide: false,
      awaiting: 0,
    });
  });

  it('surfaces the backend error', async () => {
    server.use(
      http.get('/api/requests/music', () =>
        HttpResponse.json({ success: false, error: 'profile_required' }, { status: 401 }),
      ),
    );

    await expect(fetchMusicRequests(1)).rejects.toThrow('profile_required');
  });

  it('reads badge counts', async () => {
    server.use(
      http.get('/api/requests/music/counts', () =>
        HttpResponse.json({ success: true, pending: 4, updates: 2 }),
      ),
    );

    await expect(fetchMusicRequestCounts(1)).resolves.toEqual({ pending: 4, updates: 2 });
  });

  it('approves and declines by owner and key', async () => {
    const bodies: unknown[] = [];
    server.use(
      http.post('/api/requests/music/approve', async ({ request }) => {
        bodies.push(await request.json());
        return HttpResponse.json({ success: true, approved: 2 });
      }),
      http.post('/api/requests/music/decline', async ({ request }) => {
        bodies.push(await request.json());
        return HttpResponse.json({ success: true });
      }),
    );

    await approveMusicRequest(1, { profile_id: 3, key: 'album:abc' });
    await declineMusicRequest(1, { profile_id: 3, key: 'album:abc', response: 'not today' });

    expect(bodies).toEqual([
      { profile_id: 3, key: 'album:abc' },
      { profile_id: 3, key: 'album:abc', response: 'not today' },
    ]);
  });

  it('reports a request that stopped waiting', async () => {
    server.use(
      http.post('/api/requests/music/approve', () =>
        HttpResponse.json(
          { success: false, error: "That request isn't waiting any more" },
          { status: 409 },
        ),
      ),
    );

    await expect(approveMusicRequest(1, { profile_id: 3, key: 'gone' })).rejects.toThrow(
      "That request isn't waiting any more",
    );
  });

  it('withdraws, removes history and marks seen', async () => {
    const hits: string[] = [];
    server.use(
      http.post('/api/requests/music/withdraw', async ({ request }) => {
        hits.push(`withdraw:${((await request.json()) as { key: string }).key}`);
        return HttpResponse.json({ success: true });
      }),
      http.delete('/api/requests/music/:id', ({ params }) => {
        hits.push(`delete:${String(params.id)}`);
        return HttpResponse.json({ success: true });
      }),
      http.post('/api/requests/music/seen', () => {
        hits.push('seen');
        return HttpResponse.json({ success: true, marked: 1 });
      }),
    );

    await withdrawMusicRequest(3, 'album:abc');
    await deleteMusicRequest(3, 9);
    await markMusicRequestsSeen(3);

    expect(hits).toEqual(['withdraw:album:abc', 'delete:9', 'seen']);
  });

  it('maps the member quota off the list', async () => {
    server.use(
      http.get('/api/requests/music', () =>
        HttpResponse.json({
          success: true,
          pending: [],
          history: [],
          counts: {},
          asks_first: true,
          quota: { limit: 3, days: 7, used: 1, remaining: 2 },
        }),
      ),
    );

    const list = await fetchMusicRequests(3);
    expect(list.quota).toEqual({ limit: 3, days: 7, used: 1, remaining: 2 });
  });

  it('reads the quota on its own', async () => {
    server.use(
      http.get('/api/requests/music/quota', ({ request }) => {
        expect(request.headers.get('X-Profile-Id')).toBe('3');
        return HttpResponse.json({
          success: true,
          quota: { limit: 5, days: 30, used: 5, remaining: 0 },
        });
      }),
    );

    await expect(fetchMusicRequestQuota(3)).resolves.toEqual({
      limit: 5,
      days: 30,
      used: 5,
      remaining: 0,
    });
  });

  it('treats no limit as null', () => {
    expect(normalizeQuota(null)).toBeNull();
    expect(normalizeQuota(undefined)).toBeNull();
    expect(normalizeQuota({ limit: 0, days: 7 })).toBeNull();
    // remaining missing: worked out from used
    expect(normalizeQuota({ limit: 3, days: 7, used: 5 })).toEqual({
      limit: 3,
      days: 7,
      used: 5,
      remaining: 0,
    });
  });

  it('approves everything waiting, or one profile', async () => {
    const bodies: unknown[] = [];
    server.use(
      http.post('/api/requests/music/approve-all', async ({ request }) => {
        bodies.push(await request.json());
        return HttpResponse.json({ success: true, approved: 4 });
      }),
    );

    await expect(approveAllMusicRequests(1)).resolves.toBe(4);
    await expect(approveAllMusicRequests(1, 3)).resolves.toBe(4);
    expect(bodies).toEqual([{}, { profile_id: 3 }]);
  });

  it('surfaces an approve-all refusal', async () => {
    server.use(
      http.post('/api/requests/music/approve-all', () =>
        HttpResponse.json({ success: false, error: 'Admin only' }, { status: 403 }),
      ),
    );

    await expect(approveAllMusicRequests(3)).rejects.toThrow('Admin only');
  });

  it('fills missing counts with zero', () => {
    expect(normalizeCounts(undefined)).toEqual({
      pending: 0,
      approved: 0,
      available: 0,
      declined: 0,
      removed: 0,
    });
  });

  // ── #2199: approved requests waiting for a release pick ──

  it('reads every kind as automatic unless it says manual', () => {
    expect(normalizeModes({ tv: 'manual', music: 'sometimes' as never })).toEqual({
      music: 'auto',
      movie: 'auto',
      tv: 'manual',
      // anime with nothing saved reads tv's (PR 4)
      anime: 'manual',
      audiobook: 'auto',
    });
  });

  it('reads the modes with whether this viewer may change them', async () => {
    server.use(
      http.get('/api/requests/acquisition', () =>
        HttpResponse.json({ success: true, modes: { tv: 'manual' }, may_change: true }),
      ),
    );
    await expect(fetchAcquisitionModes(1)).resolves.toEqual({
      // anime with nothing saved reads tv's (PR 4)
      modes: { music: 'auto', movie: 'auto', tv: 'manual', anime: 'manual', audiobook: 'auto' },
      mayChange: true,
      animeSide: false,
    });
    server.use(
      http.get('/api/requests/acquisition', () => HttpResponse.json({ success: true, modes: {} })),
    );
    expect((await fetchAcquisitionModes(3)).mayChange).toBe(false);
  });

  it('saves only the kinds that changed', async () => {
    const bodies: unknown[] = [];
    server.use(
      http.put('/api/requests/acquisition', async ({ request }) => {
        bodies.push(await request.json());
        return HttpResponse.json({ success: true, modes: { audiobook: 'manual' } });
      }),
    );
    await expect(saveAcquisitionModes(1, { audiobook: 'manual' })).resolves.toMatchObject({
      audiobook: 'manual',
      music: 'auto',
    });
    expect(bodies).toEqual([{ modes: { audiobook: 'manual' } }]);
  });

  it('builds the pick queue from both sides, a refusing side adds nothing', async () => {
    server.use(
      http.get('/api/requests/awaiting', () =>
        HttpResponse.json({ success: true, music: [{ key: 'track:1' }], media: [] }),
      ),
      http.get('/api/video/requests/awaiting', () =>
        HttpResponse.json({ success: false, error: 'Admin only.' }, { status: 403 }),
      ),
    );
    const queue = await fetchAwaitingQueue(7);
    expect(queue.music).toHaveLength(1);
    expect(queue.video).toEqual([]);
  });

  it('tells the server a book had its release picked', async () => {
    let hit = '';
    server.use(
      http.post('/api/requests/media/:id/picked', ({ params }) => {
        hit = String(params.id);
        return HttpResponse.json({ success: true });
      }),
    );
    await markMediaRequestPicked(1, 52);
    expect(hit).toBe('52');
  });
});
