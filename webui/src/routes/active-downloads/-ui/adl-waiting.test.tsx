/**
 * A track waiting for a source with a download cooldown (#2414): its row on
 * the Downloads page says what it waits for and when it starts, sits with the
 * queued rows, and cancels by its wait id (it has no batch).
 */
import { act, cleanup, fireEvent, render } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AdlDownload } from '../-adl.types';

import { statusClass, statusLabel } from '../-adl.helpers';
import { ADL_FILTER_STATUSES } from '../-adl.types';
import { AdlRow, waitingLine } from './adl-row';

vi.mock('@/routes/library/-ui/interactive-search-host', () => ({
  openDownloadTaskSearch: vi.fn(),
  canSearchDownloadTask: vi.fn(() => true),
}));

afterEach(cleanup);

const waiting = (over: Partial<NonNullable<AdlDownload['waiting']>> = {}): AdlDownload =>
  ({
    task_id: 'wait-7',
    title: 'Money',
    artist: 'Pink Floyd',
    album: 'DSOTM',
    artwork: '',
    status: 'waiting',
    progress: 0,
    error: null,
    verification_status: null,
    batch_id: '',
    batch_name: '',
    batch_source: '',
    playlist_id: '',
    track_index: 0,
    batch_total: 0,
    timestamp: 0,
    priority: 3,
    quality: '',
    is_persistent_history: false,
    download_source: 'Qobuz',
    waiting: {
      id: 7,
      source: 'qobuz',
      source_label: 'Qobuz',
      position: 1,
      queue_length: 1,
      starts_at: 0,
      starts_in: 'in 23 min',
      ...over,
    },
  }) as AdlDownload;

describe('a waiting row', () => {
  it('is a queued row that says Waiting', () => {
    expect(statusClass('waiting')).toBe('queued');
    expect(statusLabel('waiting').text).toBe('Waiting');
    expect(ADL_FILTER_STATUSES.queued).toContain('waiting');
  });

  it('says what it waits for and when it starts', () => {
    expect(waitingLine(waiting().waiting!)).toBe('Waiting for Qobuz, starts in 23 min');
    expect(waitingLine(waiting({ starts_in: 'next' }).waiting!)).toBe(
      'Waiting for Qobuz, starts next',
    );
    expect(
      waitingLine(waiting({ position: 2, queue_length: 3, starts_in: 'in 53 min' }).waiting!),
    ).toBe('Waiting for Qobuz, starts in 53 min, 2 of 3 in line');
    const { container } = render(<AdlRow dl={waiting()} />);
    expect(container.querySelector('.dlc-row')?.className).toBe('dlc-row dlc-row-queued');
    const sub = container.querySelector('.dlc-sub') as HTMLElement;
    expect(sub.textContent).toBe('Waiting for Qobuz, starts in 23 min');
    // it wraps on a phone instead of cutting off its place in line
    expect(sub.classList.contains('dlc-sub-wait')).toBe(true);
    expect(container.querySelector('.dlc-state')?.textContent).toBe('Waiting');
  });

  it('can be cancelled although it has no batch', async () => {
    const onCancel = vi.fn();
    const { container } = render(<AdlRow dl={waiting()} onCancel={onCancel} />);
    const button = container.querySelector('.dlc-cancel') as HTMLButtonElement;
    expect(button).not.toBeNull();
    await act(async () => {
      fireEvent.click(button);
    });
    expect(onCancel).toHaveBeenCalledWith(expect.objectContaining({ task_id: 'wait-7' }));
  });
});
