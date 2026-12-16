import type { Journey } from './journey';

// One roll per location per lap. Never depend on visibility or the Find clock.
const places = {
  downtown: ['case', 'balloon'],
  neighborhood: ['balloon', 'herb'],
  beacon: ['bottle', 'crate'],
  valley: ['herb', 'sled'],
  highway: ['crate', 'case'],
  cruise: ['bottle', 'balloon'],
  holiday: ['sled', 'case'],
} as const;
type Kind = (typeof places)[keyof typeof places][number];
export function streetSecret(
  zone: string,
  index: number,
  seed: number,
  approach: boolean,
  holiday: string | null,
) {
  if (!Object.hasOwn(places, zone)) return null;
  const n = index * 2 + Number(approach);
  const roll = Math.abs(Math.sin(73.41 * n + seed * 19.17 + 43) * 19373) % 1;
  if (roll > 0.48) return null;
  let kind: Kind = places[zone as keyof typeof places][Number(approach)];
  if (zone === 'holiday' && !approach)
    kind =
      holiday === 'halloween'
        ? 'balloon'
        : holiday === 'thanksgiving'
          ? 'herb'
          : holiday === 'fireworks'
            ? 'bottle'
            : 'sled';
  if (kind === 'sled' && holiday !== 'christmas') kind = 'crate';
  // Clear the pole bases and the district seams on either side of each stop.
  return {
    kind,
    offset: (approach ? 4320 + 720 : 720 + 360 * (Math.abs(index * 7 + 3) % 8)) + 284,
  };
}
export function drawSecret(j: Journey, kind: Kind, x: number, t: number) {
  const c = j.c,
    dark = '#20182b',
    gold = '#f1bf71';
  c.save();
  c.translate(x, 960);
  c.lineCap = 'round';
  c.lineJoin = 'round';
  j.oval(2, 0, kind === 'bottle' ? 13 : 28, 3, '#190e2566');
  switch (kind) {
    case 'balloon': {
      // A red balloon tethered to a folded newspaper boat.
      const sway = 9 * Math.sin(t * 0.89 + x * 0.002),
        y = -96 + 3 * Math.sin(t * 1.3);
      c.beginPath();
      c.moveTo(0, -9);
      c.quadraticCurveTo(-sway, -52, sway, y + 20);
      c.strokeStyle = '#ead8c2bb';
      c.lineWidth = 1;
      c.stroke();
      j.path('#a42836', 0, sway, y + 15, sway - 3, y + 22, sway + 3, y + 22);
      const ruby = c.createRadialGradient(sway - 6, y - 9, 1, sway, y, 20);
      ruby.addColorStop(0, '#ffaca0');
      ruby.addColorStop(0.42, '#ef263a');
      ruby.addColorStop(1, '#6c082a');
      j.oval(sway, y, 15, 18, ruby);
      j.oval(sway - 6, y - 9, 2, 4, '#fff6e5b0');
      j.path('#f7dfbb', 0, -23, -12, -9, 0, 12, 0, 24, -12, 11, -9, 0, -20, -11, -9);
      j.path('#ac8780', 0, -23, -12, 1, -6, 12, 0, -6, -3);
      j.path('#86696b', 1, -10, -9, 1, -6, 23, -12);
      break;
    }
    case 'case': {
      // Light spilling from a cracked leather briefcase.
      j.box(-27, -18, 54, 18, dark);
      j.box(-25, -16, 50, 14, j.wash(-16, 0, '#784032', '#301e29'));
      j.path(dark, 0, -27, -17, -25, -31, 26, -26, 27, -17);
      j.path('#976146', 1, -25, -29, 24, -25);
      j.box(-25, -19, 50, 2, '#fff6a8');
      for (const a of [-19, 16]) j.box(a, -20, 4, 7, gold);
      j.path(gold, 2, -6, -11, -6, -8, 6, -8, 6, -11);
      j.glow(0, -20, 35, '#ffb12096');
      break;
    }
    case 'crate': {
      // Warehouse serial and the red pry bar left by the loading crew.
      j.box(-26, -45, 52, 45, dark);
      j.box(-24, -43, 48, 41, j.wash(-43, 0, '#b47946', '#72503e'));
      for (let y = -38; y < -4; y += 8) j.box(-23, y, 46, 1, '#482b30');
      for (const a of [-22, 17]) {
        j.box(a, -43, 5, 41, '#433340');
        j.box(a + 1, -42, 1, 39, '#998074');
      }
      j.box(-17, -29, 34, 12, '#ceab74');
      j.label('9906753', 0, -20, 8, 32, dark);
      for (const [width, color] of [
        [5, dark],
        [3, '#c34232'],
      ] as const)
        j.path(color, width, 32, -1, 12, -50, 6, -52, 3, -47);
      j.path('#c7b39c', 2, 30, -5, 32, -1);
      break;
    }
    case 'herb': {
      // Survival-game herb trio at the garden gate.
      for (const [a, hue] of [
        [-19, '#bc3843'],
        [18, '#588aca'],
        [0, '#6ba455'],
      ] as const) {
        c.save();
        c.translate(a, a ? -4 : 0);
        for (let i = -2; i <= 2; i++) {
          c.save();
          c.translate(0, -16);
          c.rotate(i * 0.45);
          const len = (a ? 20 : 29) - Math.abs(i) * 3;
          j.oval(0, -len / 2, 4, len / 2, j.wash(-len, 0, hue, '#20302a'));
          j.path('#ffecab70', 0.8, 0, -len + 2, 0, 0);
          c.restore();
        }
        j.path('#883e2e', 0, -10, -14, -7, 0, 7, 0, 10, -14);
        j.box(-11, -16, 22, 5, '#d48455');
        j.box(-8, -10, 16, 2, '#522c31');
        c.restore();
      }
      break;
    }
    case 'sled': {
      for (const a of [-24, 0, 24]) j.path('#852431', 3, a, -4, a, -13);
      j.path('#a02139', 4, -34, -3, 32, -3, 42, -12, 39, -18);
      j.path('#ffb59b', 1, -34, -4, 32, -4, 41, -12);
      j.box(-36, -20, 72, 9, '#963226');
      j.box(-36, -21, 72, 2, gold);
      j.label('ROSEBUD', 0, -12, 8, 57, '#fff1b7');
      break;
    }
    case 'bottle': {
      // A ship in sea glass washed ashore.
      j.box(-7, -48, 14, 15, '#4c918e');
      j.box(-6, -53, 12, 7, '#c48b52');
      j.oval(0, -23, 16, 20, '#387876');
      j.box(-14, -25, 28, 24, j.wash(-25, 0, '#539b8e', '#193a49'));
      j.path('#5b3029', 0, -11, -14, 11, -14, 6, -9, -6, -9);
      j.path('#fff0bc', 0, -1, -32, -1, -16, -10, -16);
      j.path('#eec087', 0, 1, -29, 1, -16, 10, -16);
      j.path('#d9fffb', 1.5, -11, -19, -11, -30, -6, -38);
      j.box(-8, -46, 16, 3, '#a6dcbe');
      break;
    }
  }
  c.restore();
}
