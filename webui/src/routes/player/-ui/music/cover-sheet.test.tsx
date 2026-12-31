/** changing a playlist's cover from its page */

import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { CoverSheet } from './cover-sheet';

let calls: { key: string; body: unknown }[] = [];
let fail = '';
const onClose = vi.fn();
const onChanged = vi.fn();

beforeEach(() => {
  calls = [];
  fail = '';
  onClose.mockReset();
  onChanged.mockReset();
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const key = `${init?.method ?? 'GET'} ${url}`;
      const sent = typeof init?.body === 'string' ? (JSON.parse(init.body) as object) : init?.body;
      calls.push({ key, body: sent });
      if (fail && key.includes(fail))
        return new Response(JSON.stringify({ error: 'No room' }), { status: 500 });
      return new Response(
        JSON.stringify({
          success: true,
          preview_url: '/api/mirrored-playlists/3/cover-art/preview?v=1',
          vibe: null,
          keyed: false,
          show_name: true,
          image_url: '/api/user-playlists/3/cover?v=2',
        }),
      );
    }),
  );
});
afterEach(() => vi.unstubAllGlobals());

const show = (image_url: string | null = null) =>
  render(
    <CoverSheet
      playlist={{ id: 3, name: 'Night Drive', image_url }}
      onClose={onClose}
      onChanged={onChanged}
    />,
  );
const made = () => calls.filter((c) => c.key === 'POST /api/mirrored-playlists/3/cover-art');

it('makes one, in the look you pick, and only "use this cover" keeps it', async () => {
  show();
  await screen.findByAltText('Preview: Collage');
  fireEvent.click(screen.getByRole('button', { name: 'Haze' }));
  await screen.findByAltText('Preview: Haze');
  await waitFor(() => expect(made()).toHaveLength(2));
  expect(made()[1].body).toMatchObject({ design: 'haze', attempt: 0 });
  expect(onChanged).not.toHaveBeenCalled();
  await waitFor(() => expect(screen.getByRole('button', { name: 'Use this cover' })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: 'Use this cover' }));
  await waitFor(() => expect(onClose).toHaveBeenCalled());
  expect(onChanged).toHaveBeenCalledTimes(1);
  expect(calls.some((c) => c.key.endsWith('/cover-art/apply'))).toBe(true);
});

it('takes your own picture, and throws the preview away', async () => {
  show();
  await screen.findByAltText('Preview: Collage');
  const file = new File(['x'], 'me.png', { type: 'image/png' });
  fireEvent.change(screen.getByLabelText('Your own picture'), { target: { files: [file] } });
  await waitFor(() => expect(onChanged).toHaveBeenCalled());
  const upload = calls.find((c) => c.key === 'POST /api/user-playlists/3/cover');
  expect((upload!.body as FormData).get('file')).toBeInstanceOf(File);
  expect(calls.some((c) => c.key.includes('preview_only=1'))).toBe(true);
});

it('says why a picture was refused, and stays open', async () => {
  fail = 'user-playlists/3/cover';
  show();
  await screen.findByAltText('Preview: Collage');
  fireEvent.change(screen.getByLabelText('Your own picture'), {
    target: { files: [new File(['x'], 'me.png')] },
  });
  expect(await screen.findByRole('alert')).toHaveTextContent('No room');
  expect(onClose).not.toHaveBeenCalled();
});

it('goes back to the original only from a cover made here', async () => {
  const { unmount } = show('https://i.scdn.co/image/x');
  await screen.findByAltText('Preview: Collage');
  expect(screen.queryByRole('button', { name: 'Back to the original' })).toBeNull();
  unmount();
  show('/api/user-playlists/3/cover?v=1');
  await screen.findByAltText('Preview: Collage');
  fireEvent.click(screen.getByRole('button', { name: 'Back to the original' }));
  await waitFor(() => expect(onChanged).toHaveBeenCalled());
  expect(calls.some((c) => c.key === 'DELETE /api/user-playlists/3/cover')).toBe(true);
});
