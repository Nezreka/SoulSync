export type DriftAction = 'none' | 'nudge' | 'seek';

export interface PartyDriftCorrection {
  action: DriftAction;
  /** Playback rate to apply to the HTMLMediaElement (1.0 when deadband or hard-seek). */
  playbackRate: number;
  /** Signed drift in milliseconds (positive = client is behind server, negative = ahead). */
  driftMs: number;
}

export const DRIFT_DEADBAND_MS = 80;
export const DRIFT_HARD_SEEK_MS = 450;
export const DRIFT_MIN_RATE = 0.98;
export const DRIFT_MAX_RATE = 1.02;

/**
 * Compute smooth playbackRate micro-drift correction for Listen Together rooms.
 *
 * - |drift| < 80ms: deadband, keep 1.0x
 * - 80ms <= |drift| <= 450ms: nudge playbackRate smoothly in [0.98, 1.02]
 *   (positive drift = behind server -> slightly faster; negative = ahead -> slightly slower)
 * - |drift| > 450ms: hard-seek and reset playbackRate to 1.0x
 */
export function computePartyDriftCorrection(driftMs: number): PartyDriftCorrection {
  if (!Number.isFinite(driftMs)) {
    return { action: 'none', playbackRate: 1.0, driftMs: 0 };
  }
  const absDrift = Math.abs(driftMs);
  if (absDrift < DRIFT_DEADBAND_MS) {
    return { action: 'none', playbackRate: 1.0, driftMs };
  }
  if (absDrift > DRIFT_HARD_SEEK_MS) {
    return { action: 'seek', playbackRate: 1.0, driftMs };
  }
  const span = DRIFT_HARD_SEEK_MS - DRIFT_DEADBAND_MS;
  const fraction = Math.min(1, Math.max(0, (absDrift - DRIFT_DEADBAND_MS) / span));
  const delta = 0.005 + fraction * 0.015; // 0.005 .. 0.020
  const rawRate = driftMs > 0 ? 1.0 + delta : 1.0 - delta;
  const clamped =
    Math.round(Math.min(DRIFT_MAX_RATE, Math.max(DRIFT_MIN_RATE, rawRate)) * 10000) / 10000;
  return {
    action: 'nudge',
    playbackRate: clamped,
    driftMs,
  };
}
