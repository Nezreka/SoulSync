import type { HolidayId } from './holidays';
import type { Journey } from './journey';

import plan from '../../../../../static/screensaver/journey.json';

const themes: HolidayId[] = ['christmas', 'halloween', 'thanksgiving', 'fireworks'];
const mod = (x: number, n: number) => ((x % n) + n) % n;
// Keep physical distances separate from the six normal district identities.
export function section(i: number, h: HolidayId | null) {
  if (!h) return i;
  const n = plan.route.length,
    lap = Math.floor(i / (n + 1)),
    pos = mod(i, n + 1);
  return pos === 4 ? null : lap * n + pos - Number(pos > 4);
}

// Meeus, Astronomical Algorithms ch. 48, truncated phase-angle series.
// Positive illuminated limb points right during waxing (north-up view).
export function moonPhase(ms: number) {
  const d = ms / 86400000 - 10957.5;
  const rad = Math.PI / 180;
  const D = (297.8501921 + 12.19074912 * d) * rad;
  const M = (357.5291092 + 0.98560028 * d) * rad;
  const m = (134.9633964 + 13.06499295 * d) * rad;
  const s = Math.sin;
  const angle =
    D +
    rad *
      (6.289 * s(m) -
        2.1 * s(M) +
        1.274 * s(2 * D - m) +
        0.658 * s(2 * D) +
        0.214 * s(2 * m) +
        0.11 * s(D));
  return { fraction: (1 - Math.cos(angle)) / 2, waxing: s(angle) >= 0 };
}
export function celestial(j: Journey, x: number, y: number, day: boolean, h: HolidayId | null) {
  const c = j.c;
  const { fraction, waxing } = moonPhase(Date.now());
  c.save();
  c.translate(x, y);
  if (day) {
    j.glow(0, 0, 275, '#ffba5666');
    j.glow(0, 0, 114, '#fff8b6df');
    const g = c.createRadialGradient(-9, -16, 8, 0, 0, 64);
    g.addColorStop(0, '#fffef5');
    g.addColorStop(0.78, '#ffe59f');
    g.addColorStop(1, '#ffa758');
    j.oval(0, 0, 63, 63, g);
    c.globalAlpha *= 0.75;
    j.cutout('luminaries', [305, 9, 269, 272], 0, 63, 126);
  } else {
    const f = 2 * fraction - 1;
    c.save();
    c.globalAlpha *= Math.sqrt(fraction);
    j.glow(0, 0, 210, '#ffebbd68');
    c.restore();
    if (!waxing) c.scale(-1, 1);
    c.rotate(0.14);
    j.oval(0, 0, 63, 63, '#23274770');
    c.beginPath();
    c.arc(0, 0, 63, -Math.PI / 2, Math.PI / 2);
    c.ellipse(0, 0, 63 * Math.abs(f), 63, 0, Math.PI / 2, Math.PI * 1.5, f < 0);
    c.clip();
    const g = c.createRadialGradient(16, -17, 0, 0, 0, 65);
    g.addColorStop(0, '#fffbea');
    g.addColorStop(0.86, h === 'halloween' ? '#ffae61' : '#ecddc1');
    g.addColorStop(1, '#fff8df');
    j.box(-64, -64, 128, 128, g);
    // Reverse the mask transform before painting so that the lunar
    // surface keeps its orientation on both sides of full moon.
    if (!waxing) c.scale(-1, 1);
    c.globalAlpha *= h === 'halloween' ? 0.38 : 0.86;
    j.cutout('luminaries', [12, 9, 269, 271], 0, 63, 126);
  }
  c.restore();
  return day ? 1 : fraction;
}

export function bird(
  j: Journey,
  x: number,
  y: number,
  phase: number,
  width: number,
  gull: boolean,
) {
  const n = [0, 1, 2, 3, 2, 1, 2, 2][mod(Math.floor(phase), 8)];
  const top = gull ? 314 : 0;
  j.cutout(
    'seasons',
    [n * 314, top, 314, gull ? 298 : 310],
    x,
    y + width * (gull ? 0.41 : 0.43),
    width,
  );
}

export function trim(j: Journey, h: HolidayId, x: number, top: number, k: number) {
  const id = themes.indexOf(h);
  j.cutout('seasons', [id * 314, 947, 314, 307], x + 16, top + 94, 46);
  if (k % 3 === 0) j.cutout('seasons', [id * 314, 618, 314, 318], x - 51, 955, id === 0 ? 105 : 78);
}

// Hand-trimmed bounds keep feet registered through the walk and peck cycles.
const elves = [
  [40, 0, 244, 294],
  [365, 0, 234, 294],
  [681, 0, 232, 297],
  [987, 0, 250, 298],
];
const wings = [
  [0, 320, 311, 216],
  [295, 375, 353, 133],
  [656, 363, 258, 201],
  [1022, 362, 146, 199],
];
const flock = [
  [10, 578, 256, 261],
  [318, 580, 256, 259],
  [634, 585, 272, 255],
  [943, 594, 289, 245],
];
const accents = ['#ffee98', '#ff883c', '#ffbf54', '#8cefff'];

function procession(j: Journey, x: number, w: number, id: number, t: number) {
  const c = j.c;
  for (let i = 0; i < 9; i++) {
    const direction = i % 3 === 0 ? -1 : 1;
    const stride = t * (i % 2 ? 36 : 46) + i * 907;
    const u = direction > 0 ? mod(stride, 6100) - 950 : 5150 - mod(stride, 6100);
    if (x + u < -100 || x + u > w + 100) continue;
    const y = 924 + (i % 3) * 10;
    if (id === 0) {
      c.save();
      c.translate(u, y);
      c.scale(direction, 1);
      j.oval(0, 0, 23, 4, '#20162d69');
      j.cutout('revelers', elves[Math.floor(stride / 6) % 4], 0, 0, 45);
      c.restore();
    } else if (id === 1) {
      if (i % 2) continue;
      c.save();
      c.globalAlpha = 0.49 + 0.23 * Math.sin(t + i);
      c.translate(u, 801 + 53 * Math.sin(t * 0.97 + i));
      c.scale(direction, 1);
      j.glow(0, -25, 65, '#c2fafe70');
      j.cutout('revelers', [285, 893, 270, 278], 0, 0, 64);
      c.restore();
    } else if (id === 3) j.person(u, y, i);
  }
  if (id === 2) {
    for (const base of [-790, 1380, 2930, 4780]) {
      for (let n = 0; n < 3; n++) {
        // Traverse a patch, stop to feed, turn while the head is down.
        const beat = mod(t * 0.071 + n * 0.19 + base * 0.01, 2);
        const step = Math.min(1, (beat % 1) * 1.65);
        const u = base + 117 * n + (beat < 1 ? step : 1 - step) * 76;
        if (x + u < -80 || x + u > w + 80) continue;
        const y = 935 - n * 12;
        const frame = step < 1 ? Math.floor(step * 10) % 2 : Math.sin(beat * 41) > 0.1 ? 3 : 2;
        c.save();
        c.translate(u, y);
        c.scale(beat < 1 ? 1 : -1, 1);
        j.oval(0, 0, 30, 4, '#22153188');
        j.cutout(
          'revelers',
          flock[frame],
          frame === 3 ? 5 : 0,
          0,
          flock[frame][2] * (0.25 - n * 0.027),
        );
        c.restore();
      }
    }
  }
}

function skyShow(j: Journey, w: number, id: number, t: number, center: number) {
  const opacity = j.c.globalAlpha;
  const c = j.c;
  if (id === 1) {
    for (let n = 0; n < 22; n++) {
      const p = mod(t * 0.078 + n * 0.027, 1);
      const u = center + (n % 2 ? 1 : -1) * p * (1740 + n * 46);
      if (u < -90 || u > w + 90) continue;
      const frame = [0, 1, 2, 3, 2, 1][Math.floor(t * (14 + (n % 5)) + n) % 6];
      const y = 522 - 320 * p + 56 * Math.sin(12 * p + n) + 32 * Math.cos(n * 29);
      c.save();
      c.translate(u, y);
      c.rotate(0.32 * Math.sin(10 * p + n));
      const rect = wings[frame],
        s = (0.048 + 0.22 * p) * rect[2];
      j.cutout('revelers', rect, 0, ((s * rect[3]) / rect[2]) * (frame === 0 ? 0.68 : 0.44), s);
      c.restore();
    }
  }
  if (id === 0 || id === 3) {
    const u = mod(t * (id === 0 ? 107 : 21), w + 580) - 290;
    const y = 326 + 31 * Math.sin(t * 0.41);
    if (id === 0) {
      for (let n = 0; n < 34; n++) {
        const p = mod(n * 0.293 + t * 0.73, 1);
        c.globalAlpha = opacity * (1 - p);
        j.oval(
          u - 86 - p * 217,
          y - 29 + p * 28 * Math.sin(n * 71) + 10 * Math.sin(p * 5),
          2,
          2,
          '#fff2af',
        );
      }
      c.globalAlpha = opacity;
      j.cutout('revelers', [560, 907, 429, 209], u, y, 195);
    } else {
      j.cutout('revelers', [1001, 858, 253, 375], u, y + 89, 122);
      j.glow(u, y + 38, 31 + 8 * Math.sin(t * 4), '#ffb748ab');
      for (let k = 0; k < 3; k++) {
        const p = mod(t * 0.31 + k * 0.37, 1),
          cx = mod(Math.floor(t * 0.31 + k * 0.37) * 831 + k * 311, w);
        const cy = 176 + 89 * k;
        c.globalAlpha = opacity * Math.sin(Math.PI * p);
        const color = ['#ff986b', '#93efff', '#ffcf70'][k];
        j.glow(cx, cy, 128, color + '52');
        for (let n = 0; n < 54; n++) {
          const a = n * 2.4,
            r = (1 - (1 - p) ** 3) * (n % 2 ? 113 : 72);
          j.oval(cx + r * Math.cos(a), cy + r * Math.sin(a) + 97 * p * p, 2.4, 2.4, color);
        }
        c.globalAlpha = opacity;
      }
    }
  }
}

function landmark(j: Journey, left: number, id: number, t: number) {
  const c = j.c;
  const top = [0, 250, 498, 750][id],
    height = [245, 244, 248, 258][id];
  c.save();
  c.translate(left, 834);
  c.scale(1.5, 1.5);
  c.translate(0, -height);
  const street = j.art.get('festival-streets.png');
  if (street && id === 0) {
    c.drawImage(street, 0, 18, 1536, height - 18, 0, 18, 1536, height - 18);
    for (let r = 0; r < 18; r++) {
      c.globalAlpha = r / 18;
      c.drawImage(street, 0, r, 1536, 1, 0, r, 1536, 1.1);
    }
    c.globalAlpha = 1;
    for (const [u, y] of [
      [165, 54],
      [629, 38],
      [652, 38],
      [867, 19],
      [895, 27],
      [1456, 70],
    ]) {
      for (let n = 0; n < 17; n++) {
        const p = mod(t * 0.136 + n / 17 + u * 0.7, 1);
        const a = 7 * p + t * 0.82 + u;
        c.globalAlpha = 0.54 * (1 - p) ** 1.6;
        j.glow(
          u + p * (68 + 23 * Math.sin(a)),
          y - 156 * p + 5 * Math.sin(2 * a),
          10 + p * 47,
          '#ede3fae2',
        );
      }
    }
    c.globalAlpha = 1;
    j.glow(1121, 31, 48 + 12 * Math.sin(t * 2), '#ffec8aac');
  } else j.cutout('festival-streets', [0, top, 1536, height], 768, height, 1536);
  if (id === 3) {
    for (let n = 0; n < 24; n++) {
      const a = (n * Math.PI) / 12;
      j.glow(
        431 + 99 * Math.cos(a),
        104 + 99 * Math.sin(a),
        14,
        Math.sin(a * 3 - t * 3) > 0 ? '#ffe6a5ee' : '#d45cff89',
      );
    }
  }
  for (let n = 0; n < 19; n++) {
    c.globalAlpha = 0.45 + 0.23 * Math.sin(n * 6.7 + t * 2);
    j.glow(45 + n * 80, height - 47, 34, accents[id] + '83');
  }
  c.restore();
}

export function holidayDepth(x: number, w: number) {
  const offset = x + 2160 - w / 2;
  return { woods: w / 2 + 0.61 * offset, square: w / 2 + 0.79 * offset };
}

// Project the woodland behind both the square and the adjoining districts.
// The outer panels stay inside the approach so no tree pops in at a slot boundary.
export function holidayWoods(j: Journey, x: number, w: number) {
  const center = holidayDepth(x, w).woods;
  for (const u of [center - 925, center + 925]) {
    if (u < -1120 || u > w + 1120) continue;
    j.cutout('greenways', plan.greenways[1], u, 955, 2240);
  }
}

export function holidayTown(j: Journey, x: number, w: number, h: HolidayId, t: number) {
  if (x > w + 2450 || x + 6480 < -220) return;
  const c = j.c,
    id = themes.indexOf(h);
  const center = x + 2160 - w / 2;
  const strength = Math.min(1, Math.max(0, (4290 + w / 2 - Math.abs(center)) / 1024));
  const mid = holidayDepth(x, w).square;
  c.save();
  if (strength > 0) {
    c.save();
    // Fade airborne visitors only at the outer edges of the approach.
    c.globalAlpha = strength;
    skyShow(j, w, id, t, mid);
    c.restore();
  }
  c.translate(x, 0);
  const plaza = mid - x;
  c.fillStyle = j.wash(
    800,
    960,
    ...[
      ['#697297', '#c3c8df', '#777fa3'],
      ['#19192e', '#564264', '#261d38'],
      ['#452f33', '#916446', '#48343c'],
      ['#372948', '#88646d', '#48324b'],
    ][id],
  );
  c.beginPath();
  c.moveTo(plaza - 3150, 960);
  c.quadraticCurveTo(plaza - 1940, 801, plaza - 1070, 804);
  c.lineTo(plaza + 1070, 804);
  c.quadraticCurveTo(plaza + 1940, 801, plaza + 3150, 960);
  c.fill();
  landmark(j, plaza - 1152, id, t);
  for (let n = 0; n < 13; n++) {
    const u = plaza - 1080 + n * 180;
    j.oval(u, 837, 130, 7, '#251d382b');
    j.glow(u, 832, 79, accents[id] + '37');
  }
  for (let n = 0; n < 250; n++) {
    const u = plaza + mod(n * 243.83, 3000) - 1500;
    if (x + u < 0 || x + u > w) continue;
    const p = mod(n * 0.618, 1);
    j.oval(u, 850 + p * 99, 2 + p * 8, 1, n % 2 ? '#fff2bb38' : '#30173e36');
  }
  // Two low runs of festival lights leave a clear approach to the main doors.
  for (const side of [-1, 1]) {
    for (let span = 0; span < 4; span++) {
      const start = plaza + side * (190 + span * 201);
      if (x + start < -230 || x + start > w + 230) continue;
      const end = start + side * 201;
      j.oval(start, 876, 19, 3, '#231d3952');
      c.fillStyle = '#302137';
      c.fillRect(start - 4, 795, 8, 81);
      if (span === 3) c.fillRect(end - 4, 795, 8, 81);
      c.beginPath();
      c.moveTo(start, 799);
      c.quadraticCurveTo((start + end) / 2, 844, end, 799);
      c.strokeStyle = '#251c32';
      c.lineWidth = 2;
      c.stroke();
      for (let n = 0; n <= 10; n++) {
        const p = n / 10,
          u = start + side * 201 * p,
          v = 803 + 90 * p * (1 - p);
        const color = n % 2 ? accents[id] : ['#ff8969', '#c08aff', '#ff9252', '#ff7282'][id];
        j.glow(u, v, 13 + 4 * Math.sin(t * 1.8 + span + n), color + 'b2');
        j.oval(u, v, 3.1, 4.4, color);
        j.oval(u, v - 1, 1.8, 2.2, '#fff7ce');
      }
    }
  }
  j.cutout('landings', plan.landings[1], -1390, 965, 1840);
  j.cutout('greenways', plan.greenways[0], -473, 959, 1250);
  const row = [0, 311, 618, 943][id],
    gateHeight = [290, 286, 304, 293][id];
  j.cutout('festive-gates', [0, row, 621, gateHeight], -1100, 957, 895);
  j.cutout('landings', plan.landings[2], 5960, 958, 1230);
  if (id !== 2) j.cutout('festive-gates', [628, row, 626, gateHeight], 4915, 958, 895);
  else j.cutout('greenways', plan.greenways[0], 4980, 961, 1280);
  const y = [0, 257, 507, 749][id],
    height = [244, 235, 230, 261][id];
  for (const [u, col, size] of [
    [397, 0, 863],
    [3923, 1, 845],
    [1160, 1, 547],
    [3220, 0, 535],
  ]) {
    if (x + u < -500 || x + u > w + 500) continue;
    j.oval(u, 917, size * 0.48, 12, '#24132f55');
    j.cutout('markets', [col * 768, y, 768, height], u, 922, size);
    j.glow(u, 873, 85, accents[id] + '4b');
  }
  for (const u of [-1750, 872, 3410, 4490]) {
    j.cutout('seasons', [id * 314, 618, 314, 318], u, 951, id === 0 ? 171 : 102);
  }
  if (id === 1) {
    j.oval(1740, 937, 45, 6, '#24112c91');
    j.cutout('revelers', [28, 847, 228, 403], 1740, 938, 82);
    j.glow(1769, 852, 35 + 6 * Math.sin(t * 4), '#ffbd52b9');
  }
  procession(j, x, w, id, t);
  for (const u of [-2100, 0, 4318])
    j.cutout('promenade', plan.promenade[id === 2 ? 2 : 3], u, 957, 315);
  c.restore();
  if (id === 1 || id === 2) {
    c.save();
    for (let n = 0; n < 80; n++) {
      const p = mod(t * 0.087 + n * 0.618, 1);
      const u = mod(n * 327.2 + t * 39, w + 120) - 60 + 35 * Math.sin(9 * p + n);
      c.globalAlpha = strength * Math.sin(Math.PI * p);
      c.save();
      c.translate(u, 449 + 499 * p);
      c.rotate(n + p * 14);
      j.oval(0, 0, 5, 1 + Math.abs(Math.cos(n + p * 16)), n % 2 ? '#ffb251' : '#c96930');
      c.restore();
    }
    c.restore();
  }
}

export function winterFlurries(j: Journey, x: number, w: number, t: number) {
  const strength = Math.min(1, Math.max(0, (4290 + w / 2 - Math.abs(x + 2160 - w / 2)) / 1250));
  if (!strength) return;
  const c = j.c;
  c.save();
  for (let n = 0; n < 370; n++) {
    const z = 0.27 + 0.73 * mod(n * 0.618, 1);
    const y = mod(n * 137.1 + t * 105 * z, 1100) - 10;
    const u = mod(n * 379.2 + t * (21 * z - 36) + 32 * Math.sin(n + t * 0.75), w + 20) - 10;
    c.globalAlpha = strength * (0.24 + 0.64 * z);
    j.oval(u, y, 3.4 * z, 3.4 * z, '#f5faff');
  }
  c.restore();
}
