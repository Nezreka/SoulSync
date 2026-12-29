/**
 * songs of a queue that aren't in the library (api/player_missing.py): the
 * server finds the whole song (its own login at a music service, or youtube),
 * or a 30 second clip, and the engine plays that like any other. what was found is kept a while, which is how the next song
 * is ready before its turn.
 */

import { useQuery } from '@tanstack/react-query';

import { apiClient } from '@/app/api-client';
import { currentPlace } from '@/platform/place';
import { visiting } from '@/platform/share-visit';
import { permOn, usePermOn } from '@/platform/shell/my-permissions';
import { appURL } from '@/platform/url-base';

import type { Playable } from '../-engine/engine';
import type { PlayItem } from '../-engine/types';

import { wantedKbps } from '../-engine/song-size';
import { playerSettingsQuery, type PlayerSettings } from '../-player.api';
import { apartSongOf } from './apart-songs';
import { friendNameOf, friendSongOf } from './merged-friends';
import { followedSong, isFollowedSong } from './playlist-follows';

/** the server gives up before this, and the queue moves on */
const WAIT_MS = 25_000;
/** what was found may have moved on after this */
const KEEP_MS = 10 * 60_000;
const KEEP_MANY = 100;

const looked = new Map<string, { at: number; answer: Promise<Playable> }>();

/** a stand-in id for a song without one here: the same song, the same id */
export function missingItemId(title: string, artist: string): string {
  return `missing:${artist}|${title}`.toLowerCase().slice(0, 180);
}

/** nobody has it, it's turned off, or not for this profile: no use asking again */
class NotToBeHad extends Error {}

async function look(item: PlayItem): Promise<Playable> {
  if (isFollowedSong(item.id)) return followedSong(item);
  const friend = friendSongOf(item.id);
  const apart = apartSongOf(item.id);
  const res = await apiClient.post('player/music/missing', {
    json: {
      ...(friend ? { friend } : {}),
      ...(apart ? { apart } : {}),
      // a friend's upload is slower than your own network
      ...(wantedKbps() ? { kbps: wantedKbps() } : {}),
      title: item.title,
      artist: item.subtitle ?? '',
      album: item.parentTitle ?? '',
      duration_ms: item.duration ? Math.round(item.duration * 1000) : 0,
    },
    throwHttpErrors: false,
    timeout: WAIT_MS,
  });
  const body = (await res.json().catch(() => ({}))) as {
    success?: boolean;
    url?: string;
    clip?: boolean;
    seconds?: number | null;
    service?: string;
    mime?: string;
    loudness?: Playable['loudness'];
  };
  if (!body.success || !body.url) throw new NotToBeHad(`${item.title} isn't in your library`);
  return {
    url: appURL(body.url),
    duration: body.clip ? (body.seconds ?? null) : (item.duration ?? body.seconds ?? null),
    via: apart ? 'disk' : 'online',
    clip: !!body.clip,
    service: body.service,
    ...(body.mime ? { mime: body.mime } : {}),
    ...(body.loudness ? { loudness: body.loudness } : {}),
  };
}

/** how a missing song plays; asked early it's ready when its turn comes */
export function findMissing(item: PlayItem): Promise<Playable> {
  const had = looked.get(item.id);
  if (had && Date.now() - had.at < KEEP_MS) return had.answer;
  const answer = look(item);
  looked.delete(item.id);
  looked.set(item.id, { at: Date.now(), answer });
  if (looked.size > KEEP_MANY) looked.delete(looked.keys().next().value!);
  answer.catch((e: unknown) => {
    if (!(e instanceof NotToBeHad)) forgetMissing(item);
  });
  return answer;
}

/** its address didn't play: the next time it's looked for again */
export function forgetMissing(item: PlayItem) {
  looked.delete(item.id);
}

/** the profile's switch was changed: what was turned down may play now */
export function forgetAllMissing() {
  looked.clear();
}

const here = () => !visiting() && currentPlace() === null;

/** do songs that aren't in the library play for this profile */
export function playsMissingSongs(settings: PlayerSettings | null | undefined): boolean {
  return here() && permOn('music.search') && (settings?.play_missing_songs ?? true);
}

export function usePlaysMissing(): boolean {
  const allowed = usePermOn('music.search');
  const mine = useQuery(playerSettingsQuery()).data?.settings;
  return here() && allowed && (mine?.play_missing_songs ?? true);
}

/** the small line under a song: its artist, and when it isn't yours */
export function itemLine(item: PlayItem, clip = false): string {
  const from = clip
    ? '30 s clip'
    : isFollowedSong(item.id)
      ? 'From a shared playlist'
      : friendSongOf(item.id)
        ? `At ${friendNameOf(item.id)}`
        : apartSongOf(item.id)
          ? 'Kept out of your library'
          : item.missing
            ? 'Not in your library'
            : null;
  return [item.subtitle, from].filter(Boolean).join(' · ');
}
