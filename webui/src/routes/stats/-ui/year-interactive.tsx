import { useEffect, useMemo, useState, type CSSProperties, type MouseEvent } from 'react';

import type { ArtistTradingCard } from '../-year.persona';
import type { YearInListening } from '../-year.types';

import { prefersReducedMotion } from '../-year.animation';
import { buildYearCardModel, DEFAULT_YEAR_CARD_OPTIONS, drawYearCard } from '../-year.card';
import { describeListeningTime, formatStoryDate } from '../-year.helpers';
import {
  buildSongQuiz,
  buildTradingCards,
  deriveListeningAge,
  deriveListeningPersona,
} from '../-year.persona';
import { FramedMusicVideo, TiltGlassCard } from './year-cinema';
import styles from './year-story.module.css';

const SPRINT_COLORS = ['#f43f5e', '#38bdf8', '#facc15', '#a855f7', '#34d399'];

/**
 * Animated month-by-month Top Artist Sprint bar-chart race.
 * Steps through every month of the year so you can watch your top 5 artists
 * overtake each other before crowning your #1.
 */
export function ArtistSprintSlide({ year }: { year: YearInListening }) {
  const frames = year.artist_sprint ?? [];
  const reduced = prefersReducedMotion();
  const [frameIdx, setFrameIdx] = useState(() => (reduced ? Math.max(0, frames.length - 1) : 0));
  const [running, setRunning] = useState(!reduced);

  const artByArtist = useMemo(() => {
    const map = new Map<string, string | null>();
    for (const a of year.top_artists ?? []) {
      map.set(a.name.toLowerCase(), a.image_url ?? null);
    }
    return map;
  }, [year.top_artists]);

  const colorByArtist = useMemo(() => {
    const map = new Map<string, string>();
    (year.top_artists ?? []).forEach((a, idx) => {
      map.set(a.name.toLowerCase(), SPRINT_COLORS[idx % SPRINT_COLORS.length]);
    });
    return map;
  }, [year.top_artists]);

  useEffect(() => {
    if (!running || frames.length <= 1) return;
    const id = window.setInterval(() => {
      setFrameIdx((prev) => {
        if (prev >= frames.length - 1) {
          setRunning(false);
          return prev;
        }
        return prev + 1;
      });
    }, 650);
    return () => window.clearInterval(id);
  }, [running, frames.length]);

  const current = frames[Math.min(frameIdx, Math.max(0, frames.length - 1))];
  const sorted = useMemo(() => {
    if (!current) return [];
    return [...current.entries].sort(
      (a, b) => b.cumulative - a.cumulative || a.name.localeCompare(b.name),
    );
  }, [current]);

  const maxCum = Math.max(1, sorted[0]?.cumulative ?? 1);
  const leader = sorted[0];
  const prevFrame = frameIdx > 0 ? frames[frameIdx - 1] : null;
  const prevLeader = useMemo(() => {
    if (!prevFrame) return null;
    const top = [...prevFrame.entries].sort(
      (a, b) => b.cumulative - a.cumulative || a.name.localeCompare(b.name),
    )[0];
    return top && top.cumulative > 0 ? top.name : null;
  }, [prevFrame]);
  const leadChanged = Boolean(
    prevLeader && leader && leader.cumulative > 0 && prevLeader !== leader.name,
  );
  const finished = frames.length > 0 && frameIdx >= frames.length - 1;
  const racePct = frames.length > 1 ? Math.round((frameIdx / (frames.length - 1)) * 100) : 100;

  const replay = () => {
    setFrameIdx(0);
    setRunning(true);
  };

  return (
    <div className={styles.slide}>
      <p className={styles.kicker}>Top artist sprint</p>
      <div className={styles.sprintTitleRow}>
        <h2 className={styles.heroSmall}>{current?.label ?? 'The Race for #1'}</h2>
        {leadChanged ? (
          <span className={styles.leadChangeBadge}>⚡ LEAD CHANGE</span>
        ) : finished ? (
          <span className={styles.finishFlagBadge}>🏁 FINAL STANDINGS</span>
        ) : null}
      </div>
      <p className={styles.lede}>
        {leader && leader.cumulative > 0
          ? `${leader.name} leads the pack with ${leader.cumulative.toLocaleString()} cumulative plays.`
          : 'Watch how your top five artists battled across the year.'}
      </p>

      <div className={styles.sprintTrack} role="region" aria-label="Top artist sprint race">
        <div className={styles.sprintProgressStrip} aria-hidden="true">
          <span style={{ width: `${racePct}%` }} />
        </div>
        {sorted.map((entry, idx) => {
          const pct = Math.max(6, Math.round((entry.cumulative / maxCum) * 100));
          const color = colorByArtist.get(entry.name.toLowerCase()) ?? SPRINT_COLORS[0];
          const art = artByArtist.get(entry.name.toLowerCase());
          return (
            <div
              key={entry.name}
              className={`${styles.sprintRow}${idx === 0 && entry.cumulative > 0 ? ` ${styles.sprintLeader}` : ''}`}
            >
              <span className={styles.sprintRank}>{idx === 0 ? '👑' : idx + 1}</span>
              <span className={styles.sprintAvatar}>
                {art ? (
                  <img src={art} alt="" loading="lazy" />
                ) : (
                  <span>{entry.name.slice(0, 1).toUpperCase()}</span>
                )}
              </span>
              <div className={styles.sprintBarCol}>
                <div className={styles.sprintLabelRow}>
                  <span className={styles.sprintName}>{entry.name}</span>
                  <span className={styles.sprintScore}>
                    {entry.cumulative.toLocaleString()}
                    {entry.monthly > 0 ? <em> +{entry.monthly}</em> : null}
                  </span>
                </div>
                <div className={styles.sprintBarTrack}>
                  <div
                    className={styles.sprintBarFill}
                    style={{
                      width: `${pct}%`,
                      background: `linear-gradient(90deg, ${color}, color-mix(in srgb, ${color} 68%, #ffffff))`,
                    }}
                  />
                </div>
              </div>
            </div>
          );
        })}
      </div>

      <div className={styles.sprintControls}>
        <button
          type="button"
          className={styles.sprintAction}
          onClick={() => (frameIdx >= frames.length - 1 ? replay() : setRunning((r) => !r))}
        >
          {frameIdx >= frames.length - 1 ? '↻ Replay race' : running ? '⏸ Pause race' : '▶ Resume'}
        </button>
        <div className={styles.sprintTimeline} role="tablist" aria-label="Race months">
          {frames.map((fr, idx) => (
            <button
              key={fr.month}
              type="button"
              role="tab"
              aria-selected={idx === frameIdx}
              aria-label={`Jump race to ${fr.label}`}
              className={`${styles.sprintMonthDot}${idx === frameIdx ? ` ${styles.sprintMonthActive}` : ''}${
                idx < frameIdx ? ` ${styles.sprintMonthDone}` : ''
              }`}
              onClick={() => {
                setRunning(false);
                setFrameIdx(idx);
              }}
            >
              <span>{fr.label.slice(0, 3)}</span>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}

/** Single 3D mouse-tilting holographic trading card with click-to-flip back stats. */
function HoloTradingCard({
  card,
  forceFlipped,
  activeVideo,
  onSelectVideo,
}: {
  card: ArtistTradingCard;
  forceFlipped: boolean;
  activeVideo: boolean;
  onSelectVideo: (artist: string, title?: string | null) => void;
}) {
  const [flipped, setFlipped] = useState(false);
  const [tilt, setTilt] = useState({ rx: 0, ry: 0, mx: 50, my: 50 });

  useEffect(() => {
    setFlipped(forceFlipped);
  }, [forceFlipped]);

  const handleMove = (e: MouseEvent<HTMLDivElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const px = (e.clientX - rect.left) / Math.max(1, rect.width);
    const py = (e.clientY - rect.top) / Math.max(1, rect.height);
    setTilt({
      rx: (0.5 - py) * 18,
      ry: (px - 0.5) * 20,
      mx: Math.round(px * 100),
      my: Math.round(py * 100),
    });
  };

  const resetTilt = () => setTilt({ rx: 0, ry: 0, mx: 50, my: 50 });

  const cardStyle = {
    ['--card-accent' as string]: card.accent,
    ['--card-secondary' as string]: card.secondary,
    ['--mx' as string]: `${tilt.mx}%`,
    ['--my' as string]: `${tilt.my}%`,
    transform: `perspective(900px) rotateX(${tilt.rx}deg) rotateY(${tilt.ry}deg)`,
  } as CSSProperties;

  return (
    <div
      className={styles.holoCardOuter}
      onMouseMove={handleMove}
      onMouseLeave={resetTilt}
      style={cardStyle}
    >
      <div
        className={`${styles.holoCardInner}${flipped ? ` ${styles.holoCardFlipped}` : ''}`}
        role="button"
        tabIndex={0}
        aria-pressed={flipped}
        aria-label={`${card.name} ${card.rarity} trading card. Press to flip for stats.`}
        onClick={() => setFlipped((f) => !f)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            setFlipped((f) => !f);
          }
        }}
      >
        {/* Front Face */}
        <div className={styles.holoFaceFront}>
          <div className={styles.holoGlare} aria-hidden="true" />
          <div className={styles.holoTopRow}>
            <span className={styles.holoRarity}>{card.rarity}</span>
            <span className={styles.holoPower}>PWR {card.power}</span>
          </div>
          <div className={styles.holoPortrait}>
            {card.imageUrl ? (
              <img src={card.imageUrl} alt={card.name} loading="lazy" />
            ) : (
              <div className={styles.holoFallback}>{card.name.slice(0, 1).toUpperCase()}</div>
            )}
            <span className={styles.holoRankPill}>#{card.rank}</span>
          </div>
          <div className={styles.holoNameBlock}>
            <strong className={styles.holoName}>{card.name}</strong>
            <span className={styles.holoSub}>{card.plays.toLocaleString()} plays</span>
          </div>
          <div className={styles.holoFooter}>
            <span>{card.edition}</span>
            <span>Tap to flip ↻</span>
          </div>
        </div>

        {/* Back Face */}
        <div className={styles.holoFaceBack}>
          <div className={styles.holoTopRow}>
            <span className={styles.holoRarity}>#{card.rank} STATS</span>
            <span className={styles.holoPower}>{card.sharePct}% SHARE</span>
          </div>
          <strong className={styles.holoBackTitle}>{card.name}</strong>
          <dl className={styles.holoStatList}>
            <div>
              <dt>Plays</dt>
              <dd>{card.plays.toLocaleString()}</dd>
            </div>
            <div>
              <dt>Months at #1</dt>
              <dd>{card.monthsOnTop}</dd>
            </div>
            {card.topTrack ? (
              <div>
                <dt>Signature Track</dt>
                <dd>{card.topTrack}</dd>
              </div>
            ) : null}
          </dl>
          <button
            type="button"
            className={`${styles.holoMvBtn}${activeVideo ? ` ${styles.holoMvBtnActive}` : ''}`}
            onClick={(e) => {
              e.stopPropagation();
              onSelectVideo(card.name, card.topTrack);
            }}
          >
            {activeVideo ? '🎬 Previewing MV' : '🎬 Watch Official MV'}
          </button>
        </div>
      </div>
    </div>
  );
}

/** Collectible 3D Holographic Artist Trading Cards showcase. */
export function TradingCardsSlide({
  year,
  videoEnabled,
  onPauseSoundtrack,
}: {
  year: YearInListening;
  videoEnabled: boolean;
  onPauseSoundtrack?: () => void;
}) {
  const cards = useMemo(() => buildTradingCards(year), [year]);
  const [allFlipped, setAllFlipped] = useState(false);
  const [previewMv, setPreviewMv] = useState<{ artist: string; title?: string | null } | null>(
    null,
  );
  return (
    <div className={styles.slide}>
      <p className={styles.kicker}>Collector&apos;s edition</p>
      <div className={styles.cardsTitleBar}>
        <h2 className={styles.heroSmall}>Your Top 5 Trading Cards</h2>
        <button
          type="button"
          className={styles.flipAllBtn}
          onClick={() => setAllFlipped((f) => !f)}
        >
          {allFlipped ? '↻ Show Fronts' : '↻ Flip All Cards'}
        </button>
      </div>
      <p className={styles.lede}>
        Tilt for holographic foil, tap any card to flip for deep stats, or preview their official
        music video.
      </p>
      <div className={styles.holoDeck}>
        {cards.map((card) => (
          <HoloTradingCard
            key={card.name}
            card={card}
            forceFlipped={allFlipped}
            activeVideo={previewMv?.artist.toLowerCase() === card.name.toLowerCase()}
            onSelectVideo={(artist, title) => setPreviewMv({ artist, title })}
          />
        ))}
      </div>
      {previewMv && videoEnabled ? (
        <div className={styles.cardMvDrawer}>
          <FramedMusicVideo
            artist={previewMv.artist}
            title={previewMv.title}
            enabled={videoEnabled}
            compact
            onPauseSoundtrack={onPauseSoundtrack}
            onClose={() => setPreviewMv(null)}
          />
        </div>
      ) : null}
    </div>
  );
}

/** Interactive "Guess Your #1 Song" trivia game before the #1 Track reveal. */
export function SongQuizSlide({
  year,
  onRevealNext,
}: {
  year: YearInListening;
  onRevealNext: () => void;
}) {
  const quiz = useMemo(() => buildSongQuiz(year), [year]);
  const [picked, setPicked] = useState<number | null>(null);
  if (!quiz) return null;

  const answered = picked !== null;
  const correct = picked === quiz.winnerIndex;
  const winner = quiz.options[quiz.winnerIndex];

  return (
    <div className={styles.slide}>
      <p className={styles.kicker}>Quick check before the reveal</p>
      <h2 className={styles.heroSmall}>Guess your #1 song</h2>
      <p className={styles.lede}>{quiz.clue}</p>

      {answered && correct ? (
        <div className={styles.confettiBurst} aria-hidden="true">
          {Array.from({ length: 18 }, (_, i) => (
            <span
              key={i}
              className={styles.confettiBit}
              style={{
                ['--c-idx' as string]: i,
                ['--c-color' as string]: SPRINT_COLORS[i % SPRINT_COLORS.length],
              }}
            />
          ))}
        </div>
      ) : null}

      <div className={styles.quizGrid}>
        {quiz.options.map((opt, idx) => {
          const isPicked = picked === idx;
          const showCorrect = answered && opt.isWinner;
          const showWrong = answered && isPicked && !opt.isWinner;
          const maxQuizPlays = Math.max(1, winner.plays);
          const pct = Math.max(12, Math.round((opt.plays / maxQuizPlays) * 100));
          const letter = String.fromCharCode(65 + idx);
          return (
            <button
              key={`${opt.name}-${idx}`}
              type="button"
              className={`${styles.quizOption}${showCorrect ? ` ${styles.quizCorrect}` : ''}${
                showWrong ? ` ${styles.quizWrong}` : ''
              }`}
              disabled={answered}
              onClick={() => setPicked(idx)}
            >
              {answered ? (
                <span
                  className={styles.quizRevealBar}
                  style={{ width: `${pct}%` }}
                  aria-hidden="true"
                />
              ) : null}
              <span className={styles.quizLetter}>{letter}</span>
              <span className={styles.quizThumb}>
                {opt.imageUrl ? <img src={opt.imageUrl} alt="" loading="lazy" /> : <span>♪</span>}
              </span>
              <span className={styles.quizText}>
                <strong>{opt.name}</strong>
                <span>{opt.artist}</span>
              </span>
              {answered ? (
                <span className={styles.quizPlays}>{opt.plays.toLocaleString()} plays</span>
              ) : (
                <span className={styles.quizBadge}>Pick</span>
              )}
            </button>
          );
        })}
      </div>

      {answered ? (
        <div className={styles.quizResult}>
          <p className={styles.quizFeedback}>
            {correct
              ? `Nailed it! "${winner.name}" ran away with ${winner.plays.toLocaleString()} plays.`
              : `Close! It was "${winner.name}" with ${winner.plays.toLocaleString()} plays.`}
          </p>
          <button type="button" className={styles.openingCta} onClick={onRevealNext}>
            See your #1 song →
          </button>
        </div>
      ) : null}
    </div>
  );
}

/** Musical Time Machine: Listening Age, release-decade bars, and Intro/Outro year bookends. */
export function ListeningAgeSlide({ year }: { year: YearInListening }) {
  const age = useMemo(() => deriveListeningAge(year), [year]);
  const intro = year.intro_track;
  const outro = year.outro_track;
  const maxDecade = Math.max(1, ...(age?.decades.map((d) => d.plays) ?? [1]));

  return (
    <div className={styles.slide}>
      <p className={styles.kicker}>Musical time machine</p>
      {age ? (
        <>
          <div className={styles.ageDialWrap}>
            <div className={styles.ageDial}>
              <span className={styles.ageDialLabel}>LISTENING AGE</span>
              <strong className={styles.ageDialNumber}>{age.listeningAge}</strong>
              <span className={styles.ageDialYear}>Era {age.releaseYear}</span>
            </div>
            <div className={styles.ageCopy}>
              <h2 className={styles.heroSmall}>{age.eraTitle}</h2>
              <p className={styles.lede}>{age.eraBlurb}</p>
              <div className={styles.decadeBars}>
                {age.decades.map((d) => (
                  <div key={d.decade} className={styles.decadeRow}>
                    <span className={styles.decadeLabel}>{d.label}</span>
                    <span className={styles.decadeTrack}>
                      <span
                        className={styles.decadeFill}
                        style={{
                          width: `${Math.max(6, Math.round((d.plays / maxDecade) * 100))}%`,
                        }}
                      />
                    </span>
                    <span className={styles.decadeShare}>{Math.round(d.share * 100)}%</span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </>
      ) : (
        <h2 className={styles.heroSmall}>Bookends of your year</h2>
      )}

      {intro || outro ? (
        <div className={styles.bookendsGrid}>
          {intro ? (
            <div className={styles.bookendCard}>
              <span className={styles.bookendTag}>First play of the year</span>
              <strong>{intro.name}</strong>
              <span>
                {intro.artist}
                {intro.date ? ` · ${formatStoryDate(intro.date) ?? intro.date}` : ''}
              </span>
            </div>
          ) : null}
          {outro ? (
            <div className={styles.bookendCard}>
              <span className={styles.bookendTag}>Latest spin</span>
              <strong>{outro.name}</strong>
              <span>
                {outro.artist}
                {outro.date ? ` · ${formatStoryDate(outro.date) ?? outro.date}` : ''}
              </span>
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

/** Authentic thermal-paper Listening Receipt with instant 1-click PNG download. */
export function ReceiptSlide({ year }: { year: YearInListening }) {
  const tracks = (year.top_tracks ?? []).slice(0, 8);
  const persona = useMemo(() => deriveListeningPersona(year), [year]);
  const [saved, setSaved] = useState(false);

  const downloadReceipt = () => {
    const model = buildYearCardModel(year, {
      ...DEFAULT_YEAR_CARD_OPTIONS,
      layout: 'receipt',
      aspect: 'post',
      theme: 'midnight',
    });
    const canvas = document.createElement('canvas');
    canvas.width = model.width;
    canvas.height = model.height;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    drawYearCard(ctx, model, []);
    canvas.toBlob((blob) => {
      if (!blob) return;
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = model.filename;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 10_000);
      setSaved(true);
    }, 'image/png');
  };

  return (
    <div className={styles.slide}>
      <p className={styles.kicker}>Itemized summary</p>
      <h2 className={styles.heroSmall}>Your Listening Receipt</h2>

      <TiltGlassCard className={styles.receiptTilt} intensity={7}>
        <div className={styles.receiptPaper} aria-label="Your year listening receipt">
          <div className={styles.receiptHeader}>
            <strong>SOULSYNC RECORDS</strong>
            <span>{year.period.label.toUpperCase()}</span>
            <span>ORDER #{String(year.totals.plays).padStart(6, '0')}</span>
          </div>
          <div className={styles.receiptDivider} />
          <div className={styles.receiptCols}>
            <span>QTY &nbsp; ITEM</span>
            <span>PLAYS</span>
          </div>
          <ol className={styles.receiptItems}>
            {tracks.map((tr, idx) => (
              <li key={`${tr.name}-${idx}`}>
                <span className={styles.receiptItemLeft}>
                  <em>0{idx + 1}</em>
                  <span>
                    <b>{tr.name}</b>
                    <small>{tr.artist}</small>
                  </span>
                </span>
                <span className={styles.receiptItemRight}>{tr.plays.toLocaleString()}</span>
              </li>
            ))}
          </ol>
          <div className={styles.receiptDivider} />
          <div className={styles.receiptTotals}>
            <div>
              <span>SUBTOTAL TIME</span>
              <strong>{describeListeningTime(year.totals.minutes).toUpperCase()}</strong>
            </div>
            <div>
              <span>NEW DISCOVERIES</span>
              <strong>{(year.discoveries ?? []).length.toLocaleString()} ACTS</strong>
            </div>
            <div>
              <span>TOTAL PLAYS</span>
              <strong>{year.totals.plays.toLocaleString()}</strong>
            </div>
            <div>
              <span>SOUND STATUS</span>
              <strong>{persona.soundStatus.toUpperCase()}</strong>
            </div>
          </div>
          <div className={styles.receiptBarcode} aria-hidden="true">
            {Array.from({ length: 38 }, (_, i) => (
              <span
                key={i}
                style={{
                  width: `${(i * 13) % 4 === 0 ? 3 : (i * 7) % 3 === 0 ? 2 : 1}px`,
                }}
              />
            ))}
          </div>
          <p className={styles.receiptThanks}>OWNED BY YOU · PLAYED ON SOULSYNC</p>
        </div>
      </TiltGlassCard>

      <button type="button" className={styles.copyButton} onClick={downloadReceipt}>
        {saved ? 'Receipt saved!' : '⬇ Save receipt PNG'}
      </button>
    </div>
  );
}
