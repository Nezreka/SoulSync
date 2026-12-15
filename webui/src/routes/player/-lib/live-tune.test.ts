import { HttpResponse, delay, http } from 'msw';
import { describe, expect, it } from 'vitest';

import { server } from '@/test/msw';

import {
  LIVE_CLIENT_HEADER,
  LIVE_TUNE_TIMEOUT_MS,
  convertLiveChannel,
  heartbeatLiveChannel,
  leaveLiveChannel,
  liveClientId,
  tuneLiveChannel,
} from './live';

const SESSION = { playlist_url: '/api/live/stream/c1/stream.m3u8', viewers: 1 };

describe('tuning a live channel (#2698)', () => {
  it('waits past the shared 10 s deadline for a cold channel’s first playlist', async () => {
    // the server waits for the playlist up to its startup timeout (15 s by
    // default) and then answers 200: the tune used to give up at 10 s
    server.use(
      http.post('*/api/live/tune/c1', async () => {
        await delay(10_500);
        return HttpResponse.json({ success: true, session: SESSION });
      }),
    );
    const res = await tuneLiveChannel('c1');
    expect(res.success).toBe(true);
    expect(res.session?.playlist_url).toBe(SESSION.playlist_url);
  }, 20_000);

  it('outlasts the longest startup wait the server allows', () => {
    expect(LIVE_TUNE_TIMEOUT_MS).toBeGreaterThan(120_000);
  });

  it('can be dropped when the viewer flips channel mid-tune', async () => {
    server.use(
      http.post('*/api/live/tune/c1', async () => {
        await delay(5_000);
        return HttpResponse.json({ success: true, session: SESSION });
      }),
    );
    const aborter = new AbortController();
    const pending = tuneLiveChannel('c1', aborter.signal);
    aborter.abort();
    await expect(pending).rejects.toThrow();
  });
});

describe('each tab is its own viewer (#2699)', () => {
  it('sends the same tab id with the tune, heartbeat, leave and conversion', async () => {
    const seen: (string | null)[] = [];
    const note = ({ request }: { request: Request }) => {
      seen.push(request.headers.get(LIVE_CLIENT_HEADER));
    };
    server.use(
      http.post('*/api/live/tune/c1', (info) => {
        note(info);
        return HttpResponse.json({ success: true, session: SESSION });
      }),
      http.post('*/api/live/heartbeat/c1', (info) => {
        note(info);
        return HttpResponse.json({ success: true });
      }),
      http.post('*/api/live/leave/c1', (info) => {
        note(info);
        return HttpResponse.json({ success: true });
      }),
      http.post('*/api/live/convert/c1', (info) => {
        note(info);
        return HttpResponse.json({ success: true, converted: true, reason: 'converting' });
      }),
    );
    await tuneLiveChannel('c1');
    await heartbeatLiveChannel('c1');
    expect((await convertLiveChannel('c1')).converted).toBe(true);
    await leaveLiveChannel('c1');
    expect(seen).toHaveLength(4);
    expect(new Set(seen)).toEqual(new Set([liveClientId()]));
    expect(liveClientId()).toMatch(/\S{8,}/);
  });
});
