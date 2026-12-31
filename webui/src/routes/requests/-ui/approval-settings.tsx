import { useEffect, useState } from 'react';

import { DialogBody, DialogFooter, DialogFrame, DialogHeader } from '@/components/dialog';
import { Button, OptionButton, OptionButtonGroup } from '@/components/form';
import { t as i18nT, useTranslation } from '@/i18n';

import type { AcquisitionKind, AcquisitionMode, AcquisitionModes } from '../-requests.types';

import styles from './requests-page.module.css';

/** the kinds a release can be picked for, in the order people think of them.
 *  anime only while there is an anime side. label and hint are getters: i18nT
 *  runs when a row is drawn, not at import, so a language switch lands. */
export const ACQUISITION_ROWS: ReadonlyArray<{
  kind: AcquisitionKind;
  label: string;
  hint: string;
}> = [
  {
    kind: 'music',
    get label() {
      return i18nT('requests.approval.row.music.label', { defaultValue: 'Music' });
    },
    get hint() {
      return i18nT('requests.approval.row.music.hint', { defaultValue: 'Albums and tracks' });
    },
  },
  {
    kind: 'movie',
    get label() {
      return i18nT('requests.approval.row.movie.label', { defaultValue: 'Movies' });
    },
    get hint() {
      return i18nT('requests.approval.row.movie.hint', { defaultValue: 'Every movie request' });
    },
  },
  {
    kind: 'tv',
    get label() {
      return i18nT('requests.approval.row.tv.label', { defaultValue: 'TV' });
    },
    get hint() {
      return i18nT('requests.approval.row.tv.hint', { defaultValue: 'Shows and single episodes' });
    },
  },
  {
    kind: 'anime',
    get label() {
      return i18nT('requests.approval.row.anime.label', { defaultValue: 'Anime' });
    },
    get hint() {
      return i18nT('requests.approval.row.anime.hint', {
        defaultValue: 'Anime shows and single episodes',
      });
    },
  },
  {
    kind: 'audiobook',
    get label() {
      return i18nT('requests.approval.row.audiobook.label', { defaultValue: 'Audiobooks' });
    },
    get hint() {
      return i18nT('requests.approval.row.audiobook.hint', {
        defaultValue: 'Books, not podcast episodes',
      });
    },
  },
];

/** the rows to show: anime's only with an anime side */
export function acquisitionRows(animeSide: boolean) {
  return ACQUISITION_ROWS.filter((row) => row.kind !== 'anime' || animeSide);
}

/**
 * what a save sends: every row whose choice changed. anime reads tv's until
 * its own is saved, so a change to tv saves anime's row as shown too, or
 * anime would quietly follow tv somewhere the dialog didn't say.
 */
export function changedModes(
  draft: AcquisitionModes,
  modes: AcquisitionModes,
  animeSide: boolean,
): Partial<AcquisitionModes> {
  const changed: Partial<AcquisitionModes> = {};
  for (const row of acquisitionRows(animeSide)) {
    if (draft[row.kind] !== modes[row.kind]) changed[row.kind] = draft[row.kind];
  }
  if (animeSide && changed.tv && !changed.anime) changed.anime = draft.anime;
  return changed;
}

export type AcquisitionRow = (typeof ACQUISITION_ROWS)[number];

/**
 * One row per kind: Download automatically or I pick the release. The
 * dialog draws them around its draft, and Settings > Downloads > Policies
 * draws each media's own rows on its scope.
 */
export function ApprovalModeRows({
  rows,
  modes,
  disabled = false,
  onChange,
}: {
  rows: ReadonlyArray<AcquisitionRow>;
  modes: AcquisitionModes;
  disabled?: boolean;
  onChange: (kind: AcquisitionKind, mode: AcquisitionMode) => void;
}) {
  const { t } = useTranslation();
  return (
    <ul className={styles.modeList}>
      {rows.map((row) => (
        <li key={row.kind} className={styles.modeRow}>
          <div className={styles.modeText}>
            <span className={styles.modeLabel}>{row.label}</span>
            <span className={styles.modeHint}>{row.hint}</span>
          </div>
          <OptionButtonGroup size="sm">
            <OptionButton
              selected={modes[row.kind] === 'auto'}
              aria-label={t('requests.approval.row.downloadAutoAria', {
                defaultValue: '{{kind}}: download automatically',
                kind: row.label,
              })}
              disabled={disabled}
              onClick={() => onChange(row.kind, 'auto')}
            >
              {t('requests.approval.row.downloadAuto', { defaultValue: 'Download automatically' })}
            </OptionButton>
            <OptionButton
              selected={modes[row.kind] === 'manual'}
              aria-label={t('requests.approval.row.pickReleaseAria', {
                defaultValue: '{{kind}}: I pick the release',
                kind: row.label,
              })}
              disabled={disabled}
              onClick={() => onChange(row.kind, 'manual')}
            >
              {t('requests.approval.row.pickRelease', { defaultValue: 'I pick the release' })}
            </OptionButton>
          </OptionButtonGroup>
        </li>
      ))}
    </ul>
  );
}

/**
 * Admin: how an approved request gets its release (#2199), one choice per
 * kind. Automatic is what approving always did. "I pick the release" holds
 * the approved request until someone picks one on the Pick a release tab.
 * Music videos, YouTube videos and podcast episodes have one file each, so
 * they always download right away.
 */
export function ApprovalSettingsDialog({
  open,
  modes,
  animeSide = false,
  saving,
  onClose,
  onSave,
}: {
  open: boolean;
  modes: AcquisitionModes;
  /** show anime's row (there is an anime side) */
  animeSide?: boolean;
  saving: boolean;
  onClose: () => void;
  onSave: (changed: Partial<AcquisitionModes>) => void;
}) {
  const { t } = useTranslation();
  const [draft, setDraft] = useState<AcquisitionModes>(modes);

  useEffect(() => {
    if (open) setDraft(modes);
  }, [open, modes]);

  const changed = changedModes(draft, modes, animeSide);
  const dirty = Object.keys(changed).length > 0;
  const set = (kind: AcquisitionKind, mode: AcquisitionMode) =>
    setDraft((d) => ({ ...d, [kind]: mode }));

  return (
    <DialogFrame open={open} onOpenChange={(next) => (!next ? onClose() : undefined)}>
      <DialogHeader
        title={t('requests.approval.dialog.title', { defaultValue: 'When you approve a request' })}
      >
        <span>
          {t('requests.approval.dialog.subtitle', {
            defaultValue: 'What happens next, for each kind of request',
          })}
        </span>
      </DialogHeader>
      <DialogBody>
        <ApprovalModeRows rows={acquisitionRows(animeSide)} modes={draft} onChange={set} />
        <p className={styles.modeNote}>
          {t('requests.approval.dialog.note', {
            defaultValue:
              'Picking it yourself: an approved request waits on the Pick a release tab, and nothing automatic downloads it until you choose one. You can still go the other way for one request from its menu when you approve it. Music videos and podcast episodes always download right away.',
          })}
        </p>
      </DialogBody>
      <DialogFooter>
        <Button variant="ghost" onClick={onClose} disabled={saving}>
          {t('common.action.cancel', { defaultValue: 'Cancel' })}
        </Button>
        <Button variant="primary" disabled={!dirty || saving} onClick={() => onSave(changed)}>
          {saving
            ? t('requests.approval.dialog.saving', { defaultValue: 'Saving…' })
            : t('common.action.save', { defaultValue: 'Save' })}
        </Button>
      </DialogFooter>
    </DialogFrame>
  );
}
