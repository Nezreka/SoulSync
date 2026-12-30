/** made-up maps for the tests */

import type { LibraryAnswer, MissingAnswer } from './scene';

/** two islands of three, joined by one link, and somebody nobody is linked to */
export const LIBRARY: LibraryAnswer = {
  state: 'ready',
  built: 7,
  genres: ['Metal', 'Jazz'],
  artists: {
    id: [11, 12, 13, 21, 22, 23, 31],
    name: [
      'Iron Anvil',
      'Iron Bell',
      'Crown of Iron',
      'Blue Alto',
      'Blue Brass',
      'Zoé Blue',
      'Alone',
    ],
    genre: [0, 0, 0, 1, 1, 1, -1],
    guess: [0, 0, 1, 0, 0, 0, 0],
    size: [1.2, 0.8, 0.5, 1, 0.6, 0.4, 0.3],
    releases: [2, 9, 1, 4, 1, 1, 1],
    known: [0, 10, -1, 5, 40, 60, -1],
  },
  near: {
    group: [0, 0, 0, 1, 1, 1, 2],
    x: [0, 3, 1, 20, 23, 21, 10],
    y: [0, 0, 3, 0, 0, 3, 20],
    islands: [
      { x: 1, y: 1, r: 5, hue: 0, n: 3, genre: 'Metal', top: [0, 1] },
      { x: 21, y: 1, r: 5, hue: 1, n: 3, genre: 'Jazz', top: [3] },
      { x: 10, y: 20, r: 2, hue: 2, n: 1, genre: null, top: [6] },
    ],
    loose: 2,
  },
  genre: {
    group: [0, 0, 0, 1, 1, 1, 2],
    x: [0, 3, 1, 40, 43, 41, 10],
    y: [0, 0, 3, 0, 0, 3, 20],
    islands: [
      { x: 1, y: 1, r: 5, hue: 0, n: 3, genre: 'Metal', top: [0, 1] },
      { x: 41, y: 1, r: 5, hue: 1, n: 3, genre: 'Jazz', top: [3] },
      { x: 10, y: 20, r: 2, hue: 2, n: 1, genre: null, top: [6] },
    ],
    loose: 2,
  },
  links: { a: [0, 0, 1, 2, 3, 3], b: [1, 2, 2, 3, 4, 5], w: [9, 5, 4, 2, 9, 3] },
};

export const MISSING: MissingAnswer = {
  state: 'ready',
  built: 7,
  size: 0.7,
  islands: [
    { x: 2, y: 1, r: 8 },
    { x: 30, y: 1, r: 8 },
    { x: 10, y: 30, r: 2 },
  ],
  artists: [
    {
      key: 'blue horn',
      name: 'Blue Horn',
      x: 30,
      y: 8,
      island: 1,
      genre: 'Jazz',
      tags: ['jazz'],
      ids: { deezer: '5' },
      by: [3, 4],
      known: 9,
      pic: null,
      watched: false,
    },
  ],
};
