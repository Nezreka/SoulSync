/**
 * Shared links: the one-time links someone has made, what's become of each,
 * and a way to end it. an admin sees everyone's.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { endShareLink, leftWords, type ShareLink, shareLinksQuery } from '../../-lib/share-links';
import { notifyError } from '../notice';
import c from '../share-link.module.css';
import { Card, Row } from './kit';
import p from './settings.module.css';

function stateWords(link: ShareLink): string {
  if (link.state === 'waiting')
    return `Not opened yet · ${leftWords(link.open_by)} left to open it`;
  if (link.state === 'ended') return link.opened_at ? 'Ended' : 'Ended without being opened';
  const left = link.watch_until ? ` · ends in ${leftWords(link.watch_until)}` : '';
  return `${link.playing ? `Playing ${link.playing}` : 'Opened'}${left}`;
}

export function ShareLinksSection() {
  const queryClient = useQueryClient();
  const links = useQuery(shareLinksQuery());
  const end = useMutation({
    mutationFn: endShareLink,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: shareLinksQuery().queryKey }),
    onError: notifyError("Couldn't end that link"),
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
              : 'Open the ⋯ menu on a movie, show, season, episode, album or song and pick Share a one-time link.'
          }
        >
          <span />
        </Row>
      </Card>
    );
  return (
    <Card label="Shared links">
      {links.data.map((link) => (
        <div key={link.id} className={c.link} data-state={link.state}>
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
              {link.by ? ` · from ${link.by}` : ''}
            </span>
          </span>
          {link.state === 'ended' ? (
            <span />
          ) : (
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
          )}
        </div>
      ))}
    </Card>
  );
}
