import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { createTestQueryClient } from '@/test/query-client';

import { MetadataFieldsPanel } from './metadata-fields-panel';
import * as api from './metadata.api';

const FIELDS = {
  game_id: 7,
  fields: [
    { field: 'summary', kind: 'field', value: 'Old words', source: 'igdb', locked: false },
    { field: 'developer', kind: 'field', value: 'Someone', source: 'igdb', locked: false },
  ],
} as unknown as Awaited<ReturnType<typeof api.fetchGameFields>>;

function open() {
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <MetadataFieldsPanel gameId={7} />
    </QueryClientProvider>,
  );
}

describe('a game’s fields', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(api, 'fetchGameFields').mockResolvedValue(FIELDS);
  });

  it('locks everything with one request', async () => {
    const one = vi.spyOn(api, 'saveGameField').mockResolvedValue(FIELDS);
    const all = vi.spyOn(api, 'lockGameFields').mockResolvedValue({ games: 1, changed: 2 });
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Lock everything' }));
    await waitFor(() =>
      expect(all).toHaveBeenCalledWith({ game_ids: [7], fields: 'all', locked: true }),
    );
    expect(all).toHaveBeenCalledTimes(1);
    expect(one).not.toHaveBeenCalled();
  });

  it('keeps what you typed when a save fails', async () => {
    vi.spyOn(api, 'saveGameField').mockRejectedValue(new Error('No.'));
    open();
    fireEvent.click((await screen.findAllByRole('button', { name: /^edit/i }))[0]);
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'My own words' } });
    fireEvent.click(screen.getByRole('button', { name: /^save/i }));
    await waitFor(() => expect(api.saveGameField).toHaveBeenCalled());
    await waitFor(() => expect(screen.getByRole('textbox')).toHaveValue('My own words'));
  });
});
