/**
 * the room jukebox (chat.js's jukebox, same classes): the bar (who's
 * listening, auto-DJ, add a song), the panel (what's playing, tune in, skip,
 * audio only, volume, the queue with votes, recently played) and the picker
 * a search opens. all of it reads -use-jukebox.ts.
 */
import { useState, type FormEvent } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { JbxResult } from '../-chat.jukebox';

import { fmtSecs, fmtViews, idleMessage, jbxThumb } from '../-chat.jukebox';
import { useJukebox } from '../-use-jukebox';
import styles from './chat-page.module.css';

type Jukebox = ReturnType<typeof useJukebox>;

/** look up what was typed: a link goes straight in, words open the picker */
async function lookUp(jb: Jukebox, q: string): Promise<{ results: JbxResult[]; error?: string }> {
  try {
    const r = await jb.resolve(q);
    const results = (r.results ?? []).filter((x) => x?.id);
    return results.length
      ? { results }
      : {
          results: [],
          error:
            r.error ||
            i18nT('chat.jukebox.nothingFound', {
              defaultValue: 'Nothing found. Try a link or a different search.',
            }),
        };
  } catch (e) {
    return {
      results: [],
      error:
        e instanceof Error
          ? e.message
          : i18nT('chat.jukebox.lookupFailed', { defaultValue: 'Lookup failed, try again.' }),
    };
  }
}

export function JukeboxBar({
  jb,
  canSend,
  onPicker,
}: {
  jb: Jukebox;
  canSend: boolean;
  onPicker: (results: JbxResult[], q: string) => void;
}) {
  const { t } = useTranslation();
  const [q, setQ] = useState('');
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const text = q.trim();
    if (!text || busy) return;
    setBusy(true);
    setNote(t('chat.jukebox.lookingUp', { defaultValue: 'Looking that up…' }));
    const r = await lookUp(jb, text);
    setBusy(false);
    if (!r.results.length) {
      setNote(r.error ?? null);
      return;
    }
    setNote(null);
    if (r.results.length === 1) {
      setQ('');
      void jb.pick(r.results[0]);
    } else {
      onPicker(r.results, text);
    }
  };
  return (
    <div className={`chat-jbx-headbar ${styles.jbxBar}`}>
      <span className="chat-jbx-brand">
        ♫ {t('chat.jukebox.title', { defaultValue: 'Jukebox' })}
      </span>
      <span className={`chat-jbx-listeners ${styles.jbxListeners}`}>
        {jb.view.tuned
          ? t('chat.jukebox.listening', {
              count: jb.view.tuned,
              defaultValue_one: '♪ {{count}} listening',
              defaultValue_other: '♪ {{count}} listening',
            })
          : ''}
      </span>
      {canSend ? (
        <>
          <button
            type="button"
            className={`chat-fmt-btn chat-jbx-radiobtn${jb.view.st.radio ? ' chat-filter-btn--on chat-jbx-radiobtn--on' : ''}`}
            aria-pressed={jb.view.st.radio}
            title={t('chat.jukebox.autoDjTitle', {
              defaultValue:
                'Auto-DJ: when the queue runs dry, keep the music going with related tracks',
            })}
            onClick={jb.toggleRadio}
          >
            {t('chat.jukebox.autoDj', { defaultValue: '📻 Auto-DJ' })}
          </button>
          <form className="chat-jbx-form" onSubmit={(e) => void submit(e)}>
            <input
              className="chat-input chat-jbx-input"
              type="text"
              maxLength={200}
              placeholder={t('chat.jukebox.addPlaceholder', {
                defaultValue: 'Add a song or paste a YouTube link…',
              })}
              aria-label={t('chat.jukebox.addAria', {
                defaultValue: 'Add a song or paste a YouTube link',
              })}
              autoComplete="off"
              value={q}
              onChange={(e) => setQ(e.target.value)}
            />
            <button
              type="submit"
              className="chat-fmt-btn chat-jbx-add"
              disabled={busy || !q.trim()}
            >
              {t('chat.jukebox.add', { defaultValue: 'Add' })}
            </button>
          </form>
          {note ? (
            <div className="chat-jbx-results" role="status">
              <div className="chat-jbx-meta">{note}</div>
            </div>
          ) : null}
        </>
      ) : null}
    </div>
  );
}

export function JukeboxPanel({
  jb,
  canSend,
  selfName,
  shown,
}: {
  jb: Jukebox;
  canSend: boolean;
  selfName: string;
  shown: boolean;
}) {
  const { t } = useTranslation();
  const { view } = jb;
  const { now, st } = view;
  const pct =
    now && view.duration && view.elapsed !== null
      ? Math.min(100, (100 * view.elapsed) / view.duration)
      : 0;
  return (
    // kept in the page while tuned in, even hidden (a DM open): the player lives here
    <div
      className={`chat-jukebox ${styles.jbxPanel}`}
      hidden={!shown}
      aria-label={t('chat.jukebox.panelAria', { defaultValue: 'Room jukebox' })}
    >
      <div className="chat-jbx-now">
        {now ? (
          <>
            <div className={`chat-jbx-nowcard ${styles.jbxNow}`}>
              <img className={`chat-jbx-art ${styles.jbxArt}`} src={jbxThumb(now.id)} alt="" />
              <div className={`chat-jbx-nowmain ${styles.jbxNowMain}`}>
                <div className="chat-jbx-titlerow">
                  <span className="chat-jbx-eq" aria-hidden="true">
                    <i />
                    <i />
                    <i />
                  </span>
                  <a
                    className="chat-jbx-title"
                    href={`https://youtu.be/${now.id}`}
                    target="_blank"
                    rel="noopener noreferrer"
                    title={now.ti || now.id}
                  >
                    {now.ti || now.id}
                  </a>
                </div>
                <div className="chat-jbx-meta">
                  {t('chat.jukebox.addedBy', {
                    defaultValue: 'added by {{by}}',
                    by: now.by || '?',
                  })}
                  {view.elapsed !== null ? (
                    <>
                      {' · '}
                      {fmtSecs(view.elapsed)}
                      {view.duration ? ` / ${fmtSecs(view.duration)}` : ''}
                    </>
                  ) : null}
                </div>
                <div className="chat-jbx-progress">
                  <span className="chat-jbx-progbar" style={{ width: `${pct.toFixed(1)}%` }} />
                </div>
              </div>
            </div>
            <div className="chat-jbx-controls">
              {jb.tunedIn ? (
                <button type="button" className="chat-fmt-btn chat-jbx-tune" onClick={jb.tuneOut}>
                  {t('chat.jukebox.tuneOut', { defaultValue: 'Tune out' })}
                </button>
              ) : (
                <button type="button" className="chat-send-btn chat-jbx-tune" onClick={jb.tuneIn}>
                  {t('chat.jukebox.tuneIn', { defaultValue: '▶ Tune in' })}
                </button>
              )}
              <button
                type="button"
                className="chat-fmt-btn"
                disabled={!canSend}
                title={t('chat.jukebox.skipTitle', {
                  defaultValue: 'Vote to skip this track (majority of listeners)',
                })}
                onClick={() => jb.skip(now.id)}
              >
                {t('chat.jukebox.skip', { defaultValue: '⏭ Skip' })}
                {st.skips ? ` ${st.skips}/${view.needed}` : ''}
              </button>
              {jb.tunedIn ? (
                <>
                  <button
                    type="button"
                    className="chat-fmt-btn"
                    title={
                      jb.videoHidden
                        ? t('chat.jukebox.showVideo', { defaultValue: 'Show the video' })
                        : t('chat.jukebox.audioOnlyTitle', {
                            defaultValue: 'Audio only: hide the video',
                          })
                    }
                    onClick={jb.toggleVideo}
                  >
                    {jb.videoHidden
                      ? t('chat.jukebox.video', { defaultValue: '🎬 Video' })
                      : t('chat.jukebox.audioOnly', { defaultValue: '🎧 Audio only' })}
                  </button>
                  <input
                    className="chat-jbx-vol"
                    type="range"
                    min={0}
                    max={100}
                    value={jb.vol}
                    title={t('chat.jukebox.volumeTitle', { defaultValue: 'Volume (just yours)' })}
                    aria-label={t('chat.jukebox.volumeAria', { defaultValue: 'Volume' })}
                    onChange={(e) => jb.setVol(Number.parseInt(e.target.value, 10))}
                  />
                </>
              ) : null}
            </div>
          </>
        ) : (
          <>
            <div className="chat-jbx-meta chat-jbx-idle">{idleMessage(st)}</div>
            {jb.tunedIn ? (
              <button type="button" className="chat-fmt-btn chat-jbx-tune" onClick={jb.tuneOut}>
                {t('chat.jukebox.tuneOut', { defaultValue: 'Tune out' })}
              </button>
            ) : null}
          </>
        )}
      </div>
      {/* the slot the app's player is laid over (it lives outside the page so
          it keeps playing when you leave; see -chat.jukebox-player.ts) */}
      <div
        ref={jb.host}
        className={`chat-jbx-player ${styles.jbxSlot}${jb.videoHidden ? ' chat-jbx-player--audio' : ''}`}
        hidden={!jb.tunedIn}
      />
      <div className="chat-jbx-queue">
        {st.queue.map((e) => {
          const next = e.id === view.nextId;
          return (
            <div
              key={e.id}
              className={`chat-jbx-row ${styles.jbxRow}${next ? ' chat-jbx-row--next' : ''}`}
            >
              <img className="chat-jbx-qthumb" src={jbxThumb(e.id)} alt="" loading="lazy" />
              <div className={`chat-jbx-qmain ${styles.jbxQMain}`}>
                <span className="chat-jbx-title" title={e.ti || e.id}>
                  {e.ti || e.id}
                </span>
                <span className={`chat-jbx-meta ${styles.jbxMeta}`}>
                  {next ? (
                    <>
                      <b className="chat-jbx-next">
                        {t('chat.jukebox.upNext', { defaultValue: 'up next' })}
                      </b>
                      {' · '}
                    </>
                  ) : null}
                  {e.auto
                    ? `📻 ${e.why || t('chat.jukebox.autoFallback', { defaultValue: 'auto' })} · `
                    : ''}
                  {e.d ? `${fmtSecs(e.d)} · ` : ''}
                  {e.by}
                </span>
              </div>
              <button
                type="button"
                className={`chat-jbx-vote ${styles.jbxVote}`}
                disabled={!canSend}
                title={t('chat.jukebox.voteTitle', { defaultValue: 'Vote to play this next' })}
                aria-label={t('chat.jukebox.voteAria', {
                  count: e.votes ?? 0,
                  title: e.ti || e.id,
                  defaultValue_one: 'Vote for {{title}}, {{count}} vote',
                  defaultValue_other: 'Vote for {{title}}, {{count}} votes',
                })}
                onClick={() => jb.vote(e.id)}
              >
                ▲ {e.votes ?? 0}
              </button>
              {canSend && selfName && e.by === selfName ? (
                <button
                  type="button"
                  className="chat-jbx-unsub"
                  title={t('chat.jukebox.unsubTitle', { defaultValue: 'Remove your submission' })}
                  aria-label={t('chat.jukebox.unsubAria', {
                    defaultValue: 'Remove {{title}}',
                    title: e.ti || e.id,
                  })}
                  onClick={() => jb.unsub(e.id)}
                >
                  ×
                </button>
              ) : null}
            </div>
          );
        })}
        {st.history.length ? (
          <>
            <button
              type="button"
              className="chat-jbx-histbtn"
              aria-expanded={jb.histOpen}
              onClick={jb.toggleHistory}
            >
              {jb.histOpen ? '▾' : '▸'}{' '}
              {t('chat.jukebox.recentlyPlayed', {
                defaultValue: 'Recently played ({{count}})',
                count: st.history.length,
              })}
            </button>
            {jb.histOpen
              ? st.history.map((h, i) => (
                  <div
                    key={`${h.id}:${i}`}
                    className={`chat-jbx-row chat-jbx-row--hist ${styles.jbxRow}`}
                  >
                    <img className="chat-jbx-qthumb" src={jbxThumb(h.id)} alt="" loading="lazy" />
                    <div className={`chat-jbx-qmain ${styles.jbxQMain}`}>
                      <span className="chat-jbx-title" title={h.ti || h.id}>
                        {h.ti || h.id}
                      </span>
                      <span className={`chat-jbx-meta ${styles.jbxMeta}`}>{h.by || ''}</span>
                    </div>
                    {canSend ? (
                      <button
                        type="button"
                        className={`chat-jbx-vote ${styles.jbxVote}`}
                        title={t('chat.jukebox.requeueTitle', { defaultValue: 'Queue it again' })}
                        aria-label={t('chat.jukebox.requeueAria', {
                          defaultValue: 'Queue {{title}} again',
                          title: h.ti || h.id,
                        })}
                        onClick={() =>
                          void jb.pick({ id: h.id, title: h.ti, duration: h.d ?? undefined })
                        }
                      >
                        ↻
                      </button>
                    ) : null}
                  </div>
                ))
              : null}
          </>
        ) : null}
      </div>
    </div>
  );
}

/** the picker a search opens (chat.js's video cards) */
export function JukeboxSearch({
  jb,
  initial,
  onClose,
}: {
  jb: Jukebox;
  initial: { results: JbxResult[]; q: string };
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const [q, setQ] = useState(initial.q);
  const [results, setResults] = useState(initial.results);
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const search = async (e: FormEvent) => {
    e.preventDefault();
    const text = q.trim();
    if (!text || busy) return;
    setBusy(true);
    setNote(t('chat.jukebox.searching', { defaultValue: 'Searching…' }));
    const r = await lookUp(jb, text);
    setBusy(false);
    setResults(r.results);
    setNote(r.results.length ? null : (r.error ?? null));
  };
  return (
    <div
      className="chat-settings-overlay"
      onClick={(e) => e.target === e.currentTarget && onClose()}
    >
      <div
        className="chat-settings-modal chat-jbx-search-modal"
        role="dialog"
        aria-modal="true"
        aria-label={t('chat.jukebox.searchAria', { defaultValue: 'Add to the jukebox' })}
        onKeyDown={(e) => e.key === 'Escape' && onClose()}
      >
        <h3 className="chat-settings-title">
          ♫ {t('chat.jukebox.searchTitle', { defaultValue: 'Add to the jukebox' })}
        </h3>
        <form className="chat-jbx-searchform" onSubmit={(e) => void search(e)}>
          <input
            className="chat-input"
            type="text"
            maxLength={200}
            placeholder={t('chat.jukebox.searchPlaceholder', {
              defaultValue: 'Search YouTube, or paste a link…',
            })}
            aria-label={t('chat.jukebox.searchInputAria', {
              defaultValue: 'Search YouTube, or paste a link',
            })}
            autoComplete="off"
            autoFocus
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
          <button type="submit" className="chat-send-btn" disabled={busy}>
            {t('common.action.search', { defaultValue: 'Search' })}
          </button>
        </form>
        <div className="chat-jbx-searchgrid">
          {note ? <div className="chat-jbx-meta">{note}</div> : null}
          {results.map((r) => {
            const views = fmtViews(r.views);
            return (
              <button
                key={r.id}
                type="button"
                className="chat-jbx-vcard"
                aria-label={t('chat.jukebox.addResultAria', {
                  defaultValue: 'Add {{title}}',
                  title: r.title || r.id,
                })}
                onClick={() => {
                  void jb.pick(r);
                  onClose();
                }}
              >
                <div className="chat-jbx-vthumb">
                  <img src={jbxThumb(r.id)} alt="" loading="lazy" />
                  <span className="chat-jbx-vplay">▶</span>
                  {r.duration ? <span className="chat-jbx-vdur">{fmtSecs(r.duration)}</span> : null}
                </div>
                <div className="chat-jbx-vinfo">
                  <div className="chat-jbx-vtitle" title={r.title || r.id}>
                    {r.title || r.id}
                  </div>
                  <div className="chat-jbx-vchannel">
                    {[
                      r.channel,
                      views
                        ? t('chat.jukebox.views', {
                            count: Number(r.views) || 0,
                            views,
                            defaultValue_one: '{{views}} view',
                            defaultValue_other: '{{views}} views',
                          })
                        : '',
                    ]
                      .filter(Boolean)
                      .join(' · ')}
                  </div>
                </div>
              </button>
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
