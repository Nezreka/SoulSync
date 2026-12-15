import type { Journey } from './journey';

import plan from '../../../../../static/screensaver/journey.json';

const route = plan.flight;
const tau = 2 * Math.PI;
const mod = (x: number, n: number) => ((x % n) + n) % n;
const hash = (i: number) => mod(Math.sin(i * 9.307) * 7134, 1);
const clamp = (n: number) => Math.max(0, Math.min(1, n));
const cyan = '#75e8ff',
  gold = '#ffbc68';

// Project parallel flight paths. Outbound craft start above the canopy;
// inbound traffic passes well to port or starboard, never across our bow.
export function contactAt(t: number) {
  const slot = Math.floor(t / route.seconds),
    age = mod(t, route.seconds);
  const id = route.order[mod(slot, route.order.length)],
    ship = route.fleet[id];
  const away = ship.engines.length > 0;
  const side = (slot % 4 < 2 ? 1 : -1) * (Math.floor(slot / 8) % 2 ? -1 : 1);
  const seconds = away ? age : route.seconds - age;
  const z = 1 + seconds * 0.175 + seconds * seconds * 0.024;
  const distance = clamp((route.seconds - seconds) / 10);
  const width = ((away ? 1730 : 720) * distance ** 2 * (3 - 2 * distance)) / z;
  const x = 836 + side * (away ? 130 + width * 0.105 : -60 - width * 2.05);
  const y = 385 + (away ? -width * 0.6 : width * 0.28) + side * 32;
  const opacity = clamp(width / 2);
  return { ship, away, x, y, width, opacity, side, z };
}

function traffic(j: Journey, t: number, contact: ReturnType<typeof contactAt>) {
  const { ship, x, y, width, opacity, side } = contact,
    c = j.c;
  const [sx, sy, sw, sh] = ship.rect;
  const h = (width * sh) / sw;
  if (width <= 0 || y + h / 2 < 0 || x + width / 2 < 0 || x - width / 2 > 1672) return;
  c.save();
  c.globalAlpha = opacity;
  c.translate(x, y);
  c.rotate(side * 0.052 * Math.sin(0.11 * t));
  j.cutout('starships', ship.rect, 0, h / 2, width);
  c.globalCompositeOperation = 'lighter';
  for (const [ex, ey] of ship.engines) {
    const u = ((ex - sx) / sw - 0.5) * width,
      v = ((ey - sy) / sh - 0.5) * h;
    c.globalAlpha = opacity;
    const radius = width * (0.125 + 0.009 * Math.sin(t * 4 + ex));
    j.glow(u, v, radius, '#238fff92');
    j.glow(u, v, radius * 0.42, '#b2f9ffac');
    for (let k = 0; k < 38; k++) {
      const a = mod(hash(k + ex) + t * 0.69, 1);
      c.globalAlpha = opacity * clamp(width / 95) * (1 - a) ** 2;
      const spread = (hash(k) - 0.5) * (0.055 + 0.12 * a);
      j.oval(
        u + width * (spread + ((a * u) / width) * 0.21),
        v - width * a * 0.22,
        1.2,
        1 + 3 * a,
        '#99deff',
      );
    }
  }
  c.globalAlpha = opacity * Math.max(0, Math.sin(t * 3)) ** 12;
  j.glow(-width * 0.34, 0, width * 0.034, '#ff452b');
  c.restore();
}

function instruments(j: Journey, t: number, track: ReturnType<typeof contactAt>, clock: boolean) {
  const c = j.c;
  function text(s: string, x: number, y: number, size = 14, color = cyan) {
    c.font = '600 ' + size + 'px monospace';
    c.fillStyle = color;
    c.fillText(s, x, y);
  }
  c.textAlign = 'left';
  c.textBaseline = 'alphabetic';
  const speed = 284.7 + Math.sin(t * 0.21) * 0.8 + 0.2 * Math.sin(t * 0.9);
  const active =
    track.opacity > 0.1 && track.x > 0 && track.x < 1672 && track.y + track.width * 0.25 > 0;
  for (const [left, w] of [
    [183, 318],
    [624, 424],
    [1172, 318],
  ]) {
    j.box(left, 702, w, 136, j.wash(702, 838, '#0a2333', '#03101b'));
    j.box(left, 702, w, 2, '#2b8aa4');
    for (let y = 728; y <= 834; y += 22) j.box(left, y, w, 1, '#3f8bac30');
  }
  text('01   /   FLIGHT', 194, 722);
  const now = new Date();
  text(
    clock
      ? [now.getHours(), now.getMinutes(), now.getSeconds()]
          .map((v) => String(v).padStart(2, '0'))
          .join(':')
      : 'CRUISE',
    414,
    722,
    15,
    gold,
  );
  text(speed.toFixed(2), 194, 758, 29, '#dbfaff');
  text('KM/S', 316, 757, 14);
  text('HDG ' + (142 + 0.36 * Math.sin(t * 0.12)).toFixed(2) + '°', 388, 755);
  for (let i = 0; i < 10; i++) j.box(193 + 30 * i, 771, 1, 56, '#4179934d');
  for (const n of [0, 1]) {
    c.beginPath();
    for (let i = 0; i <= 147; i++) {
      const p = i * 0.09 + t * 0.58;
      const y =
        794 + n * 15 + Math.sin(p + n * 3) * 9 + Math.sin(p * 2.6) * 4 + Math.sin(p * 6.7 + n) * 2;
      c.lineTo(194 + i * 2, y);
    }
    c.strokeStyle = n ? gold : cyan;
    c.lineWidth = 1.7;
    c.stroke();
  }
  text('02   /   PROXIMITY', 637, 723);
  text(active ? track.ship.name : 'CLEAR', 637, 763, 21, '#dafbff');
  text(active ? (track.away ? 'DEPARTING' : 'INBOUND') : 'SCANNING', 637, 787, 14, gold);
  text(active ? (track.z * 8.7).toFixed(1) + ' KM' : '— — —', 637, 816, 16);
  const a = t * 1.23;
  c.save();
  c.translate(910, 770);
  c.scale(1.82, 1);
  for (let i = 1; i <= 4; i++) {
    c.beginPath();
    c.arc(0, 0, i * 15, 0, tau);
    c.strokeStyle = '#3893acaa';
    c.lineWidth = 0.8;
    c.stroke();
  }
  j.path('#377591', 0.8, -63, 0, 63, 0);
  j.path('#377591', 0.8, 0, -61, 0, 61);
  for (let i = 0; i < 12; i++) {
    c.globalAlpha = (12 - i) / 15;
    j.path(cyan, 1.6, 0, 0, 60 * Math.cos(a - i * 0.03), 60 * Math.sin(a - i * 0.03));
  }
  c.globalAlpha = 1;
  if (active) {
    const x = (track.x - 836) * 0.056,
      y = (track.y - 385) * 0.087;
    j.glow(x, y, 10, '#ffb34caa');
    j.oval(x, y, 1.8, 3, gold);
  }
  c.restore();
  text('03   /   SYSTEMS', 1184, 722);
  text('NOMINAL', 1416, 722, 13, gold);
  ['DRIVE', 'SHIELDS', 'THERMAL', 'CABIN'].forEach((s, i) => {
    const y = 752 + 24 * i,
      level =
        [0.77, 0.96, 0.39, 0.86][i] + 0.035 * Math.sin(t * 0.7 + i) + 0.012 * Math.sin(t * 1.7);
    text(s, 1184, y, 14, '#c8ebf4');
    for (let k = 0; k < 24; k++)
      j.box(1262 + k * 7, y - 10, 5, 10, k >= level * 24 ? '#17354b' : i === 2 ? gold : cyan);
    text(Math.round(level * 100) + '%', 1440, y, 14);
  });
  for (const [i, x] of [
    110, 568, 1104, 1564, 384, 417, 565, 596, 1078, 1110, 1254, 1287,
  ].entries()) {
    const y = i < 4 ? 777 : 882;
    c.globalAlpha = 0.15 + 0.85 * Math.max(0, Math.sin(t * 1.8 + i * 11)) ** 6;
    j.glow(x, y, 26, i < 4 ? '#43e4ff' : '#ffb540');
    j.box(x - 4, y - 3, 8, 6, '#fffedf');
  }
  c.globalAlpha = 1;
}

// Precompute the distribution once. Only depth and projection change per frame.
const stars = Array.from({ length: 1050 }, (_, i) => ({
  phase: hash(i + 11),
  speed: 0.003 + 0.009 * hash(i + 21),
  x: (hash(i + 301) - 0.5) * 1750,
  y: (hash(i + 11_500) - 0.5) * 900,
  intensity: 0.41 + 0.58 * hash(i + 32),
  radius: 0.55 + hash(i + 1) ** 5 * 0.82,
}));

// A new world starts approaching every 100 seconds. Keep the preceding
// world on its own trajectory for another 50 seconds past that boundary.
export function planetAt(turn: number, t: number) {
  const progress = clamp((t + 75 - turn * 100) / 150);
  const scale = (1.2 * progress) / (1.1 - progress);
  const id = mod(turn, route.worlds.length);
  return {
    name: route.worlds[id],
    width: 360 * scale,
    dx: (id % 2 ? 1 : -1) * 412 * scale,
    dy: (id % 3 ? 75 : -84) * scale,
  };
}

// Everything is measured in the native canopy's coordinate system.
export function cockpit(j: Journey, w: number, t: number, clock: boolean, findTime = t) {
  const c = j.c,
    sky = j.art.get('deepsky.png'),
    frame = j.art.get('cockpit.png');
  c.save();
  const span = Math.max(w, 1480);
  c.translate((w - span) / 2, 0);
  c.scale(span / 1672, 1080 / 941);
  j.box(0, 0, 1672, 941, '#01040c');
  if (sky)
    c.drawImage(sky, -156 + 92 * Math.cos(t * 0.014), -114 + 43 * Math.sin(t * 0.017), 1984, 1117);
  const fx = 836 + 43 * Math.sin((t * tau) / 80),
    fy = 372 + 13 * Math.cos(((t * tau) / 400) * 7);
  c.fillStyle = '#f3faff';
  for (const star of stars) {
    const z = 1 - mod(star.phase + t * star.speed, 1);
    const x = fx + star.x / z,
      y = fy + star.y / z;
    if (x < 0 || x > 1672 || y < 0 || y > 678) continue;
    c.globalAlpha = clamp((1 - z) * 9) * clamp(z * 40) * star.intensity;
    const r = star.radius + 0.28 * (1 - z);
    c.fillRect(x, y, r * 1.4, r * 1.4);
  }
  c.globalAlpha = 1;
  const turn = Math.floor((t + 75) / 100);
  for (const index of [turn, turn - 1]) {
    const { name, width, dx, dy } = planetAt(index, t);
    const x = fx + dx,
      y = fy + dy;
    if (width <= 0 || x + width / 2 < 0 || x - width / 2 > 1672) continue;
    const planet = j.art.get(name + '.png');
    if (!planet) continue;
    const h = (width * planet.height) / planet.width;
    c.drawImage(planet, x - width / 2, y - h / 2, width, h);
    c.globalAlpha = 1;
  }
  // Loose groups of rocks pass below the flight lane at different depths.
  for (let i = 0; i < 7; i++) {
    const age = mod(t + hash(i + 8) * 24, 100);
    if (age >= 40 || age === 0) continue;
    const rock = j.art.get('vm-rock-' + (1 + (i % 3)) + '.png');
    if (!rock) continue;
    const depth = (41 - age) / age;
    const size = (12 + hash(i + 15) * 27) / depth;
    const x = fx + ((i % 2 ? 1 : -1) * (128 + hash(i + 23) * 180)) / depth;
    const y = fy + (42 + hash(i + 90) * 72) / depth;
    c.save();
    c.translate(x, y);
    c.rotate(age * 0.05 + i);
    c.globalAlpha = 0.8;
    c.drawImage(rock, -size * 0.5, -size * 0.5, size, size);
    c.restore();
  }
  const track = contactAt(t);
  traffic(j, t, track);
  c.save();
  c.scale(1672 / span, 941 / 1080);
  c.translate((span - w) / 2, 0);
  j.find('voyage', w, findTime);
  c.restore();
  if (frame) c.drawImage(frame, 0, 0, 1672, 941);
  instruments(j, t, track, clock);
  const bounce = track.away ? clamp((track.y + 160) / 160) * clamp(track.width / 600) : 0;
  if (bounce) {
    c.globalAlpha = bounce * 0.42;
    c.globalCompositeOperation = 'lighter';
    j.glow(track.x, 675, 267, '#2388ffa0');
  }
  c.restore();
}
