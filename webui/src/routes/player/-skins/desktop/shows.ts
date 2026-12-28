/** what the monitor can show */

import type { OldScreen } from './screen';

import { Lamps, Scope, Stars } from './lamps';
import { Maze } from './maze';
import { FlyingCovers, Pipes } from './pipes';

export const SHOWS = [
  { key: 'lamps', label: 'Lamps', make: (w: number, h: number): OldScreen => new Lamps(w, h) },
  { key: 'scope', label: 'Scope', make: (w: number, h: number): OldScreen => new Scope(w, h) },
  { key: 'stars', label: 'Stars', make: (w: number, h: number): OldScreen => new Stars(w, h) },
  { key: 'maze', label: 'Maze', make: (w: number, h: number): OldScreen => new Maze(w, h) },
  { key: 'pipes', label: 'Pipes', make: (w: number, h: number): OldScreen => new Pipes(w, h) },
  {
    key: 'covers',
    label: 'Covers',
    make: (w: number, h: number): OldScreen => new FlyingCovers(w, h),
  },
] as const;
export type Show = (typeof SHOWS)[number]['key'];

export const showOf = (key: unknown) => SHOWS.find((s) => s.key === key) ?? SHOWS[0];
