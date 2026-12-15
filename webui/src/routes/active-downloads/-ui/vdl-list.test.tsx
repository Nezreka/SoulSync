/**
 * The video download cards: one action per row picked by state, season
 * groups that read like an episode list, and the detail sheet (art, cast,
 * steps, release facts).
 */

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { VdlDownload, VdlMeta } from '../-vdl.types';
import type { VdlCardActions } from './vdl-list';

import { VdlList } from './vdl-list';

vi.mock('@/platform/shell/route-controllers', () => ({
  useProfile: () => ({ profileId: 1, isAdmin: true }),
}));

afterEach(cleanup);

const dl = (over: Partial<VdlDownload> = {}): VdlDownload => ({
  id: 1,
  kind: 'movie',
  title: 'Dune: Part Two',
  year: 2024,
  status: 'downloading',
  progress: 42,
  quality_label: '2160p WEB-DL',
  size_bytes: 18_000_000_000,
  speed_bps: 12_500_000,
  eta_seconds: 840,
  username: 'cinephile',
  release_title: 'Dune.Part.Two.2024.2160p.WEB-DL',
  media_id: 123,
  media_source: 'tmdb',
  search_ctx: '{}',
  ...over,
});

const actions = (): VdlCardActions => ({
  onCancel: vi.fn(),
  onRetry: vi.fn(),
  onBlock: vi.fn(),
  onRemove: vi.fn(),
  onToggle: vi.fn(),
});

function list(rows: VdlDownload[], over: Record<string, unknown> = {}) {
  const cardActions = actions();
  const view = render(
    <VdlList
      downloads={rows}
      filter="all"
      loaded
      expanded={new Set<number>()}
      collapsedGroups={new Set<string>()}
      metaFor={() => undefined}
      ensureMeta={() => {}}
      onToggleGroup={() => {}}
      cardActions={cardActions}
      onCancelGroup={() => {}}
      {...over}
    />,
  );
  return { ...view, cardActions };
}

describe('the row', () => {
  it('hides cancel on a grab this viewer may not stop', () => {
    // a member's queue: the server marks someone else's grab can_cancel false
    const { container } = list([dl({ can_cancel: false })]);
    expect(container.querySelector('.dlc-cancel')).toBeNull();
    const mine = list([dl({ id: 2, can_cancel: true })]);
    expect(mine.container.querySelector('.dlc-cancel')).not.toBeNull();
  });

  it('puts the release languages under the quality tag (#2120)', () => {
    const { container } = list([
      dl({ release_langs: { audio: [], multi: true, subs: ['fr'], subbed: true } }),
    ]);
    const tags = container.querySelector('.dlc-meta .dlc-tags');
    expect(tags?.querySelector('.dlc-tag')?.textContent).toBe('2160p WEB-DL');
    expect(tags?.querySelector('.dlc-tag-lang')?.textContent).toBe('MULTi · FR subs');
  });

  it('shows no language tag when the name tags none', () => {
    const { container } = list([dl()]);
    expect(container.querySelector('.dlc-tag-lang')).toBeNull();
  });

  it('shows progress, speed and time left while downloading, cancel on the side', () => {
    const { container, cardActions } = list([dl()]);
    expect(container.querySelector('.dlc-meta')?.textContent).toContain('42%');
    expect(container.querySelector('.dlc-speed')?.textContent).toBe('12.5 MB/s');
    expect(container.querySelector('.dlc-sub')?.textContent).toContain('cinephile');
    fireEvent.click(container.querySelector('.dlc-cancel') as HTMLElement);
    expect(cardActions.onCancel).toHaveBeenCalledWith(1);
    // a poster keeps its art; no ring drawn over a 2:3 image
    expect(container.querySelector('.dlc-ring')).toBeNull();
    expect(container.querySelector('.dlc-rowbar i')?.getAttribute('style')).toContain('42%');
  });

  it('a downloading row says so in words and is marked live', () => {
    const { container } = list([dl()]);
    const row = container.querySelector('.dlc-row')!;
    expect(row.className).toContain('dlc-row-live');
    expect(container.querySelector('.dlc-live-pill')?.textContent).toBe('Downloading · 42%');
  });

  it('a download that has not moved yet reads as starting, not stalled', () => {
    // 0% and no speed used to show "0 MB of 0.9 GB" and a lone "0%", with no bar
    const { container } = list([dl({ progress: 0, speed_bps: 0, eta_seconds: null })]);
    expect(container.querySelector('.dlc-row')!.className).toContain('dlc-row-live');
    expect(container.querySelector('.dlc-live-pill')?.textContent).toBe('Starting');
    expect(container.querySelector('.dlc-sub')?.textContent).toBe('Connecting · cinephile');
    expect(container.querySelector('.dlc-sub')?.textContent).not.toContain('MB of');
    // the sweep says it's alive
    expect(container.querySelector('.dlc-rowbar-indet')).toBeTruthy();
  });

  it('only a downloading row is marked live', () => {
    for (const status of ['queued', 'searching', 'importing', 'completed', 'failed', 'cancelled']) {
      cleanup();
      const { container } = list([dl({ status })]);
      expect(container.querySelector('.dlc-row')!.className, status).not.toContain('dlc-row-live');
      expect(container.querySelector('.dlc-live-pill'), status).toBeNull();
    }
  });

  it('gives a failed row Retry as its one action and says why once', () => {
    const { container, cardActions } = list([
      dl({ status: 'failed', error: 'No seeders after 3 attempts', attempts: 3 }),
    ]);
    expect(container.querySelector('.dlc-sub-bad')?.textContent).toBe(
      'No seeders after 3 attempts',
    );
    expect(container.querySelector('.dlc-state')).toBeNull();
    const primary = container.querySelectorAll('.dlc-acts .dlc-btn-primary');
    expect(primary).toHaveLength(1);
    fireEvent.click(primary[0]);
    expect(cardActions.onRetry).toHaveBeenCalledWith(1);
  });

  it('gives an import failure Import instead of Retry', () => {
    const { container } = list([dl({ status: 'import_failed', error: 'Could not place file' })]);
    const primary = container.querySelectorAll('.dlc-acts .dlc-btn-primary');
    expect(primary).toHaveLength(1);
    expect(primary[0].textContent).toContain('Import');
  });

  it('keeps block in the menu, marked as the dangerous one', () => {
    const { container, cardActions } = list([
      dl({ status: 'failed', error: 'x', filename: 'Dune.mkv' }),
    ]);
    fireEvent.click(container.querySelector('.dlc-more') as HTMLElement);
    const block = screen.getByRole('menuitem', { name: 'Block release and retry' });
    expect(block.className).toContain('danger');
    fireEvent.click(block);
    expect(cardActions.onBlock).toHaveBeenCalled();
  });

  it('offers Remove from list on a failed row, without retrying', () => {
    const { container, cardActions } = list([
      dl({ id: 7, status: 'failed', error: 'x', filename: 'Dune.mkv' }),
    ]);
    fireEvent.click(container.querySelector('.dlc-more') as HTMLElement);
    const remove = screen.getByRole('menuitem', { name: 'Remove from list' });
    expect(remove.className).not.toContain('danger');
    fireEvent.click(remove);
    expect(cardActions.onRemove).toHaveBeenCalledWith(7);
    expect(cardActions.onRetry).not.toHaveBeenCalled();
    expect(cardActions.onBlock).not.toHaveBeenCalled();
  });

  it('offers Remove from list on a cancelled row', () => {
    const { container } = list([dl({ status: 'cancelled', error: 'Cancelled' })]);
    fireEvent.click(container.querySelector('.dlc-more') as HTMLElement);
    expect(screen.getByRole('menuitem', { name: 'Remove from list' })).not.toBeNull();
  });

  it('offers Remove from list on an import_failed row (#2337)', () => {
    const { container, cardActions } = list([
      dl({ id: 12, status: 'import_failed', error: 'Year mismatch', dest_path: '/d/x.mkv' }),
    ]);
    fireEvent.click(container.querySelector('.dlc-more') as HTMLElement);
    const remove = screen.getByRole('menuitem', { name: 'Remove from list' });
    fireEvent.click(remove);
    expect(cardActions.onRemove).toHaveBeenCalledWith(12);
  });

  it('keeps Remove from list off active and completed rows', () => {
    for (const status of ['completed', 'downloading', 'queued']) {
      const { container } = list([dl({ status, error: 'x', dest_path: '/d/x.mkv' })]);
      const more = container.querySelector('.dlc-more') as HTMLElement | null;
      if (more) fireEvent.click(more);
      expect(screen.queryByRole('menuitem', { name: 'Remove from list' }), status).toBeNull();
      cleanup();
    }
  });

  it('marks a below-cutoff copy as on upgrade watch', () => {
    const { container } = list([dl({ status: 'completed', upgrade_watch: true })]);
    expect(container.querySelector('.dlc-tag-watch')?.textContent).toBe('upgrade watch');
  });

  it('toggles from a row click but not from a control', () => {
    const { container, cardActions } = list([dl()]);
    fireEvent.click(container.querySelector('.dlc-title') as HTMLElement);
    expect(cardActions.onToggle).toHaveBeenCalledWith(1);
    fireEvent.click(container.querySelector('.dlc-cancel') as HTMLElement);
    expect(cardActions.onToggle).toHaveBeenCalledTimes(1);
  });
});

describe('season groups', () => {
  const ep = (id: number, episode: number, over: Partial<VdlDownload> = {}) =>
    dl({
      id,
      kind: 'show',
      title: 'The Bear',
      media_id: 456,
      search_ctx: JSON.stringify({ season: 3, episode }),
      ...over,
    });

  it('heads the group with the show and season and numbers the episodes', () => {
    const { container } = list([
      ep(1, 1, { status: 'completed' }),
      ep(2, 2),
      ep(3, 3, { status: 'failed', error: 'stalled' }),
    ]);
    expect(container.querySelector('.dlc-eyebrow')?.textContent).toBe('TV · Season 3');
    expect(container.querySelector('.dlc-gtitle')?.textContent).toContain('The Bear');
    expect(container.querySelector('.dlc-gsub')?.textContent).toContain('1 of 3 imported');
    expect(container.querySelector('.dlc-gbad')?.textContent).toBe('1 failed');
    const nums = [...container.querySelectorAll('.dlc-group-rows .dlc-num')].map(
      (n) => n.textContent,
    );
    expect(nums).toEqual(['1', '2', '3']);
    expect(container.querySelector('.dlc-group-rows .dlc-title')?.textContent).toBe('Episode 1');
  });

  it('cancels every live episode from the group menu', () => {
    const onCancelGroup = vi.fn();
    const { container } = list([ep(1, 1), ep(2, 2), ep(3, 3, { status: 'completed' })], {
      onCancelGroup,
    });
    fireEvent.click(container.querySelector('.dlc-ghead .dlc-more') as HTMLElement);
    fireEvent.click(screen.getByRole('menuitem', { name: 'Cancel all in this season' }));
    expect(onCancelGroup).toHaveBeenCalledWith([1, 2]);
  });

  it('a cancelled pack grabbed again shows the new one downloading (#2397)', () => {
    // Thibs: the season header said "0 of 1 imported, 1 failed" and the only
    // row was the cancelled pack, while the new pack downloaded unseen
    const pack = (id: number, over: Partial<VdlDownload>) =>
      dl({
        id,
        kind: 'show',
        title: "Siren's Kiss",
        media_id: 77,
        is_pack: true,
        search_ctx: JSON.stringify({ season: 1, scope: 'season' }),
        ...over,
      });
    const { container } = list([
      pack(20, { status: 'downloading', progress: 15, speed_bps: 15_800_000 }),
      pack(11, { status: 'failed', error: 'Trying another release' }),
    ]);
    const sub = container.querySelector('.dlc-gsub')?.textContent || '';
    expect(sub).toContain('Season pack downloading');
    expect(sub).not.toContain('failed');
    expect(sub).not.toContain('of 1 imported');
    const rows = [...container.querySelectorAll('.dlc-group-rows .dlc-row')];
    expect(rows.map((r) => r.getAttribute('data-dl-id'))).toEqual(['20', '11']);
    expect(rows[0].querySelector('.dlc-live-pill')?.textContent).toBe('Downloading · 15%');
  });

  it('a pack grabbed after cancelling its episodes shows downloading (#2749)', () => {
    // Thibs: eight episodes cancelled to take the season pack instead. the
    // header read "0 of 8 imported, 8 failed" and the pack had no row
    const eps = [1, 2, 3, 4, 5, 6, 7, 8].map((n) =>
      ep(n, n, { status: 'cancelled', error: 'Cancelled' }),
    );
    const pack = dl({
      id: 50,
      kind: 'show',
      title: 'The Bear',
      media_id: 456,
      is_pack: true,
      status: 'downloading',
      progress: 40,
      search_ctx: JSON.stringify({ season: 3, scope: 'season' }),
    });
    const { container } = list([...eps, pack]);
    const sub = container.querySelector('.dlc-gsub')?.textContent || '';
    expect(sub).toContain('Season pack downloading');
    expect(sub).not.toContain('of 8 imported');
    expect(container.querySelector('.dlc-gbad')).toBeNull();
    const rows = [...container.querySelectorAll('.dlc-group-rows .dlc-row')];
    expect(rows[0].getAttribute('data-dl-id')).toBe('50');
    expect(rows[0].querySelector('.dlc-live-pill')?.textContent).toBe('Downloading · 40%');
    // the cancelled attempts are still listed, to retry or remove
    expect(rows).toHaveLength(9);
  });

  it('an episode cancelled and grabbed again counts once (#2397)', () => {
    const { container } = list([
      ep(5, 2, { status: 'downloading' }),
      ep(1, 1, { status: 'completed' }),
      ep(2, 2, { status: 'cancelled', error: 'Cancelled' }),
    ]);
    const sub = container.querySelector('.dlc-gsub')?.textContent || '';
    expect(sub).toContain('1 of 2 imported');
    expect(sub).toContain('1 downloading');
    expect(container.querySelector('.dlc-gbad')).toBeNull();
    // both attempts are still rows, the old one can be retried or removed
    expect(container.querySelectorAll('.dlc-group-rows .dlc-row')).toHaveLength(3);
  });

  it('standalone rows share one surface between groups', () => {
    const { container } = list([dl({ id: 7 }), dl({ id: 8, title: 'Oppenheimer' })]);
    const surfaces = container.querySelectorAll('[data-vdl-list] > .dlc-list');
    expect(surfaces).toHaveLength(1);
    expect(surfaces[0].querySelectorAll('.dlc-row')).toHaveLength(2);
  });
});

describe('a failed row with a tick box on a phone (#2396)', () => {
  // Thibs: on a phone a failed row drew Retry under the poster and the title
  // past the buttons. the phone block pinned the actions to column 3, which in
  // a row with a tick box is where the title goes
  const CSS = readFileSync(resolve(process.cwd(), 'static/downloads-premier.css'), 'utf8');
  const phone = (() => {
    const at = CSS.indexOf('@media (max-width: 760px) {\n    .dlc-row {');
    expect(at, 'the phone row block is gone').toBeGreaterThan(-1);
    return CSS.slice(at, CSS.indexOf('\n}', at));
  })();
  const rule = (selector: string) => {
    const at = phone.indexOf(`\n    ${selector} {`);
    expect(at, `${selector} has no phone rule`).toBeGreaterThan(-1);
    return phone.slice(at, phone.indexOf('}', at));
  };

  it('puts the actions in the last column, after the title', () => {
    // tick box, poster, title, actions: four columns
    expect(rule('.dlc-row.dlc-row-pick')).toMatch(
      /grid-template-columns: 18px 40px minmax\(0, 1fr\) auto;/,
    );
    expect(rule('.dlc-row.dlc-row-pick .dlc-acts')).toContain('grid-column: 4;');
    expect(rule('.dlc-row.dlc-row-pick .dlc-meta')).toContain('grid-column: 3 / 5;');
  });

  it('those rules reach the row React draws', () => {
    const { container } = list([dl({ status: 'failed', error: 'stalled' })], {
      cardActions: { ...actions(), onSelectFailed: vi.fn() },
    });
    expect(container.querySelector('.dlc-row.dlc-row-pick .dlc-acts')).not.toBeNull();
    expect(container.querySelector('.dlc-row.dlc-row-pick .dlc-meta')).not.toBeNull();
  });
});

describe('the sheet', () => {
  const meta: VdlMeta = {
    title: 'Dune: Part Two',
    overview: 'Paul unites with the Fremen.',
    year: 2024,
    director: 'Denis Villeneuve',
    genres: ['Science Fiction'],
    trailer_url: 'https://example.com/t',
    cast: [{ name: 'Zendaya', character: 'Chani', photo: null }],
  };

  it('keeps the art, story and cast, then the steps and the release', () => {
    const { container } = list([dl({ created_at: '2026-10-20 10:00:00' })], {
      expanded: new Set([1]),
      metaFor: () => meta,
    });
    const sheet = container.querySelector('.dlc-sheet') as HTMLElement;
    expect(sheet.textContent).toContain('Paul unites with the Fremen.');
    expect(screen.getByText('Zendaya')).not.toBeNull();
    expect(screen.getByText('Chani')).not.toBeNull();
    expect(sheet.querySelector('.dlc-trailer')?.getAttribute('href')).toBe('https://example.com/t');
    expect(sheet.querySelector('.dlc-step-now')?.textContent).toContain('Downloading');
    expect(sheet.querySelector('.dlc-facts')?.textContent).toContain('Denis Villeneuve');
    expect(sheet.querySelector('.dlc-facts')?.textContent).toContain(
      'Dune.Part.Two.2024.2160p.WEB-DL',
    );
  });

  it('offers copy on a finished path', () => {
    const { container } = list([dl({ status: 'completed', dest_path: '/media/Dune.mkv' })], {
      expanded: new Set([1]),
      metaFor: () => meta,
    });
    expect(container.querySelector('.dlc-copy')).not.toBeNull();
  });
});

describe('youtube rows', () => {
  // the download panel saves a youtube grab with kind 'movie'. the card has to
  // go by the source, or it offers "Open movie" for a youtube video
  const yt = (over: Partial<VdlDownload> = {}) =>
    dl({
      kind: 'movie',
      title: 'How Pixar Lights a Scene',
      status: 'completed',
      media_id: 'abc123xyz00',
      media_source: 'youtube',
      search_ctx: JSON.stringify({ channel: 'Pixar', channel_id: 'UCpixar' }),
      ...over,
    });

  it('opens the channel as the show, never as a movie', () => {
    const open = vi.fn();
    window.SoulSyncVideo = { ...window.SoulSyncVideo, openDetail: open } as never;
    const { container } = list([yt()], { expanded: new Set([1]), metaFor: () => ({}) });
    expect(container.querySelector('.dlc-row')?.getAttribute('data-vtype')).toBe('youtube');
    expect(screen.queryByText('Open movie')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Open show' }));
    expect(open).toHaveBeenCalledWith({ kind: 'channel', id: 'UCpixar', source: 'youtube' });
  });

  it('falls back to youtube itself when the channel is unknown', () => {
    list([yt({ search_ctx: '{}' })], { expanded: new Set([1]), metaFor: () => ({}) });
    expect(screen.getByRole('button', { name: 'Open on YouTube' })).not.toBeNull();
  });
});
