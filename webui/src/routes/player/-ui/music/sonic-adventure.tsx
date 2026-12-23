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
  ADVENTURE_LENGTHS,
  adventureWords,
  fetchAdventure,
  fetchRadio,
  fetchSetRadio,
  radioItem,
  radioQueue,
  radioWords,
  type RadioSet,
} from '../../-lib/radio';
import { playlistEdits } from '../../-player.api';
import { SparkIcon } from '../icons';
import { styles as k } from '../kit';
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

/** a radio from an album, an artist or a playlist: opens with one of its songs */
export async function startSetRadio(from: RadioSet, title: string): Promise<void> {
  try {
    const answer = await fetchSetRadio(from);
    if (!answer.seed || !answer.tracks.length) {
      notify(`No radio from ${title} yet`);
      return;
    }
    playItems(radioQueue(radioItem(answer.seed), answer));
    notify(`Radio from ${title}`);
  } catch {
    notify(`Couldn't start a radio from ${title}`, 'error');
  }
}

/** a page's own Start radio, next to Shuffle */
export function RadioButton({ from, title }: { from: RadioSet; title: string }) {
  const [busy, setBusy] = useState(false);
  return (
    <button
      type="button"
      className={k.btn}
      disabled={busy}
      onClick={() => {
        setBusy(true);
        void startSetRadio(from, title).finally(() => setBusy(false));
      }}
      title="One of these songs, then more that go with them"
      data-nav
    >
      <SparkIcon />
      Start radio
    </button>
  );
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

/** the most songs the server takes to steer round, the newest ways' */
const AVOID_AT_MOST = 200;

function Adventure({ from, onClose }: { from: PlayItem; onClose: () => void }) {
  const [q, setQ] = useState('');
  const [busy, setBusy] = useState<number | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [steps, setSteps] = useState<number>(12);
  // where it ends and the way there, once there is one to look at
  const [plan, setPlan] = useState<{ to: SongHit; path: PlayItem[] } | null>(null);
  const [tried, setTried] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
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

  const go = async (to: SongHit, length: number, avoid: string[]) => {
    setBusy(to.id);
    setNote(null);
    try {
      const answer = await fetchAdventure(from.id, String(to.id), length, avoid);
      const words = adventureWords(answer);
      if (words) {
        setNote(words);
        return;
      }
      // the journey starts where you are, so the song itself plays first
      const rows = answer.tracks.map(radioItem);
      const path = rows[0]?.id === from.id ? [from, ...rows.slice(1)] : [from, ...rows];
      setSteps(length);
      setPlan({ to, path });
      setTried([...avoid, ...path.slice(1, -1).map((x) => x.id)].slice(-AVOID_AT_MOST));
    } catch {
      setNote("Couldn't plan that journey. Try another song.");
    } finally {
      setBusy(null);
    }
  };

  const save = async () => {
    if (!plan) return;
    setSaving(true);
    try {
      const name = `${from.title} to ${plan.to.title}`;
      await playlistEdits.create(
        name,
        plan.path.map((x) => ({
          title: x.title,
          artist: x.subtitle ?? '',
          album: x.parentTitle,
          duration_ms: x.duration ? Math.round(x.duration * 1000) : undefined,
          lib2_track_id: Number(x.id) || undefined,
        })),
      );
      notify(`Saved as ${name}`);
      onClose();
    } catch {
      setNote("Couldn't save it as a playlist");
    } finally {
      setSaving(false);
    }
  };

  if (plan) {
    const working = busy !== null || saving;
    return (
      <Sheet
        title="Sonic adventure"
        subtitle={`From ${from.title} to ${plan.to.title}`}
        onClose={onClose}
        footer={
          <>
            <button type="button" className={sh.btn} disabled={working} onClick={() => void save()}>
              Save as playlist
            </button>
            <button
              type="button"
              className={sh.btn}
              disabled={working}
              onClick={() => void go(plan.to, steps, tried)}
            >
              {busy !== null ? 'Planning…' : 'Another way'}
            </button>
            <button
              type="button"
              className={sh.btnPrimary}
              disabled={working}
              autoFocus
              onClick={() => {
                playItems(plan.path);
                notify(`Sonic adventure to ${plan.to.title}: ${plan.path.length} songs`);
                onClose();
              }}
              data-nav
            >
              Play
            </button>
          </>
        }
      >
        <div className={s.pickLengths} role="group" aria-label="How long">
          {ADVENTURE_LENGTHS.map((n) => (
            <button
              key={n}
              type="button"
              className={sh.btn}
              aria-pressed={steps === n}
              disabled={working}
              onClick={() => void go(plan.to, n, [])}
            >
              {n} songs
            </button>
          ))}
          <button type="button" className={sh.btn} onClick={() => setPlan(null)}>
            Another song
          </button>
        </div>
        {note ? (
          <p className={s.pickNote} role="status">
            {note}
          </p>
        ) : null}
        <ol className={s.pickList} aria-label="The way there">
          {plan.path.map((x) => (
            <li key={x.id} className={s.pickRow}>
              {x.artwork ? (
                <img className={s.pickArt} src={x.artwork} alt="" loading="lazy" />
              ) : null}
              <span className={s.pickText}>
                <span className={s.pickName}>{x.title}</span>
                <span className={s.pickSub}>{x.subtitle}</span>
              </span>
            </li>
          ))}
        </ol>
      </Sheet>
    );
  }

  const songs = (hits.data ?? []).filter((x) => String(x.id) !== from.id);
  return (
    <Sheet title="Sonic adventure" subtitle={`From ${from.title}`} onClose={onClose}>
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
        {term.length < 2 ? (
          <p className={s.pickNote}>
            Type a song or an artist to end on. The songs between get closer to it one by one.
          </p>
        ) : null}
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
            onClick={() => void go(x, steps, [])}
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
