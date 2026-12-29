/**
 * Watch Together (chat.js's movie night, same classes): the card in the rail
 * (what's showing with its clock and controls, the ballot with votes, your
 * library's answer for each title: you have it, or Grab), the screen for
 * your own copy, and the picker that searches your library to nominate.
 */
import { useEffect, useRef, useState } from 'react';

import { useTranslation } from '@/i18n';

import type { LibraryResult } from '../-chat.watch';

import { fmtSecs } from '../-chat.jukebox';
import {
  episodeNumber,
  posterSrc,
  stageWarning,
  streamUrl,
  watchHeadline,
  watchLabel,
  watchPosition,
} from '../-chat.watch';
import { useWatch } from '../-use-watch';
import styles from './chat-page.module.css';

type Watch = ReturnType<typeof useWatch>;

function Label({ e }: { e: Parameters<typeof watchLabel>[0] }) {
  const l = watchLabel(e);
  return (
    <>
      {l.title}
      {l.year ? <span className="chat-jbx-meta"> ({l.year})</span> : null}
      {l.episode ? <span className="chat-watch-se"> {l.episode}</span> : null}
    </>
  );
}

function Poster({ w, e, cls }: { w: Watch; e: { key: string; po: string }; cls: string }) {
  const src = posterSrc(e, w.art);
  return src ? (
    <img className={cls} src={src} alt="" loading="lazy" />
  ) : (
    <div className={`${cls} chat-watch-poster--ph`}>🎬</div>
  );
}

function OwnChip({ w, k }: { w: Watch; k: string }) {
  const { t } = useTranslation();
  if (w.denied) return null;
  const own = w.owned[k];
  if (own === true) {
    return (
      <span className="chat-watch-own">
        {t('chat.watch.haveIt', { defaultValue: '✓ you have this' })}
      </span>
    );
  }
  if (own !== false) return null; // the probe is still out
  if (w.grabbed[k]) {
    return (
      <span className="chat-watch-own chat-watch-own--want">
        {t('chat.watch.grabbing', { defaultValue: 'grabbing…' })}
      </span>
    );
  }
  return (
    <button
      type="button"
      className="chat-arc-btn chat-watch-grab"
      title={t('chat.watch.grabTitle', {
        defaultValue: "You don't have this: send it to the video wishlist and search now",
      })}
      onClick={() => void w.grab(k)}
    >
      {t('chat.watch.grab', { defaultValue: 'Grab' })}
    </button>
  );
}

function JoinChip({ w }: { w: Watch }) {
  const { t } = useTranslation();
  const now = w.st.now;
  if (!now || w.denied) return null;
  // an empty action row here reads as broken, right when someone looks for play
  if (!(now.key in w.owned))
    return (
      <span className="chat-watch-own chat-watch-own--wait">
        {t('chat.watch.checkingLibrary', { defaultValue: 'checking your library…' })}
      </span>
    );
  if (w.owned[now.key] !== true) return null;
  if (w.joined === now.key) {
    return (
      <button
        type="button"
        className="chat-arc-btn"
        title={t('chat.watch.leaveTitle', {
          defaultValue: 'Stop playing here: the party carries on without you',
        })}
        onClick={w.leave}
      >
        {t('chat.watch.leave', { defaultValue: '⏏ Leave' })}
      </button>
    );
  }
  const ahead = w.ahead[now.key];
  const bad = ahead?.verdict === 'no';
  const why = (ahead?.reasons ?? []).join(' · ');
  return (
    <>
      <button
        type="button"
        className={`chat-arc-btn${bad ? '' : ' chat-arc-btn--go'}`}
        title={
          bad
            ? t('chat.watch.tryAnywayTitle', {
                defaultValue: '{{why}}, you can still try',
                why,
              })
            : t('chat.watch.joinTitle', { defaultValue: 'Play your copy, synced to the room' })
        }
        onClick={w.join}
      >
        {bad
          ? t('chat.watch.joinAnyway', { defaultValue: '▶ Join anyway' })
          : t('chat.watch.joinParty', { defaultValue: '▶ Join party' })}
      </button>
      {bad ? (
        <span className="chat-watch-own chat-watch-own--bad" title={why}>
          {t('chat.watch.wontPlay', { defaultValue: "⚠ won't play here" })}
        </span>
      ) : null}
    </>
  );
}

/** the screen: mounted once per showing, so room events never restart the film */
function Stage({ w }: { w: Watch }) {
  const { t } = useTranslation();
  const now = w.st.now;
  const v = w.video;
  useEffect(() => {
    if (v.current) v.current.volume = Math.max(0, Math.min(100, w.vol)) / 100;
    // only on mount: the slider sets it after
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [w.joined]);
  if (!now || w.joined !== now.key) return null;
  const warn = stageWarning(w.play, w.err);
  return (
    <div className="chat-watch-stagehost">
      <video
        key={now.key}
        ref={v}
        className="chat-watch-video"
        playsInline
        controls
        preload="metadata"
        src={streamUrl(now)}
        onError={() =>
          // the browser is the last word on playability: say so, never a black box
          w.setErr(
            (w.play?.reasons ?? []).join(' · ') ||
              t('chat.watch.unsupportedCodec', {
                defaultValue: 'It may be an unsupported codec or container.',
              }),
          )
        }
      />
      <div className="chat-watch-stage-bar">
        <span className="chat-watch-volic">🔊</span>
        <input
          className="chat-jbx-vol chat-watch-vol"
          type="range"
          min={0}
          max={100}
          value={w.vol}
          title={t('chat.watch.volumeTitle', { defaultValue: 'Volume (just yours)' })}
          aria-label={t('chat.watch.volumeAria', { defaultValue: 'Party volume' })}
          onChange={(e) => w.setVol(Number.parseInt(e.target.value, 10))}
        />
      </div>
      {warn.text ? (
        <div
          className={`chat-watch-stage-warn${warn.hard ? ' chat-watch-stage-warn--hard' : ''}`}
          role="status"
        >
          {warn.text}
        </div>
      ) : null}
    </div>
  );
}

export function WatchCard({
  w,
  canSend,
  selfName,
  isMod,
  onNominate,
}: {
  w: Watch;
  canSend: boolean;
  selfName: string;
  isMod: boolean;
  onNominate: () => void;
}) {
  const { t } = useTranslation();
  const [, tick] = useState(0);
  const { st } = w;
  // the live clock moves while a showing plays
  useEffect(() => {
    if (!st.now || st.now.paused) return;
    const t = setInterval(() => tick((n) => n + 1), 5000);
    return () => clearInterval(t);
  }, [st.now]);
  if (!w.shown) return null;
  const now = st.now;
  const pos = now ? Math.floor((watchPosition(now, Date.now()) ?? 0) / 1000) : 0;
  return (
    <>
      <div
        className="chat-watch"
        aria-label={t('chat.watch.title', { defaultValue: 'Watch Together' })}
      >
        <div className={`chat-watch-headrow ${styles.watchHead}`}>
          🎬 <b>{t('chat.watch.title', { defaultValue: 'Watch Together' })}</b>
          <span className="chat-jbx-meta">{watchHeadline(st)}</span>
          {canSend ? (
            <button type="button" className="chat-fmt-btn chat-watch-nombtn" onClick={onNominate}>
              {t('chat.watch.nominate', { defaultValue: '+ Nominate' })}
            </button>
          ) : null}
        </div>
        {now ? (
          <div className="chat-watch-now">
            <Poster w={w} e={now} cls="chat-watch-poster" />
            <div className="chat-watch-now-main">
              <div className="chat-watch-now-ti">
                <Label e={now} />
              </div>
              <div className="chat-jbx-meta">
                {now.paused
                  ? t('chat.watch.pausedAt', { defaultValue: '⏸ paused at' })
                  : t('chat.watch.live', { defaultValue: '🔴 live' })}
                {now.paused ? ' ' : ' · '}
                {fmtSecs(pos)} ·{' '}
                {t('chat.watch.startedBy', {
                  defaultValue: 'started by {{by}}',
                  by: now.by,
                })}
              </div>
              <div className="chat-watch-now-acts">
                {w.boss ? (
                  <>
                    {now.paused ? (
                      <button type="button" className="chat-arc-btn" onClick={w.resume}>
                        {t('chat.watch.resume', { defaultValue: '▶ Resume' })}
                      </button>
                    ) : (
                      <button type="button" className="chat-arc-btn" onClick={w.pause}>
                        {t('chat.watch.pause', { defaultValue: '⏸ Pause' })}
                      </button>
                    )}
                    <button type="button" className="chat-arc-btn" onClick={() => void w.end()}>
                      {t('chat.watch.end', { defaultValue: '⏹ End' })}
                    </button>
                  </>
                ) : null}
                <OwnChip w={w} k={now.key} />
                <JoinChip w={w} />
              </div>
            </div>
          </div>
        ) : null}
        {st.noms.map((n) => {
          const pull = canSend && (n.by === selfName || isMod);
          const label = watchLabel(n).title;
          return (
            <div className="chat-watch-row" key={n.key}>
              <Poster w={w} e={n} cls="chat-watch-thumb" />
              <div className="chat-watch-row-main">
                <div className="chat-watch-row-ti">
                  <Label e={n} />
                </div>
                <div className="chat-jbx-meta">
                  {t('chat.watch.by', { defaultValue: 'by {{by}}', by: n.by })}
                  {n.votes
                    ? ` · ${t('chat.watch.votes', {
                        count: n.votes,
                        defaultValue_one: '{{count}} vote',
                        defaultValue_other: '{{count}} votes',
                      })}`
                    : ''}
                </div>
              </div>
              <div className="chat-watch-row-acts">
                <OwnChip w={w} k={n.key} />
                {canSend ? (
                  <>
                    <button
                      type="button"
                      className="chat-arc-btn"
                      title={t('chat.watch.voteTitle', { defaultValue: 'Vote for this one' })}
                      aria-label={t('chat.watch.voteAria', {
                        defaultValue: 'Vote for {{title}}',
                        title: label,
                      })}
                      onClick={() => w.vote(n.key)}
                    >
                      👍{n.votes ? ` ${n.votes}` : ''}
                    </button>
                    <button
                      type="button"
                      className="chat-arc-btn chat-arc-btn--go"
                      title={t('chat.watch.startTitle', {
                        defaultValue: 'Start the party with this',
                      })}
                      aria-label={t('chat.watch.playAria', {
                        defaultValue: 'Play {{title}}',
                        title: label,
                      })}
                      onClick={() => w.start(n.key)}
                    >
                      {t('chat.watch.play', { defaultValue: '▶ Play' })}
                    </button>
                  </>
                ) : n.votes ? (
                  <span className="chat-jbx-meta">👍 {n.votes}</span>
                ) : null}
                {pull ? (
                  <button
                    type="button"
                    className="chat-pin-del"
                    title={t('chat.watch.withdrawTitle', {
                      defaultValue: 'Withdraw this nomination',
                    })}
                    aria-label={t('chat.watch.withdrawAria', {
                      defaultValue: 'Withdraw {{title}}',
                      title: label,
                    })}
                    onClick={() => w.unnominate(n.key)}
                  >
                    ×
                  </button>
                ) : null}
              </div>
            </div>
          );
        })}
      </div>
      <Stage w={w} />
    </>
  );
}

/** nominate from YOUR library: Watch Together runs on what someone can press play on */
export function WatchPicker({ w, onClose }: { w: Watch; onClose: () => void }) {
  const { t } = useTranslation();
  const [q, setQ] = useState('');
  const [results, setResults] = useState<LibraryResult[]>([]);
  const [note, setNote] = useState<string | null>(null);
  const [picking, setPicking] = useState(-1);
  const [se, setSe] = useState({ s: '1', e: '1' });
  const seq = useRef(0);

  // as you type, after a pause; an older answer never replaces a newer one
  useEffect(() => {
    const text = q.trim();
    const mine = ++seq.current;
    if (text.length < 2) {
      setResults([]);
      setNote(null);
      setPicking(-1);
      return;
    }
    const timer = setTimeout(() => {
      if (!results.length) setNote(t('chat.watch.searching', { defaultValue: 'Searching…' }));
      w.search(text)
        .then((r) => {
          if (mine !== seq.current) return;
          setPicking(-1);
          setResults(r.results ?? []);
          setNote(
            r.results?.length
              ? null
              : t('chat.watch.noMatches', {
                  defaultValue: 'Nothing in your library matches “{{query}}”.',
                  query: text,
                }),
          );
        })
        .catch((e: unknown) => {
          if (mine !== seq.current) return;
          setNote(
            (e as { status?: number })?.status === 403
              ? t('chat.watch.videoDisabled', {
                  defaultValue: 'Video access is disabled for this profile.',
                })
              : t('chat.watch.searchFailed', { defaultValue: 'Search failed, try again.' }),
          );
        });
    }, 300);
    return () => clearTimeout(timer);
    // results only decides whether to show "Searching…"
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q, w.search]);

  const go = async (r: LibraryResult, now: boolean, episode?: boolean) => {
    let ep: { s: number; e: number } | undefined;
    if (episode) {
      const s = episodeNumber(se.s, 999);
      const e = episodeNumber(se.e, 9999);
      if (s === null || e === null) return;
      ep = { s, e };
    }
    await w.nominate(r, ep, now);
    onClose();
  };

  return (
    <div
      className="chat-settings-overlay"
      onClick={(e) => e.target === e.currentTarget && onClose()}
    >
      <div
        className="chat-settings-modal chat-watch-modal"
        role="dialog"
        aria-modal="true"
        aria-label={t('chat.watch.pickerTitle', { defaultValue: 'Nominate for Watch Together' })}
        onKeyDown={(e) => e.key === 'Escape' && onClose()}
      >
        <h3 className="chat-settings-title">
          🎬 {t('chat.watch.pickerTitle', { defaultValue: 'Nominate for Watch Together' })}
        </h3>
        <form className="chat-jbx-searchform" onSubmit={(e) => e.preventDefault()}>
          <input
            className="chat-input"
            type="text"
            maxLength={200}
            placeholder={t('chat.watch.pickerPlaceholder', {
              defaultValue: 'Search your library: movies & shows appear as you type…',
            })}
            aria-label={t('chat.watch.pickerSearch', { defaultValue: 'Search your library' })}
            autoComplete="off"
            autoFocus
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
        </form>
        <div className="chat-watch-searchgrid">
          {note ? <div className="chat-watch-resnote">{note}</div> : null}
          {!results.length && !note ? (
            <div className="chat-watch-resnote">
              {t('chat.watch.pickerHintLine1', {
                defaultValue: 'Type at least two letters: this searches YOUR library.',
              })}
              <br />
              {t('chat.watch.pickerHintLine2', {
                defaultValue: 'Watch Together runs on what someone can actually press play on.',
              })}
            </div>
          ) : null}
          {results.map((r, i) => {
            const show = r.kind === 'show';
            const open = picking === i;
            const rating = typeof r.rating === 'number' && r.rating > 0 ? r.rating.toFixed(1) : '';
            return (
              <div
                key={`${r.kind}:${r.tmdb_id}`}
                className={`chat-watch-rescard ${styles.watchCard}${open ? ' chat-watch-rescard--picking' : ''}`}
              >
                <button
                  type="button"
                  className={styles.watchPick}
                  aria-label={
                    show
                      ? t('chat.watch.pickEpisodeAria', {
                          defaultValue: 'Pick an episode of {{title}}',
                          title: r.title,
                        })
                      : t('chat.watch.nominateAria', {
                          defaultValue: 'Nominate {{title}}',
                          title: r.title,
                        })
                  }
                  onClick={() => (show ? setPicking(open ? -1 : i) : void go(r, false))}
                >
                  <div className="chat-watch-resposter">
                    {/* our own poster proxy, built by the server from a library id */}
                    {r.art ? <img src={r.art} alt="" loading="lazy" /> : '🎬'}
                  </div>
                  <div className="chat-watch-resmain">
                    <div className="chat-watch-restitle" title={r.title}>
                      {r.title}
                      {r.year ? <span className="chat-watch-resyear">{String(r.year)}</span> : null}
                    </div>
                    <div className="chat-watch-resmeta">
                      <span
                        className={`chat-watch-reskind${show ? ' chat-watch-reskind--show' : ''}`}
                      >
                        {show
                          ? t('chat.watch.kindShow', { defaultValue: 'SHOW' })
                          : t('chat.watch.kindMovie', { defaultValue: 'MOVIE' })}
                      </span>
                      {rating ? <span>★ {rating}</span> : null}
                      {show && r.episode_count ? (
                        <span>
                          {t('chat.watch.episodesOnHand', {
                            defaultValue: '{{owned}}/{{total}} episodes on hand',
                            owned: r.owned_count ?? 0,
                            total: r.episode_count,
                          })}
                        </span>
                      ) : null}
                    </div>
                  </div>
                  {!open ? (
                    <span className="chat-watch-resact chat-watch-resnom">
                      {show
                        ? t('chat.watch.pickEpisode', { defaultValue: 'Pick episode ▸' })
                        : t('chat.watch.nominateItem', { defaultValue: 'Nominate ▸' })}
                    </span>
                  ) : null}
                </button>
                {!show ? (
                  <button
                    type="button"
                    className={`chat-arc-btn chat-arc-btn--go chat-watch-resnow ${styles.watchNow}`}
                    title={t('chat.watch.startNowTitle', {
                      defaultValue: 'Put it on right now: skips the ballot',
                    })}
                    aria-label={t('chat.watch.startNowAria', {
                      defaultValue: 'Start {{title}} now',
                      title: r.title,
                    })}
                    onClick={() => void go(r, true)}
                  >
                    {t('chat.watch.startNow', { defaultValue: 'Start now' })}
                  </button>
                ) : null}
                {open ? (
                  <div className={`chat-watch-sepick ${styles.watchSe}`}>
                    <label>
                      {t('chat.watch.season', { defaultValue: 'Season' })}{' '}
                      <input
                        className="chat-input chat-watch-sein"
                        type="number"
                        min={0}
                        max={999}
                        autoFocus
                        value={se.s}
                        onChange={(e) => setSe((v) => ({ ...v, s: e.target.value }))}
                      />
                    </label>
                    <label>
                      {t('chat.watch.episode', { defaultValue: 'Episode' })}{' '}
                      <input
                        className="chat-input chat-watch-sein"
                        type="number"
                        min={0}
                        max={9999}
                        value={se.e}
                        onChange={(e) => setSe((v) => ({ ...v, e: e.target.value }))}
                      />
                    </label>
                    <button
                      type="button"
                      className="chat-send-btn"
                      onClick={() => void go(r, false, true)}
                    >
                      {t('chat.watch.nominateSE', { defaultValue: 'Nominate S·E' })}
                    </button>
                    <button
                      type="button"
                      className="chat-send-btn"
                      onClick={() => void go(r, true, true)}
                    >
                      {t('chat.watch.startNow', { defaultValue: 'Start now' })}
                    </button>
                  </div>
                ) : null}
              </div>
            );
          })}
        </div>
        <div className="chat-settings-actions">
          <button type="button" className="modal-button modal-button--secondary" onClick={onClose}>
            {t('common.action.close', { defaultValue: 'Close' })}
          </button>
        </div>
      </div>
    </div>
  );
}
