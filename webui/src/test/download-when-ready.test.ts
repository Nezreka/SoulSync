import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { extractFunction } from './vanilla-extract';

/**
 * the download window offers to play what it's getting: a button while it runs,
 * and a note's button once when the window is closed. the waiting itself is
 * dock-when-ready.test.ts.
 */

const JS = readFileSync(resolve(process.cwd(), 'static/downloads.js'), 'utf8');
const ALBUM = 'artist_album_a1_b2';
const tracks = [{ name: 'One' }, { name: 'Two' }, { name: 'Three' }];

type Proc = Record<string, unknown> & { status: string; batchId?: string };

function load(processes: Record<string, Proc>) {
  const player = { waiting: new Map<string, unknown>(), playing: false };
  const toasts: { text: string; action?: { label: string; run: () => void } }[] = [];
  const names = [
    'isAlbumContextPlaylistId',
    'startMissingTracksProcess',
    'showWhenReadyButton',
    'refreshWhenReadyButton',
    'toggleWhenReady',
    'offerWhenReady',
    'closeDownloadMissingModal',
  ];
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  const api = new Function(
    'activeDownloadProcesses',
    'showToast',
    'player',
    [
      'const console = { log() {}, warn() {}, error() {} };',
      'const youtubePlaylistStates = {}, updatePlaylistCardUI = () => {}, updateRefreshButtonState = () => {};',
      'const setAlbumDownloadingStatus = () => {}, startModalDownloadPolling = () => {}, cleanupDownloadProcess = () => {};',
      'const getDownloadModalQualityProfileId = () => null, WishlistModalState = {};',
      'const isWaitingToPlay = (id) => player.waiting.has(id);',
      'const playWhenReady = (id, ...rest) => player.waiting.set(id, rest);',
      'const cancelPlayWhenReady = (id) => player.waiting.delete(id);',
      "const whenReadyLabel = (id) => player.waiting.has(id) ? 'waiting' : player.playing ? 'queue' : 'play';",
      ...names.map((name) => extractFunction(name, JS)),
      `return { ${names.join(', ')} };`,
    ].join('\n'),
  )(
    processes,
    (text: string, _type: string, _help: unknown, opts?: { action?: never }) =>
      toasts.push({ text, action: opts?.action }),
    player,
  ) as Record<string, (id: string) => Promise<void>>;
  return { api, player, toasts };
}

function modal(id: string, checked?: number[]) {
  document.body.innerHTML = `<div id="modal">
    <table><tbody id="download-tracks-tbody-${id}">${(checked ? tracks : [])
      .map(
        (_, i) =>
          `<tr><td><input type="checkbox" class="track-select-cb" data-track-index="${i}" ${checked!.includes(i) ? 'checked' : ''}></td></tr>`,
      )
      .join('')}</tbody></table>
    <button id="begin-analysis-btn-${id}"></button>
    <button id="cancel-all-btn-${id}" style="display: none;"></button></div>`;
  return document.getElementById('modal')!;
}

const button = (id: string) => document.getElementById(`when-ready-btn-${id}`);

beforeEach(() => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => ({ json: async () => ({ success: true, batch_id: 'b1' }) })),
  );
});
afterEach(() => {
  vi.unstubAllGlobals();
  document.body.innerHTML = '';
});

describe('a download that plays when it’s ready', () => {
  it('is a button while it runs: on, off again, and gone when it’s over', async () => {
    const procs: Record<string, Proc> = {
      [ALBUM]: {
        status: 'idle',
        tracks,
        album: { name: 'Blue' },
        playlist: { name: '[Joni] Blue' },
        modalElement: modal(ALBUM, [0, 2]),
      },
    };
    const { api, player } = load(procs);
    await api.startMissingTracksProcess(ALBUM);
    const btn = button(ALBUM)!;
    expect(btn.style.display).toBe('inline-block');
    expect(btn.textContent).toBe('play');
    btn.click();
    // the songs that were picked, with their own places in the download
    expect(player.waiting.get('b1')).toEqual([
      [
        { name: 'One', _original_index: 0 },
        { name: 'Three', _original_index: 2 },
      ],
      'Blue',
    ]);
    expect([btn.textContent, btn.getAttribute('aria-pressed')]).toEqual(['waiting', 'true']);
    btn.click();
    expect(player.waiting.size).toBe(0);
    player.playing = true;
    await api.refreshWhenReadyButton(ALBUM);
    expect(btn.textContent).toBe('queue');
    procs[ALBUM].status = 'complete';
    await api.refreshWhenReadyButton(ALBUM);
    expect(btn.style.display).toBe('none');
  });

  it('is offered once more when the window is closed, by the song’s own name', async () => {
    const id = 'enhanced_search_track_9';
    const procs: Record<string, Proc> = {
      [id]: {
        status: 'idle',
        tracks: tracks.slice(0, 1),
        album: { name: 'Blue' },
        playlist: { name: 'One' },
        modalElement: modal(id),
      },
    };
    const { api, player, toasts } = load(procs);
    await api.startMissingTracksProcess(id);
    await api.closeDownloadMissingModal(id);
    await api.closeDownloadMissingModal(id);
    expect(toasts.map((t) => [t.text, t.action?.label])).toEqual([['Downloading One', 'play']]);
    toasts[0].action!.run();
    expect(player.waiting.get('b1')).toEqual([[{ name: 'One' }], 'One']);
  });

  it('isn’t there for a whole playlist, and not offered once it was asked for', async () => {
    const mix = 'spotify_mix';
    const procs: Record<string, Proc> = {
      [mix]: { status: 'idle', tracks, playlist: { name: 'Mix' }, modalElement: modal(mix) },
    };
    const first = load(procs);
    await first.api.startMissingTracksProcess(mix);
    expect(button(mix)).toBeNull();
    await first.api.closeDownloadMissingModal(mix);
    expect(first.toasts).toEqual([]);

    procs[ALBUM] = {
      status: 'idle',
      tracks,
      album: { name: 'Blue' },
      playlist: { name: 'Blue' },
      modalElement: modal(ALBUM),
    };
    const second = load(procs);
    await second.api.startMissingTracksProcess(ALBUM);
    button(ALBUM)!.click();
    await second.api.closeDownloadMissingModal(ALBUM);
    expect(second.toasts).toEqual([]);
  });
});
