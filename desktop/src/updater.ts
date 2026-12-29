import { autoUpdater } from 'electron-updater';
import type { UpdateChannel } from './config';

export function configureAutoUpdater(channel: UpdateChannel): void {
  autoUpdater.allowPrerelease = channel === 'nightly';
  autoUpdater.channel = channel === 'nightly' ? 'nightly' : 'latest';
  autoUpdater.autoDownload = true;
}

export async function checkDesktopUpdates(channel: UpdateChannel): Promise<{ available: boolean; version?: string }> {
  configureAutoUpdater(channel);
  try {
    const result = await autoUpdater.checkForUpdates();
    return {
      available: Boolean(result?.updateInfo?.version),
      version: result?.updateInfo?.version,
    };
  } catch {
    return { available: false };
  }
}
