/**
 * Reviews on your server: the score (average, how many, how the stars
 * fall), your review on top (write one, change it, take it down), then
 * everyone else's you may read, newest, most helpful or friends first.
 * spoilers stay blurred until tapped. a review takes reactions and replies
 * the way a comment does, and a "helpful" from anyone but its author.
 * nothing here is in the way: one quiet section under the rest.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';

import type { Note } from '../../-player.api';
import type { RateMeta, Review, ReviewSort, ReviewsPage, ServerScore } from './ratings-api';

import { noteEdits } from '../../-player.api';
import { Face, Reactions } from '../comments';
import c from '../comments.module.css';
import { homeOnly } from '../home-only';
import { notifyError } from '../notice';
import { ConfirmSheet } from '../sheet';
import { ago, useSocial } from '../social/reactions';
import { rateEdits, reviewsQuery, starsText } from './ratings-api';
import r from './ratings.module.css';
import { Stars, StarPicker } from './stars';
import { invalidateRatings } from './title-rating';

const MAX = 5000;
const SORTS: { value: ReviewSort; label: string }[] = [
  { value: 'newest', label: 'Newest' },
  { value: 'helpful', label: 'Most helpful' },
  { value: 'friends', label: 'Friends first' },
];

export const HALVES = ['0.5', '1', '1.5', '2', '2.5', '3', '3.5', '4', '4.5', '5'] as const;

/** "½★", "4★", "4½★" */
export function halfStars(k: string): string {
  const v = Number(k);
  const whole = Math.floor(v);
  return `${whole || ''}${v % 1 ? '½' : ''}★`;
}

/** "12 people gave 4★" */
export function gaveWords(n: number, k: string): string {
  const who = n === 0 ? 'Nobody' : n === 1 ? '1 person' : `${n} people`;
  return `${who} gave ${halfStars(k)}`;
}

/** each half star's bar, as a share of the biggest one (0: nobody) */
export function barHeights(dist: Record<string, number>): number[] {
  const counts = HALVES.map((k) => dist[k] ?? 0);
  const most = Math.max(0, ...counts);
  return counts.map((n) => (most ? Math.round((n / most) * 100) : 0));
}

/**
 * what the chart says before you point at it: the one rating, the most
 * common one, or (a tie) where they range. never a "most" that isn't
 */
export function restingWords(counts: readonly number[]): string {
  const total = counts.reduce((a, b) => a + b, 0);
  if (!total) return '';
  const most = Math.max(...counts);
  const tops = counts.flatMap((n, i) => (n === most ? [i] : []));
  if (total === 1) return gaveWords(1, HALVES[tops[0]]);
  if (tops.length === 1) return `Most gave ${halfStars(HALVES[tops[0]])}`;
  const used = counts.flatMap((n, i) => (n ? [i] : []));
  return `From ${halfStars(HALVES[used[0]])} to ${halfStars(HALVES[used[used.length - 1]])}`;
}

/**
 * how the stars fall, letterboxd style: ten columns from ½ to 5, each bar
 * sized against the biggest. point at one (or tap it) to read it
 */
export function Distribution({ server }: { server: ServerScore }) {
  const [active, setActive] = useState<string | null>(null);
  const heights = barHeights(server.distribution);
  const counts = HALVES.map((k) => server.distribution[k] ?? 0);
  const caption = active
    ? gaveWords(server.distribution[active] ?? 0, active)
    : restingWords(counts);
  return (
    <div className={r.distWrap}>
      <div className={r.dist} role="group" aria-label="How people here rated it">
        {HALVES.map((k, i) => (
          <button
            key={k}
            type="button"
            className={r.distCol}
            aria-label={gaveWords(counts[i], k)}
            aria-pressed={active === k}
            data-empty={counts[i] ? undefined : 'true'}
            onPointerEnter={(e) => e.pointerType !== 'touch' && setActive(k)}
            onPointerLeave={(e) => e.pointerType !== 'touch' && setActive(null)}
            onFocus={() => setActive(k)}
            onBlur={() => setActive(null)}
            // a tap selects (hover already may have): tapping away clears it
            onClick={() => setActive(k)}
          >
            <span className={r.distBar} style={{ height: `${heights[i]}%` }} />
          </button>
        ))}
      </div>
      <div className={r.distScale} aria-hidden="true">
        <span>½★</span>
        <span>5★</span>
      </div>
      <p className={r.distCaption} aria-live="polite">
        {caption}
      </p>
    </div>
  );
}

function Summary({ page }: { page: ReviewsPage }) {
  const sv = page.server;
  if (!sv.count || sv.average === null) return null;
  return (
    <div className={r.summary}>
      <div className={r.summaryScore}>
        <span className={r.summaryValue}>{sv.average.toFixed(1)}</span>
        <Stars value={Math.round(sv.average * 2) / 2} size={14} />
        <span className={r.summaryCount}>
          {sv.count} {sv.count === 1 ? 'rating' : 'ratings'}
        </span>
      </div>
      <Distribution server={sv} />
    </div>
  );
}

/** the words, blurred when they give something away, folded when long */
function Words({ review }: { review: Review }) {
  const [shown, setShown] = useState(false);
  const [open, setOpen] = useState(false);
  if (!review.body) return null;
  const long = review.body.length > 600;
  if (review.spoiler && !shown && !review.mine) {
    return (
      <button
        type="button"
        className={r.spoiler}
        onClick={() => setShown(true)}
        aria-label="This review has spoilers. Show it."
        data-nav
      >
        <span className={r.spoilerText} aria-hidden="true">
          {review.body.slice(0, 280)}
        </span>
        <span className={r.spoilerLabel}>Spoilers · tap to read</span>
      </button>
    );
  }
  return (
    <div>
      <p className={r.body} data-clamped={long && !open ? 'true' : undefined}>
        {review.body}
      </p>
      {long ? (
        <button type="button" className={r.linkBtn} onClick={() => setOpen((v) => !v)} data-nav>
          {open ? 'Show less' : 'Read more'}
        </button>
      ) : null}
    </div>
  );
}

function Composer({
  kind,
  id,
  page,
  meta,
  onDone,
}: {
  kind: string;
  id: string;
  page: ReviewsPage;
  meta?: RateMeta;
  onDone: () => void;
}) {
  const queryClient = useQueryClient();
  const mine = page.mine;
  const [stars, setStars] = useState<number | null>(mine?.rating ?? page.rating ?? null);
  const [body, setBody] = useState(mine?.body ?? '');
  const [spoiler, setSpoiler] = useState(mine?.spoiler ?? false);
  const [shared, setShared] = useState(mine?.shared ?? true);
  const [busy, setBusy] = useState(false);
  const words = page.can.words;
  const save = async () => {
    if (!stars) return;
    setBusy(true);
    try {
      await rateEdits.saveReview(kind, id, {
        rating: stars,
        ...(words ? { body: body.trim() } : {}),
        spoiler,
        shared,
        meta,
      });
      invalidateRatings(queryClient, kind, id);
      onDone();
    } catch (err) {
      notifyError("That review didn't save")(err);
    } finally {
      setBusy(false);
    }
  };
  return (
    <form
      className={r.composer}
      onSubmit={(e) => {
        e.preventDefault();
        void save();
      }}
    >
      <div className={r.composerStars}>
        <StarPicker value={stars} onChange={setStars} size={28} label="Your rating" />
        <span className={r.yoursValue}>{stars ? starsText(stars) : 'Tap a star'}</span>
      </div>
      {words ? (
        <>
          <textarea
            className={c.input}
            placeholder="What did you think? (optional)"
            value={body}
            maxLength={MAX}
            rows={4}
            autoFocus
            onChange={(e) => setBody(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
                e.preventDefault();
                void save();
              } else if (e.key === 'Escape') {
                e.preventDefault();
                onDone();
              }
            }}
            aria-label="Your review"
          />
          {body.length > MAX - 400 ? (
            <span className={c.hint}>{MAX - body.length} characters left</span>
          ) : null}
        </>
      ) : (
        <p className={c.hint}>Reviews on this profile are stars only.</p>
      )}
      <div className={r.composerRow}>
        <span className={r.toggles}>
          {words ? (
            <label className={r.toggle}>
              <input
                type="checkbox"
                checked={spoiler}
                onChange={(e) => setSpoiler(e.target.checked)}
              />
              Has spoilers
            </label>
          ) : null}
          <label className={r.toggle}>
            <input
              type="checkbox"
              checked={!shared}
              onChange={(e) => setShared(!e.target.checked)}
            />
            Only me
          </label>
        </span>
        <span className={r.composerButtons}>
          <button type="button" className={c.remove} onClick={onDone} data-nav>
            Cancel
          </button>
          <button type="submit" className={c.post} disabled={!stars || busy} data-nav>
            {busy ? 'Saving…' : mine ? 'Save' : 'Post'}
          </button>
        </span>
      </div>
      <p className={c.hint}>
        {shared
          ? 'Everyone on this server who can see it reads your review.'
          : 'Only you see this review. Your stars still count in the server score.'}
      </p>
    </form>
  );
}

function ReviewCard({
  review,
  kind,
  id,
  social,
  moderate,
  onEdit,
  highlight,
}: {
  review: Review;
  kind: string;
  id: string;
  social: boolean;
  moderate: boolean;
  onEdit?: () => void;
  highlight?: boolean;
}) {
  const queryClient = useQueryClient();
  const [replying, setReplying] = useState(false);
  const [reply, setReply] = useState('');
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const refresh = () => invalidateRatings(queryClient, kind, id);
  const patch = (fn: (rv: Review) => Review) =>
    queryClient.setQueriesData<ReviewsPage>({ queryKey: ['player', 'reviews', kind, id] }, (old) =>
      old
        ? {
            ...old,
            mine: old.mine && old.mine.id === review.id ? fn(old.mine) : old.mine,
            reviews: old.reviews.map((x) => (x.id === review.id ? fn(x) : x)),
          }
        : old,
    );
  const helpful = () => {
    patch((x) => ({
      ...x,
      my_helpful: !x.my_helpful,
      helpful: x.helpful + (x.my_helpful ? -1 : 1),
    }));
    rateEdits
      .helpful(review.id)
      .then((got) => patch((x) => ({ ...x, helpful: got.helpful, my_helpful: got.my_helpful })))
      .catch((err: unknown) => {
        refresh();
        notifyError("That didn't save")(err);
      });
  };
  const react = (_: Note, emoji: string) =>
    void rateEdits
      .react(review.id, emoji)
      .then((got) =>
        patch((x) => ({ ...x, reactions: got.reactions, my_reactions: got.my_reactions })),
      )
      .catch(notifyError("That reaction didn't save"));
  const reactReply = (n: Note, emoji: string) =>
    void noteEdits.react(n.id, emoji).then(refresh).catch(notifyError("That reaction didn't save"));
  const postReply = async () => {
    if (!reply.trim()) return;
    setBusy(true);
    try {
      await rateEdits.reply(review.id, reply.trim());
      setReply('');
      setReplying(false);
      refresh();
    } catch (err) {
      notifyError("That reply didn't post")(err);
    } finally {
      setBusy(false);
    }
  };
  const remove = () =>
    void rateEdits
      .removeReview(review.id)
      .then(refresh)
      .catch(notifyError("Couldn't delete that review"))
      .finally(() => setConfirm(false));
  const asNote = {
    id: review.note_id,
    reactions: review.reactions,
    my_reactions: review.my_reactions,
  } as Note;
  const name = review.mine ? 'You' : review.profile.name;
  return (
    <li
      className={`${c.item} ${r.card}`}
      id={`review-${review.id}`}
      data-mine={review.mine ? 'true' : undefined}
      data-highlight={highlight ? 'true' : undefined}
    >
      <Face note={review} />
      <div className={c.itemBody}>
        <div className={r.cardHead}>
          <span className={c.name}>{name}</span>
          {review.rating ? <Stars value={review.rating} size={13} /> : null}
          {review.friend ? <span className={r.tag}>Friend</span> : null}
          {review.mine && !review.shared ? <span className={r.tag}>Only you</span> : null}
          {review.spoiler ? <span className={r.tag}>Spoilers</span> : null}
          <span className={c.when}>
            {ago(review.created_at)}
            {review.edited_at ? ` · edited ${ago(review.edited_at)}` : ''}
          </span>
        </div>
        <Words review={review} />
        <div className={c.actions}>
          {!review.mine && social ? (
            <button
              type="button"
              className={r.helpful}
              aria-pressed={review.my_helpful}
              onClick={helpful}
              data-nav
            >
              Helpful{review.helpful ? ` · ${review.helpful}` : ''}
            </button>
          ) : review.helpful ? (
            <span className={r.helpfulCount}>{review.helpful} found this helpful</span>
          ) : null}
          {review.shared ? <Reactions note={asNote} social={social} onReact={react} /> : null}
          {social && review.shared ? (
            <button
              type="button"
              className={c.replyBtn}
              aria-expanded={replying}
              onClick={() => setReplying((v) => !v)}
              data-nav
            >
              Reply
            </button>
          ) : null}
          {review.mine && onEdit ? (
            <button type="button" className={c.remove} onClick={onEdit} data-nav>
              Edit
            </button>
          ) : null}
          {review.mine || moderate ? (
            <button
              type="button"
              className={c.remove}
              data-mod={review.mine ? undefined : 'true'}
              onClick={() => setConfirm(true)}
              data-nav
            >
              {review.mine ? 'Delete' : 'Take down'}
            </button>
          ) : null}
        </div>
        {review.replies.length || replying ? (
          <ol className={c.thread}>
            {review.replies.map((n) => (
              <li key={n.id} className={c.reply}>
                <Face note={n} small />
                <div className={c.itemBody}>
                  <div className={c.itemHead}>
                    <span className={c.name}>{n.mine ? 'You' : n.profile.name}</span>
                    <span className={c.when}>{ago(n.created_at)}</span>
                    {n.mine ? (
                      <button
                        type="button"
                        className={c.remove}
                        onClick={() =>
                          void noteEdits
                            .remove(n.id)
                            .then(refresh)
                            .catch(notifyError("Couldn't delete that"))
                        }
                        data-nav
                      >
                        Delete
                      </button>
                    ) : null}
                  </div>
                  <p className={c.text}>{n.body}</p>
                  <div className={c.actions}>
                    <Reactions note={n} social={social} onReact={reactReply} />
                  </div>
                </div>
              </li>
            ))}
            {replying ? (
              <li className={c.reply}>
                <form
                  className={c.replyForm}
                  onSubmit={(e) => {
                    e.preventDefault();
                    void postReply();
                  }}
                >
                  <textarea
                    className={c.input}
                    placeholder={`Reply to ${name === 'You' ? 'yourself' : name}`}
                    value={reply}
                    maxLength={1000}
                    rows={2}
                    autoFocus
                    onChange={(e) => setReply(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
                        e.preventDefault();
                        void postReply();
                      } else if (e.key === 'Escape') {
                        e.preventDefault();
                        setReplying(false);
                      }
                    }}
                    aria-label="Your reply"
                  />
                  <div className={c.composeRow}>
                    <button
                      type="button"
                      className={c.remove}
                      onClick={() => setReplying(false)}
                      data-nav
                    >
                      Cancel
                    </button>
                    <button
                      type="submit"
                      className={c.post}
                      disabled={!reply.trim() || busy}
                      data-nav
                    >
                      {busy ? 'Replying…' : 'Reply'}
                    </button>
                  </div>
                </form>
              </li>
            ) : null}
          </ol>
        ) : null}
      </div>
      {confirm ? (
        <ConfirmSheet
          title={review.mine ? 'Delete your review?' : `Take down ${review.profile.name}'s review?`}
          confirm={review.mine ? 'Delete' : 'Take down'}
          danger
          onClose={() => setConfirm(false)}
          onConfirm={remove}
        >
          {review.mine
            ? 'Its replies and reactions go with it. Your rating stays.'
            : 'It comes off this server for everyone, with its replies and reactions.'}
        </ConfirmSheet>
      ) : null}
    </li>
  );
}

/** ?review=12 (a notification): that one, scrolled to and lit for a moment */
function useLinkedReview(): number | null {
  const [id] = useState(() => {
    try {
      const n = Number(new URLSearchParams(window.location.search).get('review'));
      return Number.isInteger(n) && n > 0 ? n : null;
    } catch {
      return null;
    }
  });
  return id;
}

export const ServerReviews = homeOnly(ServerReviewsHere);

function ServerReviewsHere({
  kind,
  id,
  title,
  meta,
}: {
  kind: string;
  id: string;
  title: string;
  meta?: RateMeta;
}) {
  const [sort, setSort] = useState<ReviewSort>('newest');
  const [editing, setEditing] = useState(false);
  const q = useQuery(reviewsQuery(kind, id, sort));
  const social = !!useSocial();
  const linked = useLinkedReview();
  const page = q.data;
  useEffect(() => {
    if (!linked || !page) return;
    const t = window.setTimeout(
      () =>
        document
          .getElementById(`review-${linked}`)
          ?.scrollIntoView({ behavior: 'smooth', block: 'center' }),
      200,
    );
    return () => window.clearTimeout(t);
  }, [linked, page]);
  // "Write a review" from the rate-it card lands here with the box open
  const wantsBox =
    !!page && page.can.review && !page.mine && window.location.hash === '#server-reviews';
  useEffect(() => {
    if (!wantsBox) return;
    setEditing(true);
    const t = window.setTimeout(
      () =>
        document
          .getElementById('server-reviews')
          ?.scrollIntoView({ behavior: 'smooth', block: 'start' }),
      200,
    );
    return () => window.clearTimeout(t);
  }, [wantsBox]);
  if (!page) return null;
  const others = page.reviews;
  const canWrite = page.can.review;
  const empty = !others.length && !page.mine && !page.server.count;
  // the guest with nothing to read: no section at all
  if (empty && !canWrite) return null;
  return (
    <section
      className={`${c.box} ${r.section}`}
      id="server-reviews"
      aria-label="Reviews on your server"
    >
      <h2 className={c.title}>
        Reviews on your server
        {page.total + (page.mine ? 1 : 0) ? (
          <span className={c.count}>{page.total + (page.mine ? 1 : 0)}</span>
        ) : null}
      </h2>
      <Summary page={page} />

      {canWrite && editing ? (
        <Composer kind={kind} id={id} page={page} meta={meta} onDone={() => setEditing(false)} />
      ) : null}
      {canWrite && !editing && !page.mine ? (
        <button type="button" className={r.writeBtn} onClick={() => setEditing(true)} data-nav>
          {page.rating ? `Review ${title}` : `Rate and review ${title}`}
        </button>
      ) : null}
      {page.mine && !editing ? (
        <ol className={c.list}>
          <ReviewCard
            review={page.mine}
            kind={kind}
            id={id}
            social={social}
            moderate={false}
            onEdit={() => setEditing(true)}
            highlight={linked === page.mine.id}
          />
        </ol>
      ) : null}

      {others.length > 1 ? (
        <div className={r.sorts} role="group" aria-label="Sort reviews">
          {SORTS.filter((x) => x.value !== 'friends' || social).map((x) => (
            <button
              key={x.value}
              type="button"
              className={r.sortPill}
              aria-pressed={sort === x.value}
              onClick={() => setSort(x.value)}
              data-nav
            >
              {x.label}
            </button>
          ))}
        </div>
      ) : null}
      {others.length ? (
        <ol className={c.list}>
          {others.map((rv) => (
            <ReviewCard
              key={rv.id}
              review={rv}
              kind={kind}
              id={id}
              social={social}
              moderate={page.can.moderate}
              highlight={linked === rv.id}
            />
          ))}
        </ol>
      ) : !page.mine ? (
        <p className={c.empty}>
          {page.server.count
            ? 'Rated here, not reviewed yet.'
            : 'Nobody here has reviewed this yet.'}
        </p>
      ) : null}
    </section>
  );
}
