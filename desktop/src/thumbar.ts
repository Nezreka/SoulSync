import { nativeImage, type BrowserWindow } from 'electron';

export function updateWindowsThumbar(
  win: BrowserWindow,
  playing: boolean,
  onCommand: (cmd: 'prev' | 'toggle' | 'next') => void,
): void {
  if (process.platform !== 'win32') return;
  const blank = nativeImage.createEmpty();
  win.setThumbarButtons([
    {
      tooltip: 'Previous',
      icon: blank,
      click: () => onCommand('prev'),
    },
    {
      tooltip: playing ? 'Pause' : 'Play',
      icon: blank,
      click: () => onCommand('toggle'),
    },
    {
      tooltip: 'Next',
      icon: blank,
      click: () => onCommand('next'),
    },
  ]);
}
