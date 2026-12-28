/**
 * Share a link: a one-time one to a movie, show, season, episode, album or
 * song for someone with no account (it opens once, in a browser, on a page
 * with only the player and only this title), or a standing one to a
 * playlist, which keeps working until it's turned off. openShareLink from
 * anywhere (the More menu, an album's page, a playlist's page); drawn once
 * by ShareLinkHost in the shell.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useRef, useState, useSyncExternalStore } from 'react';

import { refusalText } from '@/app/api-client';

import {
  createShareLink,
  endShareLink,
  setCatalogPublished,
  type ShareLink,
  type NewShareLink,
  type ShareLinkAsk,
  type ShareLinkKind,
  type ShareLinkMode,
  shareLinksQuery,
} from '../-lib/share-links';
import { CheckIcon, LinkIcon } from './icons';
import c from './share-link.module.css';
import { Sheet } from './sheet';
import e from './social/social.module.css';

let asked: ShareLinkAsk | null = null;
const listeners = new Set<() => void>();

function set(next: ShareLinkAsk | null) {
  asked = next;
  listeners.forEach((l) => l());
}

export const openShareLink = (ask: ShareLinkAsk) => set(ask);

export function ShareLinkHost() {
  const ask = useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => asked,
    () => null,
  );
  if (!ask) return null;
  return (
    <ShareLinkSheet
      key={`${ask.kind}:${ask.id}:${ask.season ?? ''}`}
      ask={ask}
      onClose={() => set(null)}
    />
  );
}

const KIND: Record<ShareLinkKind, string> = {
  movie: 'Movie',
  show: 'Every episode',
  season: 'Whole season',
  episode: 'Episode',
  album: 'Album',
  track: 'Song',
  playlist: 'Playlist',
  party: 'Listening party',
};

const MODES: { id: ShareLinkMode; name: string; sub: string }[] = [
  { id: 'mirror', name: 'List only', sub: 'People see which songs are on it. Nothing plays.' },
  { id: 'stream', name: 'Play from here', sub: 'People play it from your server.' },
];

function ShareLinkSheet({ ask, onClose }: { ask: ShareLinkAsk; onClose: () => void }) {
  const queryClient = useQueryClient();
  const refresh = () => queryClient.invalidateQueries({ queryKey: shareLinksQuery().queryKey });
  const playlist = ask.kind === 'playlist';
  const [mode, setMode] = useState<ShareLinkMode>(ask.mode ?? 'mirror');
  const make = useMutation({
    mutationFn: () => createShareLink(playlist ? { ...ask, mode } : ask),
    onSuccess: refresh,
  });
  const end = useMutation({
    mutationFn: (id: number) => endShareLink(id),
    onSuccess: () => {
      void refresh();
      onClose();
    },
  });
  const made = make.data;
  const problem = make.error ?? end.error;
  const links = useQuery({ ...shareLinksQuery(), enabled: playlist });
  // the list knows what has changed since the link was made
  const standing =
    links.data?.find((l) =>
      made
        ? l.id === made.link.id
        : l.persistent && l.state !== 'ended' && String(l.ref_id ?? '') === ask.id,
    ) ?? made?.link;

  return (
    <Sheet
      title={playlist ? 'Share this playlist' : 'Share a one-time link'}
      subtitle={
        playlist
          ? 'For someone with no account here.'
          : 'For someone with no account here. It opens in a browser and plays only this.'
      }
      onClose={onClose}
      wide
      footer={
        <>
          {problem ? (
            <p className={e.sendError} role="alert">
              {problem.message}
            </p>
          ) : null}
          {made ? (
            <button
              type="button"
              className={c.end}
              disabled={end.isPending}
              onClick={() => end.mutate(made.link.id)}
              data-nav
            >
              {end.isPending ? 'Ending…' : 'End this link'}
            </button>
          ) : null}
          {made ? (
            <CopyLink url={made.url} title={made.link.title} />
          ) : (
            <button
              type="button"
              className={e.sendBtn}
              disabled={make.isPending}
              onClick={() => make.mutate()}
              data-nav
            >
              <LinkIcon />
              {make.isPending ? 'Making it…' : 'Make the link'}
            </button>
          )}
        </>
      }
    >
      <div className={e.sendItem}>
        <span className={e.sendArt}>
          {ask.artwork ? <img src={ask.artwork} alt="" decoding="async" /> : null}
        </span>
        <span className={e.sendItemText}>
          <span className={e.sendKind}>{KIND[ask.kind]}</span>
          <span className={e.sendTitle}>{ask.title}</span>
          {ask.subtitle ? <span className={e.sendSub}>{ask.subtitle}</span> : null}
        </span>
      </div>
      {playlist && !made ? (
        <div className={c.modes} role="radiogroup" aria-label="How they listen">
          {MODES.map((m) => (
            <button
              key={m.id}
              type="button"
              role="radio"
              aria-checked={mode === m.id}
              className={c.mode}
              data-on={mode === m.id ? 'true' : undefined}
              onClick={() => setMode(m.id)}
              data-nav
            >
              <span className={c.dot} aria-hidden="true" />
              <span className={c.modeText}>
                <b>{m.name}</b>
                <span>{m.sub}</span>
              </span>
            </button>
          ))}
        </div>
      ) : null}
      {made ? <Made made={made} once={!playlist} /> : null}
      {playlist && standing ? <CatalogToggle playlistId={Number(ask.id)} link={standing} /> : null}
      {playlist ? (
        <ul className={c.rules}>
          <li>The link keeps working until you end it, or swap it for a new one, in Settings.</li>
          <li>Sharing this playlist again makes a new link and ends the one before.</li>
          <li>Anyone with the link can open it. There's no password.</li>
          <li>Someone with their own SoulSync can add it to their playlists.</li>
          {mode === 'mirror' ? (
            <li>They see the songs as the playlist stands. Add a song and it's there for them.</li>
          ) : (
            <li>
              Each person who opens it gets 24 hours to listen, and the songs play as the playlist
              stands.
            </li>
          )}
        </ul>
      ) : (
        <ul className={c.rules}>
          <li>It works once. Whoever presses Play first has it.</li>
          <li>They have 24 hours to press Play, then 24 hours to watch as often as they like.</li>
          <li>Closing the tab ends it, and you can end it from Settings at any time.</li>
        </ul>
      )}
    </Sheet>
  );
}

/** publish this playlist's standing link to the MetaSync catalog */
function CatalogToggle({ playlistId, link }: { playlistId: number; link: ShareLink }) {
  const queryClient = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const published = Boolean(link.catalog?.published);
  const toggle = useMutation({
    mutationFn: (on: boolean) => setCatalogPublished(playlistId, on),
    onSuccess: () => {
      setError(null);
      // pending until the list says it too: the box never jumps back
      return queryClient.invalidateQueries({ queryKey: shareLinksQuery().queryKey });
    },
    onError: async (e) => {
      setError(await refusalText(e, "Couldn't change the catalog listing."));
    },
  });
  const problem = link.catalog?.last_error;
  return (
    <div className={c.catalog}>
      <label className={c.catalogRow}>
        <input
          type="checkbox"
          checked={toggle.isPending ? toggle.variables : published}
          disabled={toggle.isPending}
          onChange={(e) => toggle.mutate(e.target.checked)}
        />
        <span>
          Publish to the MetaSync catalog
          <small>
            It becomes public: anyone with a SoulSync server can find it, and sees its songs, your
            name here, and this server's name and address.
            {link.mode === 'stream' ? (
              <b> The link you made plays, so anyone who finds it can listen from your server.</b>
            ) : null}
          </small>
        </span>
      </label>
      {error ? (
        <p className={c.warn} role="alert">
          {error}
        </p>
      ) : problem && !toggle.isPending ? (
        <p className={c.warn} role="status">
          {published ? `It isn't in the catalog yet: ` : `It may still be in the catalog: `}
          {problem}. SoulSync tries again every day.
        </p>
      ) : null}
    </div>
  );
}

export function Made({ made, once }: { made: NewShareLink; once: boolean }) {
  return (
    <>
      <input
        className={c.url}
        value={made.url}
        readOnly
        aria-label="The link"
        onFocus={(ev) => ev.currentTarget.select()}
        data-share-url
      />
      {made.reach === 'home' ? (
        <p className={c.warn} role="status">
          <b>This only opens on your home network.</b> For someone elsewhere, this server needs an
          address that works from outside. An admin can set that up in Settings, under Devices.
        </p>
      ) : null}
      {made.reach === 'maybe' ? (
        <p className={c.warn} role="status">
          <b>Not tried from outside yet.</b> Open the link on a phone that isn't on your wifi and
          make sure the page shows.{once ? " Looking doesn't use it up, only Play does." : ''}
        </p>
      ) : null}
      {made.no_login ? (
        <p className={c.warn} role="status">
          <b>This server doesn't ask anyone to sign in.</b> The link has its address in it, so
          whoever gets it could open the rest of SoulSync too. An admin can turn on Require login
          first.
        </p>
      ) : null}
    </>
  );
}

/** the clipboard isn't there on plain http, so the field itself is the way back */
async function copy(url: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(url);
    return true;
  } catch {
    // settings can show several at once: the one with this address in it
    const fields = [...document.querySelectorAll<HTMLInputElement>('[data-share-url]')];
    const field = fields.find((f) => f.value === url);
    field?.focus();
    field?.select();
    try {
      return document.execCommand('copy');
    } catch {
      return false;
    }
  }
}

export function CopyLink({ url, title }: { url: string; title: string }) {
  const [said, setSaid] = useState<string | null>(null);
  const timer = useRef(0);
  const say = (words: string) => {
    setSaid(words);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setSaid(null), 2500);
  };
  return (
    <>
      {typeof navigator.share === 'function' ? (
        <button
          type="button"
          className={c.end}
          onClick={() => void navigator.share({ title, url }).catch(() => {})}
          data-nav
        >
          Send…
        </button>
      ) : null}
      <button
        type="button"
        className={e.sendBtn}
        onClick={() =>
          void copy(url).then((ok) => say(ok ? 'Copied' : 'Select the link and copy it'))
        }
        data-nav
      >
        {said === 'Copied' ? <CheckIcon /> : <LinkIcon />}
        <span aria-live="polite">{said ?? 'Copy the link'}</span>
      </button>
    </>
  );
}
