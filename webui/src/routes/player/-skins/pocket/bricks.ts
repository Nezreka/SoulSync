/** the game these players came with: the wheel moves the bat, and the bricks
 *  light up on the beat. the same one as the app's Bricks.kt */

import type { OldSound } from '../desktop/sound';

import { BLACK, dim, WHITE } from '../desktop/colours';
import { dice, OldScreen } from '../desktop/screen';

const LIVES = 3;
const ROWS = 5;
const ACROSS = 8;

export class Bricks extends OldScreen {
  state: 'ready' | 'playing' | 'over' = 'ready';
  score = 0;
  lives = LIVES;
  level = 1;
  /** what the ball touched since it was asked last: a tick for the thumb */
  hits = 0;
  bat: number;
  x = 0;
  y = 0;
  private dx = 0;
  private dy = 0;
  private glow = 0;
  private readonly r;
  private readonly wall = Array.from({ length: ROWS * ACROSS }, () => true);
  private readonly brickW: number;
  private readonly brickH: number;
  private readonly top: number;
  private readonly batW: number;
  private readonly batY: number;
  private readonly size: number;

  constructor(w: number, h: number, seed = Date.now()) {
    super(w, h);
    this.r = dice(seed);
    this.brickW = w / ACROSS;
    this.brickH = Math.max(3, (h * 0.34) / ROWS);
    this.top = h * 0.1;
    this.batW = w * 0.2;
    this.batY = h - 6;
    this.size = Math.min(4, Math.max(1.5, w / 60));
    this.bat = w / 2;
  }

  private serve() {
    this.state = 'ready';
    this.dx = 0;
    this.dy = 0;
  }

  turn(steps: number) {
    const to = this.bat + steps * this.w * 0.045;
    this.bat = Math.min(this.w - this.batW / 2, Math.max(this.batW / 2, to));
  }

  /** serves the ball, and starts over once it's all gone */
  press() {
    if (this.state === 'playing') return;
    if (this.state === 'over') {
      this.score = 0;
      this.lives = LIVES;
      this.level = 1;
      this.wall.fill(true);
      this.serve();
      return;
    }
    const pace = this.h * (0.62 + 0.07 * Math.min(8, this.level - 1));
    this.dx = pace * (0.35 + this.r.next() * 0.3) * (this.r.next() < 0.5 ? 1 : -1);
    this.dy = -pace;
    this.state = 'playing';
  }

  step(sound: OldSound, dt: number) {
    this.glow = sound.beat ? 1 : Math.max(0, this.glow - dt * 3.5);
    if (this.state === 'playing') {
      // small steps, or it goes through a brick
      let left = Math.min(0.1, dt);
      const one = (this.size * 0.8) / Math.hypot(this.dx, this.dy);
      while (left > 0 && this.state === 'playing') {
        this.go(Math.min(left, one));
        left -= one;
      }
    }
    if (this.state !== 'playing') {
      this.x = this.bat;
      this.y = this.batY - this.size - 2;
    }
    this.draw();
  }

  private go(dt: number) {
    const { w, h, size, batY, batW, bat, brickW, brickH, top, wall } = this;
    this.x += this.dx * dt;
    this.y += this.dy * dt;
    const { x, y } = this;
    if ((x < size && this.dx < 0) || (x > w - size && this.dx > 0)) {
      this.dx = -this.dx;
      this.hits++;
    }
    if (y < size && this.dy < 0) {
      this.dy = -this.dy;
      this.hits++;
    }
    if (this.dy > 0 && y + size >= batY && y < batY + 4 && Math.abs(x - bat) <= batW / 2 + size) {
      // where it lands on the bat is where it goes, nearly: the same way twice and the last brick never falls
      const pace = Math.hypot(this.dx, this.dy);
      const off = (x - bat) / (batW / 2) + (this.r.next() - 0.5) * 0.3;
      this.dx = pace * Math.min(1, Math.max(-1, off)) * 0.8;
      this.dy = -Math.sqrt(pace * pace - this.dx * this.dx);
      this.hits++;
    }
    if (y > h + size * 2) {
      this.lives--;
      if (this.lives <= 0) this.state = 'over';
      else this.serve();
      return;
    }
    const row = Math.floor((y - top) / brickH);
    const col = Math.floor(x / brickW);
    const at = row * ACROSS + col;
    if (row < 0 || row >= ROWS || col < 0 || col >= ACROSS || !wall[at]) return;
    wall[at] = false;
    this.score += (ROWS - row) * 10;
    this.hits++;
    // from the side or from above and below: whichever edge is nearer
    const inX = Math.min(x - col * brickW, (col + 1) * brickW - x);
    const inY = Math.min(y - top - row * brickH, top + (row + 1) * brickH - y);
    if (inX < inY) this.dx = -this.dx;
    else this.dy = -this.dy;
    if (wall.some(Boolean)) return;
    this.level++;
    wall.fill(true);
    this.serve();
  }

  private draw() {
    const { size, brickW, brickH, top, batW, colours } = this;
    const at = Math.trunc;
    this.px.fill(BLACK);
    for (let row = 0; row < ROWS; row++)
      for (let col = 0; col < ACROSS; col++) {
        if (!this.wall[row * ACROSS + col]) continue;
        const x = at(col * brickW) + 1;
        const wide = at((col + 1) * brickW) - x - 1;
        const c = dim(colours[row % colours.length], 0.72 + this.glow * 0.28);
        this.box(x, at(top + row * brickH), wide, at(brickH) - 1, c);
      }
    this.box(at(this.bat - batW / 2), at(this.batY), at(batW), 3, WHITE);
    if (this.state !== 'over')
      this.box(at(this.x - size), at(this.y - size), at(size * 2), at(size * 2), WHITE);
  }
}
