/** the buttons of a jukebox that plays on another device, for who may steer it */

import { useEffect, useState } from 'react';

import { type ListeningRoom, roomNow, tellRoom } from '../../-lib/listening';
import { NextIcon, PauseIcon, PlayIcon, PrevIcon } from '../icons';
import s from '../playback/playback.module.css';

/** where the song is now, moving on between the server's answers */
export function useNow(room: ListeningRoom) {
  const [, tick] = useState(0);
  const on = room.party.status === 'playing';
  useEffect(() => {
    if (!on) return undefined;
    const t = window.setInterval(() => tick((n) => n + 1), 500);
    return () => window.clearInterval(t);
  }, [on]);
  return roomNow(room);
}

export function JukeboxControls({
  room,
  className = '',
}: {
  room: ListeningRoom;
  className?: string;
}) {
  const { position, song } = useNow(room);
  const on = room.party.status === 'playing' && !room.party.music?.finished;
  return (
    <div className={`${s.controls} ${className}`}>
      <button
        type="button"
        className={s.ctl}
        aria-label="Previous"
        onClick={() => void tellRoom({ action: 'previous', song_id: song?.id })}
        data-nav
      >
        <PrevIcon />
      </button>
      <button
        type="button"
        className={s.playBtn}
        aria-label={on ? 'Pause' : 'Play'}
        onClick={() => void tellRoom(on ? { action: 'pause', position } : { action: 'resume' })}
        data-nav
      >
        {on ? <PauseIcon /> : <PlayIcon />}
      </button>
      <button
        type="button"
        className={s.ctl}
        aria-label="Next"
        onClick={() => void tellRoom({ action: 'next', song_id: song?.id })}
        data-nav
      >
        <NextIcon />
      </button>
    </div>
  );
}
