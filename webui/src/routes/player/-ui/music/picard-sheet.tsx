/**
 * "Open in Picard": the server hands the album or song to picard when picard
 * runs next to it. most often picard is on the computer you're sitting at, and
 * then musicbrainz's own page does it with its green arrow, so the sheet opens
 * with that link. picard's port is kept in this browser.
 */

import { useEffect, useState, useSyncExternalStore } from 'react';

import { Sheet } from '../sheet';
import sh from '../sheet.module.css';
import { sendToPicard, type PicardAnswer } from './credits-api';
import c from './credits.module.css';

interface Ask {
  title: string;
  album_id?: number;
  track_ids?: number[];
}

const PORT_KEY = 'soulsync:picard-port';
let asked: Ask | null = null;
const listeners = new Set<() => void>();

function set(next: Ask | null) {
  asked = next;
  listeners.forEach((l) => l());
}

export const openInPicard = (ask: Ask) => set(ask);

export function PicardHost() {
  const ask = useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => asked,
    () => null,
  );
  return ask ? <PicardSheet ask={ask} onClose={() => set(null)} /> : null;
}

const savedPort = () => {
  const port = Number(localStorage.getItem(PORT_KEY));
  return port >= 1 && port <= 65535 ? port : 8000;
};

/** the same link for another port */
export const withPort = (url: string, port: number) => url.replace(/tport=\d+/, `tport=${port}`);

function PicardSheet({ ask, onClose }: { ask: Ask; onClose: () => void }) {
  const [port, setPort] = useState(savedPort);
  const [answer, setAnswer] = useState<PicardAnswer | 'failed' | null>(null);
  const { title: _title, ...what } = ask;
  const key = JSON.stringify(what);
  useEffect(() => {
    let gone = false;
    sendToPicard({ ...JSON.parse(key), port: savedPort() }).then(
      (a) => gone || setAnswer(a),
      () => gone || setAnswer('failed'),
    );
    return () => {
      gone = true;
    };
  }, [key]);

  const pick = (next: number) => {
    setPort(next);
    if (next >= 1 && next <= 65535) localStorage.setItem(PORT_KEY, String(next));
  };

  let body;
  if (!answer) body = <p>Asking Picard…</p>;
  else if (answer === 'failed') body = <p className={sh.error}>That didn't work. Try again.</p>;
  else if (answer.opened) body = <p>It's open in Picard.</p>;
  else if (!answer.links.length)
    body = <p>MusicBrainz doesn't know this one yet, so Picard can't open it.</p>;
  else
    body = (
      <>
        <ol className={c.steps}>
          <li>Start Picard on this computer.</li>
          <li>Open the page below and press its green Tagger arrow.</li>
        </ol>
        <div className={c.links}>
          {answer.links.map((url, i) => (
            <a key={url} href={withPort(url, port)} target="_blank" rel="noreferrer" data-nav>
              {answer.links.length > 1
                ? `Open song ${i + 1} on MusicBrainz`
                : 'Open on MusicBrainz'}
            </a>
          ))}
        </div>
        <label className={sh.field}>
          Picard's port
          <input
            className={sh.input}
            type="number"
            min={1}
            max={65535}
            value={port || ''}
            onChange={(e) => pick(Number(e.target.value))}
          />
        </label>
      </>
    );
  return (
    <Sheet title="Open in Picard" subtitle={ask.title} onClose={onClose} calm>
      {body}
    </Sheet>
  );
}
