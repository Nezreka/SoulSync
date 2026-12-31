/**
 * Unit & component tests for PS5 Remote Play upgrades + measured latency HUD:
 *  1. Rumble coalescing + stop on disconnect, tab hidden, and window blur
 *  2. PS5 touchpad coordinate mapping (1920x942, letterbox/pillarbox) + click
 *  3. DualSense WebHID gyro/accel parsing, orientation filter, USB/BT adaptive
 *     trigger output reports, and graceful fallback when WebHID is absent
 *  4. Measured latency: FrameDisplayLatencyMeter, GameHudLines, LatencyTestMarker
 *  5. LAN quality selector in GamesQualityView (no >1080p60 option)
 */

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  DUALSENSE_BT_INPUT_REPORT_ID,
  DUALSENSE_BT_OUTPUT_REPORT_ID,
  DUALSENSE_USB_INPUT_REPORT_ID,
  DUALSENSE_USB_OUTPUT_REPORT_ID,
  DualSenseHidSession,
  DualSenseOrientationFilter,
  type HidDeviceLike,
  buildDualSenseOutputReport,
  buildDualSenseTriggerReport,
  computeDualSenseBtCrc32,
  isWebHidSupported,
  parseDualSenseInputReport,
} from './dualsense-webhid';
import { GameHudLines } from './game-hud';
import { FrameDisplayLatencyMeter } from './input-latency';
import { LatencyTestMarker } from './latency-test-marker';
import {
  PS5_TOUCHPAD_HEIGHT,
  PS5_TOUCHPAD_WIDTH,
  buildTouchpadClickMessage,
  mapPointerToTouchpad,
} from './ps5-touchpad';
import { RumbleController, RumbleHold } from './rumble-controller';
import { encodeBinaryInputPacket, encodeBinaryInputPacketV2 } from './use-games-webrtc';
import { useStagePs5Tools } from './use-stage-ps5-tools';

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('1. RumbleController (coalescing + stop on disconnect/hidden/blur)', () => {
  it('coalesces rapid bursts and immediately stops on zero, blur, hidden, and dispose', () => {
    vi.useFakeTimers();
    let clock = 100;
    const playEffect = vi.fn().mockResolvedValue('complete');
    const reset = vi.fn().mockResolvedValue('complete');
    const pad = { connected: true, vibrationActuator: { playEffect, reset } };

    const ctrl = new RumbleController({
      coalesceMs: 30,
      durationMs: 250,
      getGamepad: () => pad,
      now: () => clock,
    });
    const unbind = ctrl.bindWindowGuards(window, document);

    // First rumble fires immediately.
    ctrl.set(0.4, 0.2);
    expect(playEffect).toHaveBeenCalledTimes(1);
    expect(playEffect).toHaveBeenLastCalledWith('dual-rumble', {
      duration: 250,
      strongMagnitude: 0.4,
      weakMagnitude: 0.2,
    });

    // Rapid updates inside the 30ms coalesce window collapse into one trailing update.
    clock += 5;
    ctrl.set(0.5, 0.3);
    clock += 5;
    ctrl.set(0.9, 0.8);
    expect(playEffect).toHaveBeenCalledTimes(1);

    clock += 25;
    vi.advanceTimersByTime(30);
    expect(playEffect).toHaveBeenCalledTimes(2);
    expect(playEffect).toHaveBeenLastCalledWith('dual-rumble', {
      duration: 250,
      strongMagnitude: 0.9,
      weakMagnitude: 0.8,
    });

    // Window blur immediately stops active rumble.
    window.dispatchEvent(new Event('blur'));
    expect(reset).toHaveBeenCalledTimes(1);

    // Tab hidden immediately stops active rumble.
    clock += 50;
    ctrl.set(0.6, 0.6);
    expect(playEffect).toHaveBeenCalledTimes(3);
    Object.defineProperty(document, 'hidden', { configurable: true, value: true });
    document.dispatchEvent(new Event('visibilitychange'));
    expect(reset).toHaveBeenCalledTimes(2);
    Object.defineProperty(document, 'hidden', { configurable: true, value: false });

    // Dispose (disconnect) immediately stops active rumble.
    clock += 50;
    ctrl.set(0.7, 0.5);
    ctrl.dispose();
    expect(reset).toHaveBeenCalledTimes(3);
    unbind();
  });
});

describe('1b. a console rumble event holds until the next one', () => {
  it('plays a held strength again until a new event, a stop, or the cap', () => {
    vi.useFakeTimers();
    let t = 0;
    const play = vi.fn();
    const stopAll = vi.fn();
    const hold = new RumbleHold(play, stopAll, 150, 3000, () => t);
    hold.event(0.6, 0.3);
    expect(play).toHaveBeenCalledTimes(1);
    t = 400;
    vi.advanceTimersByTime(400); // past both outputs' own ~250 ms stop
    expect(play.mock.calls.length).toBeGreaterThanOrEqual(3);
    expect(play).toHaveBeenLastCalledWith(0.6, 0.3);
    // a stop ends the hold
    hold.event(0, 0);
    const n = play.mock.calls.length;
    vi.advanceTimersByTime(1000);
    expect(play).toHaveBeenCalledTimes(n);
    // a lost stop: the hold gives up after the cap
    t = 0;
    hold.event(1, 1);
    t = 3200;
    vi.advanceTimersByTime(3200);
    expect(stopAll).toHaveBeenCalled();
    const m = play.mock.calls.length;
    vi.advanceTimersByTime(1000);
    expect(play).toHaveBeenCalledTimes(m);
    vi.useRealTimers();
  });

  it('passes haptics-made rumble straight through (it streams on its own)', () => {
    vi.useFakeTimers();
    const play = vi.fn();
    const hold = new RumbleHold(play, vi.fn(), 150, 3000, () => 0);
    hold.event(0.5, 0.5, 'haptics');
    vi.advanceTimersByTime(1000);
    expect(play).toHaveBeenCalledTimes(1);
    vi.useRealTimers();
  });
});

describe('2. PS5 Touchpad mapping (1920x942) and stage pointer/click controls', () => {
  it('scales pointer coordinates to 1920x942 including letterbox/pillarbox video rect', () => {
    // Exact 16:9 box: corners + center
    const rect = { left: 100, top: 50, width: 1600, height: 900 };
    expect(mapPointerToTouchpad(100, 50, rect, 1920, 1080)).toEqual({ x: 0, y: 0 });
    expect(mapPointerToTouchpad(900, 500, rect, 1920, 1080)).toEqual({
      x: PS5_TOUCHPAD_WIDTH / 2,
      y: PS5_TOUCHPAD_HEIGHT / 2,
    });
    expect(mapPointerToTouchpad(1700, 950, rect, 1920, 1080)).toEqual({
      x: PS5_TOUCHPAD_WIDTH,
      y: PS5_TOUCHPAD_HEIGHT,
    });

    // Pillarboxed 16:9 video inside a wider 2000x900 container (200px bars left & right)
    const wideRect = { left: 0, top: 0, width: 2000, height: 900 };
    expect(mapPointerToTouchpad(200, 0, wideRect, 1920, 1080)).toEqual({ x: 0, y: 0 });
    expect(mapPointerToTouchpad(1800, 900, wideRect, 1920, 1080)).toEqual({
      x: PS5_TOUCHPAD_WIDTH,
      y: PS5_TOUCHPAD_HEIGHT,
    });
  });

  it('sends down/move/up touches and triggers touchpad click on video tap and dedicated button', () => {
    vi.useFakeTimers();
    const sentTouch = vi.fn();
    const sentClick = vi.fn();

    function Harness() {
      const tools = useStagePs5Tools({
        isPlayStationRemote: true,
        sendTouchpad: sentTouch,
        sendTouchpadClick: sentClick,
      });
      return (
        <div>
          <video data-testid="stage-video" {...tools.videoPointerProps} />
          <button type="button" data-testid="tp-click" {...tools.touchpadClickButtonProps}>
            Touchpad click
          </button>
        </div>
      );
    }

    render(<Harness />);
    const video = screen.getByTestId('stage-video') as HTMLVideoElement;
    vi.spyOn(video, 'getBoundingClientRect').mockReturnValue({
      left: 0,
      top: 0,
      width: 1000,
      height: 500,
      right: 1000,
      bottom: 500,
      x: 0,
      y: 0,
      toJSON: () => ({}),
    });

    // Stationary click on video sends down + up + pulses touchpad click
    fireEvent.pointerDown(video, { pointerId: 1, button: 0, clientX: 500, clientY: 250 });
    fireEvent.pointerUp(video, { pointerId: 1, button: 0, clientX: 500, clientY: 250 });

    expect(sentTouch).toHaveBeenNthCalledWith(1, {
      type: 'touchpad',
      action: 'down',
      pointer_id: 1,
      x: 960,
      y: 471,
    });
    expect(sentTouch).toHaveBeenNthCalledWith(2, {
      type: 'touchpad',
      action: 'up',
      pointer_id: 1,
      x: 960,
      y: 471,
    });
    expect(sentClick).toHaveBeenCalledWith(true);
    vi.advanceTimersByTime(100);
    expect(sentClick).toHaveBeenCalledWith(false);

    // Dedicated Touchpad click button supports press-and-hold
    sentClick.mockClear();
    const btn = screen.getByTestId('tp-click');
    fireEvent.pointerDown(btn);
    expect(sentClick).toHaveBeenLastCalledWith(true);
    fireEvent.pointerUp(btn);
    expect(sentClick).toHaveBeenLastCalledWith(false);
    expect(buildTouchpadClickMessage(true).pressed).toBe(true);
  });
});

describe('3. DualSense WebHID (gyro/accel/orient + USB/BT adaptive triggers)', () => {
  it('parses USB (0x01) and Bluetooth (0x31) gyro & accel reports accurately', () => {
    const usbBuf = new ArrayBuffer(63);
    const usbView = new DataView(usbBuf);
    usbView.setInt16(15, 939, true); // ~1 rad/s on gyro X
    usbView.setInt16(23, 8192, true); // +1.0g on accel Y

    const usbSample = parseDualSenseInputReport(DUALSENSE_USB_INPUT_REPORT_ID, usbView);
    expect(usbSample).not.toBeNull();
    expect(usbSample!.gyro[0]).toBeCloseTo(1.0, 2);
    expect(usbSample!.accel[1]).toBeCloseTo(1.0, 3);

    const btBuf = new ArrayBuffer(77);
    const btView = new DataView(btBuf);
    btView.setInt16(16, -939, true); // ~-1 rad/s on gyro X (shifted +1 byte for BT header)
    btView.setInt16(24, 8192, true); // +1.0g on accel Y

    const btSample = parseDualSenseInputReport(DUALSENSE_BT_INPUT_REPORT_ID, btView);
    expect(btSample).not.toBeNull();
    expect(btSample!.gyro[0]).toBeCloseTo(-1.0, 2);
    expect(btSample!.accel[1]).toBeCloseTo(1.0, 3);
  });

  it('integrates orientation quaternion and resets cleanly', () => {
    const filter = new DualSenseOrientationFilter();
    const q0 = filter.update([0, 0, 0], [0, 1, 0], 1000);
    expect(q0).toEqual([0, 0, 0, 1]);
    const q1 = filter.update([2.0, 0, 0], [0, 1, 0], 1050);
    expect(Math.hypot(...q1)).toBeCloseTo(1.0, 5);
    expect(q1[0]).toBeGreaterThan(0.02);
    filter.reset();
    expect(filter.update([0, 0, 0], [0, 1, 0], 2000)).toEqual([0, 0, 0, 1]);
  });

  it('builds valid USB (0x02) and Bluetooth (0x31 + CRC32) adaptive trigger reports', () => {
    const eff = {
      type_left: 0x02,
      type_right: 0x06,
      left: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
      right: [11, 12, 13, 14, 15, 16, 17, 18, 19, 20],
    };

    const usb = buildDualSenseTriggerReport(eff, false);
    expect(usb.reportId).toBe(DUALSENSE_USB_OUTPUT_REPORT_ID);
    expect(usb.data.length).toBe(47);
    expect(usb.data[0]).toBe(0x0c); // right (0x04) | left (0x08)
    expect(usb.data[1]).toBe(0x40); // apply intensity at byte 36 (0x00 = Strong/100%)
    expect(usb.data[10]).toBe(0x06);
    expect(Array.from(usb.data.slice(11, 21))).toEqual(eff.right);
    expect(usb.data[21]).toBe(0x02);
    expect(Array.from(usb.data.slice(22, 32))).toEqual(eff.left);
    expect(usb.data[36]).toBe(0x00);

    const bt = buildDualSenseTriggerReport(eff, true);
    expect(bt.reportId).toBe(DUALSENSE_BT_OUTPUT_REPORT_ID);
    expect(bt.data.length).toBe(77);
    expect(bt.data[0]).toBe(0x02);
    expect(bt.data[1]).toBe(0x0c);
    expect(bt.data[2]).toBe(0x40);
    expect(bt.data[11]).toBe(0x06);
    expect(bt.data[22]).toBe(0x02);
    const expectedCrc = computeDualSenseBtCrc32(
      DUALSENSE_BT_OUTPUT_REPORT_ID,
      bt.data.subarray(0, 73),
    );
    const gotCrc =
      (bt.data[73] | (bt.data[74] << 8) | (bt.data[75] << 16) | (bt.data[76] << 24)) >>> 0;
    // Independent golden vector verified via Python zlib.crc32([0xA2, 0x31, ...body])
    expect(expectedCrc).toBe(0x7b2b7e3e);
    expect(gotCrc).toBe(0x7b2b7e3e);
  });

  it('combines DualSense voice-coil rumble and adaptive triggers without clobbering either', async () => {
    const eff = {
      type_left: 0x02,
      type_right: 0x06,
      left: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
      right: [11, 12, 13, 14, 15, 16, 17, 18, 19, 20],
    };

    const combined = buildDualSenseOutputReport(
      { triggers: eff, rumble: { left: 200, right: 90 } },
      false,
    );
    expect(combined.reportId).toBe(DUALSENSE_USB_OUTPUT_REPORT_ID);
    expect(combined.data[0]).toBe(0x02 | 0x04 | 0x08);
    expect(combined.data[1]).toBe(0x40);
    expect(combined.data[2]).toBe(90); // weak/right motor
    expect(combined.data[3]).toBe(200); // strong/left motor
    expect(combined.data[10]).toBe(0x06);
    expect(combined.data[21]).toBe(0x02);
    expect(combined.data[36]).toBe(0x00); // Strong/100% intensity
    expect(combined.data[38]).toBe(0x04); // firmware >= 0x0224 voice-coil rumble

    const sent: Array<{ reportId: number; data: Uint8Array }> = [];
    const fakeDev: HidDeviceLike = {
      opened: false,
      productName: 'DualSense Wireless Controller',
      vendorId: 0x054c,
      productId: 0x0ce6,
      collections: [],
      open: vi.fn(async () => {
        fakeDev.opened = true;
      }),
      close: vi.fn(async () => {
        fakeDev.opened = false;
      }),
      sendReport: vi.fn(async (reportId: number, data: BufferSource) => {
        const bytes =
          data instanceof Uint8Array ? new Uint8Array(data) : new Uint8Array(data as ArrayBuffer);
        sent.push({ reportId, data: bytes });
      }),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    };

    const session = new DualSenseHidSession(() => {});
    const ok = await session.connect({
      hid: { requestDevice: vi.fn(async () => [fakeDev]) },
    });
    expect(ok).toBe(true);

    // 1) Set adaptive triggers first.
    await session.applyTriggerEffects(eff);
    expect(sent).toHaveLength(1);
    expect(sent[0].data[10]).toBe(0x06);
    expect(sent[0].data[21]).toBe(0x02);

    // 2) Subsequent rumble update MUST keep the active adaptive triggers intact.
    await session.setRumble(0.8, 0.4);
    expect(sent).toHaveLength(2);
    expect(sent[1].data[0]).toBe(0x0e);
    expect(sent[1].data[2]).toBe(Math.round(0.4 * 255));
    expect(sent[1].data[3]).toBe(Math.round(0.8 * 255));
    expect(sent[1].data[10]).toBe(0x06);
    expect(sent[1].data[21]).toBe(0x02);
    expect(sent[1].data[38]).toBe(0x04);

    // 3) Watchdog auto-stops rumble after 200 ms if no further update arrives,
    //    while keeping active adaptive triggers intact.
    vi.useFakeTimers();
    await session.setRumble(0.25, 0.15);
    expect(sent).toHaveLength(3);
    expect(sent[2].data[2]).toBe(Math.round(0.15 * 255));
    expect(sent[2].data[3]).toBe(Math.round(0.25 * 255));
    await vi.advanceTimersByTimeAsync(210);
    expect(sent).toHaveLength(4);
    expect(sent[3].data[2]).toBe(0);
    expect(sent[3].data[3]).toBe(0);
    expect(sent[3].data[10]).toBe(0x06);
    expect(sent[3].data[21]).toBe(0x02);
    vi.useRealTimers();

    // 4) Disconnect resets both rumble (0, 0) and adaptive triggers (mode 0x05 Off).
    await session.disconnect();
    expect(sent).toHaveLength(5);
    expect(sent[4].data[2]).toBe(0);
    expect(sent[4].data[3]).toBe(0);
    expect(sent[4].data[10]).toBe(0x05);
    expect(sent[4].data[21]).toBe(0x05);
  });

  it('encodes 26-byte v2 binary input packets with exact 0..255 analog L2/R2 trigger travel', () => {
    const v1 = new Uint8Array(encodeBinaryInputPacket(0, 0x1000, [100, -200, 300, -400], 7, 2));
    const v2 = new Uint8Array(
      encodeBinaryInputPacketV2(0, 0x1000, [100, -200, 300, -400], 7, 2, 64, 140),
    );
    expect(v1.byteLength).toBe(24);
    expect(v2.byteLength).toBe(26);
    expect(v2[0]).toBe(0x53);
    expect(v2[1]).toBe(0x02);
    // Bytes 2..23 match v1 exactly; bytes 24..25 carry true analog L2/R2 travel.
    expect(Array.from(v2.slice(2, 24))).toEqual(Array.from(v1.slice(2, 24)));
    expect(v2[24]).toBe(64);
    expect(v2[25]).toBe(140);

    // Out-of-range values clamp cleanly into 0..255.
    const clamped = new Uint8Array(encodeBinaryInputPacketV2(0, 0, [0, 0, 0, 0], 8, 2, -10, 999));
    expect(clamped[24]).toBe(0);
    expect(clamped[25]).toBe(255);
  });

  it('degrades cleanly when WebHID is unavailable', async () => {
    expect(isWebHidSupported({})).toBe(false);
    const session = new DualSenseHidSession(() => {});
    expect(await session.connect({})).toBe(false);
    expect(session.connected).toBe(false);
  });
});

describe('4. Measured latency (FrameDisplayLatencyMeter, HUD, and 240 fps flash marker)', () => {
  it('computes rolling median frame arrival -> display latency and ignores invalid samples', () => {
    const meter = new FrameDisplayLatencyMeter();
    expect(meter.medianMs()).toBeNull();
    meter.noteFrame(undefined, 100);
    meter.noteFrame(100, 90); // negative -> ignored
    meter.noteFrame(100, 2000); // >=1000ms -> ignored
    expect(meter.count).toBe(0);

    meter.noteFrame(1000, 1012.5);
    meter.noteFrame(1016, 1031.0);
    meter.noteFrame(1033, 1044.0);
    expect(meter.count).toBe(3);
    expect(meter.medianMs()).toBe(12.5);
  });

  it('bounds the per-frame processing sample window and rejects invalid durations', () => {
    const meter = new FrameDisplayLatencyMeter(100);
    for (let ms = 0; ms <= 100; ms++) meter.noteDuration(ms);
    meter.noteDuration(Number.NaN);
    expect(meter.count).toBe(100);
    expect(meter.percentile(0.95)).toBe(95);
    expect(meter.percentile(0.99)).toBe(99);
  });

  it('shows arrival-to-display latency, zero-copy CUDA indicator, and Latency test toggle in F9 HUD', () => {
    const onToggle = vi.fn();
    render(
      <GameHudLines
        telemetry={{
          rttMs: 1.4,
          decodeMs: 2.1,
          jitterMs: 0.4,
          packetLossPct: 0,
          bitrateKbps: 30200,
          fps: 60,
          framesDropped: 0,
          freezeCount: 0,
          inputLatencyMs: 31,
          inputLatencyP95Ms: 41,
          inputLatencyP99Ms: 51,
          decodeP95Ms: 3,
          decodeP99Ms: 4,
          frameDisplayP99Ms: 19,
          frameDisplayLatencyMs: 11.4,
          host: {
            emu_fps: 60,
            sent_fps: 60,
            target_fps: 60,
            frame_ms: 2.0,
            readback_ms: 0.2,
            scale_ms: 0.0,
            encode_ms: 2.1,
            emu_to_send_ms: 2.4,
            frame_budget_ms: 16.67,
            frames_skipped: 0,
            video_codec: 'hevc',
            encoder: 'hevc_nvenc',
            renderer: 'NVIDIA GeForce GTX 1080',
            zero_copy_active: true,
          },
        }}
        fallback={{}}
        latencyTestOn={false}
        onToggleLatencyTest={onToggle}
      />,
    );

    expect(screen.getByText(/Press to screen 31\.0 ms · p95 41\.0 ms · p99 51\.0 ms/)).toBeTruthy();
    expect(screen.getByText(/Decode p95 3\.0 ms · p99 4\.0 ms/)).toBeTruthy();
    expect(screen.getByText(/Arrival to display 11\.4 ms/)).toBeTruthy();
    expect(screen.getByText(/zero-copy CUDA/)).toBeTruthy();
    expect(screen.getByText('30.2 Mbps')).toBeTruthy();
    const toggle = screen.getByRole('button', { name: 'Latency test' });
    fireEvent.click(toggle);
    expect(onToggle).toHaveBeenCalledTimes(1);
  });

  it('flashes LatencyTestMarker white on button press and returns to READY after 80 ms', () => {
    vi.useFakeTimers();

    function FlashHarness() {
      const tools = useStagePs5Tools({
        isPlayStationRemote: false,
        sendTouchpad: () => {},
        sendTouchpadClick: () => {},
      });
      return (
        <div>
          <button type="button" data-testid="toggle" onClick={tools.toggleLatencyTest}>
            Toggle
          </button>
          <button type="button" data-testid="press" onClick={tools.triggerLatencyFlash}>
            Press
          </button>
          <LatencyTestMarker
            active={tools.latencyTestOn}
            flashing={tools.flashing}
            flashCount={tools.flashCount}
          />
        </div>
      );
    }

    render(<FlashHarness />);
    // Off by default
    expect(document.querySelector('[data-latency-test-marker]')).toBeNull();

    fireEvent.click(screen.getByTestId('toggle'));
    const marker = document.querySelector('[data-latency-test-marker]') as HTMLElement;
    expect(marker).not.toBeNull();
    expect(marker.dataset.flashing).toBe('false');
    expect(marker.textContent).toContain('READY');

    fireEvent.click(screen.getByTestId('press'));
    expect(marker.dataset.flashing).toBe('true');
    expect(marker.textContent).toContain('PRESS');
    expect(marker.textContent).toContain('#1');

    act(() => {
      vi.advanceTimersByTime(90);
    });
    expect(marker.dataset.flashing).toBe('false');
    expect(marker.textContent).toContain('READY');
  });
});
