import { Menu, Tray, nativeImage, type BrowserWindow } from 'electron';

export interface NowPlayingState {
  title: string;
  artist: string;
  album?: string;
  playing: boolean;
}

export class TrayMiniPlayer {
  private tray: Tray | null = null;
  private state: NowPlayingState = { title: 'Idle', artist: 'SoulSync', playing: false };

  init(win: BrowserWindow, onCommand: (cmd: 'prev' | 'toggle' | 'next') => void, onQuit: () => void): void {
    const icon = nativeImage.createEmpty();
    this.tray = new Tray(icon);
    this.tray.setToolTip('SoulSync');
    this.tray.on('click', () => {
      if (win.isVisible()) win.hide();
      else win.show();
    });
    this.rebuildMenu(win, onCommand, onQuit);
  }

  update(
    win: BrowserWindow,
    nextState: NowPlayingState,
    onCommand: (cmd: 'prev' | 'toggle' | 'next') => void,
    onQuit: () => void,
  ): void {
    this.state = nextState;
    if (this.tray) {
      this.tray.setToolTip(
        nextState.playing ? `${nextState.artist} — ${nextState.title}` : 'SoulSync (Paused)',
      );
      this.rebuildMenu(win, onCommand, onQuit);
    }
  }

  private rebuildMenu(
    win: BrowserWindow,
    onCommand: (cmd: 'prev' | 'toggle' | 'next') => void,
    onQuit: () => void,
  ): void {
    if (!this.tray) return;
    const label = this.state.title ? `${this.state.artist} — ${this.state.title}` : 'SoulSync';
    const menu = Menu.buildFromTemplate([
      { label, enabled: false },
      { type: 'separator' },
      { label: this.state.playing ? 'Pause' : 'Play', click: () => onCommand('toggle') },
      { label: 'Previous Track', click: () => onCommand('prev') },
      { label: 'Next Track', click: () => onCommand('next') },
      { type: 'separator' },
      { label: 'Show / Hide SoulSync', click: () => (win.isVisible() ? win.hide() : win.show()) },
      { label: 'Quit', click: onQuit },
    ]);
    this.tray.setContextMenu(menu);
  }

  destroy(): void {
    this.tray?.destroy();
    this.tray = null;
  }
}
