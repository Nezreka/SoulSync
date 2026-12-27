/**
 * where each wanted movie or show files into, and why, with a pick of many
 * to send to another library or back to the rules (#2657). the next search
 * and retry use the new library's folder, category and profile; a grab on
 * its way and files already in the library stay where they are.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useMemo, useState } from 'react';

import { DialogBody, DialogFooter, DialogFrame, DialogHeader } from '@/components/dialog';
import { t as i18nT, useTranslation } from '@/i18n';

import {
  VIDEO_WISHLIST_QUERY_KEY,
  type VideoDestinationKind,
  type VideoDestinationLibrary,
  fetchVideoDestinations,
  reassignVideoDestinations,
} from '../-video.api';
import s from './video-destinations.module.css';

function toast(message: string, type: 'success' | 'error' | 'warning' = 'success') {
  window.showToast?.(message, type);
}

function dialogTitle(kind: VideoDestinationKind): string {
  if (kind === 'movie')
    return i18nT('wishlist.destinations.dialogTitleMovies', {
      defaultValue: 'Where wanted movies go',
    });
  if (kind === 'anime')
    return i18nT('wishlist.destinations.dialogTitleAnime', {
      defaultValue: 'Where wanted anime go',
    });
  return i18nT('wishlist.destinations.dialogTitleShows', {
    defaultValue: 'Where wanted shows go',
  });
}

function sendToLabel(kind: VideoDestinationKind, count: number): string {
  const n = count.toLocaleString();
  if (kind === 'movie')
    return i18nT('wishlist.destinations.sendMoviesTo', {
      count,
      n,
      defaultValue_one: 'Send {{n}} movie to',
      defaultValue_other: 'Send {{n}} movies to',
    });
  if (kind === 'anime')
    return i18nT('wishlist.destinations.sendAnimeTo', {
      count,
      n,
      defaultValue_one: 'Send {{n}} anime to',
      defaultValue_other: 'Send {{n}} anime to',
    });
  return i18nT('wishlist.destinations.sendShowsTo', {
    count,
    n,
    defaultValue_one: 'Send {{n}} show to',
    defaultValue_other: 'Send {{n}} shows to',
  });
}

function applyToLabel(kind: VideoDestinationKind, count: number): string {
  const n = count.toLocaleString();
  if (kind === 'movie')
    return i18nT('wishlist.destinations.applyToMovies', {
      count,
      n,
      defaultValue_one: 'Apply to {{n}} movie',
      defaultValue_other: 'Apply to {{n}} movies',
    });
  if (kind === 'anime')
    return i18nT('wishlist.destinations.applyToAnime', {
      count,
      n,
      defaultValue_one: 'Apply to {{n}} anime',
      defaultValue_other: 'Apply to {{n}} anime',
    });
  return i18nT('wishlist.destinations.applyToShows', {
    count,
    n,
    defaultValue_one: 'Apply to {{n}} show',
    defaultValue_other: 'Apply to {{n}} shows',
  });
}

function routeLine(lib: VideoDestinationLibrary): string {
  const bits = [
    i18nT('wishlist.destinations.routeFolder', {
      defaultValue: 'folder {{folder}}',
      folder:
        lib.folder || i18nT('wishlist.destinations.routeFolderNotSet', { defaultValue: 'not set' }),
    }),
  ];
  if (lib.torrent_category)
    bits.push(
      i18nT('wishlist.destinations.routeTorrentCategory', {
        defaultValue: 'torrent category {{category}}',
        category: lib.torrent_category,
      }),
    );
  if (lib.usenet_category)
    bits.push(
      i18nT('wishlist.destinations.routeUsenetCategory', {
        defaultValue: 'usenet category {{category}}',
        category: lib.usenet_category,
      }),
    );
  return bits.join(', ');
}

export function VideoDestinationsDialog({
  kind,
  onClose,
}: {
  kind: VideoDestinationKind;
  onClose: () => void;
}) {
  const { t } = useTranslation();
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
  const shown = titles.filter((title) =>
    show === 'all' ? true : String(title.destination?.id ?? '') === show,
  );
  const chosen = titles.filter((title) => picked.has(title.tmdb_id));
  const lib = libraries.find((l) => String(l.id) === target);
  const onTheWay = chosen.filter((title) => title.on_the_way > 0).length;
  const owned = chosen.filter((title) => title.owned).length;
  const allShown = shown.length > 0 && shown.every((title) => picked.has(title.tmdb_id));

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
      for (const title of shown) {
        if (on) next.add(title.tmdb_id);
        else next.delete(title.tmdb_id);
      }
      return next;
    });

  const apply = async () => {
    if (!chosen.length || target === '') return;
    setWorking(true);
    try {
      const res = await reassignVideoDestinations(
        kind,
        chosen.map((title) => title.tmdb_id),
        Number(target),
        adopt && Boolean(lib?.profile_id),
      );
      if (res.success === false)
        throw new Error(
          res.error ||
            t('wishlist.destinations.thatDidNotWork', { defaultValue: 'That did not work' }),
        );
      const changed = res.changed.toLocaleString();
      toast(
        target === '0'
          ? t('wishlist.destinations.backToAutomatic', {
              count: res.changed,
              n: changed,
              defaultValue_one: '{{n}} title back to automatic',
              defaultValue_other: '{{n}} titles back to automatic',
            })
          : t('wishlist.destinations.filedInto', {
              count: res.changed,
              n: changed,
              defaultValue_one: '{{n}} title now file into {{library}}',
              defaultValue_other: '{{n}} titles now file into {{library}}',
              library:
                lib?.name || t('wishlist.destinations.theLibrary', { defaultValue: 'the library' }),
            }),
      );
      setPicked(new Set());
      await data.refetch();
      void queryClient.invalidateQueries({ queryKey: [...VIDEO_WISHLIST_QUERY_KEY, 'list'] });
    } catch (e) {
      toast(
        e instanceof Error
          ? e.message
          : t('wishlist.destinations.thatDidNotWork', { defaultValue: 'That did not work' }),
        'error',
      );
    } finally {
      setWorking(false);
    }
  };

  return (
    <DialogFrame
      open
      onOpenChange={(open) => !open && onClose()}
      aria-label={t('wishlist.destinations.dialogAria', {
        defaultValue: 'Where wanted titles go',
      })}
    >
      <DialogHeader title={dialogTitle(kind)} />
      <DialogBody>
        {data.isPending ? (
          <p className={s.note}>
            {t('wishlist.destinations.workingOut', { defaultValue: 'Working out each library…' })}
          </p>
        ) : null}
        {data.isError ? (
          <p className={s.note}>
            {t('wishlist.destinations.readFailed', {
              defaultValue: 'Could not read the libraries.',
            })}
          </p>
        ) : null}
        {data.data ? (
          <>
            <div className={s.bar}>
              <label className="wlp-sort">
                {t('wishlist.destinations.goesTo', { defaultValue: 'Goes to' })}
                <select
                  aria-label={t('wishlist.destinations.showTitlesGoingTo', {
                    defaultValue: 'Show titles going to',
                  })}
                  value={show}
                  onChange={(e) => setShow(e.target.value)}
                >
                  <option value="all">
                    {t('wishlist.destinations.anyLibrary', { defaultValue: 'Any library' })}
                  </option>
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
                  aria-label={t('wishlist.destinations.pickEveryTitleShown', {
                    defaultValue: 'Pick every title shown',
                  })}
                  onChange={(e) => toggleShown(e.target.checked)}
                />{' '}
                {t('wishlist.destinations.allShown', { defaultValue: 'All shown' })}
              </label>
            </div>
            {shown.length ? (
              <ul className={s.list}>
                {shown.map((title) => (
                  <li key={title.tmdb_id} className={s.row}>
                    <input
                      type="checkbox"
                      checked={picked.has(title.tmdb_id)}
                      aria-label={t('wishlist.destinations.pickTitle', {
                        defaultValue: 'Pick {{title}}',
                        title: title.title,
                      })}
                      onChange={(e) => toggle(title.tmdb_id, e.target.checked)}
                    />
                    <span className={s.title}>
                      {title.title}
                      {title.year ? ` (${title.year})` : ''}
                      {title.on_the_way || title.owned ? (
                        <span className={s.meta}>
                          {[
                            title.on_the_way
                              ? t('wishlist.destinations.grabOnTheWay', {
                                  defaultValue: 'a grab is on its way',
                                })
                              : '',
                            title.owned
                              ? t('wishlist.destinations.hasFiles', { defaultValue: 'has files' })
                              : '',
                          ]
                            .filter(Boolean)
                            .join(', ')}
                        </span>
                      ) : null}
                    </span>
                    <span className={s.dest}>
                      {title.destination?.name ??
                        t('wishlist.destinations.noLibrary', { defaultValue: 'No library' })}
                      {title.destination ? (
                        <span className={s.why}>{title.destination.why_text}</span>
                      ) : null}
                    </span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className={s.note}>
                {t('wishlist.destinations.nothingWantedThere', {
                  defaultValue: 'Nothing wanted goes there.',
                })}
              </p>
            )}
            <div className={s.bar} style={{ marginTop: 12 }}>
              <label className="wlp-sort">
                {chosen.length
                  ? sendToLabel(kind, chosen.length)
                  : t('wishlist.destinations.sendPickedTitles', {
                      defaultValue: 'Send picked titles to',
                    })}
                <select
                  aria-label={t('wishlist.destinations.libraryToSendTo', {
                    defaultValue: 'Library to send them to',
                  })}
                  value={target}
                  onChange={(e) => setTarget(e.target.value)}
                >
                  <option value="">
                    {t('wishlist.destinations.pickOne', { defaultValue: 'Pick one' })}
                  </option>
                  <option value="0">
                    {t('wishlist.destinations.automaticOption', {
                      defaultValue: 'Automatic (the rules and the default)',
                    })}
                  </option>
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
                {t('wishlist.destinations.nextGrabFilesInto', {
                  defaultValue: 'The next grab files into',
                })}{' '}
                <b>{lib.name}</b>
                {t('wishlist.destinations.nextGrabRoute', {
                  defaultValue: ': {{route}}.',
                  route: routeLine(lib),
                })}
                {lib.profile_name ? (
                  <label style={{ display: 'block', marginTop: 6 }}>
                    <input
                      type="checkbox"
                      checked={adopt}
                      onChange={(e) => setAdopt(e.target.checked)}
                    />{' '}
                    {t('wishlist.destinations.useQualityProfile', {
                      defaultValue: 'Use its quality profile, {{profile}}, for them',
                      profile: lib.profile_name,
                    })}
                  </label>
                ) : (
                  <>
                    {' '}
                    {t('wishlist.destinations.eachKeepsOwnProfile', {
                      defaultValue: 'Each keeps its own quality profile.',
                    })}
                  </>
                )}
              </div>
            ) : null}
            {chosen.length && (onTheWay || owned) ? (
              <p className={s.note}>
                {onTheWay
                  ? t('wishlist.destinations.grabsOnTheWay', {
                      count: onTheWay,
                      n: onTheWay.toLocaleString(),
                      defaultValue_one:
                        '{{n}} title has a grab on its way: it lands where it was headed. ',
                      defaultValue_other:
                        '{{n}} titles have a grab on its way: it lands where it was headed. ',
                    })
                  : ''}
                {owned
                  ? t('wishlist.destinations.ownedFiles', {
                      count: owned,
                      n: owned.toLocaleString(),
                      defaultValue_one:
                        '{{n}} title has files already: they stay where they are (Move to library on its page moves them).',
                      defaultValue_other:
                        '{{n}} titles have files already: they stay where they are (Move to library on its page moves them).',
                    })
                  : ''}
              </p>
            ) : null}
          </>
        ) : null}
      </DialogBody>
      <DialogFooter>
        <button type="button" className="pgf-btn" onClick={onClose}>
          {t('common.action.close', { defaultValue: 'Close' })}
        </button>
        <button
          type="button"
          className="pgf-btn pgf-btn--main"
          disabled={!chosen.length || target === '' || working}
          onClick={() => void apply()}
        >
          {chosen.length
            ? applyToLabel(kind, chosen.length)
            : t('wishlist.destinations.apply', { defaultValue: 'Apply' })}
        </button>
      </DialogFooter>
    </DialogFrame>
  );
}
