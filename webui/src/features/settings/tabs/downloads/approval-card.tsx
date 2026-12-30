/**
 * Downloads > Policies: "When you approve a request" (#2199), the Requests
 * page's Approval settings on each media's own scope, so an admin reaches
 * them from either side whether or not anything is waiting. Music, Movies
 * and TV, Audiobooks: each card holds its own kinds and saves the way the
 * cards beside it do. Music and Audiobooks wait for the page's save (the
 * store's own rules, autosave or the Save button); Video saves at once, and
 * a save that fails puts the row back and says why.
 */

import { QueryClientContext } from '@tanstack/react-query';
import { useContext, useEffect, useState, useSyncExternalStore } from 'react';

import type {
  AcquisitionKind,
  AcquisitionMode,
  AcquisitionModes,
} from '@/routes/requests/-requests.types';

import { t as i18nT, useTranslation } from '@/i18n';
import { invalidateMusicRequests, saveAcquisitionModes } from '@/routes/requests/-requests.api';
import { ACQUISITION_ROWS, ApprovalModeRows } from '@/routes/requests/-ui/approval-settings';

import type { SettingsStore } from '../../settings-store';

import { Card } from '../../ui';
import s from '../../ui/settings.module.css';
import { approvalModes, useApprovalModes, viewerId } from './approval-modes';

export type ApprovalScope = 'music' | 'video' | 'audiobooks';

const SCOPES: Record<ApprovalScope, { id: string; kinds: AcquisitionKind[]; hint: string }> = {
  music: {
    id: 'stg-approval-music',
    kinds: ['music'],
    get hint() {
      return i18nT('settings.downloads.approval.hintMusic', {
        defaultValue: 'What happens next for music requests. Saves with the page.',
      });
    },
  },
  video: {
    id: 'stg-approval-video',
    kinds: ['movie', 'tv'],
    get hint() {
      return i18nT('settings.downloads.approval.hintVideo', {
        defaultValue: 'What happens next for movie and TV requests. Saves at once.',
      });
    },
  },
  audiobooks: {
    id: 'stg-approval-audiobooks',
    kinds: ['audiobook'],
    get hint() {
      return i18nT('settings.downloads.approval.hintAudiobooks', {
        defaultValue: 'What happens next for audiobook requests. Saves with the page.',
      });
    },
  },
};

/** the Video card's hint while it carries the anime row */
const animeVideoHint = () =>
  i18nT('settings.downloads.approval.hintAnimeVideo', {
    defaultValue: 'What happens next for movie, TV and anime requests. Saves at once.',
  });

/** the store key a kind's change waits under until the page saves */
export const extraKey = (kind: AcquisitionKind) => `requests.acquisition.${kind}`;

type ToastWindow = Window & { showToast?: (message: string, type: string) => void };

export function ApprovalCard({
  store,
  scope,
  kinds,
  hint,
}: {
  store: SettingsStore;
  scope: ApprovalScope;
  /** the kinds this card holds, where they differ from the scope's own */
  kinds?: AcquisitionKind[];
  hint?: string;
}) {
  const { t } = useTranslation();
  const { modes, mayChange, animeSide } = useApprovalModes();
  // the page's settings loaded again: so is this
  const loads = useSyncExternalStore(store.subscribe, () => store.getState().loads);
  // a save went out (or failed): what waits is drawn again
  useSyncExternalStore(store.subscribe, store.getState);
  const queryClient = useContext(QueryClientContext);
  const [, redraw] = useState(0);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    void approvalModes.load(loads);
  }, [loads]);

  if (!modes || !mayChange) return null;

  const def = SCOPES[scope];
  // anime's row sits with tv on video while there is an anime side
  const want = [
    ...(kinds ?? def.kinds),
    ...(scope === 'video' && animeSide ? ['anime' as const] : []),
  ];
  const rows = ACQUISITION_ROWS.filter((row) => want.includes(row.kind));
  const atOnce = scope === 'video';

  // the Requests page reads the same setting: it shows the new one too
  const told = () => {
    if (queryClient) void invalidateMusicRequests(queryClient);
  };

  // what each row shows: a change waiting for the page's save, else the server's
  const shown: AcquisitionModes = { ...modes };
  for (const row of rows) {
    const queued = store.queuedExtra(extraKey(row.kind));
    if (queued === 'auto' || queued === 'manual') shown[row.kind] = queued;
  }

  async function saveNow(kind: AcquisitionKind, mode: AcquisitionMode) {
    const before = modes![kind];
    // anime reads tv's until its own is saved, so a tv change saves anime's
    // row as shown, or anime would quietly follow tv
    const send: Partial<AcquisitionModes> =
      kind === 'tv' && animeSide ? { tv: mode, anime: shown.anime } : { [kind]: mode };
    approvalModes.setModes({ ...modes!, ...send });
    setSaving(true);
    try {
      approvalModes.setModes(await saveAcquisitionModes(viewerId(), send));
      told();
    } catch (error) {
      const now = approvalModes.get().modes;
      if (now) approvalModes.setModes({ ...now, [kind]: before });
      (window as ToastWindow).showToast?.(
        error instanceof Error && error.message
          ? error.message
          : t('settings.downloads.approval.saveFailed', {
              defaultValue: 'Could not save the approval settings',
            }),
        'error',
      );
    } finally {
      setSaving(false);
    }
  }

  function saveWithPage(kind: AcquisitionKind, mode: AcquisitionMode) {
    const key = extraKey(kind);
    // back to what the server holds: nothing to save
    if (mode === modes![kind]) store.dropExtra(key);
    else
      store.setExtra(key, mode, async (value) => {
        try {
          const next = await saveAcquisitionModes(viewerId(), {
            [kind]: value as AcquisitionMode,
          });
          approvalModes.setModes(next);
          told();
          return true;
        } catch {
          return false;
        }
      });
    redraw((n) => n + 1);
  }

  return (
    <Card
      id={def.id}
      title={t('settings.downloads.approval.title', {
        defaultValue: 'When you approve a request',
      })}
      hint={hint ?? (scope === 'video' && animeSide ? animeVideoHint() : def.hint)}
      data-approval-scope={scope}
    >
      <div className={s.cardPad}>
        <ApprovalModeRows
          rows={rows}
          modes={shown}
          disabled={saving}
          onChange={(kind, mode) => {
            if (shown[kind] === mode) return;
            if (atOnce) void saveNow(kind, mode);
            else saveWithPage(kind, mode);
          }}
        />
      </div>
    </Card>
  );
}
