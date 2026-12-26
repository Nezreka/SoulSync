/**
 * The sides off for the whole server (#2783, music too since #3051), for code
 * outside a component. No React in here: the menu's script (src/shell) reads
 * it too, and React in that one stops the whole menu.
 */

/** space separated; none without a shell */
export function sidesOffKey(): string {
  // the live answer once loaded, else what the page was served with
  const live = window.SoulSyncFeatures?.get().payload?.sides_off;
  return (live ?? window.SOULSYNC_SIDES_OFF ?? []).join(' ');
}

export function sidesOffNow(): string[] {
  const key = sidesOffKey();
  return key ? key.split(' ') : [];
}

/** the kind a page opens on: the side's own, or with that one off for the whole
 *  server the first that's on */
export function startKind<T extends string>(kinds: readonly T[], side: T, off: string[]): T {
  const on = kinds.filter((kind) => !off.includes(kind));
  return on.includes(side) || !on.length ? side : on[0];
}
