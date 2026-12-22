/**
 * USB & Bluetooth Controller Inspector + Live Input Tester modal.
 * Shared across /player/games library, game detail, and the full-screen play stage.
 */

import g from './games-player.module.css';
import { styles as k } from './kit';
import { StickCalibration } from './stick-calibration';
import { useGameControllers } from './use-game-controllers';

const BUTTON_LABELS = [
  'A / Cross',
  'B / Circle',
  'X / Square',
  'Y / Triangle',
  'LB / L1',
  'RB / R1',
  'LT / L2',
  'RT / R2',
  'Select / Share',
  'Start / Options',
  'L3',
  'R3',
  'D-Up',
  'D-Down',
  'D-Left',
  'D-Right',
];

const KEYBOARD_BINDINGS: ReadonlyArray<readonly [string, string]> = [
  ['D-Pad', 'Arrows / WASD'],
  ['B (Bottom)', 'Z'],
  ['A (Right)', 'X'],
  ['Y (Left)', 'A'],
  ['X (Top)', 'C'],
  ['L / R', 'Q / E'],
  ['Start', 'Enter'],
  ['Select', 'Shift'],
];

export function ControllerModal({ onClose }: { onClose: () => void }) {
  const { controllers, activeController, setSelectedIndex, liveInput, testRumble } =
    useGameControllers({ monitorLiveInput: true });

  return (
    <div
      className={g.modalBackdrop}
      role="dialog"
      aria-modal="true"
      aria-label="Controllers and input"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className={g.modalCard}>
        <div className={g.modalHead}>
          <h2>Controllers &amp; Input</h2>
          <button type="button" className={k.btn} onClick={onClose} data-nav>
            Close
          </button>
        </div>

        <p style={{ margin: 0, color: 'var(--pl-text-2)', fontSize: 'calc(var(--u) * 0.88)' }}>
          Connect any controller over USB or Bluetooth to this device (DualSense, DualShock 4, Xbox
          Wireless, Switch Pro, 8BitDo, or any standard gamepad) and press any button to wake it.
        </p>

        {controllers.length > 0 ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 'calc(var(--u) * 0.65)' }}>
            {controllers.map((pad) => {
              const isActive = activeController?.index === pad.index;
              return (
                <div
                  key={pad.index}
                  className={g.padCard}
                  data-active={isActive ? 'true' : undefined}
                >
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      gap: 'calc(var(--u) * 0.6)',
                      flexWrap: 'wrap',
                    }}
                  >
                    <div>
                      <div style={{ fontWeight: 700, color: 'var(--pl-text)' }}>
                        P{pad.index + 1} · {pad.name}
                      </div>
                      <div style={{ fontSize: 'calc(var(--u) * 0.78)', color: 'var(--pl-text-3)' }}>
                        {pad.transport === 'bluetooth'
                          ? 'Bluetooth'
                          : pad.transport === 'wireless'
                            ? 'Bluetooth / Wireless'
                            : 'USB Wired'}{' '}
                        · {pad.mapping} mapping · {pad.buttonsCount} buttons · {pad.axesCount} axes
                      </div>
                    </div>
                    <div style={{ display: 'flex', gap: 'calc(var(--u) * 0.45)' }}>
                      {!isActive ? (
                        <button
                          type="button"
                          className={k.btn}
                          onClick={() => setSelectedIndex(pad.index)}
                          data-nav
                        >
                          Use as active
                        </button>
                      ) : null}
                      {pad.hasRumble ? (
                        <button
                          type="button"
                          className={k.btn}
                          onClick={() => testRumble(pad.index)}
                          data-nav
                        >
                          Test rumble
                        </button>
                      ) : null}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        ) : (
          <div className={g.padCard}>
            <strong style={{ color: 'var(--pl-text)' }}>No controller detected yet</strong>
            <span style={{ fontSize: 'calc(var(--u) * 0.82)', color: 'var(--pl-text-3)' }}>
              Plug in a USB controller or pair a Bluetooth controller in your OS settings, then
              press any button. Keyboard controls are always active as a fallback.
            </span>
          </div>
        )}

        {activeController && liveInput ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 'calc(var(--u) * 0.55)' }}>
            <div
              style={{
                fontSize: 'calc(var(--u) * 0.8)',
                fontWeight: 700,
                color: 'var(--pl-text-2)',
              }}
            >
              Live input test ({activeController.name})
            </div>
            <div className={g.buttonTester}>
              {BUTTON_LABELS.map((label, idx) => (
                <span
                  key={label}
                  className={g.btnChip}
                  data-pressed={liveInput.buttons[idx] ? 'true' : undefined}
                >
                  {label}
                </span>
              ))}
            </div>
            <div style={{ fontSize: 'calc(var(--u) * 0.78)', color: 'var(--pl-text-3)' }}>
              Left stick: ({liveInput.axes[0].toFixed(2)}, {liveInput.axes[1].toFixed(2)}) · Right
              stick: ({liveInput.axes[2].toFixed(2)}, {liveInput.axes[3].toFixed(2)})
            </div>
            <StickCalibration
              key={activeController.id + activeController.index}
              index={activeController.index}
            />
          </div>
        ) : null}

        <div style={{ display: 'flex', flexDirection: 'column', gap: 'calc(var(--u) * 0.45)' }}>
          <div
            style={{ fontSize: 'calc(var(--u) * 0.8)', fontWeight: 700, color: 'var(--pl-text-2)' }}
          >
            Keyboard controls
          </div>
          <div className={g.kbdGrid}>
            {KEYBOARD_BINDINGS.map(([action, keyLabel]) => (
              <div key={action} className={g.kbdItem}>
                <span>{action}</span>
                <kbd>{keyLabel}</kbd>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
