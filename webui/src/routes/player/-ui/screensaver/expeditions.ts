import type { Journey } from './journey';

import plan from '../../../../../static/screensaver/journey.json';

type World = 'sea' | 'voyage';

const tau = Math.PI * 2;
const mod = (v: number, n: number) => ((v % n) + n) % n;
const pulse = (v: number) => 0.5 + 0.5 * Math.sin(v);
const rand = (i: number) => mod(Math.sin(i * 37.1 + 11) * 9121, 1);
const clamp = (x: number) => Math.max(0, Math.min(1, x));
const smooth = (x: number) => clamp(x) ** 2 * (3 - 2 * clamp(x));

// Tracks are indexed in world time. A landmark can cross the edge of an
// interval without resetting its motion or being drawn twice.
export function expeditionAt(world: World, t: number) {
  const route = plan.expeditions[world];
  const position = t / plan.expeditions.seconds;
  const index = Math.floor(position);
  const at = (delta: number) => route[mod(index + delta, route.length)];
  return { index, region: at(0), next: at(1), previous: at(-1), phase: position - index };
}

export function expedition(j: Journey, world: World, w: number, t: number) {
  const c = j.c;
  const { region, previous, next, phase, index } = expeditionAt(world, t);
  c.save();
  const sea = world === 'sea';
  // Twenty seconds of overlapping water or nebula colour at each boundary.
  const mix = smooth((phase - 0.36) / 0.28);
  c.globalAlpha = 1 - mix;
  j.box(0, 0, w, 1080, region.tint);
  c.globalAlpha = mix;
  j.box(0, 0, w, 1080, next.tint);
  c.globalAlpha = 1;
  if (sea) {
    j.shoal(w, t);
    for (let i = 0; i < 62; i++) {
      const age = mod(rand(i) + t * 0.053, 1);
      const x = mod(rand(i + 86) * (w + 80) + t * 26, w + 80) - 40;
      const y = 422 + rand(i + 630) * 616 + 19 * Math.sin(i + t * 0.57);
      c.globalAlpha = 0.75 * Math.sin(Math.PI * age) ** 6;
      j.glow(x, y, 12, '#53ffce9a');
      j.oval(x, y, 1.9, 1.5, '#bcfff9');
    }
    c.globalAlpha = 1;
  } else {
    // The nebula and field layers sit in front of the engine's far stars.
    // Add a nearer parallax plane with occasional diffraction spikes.
    for (let i = 0; i < Math.ceil(w / 9); i++) {
      const x = mod(rand(i) * (w + 40) - t * (3 + rand(i + 10) * 8), w + 40) - 20;
      const y = rand(i + 832) * 1080;
      const shine = pulse(i + t * (0.4 + rand(i) * 0.5));
      c.globalAlpha = 0.2 + 0.65 * shine;
      const r = 0.7 + rand(i + 2);
      j.oval(x, y, r, r, i % 5 ? '#bee4ff' : '#ffe6ac');
      if (i % 17 === 0) {
        j.glow(x, y, 14, '#9bd3ff89');
        j.path('#e7ffff', 0.9, x - 6 * shine, y, x + 6 * shine, y);
        j.path('#e7ffff', 0.9, x, y - 8 * shine, x, y + 8 * shine);
      }
    }
    c.globalAlpha = 1;
    j.constellation(w, t);
  }
  const span = Math.max(1640, w * 0.91);
  const route = plan.expeditions[world];
  for (let turn = index - 1; turn <= index + 2; turn++) {
    const zone = route[mod(turn, route.length)];
    const local = phase + index - turn;
    const x = w * 0.5 - local * span;
    if (x < -1450 || x > w + 1100) continue;
    c.save();
    if (sea) seabed(j, zone.landmark, x, t);
    else cosmos(j, zone.landmark, x, t, local, turn);
    c.restore();
  }
  // Launch from adjacent regions too, so a crossing can outlast a boundary.
  for (const [k, zone] of [previous, region, next].entries()) {
    const local = phase - k + 1;
    const turn = index + k - 1;
    zone.visitors.forEach((id, i) => {
      const key = turn * 41 + i * 7 + j.seed;
      const start = (i + 0.13 * rand(key)) / zone.visitors.length - 0.44;
      const duration = sea ? 0.45 + rand(key + 1) * 0.21 : id === 1 ? 0.2 : 0.53;
      const p = (local - start) / duration;
      if (p < 0 || p > 1) return;
      c.save();
      if (sea) swimmer(j, id, w, t, p, key);
      else craft(j, id, w, t, p, key);
      c.restore();
    });
  }
  c.restore();
}

function bubbles(j: Journey, x: number, y: number, t: number, count: number) {
  for (let i = 0; i < count; i++) {
    const age = mod(t - i * 0.26, 16);
    if (age > 10) continue;
    const r = 1 + rand(i + 12) * 3 + age * 0.24;
    const u = x + 16 * Math.sin(i + age) + age * 3;
    const v = y - age * (25 + rand(i) * 14);
    j.c.globalAlpha = 0.7 * smooth(age * 2) * smooth(10 - age);
    j.oval(u, v, r, r, '#adfff655');
    j.oval(u - r * 0.31, v - r * 0.33, r * 0.29, r * 0.22, '#ebffff');
  }
  j.c.globalAlpha = 1;
}

function current(j: Journey, x: number, t: number) {
  // A ribbon of plankton streams through a common velocity field.
  const c = j.c;
  c.save();
  j.glow(x, 460, 550, '#57dff72b');
  for (let i = 0; i < 170; i++) {
    const depth = rand(i + 6);
    const phase = mod(t * (0.064 + depth * 0.038) + rand(i), 1);
    const u = x + (phase - 0.5) * 1780;
    const theta = phase * 6.4 - t * 0.21;
    const v = 420 + 122 * Math.sin(theta) + (depth - 0.5) * (96 + 97 * pulse(phase * 9));
    const len = 5 + depth * 27;
    c.globalAlpha = 0.7 * Math.sin(Math.PI * phase) ** 2;
    j.path(
      i % 8 ? '#9eeeff78' : '#fff8b9cf',
      1 + depth,
      u,
      v,
      u - len,
      v - len * 0.44 * Math.cos(theta),
    );
  }
  c.restore();
}

// Behind the middle reef, wreck and depth wash. The shadow drifts with
// the distant water for part of the trench visit and never crosses the lens.
export function trenchShadow(j: Journey, w: number, t: number) {
  const { region, next, phase } = expeditionAt('sea', t);
  const offset = region.landmark === 'trench' ? phase : next.landmark === 'trench' ? phase - 1 : 2;
  const visibility = smooth((offset + 0.03) / 0.13) * smooth((0.34 - offset) / 0.12);
  if (!visibility) return;
  j.c.save();
  j.c.globalAlpha = 0.61 * visibility;
  j.cutout(
    'pelagic',
    plan.pelagic[3],
    w * (0.63 - 0.24 * offset),
    569 + 12 * Math.sin(t * 0.23),
    Math.min(340, w * 0.3),
  );
  j.c.restore();
}

function seabed(j: Journey, name: string, x: number, t: number) {
  const c = j.c;
  const base = 1046;
  if (name === 'current') {
    current(j, x, t);
    j.stamp('reef-ruins', x - 410, base, 855);
    return;
  }
  if (name === 'trench') {
    c.globalAlpha = 0.57;
    j.stamp('reef-wreck', x - 510, base, 1020);
    for (let i = 0; i < 56; i++) {
      const u = x + (rand(i) - 0.5) * 1220 + 21 * Math.sin(t * 0.4 + i);
      const v = 820 - 320 * rand(i + 10) + 28 * Math.cos(i + t * 0.32);
      c.globalAlpha = pulse(t * 0.84 + i * 5) ** 2;
      j.glow(u, v, 15, '#78f9ffaf');
      j.oval(u, v, 2, 2, '#94ffff');
    }
    return;
  }
  const id = name === 'atlantis' ? 0 : name === 'galleon' ? 1 : name === 'habitat' ? 2 : 3;
  const width = [1280, 1150, 1120, 1050][id];
  const rect = plan.thalassa[id];
  const s = width / rect[2];
  const y = base - rect[3] * s;
  j.glow(x, 700, 715, ['#14ffd237', '#5298ad29', '#ffb76625', '#78f9e439'][id]);
  j.cutout('thalassa', rect, x, base, width);
  c.save();
  c.translate(x - width / 2, y);
  c.scale(s, s);
  if (id === 0) {
    for (const [u, v] of [
      [240, 266],
      [399, 314],
      [530, 325],
    ]) {
      j.glow(u, v, 62, '#47ffff7a');
      for (let i = 0; i < 18; i++) {
        const a = mod(t * 0.95 + i * 0.37, 1);
        c.globalAlpha = Math.sin(a * Math.PI) * 0.54;
        j.oval(u + rand(i) * 24, v + a * 65, 1, 7, '#bcfffa');
      }
    }
  } else if (id === 1) {
    j.glow(421, 345, 58 + 14 * Math.sin(t), '#ffb44f7a');
    bubbles(j, 436, 318, t, 13);
  } else if (id === 2) {
    for (const u of [244, 596]) {
      c.globalAlpha = 0.25 + 0.65 * pulse(t * 1.8 + u);
      j.glow(u, u === 244 ? 77 : 116, 28, '#ffcf82ad');
    }
    bubbles(j, 405, 178, t + 3, 9);
  } else bubbles(j, 286, 375, t, 12);
  c.restore();
  // Travelling shafts fall strongest in the reef and over the city.
  if (id === 0 || id === 3) {
    for (let i = 0; i < 5; i++) {
      const u = x - 430 + i * 190 + 56 * Math.sin(t * 0.19 + i);
      c.globalAlpha = 0.13 + 0.23 * pulse(t * 0.41 + i);
      j.path(
        j.wash(0, 925, '#affff66a', '#c1faff00'),
        0,
        u,
        0,
        u + 33,
        0,
        u - 95,
        925,
        u - 315,
        925,
      );
    }
  }
}

function swimmer(j: Journey, id: number, w: number, t: number, p: number, key: number) {
  const c = j.c;
  const size = [315, 174, 115, 0, 195, 231, 94, 114, 530][id] * (0.88 + 0.22 * rand(key + 8));

  const y = [415, 440, 168, 550, 325, 423, 577, 511, 293][id] + (rand(key + 6) - 0.5) * 147;
  const group = id === 2 ? 3 : id === 6 || id === 7 ? 4 : 1;
  const x = w + size - (w + size * (group + 1)) * p;
  const dir = rand(key + 21) > 0.66 && id !== 3 ? -1 : 1;
  if (dir < 0) {
    c.translate(w, 0);
    c.scale(-1, 1);
  }
  for (let i = 0; i < group; i++) {
    c.save();
    const a = t * (id >= 6 && id < 8 ? 0.91 : 0.36) + key + i * 2;
    const u = x + size * i * 0.85 + size * 0.12 * Math.sin(a);
    const v = y + 38 * Math.sin(a) + Math.sin(i * 3.7) * 62;
    c.translate(u, v);
    c.rotate(-0.09 * Math.cos(a));
    const width = size * (1 - i * 0.1);
    const rect = plan.pelagic[id];
    const h = (width * rect[3]) / rect[2];
    c.globalAlpha = id === 2 ? 0.44 : id === 8 ? 0.66 : 0.93;
    if (id === 0) {
      const beam = c.createLinearGradient(-width / 2, 0, -width / 2 - 510, 0);
      beam.addColorStop(0, '#ffefb380');
      beam.addColorStop(1, '#fffac400');
      const aim = 108 + 85 * Math.sin(t * 0.32);
      j.path(
        beam,
        0,
        -width * 0.46,
        21,
        -width * 0.46,
        39,
        -width / 2 - 510,
        aim + 135,
        -width / 2 - 510,
        aim - 135,
      );
    }
    j.cutout('pelagic', rect, 0, h / 2, width);
    if (id === 0 || id === 1) {
      j.glow(-width * 0.43, id === 0 ? 26 : -8, 31, id === 0 ? '#ffedb1ab' : '#8bf7ff99');
      // Older bubbles trail back towards the swimmer's earlier position.
      for (let n = 0; n < 14; n++) {
        const age = mod(t + n * 0.42, 6);
        c.globalAlpha = (1 - age / 6) * 0.57;
        j.oval(
          (id === 0 ? 0.46 : -0.44) * width + age * 45 + 6 * Math.sin(n + t),
          -age * 38,
          2 + age * 0.38,
          2 + age * 0.38,
          '#c0fdff',
        );
      }
    }
    if (id === 5) j.glow(-width * 0.45, -h * 0.13, 58 + 12 * Math.sin(t * 1.9), '#69eeffcc');
    c.restore();
  }
}

export function closePasses(j: Journey, w: number, t: number) {
  const { previous, region, next, phase } = expeditionAt('voyage', t);
  for (const [k, zone] of [previous, region, next].entries())
    flyby(j, zone.landmark, w, (phase + 1 - k) * plan.expeditions.seconds);
}

function flyby(j: Journey, name: string, w: number, time: number) {
  const c = j.c;
  const imperial = name === 'frontier';
  function pass(
    id: number,
    delay: number,
    duration: number,
    width: number,
    altitude: number,
    color: string,
  ) {
    const p = (time - delay) / duration + 0.5;
    if (p < 0 || p > 1) return;
    const fighter = imperial && id > 1;
    const rect = (imperial ? plan.imperial : plan.visiting)[id];
    const size = width * (fighter ? 0.52 + p : 0.96 + 0.08 * p);
    const h = (size * rect[3]) / rect[2];
    const angle = p * tau;
    c.save();
    c.translate(w + width - (w + 2 * width) * p, altitude + (fighter ? 126 : 44) * Math.sin(angle));
    c.rotate((fighter ? -0.32 : -0.06) * Math.cos(angle));
    j.cutout(imperial ? 'imperial' : 'visiting', rect, 0, h / 2, size);
    const lights = imperial
      ? id === 1
        ? [[0.45, 0.12]]
        : id === 2
          ? [
              [0.16, -0.13],
              [-0.01, -0.22],
              [0.14, 0.12],
            ]
          : [
              [-0.09, 0.1],
              [0.01, 0.1],
            ]
      : id === 0
        ? [
            [0.37, -0.14],
            [0.27, -0.35],
          ]
        : id === 1
          ? [
              [0.36, -0.32],
              [0.42, -0.09],
              [0.4, 0.17],
            ]
          : [
              [0.23, 0.02],
              [-0.18, 0.11],
            ];
    for (const [u, v] of lights) {
      j.glow(size * u, h * v, size * (0.07 + 0.035 * pulse(time * 2 + u)), color);
      j.oval(size * u, h * v, 2, 1.4, '#ffffffc0');
    }
    if (!fighter) {
      for (let i = 0; i < 24; i++) {
        const age = mod(i * 0.618 + time * 0.34, 1);
        c.globalAlpha = 0.55 * (1 - age);
        j.oval(
          size * (lights[0][0] + age * 0.34),
          h * (lights[0][1] + (rand(i) - 0.5) * (0.04 + age * 0.22)),
          1.7,
          0.75,
          color,
        );
      }
    }
    c.restore();
  }
  if (name === 'biomes') pass(0, 3, 48, 530, 824, '#57baffbd');
  if (name === 'ice') pass(1, 2, 42, 440, 736, '#53eaffcc');
  if (name === 'mine') pass(2, -1, 39, 495, 223, '#98ff53bc');
  if (imperial) {
    pass(1, 6, 68, 780, 565, '#6dbaffaa');
    pass(2, 0, 14, 181, 764, '#ff4766ed');
    pass(3, 2, 14, 107, 732, '#ff4724ae');
    pass(3, 3, 14, 80, 803, '#ff4724ae');
  }
}

function cosmos(j: Journey, name: string, x: number, t: number, local: number, turn: number) {
  const c = j.c;
  const y = 524 + 46 * Math.sin(turn * 3 + t / 32);
  if (name === 'frontier') {
    const u = x - 260 + local * 290;
    j.glow(u, 368, 431, '#93bbff44');
    j.cutout('imperial', plan.imperial[0], u, 638, 526);
    j.glow(u - 92, 276, 49 + 24 * pulse(t * 0.63), '#80ffad52');
    for (let i = 0; i < 34; i++) {
      const a = rand(i) * tau + t * 0.06;
      if (Math.sin(a) > 0)
        j.oval(u + 245 * Math.cos(a), 378 + rand(i + 13) * 6, 1.2, 1, '#ffdea3ab');
    }
    return;
  }
  if (name === 'biomes') {
    c.translate(x, y - 48);
    j.glow(0, 0, 706, '#5ae6ff44');
    j.cutout('biosphere', [0, 0, 1672, 941], 0, 329, 1170);
    for (const [u, v, r] of [
      [-355, -35, 160],
      [0, -156, 214],
      [365, -35, 155],
      [0, 103, 199],
    ]) {
      const a = t * 0.19 + u;
      j.glow(
        u + r * 0.65 * Math.sin(a),
        v - r * 0.64 + 18 * Math.sin(a * 2),
        44 + 22 * pulse(a),
        '#c9ffff69',
      );
    }
    for (const side of [-1, 1]) {
      for (let i = 0; i < 10; i++) {
        const u = side * (339 + i * 24),
          v = 65 + i * 5;
        const intensity = pulse(t * 2 + i * 0.59) ** 5;
        j.glow(u, v, 6 + intensity * 19, '#57faffaa');
        j.oval(u, v, 2, 1.6, '#eaffff');
      }
    }
    return;
  }
  if (name === 'garden') {
    j.garden(x, y, t);
    return;
  }
  if (name === 'ice') {
    j.glow(x, y, 594, '#62c6fe5b');
    j.cutout('odyssey', plan.odyssey[7], x, y + 332, 665);
    for (let i = 0; i < 85; i++) {
      const a = rand(i) * tau + t * (0.022 + rand(i + 4) * 0.012);
      const r = 376 + rand(i + 6) * 137;
      if (Math.sin(a) < 0 && Math.abs(r * Math.cos(a)) < 320) continue;
      j.oval(x + r * Math.cos(a), y + r * Math.sin(a) * 0.34, 1 + rand(i) * 4, 2, '#d5eeffab');
    }
    return;
  }
  if (name === 'whale') {
    const v = y + 62 * Math.sin(t * 0.19);
    c.translate(x, v);
    c.rotate(-0.12 * Math.cos(t * 0.19));
    for (let i = 0; i < 84; i++) {
      const age = mod(t * 0.15 + i * 0.618, 1);
      const u = 391 + age * 570;
      const dy = Math.sin(age * 5 - t * 0.36) * 58 + (rand(i) - 0.5) * (141 + age * 221);
      c.globalAlpha = (1 - age) * pulse(i + t);
      j.glow(u, dy, 10, '#e6d6ffaa');
    }
    c.globalAlpha = 1;
    j.glow(0, 0, 605, '#56b4ff57');
    j.cutout('cosmos', plan.cosmos[3], 0, 315, 981);
    j.glow(-5, -70, 64 + 17 * Math.sin(t), '#ffda8077');
    return;
  }
  const id = name === 'port' ? 0 : name === 'gate' ? 1 : 2;
  if (id !== 1) {
    const px = x + 421 + local * 385;
    const py = y - 173;
    c.save();
    c.translate(px, py);
    c.rotate(0.07 * Math.sin(t / 28));
    c.globalAlpha = 0.78;
    j.glow(0, 0, 357, id === 0 ? '#70baff74' : '#ff673758');
    j.cutout('odyssey', plan.odyssey[id === 0 ? 6 : 8], 0, 248, 496);
    c.restore();
  }
  c.translate(x, y);
  const rect = plan.cosmos[id];
  const width = id === 1 ? 841 : 908;
  const height = (width * rect[3]) / rect[2];
  if (id === 1) {
    const open = pulse(t * 0.26) ** 2;
    j.glow(0, -9, 321, '#2cbcdf77');
    for (let i = 0; i < 146; i++) {
      const age = mod(i * 0.617 + t * 0.23, 1);
      const angle = i * 2.4 + age * 2.7 + t * 0.24;
      const radius = age * 155;
      c.globalAlpha = (0.3 + open * 0.67) * Math.sin(age * Math.PI);
      j.oval(radius * Math.cos(angle), radius * Math.sin(angle) - 10, 2 + age * 2, 1.8, '#9efbff');
    }
    c.globalAlpha = 1;
    j.glow(0, -9, 68 + open * 123, '#befaffaf');
  }
  if (id !== 1) j.cutout('cosmos', rect, 0, height / 2, width);
  else {
    c.save();
    c.rotate(-0.23);
    c.scale(0.82 + 0.07 * Math.sin(t * 0.08), 1);
    c.save();
    c.rotate(t * 0.078);
    j.stamp('meridian', -322, 322, 644);
    c.restore();
    // Independent counter-rotating guide lights trace the inner rim.
    for (let k = 0; k < 12; k++) {
      const a = (k * tau) / 12 - t * 0.24;
      const u = 211 * Math.cos(a),
        v = 211 * Math.sin(a);
      j.glow(u, v, 22, '#4defff96');
      j.oval(u, v, 3, 3, '#c4ffff');
    }
    c.restore();
  }
  if (id === 1) {
    // A courier materialises at the central aperture, banks toward the
    // viewer and accelerates away. Its wake stays attached to the gate.
    const flight = (local + 0.17) * 3.6;
    if (flight > 0 && flight < 1) {
      const s = flight * flight;
      const u = -s * 1850;
      const v = -12 + s * 386 - 95 * Math.sin(Math.PI * flight);
      const size = 15 + 205 * smooth(flight * 1.6);
      c.save();
      c.globalAlpha = Math.sin(Math.PI * flight);
      j.glow(0, -12, 241 * (1 - flight) + 12, '#98faffad');
      c.globalAlpha = smooth(flight * 8) * smooth((1 - flight) * 6);
      c.translate(u, v);
      c.rotate(0.24 - 0.55 * flight);
      j.glow(size * 0.49, 0, size * 0.26, '#6eeeffcb');
      j.cutout('odyssey', plan.odyssey[1], 0, size * 0.23, size);
      c.restore();
    }
    for (let i = 0; i < 18; i++) {
      const a = (i * tau) / 18;
      c.globalAlpha = pulse(a - t * 0.95) ** 7;
      j.glow(209 * Math.cos(a), -11 + 207 * Math.sin(a), 49, '#54ffffcb');
    }
  } else if (id === 0) {
    for (let i = 0; i < 16; i++) {
      const u = 164 + i * 12;
      c.globalAlpha = pulse(t * 1.7 - i * 0.55);
      j.glow(u, 129, 10, '#ffdb8fee');
    }
    c.globalAlpha = 0.22 + 0.7 * pulse(t * 2.1);
    j.glow(62, -268, 24, '#ff633fff');
  } else {
    for (let i = 0; i < 11; i++) {
      const u = -276 + i * 39;
      c.globalAlpha = pulse(t * 1.6 + i);
      j.glow(u, 19, 18, '#ffb75eb0');
    }
    for (let i = 0; i < 20; i++) {
      const age = mod(t * 0.84 + i * 0.13, 1);
      c.globalAlpha = 1 - age;
      j.oval(-164 + age * (rand(i) - 0.5) * 86, 36 + age * age * 142, 2, 3, '#ffd277');
    }
  }
}

function craft(j: Journey, id: number, w: number, t: number, p: number, key: number) {
  const c = j.c;
  const size = [286, 142, 189, 123, 204, 372][id] * (0.85 + rand(key) * 0.32);
  const count = id === 1 ? 3 : 1;
  const margin = size * (count + 0.5);
  const x = w + margin - (w + 2 * margin) * p;
  const slope = (rand(key + 11) - 0.5) * 0.26;
  const y = 202 + rand(key + 3) * 598 + slope * (x - w * 0.5);
  if (rand(key + 5) > 0.55) {
    c.translate(w, 0);
    c.scale(-1, 1);
  }
  c.translate(x, y);
  c.rotate(id < 3 ? Math.atan(slope) : id === 3 ? 0.4 * Math.sin(t * 0.16) : t * 0.042);
  for (let i = 0; i < count; i++) {
    const u = i * size * 0.92;
    const v = i === 0 ? 0 : (i === 1 ? 1 : -1) * (size * 0.4 + 13 * Math.sin(t * 0.54));
    const rect = plan.odyssey[id];
    const h = (size * rect[3]) / rect[2];
    if (id < 3) {
      const exhaust = c.createLinearGradient(u + size * 0.45, 0, u + size * 1.14, 0);
      exhaust.addColorStop(0, '#d6fcffbf');
      exhaust.addColorStop(1, '#57adff00');
      for (const nozzle of id === 0 ? [-0.14, 0, 0.14] : [-0.14, 0.14]) {
        const b = v + h * (nozzle + (id === 0 ? 0.19 : 0.03));
        j.oval(u + size * 0.77, b, size * 0.36, 3 + pulse(t * 3 + i) * 2, exhaust);
        j.glow(u + size * 0.46, b, 22, '#97f7ffac');
      }
    }
    j.cutout('odyssey', rect, u, v + h / 2, size);
    if (id === 4) {
      c.save();
      c.globalAlpha = pulse(t * 0.84) ** 14;
      j.glow(-size * 0.38, 0, 44, '#fffbdcff');
      c.restore();
    }
    if (id === 5) {
      for (let n = 0; n < 13; n++) {
        const a = n * 2.4 + t * 0.08;
        const radius = 12 + rand(n) * 97;
        j.oval(radius * Math.cos(a), radius * Math.sin(a), 2, 3, '#a5929a');
      }
    }
  }
}
