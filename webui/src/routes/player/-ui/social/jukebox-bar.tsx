/**
 * a jukebox that plays on another device: a bar where this player's would be
 * while nothing plays here, and the buttons for who may steer it. the songs
 * to come and the people are in the room's sheet (listen-together.tsx).
 */

import { remoteImage } from '../../-lib/images';
import {
  type ListeningRoom,
  playsElsewhere,
  showListeningRoom,
  steers,
  tellRoom,
  useListening,
} from '../../-lib/listening';
import c from '../playback/other-browser.module.css';
import s from '../playback/playback.module.css';
import { SeekBar } from '../playback/seek-bar';
import { RetryImg } from '../retry-img';
import { JukeboxControls, useNow } from './jukebox-controls';
import { ListenTogetherButton } from './listen-together';

/** the room, while its music is on somebody else's device */
export function useJukebox(): ListeningRoom | null {
  const room = useListening();
  return room && playsElsewhere(room.party) ? room : null;
}

export function JukeboxBar({ room }: { room: ListeningRoom }) {
  const { song, position } = useNow(room);
  const { party } = room;
  const art = remoteImage(song?.artwork);
  const mine = steers(party);
  const length = (song?.duration_ms ?? 0) / 1000;
  const where = party.is_host
    ? 'On another device of yours'
    : `${party.host_profile.name}'s jukebox`;
  return (
    <section className={s.bar} aria-label={where}>
      <button
        type="button"
        className={`${s.now} ${c.open}`}
        onClick={() => showListeningRoom()}
        data-nav
      >
        {art ? <RetryImg className={c.art} src={art} alt="" /> : <span className={c.art} />}
        <span className={s.queueText}>
          <span className={s.queueName}>{song?.title ?? 'Nothing on yet'}</span>
          <span className={s.queueSub}>{[song?.artist, where].filter(Boolean).join(' · ')}</span>
        </span>
      </button>
      <div className={s.center}>
        {mine ? (
          <>
            <JukeboxControls room={room} />
            {length ? (
              <SeekBar
                position={Math.min(position, length)}
                duration={length}
                onSeek={(t) => void tellRoom({ action: 'seek', position: t })}
              />
            ) : null}
          </>
        ) : null}
      </div>
      <div className={s.end}>
        <ListenTogetherButton />
      </div>
    </section>
  );
}
