/**
 * the big part of help: the sheet with its pages, the search, the release
 * notes and the tours. host.tsx keeps the button, its dot and the keys on
 * every page, and fetches this the first time any of it is asked for.
 */

import { installReleaseModal } from './release-modal';
import { installReleaseNotes } from './release-notes';
import { installTours } from './tours/index';

export { closePalette, isPaletteOpen, openPalette } from './search/palette';
export { HelpSheet } from './sheet';

/** the version button opens the release modal, and a page's "Tour: ..." row
 *  needs the tours offered before the sheet draws it */
export function installRest(): void {
  installReleaseNotes();
  installReleaseModal();
  installTours();
}
