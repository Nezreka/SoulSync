/**
 * Album order: whole albums can try the music sources in their own order,
 * so torrent can lead for albums without leading for singles.
 *
 * Mirrors the server (core/downloads/source_policy.album_source_order and
 * master._resolve_album_bundle_sources): the album order only rearranges
 * the music order's sources, one it doesn't know is ignored, one it leaves
 * out keeps its place after it. An album takes the whole-album sources at
 * the top of this order, then gets the tracks still missing one at a time
 * through the music order.
 */

import { useEffect, useState, useSyncExternalStore } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { SettingsStore } from '../../settings-store';

import { Card, Mark, OrderList, Row, SectionLabel, Switch, type OrderItem } from '../../ui';
import s from '../../ui/settings.module.css';
import { getPlugins } from '../plugins/api';
import { lookOf } from './words';

/** a source's logo, as the music order draws it (sources-view's SourceMark,
 *  not imported from there: that file draws this one) */
function Logo({ id }: { id: string }) {
  const look = lookOf(id);
  return (
    <Mark src={look.logo} pad={look.pad} invert={look.invert} icon={look.icon} brand={look.brand} />
  );
}

/** sources that can fetch a whole album in one go */
export function wholeAlbumSources(youtubeAlbums: boolean, pluginAlbums = false): Set<string> {
  const ids = new Set(['soulseek', 'torrent', 'usenet', 'lidarr']);
  if (youtubeAlbums) ids.add('youtube');
  if (pluginAlbums) ids.add('plugin');
  return ids;
}

/** is there a plugin that fetches whole albums. only asked when plugins are in the order */
function usePluginAlbums(inOrder: boolean): boolean {
  const [there, setThere] = useState(false);
  useEffect(() => {
    if (!inOrder) return undefined;
    let gone = false;
    void getPlugins().then((r) => {
      const them = r.ok ? r.data.plugins : [];
      const takes = them.some(
        (p) => p.is_on && p.wants.some((w) => w.what === 'can:albums' && w.allowed),
      );
      if (!gone) setThere(takes);
    });
    return () => {
      gone = true;
    };
  }, [inOrder]);
  return inOrder && there;
}

const canon = (id: string) => {
  const name = String(id || '')
    .trim()
    .toLowerCase();
  return name === 'deezer_dl' ? 'deezer' : name;
};

/** the album order the server runs: the saved one's known sources, then the rest */
export function albumOrderOf(music: string[], saved: string[]): string[] {
  const byName = new Map<string, string>();
  for (const id of music) if (!byName.has(canon(id))) byName.set(canon(id), id);
  const out: string[] = [];
  const taken = new Set<string>();
  for (const raw of saved) {
    const name = canon(raw);
    const id = byName.get(name);
    if (id && !taken.has(name)) {
      out.push(id);
      taken.add(name);
    }
  }
  return [...out, ...music.filter((id) => !taken.has(canon(id)))];
}

/** the whole-album sources an album tries: the ones at the top, up to the
 *  first track-by-track source */
export function albumLead(order: string[], whole: Set<string>): string[] {
  const out: string[] = [];
  for (const id of order) {
    if (!whole.has(canon(id))) break;
    if (!out.includes(id)) out.push(id);
  }
  return out;
}

/** turning it on: the whole-album sources first, each group as it was */
export function startingAlbumOrder(music: string[], whole: Set<string>): string[] {
  return [
    ...music.filter((id) => whole.has(canon(id))),
    ...music.filter((id) => !whole.has(canon(id))),
  ];
}

function names(ids: string[]): string {
  const words = ids.map((id) => lookOf(id).name);
  if (words.length < 2) return words.join('');
  return i18nT('settings.downloads.albumOrder.listAnd', {
    defaultValue: '{{head}} and {{last}}',
    head: words.slice(0, -1).join(', '),
    last: words[words.length - 1],
  });
}

export function albumPlanText(lead: string[]): string {
  return lead.length
    ? i18nT('settings.downloads.albumOrder.planLead', {
        defaultValue:
          'An album tries {{names}} for the whole album first, then gets any missing tracks one at a time through your music order.',
        names: names(lead),
      })
    : i18nT('settings.downloads.albumOrder.planNoLead', {
        defaultValue:
          'No source at the top of this order fetches whole albums, so albums download track by track through your music order.',
      });
}

export function AlbumOrder({ store, music }: { store: SettingsStore; music: string[] }) {
  const { t } = useTranslation();
  const settings = useSyncExternalStore(store.subscribe, () => store.getState().settings);
  const pluginAlbums = usePluginAlbums(music.includes('plugin'));
  if (music.length < 2) return null;
  const source = (settings.download_source || {}) as Record<string, unknown>;
  const saved = (
    Array.isArray(source.album_hybrid_order) ? (source.album_hybrid_order as unknown[]) : []
  ).filter((id): id is string => typeof id === 'string');
  const own = saved.length > 0;
  const whole = wholeAlbumSources(!!source.youtube_album_bundle, pluginAlbums);
  const order = albumOrderOf(music, saved);
  const lead = albumLead(order, whole);
  const save = (next: string[]) => store.patch('download_source', { album_hybrid_order: next });

  const role = (id: string, _index: number, live: string[]) => {
    if (albumLead(live, whole).includes(id))
      return t('settings.downloads.albumOrder.roleWholeAlbum', { defaultValue: 'Whole album' });
    if (whole.has(canon(id)))
      return t('settings.downloads.albumOrder.roleCanFetchWhole', {
        defaultValue: 'Can fetch whole albums: move it above the track-by-track sources',
      });
    return t('settings.downloads.albumOrder.roleTrackByTrack', {
      defaultValue: 'Track by track',
    });
  };
  const items: OrderItem[] = order.map((id) => ({
    id,
    name: lookOf(id).name,
    mark: <Logo id={id} />,
    status: lead.includes(id)
      ? {
          tone: 'ok',
          text: t('settings.downloads.albumOrder.roleWholeAlbum', { defaultValue: 'Whole album' }),
        }
      : {
          tone: 'idle',
          text: whole.has(canon(id))
            ? t('settings.downloads.albumOrder.statusNotReached', {
                defaultValue: 'Not reached for albums',
              })
            : t('settings.downloads.albumOrder.roleTrackByTrack', {
                defaultValue: 'Track by track',
              }),
        },
  }));

  return (
    <div data-album-order="">
      <SectionLabel
        title={t('settings.downloads.albumOrder.title', { defaultValue: 'Album order' })}
        hint={t('settings.downloads.albumOrder.titleHint', {
          defaultValue: 'Only whole albums use this',
        })}
      />
      <Card>
        <Row
          label={t('settings.downloads.albumOrder.ownLabel', {
            defaultValue: 'Albums use their own order',
          })}
          htmlFor="dlchain-album-own"
          help={t('settings.downloads.albumOrder.ownHelp', {
            defaultValue:
              'The same sources as music, in another order. Singles keep the order above.',
          })}
        >
          <Switch
            id="dlchain-album-own"
            checked={own}
            onChange={(event) => save(event.target.checked ? startingAlbumOrder(music, whole) : [])}
          />
        </Row>
        {own ? (
          <OrderList
            label={t('settings.downloads.albumOrder.orderLabel', {
              defaultValue: 'Download order for albums',
            })}
            items={items}
            role={role}
            onChange={(next) => save(next)}
            minItems={order.length}
            keepText={t('settings.downloads.albumOrder.keepText', {
              defaultValue:
                'Albums use every music source; take one out of the music order instead',
            })}
          />
        ) : null}
        <p className={s.cardFoot} data-album-plan="">
          {albumPlanText(lead)}
        </p>
      </Card>
    </div>
  );
}
