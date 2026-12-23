/**
 * lyrics while it plays. synced ones follow the song: word-by-word karaoke
 * fill when available, the active line lit and centered, the next line
 * previewed, duet alignment (v1/v2), background vocals, AI translation and
 * romanisation, and a live timing-offset editor that saves to file + .lrc.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { type CSSProperties, useEffect, useMemo, useRef, useState } from 'react';

import { visiting } from '@/platform/share-visit';

import type { PlayerState } from '../../-engine/engine';

import {
  type LyricWord,
  activeLine,
  applyPreviewOffset,
  hasNonLatinScript,
  hasSubLines,
  hasWordSync,
  parseLrc,
  stanzas,
  wordProgress,
} from '../../-lib/lyrics';
import {
  type LyricsTranslateLine,
  lyricsQuery,
  lyricsSourcesQuery,
  saveTrackLyricsOffset,
  translateTrackLyrics,
} from '../../-player.api';
import s from './music-view.module.css';
import { getEngine } from './use-player';

const SOURCE: Record<string, string> = {
  sidecar: 'From the lyrics file beside this song',
  embedded: "From this song's own tags",
  lrclib: 'From LRCLIB',
  paxsenix: 'From Paxsenix',
  lyricsplus: 'From LyricsPlus',
  betterlyrics: 'From BetterLyrics',
  lrcred: 'From lrc.red',
  netease: 'From NetEase',
  musixmatch: 'From Musixmatch',
  whisper: 'Transcribed locally with Whisper',
};

/** you scrolled: following waits this long */
const HANDS_OFF_MS = 4000;

/** this browser hides the translation under each line */
const HIDE_SUB_KEY = 'soulsync.lyrics.hideTranslation';

function readHideSub(): boolean {
  try {
    return window.localStorage.getItem(HIDE_SUB_KEY) === '1';
  } catch {
    return false;
  }
}

function formatOffset(ms: number): string {
  if (ms === 0) return '0.0s';
  const sign = ms > 0 ? '+' : '';
  return `${sign}${(ms / 1000).toFixed(1)}s`;
}

function KaraokeWords({
  words,
  nextLineTime,
  now,
  active,
  sung,
  onSeek,
}: {
  words: readonly LyricWord[];
  nextLineTime: number;
  now: number;
  active: boolean;
  sung: boolean;
  onSeek: (time: number) => void;
}) {
  return (
    <>
      {words.map((word, idx) => {
        const fallbackEnd = idx + 1 < words.length ? words[idx + 1].time : nextLineTime;
        const pct = sung
          ? 100
          : active
            ? Math.round(wordProgress(word, fallbackEnd, now) * 100)
            : 0;
        const wordState = pct >= 100 ? 'done' : pct > 0 ? 'now' : 'wait';
        return (
          <span
            key={`${word.time}-${idx}`}
            className={s.lyricsWord}
            data-word-state={wordState}
            style={{ '--word-fill': `${pct}%` } as CSSProperties}
            onClick={(ev) => {
              ev.stopPropagation();
              onSeek(word.time);
            }}
          >
            {word.text}
          </span>
        );
      })}
    </>
  );
}

export function LyricsPanel({ state }: { state: PlayerState }) {
  const item = state.item;
  const trackId = item?.type === 'track' ? item.id : null;
  const queryClient = useQueryClient();
  const lyrics = useQuery({
    ...lyricsQuery(trackId ?? '', item?.missing ? item : null),
    enabled: !!trackId,
  });
  // someone else's, or a song that isn't in the library: read, not changed
  const guest = visiting() || !!item?.missing;
  const sources = useQuery({ ...lyricsSourcesQuery(), enabled: !!trackId && !guest });

  const [offsetMs, setOffsetMs] = useState(0);
  const [showOffset, setShowOffset] = useState(false);
  const [savingOffset, setSavingOffset] = useState(false);
  const [offsetMsg, setOffsetMsg] = useState<string | null>(null);

  const [aiTrans, setAiTrans] = useState<Record<number, string>>({});
  const [showAiTrans, setShowAiTrans] = useState(false);
  const [busyTrans, setBusyTrans] = useState(false);

  const [romLines, setRomLines] = useState<Record<number, string>>({});
  const [showRom, setShowRom] = useState(false);
  const [busyRom, setBusyRom] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  // Reset per-track interactive state when the song changes.
  useEffect(() => {
    setOffsetMs(0);
    setShowOffset(false);
    setOffsetMsg(null);
    setAiTrans({});
    setShowAiTrans(false);
    setRomLines({});
    setShowRom(false);
    setActionError(null);
  }, [trackId]);

  const rawLines = useMemo(
    () => parseLrc(lyrics.data?.enhanced || lyrics.data?.synced),
    [lyrics.data?.enhanced, lyrics.data?.synced],
  );
  const lines = useMemo(() => applyPreviewOffset(rawLines, offsetMs), [rawLines, offsetMs]);
  const plain = useMemo(
    () => (lines.length ? [] : stanzas(lyrics.data?.plain)),
    [lines.length, lyrics.data?.plain],
  );

  const now = state.position + 0.15;
  const at = activeLine(lines, now);
  const box = useRef<HTMLDivElement>(null);
  const [handsOff, setHandsOff] = useState(0);
  const programmatic = useRef(false);
  const [hideSub, setHideSub] = useState(readHideSub);
  const subs = hasSubLines(lines);
  const wordSynced = hasWordSync(lines);
  const nonLatin = hasNonLatinScript(lines);
  const aiConfigured = sources.data?.ai?.configured === true;

  const toggleSub = () => {
    const next = !hideSub;
    setHideSub(next);
    try {
      window.localStorage.setItem(HIDE_SUB_KEY, next ? '1' : '0');
    } catch {
      // private window: it holds for this page
    }
  };

  async function requestOverlay(mode: 'translate' | 'romanise') {
    if (!trackId || !lines.length) return;
    if (mode === 'translate' && Object.keys(aiTrans).length > 0) {
      setShowAiTrans((prev) => !prev);
      return;
    }
    if (mode === 'romanise' && Object.keys(romLines).length > 0) {
      setShowRom((prev) => !prev);
      return;
    }
    setActionError(null);
    if (mode === 'translate') setBusyTrans(true);
    else setBusyRom(true);
    try {
      const res = await translateTrackLyrics(trackId, {
        lines: rawLines.map((l) => l.text),
        mode,
      });
      if (!res.success || !res.lines) {
        setActionError(res.error || 'Could not process lyrics.');
        return;
      }
      const mapped: Record<number, string> = {};
      for (const entry of res.lines as LyricsTranslateLine[]) {
        const val = mode === 'translate' ? entry.translation : entry.romanisation;
        if (val) mapped[entry.index] = val;
      }
      if (mode === 'translate') {
        setAiTrans(mapped);
        setShowAiTrans(true);
      } else {
        setRomLines(mapped);
        setShowRom(true);
      }
    } catch {
      setActionError('Could not reach lyrics translation service.');
    } finally {
      if (mode === 'translate') setBusyTrans(false);
      else setBusyRom(false);
    }
  }

  async function commitOffset() {
    if (!trackId || offsetMs === 0) return;
    setSavingOffset(true);
    setOffsetMsg(null);
    setActionError(null);
    try {
      const res = await saveTrackLyricsOffset(trackId, {
        offset_ms: offsetMs,
        synced: lyrics.data?.synced,
        enhanced: lyrics.data?.enhanced,
      });
      if (!res.success) {
        setActionError(res.error || 'Could not save timing offset.');
        return;
      }
      setOffsetMs(0);
      setOffsetMsg('Timing saved to file and .lrc');
      await queryClient.invalidateQueries({ queryKey: ['player', 'lyrics', trackId] });
    } catch {
      setActionError('Could not save timing offset.');
    } finally {
      setSavingOffset(false);
    }
  }

  useEffect(() => {
    if (at < 0 || Date.now() < handsOff) return;
    const el = box.current?.querySelector<HTMLElement>(`[data-line="${at}"]`);
    if (!el || !box.current) return;
    programmatic.current = true;
    box.current.scrollTo({
      top: el.offsetTop - box.current.clientHeight / 2 + el.clientHeight / 2,
      behavior: 'smooth',
    });
    const t = window.setTimeout(() => (programmatic.current = false), 600);
    return () => window.clearTimeout(t);
  }, [at, handsOff]);

  if (!trackId) return null;
  if (lyrics.isLoading)
    return (
      <div className={s.lyricsEmpty}>
        <span className={s.lyricsLoading} aria-hidden="true" />
        Finding the lyrics…
      </div>
    );
  const data = lyrics.data;
  if (!data?.success || (!lines.length && !plain.length))
    return (
      <div className={s.lyricsEmpty}>
        {data?.retryable
          ? 'The lyrics service is busy. They’ll be tried again next time.'
          : 'No lyrics for this song.'}
      </div>
    );

  const seekTo = (t: number) => {
    setHandsOff(0);
    getEngine().seek(t);
  };

  return (
    <div
      ref={box}
      className={s.lyrics}
      data-synced={lines.length ? 'true' : undefined}
      data-word-sync={wordSynced ? 'true' : undefined}
      onScroll={() => {
        if (!programmatic.current) setHandsOff(Date.now() + HANDS_OFF_MS);
      }}
    >
      {lines.length ? (
        <div className={s.lyricsLines}>
          {lines.map((line, i) => {
            const lineState =
              i === at ? 'now' : i === at + 1 ? 'next' : i < at ? 'sung' : undefined;
            const nextLineTime = i + 1 < lines.length ? lines[i + 1].time : line.time + 4;
            return (
              <button
                key={`${line.time}-${i}`}
                type="button"
                className={s.lyricsLine}
                data-line={i}
                data-state={lineState}
                data-agent={line.agent}
                data-gap={line.text || line.bg ? undefined : 'true'}
                onClick={() => seekTo(line.time)}
                tabIndex={-1}
              >
                {line.words?.length ? (
                  <KaraokeWords
                    words={line.words}
                    nextLineTime={nextLineTime}
                    now={now}
                    active={i === at}
                    sung={i < at}
                    onSeek={seekTo}
                  />
                ) : (
                  line.text || (line.bg ? '' : '♪')
                )}
                {line.bg ? (
                  <span className={s.lyricsBg}>
                    {line.bg.words?.length ? (
                      <KaraokeWords
                        words={line.bg.words}
                        nextLineTime={nextLineTime}
                        now={now}
                        active={i === at}
                        sung={i < at}
                        onSeek={seekTo}
                      />
                    ) : (
                      line.bg.text
                    )}
                  </span>
                ) : null}
                {showRom && romLines[i] ? <span className={s.lyricsRom}>{romLines[i]}</span> : null}
                {showAiTrans && aiTrans[i] ? (
                  <span className={s.lyricsSub}>{aiTrans[i]}</span>
                ) : null}
                {!hideSub && line.sub?.length
                  ? line.sub.map((t, j) => (
                      <span key={j} className={s.lyricsSub}>
                        {t}
                      </span>
                    ))
                  : null}
              </button>
            );
          })}
        </div>
      ) : (
        <div className={s.lyricsPlain}>
          {plain.map((stanza, i) => (
            <p key={i}>
              {stanza.map((l, j) => (
                <span key={j}>{l}</span>
              ))}
            </p>
          ))}
        </div>
      )}
      <div className={s.lyricsSource}>
        <div className={s.lyricsControls}>
          {data.source ? <span>{SOURCE[data.source] ?? ''}</span> : null}
          {subs ? (
            <button
              type="button"
              className={s.lyricsSubToggle}
              aria-pressed={!hideSub}
              onClick={toggleSub}
            >
              {hideSub ? 'Show translation' : 'Hide translation'}
            </button>
          ) : null}
          {lines.length && nonLatin && !guest ? (
            <button
              type="button"
              className={s.lyricsSubToggle}
              aria-pressed={showRom}
              disabled={busyRom}
              onClick={() => void requestOverlay('romanise')}
            >
              {busyRom ? 'Romanising…' : showRom ? 'Hide romanisation' : 'Romanise'}
            </button>
          ) : null}
          {lines.length && aiConfigured ? (
            <button
              type="button"
              className={s.lyricsSubToggle}
              aria-pressed={showAiTrans}
              disabled={busyTrans}
              onClick={() => void requestOverlay('translate')}
            >
              {busyTrans ? 'Translating…' : showAiTrans ? 'Hide AI translation' : 'Translate'}
            </button>
          ) : null}
          {lines.length && !guest ? (
            <button
              type="button"
              className={s.lyricsSubToggle}
              aria-pressed={showOffset}
              onClick={() => {
                setShowOffset((prev) => !prev);
                setOffsetMsg(null);
              }}
            >
              Sync
            </button>
          ) : null}
        </div>
        {showOffset && lines.length ? (
          <div className={s.lyricsOffsetBar} role="group" aria-label="Lyrics timing offset">
            <button
              type="button"
              className={s.lyricsSubToggle}
              onClick={() => setOffsetMs((v) => v - 500)}
            >
              -0.5s
            </button>
            <button
              type="button"
              className={s.lyricsSubToggle}
              onClick={() => setOffsetMs((v) => v - 100)}
            >
              -0.1s
            </button>
            <span className={s.lyricsOffsetValue}>{formatOffset(offsetMs)}</span>
            <button
              type="button"
              className={s.lyricsSubToggle}
              onClick={() => setOffsetMs((v) => v + 100)}
            >
              +0.1s
            </button>
            <button
              type="button"
              className={s.lyricsSubToggle}
              onClick={() => setOffsetMs((v) => v + 500)}
            >
              +0.5s
            </button>
            {offsetMs !== 0 ? (
              <>
                <button type="button" className={s.lyricsSubToggle} onClick={() => setOffsetMs(0)}>
                  Reset
                </button>
                <button
                  type="button"
                  className={s.lyricsSubToggle}
                  disabled={savingOffset}
                  onClick={() => void commitOffset()}
                >
                  {savingOffset ? 'Saving…' : 'Save to file'}
                </button>
              </>
            ) : null}
          </div>
        ) : null}
        {offsetMsg ? <p className={s.lyricsOffsetMsg}>{offsetMsg}</p> : null}
        {actionError ? <p className={s.lyricsOffsetMsg}>{actionError}</p> : null}
      </div>
    </div>
  );
}
