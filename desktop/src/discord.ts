// the song on the Discord profile of this computer. soulsync says what's
// playing over a link of its own (it knows about private sessions), this only
// hands it on. core/playback/discord_helper.py does the same without the app.
import { type Socket, connect } from 'node:net';
import { join } from 'node:path';

export interface Song {
  title?: string;
  artist?: string;
  album?: string;
  cover?: string;
  position?: number;
  duration?: number;
}

const HANDSHAKE = 0;
const FRAME = 1;
const CLOSE = 2;
const PING = 3;
const PONG = 4;
const FRAME_MAX = 1 << 20;
/** discord takes a change every four seconds or so */
const GAP = 4000;
const RETRY = 15_000;

export function places(platform = process.platform, env = process.env): string[] {
  const numbers = Array.from({ length: 10 }, (_, i) => i);
  if (platform === 'win32') return numbers.map((i) => `\\\\?\\pipe\\discord-ipc-${i}`);
  const roots = [...new Set([env.XDG_RUNTIME_DIR, env.TMPDIR, env.TMP, env.TEMP, '/tmp'].filter(Boolean))] as string[];
  // flatpak and snap keep theirs one folder down
  return roots.flatMap((root) =>
    ['', 'app/com.discordapp.Discord', 'snap.discord'].flatMap((sub) => numbers.map((i) => join(root, sub, `discord-ipc-${i}`))),
  );
}

export function frame(op: number, body: Buffer | object): Buffer {
  const raw = Buffer.isBuffer(body) ? body : Buffer.from(JSON.stringify(body));
  const head = Buffer.alloc(8);
  head.writeUInt32LE(op, 0);
  head.writeUInt32LE(raw.length, 4);
  return Buffer.concat([head, raw]);
}

/** discord takes 2 to 128 letters: there are songs called U and 7 */
function words(text: string): string {
  const one = text.split(/\s+/).filter(Boolean).join(' ');
  if (one.length === 1) return `"${one}"`;
  return one.length <= 128 ? one : `${one.slice(0, 127).trimEnd()}…`;
}

export function activity(song: Song, now: number): object {
  const start = Math.floor(now / 1000 - (song.position ?? 0));
  return {
    type: 2,
    status_display_type: 2,
    details: words(song.title ?? ''),
    instance: false,
    ...(song.artist ? { state: words(song.artist) } : {}),
    timestamps: { start, ...(song.duration ? { end: Math.floor(start + song.duration) } : {}) },
    ...(song.cover
      ? { assets: { large_image: song.cover, ...(song.album ? { large_text: words(song.album) } : {}) } }
      : {}),
  };
}

export class Discord {
  private line: Socket | null = null;
  private rest = Buffer.alloc(0);
  private ready = false;
  private count = 0;

  constructor(
    private readonly appId: string,
    private readonly where = places,
  ) {}

  private open(path: string): Promise<boolean> {
    return new Promise((say) => {
      const line = connect(path);
      const end = (ok: boolean) => {
        clearTimeout(timer);
        if (!ok) line.destroy();
        say(ok);
      };
      const timer = setTimeout(() => end(false), 3000);
      line.on('error', () => {
        end(false);
        this.close(line);
      });
      line.on('close', () => this.close(line));
      line.on('connect', () => {
        this.line = line;
        this.rest = Buffer.alloc(0);
        line.write(frame(HANDSHAKE, { v: 1, client_id: this.appId }));
      });
      line.on('data', (data) => {
        this.rest = Buffer.concat([this.rest, data]);
        while (this.rest.length >= 8) {
          const [op, size] = [this.rest.readUInt32LE(0), this.rest.readUInt32LE(4)];
          if (size > FRAME_MAX) return end(false);
          if (this.rest.length < 8 + size) return;
          const body = this.rest.subarray(8, 8 + size);
          this.rest = this.rest.subarray(8 + size);
          if (op === PING) line.write(frame(PONG, body));
          else if (op === CLOSE) return end(false);
          else if (!this.ready) {
            this.ready = true;
            end(true);
          }
        }
      });
    });
  }

  private close(line: Socket) {
    if (this.line !== line) return;
    this.line = null;
    this.ready = false;
  }

  async show(what: object | null): Promise<boolean> {
    if (!this.line || !this.ready) {
      let found = false;
      for (const path of this.where()) if ((found = await this.open(path))) break;
      if (!found) return false;
    }
    this.line?.write(
      frame(FRAME, { cmd: 'SET_ACTIVITY', nonce: `${process.pid}-${++this.count}`, args: { pid: process.pid, activity: what } }),
    );
    return true;
  }

  end() {
    this.line?.end();
    this.line = null;
    this.ready = false;
  }
}

/** keeps the profile in step with the song, no more often than discord takes it */
export class Status {
  private shown: { which: string; start: number } | null = null;
  private sent = 0;
  private again = 0;
  /** discord answered the last time */
  there = false;

  constructor(private readonly discord: Pick<Discord, 'show' | 'end'>) {}

  async tick(song: Song | null, now = Date.now()) {
    if (now - this.sent < GAP || now < this.again) return;
    const which = song?.title ? JSON.stringify([song.title, song.artist, song.album, song.cover, song.duration]) : null;
    const start = now - (song?.position ?? 0) * 1000;
    if (which === null ? !this.shown : this.shown?.which === which && Math.abs(start - this.shown.start) < 3000) return;
    this.sent = now;
    this.there = await this.discord.show(which && song ? activity(song, now) : null).catch(() => false);
    if (this.there) this.shown = which === null ? null : { which, start };
    else {
      this.shown = null;
      this.again = now + RETRY;
    }
  }

  async clear() {
    if (this.shown) await this.discord.show(null).catch(() => false);
    this.shown = null;
    this.sent = 0;
    this.discord.end();
  }
}
