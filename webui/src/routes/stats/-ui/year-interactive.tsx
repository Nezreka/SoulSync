import { useEffect, useMemo, useRef, useState, type CSSProperties, type MouseEvent } from 'react';

import { dateLocale, useTranslation } from '@/i18n';

import type { ArtistTradingCard, DioramaSceneId } from '../-year.persona';
import type { YearInListening } from '../-year.types';

import { prefersReducedMotion } from '../-year.animation';
import { buildYearCardModel, DEFAULT_YEAR_CARD_OPTIONS, drawYearCard } from '../-year.card';
import { describeListeningTime, formatStoryDate } from '../-year.helpers';
import {
  buildSongQuiz,
  buildTradingCards,
  deriveListeningAge,
  deriveListeningPersona,
  deriveListeningPlaceDetail,
  deriveSoundStatusDetail,
  deriveYearBook,
  summarizeSeasons,
} from '../-year.persona';
import { ArtOr } from './year-art';
import { TiltGlassCard } from './year-cinema';
import styles from './year-story.module.css';

const SPRINT_COLORS = ['#f43f5e', '#38bdf8', '#facc15', '#a855f7', '#34d399'];

/**
 * Animated month-by-month Top Artist Sprint bar-chart race.
 * Steps through every month of the year so you can watch your top 5 artists
 * overtake each other before crowning your #1.
 */
export function ArtistSprintSlide({ year }: { year: YearInListening }) {
  const { t } = useTranslation();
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
      <p className={styles.kicker}>
        {t('stats.year.interactive.sprintKicker', { defaultValue: 'Top artist sprint' })}
      </p>
      <div className={styles.sprintTitleRow}>
        <h2 className={styles.heroSmall}>
          {current?.label ??
            t('stats.year.interactive.sprintTitle', { defaultValue: 'The Race for #1' })}
        </h2>
        {leadChanged ? (
          <span className={styles.leadChangeBadge}>
            {t('stats.year.interactive.sprintLeadChange', { defaultValue: '⚡ LEAD CHANGE' })}
          </span>
        ) : finished ? (
          <span className={styles.finishFlagBadge}>
            {t('stats.year.interactive.sprintFinalStandings', {
              defaultValue: '🏁 FINAL STANDINGS',
            })}
          </span>
        ) : null}
      </div>
      <p className={styles.lede}>
        {leader && leader.cumulative > 0
          ? t('stats.year.interactive.sprintLeaderLede', {
              count: leader.cumulative,
              name: leader.name,
              formatted: leader.cumulative.toLocaleString(dateLocale()),
              defaultValue: '{{name}} leads the pack with {{formatted}} cumulative plays.',
            })
          : t('stats.year.interactive.sprintLede', {
              defaultValue: 'Watch how your top five artists battled across the year.',
            })}
      </p>

      <div
        className={styles.sprintTrack}
        role="region"
        aria-label={t('stats.year.interactive.sprintRaceAria', {
          defaultValue: 'Top artist sprint race',
        })}
      >
        <div className={styles.sprintProgressStrip} aria-hidden="true">
          <span style={{ width: `${racePct}%` }} />
        </div>
        {leader && sorted[1] && leader.cumulative > 0 ? (
          <div className={styles.sprintTelemetryRow}>
            <span>
              {t('stats.year.interactive.sprintLeadMargin', { defaultValue: 'Lead margin:' })}{' '}
              <b>
                {t('stats.year.interactive.sprintLeadMarginValue', {
                  count: leader.cumulative - sorted[1].cumulative,
                  formatted: (leader.cumulative - sorted[1].cumulative).toLocaleString(
                    dateLocale(),
                  ),
                  defaultValue: '+{{formatted}} plays',
                })}
              </b>{' '}
              {t('stats.year.interactive.sprintLeadMarginOver', { defaultValue: 'over' })}{' '}
              {sorted[1].name}
            </span>
            <span>
              {t('stats.year.interactive.sprintMonth', {
                month: frameIdx + 1,
                total: frames.length,
                defaultValue: 'Month {{month}} of {{total}}',
              })}
            </span>
          </div>
        ) : null}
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
                <ArtOr src={art} fallback={<span>{entry.name.slice(0, 1).toUpperCase()}</span>} />
              </span>
              <div className={styles.sprintBarCol}>
                <div className={styles.sprintLabelRow}>
                  <span className={styles.sprintName}>{entry.name}</span>
                  <span className={styles.sprintScore}>
                    {entry.cumulative.toLocaleString(dateLocale())}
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
          {frameIdx >= frames.length - 1
            ? t('stats.year.interactive.sprintReplay', { defaultValue: '↻ Replay race' })
            : running
              ? t('stats.year.interactive.sprintPause', { defaultValue: '⏸ Pause race' })
              : t('stats.year.interactive.sprintResume', { defaultValue: '▶ Resume' })}
        </button>
        <div
          className={styles.sprintTimeline}
          role="tablist"
          aria-label={t('stats.year.interactive.sprintMonthsAria', {
            defaultValue: 'Race months',
          })}
        >
          {frames.map((fr, idx) => (
            <button
              key={fr.month}
              type="button"
              role="tab"
              aria-selected={idx === frameIdx}
              aria-label={t('stats.year.interactive.sprintJumpAria', {
                month: fr.label,
                defaultValue: 'Jump race to {{month}}',
              })}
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
  const { t } = useTranslation();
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
        aria-label={t('stats.year.interactive.cardAria', {
          name: card.name,
          rarity: card.rarity,
          defaultValue: '{{name}} {{rarity}} trading card. Press to flip for stats.',
        })}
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
            <span className={styles.holoPower}>
              {t('stats.year.interactive.cardPower', {
                power: card.power,
                defaultValue: 'PWR {{power}}',
              })}
            </span>
          </div>
          <div className={styles.holoPortrait}>
            <ArtOr
              src={card.imageUrl}
              alt={card.name}
              fallback={
                <div className={styles.holoFallback}>{card.name.slice(0, 1).toUpperCase()}</div>
              }
            />
            <span className={styles.holoRankPill}>#{card.rank}</span>
          </div>
          <div className={styles.holoNameBlock}>
            <strong className={styles.holoName}>{card.name}</strong>
            <span className={styles.holoSub}>
              {t('stats.year.interactive.cardPlays', {
                count: card.plays,
                formatted: card.plays.toLocaleString(dateLocale()),
                defaultValue: '{{formatted}} plays',
              })}
            </span>
          </div>
          <div className={styles.holoFooter}>
            <span>{card.edition}</span>
            <span>
              {t('stats.year.interactive.cardFlipHint', { defaultValue: 'Tap to flip ↻' })}
            </span>
          </div>
        </div>

        {/* Back Face */}
        <div className={styles.holoFaceBack}>
          <div className={styles.holoTopRow}>
            <span className={styles.holoRarity}>
              {t('stats.year.interactive.cardRankStats', {
                rank: card.rank,
                defaultValue: '#{{rank}} STATS',
              })}
            </span>
            <span className={styles.holoPower}>
              {t('stats.year.interactive.cardShare', {
                pct: card.sharePct,
                defaultValue: '{{pct}}% SHARE',
              })}
            </span>
          </div>
          <strong className={styles.holoBackTitle}>{card.name}</strong>
          <dl className={styles.holoStatList}>
            <div>
              <dt>{t('stats.year.interactive.cardStatPlays', { defaultValue: 'Plays' })}</dt>
              <dd>{card.plays.toLocaleString(dateLocale())}</dd>
            </div>
            <div>
              <dt>
                {t('stats.year.interactive.cardStatMonthsAtOne', { defaultValue: 'Months at #1' })}
              </dt>
              <dd>{card.monthsOnTop}</dd>
            </div>
            {card.topTrack ? (
              <div>
                <dt>
                  {t('stats.year.interactive.cardStatSignatureTrack', {
                    defaultValue: 'Signature Track',
                  })}
                </dt>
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
            {activeVideo
              ? t('stats.year.interactive.cardMvPreviewing', { defaultValue: '🎬 Previewing MV' })
              : t('stats.year.interactive.cardMvWatch', { defaultValue: '🎬 Watch Official MV' })}
          </button>
        </div>
      </div>
    </div>
  );
}

/** Collectible 3D Holographic Artist Trading Cards showcase. */
export function TradingCardsSlide({
  year,
  activeVideoArtist,
  onSelectVideo,
}: {
  year: YearInListening;
  activeVideoArtist: string | null;
  onSelectVideo: (artist: string, title?: string | null) => void;
}) {
  const { t } = useTranslation();
  const cards = useMemo(() => buildTradingCards(year), [year]);
  const [allFlipped, setAllFlipped] = useState(false);
  return (
    <div className={styles.slide}>
      <p className={styles.kicker}>
        {t('stats.year.interactive.cardsKicker', { defaultValue: "Collector's edition" })}
      </p>
      <div className={styles.cardsTitleBar}>
        <h2 className={styles.heroSmall}>
          {t('stats.year.interactive.cardsTitle', { defaultValue: 'Your Top 5 Trading Cards' })}
        </h2>
        <button
          type="button"
          className={styles.flipAllBtn}
          onClick={() => setAllFlipped((f) => !f)}
        >
          {allFlipped
            ? t('stats.year.interactive.cardsShowFronts', { defaultValue: '↻ Show Fronts' })
            : t('stats.year.interactive.cardsFlipAll', { defaultValue: '↻ Flip All Cards' })}
        </button>
      </div>
      <p className={styles.lede}>
        {t('stats.year.interactive.cardsLede', {
          defaultValue:
            'Tilt for holographic foil, tap any card to flip for deep stats, or press Play MV to sync their official music video on stage.',
        })}
      </p>
      <div className={styles.holoDeck}>
        {cards.map((card) => (
          <HoloTradingCard
            key={card.name}
            card={card}
            forceFlipped={allFlipped}
            activeVideo={activeVideoArtist?.toLowerCase() === card.name.toLowerCase()}
            onSelectVideo={onSelectVideo}
          />
        ))}
      </div>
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
  const { t } = useTranslation();
  const quiz = useMemo(() => buildSongQuiz(year), [year]);
  const [picked, setPicked] = useState<number | null>(null);
  if (!quiz) return null;

  const answered = picked !== null;
  const correct = picked === quiz.winnerIndex;
  const winner = quiz.options[quiz.winnerIndex];

  return (
    <div className={styles.slide}>
      <p className={styles.kicker}>
        {t('stats.year.interactive.quizKicker', { defaultValue: 'Quick check before the reveal' })}
      </p>
      <h2 className={styles.heroSmall}>
        {t('stats.year.interactive.quizTitle', { defaultValue: 'Guess your #1 song' })}
      </h2>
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
                <ArtOr src={opt.imageUrl} fallback={<span>♪</span>} />
              </span>
              <span className={styles.quizText}>
                <strong>{opt.name}</strong>
                <span>{opt.artist}</span>
              </span>
              {answered ? (
                <span className={styles.quizPlays}>
                  {t('stats.year.interactive.quizOptionPlays', {
                    count: opt.plays,
                    formatted: opt.plays.toLocaleString(dateLocale()),
                    defaultValue: '{{formatted}} plays',
                  })}
                </span>
              ) : (
                <span className={styles.quizBadge}>
                  {t('stats.year.interactive.quizPick', { defaultValue: 'Pick' })}
                </span>
              )}
            </button>
          );
        })}
      </div>

      {answered ? (
        <div className={styles.quizResult}>
          <p className={styles.quizFeedback}>
            {correct
              ? t('stats.year.interactive.quizFeedbackCorrect', {
                  count: winner.plays,
                  name: winner.name,
                  formatted: winner.plays.toLocaleString(dateLocale()),
                  defaultValue: 'Nailed it! "{{name}}" ran away with {{formatted}} plays.',
                })
              : t('stats.year.interactive.quizFeedbackClose', {
                  count: winner.plays,
                  name: winner.name,
                  formatted: winner.plays.toLocaleString(dateLocale()),
                  defaultValue: 'Close! It was "{{name}}" with {{formatted}} plays.',
                })}
          </p>
          <button type="button" className={styles.openingCta} onClick={onRevealNext}>
            {t('stats.year.interactive.quizSeeReveal', { defaultValue: 'See your #1 song →' })}
          </button>
        </div>
      ) : null}
    </div>
  );
}

/** Musical Time Machine: Listening Age, release-decade bars, and Intro/Outro year bookends. */
export function ListeningAgeSlide({ year }: { year: YearInListening }) {
  const { t } = useTranslation();
  const age = useMemo(() => deriveListeningAge(year), [year]);
  const intro = year.intro_track;
  const outro = year.outro_track;
  const maxDecade = Math.max(1, ...(age?.decades.map((d) => d.plays) ?? [1]));

  return (
    <div className={styles.slide}>
      <p className={styles.kicker}>
        {t('stats.year.interactive.ageKicker', { defaultValue: 'Musical time machine' })}
      </p>
      {age ? (
        <>
          <div className={styles.ageDialWrap}>
            <div className={styles.ageDial}>
              <span className={styles.ageDialLabel}>
                {t('stats.year.interactive.ageDialLabel', { defaultValue: 'LISTENING AGE' })}
              </span>
              <strong className={styles.ageDialNumber}>{age.listeningAge}</strong>
              <span className={styles.ageDialYear}>
                {t('stats.year.interactive.ageEra', {
                  year: age.releaseYear,
                  defaultValue: 'Era {{year}}',
                })}
              </span>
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
        <h2 className={styles.heroSmall}>
          {t('stats.year.interactive.bookendsTitle', { defaultValue: 'Bookends of your year' })}
        </h2>
      )}

      {intro || outro ? (
        <div className={styles.bookendsGrid}>
          {intro ? (
            <div className={styles.bookendCard}>
              <span className={styles.bookendTag}>
                {t('stats.year.interactive.bookendFirst', {
                  defaultValue: 'First play of the year',
                })}
              </span>
              <strong>{intro.name}</strong>
              <span>
                {intro.artist}
                {intro.date ? ` · ${formatStoryDate(intro.date) ?? intro.date}` : ''}
              </span>
            </div>
          ) : null}
          {outro ? (
            <div className={styles.bookendCard}>
              <span className={styles.bookendTag}>
                {t('stats.year.interactive.bookendLatest', { defaultValue: 'Latest spin' })}
              </span>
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
  const { t } = useTranslation();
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
      <p className={styles.kicker}>
        {t('stats.year.interactive.receiptKicker', { defaultValue: 'Itemized summary' })}
      </p>
      <h2 className={styles.heroSmall}>
        {t('stats.year.interactive.receiptTitle', { defaultValue: 'Your Listening Receipt' })}
      </h2>

      <TiltGlassCard className={styles.receiptTilt} intensity={7}>
        <div
          className={styles.receiptPaper}
          aria-label={t('stats.year.interactive.receiptAria', {
            defaultValue: 'Your year listening receipt',
          })}
        >
          <div className={styles.receiptHeader}>
            <strong>SOULSYNC RECORDS</strong>
            <span>{year.period.label.toUpperCase()}</span>
            <span>
              {t('stats.year.interactive.receiptOrder', {
                order: String(year.totals.plays).padStart(6, '0'),
                defaultValue: 'ORDER #{{order}}',
              })}
            </span>
          </div>
          <div className={styles.receiptDivider} />
          <div className={styles.receiptCols}>
            <span>
              {t('stats.year.interactive.receiptColQtyItem', { defaultValue: 'QTY   ITEM' })}
            </span>
            <span>{t('stats.year.interactive.receiptColPlays', { defaultValue: 'PLAYS' })}</span>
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
                <span className={styles.receiptItemRight}>
                  {tr.plays.toLocaleString(dateLocale())}
                </span>
              </li>
            ))}
          </ol>
          <div className={styles.receiptDivider} />
          <div className={styles.receiptTotals}>
            <div>
              <span>
                {t('stats.year.interactive.receiptSubtotalTime', { defaultValue: 'SUBTOTAL TIME' })}
              </span>
              <strong>{describeListeningTime(year.totals.minutes).toUpperCase()}</strong>
            </div>
            <div>
              <span>
                {t('stats.year.interactive.receiptNewDiscoveries', {
                  defaultValue: 'NEW DISCOVERIES',
                })}
              </span>
              <strong>
                {t('stats.year.interactive.receiptDiscoveriesValue', {
                  count: (year.discoveries ?? []).length,
                  formatted: (year.discoveries ?? []).length.toLocaleString(dateLocale()),
                  defaultValue: '{{formatted}} ACTS',
                })}
              </strong>
            </div>
            <div>
              <span>
                {t('stats.year.interactive.receiptTotalPlays', { defaultValue: 'TOTAL PLAYS' })}
              </span>
              <strong>{year.totals.plays.toLocaleString(dateLocale())}</strong>
            </div>
            <div>
              <span>
                {t('stats.year.interactive.receiptSoundStatus', { defaultValue: 'SOUND STATUS' })}
              </span>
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
          <p className={styles.receiptThanks}>
            {t('stats.year.interactive.receiptThanks', {
              defaultValue: 'OWNED BY YOU · PLAYED ON SOULSYNC',
            })}
          </p>
        </div>
      </TiltGlassCard>

      <button type="button" className={styles.copyButton} onClick={downloadReceipt}>
        {saved
          ? t('stats.year.interactive.receiptSaved', { defaultValue: 'Receipt saved!' })
          : t('stats.year.interactive.receiptSavePng', { defaultValue: '⬇ Save receipt PNG' })}
      </button>
    </div>
  );
}

/** Procedural 60fps live atmospheric diorama canvas for your Listening Place. */
function DioramaCanvas({
  scene,
  palette,
}: {
  scene: DioramaSceneId;
  palette: [string, string, string];
}) {
  const ref = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    let ctx: CanvasRenderingContext2D | null = null;
    try {
      ctx = canvas.getContext('2d');
    } catch {
      return;
    }
    if (!ctx) return;

    const W = 560;
    const H = 315;
    let raf = 0;

    const draw = (now: number) => {
      const t = now / 1000;
      const bg = ctx!.createLinearGradient(0, 0, 0, H);
      bg.addColorStop(0, palette[0]);
      bg.addColorStop(0.62, palette[1] + '33');
      bg.addColorStop(1, '#05070e');
      ctx!.fillStyle = bg;
      ctx!.fillRect(0, 0, W, H);

      if (scene === 'neon-rain') {
        // Blurred glowing highway taillights & neon rain streaks
        for (let i = 0; i < 12; i += 1) {
          const x = ((i * 73 + t * (16 + (i % 4) * 8)) % (W + 80)) - 40;
          const y = H * 0.56 + Math.sin(i * 2.1) * 18;
          const r = 16 + (i % 4) * 10;
          const g = ctx!.createRadialGradient(x, y, 0, x, y, r);
          g.addColorStop(0, i % 2 === 0 ? palette[1] : palette[2]);
          g.addColorStop(1, 'transparent');
          ctx!.save();
          ctx!.globalAlpha = 0.45;
          ctx!.fillStyle = g;
          ctx!.beginPath();
          ctx!.arc(x, y, r, 0, Math.PI * 2);
          ctx!.fill();
          ctx!.restore();
        }
        // Wet road reflections
        ctx!.fillStyle = 'rgba(4, 7, 16, 0.72)';
        ctx!.fillRect(0, H * 0.64, W, H * 0.36);
        // Falling neon rain streaks
        ctx!.save();
        ctx!.strokeStyle = palette[1];
        ctx!.lineWidth = 1.2;
        for (let i = 0; i < 42; i += 1) {
          const rx = ((i * 37 + t * 24) % (W + 40)) - 20;
          const ry = (i * 53 + t * (260 + (i % 5) * 40)) % (H + 30);
          ctx!.globalAlpha = 0.25 + (i % 3) * 0.12;
          ctx!.beginPath();
          ctx!.moveTo(rx, ry);
          ctx!.lineTo(rx - 5, ry + 18);
          ctx!.stroke();
        }
        ctx!.restore();
      } else if (scene === 'sunrise-cafe') {
        // Warm rising sun + diagonal window rays + drifting steam curls
        const sun = ctx!.createRadialGradient(W * 0.76, H * 0.34, 8, W * 0.76, H * 0.34, 150);
        sun.addColorStop(0, '#fef08a');
        sun.addColorStop(0.45, palette[1] + '88');
        sun.addColorStop(1, 'transparent');
        ctx!.fillStyle = sun;
        ctx!.fillRect(0, 0, W, H);
        ctx!.save();
        ctx!.strokeStyle = '#fffbeb';
        ctx!.lineWidth = 2;
        for (let i = 0; i < 5; i += 1) {
          ctx!.globalAlpha = 0.22;
          ctx!.beginPath();
          const sx = W * 0.24 + i * 28;
          for (let dy = 0; dy < 110; dy += 8) {
            const x = sx + Math.sin(dy * 0.08 - t * 2.2 + i) * 10;
            const y = H * 0.82 - dy;
            if (dy === 0) ctx!.moveTo(x, y);
            else ctx!.lineTo(x, y);
          }
          ctx!.stroke();
        }
        ctx!.restore();
      } else if (scene === 'backstage-strobe') {
        // Sweeping concert laser beams cutting through stage haze
        ctx!.save();
        for (let i = 0; i < 6; i += 1) {
          const originX = (W / 5) * i;
          const sway = Math.sin(t * (1.2 + i * 0.2) + i) * 180;
          const grad = ctx!.createLinearGradient(originX, 0, originX + sway, H);
          grad.addColorStop(0, i % 2 === 0 ? palette[1] : palette[2]);
          grad.addColorStop(1, 'transparent');
          ctx!.globalAlpha = 0.26;
          ctx!.fillStyle = grad;
          ctx!.beginPath();
          ctx!.moveTo(originX - 8, 0);
          ctx!.lineTo(originX + 8, 0);
          ctx!.lineTo(originX + sway + 54, H);
          ctx!.lineTo(originX + sway - 54, H);
          ctx!.closePath();
          ctx!.fill();
        }
        ctx!.restore();
      } else if (scene === 'vinyl-lounge') {
        // Glowing concentric vinyl resonance waves + floating warm dust motes
        ctx!.save();
        for (let r = 1; r <= 7; r += 1) {
          ctx!.strokeStyle = r % 2 === 0 ? palette[1] : palette[2];
          ctx!.globalAlpha = 0.24 - r * 0.02;
          ctx!.lineWidth = 1.6;
          ctx!.beginPath();
          ctx!.arc(W * 0.5, H * 0.56, r * 28 + Math.sin(t * 2 + r) * 5, 0, Math.PI * 2);
          ctx!.stroke();
        }
        ctx!.restore();
      } else {
        // Golden-hour rooftop skyline silhouette + shimmering sunset + twinkling windows
        const orb = ctx!.createRadialGradient(W * 0.5, H * 0.56, 10, W * 0.5, H * 0.56, 175);
        orb.addColorStop(0, '#fde047');
        orb.addColorStop(0.4, palette[1]);
        orb.addColorStop(1, 'transparent');
        ctx!.fillStyle = orb;
        ctx!.fillRect(0, 0, W, H);

        ctx!.fillStyle = '#090612';
        const buildings = [48, 86, 62, 118, 74, 132, 92, 66, 108, 76, 56, 94];
        const bw = W / buildings.length;
        buildings.forEach((bh, idx) => {
          const bx = idx * bw;
          const by = H - bh;
          ctx!.fillRect(bx, by, bw - 2, bh);
          ctx!.fillStyle = '#fde68a';
          for (let wy = by + 10; wy < H - 12; wy += 14) {
            for (let wx = bx + 8; wx < bx + bw - 10; wx += 11) {
              if ((idx * 7 + wy + wx) % 5 === 0) {
                ctx!.globalAlpha = 0.35 + 0.35 * Math.sin(t * 2 + idx + wy);
                ctx!.fillRect(wx, wy, 4, 6);
              }
            }
          }
          ctx!.globalAlpha = 1;
          ctx!.fillStyle = '#090612';
        });
      }

      if (!prefersReducedMotion()) {
        raf = requestAnimationFrame(draw);
      }
    };

    raf = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(raf);
  }, [scene, palette]);

  return (
    <canvas
      ref={ref}
      width={560}
      height={315}
      className={styles.dioramaCanvas}
      aria-hidden="true"
    />
  );
}

/** Spotify-2026-inspired Listening Place: live 60fps procedural atmospheric diorama postcard. */
export function ListeningPlaceSlide({ year }: { year: YearInListening }) {
  const { t } = useTranslation();
  const place = useMemo(() => deriveListeningPlaceDetail(year), [year]);
  return (
    <div className={styles.slide}>
      <p className={styles.kicker}>
        {t('stats.year.interactive.placeKicker', { defaultValue: 'Your listening place' })}
      </p>
      <div className={styles.dioramaPostcard}>
        <DioramaCanvas scene={place.scene} palette={place.palette} />
        <div className={styles.dioramaOverlay}>
          <span className={styles.dioramaCoords}>{place.coordinates}</span>
          <h2 className={styles.dioramaTitle}>{place.title}</h2>
          <p className={styles.dioramaSubtitle}>{place.subtitle}</p>
        </div>
      </div>
      <p className={styles.lede}>{place.atmosphere}</p>
    </div>
  );
}

/** Spotify-2026-inspired Sound Status: editorial relationship visual with linked artist portraits. */
export function SoundStatusSlide({ year }: { year: YearInListening }) {
  const { t } = useTranslation();
  const status = useMemo(() => deriveSoundStatusDetail(year), [year]);
  const pair = status.featured.length >= 2;
  return (
    <div className={styles.slide}>
      <p className={styles.kicker}>
        {t('stats.year.interactive.statusKicker', { defaultValue: 'Your sound status' })}
      </p>
      <div className={styles.statusVisualStage}>
        {pair ? (
          <div className={styles.statusTriangleVisual}>
            <svg viewBox="0 0 280 120" className={styles.statusLinkSvg} aria-hidden="true">
              <path
                d="M52,60 Q140,8 228,60 Q140,112 52,60"
                fill="none"
                stroke="currentColor"
                strokeWidth="2.5"
                strokeDasharray="6 6"
              />
            </svg>
            {status.featured.slice(0, 2).map((artist, idx) => (
              <div
                key={artist.name}
                className={`${styles.statusOrbAvatar} ${idx === 0 ? styles.statusOrbLeft : styles.statusOrbRight}`}
              >
                <ArtOr
                  src={artist.imageUrl}
                  alt={artist.name}
                  fallback={<span>{artist.name.slice(0, 1).toUpperCase()}</span>}
                />
              </div>
            ))}
            <span className={styles.statusHeartNode} aria-hidden="true">
              ✦
            </span>
          </div>
        ) : status.featured[0] ? (
          <div className={styles.statusSingleVisual}>
            <span className={styles.statusHaloRing} aria-hidden="true" />
            <div className={styles.statusOrbAvatar}>
              <ArtOr
                src={status.featured[0].imageUrl}
                alt={status.featured[0].name}
                fallback={<span>{status.featured[0].name.slice(0, 1).toUpperCase()}</span>}
              />
            </div>
          </div>
        ) : null}
      </div>
      <span className={styles.statusPill}>{status.label.toUpperCase()}</span>
      <h2 className={styles.heroSmall}>{status.headline}</h2>
      <p className={styles.lede}>{status.description}</p>
    </div>
  );
}

/** Spotify-2026-inspired "Your Year as a Book": interactive 3D hardcover book you can open. */
export function YearBookSlide({ year }: { year: YearInListening }) {
  const { t } = useTranslation();
  const book = useMemo(() => deriveYearBook(year), [year]);
  const [opened, setOpened] = useState(false);

  return (
    <div className={styles.slide}>
      <p className={styles.kicker}>
        {t('stats.year.interactive.bookKicker', { defaultValue: 'If your year were a book' })}
      </p>
      <div className={styles.bookScene}>
        <div
          className={`${styles.book3d}${opened ? ` ${styles.bookOpened}` : ''}`}
          role="button"
          tabIndex={0}
          aria-pressed={opened}
          aria-label={
            opened
              ? t('stats.year.interactive.bookCloseAria', { defaultValue: 'Close your year book' })
              : t('stats.year.interactive.bookOpenAria', {
                  defaultValue: 'Open your year book to read the blurb',
                })
          }
          onClick={() => setOpened((o) => !o)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' || e.key === ' ') {
              e.preventDefault();
              setOpened((o) => !o);
            }
          }}
        >
          {/* Inside Page (revealed when the front hardcover swings open) */}
          <div className={styles.bookInsidePage}>
            <span className={styles.bookPageKicker}>{book.edition}</span>
            <h3 className={styles.bookPageTitle}>{book.title}</h3>
            <p className={styles.bookPageBlurb}>{book.blurb}</p>
            <span className={styles.bookPageFoot}>
              {t('stats.year.interactive.bookChapters', {
                count: book.chapters,
                defaultValue: '{{count}} Chapters · SoulSync Press',
              })}
            </span>
          </div>

          {/* Front Hardcover (swings open in 3D!) */}
          <div
            className={styles.bookFrontCover}
            style={{
              background: `linear-gradient(150deg, ${book.coverFrom} 0%, ${book.coverTo} 100%)`,
              ['--foil' as string]: book.foilColor,
            }}
          >
            <span className={styles.bookSpineCrease} aria-hidden="true" />
            <span className={styles.bookCoverEdition}>{book.edition}</span>
            <div className={styles.bookCoverCenter}>
              <span className={styles.bookCoverRule} aria-hidden="true" />
              <strong className={styles.bookCoverTitle}>{book.title}</strong>
              <span className={styles.bookCoverSub}>{book.subtitle}</span>
              <span className={styles.bookCoverRule} aria-hidden="true" />
            </div>
            <div className={styles.bookCoverBottom}>
              <span>{book.genreTag}</span>
              <span>
                {opened
                  ? t('stats.year.interactive.bookTapClose', { defaultValue: 'Tap to close' })
                  : t('stats.year.interactive.bookTapOpen', { defaultValue: 'Tap to open →' })}
              </span>
            </div>
          </div>
        </div>
      </div>
      <p className={styles.footnote}>
        {opened
          ? t('stats.year.interactive.bookFootnoteClose', {
              defaultValue: 'Tap the cover again to close it.',
            })
          : t('stats.year.interactive.bookFootnoteOpen', {
              defaultValue: 'Tap the hardcover to crack it open and read your year’s synopsis.',
            })}
      </p>
    </div>
  );
}
