import { render } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { angleForTime, drawOrbitFrame, OrbitVisualizer } from './orbit-visualizer';

describe('OrbitVisualizer', () => {
  it('maps song times to ring angles starting at 12 o-clock', () => {
    expect(angleForTime(0, 200)).toBeCloseTo(-Math.PI / 2, 5);
    expect(angleForTime(100, 200)).toBeCloseTo(Math.PI / 2, 5);
    expect(angleForTime(200, 200)).toBeCloseTo(1.5 * Math.PI, 5);
  });

  it('draws the outer ring, every jump bezier arc, and the playhead', () => {
    const calls: string[] = [];
    const ctx = {
      clearRect: vi.fn(() => calls.push('clear')),
      save: vi.fn(),
      restore: vi.fn(),
      beginPath: vi.fn(),
      arc: vi.fn(() => calls.push('arc')),
      moveTo: vi.fn(),
      quadraticCurveTo: vi.fn(() => calls.push('quad')),
      stroke: vi.fn(),
      fill: vi.fn(() => calls.push('fill')),
      strokeStyle: '',
      fillStyle: '',
      globalAlpha: 1,
      lineWidth: 1,
    } as unknown as CanvasRenderingContext2D;

    drawOrbitFrame(ctx, 300, 300, {
      duration: 240,
      position: 60,
      jumps: [
        [30, 120, 0.03],
        [150, 45, 0.03],
      ],
      lastJump: [30, 120, 0.03],
    });

    expect(calls.filter((c) => c === 'quad')).toHaveLength(2);
    expect(calls.filter((c) => c === 'arc')).toHaveLength(2); // ring + playhead
    expect(calls).toContain('fill');
  });

  it('renders canvas element with jump count attribute', () => {
    const { container } = render(
      <OrbitVisualizer duration={200} position={25} jumps={[[20, 80, 0.03]]} playing />,
    );
    const canvas = container.querySelector('canvas');
    expect(canvas?.getAttribute('data-orbit-jumps')).toBe('1');
  });
});
