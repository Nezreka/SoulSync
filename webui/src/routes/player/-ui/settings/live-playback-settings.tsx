/**
 * Player Settings -> Live TV -> Playback (#2674): how channels are relayed to
 * browsers. Each change saves on its own; a cache folder SoulSync can't write
 * to is refused with the reason, never saved.
 */

import { useEffect, useState } from 'react';

import {
  fetchLiveSettings,
  saveLivePlayback,
  type LivePlayback,
  type LiveSettings,
} from '../../-lib/live';
import p from './settings.module.css';

function Field({
  label,
  note,
  children,
}: {
  label: string;
  note: string;
  children: React.ReactNode;
}) {
  return (
    <div className={p.liveItem}>
      <div className={p.liveItemText}>
        <span className={p.liveItemName}>{label}</span>
        <span className={p.liveItemMeta}>{note}</span>
      </div>
      {children}
    </div>
  );
}

export function LivePlaybackSettings() {
  const [data, setData] = useState<LiveSettings | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [cacheDraft, setCacheDraft] = useState('');

  useEffect(() => {
    void fetchLiveSettings()
      .then((d) => {
        setData(d);
        setCacheDraft(d.playback.cache_dir);
      })
      .catch(() => setError('Could not read the playback settings.'));
  }, []);

  const save = async (patch: Partial<LivePlayback>) => {
    setBusy(true);
    setError('');
    try {
      const d = await saveLivePlayback(patch);
      setData(d);
      setCacheDraft(d.playback.cache_dir);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'That was not saved.');
    } finally {
      setBusy(false);
    }
  };

  if (!data) {
    return (
      <div className={p.card}>
        <div className={p.liveBody}>
          <h3 className={p.liveTitle}>Playback</h3>
          <p className={p.quiet}>{error || 'Reading the playback settings…'}</p>
        </div>
      </div>
    );
  }
  const pb = data.playback;
  const num = (key: keyof LivePlayback, values: number[], unit: (n: number) => string) => (
    <select
      className={p.field}
      aria-label={key}
      value={pb[key] as number}
      disabled={busy}
      onChange={(e) => void save({ [key]: Number(e.target.value) } as Partial<LivePlayback>)}
      data-nav
    >
      {[...new Set([...values, pb[key] as number])]
        .sort((a, b) => a - b)
        .map((n) => (
          <option key={n} value={n}>
            {unit(n)}
          </option>
        ))}
    </select>
  );

  return (
    <div className={p.card}>
      <div className={p.liveBody}>
        <h3 className={p.liveTitle}>Playback</h3>
        <p className={p.liveLead}>
          How a channel becomes the stream browsers play. Left alone, each channel is checked when
          it starts: H.264 passes through untouched, anything a browser can&rsquo;t show (MPEG-2,
          HEVC, interlaced) is converted.
        </p>
        {error ? <p className={p.liveError}>{error}</p> : null}
        <div className={p.liveList}>
          <Field
            label="Video"
            note="Direct passes H.264 through untouched (least work). Converting re-encodes, for sources a browser can't play."
          >
            <select
              className={p.field}
              aria-label="Video"
              value={pb.video}
              disabled={busy}
              onChange={(e) => void save({ video: e.target.value as LivePlayback['video'] })}
              data-nav
            >
              <option value="auto">Automatic (pass H.264, convert the rest)</option>
              <option value="copy">Always direct (remux)</option>
              <option value="transcode">Always convert</option>
            </select>
          </Field>
          <Field
            label="Converting with"
            note={`The same as Converting uses (${data.converting_with}), or the CPU only.`}
          >
            <select
              className={p.field}
              aria-label="Converting with"
              value={pb.encoder}
              disabled={busy}
              onChange={(e) => void save({ encoder: e.target.value as LivePlayback['encoder'] })}
              data-nav
            >
              <option value="inherit">Same as Converting ({data.converting_with})</option>
              <option value="cpu">CPU</option>
            </select>
          </Field>
          <Field
            label="CPU speed"
            note="When the CPU converts. Faster keeps up on smaller machines at a little more bandwidth; the Stats say when a channel falls behind live."
          >
            <select
              className={p.field}
              aria-label="CPU speed"
              value={pb.cpu_preset}
              disabled={busy}
              onChange={(e) =>
                void save({ cpu_preset: e.target.value as LivePlayback['cpu_preset'] })
              }
              data-nav
            >
              <option value="ultrafast">Fastest (ultrafast)</option>
              <option value="superfast">Faster (superfast)</option>
              <option value="veryfast">Balanced (veryfast)</option>
              <option value="faster">Better picture (faster)</option>
              <option value="fast">Best picture (fast)</option>
            </select>
          </Field>
          <Field
            label="CPU picture size"
            note="The CPU converts at most this tall, when full size can't keep up live."
          >
            {num('cpu_max_height', [0, 480, 540, 720, 1080], (n) =>
              n ? `Up to ${n}p` : 'As the channel sends it',
            )}
          </Field>
          <Field
            label="CPU frame rate"
            note="The CPU converts at most this many frames a second. 30 halves the work on 60 fps sports."
          >
            {num('cpu_max_fps', [0, 24, 25, 30, 50, 60], (n) =>
              n ? `Up to ${n} fps` : 'As the channel sends it',
            )}
          </Field>
          <Field
            label="Browser buffer"
            note="How far ahead a browser reads. More rides out a shaky source; it isn't the rewind."
          >
            {num('client_buffer_seconds', [10, 20, 30, 60, 90, 120], (n) => `${n} seconds`)}
          </Field>
          <Field
            label="Rewind (timeshift)"
            note="How far back a viewer can go. Also what one channel keeps on disk while it plays."
          >
            {num('timeshift_minutes', [0, 10, 30, 60, 120, 240], (n) =>
              n ? `${n} minutes` : 'Off',
            )}
          </Field>
          <Field
            label="Segment length"
            note="Shorter starts faster and follows live closer; longer is steadier."
          >
            {num('segment_seconds', [2, 3, 4, 6], (n) => `${n} seconds`)}
          </Field>
          <Field
            label="Channels at once"
            note="Live channels relayed at the same time. Tuners keep their own limit."
          >
            {num('max_streams', [0, 1, 2, 3, 4, 6, 8], (n) => (n ? String(n) : 'No limit'))}
          </Field>
          <Field
            label="Startup wait"
            note="How long a tune waits for the stream before saying it didn't start."
          >
            {num('startup_timeout_seconds', [5, 10, 15, 30, 60], (n) => `${n} seconds`)}
          </Field>
          <Field label="Reconnect" note="Pick a dropped source back up on its own.">
            <input
              type="checkbox"
              aria-label="Reconnect"
              checked={pb.reconnect}
              disabled={busy}
              onChange={(e) => void save({ reconnect: e.target.checked })}
              data-nav
            />
          </Field>
          <Field
            label="Cache folder"
            note={`Where segments are written. Empty uses ${data.default_cache_dir}. SoulSync checks it can write there first.`}
          >
            <span className={p.buttons}>
              <input
                type="text"
                className={p.field}
                aria-label="Cache folder"
                placeholder={data.default_cache_dir}
                value={cacheDraft}
                onChange={(e) => setCacheDraft(e.target.value)}
                data-nav
              />
              <button
                type="button"
                className={p.pill}
                disabled={busy || cacheDraft.trim() === pb.cache_dir}
                onClick={() => void save({ cache_dir: cacheDraft.trim() })}
                data-nav
              >
                Save
              </button>
            </span>
          </Field>
        </div>
      </div>
    </div>
  );
}
