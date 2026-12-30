import { useMemo, useState } from 'react';

import { type Candidate, many } from '@/features/collection-move/move-job';
import { MovePanel } from '@/features/collection-move/move-panel';
import { putOnClipboard } from '@/platform/copy-text';

import type { Report } from './analysis';
import type { Step } from './steps';

import { type Comparison, moving, type Moving } from './compare';
import styles from './review.module.css';
import { takeOut } from './take-out';

/** how far it is: every collection of the configuration that's in Plex is one of these */
function Standing({ all, done, go }: { all: Moving; done: Candidate[]; go: (step: Step) => void }) {
  const open = all.items.length + all.confirm.length;
  const lines: [names: string[], title: string, note: string, step?: Step, act?: string][] = [
    [
      done.map((c) => c.name),
      'with SoulSync',
      'They follow a rule or a list in Collection Studio.',
    ],
    [
      all.items.map((c) => c.name),
      'still with Kometa',
      'Check them to see which of them SoulSync can take over.',
      'move',
      'Choose and move',
    ],
    [
      all.confirm.map((r) => r.name),
      'waiting for your yes',
      'The title fits. Say whether that’s the one, then they can be moved too.',
      'match',
      'Match them',
    ],
    [
      all.labelled.map((c) => c.name),
      'that can’t do without Kometa yet',
      'Smart collections that go by a label only Kometa puts on titles. Without Kometa nothing new gets into them, so leave these in its files.',
    ],
    [
      all.smart.map((c) => c.name),
      'Plex fills by itself',
      'Smart collections: a filter in Plex decides what’s in them. They go on without Kometa.',
    ],
    [
      all.empty.map((c) => c.name),
      'without titles',
      'Headings between the others, or empty right now. They’re left alone.',
    ],
  ];
  return (
    <section className={styles.box} aria-label="How far it is">
      <b role="status">
        {open
          ? `${done.length} of ${done.length + open} moved to SoulSync`
          : done.length
            ? 'Everything that can move is with SoulSync'
            : 'No collection in Plex is one of these that SoulSync could take over'}
      </b>
      {done.length + open > 0 && (
        <progress aria-label="Moved" max={done.length + open} value={done.length} />
      )}
      {lines.map(([names, title, note, step, act]) =>
        names.length ? (
          <details key={title} className={styles.standing}>
            <summary>
              {many(names.length)} {title}
            </summary>
            <p className={styles.note}>{note}</p>
            <p className={styles.note}>{names.join(' · ')}</p>
            {step && (
              <button type="button" onClick={() => go(step)}>
                {act}
              </button>
            )}
          </details>
        ) : null,
      )}
    </section>
  );
}

/** what's left to do in Kometa's own files */
function KometaFiles({
  moved,
  report,
  comparison: { mapping, libraries },
}: {
  moved: Candidate[];
  report: Report;
  comparison: Comparison;
}) {
  const [copied, setCopied] = useState(false);
  const { files, yaml, rest } = takeOut(moved, report.packs, (section) =>
    libraries.find((l) => (mapping.get(l) ?? l) === section),
  );
  const deletes = report.deletes.filter((l) =>
    moved.some((c) => c.section === (mapping.get(l) ?? l)),
  );
  return (
    <section className={styles.box} aria-label="Take them out of Kometa">
      <b>Take them out of Kometa</b>
      <p>
        Until you do, Kometa goes on changing them too, and each undoes some of what the other does.
        SoulSync never touches Kometa’s files, so this part is yours.
      </p>
      {deletes.length > 0 && (
        <p className={styles.alert} role="alert">
          Careful with {deletes.join(' and ')}: your configuration has Kometa delete collections it
          has no definition for. Turn <code>delete_collections</code> off there first, or Kometa
          deletes these from Plex when you take them out.
        </p>
      )}
      {files.map(([file, titles]) => (
        <p key={file}>
          Delete from <b>{file}</b>: {titles.join(', ')}
        </p>
      ))}
      {yaml && (
        <>
          <p>
            For Kometa’s own packs, add these lines to the same packs in <b>config.yml</b>:
          </p>
          <pre className={styles.yaml}>{yaml}</pre>
          <button type="button" onClick={() => void putOnClipboard(yaml).then(setCopied)}>
            {copied ? 'Copied' : 'Copy the lines'}
          </button>
        </>
      )}
      {rest.length > 0 && (
        <p>
          Kometa made {rest.length === 1 ? 'this one' : 'these'} too, but not from the files you
          gave: {rest.join(', ')}. If {rest.length === 1 ? 'its' : 'their'} definition is still
          somewhere, it has to go as well.
        </p>
      )}
    </section>
  );
}

/** the collections that are in Plex already, handed over from Kometa to
 *  SoulSync (#2966). nothing here makes a collection, or deletes one.
 *  two steps of the way: choosing, and what's left. a run goes on in either */
export function Move({
  report,
  comparison,
  step,
  go,
  ended,
}: {
  report: Report;
  comparison: Comparison;
  step: Step;
  go: (step: Step) => void;
  /** a run is over. moved: some are with SoulSync by it */
  ended: (moved: boolean) => void;
}) {
  const { plex, compare, rows } = comparison;
  const all = useMemo(() => (plex ? moving(rows, plex) : null), [plex, rows]);
  /** moved just now, with what they follow: Plex's own answer doesn't say that */
  const [mine, setMine] = useState<ReadonlyMap<string, Candidate>>(new Map());
  if (!all)
    return (
      <div className={styles.start}>
        <b>First match them with Plex</b>
        <p>
          Only collections that are in Plex already can be moved. They stay the same collections
          there, with their posters, names, order and everything in them.
        </p>
        <button type="button" className={styles.primary} onClick={() => go('match')}>
          Match with Plex
        </button>
      </div>
    );
  const left = step === 'left';
  const waiting = all.confirm.length;
  const known = new Set(all.done.map((c) => c.server_id));
  const done = [
    ...all.done.map((c) => mine.get(c.server_id) ?? c),
    ...[...mine.values()].filter((c) => !known.has(c.server_id)),
  ];
  const items = all.items.filter((c) => !mine.has(c.server_id));
  return (
    <>
      {left && <Standing all={{ ...all, items }} done={done} go={go} />}
      {left && done.length > 0 && (
        <KometaFiles moved={done} report={report} comparison={comparison} />
      )}
      {!left && waiting > 0 && (
        <p className={styles.note}>
          {many(waiting)} more {waiting === 1 ? 'has' : 'have'} the right title and{' '}
          {waiting === 1 ? 'waits' : 'wait'} for your yes.{' '}
          <button type="button" onClick={() => go('match')}>
            Back to matching
          </button>
        </p>
      )}
      {!left && !items.length && !waiting && (
        <p className={styles.note}>
          There is nothing to move right now: no collection in Plex is one of these that SoulSync
          could take over.
        </p>
      )}
      <MovePanel
        key="panel"
        items={items}
        view={left ? 'back' : 'choose'}
        go={(what) => `Move ${what} to SoulSync`}
        past="moved to SoulSync"
        onChanged={() => void compare(true)}
        onRun={(moved, back) => {
          const next = new Map(mine);
          for (const c of moved) next.set(c.server_id, c);
          for (const id of back) next.delete(id);
          setMine(next);
          ended(moved.length > 0);
        }}
        after={() => (
          <p>
            <b>Kometa still has them too.</b> The next step says what to take out of its files.
          </p>
        )}
      />
    </>
  );
}
