/**
 * Send: a title, or a moment in it, to people on this server, with a note
 * and a reaction if you like. the people you sent to last come first. it
 * names who it goes to before you send ("Send to Ada") and after ("Sent to
 * Ada"), and who was left out because they can't watch it.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import type { SendResult } from '../../-player.api';
import type { SocialPerson } from '../../-player.types';

import { remoteImage } from '../../-lib/images';
import { sendShare, socialPeopleQuery } from '../../-player.api';
import { CheckIcon, SendIcon } from '../icons';
import { Sheet } from '../sheet';
import { AnimatedEmoji } from './animated-emoji';
import { Avatar } from './avatar';
import { ReactionTray } from './reaction-tray';
import { moment, reaction, useSocial } from './reactions';
import { closeSendSheet, useSendAsk, type SendAsk } from './send-store';
import e from './social.module.css';

const MAX_NOTE = 280;

const KIND: Record<string, string> = {
  movie: 'Movie',
  show: 'Show',
  episode: 'Episode',
  track: 'Song',
  album: 'Album',
  audiobook: 'Audiobook',
  youtube: 'Video',
  podcast_episode: 'Podcast episode',
};

const firstName = (p: SocialPerson) => p.name || 'Someone';

/** "Ada", "Ada and Ben", "3 people" */
function whoWords(names: string[]): string {
  if (names.length === 1) return names[0];
  if (names.length === 2) return `${names[0]} and ${names[1]}`;
  return `${names.length} people`;
}

export function SendSheetHost() {
  const ask = useSendAsk();
  const social = useSocial();
  if (!ask || !social) return null;
  return (
    <SendSheet
      key={`${ask.item.item_type}:${ask.item.item_id}:${ask.at ?? ''}`}
      ask={ask}
      capped={social.capped}
      onClose={closeSendSheet}
    />
  );
}

function SendSheet({
  ask,
  capped,
  onClose,
}: {
  ask: SendAsk;
  capped: boolean;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const people = useQuery(socialPeopleQuery());
  const [to, setTo] = useState<number[]>([]);
  const [fromMoment, setFromMoment] = useState(ask.at != null);
  const [note, setNote] = useState('');
  const [emoji, setEmoji] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<SendResult | null>(null);
  const { item } = ask;
  const art = remoteImage(item.artwork ?? null);
  const list = people.data ?? [];
  const chosen = list.filter((p) => to.includes(p.id));

  const toggle = (id: number) =>
    setTo((was) => (was.includes(id) ? was.filter((x) => x !== id) : [...was, id]));

  const send = async () => {
    if (!to.length || busy) return;
    setBusy(true);
    setError(null);
    try {
      const got = await sendShare({
        to,
        item,
        at: fromMoment && ask.at != null ? Math.round(ask.at) : null,
        message: capped ? undefined : note.trim() || undefined,
        emoji,
      });
      setDone(got);
      void queryClient.invalidateQueries({ queryKey: socialPeopleQuery().queryKey });
    } catch (err) {
      setError(err instanceof Error ? err.message : "That didn't send. Try again.");
    } finally {
      setBusy(false);
    }
  };

  if (done) {
    return (
      <Sheet
        title="Sent"
        onClose={onClose}
        footer={
          <button type="button" className={e.sendBtn} onClick={onClose} data-nav>
            Done
          </button>
        }
      >
        <div className={e.sent} role="status">
          <span className={e.sentGlow} aria-hidden="true" />
          <AnimatedEmoji id={emoji ?? 'sparkles'} size={112} play="loop" />
          <p className={e.sentTitle}>Sent to {whoWords(done.to)}</p>
          <p className={e.sentSub}>
            {item.title}
            {fromMoment && ask.at != null ? ` · from ${moment(ask.at)}` : ''}
          </p>
          {done.skipped.length ? (
            <p className={e.sentSkipped}>
              {whoWords(done.skipped)} can't watch this one, so it didn't go to them.
            </p>
          ) : null}
        </div>
      </Sheet>
    );
  }

  const label = chosen.length ? `Send to ${whoWords(chosen.map(firstName))}` : 'Pick someone';

  return (
    <Sheet
      title="Send to"
      subtitle="It lands on their Home and in their notifications."
      onClose={onClose}
      wide
      footer={
        <>
          {error ? (
            <p className={e.sendError} role="alert">
              {error}
            </p>
          ) : null}
          <button
            type="button"
            className={e.sendBtn}
            disabled={!to.length || busy}
            onClick={() => void send()}
            data-nav
          >
            <SendIcon />
            {busy ? 'Sending…' : label}
          </button>
        </>
      }
    >
      <div className={e.sendItem}>
        <span className={e.sendArt}>
          {art ? <img src={art} alt="" decoding="async" /> : null}
          {fromMoment && ask.at != null ? (
            <span className={e.momentChip}>{moment(ask.at)}</span>
          ) : null}
        </span>
        <span className={e.sendItemText}>
          <span className={e.sendKind}>{KIND[item.item_type] ?? 'Title'}</span>
          <span className={e.sendTitle}>{item.title}</span>
          {item.subtitle ? <span className={e.sendSub}>{item.subtitle}</span> : null}
        </span>
      </div>

      {ask.at != null ? (
        <div className={e.momentPick} role="radiogroup" aria-label="Where it starts">
          <button
            type="button"
            role="radio"
            aria-checked={fromMoment}
            className={e.momentOpt}
            onClick={() => setFromMoment(true)}
            data-nav
          >
            From {moment(ask.at)}
          </button>
          <button
            type="button"
            role="radio"
            aria-checked={!fromMoment}
            className={e.momentOpt}
            onClick={() => setFromMoment(false)}
            data-nav
          >
            From the start
          </button>
        </div>
      ) : null}

      <div className={e.sendLabel} id="send-people">
        Who
      </div>
      {people.isLoading ? (
        <div className={e.people} aria-hidden="true">
          {[0, 1, 2, 3].map((i) => (
            <span key={i} className={e.personSkeleton} />
          ))}
        </div>
      ) : list.length ? (
        <div className={e.people} role="group" aria-labelledby="send-people">
          {list.map((p) => {
            const on = to.includes(p.id);
            return (
              <label key={p.id} className={e.person} data-on={on ? 'true' : undefined}>
                <input
                  type="checkbox"
                  className={e.personBox}
                  checked={on}
                  onChange={() => toggle(p.id)}
                  data-nav
                />
                <span className={e.personFace}>
                  <Avatar who={p} size={56} />
                  <span className={e.personCheck} aria-hidden="true">
                    <CheckIcon />
                  </span>
                </span>
                <span className={e.personName}>{firstName(p)}</span>
              </label>
            );
          })}
        </div>
      ) : (
        <p className={e.sendEmpty}>
          {people.isError
            ? "Couldn't load the people on this server."
            : 'Nobody else is on this server yet.'}
        </p>
      )}

      {capped ? null : (
        <label className={e.noteField}>
          <span className={e.sendLabel}>A note</span>
          <textarea
            className={e.noteInput}
            placeholder="Why they'll love it"
            value={note}
            maxLength={MAX_NOTE}
            rows={2}
            onChange={(ev) => setNote(ev.target.value)}
            onKeyDown={(ev) => {
              if (ev.key === 'Enter' && (ev.metaKey || ev.ctrlKey)) {
                ev.preventDefault();
                void send();
              }
            }}
          />
          <span
            className={e.noteCount}
            data-near={note.length > MAX_NOTE - 30 ? 'true' : undefined}
          >
            {note.length}/{MAX_NOTE}
          </span>
        </label>
      )}

      <div className={e.sendLabel}>
        A reaction
        {emoji ? <span className={e.sendLabelNote}>{reaction(emoji)?.label}</span> : null}
      </div>
      <ReactionTray
        className={e.sendTray}
        label="Add a reaction"
        selected={emoji}
        size={30}
        onPick={(id) => setEmoji((was) => (was === id ? null : id))}
      />
    </Sheet>
  );
}
