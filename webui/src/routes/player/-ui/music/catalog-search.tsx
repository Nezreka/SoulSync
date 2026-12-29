/**
 * the catalog tab: playlists other SoulSync servers have published to
 * the MetaSync catalog. everything shown is another server's say-so,
 * rendered as plain text. following one is the ordinary follow flow on
 * its share link, and a catalog follow never claims the link: the
 * entry's mode is the publisher's say-so, not consent to claim.
 * claiming stays in Add by link, where a person chooses it.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { durationWords, searchCatalog, type CatalogEntry } from '../../-lib/playlist-catalog';
import { createFollow } from '../../-lib/playlist-follows';
import { songCount } from '../../-lib/playlists';
import { Empty } from '../kit';
import { notify, notifyError } from '../notice';
import f from './catalog-search.module.css';

/** one browse filter at a time: a genre, or one of a maker's own tags */
export interface CatalogFilter {
  kind: 'genre' | 'tag';
  value: string;
}

/** one server's Rock is another's rock, and the catalog matches both */
const same = (a: CatalogFilter | null, b: CatalogFilter) =>
  a?.kind === b.kind && a.value.toLowerCase() === b.value.toLowerCase();

const chipsOf = (entry: CatalogEntry): CatalogFilter[] => [
  ...(entry.genres ?? []).map((value) => ({ kind: 'genre' as const, value })),
  ...(entry.user_tags ?? []).map((value) => ({ kind: 'tag' as const, value })),
];

function TagChips({
  entry,
  filter,
  onPick,
}: {
  entry: CatalogEntry;
  filter: CatalogFilter | null;
  onPick: (next: CatalogFilter) => void;
}) {
  const chips = chipsOf(entry);
  if (!chips.length) return null;
  return (
    <div className={f.tags}>
      {chips.map((chip) => {
        const on = same(filter, chip);
        return (
          <button
            key={`${chip.kind}:${chip.value}`}
            type="button"
            className={f.tag}
            data-on={on ? 'true' : undefined}
            aria-pressed={on}
            onClick={() => onPick(chip)}
            data-nav
          >
            {chip.value}
          </button>
        );
      })}
    </div>
  );
}

/** a published playlist: what's on it, and following it */
export function EntryRow({
  entry,
  filter = null,
  onPick,
}: {
  entry: CatalogEntry;
  filter?: CatalogFilter | null;
  /** a genre or tag was picked to search by; without it they aren't shown */
  onPick?: (next: CatalogFilter) => void;
}) {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const follow = useMutation({
    mutationFn: () => createFollow(entry.share_url, false, true),
    onSuccess: async () => {
      notify(`Following ${entry.name}.`);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['player', 'playlist-follows'] }),
        queryClient.invalidateQueries({ queryKey: ['player', 'playlists'] }),
        queryClient.invalidateQueries({ queryKey: ['player', 'playlist-catalog'] }),
        queryClient.invalidateQueries({ queryKey: ['player', 'social', 'view'] }),
      ]);
    },
    onError: notifyError("Couldn't follow that playlist"),
  });
  const when = entry.updated_at ?? entry.published_at;
  return (
    <div className={f.row}>
      <div className={f.head}>
        <span className={f.name}>{entry.name}</span>
        <span className={f.about}>
          {entry.owner_name ? `${entry.owner_name} · ` : ''}
          {entry.server_name ? `${entry.server_name} · ` : ''}
          {entry.mode === 'stream' ? 'plays from their server' : 'list only'} ·{' '}
          {songCount(entry.track_count)}
          {when
            ? ` · updated ${new Date(when * 1000).toLocaleDateString(undefined, {
                month: 'short',
                day: 'numeric',
                year: 'numeric',
              })}`
            : ''}
        </span>
        <span className={f.actions}>
          {entry.tracks.length ? (
            <button type="button" className={f.act} onClick={() => setOpen((o) => !o)} data-nav>
              {open ? 'Hide songs' : 'Show songs'}
            </button>
          ) : null}
          {entry.from_here ? (
            <span className={f.state}>From this server</span>
          ) : entry.already_followed ? (
            <span className={f.state}>Following</span>
          ) : (
            <button
              type="button"
              className={f.act}
              disabled={follow.isPending}
              onClick={() => follow.mutate()}
              data-nav
            >
              {follow.isPending ? 'Following…' : 'Follow'}
            </button>
          )}
        </span>
      </div>
      {entry.description ? <p className={f.desc}>{entry.description}</p> : null}
      {onPick ? <TagChips entry={entry} filter={filter} onPick={onPick} /> : null}
      {open ? (
        <div className={f.tracks}>
          {entry.tracks.map((t, i) => (
            <div key={i} className={f.track}>
              <span className={f.trackText}>
                <span className={f.trackTitle}>{t.title}</span>
                <span className={f.trackSub}>
                  {t.artist}
                  {t.album ? ` · ${t.album}` : ''}
                </span>
              </span>
              {t.duration_ms ? <span className={f.dur}>{durationWords(t.duration_ms)}</span> : null}
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}

/** the catalog tab of the playlists page: search, then follow */
export function CatalogSearch() {
  const [text, setText] = useState('');
  const [asked, setAsked] = useState('');
  const [filter, setFilter] = useState<CatalogFilter | null>(null);
  const found = useQuery({
    queryKey: ['player', 'playlist-catalog', asked, filter?.kind ?? '', filter?.value ?? ''],
    queryFn: () =>
      searchCatalog(
        asked,
        filter?.kind === 'genre' ? filter.value : '',
        filter?.kind === 'tag' ? filter.value : '',
      ),
    enabled: asked !== '',
    // a tap on a genre keeps the list up till the shorter one is here
    placeholderData: (before, query) => (query?.queryKey[2] === asked ? before : undefined),
  });
  const pick = (next: CatalogFilter) => setFilter((cur) => (same(cur, next) ? null : next));
  // the genres and tags on show, plus the active filter when the results
  // under it no longer carry it (or there are none)
  const browse: CatalogFilter[] = [];
  for (const entry of found.data?.results ?? [])
    for (const chip of chipsOf(entry)) if (!browse.some((b) => same(b, chip))) browse.push(chip);
  if (filter && !browse.some((b) => same(b, filter))) browse.push(filter);
  return (
    <div>
      <form
        className={f.search}
        onSubmit={(e) => {
          e.preventDefault();
          setFilter(null);
          setAsked(text.trim());
        }}
      >
        <label className={f.field}>
          Search the catalog
          <input
            className={f.input}
            type="search"
            value={text}
            placeholder="A playlist name, a band, a mood"
            aria-label="Search the catalog"
            onChange={(e) => setText(e.target.value)}
          />
        </label>
        <button type="submit" className={f.act} disabled={!text.trim()} data-nav>
          Search
        </button>
      </form>
      {asked === '' ? (
        <Empty title="Playlists other servers share">
          Search the MetaSync catalog for a playlist someone else has published, and follow it from
          here.
        </Empty>
      ) : found.isLoading ? (
        <div style={{ height: '30vh' }} aria-busy="true" />
      ) : found.isError ? (
        <Empty title="Couldn't search the catalog">Try again in a moment.</Empty>
      ) : found.data && !found.data.configured ? (
        <Empty title="MetaSync isn't set up yet">
          The catalog comes through MetaSync. An admin can connect it in Settings, under
          Connections, MetaSync.
        </Empty>
      ) : found.data?.error === 'no_catalog' ? (
        <Empty title="Your MetaSync doesn't have the catalog yet">
          It comes with a newer version of MetaSync. An admin can update it.
        </Empty>
      ) : found.data?.error ? (
        <Empty title="Couldn't reach the catalog">
          The MetaSync node didn't answer, so nothing could be searched. Try again in a moment.
        </Empty>
      ) : (
        <>
          {browse.length ? (
            <div className={f.chips}>
              {filter ? (
                <button type="button" className={f.tag} onClick={() => setFilter(null)} data-nav>
                  {filter.kind === 'genre' ? 'All genres' : 'All tags'}
                </button>
              ) : null}
              {browse.map((chip) => {
                const on = same(filter, chip);
                return (
                  <button
                    key={`${chip.kind}:${chip.value}`}
                    type="button"
                    className={f.tag}
                    data-on={on ? 'true' : undefined}
                    aria-pressed={on}
                    onClick={() => pick(chip)}
                    data-nav
                  >
                    {chip.value}
                  </button>
                );
              })}
            </div>
          ) : null}
          {!found.data?.results.length ? (
            filter ? (
              <Empty title="Nothing in the catalog matches that">
                {filter.kind === 'genre'
                  ? `No playlist here is tagged with the ${filter.value} genre. Pick another genre, or clear the filter.`
                  : `No playlist here carries the ${filter.value} tag. Pick another tag, or clear the filter.`}
              </Empty>
            ) : (
              <Empty title="Nothing in the catalog by that name">Try part of its name.</Empty>
            )
          ) : (
            <div className={f.list}>
              {found.data.results.map((entry) => (
                <EntryRow
                  key={`${entry.publisher_fingerprint}:${entry.entry_key}:${entry.share_url}`}
                  entry={entry}
                  filter={filter}
                  onPick={pick}
                />
              ))}
            </div>
          )}
        </>
      )}
    </div>
  );
}
