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

export function holidayTown(j: Journey, x: number, w: number, h: HolidayId, t: number) {
  if (x > w + 2450 || x + plan.block < -220) return;
  const c = j.c;
  c.save();
  c.translate(x, 0);
  const id = themes.indexOf(h),
    top = [0, 250, 498, 750][id],
    height = [245, 244, 248, 258][id];
  const colors = ['#ffee98', '#f98937', '#ffbf54', '#8cefff'];
  // Separate approach, high street and departure. Each occupies its own
  // stretch of world space, with foliage across every asset boundary.
  for (const center of [-1090, 1080, 3240, 5400]) {
    if (x + center < -1300 || x + center > w + 1300) continue;
    j.cutout('greenways', plan.greenways[1], center, 960, 2430);
  }
  j.cutout('landings', plan.landings[1], -1390, 965, 1840);

  j.cutout('greenways', plan.greenways[0], -473, 959, 1250);

  const row = [0, 311, 618, 943][id],
    gateHeight = [290, 286, 304, 293][id];
  j.cutout('festive-gates', [0, row, 621, gateHeight], -1100, 957, 1100);
  j.cutout('landings', plan.landings[2], 5960, 958, 1230);
  j.cutout('festive-gates', [628, row, 626, gateHeight], 4915, 958, 1060);

  // Only the workshop smoke touches the atlas edge. Feather its top
  // into the moving plumes without fading the roofline or chimney caps.
  const street = j.art.get('festival-streets.png');
  if (id === 0 && street) {
    const s = 4320 / 1536;
    c.drawImage(
      street,
      0,
      18,
      1536,
      height - 18,
      0,
      958 - (height - 18) * s,
      4320,
      (height - 18) * s,
    );
    for (let r = 0; r < 18; r++) {
      c.globalAlpha = r / 18;
      c.drawImage(street, 0, r, 1536, 1, 0, 958 - (height - r) * s, 4320, s + 0.15);
    }
    c.globalAlpha = 1;
  } else j.cutout('festival-streets', [0, top, 1536, height], 2160, 958, 4320);
  const scale = 4320 / 1536;
  for (let n = 0; n < 55; n++) {
    const u = 60 + n * 77;
    if (x + u < -40 || x + u > w + 40) continue;
    const v = 844 + 23 * Math.sin(n * 0.61);
    c.globalAlpha = 0.43 + 0.25 * Math.sin(t * 1.4 + n);
    j.glow(u, v, 23, colors[id] + '88');
  }
  c.globalAlpha = 1;
  if (id === 0) {
    j.glow(1120 * scale, 958 - (245 - 32) * scale, 62, '#fff7a0bd');
    for (const chimney of [165, 629, 868, 902, 1427])
      for (let n = 0; n < 12; n++) {
        if (x + chimney * scale < -120 || x + chimney * scale > w + 120) continue;
        const p = mod(t * 0.12 + n / 12, 1);
        c.globalAlpha = 0.32 * (1 - p);
        j.glow(
          chimney * scale + p * 57,
          (chimney === 165 ? 410 : chimney === 1427 ? 507 : 383) - p * 249,
          15 + 45 * p,
          '#faf7ecbd',
        );
      }
    c.globalAlpha = 1;
  }
  if (id === 3) {
    for (let n = 0; n < 24; n++) {
      const a = (n * Math.PI) / 12;
      const u = 429 * scale + 272 * Math.sin(a);
      if (x + u < -30 || x + u > w + 30) continue;
      c.globalAlpha = 0.35 + 0.65 * Math.sin(t * 2 - a * 2) ** 2;
      j.glow(u, 532 + 272 * Math.cos(a), 24, '#ffd374ef');
    }
  }
  if (id === 1) {
    for (const u of [150, 437, 774, 1222, 1423]) {
      c.globalAlpha = 0.4 + 0.45 * Math.sin(t * 1.4 + u) ** 2;
      j.glow(u * scale, 958 - 130 * scale, 76, '#c649ff82');
    }
  }
  if (id === 1 || id === 2)
    for (let n = 0; n < 70; n++) {
      const p = mod(t * 0.082 + n * 0.618, 1);
      const u = n * 61 + 64 * Math.sin(p * 7 + n);
      c.globalAlpha = Math.sin(Math.PI * p);
      j.oval(u, 540 + 386 * p, 5, 1.8, id === 1 ? '#ff9638' : '#cf6721');
    }
  c.globalAlpha = 1;
  for (let n = 0; n < 12; n++) {
    const u = -1750 + n * 575;
    if (x + u < -160 || x + u > w + 160) continue;
    if (n % 3 === 0) j.cutout('seasons', [id * 314, 618, 314, 318], u, 951, n % 2 ? 104 : 145);
    j.person(u + 102 + 48 * Math.sin(t * 0.39 + n), 956, n);
  }
  for (const u of [-2100, 0, 4318])
    j.cutout('promenade', plan.promenade[id === 2 ? 2 : 3], u, 957, 315);
  c.restore();
}
