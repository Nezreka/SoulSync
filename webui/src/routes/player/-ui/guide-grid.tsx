/**
 * the guide's two views and its detail panel.
 *
 * grid: channels down, time across, a now line; music channels show half-hour
 * blocks instead of three-minute slivers. on now: one line per channel with
 * what is airing, how far in, and what's next. the panel above both shows the
 * picked program with its art, time left and the channel's next few, or a
 * music block's track list.
 */

import {
  Fragment,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent,
  type ReactNode,
} from 'react';

import type { Channel } from '../-lib/channels';
import type { GuideBlock, GuideProgram, LiveFacts } from '../-lib/schedule';

import { channelArt } from '../-lib/channels';
import { clock, runtime } from '../-lib/format';
import {
  BADGE_LABEL,
  BADGE_WORDS,
  categoryTone,
  liveBadges,
  stationText,
  type LiveBadge,
} from '../-lib/live-marks';
import { channelQueue } from '../-lib/play-items';
import { blockArtists, mergeIntoBlocks } from '../-lib/schedule';
import { useChannelViewers, ViewerFaces, ViewerPins, ViewersHere } from './channel-viewers';
import { PlayIcon } from './icons';
import { Art, PlayerLink, styles as s, useProgressive } from './kit';
import { CloseIcon } from './playback/icons';
import { useReminder } from './playback/reminders';
import { tuneIn } from './playback/tuner';
import { playItems } from './playback/use-player';

export interface Picked {
  channel: Channel;
  program: GuideProgram;
  block?: GuideBlock;
}

function StarButton({
  channel,
  on,
  onToggle,
}: {
  channel: Channel;
  on: boolean;
  onToggle: (channel: Channel) => void;
}) {
  return (
    <button
      type="button"
      className={s.starBtn}
      aria-pressed={on}
      aria-label={on ? `Remove ${channel.name} from favorites` : `Add ${channel.name} to favorites`}
      title={on ? 'Favorite' : 'Add to favorites'}
      onClick={(e) => {
        e.stopPropagation();
        onToggle(channel);
      }}
      data-nav
    >
      {on ? '★' : '☆'}
    </button>
  );
}

/** a live station's own logo (#2691), fitted whole: wide and transparent
 *  logos neither cropped nor stretched. a missing or broken one is the
 *  station's name in text, so the row stays recognizable */
function StationLogo({ channel }: { channel: Channel }) {
  const [broken, setBroken] = useState(false);
  const src = channel.logo && !broken ? channel.logo : null;
  return (
    <span className={s.stationLogo} data-text={src ? undefined : 'true'} aria-hidden="true">
      {src ? (
        <img src={src} alt="" loading="lazy" decoding="async" onError={() => setBroken(true)} />
      ) : (
        <span className={s.stationText}>{stationText(channel.name)}</span>
      )}
    </span>
  );
}

/** the feed's marks on an airing (#2693) */
export function LiveBadges({ badges }: { badges: LiveBadge[] }) {
  if (!badges.length) return null;
  return (
    <span className={s.liveBadges}>
      {badges.map((b) => (
        <span key={b} className={s.liveBadge} data-badge={b} title={BADGE_WORDS[b]}>
          {BADGE_LABEL[b]}
        </span>
      ))}
    </span>
  );
}

/** what a live airing's guide feed says, in full (#2692 #2693): every mark,
 *  the rating, the categories and the whole description */
function LiveDetailFacts({ facts, title }: { facts: LiveFacts; title: string }) {
  const badges = liveBadges(facts, title);
  if (!badges.length && !facts.rating && !facts.categories.length && !facts.description)
    return null;
  return (
    <div className={s.liveDetail}>
      {badges.length || facts.rating ? (
        <div className={s.liveDetailMarks}>
          <LiveBadges badges={badges} />
          {facts.rating ? <span className={s.liveRating}>{facts.rating}</span> : null}
          {facts.categories.length ? (
            <span className={s.liveCats}>{facts.categories.join(' · ')}</span>
          ) : null}
        </div>
      ) : facts.categories.length ? (
        <span className={s.liveCats}>{facts.categories.join(' · ')}</span>
      ) : null}
      {facts.description ? <p className={s.liveDesc}>{facts.description}</p> : null}
    </div>
  );
}

/** a channel's picture: four of its titles, tiled; a live station's logo */
function ChannelLogo({ channel }: { channel: Channel }) {
  if (channel.liveChannelId) return <StationLogo channel={channel} />;
  const art = channelArt(channel);
  return (
    <span
      className={s.guideLogo}
      data-count={art.length >= 4 ? 4 : art.length ? 1 : 0}
      aria-hidden="true"
    >
      {(art.length >= 4 ? art.slice(0, 4) : art.slice(0, 1)).map((src) => (
        <img
          key={src}
          src={src}
          alt=""
          loading="lazy"
          decoding="async"
          onError={(e) => (e.currentTarget.style.visibility = 'hidden')}
        />
      ))}
    </span>
  );
}

function ChannelCell({
  channel,
  favorite,
  onFavorite,
  viewers,
}: {
  channel: Channel;
  favorite: boolean;
  onFavorite: (channel: Channel) => void;
  viewers?: Parameters<typeof ViewerFaces>[0]['sessions'];
}) {
  return (
    <div className={s.guideChannel} role="rowheader">
      <button
        type="button"
        className={s.guideTune}
        title={`Watch ${channel.name} now`}
        aria-label={`Tune in to ${channel.numberLabel ?? channel.number ?? ''} ${channel.name}`}
        onClick={() => void tuneIn(channel)}
        data-nav
      >
        {/* its own column, right-aligned, so numbers read down the left edge (#2711) */}
        <span className={s.guideNum}>
          <span className={s.guideNumText}>{channel.numberLabel ?? channel.number}</span>
          <span className={s.guideTunePlay} aria-hidden="true">
            <PlayIcon />
          </span>
        </span>
        {/* every logo in the same box, so names line up with or without one (#2712) */}
        <span className={s.guideLogoBox}>
          <ChannelLogo channel={channel} />
        </span>
        <span className={s.guideChannelText}>
          <span className={s.guideChannelName} title={channel.name}>
            {channel.name}
          </span>
          {channel.blurb ? (
            <span className={s.guideChannelBlurb} title={channel.blurb}>
              {channel.blurb}
            </span>
          ) : null}
        </span>
      </button>
      <ViewerFaces sessions={viewers} />
      <StarButton channel={channel} on={favorite} onToggle={onFavorite} />
      {/* the column's edge: drag it wider or narrower (#2713) */}
      <span className={s.guideResizeEdge} data-guide-resize aria-hidden="true" />
    </div>
  );
}

/** the channel column's width: the default, and how far a drag can take it */
export const CHANNEL_COL_DEFAULT = 308;
export const CHANNEL_COL_MIN = 200;
export const CHANNEL_COL_MAX = 560;

/** the channel column's width for this profile on this device (#2713):
 *  null is the default */
function useChannelColumn(storageKey: string | undefined) {
  const [width, setWidthState] = useState<number | null>(() => {
    if (!storageKey) return null;
    try {
      const v = Number(window.localStorage.getItem(storageKey));
      return Number.isFinite(v) && v > 0 ? v : null;
    } catch {
      return null;
    }
  });
  const setWidth = (next: number | null) => {
    const clamped =
      next === null ? null : Math.round(Math.min(CHANNEL_COL_MAX, Math.max(CHANNEL_COL_MIN, next)));
    setWidthState(clamped);
    if (!storageKey) return;
    try {
      if (clamped === null) window.localStorage.removeItem(storageKey);
      else window.localStorage.setItem(storageKey, String(clamped));
    } catch {
      /* private mode: kept for the visit */
    }
  };
  return { width, setWidth };
}

export type GuideRowsView = 'channels' | 'favorites';

export function GuideGrid({
  groups,
  schedules,
  from,
  to,
  now,
  pxPerMinute,
  favorites,
  onFavorite,
  onPick,
  onPreview,
  label,
  previewKey,
  colors = false,
  rowsView,
  onRowsView,
  columnKey,
  layoutKey = '',
  open,
  detail,
}: {
  groups: { kind: string; label: string; channels: Channel[] }[];
  schedules: Map<string, GuideProgram[]>;
  from: number;
  to: number;
  now: number;
  pxPerMinute: number;
  favorites: ReadonlySet<string>;
  onFavorite: (channel: Channel) => void;
  /** `byKey`: picked with a keyboard or a remote, so focus goes along */
  onPick: (picked: Picked, at?: HTMLElement, byKey?: boolean) => void;
  /** a program the pointer or focus rests on: the panel above shows it */
  onPreview?: (picked: Picked) => void;
  label: string;
  /** the cell the preview above shows, marked so the two read together (#2692) */
  previewKey?: string;
  /** live airings coloured by their feed category (#2694) */
  colors?: boolean;
  /** every channel, or only the starred ones: the corner's two buttons (#2710) */
  rowsView?: GuideRowsView;
  onRowsView?: (view: GuideRowsView) => void;
  /** where this profile's channel column width is kept on this device (#2713) */
  columnKey?: string;
  /** what the rows are (a filter, a search): a new one starts the rows from the top */
  layoutKey?: string;
  /** the program that's open, and its panel, drawn under that channel's row (#3190).
   *  by its start: a live listing's key changes when the hours move on */
  open?: { channel: string; start: number } | null;
  detail?: ReactNode;
}) {
  const box = useRef<HTMLDivElement>(null);
  const stored = useChannelColumn(columnKey);
  const column = {
    width: stored.width,
    // a reset also drops what a drag set on the element directly
    setWidth: (next: number | null) => {
      if (next === null) box.current?.style.removeProperty('--g-chan-want');
      stored.setWidth(next);
    },
  };
  const dragging = useRef<{ x: number; w: number } | null>(null);
  const currentWidth = () =>
    column.width ??
    (box.current?.querySelector<HTMLElement>('[data-guide-corner]')?.offsetWidth ||
      CHANNEL_COL_DEFAULT);
  const startDrag = (e: PointerEvent<HTMLDivElement>) => {
    const target = e.target as HTMLElement;
    if (!target.closest('[data-guide-resize]') || e.button !== 0) return;
    e.preventDefault();
    dragging.current = { x: e.clientX, w: currentWidth() };
    e.currentTarget.setPointerCapture(e.pointerId);
    e.currentTarget.dataset.resizing = 'true';
  };
  // the drag moves the column itself (a CSS variable), not React: eighty
  // rows don't re-render on every pointer move. the width is kept on release
  const moveDrag = (e: PointerEvent<HTMLDivElement>) => {
    const d = dragging.current;
    if (!d) return;
    const w = Math.min(CHANNEL_COL_MAX, Math.max(CHANNEL_COL_MIN, d.w + e.clientX - d.x));
    e.currentTarget.style.setProperty('--g-chan-want', `${w}px`);
  };
  const endDrag = (e: PointerEvent<HTMLDivElement>) => {
    const d = dragging.current;
    if (!d) return;
    dragging.current = null;
    delete e.currentTarget.dataset.resizing;
    column.setWidth(d.w + e.clientX - d.x);
  };
  const resizeKeys = (e: KeyboardEvent<HTMLDivElement>) => {
    const step = e.shiftKey ? 48 : 16;
    if (e.key === 'ArrowLeft') column.setWidth(currentWidth() - step);
    else if (e.key === 'ArrowRight') column.setWidth(currentWidth() + step);
    else if (e.key === 'Home' || e.key === 'Enter') column.setWidth(null);
    else return;
    e.preventDefault();
  };
  // the hours shown fill the box: on a wide screen each minute gets wider
  // instead of the grid stopping short (never narrower than pxPerMinute)
  const [fit, setFit] = useState(pxPerMinute);
  const minutes = (to - from) / 60000;
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const measure = () => {
      const corner = el.querySelector<HTMLElement>('[data-guide-corner]');
      const lane = el.clientWidth - (corner?.offsetWidth ?? 0) - 2;
      setFit(Math.max(pxPerMinute, lane / minutes));
      // the open program's panel is as wide as the window onto the guide
      el.style.setProperty('--g-box', `${el.clientWidth}px`);
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
    // a wider channel column leaves the hours less room: measured again
  }, [pxPerMinute, minutes, column.width]);
  const viewers = useChannelViewers();
  const ppm = fit;
  const width = minutes * ppm;
  const x = (ms: number) => ((ms - from) / 60000) * ppm;
  const marks: number[] = [];
  for (let t = Math.ceil(from / 1_800_000) * 1_800_000; t < to; t += 1_800_000) marks.push(t);
  const nowVisible = now >= from && now < to;
  // scrolled past, the line of now would lie over the channels' names: a row is
  // its own layer, so no z-index gets the line between it and its first cell
  const nowAt = x(now);
  const lineBehind = () => {
    const el = box.current;
    if (el) el.toggleAttribute('data-now-behind', el.scrollLeft > nowAt);
  };
  useEffect(lineBehind, [nowAt]);

  // eighty channels of cells is a lot to mount at once on a TV: rows come in
  // a couple of dozen at a time, ahead of the scroll
  const totalRows = groups.reduce((n, g) => n + g.channels.length, 0);
  // starting over only when the rows are different ones (a filter, a
  // search): a star that adds or drops a row kept resetting this to the
  // first 24, and the guide jumped to the top (#2709)
  const rows = useProgressive(totalRows, `${layoutKey}|${groups.map((g) => g.kind).join('|')}`, 24);
  let budget = rows.count;
  const visibleGroups = [];
  for (const group of groups) {
    if (budget <= 0) break;
    visibleGroups.push({ ...group, channels: group.channels.slice(0, budget) });
    budget -= group.channels.length;
  }

  return (
    <div
      ref={box}
      className={s.guide}
      role="grid"
      onScroll={lineBehind}
      aria-label={label}
      style={
        column.width ? ({ '--g-chan-want': `${column.width}px` } as React.CSSProperties) : undefined
      }
      onPointerDown={startDrag}
      onPointerMove={moveDrag}
      onPointerUp={endDrag}
      onPointerCancel={endDrag}
      onDoubleClick={(e) => {
        if ((e.target as HTMLElement).closest('[data-guide-resize]')) column.setWidth(null);
      }}
    >
      <div className={s.guideCanvas} style={{ width: `calc(var(--g-chan) + ${width}px)` }}>
        <div className={s.guideTimes} role="row">
          <div className={s.guideCorner} data-guide-corner>
            {onRowsView ? (
              <div className={s.guideRowsSwitch} role="group" aria-label="Rows">
                <button
                  type="button"
                  aria-pressed={rowsView !== 'favorites'}
                  onClick={() => onRowsView('channels')}
                  data-nav
                >
                  Channels
                </button>
                <button
                  type="button"
                  aria-pressed={rowsView === 'favorites'}
                  onClick={() => onRowsView('favorites')}
                  data-nav
                >
                  <span aria-hidden="true">★</span> Favorites
                </button>
              </div>
            ) : null}
            <div
              className={s.guideResizeEdge}
              data-guide-resize
              role="separator"
              aria-orientation="vertical"
              aria-label="Channel column width: arrow keys resize, Home resets"
              aria-valuemin={CHANNEL_COL_MIN}
              aria-valuemax={CHANNEL_COL_MAX}
              aria-valuenow={column.width ?? CHANNEL_COL_DEFAULT}
              title="Drag to resize · double-click to reset"
              tabIndex={0}
              onKeyDown={resizeKeys}
            />
          </div>
          <div className={s.guideLane} style={{ width }}>
            {marks.map((t) => (
              <div key={t} className={s.guideTime} style={{ left: x(t) }} role="columnheader">
                {clock(t)}
              </div>
            ))}
            {nowVisible ? (
              <div
                className={s.guideNowPill}
                style={{ left: x(now) }}
                aria-label={`Current time ${clock(now)}`}
              >
                {clock(now)}
              </div>
            ) : null}
          </div>
        </div>
        {marks.map((t) => (
          <div
            key={`line-${t}`}
            className={s.guideGridLine}
            style={{ left: `calc(var(--g-chan) + ${x(t)}px)` }}
            aria-hidden="true"
          />
        ))}
        {visibleGroups.map((group) => (
          <div key={group.kind} role="rowgroup" aria-label={group.label}>
            <div className={s.guideGroup}>{group.label}</div>
            {group.channels.map((channel) => {
              const programs = schedules.get(channel.id) ?? [];
              const cells: {
                key: string;
                start: number;
                end: number;
                picked: Picked;
                title: string;
                sub: string;
                premiere?: boolean;
                live?: LiveFacts;
              }[] = channel.music
                ? mergeIntoBlocks(programs).map((block) => ({
                    key: `${block.start}`,
                    start: block.start,
                    end: block.end,
                    picked: { channel, program: block.items[0], block },
                    // the channel's name is on the left: the cell says who's on
                    title: blockArtists(block, 2),
                    sub: `${block.items.length} songs`,
                  }))
                : programs.map((p) => ({
                    key: `${p.key}-${p.start}`,
                    start: p.start,
                    end: p.end,
                    picked: { channel, program: p },
                    title: p.title,
                    sub: p.subtitle ?? '',
                    premiere: p.premiere,
                    live: p.live,
                  }));
              const openHere = open?.channel === channel.id;
              return (
                <Fragment key={channel.id}>
                  <div className={s.guideRow} role="row">
                    <ChannelCell
                      channel={channel}
                      favorite={favorites.has(channel.id)}
                      onFavorite={onFavorite}
                      viewers={viewers.get(channel.id)}
                    />
                    <div className={s.guideLane} style={{ width }}>
                      {channel.music ? null : (
                        <ViewerPins
                          sessions={viewers.get(channel.id)}
                          programs={programs}
                          x={x}
                          width={width}
                        />
                      )}
                      {cells.map((cell) => {
                        const left = Math.max(0, x(cell.start));
                        const right = Math.min(width, x(cell.end));
                        if (right <= left) return null;
                        const clippedLeft = cell.start < from;
                        const live = cell.start <= now && cell.end > now;
                        const visibleW = Math.max(1, right - left);
                        // Progress bar tracks the visible slice so it terminates at the exact NOW needle
                        const done = live
                          ? Math.max(0, Math.min(1, (x(now) - left) / visibleW))
                          : 0;
                        const timeText = clippedLeft
                          ? `Started ${clock(cell.start)}`
                          : clock(cell.start);
                        const badges = liveBadges(cell.live, cell.title);
                        const tone =
                          colors && cell.live && !cell.live.placeholder
                            ? categoryTone(cell.live.categories)
                            : undefined;
                        const marks = badges.map((b) => BADGE_LABEL[b]).join(' ');
                        return (
                          <button
                            key={cell.key}
                            type="button"
                            role="gridcell"
                            className={s.guideProgram}
                            data-now={live ? 'true' : undefined}
                            data-past={cell.end <= now ? 'true' : undefined}
                            data-premiere={cell.premiere ? 'true' : undefined}
                            data-clipped-left={clippedLeft ? 'true' : undefined}
                            data-tone={tone}
                            data-previewed={previewKey === cell.key ? 'true' : undefined}
                            aria-expanded={openHere && open.start === cell.start}
                            style={{ left: left + 2, width: Math.max(8, right - left - 4) }}
                            title={`${cell.premiere ? 'New: ' : ''}${marks ? `${marks} · ` : ''}${cell.title}${cell.sub ? ` · ${cell.sub}` : ''}${tone ? ` · ${cell.live?.categories[0] ?? ''}` : ''}\n${clock(cell.start)} – ${clock(cell.end)}`}
                            onClick={(e) => onPick(cell.picked, e.currentTarget, e.detail === 0)}
                            onMouseEnter={() => onPreview?.(cell.picked)}
                            onFocus={() => onPreview?.(cell.picked)}
                            data-nav
                          >
                            <span className={s.guideProgramTitle}>
                              {clippedLeft ? (
                                <span className={s.guideClipped} aria-hidden="true">
                                  ◀
                                </span>
                              ) : null}
                              {cell.premiere ? <span className={s.guideNew}>New</span> : null}
                              {right - left > 90 ? <LiveBadges badges={badges} /> : null}
                              {cell.title}
                            </span>
                            {right - left > 110 ? (
                              <span className={s.guideProgramSub}>
                                {cell.sub ? `${cell.sub} · ` : ''}
                                {timeText}
                              </span>
                            ) : null}
                            {live ? (
                              <span className={s.guideLive} style={{ width: `${done * 100}%` }} />
                            ) : null}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                  {openHere && detail ? (
                    <div role="row">
                      <div role="gridcell">{detail}</div>
                    </div>
                  ) : null}
                </Fragment>
              );
            })}
          </div>
        ))}
        {rows.count < totalRows ? (
          <div ref={rows.sentinel} className={s.gridMore} aria-hidden="true" />
        ) : null}
        {nowVisible ? (
          <div
            className={s.guideNow}
            style={{ left: `calc(var(--g-chan) + ${x(now)}px)` }}
            aria-hidden="true"
          />
        ) : null}
      </div>
    </div>
  );
}

/** what's on now, one line per channel */
export function OnNow({
  channels,
  schedules,
  now,
  favorites,
  onFavorite,
  onPick,
}: {
  channels: Channel[];
  schedules: Map<string, GuideProgram[]>;
  now: number;
  favorites: ReadonlySet<string>;
  onFavorite: (channel: Channel) => void;
  onPick: (picked: Picked, at?: HTMLElement) => void;
}) {
  return (
    <div className={s.onNow} role="list" aria-label="On now">
      {channels.map((channel) => {
        const programs = schedules.get(channel.id) ?? [];
        const index = programs.findIndex((p) => p.start <= now && p.end > now);
        if (index < 0) return null;
        const current = programs[index];
        const next = programs[index + 1];
        const block = channel.music
          ? mergeIntoBlocks(programs).find((b) => b.start <= now && b.end > now)
          : undefined;
        const done = (now - current.start) / (current.end - current.start);
        return (
          <div key={channel.id} className={s.onNowRow} role="listitem">
            <button
              type="button"
              className={s.onNowMain}
              onClick={(e) => onPick({ channel, program: current, block }, e.currentTarget)}
              data-nav
            >
              <span className={s.guideNum}>{channel.number}</span>
              <span className={s.onNowArt}>
                <Art src={current.art} alt={current.title} />
              </span>
              <span className={s.onNowText}>
                <span className={s.onNowChannel}>{channel.name}</span>
                <span className={s.onNowTitle}>{current.title}</span>
                <span className={s.rowSub}>
                  {[current.subtitle, `${runtime((current.end - now) / 1000)} left`]
                    .filter(Boolean)
                    .join(' · ')}
                </span>
                <span className={s.onNowBar}>
                  <span className={s.progressFill} style={{ width: `${done * 100}%` }} />
                </span>
              </span>
              {next ? (
                <span className={s.onNowNext}>
                  <span className={s.ratingLabel}>Next · {clock(next.start)}</span>
                  <span className={s.onNowNextTitle}>{next.title}</span>
                </span>
              ) : null}
            </button>
            <button
              type="button"
              className={s.onNowTune}
              aria-label={`Watch ${channel.name} now`}
              title="Watch now"
              onClick={() => void tuneIn(channel)}
              data-nav
            >
              <PlayIcon />
            </button>
            <StarButton channel={channel} on={favorites.has(channel.id)} onToggle={onFavorite} />
          </div>
        );
      })}
    </div>
  );
}

/** remind me when this starts: kept for the profile, rung on whichever screen is open */
export function RemindButton({
  channel,
  program,
  start,
}: {
  channel: Channel;
  program: GuideProgram;
  start: number;
}) {
  const { on, toggle } = useReminder(channel.id, Math.round(start / 1000));
  return (
    <button
      type="button"
      className={s.btn}
      aria-pressed={on}
      onClick={() =>
        void toggle(
          { key: program.key, title: program.title, subtitle: program.subtitle },
          channel.name,
        )
      }
      data-nav
    >
      {on ? 'Reminder set' : 'Remind me'}
    </button>
  );
}

/** the picked program, its art, how far in, and what comes after */
export function GuideDetail({
  picked,
  schedules,
  now,
  favorite,
  onFavorite,
  onRemoveRule,
  onEditRule,
  onClose,
}: {
  picked: Picked;
  schedules: Map<string, GuideProgram[]>;
  now: number;
  favorite: boolean;
  onFavorite: (channel: Channel) => void;
  onRemoveRule?: () => void;
  /** a channel someone made: change what's on it */
  onEditRule?: () => void;
  onClose: () => void;
}) {
  const { channel, program, block } = picked;
  const start = block?.start ?? program.start;
  const end = block?.end ?? program.end;
  const live = start <= now && end > now;
  const later = (schedules.get(channel.id) ?? []).filter((p) => p.start >= end).slice(0, 3);
  const airing = block?.items.find((p) => p.start <= now && p.end > now) ?? program;
  const channelPrograms = schedules.get(channel.id) ?? [];
  // live: what's airing and the channel after it; from the start: this program (or set) and on
  const liveQueue = channelQueue(channelPrograms, airing);
  const startQueue = channelQueue(channelPrograms, block ? block.items[0] : program);
  const viewers = useChannelViewers().get(channel.id);

  const artSrc = (block ? airing : program).art;
  const elapsedMin = live ? Math.max(1, Math.round((now - start) / 60000)) : 0;
  const remainMin = live ? Math.max(1, Math.round((end - now) / 60000)) : 0;
  const pct = live ? Math.min(100, Math.max(0, ((now - start) / (end - start)) * 100)) : 0;

  return (
    <section
      aria-label="Program"
      style={{
        position: 'relative',
        width: 'min(640px, 94vw)',
        borderRadius: 20,
        overflow: 'hidden',
        background: '#121420',
        border: '1px solid rgba(255,255,255,0.12)',
        boxShadow: '0 32px 84px rgba(0,0,0,0.72), 0 0 0 1px rgba(255,255,255,0.04) inset',
        color: '#f8fafc',
      }}
    >
      {/* Cinema Backdrop Hero */}
      <div
        style={{
          position: 'relative',
          padding: '22px 24px 20px',
          overflow: 'hidden',
          background: 'linear-gradient(135deg, #1b1e32 0%, #10121d 100%)',
        }}
      >
        {artSrc ? (
          <div
            aria-hidden="true"
            style={{
              position: 'absolute',
              inset: -24,
              backgroundImage: `url("${artSrc}")`,
              backgroundSize: 'cover',
              backgroundPosition: 'center',
              filter: 'blur(26px) saturate(1.25)',
              opacity: 0.34,
              transform: 'scale(1.08)',
            }}
          />
        ) : null}
        <div
          aria-hidden="true"
          style={{
            position: 'absolute',
            inset: 0,
            background:
              'linear-gradient(180deg, rgba(14,16,26,0.45) 0%, rgba(18,20,32,0.88) 72%, #121420 100%)',
          }}
        />

        <button
          type="button"
          aria-label="Close"
          title="Close (Esc)"
          onClick={onClose}
          data-nav
          style={{
            position: 'absolute',
            top: 14,
            right: 14,
            zIndex: 3,
            width: 34,
            height: 34,
            borderRadius: '50%',
            border: '1px solid rgba(255,255,255,0.18)',
            background: 'rgba(0,0,0,0.52)',
            backdropFilter: 'blur(10px)',
            color: '#fff',
            display: 'grid',
            placeItems: 'center',
            cursor: 'pointer',
          }}
        >
          <CloseIcon />
        </button>

        <div
          style={{
            position: 'relative',
            zIndex: 2,
            display: 'flex',
            gap: 18,
            alignItems: 'center',
          }}
        >
          {/* Poster / Art Frame */}
          <div
            style={{
              width: 102,
              aspectRatio: block ? '1 / 1' : '2 / 3',
              borderRadius: 12,
              overflow: 'hidden',
              flexShrink: 0,
              background: 'rgba(255,255,255,0.06)',
              border: '1px solid rgba(255,255,255,0.16)',
              boxShadow: '0 14px 36px rgba(0,0,0,0.55)',
            }}
          >
            <Art src={artSrc} alt={program.title} />
          </div>

          {/* Info & Live Progress */}
          <div
            style={{
              flex: 1,
              minWidth: 0,
              paddingRight: 28,
              display: 'flex',
              flexDirection: 'column',
              gap: 8,
            }}
          >
            <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
              <span
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 6,
                  padding: '3px 9px',
                  borderRadius: 999,
                  background: 'rgba(255,255,255,0.1)',
                  border: '1px solid rgba(255,255,255,0.14)',
                  fontSize: 11,
                  fontWeight: 700,
                  letterSpacing: '0.05em',
                  textTransform: 'uppercase',
                  color: '#e2e8f0',
                }}
              >
                {channel.number} · {channel.name}
              </span>
              {live ? (
                <span
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 5,
                    padding: '3px 9px',
                    borderRadius: 999,
                    background: 'rgba(239,68,68,0.18)',
                    border: '1px solid rgba(239,68,68,0.45)',
                    color: '#fca5a5',
                    fontSize: 10.5,
                    fontWeight: 800,
                    letterSpacing: '0.06em',
                  }}
                >
                  <span
                    style={{
                      width: 6,
                      height: 6,
                      borderRadius: '50%',
                      background: '#ef4444',
                      boxShadow: '0 0 8px #ef4444',
                    }}
                  />
                  ON NOW
                </span>
              ) : null}
              <span style={{ fontSize: 12, color: 'rgba(255,255,255,0.62)', fontWeight: 500 }}>
                {clock(start)} – {clock(end)}
              </span>
            </div>

            <div
              style={{
                fontSize: 22,
                fontWeight: 800,
                lineHeight: 1.18,
                letterSpacing: '-0.02em',
                display: 'flex',
                alignItems: 'center',
                gap: 8,
                flexWrap: 'wrap',
              }}
            >
              {program.premiere ? <span className={s.guideNew}>New</span> : null}
              <span>{block ? `${channel.name} mix` : program.title}</span>
            </div>

            <div style={{ fontSize: 13.5, color: 'rgba(255,255,255,0.74)' }}>
              {block
                ? `${block.items.length} songs · ${blockArtists(block, 4)}`
                : [program.subtitle, runtime(program.seconds)].filter(Boolean).join(' · ')}
            </div>

            {!block && program.live ? (
              <LiveDetailFacts facts={program.live} title={program.title} />
            ) : null}

            {live ? (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 5, marginTop: 2 }}>
                <div
                  style={{
                    height: 4,
                    borderRadius: 999,
                    background: 'rgba(255,255,255,0.14)',
                    overflow: 'hidden',
                  }}
                >
                  <div
                    style={{
                      width: `${pct}%`,
                      height: '100%',
                      borderRadius: 999,
                      background: 'linear-gradient(90deg, var(--accent, #6366f1), #a5b4fc)',
                    }}
                  />
                </div>
                <div
                  style={{
                    display: 'flex',
                    justifyContent: 'space-between',
                    fontSize: 11,
                    color: 'rgba(255,255,255,0.52)',
                    fontWeight: 600,
                  }}
                >
                  <span>{elapsedMin}m in</span>
                  <span>{remainMin}m left</span>
                </div>
              </div>
            ) : null}
          </div>
        </div>
      </div>

      {/* Single-Row Balanced Action Bar */}
      <div
        style={{
          padding: '4px 24px 18px',
          display: 'flex',
          flexWrap: 'wrap',
          alignItems: 'center',
          gap: 8,
        }}
      >
        {live && liveQueue.length ? (
          <button
            type="button"
            data-nav
            onClick={() => {
              tuneIn(channel);
              onClose();
            }}
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 7,
              height: 38,
              padding: '0 18px',
              borderRadius: 999,
              border: 'none',
              background: '#fff',
              color: '#090a0f',
              fontSize: 13.5,
              fontWeight: 700,
              cursor: 'pointer',
            }}
          >
            <span>▶</span>
            <span>Join live</span>
          </button>
        ) : null}

        {startQueue.length ? (
          <button
            type="button"
            data-nav
            onClick={() => {
              playItems(startQueue, 0, { startAt: 0, live: true });
              onClose();
            }}
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 7,
              height: 38,
              padding: '0 16px',
              borderRadius: 999,
              border: live ? '1px solid rgba(255,255,255,0.16)' : 'none',
              background: live ? 'rgba(255,255,255,0.08)' : '#fff',
              color: live ? '#f8fafc' : '#090a0f',
              fontSize: 13,
              fontWeight: 700,
              cursor: 'pointer',
            }}
          >
            <span>{block ? '▶' : '↺'}</span>
            <span>{block ? 'Play set' : 'From start'}</span>
          </button>
        ) : null}

        {!block && program.href ? (
          <PlayerLink
            href={program.href}
            data-nav
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              height: 38,
              padding: '0 15px',
              borderRadius: 999,
              border: '1px solid rgba(255,255,255,0.14)',
              background: 'rgba(255,255,255,0.05)',
              color: '#e2e8f0',
              fontSize: 13,
              fontWeight: 600,
              textDecoration: 'none',
            }}
          >
            Details
          </PlayerLink>
        ) : null}

        <button
          type="button"
          aria-pressed={favorite}
          aria-label={
            favorite ? `Remove ${channel.name} from favorites` : `Add ${channel.name} to favorites`
          }
          title={favorite ? 'Favorite channel' : 'Favorite channel'}
          onClick={() => onFavorite(channel)}
          data-nav
          style={{
            width: 38,
            height: 38,
            borderRadius: '50%',
            border: favorite
              ? '1px solid rgba(251,191,36,0.5)'
              : '1px solid rgba(255,255,255,0.14)',
            background: favorite ? 'rgba(251,191,36,0.16)' : 'rgba(255,255,255,0.05)',
            color: favorite ? '#fbbf24' : 'rgba(255,255,255,0.75)',
            fontSize: 16,
            display: 'grid',
            placeItems: 'center',
            cursor: 'pointer',
          }}
        >
          {favorite ? '★' : '☆'}
        </button>

        {start > now ? (
          <RemindButton
            channel={channel}
            program={block ? block.items[0] : program}
            start={start}
          />
        ) : null}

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

      <ViewersHere
        channel={channel}
        sessions={viewers}
        programs={channelPrograms}
        onDone={onClose}
      />

      {/* Up Next / In This Set Timeline */}
      {block || later.length > 0 ? (
        <div
          style={{
            padding: '14px 24px 20px',
            borderTop: '1px solid rgba(255,255,255,0.08)',
            background: 'rgba(0,0,0,0.22)',
          }}
        >
          <div
            style={{
              fontSize: 11,
              fontWeight: 700,
              letterSpacing: '0.08em',
              textTransform: 'uppercase',
              color: 'rgba(255,255,255,0.48)',
              marginBottom: 10,
            }}
          >
            {block ? 'In this set' : `Up next on ${channel.name}`}
          </div>
          <ol
            style={{
              listStyle: 'none',
              margin: 0,
              padding: 0,
              display: 'flex',
              flexDirection: 'column',
              gap: 6,
            }}
          >
            {(block ? block.items : later).map((t) => {
              const isNow = block && t.start <= now && t.end > now;
              return (
                <li
                  key={`${t.key}-${t.start}`}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 12,
                    padding: '7px 10px',
                    borderRadius: 10,
                    background: isNow ? 'rgba(99,102,241,0.16)' : 'rgba(255,255,255,0.03)',
                    border: isNow
                      ? '1px solid rgba(129,140,248,0.38)'
                      : '1px solid rgba(255,255,255,0.05)',
                  }}
                >
                  <span
                    style={{
                      fontSize: 11.5,
                      fontWeight: 700,
                      color: isNow ? '#a5b4fc' : 'rgba(255,255,255,0.55)',
                      fontVariantNumeric: 'tabular-nums',
                      minWidth: 62,
                    }}
                  >
                    {clock(t.start)}
                  </span>
                  <span
                    style={{
                      flex: 1,
                      minWidth: 0,
                      fontSize: 13.5,
                      fontWeight: 600,
                      color: '#f1f5f9',
                      whiteSpace: 'nowrap',
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                    }}
                  >
                    {t.title}
                    {t.subtitle ? (
                      <span style={{ color: 'rgba(255,255,255,0.55)', fontWeight: 400 }}>
                        {' '}
                        · {t.subtitle}
                      </span>
                    ) : null}
                  </span>
                </li>
              );
            })}
          </ol>
        </div>
      ) : null}
    </section>
  );
}
