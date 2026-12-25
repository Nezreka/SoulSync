// One set of paths for Canvas and both TV clients. The pack carries these
// samples and the exact little transparent paintings used by the browser.
type Plane = 'sky' | 'water' | 'street';
type Pose = [number, number, number]; // centre offset, elevation offset, opacity
const tau = 2 * Math.PI;
const wave = (a: number) => (1 + Math.sin(a)) / 2;
const hash = (i: number) => Math.abs(Math.sin(i * 71.13 + 3.4) * 413.97) % 1;
const bell = (p: number) => Math.sin(Math.PI * p) ** 2;
// Leave one fully transparent sample for the return journey. SceneGraph
// can then interpolate across the wrap without reversing a visible wisp.
const drift = (p: number) => (p >= 23 / 24 ? 0 : bell((p * 24) / 23));
const sizes = {
  polar: [720, 226],
  violet: [620, 190],
  glint: [36, 36],
  gold: [48, 48],
  vapor: [104, 90],
  glimmer: [130, 24],
  ember: [18, 18],
  frost: [170, 34],
  lantern: [60, 80],
  mist: [390, 76],
  tint: [170, 40],
  blue: [210, 65],
};
type Ink = keyof typeof sizes;
type Track = {
  plane: Plane;
  zone: string;
  ink: Ink;
  x: number;
  y: number;
  width: number;
  height: number;
  period: number;
  phase: number;
  night: boolean;
  winter: boolean;
  frames: Pose[];
};
export const tracks: Track[] = [];
function path(
  plane: Plane,
  zone: string,
  ink: Ink,
  x: number,
  y: number,
  scale: number,
  period: number,
  phase: number,
  pose: (p: number, a: number) => Pose,
  night = true,
  winter = false,
) {
  const [w, h] = sizes[ink];
  // Include the end point. A wrapping path may reset only while invisible.
  const frames = Array.from({ length: 25 }, (_, i) => {
    // Sample the origin twice, avoiding even a one-step rounding seam.
    const p = (i % 24) / 24;
    const result = pose(p, tau * p);
    return result.map((v) => Math.round(v * 1000) / 1000) as Pose;
  });
  tracks.push({
    plane,
    zone,
    ink,
    x,
    y,
    width: Math.round(w * scale),
    height: Math.round(h * scale),
    period,
    phase,
    night,
    winter,
    frames,
  });
}

// Translucent folds move out of phase. Leave open patches of sky between
// the curtains so even the brightest crest never washes out the moon.
for (let n = 0; n < 4; n++) {
  path(
    'sky',
    'sky',
    n % 2 ? 'violet' : 'polar',
    380 + n * 390,
    153 + (n % 2) * 56,
    1.52,
    49 + n * 8,
    n * 0.17,
    (_, a) => [82 * Math.sin(a), 19 * Math.sin(2 * a + n), 0.07 + 0.44 * wave(a + n) ** 2],
    true,
    true,
  );
}
for (let i = 0; i < 14; i++) {
  path(
    'sky',
    'sky',
    'glint',
    66 + 130 * i,
    34 + hash(30 + i) * 216,
    0.48 + 0.6 * hash(i),
    7 + (i % 7),
    hash(i + 117),
    (_, a) => [0, 0, 0.07 + 0.74 * wave(a) ** 9],
  );
}

// Steam follows the drains at the curb. Successive wisps detach as they rise.
for (const zone of ['downtown', 'neighborhood', 'highway']) {
  for (const drain of zone === 'downtown' ? [792, 2952, 5112] : [1512, 4392]) {
    for (let i = 0; i < 3; i++) {
      path(
        'street',
        zone,
        'vapor',
        drain,
        974,
        0.75 + i * 0.17,
        5.5 + i * 0.4,
        i / 3 + hash(drain),
        (p, a) => [p * (35 + 12 * i) + p * 14 * Math.sin(a + i), -111 * p, 0.32 * drift(p)],
        false,
      );
    }
  }
}
// Reflected marquee and cabinet colours on polished asphalt.
for (const [x, ink] of [
  [735, 'tint'],
  [952, 'tint'],
  [1586, 'blue'],
  [3032, 'tint'],
] as const) {
  path('street', 'downtown', ink, x, 988, 1.26, 5.2 + hash(x) * 3, hash(x), (_, a) => [
    4 * Math.sin(a),
    0,
    0.18 + 0.32 * wave(a) * wave(2 * a + 1),
  ]);
}
for (const zone of ['cruise', 'beacon']) {
  // The highlight reaches the actual bulbs in sequence, leaving a dark
  // interval between runs. Skip the lookout platform at the crown.
  for (const start of [780, 2460])
    for (let i = 2; i < 36; i += 3) {
      if (Math.abs(i - 18) < 2) continue;
      path(
        'street',
        zone,
        'gold',
        start + 30 * i,
        888 - 392 * Math.sin((Math.PI * i) / 36),
        0.84,
        16,
        1 - (i / 90 + (start === 780 ? 0 : 0.42)),
        (_, a) => [0, 0, 0.82 * wave(a) ** 16],
      );
    }
  for (let i = 0; i < 24; i++) {
    path(
      'water',
      zone,
      'glimmer',
      400 + 145 * i,
      681 + hash(i + 23) * 198,
      0.4 + 0.72 * hash(i + 5),
      4 + hash(i) * 6,
      hash(i + 18),
      (_, a) => [19 * Math.sin(a + i), 2 * Math.cos(2 * a), 0.62 * wave(a) ** 3],
      false,
    );
  }
  for (let i = 0; i < 4; i++)
    path(
      'water',
      zone,
      'mist',
      585 + i * 945,
      662 + hash(i) * 22,
      1.6,
      32 + i * 9,
      hash(i + 6),
      (_, a) => [125 * Math.sin(a), 5 * Math.cos(a), 0.19 * wave(a)],
      false,
    );
}
// Ground frost curls along the snow banks. Each transition has its own
// pair, so the winter wind continues through the gaps between districts.
for (let i = 0; i < 8; i++) {
  path(
    'street',
    'all',
    'frost',
    330 + i * 795,
    938,
    0.75 + hash(i),
    6 + hash(81 + i) * 6,
    hash(91 + i),
    (p, a) => [222 * p, -9 * bell(p) + 3 * Math.sin(a), 0.36 * drift(p)],
    false,
    true,
  );
}
for (const zone of ['valley', 'highway', 'neighborhood']) {
  for (let n = 0; n < 5; n++)
    path(
      'street',
      zone,
      'mist',
      580 + n * 1290,
      909,
      1.3 + hash(n),
      27 + n * 4,
      hash(71 + n),
      (_, a) => [98 * Math.cos(a), 6 * Math.sin(a), 0.18 * wave(a)],
      false,
    );
}
// Lanterns lift from behind the ridge in small gatherings. Their distant
// silhouettes pass behind clouds, trees and buildings.
for (let i = 0; i < 7; i++) {
  path(
    'sky',
    'sky',
    'lantern',
    510 + hash(181 + i) * 860,
    466,
    0.39 + 0.53 * hash(98 + i),
    // Begin as a cluster, then separate into pairs and solitary flights.
    163 + Math.floor(i / 2) * 23,
    0.01 * i,
    (p, a) => [
      172 * p + 19 * Math.sin(a * 5 + i),
      -2256 * p,
      p < 5 / 24 ? 0.94 * Math.sin(p * 4.8 * Math.PI) ** 0.7 : 0,
    ],
  );
}
for (let i = 0; i < 12; i++) {
  path(
    'street',
    'holiday',
    'ember',
    590 + 289 * i,
    933,
    0.55 + 0.52 * hash(i),
    6 + hash(i + 1) * 5,
    hash(i + 70),
    (p, a) => [17 * Math.cos(a + i) + 45 * p, -122 * p, 0.85 * drift(p)],
  );
}

export function motionTexture(ink: Ink) {
  const canvas = document.createElement('canvas');
  [canvas.width, canvas.height] = sizes[ink];
  const c = canvas.getContext('2d')!;
  const w = canvas.width,
    h = canvas.height;
  function glow(x: number, y: number, r: number, s: number, color: string, alpha: number) {
    c.save();
    c.translate(x, y);
    c.scale(r, s);
    const g = c.createRadialGradient(0, 0, 0, 0, 0, 1);
    g.addColorStop(0, color);
    g.addColorStop(1, color + '00');
    c.globalAlpha = alpha;
    c.fillStyle = g;
    c.fillRect(-1, -1, 2, 2);
    c.restore();
  }
  if (ink === 'polar' || ink === 'violet') {
    const tint = ink === 'polar' ? '#5dffdc' : '#b59aff';
    for (let x = 0; x < w; x++) {
      const u = x / w,
        a = u * tau,
        y =
          h *
          (0.72 + 0.073 * Math.sin(a * 2) + 0.077 * Math.cos(a * 3 + 1) + 0.014 * Math.sin(9 * a));
      const g = c.createLinearGradient(x, 0, x, h);
      g.addColorStop(0, tint + '00');
      g.addColorStop((y / h) * 0.8, tint + '54');
      g.addColorStop(y / h, tint + 'cd');
      g.addColorStop(y / h + 0.1, tint + '00');
      c.globalAlpha = bell(u) * (0.52 + 0.18 * hash(x) + 0.21 * wave(28 * a + 3 * Math.sin(a * 6)));
      c.fillStyle = g;
      c.fillRect(x, 0, 1, h);
    }
  } else if (ink === 'mist' || ink === 'vapor' || ink === 'frost') {
    for (let n = 0; n < 38; n++) {
      const p = (n + 0.5) / 38;
      if (ink === 'vapor')
        glow(
          w * (0.5 + 0.12 * Math.sin(8 * p)),
          h * (0.76 - 0.52 * p),
          8 + 23 * p,
          12 + 9 * p,
          '#efe9ff',
          0.19 * bell(p),
        );
      else
        glow(
          w * (0.19 + 0.62 * p),
          h * (0.49 + 0.18 * Math.sin(9 * p)),
          w * 0.19,
          h * (0.13 + hash(n) * 0.16),
          '#dcecff',
          0.18 * bell(p),
        );
    }
  } else if (ink === 'lantern') {
    glow(30, 44, 30, 36, '#ff9b48', 0.65);
    c.fillStyle = '#e26736';
    c.beginPath();
    c.moveTo(23, 55);
    c.quadraticCurveTo(7, 19, 30, 18);
    c.quadraticCurveTo(53, 19, 37, 55);
    c.fill();
    glow(30, 43, 12, 22, '#fff59e', 1);
    glow(30, 49, 9, 10, '#fff8cd', 1);
    c.fillStyle = '#873c37';
    c.fillRect(23, 54, 14, 2);
  } else if (ink === 'tint' || ink === 'blue') {
    const color = ink === 'blue' ? '#94adff' : '#ffab5a';
    glow(w / 2, h / 2, w / 2, h / 2, color, 0.65);
    for (let i = 0; i < 22; i++)
      glow(w * (0.29 + 0.42 * hash(i)), h * hash(16 + i), w * 0.17, 1.2, color, 0.33);
  } else {
    const color = ink === 'glint' ? '#d5eeff' : ink === 'glimmer' ? '#fff3cf' : '#ffce72';
    glow(w / 2, h / 2, w / 2, h / 2, color, 0.45);
    glow(w / 2, h / 2, w * 0.31, 1.5, '#fff9e8', 0.97);
    if (ink !== 'glimmer') glow(w / 2, h / 2, 1.5, h * 0.44, '#ffffff', 0.98);
    glow(w / 2, h / 2, 3, 3, '#ffffff', 1);
  }
  return canvas;
}

export function sample(track: Track, t: number) {
  const pos = ((((t / track.period + track.phase) % 1) + 1) % 1) * 24;
  const i = Math.min(23, Math.floor(pos));
  const a = track.frames[i],
    b = track.frames[i + 1],
    p = pos - i;
  return [a[0] + (b[0] - a[0]) * p, a[1] + (b[1] - a[1]) * p, a[2] + (b[2] - a[2]) * p];
}

export class CityMotion {
  private textures = new Map<Ink, HTMLCanvasElement>();
  clear() {
    this.textures.clear();
  }
  draw(
    c: CanvasRenderingContext2D,
    plane: Plane,
    zone: string,
    left: number,
    width: number,
    t: number,
    night: number,
    winter: boolean,
  ) {
    c.save();
    for (const tr of tracks) {
      if (
        tr.plane !== plane ||
        (tr.zone !== 'all' && tr.zone !== zone) ||
        (tr.winter && !winter) ||
        (tr.night && !night)
      )
        continue;
      const center = left + tr.x * (plane === 'sky' ? width / 1920 : 1);
      if (center < -tr.width - 240 || center > width + tr.width + 240) continue;
      const [dx, dy, alpha] = sample(tr, t);
      if (alpha < 0.003) continue;
      let image = this.textures.get(tr.ink);
      if (!image) {
        image = motionTexture(tr.ink);
        this.textures.set(tr.ink, image);
      }
      c.globalAlpha = alpha * (tr.night ? night : 1);
      c.drawImage(
        image,
        center + dx - tr.width / 2,
        tr.y + dy - tr.height / 2,
        tr.width,
        tr.height,
      );
    }
    c.restore();
  }
}
