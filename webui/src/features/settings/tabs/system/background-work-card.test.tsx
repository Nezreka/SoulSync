import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { server } from '@/test/msw';

import { BackgroundWorkCard } from './background-work-card';

let saved: { mode: string; music: { enabled: boolean } };
const puts: unknown[] = [];

beforeEach(() => {
  saved = { mode: 'smart', music: { enabled: true } };
  puts.length = 0;
  window.showToast = vi.fn();
  server.use(
    http.get('/api/background-work/settings', () => HttpResponse.json({ success: true, ...saved })),
    http.put('/api/background-work/settings', async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      puts.push(body);
      if ('music_enabled' in body) saved.music.enabled = Boolean(body.music_enabled);
      if (typeof body.mode === 'string') saved.mode = body.mode;
      return HttpResponse.json({ success: true });
    }),
  );
});
afterEach(cleanup);

describe('BackgroundWorkCard', () => {
  it('turns song analysis off, and reads back what the server kept', async () => {
    render(<BackgroundWorkCard />);
    const toggle = await screen.findByRole('switch', { name: /Song analysis/ });
    expect(toggle).toBeChecked();
    fireEvent.click(toggle);
    await waitFor(() => expect(puts).toContainEqual({ music_enabled: false }));
    await waitFor(() =>
      expect(screen.getByRole('switch', { name: /Song analysis/ })).not.toBeChecked(),
    );
    expect(window.showToast).toHaveBeenCalledWith('Song analysis off', 'success');
  });

  it('saves when background work runs', async () => {
    render(<BackgroundWorkCard />);
    const select = await screen.findByLabelText('When it runs');
    fireEvent.change(select, { target: { value: 'night' } });
    await waitFor(() => expect(puts).toContainEqual({ mode: 'night' }));
  });

  it('draws nothing for someone who is not an admin', async () => {
    server.use(
      http.get('/api/background-work/settings', () =>
        HttpResponse.json({ success: false, error: 'Admin only' }, { status: 403 }),
      ),
    );
    const { container } = render(<BackgroundWorkCard />);
    await waitFor(() => expect(container).toBeEmptyDOMElement());
  });
});
