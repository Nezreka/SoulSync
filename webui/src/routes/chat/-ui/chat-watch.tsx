/**
 * Watch Together (chat.js's movie night, same classes): the card in the rail
 * (what's showing with its clock and controls, the ballot with votes, your
 * library's answer for each title: you have it, or Grab), the screen for
 * your own copy, and the picker that searches your library to nominate.
 */
import { useEffect, useRef, useState } from 'react';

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
  if (w.denied) return null;
  const own = w.owned[k];
  if (own === true) return <span className="chat-watch-own">✓ you have this</span>;
  if (own !== false) return null; // the probe is still out
  if (w.grabbed[k]) return <span className="chat-watch-own chat-watch-own--want">grabbing…</span>;
  return (
    <button
      type="button"
      className="chat-arc-btn chat-watch-grab"
      title="You don't have this: send it to the video wishlist and search now"
      onClick={() => void w.grab(k)}
    >
      Grab
    </button>
  );
}

function JoinChip({ w }: { w: Watch }) {
  const now = w.st.now;
  if (!now || w.denied) return null;
  // an empty action row here reads as broken, right when someone looks for play
  if (!(now.key in w.owned))
    return <span className="chat-watch-own chat-watch-own--wait">checking your library…</span>;
  if (w.owned[now.key] !== true) return null;
  if (w.joined === now.key) {
    return (
      <button
        type="button"
        className="chat-arc-btn"
        title="Stop playing here: the party carries on without you"
        onClick={w.leave}
      >
        ⏏ Leave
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
        title={bad ? `${why}, you can still try` : 'Play your copy, synced to the room'}
        onClick={w.join}
      >
        {bad ? '▶ Join anyway' : '▶ Join party'}
      </button>
      {bad ? (
        <span className="chat-watch-own chat-watch-own--bad" title={why}>
          ⚠ won't play here
        </span>
      ) : null}
    </>
  );
}

/** the screen: mounted once per showing, so room events never restart the film */
function Stage({ w }: { w: Watch }) {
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
            (w.play?.reasons ?? []).join(' · ') || 'It may be an unsupported codec or container.',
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
          title="Volume (just yours)"
          aria-label="Party volume"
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
      <div className="chat-watch" aria-label="Watch Together">
        <div className={`chat-watch-headrow ${styles.watchHead}`}>
          🎬 <b>Watch Together</b>
          <span className="chat-jbx-meta">{watchHeadline(st)}</span>
          {canSend ? (
            <button type="button" className="chat-fmt-btn chat-watch-nombtn" onClick={onNominate}>
              + Nominate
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
                {now.paused ? '⏸ paused at ' : '🔴 live · '}
                {fmtSecs(pos)} · started by {now.by}
              </div>
              <div className="chat-watch-now-acts">
                {w.boss ? (
                  <>
                    {now.paused ? (
                      <button type="button" className="chat-arc-btn" onClick={w.resume}>
                        ▶ Resume
                      </button>
                    ) : (
                      <button type="button" className="chat-arc-btn" onClick={w.pause}>
                        ⏸ Pause
                      </button>
                    )}
                    <button type="button" className="chat-arc-btn" onClick={() => void w.end()}>
                      ⏹ End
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
                  by {n.by}
                  {n.votes ? ` · ${n.votes} vote${n.votes === 1 ? '' : 's'}` : ''}
                </div>
              </div>
              <div className="chat-watch-row-acts">
                <OwnChip w={w} k={n.key} />
                {canSend ? (
                  <>
                    <button
                      type="button"
                      className="chat-arc-btn"
                      title="Vote for this one"
                      aria-label={`Vote for ${label}`}
                      onClick={() => w.vote(n.key)}
                    >
                      👍{n.votes ? ` ${n.votes}` : ''}
                    </button>
                    <button
                      type="button"
                      className="chat-arc-btn chat-arc-btn--go"
                      title="Start the party with this"
                      aria-label={`Play ${label}`}
                      onClick={() => w.start(n.key)}
                    >
                      ▶ Play
                    </button>
                  </>
                ) : n.votes ? (
                  <span className="chat-jbx-meta">👍 {n.votes}</span>
                ) : null}
                {pull ? (
                  <button
                    type="button"
                    className="chat-pin-del"
                    title="Withdraw this nomination"
                    aria-label={`Withdraw ${label}`}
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
    const t = setTimeout(() => {
      if (!results.length) setNote('Searching…');
      w.search(text)
        .then((r) => {
          if (mine !== seq.current) return;
          setPicking(-1);
          setResults(r.results ?? []);
          setNote(r.results?.length ? null : `Nothing in your library matches “${text}”.`);
        })
        .catch((e: unknown) => {
          if (mine !== seq.current) return;
          setNote(
            (e as { status?: number })?.status === 403
              ? 'Video access is disabled for this profile.'
              : 'Search failed, try again.',
          );
        });
    }, 300);
    return () => clearTimeout(t);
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
        aria-label="Nominate for Watch Together"
        onKeyDown={(e) => e.key === 'Escape' && onClose()}
      >
        <h3 className="chat-settings-title">🎬 Nominate for Watch Together</h3>
        <form className="chat-jbx-searchform" onSubmit={(e) => e.preventDefault()}>
          <input
            className="chat-input"
            type="text"
            maxLength={200}
            placeholder="Search your library: movies & shows appear as you type…"
            aria-label="Search your library"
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
              Type at least two letters: this searches YOUR library.
              <br />
              Watch Together runs on what someone can actually press play on.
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
                  aria-label={show ? `Pick an episode of ${r.title}` : `Nominate ${r.title}`}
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
                        {show ? 'SHOW' : 'MOVIE'}
                      </span>
                      {rating ? <span>★ {rating}</span> : null}
                      {show && r.episode_count ? (
                        <span>
                          {r.owned_count ?? 0}/{r.episode_count} episodes on hand
                        </span>
                      ) : null}
                    </div>
                  </div>
                  {!open ? (
                    <span className="chat-watch-resact chat-watch-resnom">
                      {show ? 'Pick episode ▸' : 'Nominate ▸'}
                    </span>
                  ) : null}
                </button>
                {!show ? (
                  <button
                    type="button"
                    className={`chat-arc-btn chat-arc-btn--go chat-watch-resnow ${styles.watchNow}`}
                    title="Put it on right now: skips the ballot"
                    aria-label={`Start ${r.title} now`}
                    onClick={() => void go(r, true)}
                  >
                    Start now
                  </button>
                ) : null}
                {open ? (
                  <div className={`chat-watch-sepick ${styles.watchSe}`}>
                    <label>
                      Season{' '}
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
                      Episode{' '}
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
                      Nominate S·E
                    </button>
                    <button
                      type="button"
                      className="chat-send-btn"
                      onClick={() => void go(r, true, true)}
                    >
                      Start now
                    </button>
                  </div>
                ) : null}
              </div>
            );
          })}
        </div>
        <div className="chat-settings-actions">
          <button type="button" className="modal-button modal-button--secondary" onClick={onClose}>
            Close
          </button>
        </div>
      </div>
    </div>
  );
}
