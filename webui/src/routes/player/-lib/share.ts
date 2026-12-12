/**
 * Wave 4b: Share button helper for albums and playlists.
 * Uses the native Web Share API where supported, falling back cleanly to
 * copying the canonical page link to the clipboard.
 */

export type ShareOutcome = 'shared' | 'copied' | 'failed';

export async function sharePageLink(opts: {
  title: string;
  text?: string;
  url?: string;
}): Promise<ShareOutcome> {
  const url = opts.url || (typeof window !== 'undefined' ? window.location.href : '');
  if (!url) return 'failed';

  if (typeof navigator !== 'undefined' && typeof navigator.share === 'function') {
    try {
      await navigator.share({ title: opts.title, text: opts.text, url });
      return 'shared';
    } catch (err) {
      // User dismissed share sheet -> don't silently overwrite clipboard
      if (err instanceof Error && err.name === 'AbortError') return 'failed';
    }
  }

  if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(url);
      return 'copied';
    } catch {
      /* fallback below */
    }
  }
  return 'failed';
}
