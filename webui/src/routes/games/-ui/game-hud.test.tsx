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

  it('marks a game the server runs below its console rate', () => {
    const { container } = render(
      <GameHudLines telemetry={{ ...browser, host: { ...host, emu_fps: 12 } }} fallback={{}} />,
    );
    expect(container.querySelector('[data-hud="game"]')?.getAttribute('data-slow')).toBe('true');
  });

  it('shows the browser side alone before the host answers', () => {
    const { container } = render(<GameHudLines telemetry={null} fallback={{ rtt_ms: 4 }} />);
    expect(container.textContent).toContain('RTT 4 ms');
    expect(container.querySelector('[data-hud="game"]')).toBeNull();
  });
});
