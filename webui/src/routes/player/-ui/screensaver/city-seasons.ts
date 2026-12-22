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
    const pace =
      id === 3
        ? plan.speed + (i % 2 ? plan.motion.paradeSlow : plan.motion.paradeFast)
        : i % 2
          ? 36
          : 46;
    const stride = t * pace + i * 907;
    const cycle = mod(stride, 8400);
    const u =
      id === 0
        ? direction > 0
          ? cycle - 2040
          : 6360 - cycle
        : direction > 0
          ? mod(stride, 6100) - 950
          : 5150 - mod(stride, 6100);
    if (x + u < -100 || x + u > w + 100) continue;
    const y = 924 + (i % 3) * 10;
    if (id === 0) {
      c.save();
      c.globalAlpha = Math.min(1, cycle / 380, (8400 - cycle) / 380);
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
    } else if (id === 3) {
      c.save();
      c.translate(u, y);
      c.scale(direction, 1);
      j.person(0, 0, i, pace);
      c.restore();
    }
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

// Cross the clock tower once per lap. The TV visitor loops six times,
// with the other passes outside this district's visibility range.
export const workshopFlight = {
  at: 753,
  speed: 107,
  x: 2148,
  lap: ((plan.route.length + 1) * plan.block) / plan.speed,
};
export function workshopTime(t: number) {
  const { lap, at } = workshopFlight;
  return mod(t + lap / 2 - at, lap) - lap / 2;
}

// Draw the same right-facing flight pose in the player and in each TV frame.
export function drawSleigh(j: Journey, x: number, y: number, phase: number) {
  const img = j.art.get('sleigh.png');
  if (!img) return;
  const c = j.c;
  c.save();
  c.translate(x, y - 44);
  c.rotate(0.036 * Math.sin(phase));
  c.scale(-1, 1);
  c.drawImage(img, -132, -44, 264, 88);
  j.glow(121, 10, 29 + 5 * Math.cos(phase), '#ffd87377');
  c.restore();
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
    const u =
      id === 0
        ? center - 2160 + workshopFlight.x + workshopFlight.speed * workshopTime(t)
        : mod(t * 21, w + 580) - 290;
    const y = 326 + 31 * Math.sin(t * 0.41);
    if (id === 0) {
      if (u < -160 || u > w + 330) return;
      for (let n = 0; n < 34; n++) {
        const p = mod(n * 0.293 + t * 0.73, 1);
        c.globalAlpha = opacity * (1 - p);
        j.oval(
          u - 121 - p * 192,
          y - 29 + p * 28 * Math.sin(n * 71) + 10 * Math.sin(p * 5),
          2,
          2,
          '#fff2af',
        );
      }
      c.globalAlpha = opacity;
      drawSleigh(j, u, y, t * 0.7);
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
  j.cutout('festival-streets', [0, top, 1536, height], 768, height, 1536);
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

// The far bank is drawn in workshop pixels. Smoke and reflections share
// the building transform so neither can drift as the camera crosses the river.
function mill(j: Journey, mid: number, t: number) {
  const c = j.c;
  c.save();
  c.translate(mid, 755);
  c.scale(1.26, 1.26);
  c.translate(-1086, -485);
  for (const [x, y] of [
    [628, 225],
    [759, 226],
    [1377, 211],
    [1534, 231],
  ]) {
    j.chimney(x, y, x, 1.3);
  }
  c.globalAlpha = 1;
  j.cutout('northline', [0, 195, 2172, 290], 1086, 485, 2172);
  j.glow(1957, 265, 42 + 8 * Math.sin(t * 2), '#ffee92d0');
  // The millrace cascades into a fan of spray below the wheel.
  for (let i = 0; i < 36; i++) {
    const p = mod(t * 1.9 + i * 0.618, 1);
    const x = 316 + mod(i * 17, 43) + p * 14;
    j.oval(x, 446 + 32 * p * p, 1, 1 + 3 * p, '#e3faff87');
    j.oval(x + 7, 479 + 4 * Math.sin(9 * p + i), 4 * p, 1, '#e6ffffaa');
  }
  j.glow(956, 305, 58, '#ffdf7550');
  for (const x of [344, 552, 859, 1152, 1362, 1645, 1957]) {
    for (let n = 0; n < 21; n++) {
      const p = mod(n * 0.618 + t * 0.19, 1);
      const u = x + Math.sin(n * 23 + t * 1.5) * (8 + p * 48);
      c.globalAlpha = 0.54 * Math.sin(p * Math.PI);
      j.oval(
        u,
        485 + p * 104,
        4 + 12 * Math.sin(n + 2 * t) ** 2,
        1.25,
        x === 344 ? '#bfecff' : '#ffca73',
      );
    }
  }
  c.restore();
}

function northline(j: Journey, x: number, w: number, t: number, mid: number) {
  const c = j.c;
  c.save();
  // Taper the banks under the orchard and the railway cutting.
  c.translate(mid, 0);
  c.beginPath();
  c.moveTo(-3440, 960);
  c.bezierCurveTo(-3100, 825, -2000, 700, -1200, 701);
  c.lineTo(1180, 701);
  c.bezierCurveTo(2000, 700, 3100, 825, 3440, 960);
  c.closePath();
  c.fillStyle = j.wash(703, 948, '#6878a2', '#b6c5df', '#737ea2');
  c.fill();
  c.save();
  c.clip();
  c.fillStyle = j.wash(740, 913, '#51486a', '#253862', '#466286', '#1a274e');
  c.beginPath();
  c.moveTo(-1250, 737);
  c.lineTo(1220, 737);
  c.bezierCurveTo(770, 812, 510, 825, 1400, 939);
  c.lineTo(-1500, 939);
  c.bezierCurveTo(-320, 841, -1120, 798, -1250, 737);
  c.fill();
  c.clip();
  // Keep the open channel below the mill moving on the TV shimmer plane too.
  j.shimmer(0, 765, 1250, 69);
  for (let i = 0; i < 175; i++) {
    const u = mod(i * 761, 2300) - 1150 + 13 * Math.sin(i + t);
    j.oval(u, 757 + mod(i * 137, 170), 6 + 9 * Math.sin(i + t) ** 2, 1, '#c5e7ff48');
  }
  c.restore();
  if (Math.abs(mid - w / 2) < w / 2 + 1400) mill(j, 0, t);
  j.cutout('northline', [0, 0, 2172, 193], -2135, 866, 2260);
  j.cutout('northline', [0, 496, 2172, 228], 2140, 866, 2220);
  c.restore();

  c.save();
  c.translate(x, 0);
  c.fillStyle = j.wash(845, 960, '#dae2ed', '#9daed0', '#566387');
  c.beginPath();
  c.moveTo(-2120, 960);
  c.bezierCurveTo(-1920, 845, -870, 839, 150, 856);
  c.bezierCurveTo(1200, 881, 1550, 813, 2160, 907);
  c.bezierCurveTo(3010, 804, 3540, 886, 4410, 849);
  c.quadraticCurveTo(6160, 812, 6420, 960);
  c.fill();
  // Each approach has its own roadside landmarks. Keep the view across
  // the water open between the bakery and the parcel office.
  const fence = [0, 700, 765, 279],
    bank = [780, 681, 756, 300];
  // Root the firs in the back of the snowfield, behind the two shops.
  for (const [at, width, mirror] of [
    [165, 211, 1],
    [346, 170, 1],
    [876, 226, 1],
    [3350, 192, 1],
    [4020, 234, 1],
    [4160, 160, 1],
  ]) {
    const u = winterPosition(at, x, w, true);
    if (x + u < -width || x + u > w + width) continue;
    c.save();
    c.translate(u, 909);
    c.scale((mirror * width) / 204, width / 204);
    c.beginPath();
    c.moveTo(-102, -276);
    c.lineTo(102, -276);
    c.lineTo(102, -113);
    c.lineTo(76, -99);
    c.lineTo(95, -88);
    c.lineTo(79, -82);
    c.lineTo(94, -69);
    c.lineTo(68, -65);
    c.lineTo(81, -49);
    c.lineTo(57, -48);
    c.lineTo(89, -18);
    c.lineTo(96, -9);
    c.lineTo(54, -5);
    c.lineTo(-102, 0);
    c.closePath();
    c.clip();
    j.cutout('snowbank', [0, 700, 204, 276], 0, 0, 204);
    c.restore();
  }
  for (const [at, size, rect] of winterShops) {
    const u = winterPosition(at, x, w, false);
    if (x + u < -size / 2 || x + u > w + size / 2) continue;
    // Trace the eaves in source pixels to leave out the firs baked into
    // the sheet. Preserve the snow at the foundation and the front steps.
    c.save();
    const scale = size / rect[2];
    c.translate(u - size / 2, 935 - scale * rect[3]);
    c.scale(scale, scale);
    if (rect[0] === 0) j.chimney(257, 13, 257, 1.5);
    else j.chimney(240, 51, 240, 1.5);
    const outline = rect[0] === 0 ? bakery : postOffice;
    c.beginPath();
    for (const [a, b] of outline) c.lineTo(a - rect[0], b);
    c.closePath();
    c.clip();
    j.cutout('snowbank', rect, rect[2] / 2, rect[3], rect[2]);
    c.restore();
  }
  for (const [u, size, rect] of winterStops) {
    if (x + u < -size / 2 || x + u > w + size / 2) continue;
    j.cutout('snowbank', rect, u, 947, size);
  }
  j.cutout('snowbank', bank, 1370, 922, 936);
  c.save();
  c.translate(2950, 0);
  c.scale(-1, 1);
  j.cutout('snowbank', fence, 0, 943, 826);
  c.restore();
  j.cutout('snowbank', [0, 367, 766, 309], 2160, 922, 844);
  for (const u of [1904, 2415]) j.glow(u, 693, 47, '#ffbf7080');

  j.cutout('snowbank', fence, 5180, 960, 645);
  j.snowline(-2480, 1870, false);
  j.snowline(5210, 1210, true);
  j.cutout('landings', plan.landings[2], 6170, 960, 960);
  c.restore();
}

// Ease the offset at the approaches to stay inside the snowfield.
export function winterPosition(at: number, x: number, w: number, tree: boolean) {
  return at + (tree ? 218 : 46) * Math.tanh((w / 2 - x - at) / 800);
}
const bakery = [
  [119, 205],
  [120, 195],
  [179, 130],
  [207, 62],
  [207, 0],
  [544, 0],
  [544, 94],
  [583, 149],
  [635, 184],
  [639, 199],
  [628, 211],
  [619, 218],
  [619, 298],
  [646, 311],
  [682, 327],
  [734, 334],
  [745, 351],
  [54, 351],
  [71, 337],
  [116, 317],
  [132, 295],
  [145, 262],
  [145, 222],
];
const postOffice = [
  [790, 0],
  [1354, 0],
  [1354, 101],
  [1399, 176],
  [1398, 190],
  [1374, 205],
  [1374, 258],
  [1385, 296],
  [1413, 298],
  [1414, 320],
  [1464, 332],
  [1536, 351],
  [790, 351],
];
const winterShops: [number, number, number[]][] = [
  [550, 609, [0, 0, 745, 351]],
  [3735, 590, [790, 0, 746, 351]],
];
const winterStops: [number, number, number[]][] = [
  [-205, 860, [0, 700, 765, 279]],

  [4450, 740, [0, 700, 765, 279]],
  [5560, 795, [780, 353, 756, 325]],
];

export function holidayDepth(x: number, w: number) {
  const offset = x + 2160 - w / 2;
  return { woods: w / 2 + 0.46 * offset, square: w / 2 + 0.79 * offset };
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
  if (x > w + 2600 || x + 6480 < -330) return;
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
  if (h === 'christmas') {
    northline(j, x, w, t, mid);
    c.translate(x, 0);
    procession(j, x, w, id, t);
    c.restore();
    return;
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
  // Let the meadow run past the district boundary before the first gate.
  const grove = [
    [0, 159, 618, 430],
    [626, 161, 628, 428],
    [0, 710, 620, 486],
  ][id - 1];
  // The shelter belt has 15 transparent source rows below the paint.
  // Carry the verge through the join even where the cropped ends taper.
  const verge = ['#aeb4cd', '#33293e', '#594332', '#48324b'][id];
  j.box(-2160, 927, 8640, 23, j.wash(927, 939, verge + '00', verge));
  j.cutout('greenways', plan.greenways[1], -1510, 967, 2220);
  c.save();
  c.translate(-1885, 0);
  c.scale(-1, 1);
  j.cutout('verges', grove, 0, 952, 746);
  c.restore();
  j.cutout('greenways', plan.greenways[0], -473, 959, 1250);
  const row = [0, 311, 618, 943][id],
    gateHeight = [290, 286, 304, 293][id];
  j.cutout('festive-gates', [0, row, 621, gateHeight], -1100, 957, 895);
  j.cutout('greenways', plan.greenways[1], 5060, 964, 1760);
  j.cutout('verges', [625, 710, 629, 486], 5540, 953, 686);
  j.cutout('landings', plan.landings[2], 6020, 958, 1170);
  if (id !== 2) j.cutout('festive-gates', [628, row, 626, gateHeight], 4915, 958, 895);
  else j.cutout('verges', grove, 4890, 950, 853);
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
  for (const u of [872, 3410, 4490]) {
    j.cutout('seasons', [id * 314, 618, 314, 318], u, 951, 102);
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
      const leaf = particles[n];
      const p = mod(t * 0.087 * leaf.fall + leaf.top, 1);
      const u =
        mod(leaf.left * (w + 120) + t * (39 + leaf.drift), w + 120) -
        60 +
        35 * Math.sin(9 * p + leaf.phase);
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

// Independent samples prevent diagonal bands at particular camera times.
// Build once so seeking reproduces the same weather without per-frame allocation.
function scatter() {
  let state = 0x4a729f31;
  const next = () => (state = (Math.imul(state, 1664525) + 1013904223) >>> 0) / 4294967296;
  return Array.from({ length: 370 }, () => ({
    left: next(),
    top: next(),
    depth: 0.27 + 0.73 * next(),
    fall: 0.76 + 0.48 * next(),
    phase: next() * Math.PI * 2,
    frequency: 0.38 + next() * 0.58,
    drift: next() * 18 - 9,
  }));
}
const particles = scatter();
export function winterSnowStrength(distance: number, w: number) {
  const u = Math.min(1, Math.max(0, (4130 + w / 2 - Math.abs(distance)) / 1950));
  return 0.43 + 0.57 * u * u * (3 - 2 * u);
}
export function winterFlurries(j: Journey, distance: number, w: number, t: number) {
  const strength = winterSnowStrength(distance, w);
  const c = j.c;
  c.save();
  const gust = 24 * Math.sin(t * 0.23) + 9 * Math.sin(t * 0.49);
  for (const flake of particles) {
    const z = flake.depth;
    const y = mod(flake.top * 1100 + t * (24 + 68 * z) * flake.fall, 1100) - 10;
    const sway = Math.sin(t * flake.frequency + flake.phase);
    const u =
      mod(flake.left * (w + 20) + t * (flake.drift - 32 * z) + z * (gust + 19 * sway), w + 20) - 10;
    c.globalAlpha = strength * (0.24 + 0.64 * z);
    j.oval(u, y, 3.4 * z, 3.4 * z, '#f5faff');
  }
  c.restore();
}
