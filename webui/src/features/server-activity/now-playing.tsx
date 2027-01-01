/**
 * Now playing: the server pulse, then one card per stream. A card opens to
 * the file against what is sent, why it is converted, and the transcoder,
 * connection, player and session facts, with Stop and (Jellyfin) Send
 * message.
 */

import type { FormEvent, KeyboardEvent } from 'react';

import { memo, useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type {
  ActivityPayload,
  BandwidthSeries,
  Pulse,
  Session,
} from '@/shell/server-activity-types';

import { t as i18nT } from '@/i18n';
import { appURL } from '@/platform/url-base';

import { imageSrc, sendMessage, stopStream } from './api';
import {
  METHOD_LABEL,
  clock,
  connectionNote,
  deviceLabel,
  duration,
  gameFrameLine,
  gameRate,
  gameSendLine,
  isBookKind,
  mbps,
  mbpsNumber,
  pausedPhrase,
  qualityBadges,
  sessionSubtitle,
  splitReason,
  streamsMix,
  timeOfDay,
  transcoderEngine,
  transcoderLine,
  transcoderMix,
  whereLabel,
  SERVER_LOGOS,
  serverWord,
} from './format';
import { ChevronDown, MessageIcon, OpenIcon, QuietIcon, ServerIcon, StopIcon } from './icons';
import { linkLabel, openLink } from './links';
import { useGlide, usePresence } from './live';
import n from './now-playing.module.css';
import {
  Avatar,
  Badge,
  Button,
  EmptyState,
  ErrorState,
  Fact,
  MethodBadge,
  Poster,
  Skel,
  cx,
  useDrawn,
} from './ui';

// ── the pulse strip ──

/** the blurred backdrop behind a card never needs more than this */
const BACKDROP_WIDTH = 480;
export function PulseStrip({
  pulse,
  bandwidth,
  at,
}: {
  pulse: Pulse;
  bandwidth: BandwidthSeries;
  at: number;
}) {
  const { t } = useTranslation();
  const cap = pulse.upload_cap_kbps;
  const capShare = cap ? pulse.remote_bandwidth_kbps / cap : 0;
  return (
    <section
      className={n.pulse}
      aria-label={t('serverActivity.nowPlaying.pulse.region', {
        defaultValue: 'Server right now',
      })}
    >
      <div className={n.pulseGrid}>
        <div className={n.pulseCell}>
          <div className={n.pulseKey}>
            {t('serverActivity.nowPlaying.pulse.streams', { defaultValue: 'Streams' })}
          </div>
          <div className={n.pulseValue}>{pulse.streams}</div>
          <div className={n.pulseSub}>
            {streamsMix(pulse)
              .split(' · ')
              .map((bit) => (
                <span key={bit}>{bit}</span>
              ))}
          </div>
        </div>
        <div className={n.pulseCell}>
          <div className={n.pulseKey}>
            {t('serverActivity.nowPlaying.pulse.bandwidth', { defaultValue: 'Bandwidth' })}
          </div>
          <div className={n.pulseValue}>
            {mbpsNumber(pulse.total_bandwidth_kbps)}
            <small>Mbps</small>
          </div>
          <div className={n.pulseSub}>
            {cap
              ? t('serverActivity.nowPlaying.pulse.remoteOfUpload', {
                  defaultValue: '{{remote}} remote of {{upload}} upload',
                  remote: mbpsNumber(pulse.remote_bandwidth_kbps),
                  upload: mbps(cap),
                })
              : t('serverActivity.nowPlaying.pulse.remoteAndHome', {
                  defaultValue: '{{remote}} remote, {{home}} home',
                  remote: mbpsNumber(pulse.remote_bandwidth_kbps),
                  home: mbpsNumber(pulse.local_bandwidth_kbps),
                })}
          </div>
          {cap ? (
            <div
              className={n.cap}
              role="meter"
              aria-label={t('serverActivity.nowPlaying.pulse.uploadMeter', {
                defaultValue: 'Remote bandwidth against your upload',
              })}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={Math.round(capShare * 100)}
              data-level={capShare >= 1 ? 'over' : capShare >= 0.8 ? 'high' : undefined}
            >
              <i style={{ transform: `scaleX(${Math.min(1, capShare)})` }} />
            </div>
          ) : null}
        </div>
        <div className={n.pulseCell}>
          <div className={n.pulseKey}>
            {t('serverActivity.nowPlaying.pulse.transcoder', { defaultValue: 'Transcoder' })}
          </div>
          <div className={n.pulseValue}>
            {pulse.transcoders.running}
            <small>
              {t('serverActivity.nowPlaying.pulse.running', { defaultValue: 'running' })}
            </small>
          </div>
          <div className={n.pulseSub}>
            {pulse.transcoders.running ? <span>{transcoderMix(pulse)}</span> : null}
            {pulse.cpu ? (
              <span>
                {t('serverActivity.nowPlaying.pulse.cpu', {
                  defaultValue: 'CPU {{pct}}%',
                  pct: Math.round(pulse.cpu.host_pct),
                })}
              </span>
            ) : null}
            {!pulse.transcoders.running && !pulse.cpu ? (
              <span>
                {t('serverActivity.nowPlaying.pulse.noneRunning', { defaultValue: 'None running' })}
              </span>
            ) : null}
          </div>
          {pulse.cpu ? (
            <div
              className={n.cap}
              role="meter"
              aria-label={t('serverActivity.nowPlaying.pulse.cpuMeter', {
                defaultValue: 'Server CPU',
              })}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={Math.round(pulse.cpu.host_pct)}
              data-level={
                pulse.cpu.host_pct >= 90 ? 'over' : pulse.cpu.host_pct >= 75 ? 'high' : undefined
              }
            >
              <i style={{ transform: `scaleX(${Math.min(100, pulse.cpu.host_pct) / 100})` }} />
            </div>
          ) : null}
        </div>
      </div>
      <Sparkline series={bandwidth} at={at} />
    </section>
  );
}

const SPARK_W = 400;
const SPARK_H = 38;
/** a gap longer than this breaks the line: no poll ran then */
const GAP_S = 30;

export function sparkPaths(series: BandwidthSeries, at: number) {
  const span = series.window_s || 600;
  const start = at - span;
  const points = series.points.filter((p) => p.t >= start - 5).sort((a, b) => a.t - b.t);
  const top = Math.max(series.peak_kbps, ...points.map((p) => p.total_kbps), 1000) * 1.15;
  const x = (t: number) => Math.max(0, Math.min(SPARK_W, ((t - start) / span) * SPARK_W));
  const y = (kbps: number) => SPARK_H - 3 - (kbps / top) * (SPARK_H - 7);
  const runs: (typeof points)[] = [];
  for (const p of points) {
    const run = runs[runs.length - 1];
    if (run && p.t - run[run.length - 1].t <= GAP_S) run.push(p);
    else runs.push([p]);
  }
  // one sample is still a line: hold it back to the previous poll
  for (const run of runs) if (run.length === 1) run.unshift({ ...run[0], t: run[0].t - 3 });
  const line = (key: 'total_kbps' | 'remote_kbps') =>
    runs
      .map((run) =>
        run.map((p, i) => `${i ? 'L' : 'M'}${x(p.t).toFixed(1)} ${y(p[key]).toFixed(1)}`).join(' '),
      )
      .join(' ');
  const area = runs
    .map((run) => {
      const first = x(run[0].t).toFixed(1);
      const last = x(run[run.length - 1].t).toFixed(1);
      const path = run.map((p) => `L${x(p.t).toFixed(1)} ${y(p.total_kbps).toFixed(1)}`).join(' ');
      return `M${first} ${SPARK_H} ${path} L${last} ${SPARK_H} Z`;
    })
    .join(' ');
  const end = points[points.length - 1];
  return {
    total: line('total_kbps'),
    remote: line('remote_kbps'),
    area,
    end: end ? { x: x(end.t), y: y(end.total_kbps) } : null,
  };
}

function Sparkline({ series, at }: { series: BandwidthSeries; at: number }) {
  const { t } = useTranslation();
  const gradient = useId().replace(/:/g, '');
  const sparse = series.points.length < 3;
  const paths = sparkPaths(sparse ? { ...series, points: [] } : series, at);
  const minutes = Math.round((series.window_s || 600) / 60);
  const peak = mbps(series.peak_kbps);
  return (
    <div className={n.spark}>
      <div className={n.sparkHead}>
        <span>
          {t('serverActivity.nowPlaying.spark.title', {
            defaultValue: 'Bandwidth, last {{minutes}} minutes',
            minutes,
          })}
        </span>
        <span>
          {t('serverActivity.nowPlaying.spark.peak', { defaultValue: 'peak {{peak}}', peak })}
        </span>
      </div>
      <div className={n.sparkBox}>
        {sparse ? (
          <span className={n.sparkWait}>
            {t('serverActivity.nowPlaying.spark.drawing', {
              defaultValue: 'Drawing as the minutes pass',
            })}
          </span>
        ) : null}
        <svg
          viewBox={`0 0 ${SPARK_W} ${SPARK_H}`}
          preserveAspectRatio="none"
          role="img"
          aria-label={t('serverActivity.nowPlaying.spark.aria', {
            defaultValue: 'Bandwidth over the last {{minutes}} minutes, peak {{peak}}',
            minutes,
            peak,
          })}
        >
          <defs>
            <linearGradient id={gradient} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0" style={{ stopColor: 'var(--accent)', stopOpacity: 0.32 }} />
              <stop offset="1" style={{ stopColor: 'var(--accent)', stopOpacity: 0 }} />
            </linearGradient>
          </defs>
          <path d={paths.area} fill={`url(#${gradient})`} />
          <path className={n.sparkRemote} d={paths.remote} vectorEffect="non-scaling-stroke" />
          <path className={n.sparkLine} d={paths.total} vectorEffect="non-scaling-stroke" />
        </svg>
        {paths.end ? (
          <span
            className={n.sparkNow}
            style={{
              left: `${(paths.end.x / SPARK_W) * 100}%`,
              top: `${(paths.end.y / SPARK_H) * 100}%`,
            }}
            aria-hidden="true"
          />
        ) : null}
      </div>
    </div>
  );
}

// ── one stream ──

const STATE_LABEL: Record<Session['state'], string> = {
  get playing() {
    return i18nT('serverActivity.nowPlaying.state.playing', { defaultValue: 'Playing' });
  },
  get paused() {
    return i18nT('serverActivity.nowPlaying.state.paused', { defaultValue: 'Paused' });
  },
  get buffering() {
    return i18nT('serverActivity.nowPlaying.state.buffering', { defaultValue: 'Buffering' });
  },
  get waiting() {
    return i18nT('serverActivity.nowPlaying.state.waiting', {
      defaultValue: 'Waiting for viewer',
    });
  },
};

type Mode = null | 'stop' | 'message';

export const StreamCard = memo(function StreamCard({
  session,
  receivedAt,
  now,
  multiServer,
  open,
  leaving,
  presets,
  onToggle,
  onControlled,
  onNavigate,
}: {
  session: Session;
  receivedAt: number;
  now: number;
  multiServer: boolean;
  open: boolean;
  leaving?: boolean;
  presets: string[];
  onToggle: (id: string) => void;
  onControlled: () => void;
  onNavigate: () => void;
}) {
  const { t } = useTranslation();
  const s = session;
  const detailId = useId();
  const [mode, setMode] = useState<Mode>(null);
  const live = useGlide(s, receivedAt, now);
  const book = isBookKind(s.kind) ? s.book?.progress : null;
  const art = imageSrc(s.backdrop, s.art || s.thumb, BACKDROP_WIDTH);
  const badges = qualityBadges(s);
  const device = deviceLabel(s.player);
  // a game's player connects to the game host, not here: no place to say
  const where = s.game ? '' : whereLabel(s.connection.remote, s.connection.location);
  const drawn = useDrawn(open);
  useEffect(() => {
    if (!open) setMode(null);
  }, [open]);

  const pct = s.duration_ms ? (live / s.duration_ms) * 100 : s.progress_pct;
  const bufferEnd =
    s.transcoder?.buffered_s != null && s.duration_ms
      ? Math.min(100, ((s.offset_ms + s.transcoder.buffered_s * 1000) / s.duration_ms) * 100)
      : null;
  const elapsed = live - s.offset_ms;

  return (
    <article
      className={n.card}
      data-state={s.state}
      data-open={open || undefined}
      data-leaving={leaving || undefined}
      aria-label={t('serverActivity.nowPlaying.card.aria', {
        defaultValue: '{{title}}, {{state}} for {{user}}',
        title: s.title,
        state: STATE_LABEL[s.state].toLowerCase(),
        user: s.user,
      })}
    >
      {art ? (
        <div className={n.art} style={{ backgroundImage: `url("${art}")` }} aria-hidden="true" />
      ) : null}
      <div className={n.scrim} aria-hidden="true" />
      <div className={n.inner}>
        <button
          type="button"
          className={n.head}
          aria-expanded={open}
          aria-controls={detailId}
          onClick={() => onToggle(s.id)}
        >
          <Poster thumb={s.thumb} image={s.image} kind={s.kind} />
          <span className={n.info}>
            <span className={n.titleRow}>
              <span className={n.title}>{s.title}</span>
              <span className={n.state} data-state={s.state}>
                {s.state !== 'playing' ? <i aria-hidden="true" /> : null}
                {STATE_LABEL[s.state]}
              </span>
              <span className={n.chevron} aria-hidden="true">
                <ChevronDown size={13} />
              </span>
            </span>
            <span className={n.sub}>{sessionSubtitle(s)}</span>
            <span className={n.who}>
              <Avatar name={s.user} url={s.user_avatar} />
              <b className={n.whoName}>{s.user}</b>
              {where ? (
                <span className={n.whoWhere}>
                  <span className={n.sep} aria-hidden="true">
                    ·
                  </span>
                  {where}
                </span>
              ) : null}
            </span>
            {device || multiServer ? (
              <span className={n.device} title={device || undefined}>
                {multiServer && SERVER_LOGOS[s.server] ? (
                  <img
                    className={n.serverMark}
                    src={appURL(SERVER_LOGOS[s.server])}
                    alt={serverWord(s.server)}
                    draggable={false}
                  />
                ) : null}
                <span className={n.deviceName}>{device || serverWord(s.server)}</span>
              </span>
            ) : null}
            <span className={n.badges}>
              <MethodBadge method={s.playback.method} />
              {badges.map((badge) => (
                <Badge key={badge.key} badge={badge} />
              ))}
            </span>
          </span>
        </button>

        <div className={n.progress}>
          {s.game ? (
            <GameRunning session={s} now={now} />
          ) : book ? (
            <BookProgressBars session={s} elapsed={elapsed} />
          ) : (
            <>
              <div
                className={n.bar}
                role="progressbar"
                aria-label={t('serverActivity.nowPlaying.progress.label', {
                  defaultValue: 'Progress',
                })}
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={Math.round(pct)}
              >
                {bufferEnd != null ? (
                  <span
                    className={n.buffer}
                    style={{ transform: `scaleX(${Math.max(pct, bufferEnd) / 100})` }}
                  />
                ) : null}
                <span className={n.fill} style={{ transform: `scaleX(${pct / 100})` }} />
              </div>
              <div className={n.times}>
                <span>{clock(live)}</span>
                <span>{s.duration_ms ? `-${clock(s.duration_ms - live)}` : ''}</span>
              </div>
            </>
          )}
        </div>
      </div>

      <div className={n.detailWrap} id={detailId} data-open={open || undefined} inert={!open}>
        <div className={n.detailClip}>
          {drawn ? (
            <StreamDetail
              session={s}
              mode={mode}
              setMode={setMode}
              presets={presets}
              onControlled={onControlled}
              onNavigate={onNavigate}
            />
          ) : null}
        </div>
      </div>
    </article>
  );
});

/** a game has no length: how long it has run, and where it is */
function GameRunning({ session: s, now }: { session: Session; now: number }) {
  const { t } = useTranslation();
  const g = s.game!;
  const ran = s.started_at ? Math.max(0, now - s.started_at * 1000) : null;
  const where = [
    g.disc,
    g.watchers
      ? t('serverActivity.nowPlaying.game.watchers', {
          count: g.watchers,
          defaultValue: '{{count}} watching',
        })
      : null,
  ]
    .filter(Boolean)
    .join(' · ');
  return (
    <div className={n.times}>
      <span>
        {ran != null
          ? t('serverActivity.nowPlaying.game.onFor', {
              defaultValue: 'On for {{duration}}',
              duration: duration(ran),
            })
          : t('serverActivity.nowPlaying.session.justStarted', { defaultValue: 'Just started' })}
      </span>
      <span>{where}</span>
    </div>
  );
}

function BookProgressBars({ session, elapsed }: { session: Session; elapsed: number }) {
  const { t } = useTranslation();
  const p = session.book!.progress!;
  const ch = p.chapter;
  const chPos = Math.min(ch.duration_ms, ch.position_ms + elapsed);
  const chPct = ch.duration_ms ? (chPos / ch.duration_ms) * 100 : 0;
  const bookPos = Math.min(p.duration_ms, p.position_ms + elapsed);
  const bookPct = p.duration_ms ? (bookPos / p.duration_ms) * 100 : p.percent;
  const left = Math.max(0, p.left_ms - elapsed);
  return (
    <>
      <div
        className={n.bar}
        role="progressbar"
        aria-label={t('serverActivity.nowPlaying.book.chapterProgress', {
          defaultValue: 'Chapter {{chapter}} progress',
          chapter: ch.index,
        })}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(chPct)}
      >
        <span className={n.fill} style={{ transform: `scaleX(${chPct / 100})` }} />
      </div>
      <div className={n.times}>
        <span>
          {t('serverActivity.nowPlaying.book.chapterTime', {
            defaultValue: 'Chapter {{time}}',
            time: clock(chPos),
          })}
        </span>
        <span>-{clock(ch.duration_ms - chPos)}</span>
      </div>
      <div
        className={cx(n.bar, n.bookBar)}
        role="progressbar"
        aria-label={t('serverActivity.nowPlaying.book.progress', { defaultValue: 'Book progress' })}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(bookPct)}
      >
        <span className={n.fill} style={{ transform: `scaleX(${bookPct / 100})` }} />
      </div>
      <div className={n.times}>
        <span>
          {t('serverActivity.nowPlaying.book.percent', {
            defaultValue: 'Book {{percent}}%',
            percent: Math.round(bookPct),
          })}
        </span>
        <span>
          {t('serverActivity.nowPlaying.book.left', {
            defaultValue: '{{duration}} left in the book',
            duration: duration(left),
          })}
        </span>
      </div>
    </>
  );
}

// ── the open card ──

function CompareTable({ session }: { session: Session }) {
  const { t } = useTranslation();
  const notKnown = t('serverActivity.nowPlaying.notKnown', { defaultValue: 'Not known' });
  const pb = session.playback;
  const rows: {
    key: string;
    label: string;
    from: string | null;
    to: string | null;
    changed: boolean;
  }[] = [];
  if (pb.video) {
    rows.push({
      key: 'Video',
      label: t('serverActivity.nowPlaying.compare.video', { defaultValue: 'Video' }),
      from: pb.video.source?.label ?? null,
      to: pb.video.stream?.label ?? pb.video.source?.label ?? null,
      changed: pb.video.changed,
    });
  }
  if (pb.audio) {
    rows.push({
      key: 'Audio',
      label: t('serverActivity.nowPlaying.compare.audio', { defaultValue: 'Audio' }),
      from: pb.audio.source?.label ?? null,
      to: pb.audio.stream?.label ?? pb.audio.source?.label ?? null,
      changed: pb.audio.changed,
    });
  }
  if (pb.subtitles) {
    rows.push({
      key: 'Subtitles',
      label: t('serverActivity.nowPlaying.compare.subtitles', { defaultValue: 'Subtitles' }),
      from: pb.subtitles.source.label,
      to: pb.subtitles.stream.label,
      changed: pb.subtitles.changed,
    });
  }
  if (pb.container.source || pb.container.stream) {
    rows.push({
      key: 'Container',
      label: t('serverActivity.nowPlaying.compare.container', { defaultValue: 'Container' }),
      from: pb.container.source,
      to: pb.container.stream ?? pb.container.source,
      changed: pb.container.changed,
    });
  }
  if (pb.bitrate_kbps.source || pb.bitrate_kbps.stream) {
    const from = pb.bitrate_kbps.source;
    const to = pb.bitrate_kbps.stream ?? from;
    rows.push({
      key: 'Bitrate',
      label: t('serverActivity.nowPlaying.compare.bitrate', { defaultValue: 'Bitrate' }),
      from: from ? mbps(from) : null,
      to: to ? mbps(to) : null,
      changed: !!from && !!to && Math.abs(from - to) > Math.max(200, from * 0.05),
    });
  }
  if (!rows.length) return null;

  // played as stored: one column says it plainly
  if (pb.method === 'direct_play') {
    return (
      <div className={n.asIs}>
        <div className={n.cmpHead}>
          {t('serverActivity.nowPlaying.compare.asIs', { defaultValue: 'The file, played as is' })}
        </div>
        <dl className={n.asIsList}>
          {rows.map((row) => (
            <div key={row.key}>
              <dt>{row.label}</dt>
              <dd>{row.from ?? row.to ?? notKnown}</dd>
            </div>
          ))}
        </dl>
      </div>
    );
  }
  return (
    <table className={n.cmp}>
      <thead>
        <tr>
          <td />
          <th scope="col">
            {t('serverActivity.nowPlaying.compare.source', { defaultValue: 'Source' })}
          </th>
          <td />
          <th scope="col">
            {t('serverActivity.nowPlaying.compare.streaming', { defaultValue: 'Streaming' })}
          </th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <tr key={row.key}>
            <th scope="row">{row.label}</th>
            <td>{row.from ?? notKnown}</td>
            <td
              className={n.cmpArrow}
              aria-label={t('serverActivity.nowPlaying.compare.becomes', {
                defaultValue: 'becomes',
              })}
            >
              →
            </td>
            <td data-changed={row.changed || undefined}>{row.to ?? notKnown}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function StreamDetail({
  session: s,
  mode,
  setMode,
  presets,
  onControlled,
  onNavigate,
}: {
  session: Session;
  mode: Mode;
  setMode: (mode: Mode) => void;
  presets: string[];
  onControlled: () => void;
  onNavigate: () => void;
}) {
  const { t } = useTranslation();
  const stopButton = useRef<HTMLButtonElement>(null);
  const messageButton = useRef<HTMLButtonElement>(null);
  const transcoder = s.transcoder;
  const c = s.connection;
  const p = s.player;
  const paused = pausedPhrase(s.pause_count, s.paused_ms);
  const word = serverWord(s.server);
  const server =
    s.server_name && s.server_name.toLowerCase() !== s.server ? `${word} · ${s.server_name}` : word;
  const reason = s.reason ? splitReason(s.reason.text) : null;
  const playerDetail = [
    [p.platform, p.platform_version].filter(Boolean).join(' '),
    p.name && p.name !== p.product ? p.name : null,
  ]
    .filter(Boolean)
    .join(' · ');
  const place = c.location?.label;
  const note = connectionNote(c.secure, c.relayed);
  const close = (back: 'stop' | 'message') => {
    setMode(null);
    requestAnimationFrame(() => (back === 'stop' ? stopButton : messageButton).current?.focus());
  };

  return (
    <div className={n.detail}>
      {s.reason && reason ? (
        <div className={n.reason} data-method={s.playback.method}>
          <span className={n.reasonDot} aria-hidden="true" />
          <div>
            <b>{reason[0]}</b> {reason[1]}
            {s.reason.inferred ? (
              <em>
                {t('serverActivity.nowPlaying.detail.inferredReason', {
                  defaultValue: 'Reason worked out by SoulSync from the stream details.',
                })}{' '}
                {s.server === 'plex'
                  ? t('serverActivity.nowPlaying.detail.plexNoReason', {
                      defaultValue: "Plex doesn't state one.",
                    })
                  : ''}
              </em>
            ) : null}
          </div>
        </div>
      ) : null}

      {s.game ? null : <CompareTable session={s} />}

      {s.game ? (
        <div className={n.facts}>
          <Fact
            label={t('serverActivity.nowPlaying.fact.emulating', { defaultValue: 'Emulating' })}
            value={gameRate(s)}
            sub={gameFrameLine(s) || null}
          />
          <Fact
            label={t('serverActivity.nowPlaying.fact.stream', { defaultValue: 'Stream' })}
            value={
              s.bandwidth_kbps
                ? mbps(s.bandwidth_kbps)
                : t('serverActivity.nowPlaying.notReported', { defaultValue: 'Not reported' })
            }
            sub={
              gameSendLine(s) ||
              (s.game.native
                ? null
                : t('serverActivity.nowPlaying.game.noHostNumbers', {
                    defaultValue: 'No game host numbers for this session',
                  }))
            }
          />
          <Fact
            label={t('serverActivity.nowPlaying.fact.player', { defaultValue: 'Player' })}
            value={deviceLabel(p) || 'SoulSync Games'}
            sub="SoulSync Games"
          />
          <Fact
            label={t('serverActivity.nowPlaying.fact.session', { defaultValue: 'Session' })}
            value={
              s.started_at
                ? t('serverActivity.nowPlaying.session.started', {
                    defaultValue: 'Started {{time}}',
                    time: timeOfDay(s.started_at),
                  })
                : t('serverActivity.nowPlaying.session.justStarted', {
                    defaultValue: 'Just started',
                  })
            }
            sub={[
              s.game.system_name || s.game.system,
              s.game.players > 1
                ? t('serverActivity.nowPlaying.game.players', {
                    count: s.game.players,
                    defaultValue: '{{count}} players',
                    defaultValue_one: '{{count}} player',
                    defaultValue_other: '{{count}} players',
                  })
                : null,
              server,
            ]
              .filter(Boolean)
              .join(' · ')}
          />
        </div>
      ) : (
        <div className={n.facts}>
          {transcoder ? (
            <Fact
              label={t('serverActivity.nowPlaying.fact.transcoder', { defaultValue: 'Transcoder' })}
              value={transcoderEngine(transcoder)}
              sub={transcoderLine(transcoder)}
              meter={transcoder.progress_pct}
            />
          ) : (
            <Fact
              label={t('serverActivity.nowPlaying.fact.stream', { defaultValue: 'Stream' })}
              value={
                s.bandwidth_kbps
                  ? mbps(s.bandwidth_kbps)
                  : s.playback.method
                    ? METHOD_LABEL[s.playback.method]
                    : t('serverActivity.nowPlaying.notReported', {
                        defaultValue: 'Not reported',
                      })
              }
              sub={
                s.playback.method === 'direct_play'
                  ? t('serverActivity.nowPlaying.detail.sentAsStored', {
                      defaultValue: 'Sent as stored, nothing converted',
                    })
                  : s.playback.method
                    ? t('serverActivity.nowPlaying.detail.repackaged', {
                        defaultValue: 'Repackaged, the picture and sound untouched',
                      })
                    : t('serverActivity.nowPlaying.detail.methodUnknown', {
                        defaultValue: "The player didn't say how it plays",
                      })
              }
            />
          )}
          <Fact
            label={t('serverActivity.nowPlaying.fact.connection', { defaultValue: 'Connection' })}
            value={[
              c.remote
                ? t('serverActivity.nowPlaying.connection.remote', { defaultValue: 'Remote' })
                : t('serverActivity.nowPlaying.connection.home', { defaultValue: 'Home' }),
              c.ip,
            ]
              .filter(Boolean)
              .join(' · ')}
            sub={
              [
                place ??
                  (c.remote
                    ? t('serverActivity.nowPlaying.connection.placeUnknown', {
                        defaultValue: 'Place not known yet',
                      })
                    : null),
                note,
              ]
                .filter(Boolean)
                .join(' · ') || null
            }
          />
          <Fact
            label={t('serverActivity.nowPlaying.fact.player', { defaultValue: 'Player' })}
            value={[p.product || deviceLabel(p), p.version].filter(Boolean).join(' ')}
            sub={playerDetail || null}
          />
          <Fact
            label={t('serverActivity.nowPlaying.fact.session', { defaultValue: 'Session' })}
            value={
              s.started_at
                ? t('serverActivity.nowPlaying.session.started', {
                    defaultValue: 'Started {{time}}',
                    time: timeOfDay(s.started_at),
                  })
                : t('serverActivity.nowPlaying.session.justStarted', {
                    defaultValue: 'Just started',
                  })
            }
            sub={[
              paused ??
                t('serverActivity.nowPlaying.session.noPauses', { defaultValue: 'No pauses' }),
              server,
            ].join(' · ')}
          />
        </div>
      )}

      {mode ? (
        <ControlSheet
          session={s}
          mode={mode}
          presets={presets}
          onCancel={() => close(mode)}
          onDone={onControlled}
        />
      ) : (
        <div className={n.actions}>
          {s.controls.stop ? (
            <Button tone="stop" onClick={() => setMode('stop')} ref={stopButton}>
              <StopIcon size={11} />
              {s.game
                ? t('serverActivity.nowPlaying.action.stopGame', { defaultValue: 'Stop game…' })
                : t('serverActivity.nowPlaying.action.stopStream', {
                    defaultValue: 'Stop stream…',
                  })}
            </Button>
          ) : s.controls.stop_note ? (
            <span className={n.note}>{s.controls.stop_note}</span>
          ) : null}
          {s.controls.message ? (
            <Button tone="ghost" onClick={() => setMode('message')} ref={messageButton}>
              <MessageIcon size={13} />
              {t('serverActivity.nowPlaying.action.sendMessage', { defaultValue: 'Send message…' })}
            </Button>
          ) : null}
          {s.link ? (
            <span className={n.linkSlot}>
              <Button
                tone="link"
                onClick={() => {
                  onNavigate();
                  void openLink(s.link!, s.music?.artist ?? s.title);
                }}
              >
                {linkLabel(s.link)}
                <OpenIcon size={13} />
              </Button>
            </span>
          ) : null}
        </div>
      )}
    </div>
  );
}

/** the first sentence of a preset is its chip */
export function presetChip(text: string): string {
  const first = text.split(/(?<=[.!?])\s/)[0] ?? text;
  return first.replace(/[.!?]$/, '').split(',')[0];
}

function ControlSheet({
  session: s,
  mode,
  presets,
  onCancel,
  onDone,
}: {
  session: Session;
  mode: 'stop' | 'message';
  presets: string[];
  onCancel: () => void;
  onDone: () => void;
}) {
  const { t } = useTranslation();
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const area = useRef<HTMLTextAreaElement>(null);
  const go = useRef<HTMLButtonElement>(null);
  const fieldId = useId();
  const device =
    deviceLabel(s.player) ||
    t('serverActivity.nowPlaying.sheet.playerFallback', { defaultValue: 'player' });
  const stop = mode === 'stop';
  // a game's stop is its own Exit: it saves, then ends. its player shows no message
  const game = stop && !!s.game;

  useEffect(() => {
    (area.current ?? go.current)?.focus({ preventScroll: true });
  }, []);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (busy || done) return;
    if (!stop && !text.trim()) {
      setError(
        t('serverActivity.nowPlaying.sheet.writeFirst', { defaultValue: 'Write a message first.' }),
      );
      area.current?.focus();
      return;
    }
    setBusy(true);
    setError(null);
    const result = stop
      ? await stopStream(s.session_key, text.trim())
      : await sendMessage(s.session_key, text.trim());
    setBusy(false);
    if (!result.ok || !result.data.ok) {
      setError(
        (result.ok ? result.data.error : result.error) ||
          (stop
            ? t('serverActivity.nowPlaying.sheet.didNotStop', {
                defaultValue: "The stream didn't stop.",
              })
            : t('serverActivity.nowPlaying.sheet.didNotSend', {
                defaultValue: "The message didn't send.",
              })),
      );
      return;
    }
    if (game) {
      setDone(
        t('serverActivity.nowPlaying.sheet.stoppedSaved', {
          defaultValue: 'Stopped. {{title}} saved first, so {{user}} picks up where they were.',
          title: s.title,
          user: s.user,
        }),
      );
      onDone();
    } else if (stop) {
      setDone(
        result.data.message_shown === false
          ? t('serverActivity.nowPlaying.sheet.stoppedNoMessages', {
              defaultValue:
                "Stopped. {{user}}'s {{device}} can't show messages, so the stream just ended.",
              user: s.user,
              device,
            })
          : t('serverActivity.nowPlaying.sheet.stoppedSawMessage', {
              defaultValue: 'Stopped. {{user}} saw your message.',
              user: s.user,
            }),
      );
      onDone();
    } else {
      setDone(
        t('serverActivity.nowPlaying.sheet.sent', {
          defaultValue: "Sent. It shows on {{user}}'s {{device}} for a few seconds.",
          user: s.user,
          device,
        }),
      );
      setTimeout(onCancel, 2200);
    }
  };

  const onKey = (event: KeyboardEvent) => {
    if (event.key === 'Escape') {
      event.stopPropagation();
      onCancel();
    }
    if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) void submit(event);
  };

  const messageWord = t('serverActivity.nowPlaying.sheet.message', { defaultValue: 'Message' });

  return (
    <form className={n.sheet} onSubmit={submit} onKeyDown={onKey} data-mode={mode}>
      <div className={n.sheetTitle}>
        {stop
          ? t('serverActivity.nowPlaying.sheet.stopTitle', {
              defaultValue: 'Stop {{title}} for {{user}}?',
              title: s.title,
              user: s.user,
            })
          : t('serverActivity.nowPlaying.sheet.messageTitle', {
              defaultValue: 'Send {{user}} a message',
              user: s.user,
            })}
      </div>
      <div className={n.sheetSub}>
        {game
          ? t('serverActivity.nowPlaying.sheet.gameStopSub', {
              defaultValue:
                'SoulSync saves the game first, then ends it, the same as Exit in the game.',
            })
          : stop
            ? t('serverActivity.nowPlaying.sheet.stopSub', {
                defaultValue: "{{user}}'s {{device}} shows this message when the stream ends.",
                user: s.user,
                device,
              })
            : t('serverActivity.nowPlaying.sheet.messageSub', {
                defaultValue: "It shows on {{user}}'s {{device}}. The stream keeps playing.",
                user: s.user,
                device,
              })}
      </div>
      {game ? null : (
        <>
          <label className={n.srOnly} htmlFor={fieldId}>
            {messageWord}
          </label>
          <textarea
            id={fieldId}
            ref={area}
            className={n.textarea}
            rows={2}
            maxLength={240}
            value={text}
            disabled={busy || !!done}
            placeholder={
              stop
                ? t('serverActivity.nowPlaying.sheet.stopPlaceholder', {
                    defaultValue: 'The server administrator ended this stream.',
                  })
                : t('serverActivity.nowPlaying.sheet.messagePlaceholder', {
                    defaultValue: 'Write a message',
                  })
            }
            onChange={(event) => setText(event.target.value)}
          />
          {presets.length ? (
            <div
              className={n.presets}
              role="group"
              aria-label={t('serverActivity.nowPlaying.sheet.presets', {
                defaultValue: 'Ready-made messages',
              })}
            >
              {presets.map((preset) => (
                <button
                  key={preset}
                  type="button"
                  className={n.preset}
                  data-on={text === preset || undefined}
                  aria-pressed={text === preset}
                  title={preset}
                  disabled={busy || !!done}
                  onClick={() => {
                    setText(preset);
                    area.current?.focus();
                  }}
                >
                  {presetChip(preset)}
                </button>
              ))}
              <button
                type="button"
                className={n.preset}
                disabled={busy || !!done}
                onClick={() => {
                  setText('');
                  area.current?.focus();
                }}
              >
                {t('serverActivity.nowPlaying.sheet.custom', { defaultValue: 'Custom…' })}
              </button>
            </div>
          ) : null}
        </>
      )}
      {error ? (
        <div className={n.sheetError} role="alert">
          {error}
        </div>
      ) : null}
      {done ? (
        <div className={n.sheetDone} role="status">
          {done}
        </div>
      ) : (
        <div className={n.sheetRow}>
          <Button tone="ghost" onClick={onCancel} disabled={busy}>
            {t('serverActivity.nowPlaying.sheet.cancel', { defaultValue: 'Cancel' })}
          </Button>
          <Button type="submit" tone={stop ? 'go' : 'primary'} busy={busy} disabled={busy} ref={go}>
            {busy
              ? game
                ? t('serverActivity.nowPlaying.sheet.saving', { defaultValue: 'Saving…' })
                : stop
                  ? t('serverActivity.nowPlaying.sheet.stopping', { defaultValue: 'Stopping…' })
                  : t('serverActivity.nowPlaying.sheet.sending', { defaultValue: 'Sending…' })
              : game
                ? t('serverActivity.nowPlaying.sheet.saveAndStop', {
                    defaultValue: 'Save and stop',
                  })
                : stop
                  ? t('serverActivity.nowPlaying.sheet.stopStream', { defaultValue: 'Stop stream' })
                  : t('serverActivity.nowPlaying.sheet.sendMessage', {
                      defaultValue: 'Send message',
                    })}
          </Button>
        </div>
      )}
    </form>
  );
}

// ── the view ──

function NowPlayingSkeleton() {
  const { t } = useTranslation();
  return (
    <div
      aria-busy="true"
      aria-label={t('serverActivity.nowPlaying.loading', {
        defaultValue: "Loading what's playing",
      })}
    >
      <div className={n.pulse}>
        <div className={n.pulseGrid}>
          {[0, 1, 2].map((i) => (
            <div key={i} className={n.pulseCell}>
              <Skel w={56} h={10} />
              <Skel w={44} h={22} className={n.skelGap} />
              <Skel w={110} h={10} className={n.skelGap} />
            </div>
          ))}
        </div>
        <div className={n.spark}>
          <Skel w="100%" h={38} />
        </div>
      </div>
      <div className={n.list}>
        {[0, 1, 2].map((i) => (
          <div key={i} className={n.card} data-skeleton>
            <div className={n.inner}>
              <div className={n.head}>
                <Skel w={58} h={87} />
                <span className={n.info}>
                  <Skel w="62%" h={14} />
                  <Skel w="34%" h={11} className={n.skelGap} />
                  <Skel w="54%" h={11} className={n.skelGapLg} />
                  <span className={n.badges}>
                    <Skel w={86} h={20} />
                    <Skel w={64} h={20} />
                    <Skel w={56} h={20} />
                  </span>
                </span>
              </div>
              <div className={n.progress}>
                <Skel w="100%" h={3} />
              </div>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

export function NowPlaying({
  data,
  error,
  loading,
  receivedAt,
  now,
  presets,
  onRetry,
  onClose,
  onSeeHistory,
}: {
  data: ActivityPayload | null;
  error: string | null;
  loading: boolean;
  receivedAt: number;
  now: number;
  presets: string[];
  onRetry: () => void;
  onClose: () => void;
  onSeeHistory: () => void;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState<Set<string>>(() => new Set());
  const sessions = data?.ok ? data.sessions : [];
  const shown = usePresence(sessions, (x) => x.id);
  const multiServer = (data?.servers?.length ?? 0) > 1;

  const toggle = (id: string) =>
    setOpen((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  if (!data) {
    if (loading) return <NowPlayingSkeleton />;
    return (
      <ErrorState
        message={
          error ||
          t('serverActivity.nowPlaying.errors.load', {
            defaultValue: "Couldn't load what's playing.",
          })
        }
        onRetry={onRetry}
      />
    );
  }

  if (!data.ok) {
    if (data.reason === 'no_server') {
      return (
        <EmptyState
          icon={<ServerIcon size={22} />}
          title={t('serverActivity.nowPlaying.empty.noServerTitle', {
            defaultValue: 'Connect Plex or Jellyfin',
          })}
          action={
            <Button
              tone="ghost"
              onClick={() => {
                onClose();
                void window.navigateToPage?.('settings');
              }}
            >
              {t('serverActivity.nowPlaying.empty.openSettings', {
                defaultValue: 'Open Settings',
              })}
            </Button>
          }
        >
          {t('serverActivity.nowPlaying.empty.noServerBody', {
            defaultValue:
              'Server Activity shows who is playing what on your media server, how it plays and why. Add Plex or Jellyfin under Settings, Connections, and streams appear here.',
          })}
        </EmptyState>
      );
    }
    return (
      <EmptyState
        icon={<ServerIcon size={22} />}
        title={
          data.reason === 'unreachable'
            ? t('serverActivity.nowPlaying.empty.unreachableTitle', {
                defaultValue: "Can't reach your server",
              })
            : t('serverActivity.nowPlaying.empty.genericTitle', {
                defaultValue: 'Something went wrong',
              })
        }
        action={
          <Button tone="ghost" onClick={onRetry}>
            {t('serverActivity.nowPlaying.empty.tryAgain', { defaultValue: 'Try again' })}
          </Button>
        }
      >
        {data.message ||
          t('serverActivity.nowPlaying.empty.noAnswerBody', {
            defaultValue: 'SoulSync asked the media server what is playing and got no answer.',
          })}
      </EmptyState>
    );
  }

  return (
    <div className={n.view}>
      <PulseStrip pulse={data.summary} bandwidth={data.bandwidth} at={data.at} />
      {shown.length ? (
        <div className={n.list}>
          {shown.map(({ item, key, leaving }) => (
            <StreamCard
              key={key}
              session={item}
              receivedAt={receivedAt}
              now={now}
              multiServer={multiServer}
              open={open.has(key)}
              leaving={leaving}
              presets={presets}
              onToggle={toggle}
              onControlled={onRetry}
              onNavigate={onClose}
            />
          ))}
        </div>
      ) : (
        <EmptyState
          icon={<QuietIcon size={22} />}
          title={t('serverActivity.nowPlaying.empty.nothingPlayingTitle', {
            defaultValue: 'Nothing playing right now',
          })}
          action={
            <Button tone="ghost" onClick={onSeeHistory}>
              {t('serverActivity.nowPlaying.empty.seeHistory', { defaultValue: 'See history' })}
            </Button>
          }
        >
          {t('serverActivity.nowPlaying.empty.nothingPlayingBody', {
            defaultValue:
              'Streams show up here the moment someone presses play, on Plex or Jellyfin. What was played before is in History.',
          })}
        </EmptyState>
      )}
    </div>
  );
}
