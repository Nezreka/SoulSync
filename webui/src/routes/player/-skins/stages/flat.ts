/** the cover as it is, an instant photo of it, and a title as big as it fits */

import type { Keep, Stage } from '../scene';

import { alpha, BLACK, css, darker, lighter, type Rgba } from '../color';
import { blank, on } from '../look';
import { cover, cut, linear, type Pen, rounded, setFont, words } from '../pen';

/** ``text`` in at most ``most`` lines no wider than ``wide``, the last one cut with dots */
export function wrap(
  g: Pen,
  text: string,
  wide: number,
  size: number,
  font: string,
  weight: number,
  most: number,
  keep?: Keep,
): string[] {
  const key = `${text}|${wide}|${size}|${font}|${most}`;
  const had = keep?.things.wrap as { key: string; lines: string[] } | undefined;
  if (had?.key === key) return had.lines;
  setFont(g, size, font, weight);
  const lines: string[] = [];
  let line = '';
  for (const word of text.split(/\s+/)) {
    const next = line ? `${line} ${word}` : word;
    if (!line || g.measureText(next).width <= wide) line = next;
    else {
      lines.push(line);
      line = word;
    }
  }
  if (line) lines.push(line);
  const shown = lines.slice(0, most);
  if (lines.length > most) shown[most - 1] = cut(g, lines.slice(most - 1).join(' '), wide);
  const out = shown.map((l) => cut(g, l, wide));
  if (keep) keep.things.wrap = { key, lines: out };
  return out;
}

/** only for the small pictures: on the page itself the cover is a real picture, with its video */
export const coverStage: Stage = {
  paint(g, w, h, scene) {
    const side = Math.min(w, h);
    const x = (w - side) / 2;
    const y = (h - side) / 2;
    const r = (scene.look.skin.corner / 360) * side;
    g.save();
    if (scene.look.light || scene.look.skin.back.kind !== 'flat') {
      g.shadowColor = css(BLACK, 0.4);
      g.shadowBlur = side * 0.08;
      g.shadowOffsetY = side * 0.02;
    }
    rounded(g, x, y, side, side, r);
    g.fillStyle = css(scene.look.ground);
    g.fill();
    g.restore();
    g.save();
    rounded(g, x, y, side, side, r);
    g.clip();
    cover(g, scene.art, x, y, side, side, blank(scene.look));
    g.restore();
  },
};

/** the picture is the background's */
export const posterStage: Stage = { paint() {} };

/** 88 by 107 mm, the real one's shape */
const PHOTO = 0.822;

/** an instant photo that develops when the song starts */
export const polaroidStage: Stage = {
  paint(g, w, h, scene, clock, keep) {
    const { look } = scene;
    const c = look.part('paper', '#F7F3EA');
    const tall = Math.min(h * 0.96, (w * 0.9) / PHOTO);
    const wide = tall * PHOTO;
    const song = `${scene.title}|${scene.art?.src ?? ''}`;
    if (keep.things.photo !== song) {
      keep.things.photo = song;
      keep.numbers.developed = scene.live ? 0 : 1;
    }
    const done = Math.min(1, keep.numbers.developed + (scene.live ? clock.dt / 4.2 : 1));
    keep.numbers.developed = done;
    g.save();
    g.translate(w / 2, h / 2);
    g.rotate((-2.4 * Math.PI) / 180);
    g.translate(-wide / 2, -tall / 2);
    g.save();
    g.shadowColor = css(BLACK, 0.45);
    g.shadowBlur = tall * 0.06;
    g.shadowOffsetY = tall * 0.018;
    rounded(g, 0, 0, wide, tall, 4);
    g.fillStyle = linear(g, 0, 0, 0, tall, [
      [0, lighter(c, 0.12)],
      [1, darker(c, 0.05)],
    ]);
    g.fill();
    g.restore();
    const pad = tall * 0.052;
    const side = wide - pad * 2;
    const top = tall * 0.06;
    cover(g, scene.art, pad, top, side, side, blank(look));
    const veil = (1 - done) ** 2;
    if (veil > 0) {
      g.fillStyle = `rgba(36, 26, 20, ${veil})`;
      g.fillRect(pad, top, side, side);
    }
    g.lineWidth = 1;
    g.strokeStyle = css(BLACK, 0.22);
    g.strokeRect(pad + 0.5, top + 0.5, side - 1, side - 1);
    words(g, scene.title, wide / 2, (top + side + tall) / 2, {
      size: tall * 0.055,
      color: on(c, look.part('pen', '#2B2A33')),
      font: 'hand',
      align: 'center',
      wide: side,
    });
    g.restore();
    return done < 1;
  },
};

interface Laid {
  key: string;
  size: number;
  lines: { text: string; wide: number }[];
  /** all lines side by side */
  total: number;
}

/** the biggest letters that keep every word whole and the title inside */
function biggest(g: Pen, title: string, font: string, weight: number, w: number, h: number) {
  const lay = (size: number) => {
    setFont(g, size, font, weight);
    const lines: string[] = [];
    let line = '';
    for (const word of title.split(/\s+/)) {
      const next = line ? `${line} ${word}` : word;
      if (!line || g.measureText(next).width <= w) line = next;
      else {
        lines.push(line);
        line = word;
      }
    }
    lines.push(line);
    return lines;
  };
  const fits = (size: number) => {
    const lines = lay(size);
    return lines.length * size * 0.98 <= h && lines.every((l) => g.measureText(l).width <= w);
  };
  let low = 14;
  let high = Math.max(20, h);
  for (let i = 0; i < 10; i++) {
    const mid = (low + high) / 2;
    if (fits(mid)) low = mid;
    else high = mid;
  }
  const lines = lay(low).map((l) => cut(g, l, w));
  return { size: low, lines: lines.map((text) => ({ text, wide: g.measureText(text).width })) };
}

/** the title fills with colour as the song goes on: whole lines, then into the next */
export const typeStage: Stage = {
  paint(g, w, h, scene, _clock, keep) {
    const { look } = scene;
    const { font, corner } = look.skin;
    const weight = font === 'mono' ? 700 : 900;
    const foot = Math.min(64, h * 0.18);
    const room = h - foot - 8;
    const key = `${scene.title}|${w}x${room}|${font}`;
    let laid = keep.things.type as Laid | undefined;
    if (laid?.key !== key) {
      const made = biggest(g, scene.title || ' ', font, weight, w, room);
      laid = { key, ...made, total: made.lines.reduce((sum, l) => sum + l.wide, 0) };
      keep.things.type = laid;
    }
    const step = laid.size * 0.98;
    const top = (room - step * laid.lines.length) / 2;
    setFont(g, laid.size, font, weight);
    g.textAlign = 'left';
    g.textBaseline = 'middle';
    let left = laid.total * scene.at;
    for (const [i, line] of laid.lines.entries()) {
      const y = top + step * (i + 0.5);
      g.fillStyle = css(alpha(look.ink, 0.26));
      g.fillText(line.text, 0, y);
      const played = Math.min(left, line.wide);
      left -= played;
      if (played <= 0) continue;
      g.save();
      g.beginPath();
      g.rect(0, y - step / 2, played, step);
      g.clip();
      g.fillStyle = css(look.accent);
      g.fillText(line.text, 0, y);
      g.restore();
    }
    g.save();
    rounded(g, 0, h - foot, foot, foot, Math.min(corner, foot / 2));
    g.clip();
    cover(g, scene.art, 0, h - foot, foot, foot, blank(look));
    g.restore();
    const ink: Rgba = look.ink;
    words(g, scene.artist, foot + 14, h - foot / 2, {
      size: foot * 0.3,
      color: ink,
      font,
      wide: w - foot - 14,
    });
  },
};
