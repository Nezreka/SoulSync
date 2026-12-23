import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { OPTIONS } from '@/features/smart-playlists/smart-options.fixture';
import { server } from '@/test/msw';

import type { RecipeMixCard } from '../-discover.recipes';

import { RecipeEditor } from './recipe-editor';

const played = vi.hoisted(() => vi.fn(async (..._args: unknown[]) => undefined));
vi.mock('@/features/playlists/play-playlist', () => ({ playPlaylist: played }));

type Body = Record<string, unknown>;
let previews: Body[] = [];
let saved: Body[] = [];
let answer: () => Response | Promise<Response>;

const TRACKS = [
  {
    name: 'Lateralus',
    artists: [{ name: 'Tool' }],
    owned: true,
    library_track_id: 11,
    why: { kind: 'seed' },
  },
  { name: 'Savia', artists: [{ name: 'Soen' }], why: { kind: 'similar', to: 'Tool' } },
];
const mix = (tracks: unknown[] = TRACKS, broadened: string[] = []) =>
  HttpResponse.json({ success: true, mix: { tracks, counts: {}, broadened } });

beforeEach(() => {
  previews = [];
  saved = [];
  answer = () => mix();
  played.mockClear();
  server.use(
    http.get('*/api/discover/recipes/starters', () =>
      HttpResponse.json({ success: true, starters: [] }),
    ),
    http.get('*/api/smart-playlists/options', () => HttpResponse.json(OPTIONS)),
    http.get('*/api/library/v2/artists', () => HttpResponse.json({ artists: [{ name: 'Tool' }] })),
    http.get('*/api/library/v2/songs', () =>
      HttpResponse.json({ songs: [{ id: 11, title: 'Lateralus', artist_name: 'Tool' }] }),
    ),
    http.get('*/api/discover/starter/artists', () =>
      HttpResponse.json({ artists: [{ name: 'Tool' }, { name: 'Toolroom' }], genres: [] }),
    ),
    http.post('*/api/discover/recipes/preview', async ({ request }) => {
      previews.push((await request.json()) as Body);
      return answer();
    }),
    http.post('*/api/discover/recipes', async ({ request }) => {
      saved.push((await request.json()) as Body);
      return HttpResponse.json({ success: true });
    }),
  );
});

afterEach(() => {
  cleanup();
  server.resetHandlers();
});

const EDITING: RecipeMixCard = {
  key: 'recipe_4',
  recipe_id: 4,
  name: 'Prog',
  tracks: [],
  recipe: {
    name: 'Prog',
    seeds: ['Tool'],
    genres: [],
    year_from: null,
    year_to: null,
    mix: { library: 0.6, discovery: 0.3, trending: 0.1 },
    length: 40,
    schedule: 'weekly',
    tags: [],
    related_artists: [],
  },
};

function open(editing?: RecipeMixCard) {
  const onSaved = vi.fn();
  const onClose = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <RecipeEditor editing={editing} onClose={onClose} onSaved={onSaved} />
    </QueryClientProvider>,
  );
  return { onSaved, onClose };
}

const box = (name: string) => screen.getByRole('combobox', { name });
/** a word, typed and left */
function add(name: string, word: string) {
  fireEvent.focus(box(name));
  fireEvent.change(box(name), { target: { value: word } });
  fireEvent.blur(box(name));
}
const songs = () => within(screen.getByLabelText('The songs it would give'));

describe('the mix editor', () => {
  it('asks for nothing, and saves nothing, until it has something to start from', async () => {
    open();
    expect(songs().getByText('Your songs show up here')).toBeInTheDocument();
    expect(screen.getByText('Build it')).toBeDisabled();
    await new Promise((r) => setTimeout(r, 600));
    expect(previews).toEqual([]);
  });

  it('shows the songs, why each is there, and saves the ones it showed', async () => {
    const { onSaved } = open();
    add('Artists', 'Tool');
    expect(await songs().findByText('2 songs')).toBeInTheDocument();
    expect(songs().getByText('1 yours, 1 new to you')).toBeInTheDocument();
    expect(songs().getByText('Tool · you picked them')).toBeInTheDocument();
    expect(songs().getByText('Soen · like Tool')).toBeInTheDocument();
    // 2 of the 40 it was to have
    expect(songs().getByText(/one song per artist, and 2 artists fit/)).toBeInTheDocument();
    fireEvent.click(screen.getByText('Build it'));
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith('Built Around Tool'));
    expect(saved[0]).toMatchObject({
      name: 'Around Tool',
      seeds: ['Tool'],
      mix: { library: 60, discovery: 30, trending: 10 },
      schedule: 'weekly',
    });
    expect(previews).toHaveLength(1);
    expect(previews[0].seed).toBeTruthy();
    expect(saved[0].seed).toBe(previews[0].seed);
  });

  it('plays them, and draws others on request', async () => {
    open();
    add('Genres', 'metal');
    await songs().findByText('2 songs');
    fireEvent.click(songs().getByText('Play'));
    expect(played).toHaveBeenCalledWith(
      [
        expect.objectContaining({ track_name: 'Lateralus', library_track_id: 11 }),
        expect.objectContaining({ track_name: 'Savia', library_track_id: undefined }),
      ],
      'metal',
    );
    answer = () => mix([TRACKS[1]]);
    fireEvent.click(songs().getByText('Show others'));
    expect(await songs().findByText('1 song')).toBeInTheDocument();
    expect(songs().getByText('all new to you')).toBeInTheDocument();
    expect(songs().getByText('Play').closest('button')).toBeDisabled();
    expect(previews[1].seed).not.toBe(previews[0].seed);
  });

  it('asks one at a time, and the last one wins', async () => {
    const waiting: ((r: Response) => void)[] = [];
    answer = () => new Promise<Response>((done) => waiting.push(done));
    open();
    add('Artists', 'Tool');
    await waitFor(() => expect(previews).toHaveLength(1));
    for (const word of ['Soen', 'Karnivool']) {
      add('Artists', word);
      await new Promise((r) => setTimeout(r, 550));
    }
    expect(previews).toHaveLength(1);
    waiting[0](mix([TRACKS[0]]));
    await waitFor(() => expect(previews).toHaveLength(2));
    expect(previews[1].seeds).toEqual(['Tool', 'Soen', 'Karnivool']);
    waiting[1](mix());
    expect(await songs().findByText('2 songs')).toBeInTheDocument();
    expect(previews).toHaveLength(2);
  });

  it('a new name or another day asks for no other songs', async () => {
    open(EDITING);
    await songs().findByText('2 songs');
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Other' } });
    fireEvent.click(screen.getByRole('button', { name: 'Friday' }));
    await new Promise((r) => setTimeout(r, 600));
    expect(previews).toHaveLength(1);
    // and the mix you're changing keeps its own draw
    expect(previews[0]).toMatchObject({ recipe_id: 4 });
    expect(previews[0].seed).toBeUndefined();
  });

  it('says what it had to loosen, and what went wrong', async () => {
    answer = () => mix(TRACKS, ['year_range']);
    open(EDITING);
    fireEvent.click(screen.getByLabelText('Years from'));
    fireEvent.change(screen.getByLabelText('Years from'), { target: { value: '2021' } });
    expect(
      await songs().findByText('Nothing fits 2021, so the years are wider.'),
    ).toBeInTheDocument();
    answer = () =>
      HttpResponse.json({ success: false, error: 'the disk is full' }, { status: 500 });
    fireEvent.change(screen.getByLabelText('Years from'), { target: { value: '2022' } });
    expect((await songs().findByRole('alert')).textContent).toContain('the disk is full');
    answer = () => mix();
    fireEvent.click(songs().getByText('Try again'));
    expect(await songs().findByText('2 songs')).toBeInTheDocument();
  });

  it('finds artists you have and ones you have not, each once', async () => {
    open();
    fireEvent.focus(box('Artists'));
    fireEvent.change(box('Artists'), { target: { value: 'tool' } });
    await screen.findByRole('option', { name: /Toolroom/ });
    const list = within(screen.getByRole('listbox', { name: 'Artists' }));
    expect(list.getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Toolin your library',
      'Toolroom',
    ]);
  });

  it('starts from songs, with their ids', async () => {
    const { onSaved } = open();
    fireEvent.focus(box('Songs it should sound like'));
    fireEvent.change(box('Songs it should sound like'), { target: { value: 'later' } });
    fireEvent.mouseDown(await screen.findByRole('option', { name: /Lateralus/ }));
    fireEvent.click(screen.getByText('Build it'));
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith('Built Sounds like Lateralus'));
    expect(saved[0]).toMatchObject({ sounds_like: [11], seeds: [] });
  });

  it('says it is still building when the server answered before it was done', async () => {
    server.use(
      http.post('*/api/discover/recipes', () =>
        HttpResponse.json({ success: true, mix: { recipe_id: 9, building: true, tracks: [] } }),
      ),
    );
    const { onSaved } = open();
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Prog' } });
    add('Artists', 'Tool');
    fireEvent.click(screen.getByText('Build it'));
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith("Saved Prog. It's still building"));
  });

  it('edits and deletes an existing one, asking once before deleting', async () => {
    const calls: string[] = [];
    server.use(
      http.put('*/api/discover/recipes/:id', ({ params }) => {
        calls.push(`put ${String(params.id)}`);
        return HttpResponse.json({ success: true });
      }),
      http.delete('*/api/discover/recipes/:id', ({ params }) => {
        calls.push(`delete ${String(params.id)}`);
        return HttpResponse.json({ success: true });
      }),
    );
    const { onSaved } = open(EDITING);
    expect(screen.getByRole('button', { name: 'Remove Tool' })).toBeInTheDocument();
    fireEvent.click(screen.getByText('Save'));
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith('Updated Prog'));
    fireEvent.click(screen.getByText('Delete'));
    expect(calls).toEqual(['put 4']);
    fireEvent.click(screen.getByText('Delete this mix?'));
    await waitFor(() => expect(calls).toEqual(['put 4', 'delete 4']));
    expect(onSaved).toHaveBeenLastCalledWith('Deleted Prog');
  });

  it('shows the server saying no', async () => {
    server.use(
      http.post('*/api/discover/recipes', () =>
        HttpResponse.json({ success: false, error: 'that name is taken' }, { status: 400 }),
      ),
    );
    const { onSaved } = open();
    add('Artists', 'Tool');
    fireEvent.click(screen.getByText('Build it'));
    expect(await screen.findByText('that name is taken')).toBeInTheDocument();
    expect(onSaved).not.toHaveBeenCalled();
  });

  it('closes on Escape', () => {
    const { onClose } = open();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).toHaveBeenCalled();
  });

  it('an idea fills the form in one tap, and only a new mix offers them', async () => {
    server.use(
      http.get('*/api/discover/recipes/starters', () =>
        HttpResponse.json({
          success: true,
          starters: [
            {
              key: 'deep-cuts',
              line: 'The songs your favourites aren’t known for',
              recipe: {
                name: 'The deep end',
                seeds: ['Tool', 'Soen'],
                mix: { library: 0.6, discovery: 0.4, trending: 0 },
                length: 30,
                schedule: 'weekly',
                deep_cuts: true,
                weekday: 0,
                hour: null,
              },
            },
          ],
        }),
      ),
    );
    open();
    fireEvent.click(await screen.findByRole('button', { name: /The deep end/ }));
    expect(screen.getByLabelText('Name')).toHaveValue('The deep end');
    expect(screen.getByRole('button', { name: 'Remove Soen' })).toBeInTheDocument();
    expect(screen.getByRole('checkbox')).toBeChecked();
    expect(screen.getByRole('button', { name: 'Monday' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByLabelText('Songs')).toHaveValue('30');
    cleanup();
    open(EDITING);
    await songs().findByText('2 songs');
    expect(screen.queryByRole('group', { name: 'Start from an idea' })).toBeNull();
  });

  it('a weekly hour is offered only once a day is picked, a manual mix has neither', () => {
    open(EDITING);
    expect(screen.queryByLabelText('At')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Friday' }));
    expect(screen.getByLabelText('At')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('A new one'), { target: { value: 'daily' } });
    expect(screen.getByLabelText('At')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Friday' })).toBeNull();
    fireEvent.change(screen.getByLabelText('A new one'), { target: { value: 'manual' } });
    expect(screen.queryByLabelText('At')).toBeNull();
  });
});
