import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { SmartEditor } from './smart-editor';
import { SmartLine } from './smart-line';
import { OPTIONS } from './smart-options.fixture';
import { emptySpec, type SmartSpec } from './smart-playlists';

const played = vi.hoisted(() => vi.fn(async (..._args: unknown[]) => undefined));
vi.mock('@/features/playlists/play-playlist', () => ({ playPlaylist: played }));

interface Sent {
  url: string;
  method: string;
  body: { name?: string; live?: boolean; rules?: unknown } & Partial<SmartSpec>;
}
let sent: Sent[] = [];
let answers: Record<string, unknown> = {};

const SONG = {
  lib2_track_id: 11,
  track_name: 'Even Flow',
  artist_name: 'Pearl Jam',
  album_name: 'Ten',
  duration_ms: 293000,
  image_url: null,
};

beforeEach(() => {
  sent = [];
  played.mockClear();
  answers = {
    '/api/smart-playlists/options': OPTIONS,
    '/api/smart-playlists/preview': { tracks: [SONG], total: 412, total_ms: 27 * 3600000 },
    '/api/smart-playlists': { playlist_id: 5, changed: true, count: 100 },
  };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const path = url.split('?')[0];
      sent.push({
        url,
        method: init?.method ?? 'GET',
        body: init?.body ? JSON.parse(init.body as string) : {},
      });
      const answer = answers[path];
      if (!answer) return new Response('{"error":"Playlist not found"}', { status: 404 });
      return new Response(JSON.stringify(answer));
    }),
  );
});
afterEach(() => vi.unstubAllGlobals());

function open(editing?: number) {
  const onSaved = vi.fn();
  const onClose = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <SmartEditor editing={editing} onSaved={onSaved} onClose={onClose} />
    </QueryClientProvider>,
  );
  return { onSaved, onClose };
}
const asked = () => sent.filter((c) => c.url === '/api/smart-playlists/preview');

describe('SmartEditor', () => {
  it('makes one from an idea, and shows the songs before it is saved', async () => {
    const { onSaved } = open();
    expect(await screen.findByText('Your songs show up here')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Make it' })).toBeDisabled();
    expect(asked()).toHaveLength(0);

    fireEvent.click(screen.getByRole('button', { name: /Forgotten favourites/ }));
    expect(await screen.findByText('Even Flow')).toBeInTheDocument();
    expect(screen.getByText('412 songs fit')).toBeInTheDocument();
    expect(screen.getByText('up to 100 go in')).toBeInTheDocument();
    expect(asked()[0].body.per_artist).toBe(3);

    fireEvent.click(screen.getByRole('button', { name: 'Play these' }));
    // the very file it found, not a guess by name
    expect(played).toHaveBeenCalledWith(
      [expect.objectContaining({ library_track_id: 11 })],
      'Forgotten favourites',
    );

    fireEvent.click(screen.getByRole('button', { name: 'Make it' }));
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith('Forgotten favourites: 100 songs', 5));
    const made = sent.find((c) => c.url === '/api/smart-playlists' && c.method === 'POST');
    expect(made?.body).toMatchObject({ name: 'Forgotten favourites', live: true });
  });

  it('picks genres by typing, starting ones first, and asks once you have one', async () => {
    open();
    fireEvent.click(await screen.findByRole('button', { name: /Add a rule/ }));
    const box = screen.getByRole('combobox', { name: 'Genre' });
    fireEvent.focus(box);
    fireEvent.change(box, { target: { value: 'rock' } });
    const rows = within(screen.getByRole('listbox')).getAllByRole('option');
    expect(rows.map((r) => r.textContent)).toEqual(['Rock412', 'Indie Rock90']);
    // a rule with nothing in it is not a question yet
    expect(asked()).toHaveLength(0);

    fireEvent.keyDown(box, { key: 'ArrowDown' });
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(screen.getByRole('button', { name: 'Remove Indie Rock' })).toBeInTheDocument();
    await screen.findByText('Even Flow');
    expect(asked()[0].body.rules).toEqual([{ field: 'genre', op: 'is', value: ['Indie Rock'] }]);
    // no name typed: it gets one from its rules
    expect(screen.getByRole('textbox', { name: 'Name' })).toHaveAttribute(
      'placeholder',
      'Indie Rock',
    );

    fireEvent.keyDown(box, { key: 'Backspace' });
    expect(screen.queryByRole('button', { name: 'Remove Indie Rock' })).toBeNull();
  });

  it('escape closes the list first, and the editor stays', async () => {
    const { onClose } = open();
    fireEvent.click(await screen.findByRole('button', { name: /Add a rule/ }));
    const box = screen.getByRole('combobox', { name: 'Genre' });
    fireEvent.focus(box);
    fireEvent.change(box, { target: { value: 'ro' } });
    fireEvent.keyDown(box, { key: 'Escape' });
    expect(screen.queryByRole('listbox')).toBeNull();
    expect(onClose).not.toHaveBeenCalled();
  });

  it('a decade is one press', async () => {
    open();
    fireEvent.click(await screen.findByRole('button', { name: /Add a rule/ }));
    fireEvent.change(screen.getByRole('combobox', { name: 'What to ask about' }), {
      target: { value: 'year' },
    });
    fireEvent.click(screen.getByRole('button', { name: '2000s' }));
    expect(screen.getByRole('spinbutton', { name: 'Year to' })).toHaveValue(2009);
    expect(screen.getByRole('button', { name: '2000s' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: '90s' })).toHaveAttribute('aria-pressed', 'false');
  });

  it('days can be asked in months', async () => {
    open();
    fireEvent.click(await screen.findByRole('button', { name: /Fresh in/ }));
    const unit = screen.getByRole('combobox', { name: 'Days, weeks, months or years' });
    expect(unit).toHaveValue('months');
    fireEvent.change(screen.getByRole('spinbutton', { name: 'How many' }), {
      target: { value: '3' },
    });
    await waitFor(() =>
      expect(asked().at(-1)?.body.rules).toEqual([{ field: 'added', op: 'within', value: 90 }]),
    );
    fireEvent.change(unit, { target: { value: 'weeks' } });
    await waitFor(() =>
      expect(asked().at(-1)?.body.rules).toEqual([{ field: 'added', op: 'within', value: 21 }]),
    );
  });

  it('says why when the rules are refused, and keeps what you wrote', async () => {
    const { onSaved } = open();
    answers['/api/smart-playlists'] = undefined;
    fireEvent.click(await screen.findByRole('button', { name: /On repeat/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Make it' }));
    expect(await screen.findByText('Playlist not found')).toBeInTheDocument();
    expect(onSaved).not.toHaveBeenCalled();
    expect(screen.getByRole('textbox', { name: 'Name' })).toHaveValue('On repeat');
  });

  it('can be saved while the library is still being read', async () => {
    const { onSaved } = open();
    answers['/api/smart-playlists/preview'] = {
      waiting: 0.4,
      tracks: [],
      total: null,
      total_ms: null,
    };
    answers['/api/smart-playlists'] = { playlist_id: 5, changed: false, count: 0, waiting: 0.4 };
    fireEvent.click(await screen.findByRole('button', { name: /Never played/ }));
    expect(await screen.findByRole('progressbar')).toHaveValue(0.4);
    fireEvent.click(screen.getByRole('button', { name: 'Make it' }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(onSaved.mock.calls[0][0]).toMatch(/fills itself/);
  });

  it('opens one with its rules, its songs by name, and saves the change', async () => {
    const rules = {
      ...emptySpec(),
      sounds_like: [11],
      rules: [{ field: 'liked', op: 'is', value: true }],
    };
    answers['/api/smart-playlists/5'] = {
      id: 5,
      name: 'Close to it',
      track_count: 40,
      rules,
      live: false,
      checked_at: null,
      changed_at: null,
      problem: null,
      sounds_like: [{ id: 11, title: 'Even Flow', artist: 'Pearl Jam' }],
    };
    const { onSaved } = open(5);
    expect(await screen.findByRole('textbox', { name: 'Name' })).toHaveValue('Close to it');
    expect(screen.getByRole('button', { name: 'Remove Even Flow' })).toBeInTheDocument();
    // the ideas are for a new one: they'd throw these rules away
    expect(screen.queryByRole('button', { name: /Never played/ })).toBeNull();
    const live = screen.getByRole('checkbox', { name: /Keep it up to date/ });
    expect(live).not.toBeChecked();
    fireEvent.click(live);
    answers['/api/smart-playlists/5'] = { playlist_id: 5, changed: false, count: 1 };
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith('Close to it: 1 song', 5));
    const put = sent.find((c) => c.method === 'PUT');
    expect(put?.body).toEqual({ name: 'Close to it', live: true, rules });
  });
});

describe('SmartLine', () => {
  const show = (over: object, onEdit?: () => void) => {
    answers['/api/smart-playlists/5'] = {
      id: 5,
      name: 'x',
      rules: { ...emptySpec(), rules: [{ field: 'liked', op: 'is', value: true }] },
      live: true,
      problem: null,
      sounds_like: [],
      ...over,
    };
    render(
      <QueryClientProvider client={new QueryClient()}>
        <SmartLine playlistId={5} onEdit={onEdit} />
      </QueryClientProvider>,
    );
  };

  it('says the rules and opens them', async () => {
    const onEdit = vi.fn();
    show({}, onEdit);
    expect(await screen.findByText(/Liked/)).toHaveTextContent('Keeps itself up to date');
    fireEvent.click(screen.getByRole('button', { name: 'Edit rules' }));
    expect(onEdit).toHaveBeenCalled();
  });

  it('says what is wrong instead', async () => {
    show({ problem: 'A playlist it uses is gone' });
    expect(await screen.findByText('A playlist it uses is gone')).toBeInTheDocument();
    expect(screen.queryByText('Keeps itself up to date')).toBeNull();
  });
});
