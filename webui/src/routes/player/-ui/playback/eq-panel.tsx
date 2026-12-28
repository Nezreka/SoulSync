/**
 * the equalizer, over now playing in /player and over the dock's theater
 * (features/equalizer/host.tsx). ten sliders and presets, or a curve of
 * one's own: a headphone's file, bands to drag, kept per person (#3059).
 */

import { type DragEvent, type KeyboardEvent, useEffect, useRef, useState } from 'react';

import { canPickOutput } from '@/platform/audio-output';

import {
  addCurve,
  applyEqPreset,
  bandsOfGains,
  curvePresetId,
  dropCurve,
  editCurve,
  effectivePreampDb,
  EQ_BANDS,
  EQ_DEVICES,
  EQ_PRESETS,
  type EqProfile,
  eqName,
  formatBandFreq,
  playCurve,
  refreshCurves,
  setEqAutoPreamp,
  setEqBand,
  setEqDevice,
  setEqEnabled,
  setEqPreamp,
  useEqState,
} from '../../-engine/eq';
import { type EqCurve, useEqCurves } from '../../-engine/eq-curves';
import {
  type EqFilter,
  type EqKind,
  hasGain,
  MAX_FILTERS,
  parsePeq,
  peqText,
} from '../../-engine/peq';
import { EffectDials } from './effect-dials';
import { EqGraph } from './eq-graph';
import { Headphones } from './eq-headphones';
import s from './eq-panel.module.css';
import { CloseIcon } from './icons';

const KINDS: readonly [EqKind, string][] = [
  ['peak', 'Peak'],
  ['lowshelf', 'Low shelf'],
  ['highshelf', 'High shelf'],
  ['lowpass', 'Low pass'],
  ['highpass', 'High pass'],
  ['notch', 'Notch'],
];
const NOT_ONE =
  "There's no equalizer in that. The file should have lines like “Filter 1: ON PK Fc 100 Hz Gain 3 dB Q 1.4”.";
const MAX_FILE = 256 * 1024;

/** a file's or a paste's curve, in the list and on. what to say about it */
function take(text: string, name: string): { ok: boolean; said: string | null } {
  const got = parsePeq(text);
  if (!got) return { ok: false, said: NOT_ONE };
  addCurve(name, got.preampDb, got.filters);
  if (!got.skipped) return { ok: true, said: null };
  const lines = got.skipped === 1 ? '1 line was' : `${got.skipped} lines were`;
  return { ok: true, said: `${lines} left out: a kind of filter that can't be played here.` };
}

const nameOf = (file: string) => file.replace(/\.[a-z0-9]{1,5}$/i, '').replace(/_+/g, ' ');

function saveFile(curve: EqCurve) {
  const url = URL.createObjectURL(
    new Blob([peqText(curve.preampDb, curve.filters)], { type: 'text/plain' }),
  );
  const a = document.createElement('a');
  a.href = url;
  a.download = `${curve.name.replace(/[\\/:*?"<>|]+/g, ' ').trim() || 'equalizer'}.txt`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** a number that's typed: it counts once you're done, or with the arrow keys */
function NumberBox(props: {
  value: number;
  label: string;
  step: (value: number, up: boolean) => number;
  onValue: (value: number) => void;
  disabled?: boolean;
}) {
  const { value, label, step, onValue, disabled } = props;
  const [text, setText] = useState<string | null>(null);
  const done = () => {
    const n = Number((text ?? '').replace(',', '.'));
    if (text !== null && text.trim() && Number.isFinite(n)) onValue(n);
    setText(null);
  };
  return (
    <input
      className={s.number}
      inputMode="decimal"
      autoComplete="off"
      aria-label={label}
      disabled={disabled}
      value={disabled ? '' : (text ?? String(value))}
      onChange={(e) => setText(e.target.value)}
      onFocus={(e) => e.target.select()}
      onBlur={done}
      onKeyDown={(e) => {
        if (e.key === 'Enter') done();
        if (e.key !== 'ArrowUp' && e.key !== 'ArrowDown') return;
        e.preventDefault();
        setText(null);
        onValue(step(value, e.key === 'ArrowUp'));
      }}
    />
  );
}

function Bands(props: {
  filters: EqFilter[];
  picked: number | null;
  onPick: (i: number) => void;
  onBand: (i: number, change: Partial<EqFilter>) => void;
  onRemove: (i: number) => void;
  onAdd: () => void;
}) {
  const { filters, picked, onPick, onBand, onRemove, onAdd } = props;
  const rows = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (picked === null) return;
    rows.current?.children[picked]?.scrollIntoView?.({ block: 'nearest' });
  }, [picked]);
  return (
    <>
      <div className={s.rowHead} aria-hidden="true">
        <span>Band</span>
        <span>Kind</span>
        <span>Hz</span>
        <span>Gain dB</span>
        <span>Width Q</span>
        <span />
      </div>
      <div className={s.rows} ref={rows}>
        {filters.map((f, i) => {
          const n = `Band ${i + 1}`;
          return (
            <div
              key={i}
              className={s.row}
              role="group"
              aria-label={n}
              data-off={f.on ? undefined : 'true'}
              data-picked={picked === i ? 'true' : undefined}
              onFocus={() => onPick(i)}
            >
              <label className={s.rowOn}>
                <input
                  type="checkbox"
                  checked={f.on}
                  aria-label={`${n} on`}
                  onChange={(e) => onBand(i, { on: e.target.checked })}
                />
                <span>{i + 1}</span>
              </label>
              <select
                className={s.select}
                aria-label={`${n} kind`}
                value={f.kind}
                onChange={(e) => onBand(i, { kind: e.target.value as EqKind })}
              >
                {KINDS.map(([id, label]) => (
                  <option key={id} value={id}>
                    {label}
                  </option>
                ))}
              </select>
              <NumberBox
                value={f.freq}
                label={`${n} frequency in Hz`}
                step={(v, up) => Number((v * (up ? 1.0595 : 1 / 1.0595)).toPrecision(3))}
                onValue={(freq) => onBand(i, { freq })}
              />
              <NumberBox
                value={f.gain}
                label={`${n} gain in dB`}
                step={(v, up) => Number((v + (up ? 0.5 : -0.5)).toFixed(2))}
                disabled={!hasGain(f.kind)}
                onValue={(gain) => onBand(i, { gain })}
              />
              <NumberBox
                value={f.q}
                label={`${n} width as Q`}
                step={(v, up) => Number((v + (up ? 0.1 : -0.1)).toFixed(3))}
                onValue={(q) => onBand(i, { q })}
              />
              <button
                type="button"
                className={s.remove}
                aria-label={`Remove band ${i + 1}`}
                onClick={() => onRemove(i)}
              >
                <CloseIcon />
              </button>
            </div>
          );
        })}
      </div>
      {filters.length < MAX_FILTERS ? (
        <button type="button" className={s.button} onClick={onAdd}>
          Add a band
        </button>
      ) : null}
    </>
  );
}

function CurveEditor({ curve, on }: { curve: EqCurve; on: boolean }) {
  const [picked, setPicked] = useState<number | null>(null);
  const [sure, setSure] = useState(false);
  const [name, setName] = useState<string | null>(null);
  const { filters } = curve;
  const onBand = (i: number, change: Partial<EqFilter>) =>
    editCurve({ filters: filters.map((f, n) => (n === i ? { ...f, ...change } : f)) });
  const rename = () => {
    if (name?.trim()) editCurve({ name: name.trim().replace(/\s+/g, ' ') });
    setName(null);
  };
  return (
    <>
      <div className={s.curveHead}>
        <input
          className={s.name}
          aria-label="Name of this curve"
          maxLength={80}
          value={name ?? curve.name}
          onChange={(e) => setName(e.target.value)}
          onBlur={rename}
          onKeyDown={(e) => {
            if (e.key === 'Enter') e.currentTarget.blur();
          }}
        />
        <button type="button" className={s.button} onClick={() => saveFile(curve)}>
          Save as a file
        </button>
        <button
          type="button"
          className={s.button}
          data-sure={sure ? 'true' : undefined}
          onBlur={() => setSure(false)}
          onClick={() => (sure ? dropCurve() : setSure(true))}
        >
          {sure ? 'Delete it?' : 'Delete'}
        </button>
      </div>
      <EqGraph filters={filters} on={on} onBand={onBand} picked={picked} onPick={setPicked} />
      <Bands
        filters={filters}
        picked={picked}
        onPick={setPicked}
        onBand={onBand}
        onRemove={(i) => {
          setPicked(null);
          editCurve({ filters: filters.filter((_, n) => n !== i) });
        }}
        onAdd={() => {
          editCurve({
            filters: [...filters, { on: true, kind: 'peak', freq: 1000, gain: 0, q: 1.41 }],
          });
          setPicked(filters.length);
        }}
      />
    </>
  );
}

function Sliders({ profile }: { profile: EqProfile }) {
  return (
    <>
      <EqGraph filters={bandsOfGains(profile.gains)} on={profile.enabled} />
      <div className={s.bands}>
        {EQ_BANDS.map((freq, i) => {
          const val = profile.gains[i] ?? 0;
          return (
            <label key={freq} className={s.band}>
              <span className={s.bandDb}>{val > 0 ? `+${val.toFixed(0)}` : val.toFixed(0)}</span>
              <input
                type="range"
                min={-12}
                max={12}
                step={0.5}
                value={val}
                aria-label={`${formatBandFreq(freq)} Hz`}
                className={s.slider}
                onChange={(e) => setEqBand(i, Number(e.target.value))}
              />
              <span className={s.bandFreq}>{formatBandFreq(freq)}</span>
            </label>
          );
        })}
      </div>
    </>
  );
}

export function EqPanel({ onClose, className }: { onClose: () => void; className?: string }) {
  const eq = useEqState();
  const { curves, unsaved } = useEqCurves();
  const profile = eq.profiles[eq.device];
  const curve = profile.curve ?? null;
  const effPreamp = effectivePreampDb(profile);
  const preamp = curve ? curve.preampDb : profile.preampDb;
  const [said, setSaid] = useState<string | null>(null);
  const [paste, setPaste] = useState<string | null>(null);
  const [finding, setFinding] = useState(false);
  const [over, setOver] = useState(false);
  const file = useRef<HTMLInputElement>(null);

  useEffect(() => void refreshCurves(), []);

  const open = async (f: File | undefined) => {
    if (!f) return;
    const text = f.size > MAX_FILE ? '' : await f.text().catch(() => '');
    setSaid(take(text, nameOf(f.name)).said);
  };
  const drop = (e: DragEvent) => {
    e.preventDefault();
    setOver(false);
    void open(e.dataTransfer.files[0]);
  };
  // the one that's on may not be in the list: another person's, on this browser
  const mine = curve && !curves.some((c) => c.id === curve.id) ? [curve, ...curves] : curves;
  const pick = (id: string) => {
    setSaid(null);
    const own = mine.find((c) => curvePresetId(c.id) === id);
    if (own) playCurve(own);
    else applyEqPreset(id);
  };
  const keys = (e: KeyboardEvent) => {
    if (e.key !== 'Escape') return;
    e.stopPropagation();
    onClose();
  };

  return (
    <section
      className={className ? `${s.panel} ${className}` : s.panel}
      aria-label="Equalizer"
      data-eq-panel="true"
      data-over={over ? 'true' : undefined}
      onKeyDown={keys}
      onDragOver={(e) => {
        e.preventDefault();
        setOver(true);
      }}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setOver(false);
      }}
      onDrop={drop}
    >
      <div className={s.head}>
        <div className={s.headLeft}>
          <span className={s.title}>Equalizer</span>
          <label className={s.toggle}>
            <input
              type="checkbox"
              checked={profile.enabled}
              onChange={(e) => setEqEnabled(e.target.checked)}
            />
            <span>{profile.enabled ? 'On' : 'Off'}</span>
          </label>
        </div>
        <button type="button" className={s.close} aria-label="Close equalizer" onClick={onClose}>
          <CloseIcon />
        </button>
      </div>

      <div className={s.line}>
        <div
          className={s.devices}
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
              className={s.device}
              onClick={() => setEqDevice(d.id)}
            >
              {d.label}
            </button>
          ))}
        </div>

        <select
          className={s.select}
          aria-label="EQ preset"
          value={profile.presetId}
          onChange={(e) => pick(e.target.value)}
        >
          {profile.presetId === 'custom' ? <option value="custom">Custom</option> : null}
          {mine.length ? (
            <optgroup label="Yours">
              {mine.map((c) => (
                <option key={c.id} value={curvePresetId(c.id)}>
                  {c.name}
                </option>
              ))}
            </optgroup>
          ) : null}
          <optgroup label="Presets">
            {EQ_PRESETS.filter((p) => p.group === 'General').map((p) => (
              <option key={p.id} value={p.id}>
                {p.label}
              </option>
            ))}
          </optgroup>
          <optgroup label="AutoEQ Headphones">
            {EQ_PRESETS.filter((p) => p.group === 'AutoEQ Headphones').map((p) => (
              <option key={p.id} value={p.id}>
                {p.label}
              </option>
            ))}
          </optgroup>
        </select>
      </div>

      {curve ? (
        <CurveEditor key={curve.id} curve={curve} on={profile.enabled} />
      ) : (
        <Sliders profile={profile} />
      )}

      <div className={s.preamp}>
        <label className={s.preampLabel}>
          <span>Preamp {effPreamp > 0 ? `+${effPreamp}` : effPreamp} dB</span>
          <input
            type="range"
            aria-label="Preamp"
            min={curve ? -30 : -12}
            max={6}
            step={curve ? 0.1 : 0.5}
            value={preamp}
            onChange={(e) => setEqPreamp(Number(e.target.value))}
          />
        </label>
        <label
          className={s.clip}
          title="Turns the whole song down by as much as the loudest band turns it up"
        >
          <input
            type="checkbox"
            checked={profile.autoPreamp}
            onChange={(e) => setEqAutoPreamp(e.target.checked)}
          />
          <span>Prevent clipping</span>
        </label>
        <button type="button" className={s.button} onClick={() => pick('flat')}>
          Reset
        </button>
      </div>

      <div className={s.files}>
        <button
          type="button"
          className={s.button}
          aria-expanded={finding}
          onClick={() => {
            setSaid(null);
            setPaste(null);
            setFinding(!finding);
          }}
        >
          Find your headphones
        </button>
        <button type="button" className={s.button} onClick={() => file.current?.click()}>
          Load a file
        </button>
        <button
          type="button"
          className={s.button}
          aria-expanded={paste !== null}
          onClick={() => {
            setSaid(null);
            setFinding(false);
            setPaste(paste === null ? '' : null);
          }}
        >
          Paste one
        </button>
        {curve ? null : (
          <button
            type="button"
            className={s.button}
            onClick={() => {
              const from = eqName(profile);
              addCurve(
                from === 'Custom' || from === 'Flat' ? 'My curve' : `${from} (mine)`,
                profile.preampDb,
                bandsOfGains(profile.gains),
              );
            }}
          >
            Set your own bands
          </button>
        )}
        <small>Thousands of headphones measured by AutoEq, or any parametric EQ file.</small>
        <input
          ref={file}
          type="file"
          hidden
          aria-label="Equalizer file"
          accept=".txt,.cfg,.peq,text/plain"
          onChange={(e) => {
            void open(e.target.files?.[0]);
            e.target.value = '';
          }}
        />
      </div>
      {finding ? (
        <Headphones
          onPick={(text, name) => {
            const got = take(text, name);
            setSaid(got.said);
            if (got.ok) setFinding(false);
          }}
        />
      ) : null}
      {paste !== null ? (
        <form
          className={s.paste}
          onSubmit={(e) => {
            e.preventDefault();
            const got = take(paste, 'Pasted curve');
            setSaid(got.said);
            if (got.ok) setPaste(null);
          }}
        >
          <textarea
            className={s.text}
            aria-label="Equalizer text"
            placeholder={
              'Preamp: -6.5 dB\nFilter 1: ON LSC Fc 105 Hz Gain 5.5 dB Q 0.70\nFilter 2: ON PK Fc 2800 Hz Gain -3.1 dB Q 1.8'
            }
            rows={5}
            autoFocus
            value={paste}
            onChange={(e) => setPaste(e.target.value)}
            onKeyDown={(e) => {
              if (e.key !== 'Escape') e.stopPropagation(); // letters are shortcuts in the players
            }}
          />
          <button type="submit" className={s.button} disabled={!paste.trim()}>
            Use it
          </button>
        </form>
      ) : null}
      {said ? (
        <p className={s.said} role="status">
          {said}
        </p>
      ) : null}
      {unsaved ? (
        <p className={s.said} role="status">
          This curve is only on this device for now. {unsaved}
        </p>
      ) : null}
      <EffectDials set={profile.effects} />
    </section>
  );
}
