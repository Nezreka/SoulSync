/**
 * the guide's channel list, as plain functions: what the guide page builds
 * from its queries, and what the server builds for the TV and phone apps
 * (core/player/guide, a port of this file and channels.ts / schedule.ts).
 * the parity tests run both on the same inputs, so every screen airs the
 * same thing at the same minute.
 */

import type { VideoCatalog } from '../-player.types';
import type {
  Channel,
  FullShow,
  MusicTrackLike,
  PeopleTitles,
  SavedChannel,
  ServerMusicChannel,
  ServerSeasonChannel,
} from './channels';
import type { ServerPremiere } from './premieres';
import type { CommercialScheduleConfig, GuideItem } from './schedule';

import {
  autoChannels,
  musicTypeChannel,
  numberChannels,
  playlistChannel,
  seasonChannel,
  serverMusicChannel,
  specChannel,
  studioCollectionChannels,
} from './channels';
import { guideScheduleOptions } from './guide-schedule';
import { premieresFor } from './premieres';

/** a playlist song as the playlist detail sends it */
export interface GuidePlaylistSong {
  track_id: number | string | null;
  title: string;
  artist?: string | null;
  duration_ms?: number | null;
  album_id?: number | string | null;
}

export interface GuidePlaylist {
  id: number | string;
  name: string;
  songs: readonly GuidePlaylistSong[];
}

export interface GuideChannelParts {
  catalog: VideoCatalog;
  studioCollections?: Parameters<typeof studioCollectionChannels>[0] | null;
  musicPool: readonly MusicTrackLike[];
  /** the first playlists that make channels, with their songs */
  playlists: readonly GuidePlaylist[];
  /** the holiday channels on today */
  seasons: readonly ServerSeasonChannel[];
  musicChannels: readonly ServerMusicChannel[];
  made: readonly SavedChannel[];
  /** every episode of the marathon shows and the picked shows */
  marathons: ReadonlyMap<number, FullShow>;
  peopleFor: (spec: SavedChannel['spec']) => PeopleTitles | null;
  /** utc midnight of today: what "added in the last n days" counts from */
  today: number;
  albumArt: (albumId: number | string) => string | null;
}

/** every channel the guide could show, before this profile's lineup */
export function guideChannelList(parts: GuideChannelParts): Channel[] {
  const out: Channel[] = [...autoChannels(parts.catalog)];
  if (parts.studioCollections?.length) {
    out.push(...studioCollectionChannels(parts.studioCollections, parts.catalog));
  }
  const musicChannel = musicTypeChannel(parts.musicPool);
  if (musicChannel) out.splice(Math.min(3, out.length), 0, musicChannel);
  for (const p of parts.playlists) {
    // only songs this profile can play, by their library track (a row id plays nothing)
    const songs = p.songs.filter((t) => t.track_id !== null);
    const channel = playlistChannel({
      id: p.id,
      name: p.name,
      tracks: songs.map((t) => ({
        id: t.track_id!,
        title: t.title,
        artist: t.artist,
        seconds: t.duration_ms ? t.duration_ms / 1000 : null,
        art: t.album_id ? parts.albumArt(t.album_id) : null,
      })),
    });
    if (channel) out.push(channel);
  }
  out.push(
    ...parts.seasons.map((c) => seasonChannel(c, parts.catalog)).filter((c): c is Channel => !!c),
  );
  out.push(...parts.musicChannels.map(serverMusicChannel).filter((c): c is Channel => !!c));
  for (const saved of parts.made) {
    const channel = specChannel(
      saved,
      parts.catalog,
      parts.today,
      saved.spec.show ? parts.marathons.get(saved.spec.show) : null,
      parts.peopleFor(saved.spec),
      parts.marathons,
    );
    if (channel) out.push(channel);
  }
  return out;
}

/**
 * the channels shown, numbered, each video channel with its shared
 * broadcast options for the day (commercials, premieres). ``lined`` is
 * applyLineup's: hidden ones are left out here, but still home premieres.
 */
export function scheduledChannels(
  lined: readonly (Channel & { hidden?: boolean })[],
  today: number,
  commercials: CommercialScheduleConfig | undefined,
  premieres: readonly ServerPremiere[] | null | undefined,
): Channel[] {
  const visible = lined.filter((c) => !c.hidden);
  // what's new airs in the slot the server gave it, on the channel the
  // server named: the same on every device (-lib/premieres.ts). the home is
  // picked among every channel, hidden ones too: a profile that hid HBO
  // must not move HBO's premiere onto a channel everyone else also watches
  const homes = premieresFor(premieres, lined);
  return numberChannels(visible).map((c) => {
    if (c.music) return c;
    return {
      ...c,
      // Shared broadcast schedule across all devices (Desktop, Android, TV):
      // deterministic from (channelId, day, pool, sharedCommercials)
      schedule: {
        ...guideScheduleOptions(today, commercials, homes.get(c.id)),
        // a made channel's own say in how it airs (picks, how often, blocks)
        ...(c.air ?? {}),
      },
    };
  });
}
