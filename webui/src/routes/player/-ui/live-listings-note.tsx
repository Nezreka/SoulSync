/**
 * What the live channels' listings are doing, when the grid can't show it
 * (#2727): the channels arrive before their listings, and an empty grid read
 * as a guide with no data for a minute or two. Loading says so; a fetch that
 * failed (after its retries) offers to try again.
 */
import { styles as s } from './kit';

export function LiveListingsNote({
  hasListings,
  fetching,
  failed,
  onRetry,
}: {
  /** any listings on screen (the last window's count: they stay while the next loads) */
  hasListings: boolean;
  fetching: boolean;
  failed: boolean;
  onRetry: () => void;
}) {
  if (!hasListings && fetching) {
    return (
      <div className={s.guideNote} role="status" data-live-listings="loading">
        Getting the TV listings…
      </div>
    );
  }
  if (failed && !fetching) {
    return (
      <div className={s.guideNote} role="status" data-live-listings="failed">
        The TV listings didn&apos;t load.{' '}
        <button type="button" className={s.guideNoteBtn} onClick={onRetry} data-nav>
          Try again
        </button>
      </div>
    );
  }
  return null;
}
