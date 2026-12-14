import type { HolidayId } from './holidays';

import plan from '../../../../../static/screensaver/journey.json';
type Paint = string | CanvasGradient;
const ink = '#100d29',
  gold = '#ffd58e',
  ice = '#8df7ff',
  pink = '#ff579a';
const tau = Math.PI * 2;
const mod = (x: number, n: number) => ((x % n) + n) % n;
const wave = (x: number) => 0.5 + 0.5 * Math.sin(x);
const hash = (i: number) => mod(Math.sin(i * 73.41 + 97) * 19373, 1);
export const { route, block } = plan;
export function district(i: number) {
  return route[mod(i, route.length)];
}
// Lane slots are stable in world space. Deal a different permutation
// every 16 slots, reserving occasional passes for services and visitors.
export function vehicle(slot: number, dir: number, seed: number) {
  const i = slot + mod(seed, 541) + (dir > 0 ? 0 : 73);
  const visitor = dir > 0 && mod(i, 15) === 0;
  const service = !visitor && mod(i, 6) === 1;
  const batch = Math.floor(i / 16);
  const ordinary = mod(i * (hash(batch) > 0.5 ? 5 : 11) + Math.floor(hash(batch + 37) * 16), 16);
  const sheet = visitor ? 'visitors' : service ? 'workday' : ordinary < 8 ? 'fleet' : 'commuters';
  const index = visitor
    ? mod(Math.floor(i / 15) * 3, 8)
    : service
      ? mod(Math.floor(i / 6) * 5, 8)
      : ordinary % 8;
  return { sheet, index, rect: plan[sheet][index], scale: plan.sizes[sheet][index] };
}
export interface Banner {
  title: string;
  image: HTMLImageElement;
}
export class Journey {
  banners: Banner[] = [];
  constructor(
    readonly c: CanvasRenderingContext2D,
    readonly art: Map<string, HTMLImageElement>,
    readonly seed: number,
  ) {}
  time = 0;
  holiday: HolidayId | null = null;
  title = '';
  box(x: number, y: number, w: number, h: number, color: Paint) {
    this.c.fillStyle = color;
    this.c.fillRect(x, y, w, h);
  }
  oval(x: number, y: number, w: number, h: number, color: Paint) {
    const c = this.c;
    c.fillStyle = color;
    c.beginPath();
    c.ellipse(x, y, w, h, 0, 0, tau);
    c.fill();
  }
  path(color: Paint, width: number, ...p: number[]) {
    const c = this.c;
    c.beginPath();
    c.moveTo(p[0], p[1]);
    for (let i = 2; i < p.length; i += 2) c.lineTo(p[i], p[i + 1]);
    if (width) {
      c.strokeStyle = color;
      c.lineWidth = width;
      c.stroke();
    } else {
      c.fillStyle = color;
      c.fill();
    }
  }
  wash(y: number, b: number, ...colors: string[]) {
    const g = this.c.createLinearGradient(0, y, 0, b);
    colors.forEach((v, i) => g.addColorStop(i / (colors.length - 1), v));
    return g;
  }
  glow(x: number, y: number, r: number, color: string) {
    const g = this.c.createRadialGradient(x, y, 0, x, y, r);
    g.addColorStop(0, color);
    g.addColorStop(1, color.slice(0, 7) + '00');
    this.box(x - r, y - r, r * 2, r * 2, g);
  }
  label(s: string, x: number, y: number, size: number, w: number, color: string) {
    const c = this.c;
    c.save();
    c.textAlign = 'center';
    c.fillStyle = color;
    c.font = 'bold ' + size + 'px "Trebuchet MS", sans-serif';
    c.fillText(s, x, y, w);
    c.restore();
  }
  bulb(x: number, y: number, i: number) {
    const hue =
      this.holiday === 'christmas'
        ? [pink, ice, gold, '#48ffad'][i % 4]
        : this.holiday === 'halloween'
          ? '#ff812e'
          : gold;
    this.glow(x, y, 14, hue + '58');
    this.oval(x, y, 2.4, 2.4, hue);
  }
  person(x: number, y: number, i: number) {
    const step = 3 + hash(i) * 6;
    this.oval(x, y - 39, 5, 6, ink);
    this.path(ink, 10, x, y - 33, x + 1, y - 17);
    for (const d of [-1, 1]) {
      this.path(ink, 4, x, y - 17, x + d * step, y);
      this.path(ink, 3, x, y - 31, x + d * 8, y - 19);
    }
  }
  city(w: number, t: number, h: HolidayId | null, hour: number) {
    this.time = t;
    this.holiday = h;
    const c = this.c,
      scroll = t * plan.speed;
    c.save();
    const day = hour >= 7 && hour < 17;
    this.box(
      0,
      0,
      w,
      965,
      this.wash(0, 825, day ? '#35589790' : '#23305770', '#5e568aa0', '#f2969dc0', '#ffc393'),
    );
    const mx = w * 0.76,
      my = 175 + 24 * Math.sin(t / 110);
    this.glow(mx, my, 194, day ? '#ffb0578a' : '#fbe8cd48');
    c.beginPath();
    c.arc(mx, my, 63, 0, tau);
    if (!day) {
      c.moveTo(mx + 37, my - 13);
      c.arc(mx - 23, my - 13, 60, 0, tau, true);
    }
    c.clip();
    this.oval(
      mx,
      my,
      63,
      63,
      this.wash(my - 64, my + 64, '#fffbef', day || h === 'halloween' ? '#ff9966' : '#ffe3c0'),
    );
    for (let k = 1; k < 32; k++) {
      const a = k * 2.4,
        r = 57 * Math.sqrt(hash(k));
      this.oval(
        mx + r * Math.cos(a),
        my + r * Math.sin(a),
        3 + hash(k + 6) * 9,
        3 + hash(k + 6) * 8,
        '#77599916',
      );
    }
    c.restore();
    c.save();
    for (let j = 0; j < 2; j++) {
      const gap = j ? 970 : 690;
      for (let i = Math.floor((t * (4 + j * 4)) / gap) - 1; i <= (w + t * (4 + j * 4)) / gap; i++) {
        const img = this.art.get('cirrus.png');
        if (img) {
          c.globalAlpha = j ? 0.52 : 0.24;
          c.drawImage(
            img,
            i * gap - t * (4 + j * 4),
            78 + j * 130 + hash(i) * 140,
            gap * 0.8,
            (gap * 0.8 * img.height) / img.width,
          );
        }
      }
    }
    c.globalAlpha = 1;
    for (let j = 0; j < 3; j++) {
      const speed = 3 + j * 4;
      const p = [-70, 980];
      for (let u = -mod(t * speed, 24) - 24; u < w + 48; u += 24) {
        const a = u + t * speed;
        p.push(
          u,
          625 + j * 80 + Math.sin(a / 254 + j) * 77 + Math.sin(a / 77) * 29 + Math.sin(a / 18) * 7,
        );
      }
      this.path(['#60517b', '#443761', '#2b2848'][j], 0, ...p, w + 70, 980);
    }

    const first = Math.floor(scroll / block),
      last = Math.floor((scroll + w) / block);
    // Draw distant strips before the coastline so their bases never cover the water.
    for (let j = 0; j < 2; j++) {
      const speed = j ? 8 : 4,
        span = j ? 1860 : 2340;
      c.globalAlpha = j ? 0.56 : 0.35;
      const ridge = this.art.get('ridge.png');
      if (!ridge) continue;
      for (let n = Math.floor((t * speed) / span); n * span - t * speed < w; n++) {
        const x = n * span - t * speed;
        c.save();
        c.translate(x + (n % 2 ? span : 0), 953);
        if (n % 2) c.scale(-1, 1);
        c.drawImage(
          ridge,
          32,
          0,
          ridge.width - 64,
          ridge.height,
          0,
          (-span * ridge.height) / ridge.width,
          span + 0.5,
          (span * ridge.height) / ridge.width,
        );
        c.restore();
      }
    }
    c.globalAlpha = 1;
    this.migration(w, t);
    this.strips(scroll, w, true);
    for (let i = first - 1; i <= last + 1; i++) {
      const x = i * block - scroll,
        d = district(i);
      if (
        (d === 'beacon' || d === 'cruise') &&
        x < w + plan.coastOverlap &&
        x + block > -plan.coastOverlap
      )
        this.bay(x, d === 'beacon', w);
    }
    const lap = Math.floor(scroll / (block * route.length));
    for (let i = first; i <= last; i++) {
      if (district(i) === 'downtown')
        this.billboard(i * block - scroll + 1250, 365, Math.floor(i / route.length) * 3, 650);
    }
    this.strips(scroll, w, false);
    for (let i = first; i <= last; i++) {
      const x = i * block - scroll,
        d = district(i);

      if (d === 'highway') {
        this.freeway(x, w);
        this.billboard(x + 570, 524, lap * 3 + 1, 947);
        this.billboard(x + 2890, 530, lap * 3 + 2, 947);
      }
      if (d === 'valley') this.farm(x, w);
      if (d === 'downtown') {
        if (this.title && this.art.has('palace.png')) {
          this.box(x + 777, 770, 360, 30, '#fff0c8');
          this.label(this.title, x + 957, 793, 23, 350, ink);
        }
        this.glow(x + 957, 777, 240, '#ff965522');
        this.glow(x + 1590, 778, 136, '#ff58ce' + (32 + Math.floor(38 * wave(t))).toString(16));
      } else if (d === 'neighborhood') {
        for (const b of [x + 794])
          this.glow(b, 887, 52, '#4ebdff' + (32 + Math.floor(42 * wave(t * 4))).toString(16));
        for (let k = 0; k < 48; k++) {
          const a = x + k * 90;
          this.glow(
            a + 12 * Math.sin(k + t * 0.6),
            924 + Math.sin(k * 27 + t * 0.7) * 18,
            5,
            '#ffef8c88',
          );
        }
      }
      if (d === 'beacon' || d === 'cruise') this.bridge(x, w);
    }
    this.road(w, scroll);
    this.traffic(w, t);
    c.restore();
  }

  strips(scroll: number, w: number, distant: boolean) {
    const c = this.c;
    for (const strip of plan.strips) {
      const { left, bottom, width, parallax, opacity, asset } = strip;
      if (parallax < 1 !== distant) continue;
      const start = Math.floor((scroll - (width + left) / parallax) / block);
      for (let i = start; i <= (scroll + (w - left) / parallax) / block; i++) {
        if (district(i) !== strip.district) continue;
        const x = (i * block - scroll) * parallax + left;
        if (x + width <= 0) continue;
        c.globalAlpha = opacity;
        const alternate = mod(Math.floor(i / route.length) + this.seed, 2)
          ? strip.alternate
          : undefined;
        this.stamp(alternate ?? asset, x, bottom, width);
      }
    }
    c.globalAlpha = 1;
  }
  // Each event gets an uninterrupted pass and then a quiet interval.
  migration(w: number, t: number) {
    const period = 73,
      turn = Math.floor(t / period),
      age = t % period;
    if (age < 8 || age > 41) return;
    const start = (age - 8) / 33,
      dir = turn % 2 ? 1 : -1;
    const x = -320 + start * (w + 640);
    const c = this.c;
    c.save();
    if (dir < 0) {
      c.translate(w, 0);
      c.scale(-1, 1);
    }
    c.globalAlpha = 0.69;
    for (let j = 0; j < 6 + Math.floor(hash(turn) * 6); j++) {
      const rank = Math.ceil(j / 2);
      const u = x - rank * 38 + Math.sin(j + t * 0.6) * 7;
      const v =
        185 + hash(turn + this.seed) * 140 + rank * (j % 2 ? 18 : -18) + Math.sin(t * 0.47 + j) * 8;
      const flap = Math.sin(t * 4 + j * 3) * 6;
      this.path(
        '#28203d',
        2,
        u - 10,
        v + flap,
        u - 4,
        v - 2,
        u,
        v + 2,
        u + 5,
        v - 2,
        u + 11,
        v + flap,
      );
    }
    c.restore();
  }

  shoal(w: number, t: number) {
    const age = mod(t, 81);
    if (age > 39) return;
    const c = this.c;
    c.save();
    const x = ((w + 750) * age) / 39 - 375;
    for (let i = 0; i < 54; i++) {
      const a = i * 2.399 + t * 0.22,
        r = Math.sqrt(i / 54),
        u = x + 215 * Math.cos(a) * r;
      const y = 340 + 120 * Math.sin(u * 0.004 + t * 0.45) + 78 * Math.sin(a) * r;
      const shine = wave(a * 3 + t * 2);
      c.globalAlpha = 0.25 + shine * 0.6;
      const color = i % 4 ? '#71dce0' : '#ffd492';
      this.oval(u, y, 8, 2.4, color);
      this.path(color, 0, u - 6, y, u - 13, y - 3 * shine, u - 13, y + 3 * shine);
      if (shine > 0.94) this.glow(u, y, 15, '#85faff91');
    }
    c.restore();
  }

  constellation(w: number, t: number) {
    const age = mod(t, 92) - 26;
    if (age <= 0 || age >= 21) return;
    const c = this.c;
    const turn = Math.floor(t / 92) + this.seed;
    c.save();
    const opacity = Math.min(1, age / 4, (21 - age) / 5);
    const x = w * (0.25 + 0.5 * hash(turn)) - age * 2;
    const y = 195 + hash(turn + 2) * 380;
    const points = [0, 0];
    for (let i = 0; i < 8; i++) {
      const u = x + (hash(turn + i + 5) - 0.5) * Math.min(412, w * 0.38),
        v = y + hash(turn + i + 14) * 199;
      c.globalAlpha = opacity * Math.min(1, Math.max(0, age - i * 0.55));
      if (i) this.path('#bddcff68', 1.4, points[0], points[1], u, v);
      this.glow(u, v, 18, '#95c4ffc0');
      this.oval(u, v, 2.6, 2.6, '#fff8ec');
      points[0] = u;
      points[1] = v;
    }
    c.restore();
  }
  landmark(id: 'sea' | 'voyage', w: number, t: number) {
    const c = this.c;
    c.save();
    if (id === 'sea') {
      this.shoal(w, t);
      const offset = t * 9 - w * 0.27;
      for (let k = Math.floor(offset / 2400); k * 2400 - offset < w; k++) {
        const x = k * 2400 - offset;
        if (x < -1100) continue;
        c.globalAlpha = 0.8;
        this.stamp(k % 2 ? 'reef-ruins' : 'reef-wreck', x, 1038, 1040);
        c.globalAlpha = 0.25 + 0.15 * wave(t * 0.5);
        this.glow(x + 470, 786, 360, '#43ffee75');
        for (let j = 0; j < 15; j++) {
          const y = mod(t * 31 + j * 37, 410);
          this.oval(x + 690 + 14 * Math.sin(j + t), 870 - y, 2, 3, '#adfff6');
        }
      }
    } else {
      this.constellation(w, t);
      const orbitLength = w + 3450;
      const x = w + 900 - mod(t * 13 + w * 0.45 + 900, orbitLength);
      const planet = w + 500 - mod(t * 13 + w * 0.45 + 900 + orbitLength / 2, orbitLength);
      this.stamp('saturn', planet, 770, 1090);
      // Garden station and its tiny orbital service lights.
      const y = 545 + 62 * Math.sin(t / 41);
      c.globalAlpha = 0.86;
      if (!this.stamp('orbit', x, y + 245, 740)) {
        c.restore();
        return;
      }
      for (let k = 0; k < 3; k++) {
        const a = (k * tau) / 3 + t / 11,
          b = x + 370 + 441 * Math.cos(a),
          v = y + 179 * Math.sin(a);
        this.glow(b, v, 23, '#85e7ffbc');
        this.oval(b, v, 4, 3, ice);
      }
    }
    c.restore();
  }
  find(id: string, w: number, t: number) {
    if (id !== 'sea' && id !== 'city' && id !== 'voyage') return;
    const phase = mod(t, plan.findPeriod) - plan.findStart;
    if (phase < 0 || phase >= plan.findDuration) return;
    const turn = Math.floor(t / plan.findPeriod) + this.seed,
      k = mod(turn, plan.find[id].length);
    const c = this.c;
    c.save();
    c.globalAlpha = Math.min(1, phase / 2, (plan.findDuration - phase) / 2);
    c.fillStyle = '#fff7edce';
    c.font = '400 31px system-ui';
    c.shadowColor = ink;
    c.shadowBlur = 6;
    c.fillText('Find: ' + plan.find[id][k], 48, w < 920 ? 147 : 76, Math.max(100, w - 100));
    c.shadowBlur = 0;
    const x = w * (0.24 + hash(turn) * 0.52) + Math.min(9, w / 150) * (12 - phase);
    const y =
      id === 'city'
        ? 135 + hash(turn + 8) * 188
        : id === 'sea'
          ? 747 + hash(turn + 7) * 157
          : 208 + hash(turn + 4) * 610;
    c.translate(x, y + 6 * Math.sin(t));
    c.rotate(Math.sin(t * 0.7) * 0.16);
    c.globalAlpha *= 0.78;
    const hue = id === 'sea' ? '#72c8be' : id === 'voyage' ? '#a6adcf' : '#463459';
    if (id === 'city') {
      if (k === 0) {
        this.path(hue, 0, -24, -7, 27, -13, -7, 13, -8, 1);
        this.path('#aa9bbd', 2, -8, 1, 26, -12);
      }
      if (k === 1) {
        this.path('#af4963', 0, 0, -22, 15, -6, 0, 19, -15, -6);
        this.path(hue, 1, 0, 19, -6, 30, 1, 39, -9, 46);
      }
      if (k === 2) {
        this.oval(0, -5, 14, 18, hue);
        this.box(-5, 15, 10, 9, gold);
      }
      if (k === 3) {
        this.oval(0, 0, 25, 10, hue);
        this.box(-8, 9, 16, 5, ink);
        this.path(hue, 0, 15, 0, 29, -14, 29, 9);
      }
      if (k === 4) {
        this.oval(0, 0, 15, 18, hue);
        for (const d of [-1, 1]) {
          this.path(hue, 0, 0, -8, 16 * d, -21, 13 * d, 0);
          this.oval(6 * d, -5, 3, 3, gold);
        }
        this.path(hue, 2, -38, 6, -12, 15, 11, 15, 38, 6);
      }
    } else if (id === 'sea') {
      if (k === 0) {
        this.oval(0, 5, 21, 9, '#735080');
        this.oval(0, -3, 10, 10, '#d6d5dd');
      }
      if (k === 1) {
        for (let i = 0; i < 5; i++) {
          c.rotate(tau / 5);
          this.path('#cb8464', 0, 0, -24, 9, 5, -8, 5);
        }
      }
      if (k === 2) {
        this.path(hue, 5, 0, -17, 0, 17);
        this.path(hue, 4, -17, 4, -12, 14, 0, 18, 12, 14, 17, 4);
        this.oval(0, -18, 6, 6, hue);
        this.oval(0, -18, 3, 3, ink);
      }
      if (k === 3) {
        c.rotate(0.6);
        this.box(-9, -12, 18, 32, hue);
        this.box(-4, -23, 8, 12, hue);
        this.box(-5, -8, 10, 20, gold);
      }
      if (k === 4) for (let i = -3; i <= 3; i++) this.path('#c2af82', 5, 0, 15, 6 * i, -14 + i * i);
    } else {
      if (k === 0 || k === 3) {
        this.oval(0, 0, 19, 19, '#caac6c');
        const radius = k === 0 ? 15 : 6;
        this.oval(0, 0, radius, radius, ink);
        this.oval(0, 0, 2, 2, ice);
      }
      if (k === 1) {
        this.path(hue, 0, 0, -25, 13, 0, 0, 22, -13, 0);
        this.path('#646290', 0, 0, -25, 13, 0, 0, 22);
      }
      if (k === 2) {
        this.box(-12, -12, 24, 23, hue);
        this.box(-7, -9, 13, 8, ink);
        this.path(hue, 3, -19, 21, -9, 10, 9, 10, 19, 21);
      }
      if (k === 4) {
        this.box(-10, -8, 20, 19, hue);
        this.path(hue, 2, 0, -24, 0, 21);
        this.oval(0, -24, 3, 3, pink);
      }
    }
    c.restore();
  }
  bay(x: number, beacon: boolean, w: number) {
    const t = this.time,
      c = this.c;
    // Let the inlet open behind the last houses. A curved tidal edge replaces
    // the vertical boundary of the road segment at both ends of the bay.
    const edge = plan.coastOverlap;
    c.save();
    c.beginPath();
    c.moveTo(x - edge, 640);
    c.lineTo(x + block + edge, 640);
    c.bezierCurveTo(x + block - 270, 706, x + block + 180, 829, x + block, 952);
    c.lineTo(x, 952);
    c.bezierCurveTo(x - 180, 829, x + 270, 706, x - edge, 640);
    c.clip();
    this.box(
      x - edge,
      640,
      block + edge * 2,
      312,
      this.wash(640, 952, '#a67e97', '#53547f', '#303d67', '#172544'),
    );
    // Ripples get broader and faster toward the deck. Their motion is
    // independent of the foreground scroll, so the waves travel past the shore.
    for (let i = 0; i < 920; i++) {
      const depth = hash(i + 89),
        y = 642 + depth * 301;
      const u = mod(hash(i) * 6200 - t * (6 + depth * 15), 6200) - 120;
      if (u > w) continue;
      const phase = t * (0.55 + depth) + i;
      const length = (12 + depth * 65) * (0.28 + 0.72 * wave(phase));
      const v = y + (1 + depth * 4) * Math.sin(phase);
      this.path(
        i % 3 ? '#f9d5bc42' : '#161c474a',
        1 + depth * 1.8,
        u,
        v,
        u + length * 0.42,
        v - 2 * depth,
        u + length,
        v + Math.sin(phase),
      );
    }
    for (let i = 0; i < 94; i++) {
      const v = 643 + i * 3.1,
        u = w * 0.76 + (hash(i) * 2 - 1) * (24 + i * 1.32) + 7 * Math.sin(t + i);
      this.oval(u, v, 3 + wave(t * 1.4 + i) * 27, 1.2, '#ffe5ad73');
    }
    c.restore();
    for (const side of [1, -1]) {
      const u = side === 1 ? x : x + block;
      if (u < -650 || u > w + 650) continue;
      c.save();
      c.translate(u, 0);
      c.scale(side, 1);
      for (let j = 0; j < 18; j++) {
        const v = 790 + j * 8;
        this.oval(106 + Math.sin(j + t) * 38, v, 25 + 30 * wave(j + t), 1.7, '#fff1dd66');
      }
      this.stamp('shore', -147, 948, 666);
      c.restore();
    }
    if (x > w || x + block < 0) return;
    const a = x + 2160 + Math.max(-1160, Math.min(1160, (w / 2 - x - 2160) * 0.58));
    if (beacon) {
      this.stamp('light', a - 134, 712, 324);
      const phase = mod(t - 240, 32),
        angle = (Math.min(phase, 30) * tau) / 6;
      const b = a - 490 * Math.cos(angle),
        v = 770 + 90 * Math.sin(angle);
      this.path(
        this.wash(545, v, '#fff5b785', '#fff5b719'),
        0,
        a,
        541,
        b - 107,
        v,
        b + 107,
        v,
        a,
        549,
      );
      this.oval(b, v, 107, 12, '#ffedb759');
      this.glow(a, 545, 81, '#ffeab6dd');
      if (phase > 30) {
        c.globalAlpha = Math.sin(((phase - 30) * Math.PI) / 2);
        this.oval(b, v - 3, 33, 9, ink);
        if (Math.floor((t + this.seed) / 32) % 2) {
          this.path(ink, 10, b - 27, v, b - 38, v - 44, b - 52, v - 52);
          this.oval(b - 54, v - 52, 11, 6, ink);
        } else this.path(ink, 0, b - 19, v, b + 10, v - 41, b + 12, v);
        c.globalAlpha = 1;
      }
    } else {
      if (!this.stamp('harbor', a - 322, 734, 644)) {
        this.path('#b598ad', 0, a - 262, 683, a + 225, 683, a + 207, 728, a - 219, 728);
        for (let j = 0; j < 5; j++) {
          this.box(a - 213 + j * 15, 668 - j * 17, 425 - j * 22, 16, '#302843');
          for (let k = 0; k < 36 - j * 2; k++)
            this.box(a - 207 + j * 15 + k * 11, 673 - j * 17, 6, 6, k % 4 ? gold : ice);
        }
        for (let k = 0; k < 33; k++)
          this.bulb(a - 152 + k * 10, 560 + 31 * Math.sin((k * Math.PI) / 32), k);
      }
      for (let i = 0; i < 90; i++)
        this.box(a + hash(i) * 390 - 190, 730 + i * 2, 30 * wave(i + t), 2, '#f8ba7b55');
    }
    for (let k = 0; k < 7; k++) {
      const u = x + 460 + k * 540 + Math.sin(t / 14 + k) * 85,
        v = 728 + hash(k) * 143 + 3 * Math.sin(t + k);
      this.path(ink, 0, u, v, u + 79, v, u + 61, v + 13, u + 14, v + 13);
      for (let j = 0; j < 7; j++)
        this.oval(
          u + 38 + 5 * Math.sin(t * 2 + j),
          v + 16 + j * 4,
          30 * wave(j + t),
          1,
          '#fff1ae50',
        );
      this.box(u + 39, v - 54, 2, 54, ink);
      this.path('#d5b9c4', 0, u + 36, v - 51, u + 36, v - 4, u + 8, v - 4);
      this.bulb(u + 48, v - 5, k);
    }
  }
  bridge(x: number, w: number) {
    this.box(x, 912, block, 7, ink);
    for (let i = 0; i < block; i += 30) this.box(x + i, 918, 4, 33, ink);
    for (const start of [x + 70, x + 2770]) {
      const arch = (i: number) => 898 - 456 * Math.sin((Math.PI * i) / 48);
      for (let i = 0; i < 48; i++) {
        const u = start + i * 30,
          y = arch(i),
          end = arch(i + 1);
        if (u < -50 || u > w) continue;
        this.path(ink, 13, u, y, u + 31, end);
        this.path('#887194', 4, u, y - 4, u + 31, end - 4);
        this.path(ink, 7, u, y + 47, u + 31, end + 47);
        this.path('#241d3e', 5, u, y, u + 30, end + 47);
        if (i % 3 === 0) this.path(ink, 4, u, y, u, 950);
        this.c.globalAlpha = 0.5 + 0.5 * wave(i * 0.3 - this.time);
        this.bulb(u, y - 10, i);
        this.c.globalAlpha = 1;
      }
    }
  }
  // The pasture sits behind the split-rail fence. Paired diagonal legs
  // alternate in a trot, with the hoof planted through the support phase.
  pony(x: number, y: number, t: number) {
    const c = this.c;
    c.save();
    c.translate(x, y);
    const stride = t * 8.5;
    const bob = 1.7 * Math.sin(2 * stride);
    const coat = '#743d35',
      dark = '#301f2c';
    for (const side of [-1, 1]) {
      for (const end of [-1, 1]) {
        const phase = stride + (side * end < 0 ? Math.PI : 0);
        const hip = end * 20,
          foot = hip + 10 * Math.sin(phase);
        const lift = 8 * Math.max(0, Math.cos(phase));
        this.path(
          side < 0 ? dark : coat,
          4,
          hip,
          -30 + bob,
          hip + end * 5 - lift * 0.5,
          -15 - lift,
          foot,
          -2 - lift,
        );
        this.box(foot - 4, -4 - lift, 7, 4, dark);
      }
    }
    c.translate(0, bob);
    this.path(dark, 6, 21, -39, 32, -29, 38, -12 + 4 * Math.sin(stride));
    this.oval(0, -35, 29, 12, coat);
    this.path(dark, 9, -13, -42, -26, -58, -34, -58);
    this.path(coat, 13, -20, -34, -31, -55);
    this.path(coat, 9, -33, -55, -45, -42);
    this.path(dark, 0, -30, -56, -32, -68, -37, -56);
    this.oval(-37, -53, 1.5, 1.5, ink);
    this.box(-10, -48, 22, 13, '#4f6376');
    this.box(-10, -37, 22, 2, gold);
    this.oval(8, -48, 10, 4, dark);
    c.restore();
  }
  farm(x: number, w: number) {
    this.box(x, 798, block, 149, this.wash(798, 951, '#615066', '#263646'));
    for (let i = 0; i < 5; i++) {
      const u = x + i * 864 + 370,
        top = 333 + hash(i) * 174;
      this.path('#332342', 4, u - 33, 687, u, top, u + 33, 687);
      for (let k = 0; k < 10; k++)
        this.path(
          '#332342',
          2,
          u - 3 * k,
          top + k * 29,
          u + 3 * k,
          top + k * 29 + 29,
          u - 3 * k,
          top + k * 29 + 29,
        );
      this.c.globalAlpha = wave(this.time * 2 + i);
      this.glow(u, top, 22, '#ff4848ee');
      this.oval(u, top, 4, 4, '#ff644f');
      this.c.globalAlpha = 1;
    }
    for (let k = 0; k < 190; k++) {
      const u = x + 23 * k;
      if (u < -50 || u > w + 50) continue;
      this.path('#242442', 0, u - 42, 803, u, 619 + hash(k) * 133, u + 39, 803);
    }
    for (let k = 0; k < 3; k++) {
      const u = x + 1440 * k;
      if (k === 1) this.stamp('estate', u + 104, 906, 856);
      else if (k === 2) this.stamp('orchard', u + 45, 910, 948);
      else this.stamp('barn', u + 104, 897, 890);
      for (let j = 0; j < 3; j++) {
        const b = u + 1010 + j * 113,
          v = 855 + hash(j) * 40;
        this.oval(b, v, 31, 15, '#b59ba4');
        this.oval(b - 9, v - 5, 12, 9, ink);
        this.oval(b + 32, v + 8, 11, 13, ink);
        for (const p of [-21, -14, 16, 24]) this.box(b + p, v + 6, 4, 25, ink);
      }
      for (let i = 0; i < 16; i++) this.path('#8e785860', 5, u + 40 * i, 874, u + 90 * i, 949);
    }
    const ponyX = x + block + (x * 53) / plan.speed;
    if (ponyX > -80 && ponyX < w + 80) this.pony(ponyX, 922, this.time);
    for (let k = 0; k < block; k += 90) {
      this.box(x + k, 894, 8, 56, ink);
      this.glow(
        x + k + Math.sin(this.time + k) * 16,
        849 + wave(this.time + k) * 77,
        6,
        '#e8ff89aa',
      );
    }
    for (const y of [903, 929]) this.box(x, y, block, 6, ink);
  }
  freeway(x: number, w: number) {
    for (let j = 0; j < 2; j++) {
      const y = (i: number) => 692 + j * 54 + 100 * Math.cos(i / 470 + j * 3);
      for (let i = 0; i < block; i += 45) {
        const u = x + i;
        if (u < -70 || u > w) continue;
        if (i % 270 === 0) this.box(u, y(i), 28, 968 - y(i), ink);
        this.path(ink, 33, u, y(i), u + 46, y(i + 45));
        this.path('#807291', 6, u, y(i) - 14, u + 46, y(i + 45) - 14);
      }
      for (let k = 0; k < 92; k++) {
        const d = k % 2 ? 1 : -1,
          i = mod(k * 47 + this.time * 73 * d, block),
          u = x + i,
          v = y(i) - 23 + d * 5;
        if (u < -30 || u > w + 30) continue;
        this.box(u - 10, v - 7, 21, 10, '#251f37');
        this.glow(u + d * 10, v, 13, d > 0 ? '#ff573eee' : '#fff3b9ee');
        this.oval(u + d * 10, v, 3, 2, d > 0 ? pink : gold);
      }
    }
  }
  stamp(name: string, x: number, bottom: number, width: number) {
    const img = this.art.get(name + '.png');
    if (!img) return false;
    const h = (width * img.height) / img.width;
    this.c.drawImage(img, x, bottom - h, width, h);
    return true;
  }

  billboard(x: number, y: number, slot: number, base: number) {
    const c = this.c;
    const banner =
      this.banners[
        mod(
          slot + Math.floor(slot / 3) * (this.banners.length === 3 ? 1 : 0),
          this.banners.length || 1,
        )
      ];
    if (!banner && base < 900) return;
    c.save();
    c.translate(x, y);
    for (const dx of [-103, 103]) {
      this.box(dx, -3, 10, base - y + 3, ink);
      this.box(dx + 2, 0, 2, base - y, '#634568');
    }
    this.box(-170, -194, 340, 196, ink);
    this.box(-165, -189, 330, 186, '#90687d');
    this.box(-163, -187, 326, 182, '#20223f');
    if (banner) {
      const { image, title } = banner;
      const scale = Math.min(326 / image.width, 182 / image.height);
      const width = image.width * scale,
        height = image.height * scale;
      if (width < 246) {
        c.drawImage(image, -163, -187, width, height);
        this.label('CONTINUE WATCHING', width / 2, -115, 13, 300 - width, gold);
        this.label(title, width / 2, -81, 23, 300 - width, '#ffe8da');
      } else {
        c.drawImage(image, -width / 2, -96 - height / 2, width, height);
        this.box(-163, -87, 326, 82, this.wash(-87, -5, '#100d2900', '#100d29ec'));
        this.label(title, 0, -22, 23, 298, '#fff6df');
      }
    } else {
      this.label('✦  SOUL CITY  ✦', 0, -103, 34, 290, gold);
      this.label('NEXT EXIT', 0, -57, 21, 260, ice);
    }
    for (const dx of [-120, 0, 120]) {
      this.box(dx - 17, -197, 34, 7, ink);
      this.glow(dx, -186, 41, '#ffe0a143');
    }
    c.restore();
  }
  traffic(w: number, t: number) {
    const c = this.c;
    for (const lane of plan.lanes) {
      const dir = Math.sign(lane.speed),
        travel = t * lane.speed;
      const spacing = dir === 1 ? 619 : 522;
      for (let i = Math.floor((-travel - 300) / spacing); i * spacing + travel < w + 300; i++) {
        const { sheet, index, rect, scale } = vehicle(i, dir, this.seed);
        const fleet = this.art.get(sheet + '.png');
        if (!fleet) continue;
        const [sx, sy, sw, sh] = rect;
        const x = i * spacing + travel + hash(i + dir * 21) * 194;
        const width = lane.width * scale,
          height = (width * sh) / sw;
        const y = 1080 - lane.groundOffset;
        c.save();
        c.translate(x, y);
        c.scale(-dir, 1);
        this.oval(0, -2, width * 0.5, 6, '#09061699');
        this.oval(-width * 0.72, 0, width * 0.45, 6, '#ffdc9626');
        if (sheet === 'visitors' && index === 6) {
          c.translate(0, -10 - 4 * Math.sin(t * 2));
          this.glow(0, 4, 48, '#49d8ff88');
        }
        c.drawImage(fleet, sx, sy, sw, sh, -width / 2, -height, width, height);
        this.glow(-width * 0.46, -19, 40, '#ffeab899');
        this.oval(-width * 0.46, -19, 3, 3, '#fff5d3');
        this.glow(width * 0.46, -20, 21, '#ff414691');
        const pole = mod(x + t * plan.speed - 22, 360);
        const light = 1 - Math.min(pole, 360 - pole) / 106;
        if (light > 0) {
          c.globalAlpha = light * 0.32;
          this.glow(0, -height, 87, '#ffaf59dd');
        }
        c.restore();
      }
    }
  }
  road(w: number, s: number) {
    this.box(
      0,
      947,
      w,
      133,
      this.wash(947, 1080, '#8a7695', '#4c415f', '#1d1833', '#373049', '#18172c'),
    );
    this.box(0, 972, w, 5, ink);
    for (let x = -mod(s, 120); x < w; x += 120) {
      this.box(x, 1021, 58, 3, '#ddac77a3');
      this.path('#35293f', 1, x, 948, x - 10, 972);
    }
    for (let k = Math.floor(s / 360) - 1; k * 360 - s < w; k++) {
      const x = k * 360 - s + 22,
        d = district(Math.floor(k / 12)),
        fast = d === 'highway';
      if (d === 'downtown') {
        this.person(x + 63, 962, k);
        if (k % 2) this.person(x + 87, 964, k + 4);
        const prop = ['sp-hotdog', 'sp-hydrant', 'sp-mailbox', 'sp-newsstand'][mod(k, 4)];
        if (k % 3 === 0) this.stamp(prop, x + 148, 965, [74, 21, 28, 68][mod(k, 4)]);
        for (let i = 0; i < 8; i++) this.box(x + 243 + 4 * i, 961, 2, 8, ink);
      }
      if (d === 'valley' && k % 3) continue;
      const top = fast ? 564 : 809,
        b = x + (fast ? 88 : 0);
      this.box(x - 3, top + 14, 7, 142 + (fast ? 245 : 0), ink);
      this.path(ink, 6, x, top + 26, b - 9, top, b + 8, top);
      this.path(
        this.wash(top, 997, '#ffb5615a', '#ffb56100'),
        0,
        b - 7,
        top,
        b + 7,
        top,
        b + 125,
        994,
        b - 125,
        994,
      );
      this.oval(b, top, 11, 6, gold);
      this.glow(b, top, 58, '#ffd98aab');
      this.glow(b, 968, 98, '#ffae583c');
    }
  }
}
