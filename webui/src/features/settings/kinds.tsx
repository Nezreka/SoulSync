/**
 * A side that's off for the whole server takes its settings along (#2973):
 * its pills, its place in the Music / Video / Audiobooks / ... switches, its
 * cards and what the search finds of it. What is open right now stays, so a
 * link into it still lands. Nothing is lost: it's all back with the side.
 */

import type { ComponentProps } from 'react';

import { useSidesOff } from '@/platform/features';

import { type TabKey, tabDef } from './nav';
import { Segmented } from './ui';

/** the kinds this server runs, and the open one. a kind is named as its side
 *  is (video, audiobooks, podcasts, games); any other never goes */
export function shownKinds<T extends { value: string }>(
  options: T[],
  open: string,
  off: string[],
): T[] {
  return off.length
    ? options.filter((option) => option.value === open || !off.includes(option.value))
    : options;
}

/** the switch between kinds at the top of a page. with one kind left there is
 *  nothing to switch */
export function KindSwitch(props: ComponentProps<typeof Segmented>) {
  const options = shownKinds(props.options, props.value, useSidesOff());
  return options.length > 1 ? <Segmented {...props} options={options} /> : null;
}

/** the side an element's settings are for, if they're one side's: its pill's,
 *  the kind of the page it is on, or a video service's card */
export function sideOf(el: HTMLElement): string | null {
  const view = el.closest<HTMLElement>('[data-stg-view]');
  const pill = tabDef(view?.dataset.stgTab as TabKey).views.find(
    (v) => v.key === view?.dataset.stgView,
  );
  if (view && pill?.of) return pill.of;
  const kind = el.closest<HTMLElement>('[role="tabpanel"][data-kind]')?.dataset.kind;
  if (kind && kind !== 'music') return kind;
  return el.closest('[data-video-service]') ? 'video' : null;
}
