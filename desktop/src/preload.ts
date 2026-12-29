import { contextBridge, ipcRenderer } from 'electron';
import type { DesktopConfig } from './config';
import type { NowPlayingState } from './trayPlayer';

contextBridge.exposeInMainWorld('soulsyncDesktop', {
  getConfig: (): Promise<DesktopConfig> => ipcRenderer.invoke('desktop:get-config'),
  saveConfig: (cfg: DesktopConfig): Promise<DesktopConfig> => ipcRenderer.invoke('desktop:save-config', cfg),
  sendNowPlaying: (state: NowPlayingState): void => ipcRenderer.send('desktop:now-playing', state),
  checkForUpdates: (): Promise<{ available: boolean; version?: string }> =>
    ipcRenderer.invoke('desktop:check-updates'),
  onMediaCommand: (handler: (cmd: 'prev' | 'toggle' | 'next') => void): (() => void) => {
    const listener = (_event: Electron.IpcRendererEvent, cmd: 'prev' | 'toggle' | 'next') => handler(cmd);
    ipcRenderer.on('desktop:media-command', listener);
    return () => ipcRenderer.removeListener('desktop:media-command', listener);
  },
});
