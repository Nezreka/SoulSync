import { describe, expect, it } from 'vitest';

import { libraryCardView, scanHistoryRows } from './-dash.library';

// #2721: each scan kind keeps its own last success; the newest run's
// outcome is shown apart, so a running or failed run never hides it.
const now = new Date('2026-12-14T12:00:00');

describe('scan history rows', () => {
  it('says when each kind last finished, with no recorded run where none is', () => {
    const rows = scanHistoryRows(
      { deep: { last_success: { finished_at: '2026-12-04T15:12:00' } } },
      now,
    );
    expect(rows.map((r) => r.label)).toEqual(['Quick Scan', 'Deep Scan', 'Full Refresh']);
    expect(rows[0].when).toBe('No recorded run');
    expect(rows[1].when).toMatch(/Dec 4.*· 12\/4\/2026|Dec 4.* · /);
    expect(rows[1].exact).toBe(new Date('2026-12-04T15:12:00').toLocaleString());
    expect(rows[2].exact).toBeNull();
  });

  it('keeps the last success while a new run is going, and shows a failed one', () => {
    const [, deep, full] = scanHistoryRows(
      {
        deep: {
          last_success: { finished_at: '2026-12-04T15:12:00' },
          last_attempt: { started_at: '2026-12-14T11:30:00', outcome: 'running' },
        },
        full: {
          last_success: { finished_at: '2026-11-12T09:00:00' },
          last_attempt: {
            started_at: '2026-12-14T09:00:00',
            finished_at: '2026-12-14T10:00:00',
            outcome: 'failed',
            detail: 'server unreachable',
          },
        },
      },
      now,
    );
    expect(deep.when).toContain('Dec 4');
    expect(deep.attempt).toBe('running now');
    expect(full.when).toContain('Nov 12');
    expect(full.attempt).toBe('last run failed 2h ago: server unreachable');
    expect(full.attemptTone).toBe('bad');
  });

  it('calls the newest row change database activity, not a refresh', () => {
    const view = libraryCardView(
      { artists: 1, albums: 2, tracks: 3, database_size_mb: 1, last_update: '2026-12-14T11:59:30' },
      { media_server: { connected: true }, active_media_server: 'plex' } as never,
      false,
      now,
    );
    expect(view.subtitle).toMatch(/^Database activity just now/);
    expect(view.subtitle).not.toMatch(/refreshed/i);
  });
});
