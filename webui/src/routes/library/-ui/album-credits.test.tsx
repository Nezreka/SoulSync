import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';

import { AlbumCredits, tracksLabel } from './album-credits';

const someone = (n: number, name: string, roles: string[], tracks: string[] | null = null) => ({
  mbid: `mb-${n}`,
  name,
  library_id: null as number | null,
  roles,
  tracks,
});

function show(answer: object) {
  const asked = vi.fn();
  server.use(
    http.get('/api/library/v2/albums/9/credits', () => {
      asked();
      return HttpResponse.json(answer);
    }),
  );
  const view = render(
    <QueryClientProvider client={createTestQueryClient()}>
      <AlbumCredits albumId={9} />
    </QueryClientProvider>,
  );
  return { ...view, asked };
}

describe("an album's credits", () => {
  it('groups the people by what they did, with the tracks they are on', async () => {
    show({
      success: true,
      release: 'r1',
      groups: [
        {
          group: 'performers',
          people: [someone(1, 'Sue Singer', ['vocals', 'guitar'], ['3', '5'])],
        },
        {
          group: 'production',
          people: [{ ...someone(2, 'Pat Producer', ['executive producer']), library_id: 7 }],
        },
      ],
    });
    expect(await screen.findByRole('heading', { name: 'Credits' })).toBeInTheDocument();
    const performers = screen.getByText('Performers').parentElement as HTMLElement;
    expect(within(performers).getByText(/Vocals, guitar/)).toHaveTextContent(
      'Vocals, guitar · Tracks 3, 5',
    );
    // the whole album: no list of tracks
    expect(screen.getByText('Executive producer')).toHaveTextContent('Executive producer');
    expect(screen.getByRole('link', { name: 'Pat Producer' }).getAttribute('href')).toContain(
      '/library?artist=7',
    );
    expect(screen.getByRole('link', { name: 'Sue Singer' }).getAttribute('href')).toContain(
      'discover=musicbrainz%3Amb-1',
    );
  });

  it('starts a long group with eight people', async () => {
    const people = Array.from({ length: 20 }, (_, i) => someone(i, `Player ${i}`, ['violin']));
    show({ success: true, release: 'r1', groups: [{ group: 'performers', people }] });
    await screen.findByText('Player 0');
    expect(screen.getAllByRole('link')).toHaveLength(8);
    fireEvent.click(screen.getByRole('button', { name: 'Show all 20' }));
    expect(screen.getAllByRole('link')).toHaveLength(20);
  });

  it.each([
    ['there are none', { success: true, release: null, groups: [] }],
    ['MusicBrainz does not answer', { success: false, release: null, groups: [] }],
  ])('shows nothing when %s', async (_why, answer) => {
    const { container, asked } = show(answer);
    await waitFor(() => expect(asked).toHaveBeenCalledTimes(1));
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(container).toBeEmptyDOMElement();
  });

  it('counts the tracks once there are more than a few', () => {
    expect(tracksLabel(['3'])).toBe('Track 3');
    expect(tracksLabel(['1', '2', '3', '4', '5'])).toBe('Tracks 1, 2, 3, 4, 5');
    expect(tracksLabel(['1', '2', '3', '4', '5', '6'])).toBe('6 tracks');
    expect(tracksLabel(null)).toBe('');
  });
});
