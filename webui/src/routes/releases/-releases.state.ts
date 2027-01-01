/** The words the Released page prints for a release's state. */

import type { TFunction } from 'i18next';

import type { AcqState } from '../calendar/-calendar.types';

import { stateLabel } from '../calendar/-calendar.model';

/**
 * The calendar model keeps `stateLabel()` English because the video calendar and
 * the player's calendar build English sentences around it; this is the Released
 * page's own wording, in the interface language.
 */
export function releaseStateWord(t: TFunction, state: AcqState): string {
  if (state === 'owned') return t('releases.state.owned', { defaultValue: 'Owned' });
  if (state === 'wanted') return t('releases.state.wanted', { defaultValue: 'Wanted' });
  if (state === 'unaired') return t('releases.state.upcoming', { defaultValue: 'Upcoming' });
  if (state === 'missing') return t('releases.state.missing', { defaultValue: 'Missing' });
  // a state this page has no word for yet: the model's English one, not the code
  return stateLabel(state);
}
