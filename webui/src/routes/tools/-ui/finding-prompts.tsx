/**
 * The finding fix prompts — five action choosers plus the mass-deletion gate.
 *
 * The vanilla builds each of these by hand as a detached overlay and resolves a
 * promise from the button handlers (`_promptOrphanAction` and friends,
 * `showWitnessMeDialog` in core.js). Callers `await` them inline, and both bulk
 * paths depend on that: they ask for every needed action FIRST, then run.
 *
 * `useFindingPrompts` keeps that shape. It hands back the same await-able calls
 * plus one node to render; the node is the currently-open overlay, or null.
 *
 * Each overlay sits on DialogFrame (focus trap, Escape, outside press, scroll
 * lock); Escape and outside press cancel, like the Cancel button. The overlay
 * and box chrome lives in finding-prompts.module.css. The content inside is
 * still styled inline, transcribed from the vanilla: these overlays never had
 * classes of their own beyond `modal-overlay`, so there is nothing in style.css
 * to inherit.
 *
 * NOTE for P7: `showWitnessMeDialog`, `MASS_ORPHAN_THRESHOLD` and
 * `_isMassOrphanFix` live in core.js but are called ONLY from the findings
 * region of enrichment.js (verified by grep across webui/static). They become
 * dead when that region goes, and core.js:622-702 should be deleted with it.
 */

import type { CSSProperties } from 'react';

import clsx from 'clsx';
import { useCallback, useRef, useState } from 'react';

import { DialogFrame } from '@/components/dialog';
import { t as i18nT, useTranslation } from '@/i18n';

import type { KeepBestTally, RecordingPair } from '../-tools.keep-best-bulk';
import type {
  AcoustidFixAction,
  BackfillFixAction,
  DeadFileFixAction,
  OrphanFixAction,
  QualityFixAction,
  RetagFixAction,
} from '../-tools.types';

import { needsYouList } from '../-tools.keep-best-bulk';
import styles from './finding-prompts.module.css';

// ── Transcribed inline styles ────────────────────────────────────────────────

/** The box's max-width per prompt, in px. */
const BOX_WIDTH = {
  380: styles.box380,
  420: styles.box420,
  460: styles.box460,
  480: styles.box480,
};

const TITLE: CSSProperties = {
  fontSize: '1.1em',
  fontWeight: 600,
  color: '#fff',
  marginBottom: '8px',
};

const BODY: CSSProperties = {
  fontSize: '0.88em',
  color: 'rgba(255,255,255,0.6)',
  marginBottom: '20px',
};

const ROW: CSSProperties = {
  display: 'flex',
  gap: '10px',
  justifyContent: 'center',
};
const ROW_WRAP: CSSProperties = { ...ROW, flexWrap: 'wrap' };

const HINT: CSSProperties = {
  marginTop: '12px',
  fontSize: '0.78em',
  color: 'rgba(255,255,255,0.35)',
  lineHeight: 1.4,
};

const CANCEL: CSSProperties = {
  marginTop: '12px',
  padding: '6px 16px',
  border: 'none',
  background: 'none',
  color: 'rgba(255,255,255,0.4)',
  cursor: 'pointer',
  fontSize: '0.82em',
  fontFamily: 'inherit',
};

const btn = (
  border: string,
  background: string,
  color: string,
  fontWeight: number,
): CSSProperties => ({
  padding: '10px 20px',
  borderRadius: '10px',
  border: `1px solid ${border}`,
  background,
  color,
  fontWeight,
  cursor: 'pointer',
  fontFamily: 'inherit',
});

const GREEN = btn('rgba(29,185,84,0.4)', 'rgba(29,185,84,0.15)', '#1db954', 600);
const RED = btn('rgba(239,68,68,0.4)', 'rgba(239,68,68,0.1)', '#ef4444', 500);
const INDIGO = btn('rgba(102,126,234,0.4)', 'rgba(102,126,234,0.15)', '#667eea', 600);
/** The backfill "just clear" button is the only indigo one at weight 500. */
const INDIGO_LIGHT = { ...INDIGO, fontWeight: 500 };
const AMBER = btn('rgba(245,158,11,0.4)', 'rgba(245,158,11,0.12)', '#f59e0b', 600);
const GREY = btn('rgba(255,255,255,0.18)', 'rgba(255,255,255,0.05)', 'rgba(255,255,255,0.7)', 500);

// ── The prompt shell ─────────────────────────────────────────────────────────

function PromptOverlay({
  maxWidth,
  title,
  body,
  cancelId,
  onCancel,
  children,
}: {
  maxWidth: keyof typeof BOX_WIDTH;
  title: string;
  body: string;
  cancelId: string;
  onCancel: () => void;
  children: React.ReactNode;
}) {
  const { t } = useTranslation();
  return (
    <DialogFrame
      open
      onOpenChange={(next) => {
        // Only a press on the backdrop itself (or Escape) cancels — the vanilla
        // checks `e.target === overlay` for exactly this reason.
        if (!next) onCancel();
      }}
      viewportClassName={clsx('modal-overlay', styles.overlay)}
      className={clsx(styles.box, BOX_WIDTH[maxWidth])}
      aria-label={title}
    >
      <div style={TITLE}>{title}</div>
      <div style={BODY}>{body}</div>
      {children}
      <button id={cancelId} type="button" style={CANCEL} onClick={onCancel}>
        {t('common.action.cancel', { defaultValue: 'Cancel' })}
      </button>
    </DialogFrame>
  );
}

// ── The five action prompts ──────────────────────────────────────────────────

function OrphanPrompt({ resolve }: { resolve: (value: OrphanFixAction | null) => void }) {
  const { t } = useTranslation();
  return (
    <PromptOverlay
      maxWidth={380}
      title={t('tools.prompts.orphan.title', { defaultValue: 'Orphan File Action' })}
      body={t('tools.prompts.orphan.body', {
        defaultValue: 'Choose how to handle orphan files. Staging is safe and reversible.',
      })}
      cancelId="_orphan-cancel"
      onCancel={() => resolve(null)}
    >
      <div style={ROW_WRAP}>
        <button id="_orphan-staging" type="button" style={GREEN} onClick={() => resolve('staging')}>
          {t('tools.prompts.orphan.moveToStaging', { defaultValue: 'Move to Staging' })}
        </button>
        <button
          id="_orphan-index"
          type="button"
          style={INDIGO_LIGHT}
          onClick={() => resolve('index')}
        >
          {t('tools.prompts.orphan.addWhereItIs', { defaultValue: 'Add where it is' })}
        </button>
        <button id="_orphan-delete" type="button" style={RED} onClick={() => resolve('delete')}>
          {t('common.action.delete', { defaultValue: 'Delete' })}
        </button>
      </div>
      <div style={HINT}>
        {t('tools.prompts.orphan.hint', {
          defaultValue:
            "Add where it is reads the file's own tags (Picard's too) and adds it to the library in place: no matching, no move, nothing written. Only for a file in a music library folder.",
        })}
      </div>
    </PromptOverlay>
  );
}

export function deadFileWording(count = 1): { title: string; body: string } {
  // #2505: the button said "Re-download all" and this asked "re-download or
  // remove?", and with nothing left on disk "remove" read as deleting files
  if (count > 1) {
    return {
      title: i18nT('tools.prompts.deadFile.titleMany', {
        count,
        formatted: count.toLocaleString(),
        defaultValue: '{{formatted}} files are gone',
      }),
      body: i18nT('tools.prompts.deadFile.bodyMany', {
        defaultValue:
          'The library lists these tracks, but their files are not where it looked. If a song is on disk under another name or another record, use that file. Otherwise download fresh copies, or take the tracks out of your library. Nothing is deleted from disk either way.',
      }),
    };
  }
  return {
    title: i18nT('tools.prompts.deadFile.titleOne', { defaultValue: 'This file is gone' }),
    body: i18nT('tools.prompts.deadFile.bodyOne', {
      defaultValue:
        'The library lists this track, but its file is not where it looked. If the song is on disk under another name or another record, use that file. Otherwise download a fresh copy, or take the track out of your library. Nothing is deleted from disk either way.',
    }),
  };
}

function DeadFilePrompt({
  count,
  resolve,
}: {
  count?: number;
  resolve: (value: DeadFileFixAction | null) => void;
}) {
  const { t } = useTranslation();
  const words = deadFileWording(count);
  return (
    <PromptOverlay
      maxWidth={420}
      title={words.title}
      body={words.body}
      cancelId="_dead-cancel"
      onCancel={() => resolve(null)}
    >
      <div style={ROW_WRAP}>
        <button
          id="_dead-use-live"
          type="button"
          style={INDIGO}
          onClick={() => resolve('use_live_file')}
        >
          {t('tools.prompts.deadFile.useLive', { defaultValue: "Use the file that's there" })}
        </button>
        <button
          id="_dead-redownload"
          type="button"
          style={GREEN}
          onClick={() => resolve('redownload')}
        >
          {t('tools.prompts.action.redownload', { defaultValue: 'Re-download' })}
        </button>
        <button id="_dead-remove" type="button" style={RED} onClick={() => resolve('remove')}>
          {t('tools.prompts.deadFile.remove', { defaultValue: 'Remove from library' })}
        </button>
      </div>
      <div style={HINT}>
        {t('tools.prompts.deadFile.hint', {
          defaultValue:
            "Use the file that's there points the record at the song's file when it was renamed, or makes two records of one song into one, keeping plays, ratings and playlists. A song with no other copy on disk is left as it is. Nothing is downloaded or deleted.",
        })}
      </div>
    </PromptOverlay>
  );
}

/** #2923: two artists that are one. which of the two names the page, the files
 *  and the folders keep is the user's to say: the albums can't tell. */
function KeepNamePrompt({
  artists,
  resolve,
}: {
  artists: Array<{ id: number; name: string }>;
  resolve: (value: string | null) => void;
}) {
  const { t } = useTranslation();
  return (
    <PromptOverlay
      maxWidth={460}
      title={t('tools.prompts.keepName.title', { defaultValue: 'Which name should stay?' })}
      body={t('tools.prompts.keepName.body', {
        defaultValue:
          'The two become one artist, with all the albums of both. You can undo it from Artist Merge Review.',
      })}
      cancelId="_keep-name-cancel"
      onCancel={() => resolve(null)}
    >
      <div style={ROW_WRAP}>
        {artists.map((artist) => (
          <button
            key={artist.id}
            type="button"
            style={GREEN}
            onClick={() => resolve(`keep:${artist.id}`)}
          >
            {artist.name}
          </button>
        ))}
      </div>
    </PromptOverlay>
  );
}

/** #2552: a genre enrichment finding whose raw genre matched several of the
 *  allowed genres. the user picks the one it is, or keeps things as they are. */
function GenrePickPrompt({
  name,
  choices,
  resolve,
}: {
  name: string;
  choices: Array<{ raw: string; candidates: string[] }>;
  resolve: (value: string | null) => void;
}) {
  const { t } = useTranslation();
  return (
    <PromptOverlay
      maxWidth={460}
      title={
        name
          ? t('tools.prompts.genrePick.titleNamed', {
              name,
              defaultValue: 'Pick a genre for {{name}}',
            })
          : t('tools.prompts.genrePick.title', { defaultValue: 'Pick a genre' })
      }
      body={t('tools.prompts.genrePick.body', {
        defaultValue:
          'These genres could mean more than one of your allowed genres. Pick the one that fits, or keep the genres as they are.',
      })}
      cancelId="_genre-pick-cancel"
      onCancel={() => resolve(null)}
    >
      <div style={{ display: 'grid', gap: 10, margin: '0 0 12px', textAlign: 'left' }}>
        {choices.map((choice) => (
          <div key={choice.raw}>
            <div style={{ fontSize: 12, opacity: 0.7, margin: '0 0 6px' }}>{choice.raw}</div>
            <div style={ROW_WRAP}>
              {choice.candidates.map((genre) => (
                <button
                  key={genre}
                  type="button"
                  style={INDIGO}
                  data-genre-pick={genre}
                  onClick={() => resolve(`genre:${genre}`)}
                >
                  {genre}
                </button>
              ))}
            </div>
          </div>
        ))}
      </div>
      <div style={ROW}>
        <button id="_genre-pick-keep" type="button" style={GREY} onClick={() => resolve('keep')}>
          {t('tools.prompts.genrePick.keepAsIs', { defaultValue: 'Keep as is' })}
        </button>
      </div>
    </PromptOverlay>
  );
}

function AcoustidPrompt({
  candidates,
  count,
  resolve,
}: {
  candidates?: string[];
  count?: number;
  resolve: (value: string | null) => void;
}) {
  const { t } = useTranslation();
  // An ambiguous fingerprint names several possible recordings. The finding
  // carries them, so let the user PICK one — retag/relocate then act on that
  // choice ('retag:<n>') instead of refusing and pointing at manual tools.
  const ambiguous = (candidates?.length ?? 0) > 1;
  const [picked, setPicked] = useState(0);
  // #1289: Relocate is destructive (moves the file out of the library), so it
  // gets a second confirmation step. Retag/Re-download/Delete act immediately.
  const [confirmRelocate, setConfirmRelocate] = useState(false);
  const act = (base: 'retag' | 'relocate') => {
    if (base === 'relocate' && !confirmRelocate) {
      setConfirmRelocate(true);
      return;
    }
    resolve(ambiguous ? `${base}:${picked}` : base);
  };
  return (
    <PromptOverlay
      maxWidth={460}
      title={
        confirmRelocate
          ? t('tools.prompts.acoustid.confirmRelocate', { defaultValue: 'Confirm Relocate' })
          : t('tools.prompts.acoustid.title', { defaultValue: 'AcoustID Mismatch' })
      }
      body={
        confirmRelocate
          ? count && count > 1
            ? t('tools.prompts.acoustid.bodyConfirmMany', {
                count,
                defaultValue:
                  'This will move {{count}} files out of your library into Staging for re-import, and remove their library entries. Continue?',
              })
            : t('tools.prompts.acoustid.bodyConfirmOne', {
                defaultValue:
                  'This will move the file out of your library into Staging for re-import, and remove its library entry. Continue?',
              })
          : ambiguous
            ? t('tools.prompts.acoustid.bodyAmbiguous', {
                defaultValue:
                  'The fingerprint matches several recordings. Pick the one this file really is, then choose how to fix it.',
              })
            : t('tools.prompts.acoustid.body', {
                defaultValue:
                  "The audio fingerprint doesn't match the expected track. Choose how to fix it.",
              })
      }
      cancelId="_acid-cancel"
      onCancel={() => resolve(null)}
    >
      {confirmRelocate ? (
        <div style={ROW_WRAP}>
          <button
            id="_acid-relocate-confirm"
            type="button"
            style={AMBER}
            onClick={() => act('relocate')}
          >
            {count && count > 1
              ? t('tools.prompts.acoustid.confirmRelocateMany', {
                  count,
                  defaultValue: 'Yes, relocate {{count}} files',
                })
              : t('tools.prompts.acoustid.confirmRelocateOne', {
                  defaultValue: 'Yes, relocate it',
                })}
          </button>
          <button
            id="_acid-relocate-back"
            type="button"
            style={INDIGO}
            onClick={() => setConfirmRelocate(false)}
          >
            {t('tools.prompts.acoustid.back', { defaultValue: 'Back' })}
          </button>
        </div>
      ) : (
        <>
          <div
            style={{
              fontSize: 12,
              opacity: 0.7,
              margin: '0 0 12px',
              textAlign: 'left',
            }}
          >
            {t('tools.prompts.acoustid.infoLead', {
              defaultValue:
                'Picks which catalogue recording this file really is — nothing is re-downloaded.',
            })}
            <br />
            {t('tools.prompts.acoustid.infoSaved', {
              defaultValue:
                'Saved as: library row + file tags (relocate also moves the file). Affects next sync: indirectly.',
            })}
          </div>
          {ambiguous ? (
            <div
              style={{
                display: 'grid',
                gap: 6,
                margin: '0 0 12px',
                textAlign: 'left',
              }}
            >
              {candidates!.map((label, i) => (
                <label
                  key={i}
                  style={{
                    display: 'flex',
                    gap: 8,
                    alignItems: 'baseline',
                    cursor: 'pointer',
                    fontSize: 13,
                  }}
                >
                  <input
                    type="radio"
                    name="_acid-candidate"
                    checked={picked === i}
                    onChange={() => setPicked(i)}
                    data-acid-candidate={i}
                  />
                  <span>{label}</span>
                </label>
              ))}
            </div>
          ) : null}
          <div style={ROW_WRAP}>
            <button id="_acid-retag" type="button" style={INDIGO} onClick={() => act('retag')}>
              {t('tools.prompts.acoustid.retag', { defaultValue: 'Retag' })}
            </button>
            <button id="_acid-relocate" type="button" style={AMBER} onClick={() => act('relocate')}>
              {t('tools.prompts.acoustid.relocate', { defaultValue: 'Relocate' })}
            </button>
            <button
              id="_acid-redownload"
              type="button"
              style={GREEN}
              onClick={() => resolve('redownload')}
            >
              {t('tools.prompts.action.redownload', { defaultValue: 'Re-download' })}
            </button>
            <button id="_acid-delete" type="button" style={RED} onClick={() => resolve('delete')}>
              {t('common.action.delete', { defaultValue: 'Delete' })}
            </button>
          </div>
          <div style={HINT}>
            {t('tools.prompts.acoustid.hint', {
              defaultValue:
                "Retag = update metadata in place • Relocate = retag + move to Staging so it's re-imported into the correct artist/album • Re-download = add correct track to wishlist & delete wrong file • Delete = remove file and DB entry",
            })}
          </div>
        </>
      )}
    </PromptOverlay>
  );
}

function QualityPrompt({ resolve }: { resolve: (value: QualityFixAction | null) => void }) {
  const { t } = useTranslation();
  return (
    <PromptOverlay
      maxWidth={460}
      title={t('tools.prompts.quality.title', { defaultValue: 'Low-Quality Track' })}
      body={t('tools.prompts.quality.body', {
        defaultValue: 'This file is below your quality profile. Choose what to do.',
      })}
      cancelId="_qual-cancel"
      onCancel={() => resolve(null)}
    >
      <div style={ROW_WRAP}>
        <button
          id="_qual-redownload"
          type="button"
          style={GREEN}
          onClick={() => resolve('redownload')}
        >
          {t('tools.prompts.action.redownload', { defaultValue: 'Re-download' })}
        </button>
        <button id="_qual-delete" type="button" style={RED} onClick={() => resolve('delete')}>
          {t('common.action.delete', { defaultValue: 'Delete' })}
        </button>
        <button id="_qual-ignore" type="button" style={GREY} onClick={() => resolve('ignore')}>
          {t('tools.prompts.quality.ignore', { defaultValue: 'Ignore' })}
        </button>
      </div>
      <div style={HINT}>
        {t('tools.prompts.quality.hint', {
          defaultValue:
            'Re-download = add to wishlist for a better-quality copy & delete this file • Delete = remove file and DB entry • Ignore = keep the file and dismiss this finding',
        })}
      </div>
    </PromptOverlay>
  );
}

/**
 * `_promptDiscographyBackfillAction`. Every label switches on count <= 1, and the
 * vanilla sets them via textContent rather than interpolating into the HTML —
 * React escapes by default, so the reason for that split disappears here.
 *
 * That also drops the `_dbf-header` / `_dbf-body` ids: they existed ONLY as
 * textContent targets, nothing queries or styles them. It is the one id
 * difference an artefact diff of this file will report.
 */
function BackfillPrompt({
  count,
  resolve,
}: {
  count: number;
  resolve: (value: BackfillFixAction | null) => void;
}) {
  const { t } = useTranslation();
  const isSingle = count <= 1;
  return (
    <PromptOverlay
      maxWidth={460}
      title={
        isSingle
          ? t('tools.prompts.backfill.titleOne', { defaultValue: 'Missing Discography Track' })
          : t('tools.prompts.backfill.titleMany', {
              count,
              defaultValue: 'Missing Discography Tracks ({{count}})',
            })
      }
      body={
        isSingle
          ? t('tools.prompts.backfill.bodyOne', {
              defaultValue:
                'Add this track to the wishlist for automatic download, or just clear the finding?',
            })
          : t('tools.prompts.backfill.bodyMany', {
              count,
              defaultValue:
                'Add all {{count}} selected tracks to the wishlist for automatic download, or just clear the findings?',
            })
      }
      cancelId="_dbf-cancel"
      onCancel={() => resolve(null)}
    >
      <div style={ROW_WRAP}>
        <button
          id="_dbf-add"
          type="button"
          style={GREEN}
          onClick={() => resolve('add_to_wishlist')}
        >
          {isSingle
            ? t('tools.prompts.backfill.addOne', { defaultValue: 'Add to Wishlist' })
            : t('tools.prompts.backfill.addMany', {
                count,
                defaultValue: 'Add All {{count}} to Wishlist',
              })}
        </button>
        <button
          id="_dbf-dismiss"
          type="button"
          style={INDIGO_LIGHT}
          onClick={() => resolve('dismiss')}
        >
          {isSingle
            ? t('tools.prompts.backfill.clearOne', { defaultValue: 'Just Clear Finding' })
            : t('tools.prompts.backfill.clearMany', { defaultValue: 'Just Clear Findings' })}
        </button>
      </div>
    </PromptOverlay>
  );
}

/** Two requests wear one button here: write the library's values into the
 *  files, and write them EVEN OVER the fields this user edited by hand.
 *
 *  lib2 keeps a per-field override layer and a re-tag respects it, so the
 *  normal apply leaves those alone. That is the right default and the wrong
 *  thing to make silent — someone who fixed a title six months ago and has
 *  since fixed the catalogue too needs a way to say "the catalogue wins now".
 *  The count is what makes the choice informed rather than a coin toss. */
function RetagPrompt({
  bulk,
  count,
  manualCount,
  onlyDiffer,
  resolve,
}: {
  /** a whole group, not the one finding in front of the person */
  bulk: boolean;
  count: number;
  manualCount: number;
  /** how many have no blank tag, so filling skips them (#3085) */
  onlyDiffer: number;
  resolve: (value: RetagFixAction | null) => void;
}) {
  const { t } = useTranslation();
  const safeCount = Math.max(count - manualCount, 0);
  if (bulk) {
    // a bulk run fills and does not replace: the safe answer is the big one,
    // and the one that throws tags away is a quiet link that asks again
    const fills = Math.max(count - onlyDiffer, 0);
    return (
      <PromptOverlay
        maxWidth={480}
        title={t('tools.prompts.retag.bulk.title', {
          count,
          formatted: count.toLocaleString(),
          defaultValue: 'Apply Tags ({{formatted}})',
        })}
        body={t('tools.prompts.retag.bulk.body', {
          defaultValue:
            'Fix All fills the tags that are blank in a file. A tag a file already has is left as it is, even where the library says something else: those findings stay open, and you apply or dismiss each one where both values are shown.',
        })}
        cancelId="_retag-cancel"
        onCancel={() => resolve(null)}
      >
        <div style={ROW_WRAP}>
          {fills ? (
            <button id="_retag-safe" type="button" style={GREEN} onClick={() => resolve('safe')}>
              {t('tools.prompts.retag.bulk.fill', {
                count: fills,
                formatted: fills.toLocaleString(),
                defaultValue: 'Fill blank tags ({{formatted}})',
              })}
            </button>
          ) : null}
          <button
            id="_retag-replace"
            type="button"
            style={INDIGO_LIGHT}
            onClick={() => resolve('replace_differences')}
          >
            {t('tools.prompts.retag.bulk.replace', {
              defaultValue: 'Also replace tags that differ…',
            })}
          </button>
        </div>
        <div style={HINT}>
          {t('tools.prompts.retag.bulk.hint', {
            defaultValue:
              'Every change is kept on its finding with the value before and after, and can be undone there.',
          })}
        </div>
      </PromptOverlay>
    );
  }
  return (
    <PromptOverlay
      maxWidth={480}
      title={t('tools.prompts.retag.single.title', {
        count,
        defaultValue: 'Apply Tags ({{count}})',
      })}
      body={
        manualCount > 0
          ? t('tools.prompts.retag.single.bodyManual', {
              count,
              manual: manualCount,
              defaultValue:
                '{{count}} finding(s), {{manual}} of them holding a field you set by hand. Applying keeps your value unless you say otherwise.',
            })
          : t('tools.prompts.retag.single.bodyPlain', {
              count,
              defaultValue:
                "Write the library's metadata into {{count}} file(s)? Nothing here was edited by hand.",
            })
      }
      cancelId="_retag-cancel"
      onCancel={() => resolve(null)}
    >
      <div style={ROW_WRAP}>
        <button id="_retag-safe" type="button" style={GREEN} onClick={() => resolve('safe')}>
          {manualCount > 0
            ? t('tools.prompts.retag.single.keepEdits', {
                count: safeCount,
                defaultValue: 'Keep My Edits ({{count}} changed)',
              })
            : t('tools.prompts.retag.single.applyAll', {
                count,
                defaultValue: 'Apply All {{count}}',
              })}
        </button>
        {manualCount > 0 ? (
          <button
            id="_retag-overwrite"
            type="button"
            style={INDIGO_LIGHT}
            onClick={() => resolve('overwrite_manual')}
          >
            {t('tools.prompts.retag.single.overwrite', {
              count,
              defaultValue: 'Overwrite My Edits Too ({{count}})',
            })}
          </button>
        ) : null}
      </div>
    </PromptOverlay>
  );
}

// ── The mass-deletion gate ───────────────────────────────────────────────────

/** The exact phrase, compared case-insensitively after trimming. */
const WITNESS_PHRASE = 'witness me';

/**
 * `showWitnessMeDialog` (core.js). Confirm stays disabled until the phrase is
 * typed; the disabled styling is driven off the same check rather than a class,
 * matching the vanilla's inline restyling on every input event.
 */
function WitnessMeDialog({
  orphanCount,
  resolve,
}: {
  orphanCount: number;
  resolve: (value: boolean) => void;
}) {
  const { t } = useTranslation();
  const [text, setText] = useState('');
  const inputRef = useRef<HTMLInputElement | null>(null);
  const match = text.trim().toLowerCase() === WITNESS_PHRASE;

  // The vanilla defers focus to the input by 100ms; the dialog focuses it as
  // soon as it opens.
  return (
    <DialogFrame
      open
      onOpenChange={(next) => {
        if (!next) resolve(false);
      }}
      viewportClassName={clsx('confirm-modal-overlay', styles.witnessOverlay)}
      className={styles.witnessBox}
      initialFocus={inputRef}
      aria-label={t('tools.prompts.witness.title', { defaultValue: 'Mass Deletion Warning' })}
    >
      <h3 style={{ margin: '0 0 8px', color: 'var(--danger)', fontSize: '1.2em' }}>
        {t('tools.prompts.witness.title', { defaultValue: 'Mass Deletion Warning' })}
      </h3>
      <p style={{ margin: '0 0 12px', fontSize: '0.95em', opacity: 0.9 }}>
        {t('tools.prompts.witness.lead', { defaultValue: 'You are about to' })}{' '}
        <strong>
          {t('tools.prompts.witness.leadStrong', {
            count: orphanCount,
            formatted: orphanCount.toLocaleString(),
            defaultValue: 'permanently delete {{formatted}} files',
          })}
        </strong>{' '}
        {t('tools.prompts.witness.tail', { defaultValue: 'from your disk.' })}
      </p>
      <p style={{ margin: '0 0 12px', fontSize: '0.9em', opacity: 0.75 }}>
        {t('tools.prompts.witness.detail', {
          defaultValue:
            'This many orphans usually means a path mismatch between your database and filesystem — not actual orphan files. A previous user lost their entire library this way.',
        })}
      </p>
      <p style={{ margin: '0 0 6px', fontSize: '0.9em', opacity: 0.9 }}>
        {t('tools.prompts.witness.typeLead', {
          defaultValue: 'To confirm you understand the risk, type',
        })}{' '}
        <strong style={{ color: 'var(--danger)' }}>witness me</strong>{' '}
        {t('tools.prompts.witness.typeTail', { defaultValue: 'below:' })}
      </p>
      <input
        type="text"
        id="witness-me-input"
        ref={inputRef}
        autoComplete="off"
        spellCheck={false}
        placeholder={t('tools.prompts.witness.placeholder', {
          defaultValue: 'Type the phrase here...',
        })}
        value={text}
        onChange={(event) => setText(event.target.value)}
        style={{
          width: '100%',
          padding: '10px',
          border: '1px solid var(--white-a30)',
          borderRadius: '6px',
          background: 'var(--bg-primary)',
          color: 'var(--text-primary)',
          fontSize: '1em',
          margin: '8px 0 16px',
          boxSizing: 'border-box',
        }}
      />
      <div style={{ display: 'flex', gap: '10px', justifyContent: 'flex-end' }}>
        <button
          id="witness-cancel"
          type="button"
          onClick={() => resolve(false)}
          style={{
            padding: '8px 20px',
            border: '1px solid var(--white-a30)',
            borderRadius: '6px',
            background: 'transparent',
            color: 'var(--text-primary)',
            cursor: 'pointer',
            fontSize: '0.9em',
          }}
        >
          {t('common.action.cancel', { defaultValue: 'Cancel' })}
        </button>
        <button
          id="witness-confirm"
          type="button"
          disabled={!match}
          onClick={() => resolve(true)}
          style={{
            padding: '8px 20px',
            border: 'none',
            borderRadius: '6px',
            background: match ? 'var(--danger)' : 'var(--white-a30)',
            color: match ? 'var(--text-1)' : 'var(--text-3)',
            cursor: match ? 'pointer' : 'not-allowed',
            fontSize: '0.9em',
            fontWeight: 600,
            transition: 'all 0.2s',
          }}
        >
          {t('tools.prompts.witness.deleteFiles', { defaultValue: 'Delete Files' })}
        </button>
      </div>
    </DialogFrame>
  );
}

/** Keep Best over many duplicates (#2179): what goes through, what needs you
 *  and why, before anything runs. Moving playlist entries is offered for the
 *  run (off until ticked), and differently named pairs in a selection are
 *  listed so confirming them is a look, not a blind yes. */
export interface KeepBestBulkChoice {
  move: boolean;
  confirm: boolean;
}

function KeepBestBulkPrompt({
  tally,
  pairs,
  resolve,
}: {
  tally: (move: boolean, confirm: boolean) => KeepBestTally;
  pairs: RecordingPair[];
  resolve: (value: KeepBestBulkChoice | null) => void;
}) {
  const { t } = useTranslation();
  const [move, setMove] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const now = tally(move, confirm);
  const plain = tally(false, confirm);
  const moved = tally(true, confirm);
  // moving is worth offering when a playlist is what holds a finding back
  const offerMove = (plain.needs.playlist || 0) > 0;
  const unblocked = moved.ready - plain.ready;
  const reasons = needsYouList(now.needs);
  const title = t('tools.prompts.keepBest.title', {
    count: now.total,
    formatted: now.total.toLocaleString(),
    defaultValue_one: 'Keep Best on {{formatted}} duplicate',
    defaultValue_other: 'Keep Best on {{formatted}} duplicates',
  });
  return (
    <DialogFrame
      open
      onOpenChange={(next) => {
        if (!next) resolve(null);
      }}
      viewportClassName={clsx('modal-overlay', styles.overlay)}
      className={clsx(styles.box, styles.keepBest)}
      aria-label={title}
    >
      <div style={TITLE}>{title}</div>
      <p className={styles.keepLead}>
        {t('tools.prompts.keepBest.lead', {
          defaultValue:
            'Keeps the recommended copy of each and moves the rest to recoverable quarantine. Protected copies stay.',
        })}
      </p>
      <div className={styles.keepTally} data-testid="keep-best-tally">
        <span className={styles.keepCount}>
          <b>{now.ready.toLocaleString()}</b>{' '}
          {t('tools.prompts.keepBest.goThrough', { defaultValue: 'go through' })}
        </span>
        {now.held ? (
          <span className={clsx(styles.keepCount, styles.keepHeld)}>
            <b>{now.held.toLocaleString()}</b>{' '}
            {t('tools.prompts.keepBest.needYou', { defaultValue: 'need you' })}
          </span>
        ) : null}
      </div>
      {reasons.length ? (
        <ul className={styles.keepReasons}>
          {reasons.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      ) : null}
      {offerMove ? (
        <label className={styles.keepOption}>
          <input
            type="checkbox"
            id="_keep-best-move"
            checked={move}
            onChange={(event) => setMove(event.target.checked)}
          />
          <span>
            {t('tools.prompts.keepBest.moveLabel', {
              defaultValue: 'Move playlist entries to the kept copy',
            })}
            <span className={styles.keepNote}>
              {unblocked > 0
                ? t('tools.prompts.keepBest.unblocked', {
                    count: unblocked,
                    formatted: unblocked.toLocaleString(),
                    defaultValue: 'Lets {{formatted}} more go through. ',
                  })
                : ''}
              {t('tools.prompts.keepBest.moveNote', {
                defaultValue:
                  "A removed copy's entry in a playlist the kept copy is not in points at the kept copy instead, in the same place. Smart playlists are never changed.",
              })}
            </span>
          </span>
        </label>
      ) : null}
      {pairs.length ? (
        <div className={styles.keepPairs}>
          <div className={styles.keepPairsHead}>
            {t('tools.prompts.keepBest.namedDifferently', {
              count: pairs.length,
              formatted: pairs.length.toLocaleString(),
              defaultValue: 'Named differently ({{formatted}})',
            })}
          </div>
          <ul
            className={styles.keepPairList}
            aria-label={t('tools.prompts.keepBest.pairsAria', {
              defaultValue: 'Copies named differently',
            })}
          >
            {pairs.map((pair) => (
              <li key={pair.id} className={styles.keepPair}>
                {pair.copies.map((one, index) => (
                  <span className={styles.keepPairCopy} key={`${pair.id}-${index}`}>
                    <span className={styles.keepPairTitle}>{one.title}</span>
                    <span className={styles.keepNote}>
                      {[one.artist, one.detail].filter(Boolean).join(' · ')}
                    </span>
                  </span>
                ))}
              </li>
            ))}
          </ul>
          <label className={styles.keepOption}>
            <input
              type="checkbox"
              id="_keep-best-confirm"
              checked={confirm}
              onChange={(event) => setConfirm(event.target.checked)}
            />
            <span>
              {t('tools.prompts.keepBest.confirmLabel', {
                defaultValue: 'I checked these: each pair is the same recording',
              })}
              <span className={styles.keepNote}>
                {t('tools.prompts.keepBest.confirmNote', {
                  defaultValue: 'Leave it off and they stay open for you to look at one by one.',
                })}
              </span>
            </span>
          </label>
        </div>
      ) : null}
      {now.held ? (
        <p className={styles.keepNote}>
          {t('tools.prompts.keepBest.heldNote', {
            defaultValue:
              'The ones that need you stay open, marked Needs you. Sort the list by Needs you first to find them.',
          })}
        </p>
      ) : null}
      <div className={styles.keepActions}>
        <button id="_keep-best-cancel" type="button" style={GREY} onClick={() => resolve(null)}>
          {t('common.action.cancel', { defaultValue: 'Cancel' })}
        </button>
        <button
          id="_keep-best-go"
          type="button"
          style={RED}
          disabled={now.ready === 0}
          onClick={() => resolve({ move, confirm })}
        >
          {now.ready
            ? t('tools.prompts.keepBest.go', {
                count: now.ready,
                formatted: now.ready.toLocaleString(),
                defaultValue: 'Keep Best on {{formatted}}',
              })
            : t('tools.prompts.keepBest.nothingReady', {
                defaultValue: 'Nothing can go through',
              })}
        </button>
      </div>
    </DialogFrame>
  );
}

/** What a type-to-confirm gate says, and the exact text that unlocks it. */
export interface TypeToConfirmOptions {
  title: string;
  message: string;
  /** typed exactly (surrounding spaces aside) to enable the confirm button */
  phrase: string;
  confirmText: string;
}

/**
 * A delete that can't be clicked through: the confirm button stays off until
 * the phrase is typed. Resolves the typed text (the server checks it again)
 * or null on cancel. Shelf Life's Delete Title fix types the title here.
 */
function TypeToConfirmDialog({
  options,
  resolve,
}: {
  options: TypeToConfirmOptions;
  resolve: (value: string | null) => void;
}) {
  const { t } = useTranslation();
  const [text, setText] = useState('');
  const inputRef = useRef<HTMLInputElement | null>(null);
  const match = text.trim() !== '' && text.trim() === options.phrase.trim();

  return (
    <DialogFrame
      open
      onOpenChange={(next) => {
        if (!next) resolve(null);
      }}
      viewportClassName={clsx('confirm-modal-overlay', styles.witnessOverlay)}
      className={styles.witnessBox}
      initialFocus={inputRef}
      aria-label={options.title}
    >
      <h3 style={{ margin: '0 0 8px', color: 'var(--danger)', fontSize: '1.2em' }}>
        {options.title}
      </h3>
      <p style={{ margin: '0 0 12px', fontSize: '0.9em', opacity: 0.85 }}>{options.message}</p>
      <p style={{ margin: '0 0 6px', fontSize: '0.9em', opacity: 0.9 }}>
        {t('tools.prompts.typeToConfirm.lead', { defaultValue: 'To confirm, type' })}{' '}
        <strong style={{ color: 'var(--danger)' }}>{options.phrase}</strong>{' '}
        {t('tools.prompts.typeToConfirm.tail', { defaultValue: 'below:' })}
      </p>
      <input
        type="text"
        id="type-to-confirm-input"
        ref={inputRef}
        autoComplete="off"
        spellCheck={false}
        value={text}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Enter' && match) resolve(text);
        }}
        style={{
          width: '100%',
          padding: '10px',
          border: '1px solid var(--white-a30)',
          borderRadius: '6px',
          background: 'var(--bg-primary)',
          color: 'var(--text-primary)',
          fontSize: '1em',
          margin: '8px 0 16px',
          boxSizing: 'border-box',
        }}
      />
      <div style={{ display: 'flex', gap: '10px', justifyContent: 'flex-end' }}>
        <button
          id="type-to-confirm-cancel"
          type="button"
          onClick={() => resolve(null)}
          style={{
            padding: '8px 20px',
            border: '1px solid var(--white-a30)',
            borderRadius: '6px',
            background: 'transparent',
            color: 'var(--text-primary)',
            cursor: 'pointer',
            fontSize: '0.9em',
          }}
        >
          {t('common.action.cancel', { defaultValue: 'Cancel' })}
        </button>
        <button
          id="type-to-confirm-confirm"
          type="button"
          disabled={!match}
          onClick={() => resolve(text)}
          style={{
            padding: '8px 20px',
            border: 'none',
            borderRadius: '6px',
            background: match ? 'var(--danger)' : 'var(--white-a30)',
            color: match ? 'var(--text-1)' : 'var(--text-3)',
            cursor: match ? 'pointer' : 'not-allowed',
            fontSize: '0.9em',
            fontWeight: 600,
            transition: 'all 0.2s',
          }}
        >
          {options.confirmText}
        </button>
      </div>
    </DialogFrame>
  );
}

// ── The hook ─────────────────────────────────────────────────────────────────

type PendingPrompt =
  | { kind: 'orphan'; resolve: (value: OrphanFixAction | null) => void }
  | { kind: 'dead'; count?: number; resolve: (value: DeadFileFixAction | null) => void }
  | {
      kind: 'acoustid';
      candidates?: string[];
      count?: number;
      resolve: (value: string | null) => void;
    }
  | { kind: 'quality'; resolve: (value: QualityFixAction | null) => void }
  | {
      kind: 'genrePick';
      name: string;
      choices: Array<{ raw: string; candidates: string[] }>;
      resolve: (value: string | null) => void;
    }
  | {
      kind: 'keepName';
      artists: Array<{ id: number; name: string }>;
      resolve: (value: string | null) => void;
    }
  | { kind: 'backfill'; count: number; resolve: (value: BackfillFixAction | null) => void }
  | {
      kind: 'retag';
      bulk: boolean;
      count: number;
      manualCount: number;
      onlyDiffer: number;
      resolve: (value: RetagFixAction | null) => void;
    }
  | { kind: 'witness'; count: number; resolve: (value: boolean) => void }
  | {
      kind: 'keepBest';
      tally: (move: boolean, confirm: boolean) => KeepBestTally;
      pairs: RecordingPair[];
      resolve: (value: KeepBestBulkChoice | null) => void;
    }
  | { kind: 'typed'; options: TypeToConfirmOptions; resolve: (value: string | null) => void };

export interface FindingPrompts {
  promptOrphan: () => Promise<OrphanFixAction | null>;
  promptDeadFile: (count?: number) => Promise<DeadFileFixAction | null>;
  promptAcoustid: (candidates?: string[], count?: number) => Promise<string | null>;
  promptQuality: () => Promise<QualityFixAction | null>;
  /** #2552: resolves 'genre:<name>', 'keep' or null */
  promptGenrePick: (
    name: string,
    choices: Array<{ raw: string; candidates: string[] }>,
  ) => Promise<string | null>;
  promptKeepName: (artists: Array<{ id: number; name: string }>) => Promise<string | null>;
  promptBackfill: (count: number) => Promise<BackfillFixAction | null>;
  promptRetag: (
    count: number,
    manualCount: number,
    bulk?: boolean,
    onlyDiffer?: number,
  ) => Promise<RetagFixAction | null>;
  promptWitnessMe: (count: number) => Promise<boolean>;
  /** #2179: Keep Best over many duplicates. `pairs` only for a selection,
   *  whose rows are loaded: a whole type is never confirmed blind */
  promptKeepBest: (
    tally: (move: boolean, confirm: boolean) => KeepBestTally,
    pairs?: RecordingPair[],
  ) => Promise<KeepBestBulkChoice | null>;
  /** a delete gated on typing a phrase; resolves the typed text or null */
  promptTypeToConfirm: (options: TypeToConfirmOptions) => Promise<string | null>;
  /** Render this somewhere inside the findings tab. */
  promptNode: React.ReactNode;
}

export function useFindingPrompts(): FindingPrompts {
  const [pending, setPending] = useState<PendingPrompt | null>(null);

  /** Resolve and tear down in one step so a prompt can never answer twice. */
  const settle = useCallback((resolve: (value: never) => void, value: unknown) => {
    setPending(null);
    (resolve as (v: unknown) => void)(value);
  }, []);

  const promptOrphan = useCallback(
    () =>
      new Promise<OrphanFixAction | null>((resolve) => {
        setPending({ kind: 'orphan', resolve });
      }),
    [],
  );
  const promptDeadFile = useCallback(
    (count?: number) =>
      new Promise<DeadFileFixAction | null>((resolve) => {
        setPending({ kind: 'dead', count, resolve });
      }),
    [],
  );
  const promptAcoustid = useCallback(
    (candidates?: string[], count?: number) =>
      new Promise<string | null>((resolve) => {
        setPending({ kind: 'acoustid', candidates, count, resolve });
      }),
    [],
  );
  const promptGenrePick = useCallback(
    (name: string, choices: Array<{ raw: string; candidates: string[] }>) =>
      new Promise<string | null>((resolve) => {
        setPending({ kind: 'genrePick', name, choices, resolve });
      }),
    [],
  );
  const promptKeepName = useCallback(
    (artists: Array<{ id: number; name: string }>) =>
      new Promise<string | null>((resolve) => {
        setPending({ kind: 'keepName', artists, resolve });
      }),
    [],
  );
  const promptQuality = useCallback(
    () =>
      new Promise<QualityFixAction | null>((resolve) => {
        setPending({ kind: 'quality', resolve });
      }),
    [],
  );
  const promptBackfill = useCallback(
    (count: number) =>
      new Promise<BackfillFixAction | null>((resolve) => {
        setPending({ kind: 'backfill', count, resolve });
      }),
    [],
  );
  const promptRetag = useCallback(
    (count: number, manualCount: number, bulk = false, onlyDiffer = 0) =>
      new Promise<RetagFixAction | null>((resolve) => {
        setPending({ kind: 'retag', bulk, count, manualCount, onlyDiffer, resolve });
      }),
    [],
  );
  const promptWitnessMe = useCallback(
    (count: number) =>
      new Promise<boolean>((resolve) => {
        setPending({ kind: 'witness', count, resolve });
      }),
    [],
  );

  const promptKeepBest = useCallback(
    (tally: (move: boolean, confirm: boolean) => KeepBestTally, pairs: RecordingPair[] = []) =>
      new Promise<KeepBestBulkChoice | null>((resolve) => {
        setPending({ kind: 'keepBest', tally, pairs, resolve });
      }),
    [],
  );
  const promptTypeToConfirm = useCallback(
    (options: TypeToConfirmOptions) =>
      new Promise<string | null>((resolve) => {
        setPending({ kind: 'typed', options, resolve });
      }),
    [],
  );

  let promptNode: React.ReactNode = null;
  if (pending?.kind === 'orphan') {
    promptNode = <OrphanPrompt resolve={(v) => settle(pending.resolve as never, v)} />;
  } else if (pending?.kind === 'dead') {
    promptNode = (
      <DeadFilePrompt count={pending.count} resolve={(v) => settle(pending.resolve as never, v)} />
    );
  } else if (pending?.kind === 'acoustid') {
    promptNode = (
      <AcoustidPrompt
        candidates={pending.candidates}
        count={pending.count}
        resolve={(v) => settle(pending.resolve as never, v)}
      />
    );
  } else if (pending?.kind === 'genrePick') {
    promptNode = (
      <GenrePickPrompt
        name={pending.name}
        choices={pending.choices}
        resolve={(v) => settle(pending.resolve as never, v)}
      />
    );
  } else if (pending?.kind === 'keepName') {
    promptNode = (
      <KeepNamePrompt
        artists={pending.artists}
        resolve={(v) => settle(pending.resolve as never, v)}
      />
    );
  } else if (pending?.kind === 'quality') {
    promptNode = <QualityPrompt resolve={(v) => settle(pending.resolve as never, v)} />;
  } else if (pending?.kind === 'backfill') {
    promptNode = (
      <BackfillPrompt count={pending.count} resolve={(v) => settle(pending.resolve as never, v)} />
    );
  } else if (pending?.kind === 'retag') {
    promptNode = (
      <RetagPrompt
        bulk={pending.bulk}
        count={pending.count}
        manualCount={pending.manualCount}
        onlyDiffer={pending.onlyDiffer}
        resolve={(v) => settle(pending.resolve as never, v)}
      />
    );
  } else if (pending?.kind === 'keepBest') {
    promptNode = (
      <KeepBestBulkPrompt
        tally={pending.tally}
        pairs={pending.pairs}
        resolve={(v) => settle(pending.resolve as never, v)}
      />
    );
  } else if (pending?.kind === 'witness') {
    promptNode = (
      <WitnessMeDialog
        orphanCount={pending.count}
        resolve={(v) => settle(pending.resolve as never, v)}
      />
    );
  } else if (pending?.kind === 'typed') {
    promptNode = (
      <TypeToConfirmDialog
        options={pending.options}
        resolve={(v) => settle(pending.resolve as never, v)}
      />
    );
  }

  return {
    promptOrphan,
    promptDeadFile,
    promptAcoustid,
    promptQuality,
    promptGenrePick,
    promptKeepName,
    promptBackfill,
    promptRetag,
    promptWitnessMe,
    promptKeepBest,
    promptTypeToConfirm,
    promptNode,
  };
}
