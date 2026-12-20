/**
 * High-contrast flash marker for 240 fps camera input-to-photon measurement.
 *
 * When Latency Test mode is enabled in the F9 HUD, pressing any controller
 * button or mapped keyboard key flips the marker from solid black to bright
 * white for 80 ms (~19 frames at 240 fps) so a high-speed phone recording can
 * time input-to-screen and stream reaction accurately.
 */

export function LatencyTestMarker({
  active,
  flashing,
  flashCount,
}: {
  active: boolean;
  flashing: boolean;
  flashCount: number;
}) {
  if (!active) return null;
  return (
    <div
      data-latency-test-marker
      data-flashing={flashing ? 'true' : 'false'}
      aria-label={flashing ? 'Latency test flash active' : 'Latency test ready'}
      style={{
        position: 'absolute',
        top: 12,
        right: 12,
        width: 96,
        height: 96,
        borderRadius: 6,
        border: '2px solid rgba(255,255,255,0.65)',
        backgroundColor: flashing ? '#ffffff' : '#000000',
        color: flashing ? '#000000' : '#ffffff',
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        justifyContent: 'center',
        fontFamily: 'var(--font-mono, monospace)',
        fontSize: 12,
        fontWeight: 700,
        pointerEvents: 'none',
        zIndex: 20,
        userSelect: 'none',
      }}
    >
      <span>{flashing ? 'PRESS' : 'READY'}</span>
      <span style={{ fontSize: 10, opacity: 0.75 }}>#{flashCount}</span>
    </div>
  );
}
