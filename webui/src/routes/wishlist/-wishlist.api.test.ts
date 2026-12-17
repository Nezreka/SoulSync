import { beforeEach, describe, expect, it, vi } from 'vitest';

import { bulkWishlistActionChunked, BULK_WISHLIST_MAX_IDS } from './-wishlist.api';

function jsonResponse(payload: unknown) {
  return new Response(JSON.stringify(payload), {
    status: 200,
    headers: { 'content-type': 'application/json' },
  });
}

describe('bulkWishlistActionChunked', () => {
  beforeEach(() => {
    vi.unstubAllGlobals();
  });

  it('sends one call when the ids fit the server cap', async () => {
    const seen: string[][] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const body = (await (input as Request).json()) as { track_ids: string[] };
        seen.push(body.track_ids);
        return jsonResponse({
          success: true,
          results: body.track_ids.map((id) => ({ id, ok: true, message: 'Queued' })),
        });
      }),
    );

    const response = await bulkWishlistActionChunked('grab', ['a', 'b']);
    expect(seen).toEqual([['a', 'b']]);
    expect(response.results).toHaveLength(2);
  });

  it('splits oversized selections into capped chunks and merges results', async () => {
    const seen: string[][] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const body = (await (input as Request).json()) as { track_ids: string[] };
        seen.push(body.track_ids);
        return jsonResponse({
          success: true,
          results: body.track_ids.map((id) => ({ id, ok: true, message: 'Queued' })),
        });
      }),
    );

    const ids = Array.from({ length: BULK_WISHLIST_MAX_IDS + 50 }, (_, i) => `t${i}`);
    const response = await bulkWishlistActionChunked('retry', ids);

    expect(seen).toHaveLength(2);
    expect(seen[0]).toHaveLength(BULK_WISHLIST_MAX_IDS);
    expect(seen[1]).toHaveLength(50);
    // Merged back into one per-item list, in order.
    expect(response.results?.map((r) => r.id)).toEqual(ids);
  });

  it('reports partial progress when a later chunk fails', async () => {
    let calls = 0;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        calls += 1;
        const body = (await (input as Request).json()) as { track_ids: string[] };
        if (calls === 2) {
          return new Response(JSON.stringify({ error: 'busy' }), { status: 409 });
        }
        return jsonResponse({
          success: true,
          results: body.track_ids.map((id) => ({ id, ok: true, message: 'ok' })),
        });
      }),
    );

    const ids = Array.from({ length: BULK_WISHLIST_MAX_IDS + 10 }, (_, i) => `t${i}`);
    await expect(bulkWishlistActionChunked('grab', ids)).rejects.toThrow(
      `stopped after ${BULK_WISHLIST_MAX_IDS} of ${ids.length} tracks`,
    );
  });
});

describe('the heavy wishlist reads (#2689)', () => {
  it('never ask again after a timeout or a server error, once after a network blip', async () => {
    const { retryWishlistRead, WISHLIST_READ_TIMEOUT_MS } = await import('./-wishlist.api');
    const { TimeoutError, HTTPError } = await import('ky');
    const timeout = Object.create(TimeoutError.prototype) as Error;
    const http = Object.create(HTTPError.prototype) as Error;
    expect(retryWishlistRead(0, timeout)).toBe(false);
    expect(retryWishlistRead(0, http)).toBe(false);
    expect(retryWishlistRead(0, new TypeError('Failed to fetch'))).toBe(true);
    expect(retryWishlistRead(1, new TypeError('Failed to fetch'))).toBe(false);
    // well past the shared 10 s deadline a big wishlist outran
    expect(WISHLIST_READ_TIMEOUT_MS).toBeGreaterThanOrEqual(120_000);
  });
});

describe('the music list pages (#2649)', () => {
  it('asks for the next page only while a full page came back and more are counted', async () => {
    const { nextWishlistTracksOffset } = await import('./-wishlist.api');
    const rows = (n: number) => Array.from({ length: n }, () => ({}));
    expect(nextWishlistTracksOffset({ tracks: rows(10), total: 25 }, 0, 10)).toBe(10);
    expect(nextWishlistTracksOffset({ tracks: rows(10), total: 20 }, 10, 10)).toBeUndefined();
    expect(nextWishlistTracksOffset({ tracks: rows(5), total: 25 }, 20, 10)).toBeUndefined();
    // a server that doesn't count: a short page is the last
    expect(nextWishlistTracksOffset({ tracks: rows(10) }, 0, 10)).toBe(10);
    expect(nextWishlistTracksOffset({ tracks: [] }, 10, 10)).toBeUndefined();
  });
});
