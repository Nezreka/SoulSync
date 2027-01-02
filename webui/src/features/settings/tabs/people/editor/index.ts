/**
 * The person editor sheet (piece E of #2166-#2168). Settings > People calls
 * openPersonEditor(profileId); the vanilla profile cards reach it through
 * window.openPersonEditor once mountPersonEditorHost has run (app/main.tsx).
 */

import { mountPersonEditorHost } from './person-editor';
import { type PersonEditorOptions, hostIsThere, openPersonEditor as ask } from './store';

export { PersonEditorHost, mountPersonEditorHost } from './person-editor';
export { closePersonEditor } from './store';
export type { PersonEditorOptions } from './store';

/**
 * open the sheet, and put it on the page first if it isn't there. the app only
 * brings it when a page asks through window.openPersonEditor, and the People
 * tab asks here: a click did nothing at all (#3198)
 */
export function openPersonEditor(profileId: number, options: PersonEditorOptions = {}): boolean {
  if (!ask(profileId, options)) return false;
  if (!hostIsThere()) mountPersonEditorHost();
  return true;
}
