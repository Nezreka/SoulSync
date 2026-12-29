import { spawn, type ChildProcess } from 'node:child_process';
import path from 'node:path';

export interface LocalServerOptions {
  serverRoot: string;
  pythonBin?: string;
  port: number;
  dataDir: string;
}

export class EmbeddedLocalServer {
  private proc: ChildProcess | null = null;

  async start(opts: LocalServerOptions): Promise<string> {
    if (this.proc && !this.proc.killed) {
      return `http://127.0.0.1:${opts.port}`;
    }
    const python = opts.pythonBin || (process.platform === 'win32' ? 'python' : 'python3');
    const entry = path.join(opts.serverRoot, 'web_server.py');
    this.proc = spawn(python, [entry], {
      cwd: opts.serverRoot,
      env: {
        ...process.env,
        SOULSYNC_HOST: '127.0.0.1',
        SOULSYNC_PORT: String(opts.port),
        SOULSYNC_DATA_DIR: opts.dataDir,
      },
      stdio: 'ignore',
    });

    const url = `http://127.0.0.1:${opts.port}`;
    await this.waitForHealth(url, 20_000);
    return url;
  }

  private async waitForHealth(baseUrl: string, timeoutMs: number): Promise<void> {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      try {
        const resp = await fetch(`${baseUrl}/api/health`);
        if (resp.ok) return;
      } catch {
        // retry until healthy
      }
      await new Promise((r) => setTimeout(r, 350));
    }
  }

  stop(): void {
    if (!this.proc) return;
    try {
      this.proc.kill('SIGTERM');
    } catch {
      // already stopped
    }
    this.proc = null;
  }
}
