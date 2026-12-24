/**
 * Unit & component tests for PC / Steam (Moonlight / Sunshine / Apollo)
 * mouse & keyboard passthrough helpers and stage hook.
 */

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useRef } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  ML_BUTTON_LEFT,
  ML_BUTTON_MIDDLE,
  ML_BUTTON_RIGHT,
  ML_BUTTON_X1,
  ML_BUTTON_X2,
  ML_MOD_ALT,
  ML_MOD_CTRL,
  ML_MOD_EXTENDED,
  ML_MOD_SHIFT,
  MouseMoves,
  type PcKeyPayload,
  type InputMessage,
  pressLog,
  pressSender,
  type PcMousePayload,
  buildPcModifiers,
  domButtonToMoonlight,
  mapCodeToWinVk,
  mapPointerToVideoPos,
  wheelDeltaToHighResScroll,
} from './pc-mouse-keyboard';
import { useStagePcTools } from './use-stage-pc-tools';

afterEach(() => {
  cleanup();
});

describe('PC / Steam mouse & keyboard pure helpers', () => {
  it('maps KeyboardEvent.code to Win32 VK codes and extended flags accurately', () => {
    expect(mapCodeToWinVk('KeyW')).toEqual({ vk: 0x57, extended: false });
    expect(mapCodeToWinVk('Digit5')).toEqual({ vk: 0x35, extended: false });
    expect(mapCodeToWinVk('Enter')).toEqual({ vk: 0x0d, extended: false });
    expect(mapCodeToWinVk('NumpadEnter')).toEqual({ vk: 0x0d, extended: true });
    expect(mapCodeToWinVk('ArrowUp')).toEqual({ vk: 0x26, extended: true });
    expect(mapCodeToWinVk('F12')).toEqual({ vk: 0x7b, extended: false });
    expect(mapCodeToWinVk('Escape')).toEqual({ vk: 0x1b, extended: false });
    expect(mapCodeToWinVk('Unidentified')).toBeNull();

    expect(buildPcModifiers({ shiftKey: true, ctrlKey: true }, false)).toBe(
      ML_MOD_SHIFT | ML_MOD_CTRL,
    );
    expect(buildPcModifiers({ altKey: true }, true)).toBe(ML_MOD_ALT | ML_MOD_EXTENDED);
  });

  it('maps mouse buttons, letterbox/pillarbox video positions, and high-res scroll deltas', () => {
    expect(domButtonToMoonlight(0)).toBe(ML_BUTTON_LEFT);
    expect(domButtonToMoonlight(1)).toBe(ML_BUTTON_MIDDLE);
    expect(domButtonToMoonlight(2)).toBe(ML_BUTTON_RIGHT);
    expect(domButtonToMoonlight(3)).toBe(ML_BUTTON_X1);
    expect(domButtonToMoonlight(4)).toBe(ML_BUTTON_X2);
    expect(domButtonToMoonlight(9)).toBeNull();

    // Pillarboxed 16:9 video inside a wider 2000x900 box (200px side bars)
    const wideRect = { left: 0, top: 0, width: 2000, height: 900 };
    expect(mapPointerToVideoPos(200, 0, wideRect, 1920, 1080)).toEqual({
      x: 0,
      y: 0,
      ref_w: 1920,
      ref_h: 1080,
    });
    expect(mapPointerToVideoPos(1000, 450, wideRect, 1920, 1080)).toEqual({
      x: 960,
      y: 540,
      ref_w: 1920,
      ref_h: 1080,
    });
    expect(mapPointerToVideoPos(1800, 900, wideRect, 1920, 1080)).toEqual({
      x: 1920,
      y: 1080,
      ref_w: 1920,
      ref_h: 1080,
    });

    // Wheel up (negative deltaY in DOM) -> positive Win32 WHEEL_DELTA when inverted
    expect(wheelDeltaToHighResScroll(-100, 0, true)).toBe(120);
    expect(wheelDeltaToHighResScroll(100, 0, true)).toBe(-120);
    expect(wheelDeltaToHighResScroll(3, 1, false)).toBe(120);
    expect(wheelDeltaToHighResScroll(0, 0, true)).toBe(0);
  });
});

describe('typing in an emulated game', () => {
  it('sends the keys only while it is on, lets go when it stops, and never a mouse', () => {
    const sentKeys: PcKeyPayload[] = [];
    const sentMouse: PcMousePayload[] = [];
    function Harness({ on }: { on: boolean }) {
      const videoRef = useRef<HTMLVideoElement | null>(null);
      const tools = useStagePcTools({
        isPcRemote: false,
        typeInGame: on,
        videoRef,
        sendMouse: (m) => sentMouse.push(m),
        sendKey: (k) => sentKeys.push(k),
      });
      return <video ref={videoRef} data-testid="game-video" {...tools.pcVideoProps} />;
    }
    const { rerender } = render(<Harness on={false} />);
    fireEvent.keyDown(window, { code: 'KeyA', key: 'a' });
    expect(sentKeys).toEqual([]);

    rerender(<Harness on />);
    fireEvent.keyDown(window, { code: 'KeyA', key: 'a' });
    fireEvent.pointerDown(screen.getByTestId('game-video'));
    expect(sentKeys.map((k) => [k.vk, k.down])).toEqual([[0x41, true]]);
    expect(sentMouse).toEqual([]);

    rerender(<Harness on={false} />);
    expect(sentKeys.map((k) => [k.vk, k.down])).toEqual([
      [0x41, true],
      [0x41, false],
    ]);
  });
});

describe('useStagePcTools (PC mouse/wheel/pointer-lock & keyboard passthrough)', () => {
  it('forwards mouse clicks/moves/wheel, blocks right-click menu, and releases stuck keys on blur', async () => {
    const sentMouse: PcMousePayload[] = [];
    const sentKeys: PcKeyPayload[] = [];
    const onPress = vi.fn();

    function PcHarness() {
      const videoRef = useRef<HTMLVideoElement | null>(null);
      const tools = useStagePcTools({
        isPcRemote: true,
        videoRef,
        sendMouse: (m) => sentMouse.push(m),
        sendKey: (k) => sentKeys.push(k),
        onInputPress: onPress,
      });
      return (
        <div>
          <video ref={videoRef} data-testid="pc-video" {...tools.pcVideoProps} />
          <input data-testid="chat-input" />
          <button type="button" data-testid="kb-toggle" onClick={tools.toggleKeyboard}>
            {tools.keyboardEnabled ? 'ON' : 'OFF'}
          </button>
        </div>
      );
    }

    render(<PcHarness />);
    const video = screen.getByTestId('pc-video') as HTMLVideoElement;
    Object.defineProperty(video, 'videoWidth', { configurable: true, value: 1920 });
    Object.defineProperty(video, 'videoHeight', { configurable: true, value: 1080 });
    vi.spyOn(video, 'getBoundingClientRect').mockReturnValue({
      left: 0,
      top: 0,
      width: 1920,
      height: 1080,
      right: 1920,
      bottom: 1080,
      x: 0,
      y: 0,
      toJSON: () => ({}),
    });

    // Absolute right-click sends mouse_pos then mouse_btn(RIGHT, down/up) and blocks context menu
    const capture = vi.fn();
    video.setPointerCapture = capture;
    fireEvent.pointerDown(video, { button: 2, clientX: 960, clientY: 540, pointerId: 5 });
    expect(capture).toHaveBeenCalledWith(5); // let go of anywhere, it's heard here
    fireEvent.pointerUp(video, { button: 2, clientX: 960, clientY: 540 });
    const ctxEv = new MouseEvent('contextmenu', { bubbles: true, cancelable: true });
    video.dispatchEvent(ctxEv);
    expect(ctxEv.defaultPrevented).toBe(true);
    expect(sentMouse).toEqual([
      { type: 'mouse_pos', x: 960, y: 540, ref_w: 1920, ref_h: 1080 },
      { type: 'mouse_btn', button: ML_BUTTON_RIGHT, down: true },
      { type: 'mouse_btn', button: ML_BUTTON_RIGHT, down: false },
    ]);

    // Wheel sends high-res scroll
    sentMouse.length = 0;
    // (and the page stays where it is)
    expect(fireEvent.wheel(video, { deltaY: -100, deltaX: 0, deltaMode: 0 })).toBe(false);
    expect(sentMouse).toEqual([{ type: 'mouse_wheel', dx: 0, dy: 120 }]);

    // Relative mouse movement when Pointer Lock is active on the video
    sentMouse.length = 0;
    Object.defineProperty(document, 'pointerLockElement', { configurable: true, value: video });
    const moveEv = new Event('pointermove', { bubbles: true });
    Object.defineProperty(moveEv, 'movementX', { value: 14 });
    Object.defineProperty(moveEv, 'movementY', { value: -9 });
    video.dispatchEvent(moveEv);
    await waitFor(() => expect(sentMouse).toEqual([{ type: 'mouse_move', dx: 14, dy: -9 }]));
    // a browser with the raw moves: those count, and the later copy doesn't
    sentMouse.length = 0;
    for (const type of ['pointerrawupdate', 'pointermove']) {
      const e = Object.assign(new Event(type, { bubbles: true }), { movementX: 3, movementY: 0 });
      video.dispatchEvent(e);
    }
    await new Promise((done) => setTimeout(done, 20));
    expect(sentMouse).toEqual([{ type: 'mouse_move', dx: 3, dy: 0 }]);
    Object.defineProperty(document, 'pointerLockElement', { configurable: true, value: null });

    // Keyboard passthrough forwards KeyW, skips F9, skips typing in <input>
    fireEvent.keyDown(window, { code: 'KeyW', key: 'w' });
    fireEvent.keyDown(window, { code: 'F9', key: 'F9' });
    const input = screen.getByTestId('chat-input');
    fireEvent.keyDown(input, { code: 'KeyA', key: 'a' });
    expect(sentKeys).toEqual([{ type: 'key', vk: 0x57, down: true, mods: 0 }]);

    // Window blur releases held KeyW cleanly so keys never stick
    window.dispatchEvent(new Event('blur'));
    expect(sentKeys).toEqual([
      { type: 'key', vk: 0x57, down: true, mods: 0 },
      { type: 'key', vk: 0x57, down: false, mods: 0 },
    ]);
  });
});

describe('MouseMoves', () => {
  it('adds up what a fast mouse says and always sends where it stopped', () => {
    vi.useFakeTimers();
    try {
      const sent: PcMousePayload[] = [];
      const moves = new MouseMoves((m) => sent.push(m), 4);
      for (let i = 0; i < 8; i++) moves.by(1.25, 0); // 8 kHz: all inside one wait
      expect(sent).toEqual([{ type: 'mouse_move', dx: 1, dy: 0 }]);
      vi.advanceTimersByTime(4);
      vi.advanceTimersByTime(4);
      expect(sent.slice(1)).toEqual([{ type: 'mouse_move', dx: 9, dy: 0 }]); // 10 in all
      sent.length = 0;
      vi.advanceTimersByTime(50);
      const at = (x: number): PcMousePayload => ({
        type: 'mouse_pos',
        x,
        y: 0,
        ref_w: 100,
        ref_h: 100,
      });
      moves.to(at(1));
      moves.to(at(2));
      moves.to(at(3));
      vi.advanceTimersByTime(10);
      expect(sent).toEqual([at(1), at(3)]);
      moves.to(at(4));
      moves.to(at(5));
      moves.flush(); // a press goes after the move it was made at
      expect(sent.at(-1)).toEqual(at(5));
      vi.advanceTimersByTime(50);
      expect(sent).toHaveLength(4);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('pressSender', () => {
  it('says a release again, unless the key is pressed again first', () => {
    vi.useFakeTimers();
    try {
      const sent: string[] = [];
      const send = pressSender((m) => {
        if (m.type === 'key') sent.push((m.down ? 'v' : '^') + m.vk);
      });
      const key = (vk: number, down: boolean) => send({ type: 'key', vk, down, mods: 0 });
      key(87, true);
      key(87, false);
      vi.advanceTimersByTime(200);
      expect(sent).toEqual(['v87', '^87', '^87', '^87']);
      sent.length = 0;
      key(87, false);
      vi.advanceTimersByTime(30);
      key(87, true);
      vi.advanceTimersByTime(200);
      expect(sent).toEqual(['^87', '^87', 'v87']);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('pressLog', () => {
  type Said = { type: string; log?: { n: number; vk?: number; down?: boolean }[] };
  const key = (vk: number, down: boolean): InputMessage => ({ type: 'key', vk, down, mods: 0 });
  const short = (m: Said) => m.log?.map((p) => `${p.n}${p.down ? 'v' : '^'}${p.vk}`).join(' ');

  function player(lost: (nth: number) => boolean = () => false) {
    const sent: Said[] = [];
    const heard: string[] = [];
    let last = 0;
    let nth = 0;
    const press = pressLog((msg) => {
      sent.push(msg as Said);
      if (lost(nth++)) return;
      // what a host does with it (services/emu_host, services/remote_bridge)
      for (const p of (msg as Said).log ?? []) {
        if (p.n <= last) continue;
        last = p.n;
        heard.push(`${p.down ? 'v' : '^'}${p.vk}`);
      }
    });
    return { sent, heard, press };
  }

  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it('numbers each press and says it again with the next', () => {
    const { sent, press } = player();
    press(key(87, true));
    press(key(87, false));
    expect(sent.map(short)).toEqual(['1v87', '1v87 2^87']);
    expect(sent[0]).toEqual({
      type: 'presses',
      log: [{ n: 1, type: 'key', vk: 87, down: true, mods: 0 }],
    });
  });

  it('gets every press through when most of what it says is lost', () => {
    const { heard, press } = player((nth) => nth % 4 !== 3);
    for (const letter of 'HELLO') {
      press(key(letter.charCodeAt(0), true));
      vi.advanceTimersByTime(60);
      press(key(letter.charCodeAt(0), false));
      vi.advanceTimersByTime(60);
    }
    vi.advanceTimersByTime(1000);
    expect(heard).toEqual(['v72', '^72', 'v69', '^69', 'v76', '^76', 'v76', '^76', 'v79', '^79']);
  });

  it('lets go of a key after a second and a half without a connection', () => {
    let gone = false;
    const { heard, press } = player(() => gone);
    press(key(87, true));
    vi.advanceTimersByTime(5000);
    gone = true;
    press(key(74, true)); // a jump from back then would only surprise
    press(key(74, false));
    press(key(87, false));
    vi.advanceTimersByTime(1400);
    gone = false;
    vi.advanceTimersByTime(200);
    expect(heard).toEqual(['v87', '^74', '^87']);
  });

  it('goes quiet, and never grows with a key that stays held', () => {
    const { sent, press } = player();
    for (let i = 0; i < 50; i++) {
      press(key(87, true));
      vi.advanceTimersByTime(33);
    }
    expect(short(sent.at(-1)!)).toBe('50v87');
    vi.advanceTimersByTime(10_000);
    const before = sent.length;
    expect(before).toBeLessThan(110); // each once, once more in between, and a last few
    vi.advanceTimersByTime(60_000);
    expect(sent.length).toBe(before);
  });

  it('stays one packet, however fast the typing is', () => {
    const { sent, heard, press } = player();
    for (let vk = 65; vk < 91; vk++) {
      press(key(vk, true));
      press(key(vk, false));
    }
    expect(heard).toHaveLength(52);
    expect(Math.max(...sent.map((m) => JSON.stringify(m).length))).toBeLessThan(1000);
  });

  it('puts a click where it was made, and moves and the wheel straight through', () => {
    const { sent, press } = player();
    press({ type: 'mouse_pos', x: 40, y: 50, ref_w: 1920, ref_h: 1080 });
    press({ type: 'mouse_btn', button: 1, down: true });
    press({ type: 'mouse_move', dx: 3, dy: 0 });
    press({ type: 'mouse_btn', button: 1, down: false });
    press({ type: 'mouse_wheel', dx: 0, dy: 120 });
    expect(sent.map((m) => m.type)).toEqual([
      'mouse_pos',
      'presses',
      'mouse_move',
      'presses',
      'mouse_wheel',
    ]);
    const at = { x: 40, y: 50, ref_w: 1920, ref_h: 1080 };
    expect(sent[3].log).toEqual([
      { n: 1, type: 'mouse_btn', button: 1, down: true, ...at },
      { n: 2, type: 'mouse_btn', button: 1, down: false },
    ]);
  });

  it("says a touchpad's fingers and clicks again too", () => {
    const { sent, press } = player();
    const touch = { type: 'touchpad' as const, pointer_id: 1, x: 5, y: 6 };
    press({ ...touch, action: 'down' });
    press({ ...touch, action: 'move', x: 9 });
    press({ ...touch, action: 'click', pressed: true });
    press({ ...touch, action: 'click', pressed: false });
    press({ ...touch, action: 'up' });
    expect(sent.map((m) => m.type)).toEqual([
      'presses',
      'touchpad',
      'presses',
      'presses',
      'presses',
    ]);
    vi.advanceTimersByTime(1500); // only the last word on each now
    expect(sent.at(-1)!.log).toEqual([
      { n: 3, ...touch, action: 'click', pressed: false },
      { n: 4, ...touch, action: 'up' },
    ]);
  });
});
