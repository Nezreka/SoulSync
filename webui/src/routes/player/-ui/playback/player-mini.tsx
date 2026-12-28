/**
 * the player app's music while you're in the manager: it plays on after "Back
 * to SoulSync", in a mini player where the manager's own one is. a click on it
 * goes back to the player, with now playing open.
 */

import { useRouterState } from '@tanstack/react-router';
import { useEffect } from 'react';
import { createPortal } from 'react-dom';

import { useLastSide } from '@/features/playback/one-at-a-time';
import { useTranslation } from '@/i18n';

import { current } from '../../-engine/queue';
import { LONG_FORM } from '../../-engine/types';
import { itemLine } from '../../-lib/missing-songs';
import { NextIcon, PauseIcon, PlayIcon, PrevIcon } from '../icons';
import { useWayBack } from '../manager-link';
import { RetryImg } from '../retry-img';
import { BackSecondsIcon, CloseIcon, ForwardSecondsIcon } from './icons';
import s from './player-mini.module.css';
import { usePlayerSync } from './presence';
import { getEngine, usePlayer, useVideoOpen } from './use-player';

export function PlayerMiniHost() {
  useWayBack();
  const last = useLastSide();
  const inPlayer = useRouterState({
    select: (r) => /^\/player(\/|$)/.test(r.location.pathname),
  });
  return last === 'player' && !inPlayer ? <PlayerMini /> : null;
}

function PlayerMini() {
  const { t } = useTranslation();
  const state = usePlayer();
  usePlayerSync();
  const [, setOpen] = useVideoOpen();
  const item = current(state.queue);
  const shown = !!item && state.kind !== 'video';
  // the manager's own one has its place, and comes back with its song
  useEffect(() => {
    if (!shown) return;
    document.body.dataset.playerMusic = '';
    return () => {
      delete document.body.dataset.playerMusic;
    };
  }, [shown]);
  if (!item || !shown) return null;

  const engine = getEngine();
  const long = LONG_FORM.has(item.type);
  const playing = state.status === 'playing' || state.status === 'buffering';
  const sub = state.status === 'error' ? state.error : itemLine(item, state.source?.clip);
  const back = () => {
    setOpen(true);
    void window.SoulSyncWebRouter?.navigateToHref('/player');
  };
  return createPortal(
    <section className={s.mini} aria-label={t('common.player.nowPlaying')} data-ui>
      <span className={s.progress} aria-hidden="true">
        <span
          style={{
            width: `${state.duration ? Math.min(100, (state.position / state.duration) * 100) : 0}%`,
          }}
        />
      </span>
      <button type="button" className={s.song} onClick={back} title={t('common.player.openPlayer')}>
        <span className={s.art}>
          {item.artwork ? <RetryImg src={item.artwork} alt="" /> : null}
        </span>
        <span className={s.words}>
          <span className={s.title}>{item.title}</span>
          {sub ? <span className={s.sub}>{sub}</span> : null}
        </span>
      </button>
      <button
        type="button"
        className={s.ctl}
        aria-label={long ? t('common.player.rewind') : t('common.player.previous')}
        onClick={() => (long ? engine.skip(-15) : engine.previous())}
      >
        {long ? <BackSecondsIcon n={15} /> : <PrevIcon />}
      </button>
      <button
        type="button"
        className={s.play}
        aria-label={playing ? t('common.player.pause') : t('common.player.play')}
        onClick={() => engine.toggle()}
      >
        {playing ? <PauseIcon /> : <PlayIcon />}
      </button>
      <button
        type="button"
        className={s.ctl}
        aria-label={long ? t('common.player.forward') : t('common.player.next')}
        onClick={() => (long ? engine.skip(30) : engine.next())}
      >
        {long ? <ForwardSecondsIcon n={30} /> : <NextIcon />}
      </button>
      <button
        type="button"
        className={s.ctl}
        aria-label={t('common.player.close')}
        onClick={() => engine.stop()}
      >
        <CloseIcon />
      </button>
    </section>,
    document.body,
  );
}
