/**
 * The server's name at the top of the player's sidebar. With friends' servers
 * to visit it opens a short list: this server, and each friend, online or not.
 * Picking one starts the player again there (platform/place.ts). With none it
 * stays plain text, as it always was.
 */

import { useQuery } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';

import { apiClient, readJson } from '@/app/api-client';
import { currentPlace, type Place, setPlace } from '@/platform/place';
import { appURL } from '@/platform/url-base';

import s from './place-switcher.module.css';

interface FriendPlace {
  id: number;
  name: string;
  online: boolean;
}

export function go(place: Place | null) {
  setPlace(place);
  window.location.assign(appURL('/player'));
}

export function PlaceSwitcher({ homeName }: { homeName: string }) {
  const here = currentPlace();
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement | null>(null);
  const friends = useQuery({
    queryKey: ['player', 'friends'],
    queryFn: () => readJson<{ friends: FriendPlace[] }>(apiClient.get('friends')),
    staleTime: 30_000,
    retry: false,
  });
  const list = friends.data?.friends ?? [];
  // a friend's title from this server's own rail: /player?visit=3&to=...
  const asked = typeof location === 'object' ? new URLSearchParams(location.search) : null;
  const visit = Number(asked?.get('visit') || 0);
  useEffect(() => {
    if (!visit || !friends.isSuccess) return;
    const friend = list.find((f) => f.id === visit);
    const to = asked?.get('to') || '/player';
    setPlace(friend ? { id: friend.id, name: friend.name } : here);
    window.location.replace(appURL(to.startsWith('/player') ? to : '/player'));
    // once, when the list is in
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, [visit, friends.isSuccess]);
  // a visit to a friend this profile may no longer see ends here
  const gone = here !== null && friends.isSuccess && !list.some((f) => f.id === here.id);
  useEffect(() => {
    if (gone) go(null);
  }, [gone]);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => {
      if (!box.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', away);
    return () => document.removeEventListener('mousedown', away);
  }, [open]);

  const name = here ? here.name : homeName;
  if (!list.length && !here) return <span className={s.word}>{homeName}</span>;
  return (
    <div className={s.box} ref={box}>
      <button
        type="button"
        className={s.button}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        <span className={s.word}>{name}</span>
        {here ? <span className={s.visiting}>Visiting</span> : null}
        <span className={s.caret} aria-hidden>
          ▾
        </span>
      </button>
      {open ? (
        <div className={s.menu} role="menu" aria-label="Servers">
          <button
            type="button"
            role="menuitemradio"
            aria-checked={!here}
            className={s.item}
            onClick={() => (here ? go(null) : setOpen(false))}
          >
            {homeName}
            <span className={s.dim}>Your server</span>
          </button>
          {list.map((f) => (
            <button
              key={f.id}
              type="button"
              role="menuitemradio"
              aria-checked={here?.id === f.id}
              className={s.item}
              onClick={() => (here?.id === f.id ? setOpen(false) : go({ id: f.id, name: f.name }))}
            >
              {f.name}
              <span className={s.dim}>
                <span className={s.dot} data-online={f.online || undefined} />
                {f.online ? 'Online' : 'Offline'}
              </span>
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
}
