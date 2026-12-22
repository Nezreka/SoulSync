import type { Journey } from './journey';

import plan from '../../../../../static/screensaver/journey.json';
import { bird, section } from './city-seasons';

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

// Anchor each release to a world position. The same clock drives the sky and
// the water pass so skipped frames never separate a shell from its reflection.
export function festivalTime(i: number, t: number, width: number, seed: number, physical = i) {
  const lap = Math.floor(i / plan.route.length);
  const district = mod(i, plan.route.length);
  const anchor = district === 0 ? plan.block - plan.buffer + 1100 : 2160;
  const center = Math.min(width / 2, 1100);
  return {
    age: t - (physical * plan.block + anchor - center) / plan.speed,
    center,
    key: seed + lap * 71 + district * 113,
    palette: mod(seed + lap, 3),
  };
}

export function festival(
  j: Journey,
  i: number,
  t: number,
  w: number,
  day: boolean,
  water = false,
  physical = i,
) {
  const district = mod(i, plan.route.length);
  if (district !== 0 && district !== 3 && district !== 5) return;
  const { age, center, key, palette } = festivalTime(i, t, w, j.seed, physical);
  if (
    day
      ? age < -(w - center + 550) / plan.speed || age > (center + 550) / plan.speed
      : age < -25 || age > 38
  )
    return;
  const colors = [
    ['#ff9855', '#ffda78', '#ff7260'],
    ['#6cebea', '#ffac70', '#ffdf87'],
    ['#ff91bd', '#ffca72', '#c79cff'],
  ][palette];
  const c = j.c;
  c.save();
  if (day) {
    // A string of kites above the fields, each with its own slack and tail.
    if (!water && district === 3)
      for (let n = 0; n < 3; n++) {
        const base = center - age * plan.speed + n * 115;
        const u = base + 165 + 42 * Math.sin(t * 0.32 + n),
          v = 208 + 72 * n + 24 * Math.sin(t * 0.54 + n);
        c.beginPath();
        c.moveTo(base, 830);
        c.quadraticCurveTo(base + 54, v + 185, u, v);
        c.lineWidth = 1;
        c.strokeStyle = '#40345788';
        c.stroke();
        c.save();
        c.translate(u, v);
        c.rotate(0.23 + 0.23 * Math.sin(t * 0.72 + n));
        j.path(colors[n], 0, 0, -28, 23, -6, 0, 35, -23, -6);
        j.path('#703d5a70', 0, 0, -28, 23, -6, 0, 35);
        for (let k = 0; k < 8; k++) {
          const y = 35 + k * 13,
            x = k * 3 * Math.sin(k * 0.68 - t * 3);
          j.path(colors[n], 1.6, x, y, (k + 1) * 3 * Math.sin((k + 1) * 0.68 - t * 3), y + 13);
          if (k % 2) j.path(colors[n], 0, x - 6, y - 4, x + 6, y + 4, x + 6, y - 4, x - 6, y + 4);
        }
        c.restore();
      }
  } else if (district !== 5) {
    const count = district === 0 ? 10 : 19;
    for (let n = 0; n < count; n++) {
      const a = age + 23 - noise(key + n) * 31;
      if (a < 0 || a > 28) continue;
      const x =
        center -
        age * 18 +
        (noise(n + key + 55) - 0.5) * Math.min(w, 1180) +
        a * 8 +
        11 * Math.sin(a * 0.6 + n);
      const y = 774 - 31 * a + 7 * Math.sin(n + a);
      const scale = 0.45 + noise(key + n * 9) * 0.65;
      const color = colors[n % 3];
      c.save();
      c.translate(x, y);
      c.scale(scale, scale);
      c.rotate(0.1 * Math.sin(a + n));
      j.glow(0, 0, 39, color + '63');
      j.path(color, 0, -10, -10, -6, -14, 6, -14, 10, -10, 7, 10, -7, 10);
      j.path('#70283877', 0, -10, -10, -6, -14, -4, 9, -7, 10);
      j.glow(0, 6, 13, '#fff897ff');
      j.oval(0, 9, 5, 1.6, '#fffcd5');
      c.restore();
    }
  } else {
    for (let n = 0; n < 9; n++) {
      const a = age + 14 - n * 3.3 - noise(key + n) * 1.9;
      if (a < -1.5 || a > 3.5) continue;
      const color = colors[n % 3];
      const x = center - age * 7 + (noise(key + n * 7) - 0.5) * Math.min(w * 0.72, 1190);
      const y = 150 + noise(n + key) * 150;
      if (a < 0) {
        if (!water) {
          const h = y + 220 * a * a;
          j.path('#ffc78892', 2, x, h, x, h - 65 * a);
          j.glow(x, h, 12, '#ffe5a8ff');
        }
        continue;
      }
      c.globalAlpha = 1 - ramp((a - 0.42) / 3.08);
      if (water) {
        for (let k = 0; k < 47; k++)
          j.oval(
            x + (noise(k) - 0.5) * (56 + k * 3) + 8 * Math.sin(t * 2 + k),
            660 + k * 5,
            6 + noise(k + 5) * 36,
            1.6,
            color + 'be',
          );
      } else {
        j.glow(x, y, 145, color + '69');
        const radius = (1 - Math.exp(-a * 1.85)) * 154;
        for (let k = 0; k < 68; k++) {
          const angle = k * 2.4,
            r = radius * (0.47 + 0.53 * noise(k + n));
          const dx = r * Math.cos(angle),
            dy = r * Math.sin(angle);
          const v = y + dy + 18 * a * a;
          j.path(color, 2.4, x + dx * 0.83, v - dy * 0.17 - 5 * a, x + dx, v);
          j.oval(x + dx, v, 2, 2, '#fff9dc');
        }
      }
    }
  }
  c.restore();
}

// Right-facing pedestrians must overtake the moving camera. Keep companions
// at fixed world offsets when they turn, instead of swapping sides.
export function sidewalkMotion(t: number, phase: number, extent: number, pace: number) {
  const distance = mod(t * pace + phase, 2 * extent);
  return {
    offset: Math.min(distance, 2 * extent - distance),
    facing: distance < extent ? 1 : -1,
  };
}

export function gullFacing(angle: number) {
  // Differentiate the orbit in screen space, including camera travel.
  return plan.motion.gullRadius * plan.motion.gullRate * Math.cos(angle) > plan.speed ? 1 : -1;
}

// Draw a complete street between districts. All coordinates are relative to
// the start of its 60 seconds, including the overlap behind adjoining scenery.
export function greenway(j: Journey, x: number, w: number, i: number, t: number) {
  if (x > w + 400 || x + plan.buffer < -400) return;
  const c = j.c;
  const id = mod(i, plan.route.length);
  const snowy = (name: string) =>
    j.holiday === 'christmas' && j.art.has('fest-snow' + name + '.png');
  c.save();
  c.translate(x, 0);
  const light = (u: number, y: number, r = 26) =>
    j.glow(u, y, r + 2 * Math.sin(t * 1.7 + u), '#ffb54c66');
  const ripple = (u: number, y: number, width: number) => j.shimmer(u, y, width, 15);
  const smoke = (u: number, y: number) => j.chimney(u, y, id + 15, 0.8);
  const walkers = (u: number, seed: number) => {
    const pace = plan.speed + plan.motion.pathPace;
    const { offset, facing } = sidewalkMotion(t, seed * 8, 415, pace);
    c.save();
    c.translate(u + offset, 0);
    c.scale(facing, 1);
    j.person(0, 958, seed, pace);
    j.person(-23 * facing, 957, seed + 4, pace);
    c.restore();
  };
  // The artwork has transparent margins. Run the bank under every cutout.
  j.path(
    j.wash(912, 949, '#34334600', '#302839', '#201c2d'),
    0,
    -95,
    949,
    50,
    912,
    plan.buffer - 50,
    912,
    plan.buffer + 95,
    949,
  );
  // Shelter belts behind the transition landmarks, bounded so the
  // foliage stays under cover at the ends of each connecting panel.
  const drift = 175 * Math.tanh((w / 2 - x - plan.buffer / 2) / 750);
  switch (id) {
    case 0: // Brownstones give way to porches around the village bandstand.
      j.cutout('terraces', plan.terraces[0], 1080, snowy('terraces') ? 956 : 954, 2250);
      for (const u of [363, 854, 1105, 1612, 2026]) light(u, snowy('terraces') ? 860 : 858);
      if (!snowy('terraces')) smoke(638, 619);
      j.cutout('greenways', plan.greenways[0], 1210, 950, 1050);
      j.cutout('promenade', plan.promenade[0], 746, 951, 127);
      light(731, 887, 22);
      walkers(117, i);
      break;
    case 1: // Playground, dunes, then the lighthouse approach.
      // The shelter belt, playground and dunes have 15, 13 and 6 transparent
      // source rows below the ground. Sink the paint just behind the curb.
      j.cutout('greenways', plan.greenways[1], 758 + drift, snowy('greenways') ? 958 : 964, 1740);
      j.cutout('waysides', plan.waysides[0], 503, snowy('waysides') ? 955 : 965, 1090);
      j.cutout('landings', plan.landings[0], 1515, snowy('landings') ? 954 : 961, 1190);
      j.cutout('promenade', plan.promenade[1], 949, 949, 159);
      const drop = snowy('landings') ? 6 : 13;
      light(1505, 693 + drop);
      light(1277, 847 + drop);
      ripple(1914, 922 + drop, 214);
      for (let n = 0; n < 15; n++) {
        const age = mod(t * 0.11 + noise(n), 1);
        j.oval(65 + n * 55 + 11 * Math.cos(age * 10), 888 - 66 * age, 2, 1.3, '#ffce6b8c');
      }
      break;
    case 2: // Creek and fruit stand below the first orchard.
      j.cutout('landings', plan.landings[1], 1510, 960, 1480);
      j.cutout('verges', [625, 710, 629, 486], 806, 952, 505);
      j.cutout('greenways', plan.greenways[1], 650 + drift, snowy('greenways') ? 957 : 963, 1550);
      ripple(825 + drift, 925, 95);
      j.cutout('waysides', plan.waysides[1], 1548, snowy('waysides') ? 955 : 964, 1030);
      if (j.holiday === 'christmas' && j.art.has('snowbank.png')) {
        j.cutout('snowbank', [0, 700, 765, 279], 2190, 955, 541);
      } else {
        j.cutout('promenade', plan.promenade[2], 2120, 952, 335);
        for (let n = 0; n < 7; n++) {
          const p = mod(t * 0.13 + noise(n), 1);
          c.save();
          c.globalAlpha = Math.sin(p * Math.PI);
          c.translate(2030 + noise(n + 5) * 184 + 32 * Math.sin(p * 7 + n), 731 + p * 214);
          c.rotate(p * 9 + n);
          j.oval(0, 0, 5, 2, n % 2 ? '#bb7539' : '#c59c42');
          c.restore();
        }
      }
      for (const side of [-1, 1])
        for (let n = 0; n < 5; n++)
          light(
            1548 + side * (212 + n * 35),
            (snowy('waysides') ? 805 : 814) + 12 * Math.sin(0.8 * n),
            16,
          );
      if (snowy('waysides')) smoke(1450, 683);
      break;
    case 3: // Passengers wait as the yard signal changes.
      j.cutout('greenways', plan.greenways[1], 1060 + drift, snowy('greenways') ? 961 : 969, 2460);
      j.cutout('verges', [625, 710, 629, 486], 1095, 952, 698);
      j.cutout('landings', plan.landings[2], 1620, snowy('landings') ? 954 : 958, 1240);
      j.cutout('waysides', plan.waysides[2], 569, snowy('waysides') ? 958 : 966, 1180);
      if (!snowy('waysides')) smoke(460, 642);
      j.cutout('promenade', plan.promenade[3], -30, 951, 376);
      light(31, 802, 34);
      walkers(228, i);
      const signal = mod(t, 32) < 21 ? '#f44734' : '#76ffa8';
      j.glow(1772, snowy('landings') ? 654 : 658, 18, signal + 'ac');
      j.oval(1772, snowy('landings') ? 654 : 658, 3, 3, signal);
      ripple(2050, 926, 102);
      break;
    case 4: // Wharf at the end of the freight line.
      j.cutout('greenways', plan.greenways[1], 562 + drift, snowy('greenways') ? 957 : 962, 1450);
      j.cutout('verges', [625, 710, 629, 486], 124, 951, 501);
      j.cutout('waysides', plan.waysides[3], 442, snowy('waysides') ? 955 : 963, 936);
      j.cutout('landings', plan.landings[3], 1500, snowy('landings') ? 954 : 957, 1280);
      j.cutout('promenade', plan.promenade[4], 921, 950, 177);
      // A trio of gulls circles above the trawlers.
      for (let n = 0; n < 3; n++) {
        const a = t * plan.motion.gullRate + n * 0.43;
        const u = 1190 + plan.motion.gullRadius * Math.sin(a),
          v = 482 + 48 * Math.cos(a * 2) + n * 24;
        c.save();
        c.translate(u, v);
        c.scale(gullFacing(a), 1);
        bird(j, 0, 0, t * 9 + n * 1.2, 53, true);
        c.restore();
      }
      ripple(472, snowy('waysides') ? 930 : 938, 663);
      ripple(1540, snowy('landings') ? 932 : 935, 862);
      if (!snowy('landings')) {
        j.chimney(1097, 604, 44, 0.7);
        j.chimney(1300, 667, 45, 0.43);
      }
      if (snowy('waysides')) smoke(337, 667);
      else smoke(335, 678);
      light(1668, snowy('landings') ? 681 : 684);
      // The little red crane takes up the slack and lifts a crate from the pier.
      c.save();
      if (snowy('landings')) c.translate(1847, 609);
      else c.translate(1841, 548);
      const line = (snowy('landings') ? 146 : 220) + 56 * Math.sin(t * 0.24);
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
      j.cutout('promenade', plan.promenade[5], 1936, 952, 208);
      light(1898, 898, 19);
      light(1986, 898, 19);
      // The quay clock keeps local time.
      const now = new Date();
      const clockX = snowy('terraces') ? 1453 : 1445,
        clockY = snowy('terraces') ? 725 : 726;
      const minute = now.getMinutes() + now.getSeconds() / 60;
      for (const [angle, length] of [
        [(minute * Math.PI) / 30, 13],
        [((now.getHours() + minute / 60) * Math.PI) / 6, 9],
      ]) {
        j.path(
          '#392232',
          2,
          clockX,
          clockY,
          clockX + length * Math.sin(angle),
          clockY - length * Math.cos(angle),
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
        // Shift weight around the supporting paw, with a rest between phrases.
        const beat = t * 1.85 - k * 0.55;
        const u = center + (k - 1) * 62;
        const sway = Math.sin(beat) * ramp(0.4 + Math.cos(t * 0.53 - k * 0.26));
        j.oval(u, 956, 20, 3, '#130f2680');
        c.save();
        c.translate(u, 956);
        c.transform(1, 0, sway * (k === 1 ? 0.028 : 0.046), 1 - 0.009 * sway * sway, 0, 0);
        j.cutout('keepsakes', plan.keepsakes[[1, 0, 2][k]], 0, 0, k === 1 ? 66 : 43);
        c.restore();
      }
      j.cutout('keepsakes', plan.keepsakes[3], center + 111, 955, 32);
    }
  }
}

// One small encounter per district and connecting street. Anchor it in
// world coordinates so it never respawns while the camera passes a seam.
export function streetCast(i: number, transition: boolean, seed: number) {
  const district = mod(i, plan.route.length);
  const site = district * 2 + Number(transition);
  const lap = Math.floor(i / plan.route.length);
  const positions = [1348, 1690, 939, 1160, 2050, 1615, 2680, 505, 1680, 1100, 2380, 936];
  // Rotate compatible visitors without duplicating one in adjacent sections.
  const pool = [
    [0, 1, 5, 11],
    [2, 6, 3],
    [4, 7, 8, 9, 10],
  ].find((ids) => ids.includes(site))!;
  const id =
    pool[
      mod(pool.indexOf(site) + lap + Math.floor(encounter(31, seed) * pool.length), pool.length)
    ];
  const variation = encounter(site + lap * 17, seed);
  const offset = (variation - 0.5) * (transition ? 78 : 102);
  return {
    id,
    offset: positions[site] + offset + (transition ? plan.block - plan.buffer : 0),
    width: [62, 57, 56, 68, 62, 64, 60, 48, 45, 74, 52, 65][id],
  };
}

export function neighbors(j: Journey, w: number, t: number, wet: boolean) {
  const scroll = t * plan.speed;
  const c = j.c;
  for (let i = Math.floor(scroll / plan.block); i * plan.block < scroll + w; i++) {
    const slot = section(i, j.holiday);
    for (const transition of [false, true]) {
      if (slot === null || (j.holiday && transition && slot % 6 === 3)) continue;
      const { id, offset, width } = streetCast(slot, transition, j.seed);
      if (wet && ![4, 7, 8, 9].includes(id)) continue;
      if (id === 2 || id === 6) continue;
      const u = i * plan.block + offset - scroll;
      if (u < -100 || u > w + 100) continue;
      const y = 958;
      const beat = t * 1.7 + i;
      c.save();
      c.translate(u, y);
      j.oval(0, -1, width * 0.49, 3, '#170f28a3');
      c.save();
      if (id === 0 || id === 8) c.transform(1, 0, 0.025 * Math.sin(beat), 1, 0, 0);
      j.cutout('neighbors', plan.neighbors[id], 0, 0, width);
      c.restore();
      if (id === 8) j.glow(15, -50, 20 + Math.sin(beat) * 2, '#ffaf4fcc');
      if (id === 10) {
        const phase = mod(t + i, 17);
        if (phase < 0.48) {
          c.globalAlpha = Math.sin((Math.PI * phase) / 0.48) ** 2;
          j.glow(14, -43, 17, '#d9f7ffff');
        }
      }
      if (id === 0) {
        const shine = Math.max(0, Math.sin(beat)) ** 8;
        c.globalAlpha = shine;
        j.glow(12, -42, 8, '#ffde7899');
      }
      c.restore();
    }
  }
}
export function biplane(j: Journey) {
  j.cutout('county', plan.county[5], 0, 48, 150);
  // A tiny aviator peers above the cockpit rim.
  for (const x of [-13, 1]) j.oval(x, -12, 4, 4, '#af7350');
  j.oval(-6, -13, 8, 9, '#4c2c25');
  j.oval(-8, -10, 6, 4, '#dfaa75');
  j.oval(-10, -10, 1, 1, '#281e27');
  for (const x of [-11, -4]) {
    j.oval(x, -16, 4, 3.6, '#d8984c');
    j.oval(x, -16, 3, 2.6, '#283547');
    j.oval(x - 1, -17, 1, 0.7, '#bdedfa');
  }
  j.oval(-70, 17, 4, 34, '#ffedbc40');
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
  biplane(j);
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
  // Register the axle on each painted mill. The spray and the wheel share
  // the same transform, with the bottom of the stream held at ground level.
  const h = j.holiday;
  const custom =
    h &&
    j.art.has(
      'fest-more' +
        { christmas: '', halloween: '1', thanksgiving: '2', fireworks: '3' }[h] +
        '.png',
    );
  const [dx, scale] =
    h && custom
      ? {
          christmas: [-5, 1.01],
          halloween: [-20, 0.92],
          thanksgiving: [-2, 1.13],
          fireworks: [-8, 1.12],
        }[h]
      : [0, 1];
  c.translate(x + dx, (custom ? 867 : 861) - 32 * scale);
  c.scale(scale, scale);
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
  for (let i = 0; i < 18; i++) {
    const age = mod(t * 1.6 + noise(i), 1);
    j.oval(49 + age * (noise(i + 1) - 0.5) * 36, 30 - 35 * age * (1 - age), 1.5, 1.2, '#c6eaffb0');
  }
  c.restore();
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
      const key = lap * 5 + [0, 3, 5][k] + n + j.seed;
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
      j.oval(u, y - 2, size * (0.46 - lift * 0.16), 5 - lift * 2, '#16162b68');
      c.save();
      // Keep this cow's markings and proportions. Tilt about its body in flight
      // and ease the pivot back to its hooves as it touches down.
      const rect = id < 3 ? plan.herd[id] : plan.county[id - 3];
      const pivot = ((lift * size * rect[3]) / rect[2]) * 0.52;
      c.translate(u, y - lift * 184 - pivot);
      if (key % 2) c.scale(-1, 1);
      c.rotate(lift * 0.14 * Math.sin(t * 2) + 0.014 * Math.sin(t + key));

      const sheet = id < 3 ? 'herd' : 'county';
      const image = j.art.get(sheet + '.png');
      const phase = t + noise(key) * 17;
      const h = (size * rect[3]) / rect[2];
      // Animate the neck separately, leaving all four feet and the
      // shadow fixed. The long-haired and grazing cows face right.
      const left = id < 3;
      const grazing = id === 0 || id === 5;
      const nod = ramp((Math.sin(phase * 0.91) - 0.25) * 1.5) * (1 - lift);
      if (!image || nod === 0) j.cutout(sheet, rect, 0, pivot, size);
      else {
        const split = [0.218, 0.3, 0.24, 0.784, 0.765, 0.775][id];
        const joint = (split - 0.5) * size;
        const jointY = pivot - h * (grazing ? 0.54 : 0.73);
        const start = left ? split : 0,
          end = left ? 1 : split;
        const band = (l: number, r: number) =>
          c.drawImage(
            image,
            rect[0] + rect[2] * l,
            rect[1],
            rect[2] * (r - l),
            rect[3],
            size * (l - 0.5),
            pivot - h,
            size * (r - l),
            h,
          );
        band(start, end);
        c.save();
        c.translate(joint, jointY);
        c.rotate(nod * (left ? 1 : -1) * (grazing ? 0.24 : -0.17));
        c.translate(-joint, -jointY);
        band(left ? 0 : split - 0.036, left ? split + 0.036 : 1);
        c.restore();
      }
      c.restore();
    }
  }
}
