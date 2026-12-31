/**
 * the song in the manager's mini player (static/media-player.js), for the bar
 * the player app has for it: the music from the manager plays on under /player.
 */

import { useEffect, useState } from 'react';

export interface LibraryMusic {
  title: string;
  artist: string;
  art: string | null;
  playing: boolean;
  position: number;
  duration: number;
  /** is there a song that way */
  previous: boolean;
  next: boolean;
  volume: number;
}

interface Track {
  title?: string;
  artist?: string;
  image_url?: string | null;
}

const audio = () => document.getElementById('audio-player') as HTMLAudioElement | null;
const goes = (id: string) => document.getElementById(id)?.matches('button:not(:disabled)') ?? false;

function now(): LibraryMusic | null {
  const el = audio();
  const track = (window as { __ssCurrentTrack?: Track | null }).__ssCurrentTrack;
  if (!el || !track) return null;
  return {
    title: track.title || 'Unknown Track',
    artist: track.artist || '',
    art: track.image_url || null,
    playing: !el.paused,
    position: el.currentTime || 0,
    duration: Number.isFinite(el.duration) ? el.duration : 0,
    previous: goes('mini-prev-btn'),
    next: goes('mini-next-btn'),
    volume: el.volume,
  };
}

const CHANGES = [
  'play',
  'pause',
  'ended',
  'emptied',
  'timeupdate',
  'durationchange',
  'seeked',
  'volumechange',
];

export function useLibraryMusic(): LibraryMusic | null {
  const [music, setMusic] = useState(now);
  useEffect(() => {
    const look = () => setMusic(now());
    const el = audio();
    look();
    window.addEventListener('ss:now-playing', look);
    for (const c of CHANGES) el?.addEventListener(c, look);
    return () => {
      window.removeEventListener('ss:now-playing', look);
      for (const c of CHANGES) el?.removeEventListener(c, look);
    };
  }, []);
  return music;
}

export function seekLibrary(to: number) {
  const el = audio();
  if (el) el.currentTime = to;
}

/** through its own slider, which draws it and keeps it for the next visit */
export function setLibraryVolume(volume: number) {
  const slider = document.getElementById('volume-slider') as HTMLInputElement | null;
  if (!slider) return;
  slider.value = String(Math.round(volume * 100));
  slider.dispatchEvent(new Event('input', { bubbles: true }));
}
