import path from 'node:path';
import { app, BrowserWindow, ipcMain } from 'electron';
import { loadDesktopConfig, saveDesktopConfig, type DesktopConfig } from './config';
import { NativeDiscordPresence } from './discordPresence';
import { EmbeddedLocalServer } from './localServer';
import { ManagedSlskd } from './managedSlskd';
import { resolveRemoteTarget } from './remoteConnect';
import { updateWindowsThumbar } from './thumbar';
import { TrayMiniPlayer, type NowPlayingState } from './trayPlayer';
import { checkDesktopUpdates, configureAutoUpdater } from './updater';

const localServer = new EmbeddedLocalServer();
const managedSlskd = new ManagedSlskd();
const trayPlayer = new TrayMiniPlayer();
const discordRpc = new NativeDiscordPresence();

let mainWindow: BrowserWindow | null = null;
let currentConfig: DesktopConfig;

function sendMediaCommand(cmd: 'prev' | 'toggle' | 'next'): void {
  mainWindow?.webContents.send('desktop:media-command', cmd);
}

async function resolveStartUrl(cfg: DesktopConfig): Promise<string> {
  if (cfg.mode === 'local') {
    const dataDir = path.join(app.getPath('userData'), 'server-data');
    if (cfg.managedSlskdEnabled) {
      managedSlskd.start({
        binaryPath: path.join(process.resourcesPath || '.', 'slskd'),
        appDir: path.join(dataDir, 'slskd'),
      });
    }
    return localServer.start({
      serverRoot: path.resolve(__dirname, '..', '..'),
      port: cfg.localPort,
      dataDir,
    });
  }
  const resolved = await resolveRemoteTarget(cfg);
  return resolved.url;
}

async function createMainWindow(): Promise<void> {
  currentConfig = loadDesktopConfig(app.getPath('userData'));
  configureAutoUpdater(currentConfig.updateChannel);

  mainWindow = new BrowserWindow({
    width: 1280,
    height: 820,
    minWidth: 900,
    minHeight: 600,
    title: 'SoulSync',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  trayPlayer.init(mainWindow, sendMediaCommand, () => app.quit());
  updateWindowsThumbar(mainWindow, false, sendMediaCommand);
  if (currentConfig.discordRpcEnabled) {
    discordRpc.connect();
  }

  const targetUrl = await resolveStartUrl(currentConfig);
  await mainWindow.loadURL(targetUrl);
}

ipcMain.handle('desktop:get-config', () => currentConfig);
ipcMain.handle('desktop:save-config', (_event, nextCfg: DesktopConfig) => {
  currentConfig = nextCfg;
  saveDesktopConfig(app.getPath('userData'), nextCfg);
  configureAutoUpdater(nextCfg.updateChannel);
  return currentConfig;
});
ipcMain.handle('desktop:check-updates', () => checkDesktopUpdates(currentConfig.updateChannel));
ipcMain.on('desktop:now-playing', (_event, state: NowPlayingState) => {
  if (mainWindow) {
    trayPlayer.update(mainWindow, state, sendMediaCommand, () => app.quit());
    updateWindowsThumbar(mainWindow, state.playing, sendMediaCommand);
  }
  if (currentConfig.discordRpcEnabled) {
    discordRpc.update(state);
  }
});

app.whenReady().then(() => void createMainWindow());
app.on('before-quit', () => {
  discordRpc.disconnect();
  trayPlayer.destroy();
  managedSlskd.stop();
  localServer.stop();
});
app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') {
    app.quit();
  }
});
