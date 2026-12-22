/**
 * A title's extras: its trailers, featurettes, deleted scenes. Read off the
 * title's own folder by the server (core/video/extras.py) and listed on the
 * library tab. Play opens one in place: the stream is asked for by the key
 * the listing gave, never a path. A show's extra that is really one of its
 * specials can be filed as that special (#2857).
 */

import { useState } from 'react';

import type { Extra } from './types';

import { fileExtraAsSpecial } from './api';
import { formatBytes } from './format';
import s from './video-library.module.css';

function toast(message: string, type: 'success' | 'error' = 'success') {
  window.showToast?.(message, type);
}

export interface SpecialChoice {
  episode_number: number | null;
  title: string | null;
}

function specialLabel(sp: SpecialChoice) {
  const n = String(sp.episode_number ?? '').padStart(2, '0');
  return `S00E${n}${sp.title ? ` · ${sp.title}` : ''}`;
}

/** "this is a special": pick which one, the guess first */
function SpecialPicker({
  showId,
  extra,
  specials,
  onFiled,
}: {
  showId: number;
  extra: Extra;
  specials: SpecialChoice[];
  onFiled?: () => void;
}) {
  const [choice, setChoice] = useState<string>(extra.special != null ? String(extra.special) : '');
  const [busy, setBusy] = useState(false);
  const file = async () => {
    if (!choice) return;
    setBusy(true);
    try {
      const res = await fileExtraAsSpecial(showId, extra.key, Number(choice));
      toast(res.message || 'Filing it as a special');
      onFiled?.();
    } catch (err) {
      toast(err instanceof Error ? err.message : 'Could not file it as a special', 'error');
    } finally {
      setBusy(false);
    }
  };
  return (
    <span data-special-picker="" style={{ display: 'inline-flex', gap: 6, alignItems: 'center' }}>
      <select
        aria-label={`Which special is ${extra.name}`}
        value={choice}
        onChange={(ev) => setChoice(ev.target.value)}
        disabled={busy}
      >
        <option value="">Is this a special?</option>
        {specials.map((sp) => (
          <option key={sp.episode_number ?? ''} value={String(sp.episode_number ?? '')}>
            {specialLabel(sp)}
            {extra.special === sp.episode_number ? ' (looks like it)' : ''}
          </option>
        ))}
      </select>
      <button type="button" className={s.quietBtn} disabled={!choice || busy} onClick={file}>
        {busy ? 'Filing…' : 'File as special'}
      </button>
    </span>
  );
}

export function extraUrl(kind: 'movie' | 'show', id: number, key: string) {
  return `/api/video/detail/${kind}/${id}/extras/${encodeURIComponent(key)}`;
}

export function Extras({
  kind,
  id,
  extras,
  specials,
  onFiled,
}: {
  kind: 'movie' | 'show';
  id: number;
  extras: Extra[] | undefined;
  /** a show's specials with no file yet: an extra can be filed as one */
  specials?: SpecialChoice[];
  onFiled?: () => void;
}) {
  const [playing, setPlaying] = useState<string | null>(null);
  if (!extras?.length) return null;
  return (
    <section data-extras="">
      <div className={s.sectionHead}>
        <h3 className={s.sectionTitle}>
          Extras <span className={s.count}>{extras.length}</span>
        </h3>
      </div>
      <ul className={s.folders}>
        {extras.map((e) => {
          const open = playing === e.key;
          return (
            <li key={e.key} className={s.folder} data-extra={e.key} style={{ flexWrap: 'wrap' }}>
              <div className={s.folderBody}>
                <div className={s.folderName}>{e.name}</div>
                <div className={s.path} title={e.filename}>
                  {e.kind}
                </div>
              </div>
              <span className={s.folderCount}>{e.size_bytes ? formatBytes(e.size_bytes) : ''}</span>
              {kind === 'show' && specials?.length ? (
                <SpecialPicker showId={id} extra={e} specials={specials} onFiled={onFiled} />
              ) : null}
              <button
                type="button"
                className={open ? s.btn : s.quietBtn}
                aria-expanded={open}
                onClick={() => setPlaying(open ? null : e.key)}
              >
                {open ? 'Close' : 'Play'}
              </button>
              {open ? (
                <video
                  controls
                  autoPlay
                  preload="metadata"
                  aria-label={`${e.kind}: ${e.name}`}
                  src={extraUrl(kind, id, e.key)}
                  style={{ flexBasis: '100%', width: '100%', maxHeight: '70vh' }}
                />
              ) : null}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
