import net from 'node:net';
import path from 'node:path';
import type { NowPlayingState } from './trayPlayer';

const DISCORD_OP_HANDSHAKE = 0;
const DISCORD_OP_FRAME = 1;

function encodeDiscordPacket(op: number, payload: Record<string, unknown>): Buffer {
  const data = Buffer.from(JSON.stringify(payload), 'utf-8');
  const header = Buffer.alloc(8);
  header.writeInt32LE(op, 0);
  header.writeInt32LE(data.length, 4);
  return Buffer.concat([header, data]);
}

function discordIpcPath(slot: number): string {
  if (process.platform === 'win32') {
    return `\\\\?\\pipe\\discord-ipc-${slot}`;
  }
  const runtimeDir = process.env.XDG_RUNTIME_DIR || process.env.TMPDIR || '/tmp';
  return path.join(runtimeDir, `discord-ipc-${slot}`);
}

/**
 * Lightweight native Discord Rich Presence bridge speaking Discord's local IPC
 * socket directly from Electron (no separate helper daemon required).
 */
export class NativeDiscordPresence {
  private socket: net.Socket | null = null;
  private connected = false;
  private clientId: string;

  constructor(clientId = '1337000000000000000') {
    this.clientId = clientId;
  }

  connect(): void {
    if (this.connected || this.socket) return;
    const sock = net.createConnection(discordIpcPath(0), () => {
      this.connected = true;
      sock.write(encodeDiscordPacket(DISCORD_OP_HANDSHAKE, { v: 1, client_id: this.clientId }));
    });
    sock.on('error', () => {
      this.connected = false;
      this.socket = null;
    });
    sock.on('close', () => {
      this.connected = false;
      this.socket = null;
    });
    this.socket = sock;
  }

  update(state: NowPlayingState): void {
    if (!this.connected || !this.socket) return;
    const activity = state.playing
      ? {
          details: state.title.slice(0, 128),
          state: `by ${state.artist}`.slice(0, 128),
          type: 2, // Listening
        }
      : null;
    this.socket.write(
      encodeDiscordPacket(DISCORD_OP_FRAME, {
        cmd: 'SET_ACTIVITY',
        args: { pid: process.pid, activity },
        nonce: String(Date.now()),
      }),
    );
  }

  disconnect(): void {
    this.socket?.destroy();
    this.socket = null;
    this.connected = false;
  }
}
