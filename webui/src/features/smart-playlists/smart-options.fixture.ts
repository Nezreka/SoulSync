/** what /api/smart-playlists/options says, cut down: for the tests */

import type { SmartOptions } from './smart-playlists';

export const OPTIONS: SmartOptions = {
  fields: [
    { id: 'title', label: 'Title', kind: 'text', unit: '', ops: ['has', 'has_not', 'is'] },
    { id: 'artist', label: 'Artist', kind: 'names', unit: '', ops: ['is', 'is_not', 'has'] },
    { id: 'genre', label: 'Genre', kind: 'genre', unit: '', ops: ['is', 'is_not'] },
    { id: 'year', label: 'Year', kind: 'number', unit: '', ops: ['between', 'at_least', 'is'] },
    { id: 'bpm', label: 'BPM', kind: 'number', unit: '', ops: ['between', 'at_least'] },
    { id: 'rating', label: 'Rating', kind: 'number', unit: 'stars', ops: ['at_least', 'at_most'] },
    { id: 'plays', label: 'Plays', kind: 'number', unit: 'plays', ops: ['at_least', 'at_most'] },
    {
      id: 'last_played',
      label: 'Last played',
      kind: 'played',
      unit: '',
      ops: ['within', 'not_within', 'never', 'after', 'before'],
    },
    { id: 'added', label: 'Added', kind: 'date', unit: '', ops: ['within', 'not_within', 'after'] },
    { id: 'liked', label: 'Liked', kind: 'flag', unit: '', ops: ['is'] },
    { id: 'playlist', label: 'Playlist', kind: 'playlist', unit: '', ops: ['in', 'not_in'] },
  ],
  sorts: [
    { id: 'random', label: 'Shuffled' },
    { id: 'plays', label: 'Most played' },
  ],
  limits: { rules: 30, seeds: 5, songs: 1000, default: 100 },
  playlists: [{ id: 7, name: 'Late night' }],
  ready: true,
  progress: 1,
  songs: 1000,
  with_bpm: 200,
  genres: [
    { name: 'Rock', songs: 412 },
    { name: 'Indie Rock', songs: 90 },
    { name: 'Metal', songs: 33 },
  ],
  decades: [
    { year: 1990, songs: 120 },
    { year: 2000, songs: 80 },
  ],
  formats: [{ name: 'flac', songs: 500 }],
};
