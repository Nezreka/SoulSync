/**
 * the music you had on in the manager, while you're in here: it plays on, so
 * the bar is its. a click on it opens the manager's now playing over the
 * player. something played in here stops it (features/playback/one-at-a-time.ts).
 */

import {
  type LibraryMusic,
  seekLibrary,
  setLibraryVolume,
} from '@/features/playback/library-music';

import { remoteImage } from '../../-lib/images';
import { NextIcon, PauseIcon, PlayIcon, PrevIcon } from '../icons';
import { RetryImg } from '../retry-img';
import { CloseIcon, ExpandIcon, VolumeIcon } from './icons';
import s from './playback.module.css';
import { SeekBar } from './seek-bar';

export function LibraryBar({ music }: { music: LibraryMusic }) {
  const art = remoteImage(music.art);
  const percent = Math.round(music.volume * 100);
  return (
    <section className={s.bar} aria-label="Now playing">
      <div className={s.now}>
        <button
          type="button"
          className={s.nowArt}
          onClick={() => window.openNowPlayingModal?.()}
          aria-label="Open now playing"
          title="Now playing: lyrics, up next, visuals"
          data-nav
        >
          {art ? <RetryImg src={art} alt="" /> : null}
          <span className={s.nowArtExpand} aria-hidden="true">
            <ExpandIcon />
          </span>
        </button>
        <div className={s.nowText}>
          <span className={s.nowTitle}>{music.title}</span>
          {music.artist ? <span className={s.nowSub}>{music.artist}</span> : null}
        </div>
      </div>

      <div className={s.center}>
        <div className={s.controls}>
          <button
            type="button"
            className={s.ctl}
            aria-label="Previous"
            disabled={!music.previous}
            onClick={() => window.playPreviousInQueue?.()}
            data-nav
          >
            <PrevIcon />
          </button>
          <button
            type="button"
            className={s.playBtn}
            aria-label={music.playing ? 'Pause' : 'Play'}
            onClick={() => window.togglePlayback?.()}
            data-nav
          >
            {music.playing ? <PauseIcon /> : <PlayIcon />}
          </button>
          <button
            type="button"
            className={s.ctl}
            aria-label="Next"
            disabled={!music.next}
            onClick={() => window.playNextInQueue?.()}
            data-nav
          >
            <NextIcon />
          </button>
        </div>
        <SeekBar position={music.position} duration={music.duration} onSeek={seekLibrary} />
      </div>

      <div className={s.end}>
        <div className={s.volume}>
          <VolumeIcon level={percent === 0 ? 0 : percent < 50 ? 1 : 2} />
          <input
            className={s.volumeRange}
            type="range"
            min={0}
            max={100}
            value={percent}
            aria-label="Volume"
            aria-valuetext={`${percent}%`}
            onChange={(e) => setLibraryVolume(Number(e.target.value) / 100)}
            style={{ '--fill': `${percent}%`, '--full': '100%' } as React.CSSProperties}
          />
        </div>
        <button
          type="button"
          className={s.ctl}
          aria-label="Stop and close"
          onClick={() => void window.handleStop?.()}
          data-nav
        >
          <CloseIcon />
        </button>
      </div>
    </section>
  );
}
