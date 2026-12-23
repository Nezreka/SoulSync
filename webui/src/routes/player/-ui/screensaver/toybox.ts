// Toybox '98. Coordinates are in the shelf's 1080-high world. A chapter and
// its adjoining passage get forty seconds each, without a camera cut.
type Ctx = CanvasRenderingContext2D;
type Art = Map<string, HTMLImageElement>;
type Cut = [string, number, number, number, number];
// Tight bounds in the source atlases. The base of a cut rests on its anchor.
const cuts = {
  frog: ['friends', 19, 14, 391, 439],
  bunny: ['friends', 462, 0, 337, 455],
  fuzz: ['friends', 852, 43, 387, 411],
  block: ['friends', 44, 479, 321, 320],
  racer: ['friends', 382, 509, 485, 271],
  drum: ['friends', 882, 478, 339, 318],
  cat: ['friends', 0, 849, 435, 369],
  bricks: ['friends', 441, 855, 414, 353],
  pencils: ['friends', 901, 806, 301, 431],
  castle: ['town', 24, 2, 707, 496],
  village: ['town', 794, 4, 712, 494],
  tree: ['town', 34, 510, 684, 514],
  theater: ['town', 790, 510, 712, 514],
  computer: ['desk', 9, 3, 721, 488],
  radio: ['desk', 783, 14, 730, 474],
  tapes: ['desk', 18, 522, 710, 495],
  lunch: ['desk', 780, 525, 735, 492],
  hill: ['woods', 8, 30, 770, 440],
  pine: ['woods', 835, 1, 670, 473],
  station: ['woods', 4, 472, 770, 548],
  flowers: ['woods', 804, 479, 719, 542],
  imp: ['cast', 0, 12, 443, 429],
  robot: ['cast', 448, 0, 354, 441],
  dino: ['cast', 810, 10, 444, 433],
  plane: ['cast', 0, 453, 441, 365],
  duck: ['cast', 455, 466, 314, 329],
  wagon: ['cast', 795, 557, 459, 230],
  star: ['cast', 0, 825, 410, 403],
  cloud: ['cast', 371, 852, 474, 334],
  rocket: ['cast', 837, 823, 417, 425],
  cog: ['bits', 6, 8, 410, 400],
  pin: ['bits', 416, 5, 414, 405],
  ball: ['bits', 855, 20, 385, 385],
  sun: ['bits', 0, 412, 417, 411],
  saturn: ['bits', 417, 448, 429, 334],
  button: ['bits', 855, 422, 383, 391],
  yarn: ['bits', 26, 822, 368, 421],
  alarm: ['bits', 438, 801, 365, 445],
  cap: ['bits', 824, 815, 419, 435],
  engine: ['rail', 88, 46, 657, 466],
  balloon: ['rail', 946, 0, 411, 521],
  whale: ['rail', 47, 519, 667, 505],
  dome: ['rail', 793, 525, 697, 495],
} satisfies Record<string, Cut>;
type Part = keyof typeof cuts;
const tau = Math.PI * 2;
const { sin, cos } = Math;
const mod = (x: number, n: number) => ((x % n) + n) % n;
const clamp = (v: number) => Math.max(0, Math.min(1, v));
const wave = (x: number) => (1 + sin(x)) * 0.5;
const noise = (n: number) => mod(sin(n * 127.1 + 85) * 43758.545, 1);
const span = 1600;
export const toyRoute = [
  'castle',
  'garden',
  'wood',
  'clockwork',
  'station',
  'mixtape',
  'arcade',
  'launch',
  'observatory',
  'clouds',
  'theatre',
  'parade',
] as const;
export const toySpeed = 40;
export const toyLap = (span * toyRoute.length) / toySpeed;

// The thin translucent backing of the paper scenery must not catch
// the light as a rectangle. Punch it out once per decoded atlas.
const paper = new WeakMap<HTMLImageElement, HTMLCanvasElement>();
function cutout(img: HTMLImageElement) {
  const cached = paper.get(img);
  if (cached) return cached;
  const canvas = document.createElement('canvas');
  canvas.width = img.naturalWidth;
  canvas.height = img.naturalHeight;
  const b = canvas.getContext('2d');
  if (!b) return img;
  b.drawImage(img, 0, 0);
  // Raise alpha to the eighth power to clear the faint matte, then
  // restore the stitching. No pixel readback (including on a WebView).
  b.globalCompositeOperation = 'destination-in';
  for (let i = 0; i < 3; i++) b.drawImage(canvas, 0, 0);
  b.globalCompositeOperation = 'source-over';
  b.drawImage(canvas, 0, 0);
  paper.set(img, canvas);
  return canvas;
}

function oval(c: Ctx, x: number, y: number, w: number, h: number, color: string) {
  c.fillStyle = color;
  c.beginPath();
  c.ellipse(x, y, w, h, 0, 0, tau);
  c.fill();
}
function glow(c: Ctx, x: number, y: number, r: number, color: string, a: number, flat = 1) {
  c.save();
  c.translate(x, y);
  c.scale(1, flat);
  const g = c.createRadialGradient(0, 0, 0, 0, 0, r);
  g.addColorStop(0, color);
  g.addColorStop(1, color + '00');
  c.globalAlpha *= a;
  c.fillStyle = g;
  c.fillRect(-r, -r, 2 * r, 2 * r);
  c.restore();
}
function rod(c: Ctx, x: number, y: number, u: number, v: number, width: number, color: string) {
  c.strokeStyle = color;
  c.lineWidth = width;
  c.lineCap = 'round';
  c.beginPath();
  c.moveTo(x, y);
  c.lineTo(u, v);
  c.stroke();
}

// Soften only the distant room. Cache one small plate per decoded image
// rather than filtering a full TV frame every tick.
const plates = new WeakMap<HTMLImageElement, HTMLCanvasElement>();
function backdrop(c: Ctx, art: Art, w: number, t: number) {
  const drift = (t * tau) / 240;
  c.fillStyle = '#413038';
  c.fillRect(0, 0, w, 1080);
  for (const name of ['room', 'loft']) {
    const img = art.get('toy-' + name + '.webp');
    if (!img) continue;
    const a = name === 'room' ? 1 : clamp(0.5 - 1.65 * cos(drift));
    if (a === 0) continue;
    let plate = plates.get(img);
    if (!plate) {
      plate = document.createElement('canvas');
      plate.width = 920;
      plate.height = 518;
      const b = plate.getContext('2d');
      if (!b) continue;
      b.filter = 'blur(3px)';
      b.drawImage(img, -12, -8, 944, 534);
      plates.set(img, plate);
    }
    const width = Math.max(2260, w * 1.13);
    c.globalAlpha = a * a * (3 - 2 * a);
    c.drawImage(plate, (w - width) * (0.5 - 0.45 * sin(drift)), -20, width, (width * 9) / 16);
  }
  c.globalAlpha = 1;
  const shade = c.createLinearGradient(0, 0, 0, 910);
  shade.addColorStop(0, '#15132562');
  shade.addColorStop(0.4, '#24152d39');
  shade.addColorStop(1, '#1c101cc4');
  c.fillStyle = shade;
  c.fillRect(0, 0, w, 950);
}

// The bead accelerates down the ruler, drops onto a lever, then rolls
// clear. The lever returns under the weight of the other end.
export function marbleRun(time: number) {
  const p = mod(time, 9);
  const roll = clamp(p / 3) ** 2,
    drop = clamp((p - 3) / 0.3);
  const impact = p - 3.3;
  const kick = clamp(impact / 0.19) * clamp((3.2 - impact) / 1.3);
  const angle = 0.16 - 0.49 * kick;
  const flight = clamp((impact - 0.12) / 1.85);
  const out = clamp(impact / 1.25);
  const x = -490 + 646 * roll + 119 * drop - 216 * out * out;
  const landing = 669 - 87 * Math.tan(0.16);
  const y =
    impact < 0
      ? 379 + 157 * roll + 29 * drop + (landing - 565) * drop * drop
      : 669 + (x - 362) * Math.tan(angle) + 131 * clamp((out - 0.77) / 0.23) ** 2;
  return {
    x,
    y,
    angle,
    leap: 4 * flight * (1 - flight),
    visibility: clamp(p * 4) * clamp((4.55 - p) * 4),
  };
}

export function drawToybox(c: Ctx, art: Art, w: number, t: number) {
  c.save();
  backdrop(c, art, w, t);
  const scroll = t * toySpeed;
  function piece(
    id: Part,
    x: number,
    y: number,
    width: number,
    angle = 0,
    pivot = 1,
    flip = false,
  ) {
    const [file, sx, sy, sw, sh] = cuts[id],
      img = art.get('toy-' + file + '.webp');
    if (!img) return;
    const h = (width * sh) / sw;
    c.save();
    c.translate(x, y);
    c.rotate(angle);
    if (flip) c.scale(-1, 1);
    c.translate(-width / 2, -h * pivot);
    // Interlocking points in the felt sheet share a bounding box.
    if (id === 'cloud' || id === 'star') {
      c.beginPath();
      if (id === 'cloud') {
        c.moveTo(0, 0.62 * h);
        c.lineTo(0.24 * width, 0);
        c.lineTo(width, 0);
      } else {
        c.moveTo(0, 0);
        c.lineTo(width, 0);
        c.lineTo(width, 0.43 * h);
        c.lineTo(0.84 * width, 0.66 * h);
      }
      c.lineTo(width, h);
      c.lineTo(0, h);
      c.clip();
    }
    c.drawImage(file === 'town' ? cutout(img) : img, sx, sy, sw, sh, 0, 0, width, h);
    c.restore();
  }
  function floor(id: Part, x: number, width: number, y = 898, angle = 0, flip = false) {
    glow(c, x, y - 3, width * 0.66, '#130510', 0.9, Math.min(0.105, 48 / width));
    piece(id, x, y, width, angle, 1, flip);
  }
  function hanging(id: Part, x: number, y: number, width: number, phase: number) {
    const a = 0.127 * sin(t * Math.sqrt(700 / (y + 90)) + phase) + 0.02 * sin(3 * t + phase);
    c.save();
    c.translate(x, -72);
    c.rotate(a);
    rod(c, 0, 0, 0, y + 72, 4, '#503122');
    rod(c, -1, 0, -1, y + 72, 1.4, '#dabe80');
    piece(id, 0, y + 72, width, 0.04 * sin(t + phase), 0.5);
    c.restore();
  }
  function wheel(x: number, y: number, r: number, angle: number) {
    piece('cog', x, y, r * 2, angle, 0.5);
    oval(c, x, y, r * 0.048, r * 0.048, '#efbe6a');
  }
  function pin(x: number, y: number, r: number, phase: number) {
    rod(c, x, 881, x, y, 12, '#573d26');
    rod(c, x - 3, 881, x - 3, y, 5, '#eabe76');
    piece('pin', x, y, r, t * 1.25 + phase + sin(t * 0.71 + phase), 0.5);
  }
  function hop(
    id: Part,
    x: number,
    y: number,
    size: number,
    phase: number,
    amplitude: number,
    flip = false,
  ) {
    const bounce = Math.max(0, sin(phase)) ** 1.5;
    glow(c, x, y, size * 0.58, '#110817', 0.88 - 0.46 * bounce, 0.13);
    piece(id, x, y - amplitude * bounce, size, 0.095 * sin(phase * 0.5), 1, flip);
  }
  function steam(x: number, y: number, rate: number) {
    for (let j = 0; j < 5; j++) {
      const u = mod(t * rate + j / 5, 1);
      c.save();
      c.globalAlpha = 0.58 * sin(Math.PI * u);
      piece('cloud', x - 118 * u + 14 * sin(t * 3 + j), y - 180 * u, 24 + 90 * u, u * 0.7, 0.5);
      c.restore();
    }
  }
  function machine() {
    const { x, y, angle, leap, visibility } = marbleRun(t);
    for (const x of [-490, 75]) {
      const top = 420 + (x + 490) * 0.244;
      rod(c, x, 869, x, top, 26, '#79421e');
      rod(c, x - 4, 864, x - 4, top, 12, '#db9142');
    }
    rod(c, -490, 685, 75, 685, 38, '#754529');
    rod(c, -490, 680, 75, 680, 12, '#b27a43');
    wheel(-375, 685, 145, t * 0.48);
    wheel(-178, 685, 75, -t * 0.928 + 0.22);
    c.save();
    c.translate(-510, 421);
    c.rotate(Math.atan2(151, 620));
    c.fillStyle = '#74401e';
    c.fillRect(-8, -13, 688, 52);
    c.fillStyle = '#f5bd5b';
    c.fillRect(-8, -16, 688, 43);
    for (let i = 0; i < 67; i++) {
      c.fillStyle = '#673127';
      c.fillRect(10 * i, -16, 2, i % 5 ? 11 : 23);
    }
    c.restore();
    rod(c, 362, 715, 303, 873, 33, '#184446');
    rod(c, 362, 715, 421, 873, 33, '#184446');
    c.save();
    c.translate(362, 715);
    c.rotate(angle);
    rod(c, -221, 0, 221, 0, 31, '#78301c');
    rod(c, -221, -5, 221, -5, 21, '#df4833');
    piece('button', 0, 0, 66, -angle, 0.5);
    c.restore();
    c.save();
    c.globalAlpha = visibility;
    piece('ball', x, y, 60, (x + 490) / 30, 0.5);
    c.restore();
    piece(
      'duck',
      520 + 20 * sin(leap * 3),
      699 + 158 * sin(angle) - 275 * leap,
      145,
      angle - leap * 0.7,
    );
    floor('block', 59, 154, 908, -0.03);
    floor('yarn', 331, 152, 915);
    const ring = clamp((leap - 0.82) / 0.18);
    hanging('star', 516, 275 - 31 * ring, 130, 5);
    glow(c, 516, 298, 158, '#ffbc47', 0.8 * ring);
    floor('cap', -587, 178, 896, -0.15);
  }
  function crt() {
    floor('computer', 0, 902);
    c.save();
    c.translate(-68, 500);
    c.beginPath();
    c.roundRect(-140, -122, 280, 244, 40);
    c.clip();
    const phase = t * 1.8;
    c.fillStyle = '#101f52';
    c.fillRect(-150, -125, 300, 250);
    for (let i = 0; i < 28; i++) {
      c.fillStyle = '#b3ebfd';
      c.fillRect(142 - mod(i * 31 + t * (17 + (i % 3) * 20), 285), noise(i) * 205 - 103, 3, 3);
    }
    for (let i = 0; i < 3; i++) {
      const px = 187 - mod(120 * i + t * 94, 370);
      piece('star', px, 62 * sin((187 - px) * 0.08 + i), 31, t * 0.6, 0.5);
    }
    piece('rocket', -68, 62 * sin(phase), 68, Math.PI / 4 - 0.4 * cos(phase), 0.5);
    c.fillStyle = '#09053550';
    for (let i = -125; i < 123; i += 6) c.fillRect(-150, i, 300, 2);
    c.restore();
    glow(c, -65, 498, 240, '#50ccff', 0.16 + 0.1 * wave(t * 1.8));
    glow(c, 98, 665, 24, '#69ffac', 0.85 * wave(5 * t));
  }
  function chapter(i: number) {
    const offset = mod(i, toyRoute.length);
    const beat = t * 4.4;
    switch (toyRoute[offset]) {
      case 'castle':
        hanging('sun', -635, 202, 244, 0.42);
        hanging('cloud', 576, 169, 315, 2.7);
        floor('village', -623, 524, 876);
        floor('castle', 0, 907, 896);
        floor('pine', 633, 455, 885);
        pin(514, 553, 203, 2);
        floor('cap', -377, 147, 926, -0.07);
        hop('imp', -58 + 162 * sin(0.46 * t), 921, 225, beat, 52);
        floor('flowers', 692, 265, 915, 0.035 * sin(t * 2));
        break;
      case 'garden':
        hanging('star', -319, 209, 147, 2);
        floor('hill', -420, 746, 873);
        floor('flowers', -556, 279, 913, 0.065 * sin(2 * t));
        pin(-120, 426, 314, 0);
        pin(162, 573, 221, 1);
        floor('pine', 505, 548, 890);
        hop('dino', 228, 925, 275, 2 * t, 32, true);
        floor('cap', -98, 123, 929, 0.11);
        break;
      case 'wood':
        hanging('cloud', -489, 144, 290, 3);
        floor('pine', -540, 514, 877);
        floor('tree', 75, 879, 902);
        piece('duck', 99, 571, 100, 0.12 * sin(2 * t), 1);
        glow(c, 13, 485, 60, '#ffbc52', 0.42 + 0.26 * sin(t * 0.75));
        floor('flowers', 528, 395, 909, 0.074 * sin(1.43 * t));
        floor('cap', -531, 222, 915, -0.16);
        floor('cat', -301, 206, 921, 0.013 * sin(t * 2));
        break;
      case 'clockwork':
        floor('hill', -579, 442, 876);
        machine();
        break;
      case 'station':
        hanging('cloud', 300, 164, 253, 4);
        floor('pine', -536, 470, 879);
        floor('pine', 573, 542, 878, 0, true);
        floor('station', 0, 856);
        steam(-236, 409, 0.26);
        steam(297, 429, 0.31);
        floor('alarm', -535, 210, 914, 0.04 * sin(54 * t) * wave(t) ** 14);
        break;
      case 'mixtape':
        hanging('star', -536, 154, 147, 0.66);
        floor('lunch', -501, 553, 877);
        floor('tapes', 560, 442, 874);
        floor('radio', -2, 871, 916);
        for (const dir of [-1, 1]) {
          for (let k = 0; k < 3; k++) {
            const p = mod(t * 0.83 + k / 3, 1);
            c.strokeStyle = 'rgba(255,225,133,' + 0.39 * (1 - p) + ')';
            c.lineWidth = 4;
            c.beginPath();
            c.arc(279 * dir, 733, 44 + p * 71, 0, tau);
            c.stroke();
          }
          for (const x of [-28, 28]) piece('button', dir * 77 + x, 727, 21, t * 3, 0.5);
        }
        glow(c, -175, 570, 41, '#ff5524', wave(beat));
        for (let j = 0; j < 13; j++) {
          const light = clamp((7 + 5 * sin(beat) + sin(t * 11) - j) * 0.8);
          c.fillStyle = j > 9 ? '#ff6654' : '#ffd477';
          c.globalAlpha = 0.16 + 0.84 * light;
          c.fillRect(-126 + 9 * j, 541, 6, 9);
        }
        c.globalAlpha = 1;
        break;
      case 'arcade':
        hanging('saturn', 494, 198, 280, 3);
        floor('pencils', -567, 218, 887);
        crt();
        floor('bricks', -453, 183, 936, -0.05);
        hop('robot', 503, 919, 254, 2.53 * t, 19, true);
        glow(
          c,
          499,
          633 - 19 * Math.max(0, sin(2.53 * t)) ** 1.5,
          39,
          '#ff6243',
          0.7 * wave(t * 2.53),
        );
        break;
      case 'launch':
        floor('lunch', -447, 584);
        // A wind-up double planetarium made from a record spindle and a gear.
        rod(c, 168, 866, 168, 485, 35, '#95542b');
        wheel(168, 485, 181, t * 0.48);
        for (let j = 0; j < 4; j++) {
          const a = (j * Math.PI) / 2 + t * 0.48;
          const x = 168 + 302 * cos(a),
            y = 485 + 302 * sin(a);
          rod(c, 168, 485, x, y, 12, '#c28642');
          piece(
            (['rocket', 'star', 'saturn', 'ball'] as const)[j],
            x,
            y,
            152,
            a + (j === 0 ? Math.PI * 0.75 : 0),
            0.5,
          );
        }
        piece('button', 168, 485, 83, t * 0.48, 0.5);
        floor('hill', 141, 390, 905);
        // Each passing arm taps the drumstick, sending a wave up the fairy lights.
        const beatPhase = mod(t * 0.48 + 0.09, Math.PI / 2);
        const tap = Math.exp(-beatPhase * 5) * sin(beatPhase * 15);
        floor('drum', 609, 210, 921, 0.025 * tap);
        rod(c, 497, 876, 497, 541, 12, '#724122');
        rod(c, 495, 541, 601, 688 + 29 * tap, 13, '#e4af68');
        oval(c, 601, 688 + 29 * tap, 23, 22, '#af3022');
        for (let lamp = 0; lamp < 6; lamp++) {
          const y = 494 - 61 * lamp,
            light = clamp(1 - Math.abs(beatPhase - 0.19 - lamp * 0.13) * 5);
          rod(c, 617, y, 617, lamp === 5 ? -2 : y - 61, 4, '#583526');
          oval(c, 617, y, 11, 13, light > 0.23 ? '#fff4ad' : '#ba6647');
          glow(c, 617, y, 65, '#ffca63', light);
        }
        break;
      case 'observatory':
        hanging('saturn', -497, 198, 336, 0.6);
        hanging('star', 501, 126, 125, 2);
        floor('hill', -549, 613, 875);
        floor('pine', 555, 539, 880);
        floor('dome', -15, 896);
        for (let j = 0; j < 8; j++) {
          const a = t * 0.75 + (j * tau) / 8;
          glow(c, 340 + 152 * cos(a), 340 + 82 * sin(a), 21, '#ffda5e', wave(a) * 0.9);
        }
        floor('flowers', -518, 295, 911, 0.05 * sin(2 * t));
        break;
      case 'clouds':
        hanging('cloud', -300, 189, 354, 3);
        hanging('cloud', 488, 311, 288, 1);
        floor('pine', -592, 491, 871);
        floor('hill', 510, 630, 869);
        pin(353, 491, 227, 2);
        // The wind-up whale rides on a set of eccentric axles.
        floor('whale', -10 + 58 * sin(t * 0.66), 567, 911, 0.023 * sin(beat));
        for (let j = 0; j < 6; j++) {
          const p = mod(t * 0.46 + j / 6, 1);
          c.save();
          c.globalAlpha = sin(p * Math.PI);
          piece(
            'ball',
            121 + 58 * sin(t * 0.66) + p * 135 * sin(j * 13),
            539 - 243 * p,
            21 + 23 * p,
            p * 4,
            0.5,
          );
          c.restore();
        }
        break;
      case 'theatre':
        hanging('star', -592, 262, 181, 0.35);
        hanging('star', 532, 168, 128, 2);
        floor('pine', -589, 454, 881);
        floor('pine', 594, 391, 880);
        floor('theater', 0, 991, 902);
        // A string duet. The strings turn about separate thumbtacks.
        for (const dir of [-1, 1]) {
          const x = dir * (129 + 32 * cos(t * 1.74)),
            bounce = wave(beat + dir * 1.57);
          const y = 840 - 88 * bounce;
          rod(c, 158 * dir, 423, x, y - 136, 2, '#eec695');
          piece(dir < 0 ? 'imp' : 'dino', x, y, 177, dir * 0.2 * cos(beat), 1, dir > 0);
        }
        glow(c, 0, 288, 130, '#ffc94d', wave(beat * 0.5) * 0.82);
        floor('cap', 472, 171, 913, 0.18);
        break;
      case 'parade':
        floor('tree', -502, 509, 864);
        floor('hill', 457, 688, 871);
        hanging('cloud', 295, 170, 297, 0.3);
        // A bicycle wheel with free-hanging button gondolas.
        rod(c, 0, 495, -158, 886, 32, '#77442c');
        rod(c, 0, 495, 158, 886, 32, '#77442c');
        c.strokeStyle = '#834328';
        c.lineWidth = 28;
        c.beginPath();
        c.arc(0, 495, 274, 0, tau);
        c.stroke();
        c.strokeStyle = '#e7a851';
        c.lineWidth = 11;
        c.stroke();
        for (let j = 0; j < 8; j++) {
          const a = t * 0.33 + (j * tau) / 8,
            x = 274 * cos(a),
            y = 495 + 274 * sin(a);
          rod(c, 0, 495, x, y, 11, '#ca8143');
          const dx = 9 * sin(t * 2 + j);
          rod(c, x, y, x + dx, y + 55, 6, '#52261c');
          piece(j % 2 ? 'star' : 'button', x + dx, y + 63, 85, -dx / 60, 0.5);
        }
        wheel(0, 495, 93, t * 0.33);
        floor('flowers', -373, 291, 912, 0.04 * sin(t));
        floor('yarn', 396, 229, 922);
        break;
    }
  }

  // The back row travels more slowly and disappears behind the shelf lip.
  for (let i = Math.floor((scroll * 0.61) / 820) - 1; i <= (scroll * 0.61 + w) / 820 + 1; i++) {
    const x = i * 820 - scroll * 0.61;
    piece(i % 3 === 0 ? 'pine' : 'hill', x, 964, 541 + noise(i) * 194, 0, 1, i % 2 === 0);
  }
  const shelf = art.get('toy-shelf.webp');
  for (let i = Math.floor(scroll / 736); i <= (scroll + w) / 736; i++) {
    const x = 736 * i - scroll;
    if (shelf) {
      c.save();
      c.translate(x + (i % 2 ? 736 : 0), 855);
      if (i % 2) c.scale(-1, 1);
      c.drawImage(shelf, 0, 0, 737, 246);
      c.restore();
    } else {
      c.fillStyle = '#874d2d';
      c.fillRect(x, 855, 737, 233);
    }
  }
  const varnish = c.createLinearGradient(0, 855, 0, 1080);
  varnish.addColorStop(0, '#200d13a6');
  varnish.addColorStop(0.51, '#38111500');
  varnish.addColorStop(1, '#1c0e19b4');
  c.fillStyle = varnish;
  c.fillRect(0, 855, w, 225);
  // Center on the castle at launch, including in portrait.
  const left = scroll - w / 2;
  for (let i = Math.floor((left - 940) / span); i <= (left + w + 940) / span; i++) {
    c.save();
    c.translate(i * span - left, 0);
    chapter(i);
    c.restore();
  }
  // Visitors cross chapter boundaries. Launch entirely outside the viewport.
  const flight = mod(t + 7, 53);
  const px = -360 + flight * 164;
  if (px < w + 275) {
    const y = 211 + 63 * sin(flight * 0.72);
    c.save();
    c.translate(px, y);
    c.rotate(0.13 * cos(flight * 0.72));
    piece('plane', 0, 0, 254, 0, 0.5);
    oval(c, 110, 22, 8, 58 * Math.abs(cos(t * 19)) + 3, '#ffdd9c95');
    c.restore();
  }
  const bx = w + 300 - mod(t + 78, 106) * 92;
  if (bx > -200 && bx < w + 200)
    piece('balloon', bx, 250 + 42 * sin(t * 0.85), 223, 0.07 * sin(t * 1.7), 0.5);

  const train = mod(t + 6, 43);
  const tx = train * 236 - 850;
  if (tx < w + 1250) {
    for (let j = 1; j <= 3; j++) {
      const x = tx - j * 270;
      rod(c, x, 927, x + 265, 927, 8, '#633323');
      piece(
        (['frog', 'bunny', 'fuzz'] as const)[j - 1],
        x - 21,
        867 + 5 * sin(t * 6 + j),
        126,
        0.06 * sin(t * 4 + j),
      );
      floor('wagon', x, 274, 953);
      for (const dx of [-90, 33]) piece('button', x + dx, 924, 41, tx / 22, 0.5);
    }
    floor('engine', tx, 308, 954);
    steam(tx + 73, 752, 0.61);
    for (const dx of [-89, -13, 57]) piece('button', tx + dx, 916, 54, tx / 37, 0.5);
    glow(c, tx + 121, 829, 63, '#ffda6e', 0.48 + 0.14 * sin(t * 8));
  }
  // A few pieces close to the lens move faster than the shelf.
  for (let i = Math.floor((scroll * 1.24) / 1103) - 1; i < (scroll * 1.24 + w) / 1103 + 1; i++) {
    const x = i * 1103 - scroll * 1.24;
    const id = (['yarn', 'racer', 'block', 'cap', 'bricks', 'ball', 'pencils'] as const)[mod(i, 7)];
    piece(id, x, 1125, 133 + noise(i) * 45, 0.1 * sin(i * 22));
  }
  for (let i = 0; i < 61; i++) {
    const x = mod(noise(i) * w - t * (6 + noise(6 * i) * 29), w);
    const y = mod(942 * noise(i + 40) - t * (1 + noise(i) * 6), 942);
    c.globalAlpha = wave(i + t * 0.86) * 0.79;
    oval(c, x, y, 1 + (i % 3), 1 + (i % 3), '#ffe9af');
  }
  c.globalAlpha = 1;
  const edge = c.createRadialGradient(w / 2, 528, 130, w / 2, 528, Math.hypot(w / 2, 540));
  edge.addColorStop(0.39, '#180c1500');
  edge.addColorStop(1, '#1108198c');
  c.fillStyle = edge;
  c.fillRect(0, 0, w, 1080);
  c.restore();
}
