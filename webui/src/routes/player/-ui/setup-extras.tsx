/**
 * player setup, Extras: what SoulSync prepares in the background, and when.
 *
 *   preview thumbnails  per library (off, new, new and played, everything),
 *                       each with what it would take and its drive's room
 *   where they go       beside the videos (Jellyfin reads them too) or
 *                       SoulSync's own folder
 *   song analysis       on or off (bpm, key, waveform, the sonic index)
 *   when it runs        smart (steps aside for streams), when nobody is
 *                       playing, nights, or always
 *
 * every choice saves as it's made (api/background_work.py, and a library's
 * own options), so this step needs nothing from the setup's Finish.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { apiClient, refusalText } from '@/app/api-client';

import s from './setup.module.css';

type ThumbMode = 'off' | 'new' | 'played' | 'all';
type WorkMode = 'smart' | 'idle' | 'night' | 'always';

interface ExtrasLibrary {
  id: number | null;
  name: string;
  kind: string;
  mode: ThumbMode;
  videos: number;
  est_bytes: number;
  free_bytes: number | null;
}

interface ExtrasPayload {
  mode: WorkMode;
  thumbs: { location: 'beside' | 'data'; folder: string; fallback_path: string; cap_gb: number };
  music?: { enabled: boolean };
  libraries: ExtrasLibrary[];
}

const KEY = ['player', 'background-settings'] as const;

const THUMB_MODES: { id: ThumbMode; label: string; hint: string }[] = [
  { id: 'off', label: 'Off', hint: 'None' },
  { id: 'new', label: 'New', hint: 'Videos added from now on' },
  { id: 'played', label: 'New + played', hint: 'New ones, and anything someone watches' },
  { id: 'all', label: 'Everything', hint: 'The whole library, newest first' },
];

const WORK_MODES: { id: WorkMode; label: string; hint: string }[] = [
  {
    id: 'smart',
    label: 'Smart',
    hint: 'Runs whenever the streams leave room, and steps aside the moment one needs the machine. Recommended.',
  },
  { id: 'idle', label: 'When nobody is playing', hint: 'Waits until every screen has stopped.' },
  { id: 'night', label: 'Nights only', hint: 'From 1 to 7 am.' },
  {
    id: 'always',
    label: 'Always',
    hint: 'Never steps aside for streams. For a machine with room to spare.',
  },
];

export function gb(bytes: number | null | undefined): string {
  if (bytes == null) return '';
  const g = bytes / 1024 ** 3;
  if (g < 0.1) return `${Math.max(1, Math.round(bytes / 1024 ** 2))} MB`;
  return g < 10 ? `${g.toFixed(1)} GB` : `${Math.round(g)} GB`;
}

/** what a mode would take: everything for "all", nothing for "off" */
function takes(lib: ExtrasLibrary, mode: ThumbMode): string {
  if (mode === 'off') return 'Nothing';
  if (mode === 'all') return `About ${gb(lib.est_bytes)} for ${lib.videos.toLocaleString()} videos`;
  return 'A few MB a video, as they arrive';
}

export function SetupExtras() {
  const qc = useQueryClient();
  const query = useQuery({
    queryKey: KEY,
    queryFn: async () =>
      await apiClient.get('background-work/settings').json<ExtrasPayload & { success: boolean }>(),
  });
  const [error, setError] = useState<string | null>(null);
  const [folder, setFolder] = useState<string | null>(null);
  const data = query.data;

  const save = async (run: () => Promise<unknown>) => {
    setError(null);
    try {
      await run();
      await qc.invalidateQueries({ queryKey: KEY });
    } catch (e) {
      setError(await refusalText(e, 'Could not save that. Try again in a moment.'));
    }
  };
  const put = (json: Record<string, unknown>) =>
    save(() => apiClient.put('background-work/settings', { json }).json());
  const setLibrary = (lib: ExtrasLibrary, mode: ThumbMode) =>
    lib.id === null
      ? put({ youtube: mode })
      : save(() =>
          apiClient
            .put(`video/libraries/folders/${lib.id}`, {
              json: { options: { preview_thumbs: mode } },
            })
            .json(),
        );

  return (
    <div className={s.body}>
      <div className={s.eyebrow}>Extras</div>
      <h1 className={s.title}>What SoulSync prepares</h1>
      <p className={s.lead}>
        In the background, SoulSync finds intros and credits, levels loudness and makes the preview
        pictures above the seek bar. It steps aside whenever a stream needs the machine.
      </p>
      {error ? (
        <p className={s.note} role="alert">
          {error}
        </p>
      ) : null}
      {!data ? (
        <p className={s.muted}>{query.isError ? 'Could not load these settings.' : 'Loading…'}</p>
      ) : (
        <>
          <section className={s.extrasSection} aria-label="Preview thumbnails">
            <h2 className={s.extrasHead}>Preview thumbnails</h2>
            <p className={s.muted}>
              One small picture every 10 seconds, for seeking. Start with new videos and add the
              rest later if your drives have room.
            </p>
            <div className={s.extrasRows}>
              {data.libraries.map((lib) => (
                <div key={`${lib.kind}:${lib.id}`} className={s.extrasRow} data-extras-library="">
                  <div className={s.extrasText}>
                    <b>{lib.name}</b>
                    <span className={s.muted}>
                      {takes(lib, lib.mode)}
                      {lib.free_bytes != null ? ` · ${gb(lib.free_bytes)} free on its drive` : ''}
                    </span>
                  </div>
                  <div
                    className={s.extrasSeg}
                    role="radiogroup"
                    aria-label={`${lib.name} previews`}
                  >
                    {THUMB_MODES.map((m) => (
                      <button
                        key={m.id}
                        type="button"
                        role="radio"
                        aria-checked={lib.mode === m.id}
                        title={m.hint}
                        onClick={() => void setLibrary(lib, m.id)}
                      >
                        {m.label}
                      </button>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          </section>

          <section className={s.extrasSection} aria-label="Where they go">
            <h2 className={s.extrasHead}>Where they go</h2>
            <div className={s.extrasChoices} role="radiogroup" aria-label="Where previews go">
              <button
                type="button"
                role="radio"
                aria-checked={data.thumbs.location === 'beside'}
                className={s.extrasChoice}
                onClick={() => void put({ location: 'beside' })}
              >
                <b>Beside the videos</b>
                <span>
                  They move with the files, survive a reinstall, and Jellyfin can use them too. A
                  drive running short of room uses SoulSync’s folder instead.
                </span>
              </button>
              <button
                type="button"
                role="radio"
                aria-checked={data.thumbs.location === 'data'}
                className={s.extrasChoice}
                onClick={() => void put({ location: 'data' })}
              >
                <b>In SoulSync’s folder</b>
                <span>Your media folders stay untouched. Up to {data.thumbs.cap_gb} GB.</span>
              </button>
            </div>
            <label className={s.extrasFolder}>
              <span className={s.muted}>
                SoulSync’s folder (for a drive that’s full, or when chosen above)
              </span>
              <input
                type="text"
                value={folder ?? data.thumbs.folder}
                placeholder={data.thumbs.fallback_path}
                onChange={(e) => setFolder(e.target.value)}
                onBlur={() => {
                  if (folder !== null && folder !== data.thumbs.folder) void put({ folder });
                }}
                aria-label="SoulSync's preview folder"
              />
            </label>
          </section>

          <section className={s.extrasSection} aria-label="Song analysis">
            <h2 className={s.extrasHead}>Song analysis</h2>
            <p className={s.muted}>
              Listens to every song once for its bpm, key and how it sounds, for radio, sonic
              adventure and automix. It takes a while on a big library.
            </p>
            <div className={s.extrasChoices} role="radiogroup" aria-label="Song analysis">
              <button
                type="button"
                role="radio"
                aria-checked={data.music?.enabled !== false}
                className={s.extrasChoice}
                onClick={() => void put({ music_enabled: true })}
              >
                <b>On</b>
                <span>Recommended. It steps aside like everything else here.</span>
              </button>
              <button
                type="button"
                role="radio"
                aria-checked={data.music?.enabled === false}
                className={s.extrasChoice}
                onClick={() => void put({ music_enabled: false })}
              >
                <b>Off</b>
                <span>
                  For a machine that can’t spare the time. Settings can turn it on later.
                </span>
              </button>
            </div>
          </section>

          <section className={s.extrasSection} aria-label="When it runs">
            <h2 className={s.extrasHead}>When background work runs</h2>
            <div
              className={s.extrasChoices}
              role="radiogroup"
              aria-label="When background work runs"
            >
              {WORK_MODES.map((m) => (
                <button
                  key={m.id}
                  type="button"
                  role="radio"
                  aria-checked={data.mode === m.id}
                  className={s.extrasChoice}
                  onClick={() => void put({ mode: m.id })}
                >
                  <b>{m.label}</b>
                  <span>{m.hint}</span>
                </button>
              ))}
            </div>
          </section>
        </>
      )}
    </div>
  );
}
