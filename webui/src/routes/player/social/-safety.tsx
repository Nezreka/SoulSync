/** the way out of somebody: report them, block them, or let them back */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { refusalText } from '@/app/api-client';

import { MoreIcon } from '../-ui/icons';
import { notify } from '../-ui/notice';
import { ReportSheet, type Reported } from '../-ui/report-sheet';
import c from '../-ui/safety.module.css';
import { ConfirmSheet, Sheet } from '../-ui/sheet';
import { blockSomebody, removeFriend, socialOverviewQuery } from './-social.api';

/** whether you can block them, whether you did, and doing it */
export function useBlocking(profileId: number, handle: string) {
  const qc = useQueryClient();
  const overview = useQuery(socialOverviewQuery(profileId)).data;
  const theirs = overview?.blocked?.find((x) => x.profile.handle === handle);
  const change = async (go: () => Promise<unknown>, done: string) => {
    try {
      await go();
      notify(done);
    } catch (e) {
      notify(await refusalText(e, "That didn't work. Try again in a moment."), 'error');
    }
    await qc.invalidateQueries({ queryKey: ['player', 'social'] });
  };
  return {
    /** there's somewhere to send a report, and they aren't from this house */
    reachable: !!overview?.configured && !overview.household.some((x) => x.handle === handle),
    /** it's your profile that blocks theirs */
    can: !!overview?.profile?.enabled,
    blocked: !!theirs,
    block: () =>
      change(
        () => blockSomebody(profileId, handle),
        `@${handle} is blocked. You can undo it under Friends.`,
      ),
    unblock: () =>
      change(
        () => removeFriend(profileId, theirs!.friendship_id),
        `@${handle} isn't blocked any more.`,
      ),
  };
}

const TELLS = `They can't see your profile, ask to be friends or write to you. Nobody tells them.`;

/** the two choices, and what each opens. ``about``: what a report would be on */
export function Choices({
  profileId,
  handle,
  about,
}: {
  profileId: number;
  handle: string;
  about: Reported;
}) {
  const { can, blocked, block, unblock } = useBlocking(profileId, handle);
  const [open, setOpen] = useState<'report' | 'block' | null>(null);
  const close = () => setOpen(null);
  return (
    <>
      <button type="button" className={c.choice} onClick={() => setOpen('report')} data-nav>
        <b>{about.kind === 'messages' ? 'Report messages' : `Report @${handle}`}</b>
        Tell the people who run MetaSync that something isn&apos;t right.
      </button>
      {can ? (
        <button
          type="button"
          className={c.choice}
          onClick={() => (blocked ? void unblock() : setOpen('block'))}
          data-nav
        >
          <b>{blocked ? `Unblock @${handle}` : `Block @${handle}`}</b>
          {blocked ? 'They can find you and ask to be friends again.' : TELLS}
        </button>
      ) : null}
      {open === 'report' ? (
        <ReportSheet about={about} onBlock={can && !blocked ? block : undefined} onClose={close} />
      ) : null}
      {open === 'block' ? (
        <ConfirmSheet
          title={`Block @${handle}?`}
          confirm="Block"
          danger
          onConfirm={() => {
            close();
            void block();
          }}
          onClose={close}
        >
          {`${TELLS} If you're friends, that ends too.`}
        </ConfirmSheet>
      ) : null}
    </>
  );
}

export function PersonMore({
  profileId,
  handle,
  className,
}: {
  profileId: number;
  handle: string;
  className: string;
}) {
  const { reachable } = useBlocking(profileId, handle);
  const [open, setOpen] = useState(false);
  if (!reachable) return null;
  return (
    <>
      <button
        type="button"
        className={className}
        aria-label={`More about @${handle}`}
        onClick={() => setOpen(true)}
        data-nav
      >
        <MoreIcon />
      </button>
      {open ? (
        <Sheet title={`@${handle}`} onClose={() => setOpen(false)}>
          <Choices profileId={profileId} handle={handle} about={{ kind: 'person', handle }} />
        </Sheet>
      ) : null}
    </>
  );
}
