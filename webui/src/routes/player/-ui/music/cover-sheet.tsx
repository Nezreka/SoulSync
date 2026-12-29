/**
 * a playlist's cover, changed from its page: a look made here from its own
 * album art, an ai image, or a picture of your own. it's a preview until "use
 * this cover"; the manager's sheet makes the same ones (features/playlists).
 */

import { useRef, useState } from 'react';

import { COVER_DESIGNS, type CoverLook, needsName } from '@/features/playlists/cover-art';
import { useCoverArt } from '@/features/playlists/use-cover-art';
import { clearPlaylistCover, uploadPlaylistCover } from '@/features/playlists/user-playlists';
import { appURL } from '@/platform/url-base';

import type { PlaylistSummary } from '../../-player.api';

import { styles as k } from '../kit';
import { Sheet } from '../sheet';
import sh from '../sheet.module.css';
import s from './cover-sheet.module.css';

const LOOKS: Record<CoverLook, string> = {
  collage: 'Collage',
  type: 'Big type',
  duotone: 'Duotone',
  haze: 'Haze',
  poster: 'Poster',
  ai: 'AI image',
};

export function CoverSheet({
  playlist,
  onClose,
  onChanged,
}: {
  playlist: Pick<PlaylistSummary, 'id' | 'name' | 'image_url'>;
  onClose: () => void;
  onChanged: () => void;
}) {
  const cover = useCoverArt({ playlistId: playlist.id, onClose, onApplied: onChanged });
  const file = useRef<HTMLInputElement>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const busy = cover.busy || saving;
  const said = error ?? cover.error;
  // a mirror's own picture, or none, has nothing to go back to
  const ours = /\/user-playlists\/\d+\/cover/.test(playlist.image_url ?? '');

  const save = (work: Promise<unknown>) => {
    setSaving(true);
    setError(null);
    void work
      .then(() => {
        onChanged();
        cover.close();
      })
      .catch((e: unknown) =>
        setError(e instanceof Error && e.message ? e.message : 'Couldn’t save the cover.'),
      )
      .finally(() => setSaving(false));
  };

  return (
    <Sheet
      title="Change the cover"
      subtitle={playlist.name}
      onClose={cover.close}
      calm
      footer={
        <>
          <button
            type="button"
            className={sh.btn}
            disabled={busy || cover.waiting}
            onClick={() => void cover.another()}
            data-nav
          >
            {cover.waiting ? `Try another in ${cover.secondsLeft}s` : 'Try another'}
          </button>
          <button
            type="button"
            className={sh.btnPrimary}
            disabled={!cover.preview || busy}
            onClick={() => void cover.use()}
            data-nav
          >
            {cover.applying ? 'Saving…' : 'Use this cover'}
          </button>
        </>
      }
    >
      <div className={s.all}>
        <div className={s.frame} data-busy={cover.loading || undefined}>
          {cover.preview ? (
            <img src={appURL(cover.preview.preview_url)} alt={`Preview: ${LOOKS[cover.look]}`} />
          ) : null}
          {cover.loading && !cover.preview ? <span className={s.wait}>Making it…</span> : null}
        </div>
        <div className={s.looks} role="group" aria-label="Look">
          {([...COVER_DESIGNS, 'ai'] as const).map((look) => (
            <button
              key={look}
              type="button"
              className={k.filterPill}
              aria-pressed={cover.look === look}
              disabled={busy}
              onClick={() => cover.pick(look)}
              data-nav
            >
              {LOOKS[look]}
            </button>
          ))}
        </div>
        <label className={s.name}>
          <input
            type="checkbox"
            checked={cover.showName}
            disabled={busy || needsName(cover.look)}
            onChange={(e) => void cover.setName(e.target.checked)}
            data-nav
          />
          The playlist’s name on it
        </label>
        {cover.look === 'ai' && cover.preview && !cover.preview.keyed ? (
          <p className={s.note}>
            Free images carry a small Pollinations mark and come one every 45 seconds. A key in the
            server’s settings removes both.
          </p>
        ) : null}
        {said ? (
          <p className={sh.error} role="alert">
            {said}
          </p>
        ) : null}
        <div className={s.own}>
          <input
            ref={file}
            type="file"
            accept="image/*"
            hidden
            aria-label="Your own picture"
            onChange={(e) => {
              const picked = e.target.files?.[0];
              e.target.value = '';
              if (picked) save(uploadPlaylistCover(playlist.id, picked));
            }}
          />
          <button
            type="button"
            className={sh.btn}
            disabled={busy}
            onClick={() => file.current?.click()}
            data-nav
          >
            Use your own picture
          </button>
          {ours ? (
            <button
              type="button"
              className={sh.btn}
              disabled={busy}
              onClick={() => save(clearPlaylistCover(playlist.id))}
              data-nav
            >
              Back to the original
            </button>
          ) : null}
        </div>
      </div>
    </Sheet>
  );
}
