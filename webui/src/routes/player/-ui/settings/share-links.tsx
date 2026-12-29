/**
 * Shared links: the links someone has made, what's become of each, and a
 * way to end it. a playlist's link stands: it can also be turned, which
 * gives it a new address and kills the old one. an admin sees everyone's.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import {
  clearShareClaim,
  endShareLink,
  leftWords,
  type NewShareLink,
  rotateShareLink,
  setShareFiles,
  type ShareLink,
  shareLinksQuery,
} from '../../-lib/share-links';
import { notifyError } from '../notice';
import { CopyLink } from '../share-link';
import c from '../share-link.module.css';
import { Card, Row } from './kit';
import p from './settings.module.css';

function stateWords(link: ShareLink): string {
  if (link.kind === 'party')
    return link.state === 'ended'
      ? 'Ended'
      : link.count
        ? `Live · ${link.count} listening by link`
        : 'Live · nobody came in by link yet';
  if (link.persistent) {
    if (link.state === 'ended') return 'Ended';
    const how =
      link.mode === 'stream' ? 'plays from your server' : 'list only, nothing plays from here';
    const now = link.playing
      ? ` · playing ${link.playing}`
      : link.state === 'open'
        ? ' · open now'
        : '';
    return `Live · ${how}${now}`;
  }
  if (link.state === 'waiting')
    return `Not opened yet · ${leftWords(link.open_by)} left to open it`;
  if (link.state === 'ended') return link.opened_at ? 'Ended' : 'Ended without being opened';
  const left = link.watch_until ? ` · ends in ${leftWords(link.watch_until)}` : '';
  return `${link.playing ? `Playing ${link.playing}` : 'Opened'}${left}`;
}

export function ShareLinksSection() {
  const queryClient = useQueryClient();
  const links = useQuery(shareLinksQuery());
  const refresh = () => queryClient.invalidateQueries({ queryKey: shareLinksQuery().queryKey });
  const [turned, setTurned] = useState<Record<number, NewShareLink>>({});
  const end = useMutation({
    mutationFn: endShareLink,
    onSuccess: () => void refresh(),
    onError: notifyError("Couldn't end that link"),
  });
  const rotate = useMutation({
    mutationFn: rotateShareLink,
    onSuccess: (made) => {
      // it comes back as a new link in the old one's place
      setTurned((t) => ({ ...t, [made.link.id]: made }));
      void refresh();
    },
    onError: notifyError("Couldn't make a new link"),
  });
  const clearClaim = useMutation({
    mutationFn: clearShareClaim,
    onSuccess: () => void refresh(),
    onError: notifyError("Couldn't change that link"),
  });
  const noFiles = useMutation({
    mutationFn: (id: number) => setShareFiles(id, false),
    onSuccess: () => void refresh(),
    onError: notifyError("Couldn't change that link"),
  });
  if (links.isLoading) return <div className={p.card} aria-busy="true" />;
  if (!links.data?.length)
    return (
      <Card>
        <Row
          label={links.isError ? "Couldn't load your links" : 'No links yet'}
          help={
            links.isError
              ? 'Try again in a moment.'
              : 'Open the ⋯ menu on a movie, show, season, episode, album or song and pick Share a one-time link, or open one of your playlists and pick Share a link.'
          }
        >
          <span />
        </Row>
      </Card>
    );
  return (
    <Card label="Shared links">
      {links.data.map((link) => (
        <div key={link.id} className={c.linkWrap}>
          <div className={c.link} data-state={link.state}>
            {link.art ? (
              <img className={c.art} src={link.art} alt="" loading="lazy" />
            ) : (
              <span className={c.art} />
            )}
            <span className={c.text}>
              <span className={c.name}>
                {link.title}
                {link.subtitle ? <span className={c.about}> · {link.subtitle}</span> : null}
              </span>
              <span className={c.about}>
                {stateWords(link)}
                {link.files ? ' · files can be downloaded' : ''}
                {link.by ? ` · from ${link.by}` : ''}
                {link.catalog?.published
                  ? link.catalog.last_error
                    ? ` · Not in the catalog yet (${link.catalog.last_error})`
                    : ' · Published to the catalog'
                  : link.catalog?.last_error
                    ? ` · Not out of the catalog yet (${link.catalog.last_error})`
                    : ''}
                {link.claim
                  ? ` · only server ${link.claim.fingerprint} can follow it, since ${new Date(
                      link.claim.at * 1000,
                    ).toLocaleDateString(undefined, {
                      month: 'short',
                      day: 'numeric',
                      year: 'numeric',
                    })}`
                  : ''}
              </span>
            </span>
            {link.state === 'ended' ? (
              <span />
            ) : (
              <span className={c.actions}>
                {link.persistent ? (
                  <button
                    type="button"
                    className={c.end}
                    disabled={rotate.isPending && rotate.variables === link.id}
                    onClick={() => rotate.mutate(link.id)}
                    aria-label={`New link to ${link.title}`}
                    title="A new address. The old one stops working."
                    data-nav
                  >
                    {rotate.isPending && rotate.variables === link.id ? 'Making it…' : 'New link'}
                  </button>
                ) : null}
                {link.claim ? (
                  <button
                    type="button"
                    className={c.end}
                    disabled={clearClaim.isPending && clearClaim.variables === link.id}
                    onClick={() => clearClaim.mutate(link.id)}
                    aria-label={`Let any server follow ${link.title}`}
                    title="Any SoulSync server with the link can follow the playlist again."
                    data-nav
                  >
                    Let any server
                  </button>
                ) : null}
                {link.files ? (
                  <button
                    type="button"
                    className={c.end}
                    disabled={noFiles.isPending && noFiles.variables === link.id}
                    onClick={() => noFiles.mutate(link.id)}
                    aria-label={`No more downloads from ${link.title}`}
                    title="It still plays. The files can't be saved any more."
                    data-nav
                  >
                    No downloads
                  </button>
                ) : null}
                <button
                  type="button"
                  className={c.end}
                  disabled={end.isPending && end.variables === link.id}
                  onClick={() => end.mutate(link.id)}
                  aria-label={`End the link to ${link.title}`}
                  data-nav
                >
                  End
                </button>
              </span>
            )}
          </div>
          {turned[link.id] && link.state !== 'ended' ? (
            <div className={c.turned}>
              <input
                className={c.url}
                value={turned[link.id].url}
                readOnly
                aria-label={`The new link to ${link.title}`}
                onFocus={(ev) => ev.currentTarget.select()}
                data-share-url
              />
              <CopyLink url={turned[link.id].url} title={link.title} />
            </div>
          ) : null}
        </div>
      ))}
    </Card>
  );
}
