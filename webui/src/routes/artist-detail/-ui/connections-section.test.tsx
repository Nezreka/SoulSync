import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { rolesLabel, yearsLabel } from '../-artist-detail.connections';
import { ConnectionsSection } from './connections-section';

const person = (n: number, name: string, more: object = {}) => ({
  mbid: `mb-${n}`,
  name,
  library_id: null,
  roles: [],
  years: [],
  current: true,
  ...more,
});

const NOTHING = { success: true, mbid: null, members: [], member_of: [], related: [] };

/** answers by the artist asked for; every url asked is kept */
function answers(byName: Record<string, unknown>) {
  const asked: string[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input), 'http://localhost');
      asked.push(url.pathname + url.search);
      return new Response(JSON.stringify(byName[url.searchParams.get('name') ?? ''] ?? NOTHING), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }),
  );
  return asked;
}

afterEach(() => vi.unstubAllGlobals());

describe('who is in the band', () => {
  it('lists the members, the past ones apart, each with their part and years', async () => {
    const asked = answers({
      'The Band': {
        ...NOTHING,
        members: [
          person(1, 'Sue Singer', {
            library_id: 7,
            roles: ['lead vocals', 'guitar'],
            years: [{ from: '1990', to: null }],
          }),
          person(2, 'Dee Drummer', { current: false, years: [{ from: '1990', to: '1994' }] }),
        ],
        related: [person(3, 'Both Of Us', { how: 'collaboration' })],
      },
    });
    render(<ConnectionsSection artistName="The Band" mbid="mb-0" />);

    const members = (await screen.findByText('Members')).parentElement as HTMLElement;
    expect(within(members).getByText('Lead vocals, guitar · since 1990')).toBeInTheDocument();
    expect(within(members).queryByText('Dee Drummer')).not.toBeInTheDocument();
    const past = screen.getByText('Past members').parentElement as HTMLElement;
    expect(within(past).getByText('1990 to 1994')).toBeInTheDocument();
    expect(screen.getByText('Collaboration')).toBeInTheDocument();
    expect(screen.queryByText('Member of')).not.toBeInTheDocument();
    expect(asked).toEqual(['/api/artist/The%20Band/connections?name=The+Band&mbid=mb-0']);
  });

  it('opens the artist you have, else the one the source knows', async () => {
    answers({
      'The Band': {
        ...NOTHING,
        members: [person(1, 'Sue Singer', { library_id: 7 }), person(2, 'Dee Drummer')],
      },
    });
    render(<ConnectionsSection artistName="The Band" />);
    expect((await screen.findByText('Sue Singer')).closest('a')?.getAttribute('href')).toContain(
      '/library?artist=7',
    );
    const other = screen.getByText('Dee Drummer').closest('a')?.getAttribute('href');
    expect(other).toContain('discover=musicbrainz%3Amb-2');
    expect(other).toContain('discoverName=Dee+Drummer');
  });

  it('shows nothing without an answer, or with an empty one', async () => {
    const asked = answers({ Down: { ...NOTHING, success: false, members: [person(1, 'Ghost')] } });
    const { container, rerender } = render(<ConnectionsSection artistName="Solo" />);
    await waitFor(() => expect(asked).toHaveLength(1));
    rerender(<ConnectionsSection artistName="Down" />);
    await waitFor(() => expect(asked).toHaveLength(2));
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(container).toBeEmptyDOMElement();
  });

  it("drops the last artist's people when the page moves on", async () => {
    answers({ 'The Band': { ...NOTHING, members: [person(1, 'Sue Singer')] } });
    const { container, rerender } = render(<ConnectionsSection artistName="The Band" />);
    await screen.findByText('Sue Singer');
    rerender(<ConnectionsSection artistName="Solo" />);
    expect(container).toBeEmptyDOMElement();
  });

  it('starts an orchestra with a dozen', async () => {
    const members = Array.from({ length: 40 }, (_, i) => person(i, `Player ${i}`));
    answers({ Orchestra: { ...NOTHING, members } });
    render(<ConnectionsSection artistName="Orchestra" />);
    await screen.findByText('Player 0');
    expect(screen.getAllByRole('link')).toHaveLength(12);
    fireEvent.click(screen.getByRole('button', { name: 'Show all 40' }));
    expect(screen.getAllByRole('link')).toHaveLength(40);
  });
});

describe('years and parts', () => {
  it('says each stretch of years', () => {
    expect(
      yearsLabel(
        [
          { from: '1990', to: '1994' },
          { from: '2006', to: null },
        ],
        true,
      ),
    ).toBe('1990 to 1994, since 2006');
    expect(yearsLabel([{ from: '1971', to: '1971' }], false)).toBe('1971');
    expect(yearsLabel([{ from: null, to: '1994' }], false)).toBe('until 1994');
    // over, but nobody wrote down when
    expect(yearsLabel([{ from: '1990', to: null }], false)).toBe('from 1990');
    expect(yearsLabel([], true)).toBe('');
  });

  it('starts the parts with a capital', () => {
    expect(rolesLabel(['drums', 'percussion'])).toBe('Drums, percussion');
    expect(rolesLabel([])).toBe('');
  });
});
