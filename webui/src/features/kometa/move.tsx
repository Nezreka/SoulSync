import { useMemo, useState } from 'react';

import type { Candidate } from '@/features/collection-move/move-job';

import { many, MovePanel } from '@/features/collection-move/move-panel';
import { putOnClipboard } from '@/platform/copy-text';

import type { PlexCollection, Report } from './analysis';

import { type Comparison, moving } from './compare';
import { Libraries } from './libraries';
import styles from './review.module.css';
import { takeOut } from './take-out';

/** the ones there's nothing to do for, and why */
function Stays({ rows, title, note }: { rows: PlexCollection[]; title: string; note: string }) {
  if (!rows.length) return null;
  return (
    <details>
      <summary>
        {many(rows.length)} {title}
      </summary>
      <p className={styles.note}>{note}</p>
      <p className={styles.note}>{rows.map((c) => c.name).join(' · ')}</p>
    </details>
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
    <div>
      <p>
        <b>Now take them out of Kometa.</b> Until you do, Kometa goes on changing them too, and each
        undoes some of what the other does.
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
          gave: {rest.join(', ')}. {rest.length === 1 ? 'Its' : 'Their'} definition has to go as
          well, wherever it is.
        </p>
      )}
    </div>
  );
}

/** the collections that are in Plex already, handed over from Kometa to
 *  SoulSync (#2966). nothing here makes a collection, or deletes one */
export function Move({
  report,
  comparison,
  look,
}: {
  report: Report;
  comparison: Comparison;
  /** to the list, where a match can be looked at one by one */
  look: () => void;
}) {
  const { plex, loading, failure, compare, rows, answer } = comparison;
  const all = useMemo(() => (plex ? moving(rows, plex) : null), [plex, rows]);
  if (!all)
    return (
      <div className={styles.start}>
        <b>Let SoulSync keep your collections up to date</b>
        <p>
          They stay the same collections in Plex, with their posters, names, order and everything in
          them. From then on SoulSync adds what’s new, so you don’t need Kometa for them.
        </p>
        <p className={styles.note}>
          First it looks which of them are in Plex. After that you see what would change for each
          one, and you choose. Until then nothing is touched.
        </p>
        <button
          type="button"
          className={styles.primary}
          disabled={loading}
          onClick={() => void compare()}
        >
          {loading ? 'Reading Plex…' : 'Compare with Plex'}
        </button>
        {failure && (
          <p role="alert">Could not read Plex collections. Check the active video server.</p>
        )}
      </div>
    );
  const unmapped = rows.some((r) => r.group === 'unmapped');
  const waiting = all.confirm.length;
  return (
    <>
      {unmapped && <Libraries plex={comparison} />}
      {waiting > 0 && (
        <div className={styles.box}>
          <b>
            {many(waiting)} {waiting === 1 ? 'has' : 'have'} the right title. Is that the one?
          </b>
          <p className={styles.note}>
            {waiting === 1 ? 'Its title comes' : 'Their titles come'} from a template, so please
            confirm.{' '}
            {all.confirm
              .slice(0, 12)
              .map((r) => r.name)
              .join(' · ')}
            {waiting > 12 ? ` · and ${waiting - 12} more` : ''}
          </p>
          <div className={styles.actions}>
            <button
              type="button"
              className={styles.primary}
              onClick={() => answer(all.confirm.map((r) => [r.key, r.hit!.server_id]))}
            >
              {waiting === 1 ? 'Yes, that’s it' : `Yes, all ${waiting}`}
            </button>
            <button type="button" onClick={look}>
              Look at them one by one
            </button>
          </div>
        </div>
      )}
      {!all.items.length && !waiting && (
        <p className={styles.note}>
          There is nothing to move right now: no collection in Plex is one of these that SoulSync
          could take over.
        </p>
      )}
      <MovePanel
        items={all.items}
        go={(what) => `Move ${what} to SoulSync`}
        past="moved to SoulSync"
        onChanged={() => void compare(true)}
        after={(moved) => <KometaFiles moved={moved} report={report} comparison={comparison} />}
      />
      {[all.done, all.smart, all.labelled, all.empty].some((l) => l.length > 0) && (
        <div className={styles.box}>
          <Stays
            rows={all.done}
            title="with SoulSync already"
            note="They follow a rule or a list in Collection Studio."
          />
          <Stays
            rows={all.smart}
            title="Plex fills by itself"
            note="Smart collections: a filter in Plex decides what’s in them. They go on without Kometa, so there is nothing to move."
          />
          <Stays
            rows={all.labelled}
            title="that can’t do without Kometa yet"
            note="Smart collections that go by a label only Kometa puts on titles. They stay as they are, but nothing new gets into them without Kometa. SoulSync can’t take these over yet."
          />
          <Stays
            rows={all.empty}
            title="without titles"
            note="Headings between the others, or empty right now. They’re left alone."
          />
        </div>
      )}
    </>
  );
}
