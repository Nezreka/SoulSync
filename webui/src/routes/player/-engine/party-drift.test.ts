import { describe, expect, it } from 'vitest';

import { computePartyDriftCorrection, DRIFT_MAX_RATE, DRIFT_MIN_RATE } from './party-drift';

describe('computePartyDriftCorrection', () => {
  it('stays in deadband for drift under 80ms', () => {
    expect(computePartyDriftCorrection(0)).toEqual({
      action: 'none',
      playbackRate: 1.0,
      driftMs: 0,
    });
    expect(computePartyDriftCorrection(79)).toEqual({
      action: 'none',
      playbackRate: 1.0,
      driftMs: 79,
    });
    expect(computePartyDriftCorrection(-79)).toEqual({
      action: 'none',
      playbackRate: 1.0,
      driftMs: -79,
    });
  });

  it('nudges playbackRate smoothly inside [0.98, 1.02] for 80..450ms drift', () => {
    const behind = computePartyDriftCorrection(250);
    expect(behind.action).toBe('nudge');
    expect(behind.playbackRate).toBeGreaterThan(1.0);
    expect(behind.playbackRate).toBeLessThanOrEqual(DRIFT_MAX_RATE);

    const ahead = computePartyDriftCorrection(-250);
    expect(ahead.action).toBe('nudge');
    expect(ahead.playbackRate).toBeLessThan(1.0);
    expect(ahead.playbackRate).toBeGreaterThanOrEqual(DRIFT_MIN_RATE);

    const edgeHigh = computePartyDriftCorrection(450);
    expect(edgeHigh.action).toBe('nudge');
    expect(edgeHigh.playbackRate).toBe(DRIFT_MAX_RATE);

    const edgeLow = computePartyDriftCorrection(-450);
    expect(edgeLow.action).toBe('nudge');
    expect(edgeLow.playbackRate).toBe(DRIFT_MIN_RATE);
  });

  it('triggers a hard seek above 450ms drift', () => {
    expect(computePartyDriftCorrection(451)).toEqual({
      action: 'seek',
      playbackRate: 1.0,
      driftMs: 451,
    });
    expect(computePartyDriftCorrection(-900)).toEqual({
      action: 'seek',
      playbackRate: 1.0,
      driftMs: -900,
    });
  });
});
