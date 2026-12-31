/**
 * what an artist has announced: when it's out, and a button that gets it on
 * the day (core/library2/announced.py). the calendar's releases, the ones only
 * musicbrainz knows so far included.
 */

import { useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { outIn } from '@/lib/out-in';
import { usePermMode } from '@/platform/shell/my-permissions';

import { libraryThumb, remoteImage } from '../../-lib/images';
import { Art, PlayerLink, styles as s } from '../kit';
import { notify } from '../notice';
import { wantRelease, type ComingRelease } from './favorites-api';
import f from './favorites.module.css';

const KIND: Record<string, string> = { album: 'Album', ep: 'EP', single: 'Single' };
const day = (iso: string) =>
  new Date(`${iso}T12:00:00`).toLocaleDateString(undefined, {
    weekday: 'short',
    month: 'long',
    day: 'numeric',
  });

function WantButton({ release }: { release: ComingRelease }) {
  const mode = usePermMode('music');
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  if (mode === 'none' || release.state === 'owned') return null;
  const wanted = release.state === 'wanted';
  const change = async () => {
    setBusy(true);
    try {
      await wantRelease(release, !wanted);
      await queryClient.invalidateQueries({ queryKey: ['player', 'music'] });
    } catch {
      notify('Couldn’t save that. Try again in a moment.', 'error');
    } finally {
      setBusy(false);
    }
  };
  const words = wanted ? 'Don’t get it' : mode === 'ask' ? 'Request it' : 'Get it when it’s out';
  return (
    <button
      type="button"
      className={f.get}
      aria-label={`${words}: ${release.title}`}
      disabled={busy}
      onClick={() => void change()}
      data-nav
    >
      {words}
    </button>
  );
}

export function ComingSoon({ releases }: { releases: ComingRelease[] }) {
  const ahead = releases.filter((r) => outIn(r.date));
  if (!ahead.length) return null;
  return (
    <section className={s.rail} aria-label="Coming soon">
      <div className={s.railHead}>
        <h2 className={s.sectionTitle}>Coming soon</h2>
      </div>
      <ul className={f.coming}>
        {ahead.map((r) => (
          <li key={r.id} className={f.release}>
            <div className={f.cover}>
              <Art src={libraryThumb(r.image_url) ?? remoteImage(r.image_url)} alt="" />
            </div>
            <div className={f.words}>
              {typeof r.id === 'number' ? (
                <PlayerLink href={`/player/music/album/${r.id}`} className={f.title} data-nav>
                  {r.title}
                </PlayerLink>
              ) : (
                <span className={f.title}>{r.title}</span>
              )}
              <span className={f.when}>
                <strong>{outIn(r.date)}</strong> · {KIND[r.type] ?? 'Release'}
                {outIn(r.date).endsWith('days') ? ` · ${day(r.date)}` : null}
              </span>
              {r.state === 'wanted' ? <span className={f.when}>You get it on the day</span> : null}
              <WantButton release={r} />
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
