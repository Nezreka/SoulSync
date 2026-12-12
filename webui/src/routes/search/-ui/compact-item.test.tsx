import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ArtistFace, CoverCard, SourceMarks, TrackRow } from './compact-item';

afterEach(cleanup);

describe('ArtistFace', () => {
  it('is a link, with initials while it has no photo', () => {
    render(<ArtistFace name="Boards of Canada" href="/a/1" inLibrary={false} artistId="x1" />);
    const link = screen.getByRole('link');
    expect(link).toHaveAttribute('href', '/a/1');
    expect(link.textContent).toContain('BO');
    expect(link.textContent).toContain('Artist');
  });

  it('carries no lazy-loader attributes when there is no artist id', () => {
    render(<ArtistFace name="Nobody" href="/a/2" inLibrary={false} />);
    expect(document.querySelector('[data-needs-image]')).toBeNull();
    expect(document.querySelector('[data-artist-id]')).toBeNull();
  });

  it('swaps a broken photo for initials the lazy loader can fill', () => {
    render(
      <ArtistFace name="Aphex Twin" image="https://x/a.jpg" href="/a/3" inLibrary artistId={7} />,
    );
    fireEvent.error(document.querySelector('img') as HTMLImageElement);
    expect(document.querySelector('img')).toBeNull();
    expect(document.querySelector('[data-needs-image="true"]')?.textContent).toBe('AT');
    expect(screen.getByRole('link').textContent).toContain('In your library');
  });
});

describe('CoverCard', () => {
  it('opens from click and from Enter or Space', () => {
    const onOpen = vi.fn();
    render(<CoverCard name="Drukqs" sub="Aphex Twin • 2001" onOpen={onOpen} />);
    const card = screen.getByRole('button', { name: 'Drukqs' });
    fireEvent.click(card);
    fireEvent.keyDown(card, { key: 'Enter' });
    fireEvent.keyDown(card, { key: ' ' });
    fireEvent.keyDown(card, { key: 'Tab' });
    expect(onOpen).toHaveBeenCalledTimes(3);
  });

  it('runs its cover button without also opening the card', () => {
    const onOpen = vi.fn();
    const onAction = vi.fn();
    render(
      <CoverCard
        name="Drukqs"
        sub="x"
        onOpen={onOpen}
        actionLabel="Download Drukqs"
        onAction={onAction}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Download Drukqs' }));
    expect(onAction).toHaveBeenCalledOnce();
    expect(onOpen).not.toHaveBeenCalled();
  });

  it('Enter on its cover button does not open the card underneath', () => {
    const onOpen = vi.fn();
    render(
      <CoverCard name="Drukqs" sub="x" onOpen={onOpen} actionLabel="Get" onAction={vi.fn()} />,
    );
    fireEvent.keyDown(screen.getByRole('button', { name: 'Get' }), { key: 'Enter' });
    expect(onOpen).not.toHaveBeenCalled();
  });

  it('is a link when it has an href', () => {
    render(<CoverCard name="Warp" sub="Label" href="/label-detail/l1" round />);
    expect(screen.getByRole('link')).toHaveAttribute('href', '/label-detail/l1');
  });

  it('shows its badge', () => {
    render(<CoverCard name="Drukqs" sub="x" badge="In library" />);
    expect(screen.getByText('In library')).toBeInTheDocument();
  });
});

describe('TrackRow', () => {
  const renderRow = (over: Partial<Parameters<typeof TrackRow>[0]> = {}) => {
    const onOpen = vi.fn();
    const onPlay = vi.fn();
    render(
      <TrackRow
        index={2}
        name="Xtal"
        sub="Aphex Twin • SAW 85-92"
        duration="4:54"
        playTitle="Stream this track"
        onOpen={onOpen}
        onPlay={onPlay}
        {...over}
      />,
    );
    return { onOpen, onPlay };
  };

  it('numbers itself from one and shows its duration', () => {
    renderRow();
    const row = screen.getByRole('button', { name: 'Xtal, Aphex Twin • SAW 85-92' });
    expect(row.textContent).toContain('3');
    expect(row.textContent).toContain('4:54');
  });

  it('opens on Enter from the row, not from its buttons', () => {
    const { onOpen, onPlay } = renderRow();
    fireEvent.keyDown(screen.getByRole('button', { name: /^Xtal,/ }), { key: 'Enter' });
    expect(onOpen).toHaveBeenCalledOnce();
    fireEvent.keyDown(screen.getByRole('button', { name: 'Stream this track: Xtal' }), {
      key: 'Enter',
    });
    expect(onOpen).toHaveBeenCalledOnce();
    expect(onPlay).not.toHaveBeenCalled();
  });

  it('#2547: play plays, it never opens the download modal', () => {
    const { onOpen, onPlay } = renderRow();
    fireEvent.click(screen.getByRole('button', { name: 'Stream this track: Xtal' }));
    expect(onPlay).toHaveBeenCalledOnce();
    expect(onOpen).not.toHaveBeenCalled();
  });

  // #2547: measured in chromium: the button was 14x14 in a 58px row, so 254
  // of 294 points in the first column hit the row and opened the download
  // modal ("track analysis"). now play fills the column, edge to cover
  describe('the first column is all play', () => {
    const CSS = readFileSync(
      resolve(process.cwd(), 'src/routes/search/-ui/search.module.css'),
      'utf8',
    ).replace(/\r\n/g, '\n');
    /** every top level block for exactly this selector, joined */
    const rule = (selector: string) => {
      const blocks = CSS.split(`\n${selector} {`)
        .slice(1)
        .map((rest) => rest.slice(0, rest.indexOf('}')));
      expect(blocks.length, `${selector} not found`).toBeGreaterThan(0);
      return blocks.join('\n');
    };

    it('play stretches over the whole cell and out to the row edge', () => {
      const play = rule('.trackPlay');
      expect(play).toContain('align-self: stretch;');
      expect(play).toContain('justify-self: stretch;');
      expect(play).toMatch(/margin: -9px -6px -9px -10px;/);
    });

    it('the number under it never takes the click', () => {
      expect(rule('.trackNum')).toContain('pointer-events: none;');
    });

    it('a screen with no hover shows play, never an unseen button', () => {
      const at = CSS.indexOf('@media (hover: none) {');
      expect(at, 'no hover: none block').toBeGreaterThan(-1);
      const block = CSS.slice(at, CSS.indexOf('\n}\n', at));
      expect(block).toMatch(/\.trackPlay \{\s*opacity: 1;/);
      expect(block).toMatch(/\.trackNum \{\s*opacity: 0;/);
    });
  });
});

describe('SourceMarks (#2051)', () => {
  it('says where a result came from, the source it opens from first', () => {
    render(<SourceMarks sources={['deezer', 'spotify', 'musicbrainz']} />);
    const marks = screen.getByRole('img', {
      name: 'From Deezer. Also on Spotify, MusicBrainz',
    });
    expect(
      [...marks.querySelectorAll('[data-source]')].map((m) => m.getAttribute('data-source')),
    ).toEqual(['deezer', 'spotify', 'musicbrainz']);
  });

  it('a result from one source says just that, and a single source says nothing', () => {
    const { unmount } = render(<SourceMarks sources={['amazon']} />);
    // amazon has no logo file: its initial stands in
    expect(screen.getByRole('img', { name: 'From Amazon Music' }).textContent).toBe('A');
    unmount();
    const { container } = render(<SourceMarks />);
    expect(container.innerHTML).toBe('');
  });

  it('rides on an album card without becoming its action', () => {
    const onOpen = vi.fn();
    render(
      <CoverCard name="Kid A" sub="Radiohead" onOpen={onOpen} sources={['spotify', 'deezer']} />,
    );
    expect(screen.getByRole('img', { name: 'From Spotify. Also on Deezer' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Kid A' }));
    expect(onOpen).toHaveBeenCalledTimes(1);
  });
});
