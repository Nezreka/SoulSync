/**
 * the Request button knows before any click when a title is already wanted:
 * on the wishlist, being fetched, asked for by you, or owned. it reads the
 * server's title standing (core/video/title_status.py), the same rule the
 * manager's posters use, so the player never offers to ask twice.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

let standing: Record<string, unknown> = {};
const posts: unknown[] = [];

vi.mock('@/app/api-client', () => ({
  apiClient: {
    get: (url: string) => {
      if (url.startsWith('video/requests/options'))
        return { json: async () => ({ modes: { movie: 'download', show: 'download' } }) };
      if (url.startsWith('video/title-status/'))
        return Promise.resolve({ ok: true, json: async () => standing });
      return { json: async () => ({}) };
    },
    post: (url: string, opts: unknown) => {
      posts.push([url, opts]);
      return Promise.resolve({ json: async () => ({ success: true, got: true }) });
    },
  },
  readJson: async (p: { json: () => Promise<unknown> }) => p.json(),
}));

async function mount() {
  const { RequestButton } = await import('./request');
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <RequestButton kind="movie" tmdbId={603} title="The Matrix" />
    </QueryClientProvider>,
  );
}

describe('the Request button reads where the title stands', () => {
  beforeEach(() => {
    posts.length = 0;
  });

  it('a title on the wishlist says so and offers nothing', async () => {
    standing = { success: true, status: 'processing', request: 'on_the_way' };
    await mount();
    const btn = await screen.findByRole('button', { name: 'On your wishlist' });
    expect((btn as HTMLButtonElement).disabled).toBe(true);
  });

  it('one being downloaded says Downloading', async () => {
    standing = { success: true, status: 'downloading', request: 'on_the_way' };
    await mount();
    expect(await screen.findByRole('button', { name: 'Downloading' })).toBeTruthy();
  });

  it('your own waiting request says Requested', async () => {
    standing = { success: true, status: 'pending', request: 'mine' };
    await mount();
    expect(await screen.findByRole('button', { name: 'Requested' })).toBeTruthy();
  });

  it('nothing asked for keeps the button open', async () => {
    standing = { success: true, status: null, request: 'open' };
    await mount();
    const btn = await screen.findByRole('button', { name: 'Request' });
    expect((btn as HTMLButtonElement).disabled).toBe(false);
  });
});
