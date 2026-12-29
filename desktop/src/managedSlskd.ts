import { spawn, type ChildProcess } from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';

export interface ManagedSlskdOptions {
  binaryPath: string;
  appDir: string;
  port?: number;
}

export class ManagedSlskd {
  private proc: ChildProcess | null = null;
  public apiKey = '';

  start(opts: ManagedSlskdOptions): boolean {
    if (!opts.binaryPath || !fs.existsSync(opts.binaryPath)) {
      return false;
    }
    fs.mkdirSync(opts.appDir, { recursive: true });
    this.apiKey = crypto.randomBytes(24).toString('hex');
    const port = opts.port ?? 5030;
    this.proc = spawn(opts.binaryPath, ['--app-dir', path.resolve(opts.appDir)], {
      env: {
        ...process.env,
        SLSKD_HTTP_PORT: String(port),
        SLSKD_API_KEY: this.apiKey,
        SLSKD_NO_AUTH: 'false',
      },
      stdio: 'ignore',
    });
    return true;
  }

  stop(): void {
    if (!this.proc) return;
    try {
      this.proc.kill('SIGTERM');
    } catch {
      // ignore if already exited
    }
    this.proc = null;
  }
}
