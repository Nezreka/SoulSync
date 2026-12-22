import type { MediaKind } from '@/routes/player/-engine/types';

/** just enough of a media element: src, time, play/pause and its events */
export class FakeMedia {
  attrs: Record<string, string> = {};
  currentTime = 0;
  duration = Number.NaN;
  paused = true;
  ended = false;
  volume = 1;
  muted = false;
  playbackRate = 1;
  preload = '';
  buffered: { length: number; end: (i: number) => number } = { length: 0, end: () => 0 };
  private handlers: Record<string, (() => void)[]> = {};
  constructor(public kind: MediaKind) {}
  set src(v: string) {
    this.attrs.src = v;
    this.currentTime = 0;
  }
  get src() {
    return this.attrs.src ?? '';
  }
  getAttribute(k: string) {
    return this.attrs[k] ?? null;
  }
  removeAttribute(k: string) {
    delete this.attrs[k];
  }
  load() {}
  addEventListener(name: string, fn: () => void) {
    (this.handlers[name] ??= []).push(fn);
  }
  emit(name: string) {
    for (const fn of this.handlers[name] ?? []) fn();
  }
  async play() {
    this.paused = false;
    this.emit('loadedmetadata');
    this.emit('playing');
  }
  pause() {
    this.paused = true;
    this.emit('pause');
  }
  /** the browser moving the clock along */
  tick(to: number) {
    this.currentTime = to;
    this.emit('timeupdate');
  }
  finish() {
    this.ended = true;
    this.emit('ended');
    this.ended = false;
  }
}
