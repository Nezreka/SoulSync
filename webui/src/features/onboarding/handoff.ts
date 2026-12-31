/**
 * A playlist link pasted during setup, handed to the sync page across the
 * reload that ends setup. Session storage, read once.
 */

const KEY = 'soulsync:onboarding-playlist';

export function stashSetupPlaylistLink(url: string): void {
  try {
    if (url.trim()) window.sessionStorage.setItem(KEY, url.trim());
  } catch {
    // the link is only a convenience
  }
}

export function takeSetupPlaylistLink(): string | null {
  try {
    const url = window.sessionStorage.getItem(KEY);
    if (url) window.sessionStorage.removeItem(KEY);
    return url;
  } catch {
    return null;
  }
}

const ADD_KEY = 'soulsync:add-playlist';

/** the first-day card's "Paste a link": the Playlists page opens its Add
 *  playlist window when it comes up */
export function askForAddPlaylist(): void {
  try {
    window.sessionStorage.setItem(ADD_KEY, '1');
  } catch {
    // the page opens without its window
  }
}

export function takeAddPlaylist(): boolean {
  try {
    const asked = window.sessionStorage.getItem(ADD_KEY) !== null;
    if (asked) window.sessionStorage.removeItem(ADD_KEY);
    return asked;
  } catch {
    return false;
  }
}
