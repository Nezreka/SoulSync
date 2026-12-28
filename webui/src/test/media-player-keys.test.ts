import { fireEvent } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { extractFunction } from './vanilla-extract';

// the dock's shortcuts, through the real handlers: they still work after a
// slider was touched, and leave the browser's and a focused button's keys alone.
const read = (file: string) => readFileSync(resolve(process.cwd(), file), 'utf8');
const player = read('static/media-player.js');
const theater = read('static/media-player-v2.js');
const code = [
  player.slice(
    player.indexOf('let npClickedControl = null;'),
    player.indexOf('function npNoteClickedControl('),
  ),
  ...[
    'npNoteClickedControl',
    'npFieldTakesKey',
    'handlePlayerKeyboardShortcuts',
    'npFocusQueueAction',
  ].map((name) => extractFunction(name, player)),
  extractFunction('npv2HandleKeys', theater),
].join('\n');

const calls = {
  togglePlayback: vi.fn(),
  handleNpMuteToggle: vi.fn(),
  playNextInQueue: vi.fn(),
  playPreviousInQueue: vi.fn(),
  npv2AbToggle: vi.fn(),
  npv2SetVisualsMode: vi.fn(),
  npv2CycleSpeed: vi.fn(),
};
let audio: { duration: number; currentTime: number; volume: number };
let focusQueueRow: (index: number, action: string) => void;
let stop = () => {};

function start({ song = true, open = true } = {}) {
  audio = { duration: song ? 200 : NaN, currentTime: 50, volume: 0.5 };
  const dock = new Function(
    'calls',
    'audioPlayer',
    'currentTrack',
    `
    const { togglePlayback, handleNpMuteToggle, playNextInQueue, playPreviousInQueue, npv2AbToggle, npv2SetVisualsMode, npv2CycleSpeed } = calls;
    const npQueue = [1, 2], npModalOpen = ${open};
    const syncVolumeUI = () => {}, closeNowPlayingModal = () => {}, npv2ModalOpen = () => true, npv2VisualsModeOn = () => false;
    ${code}
    return { keys: handlePlayerKeyboardShortcuts, theater: npv2HandleKeys, click: npNoteClickedControl, focusRow: npFocusQueueAction };
  `,
  )(calls, audio, song ? { title: 'Song' } : null);
  document.addEventListener('keydown', dock.keys);
  document.addEventListener('keydown', dock.theater, true);
  document.addEventListener('click', dock.click, true);
  focusQueueRow = dock.focusRow;
  stop = () => {
    document.removeEventListener('keydown', dock.keys);
    document.removeEventListener('keydown', dock.theater, true);
    document.removeEventListener('click', dock.click, true);
  };
}

const el = (id: string) => document.getElementById(id) as HTMLElement;
/** a key where the focus is; true when the browser keeps it */
const press = (key: string, more: object = {}) =>
  fireEvent.keyDown(document.activeElement ?? document.body, { key, ...more });
/** what a mouse click does: the focus moves, then the click */
function mouseClick(id: string) {
  el(id).focus();
  fireEvent.click(el(id), { detail: 1 });
}

beforeEach(() => {
  stop();
  vi.clearAllMocks();
  document.body.innerHTML = `
    <input type="range" id="seek" /><input type="text" id="search" /><textarea id="note"></textarea>
    <button id="next">Next</button><button id="other">Other</button><a id="link" href="#x">Artist</a>
    <div id="np-queue-list"><div class="np-queue-item"><button id="row" data-queue-action="play">Play</button></div></div>`;
});

describe('dock shortcuts', () => {
  it('still work after a slider was touched', () => {
    start();
    el('seek').focus();
    for (const key of [' ', 'm', 'n', 'p', 'l']) expect(press(key)).toBe(false);
    expect(calls.togglePlayback).toHaveBeenCalledOnce();
    expect(calls.handleNpMuteToggle).toHaveBeenCalledOnce();
    expect(calls.playNextInQueue).toHaveBeenCalledOnce();
    expect(calls.playPreviousInQueue).toHaveBeenCalledOnce();
    expect(calls.npv2AbToggle).toHaveBeenCalledOnce();
  });

  it('are listened for as soon as the player starts', () => {
    const init = extractFunction('initExpandedPlayer', player);
    expect(init).toContain("addEventListener('keydown', handlePlayerKeyboardShortcuts)");
    expect(init).toContain("addEventListener('click', npNoteClickedControl, true)");
  });

  it('leave a slider the arrows that move it', () => {
    start();
    el('seek').focus();
    for (const key of ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'])
      expect(press(key)).toBe(true);
    expect(audio).toMatchObject({ currentTime: 50, volume: 0.5 });
  });

  it('stay out of a field you type in', () => {
    start();
    for (const id of ['search', 'note']) {
      el(id).focus();
      for (const key of [' ', 'm', 'n', 'p', 'l', 'ArrowUp']) expect(press(key)).toBe(true);
    }
    Object.values(calls).forEach((fn) => expect(fn).not.toHaveBeenCalled());
  });

  // the player app lies over this page: space there paused the show and
  // started the song down here, and the arrows moved both
  it('are not for the song under the player app', () => {
    document.body.dataset.playerOpen = '';
    start({ open: false });
    const keys = [' ', 'm', 'n', 'p', 'ArrowLeft', 'ArrowUp'];
    for (const key of keys) expect(press(key)).toBe(true);
    expect(calls.togglePlayback).not.toHaveBeenCalled();
    expect(audio).toMatchObject({ currentTime: 50, volume: 0.5 });
    // unless its own now playing is open over it
    stop();
    start();
    press(' ');
    expect(calls.togglePlayback).toHaveBeenCalledOnce();
    delete document.body.dataset.playerOpen;
  });

  it('leave ctrl, cmd and alt combinations to the browser', () => {
    start();
    for (const held of [{ ctrlKey: true }, { metaKey: true }, { altKey: true }]) {
      for (const key of ['p', 'n', 'm', 'l', 'f', ' ', 'ArrowLeft', 'ArrowUp']) {
        expect(press(key, held)).toBe(true);
      }
    }
    Object.values(calls).forEach((fn) => expect(fn).not.toHaveBeenCalled());
    expect(audio).toMatchObject({ currentTime: 50, volume: 0.5 });
  });

  it('altgr still types the speed keys', () => {
    start();
    press(']', { ctrlKey: true, altKey: true, modifierAltGraph: true });
    expect(calls.npv2CycleSpeed).toHaveBeenCalledWith(1);
  });

  it('take arrow up and down only with something loaded', () => {
    start({ song: false });
    expect(press('ArrowUp')).toBe(true);
    expect(press('ArrowDown')).toBe(true);
    expect(audio.volume).toBe(0.5);
    stop();
    start();
    expect(press('ArrowUp')).toBe(false);
    expect(audio.volume).toBeCloseTo(0.55);
    expect(press('ArrowDown')).toBe(false);
    expect(audio.volume).toBeCloseTo(0.5);
  });

  it('leave space to a button or link you tabbed to', () => {
    start();
    for (const id of ['next', 'link']) {
      el(id).focus();
      expect(press(' ')).toBe(true);
    }
    expect(calls.togglePlayback).not.toHaveBeenCalled();
  });

  it('space after a click still pauses, instead of pressing the button again', () => {
    start();
    mouseClick('next');
    expect(press(' ')).toBe(false);
    expect(calls.togglePlayback).toHaveBeenCalledOnce();
    // tabbed away and back: it's a press again
    press('Tab');
    el('other').focus();
    press('Tab', { shiftKey: true });
    el('next').focus();
    expect(press(' ')).toBe(true);
    expect(calls.togglePlayback).toHaveBeenCalledOnce();
  });

  it('also when the clicked queue row was drawn again', () => {
    start();
    mouseClick('row');
    el('np-queue-list').innerHTML =
      '<div class="np-queue-item"><button data-queue-action="play">Play</button></div>';
    focusQueueRow(0, 'play');
    expect(press(' ')).toBe(false);
    expect(calls.togglePlayback).toHaveBeenCalledOnce();
  });

  it('a row reached with the keyboard keeps its space', () => {
    start();
    el('row').focus();
    fireEvent.click(el('row'), { detail: 0 });
    focusQueueRow(0, 'play');
    expect(press(' ')).toBe(true);
    expect(calls.togglePlayback).not.toHaveBeenCalled();
  });
});
