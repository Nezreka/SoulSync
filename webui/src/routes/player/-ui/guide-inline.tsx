/**
 * the picked program, opened right under its channel's row (#3190). the rows
 * around it and the hours stay where they are, it goes along when the guide
 * scrolls, and nothing plays until you say so.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef } from 'react';

import type { Channel } from '../-lib/channels';
import type { GuideProgram } from '../-lib/schedule';

import { clock, runtime } from '../-lib/format';
import { fetchDvrRecordings, scheduleDvrRecording } from '../-lib/live';
import { liveBadges } from '../-lib/live-marks';
import { channelQueue } from '../-lib/play-items';
import { blockArtists } from '../-lib/schedule';
import { useChannelViewers, ViewersHere } from './channel-viewers';
import { LiveBadges, RemindButton, type Picked } from './guide-grid';
import g from './guide-inline.module.css';
import { PlayIcon } from './icons';
import { Art, PlayerLink, styles as s } from './kit';
import { CloseIcon } from './playback/icons';
import { tuneIn } from './playback/tuner';
import { playItems } from './playback/use-player';

const RECORDINGS = ['player', 'live-recordings'];

/** record this airing. a station's only, and only while there's some of it left */
function RecordButton({ liveId, program }: { liveId: string; program: GuideProgram }) {
  const client = useQueryClient();
  const start = Math.round(program.start / 1000);
  const list = useQuery({
    queryKey: RECORDINGS,
    queryFn: fetchDvrRecordings,
    staleTime: 30_000,
    retry: false,
  });
  const mine = list.data?.find(
    (r) =>
      r.channel_id === liveId &&
      Math.abs(r.start_ts - start) < 60 &&
      (r.status === 'scheduled' || r.status === 'recording' || r.status === 'conflict'),
  );
  const add = useMutation({
    mutationFn: () =>
      scheduleDvrRecording({
        channel_id: liveId,
        title: program.title,
        start_ts: start,
        end_ts: Math.round(program.end / 1000),
        subtitle: program.subtitle || undefined,
        episode_num: program.live?.episode || undefined,
        description: program.live?.description || undefined,
      }),
    onSettled: () => client.invalidateQueries({ queryKey: RECORDINGS }),
  });
  const failed = add.isError || add.data?.success === false;
  const taken = add.data?.recording?.status === 'conflict' || mine?.status === 'conflict';
  return (
    <>
      <button
        type="button"
        className={s.btn}
        disabled={add.isPending || !!mine}
        onClick={() => add.mutate()}
        data-nav
      >
        <span className={g.dot} aria-hidden="true" />
        {mine?.status === 'recording'
          ? 'Recording'
          : mine
            ? 'Set to record'
            : add.isPending
              ? 'Setting…'
              : 'Record'}
      </button>
      {failed || taken ? (
        <span className={g.trouble} role="status">
          {taken
            ? 'Every tuner is taken at that time, so this one may be missed.'
            : (add.data?.error ?? "Couldn't set the recording. Try again.")}
        </span>
      ) : null}
    </>
  );
}

export function GuideInline({
  picked,
  programs,
  now,
  favorite,
  onFavorite,
  onPick,
  onClose,
  onEditRule,
  onRemoveRule,
  takeFocus = false,
}: {
  picked: Picked;
  /** everything on this channel, in order */
  programs: GuideProgram[];
  now: number;
  favorite: boolean;
  onFavorite: (channel: Channel) => void;
  /** one of the next programs: the panel shows it instead */
  onPick: (picked: Picked) => void;
  onClose: () => void;
  onEditRule?: () => void;
  onRemoveRule?: () => void;
  /** opened from the keyboard or a remote: its first button is next */
  takeFocus?: boolean;
}) {
  const { channel, program, block } = picked;
  const panel = useRef<HTMLElement>(null);
  const start = block?.start ?? program.start;
  const end = block?.end ?? program.end;
  const live = start <= now && end > now;
  const over = end <= now;
  const airing = block?.items.find((p) => p.start <= now && p.end > now) ?? program;
  const facts = block ? undefined : program.live;
  const badges = liveBadges(facts, program.title);
  const title = block ? `${channel.name} mix` : program.title;
  const liveId = channel.liveChannelId;
  const later = programs.filter((p) => p.start >= end).slice(0, 3);
  // a station has nothing to play from the start, soulsync's own channels do
  const fromStart = liveId ? [] : channelQueue(programs, block ? block.items[0] : program);
  const viewers = useChannelViewers().get(channel.id);
  const art = (block ? airing : program).art;

  // the panel and the row it belongs to, both on screen
  useEffect(() => {
    const el = panel.current;
    el?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
    if (takeFocus)
      el?.querySelector<HTMLElement>('[data-lead], button, a[href]')?.focus({
        preventScroll: true,
      });
  }, [channel.id, start, takeFocus]);

  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' && e.key !== 'GoBack' && e.key !== 'BrowserBack') return;
      // a player or a sheet over the guide closes first, and a search box clears.
      // only the player's own: the manager's page under it is full of folded dialogs
      if (document.querySelector('[data-player-root] [role=dialog]')) return;
      if ((e.target as HTMLElement | null)?.closest?.('input, textarea, select')) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      close.current();
    };
    document.addEventListener('keydown', onKey, true);
    return () => document.removeEventListener('keydown', onKey, true);
  }, []);

  return (
    <section
      ref={panel}
      className={g.panel}
      aria-label={`${title}, on ${channel.name}`}
      data-takes-back
    >
      {art ? (
        <div className={g.art} data-square={block ? 'true' : undefined}>
          <Art src={art} alt="" fit="contain" />
        </div>
      ) : null}

      <div className={g.main}>
        <p className={g.when}>
          <span className={g.channel}>
            {channel.numberLabel ?? channel.number} {channel.name}
          </span>
          {live ? <span className={g.onNow}>On now</span> : null}
          <span>
            {clock(start)} – {clock(end)}
          </span>
          {live ? <span>{Math.max(1, Math.round((end - now) / 60_000))}m left</span> : null}
          {over ? <span>Over</span> : null}
        </p>
        <h3 className={g.title}>
          {program.premiere ? <span className={s.guideNew}>New</span> : null}
          <LiveBadges badges={badges} />
          {title}
        </h3>
        <p className={g.sub}>
          {(block
            ? [`${block.items.length} songs`, blockArtists(block, 4)]
            : [
                program.subtitle,
                runtime(program.seconds),
                facts?.rating,
                ...(facts?.categories ?? []),
              ]
          )
            .filter(Boolean)
            .join(' · ')}
        </p>
        {facts?.description ? <p className={g.about}>{facts.description}</p> : null}
        {live ? (
          <div className={g.bar} aria-hidden="true">
            <span
              className={s.progressFill}
              style={{ display: 'block', width: `${((now - start) / (end - start)) * 100}%` }}
            />
          </div>
        ) : null}

        <div className={g.actions}>
          {live && (liveId || channelQueue(programs, airing).length) ? (
            <button
              type="button"
              className={s.btnPrimary}
              onClick={() => void tuneIn(channel)}
              data-lead
              data-nav
            >
              <PlayIcon />
              Watch now
            </button>
          ) : null}
          {fromStart.length ? (
            <button
              type="button"
              className={s.btn}
              onClick={() => playItems(fromStart, 0, { startAt: 0, live: true })}
              data-nav
            >
              {block ? 'Play set' : 'From start'}
            </button>
          ) : null}
          {liveId && !over && !facts?.placeholder ? (
            <RecordButton key={`${liveId}:${start}`} liveId={liveId} program={program} />
          ) : null}
          {start > now ? (
            <RemindButton
              channel={channel}
              program={block ? block.items[0] : program}
              start={start}
            />
          ) : null}
          {!block && !liveId && program.href ? (
            <PlayerLink href={program.href} className={s.btn} data-nav>
              Details
            </PlayerLink>
          ) : null}
          <button
            type="button"
            className={s.btn}
            aria-pressed={favorite}
            onClick={() => onFavorite(channel)}
            data-nav
          >
            {favorite ? '★ Favorite channel' : '☆ Favorite channel'}
          </button>
          {onEditRule ? (
            <button type="button" className={s.btn} onClick={onEditRule} data-nav>
              Edit channel
            </button>
          ) : null}
          {onRemoveRule ? (
            <button type="button" className={s.btn} onClick={onRemoveRule} data-nav>
              Remove
            </button>
          ) : null}
        </div>
        <ViewersHere channel={channel} sessions={viewers} programs={programs} />
      </div>

      {block || later.length ? (
        <div className={g.next}>
          <h4 className={g.nextLabel}>{block ? 'In this set' : 'Up next'}</h4>
          <ol className={g.nextList}>
            {(block ? block.items : later).map((p) => (
              <li key={`${p.key}-${p.start}`}>
                {block ? (
                  <span
                    className={g.nextItem}
                    data-now={p.start <= now && p.end > now ? 'true' : undefined}
                  >
                    <span className={g.nextTime}>{clock(p.start)}</span>
                    <span className={g.nextTitle}>
                      {p.title}
                      {p.subtitle ? <span className={g.nextSub}> · {p.subtitle}</span> : null}
                    </span>
                  </span>
                ) : (
                  <button
                    type="button"
                    className={g.nextItem}
                    onClick={() => onPick({ channel, program: p })}
                    data-nav
                  >
                    <span className={g.nextTime}>{clock(p.start)}</span>
                    <span className={g.nextTitle}>
                      {p.title}
                      {p.subtitle ? <span className={g.nextSub}> · {p.subtitle}</span> : null}
                    </span>
                  </button>
                )}
              </li>
            ))}
          </ol>
        </div>
      ) : null}

      <button
        type="button"
        className={g.close}
        aria-label="Close the details"
        title="Close (Esc)"
        onClick={onClose}
        data-nav
      >
        <CloseIcon />
      </button>
    </section>
  );
}
