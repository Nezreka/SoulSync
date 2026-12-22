/**
 * the queue: what's playing and what's next. click a row to play it, move
 * it up or down (buttons, so a remote can), or take it out.
 */

import type { PlayerState } from '../../-engine/engine';
import type { PlayItem } from '../../-engine/types';

import { current, upcoming } from '../../-engine/queue';
import { roomLine, steers, useListening } from '../../-lib/listening';
import { itemLine } from '../../-lib/missing-songs';
import { RetryImg } from '../retry-img';
import { ListenTogetherButton } from '../social/listen-together';
import { CloseIcon } from './icons';
import s from './playback.module.css';
import { getEngine } from './use-player';

/** the first of the songs nobody picked: they're there to keep the music going */
export function startsSimilar(next: readonly { item: PlayItem }[], n: number): boolean {
  return Boolean(next[n].item.similar) && !next[n - 1]?.item.similar;
}

export function QueuePanel({ state, onClose }: { state: PlayerState; onClose: () => void }) {
  const engine = getEngine();
  const now = current(state.queue);
  const next = upcoming(state.queue);
  const picked = next.filter((x) => !x.item.similar).length;
  // a listening room's queue: yours to change if you steer, your own songs if not
  const room = useListening();
  const orders = !room || steers(room.party);
  const me = room?.party.members.find((m) => m.you)?.profile_id;
  const mine = (item: PlayItem) =>
    orders || room.songs.some((x) => x.id === item.roomSong && x.added_by === me);
  return (
    <div className={s.queue} role="dialog" aria-label="Queue">
      <div className={s.queueHead}>
        <h2 className={s.queueTitle}>Queue</h2>
        <ListenTogetherButton className={s.queueTogether} beside />
        <button
          type="button"
          className={s.ctl}
          aria-label="Close the queue"
          onClick={onClose}
          data-nav
        >
          <CloseIcon />
        </button>
      </div>
      {now ? (
        <>
          <div className={s.queueLabel}>Now playing</div>
          <div className={s.queueRow} data-now="true">
            {now.artwork ? (
              <RetryImg src={now.artwork} alt="" />
            ) : (
              <span className={s.queueThumb} />
            )}
            <span className={s.queueText}>
              <span className={s.queueName}>{now.title}</span>
              {roomLine(room, now) || itemLine(now) ? (
                <span className={s.queueSub}>{roomLine(room, now) || itemLine(now)}</span>
              ) : null}
            </span>
          </div>
        </>
      ) : null}
      <div className={s.queueLabel}>
        {!next.length
          ? 'Nothing after this'
          : picked
            ? `Next up · ${picked}`
            : 'Your queue is done'}
      </div>
      <ol className={s.queueList}>
        {next.map(({ item, index }, n) => [
          startsSimilar(next, n) ? (
            <li key="similar" className={s.queueLabel}>
              More like this
            </li>
          ) : null,
          <li key={`${item.type}:${item.id}:${index}`} className={s.queueRow}>
            <button
              type="button"
              className={s.queuePlay}
              onClick={() => engine.jump(index)}
              data-nav
            >
              {item.artwork ? (
                <RetryImg src={item.artwork} alt="" />
              ) : (
                <span className={s.queueThumb} />
              )}
              <span className={s.queueText}>
                <span className={s.queueName}>{item.title}</span>
                {itemLine(item) ? <span className={s.queueSub}>{itemLine(item)}</span> : null}
              </span>
            </button>
            <span className={s.queueTools}>
              {orders ? (
                <>
                  <button
                    type="button"
                    aria-label={`Move ${item.title} up`}
                    disabled={index <= state.queue.index + 1}
                    onClick={() => engine.move(index, index - 1)}
                    data-nav
                  >
                    ↑
                  </button>
                  <button
                    type="button"
                    aria-label={`Move ${item.title} down`}
                    disabled={index >= state.queue.items.length - 1}
                    onClick={() => engine.move(index, index + 1)}
                    data-nav
                  >
                    ↓
                  </button>
                </>
              ) : null}
              {mine(item) ? (
                <button
                  type="button"
                  aria-label={`Remove ${item.title}`}
                  onClick={() => engine.remove(index)}
                  data-nav
                >
                  ×
                </button>
              ) : null}
            </span>
          </li>,
        ])}
      </ol>
    </div>
  );
}
