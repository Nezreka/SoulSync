import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { afterEach, describe, expect, it } from 'vitest';

import { server } from '@/test/msw';

import { LivePlaybackSettings } from './live-playback-settings';

const PLAYBACK = {
  video: 'auto',
  encoder: 'cpu',
  segment_seconds: 3,
  timeshift_minutes: 30,
  client_buffer_seconds: 30,
  max_streams: 0,
  startup_timeout_seconds: 15,
  reconnect: true,
  cache_dir: '',
  cpu_preset: 'veryfast',
  cpu_max_height: 0,
  cpu_max_fps: 0,
};

afterEach(cleanup);

describe('live tv playback settings: the cpu (#2701)', () => {
  it('offers the cpu speed, size and frame rate, and saves a choice', async () => {
    const saved: unknown[] = [];
    server.use(
      http.get('*/api/live/settings', () =>
        HttpResponse.json({
          success: true,
          refresh_hours: 12,
          playback: PLAYBACK,
          converting_with: 'CPU',
          default_cache_dir: '/data',
        }),
      ),
      http.put('*/api/live/settings', async ({ request }) => {
        const body = (await request.json()) as { playback: Record<string, unknown> };
        saved.push(body.playback);
        return HttpResponse.json({
          success: true,
          refresh_hours: 12,
          playback: { ...PLAYBACK, ...body.playback },
          converting_with: 'CPU',
          default_cache_dir: '/data',
        });
      }),
    );
    render(<LivePlaybackSettings />);
    const speed = (await screen.findByLabelText('CPU speed')) as HTMLSelectElement;
    expect(speed.value).toBe('veryfast');
    expect(screen.getByLabelText('cpu_max_height')).toBeTruthy();
    expect(screen.getByLabelText('cpu_max_fps')).toBeTruthy();
    fireEvent.change(speed, { target: { value: 'superfast' } });
    await waitFor(() => expect(saved).toEqual([{ cpu_preset: 'superfast' }]));
    fireEvent.change(screen.getByLabelText('cpu_max_fps'), { target: { value: '30' } });
    await waitFor(() => expect(saved.at(-1)).toEqual({ cpu_max_fps: 30 }));
    expect(screen.getByText(/H.264 passes through untouched/)).toBeTruthy();
  });
});
