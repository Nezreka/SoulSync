/**
 * Wave 4: 10-band parametric EQ drawer for Now Playing.
 * Supports per-device profiles (Headphones / Speakers / Car / Studio),
 * built-in + bundled AutoEQ headphone presets, and anti-clipping preamp.
 */

import { canPickOutput } from '@/platform/audio-output';

import {
  applyEqPreset,
  effectivePreampDb,
  EQ_BANDS,
  EQ_DEVICES,
  EQ_PRESETS,
  formatBandFreq,
  setEqAutoPreamp,
  setEqBand,
  setEqDevice,
  setEqEnabled,
  setEqPreamp,
  useEqState,
} from '../../-engine/eq';
import { CloseIcon } from './icons';
import s from './music-view.module.css';

export function EqPanel({ onClose }: { onClose: () => void }) {
  const eq = useEqState();
  const profile = eq.profiles[eq.device];
  const effPreamp = effectivePreampDb(profile);
  const generalPresets = EQ_PRESETS.filter((p) => p.group === 'General');
  const autoEqPresets = EQ_PRESETS.filter((p) => p.group === 'AutoEQ Headphones');

  return (
    <section className={s.eqPanel} aria-label="10-band equalizer" data-eq-panel="true">
      <div className={s.eqHead}>
        <div className={s.eqHeadLeft}>
          <span className={s.eqTitle}>Equalizer</span>
          <label className={s.eqToggle}>
            <input
              type="checkbox"
              checked={profile.enabled}
              onChange={(e) => setEqEnabled(e.target.checked)}
            />
            <span>{profile.enabled ? 'On' : 'Off'}</span>
          </label>
        </div>
        <button type="button" className={s.eqClose} aria-label="Close equalizer" onClick={onClose}>
          <CloseIcon />
        </button>
      </div>

      <div className={s.eqRow}>
        <div
          className={s.eqDevices}
          role="tablist"
          aria-label="Device profile"
          title={canPickOutput() ? 'Each output remembers the profile you pick for it' : undefined}
        >
          {EQ_DEVICES.map((d) => (
            <button
              key={d.id}
              type="button"
              role="tab"
              aria-selected={eq.device === d.id}
              className={s.eqDevBtn}
              onClick={() => setEqDevice(d.id)}
            >
              {d.label}
            </button>
          ))}
        </div>

        <select
          className={s.eqSelect}
          aria-label="EQ preset"
          value={profile.presetId}
          onChange={(e) => applyEqPreset(e.target.value)}
        >
          {profile.presetId === 'custom' ? <option value="custom">Custom</option> : null}
          <optgroup label="Presets">
            {generalPresets.map((p) => (
              <option key={p.id} value={p.id}>
                {p.label}
              </option>
            ))}
          </optgroup>
          <optgroup label="AutoEQ Headphones">
            {autoEqPresets.map((p) => (
              <option key={p.id} value={p.id}>
                {p.label}
              </option>
            ))}
          </optgroup>
        </select>
      </div>

      <div className={s.eqPreampRow}>
        <label className={s.eqPreampLabel}>
          <span>Preamp {effPreamp > 0 ? `+${effPreamp}` : effPreamp} dB</span>
          <input
            type="range"
            min={-12}
            max={6}
            step={0.5}
            value={profile.preampDb}
            onChange={(e) => setEqPreamp(Number(e.target.value))}
          />
        </label>
        <label className={s.eqAutoClip}>
          <input
            type="checkbox"
            checked={profile.autoPreamp}
            onChange={(e) => setEqAutoPreamp(e.target.checked)}
          />
          <span>Prevent clipping</span>
        </label>
        <button type="button" className={s.eqReset} onClick={() => applyEqPreset('flat')}>
          Reset
        </button>
      </div>

      <div className={s.eqBands}>
        {EQ_BANDS.map((freq, i) => {
          const val = profile.gains[i] ?? 0;
          return (
            <label key={freq} className={s.eqBand}>
              <span className={s.eqBandDb}>{val > 0 ? `+${val.toFixed(0)}` : val.toFixed(0)}</span>
              <input
                type="range"
                min={-12}
                max={12}
                step={0.5}
                value={val}
                aria-label={`${formatBandFreq(freq)} Hz`}
                className={s.eqSlider}
                onChange={(e) => setEqBand(i, Number(e.target.value))}
              />
              <span className={s.eqBandFreq}>{formatBandFreq(freq)}</span>
            </label>
          );
        })}
      </div>
    </section>
  );
}
