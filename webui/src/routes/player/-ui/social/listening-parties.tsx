/** the listening parties going on now, on "Watching now": what's on, who's in, join */

import type { WatchParty } from '../../-player.api';

import { remoteImage } from '../../-lib/images';
import {
  joinListening,
  playsElsewhere,
  showListeningRoom,
  useListening,
} from '../../-lib/listening';
import { PlayIcon } from '../icons';
import { styles as k } from '../kit';
import wp from '../watch-party.module.css';
import { Avatar } from './avatar';

export async function openListening(id: string) {
  if (await joinListening(id)) showListeningRoom();
}

export function ListeningParties({ parties }: { parties: readonly WatchParty[] }) {
  const room = useListening();
  if (!parties.length) return null;
  return (
    <section className={k.rail} aria-label="Listening together">
      <div className={k.railHead}>
        <h2 className={k.sectionTitle}>Listening together</h2>
      </div>
      <div className={wp.cinemaGrid}>
        {parties.map((p) => {
          const song = p.music?.song;
          const art = remoteImage(song?.artwork ?? null);
          const here = p.members.filter((m) => p.server_now - m.seen_at < 60).length;
          const mine = room?.party.id === p.id;
          return (
            <article key={p.id} className={wp.cinemaCard}>
              {art ? <img className={wp.cinemaBg} src={art} alt="" loading="lazy" /> : null}
              <div className={wp.cinemaScrim} />
              <div className={wp.cinemaTop}>
                <span className={wp.livePill}>
                  <span
                    className={`${wp.liveDot} ${p.status === 'playing' ? wp.liveDotActive : wp.liveDotLobby}`}
                    aria-hidden="true"
                  />
                  {p.status === 'playing' ? 'Playing' : 'Paused'}
                </span>
                <span className={wp.whoChip}>
                  <Avatar who={p.host_profile} size={22} />
                  <span>
                    {p.music?.sound === 'host'
                      ? 'Jukebox'
                      : here === 1
                        ? '1 listening'
                        : `${here} listening`}
                  </span>
                </span>
              </div>
              <div className={wp.cinemaBody}>
                <h3 className={wp.cinemaTitle}>{p.title}</h3>
                <p className={wp.cinemaSub}>
                  {song?.may_play
                    ? [song.title, song.artist].filter(Boolean).join(' · ')
                    : "A song that isn't for this profile"}
                </p>
                <div className={wp.cardActions}>
                  <button
                    type="button"
                    className={`${wp.glassBtn} ${wp.glassBtnPrimary}`}
                    onClick={() => (mine ? showListeningRoom() : void openListening(p.id))}
                    data-nav
                  >
                    <PlayIcon />
                    {mine
                      ? 'Open'
                      : playsElsewhere(p)
                        ? `Pick songs for ${p.is_host ? 'your' : `${p.host_profile.name}'s`} jukebox`
                        : `Listen with ${p.is_host ? 'them' : p.host_profile.name}`}
                  </button>
                </div>
              </div>
            </article>
          );
        })}
      </div>
    </section>
  );
}
