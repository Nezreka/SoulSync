import { cleanup, render } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { GameHudLines } from './game-hud';

afterEach(cleanup);

const host = {
  emu_fps: 59.9,
  sent_fps: 59.8,
  target_fps: 59.94,
  frame_ms: 6,
  readback_ms: 3,
  encode_ms: 4.4,
  frame_budget_ms: 16.68,
  frames_skipped: 0,
  encoder: 'h264_nvenc',
  renderer: 'NVIDIA GeForce GTX 1080/PCIe/SSE2 / OpenGL 3.3.0',
};
const browser = {
  rttMs: 2,
  decodeMs: 1.5,
  jitterMs: 0.4,
  packetLossPct: 0,
  bitrateKbps: 14800,
  fps: 59.1,
  framesDropped: 0,
  freezeCount: 0,
};

describe('the play HUD shows both sides', () => {
  it("the host's frame rate and times beside what the browser gets", () => {
    const { container } = render(<GameHudLines telemetry={{ ...browser, host }} fallback={{}} />);
    const text = container.textContent ?? '';
    expect(text).toContain('Game 59.9 / 59.9 fps');
    expect(text).toContain('Frame 6.0 ms of 16.7 ms');
    expect(text).toContain('NVENC · NVIDIA GeForce GTX 1080');
    expect(text).toContain('Received 59.1 fps');
    expect(text).toContain('14.8 Mbps');
    expect(container.querySelector('[data-slow]')).toBeNull();
  });

  it('names a PC’s picture and sound', () => {
    const remote = {
      video_codec: 'hevc',
      upstream_rtt_ms: 1,
      host_latency_ms: 8,
      upstream_frames_lost: 0,
      sent_kbps: 72000,
      width: 3840,
      height: 2160,
    };
    const line = (more: object) =>
      render(
        <GameHudLines telemetry={null} fallback={{}} remote={{ ...remote, ...more }} />,
      ).container.querySelector('[data-hud="remote"]')?.textContent;
    expect(line({ hdr: true, channels: 6 })).toContain('HEVC · 3840×2160 HDR · 5.1 sound');
    expect(line({ channels: undefined })).toMatch(/^HEVC · 3840×2160 · server to it/);
  });

  it('marks a game the server runs below its console rate', () => {
    const { container } = render(
      <GameHudLines telemetry={{ ...browser, host: { ...host, emu_fps: 12 } }} fallback={{}} />,
    );
    expect(container.querySelector('[data-hud="game"]')?.getAttribute('data-slow')).toBe('true');
  });

  it('shows press to screen, the buffers and what the host sends', () => {
    const { container } = render(
      <GameHudLines
        telemetry={{
          ...browser,
          inputLatencyMs: 38.5,
          inputLatencyP90Ms: 51,
          audioBufferMs: 22,
          videoBufferMs: 4,
          host: {
            ...host,
            bitrate_kbps: 6000,
            bitrate_ceiling_kbps: 8000,
            keyframes_sent: 2,
            intra_refresh: true,
          },
        }}
        fallback={{}}
      />,
    );
    const text = container.textContent ?? '';
    expect(text).toContain('Press to screen 38.5 ms (slowest 10% 51.0 ms)');
    expect(text).toContain('Buffered: sound 22.0 ms · picture 4.0 ms');
    expect(text).toContain('Sending 6.0 of 8.0 Mbps · 2 keyframes (intra refresh)');
  });

  it('says when the encoder keeps a fixed bitrate', () => {
    const { container } = render(
      <GameHudLines
        telemetry={{
          ...browser,
          host: { ...host, bitrate_kbps: 8000, bitrate_ceiling_kbps: 8000, bitrate_fixed: true },
        }}
        fallback={{}}
      />,
    );
    expect(container.textContent ?? '').toContain('Sending 8.0 Mbps (fixed)');
  });

  it('shows the browser side alone before the host answers', () => {
    const { container } = render(<GameHudLines telemetry={null} fallback={{ rtt_ms: 4 }} />);
    expect(container.textContent).toContain('RTT 4 ms');
    expect(container.querySelector('[data-hud="game"]')).toBeNull();
  });

  it('shows scale/pipeline timings, HEVC codec, and integer-scaled resolution', () => {
    const { container } = render(
      <GameHudLines
        telemetry={{
          ...browser,
          host: {
            ...host,
            scale_ms: 0.4,
            emu_to_send_ms: 5.1,
            video_codec: 'hevc',
            encoder: 'hevc_nvenc',
            stream_width: 768,
            stream_height: 672,
          },
        }}
        fallback={{}}
      />,
    );
    const text = container.textContent ?? '';
    expect(text).toContain('scale 0.4 ms');
    expect(text).toContain('pipeline 5.1 ms');
    expect(text).toContain('768×672');
    expect(text).toContain('HEVC · NVENC');
  });
});

it('keeps remote transport timing separate from an emulated input acknowledgement', () => {
  const { container } = render(
    <GameHudLines
      telemetry={{
        ...browser,
        host: null,
        route: 'Relay UDP',
        bridgeFrameMs: 24,
        bridgeFrameP95Ms: 42,
        bridgeFrameP99Ms: 56,
        submittedFps: 120,
        callbackFps: 60,
        frameGapP95Ms: 16.7,
        newDrops: 1,
      }}
      fallback={{}}
    />,
  );
  expect(container.textContent).toContain('Relay UDP');
  expect(container.textContent).toContain('p95 42');
  expect(container.textContent).toContain('p99 56');
  expect(container.textContent).toContain('Callback interval p95');
  expect(container.textContent).toContain('compositor 120.0 fps · 60.0 callbacks/s');
  expect(container.querySelector('[data-hud="bridge-frame"]')).not.toBeNull();
  expect(container.querySelector('[data-hud="input"]')).toBeNull();
});
