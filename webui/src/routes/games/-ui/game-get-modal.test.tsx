import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { GamesFileSearchCandidate, GamesFileSearchResponse } from '../-games.types';

import * as gamesApi from '../-games.api';
import { GameGetModal, type GameGetTarget } from './game-get-modal';

vi.mock('@tanstack/react-router', () => ({
  Link: ({ children }: { children: React.ReactNode }) => <a href="#x">{children}</a>,
}));

const game = (title: string): GameGetTarget => ({
  title,
  system: 'snes',
  systemLabel: 'SNES',
  titleId: null,
  startDownload: true,
});

const release = (title: string) =>
  ({
    ref_key: title,
    release_title: title,
    source: 'torrent',
    accepted: true,
    score: 10,
  }) as unknown as GamesFileSearchCandidate;

describe('a release search belongs to the game it was asked for', () => {
  let answers: Array<(r: GamesFileSearchResponse) => void>;
  let grab: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    answers = [];
    vi.spyOn(gamesApi, 'fetchGamesSetup').mockResolvedValue({
      acquisition: { acquisition_sources: ['torrent'] },
    } as never);
    vi.spyOn(gamesApi, 'fetchGamesDownloads').mockResolvedValue({ downloads: [] } as never);
    vi.spyOn(gamesApi, 'searchGamesFiles').mockImplementation(
      () => new Promise((done) => answers.push(done)),
    );
    grab = vi.spyOn(gamesApi, 'grabGameFile').mockResolvedValue({
      outcome: 'grabbed',
      reason: '',
      download: null,
    }) as never;
  });

  function show(first: GameGetTarget) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const ui = (target: GameGetTarget | null) => (
      <QueryClientProvider client={client}>
        <GameGetModal target={target} onClose={() => {}} />
      </QueryClientProvider>
    );
    const view = render(ui(first));
    return (target: GameGetTarget | null) => view.rerender(ui(target));
  }

  const answer = (title: string) =>
    act(async () => {
      for (const done of answers.splice(0))
        done({ candidates: [release(title)], errors: [] } as unknown as GamesFileSearchResponse);
    });

  const auto = async () => {
    const button = (await screen.findAllByRole('button', { name: /auto/i }))[0];
    fireEvent.click(button);
    await waitFor(() => expect(answers.length).toBeGreaterThan(0));
  };

  it('downloads the pick while its game is open', async () => {
    show(game('Alpha'));
    await auto();
    await answer('Alpha (USA)');
    await waitFor(() => expect(grab).toHaveBeenCalledTimes(1));
  });

  it('downloads nothing once it was closed', async () => {
    const open = show(game('Alpha'));
    await auto();
    open(null);
    await answer('Alpha (USA)');
    expect(grab).not.toHaveBeenCalled();
  });

  it("never shows one game's releases under another", async () => {
    const open = show(game('Alpha'));
    await auto();
    open(game('Beta'));
    await answer('Alpha (USA)');
    expect(grab).not.toHaveBeenCalled();
    expect(screen.queryByText('Alpha (USA)')).toBeNull();
  });
});

it('whoever has to ask for a game is not offered its releases', () => {
  vi.spyOn(gamesApi, 'fetchGamesSetup').mockResolvedValue({} as never);
  const search = vi.spyOn(gamesApi, 'searchGamesFiles');
  search.mockClear();
  const perms = { isAdmin: false, effective: { 'games.access': true, 'games.get': 'ask' } };
  vi.stubGlobal('SoulSyncPerms', { get: () => perms });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <GameGetModal target={game('Alpha Quest')} onClose={() => {}} />
    </QueryClientProvider>,
  );
  expect(screen.getByRole('button', { name: '+ Add to Wishlist' })).toBeTruthy();
  expect(screen.queryByRole('button', { name: /Choose release/ })).toBeNull();
  expect(search).not.toHaveBeenCalled();
  vi.unstubAllGlobals();
});
