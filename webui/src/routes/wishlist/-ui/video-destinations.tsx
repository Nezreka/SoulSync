/**
 * where each wanted movie or show files into, and why, with a pick of many
 * to send to another library or back to the rules (#2657). the next search
 * and retry use the new library's folder, category and profile; a grab on
 * its way and files already in the library stay where they are.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useMemo, useState } from 'react';

import { DialogBody, DialogFooter, DialogFrame, DialogHeader } from '@/components/dialog';

import {
  VIDEO_WISHLIST_QUERY_KEY,
  type VideoDestinationKind,
  type VideoDestinationLibrary,
  fetchVideoDestinations,
  reassignVideoDestinations,
} from '../-video.api';
import s from './video-destinations.module.css';

function plural(n: number, one: string, many: string): string {
  return `${n.toLocaleString()} ${n === 1 ? one : many}`;
}

function toast(message: string, type: 'success' | 'error' | 'warning' = 'success') {
  window.showToast?.(message, type);
}

function routeLine(lib: VideoDestinationLibrary): string {
  const bits = [`folder ${lib.folder || 'not set'}`];
  if (lib.torrent_category) bits.push(`torrent category ${lib.torrent_category}`);
  if (lib.usenet_category) bits.push(`usenet category ${lib.usenet_category}`);
  return bits.join(', ');
}

export function VideoDestinationsDialog({
  kind,
  onClose,
}: {
  kind: VideoDestinationKind;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const data = useQuery({
    queryKey: [...VIDEO_WISHLIST_QUERY_KEY, 'destinations', kind],
    queryFn: () => fetchVideoDestinations(kind),
  });
  const [show, setShow] = useState<string>('all');
  const [picked, setPicked] = useState<Set<number>>(() => new Set());
  const [target, setTarget] = useState<string>('');
  const [adopt, setAdopt] = useState(false);
  const [working, setWorking] = useState(false);

  const titles = useMemo(() => data.data?.titles ?? [], [data.data]);
  const libraries = data.data?.libraries ?? [];
  const shown = titles.filter((t) =>
    show === 'all' ? true : String(t.destination?.id ?? '') === show,
  );
  const chosen = titles.filter((t) => picked.has(t.tmdb_id));
  const lib = libraries.find((l) => String(l.id) === target);
  const onTheWay = chosen.filter((t) => t.on_the_way > 0).length;
  const owned = chosen.filter((t) => t.owned).length;
  const allShown = shown.length > 0 && shown.every((t) => picked.has(t.tmdb_id));

  const toggle = (id: number, on: boolean) =>
    setPicked((prev) => {
      const next = new Set(prev);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });
  const toggleShown = (on: boolean) =>
    setPicked((prev) => {
      const next = new Set(prev);
      for (const t of shown) {
        if (on) next.add(t.tmdb_id);
        else next.delete(t.tmdb_id);
      }
      return next;
    });

  const apply = async () => {
    if (!chosen.length || target === '') return;
    setWorking(true);
    try {
      const res = await reassignVideoDestinations(
        kind,
        chosen.map((t) => t.tmdb_id),
        Number(target),
        adopt && Boolean(lib?.profile_id),
      );
      if (res.success === false) throw new Error(res.error || 'That did not work');
      toast(
        target === '0'
          ? `${plural(res.changed, 'title', 'titles')} back to automatic`
          : `${plural(res.changed, 'title', 'titles')} now file into ${lib?.name ?? 'the library'}`,
      );
      setPicked(new Set());
      await data.refetch();
      void queryClient.invalidateQueries({ queryKey: [...VIDEO_WISHLIST_QUERY_KEY, 'list'] });
    } catch (e) {
      toast(e instanceof Error ? e.message : 'That did not work', 'error');
    } finally {
      setWorking(false);
    }
  };

  // anime is the same word for one and many
  const [noun, nouns] =
    kind === 'movie'
      ? ['movie', 'movies']
      : kind === 'anime'
        ? ['anime', 'anime']
        : ['show', 'shows'];
  return (
    <DialogFrame
      open
      onOpenChange={(open) => !open && onClose()}
      aria-label="Where wanted titles go"
    >
      <DialogHeader title={`Where wanted ${nouns} go`} />
      <DialogBody>
        {data.isPending ? <p className={s.note}>Working out each library…</p> : null}
        {data.isError ? <p className={s.note}>Could not read the libraries.</p> : null}
        {data.data ? (
          <>
            <div className={s.bar}>
              <label className="wlp-sort">
                Goes to
                <select
                  aria-label="Show titles going to"
                  value={show}
                  onChange={(e) => setShow(e.target.value)}
                >
                  <option value="all">Any library</option>
                  {libraries.map((l) => (
                    <option key={l.id} value={String(l.id)}>
                      {l.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="wlp-sort">
                <input
                  type="checkbox"
                  checked={allShown}
                  aria-label="Pick every title shown"
                  onChange={(e) => toggleShown(e.target.checked)}
                />{' '}
                All shown
              </label>
            </div>
            {shown.length ? (
              <ul className={s.list}>
                {shown.map((t) => (
                  <li key={t.tmdb_id} className={s.row}>
                    <input
                      type="checkbox"
                      checked={picked.has(t.tmdb_id)}
                      aria-label={`Pick ${t.title}`}
                      onChange={(e) => toggle(t.tmdb_id, e.target.checked)}
                    />
                    <span className={s.title}>
                      {t.title}
                      {t.year ? ` (${t.year})` : ''}
                      {t.on_the_way || t.owned ? (
                        <span className={s.meta}>
                          {[t.on_the_way ? 'a grab is on its way' : '', t.owned ? 'has files' : '']
                            .filter(Boolean)
                            .join(', ')}
                        </span>
                      ) : null}
                    </span>
                    <span className={s.dest}>
                      {t.destination?.name ?? 'No library'}
                      {t.destination ? (
                        <span className={s.why}>{t.destination.why_text}</span>
                      ) : null}
                    </span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className={s.note}>Nothing wanted goes there.</p>
            )}
            <div className={s.bar} style={{ marginTop: 12 }}>
              <label className="wlp-sort">
                Send {chosen.length ? plural(chosen.length, noun, nouns) : 'picked titles'} to
                <select
                  aria-label="Library to send them to"
                  value={target}
                  onChange={(e) => setTarget(e.target.value)}
                >
                  <option value="">Pick one</option>
                  <option value="0">Automatic (the rules and the default)</option>
                  {libraries.map((l) => (
                    <option key={l.id} value={String(l.id)}>
                      {l.name}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            {lib ? (
              <div className={s.preview}>
                The next grab files into <b>{lib.name}</b>: {routeLine(lib)}.
                {lib.profile_name ? (
                  <label style={{ display: 'block', marginTop: 6 }}>
                    <input
                      type="checkbox"
                      checked={adopt}
                      onChange={(e) => setAdopt(e.target.checked)}
                    />{' '}
                    Use its quality profile, {lib.profile_name}, for them
                  </label>
                ) : (
                  <> Each keeps its own quality profile.</>
                )}
              </div>
            ) : null}
            {chosen.length && (onTheWay || owned) ? (
              <p className={s.note}>
                {onTheWay
                  ? `${plural(onTheWay, 'title has', 'titles have')} a grab on its way: it lands where it was headed. `
                  : ''}
                {owned
                  ? `${plural(owned, 'title has', 'titles have')} files already: they stay where they are (Move to library on its page moves them).`
                  : ''}
              </p>
            ) : null}
          </>
        ) : null}
      </DialogBody>
      <DialogFooter>
        <button type="button" className="pgf-btn" onClick={onClose}>
          Close
        </button>
        <button
          type="button"
          className="pgf-btn pgf-btn--main"
          disabled={!chosen.length || target === '' || working}
          onClick={() => void apply()}
        >
          {chosen.length ? `Apply to ${plural(chosen.length, noun, nouns)}` : 'Apply'}
        </button>
      </DialogFooter>
    </DialogFrame>
  );
}
