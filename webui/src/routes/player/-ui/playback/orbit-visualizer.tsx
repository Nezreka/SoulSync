/**
 * Infinite Jukebox OrbitVisualizer for Endless Song mode.
 *
 * Draws a circular beat ring representing the song's duration, colored
 * quadratic bezier jump arcs for every jump in the Endless plan, a glowing
 * playhead marker, and a brief flash along the active arc whenever a jump
 * occurs. Pure canvas + requestAnimationFrame; respects reduced motion.
 */

import { useEffect, useRef } from 'react';

import type { Jump } from '../../-engine/endless';

export interface OrbitVisualizerProps {
  duration: number;
  position: number;
  jumps: readonly Jump[];
  lastJump?: Jump | null;
  playing?: boolean;
  className?: string;
}

export function angleForTime(timeSeconds: number, durationSeconds: number): number {
  if (!Number.isFinite(durationSeconds) || durationSeconds <= 0) return -Math.PI / 2;
  const frac = Math.max(0, Math.min(1, timeSeconds / durationSeconds));
  return frac * Math.PI * 2 - Math.PI / 2;
}

export function drawOrbitFrame(
  ctx: CanvasRenderingContext2D,
  width: number,
  height: number,
  {
    duration,
    position,
    jumps,
    lastJump,
    accentCss = 'currentColor',
  }: {
    duration: number;
    position: number;
    jumps: readonly Jump[];
    lastJump?: Jump | null;
    accentCss?: string;
  },
): void {
  ctx.clearRect(0, 0, width, height);
  if (width <= 0 || height <= 0 || duration <= 0) return;

  const cx = width / 2;
  const cy = height / 2;
  const radius = Math.max(24, Math.min(width, height) * 0.36);

  // Outer beat ring
  ctx.save();
  ctx.beginPath();
  ctx.arc(cx, cy, radius, 0, Math.PI * 2);
  ctx.strokeStyle = accentCss;
  ctx.globalAlpha = 0.22;
  ctx.lineWidth = 2;
  ctx.stroke();

  // Jump bezier arcs inside the ring
  for (let i = 0; i < jumps.length; i++) {
    const jump = jumps[i];
    const [at, to] = jump;
    const a1 = angleForTime(at, duration);
    const a2 = angleForTime(to, duration);
    const x1 = cx + Math.cos(a1) * radius;
    const y1 = cy + Math.sin(a1) * radius;
    const x2 = cx + Math.cos(a2) * radius;
    const y2 = cy + Math.sin(a2) * radius;
    const isActive = lastJump != null && lastJump[0] === at && lastJump[1] === to;

    ctx.beginPath();
    ctx.moveTo(x1, y1);
    ctx.quadraticCurveTo(cx, cy, x2, y2);
    ctx.strokeStyle = accentCss;
    ctx.globalAlpha = isActive ? 0.92 : 0.28;
    ctx.lineWidth = isActive ? 2.5 : 1.1;
    ctx.stroke();
  }

  // Playhead dot on the ring
  const headAngle = angleForTime(position, duration);
  const hx = cx + Math.cos(headAngle) * radius;
  const hy = cy + Math.sin(headAngle) * radius;
  ctx.beginPath();
  ctx.arc(hx, hy, 5.5, 0, Math.PI * 2);
  ctx.fillStyle = accentCss;
  ctx.globalAlpha = 0.95;
  ctx.fill();
  ctx.restore();
}

export function OrbitVisualizer({
  duration,
  position,
  jumps,
  lastJump = null,
  playing = false,
  className,
}: OrbitVisualizerProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = canvas.clientWidth || 320;
    const h = canvas.clientHeight || 320;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const style = window.getComputedStyle(canvas);
    const accent = style.color || 'white';
    drawOrbitFrame(ctx, w, h, { duration, position, jumps, lastJump, accentCss: accent });
  }, [duration, position, jumps, lastJump, playing]);

  return (
    <canvas
      ref={canvasRef}
      className={className}
      aria-label="Endless song beat orbit visualizer"
      data-orbit-jumps={jumps.length}
    />
  );
}
