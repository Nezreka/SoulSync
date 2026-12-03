/**
 * /player/shares/<id>: something someone sent you, as a card. who sent it
 * and when, the picture with the moment it was sent from and their
 * reaction on its corner, their note, play it from the moment or the
 * start, and answer with a reaction. the sender sees the same card with
 * how it went: seen, started, watched, and the reaction they got back.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { createFileRoute, useNavigate } from '@tanstack/react-router';
import { useEffect, useState } from 'react';

import type { Share } from './-player.types';

import { remoteImage } from './-lib/images';
import { hideShare, inboxQuery, replyToShare, shareQuery } from './-player.api';
import { CheckIcon, InfoIcon, PlayIcon } from './-ui/icons';
import { notifyError } from './-ui/notice';
import { AnimatedEmoji } from './-ui/social/animated-emoji';
import { Avatar } from './-ui/social/avatar';
import { canPlayShare, shareHref, usePlayShare } from './-ui/social/play-share';
import { ReactionTray } from './-ui/social/reaction-tray';
import { ago, moment, reaction } from './-ui/social/reactions';
import e from './-ui/social/social.module.css';

export const Route = createFileRoute('/player/shares/$shareId')({
  component: SharePage,
});

const VERB: Record<string, string> = {
  track: 'listened to',
  album: 'listened to',
  audiobook: 'listened to',
  podcast_episode: 'listened to',
};

function SharePage() {
  const id = Number(Route.useParams().shareId);
  const queryClient = useQueryClient();
  const share = useQuery({ ...shareQuery(id), enabled: Number.isFinite(id), retry: false });
  // opening it marks it seen: Home's row and the count catch up
  const loaded = !!share.data;
  useEffect(() => {
    if (!loaded) return;
    void queryClient.invalidateQueries({ queryKey: inboxQuery().queryKey });
    void queryClient.invalidateQueries({ queryKey: ['player', 'social'], exact: true });
    void queryClient.invalidateQueries({ queryKey: ['player', 'notifications'] });
  }, [loaded, queryClient]);

  if (share.isLoading) {
    return (
      <div className={e.sharePage}>
        <div className={e.shareCard} data-loading="true" aria-busy="true" />
      </div>
    );
  }
  if (!share.data) {
    return (
      <div className={e.sharePage}>
        <div className={e.shareGone}>
          <h1 className={e.shareGoneTitle}>This one isn't here any more</h1>
          <p>It was taken off the list, or it isn't something this profile can open.</p>
        </div>
      </div>
    );
  }
  return <ShareCard share={share.data.share} mine={share.data.mine} />;
}

function ShareCard({ share, mine }: { share: Share; mine: boolean }) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const playShare = usePlayShare();
  const [reply, setReply] = useState(share.reply_emoji);
  const [busy, setBusy] = useState<string | null>(null);
  const [cantPlay, setCantPlay] = useState(false);
  const art = remoteImage(share.artwork, 'hero');
  const href = shareHref(share);
  const who = mine ? share.to : share.from;
  const name = who.name || 'Someone';
  const verb = VERB[share.item_type] ?? 'watched';
  const moved = share.at != null && share.at > 1;

  const play = async (fromMoment: boolean) => {
    setBusy(fromMoment ? 'moment' : 'start');
    setCantPlay(false);
    try {
      setCantPlay(!(await playShare(share, fromMoment)));
    } catch {
      setCantPlay(true);
    } finally {
      setBusy(null);
    }
  };

  const answer = (emoji: string) => {
    const was = reply;
    setReply(was === emoji ? null : emoji);
    replyToShare(share.id, emoji)
      .then((s) => {
        setReply(s.reply_emoji);
        queryClient.setQueryData(shareQuery(share.id).queryKey, { share: s, mine });
        void queryClient.invalidateQueries({ queryKey: inboxQuery().queryKey });
      })
      .catch((err: unknown) => {
        setReply(was);
        notifyError("That reaction didn't send")(err);
      });
  };

  const takeOff = async () => {
    setBusy('hide');
    try {
      await hideShare(share.id);
      await queryClient.invalidateQueries({ queryKey: inboxQuery().queryKey });
      void navigate({ to: '/player' });
    } catch (err) {
      notifyError("Couldn't take that off your list")(err);
      setBusy(null);
    }
  };

  return (
    <div className={e.sharePage}>
      {art ? (
        <div className={e.shareBackdrop} aria-hidden="true">
          <img src={art} alt="" decoding="async" />
        </div>
      ) : null}
      <article className={e.shareCard} aria-label={`${share.title}, from ${name}`}>
        <header className={e.shareFrom}>
          <Avatar who={who} size={44} />
          <span className={e.shareFromText}>
            <span className={e.shareFromName}>
              {mine ? `You sent ${name}` : `${name} sent you`}
            </span>
            <span className={e.shareWhen}>{ago(share.created_at)}</span>
          </span>
        </header>

        <div className={e.shareArt}>
          {art ? <img src={art} alt="" decoding="async" /> : <span className={e.shareArtBlank} />}
          {moved ? <span className={e.momentChip}>{moment(share.at!)}</span> : null}
          {share.emoji && reaction(share.emoji) ? (
            <span className={e.shareSticker}>
              <AnimatedEmoji
                id={share.emoji}
                size={76}
                play="loop"
                label={`${mine ? 'Your' : `${name}'s`} reaction: ${reaction(share.emoji)?.label}`}
              />
            </span>
          ) : null}
        </div>

        <h1 className={e.shareTitle}>{share.title}</h1>
        {share.subtitle ? <p className={e.shareSub}>{share.subtitle}</p> : null}

        {share.message ? (
          <blockquote className={e.bubble}>
            <p>{share.message}</p>
          </blockquote>
        ) : null}

        <div className={e.shareActions}>
          {canPlayShare(share) ? (
            <>
              <button
                type="button"
                className={e.sendBtn}
                onClick={() => void play(moved)}
                disabled={!!busy}
                data-nav
              >
                <PlayIcon />
                {moved ? `Play from ${moment(share.at!)}` : 'Play'}
              </button>
              {moved ? (
                <button
                  type="button"
                  className={e.ghostBtn}
                  onClick={() => void play(false)}
                  disabled={!!busy}
                  data-nav
                >
                  From the start
                </button>
              ) : null}
            </>
          ) : null}
          {href ? (
            <button
              type="button"
              className={e.ghostBtn}
              onClick={() => void navigate({ to: href as '/player' })}
              data-nav
            >
              <InfoIcon />
              Details
            </button>
          ) : null}
        </div>
        {cantPlay ? (
          <p className={e.sendError} role="alert">
            That didn't start. Try it from its page.
          </p>
        ) : null}

        {mine ? (
          <SenderState share={share} name={name} verb={verb} />
        ) : (
          <div className={e.shareReply}>
            <span className={e.sendLabel}>
              Send something back
              {reply ? <span className={e.sendLabelNote}>{reaction(reply)?.label}</span> : null}
            </span>
            <ReactionTray
              className={e.sendTray}
              label={`Answer ${name} with a reaction`}
              selected={reply}
              size={34}
              onPick={answer}
            />
            <button
              type="button"
              className={e.linkBtn}
              onClick={() => void takeOff()}
              disabled={busy === 'hide'}
              data-nav
            >
              {busy === 'hide' ? 'Taking it off…' : 'Take it off my list'}
            </button>
          </div>
        )}
      </article>
    </div>
  );
}

/** what the sender sees: how it went */
function SenderState({ share, name, verb }: { share: Share; name: string; verb: string }) {
  const steps = [
    { on: share.seen, text: share.seen ? `${name} saw it` : `${name} hasn't opened it yet` },
    { on: share.opened, text: share.opened ? `${name} started it` : 'Not started' },
    {
      on: share.finished,
      text: share.finished ? `${name} ${verb} it` : `Not ${verb} yet`,
    },
  ];
  return (
    <div className={e.shareState}>
      <ol className={e.steps}>
        {steps.map((s, i) => (
          <li key={i} className={e.step} data-on={s.on ? 'true' : undefined}>
            <span className={e.stepDot} aria-hidden="true">
              {s.on ? <CheckIcon /> : null}
            </span>
            {s.text}
          </li>
        ))}
      </ol>
      {share.reply_emoji && reaction(share.reply_emoji) ? (
        <div className={e.shareGot}>
          <AnimatedEmoji id={share.reply_emoji} size={48} play="loop" />
          <span>
            {name} reacted {reaction(share.reply_emoji)?.label.toLowerCase()}
            {share.reply_at ? ` · ${ago(share.reply_at)}` : ''}
          </span>
        </div>
      ) : null}
    </div>
  );
}
