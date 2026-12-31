/** find your headphones by name: autoeq's measured curves, through the server (#3059) */

import { useEffect, useRef, useState } from 'react';

import { apiClient } from '@/app/api-client';

import s from './eq-panel.module.css';

interface Found {
  id: string;
  name: string;
  by: string;
}

const TYPING = 300;

async function sayWhy(e: unknown): Promise<string> {
  const answer = (await (e as { response?: Response }).response?.json?.().catch(() => null)) as {
    error?: string;
  } | null;
  return answer?.error || "The server can't be reached.";
}

/** ``onPick`` gets the file's text and the headphones' name */
export function Headphones({ onPick }: { onPick: (text: string, name: string) => void }) {
  const [query, setQuery] = useState('');
  const [found, setFound] = useState<Found[] | null>(null);
  const [said, setSaid] = useState<string | null>(null);
  const [getting, setGetting] = useState<string | null>(null);
  const here = useRef(true);
  const wanted = query.trim();

  useEffect(() => {
    here.current = true;
    return () => void (here.current = false);
  }, []);

  useEffect(() => {
    setSaid(null);
    if (wanted.length < 2) {
      setFound(null);
      return;
    }
    // an answer to what was typed before is dropped, however late it comes
    const stop = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const got = await apiClient
          .get('player/headphones', { searchParams: { q: wanted }, signal: stop.signal })
          .json<{ headphones?: Found[] }>();
        if (!stop.signal.aborted) setFound(got.headphones ?? []);
      } catch (e) {
        if (stop.signal.aborted) return;
        const why = await sayWhy(e);
        if (stop.signal.aborted) return;
        setFound(null);
        setSaid(why);
      }
    }, TYPING);
    return () => {
      clearTimeout(timer);
      stop.abort();
    };
  }, [wanted]);

  const pick = async (h: Found) => {
    setSaid(null);
    setGetting(h.id);
    try {
      const got = await apiClient
        .get('player/headphones', { searchParams: { id: h.id } })
        .json<{ text: string }>();
      if (here.current) onPick(got.text, h.name);
    } catch (e) {
      const why = await sayWhy(e);
      if (here.current) setSaid(why);
    } finally {
      if (here.current) setGetting(null);
    }
  };

  return (
    <div className={s.find}>
      <input
        className={s.name}
        type="search"
        aria-label="Headphones"
        placeholder="Your headphones, like HD 650 or AirPods Pro"
        autoComplete="off"
        autoFocus
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        onKeyDown={(e) => {
          if (e.key !== 'Escape') e.stopPropagation(); // letters are shortcuts in the players
        }}
      />
      {found?.length ? (
        <ul className={s.found}>
          {found.map((h) => (
            <li key={h.id}>
              <button
                type="button"
                className={s.foundRow}
                disabled={getting !== null}
                onClick={() => void pick(h)}
              >
                <span>{h.name}</span>
                <small>{getting === h.id ? 'Getting it' : `Measured by ${h.by}`}</small>
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      {found && !found.length ? (
        <p className={s.said} role="status">
          No measurement of those. Try only the model, or load a file.
        </p>
      ) : null}
      {said ? (
        <p className={s.said} role="status">
          {said}
        </p>
      ) : null}
    </div>
  );
}
