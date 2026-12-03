/**
 * resume or start over: the numbers and rules every surface shares (the
 * engine, the title pages, the cards, and the app, which keeps the same ones).
 */

/** within this of the start there's nothing worth resuming (seconds) */
export const RESUME_MIN = 15;
/** a resume this close to the start gets no "Resumed at" chip (seconds) */
export const CHIP_MIN = 30;
/** how long the chip stays before it fades (ms) */
export const CHIP_MS = 8000;
/**
 * after a start over, the old place is kept until you get back to it or
 * watch this much (seconds). tapping start over and leaving after two
 * seconds must not wipe continue watching; watching two minutes from the
 * top means you meant it.
 */
export const HOLD_COMMIT = 120;

/** where a saved position resumes, or null when it starts from the top */
export function resumePoint(
  position: number | null | undefined,
  finished: boolean | null | undefined,
): number | null {
  if (finished || position == null || !Number.isFinite(position)) return null;
  return position > RESUME_MIN ? position : null;
}

/** a row from the progress store (or a page's lookup) as a resume point */
export function resumeFrom(
  p: { position_seconds?: number | null; finished?: boolean | null } | null | undefined,
): number | null {
  return p ? resumePoint(p.position_seconds, p.finished) : null;
}

/** the chip only for a resume far enough in to matter */
export function showsChip(at: number | null | undefined): boolean {
  return at != null && at >= CHIP_MIN;
}

/**
 * the ask on autoplay (the next episode playing on by itself): nobody may be
 * there to answer, so after this long it resumes on its own (ms). a person's
 * own play waits for the answer.
 */
export const ASK_AUTOPLAY_TIMEOUT_MS = 10_000;

/** a start over stops holding the old place once you're back there, or two minutes in */
export function holdReleased(position: number, heldAt: number): boolean {
  return position >= Math.min(heldAt, HOLD_COMMIT);
}

/** 42:10, 1:02:03 */
export function resumeClock(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const ss = String(s).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`;
}
