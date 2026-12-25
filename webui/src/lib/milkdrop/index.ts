import { Milkdrop } from './milkdrop';

export { presetTitle, type MilkdropState } from './milkdrop';
export { EVERY, type Every } from './prefs';

/** the one milkdrop of this page: /player's and the dock's */
export const milkdrop = new Milkdrop({
  create: async (width, height) => (await import('./engine')).createEngine(width, height),
});
