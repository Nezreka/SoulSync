import type { DesktopConfig } from './config';

export interface ResolvedServerTarget {
  url: string;
  transport: 'lan' | 'remote' | 'connect';
}

async function probeUrl(baseUrl: string, timeoutMs: number): Promise<boolean> {
  const clean = baseUrl.trim().replace(/\/+$/, '');
  if (!clean) return false;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const resp = await fetch(`${clean}/api/health`, {
      method: 'GET',
      signal: controller.signal,
    });
    return resp.ok;
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
  }
}

/**
 * Resolve the active Remote Client target using LAN-first probing with fast
 * fallback to the user's configured remote URL or SoulSync Connect endpoint.
 */
export async function resolveRemoteTarget(
  cfg: DesktopConfig,
  lanTimeoutMs = 1500,
): Promise<ResolvedServerTarget> {
  if (cfg.lanUrl && (await probeUrl(cfg.lanUrl, lanTimeoutMs))) {
    return { url: cfg.lanUrl.replace(/\/+$/, ''), transport: 'lan' };
  }
  if (cfg.remoteUrl && (await probeUrl(cfg.remoteUrl, 4000))) {
    return { url: cfg.remoteUrl.replace(/\/+$/, ''), transport: 'remote' };
  }
  if (cfg.connectRelayUrl) {
    return { url: cfg.connectRelayUrl.replace(/\/+$/, ''), transport: 'connect' };
  }
  return {
    url: (cfg.lanUrl || cfg.remoteUrl || `http://127.0.0.1:${cfg.localPort}`).replace(/\/+$/, ''),
    transport: 'lan',
  };
}
