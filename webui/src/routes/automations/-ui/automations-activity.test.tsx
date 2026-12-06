import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { Automation, OutboxNote, OutboxProblems } from '../-automations.types';

import { AutomationsActivity } from './automations-activity';

const NOW = Date.parse('2026-12-02T12:00:00Z');

function note(over: Partial<OutboxNote>): OutboxNote {
  return {
    id: 1,
    channel: 'discord_webhook',
    channel_label: 'Discord',
    source: 'automation',
    source_id: '7',
    source_name: 'Nightly',
    status: 'dead',
    attempts: 6,
    max_attempts: 6,
    next_attempt_at: null,
    reason: 'Discord webhook returned 404: Unknown Webhook',
    created_at: '2026-12-02T11:00:00+00:00',
    updated_at: '2026-12-02T11:50:00+00:00',
    replayable: true,
    profile_id: 1,
    ...over,
  };
}

const AUTOS = [{ id: 7, name: 'Nightly Sync' } as Automation];

function draw(outbox: OutboxProblems, canReplay: boolean, onReplay = vi.fn()) {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(NOW);
  render(
    <AutomationsActivity
      activity={{ recent: [], days: [], totals: { runs: 0, failed: 0, skipped: 0 } }}
      loading={false}
      automations={AUTOS}
      onShowHistory={() => {}}
      outbox={outbox}
      canReplay={canReplay}
      onReplay={onReplay}
    />,
  );
  return onReplay;
}

describe('notes that did not go out', () => {
  afterEach(() => vi.useRealTimers());

  it('lists dead and retrying notes with the reason, and admins can replay a dead one', () => {
    const onReplay = draw(
      {
        notes: [
          note({}),
          note({
            id: 2,
            status: 'retrying',
            attempts: 2,
            next_attempt_at: '2026-12-02T12:02:00+00:00',
            source: 'video',
            source_name: 'Phone',
            channel_label: 'ntfy',
            reason: 'ntfy returned 503: busy',
          }),
        ],
        sent_24h: 40,
      },
      true,
    );
    expect(screen.getByText(/40 sent in the last 24 hours/)).toBeTruthy();
    expect(screen.getByText('Nightly Sync')).toBeTruthy();
    expect(screen.getByText('Gave up after 6 tries')).toBeTruthy();
    expect(screen.getByText('Discord webhook returned 404: Unknown Webhook')).toBeTruthy();
    expect(screen.getByText('Phone (connection)')).toBeTruthy();
    expect(screen.getByText('Try 2 of 6 failed, next in 2m')).toBeTruthy();
    const buttons = screen.getAllByRole('button', { name: /again/ });
    expect(buttons).toHaveLength(2);
    fireEvent.click(buttons[0]);
    expect(onReplay).toHaveBeenCalledWith(1);
  });

  it('a member sees the notes but no replay', () => {
    draw({ notes: [note({})], sent_24h: 0 }, false);
    expect(screen.getByText('Gave up after 6 tries')).toBeTruthy();
    expect(screen.queryByRole('button', { name: /again/ })).toBeNull();
  });

  it('a sent note cannot be replayed', () => {
    draw({ notes: [note({ replayable: false })] }, true);
    expect(screen.queryByRole('button', { name: /again/ })).toBeNull();
  });

  it('says so when every note went out', () => {
    draw({ notes: [], sent_24h: 3 }, true);
    expect(screen.getByText('Every note went out.')).toBeTruthy();
  });
});
