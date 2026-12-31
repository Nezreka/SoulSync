/**
 * telling the people who run MetaSync that something isn't right: a person, a
 * shared playlist, or messages. the one it's about never hears of it. nobody
 * can read a message but the two who wrote, so the ones to send along are
 * ticked here, one by one.
 */

import { useMutation, useQuery } from '@tanstack/react-query';
import { useState } from 'react';

import { apiClient, readJson, refusalText } from '@/app/api-client';

import { rulesQuery } from '../-lib/rules';
import { notify } from './notice';
import c from './safety.module.css';
import { Sheet } from './sheet';
import sh from './sheet.module.css';

export type Reported =
  | { kind: 'person'; handle: string }
  | { kind: 'playlist'; id: string; name: string }
  | { kind: 'messages'; handle: string; messages: { id: string; mine: boolean; text: string }[] };

type Told = { reason: string; note: string; ids: string[] };

const send = (about: Reported, { reason, note, ids }: Told) =>
  readJson<{ ok: boolean }>(
    about.kind === 'playlist'
      ? apiClient.post('playlist-catalog/report', { json: { catalog_id: about.id, reason, note } })
      : about.kind === 'person'
        ? apiClient.post('social/report', { json: { target_handle: about.handle, reason, note } })
        : apiClient.post('social/messages/report', {
            json: { handle: about.handle, ids, reason, note },
          }),
  );

const TITLE = {
  person: (x: Reported) => `Report @${'handle' in x ? x.handle : ''}`,
  playlist: () => 'Report this playlist',
  messages: () => 'Report messages',
} as const;

export function ReportSheet({
  about,
  onBlock,
  onClose,
}: {
  about: Reported;
  /** blocks them as well. left out when there's nobody to block */
  onBlock?: () => Promise<unknown>;
  onClose: () => void;
}) {
  const rules = useQuery(rulesQuery());
  const { reasons = [], note_max: noteMax = 500, messages_max: most = 10 } = rules.data ?? {};
  const [reason, setReason] = useState('');
  const [note, setNote] = useState('');
  const [ids, setIds] = useState<string[]>([]);
  const [block, setBlock] = useState(false);
  const report = useMutation({
    mutationFn: async () => {
      try {
        await send(about, { reason, note, ids });
      } catch (e) {
        throw new Error(await refusalText(e, "It wasn't sent. Try again in a moment."));
      }
    },
    onSuccess: async () => {
      onClose();
      notify('Thanks. The people who run MetaSync will look at it.');
      if (block) await onBlock?.();
    },
  });
  const picking = about.kind === 'messages';
  const tick = (id: string) =>
    setIds((now) => (now.includes(id) ? now.filter((x) => x !== id) : [...now, id]));
  return (
    <Sheet
      title={TITLE[about.kind](about)}
      subtitle={about.kind === 'playlist' ? about.name : undefined}
      wide={picking}
      calm
      onClose={onClose}
      footer={
        <>
          <button type="button" className={sh.btn} onClick={onClose} data-nav>
            Cancel
          </button>
          <button
            type="button"
            className={sh.btnPrimary}
            disabled={!reason || (picking && !ids.length) || report.isPending}
            onClick={() => report.mutate()}
            data-nav
          >
            {report.isPending ? 'Sending…' : 'Send report'}
          </button>
        </>
      }
    >
      <p className={c.lead}>
        {picking
          ? 'It goes to the people who run MetaSync. They see the messages you tick here and none of the others.'
          : "It goes to the people who run MetaSync. Whoever it's about isn't told."}
      </p>
      {picking ? (
        <fieldset className={c.group}>
          <legend>
            Which messages? <small>{`${ids.length} of up to ${most}`}</small>
          </legend>
          <div className={c.picks} tabIndex={-1}>
            {about.messages.map((x) => (
              <label key={x.id} className={c.pick}>
                <input
                  type="checkbox"
                  checked={ids.includes(x.id)}
                  disabled={!ids.includes(x.id) && ids.length >= most}
                  onChange={() => tick(x.id)}
                  data-nav
                />
                <span>
                  <small>{x.mine ? 'You' : `@${about.handle}`}</small>
                  {x.text}
                </span>
              </label>
            ))}
          </div>
        </fieldset>
      ) : null}
      <fieldset className={c.group}>
        <legend>What&apos;s wrong?</legend>
        {rules.isError ? (
          <p className={sh.error} role="alert">
            Your server didn&apos;t answer. Try again in a moment.
          </p>
        ) : null}
        <div className={c.reasons}>
          {reasons.map((x) => (
            <label key={x.id} className={c.reason}>
              <input
                type="radio"
                name="report-reason"
                checked={reason === x.id}
                onChange={() => setReason(x.id)}
                data-nav
              />
              {x.words}
            </label>
          ))}
        </div>
      </fieldset>
      <label className={sh.field}>
        Anything to add?
        <textarea
          className={sh.input}
          rows={3}
          maxLength={noteMax}
          value={note}
          onChange={(e) => setNote(e.target.value)}
        />
      </label>
      {onBlock && about.kind !== 'playlist' ? (
        <label className={c.reason}>
          <input
            type="checkbox"
            checked={block}
            onChange={(e) => setBlock(e.target.checked)}
            data-nav
          />
          Block @{about.handle} too
        </label>
      ) : null}
      {report.error ? (
        <p className={sh.error} role="alert">
          {report.error.message}
        </p>
      ) : null}
    </Sheet>
  );
}
