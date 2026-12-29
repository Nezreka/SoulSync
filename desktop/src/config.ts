import fs from 'node:fs';
import path from 'node:path';

export type DesktopMode = 'remote' | 'local';
export type UpdateChannel = 'stable' | 'nightly';

export interface DesktopConfig {
  mode: DesktopMode;
  lanUrl: string;
  remoteUrl: string;
  connectRelayUrl: string;
  localPort: number;
  managedSlskdEnabled: boolean;
  discordRpcEnabled: boolean;
  updateChannel: UpdateChannel;
}

export const DEFAULT_DESKTOP_CONFIG: DesktopConfig = {
  mode: 'remote',
  lanUrl: 'http://127.0.0.1:8008',
  remoteUrl: '',
  connectRelayUrl: '',
  localPort: 8008,
  managedSlskdEnabled: false,
  discordRpcEnabled: true,
  updateChannel: 'stable',
};

export function loadDesktopConfig(userDataDir: string): DesktopConfig {
  const cfgPath = path.join(userDataDir, 'desktop-config.json');
  try {
    const raw = fs.readFileSync(cfgPath, 'utf-8');
    const parsed = JSON.parse(raw) as Partial<DesktopConfig>;
    return {
      ...DEFAULT_DESKTOP_CONFIG,
      ...parsed,
      mode: parsed.mode === 'local' ? 'local' : 'remote',
      updateChannel: parsed.updateChannel === 'nightly' ? 'nightly' : 'stable',
    };
  } catch {
    return { ...DEFAULT_DESKTOP_CONFIG };
  }
}

export function saveDesktopConfig(userDataDir: string, cfg: DesktopConfig): void {
  fs.mkdirSync(userDataDir, { recursive: true });
  const cfgPath = path.join(userDataDir, 'desktop-config.json');
  fs.writeFileSync(cfgPath, JSON.stringify(cfg, null, 2) + '\n', 'utf-8');
}
