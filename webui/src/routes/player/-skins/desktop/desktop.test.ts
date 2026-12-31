import { describe, expect, it } from 'vitest';

import { BLACK, coloursOf, fromImage, glass, paint, SCREEN, toImage, WHITE } from './colours';
import { Maze } from './maze';
import { Pipes } from './pipes';
import { showOf, SHOWS } from './shows';
import { OldSound } from './sound';
import { clockWords, litBars } from './text';

/** a slope from black to red one way and to blue the other */
const slope = (side = 64) =>
  Uint32Array.from({ length: side * side }, (_, i) => {
    const across = Math.floor(((i % side) * 255) / (side - 1));
    return (across << 16) | Math.floor((Math.floor(i / side) * 255) / (side - 1));
  });
const painted = (colours: Parameters<typeof paint>[0], px = slope()) => {
  paint(colours, px, 64);
  return px;
};
const kinds = (px: Uint32Array) => new Set(px);

describe('few colours', () => {
  it('a picture only has the colours it was given', () => {
    const sixteen = kinds(painted('16'));
    expect([...sixteen].every((c) => SCREEN.includes(c))).toBe(true);
    expect(sixteen.size).toBeGreaterThan(4);
    expect(kinds(painted('2'))).toEqual(new Set([BLACK, WHITE]));
    const many = kinds(painted('256'));
    expect([...many].every((c) => [16, 8, 0].every((s) => ((c >> s) & 255) % 51 === 0))).toBe(true);
    expect(many.size).toBeGreaterThan(sixteen.size);
    expect(painted('all')).toEqual(slope());
  });

  it('half grey is every other dot', () => {
    const grey = painted('2', new Uint32Array(64 * 64).fill(0x808080));
    const white = grey.filter((c) => c === WHITE).length;
    expect(white).toBeGreaterThan(1700);
    expect(white).toBeLessThan(2400);
  });

  it("a dark cover isn't one black square, and none at all is no crash", () => {
    const dark = painted(
      '2',
      Uint32Array.from({ length: 64 * 64 }, (_, i) => (i % 64) << 8),
    );
    expect(dark.filter((c) => c === WHITE).length).toBeGreaterThan(1000);
    for (const c of ['2', '16', '256', 'all'] as const) paint(c, new Uint32Array(0), 1);
    expect(coloursOf('something newer')).toBe('256');
    expect(coloursOf('2')).toBe('2');
    expect(showOf(null).key).toBe('lamps');
    expect(showOf('pipes').key).toBe('pipes');
  });

  it('a glass has its own two, and a canvas gives back what it got', () => {
    const px = slope();
    glass(px, 64, 0x102010, 0x40ff60);
    expect(kinds(px)).toEqual(new Set([0x102010, 0x40ff60]));
    const out = new Uint8ClampedArray(64 * 64 * 4);
    toImage(slope(), out);
    expect(fromImage(out)).toEqual(slope());
    expect(out[3]).toBe(255);
  });
});

const loud = (sound: OldSound, t: number) => {
  for (let i = 0; i < sound.bands.length; i++)
    sound.bands[i] = 0.5 + 0.5 * Math.sin(t * 6 + i * 0.4);
  for (let i = 0; i < sound.wave.length; i++) sound.wave[i] = Math.sin(t * 40 + i * 0.2) * 0.8;
};

describe('the monitor', () => {
  it.each(SHOWS.map((s) => s.key))('%s moves with the music, in any size', (key) => {
    const cover = { w: 16, h: 16, px: Uint32Array.from({ length: 256 }, (_, i) => i) };
    for (const [w, h] of [
      [32, 32],
      [200, 140],
      [140, 300],
      [420, 60],
      [60, 420],
    ]) {
      const screen = showOf(key).make(w, h);
      const sound = new OldSound(48, 128);
      const seen = new Set<string>();
      for (let i = 0; i < 120; i++) {
        // the covers come later than the first picture
        if (i === 40) screen.pictures = [cover];
        loud(sound, i / 30);
        sound.step(true, 1 / 30);
        screen.step(sound, 1 / 30);
        if (i % 20 === 0) seen.add(screen.px.join());
      }
      expect(seen.size, `${key} at ${w} x ${h} stood still`).toBeGreaterThan(3);
      expect(screen.px.every((c) => c <= 0xffffff)).toBe(true);
    }
  });

  it.each(['lamps', 'scope'])('in silence the %s come to rest', (key) => {
    const screen = showOf(key).make(120, 80);
    const sound = new OldSound(48, 128);
    const run = (live: boolean, times: number) => {
      for (let i = 0; i < times; i++) {
        loud(sound, i / 30);
        sound.step(live, 1 / 30);
        screen.step(sound, 1 / 30);
      }
      return screen.px.slice();
    };
    const noisy = run(true, 60);
    const quiet = run(false, 90);
    expect(noisy).not.toEqual(quiet);
    expect(run(false, 30)).toEqual(quiet);
  });

  it('pipes fill the glass, go and come back', () => {
    const pipes = new Pipes(160, 120);
    const sound = new OldSound(48, 128);
    const lit: number[] = [];
    for (let i = 0; i < 6000; i++) {
      loud(sound, i / 30);
      sound.step(true, 1 / 30);
      pipes.step(sound, 1 / 30);
      let n = 0;
      for (const c of pipes.px) if (c) n++;
      lit.push(n);
    }
    const most = Math.max(...lit);
    expect(most).toBeGreaterThan((160 * 120) / 6);
    const full = lit.indexOf(most);
    const gone = lit.findIndex((n, i) => i > full && n < most / 20);
    expect(gone).toBeGreaterThan(full);
    expect(Math.max(...lit.slice(gone))).toBeGreaterThan(most / 3);
  });

  it('the walk through the maze never goes through a wall, and gets around', () => {
    for (let seed = 1; seed <= 12; seed++) {
      const maze = new Maze(32, 32, seed);
      const sound = new OldSound(48, 128);
      const been = new Set<string>();
      let walls = 0;
      for (let i = 0; i < 3000; i++) {
        loud(sound, i / 30);
        sound.step(true, 1 / 30);
        maze.step(sound, 1 / 30);
        if (maze.walls[Math.floor(maze.y)][Math.floor(maze.x)]) walls++;
        been.add(`${Math.floor(maze.x)} ${Math.floor(maze.y)}`);
      }
      expect(walls, `seed ${seed}`).toBe(0);
      expect(been.size, `seed ${seed}`).toBeGreaterThan(25);
    }
  });

  it('a beat is one picture, and a steady hum has none', () => {
    const s = new OldSound(48, 128);
    let beats = 0;
    for (let i = 0; i < 120; i++) {
      // a drum twice a second
      s.bands.fill(i % 15 < 2 ? 0.9 : 0.2);
      s.step(true, 1 / 30);
      if (s.beat) beats++;
    }
    expect([7, 8]).toContain(beats);
    beats = 0;
    for (let i = 0; i < 240; i++) {
      s.bands.fill(0.5);
      s.step(true, 1 / 30);
      if (i > 30 && s.beat) beats++;
    }
    expect(beats).toBe(0);
    s.bands.fill(1);
    s.step(false, 1 / 30);
    expect(s.beat).toBe(false);
    expect(s.bass).toBe(0);
  });
});

describe('the display', () => {
  it('the clocks', () => {
    expect(clockWords(0)).toBe('0:00');
    expect(clockWords(107.999)).toBe('1:47');
    expect(clockWords(3727)).toBe('1:02:07');
    expect(clockWords(-1)).toBe('-:--');
    expect(clockWords(Number.NaN)).toBe('-:--');
    // seven bars: all different, and 8 is all of them
    const digits = '0123456789'.split('').map((c) => litBars(c).split('').toSorted().join(''));
    expect(new Set(digits).size).toBe(10);
    expect(digits[8]).toBe('ABCDEFG');
    expect(digits[1]).toBe('BC');
    expect(litBars('-')).toBe('G');
    expect(litBars(' ')).toBe('');
  });
});
