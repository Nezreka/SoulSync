/**
 * comments on a title: what people on this server said about it, newest
 * first, and a box to add yours. everyone who can see the title reads
 * them; yours can be deleted. a comment takes reactions (yours are lit)
 * and replies, one level, under it on a thread line. above them, how many
 * people reacted while watching. marks (moments) live on the seek bar and
 * are listed too, so the ones others shared can be jumped to.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import type { Note } from '../-player.api';

import { clock } from '../-engine/timeline';
import { remoteImage } from '../-lib/images';
import { momentsQuery, noteEdits, notesQuery } from '../-player.api';
import s from './comments.module.css';
import { homeOnly } from './home-only';
import { ReactIcon, ReplyIcon } from './icons';
import { notifyError } from './notice';
import { AnimatedEmoji } from './social/animated-emoji';
import { ReactionPicker } from './social/reaction-tray';
import { ago, reaction, REACTIONS, useSocial } from './social/reactions';

export function Face({ note, small }: { note: Pick<Note, 'profile'>; small?: boolean }) {
  return (
    <span
      className={s.face}
      data-small={small ? 'true' : undefined}
      style={note.profile.avatar_color ? { background: note.profile.avatar_color } : undefined}
      aria-hidden="true"
    >
      {note.profile.avatar_url ? (
        <img src={remoteImage(note.profile.avatar_url) ?? undefined} alt="" />
      ) : (
        note.profile.name.charAt(0).toUpperCase()
      )}
    </span>
  );
}

/** the reaction order the tray uses, so chips sit the same way every time */
const ORDER = new Map(REACTIONS.map((r, i) => [r.id, i]));

export function Reactions({
  note,
  social,
  onReact,
}: {
  note: Note;
  social: boolean;
  onReact: (note: Note, emoji: string) => void;
}) {
  const counts = Object.entries(note.reactions ?? {})
    .filter(([id, n]) => n > 0 && reaction(id))
    .sort((a, b) => (ORDER.get(a[0]) ?? 99) - (ORDER.get(b[0]) ?? 99));
  const mine = new Set(note.my_reactions ?? []);
  if (!counts.length && !social) return null;
  return (
    <div className={s.reactions}>
      {counts.map(([id, n]) => {
        const r = reaction(id)!;
        const on = mine.has(id);
        return (
          <button
            key={id}
            type="button"
            className={s.chip}
            data-on={on ? 'true' : undefined}
            aria-pressed={on}
            aria-label={`${r.label}: ${n}${on ? ', yours' : ''}`}
            title={r.label}
            disabled={!social}
            onClick={() => onReact(note, id)}
            data-nav
          >
            <AnimatedEmoji id={id} size={18} play="once" replay={`${n}:${on}`} />
            <span className={s.chipCount}>{n}</span>
          </button>
        );
      })}
      {social ? (
        <ReactionPicker
          label="Add a reaction"
          buttonClass={s.addReaction}
          button={<ReactIcon />}
          selected={note.my_reactions ?? []}
          placement="below"
          onPick={(id) => onReact(note, id)}
        />
      ) : null}
    </div>
  );
}

export const Comments = homeOnly(CommentsHere);

function CommentsHere({
  itemType,
  itemId,
  title,
}: {
  itemType: string;
  itemId: string;
  title: string;
}) {
  const queryClient = useQueryClient();
  const social = !!useSocial();
  const notes = useQuery(notesQuery(itemType, itemId));
  const activity = useQuery({ ...momentsQuery(itemType, itemId), enabled: social, retry: false });
  const [body, setBody] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [replyTo, setReplyTo] = useState<number | null>(null);
  const [reply, setReply] = useState('');
  const [replyBusy, setReplyBusy] = useState(false);
  const key = notesQuery(itemType, itemId).queryKey;
  const all = notes.data ?? [];
  const comments = all.filter((n) => n.at === null && !n.parent_id);
  const repliesTo = new Map<number, Note[]>();
  for (const n of all) {
    if (n.at !== null || !n.parent_id) continue;
    repliesTo.set(n.parent_id, [...(repliesTo.get(n.parent_id) ?? []), n]);
  }
  // replies read in the order they were said
  for (const list of repliesTo.values()) list.sort((a, b) => a.created_at - b.created_at);
  const marks = all.filter((n) => n.at !== null && (n.shared || n.mine));
  const refresh = () => queryClient.invalidateQueries({ queryKey: key });
  const line = activity.data?.line;
  const top = activity.data?.activity.top ?? [];

  const post = async () => {
    if (!body.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await noteEdits.add(itemType, itemId, { body: body.trim() });
      setBody('');
      await refresh();
    } catch {
      setError("That didn't post. Try again.");
    } finally {
      setBusy(false);
    }
  };

  const postReply = async (parent: number) => {
    if (!reply.trim()) return;
    setReplyBusy(true);
    try {
      await noteEdits.add(itemType, itemId, { body: reply.trim(), parent_id: parent });
      setReply('');
      setReplyTo(null);
      await refresh();
    } catch (err) {
      notifyError("That reply didn't post")(err);
    } finally {
      setReplyBusy(false);
    }
  };

  const react = (note: Note, emoji: string) => {
    // lit at once; the server's count replaces it
    const had = (note.my_reactions ?? []).includes(emoji);
    const bump = (n: Note): Note => {
      if (n.id !== note.id) return n;
      const counts = { ...n.reactions };
      counts[emoji] = Math.max(0, (counts[emoji] ?? 0) + (had ? -1 : 1));
      const mine = had
        ? (n.my_reactions ?? []).filter((x) => x !== emoji)
        : [...(n.my_reactions ?? []), emoji];
      return { ...n, reactions: counts, my_reactions: mine };
    };
    queryClient.setQueryData<Note[]>(key, (old) => old?.map(bump));
    noteEdits
      .react(note.id, emoji)
      .then((got) =>
        queryClient.setQueryData<Note[]>(key, (old) =>
          old?.map((n) =>
            n.id === note.id
              ? { ...n, reactions: got.reactions, my_reactions: got.my_reactions }
              : n,
          ),
        ),
      )
      .catch((err: unknown) => {
        void refresh();
        notifyError("That reaction didn't save")(err);
      });
  };

  const remove = (n: Note) =>
    void noteEdits.remove(n.id).then(refresh).catch(notifyError("Couldn't delete that"));

  const head = (n: Note) => (
    <div className={s.itemHead}>
      <span className={s.name}>{n.mine ? 'You' : n.profile.name}</span>
      <span className={s.when}>
        {ago(n.created_at)}
        {n.edited_at ? ' · edited' : ''}
      </span>
      {n.mine ? (
        <button type="button" className={s.remove} onClick={() => remove(n)} data-nav>
          Delete
        </button>
      ) : null}
    </div>
  );

  return (
    <section className={s.box} aria-label="Comments">
      <h2 className={s.title}>
        Comments
        {comments.length ? <span className={s.count}>{comments.length}</span> : null}
      </h2>
      {line ? (
        <p className={s.activity}>
          <span className={s.activityFaces} aria-hidden="true">
            {top.map((id, i) => (
              <AnimatedEmoji key={id} id={id} size={22} play="once" delay={i * 120} />
            ))}
          </span>
          {line} while watching
        </p>
      ) : null}
      <form
        className={s.compose}
        onSubmit={(e) => {
          e.preventDefault();
          void post();
        }}
      >
        <textarea
          className={s.input}
          placeholder={`Say something about ${title}`}
          value={body}
          maxLength={1000}
          rows={2}
          onChange={(e) => setBody(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
              e.preventDefault();
              void post();
            }
          }}
          aria-label="Your comment"
        />
        <div className={s.composeRow}>
          <span className={s.hint}>Everyone on this server who can see it reads it.</span>
          <button type="submit" className={s.post} disabled={!body.trim() || busy} data-nav>
            {busy ? 'Posting…' : 'Post'}
          </button>
        </div>
        {error ? <p className={s.error}>{error}</p> : null}
      </form>

      {notes.isLoading ? <p className={s.hint}>Loading…</p> : null}
      {!notes.isLoading && !comments.length ? (
        <p className={s.empty}>Nobody has said anything yet. Be the first.</p>
      ) : null}
      <ol className={s.list}>
        {comments.map((n) => {
          const replies = repliesTo.get(n.id) ?? [];
          return (
            <li key={n.id} className={s.item}>
              <Face note={n} />
              <div className={s.itemBody}>
                {head(n)}
                <p className={s.text}>{n.body}</p>
                <div className={s.actions}>
                  <Reactions note={n} social={social} onReact={react} />
                  {social ? (
                    <button
                      type="button"
                      className={s.replyBtn}
                      aria-expanded={replyTo === n.id}
                      onClick={() => {
                        setReplyTo(replyTo === n.id ? null : n.id);
                        setReply('');
                      }}
                      data-nav
                    >
                      <ReplyIcon />
                      Reply
                    </button>
                  ) : null}
                </div>
                {replies.length || replyTo === n.id ? (
                  <ol className={s.thread}>
                    {replies.map((r) => (
                      <li key={r.id} className={s.reply}>
                        <Face note={r} small />
                        <div className={s.itemBody}>
                          {head(r)}
                          <p className={s.text}>{r.body}</p>
                          <div className={s.actions}>
                            <Reactions note={r} social={social} onReact={react} />
                          </div>
                        </div>
                      </li>
                    ))}
                    {replyTo === n.id ? (
                      <li className={s.reply}>
                        <form
                          className={s.replyForm}
                          onSubmit={(e) => {
                            e.preventDefault();
                            void postReply(n.id);
                          }}
                        >
                          <textarea
                            className={s.input}
                            placeholder={`Reply to ${n.mine ? 'yourself' : n.profile.name}`}
                            value={reply}
                            maxLength={1000}
                            rows={2}
                            autoFocus
                            onChange={(e) => setReply(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
                                e.preventDefault();
                                void postReply(n.id);
                              } else if (e.key === 'Escape') {
                                e.preventDefault();
                                setReplyTo(null);
                              }
                            }}
                            aria-label={`Your reply to ${n.profile.name}`}
                          />
                          <div className={s.composeRow}>
                            <button
                              type="button"
                              className={s.remove}
                              onClick={() => setReplyTo(null)}
                              data-nav
                            >
                              Cancel
                            </button>
                            <button
                              type="submit"
                              className={s.post}
                              disabled={!reply.trim() || replyBusy}
                              data-nav
                            >
                              {replyBusy ? 'Replying…' : 'Reply'}
                            </button>
                          </div>
                        </form>
                      </li>
                    ) : null}
                  </ol>
                ) : null}
              </div>
            </li>
          );
        })}
      </ol>

      {marks.length ? (
        <>
          <h3 className={s.sub}>Marked moments</h3>
          <ol className={s.marks}>
            {marks.map((n) => (
              <li key={n.id} className={s.mark}>
                <span className={s.markAt}>{clock(n.at!)}</span>
                <span className={s.markText}>
                  <span className={s.name}>{n.mine ? 'You' : n.profile.name}</span>
                  {n.body ? ` · ${n.body}` : ''}
                </span>
                {n.mine ? (
                  <button type="button" className={s.remove} onClick={() => remove(n)} data-nav>
                    Remove
                  </button>
                ) : null}
              </li>
            ))}
          </ol>
        </>
      ) : null}
    </section>
  );
}
