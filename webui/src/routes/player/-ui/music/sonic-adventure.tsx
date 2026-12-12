/**
 * a radio from one song, and a sonic adventure from it to another (the app's
 * track radio and journey, plexamp's). startRadio(song) and
 * openAdventure(song) from anywhere; AdventureHost is mounted once in the shell.
 */

import { useQuery } from '@tanstack/react-query';
import { useState, useSyncExternalStore } from 'react';

import { apiClient } from '@/app/api-client';

import type { PlayItem } from '../../-engine/types';

import { albumArtwork } from '../../-lib/images';
import {
  adventureWords,
  fetchAdventure,
  fetchRadio,
  radioItem,
  radioQueue,
  radioWords,
} from '../../-lib/radio';
import { notify } from '../notice';
import { getEngine, playItems } from '../playback/use-player';
import { Sheet } from '../sheet';
import sh from '../sheet.module.css';
import s from './music.module.css';

/** a radio from this song. from the song playing, it keeps playing and the
 * radio replaces what was queued after it; any other song plays first */
export async function startRadio(seed: PlayItem): Promise<void> {
  try {
    const answer = await fetchRadio(seed.id);
    if (!answer.tracks.length) {
      notify(radioWords(answer, seed.title));
      return;
    }
    const queue = radioQueue(seed, answer);
    const eng = getEngine();
    const cur = eng.getState().item;
    if (cur && cur.type === 'track' && cur.id === seed.id) eng.replaceUpcoming(queue.slice(1));
    else playItems(queue);
    notify(radioWords(answer, seed.title));
  } catch {
    notify("Couldn't start a radio from this song", 'error');
  }
}

let pending: PlayItem | null = null;
const listeners = new Set<() => void>();
const emit = () => listeners.forEach((l) => l());

/** pick where a journey from this song ends */
export function openAdventure(from: PlayItem) {
  pending = from;
  emit();
}

function usePending() {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => pending,
  );
}

export function AdventureHost() {
  const from = usePending();
  if (!from) return null;
  return (
    <Adventure
      from={from}
      onClose={() => {
        pending = null;
        emit();
      }}
    />
  );
}

interface SongHit {
  id: number;
  title: string;
  artist?: string | null;
  artist_name?: string | null;
  album_id?: number | null;
  album?: string | null;
  album_title?: string | null;
}

function Adventure({ from, onClose }: { from: PlayItem; onClose: () => void }) {
  const [q, setQ] = useState('');
  const [busy, setBusy] = useState<number | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const term = q.trim();
  const hits = useQuery({
    queryKey: ['player', 'adventure-songs', term],
    queryFn: async () =>
      (
        await apiClient
          .get('library/v2/songs', { searchParams: { search: term, limit: 25 } })
          .json<{ songs?: SongHit[] }>()
      ).songs ?? [],
    enabled: term.length >= 2,
    staleTime: 60_000,
  });

  const go = async (to: SongHit) => {
    setBusy(to.id);
    setNote(null);
    try {
      const answer = await fetchAdventure(from.id, String(to.id));
      const words = adventureWords(answer);
      if (words) {
        setNote(words);
        return;
      }
      // the journey starts where you are, so the song itself plays first
      const path = answer.tracks.map(radioItem);
      const queue = path[0]?.id === from.id ? [from, ...path.slice(1)] : [from, ...path];
      playItems(queue);
      notify(`Sonic adventure to ${to.title}: ${queue.length} songs`);
      onClose();
    } catch {
      setNote("Couldn't plan that journey. Try another song.");
    } finally {
      setBusy(null);
    }
  };

  const songs = (hits.data ?? []).filter((x) => String(x.id) !== from.id);
  return (
    <Sheet
      title="Sonic adventure"
      subtitle={`From ${from.title}. Pick where it ends: the songs between sound like the way there`}
      onClose={onClose}
    >
      <input
        className={sh.input}
        type="search"
        placeholder="Find the song to end on"
        value={q}
        autoFocus
        onChange={(e) => setQ(e.target.value)}
        aria-label="Find the song to end on"
      />
      <div className={s.pickList} role="list">
        {term.length < 2 ? <p className={s.pickNote}>Type a song or an artist</p> : null}
        {term.length >= 2 && hits.isLoading ? <p className={s.pickNote}>Looking…</p> : null}
        {term.length >= 2 && !hits.isLoading && !songs.length ? (
          <p className={s.pickNote}>No songs by that name</p>
        ) : null}
        {songs.map((x) => (
          <button
            key={x.id}
            type="button"
            role="listitem"
            className={s.pickRow}
            disabled={busy !== null}
            onClick={() => void go(x)}
            data-nav
          >
            {x.album_id ? (
              <img
                className={s.pickArt}
                src={albumArtwork(x.album_id) ?? ''}
                alt=""
                loading="lazy"
              />
            ) : null}
            <span className={s.pickText}>
              <span className={s.pickName}>{x.title}</span>
              <span className={s.pickSub}>
                {busy === x.id
                  ? 'Planning the journey…'
                  : [x.artist ?? x.artist_name, x.album ?? x.album_title]
                      .filter(Boolean)
                      .join(' · ')}
              </span>
            </span>
          </button>
        ))}
        {note ? (
          <p className={s.pickNote} role="status">
            {note}
          </p>
        ) : null}
      </div>
    </Sheet>
  );
}
