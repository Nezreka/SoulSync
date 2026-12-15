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

// Draw a complete street between districts. All coordinates are relative to
// the start of its 60 seconds, including the overlap behind adjoining scenery.
export function greenway(j: Journey, x: number, w: number, i: number, t: number) {
  if (x > w + 190 || x + plan.buffer < -190) return;
  const c = j.c;
  const id = mod(i, plan.route.length);
  c.save();
  c.translate(x, 0);
  const light = (u: number, y: number, r = 26) =>
    j.glow(u, y, r + 2 * Math.sin(t * 1.7 + u), '#ffb54c66');
  const ripple = (u: number, y: number, width: number) => {
    for (let k = 0; k < 38; k++) {
      const a = t * 1.4 + k;
      j.oval(
        u + (noise(k) - 0.5) * width + 4 * Math.sin(a),
        y + noise(k + 42) * 15,
        3 + Math.sin(a) * 2,
        0.85,
        '#ffdfa178',
      );
    }
  };
  const smoke = (u: number, y: number) => {
    c.save();
    for (let n = 0; n < 14; n++) {
      const a = mod(n / 14 + t * 0.09, 1);
      c.globalAlpha = 0.35 * (1 - a);
      j.glow(u + 40 * a + 6 * Math.sin(7 * a), y - 94 * a, 6 + 22 * a, '#cdccdfc0');
    }
    c.restore();
  };
  const walkers = (u: number, seed: number) => {
    const span = mod(t * 21 + seed * 8, 830);
    const pos = u + Math.min(span, 830 - span);
    j.person(pos, 958, seed);
    j.person(pos + 23, 957, seed + 4);
  };
  switch (id) {
    case 0: // Brownstones give way to porches around the village bandstand.
      j.cutout('terraces', plan.terraces[0], 1080, 946, 2250);
      for (const u of [363, 854, 1105, 1612, 2026]) light(u, 850);
      smoke(622, 604);
      j.cutout('greenways', plan.greenways[0], 1210, 950, 1050);
      walkers(117, i);
      break;
    case 1: // Playground, dunes, then the lighthouse approach.
      j.cutout('greenways', plan.greenways[1], 758, 944, 1740);
      j.cutout('waysides', plan.waysides[0], 503, 949, 1090);
      j.cutout('landings', plan.landings[0], 1515, 948, 1190);
      light(1505, 693);
      light(1277, 847);
      ripple(1914, 922, 214);
      for (let n = 0; n < 15; n++) {
        const age = mod(t * 0.11 + noise(n), 1);
        j.oval(65 + n * 55 + 11 * Math.cos(age * 10), 888 - 66 * age, 2, 1.3, '#ffce6b8c');
      }
      break;
    case 2: // Creek and fruit stand below the first orchard.
      j.cutout('landings', plan.landings[1], 1414, 923, 1680);
      j.cutout('greenways', plan.greenways[1], 650, 950, 1550);
      ripple(825, 925, 95);
      j.cutout('waysides', plan.waysides[1], 1548, 948, 1030);
      for (const side of [-1, 1])
        for (let n = 0; n < 5; n++)
          light(1548 + side * (212 + n * 35), 798 + 12 * Math.sin(0.8 * n), 16);
      smoke(1748, 493);
      break;
    case 3: // Passengers wait as the yard signal changes.
      j.cutout('greenways', plan.greenways[1], 1060, 940, 2460);
      j.cutout('landings', plan.landings[2], 1620, 949, 1240);
      j.cutout('waysides', plan.waysides[2], 569, 950, 1180);
      walkers(228, i);
      const signal = mod(t, 32) < 21 ? '#f44734' : '#76ffa8';
      j.glow(1772, 649, 18, signal + 'ac');
      j.oval(1772, 649, 3, 3, signal);
      ripple(2050, 926, 102);
      break;
    case 4: // Wharf at the end of the freight line.
      j.cutout('greenways', plan.greenways[1], 562, 938, 1450);
      j.cutout('waysides', plan.waysides[3], 442, 948, 936);
      j.cutout('landings', plan.landings[3], 1500, 947, 1280);
      ripple(472, 923, 663);
      ripple(1540, 925, 862);
      smoke(294, 646);
      light(1668, 674);
      // The little red crane takes up the slack and lifts a crate from the pier.
      c.save();
      c.translate(1841, 538);
      const line = 220 + 56 * Math.sin(t * 0.24);
      c.rotate(0.035 * Math.sin(t * 0.65));
      j.path('#211d30', 2, 0, 0, 0, line, -16, line + 19, 16, line + 19, 0, line);
      j.box(-18, line + 19, 36, 25, '#332335');
      j.box(-16, line + 21, 32, 21, '#8e5c43');
      j.path('#492e30', 3, -14, line + 22, 14, line + 41);
      j.path('#492e30', 3, 14, line + 22, -14, line + 41);
      c.restore();
      break;
    case 5: // Marina to clocktower and restaurants on the city shore.
      j.cutout('terraces', plan.terraces[1], 1080, 972, 2230);
      // The quay clock keeps local time.
      const now = new Date();
      const minute = now.getMinutes() + now.getSeconds() / 60;
      for (const [angle, length] of [
        [(minute * Math.PI) / 30, 13],
        [((now.getHours() + minute / 60) * Math.PI) / 6, 9],
      ]) {
        j.path(
          '#392232',
          2,
          1445,
          726,
          1445 + length * Math.sin(angle),
          726 - length * Math.cos(angle),
        );
      }
      ripple(295, 920, 405);
      for (const u of [595, 730, 1033, 1234, 1702, 2080]) light(u, 838);
      walkers(1490, i);
      break;
  }
  c.restore();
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

export function lookout(j: Journey, x: number, y: number, index: number, bridge = false) {
  const roll = encounter(index + 19, j.seed);
  if (roll >= 0.6) return;
  const owl = bridge || roll < 0.3;
  const rect = plan.county[owl ? 7 : 8];
  const width = ((bridge ? 47 : 54) * rect[2]) / rect[3];
  // Both capes extend left of the figure. Anchor the boots, not the cape.
  if (bridge) j.glow(x - 4, y - 25, 52, '#ffdb974d');
  j.oval(x, y, bridge ? 12 : 15, 1.8, '#191328ab');
  j.cutout('county', rect, x - width * 0.2, y + 1, width);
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
