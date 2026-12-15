import type { Journey } from './journey';

import plan from '../../../../../static/screensaver/journey.json';

const mod = (v: number, n: number) => ((v % n) + n) % n;
const noise = (i: number) => mod(Math.sin(i * 91.172) * 9283, 1);
const ramp = (v: number) => {
  const u = Math.min(1, Math.max(0, v));
  return u * u * (3 - 2 * u);
};

// Keep the event decision fixed for the whole time an anchor is in view.
export function encounter(index: number, seed: number) {
  return noise(index * 43 + seed + 7);
}

export function greenway(j: Journey, x: number, w: number, i: number, t: number) {
  const width = plan.buffer + 380;
  if (x > w + 190 || x + plan.buffer < -190) return;
  const id = mod(i, 6);
  const garden = id === 0 || id === 5;
  const c = j.c;
  c.save();
  c.translate(x + plan.buffer / 2, 0);
  if (id === 1 || id === 4) c.scale(-1, 1);
  j.cutout('greenways', plan.greenways[garden ? 0 : 1], 0, 952, width);
  const lamps = garden ? [480, 687, 955, 1693] : [646, 824, 941, 1094, 1618];
  for (const u of lamps) {
    const a = width * (u / 2172 - 0.5);
    j.glow(a, garden ? 852 : 843, 33, '#ffad5057');
  }
  if (!garden) {
    for (let n = 0; n < 14; n++)
      j.oval(
        207 + Math.sin(n + t * 1.5) * 7,
        920 + n * 1.8,
        4 + 4 * Math.cos(n + t),
        0.8,
        '#ffe2ac77',
      );
  }
  c.restore();
  // Landmarks sit on the path and overlap the wooded backdrop.
  const landmark = [-1, 0, 1, 2, 3, -1][id];
  if (landmark >= 0) {
    const u = x + plan.buffer * (id === 1 ? 0.39 : id === 2 ? 0.64 : 0.5);
    const size = [880, 910, 1120, 827][landmark];
    j.cutout('waysides', plan.waysides[landmark], u, 948, size);
    if (landmark === 1) {
      for (const dir of [-1, 1])
        for (let n = 0; n < 5; n++) {
          const b = u + dir * (203 + 31 * n);
          j.glow(b, 805 + 15 * Math.sin(n * 0.77), 13 + 4 * Math.sin(t * 2 + n), '#ffc1557a');
        }
    }
    if (landmark === 2) {
      // Station bell and carriage lamps.
      for (const b of [-55, 122, 266, 329, 397])
        j.glow(u + b, 820, 23 + 4 * Math.sin(t * 1.3 + b), '#ffb75550');
    }
    if (landmark === 3) {
      for (let n = 0; n < 24; n++)
        j.oval(
          u + Math.sin(n * 73) * 302,
          918 + mod(n * 11, 22),
          8 + 7 * Math.sin(n + t * 2),
          1,
          '#ffd29869',
        );
    }
  }
  if (id === 0 || id === 5) {
    const phase = encounter(i - id, j.seed);
    if ((id === 0) === phase < 0.75) {
      const center = x + plan.buffer * 0.55;
      for (let k = 0; k < 3; k++) {
        const beat = t * 3.7 + k * 0.85;
        const u = center + (k - 1) * 62 + 5 * Math.sin(beat);
        const height = Math.max(0, Math.sin(beat)) ** 2 * 12;
        j.oval(u, 956, 20, 3, '#130f2680');
        c.save();
        c.translate(u, 956 - height);
        c.rotate(0.115 * Math.cos(beat));
        j.cutout('keepsakes', plan.keepsakes[[1, 0, 2][k]], 0, 0, k === 1 ? 66 : 43);
        c.restore();
      }
      j.cutout('keepsakes', plan.keepsakes[3], center + 111, 955, 32);
    }
  }
}

export function banner(j: Journey, w: number, t: number) {
  const period = plan.block / plan.speed;
  const n = Math.floor(t / period);
  const age = mod(t, period) - 55 - 14 * encounter(n, j.seed);
  if (mod(n + j.seed, 2)) {
    const car = mod(n + j.seed, 4) === 1;
    const a = age / (car ? 13 : 59);
    if (a < 0 || a > 1) return;
    const x = w + 140 - (w + 280) * a;
    const y = car ? 324 - a * 177 : 238 + 17 * Math.sin(t * 0.41);
    j.c.save();
    j.c.translate(x, y);
    j.c.rotate(car ? 0.09 : 0.07 * Math.sin(t * 0.56));
    j.cutout('cameos', plan.cameos[car ? 1 : 3], 0, 0, car ? 136 : 78);
    if (car) {
      for (const u of [-35, 39]) j.glow(u, -5, 17, '#5ffaffb0');
      for (let k = 0; k < 18; k++) {
        const p = mod(t * 1.6 + k * 0.618, 1);
        j.c.globalAlpha = 1 - p;
        j.oval(64 + p * 82, -15 + noise(k) * 11, 4, 1, '#80dafb');
      }
    }
    j.c.restore();
    return;
  }
  const p = age / 40;
  if (p < 0 || p > 1) return;
  const c = j.c;
  c.save();
  c.translate(w + 110 - (w + 640) * p, 151 + 19 * Math.sin(t * 0.38));
  j.cutout('county', plan.county[5], 0, 48, 150);
  j.oval(-70, 17, 4, 34, '#ffedbc40');
  const flutter = (u: number) =>
    5 * Math.sin(t * 3.6 + u * 0.035) + 6 * Math.sin(t * 1.5 + u * 0.013);
  j.path('#d9be94', 1, 63, 5, 122, flutter(0) - 18, 122, flutter(0) + 18, 63, 5);
  for (let u = 0; u < 243; u += 3) {
    const y = flutter(u);
    j.box(122 + u, y - 23, 3.5, 46, '#b53331');
    j.box(122 + u, y - 19, 3.5, 38, '#ffedbf');
  }
  for (const [k, ch] of 'SOUL CITY'.split('').entries()) {
    const u = 19 + 25 * k;
    j.label(ch, 122 + u, flutter(u) + 10, 30, 24, '#782434');
  }
  c.restore();
}

export function streak(j: Journey, w: number, t: number) {
  const cycle = Math.floor(t / 115);
  const p = mod(t, 115) - 12 - 82 * encounter(cycle + 90, j.seed);
  if (p < 0 || p > 1) return;
  const c = j.c;
  c.save();
  if (cycle % 2) {
    c.translate(w, 0);
    c.scale(-1, 1);
  }
  c.translate(p * (w + 560) - 50, 949);
  for (let k = 0; k < 42; k++) {
    const a = 1 - k / 42;
    c.globalAlpha = a * a;
    j.glow(-k * 11, -13 + 4 * Math.sin(k * 0.4), 23, '#196cff99');
    j.oval(-k * 11, -12 + Math.sin(k * 0.55) * 4, 14, 2 * a, '#7adfff');
    j.oval(-k * 11, -2 - noise(k) * 32, 4, 1, '#98faff');
  }
  c.restore();
}

export function lookout(j: Journey, x: number, y: number, index: number) {
  const roll = encounter(index + 19, j.seed);
  if (roll > 0.6) return;
  const owl = roll < 0.3;
  j.cutout('county', plan.county[owl ? 7 : 8], x - (owl ? 10 : 7), y + 2, owl ? 55 : 52);
}

export function watermill(j: Journey, x: number, t: number) {
  const c = j.c;
  c.save();
  c.translate(x, 829);
  c.beginPath();
  c.rect(-50, -52, 107, 84);
  c.clip();
  c.save();
  c.rotate(t * 0.32);

  j.oval(0, 0, 37, 37, '#221923');
  c.globalAlpha = 0.84;
  c.scale(1, 0.904);
  j.cutout('county', plan.county[6], 0, 42, 76);
  c.restore();
  for (let k = 0; k < 52; k++) {
    const a = mod(t * 1.25 + k * 0.618, 1);
    const u = 10 + 42 * (2 * a - a * a) + noise(k) * 7;
    const y = -48 + 79 * a * a;
    j.path(k % 3 ? '#99d7f4a4' : '#fffbd1ab', 1.4, u, y, u + 3 * (1 - a), y + 6 * a);
  }
  c.restore();
  for (let i = 0; i < 18; i++) {
    const age = mod(t * 1.6 + noise(i), 1);
    j.oval(
      x + 54 + age * (noise(i + 1) - 0.5) * 46,
      861 - 35 * age * (1 - age),
      1.5,
      1.2,
      '#c6eaffb0',
    );
  }
}

// The saucer arrives from above, lifts a cow and returns it to its spot.
export function herd(j: Journey, x: number, w: number, i: number, t: number) {
  const c = j.c;
  const lap = Math.floor(i / plan.route.length);
  const seconds = (Math.min(960, w * 0.5) - x) / plan.speed;
  const event = encounter(i, j.seed) < 0.68;
  for (let k = 0; k < 3; k++) {
    const base = x + 1440 * k;
    for (let n = 0; n < 3 - k; n++) {
      const u = base + 1030 + n * 126;
      if (u < -210 || u > w + 210) continue;
      const key = lap * 6 + k * 3 + n + j.seed;
      const id = mod(key, 6);
      const y = 851 + noise(key + 32) * 39;
      const size = [87, 81, 59, 89, 63, 84][id];
      const age = seconds - 70;
      const chosen = event && k === 1 && n === 0;
      const lift = chosen ? ramp((age + 6) / 5) * ramp((6 - age) / 4) : 0;
      if (chosen && Math.abs(age) < 14) {
        const beam = ramp((age + 9) / 2) * ramp((9 - age) / 2);
        const v = y - 315 - 695 * ramp((Math.abs(age) - 8) / 6) + 7 * Math.sin(t * 2);
        const b = u + 10 * Math.sin(t * 0.7);
        c.save();
        c.globalAlpha = beam;
        j.path(
          j.wash(v, y, '#70ffed90', '#acffd430'),
          0,
          b - 15,
          v,
          b + 15,
          v,
          u + 82,
          y,
          u - 82,
          y,
        );
        j.oval(u, y, 82, 10, '#aeffd880');
        for (let d = 0; d < 23; d++) {
          const p = mod(t * 0.32 + noise(d), 1);
          j.oval(u + (noise(d + 19) - 0.5) * (130 - p * 100), y + (v - y) * p, 1.4, 2, '#cfffe6');
        }
        c.restore();
        j.cutout('county', plan.county[4], b, v + 8, 191);
        j.glow(b, v, 45, '#77fff0a5');
      }
      j.oval(u, y - 2, size * 0.46, 5, '#16162b68');
      c.save();
      c.translate(u, y - lift * 184);
      if (key % 2) c.scale(-1, 1);
      c.rotate(lift * 0.14 * Math.sin(t * 2) + 0.014 * Math.sin(t + key));
      c.globalAlpha = 1 - ramp(lift * 7);
      if (id < 3) j.cutout('herd', plan.herd[id], 0, 0, size);
      else j.cutout('county', plan.county[id - 3], 0, 0, size);
      if (lift > 0) {
        c.globalAlpha = ramp(lift * 7);
        j.cutout('county', plan.county[3], 0, 0, 63);
      }
      c.restore();
    }
  }
}
