import { dateLocale, t as i18nT } from '@/i18n';

import type { YearInListening } from './-year.types';

import { type YearCardModel, drawYearCard } from './-year.card';
import {
  buildCalendar,
  describeListeningTime,
  formatStoryDate,
  monthBarHeight,
  peakMonthPlays,
} from './-year.helpers';
import { beatPulseAt, deriveListeningPersona } from './-year.persona';

/**
 * The story as a beat-synced cinema reel: motion-graphics scenes drawn on a
 * canvas and either watched live in the Reel Theater or recorded in real time
 * with MediaRecorder, ending on the keepsake card.
 *
 * The scenes are pure data (testable without a canvas); the motion-graphics
 * draw pass and the recorder sit beside them.
 */

export type ReelSceneKind =
  | 'title'
  | 'totals'
  | 'months'
  | 'artist'
  | 'top5'
  | 'track'
  | 'genre'
  | 'streak'
  | 'day'
  | 'calendar'
  | 'persona'
  | 'card';

export interface ReelScene {
  kind: ReelSceneKind;
  kicker: string;
  title: string;
  sub?: string;
  art?: string | null;
  /** a number the title counts up to */
  count?: number;
  /** optional accent override so every scene shifts visual energy */
  accent?: string;
  ms: number;
}

export interface ReelBeatClock {
  bpm: number;
  offset: number;
}

const SCENE_MS = 2_800;
const CARD_MS = 3_600;

/** The moments this year can fill, in story order. */
export function buildReelScenes(year: YearInListening): ReelScene[] {
  const scenes: ReelScene[] = [];
  const label = year.period?.label ?? '';
  scenes.push({
    kind: 'title',
    kicker: label,
    title: i18nT('stats.year.video.title', { defaultValue: 'Your Year in Listening' }),
    sub: i18nT('stats.year.video.madeWith', { defaultValue: 'Made with SoulSync' }),
    accent: '#22c55e',
    ms: SCENE_MS,
  });
  if (!year.has_data || (year.totals?.plays ?? 0) <= 0) {
    scenes.push({ kind: 'card', kicker: '', title: '', ms: CARD_MS });
    return scenes;
  }
  scenes.push({
    kind: 'totals',
    kicker: i18nT('stats.year.video.kickerPlays', { defaultValue: 'You pressed play' }),
    title: year.totals.plays.toLocaleString(dateLocale()),
    count: year.totals.plays,
    sub: i18nT('stats.year.video.playsSub', {
      count: year.totals.plays,
      time: describeListeningTime(year.totals.minutes),
      defaultValue: 'times · {{time}} of music',
    }),
    accent: '#38bdf8',
    ms: SCENE_MS,
  });
  if (peakMonthPlays(year) > 0) {
    const busiest = year.months.reduce((best, m) => (m.plays > best.plays ? m : best));
    scenes.push({
      kind: 'months',
      kicker: i18nT('stats.year.video.kickerMonths', { defaultValue: 'Month by month' }),
      title: busiest.label,
      sub: busiest.top_artist
        ? i18nT('stats.year.video.monthsSubLed', {
            artist: busiest.top_artist,
            defaultValue: 'Your loudest month · led by {{artist}}',
          })
        : i18nT('stats.year.video.monthsSub', { defaultValue: 'Your loudest month' }),
      accent: '#f59e0b',
      ms: SCENE_MS,
    });
  }
  const artist = year.top_artists?.[0];
  if (artist) {
    scenes.push({
      kind: 'artist',
      kicker: i18nT('stats.year.video.kickerNumberOne', { defaultValue: 'Your number one' }),
      title: artist.name,
      sub: i18nT('stats.year.video.plays', {
        count: artist.plays,
        formatted: artist.plays.toLocaleString(dateLocale()),
        defaultValue: '{{formatted}} plays',
      }),
      art: artist.image_url ?? null,
      accent: '#f43f5e',
      ms: SCENE_MS,
    });
  }
  if ((year.top_artists ?? []).length >= 3) {
    scenes.push({
      kind: 'top5',
      kicker: i18nT('stats.year.video.kickerTopArtists', { defaultValue: 'Your top artists' }),
      title: i18nT('stats.year.video.heavyRotation', { defaultValue: 'The Heavy Rotation' }),
      accent: '#a855f7',
      ms: 3_200,
    });
  }
  const track = year.top_tracks?.[0];
  if (track) {
    scenes.push({
      kind: 'track',
      kicker: i18nT('stats.year.video.kickerOnRepeat', { defaultValue: 'On repeat' }),
      title: track.name,
      sub: track.artist ?? undefined,
      art: track.image_url ?? null,
      accent: '#10b981',
      ms: SCENE_MS,
    });
  }
  const genre = year.top_genres?.[0];
  if (genre) {
    scenes.push({
      kind: 'genre',
      kicker: i18nT('stats.year.video.kickerSound', { defaultValue: 'Your sound' }),
      title: genre.genre,
      sub: i18nT('stats.year.video.genreSub', {
        percent: Math.round(genre.share * 100),
        defaultValue: '{{percent}}% of what you played',
      }),
      accent: '#ec4899',
      ms: SCENE_MS,
    });
  }
  if ((year.streak?.days ?? 0) >= 2) {
    scenes.push({
      kind: 'streak',
      kicker: i18nT('stats.year.video.kickerStreak', { defaultValue: 'Your longest streak' }),
      title: i18nT('stats.year.video.streakDays', {
        count: year.streak!.days,
        defaultValue: '{{count}} days',
      }),
      count: year.streak!.days,
      sub: i18nT('stats.year.video.streakSub', { defaultValue: 'in a row with music' }),
      accent: '#fb923c',
      ms: SCENE_MS,
    });
  }
  const day = formatStoryDate(year.peak_day?.date);
  if (day) {
    scenes.push({
      kind: 'day',
      kicker: i18nT('stats.year.video.kickerPeakDay', { defaultValue: 'Your biggest day' }),
      title: day,
      sub: year.peak_day.top_artist
        ? i18nT('stats.year.video.dayPlaysArtist', {
            count: year.peak_day.plays,
            formatted: year.peak_day.plays.toLocaleString(dateLocale()),
            artist: year.peak_day.top_artist,
            defaultValue: '{{formatted}} plays · mostly {{artist}}',
          })
        : i18nT('stats.year.video.plays', {
            count: year.peak_day.plays,
            formatted: year.peak_day.plays.toLocaleString(dateLocale()),
            defaultValue: '{{formatted}} plays',
          }),
      accent: '#e879f9',
      ms: SCENE_MS,
    });
  }
  if ((year.days ?? []).length) {
    scenes.push({
      kind: 'calendar',
      kicker: i18nT('stats.year.video.kickerCalendar', { defaultValue: 'Every day of it' }),
      title: i18nT('stats.year.video.calendarTitle', {
        count: year.totals.active_days,
        formatted: year.totals.active_days.toLocaleString(dateLocale()),
        defaultValue: '{{formatted}} days with music',
      }),
      accent: '#34d399',
      ms: SCENE_MS,
    });
  }
  if (Array.isArray(year.hours)) {
    const persona = deriveListeningPersona(year);
    scenes.push({
      kind: 'persona',
      kicker: i18nT('stats.year.video.kickerPersona', { defaultValue: 'Your listening DNA' }),
      title: persona.title,
      sub: persona.tagline,
      accent: persona.accent,
      ms: 3_200,
    });
  }
  scenes.push({ kind: 'card', kicker: '', title: '', ms: CARD_MS });
  return scenes;
}

export function reelDuration(scenes: ReelScene[]): number {
  return scenes.reduce((sum, s) => sum + s.ms, 0);
}

/** Which scene is on screen `t` ms in, and how far through it (0..1). */
export function sceneAt(
  scenes: ReelScene[],
  t: number,
): { index: number; progress: number; local: number } {
  let start = 0;
  for (let i = 0; i < scenes.length; i++) {
    const end = start + scenes[i].ms;
    if (t < end || i === scenes.length - 1) {
      const local = Math.max(0, Math.min(scenes[i].ms, t - start));
      return { index: i, local, progress: scenes[i].ms ? local / scenes[i].ms : 1 };
    }
    start = end;
  }
  return { index: 0, local: 0, progress: 0 };
}

export interface VideoFormat {
  mime: string;
  ext: 'mp4' | 'webm';
}

/** mp4 where the browser records it (Safari, recent Chrome), else webm. */
export function pickVideoFormat(isTypeSupported: (mime: string) => boolean): VideoFormat | null {
  const order: VideoFormat[] = [
    { mime: 'video/mp4;codecs=avc1', ext: 'mp4' },
    { mime: 'video/mp4', ext: 'mp4' },
    { mime: 'video/webm;codecs=vp9,opus', ext: 'webm' },
    { mime: 'video/webm;codecs=vp8,opus', ext: 'webm' },
    { mime: 'video/webm', ext: 'webm' },
  ];
  for (const format of order) {
    try {
      if (isTypeSupported(format.mime)) return format;
    } catch {
      // a browser that throws on a type it doesn't know: try the next
    }
  }
  return null;
}

export function canRecordVideo(): boolean {
  return (
    typeof MediaRecorder !== 'undefined' &&
    typeof HTMLCanvasElement !== 'undefined' &&
    typeof HTMLCanvasElement.prototype.captureStream === 'function' &&
    pickVideoFormat((m) => MediaRecorder.isTypeSupported(m)) !== null
  );
}

export function videoFilename(cardFilename: string, ext: string): string {
  return cardFilename.replace(/\.png$/i, '') + `.${ext}`;
}

// ── draw ─────────────────────────────────────────────────────────────────────

const ease = (t: number) => 1 - (1 - Math.max(0, Math.min(1, t))) ** 3;
const easeOutBack = (t: number) => {
  const c = Math.max(0, Math.min(1, t));
  const c1 = 1.70158;
  const c3 = c1 + 1;
  return 1 + c3 * Math.pow(c - 1, 3) + c1 * Math.pow(c - 1, 2);
};

function wrap(ctx: CanvasRenderingContext2D, text: string, width: number, max = 2): string[] {
  const words = text.split(/\s+/);
  const lines: string[] = [];
  let line = '';
  for (const word of words) {
    const probe = line ? `${line} ${word}` : word;
    if (ctx.measureText(probe).width > width && line) {
      lines.push(line);
      line = word;
      if (lines.length === max - 1) break;
    } else {
      line = probe;
    }
  }
  const rest = words.slice(lines.join(' ').split(/\s+/).filter(Boolean).length).join(' ');
  if (rest) lines.push(rest);
  if (lines.length > max) lines.length = max;
  const last = lines[lines.length - 1] ?? '';
  if (ctx.measureText(last).width > width) {
    let cut = last;
    while (cut.length > 1 && ctx.measureText(`${cut}…`).width > width) cut = cut.slice(0, -1);
    lines[lines.length - 1] = `${cut}…`;
  }
  return lines;
}

/**
 * One frame of the cinema reel.
 *
 * `images` maps art urls to loaded images (null when one would not load or
 * would taint the canvas). `beat` drives beat-reactive pulse rings, artwork
 * bounce, and equalizer bars when a beat grid is known.
 */
export function drawReelFrame(
  ctx: CanvasRenderingContext2D,
  card: YearCardModel,
  year: YearInListening,
  scenes: ReelScene[],
  t: number,
  images: Map<string, CanvasImageSource | null>,
  cardImages: (CanvasImageSource | null)[],
  beat?: ReelBeatClock | null,
): void {
  const { width: W, height: H, palette } = card;
  const s = card.scale;
  const { index, progress, local } = sceneAt(scenes, t);
  const scene = scenes[index];
  const sec = t / 1000;
  const pulse = beatPulseAt(sec, beat?.bpm ?? 116, beat?.offset ?? 0);
  const accent =
    palette.label === i18nT('stats.year.card.palette.paper', { defaultValue: 'Paper' })
      ? palette.accent
      : (scene.accent ?? palette.accent);

  if (scene.kind === 'card') {
    ctx.clearRect(0, 0, W, H);
    drawYearCard(ctx, card, cardImages);
    const veil = 1 - ease(local / 520);
    if (veil > 0) {
      ctx.fillStyle = palette.from;
      ctx.globalAlpha = veil;
      ctx.fillRect(0, 0, W, H);
      ctx.globalAlpha = 1;
    }
    return;
  }

  // Rich layered studio backdrop
  const bg = ctx.createLinearGradient(0, 0, W * 0.75, H);
  bg.addColorStop(0, palette.from);
  bg.addColorStop(1, palette.to);
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, W, H);

  // Dual drifting ambient aurora orbs, breathing on the beat
  const gx1 = W * (0.5 + 0.32 * Math.sin(sec * 0.55 + index));
  const gy1 = H * (0.3 + 0.18 * Math.cos(sec * 0.42 + index));
  const r1 = W * (0.72 + pulse * 0.14);
  const glow1 = ctx.createRadialGradient(gx1, gy1, 0, gx1, gy1, r1);
  glow1.addColorStop(0, accent);
  glow1.addColorStop(1, 'transparent');
  ctx.globalAlpha = 0.2 + pulse * 0.12;
  ctx.fillStyle = glow1;
  ctx.fillRect(0, 0, W, H);

  const gx2 = W * (0.5 - 0.3 * Math.cos(sec * 0.48));
  const gy2 = H * (0.76 + 0.14 * Math.sin(sec * 0.36));
  const glow2 = ctx.createRadialGradient(gx2, gy2, 0, gx2, gy2, W * 0.65);
  glow2.addColorStop(0, palette.accent);
  glow2.addColorStop(1, 'transparent');
  ctx.globalAlpha = 0.14;
  ctx.fillStyle = glow2;
  ctx.fillRect(0, 0, W, H);

  // Subtle floating bokeh dust particles (deterministic, zero allocation)
  drawParticles(ctx, W, H, s, sec, accent, pulse);

  // Concentric beat-synced pulse rings behind hero focal point
  drawBeatRings(ctx, W, H, s, sec, accent, pulse);

  // Top chapter progress pips inside the video
  drawReelPips(ctx, W, s, scenes.length, index, progress, accent, palette.tile);

  // Smooth zoom/slide entrance & crisp exit
  const enter = ease(local / 560);
  const pop = easeOutBack(Math.min(1, local / 640));
  const exit = scene.ms - local < 380 ? (scene.ms - local) / 380 : 1;
  const alpha = Math.max(0, Math.min(enter, exit));
  const rise = (1 - enter) * 44 * s;
  ctx.globalAlpha = alpha;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'alphabetic';

  // Specialized full-frame motion-graphics scenes
  if (scene.kind === 'top5') {
    drawTop5Scene(ctx, year, W, H, s, local, accent, palette, images);
    drawBottomEqualizer(ctx, W, H, s, sec, accent, pulse, alpha * 0.55);
    drawReelWatermark(ctx, W, H, s, palette.muted, alpha * 0.65);
    ctx.globalAlpha = 1;
    return;
  }

  let y = scene.kind === 'months' || scene.kind === 'calendar' ? H * 0.26 : H * 0.38;
  const art = scene.art ? images.get(scene.art) : null;
  if (art) {
    const baseSize = Math.min(W * 0.5, H * 0.33);
    const size = baseSize * (0.94 + 0.06 * pop + pulse * 0.028);
    const cx = W / 2;
    const cy = H * 0.31 + rise;

    if (scene.kind === 'track') {
      drawSpinningVinyl(ctx, art, cx, cy, size, s, sec, accent, pulse);
    } else {
      drawSpotlightArtist(ctx, art, cx, cy, size, s, sec, accent, pulse);
    }
    y = cy + size * 0.56 + 76 * s;
  }

  // Kicker pill
  if (scene.kicker) {
    const kickerText = scene.kicker.toUpperCase();
    ctx.font = `700 ${Math.round(28 * s)}px Inter, system-ui, sans-serif`;
    const kw = ctx.measureText(kickerText).width + 44 * s;
    const kh = 52 * s;
    ctx.save();
    ctx.globalAlpha = alpha * 0.18;
    ctx.fillStyle = accent;
    ctx.beginPath();
    ctx.roundRect(W / 2 - kw / 2, y - 36 * s + rise, kw, kh, 999);
    ctx.fill();
    ctx.restore();
    ctx.globalAlpha = alpha;
    ctx.fillStyle = accent;
    ctx.fillText(kickerText, W / 2, y + rise);
  }
  y += 96 * s;

  // Kinetic hero headline
  ctx.fillStyle = palette.text;
  let title = scene.title;
  if (scene.count !== undefined) {
    const shown = Math.round(scene.count * ease(progress * 1.55));
    title =
      scene.kind === 'streak'
        ? i18nT('stats.year.video.streakDays', { count: shown, defaultValue: '{{count}} days' })
        : shown.toLocaleString(dateLocale());
  }
  const big =
    scene.kind === 'totals' || scene.kind === 'streak' ? 156 : scene.kind === 'persona' ? 86 : 94;
  ctx.font = `800 ${Math.round(big * s)}px Inter, system-ui, sans-serif`;
  for (const line of wrap(ctx, title, W * 0.84)) {
    ctx.fillText(line, W / 2, y + rise);
    y += big * 1.08 * s;
  }

  if (scene.sub) {
    ctx.fillStyle = palette.muted;
    ctx.font = `500 ${Math.round(35 * s)}px Inter, system-ui, sans-serif`;
    for (const line of wrap(ctx, scene.sub, W * 0.82)) {
      ctx.fillText(line, W / 2, y + 12 * s + rise);
      y += 46 * s;
    }
  }

  if (scene.kind === 'months') {
    drawMonthsSkyline(ctx, year, W, H, s, progress, accent, palette.tile, pulse);
  } else if (scene.kind === 'calendar') {
    drawCalendar(ctx, year, W, H, s, progress, accent, palette.tile);
  } else if (scene.kind === 'persona') {
    drawPersonaTraits(ctx, year, W, H, s, progress, accent, palette);
  }

  drawBottomEqualizer(ctx, W, H, s, sec, accent, pulse, alpha * 0.55);
  drawReelWatermark(ctx, W, H, s, palette.muted, alpha * 0.65);
  ctx.globalAlpha = 1;
}

function drawParticles(
  ctx: CanvasRenderingContext2D,
  W: number,
  H: number,
  s: number,
  sec: number,
  accent: string,
  pulse: number,
) {
  ctx.save();
  ctx.fillStyle = accent;
  for (let i = 0; i < 22; i++) {
    const seed = i * 137.508;
    const x = ((Math.sin(seed) * 0.5 + 0.5) * W + Math.sin(sec * 0.4 + i) * 28 * s + W) % W;
    const speed = 18 + (i % 5) * 9;
    const y = H - ((sec * speed * s + i * 97 * s) % (H + 60 * s)) + 30 * s;
    const r = (2.5 + (i % 4) * 1.8) * s * (1 + pulse * 0.25);
    ctx.globalAlpha = 0.08 + (i % 3) * 0.05 + pulse * 0.06;
    ctx.beginPath();
    ctx.arc(x, y, r, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.restore();
}

function drawBeatRings(
  ctx: CanvasRenderingContext2D,
  W: number,
  H: number,
  s: number,
  sec: number,
  accent: string,
  pulse: number,
) {
  ctx.save();
  ctx.strokeStyle = accent;
  const cx = W / 2;
  const cy = H * 0.44;
  for (let ring = 0; ring < 5; ring += 1) {
    const rx = W * (0.2 + ring * 0.11) + pulse * (18 + ring * 6) * s;
    const ry = rx * 0.78;
    ctx.lineWidth = (2.1 - ring * 0.28) * s;
    ctx.globalAlpha = 0.12 - ring * 0.018 + pulse * 0.08;
    ctx.beginPath();
    for (let a = 0; a <= Math.PI * 2 + 0.12; a += 0.14) {
      const morph =
        Math.sin(a * 3 + sec * (0.7 + ring * 0.1) + ring) * (20 + pulse * 18) * s +
        Math.cos(a * 2 - sec * 0.5 + ring * 1.3) * 14 * s;
      const x = cx + Math.cos(a) * (rx + morph);
      const y = cy + Math.sin(a) * (ry + morph * 0.85);
      if (a === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.closePath();
    ctx.stroke();
  }
  ctx.restore();
}

function drawReelPips(
  ctx: CanvasRenderingContext2D,
  W: number,
  s: number,
  total: number,
  active: number,
  progress: number,
  accent: string,
  track: string,
) {
  const pad = 42 * s;
  const gap = 8 * s;
  const pipW = (W - pad * 2 - gap * (total - 1)) / total;
  const y = 36 * s;
  const h = 6 * s;
  ctx.save();
  for (let i = 0; i < total; i++) {
    const x = pad + i * (pipW + gap);
    ctx.fillStyle = track;
    ctx.globalAlpha = 0.55;
    ctx.beginPath();
    ctx.roundRect(x, y, pipW, h, h / 2);
    ctx.fill();
    const fill = i < active ? 1 : i === active ? progress : 0;
    if (fill > 0) {
      ctx.fillStyle = accent;
      ctx.globalAlpha = 0.95;
      ctx.beginPath();
      ctx.roundRect(x, y, Math.max(h, pipW * fill), h, h / 2);
      ctx.fill();
    }
  }
  ctx.restore();
}

function drawSpinningVinyl(
  ctx: CanvasRenderingContext2D,
  art: CanvasImageSource,
  cx: number,
  cy: number,
  size: number,
  s: number,
  sec: number,
  accent: string,
  pulse: number,
) {
  const r = size * 0.56;
  ctx.save();
  ctx.translate(cx, cy);
  // Outer glow ring
  ctx.strokeStyle = accent;
  ctx.lineWidth = 4 * s;
  ctx.globalAlpha = 0.45 + pulse * 0.45;
  ctx.beginPath();
  ctx.arc(0, 0, r + 14 * s + pulse * 10 * s, 0, Math.PI * 2);
  ctx.stroke();

  // Spinning vinyl disc
  ctx.rotate(sec * 0.65);
  ctx.globalAlpha = 1;
  ctx.fillStyle = '#111317';
  ctx.beginPath();
  ctx.arc(0, 0, r, 0, Math.PI * 2);
  ctx.fill();
  ctx.strokeStyle = 'rgba(255,255,255,0.09)';
  ctx.lineWidth = 1.5 * s;
  for (let g = 0.62; g <= 0.92; g += 0.08) {
    ctx.beginPath();
    ctx.arc(0, 0, r * g, 0, Math.PI * 2);
    ctx.stroke();
  }
  // Center artwork label
  const labelR = r * 0.58;
  ctx.save();
  ctx.beginPath();
  ctx.arc(0, 0, labelR, 0, Math.PI * 2);
  ctx.clip();
  ctx.drawImage(art, -labelR, -labelR, labelR * 2, labelR * 2);
  ctx.restore();
  // Spindle hole
  ctx.fillStyle = '#090b0f';
  ctx.beginPath();
  ctx.arc(0, 0, 12 * s, 0, Math.PI * 2);
  ctx.fill();
  ctx.strokeStyle = accent;
  ctx.lineWidth = 3 * s;
  ctx.stroke();
  ctx.restore();
}

function drawSpotlightArtist(
  ctx: CanvasRenderingContext2D,
  art: CanvasImageSource,
  cx: number,
  cy: number,
  size: number,
  s: number,
  sec: number,
  accent: string,
  pulse: number,
) {
  const r = size / 2;
  ctx.save();
  // Rotating halo arc
  ctx.strokeStyle = accent;
  ctx.lineWidth = 6 * s;
  ctx.globalAlpha = 0.75;
  ctx.beginPath();
  ctx.arc(cx, cy, r + 18 * s + pulse * 12 * s, sec * 1.1, sec * 1.1 + Math.PI * 1.35);
  ctx.stroke();

  ctx.globalAlpha = 1;
  ctx.beginPath();
  ctx.arc(cx, cy, r, 0, Math.PI * 2);
  ctx.clip();
  ctx.drawImage(art, cx - r, cy - r, size, size);
  ctx.restore();
}

function drawMonthsSkyline(
  ctx: CanvasRenderingContext2D,
  year: YearInListening,
  W: number,
  H: number,
  s: number,
  progress: number,
  accent: string,
  tile: string,
  pulse: number,
) {
  const months = year.months ?? [];
  const peak = peakMonthPlays(year);
  if (!months.length || peak <= 0) return;
  const pad = 76 * s;
  const gap = 14 * s;
  const barW = (W - pad * 2 - gap * (months.length - 1)) / months.length;
  const maxH = H * 0.28;
  const baseY = H * 0.82;

  ctx.save();
  months.forEach((m, i) => {
    const t = ease(progress * 1.6 - i * 0.045);
    const frac = monthBarHeight(m.plays, peak);
    const h = Math.max(8 * s, frac * maxH * t * (m.plays === peak ? 1 + pulse * 0.06 : 1));
    const x = pad + i * (barW + gap);
    ctx.fillStyle = m.plays === peak ? accent : tile;
    ctx.globalAlpha = m.plays === peak ? 0.95 : 0.7;
    ctx.beginPath();
    ctx.roundRect(x, baseY - h, barW, h, [10 * s, 10 * s, 3 * s, 3 * s]);
    ctx.fill();

    ctx.fillStyle = 'rgba(255,255,255,0.6)';
    ctx.font = `600 ${Math.round(20 * s)}px Inter, system-ui, sans-serif`;
    ctx.textAlign = 'center';
    ctx.fillText(m.label.split(' ')[0] ?? '', x + barW / 2, baseY + 30 * s);
  });
  ctx.restore();
}

function drawTop5Scene(
  ctx: CanvasRenderingContext2D,
  year: YearInListening,
  W: number,
  H: number,
  s: number,
  local: number,
  accent: string,
  palette: YearCardModel['palette'],
  images: Map<string, CanvasImageSource | null>,
) {
  const artists = (year.top_artists ?? []).slice(0, 5);
  const maxPlays = Math.max(1, artists[0]?.plays ?? 1);
  ctx.fillStyle = accent;
  ctx.font = `700 ${Math.round(28 * s)}px Inter, system-ui, sans-serif`;
  ctx.textAlign = 'center';
  ctx.fillText(
    i18nT('stats.year.video.kickerTopArtists', { defaultValue: 'Your top artists' }).toUpperCase(),
    W / 2,
    H * 0.16,
  );

  ctx.fillStyle = palette.text;
  ctx.font = `800 ${Math.round(74 * s)}px Inter, system-ui, sans-serif`;
  ctx.fillText(
    i18nT('stats.year.video.heavyRotation', { defaultValue: 'The Heavy Rotation' }),
    W / 2,
    H * 0.23,
  );

  const rowX = 84 * s;
  const rowW = W - rowX * 2;
  const rowH = 104 * s;
  const gap = 18 * s;
  const startY = H * 0.3;

  artists.forEach((a, i) => {
    const enter = ease((local - i * 160) / 480);
    if (enter <= 0) return;
    const y = startY + i * (rowH + gap) + (1 - enter) * 26 * s;
    ctx.save();
    ctx.globalAlpha = enter;

    // Proportional luminous bar background
    ctx.fillStyle = palette.tile;
    ctx.beginPath();
    ctx.roundRect(rowX, y, rowW, rowH, 20 * s);
    ctx.fill();

    ctx.fillStyle = accent;
    ctx.globalAlpha = enter * (i === 0 ? 0.34 : 0.18);
    ctx.beginPath();
    ctx.roundRect(rowX, y, Math.max(40 * s, rowW * (a.plays / maxPlays) * enter), rowH, 20 * s);
    ctx.fill();

    ctx.globalAlpha = enter;
    // Rank number
    ctx.fillStyle = i === 0 ? accent : palette.muted;
    ctx.font = `800 ${Math.round(38 * s)}px Inter, system-ui, sans-serif`;
    ctx.textAlign = 'left';
    ctx.fillText(`#${i + 1}`, rowX + 26 * s, y + rowH * 0.63);

    // Optional mini avatar
    const img = a.image_url ? images.get(a.image_url) : null;
    const artSize = 66 * s;
    const artX = rowX + 102 * s;
    const artY = y + (rowH - artSize) / 2;
    if (img) {
      ctx.save();
      ctx.beginPath();
      ctx.arc(artX + artSize / 2, artY + artSize / 2, artSize / 2, 0, Math.PI * 2);
      ctx.clip();
      ctx.drawImage(img, artX, artY, artSize, artSize);
      ctx.restore();
    }

    // Artist name
    ctx.fillStyle = palette.text;
    ctx.font = `700 ${Math.round(34 * s)}px Inter, system-ui, sans-serif`;
    const nameX = img ? artX + artSize + 24 * s : rowX + 104 * s;
    ctx.fillText(wrap(ctx, a.name, rowW - 320 * s, 1)[0] ?? a.name, nameX, y + rowH * 0.62);

    // Play count
    ctx.fillStyle = palette.muted;
    ctx.font = `700 ${Math.round(30 * s)}px Inter, system-ui, sans-serif`;
    ctx.textAlign = 'right';
    ctx.fillText(`${a.plays.toLocaleString(dateLocale())}`, rowX + rowW - 28 * s, y + rowH * 0.62);
    ctx.restore();
  });
}

function drawPersonaTraits(
  ctx: CanvasRenderingContext2D,
  year: YearInListening,
  W: number,
  H: number,
  s: number,
  progress: number,
  accent: string,
  palette: YearCardModel['palette'],
) {
  const persona = deriveListeningPersona(year);
  const y = H * 0.68;
  const pillW = (W - 160 * s) / 3;
  persona.traits.forEach((trait, i) => {
    const enter = ease(progress * 2 - i * 0.25);
    if (enter <= 0) return;
    const x = 68 * s + i * (pillW + 12 * s);
    ctx.save();
    ctx.globalAlpha = enter;
    ctx.fillStyle = palette.tile;
    ctx.beginPath();
    ctx.roundRect(x, y, pillW, 118 * s, 20 * s);
    ctx.fill();
    ctx.strokeStyle = accent;
    ctx.globalAlpha = enter * 0.35;
    ctx.lineWidth = 2 * s;
    ctx.stroke();

    ctx.globalAlpha = enter;
    ctx.textAlign = 'center';
    ctx.fillStyle = palette.text;
    ctx.font = `800 ${Math.round(32 * s)}px Inter, system-ui, sans-serif`;
    ctx.fillText(trait.value, x + pillW / 2, y + 54 * s);
    ctx.fillStyle = palette.muted;
    ctx.font = `600 ${Math.round(20 * s)}px Inter, system-ui, sans-serif`;
    ctx.fillText(trait.label.toUpperCase(), x + pillW / 2, y + 90 * s);
    ctx.restore();
  });
}

function drawBottomEqualizer(
  ctx: CanvasRenderingContext2D,
  W: number,
  H: number,
  s: number,
  sec: number,
  accent: string,
  pulse: number,
  alpha: number,
) {
  const bars = 28;
  const pad = 96 * s;
  const gap = 8 * s;
  const barW = (W - pad * 2 - gap * (bars - 1)) / bars;
  const baseY = H - 72 * s;
  ctx.save();
  ctx.fillStyle = accent;
  ctx.globalAlpha = alpha;
  for (let i = 0; i < bars; i++) {
    const wave = Math.sin(sec * 5.2 + i * 0.65) * 0.5 + 0.5;
    const centerWeight = 1 - Math.abs((i / (bars - 1)) * 2 - 1) * 0.55;
    const h = (8 + (wave * 24 + pulse * 26) * centerWeight) * s;
    const x = pad + i * (barW + gap);
    ctx.beginPath();
    ctx.roundRect(x, baseY - h, barW, h, barW / 2);
    ctx.fill();
  }
  ctx.restore();
}

function drawReelWatermark(
  ctx: CanvasRenderingContext2D,
  W: number,
  H: number,
  s: number,
  muted: string,
  alpha: number,
) {
  ctx.save();
  ctx.globalAlpha = alpha;
  ctx.fillStyle = muted;
  ctx.font = `700 ${Math.round(22 * s)}px Inter, system-ui, sans-serif`;
  ctx.textAlign = 'center';
  ctx.fillText(
    i18nT('stats.year.video.watermark', { defaultValue: 'SOULSYNC · YEAR IN LISTENING' }),
    W / 2,
    H - 30 * s,
  );
  ctx.restore();
}

function drawCalendar(
  ctx: CanvasRenderingContext2D,
  year: YearInListening,
  W: number,
  H: number,
  s: number,
  progress: number,
  accent: string,
  tile: string,
) {
  const cal = buildCalendar(year.days ?? [], year.period.start, year.period.end);
  const cols = cal.weeks.length;
  if (!cols) return;
  const gap = 4 * s;
  const cell = Math.min((W * 0.88 - gap * (cols - 1)) / cols, 22 * s);
  const gridW = cols * cell + (cols - 1) * gap;
  const x0 = (W - gridW) / 2;
  const y0 = H * 0.58;
  const shown = Math.ceil(cols * ease(progress * 1.4));
  cal.weeks.forEach((week, wi) => {
    if (wi >= shown) return;
    week.forEach((c, di) => {
      if (!c.inYear) return;
      ctx.fillStyle = c.level ? accent : tile;
      ctx.globalAlpha = c.level ? 0.25 + 0.1875 * c.level : 1;
      ctx.beginPath();
      ctx.roundRect(x0 + wi * (cell + gap), y0 + di * (cell + gap), cell, cell, 3 * s);
      ctx.fill();
    });
  });
  ctx.globalAlpha = 1;
}

// ── record ───────────────────────────────────────────────────────────────────

export interface RecordOptions {
  card: YearCardModel;
  year: YearInListening;
  scenes: ReelScene[];
  images: Map<string, CanvasImageSource | null>;
  cardImages: (CanvasImageSource | null)[];
  /** the soundtrack's audio, mixed in when given */
  audio?: MediaStream | null;
  /** detected beat grid, so pulse rings and equalizer hit on every beat */
  beat?: ReelBeatClock | null;
  onProgress?: (fraction: number) => void;
  signal?: AbortSignal;
}

/** Record the reel in real time and hand back the file. */
export function recordReel(opts: RecordOptions): Promise<{ blob: Blob; ext: string }> {
  return new Promise((resolve, reject) => {
    const format = pickVideoFormat((m) => MediaRecorder.isTypeSupported(m));
    if (!format) {
      reject(
        new Error(
          i18nT('stats.year.video.errCannotRecord', {
            defaultValue: 'This browser cannot record video',
          }),
        ),
      );
      return;
    }
    const canvas = document.createElement('canvas');
    canvas.width = opts.card.width;
    canvas.height = opts.card.height;
    const ctx = canvas.getContext('2d');
    if (!ctx) {
      reject(new Error(i18nT('stats.year.video.errNoCanvas', { defaultValue: 'No canvas' })));
      return;
    }
    const stream = canvas.captureStream(30);
    for (const track of opts.audio?.getAudioTracks() ?? []) stream.addTrack(track);
    const recorder = new MediaRecorder(stream, {
      mimeType: format.mime,
      videoBitsPerSecond: 8_000_000,
    });
    const chunks: Blob[] = [];
    recorder.ondataavailable = (e) => {
      if (e.data.size) chunks.push(e.data);
    };
    recorder.onstop = () => {
      for (const t of stream.getTracks()) t.stop();
      if (opts.signal?.aborted) {
        reject(new DOMException('Cancelled', 'AbortError'));
        return;
      }
      resolve({ blob: new Blob(chunks, { type: format.mime.split(';')[0] }), ext: format.ext });
    };
    const total = reelDuration(opts.scenes);
    let start: number | null = null;
    const tick = (now: number) => {
      if (opts.signal?.aborted) {
        recorder.stop();
        return;
      }
      if (start === null) start = now;
      const t = now - start;
      drawReelFrame(
        ctx,
        opts.card,
        opts.year,
        opts.scenes,
        Math.min(t, total),
        opts.images,
        opts.cardImages,
        opts.beat,
      );
      opts.onProgress?.(Math.min(1, t / total));
      if (t < total) requestAnimationFrame(tick);
      else recorder.stop();
    };
    // the first frame before recording starts, so the file never opens black
    drawReelFrame(
      ctx,
      opts.card,
      opts.year,
      opts.scenes,
      0,
      opts.images,
      opts.cardImages,
      opts.beat,
    );
    recorder.start(250);
    requestAnimationFrame(tick);
  });
}
