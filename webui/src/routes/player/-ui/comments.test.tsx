/**
 * comments with the social layer: replies sit under their comment, a
 * comment's reactions are chips with yours lit, a chip toggles yours, a
 * reply posts with its comment's id, only your own can be deleted, and the
 * title's reaction activity shows above. the guest sees none of the extras.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const who = (name: string) => ({ name, avatar_color: null, avatar_url: null });
const note = (over: Record<string, unknown>) => ({
  item_type: 'movie',
  item_id: '1',
  at: null,
  shared: true,
  mine: false,
  created_at: Date.now() / 1000 - 120,
  edited_at: null,
  parent_id: null,
  reactions: {},
  my_reactions: [],
  ...over,
});

const api = vi.hoisted(() => ({
  enabled: true,
  notes: [] as unknown[],
  posts: [] as { url: string; json: unknown }[],
}));

vi.mock('@/app/api-client', () => {
  const ok = (v: unknown) => ({ json: async () => v });
  return {
    refusalText: async (_e: unknown, fallback: string) => fallback,
    readJson: async (p: { json: () => Promise<unknown> }) => p.json(),
    apiClient: {
      get: (url: string) => {
        if (url === 'player/social')
          return ok({ enabled: api.enabled, capped: false, prefs: { see: 'everyone' } });
        if (url.startsWith('player/social/moments/'))
          return ok({
            see: 'everyone',
            reactions: [],
            line: '3 people reacted',
            activity: { people: 3, reactions: 5, top: ['fire', 'joy'] },
          });
        if (url.startsWith('player/notes/')) return ok({ notes: api.notes });
        return ok({});
      },
      post: (url: string, opts?: { json?: unknown }) => {
        api.posts.push({ url, json: opts?.json });
        if (url.endsWith('/react')) return ok({ reactions: { fire: 1 }, my_reactions: [] });
        return ok({ note: note({ id: 99, body: 'x', profile_id: 1, profile: who('Me') }) });
      },
      delete: () => ok({}),
      patch: () => ok({}),
    },
  };
});

async function mount() {
  const { Comments } = await import('./comments');
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <Comments itemType="movie" itemId="1" title="Heat" />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  api.enabled = true;
  api.posts = [];
  api.notes = [
    note({
      id: 5,
      profile_id: 2,
      profile: who('Ada'),
      body: 'that bank scene',
      reactions: { fire: 2, joy: 1 },
      my_reactions: ['fire'],
    }),
    note({ id: 6, profile_id: 1, profile: who('Me'), body: 'mine', mine: true }),
    note({ id: 7, profile_id: 3, profile: who('Ben'), body: 'agreed', parent_id: 5 }),
  ];
});

describe('comments', () => {
  it('threads replies under their comment, lights your reactions, and deletes only yours', async () => {
    await mount();
    const ada = (await screen.findByText('that bank scene')).closest('li')!;
    // the reply is inside Ada's comment, not a comment of its own
    expect(within(ada).getByText('agreed')).toBeInTheDocument();
    const fire = within(ada).getByRole('button', { name: 'Fire: 2, yours' });
    expect(fire).toHaveAttribute('aria-pressed', 'true');
    expect(within(ada).getByRole('button', { name: 'Funny: 1' })).toHaveAttribute(
      'aria-pressed',
      'false',
    );
    // delete: only on your own
    const mine = screen.getByText('mine').closest('li')!;
    expect(within(mine).getByRole('button', { name: 'Delete' })).toBeInTheDocument();
    expect(within(ada).queryAllByRole('button', { name: 'Delete' })).toHaveLength(0);
    // the reactions while watching, above
    expect(await screen.findByText(/3 people reacted while watching/)).toBeInTheDocument();
  });

  it('toggles a reaction from its chip, and posts a reply with its comment', async () => {
    await mount();
    const ada = (await screen.findByText('that bank scene')).closest('li')!;
    fireEvent.click(within(ada).getByRole('button', { name: 'Fire: 2, yours' }));
    // lit off at once
    expect(await within(ada).findByRole('button', { name: 'Fire: 1' })).toHaveAttribute(
      'aria-pressed',
      'false',
    );
    await waitFor(() =>
      expect(api.posts).toContainEqual({ url: 'player/note/5/react', json: { emoji: 'fire' } }),
    );
    fireEvent.click(within(ada).getAllByRole('button', { name: 'Reply' })[0]);
    fireEvent.change(within(ada).getByLabelText('Your reply to Ada'), {
      target: { value: 'me too' },
    });
    // the composer's own Reply sends it
    fireEvent.click(within(ada).getAllByRole('button', { name: 'Reply' }).at(-1)!);
    await waitFor(() =>
      expect(api.posts).toContainEqual({
        url: 'player/notes/movie/1',
        json: { body: 'me too', parent_id: 5 },
      }),
    );
  });

  it('adds a reaction from the tray', async () => {
    await mount();
    const mine = (await screen.findByText('mine')).closest('li')!;
    fireEvent.click(within(mine).getByRole('button', { name: 'Add a reaction' }));
    fireEvent.click(within(mine).getByRole('menuitemradio', { name: 'Sad' }));
    await waitFor(() =>
      expect(api.posts).toContainEqual({ url: 'player/note/6/react', json: { emoji: 'sob' } }),
    );
  });

  it('shows the guest no reactions to add and no reply', async () => {
    api.enabled = false;
    await mount();
    const ada = (await screen.findByText('that bank scene')).closest('li')!;
    expect(within(ada).queryByRole('button', { name: 'Reply' })).toBeNull();
    expect(within(ada).queryByRole('button', { name: 'Add a reaction' })).toBeNull();
    // the counts still read, but can't be pressed
    expect(within(ada).getByRole('button', { name: 'Fire: 2, yours' })).toBeDisabled();
  });
});
