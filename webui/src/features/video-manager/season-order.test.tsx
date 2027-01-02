import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { SeasonOrderPlan, SeasonOrderState, SeasonOrders } from './api';

import * as api from './api';
import { SeasonOrderField } from './season-order';

const state = (over: Partial<SeasonOrderState> = {}): SeasonOrderState => ({
  current: null,
  newer: false,
  running: false,
  phase: null,
  done: 0,
  total: 0,
  failed: null,
  waiting: false,
  cut_off: false,
  server: 'Plex',
  ...over,
});
const order = (id: string, name: string, why: string | null = null) => ({
  id,
  name,
  type: 3,
  type_name: 'DVD',
  seasons: 3,
  episodes: 7,
  description: '',
  usable: !why,
  why,
});
const orders = (over: Partial<SeasonOrders> = {}): SeasonOrders => ({
  ...state(),
  orders: [
    order('tvdb:dvd', 'TVDB: DVD Order'),
    order('g1', 'Volumes', "Plex can't show this order."),
    order('g2', 'Story arcs', "Plex can't show this order."),
  ],
  ...over,
});
const plan = (over: Partial<SeasonOrderPlan> = {}): SeasonOrderPlan => ({
  can: true,
  problems: [],
  blocked: [],
  episodes: 4,
  files: 1,
  moves: [
    {
      filename: 'Hunter - S01E04.mkv',
      new_name: 'Season 02/Hunter - S02E01.mkv',
      from: 'S01E04',
      to: 'S02E01',
      title: 'Story',
    },
  ],
  seasons: [{ season: 2, name: 'Volume 2', episodes: 2, owned: 1 }],
  not_listed: [],
  server: 'Plex',
  digest: 'd1',
  ...over,
});

const pick = (value: string) =>
  fireEvent.change(screen.getByLabelText(/Season order/), { target: { value } });

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('a show in another season order (#3224)', () => {
  it('shows every new name first, and changes nothing until you say so', async () => {
    vi.spyOn(api, 'fetchSeasonOrders').mockResolvedValue(orders());
    const ask = vi.spyOn(api, 'planSeasonOrder').mockResolvedValue(plan());
    const apply = vi.spyOn(api, 'applySeasonOrder').mockResolvedValue({ files: 1, episodes: 4 });
    const now = vi
      .spyOn(api, 'fetchSeasonOrderState')
      .mockResolvedValue(state({ running: true, phase: 'files', done: 0, total: 1 }));
    const onChanged = vi.fn();
    render(<SeasonOrderField showId={9} onChanged={onChanged} />);

    await screen.findByRole('option', { name: 'TVDB: DVD Order (3 seasons)' });
    pick('tvdb:dvd');
    expect(await screen.findByText('Season 02/Hunter - S02E01.mkv')).toBeInTheDocument();
    expect(screen.getByText('1 of 2 episodes here')).toBeInTheDocument();
    expect(ask).toHaveBeenCalledWith(9, 'tvdb:dvd');
    expect(apply).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'Use this order' }));
    expect(await screen.findByText('Renaming files: 0 of 1')).toBeInTheDocument();
    expect(apply).toHaveBeenCalledWith(9, 'tvdb:dvd', 'd1');
    expect(screen.getByLabelText(/Season order/)).toBeDisabled();
    expect(screen.getByLabelText(/Season order/)).toHaveValue('tvdb:dvd');

    const done = { current: { id: 'tvdb:dvd', name: 'TVDB: DVD Order' } };
    now.mockResolvedValue(state({ ...done, waiting: true }));
    await act(() => vi.advanceTimersByTimeAsync(1100));
    expect(screen.getByRole('status')).toHaveTextContent('Plex is still finding the renamed files');
    now.mockResolvedValue(state(done));
    await act(() => vi.advanceTimersByTimeAsync(10_100));
    expect(screen.queryByRole('status')).toBeNull();
    expect(screen.getByLabelText(/Season order/)).toHaveValue('tvdb:dvd');
    expect(onChanged).toHaveBeenCalledTimes(2);
  });

  it('says why an order can’t be picked, once for all it goes for', async () => {
    vi.spyOn(api, 'fetchSeasonOrders').mockResolvedValue(orders());
    render(<SeasonOrderField showId={9} onChanged={vi.fn()} />);
    expect(await screen.findByRole('option', { name: /Volumes/ })).toBeDisabled();
    expect(
      screen.getByText("Volumes, Story arcs: Plex can't show this order."),
    ).toBeInTheDocument();
  });

  it('can’t be used while a file is in the way', async () => {
    vi.spyOn(api, 'fetchSeasonOrders').mockResolvedValue(orders());
    vi.spyOn(api, 'planSeasonOrder').mockResolvedValue(
      plan({
        can: false,
        blocked: [{ filename: 'two.mkv', from: '', to: '', why: 'This file holds 2 episodes.' }],
      }),
    );
    render(<SeasonOrderField showId={9} onChanged={vi.fn()} />);
    await screen.findByRole('option', { name: /DVD/ });
    pick('tvdb:dvd');
    expect(await screen.findByText('This file holds 2 episodes.')).toBeInTheDocument();
    expect(screen.queryByLabelText('New file names')).toBeNull();
    expect(screen.getByRole('button', { name: 'Use this order' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Leave it' }));
    expect(screen.getByLabelText(/Season order/)).toHaveValue('');
  });

  it('shows the new list when the files changed meanwhile', async () => {
    vi.spyOn(api, 'fetchSeasonOrders').mockResolvedValue(
      orders({ current: { id: 'tvdb:dvd', name: 'TVDB: DVD Order' }, newer: true }),
    );
    const ask = vi.spyOn(api, 'planSeasonOrder').mockResolvedValue(plan());
    vi.spyOn(api, 'applySeasonOrder').mockRejectedValue(new Error('Something changed.'));
    render(<SeasonOrderField showId={9} onChanged={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: 'See the changes' }));
    await screen.findByText('Season 02/Hunter - S02E01.mkv');
    ask.mockResolvedValue(plan({ digest: 'd2', files: 2 }));
    fireEvent.click(screen.getByRole('button', { name: 'Use this order' }));
    expect(await screen.findByText('Something changed.')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText('2 files')).toBeInTheDocument());
    expect(ask).toHaveBeenCalledTimes(2);

    pick('');
    await waitFor(() => expect(ask).toHaveBeenLastCalledWith(9, null));
  });
});
