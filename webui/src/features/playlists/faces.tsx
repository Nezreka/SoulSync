/**
 * people on a shared playlist: one face (their picture, else their initial on
 * their colour) and a small overlapping stack of them.
 */

import { useState } from 'react';

import type { ProfileFace } from './user-playlists';

import styles from './faces.module.css';

function safeUrl(url: string | null | undefined): string {
  const u = String(url ?? '').trim();
  return u.startsWith('/') || u.startsWith('https://') || u.startsWith('http://') ? u : '';
}

/** a profile colour is a hex the profile picked; anything else falls back */
function safeColour(colour: string | null | undefined): string | undefined {
  const c = String(colour ?? '').trim();
  return /^#[0-9a-f]{3,8}$/i.test(c) ? c : undefined;
}

export function Face({
  face,
  size = 22,
  title,
}: {
  face: ProfileFace | null | undefined;
  size?: number;
  /** hover text; the name when absent */
  title?: string;
}) {
  const [failed, setFailed] = useState(false);
  const name = face?.name || '?';
  const src = failed ? '' : safeUrl(face?.avatar_url);
  return (
    <span
      className={styles.face}
      style={{
        width: size,
        height: size,
        fontSize: Math.max(9, Math.round(size * 0.45)),
        background: safeColour(face?.avatar_color),
      }}
      title={title ?? name}
      aria-label={title ?? name}
      role="img"
    >
      {name.slice(0, 1).toUpperCase()}
      {src ? <img className={styles.img} src={src} alt="" onError={() => setFailed(true)} /> : null}
    </span>
  );
}

/** the first few faces overlapping, then "+3" */
export function FaceStack({
  faces,
  max = 4,
  size = 24,
}: {
  faces: readonly ProfileFace[];
  max?: number;
  size?: number;
}) {
  const shown = faces.slice(0, max);
  const more = faces.length - shown.length;
  return (
    <span className={styles.stack}>
      {shown.map((f) => (
        <Face key={f.id} face={f} size={size} />
      ))}
      {more > 0 ? (
        <span className={styles.more} style={{ height: size, minWidth: size }}>
          +{more}
        </span>
      ) : null}
    </span>
  );
}
