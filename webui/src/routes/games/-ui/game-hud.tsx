/**
 * The play screen's telemetry HUD (F9): the game host's side and the
 * browser's, live. "runs slow" has two causes that look the same on screen:
 * the server not emulating at full speed (the host's fps, its frame time
 * against the frame's budget) or the stream not getting through (what the
 * browser receives, drops and freezes on). each line says which.
 */

import type { LiveTelemetry } from './use-games-webrtc';

const ms = (v: number | null | undefined) => (v == null ? '–' : `${Number(v).toFixed(1)} ms`);
const fps = (v: number | null | undefined) => (v == null ? '–' : `${Number(v).toFixed(1)}`);

export function GameHudLines({
  telemetry,
  fallback,
  latencyTestOn,
  onToggleLatencyTest,
}: {
  telemetry: LiveTelemetry | null;
  /** what the session last stored, before the first live sample */
  fallback: { rtt_ms?: number; decode_ms?: number; jitter_ms?: number; packet_loss_pct?: number };
  latencyTestOn?: boolean;
  onToggleLatencyTest?: () => void;
}) {
  const host = telemetry?.host ?? null;
  const slow =
    host?.emu_fps != null && host.target_fps != null && host.emu_fps < host.target_fps * 0.9;
  return (
    <>
      {host ? (
        <>
          <span data-hud="game" data-slow={slow ? 'true' : undefined}>
            Game {fps(host.emu_fps)} / {fps(host.target_fps)} fps
          </span>
          <span data-hud="frame">
            Frame {ms(host.frame_ms)} of {ms(host.frame_budget_ms)} · readback{' '}
            {ms(host.readback_ms)}
            {host.scale_ms != null ? ` · scale ${ms(host.scale_ms)}` : ''} · encode{' '}
            {ms(host.encode_ms)}
            {host.emu_to_send_ms != null ? ` · pipeline ${ms(host.emu_to_send_ms)}` : ''}
          </span>
          <span data-hud="sent">
            Sent {fps(host.sent_fps)} fps
            {host.stream_width && host.stream_height
              ? ` · ${host.stream_width}×${host.stream_height}`
              : ''}
            {host.frames_skipped ? ` · ${host.frames_skipped} skipped` : ''}
          </span>
          <span data-hud="gpu">
            {(host.video_codec || 'h264').toUpperCase()} ·{' '}
            {(host.encoder || '–').replace(/^(?:h264|hevc)_/, '').toUpperCase()}
            {host.zero_copy_active ? ' (zero-copy CUDA)' : ''} ·{' '}
            {(host.renderer || '–').split(' / ')[0].replace('/PCIe/SSE2', '')}
          </span>
          {host.bitrate_kbps != null ? (
            <span data-hud="rate">
              Sending {(host.bitrate_kbps / 1000).toFixed(1)}
              {host.bitrate_ceiling_kbps && host.bitrate_kbps < host.bitrate_ceiling_kbps
                ? ` of ${(host.bitrate_ceiling_kbps / 1000).toFixed(1)}`
                : ''}{' '}
              Mbps{host.bitrate_fixed ? ' (fixed)' : ''} · {host.keyframes_sent ?? 0} keyframes
              {host.intra_refresh ? ' (intra refresh)' : ''}
            </span>
          ) : null}
          {host.waiting_for_viewer ? <span>Waiting for the stream</span> : null}
          {host.paused ? <span>Paused</span> : null}
        </>
      ) : null}
      {telemetry?.inputLatencyMs != null ? (
        <span data-hud="input">
          Press to screen {ms(telemetry.inputLatencyMs)}
          {telemetry.inputLatencyP90Ms != null
            ? ` (slowest 10% ${ms(telemetry.inputLatencyP90Ms)})`
            : ''}
        </span>
      ) : null}
      {telemetry?.frameDisplayLatencyMs != null ? (
        <span data-hud="frame-display">
          Arrival to display {ms(telemetry.frameDisplayLatencyMs)}
        </span>
      ) : null}
      {telemetry?.audioBufferMs != null || telemetry?.videoBufferMs != null ? (
        <span data-hud="buffers">
          Buffered: sound {ms(telemetry?.audioBufferMs)} · picture {ms(telemetry?.videoBufferMs)}
        </span>
      ) : null}
      <span data-hud="received">
        Received {telemetry ? fps(telemetry.fps) : '–'} fps
        {telemetry?.framesDropped ? ` · ${telemetry.framesDropped} dropped` : ''}
        {telemetry?.freezeCount ? ` · ${telemetry.freezeCount} freezes` : ''}
      </span>
      <span>Decode {telemetry?.decodeMs ?? fallback.decode_ms ?? 0} ms</span>
      <span>{((telemetry?.bitrateKbps ?? 0) / 1000).toFixed(1)} Mbps</span>
      <span>
        RTT {telemetry?.rttMs ?? fallback.rtt_ms ?? 0} ms · jitter{' '}
        {telemetry?.jitterMs ?? fallback.jitter_ms ?? 0} ms · loss{' '}
        {telemetry?.packetLossPct ?? fallback.packet_loss_pct ?? 0}%
      </span>
      {onToggleLatencyTest ? (
        <button
          type="button"
          data-hud="latency-test-toggle"
          title="Show a corner marker that flashes white on button press so you can film at 240 fps to measure true input-to-screen latency"
          onClick={onToggleLatencyTest}
          style={{
            pointerEvents: 'auto',
            cursor: 'pointer',
            padding: '2px 8px',
            borderRadius: 4,
            border: '1px solid rgba(255,255,255,0.35)',
            background: latencyTestOn ? 'rgba(255,255,255,0.9)' : 'rgba(255,255,255,0.12)',
            color: latencyTestOn ? '#000' : 'inherit',
            fontFamily: 'inherit',
            fontSize: 'inherit',
            fontWeight: 700,
          }}
        >
          {latencyTestOn ? 'Latency test: ON' : 'Latency test'}
        </button>
      ) : null}
    </>
  );
}
