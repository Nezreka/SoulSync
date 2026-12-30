/**
 * Quality > Music (settings-bic phase 3, mockup 04; the state is what
 * SETTINGS_PORT.md step 6 ported): the profiles as cards across the top (each
 * card's ⋯ menu holds Set as default, Auto-Import, Rename, Save now and
 * Delete; the Manage modal that repeated them went), the priority list on the
 * shared order list with the upgrade cutoff drawn in it, upgrades and
 * searching, what is kept after a download, and the rarer checks behind More.
 *
 * Every control but "Check every download for damage" belongs to the profile on
 * screen.
 * An edit is saved to that profile (POST /api/quality-profile/custom/<id>/update)
 * through the settings store, so autosave, the autosave switch and the save
 * button treat it like any other change. The server copies the default
 * profile into config on its own.
 */

import clsx from 'clsx';
import { useEffect, useRef, useState, useSyncExternalStore } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { SettingsTabProps } from '../host';

import {
  Btn,
  Card,
  Icon,
  More,
  Note,
  NumberField,
  OrderList,
  Row,
  SectionLabel,
  Segmented,
  Select,
  Switch,
  Tag,
} from '../ui';
import s from '../ui/settings.module.css';
import {
  type AddFields,
  type Bundle,
  EMPTY_ADD,
  EMPTY_LADDER,
  type Extras,
  type Ladder,
  PRESET_LABELS,
  type ProfileRow,
  type RankedTarget,
  SAVE_KEY,
  type ServerProfile,
  addTargets,
  call,
  clampCutoff,
  collectBundle,
  defaultProfileId,
  extrasFrom,
  extrasFromConfig,
  ladderFrom,
  lossyBitrateFor,
  normalizeProfileId,
  postJson,
  profileSummary,
  RT_LOSSLESS_FORMATS,
  rtLabel,
  rtSelectionIsLossless,
  withTargets,
} from './quality';
import { QualityPage } from './quality/quality-page';

const toast = (message: string, type: string) => window.showToast?.(message, type);

function confirm(options: {
  title: string;
  message: string;
  confirmText: string;
  destructive?: boolean;
}) {
  return window.showConfirmDialog?.(options) ?? Promise.resolve(false);
}

/** every other quality profile picker in the app reads a cache in
 *  shared-helpers.js; a change to the list here has to drop it (R2-11) */
function dropProfileCache() {
  (
    window as Window & { invalidatePlaylistQualityProfiles?: () => void }
  ).invalidatePlaylistQualityProfiles?.();
}

/** the profile row's name, as a text box while it is being renamed */
function RenameInput({
  name,
  onCommit,
  onCancel,
}: {
  name: string;
  onCommit: (value: string) => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  const ref = useRef<HTMLInputElement>(null);
  const settled = useRef(false);
  useEffect(() => {
    ref.current?.focus();
    ref.current?.select();
  }, []);
  const commit = () => {
    if (settled.current) return;
    settled.current = true;
    onCommit(ref.current?.value ?? '');
  };
  return (
    <input
      ref={ref}
      type="text"
      className={clsx(s.input, s.qpRename)}
      aria-label={t('settings.quality.page.ariaNewName', { defaultValue: 'New name' })}
      defaultValue={name}
      // the name sits in the row's clickable text: typing here must not open it
      onClick={(event) => event.stopPropagation()}
      onKeyDown={(event) => {
        if (event.key === 'Enter') {
          event.preventDefault();
          commit();
        } else if (event.key === 'Escape') {
          event.preventDefault();
          if (settled.current) return;
          settled.current = true;
          onCancel();
        }
      }}
      onBlur={commit}
    />
  );
}

/** "+ New profile" as a text box */
function NewProfileInput({
  onCommit,
  onCancel,
}: {
  onCommit: (name: string) => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  const ref = useRef<HTMLInputElement>(null);
  const settled = useRef(false);
  useEffect(() => ref.current?.focus(), []);
  const commit = () => {
    if (settled.current) return;
    const name = (ref.current?.value ?? '').trim();
    if (!name) {
      onCancel();
      return;
    }
    settled.current = true;
    onCommit(name);
  };
  const cancel = () => {
    if (settled.current) return;
    settled.current = true;
    onCancel();
  };
  return (
    <div className={s.field}>
      <input
        ref={ref}
        type="text"
        className={s.input}
        aria-label={t('settings.quality.page.ariaNewProfileName', {
          defaultValue: 'New profile name',
        })}
        id="qp-profile-new-input"
        placeholder={t('settings.quality.page.placeholderProfileName', {
          defaultValue: 'Profile name',
        })}
        autoComplete="off"
        spellCheck={false}
        onKeyDown={(event) => {
          if (event.key === 'Enter') {
            event.preventDefault();
            commit();
          } else if (event.key === 'Escape') {
            event.preventDefault();
            cancel();
          }
        }}
        onBlur={cancel}
      />
    </div>
  );
}

/** the Quality tab: its page, one pill per kind (quality/quality-page.tsx) */
export function QualityTab(props: SettingsTabProps) {
  return <QualityPage {...props} />;
}

export function MusicQualityTab({ store }: SettingsTabProps) {
  const { t } = useTranslation();
  const state = useSyncExternalStore(store.subscribe, store.getState);

  const [ladder, setLadderState] = useState<Ladder>(EMPTY_LADDER);
  // null until a profile arrives: the controls show config, as the page did
  const [extrasState, setExtrasState] = useState<Extras | null>(null);
  // a profile has arrived. Before that there is nothing to save an edit to
  // (the old page saved an empty target list over the profile here)
  const [ready, setReady] = useState(false);
  const [rows, setRowsState] = useState<ProfileRow[]>([]);
  // the list has arrived once: before that the panel is empty, not "No profiles yet."
  const [rowsLoaded, setRowsLoaded] = useState(false);
  const [autoImportId, setAutoImportId] = useState<number | null>(null);
  // the non-default profile on screen; null is the active default
  const [editingId, setEditingIdState] = useState<number | null>(null);
  const [add, setAdd] = useState<AddFields>(EMPTY_ADD);
  const [renaming, setRenaming] = useState<number | null>(null);
  const [adding, setAdding] = useState(false);
  // the profile whose ⋯ menu is open
  const [menu, setMenu] = useState<number | null>(null);
  useEffect(() => {
    if (menu === null) return;
    const outside = (event: PointerEvent) => {
      if (!(event.target as Element | null)?.closest?.(`[data-profile-id="${menu}"]`))
        setMenu(null);
    };
    document.addEventListener('pointerdown', outside);
    return () => document.removeEventListener('pointerdown', outside);
  }, [menu]);

  const extras = extrasState ?? extrasFromConfig(state.settings);

  // the async actions read what is on screen when they finish, not when they began
  const now = useRef({ ladder, extras, rows, editingId, ready, autoImportId });
  now.current = { ladder, extras, rows, editingId, ready, autoImportId };

  const setLadder = (next: Ladder) => {
    now.current.ladder = next;
    setLadderState(next);
  };
  const setExtras = (next: Extras) => {
    now.current.extras = next;
    setExtrasState(next);
  };
  const setRows = (next: unknown) => {
    const list = Array.isArray(next) ? (next as ProfileRow[]) : [];
    now.current.rows = list;
    setRowsState(list);
    setRowsLoaded(true);
    dropProfileCache();
  };
  const setEditingId = (id: number | null) => {
    now.current.editingId = id;
    setEditingIdState(id);
  };

  const editingOther = () => {
    const { editingId: id, rows: list } = now.current;
    return id !== null && id !== defaultProfileId(list);
  };

  async function saveProfile(value: unknown): Promise<boolean> {
    const { target, bundle } = value as { target: number | null; bundle: Bundle };
    try {
      const url =
        target == null ? '/api/quality-profile' : `/api/quality-profile/custom/${target}/update`;
      const data = await postJson(url, bundle);
      if (!data.success) {
        console.error('Failed to save quality profile:', data.error);
        return false;
      }
      if (Array.isArray(data.profiles)) setRows(data.profiles);
      return true;
    } catch (error) {
      console.error('Error saving quality profile:', error);
      return false;
    }
  }

  /** an edit: saved to the profile on screen now, whatever is opened next */
  function queueSave() {
    const { ladder: l, extras: e, editingId: id, rows: list, ready: ok } = now.current;
    if (!ok) return;
    const target = id ?? defaultProfileId(list);
    store.setExtra(
      `${SAVE_KEY}${target ?? 'default'}`,
      { target, bundle: collectBundle(l, e) },
      saveProfile,
    );
  }

  const editLadder = (change: (l: Ladder) => Ladder) => {
    setLadder(change(now.current.ladder));
    queueSave();
  };
  const editExtras = (patch: Partial<Extras>) => {
    setExtras({ ...now.current.extras, ...patch });
    queueSave();
  };

  /** a profile's settings onto the page (populateQualityProfileUI and,
   *  with `all`, applyFullQualityBundleToDom) */
  const show = (profile: ServerProfile, all: boolean) => {
    setLadder(ladderFrom(profile, now.current.ladder));
    if (all) setExtras(extrasFrom(profile, now.current.extras));
    // a profile on screen is one its edits save to, however it got there
    // (the first load failing included)
    now.current.ready = true;
    setReady(true);
  };

  async function loadRows() {
    try {
      const [profiles, autoImport] = await Promise.all([
        fetch('/api/quality-profile/custom'),
        fetch('/api/auto-import/settings').catch(() => null),
      ]);
      const data = (await profiles.json()) as { success?: boolean; profiles?: unknown };
      if (autoImport && autoImport.ok) {
        const ai = (await autoImport.json()) as { quality_profile_id?: unknown };
        const id = normalizeProfileId(ai.quality_profile_id);
        now.current.autoImportId = id;
        setAutoImportId(id);
      }
      if (data.success) setRows(data.profiles);
    } catch (error) {
      console.error('Error loading custom quality profiles:', error);
    }
  }

  // each visit to Settings loads the settings, and the active default with them
  useEffect(() => {
    if (!state.loads) return;
    let live = true;
    void (async () => {
      // an edit not saved yet (autosave off) stays on screen, and is saved
      // to its profile by the save button
      if (!store.hasExtra(SAVE_KEY)) {
        try {
          const data = await call('/api/quality-profile');
          if (live && data.success) {
            const profile = data.profile as ServerProfile;
            setEditingId(null);
            setLadder(ladderFrom(profile, now.current.ladder));
            setExtras(extrasFrom(profile, extrasFromConfig(store.getState().settings)));
            now.current.ready = true;
            setReady(true);
          }
        } catch (error) {
          console.error('Error loading quality profile:', error);
        }
      }
      if (live) await loadRows();
    })();
    return () => {
      live = false;
    };
  }, [state.loads]); // eslint-disable-line react-hooks/exhaustive-deps

  async function applyPreset(name: string) {
    // a queued save of the old list must not land after the switch
    store.dropExtras(SAVE_KEY);
    const label = PRESET_LABELS[name] || name;
    // a profile other than the default on screen: the preset route always
    // writes the default, so load the preset here and save it to this one
    if (editingOther()) {
      try {
        const data = await call('/api/quality-profile/presets');
        const presets = data.presets as Record<string, ServerProfile> | undefined;
        const preset = data.success ? presets?.[name] : null;
        if (!preset) {
          toast(
            t('settings.quality.page.toastPresetLoadFailed', {
              name,
              defaultValue: "Failed to load '{{name}}' preset",
            }),
            'error',
          );
          return;
        }
        // the search strategy and upgrade rules are not part of a preset
        const l = now.current.ladder;
        show(
          {
            ...preset,
            search_mode: l.searchMode,
            rank_candidates_by_quality: l.rankCandidates,
            upgrade_policy: l.upgradePolicy,
            upgrade_cutoff_index: clampCutoff(l.cutoff, l.targets),
            release_import_mode: l.releaseImportMode,
            upgrade_whole_albums: l.wholeAlbums,
          },
          false,
        );
        queueSave();
        toast(
          t('settings.quality.page.toastPresetApplied', {
            label,
            defaultValue: "Applied '{{label}}' to this profile",
          }),
          'success',
        );
      } catch (error) {
        console.error('Error loading quality preset:', error);
        toast(
          t('settings.quality.page.toastPresetLoadError', {
            defaultValue: 'Failed to load preset',
          }),
          'error',
        );
      }
      return;
    }
    try {
      const data = await call(`/api/quality-profile/preset/${name}`, { method: 'POST' });
      if (data.success) {
        show(data.profile as ServerProfile, false);
        await loadRows();
        toast(
          t('settings.quality.page.toastPresetSwitched', {
            label,
            defaultValue: "Switched to '{{label}}'",
          }),
          'success',
        );
      } else {
        toast(
          t('settings.quality.page.toastPresetApplyFailed', {
            error: data.error,
            defaultValue: 'Failed to apply preset: {{error}}',
          }),
          'error',
        );
      }
    } catch (error) {
      console.error('Error applying quality preset:', error);
      toast(
        t('settings.quality.page.toastPresetApplyError', {
          defaultValue: 'Failed to apply preset',
        }),
        'error',
      );
    }
  }

  async function resetPreset() {
    // only the three presets have factory settings, and the reset route
    // always writes the live default
    if (editingOther()) {
      toast(
        t('settings.quality.page.toastResetDefaultOnly', {
          defaultValue:
            'Reset to defaults only applies to the live default profile — this one has no factory preset to reset to',
        }),
        'info',
      );
      return;
    }
    const name = now.current.ladder.preset;
    if (!name || !(name in PRESET_LABELS)) {
      toast(
        t('settings.quality.page.toastResetNoPreset', {
          defaultValue: 'No preset selected to reset',
        }),
        'info',
      );
      return;
    }
    store.dropExtras(SAVE_KEY);
    try {
      const data = await call(`/api/quality-profile/preset/${name}/reset`, { method: 'POST' });
      if (data.success) {
        show(data.profile as ServerProfile, false);
        await loadRows();
        toast(
          t('settings.quality.page.toastResetDone', {
            name: PRESET_LABELS[name] || name,
            defaultValue: "Reset '{{name}}' to defaults",
          }),
          'success',
        );
      } else {
        toast(
          t('settings.quality.page.toastResetFailed', {
            error: data.error,
            defaultValue: 'Failed to reset preset: {{error}}',
          }),
          'error',
        );
      }
    } catch (error) {
      console.error('Error resetting quality preset:', error);
      toast(
        t('settings.quality.page.toastResetError', { defaultValue: 'Failed to reset preset' }),
        'error',
      );
    }
  }

  // ── the profile panel ──

  async function previewProfile(id: number) {
    try {
      const data = await call(`/api/quality-profile/custom/${id}`);
      if (!data.success) {
        toast(
          t('settings.quality.page.toastProfileLoadFailed', {
            error: data.error,
            defaultValue: 'Failed to load profile: {{error}}',
          }),
          'error',
        );
        return;
      }
      const profile = data.profile as ServerProfile;
      setEditingId(profile.is_default ? null : id);
      show(profile, true);
    } catch (error) {
      console.error('Error previewing quality profile:', error);
      toast(
        t('settings.quality.page.toastProfileLoadError', {
          defaultValue: 'Failed to load profile',
        }),
        'error',
      );
    }
  }

  async function setDefault(id: number, name: string) {
    const yes = await confirm({
      title: t('settings.quality.page.confirmActiveTitle', { defaultValue: 'Set Active Profile' }),
      message: t('settings.quality.page.confirmActiveMessage', {
        name,
        defaultValue:
          "Make '{{name}}' the active default profile? New downloads and anything without its own profile follow it immediately — existing Wishlist items keep the profile they were queued with.",
      }),
      confirmText: t('settings.quality.page.confirmActiveButton', { defaultValue: 'Set Active' }),
    });
    if (!yes) return;
    try {
      const data = await call(`/api/quality-profile/custom/${id}/apply`, { method: 'POST' });
      if (data.success) {
        setEditingId(null);
        show(data.profile as ServerProfile, true);
        await loadRows();
        toast(
          t('settings.quality.page.toastActiveSet', {
            name,
            defaultValue: "Now using '{{name}}' (all Quality-page settings updated)",
          }),
          'success',
        );
      } else {
        toast(
          t('settings.quality.page.toastProfileApplyFailed', {
            error: data.error,
            defaultValue: 'Failed to apply profile: {{error}}',
          }),
          'error',
        );
      }
    } catch (error) {
      console.error('Error applying custom quality profile:', error);
      toast(
        t('settings.quality.page.toastProfileApplyError', {
          defaultValue: 'Failed to apply profile',
        }),
        'error',
      );
    }
  }

  async function rename(profile: ProfileRow, value: string) {
    const name = value.trim();
    if (!name || name === profile.name) {
      setRenaming(null);
      await loadRows();
      return;
    }
    try {
      const data = await postJson(`/api/quality-profile/custom/${profile.id}`, { name }, 'PUT');
      if (data.success) {
        setRows(data.profiles);
        setRenaming(null);
        toast(
          t('settings.quality.page.toastRenamed', { name, defaultValue: "Renamed to '{{name}}'" }),
          'success',
        );
      } else {
        toast(
          t('settings.quality.page.toastRenameFailed', {
            error: data.error,
            defaultValue: 'Failed to rename: {{error}}',
          }),
          'error',
        );
        setRenaming(null);
        await loadRows();
      }
    } catch (error) {
      console.error('Error renaming quality profile:', error);
      toast(
        t('settings.quality.page.toastRenameError', { defaultValue: 'Failed to rename profile' }),
        'error',
      );
      setRenaming(null);
      await loadRows();
    }
  }

  async function saveAsNew(name: string) {
    try {
      const bundle = collectBundle(now.current.ladder, now.current.extras);
      const data = await postJson('/api/quality-profile/custom', { ...bundle, name });
      if (data.success) {
        setRows(data.profiles);
        // the page already shows what was saved: it is the profile on screen now
        setEditingId(typeof data.id === 'number' ? data.id : null);
        toast(
          t('settings.quality.page.toastProfileSaved', {
            name,
            defaultValue: "Saved profile '{{name}}'",
          }),
          'success',
        );
      } else {
        toast(
          t('settings.quality.page.toastProfileSaveFailed', {
            error: data.error,
            defaultValue: 'Failed to save profile: {{error}}',
          }),
          'error',
        );
      }
    } catch (error) {
      console.error('Error saving custom quality profile:', error);
      toast(
        t('settings.quality.page.toastProfileSaveError', {
          defaultValue: 'Failed to save profile',
        }),
        'error',
      );
    }
    setAdding(false);
  }

  async function saveNow(id: number, name: string) {
    const yes = await confirm({
      title: t('settings.quality.page.confirmUpdateTitle', { defaultValue: 'Update Profile' }),
      message: t('settings.quality.page.confirmUpdateMessage', {
        name,
        defaultValue:
          "Update '{{name}}' with the current page settings? This overwrites what was saved before.",
      }),
      confirmText: t('settings.quality.page.confirmUpdateButton', { defaultValue: 'Update' }),
    });
    if (!yes) return;
    try {
      const bundle = collectBundle(now.current.ladder, now.current.extras);
      const data = await postJson(`/api/quality-profile/custom/${id}/update`, bundle);
      if (data.success) {
        setRows(data.profiles);
        toast(
          t('settings.quality.page.toastProfileUpdated', {
            name,
            defaultValue: "Updated '{{name}}'",
          }),
          'success',
        );
      } else {
        toast(
          t('settings.quality.page.toastProfileUpdateFailed', {
            error: data.error,
            defaultValue: 'Failed to update profile: {{error}}',
          }),
          'error',
        );
      }
    } catch (error) {
      console.error('Error updating custom quality profile:', error);
      toast(
        t('settings.quality.page.toastProfileUpdateError', {
          defaultValue: 'Failed to update profile',
        }),
        'error',
      );
    }
  }

  async function remove(id: number, name: string) {
    const yes = await confirm({
      title: t('settings.quality.page.confirmDeleteTitle', { defaultValue: 'Delete Profile' }),
      message: t('settings.quality.page.confirmDeleteMessage', {
        name,
        defaultValue:
          "Delete '{{name}}'? This cannot be undone. Anything still assigned to it (Wishlist items, Auto-Import) automatically falls back to your active profile.",
      }),
      confirmText: t('common.action.delete', { defaultValue: 'Delete' }),
      destructive: true,
    });
    if (!yes) return;
    try {
      const data = await call(`/api/quality-profile/custom/${id}`, { method: 'DELETE' });
      if (data.success) {
        // the profile on screen is gone: back to the live default, as on a fresh load
        if (now.current.editingId === id) setEditingId(null);
        // and an edit of it not saved yet has nowhere to go: it would fail
        // (404) on every save after, and hold every later visit's load
        store.dropExtra(`${SAVE_KEY}${id}`);
        // deleting may have cleared Auto-Import or made another profile the
        // default: both show on the rows, so they come from the server
        await loadRows();
        toast(
          t('settings.quality.page.toastDeleted', { name, defaultValue: "Deleted '{{name}}'" }),
          'success',
        );
      } else {
        toast(
          t('settings.quality.page.toastDeleteFailed', {
            error: data.error,
            defaultValue: 'Failed to delete profile: {{error}}',
          }),
          'error',
        );
      }
    } catch (error) {
      console.error('Error deleting custom quality profile:', error);
      toast(
        t('settings.quality.page.toastDeleteError', { defaultValue: 'Failed to delete profile' }),
        'error',
      );
    }
  }

  async function toggleAutoImport(id: number) {
    const assigned = now.current.autoImportId === id;
    try {
      const data = await postJson('/api/auto-import/settings', {
        quality_profile_id: assigned ? null : id,
      });
      if (!data.success) throw new Error(data.error || 'Failed to update Auto-Import');
      const next = assigned ? null : id;
      now.current.autoImportId = next;
      setAutoImportId(next);
      toast(
        assigned
          ? t('settings.quality.page.toastAutoImportDefault', {
              defaultValue: 'Auto-Import now uses the default profile',
            })
          : t('settings.quality.page.toastAutoImportUpdated', {
              defaultValue: 'Auto-Import profile updated',
            }),
        'success',
      );
    } catch (error) {
      console.error('Error updating Auto-Import quality profile:', error);
      toast(
        t('settings.quality.page.toastAutoImportError', {
          defaultValue: 'Failed to update Auto-Import profile',
        }),
        'error',
      );
    }
  }

  // ── the ranked list (the order list, as the download order) ──

  const targets = ladder.targets;
  /** a target's place in the list is its identity while it is in it */
  const targetId = (t: RankedTarget) =>
    JSON.stringify([
      t.format,
      t.bit_depth ?? 0,
      t.min_sample_rate ?? 0,
      t.max_sample_rate ?? 0,
      t.min_bitrate ?? 0,
    ]);
  const byId = new Map(targets.map((t) => [targetId(t), t]));
  const reorderTargets = (order: string[]) =>
    editLadder((l) =>
      withTargets(
        l,
        order.map((id) => byId.get(id)).filter((t): t is RankedTarget => !!t),
      ),
    );

  const lossless = rtSelectionIsLossless(add.format);
  const cutoff = clampCutoff(ladder.cutoff, targets);
  const untilCutoff = ladder.upgradePolicy === 'until_cutoff';

  // ── the profiles ──

  const onScreen =
    editingId === null ? rows.find((p) => p.is_default) : rows.find((p) => p.id === editingId);
  const editingRow =
    editingId === null ? undefined : rows.find((p) => p.id === editingId && !p.is_default);
  const profileName =
    onScreen?.name ??
    (rowsLoaded
      ? t('settings.quality.page.profileNameFallback', { defaultValue: 'This profile' })
      : '');
  const profileLabel =
    profileName || t('settings.quality.page.thisProfileLower', { defaultValue: 'this profile' });

  const closeMenu = () => setMenu(null);
  const menuItem = (
    label: string,
    onSelect: () => void,
    opts: { danger?: boolean; disabled?: boolean } = {},
  ) => (
    <button
      type="button"
      role="menuitem"
      className={clsx(s.menuItem, opts.danger && s.menuDanger)}
      disabled={opts.disabled}
      onClick={() => {
        closeMenu();
        onSelect();
      }}
    >
      {label}
    </button>
  );

  const profileCard = (profile: ProfileRow) => {
    const isOnScreen = profile.id === onScreen?.id;
    const isAutoImport = profile.id === autoImportId;
    return (
      <div
        key={profile.id}
        className={clsx(s.qpCard, isOnScreen && s.qpCardOn)}
        data-profile-id={profile.id}
      >
        {renaming === profile.id ? (
          <div className={s.qpCardMain}>
            <RenameInput
              name={profile.name}
              onCommit={(value) => void rename(profile, value)}
              onCancel={() => {
                setRenaming(null);
                void loadRows();
              }}
            />
          </div>
        ) : (
          <button
            type="button"
            className={s.qpCardMain}
            aria-pressed={isOnScreen}
            title={
              profile.is_default
                ? t('settings.quality.page.cardTitleDefault', {
                    defaultValue: "View this profile's settings (it's already the active default)",
                  })
                : t('settings.quality.page.cardTitleOther', {
                    name: profile.name,
                    defaultValue:
                      "View and edit '{{name}}'. Opening it does not make it the active one.",
                  })
            }
            onClick={() => void previewProfile(profile.id)}
          >
            <span className={s.qpCardName} data-profile-name="">
              {profile.name}
            </span>
            <span className={s.qpCardSub}>{profileSummary(profile)}</span>
            {profile.is_default || isAutoImport ? (
              <span className={s.qpCardTags}>
                {profile.is_default ? (
                  <Tag accent>
                    <span
                      title={t('settings.quality.page.tagDownloadsTitle', {
                        defaultValue: 'Used by normal downloads and Wishlist items right now',
                      })}
                    >
                      {t('settings.quality.page.tagDownloads', { defaultValue: 'Downloads' })}
                    </span>
                  </Tag>
                ) : null}
                {isAutoImport ? (
                  <Tag>
                    {t('settings.quality.page.tagAutoImport', { defaultValue: 'Auto-Import' })}
                  </Tag>
                ) : null}
              </span>
            ) : null}
          </button>
        )}
        <span className={s.qpCardMore}>
          <Btn
            kind="ghost"
            small
            iconOnly
            icon="more"
            aria-label={t('settings.quality.page.ariaMoreFor', {
              name: profile.name,
              defaultValue: 'More for {{name}}',
            })}
            aria-haspopup="menu"
            aria-expanded={menu === profile.id}
            onClick={() => setMenu(menu === profile.id ? null : profile.id)}
          />
          {menu === profile.id ? (
            <>
              <div className={s.menuScrim} onClick={closeMenu} />
              <div
                className={s.menu}
                role="menu"
                aria-label={t('settings.quality.page.ariaProfileMenu', {
                  name: profile.name,
                  defaultValue: '{{name}}: what to do',
                })}
                onKeyDown={(event) => {
                  if (event.key === 'Escape') {
                    event.stopPropagation();
                    closeMenu();
                  }
                }}
              >
                <div className={s.menuGrab} aria-hidden="true" />
                {menuItem(
                  profile.is_default
                    ? t('settings.quality.page.menuActiveDefault', {
                        defaultValue: 'The active default',
                      })
                    : t('settings.quality.page.menuSetDefault', { defaultValue: 'Set as default' }),
                  () => void setDefault(profile.id, profile.name),
                  { disabled: !!profile.is_default },
                )}
                {menuItem(
                  isAutoImport
                    ? t('settings.quality.page.menuAutoImportStop', {
                        defaultValue: 'Stop using for Auto-Import',
                      })
                    : t('settings.quality.page.menuAutoImportUse', {
                        defaultValue: 'Use for Auto-Import',
                      }),
                  () => void toggleAutoImport(profile.id),
                )}
                {menuItem(t('settings.quality.page.menuRename', { defaultValue: 'Rename' }), () =>
                  setRenaming(profile.id),
                )}
                {menuItem(
                  t('settings.quality.page.menuSaveNow', {
                    defaultValue: 'Save this page to it now',
                  }),
                  () => void saveNow(profile.id, profile.name),
                )}
                {rows.length > 1 ? (
                  <>
                    <hr className={s.menuHr} />
                    {menuItem(
                      t('common.action.delete', { defaultValue: 'Delete' }),
                      () => void remove(profile.id, profile.name),
                      {
                        danger: true,
                      },
                    )}
                  </>
                ) : null}
              </div>
            </>
          ) : null}
        </span>
      </div>
    );
  };

  const presetButton = (name: string, title: string) => (
    <Btn
      small
      kind={ladder.preset === name ? undefined : 'ghost'}
      aria-pressed={ladder.preset === name}
      title={title}
      onClick={() => void applyPreset(name)}
    >
      {PRESET_LABELS[name]}
    </Btn>
  );

  return (
    <div data-music-quality="">
      <SectionLabel
        title={t('settings.page.headings.qualityProfiles', { defaultValue: 'Quality profiles' })}
        hint={t('settings.quality.page.profilesHint', {
          defaultValue: 'Click one to edit it. Editing never makes it the active one.',
        })}
      />
      <div className={s.qpCards} id="qp-profile-list">
        {!rowsLoaded ? null : rows.length ? (
          rows.map(profileCard)
        ) : (
          <p className={s.listEmpty}>
            {t('settings.quality.page.emptyProfiles', { defaultValue: 'No profiles yet.' })}
          </p>
        )}
        <div className={s.qpCardNew} id="qp-profile-new">
          {adding ? (
            <NewProfileInput
              onCommit={(name) => void saveAsNew(name)}
              onCancel={() => setAdding(false)}
            />
          ) : (
            <button
              type="button"
              className={s.qpNewBtn}
              id="qp-profile-new-btn"
              title={t('settings.quality.page.newProfileTitle', {
                defaultValue: 'Save what is on this page as a new profile',
              })}
              onClick={() => setAdding(true)}
            >
              <Icon name="plus" size={15} />
              {t('settings.quality.page.newProfile', { defaultValue: 'New profile' })}
            </button>
          )}
        </div>
      </div>
      <div id="qp-editing-banner" hidden={!editingRow}>
        <Note info>
          {t('settings.quality.page.editingBannerPrefix', { defaultValue: 'Editing ' })}
          <strong>
            {editingRow?.name ??
              t('settings.quality.page.thisProfileLower', { defaultValue: 'this profile' })}
          </strong>
          {t('settings.quality.page.editingBannerSuffix', {
            defaultValue:
              ', not the active default. Changes autosave to this profile; the save status at the top saves it right away too.',
          })}
        </Note>
      </div>

      <SectionLabel
        title={t('settings.quality.page.priorityTitle', { defaultValue: 'Quality priority' })}
        hint={t('settings.quality.page.priorityHint', {
          defaultValue: 'First is most preferred. Drag to reorder.',
        })}
      />
      <Card
        id="quality-profile-section"
        title={t('settings.quality.page.cardAcceptsTitle', {
          profile: profileLabel,
          defaultValue: 'What {{profile}} accepts',
        })}
        hint={t('settings.quality.page.cardAcceptsHint', {
          defaultValue: 'Quick presets replace this list. Edits are kept per preset.',
        })}
        actions={
          <>
            {presetButton(
              'audiophile',
              t('settings.quality.page.presetAudiophileHint', {
                defaultValue: 'FLAC only, strict size constraints',
              }),
            )}
            {presetButton(
              'balanced',
              t('settings.quality.page.presetBalancedHint', {
                defaultValue: 'FLAC preferred, MP3 fallback',
              }),
            )}
            {presetButton(
              'space_saver',
              t('settings.quality.page.presetSpaceSaverHint', {
                defaultValue: 'MP3 preferred, smaller sizes',
              }),
            )}
            <Btn
              small
              kind="ghost"
              icon="undo"
              title={t('settings.quality.page.presetResetTitle', {
                defaultValue: "Restore the selected preset's factory settings",
              })}
              onClick={() => void resetPreset()}
            >
              {t('settings.quality.page.presetResetLabel', { defaultValue: 'Reset to defaults' })}
            </Btn>
          </>
        }
      >
        <div className={s.cardPad} id="ranked-targets-list" data-ui="">
          {!ready ? null : targets.length === 0 ? (
            <p className={s.listEmpty}>
              {t('settings.quality.page.emptyTargets', {
                defaultValue:
                  'No targets yet. Add one below. With off-list quality not accepted, this would reject every download.',
              })}
            </p>
          ) : (
            <OrderList
              label={t('settings.quality.page.orderListLabel', {
                profile: profileLabel,
                defaultValue: 'Quality priority for {{profile}}',
              })}
              items={targets.map((target) => ({
                id: targetId(target),
                name: rtLabel(target),
                mark: null,
              }))}
              role={(id, index) => {
                const target = byId.get(id);
                const kind =
                  target && RT_LOSSLESS_FORMATS.includes(target.format)
                    ? t('settings.quality.page.kindLossless', { defaultValue: 'Lossless' })
                    : t('settings.quality.page.kindLossy', { defaultValue: 'Lossy' });
                if (index === 0)
                  return t('settings.quality.page.roleMostPreferred', {
                    kind,
                    defaultValue: '{{kind}} · most preferred',
                  });
                if (untilCutoff && index > cutoff)
                  return t('settings.quality.page.roleKept', {
                    kind,
                    defaultValue: '{{kind}} · kept until a better one turns up',
                  });
                return kind;
              }}
              dropText={(_id, index) =>
                t('settings.quality.page.dropHere', {
                  ordinal: ordinal(index + 1),
                  defaultValue: 'Drop here: {{ordinal}}',
                })
              }
              afterText={(order) => {
                const first = byId.get(order[0]);
                return t('settings.quality.page.afterText', {
                  name: first ? rtLabel(first) : '',
                  defaultValue: '{{name}} is first.',
                });
              }}
              marker={
                untilCutoff
                  ? {
                      after: cutoff,
                      text: t('settings.quality.page.markerStops', {
                        defaultValue: 'Upgrades stop here',
                      }),
                    }
                  : null
              }
              onChange={(next) => reorderTargets(next)}
              removeLabel={t('settings.quality.page.removeLabel', { defaultValue: 'Remove' })}
              minItems={0}
            />
          )}
        </div>
        <div className={s.rtAdd}>
          <span className={s.rtAddLabel}>
            {t('settings.quality.page.addTargetLabel', { defaultValue: 'Add a target' })}
          </span>
          <Select
            id="rt-add-format"
            aria-label={t('settings.quality.page.ariaFormatToAdd', {
              defaultValue: 'Format to add',
            })}
            value={add.format}
            onChange={(event) => setAdd({ ...add, format: event.target.value })}
          >
            <optgroup label={t('settings.quality.page.kindLossless', { defaultValue: 'Lossless' })}>
              <option value="group:lossless">
                {t('settings.quality.page.optAllLossless', { defaultValue: 'All lossless' })}
              </option>
              <option value="flac">FLAC</option>
              <option value="alac">ALAC</option>
              <option value="wav">WAV / AIFF</option>
              <option value="dsf">DSD (DSF / DFF)</option>
            </optgroup>
            <optgroup label={t('settings.quality.page.kindLossy', { defaultValue: 'Lossy' })}>
              <option value="group:lossy">
                {t('settings.quality.page.optAllLossy', { defaultValue: 'All lossy' })}
              </option>
              <option value="mp3">MP3</option>
              <option value="aac">AAC</option>
              <option value="ogg">OGG (Vorbis)</option>
              <option value="opus">Opus</option>
              <option value="wma">WMA</option>
            </optgroup>
          </Select>
          <span className={s.rtAddFields} hidden={!lossless}>
            <Select
              id="rt-add-bitdepth"
              aria-label={t('settings.quality.page.fieldMinBitDepth', {
                defaultValue: 'Minimum bit depth',
              })}
              title={t('settings.quality.page.fieldMinBitDepth', {
                defaultValue: 'Minimum bit depth',
              })}
              value={add.bitDepth}
              onChange={(event) => setAdd({ ...add, bitDepth: event.target.value })}
              options={[
                {
                  value: '',
                  label: t('settings.quality.page.optAnyBitDepth', {
                    defaultValue: 'Any bit depth',
                  }),
                },
                { value: '16', label: '16-bit' },
                { value: '24', label: '24-bit' },
              ]}
            />
            <Select
              id="rt-add-samplerate"
              aria-label={t('settings.quality.page.fieldMinSampleRate', {
                defaultValue: 'Minimum sample rate',
              })}
              title={t('settings.quality.page.fieldMinSampleRate', {
                defaultValue: 'Minimum sample rate',
              })}
              value={add.sampleRate}
              onChange={(event) => setAdd({ ...add, sampleRate: event.target.value })}
              options={[
                {
                  value: '',
                  label: t('settings.quality.page.optAnySampleRate', {
                    defaultValue: 'Any sample rate',
                  }),
                },
                { value: '44100', label: '≥ 44.1 kHz' },
                { value: '48000', label: '≥ 48 kHz' },
                { value: '96000', label: '≥ 96 kHz' },
                { value: '192000', label: '≥ 192 kHz' },
              ]}
            />
            <Select
              id="rt-add-maxsamplerate"
              aria-label={t('settings.quality.page.ariaMaxSampleRate', {
                defaultValue: 'Highest sample rate',
              })}
              title={t('settings.quality.page.maxSampleRateTitle', {
                defaultValue: "Highest sample rate: a copy above it doesn't match this target",
              })}
              value={add.maxSampleRate}
              onChange={(event) => setAdd({ ...add, maxSampleRate: event.target.value })}
              options={[
                {
                  value: '',
                  label: t('settings.quality.page.optNoUpperLimit', {
                    defaultValue: 'No upper limit',
                  }),
                },
                {
                  value: '48000',
                  label: t('settings.quality.page.optUpTo48Khz', { defaultValue: 'up to 48 kHz' }),
                },
                {
                  value: '96000',
                  label: t('settings.quality.page.optUpTo96Khz', { defaultValue: 'up to 96 kHz' }),
                },
              ]}
            />
          </span>
          <span className={s.rtAddFields} hidden={lossless}>
            <Select
              id="rt-add-bitrate"
              aria-label={t('settings.quality.page.fieldMinBitrate', {
                defaultValue: 'Minimum bitrate',
              })}
              title={t('settings.quality.page.fieldMinBitrate', {
                defaultValue: 'Minimum bitrate',
              })}
              value={add.bitrate}
              onChange={(event) => setAdd({ ...add, bitrate: event.target.value })}
              options={[
                {
                  value: '',
                  label: t('settings.quality.page.optAnyBitrate', { defaultValue: 'Any bitrate' }),
                },
                { value: '96', label: '≥ 96 kbps' },
                { value: '128', label: '≥ 128 kbps' },
                { value: '192', label: '≥ 192 kbps' },
                { value: '256', label: '≥ 256 kbps' },
                { value: '320', label: '≥ 320 kbps' },
                {
                  value: 'custom',
                  label: t('settings.quality.page.optCustomBitrate', { defaultValue: 'Custom…' }),
                },
              ]}
            />
            <span id="rt-add-bitrate-custom-wrap" hidden={add.bitrate !== 'custom'}>
              <NumberField
                id="rt-add-bitrate-custom"
                aria-label={t('settings.quality.page.fieldMinBitrate', {
                  defaultValue: 'Minimum bitrate',
                })}
                min="0"
                max="5000"
                step="1"
                unit="kbps"
                value={add.custom}
                onChange={(event) => setAdd({ ...add, custom: event.target.value })}
                autoComplete="off"
                data-bwignore=""
                data-1p-ignore=""
                data-lpignore="true"
              />
            </span>
          </span>
          <Btn
            small
            icon="plus"
            onClick={() => editLadder((l) => withTargets(l, addTargets(l.targets, add)))}
          >
            {t('settings.quality.page.addTargetButton', { defaultValue: 'Add target' })}
          </Btn>
        </div>
        <Row
          label={t('settings.quality.page.fallbackLabel', {
            defaultValue: 'Accept off-list quality when nothing in the list is available',
          })}
          htmlFor="quality-fallback-enabled"
          help={t('settings.quality.page.fallbackHelp', {
            defaultValue: 'Off means a track with none of the above is not downloaded.',
          })}
          more={
            <>
              {t('settings.quality.page.fallbackMoreDoes', { defaultValue: 'This does ' })}
              <strong>{t('settings.quality.page.fallbackMoreNot', { defaultValue: 'not' })}</strong>
              {t('settings.quality.page.fallbackMoreWalk', {
                defaultValue: ' mean "walk down my list": the list already does that. When ',
              })}
              <strong>{t('settings.quality.page.fallbackMoreOn', { defaultValue: 'on' })}</strong>
              {t('settings.quality.page.fallbackMoreMatches', {
                defaultValue: ', a file that matches ',
              })}
              <em>{t('settings.quality.page.fallbackMoreNone', { defaultValue: 'none' })}</em>
              {t('settings.quality.page.fallbackMoreTargets', {
                defaultValue:
                  ' of your targets (a 16-bit FLAC, or an MP3 when you only listed 24-bit) is ',
              })}
              <strong>
                {t('settings.quality.page.fallbackMoreAccepted', {
                  defaultValue: 'accepted anyway',
                })}
              </strong>
              {t('settings.quality.page.fallbackMoreLastResort', {
                defaultValue: ' as a last resort. Turn it ',
              })}
              <strong>{t('settings.quality.page.fallbackMoreOff', { defaultValue: 'off' })}</strong>
              {t('settings.quality.page.fallbackMoreEnforce', {
                defaultValue:
                  ' to enforce the list: anything off-list is quarantined instead of completed.',
              })}
            </>
          }
        >
          <Switch
            id="quality-fallback-enabled"
            checked={ladder.fallback}
            onChange={(event) => {
              const checked = event.target.checked;
              editLadder((l) => ({ ...l, fallback: checked }));
            }}
          />
        </Row>
        <More
          label={t('settings.quality.page.moreListLabel', { defaultValue: 'How the list is used' })}
          names={t('settings.quality.page.moreListNames', {
            defaultValue: 'matching, and what is kept',
          })}
        >
          <div className={s.cardPad}>
            <p className={s.fieldNote}>
              <strong>
                {t('settings.quality.page.howWorksHeading', { defaultValue: 'How it works:' })}
              </strong>
              {t('settings.quality.page.howWorksBody1', {
                defaultValue:
                  " each download source is checked against this list top down. The first target a source can satisfy wins; a source that meets no target is skipped for the next one (source priority still decides between sources that can). For lossless, bit depth and sample rate decide the match. A lossless target can also have a highest sample rate (up to 48 kHz): a copy above it doesn't match, so one file converted up to 192 kHz can't push out every true 24/48 copy. A real 24/192 release doesn't match it either, so keep an uncapped target lower down if you want those as a last resort. For MP3 and AAC the bitrate is a ",
              })}
              <em>{t('settings.quality.page.howWorksMinimum', { defaultValue: 'minimum' })}</em>
              {t('settings.quality.page.howWorksBody2', {
                defaultValue:
                  ' (≥), so VBR and mono files are not falsely rejected. After download the real file is checked against the same list.',
              })}
            </p>
            <p className={s.fieldNote}>
              <strong>
                {t('settings.quality.page.acquisitionHeading', {
                  defaultValue: 'Acquisition and what is kept:',
                })}
              </strong>
              {t('settings.quality.page.acquisitionBody', {
                defaultValue:
                  ' downsampling and the lossy copy run only after the downloaded file passes this list. SoulSync remembers the acquired quality, so keeping 16/44.1 or a lossy file only does not make the same track turn up as an upgrade again.',
              })}
            </p>
          </div>
        </More>
      </Card>

      <SectionLabel
        title={t('settings.quality.page.upgradesTitle', { defaultValue: 'Upgrades and searching' })}
      />
      <Card>
        <Row
          label={t('settings.quality.page.upgradeUntilLabel', { defaultValue: 'Upgrade until' })}
          htmlFor="quality-upgrade-policy"
          help={t('settings.quality.page.upgradeUntilHelp', {
            defaultValue: 'When a better copy of something you own turns up.',
          })}
          more={
            <>
              <strong>
                {t('settings.quality.page.upgradePolicyNone', { defaultValue: 'No upgrades' })}
              </strong>
              {t('settings.quality.page.upgradeMoreNever', {
                defaultValue: ' never replaces a file that already exists. ',
              })}
              <strong>
                {t('settings.quality.page.upgradePolicyAcceptable', {
                  defaultValue: 'Any accepted target',
                })}
              </strong>
              {t('settings.quality.page.upgradeMoreStops', {
                defaultValue:
                  ' stops upgrade findings as soon as a file matches any target in the list. ',
              })}
              <strong>
                {t('settings.quality.page.upgradePolicyUntilCutoff', {
                  defaultValue: 'Selected target or better',
                })}
              </strong>
              {t('settings.quality.page.upgradeMoreKeeps', {
                defaultValue:
                  ' keeps the Quality Upgrade job proposing replacements until the file reaches the selected place.',
              })}
            </>
          }
        >
          <Segmented
            id="quality-upgrade-policy"
            label={t('settings.quality.page.upgradeUntilLabel', { defaultValue: 'Upgrade until' })}
            value={ladder.upgradePolicy}
            options={[
              {
                value: 'none',
                label: t('settings.quality.page.upgradePolicyNone', {
                  defaultValue: 'No upgrades',
                }),
              },
              {
                value: 'acceptable',
                label: t('settings.quality.page.upgradePolicyAcceptable', {
                  defaultValue: 'Any accepted target',
                }),
              },
              {
                value: 'until_cutoff',
                label: t('settings.quality.page.upgradePolicyUntilCutoff', {
                  defaultValue: 'Selected target or better',
                }),
              },
            ]}
            onChange={(value) =>
              editLadder((l) => ({ ...l, upgradePolicy: value as Ladder['upgradePolicy'] }))
            }
          />
        </Row>
        <Row
          id="quality-upgrade-cutoff-group"
          sub
          field
          hidden={!untilCutoff}
          label={t('settings.quality.page.cutoffLabel', { defaultValue: 'Cutoff target' })}
          htmlFor="quality-upgrade-cutoff"
          help={t('settings.quality.page.cutoffHelp', {
            defaultValue: 'The line in the list above shows where this is.',
          })}
        >
          <Select
            id="quality-upgrade-cutoff"
            value={String(cutoff)}
            onChange={(event) =>
              editLadder((l) => ({
                ...l,
                cutoff: parseInt(event.target.value || '0', 10) || 0,
              }))
            }
          >
            {!ready ? null : targets.length ? (
              targets.map((t, i) => (
                <option key={i} value={String(i)}>
                  {`${i + 1}. ${rtLabel(t)}`}
                </option>
              ))
            ) : (
              <option value="0">
                {t('settings.quality.page.optTopRankedTarget', {
                  defaultValue: 'Top ranked target',
                })}
              </option>
            )}
          </Select>
        </Row>
        <Row
          id="quality-whole-albums-group"
          sub
          hidden={ladder.upgradePolicy === 'none'}
          label={t('settings.quality.page.wholeAlbumsLabel', {
            defaultValue: 'Upgrade whole albums',
          })}
          htmlFor="quality-whole-albums"
          help={t('settings.quality.page.wholeAlbumsHelp', {
            defaultValue:
              'An album with a track below the cutoff is upgraded as one release, from one source.',
          })}
          more={t('settings.quality.page.wholeAlbumsMore', {
            defaultValue:
              'The complete album is downloaded from one source (a Soulseek folder from one user, a torrent, usenet or Lidarr release, or the album on Qobuz, Tidal or Deezer) and every file is checked: all your tracks, nothing extra, the same lengths, a clean decode and your cutoff. Only then are the old files swapped out in one go, to the deleted-files folder like any upgrade. If no complete album passes, the album stays as it is and the reason shows in the upgrade activity; its tracks are never downloaded one at a time.',
          })}
        >
          <Switch
            id="quality-whole-albums"
            checked={ladder.wholeAlbums}
            onChange={(event) => {
              const checked = event.target.checked;
              editLadder((l) => ({ ...l, wholeAlbums: checked }));
            }}
          />
        </Row>
        {ladder.wholeAlbums && ladder.upgradePolicy !== 'none' ? <AlbumUpgradeActivity /> : null}
        <Row
          label={t('settings.quality.page.searchStrategyLabel', {
            defaultValue: 'Search strategy',
          })}
          htmlFor="quality-search-mode"
          help={t('settings.quality.page.searchStrategyHelp', {
            defaultValue:
              'Source priority uses the first source that has it. Best quality checks every source and takes the best.',
          })}
          more={
            <>
              <strong>
                {t('settings.quality.page.searchModePriority', { defaultValue: 'Source priority' })}
              </strong>
              {t('settings.quality.page.searchMore1', {
                defaultValue: ' goes through your sources in order and downloads from the ',
              })}
              <em>{t('settings.quality.page.searchMoreFirst', { defaultValue: 'first one' })}</em>
              {t('settings.quality.page.searchMore2', {
                defaultValue: ' that has the track: fastest, fewest lookups. ',
              })}
              <strong>
                {t('settings.quality.page.searchModeBest', { defaultValue: 'Best quality' })}
              </strong>
              {t('settings.quality.page.searchMore3', { defaultValue: ' asks ' })}
              <em>{t('settings.quality.page.searchMoreEvery', { defaultValue: 'every' })}</em>
              {t('settings.quality.page.searchMore4', {
                defaultValue:
                  ' source, then downloads the best copy it found, even if a faster source also had a worse one. Slower and more API calls, but you never settle for a worse file when a better one exists. Either way, the per-source retry limits stay the same.',
              })}
            </>
          }
        >
          <Segmented
            id="quality-search-mode"
            label={t('settings.quality.page.searchStrategyLabel', {
              defaultValue: 'Search strategy',
            })}
            value={ladder.searchMode}
            options={[
              {
                value: 'priority',
                label: t('settings.quality.page.searchModePriority', {
                  defaultValue: 'Source priority',
                }),
              },
              {
                value: 'best_quality',
                label: t('settings.quality.page.searchModeBest', { defaultValue: 'Best quality' }),
              },
            ]}
            onChange={(value) =>
              editLadder((l) => ({
                ...l,
                searchMode: value === 'best_quality' ? 'best_quality' : 'priority',
              }))
            }
          />
        </Row>
        <Row
          id="quality-rank-candidates-group"
          sub
          hidden={ladder.searchMode === 'best_quality'}
          label={t('settings.quality.page.rankCandidatesLabel', {
            defaultValue: 'Rank-based download order',
          })}
          htmlFor="quality-rank-candidates"
          help={t('settings.quality.page.rankCandidatesHelp', {
            defaultValue:
              'Downloads the best copy a source offers first, instead of the most likely-correct one.',
          })}
          more={
            <>
              {t('settings.quality.page.rankMore1', {
                defaultValue: 'A single source often returns several copies of the same track. ',
              })}
              <strong>{t('settings.quality.page.rankMoreOff', { defaultValue: 'Off' })}</strong>
              {t('settings.quality.page.rankMore2', {
                defaultValue:
                  ' (the default): the most likely-correct, fastest copy is downloaded first. ',
              })}
              <strong>{t('settings.quality.page.rankMoreOn', { defaultValue: 'On' })}</strong>
              {t('settings.quality.page.rankMore3', {
                defaultValue:
                  ': the best copy by your list is downloaded first; correctness and speed only break ties. Nothing is skipped and the source order does not change, so a track cannot go missing. (This is always how Best quality works, which is why it only shows for Source priority.)',
              })}
            </>
          }
        >
          <Switch
            id="quality-rank-candidates"
            checked={ladder.rankCandidates}
            onChange={(event) => {
              const checked = event.target.checked;
              editLadder((l) => ({ ...l, rankCandidates: checked }));
            }}
          />
        </Row>
      </Card>

      <SectionLabel
        title={t('settings.quality.page.afterDownloadTitle', { defaultValue: 'After a download' })}
        hint={t('settings.quality.page.afterDownloadHint', { defaultValue: 'What SoulSync keeps' })}
      />
      <Card>
        <Row
          label={t('settings.quality.page.downsampleLabel', {
            defaultValue: 'Downsample Hi-Res FLAC to CD quality (16-bit / 44.1kHz)',
          })}
          htmlFor="downsample-hires"
          help={t('settings.quality.page.downsampleHelp', {
            defaultValue:
              'A 24-bit or high sample-rate FLAC is converted, and the hi-res original replaced.',
          })}
          more={t('settings.quality.page.downsampleMore', {
            defaultValue:
              'Its acquired quality is remembered for upgrade decisions, which prevents a download and downsample loop. Needs ffmpeg.',
          })}
        >
          <Switch
            id="downsample-hires"
            checked={extras.downsample}
            onChange={(event) => editExtras({ downsample: event.target.checked })}
          />
        </Row>
        <Row
          label={t('settings.quality.page.lossyCopyLabel', {
            defaultValue: 'Create lossy copy of downloaded FLAC files',
          })}
          htmlFor="lossy-copy-enabled"
          help={t('settings.quality.page.lossyCopyHelp', {
            defaultValue: 'A second, smaller file beside each FLAC.',
          })}
          more={t('settings.quality.page.lossyCopyMore', {
            defaultValue:
              'After a lossless download, a lossy copy at the codec and bitrate below is made in the same folder. While the source is kept, it stays the canonical quality and the copy is a companion version. Needs ffmpeg.',
          })}
        >
          <Switch
            id="lossy-copy-enabled"
            checked={extras.lossyEnabled}
            onChange={(event) => editExtras({ lossyEnabled: event.target.checked })}
          />
        </Row>
        <div id="lossy-copy-options" hidden={!extras.lossyEnabled}>
          <Row
            sub
            label={t('settings.quality.page.codecLabel', { defaultValue: 'Codec' })}
            htmlFor="lossy-copy-codec"
          >
            <Segmented
              id="lossy-copy-codec"
              label={t('settings.quality.page.codecLabel', { defaultValue: 'Codec' })}
              value={extras.lossyCodec}
              options={[
                { value: 'mp3', label: 'MP3' },
                { value: 'opus', label: 'Opus' },
                { value: 'aac', label: 'AAC (M4A)' },
              ]}
              onChange={(value) =>
                editExtras({
                  lossyCodec: value,
                  lossyBitrate: lossyBitrateFor(value, extras.lossyBitrate),
                })
              }
            />
          </Row>
          <Row
            sub
            label={t('settings.quality.page.bitrateLabel', { defaultValue: 'Bitrate' })}
            htmlFor="lossy-copy-bitrate"
            help={
              extras.lossyCodec === 'opus'
                ? t('settings.quality.page.opusMaxBitrateHelp', {
                    defaultValue: 'Opus tops out at 256 kbps.',
                  })
                : undefined
            }
          >
            <Segmented
              id="lossy-copy-bitrate"
              label={t('settings.quality.page.bitrateLabel', { defaultValue: 'Bitrate' })}
              value={extras.lossyBitrate}
              options={[
                { value: '320', label: '320 kbps', disabled: extras.lossyCodec === 'opus' },
                { value: '256', label: '256 kbps' },
                { value: '192', label: '192 kbps' },
                { value: '128', label: '128 kbps' },
              ]}
              onChange={(value) => editExtras({ lossyBitrate: value })}
            />
          </Row>
          <Row
            sub
            label={
              <>
                {t('settings.quality.page.lossyOnlyLabel', {
                  defaultValue: 'Keep lossy output only ',
                })}
                <Tag danger>
                  {t('settings.quality.page.lossyOnlyTag', {
                    defaultValue: 'deletes the original',
                  })}
                </Tag>
              </>
            }
            htmlFor="lossy-copy-delete-original"
            help={t('settings.quality.page.lossyOnlyHelp', {
              defaultValue:
                'After conversion the original is removed for good, once the copy is written and reads as audio: the lossless file, and with Also convert lossy downloads on, any lossy file it converts too (AAC, Opus, Vorbis, or MP3 when the copy is another format).',
            })}
            more={t('settings.quality.page.lossyOnlyMore', {
              defaultValue:
                'Its acquired quality stays recorded, so keeping only the lossy file is not shown as a new upgrade.',
            })}
          >
            <Switch
              id="lossy-copy-delete-original"
              checked={extras.lossyDeleteOriginal}
              onChange={(event) => editExtras({ lossyDeleteOriginal: event.target.checked })}
            />
          </Row>
          <Row
            sub
            label={t('settings.quality.page.fromLossyLabel', {
              defaultValue: 'Also convert lossy downloads',
            })}
            htmlFor="lossy-copy-from-lossy"
            help={t('settings.quality.page.fromLossyHelp', {
              defaultValue:
                'An AAC, Opus or Vorbis download is converted to the format above too, at no more than its own bitrate, and judged by what it becomes: an AAC 320 passes an MP3-320-only list.',
            })}
            more={t('settings.quality.page.fromLossyMore', {
              defaultValue:
                "Off by default: converting one lossy format into another loses a little more each time. A converted file is never counted as better than the file it came from, so it doesn't stop a real upgrade. A file already in the format above is left as it is.",
            })}
          >
            <Switch
              id="lossy-copy-from-lossy"
              checked={extras.lossyFromLossy}
              onChange={(event) => editExtras({ lossyFromLossy: event.target.checked })}
            />
          </Row>
        </div>
        <p className={s.cardFoot}>
          <strong>
            {t('settings.quality.page.footHeading', {
              defaultValue: 'One profile, two decisions:',
            })}
          </strong>
          {t('settings.quality.page.footBody', {
            defaultValue:
              ' the quality list says what SoulSync acquires; these say what it keeps. A kept lossless and lossy pair is one track with two file versions, not two duplicate tracks.',
          })}
        </p>
        <More
          label={t('settings.quality.page.checksLabel', { defaultValue: 'Checks and imports' })}
          count={6}
          names={t('settings.quality.page.checksNames', {
            defaultValue:
              'AcoustID-verified only, longer and unconfirmed, ffmpeg check, damaged files, replace on import, album releases',
          })}
        >
          <Row
            id="acoustid-require-verified-group"
            label={t('settings.quality.page.acoustidOnlyLabel', {
              defaultValue: 'Only allow AcoustID-verified tracks for imports and downloads',
            })}
            htmlFor="acoustid-require-verified"
            help={t('settings.quality.page.acoustidOnlyHelp', {
              defaultValue: 'A track AcoustID cannot confirm is quarantined instead of let in.',
            })}
            more={
              <>
                {t('settings.quality.page.acoustidMore1', { defaultValue: 'Applies to both ' })}
                <strong>
                  {t('settings.quality.page.acoustidMoreImports', { defaultValue: 'imports' })}
                </strong>
                {t('settings.quality.page.acoustidMore2', { defaultValue: ' and ' })}
                <strong>
                  {t('settings.quality.page.acoustidMoreDownloads', { defaultValue: 'downloads' })}
                </strong>
                {t('settings.quality.page.acoustidMore3', {
                  defaultValue: '. When on, a track AcoustID runs but ',
                })}
                <em>
                  {t('settings.quality.page.acoustidMoreCannot', {
                    defaultValue: 'cannot confirm',
                  })}
                </em>
                {t('settings.quality.page.acoustidMore4', {
                  defaultValue:
                    ' (no fingerprint match, metadata in another script: the "unverified" case) is quarantined. Downloads then try the next candidate; imports just quarantine. Only a clean AcoustID pass is kept. ',
                })}
                <strong>
                  {t('settings.quality.page.acoustidMoreCare', { defaultValue: 'Use with care.' })}
                </strong>
                {t('settings.quality.page.acoustidMore5', {
                  defaultValue:
                    ' "Could not confirm" is common for perfectly good tracks: anything not in its fingerprint database, such as new or obscure releases, classical, remixes, live cuts, remasters and non-Latin titles. With this on, all of those are quarantined, so expect to approve many by hand. Nothing is lost (quarantined files can be approved). Leave it ',
                })}
                <strong>
                  {t('settings.quality.page.acoustidMoreOff', { defaultValue: 'off' })}
                </strong>
                {t('settings.quality.page.acoustidMore6', {
                  defaultValue:
                    ' to keep the safer default: unconfirmed tracks import with the "unverified" badge. A track AcoustID could not be asked about (a rate limit, an outage) waits in quarantine. When its song comes up again in the wishlist, the same file is checked again, so nothing is downloaded twice. Needs AcoustID switched on.',
                })}
              </>
            }
          >
            <Switch
              id="acoustid-require-verified"
              checked={extras.acoustidRequired}
              onChange={(event) => editExtras({ acoustidRequired: event.target.checked })}
            />
          </Row>
          {!extras.acoustidRequired && (
            <Row
              sub
              label={t('settings.quality.page.rejectLongerLabel', {
                defaultValue: "Try the next copy when a longer file can't be confirmed",
              })}
              htmlFor="acoustid-reject-longer-unconfirmed"
              help={t('settings.quality.page.rejectLongerHelp', {
                defaultValue:
                  "A file that runs longer than expected and that AcoustID can't confirm is quarantined, and the next candidate is tried.",
              })}
              more={t('settings.quality.page.rejectLongerMore', {
                defaultValue:
                  "A file may run up to 15 seconds longer than the song, because a longer file is usually another master, not a broken download. But a live take of an album track is longer too, and AcoustID often doesn't know it. Each sign on its own still lets a file in; this only acts when both show up together. A live version you asked for isn't affected, its expected length is the live one. The quarantined file can still be approved, and approving it lets the other copies of that song back in.",
              })}
            >
              <Switch
                id="acoustid-reject-longer-unconfirmed"
                checked={extras.rejectLongerUnconfirmed}
                onChange={(event) => editExtras({ rejectLongerUnconfirmed: event.target.checked })}
              />
            </Row>
          )}
          <Row
            label={t('settings.quality.page.deepVerifyLabel', {
              defaultValue: 'Verify real audio with ffmpeg',
            })}
            htmlFor="audio-completeness-check"
            help={t('settings.quality.page.deepVerifyHelp', {
              defaultValue:
                'Decodes every download to catch padded 30-second previews, mostly silent files and fake lossless files.',
            })}
            more={
              <>
                {t('settings.quality.page.deepVerifyMore1', {
                  defaultValue:
                    'These are files whose header lies about the length, so the usual checks cannot catch them. It also listens for a lossless file that was made from a low-bitrate MP3 or AAC: those have a hard cut where the music stops, around 16 kHz. Only that clear case is turned away; a file made from a high-bitrate source can sound the same as a soft master and is let through. ',
                })}
                <strong>
                  {t('settings.quality.page.deepVerifyMoreOff', {
                    defaultValue: 'Off by default:',
                  })}
                </strong>
                {t('settings.quality.page.deepVerifyMore2', {
                  defaultValue:
                    ' it fully decodes each file, the most CPU-heavy step after a download. Most sources (HiFi, Qobuz) already catch previews, so only turn this on if padded, silent or fake lossless files slip through. Applies to every download source.',
                })}
              </>
            }
          >
            <Switch
              id="audio-completeness-check"
              checked={extras.deepVerify}
              onChange={(event) => editExtras({ deepVerify: event.target.checked })}
            />
          </Row>
          {extras.deepVerify && (
            <Row
              sub
              label={t('settings.quality.page.losslessVerifyLabel', {
                defaultValue: 'Also check lossless files are really lossless',
              })}
              htmlFor="lossless-transcode-check"
              help={t('settings.quality.page.losslessVerifyHelp', {
                defaultValue:
                  'Turns away a FLAC made from a low-bitrate MP3 or AAC. Off keeps the checks for previews and silence.',
              })}
              more={t('settings.quality.page.losslessVerifyMore', {
                defaultValue:
                  'Three parts of each song are measured, and a file is only turned away when every part shows the cut an MP3 encoder makes. A file from Tidal, Qobuz, Deezer or Amazon is never turned away for this: it is the release as the label delivered it, and the next candidate is often an MP3. It is kept and the doubt is written to the log.',
              })}
            >
              <Switch
                id="lossless-transcode-check"
                checked={extras.losslessVerify}
                onChange={(event) => editExtras({ losslessVerify: event.target.checked })}
              />
            </Row>
          )}
          <Row
            label={
              <>
                {t('settings.quality.page.damageCheckLabel', {
                  defaultValue: 'Check every download for damage ',
                })}
                <Tag>
                  {t('settings.quality.page.damageCheckTag', {
                    defaultValue: 'applies to every profile',
                  })}
                </Tag>
              </>
            }
            htmlFor="verify-decode"
            help={t('settings.quality.page.damageCheckHelp', {
              defaultValue:
                'Reads each download from start to end. A damaged one is quarantined and the next candidate is tried.',
            })}
            more={
              <>
                {t('settings.quality.page.damageMore1', {
                  defaultValue:
                    'A download that broke off or got scrambled can still have the right size and length on paper. This reads the sound itself, in every format, and adds about a second to a song. Only files with sound missing are turned away: one with a small fault that still plays in full is kept. ',
                })}
                <strong>
                  {t('settings.quality.page.damageMoreOn', { defaultValue: 'On by default.' })}
                </strong>
                {t('settings.quality.page.damageMore2', {
                  defaultValue:
                    " If the check itself can't run, the file is let in. Files you import yourself are not checked.",
                })}
              </>
            }
          >
            <Switch
              id="verify-decode"
              checked={state.settings.post_processing?.verify_decode !== false}
              onChange={(event) =>
                store.set('post_processing', 'verify_decode', event.target.checked)
              }
            />
          </Row>
          <Row
            label={t('settings.quality.page.replaceLowerLabel', {
              defaultValue: 'Replace lower quality files on import',
            })}
            htmlFor="import-replace-lower-quality"
            help={t('settings.quality.page.replaceLowerHelp', {
              defaultValue: 'An import of a track you have at a lower quality replaces it.',
            })}
            more={t('settings.quality.page.replaceLowerMore', {
              defaultValue:
                'When importing from Staging, a track already in your library at a lower quality (an MP3) is replaced with the better version (a FLAC). Off: the library copy is kept and the import file skipped. Imported files are always checked against this profile\'s list; there is no separate switch for that, since an empty list (or off-list quality accepted) already means "accept anything".',
            })}
          >
            <Switch
              id="import-replace-lower-quality"
              checked={extras.replaceLower}
              onChange={(event) => editExtras({ replaceLower: event.target.checked })}
            />
          </Row>
          <Row
            label={t('settings.quality.page.albumReleasesLabel', {
              defaultValue: 'Import from album releases',
            })}
            htmlFor="quality-release-import-mode"
            field
            help={t('settings.quality.page.albumReleasesHelp', {
              defaultValue:
                'When a Usenet or torrent download of a requested track is a whole album.',
            })}
            more={
              <>
                <strong>
                  {t('settings.quality.page.albumReleasesOnlyOption', {
                    defaultValue: 'Requested tracks only',
                  })}
                </strong>
                {t('settings.quality.page.albumReleasesMore1', {
                  defaultValue: ' imports just the track you asked for. ',
                })}
                <strong>
                  {t('settings.quality.page.albumReleasesAlbumOption', {
                    defaultValue: "Also the album's other tracks",
                  })}
                </strong>
                {t('settings.quality.page.albumReleasesMore2', {
                  defaultValue:
                    ' then imports every other track of that album found in the release and not in your library yet. Each goes through the normal import pipeline with this quality profile: a track that fails a check is quarantined on its own, and the ones that pass are imported.',
                })}
              </>
            }
          >
            <Select
              id="quality-release-import-mode"
              value={ladder.releaseImportMode}
              onChange={(event) => {
                const value = event.target.value;
                editLadder((l) => ({
                  ...l,
                  releaseImportMode: value === 'album_tracks' ? 'album_tracks' : 'requested_tracks',
                }));
              }}
              options={[
                {
                  value: 'requested_tracks',
                  label: t('settings.quality.page.optRequestedOnly', {
                    defaultValue: 'Requested tracks only (default)',
                  }),
                },
                {
                  value: 'album_tracks',
                  label: t('settings.quality.page.optAlbumTracks', {
                    defaultValue: "Also the album's other tracks that pass",
                  }),
                },
              ]}
            />
          </Row>
        </More>
      </Card>
    </div>
  );
}

const ordinal = (n: number) => {
  switch (n) {
    case 1:
      return i18nT('settings.quality.page.ordinalFirst', { defaultValue: 'first' });
    case 2:
      return i18nT('settings.quality.page.ordinalSecond', { defaultValue: 'second' });
    case 3:
      return i18nT('settings.quality.page.ordinalThird', { defaultValue: 'third' });
    case 4:
      return i18nT('settings.quality.page.ordinalFourth', { defaultValue: 'fourth' });
    case 5:
      return i18nT('settings.quality.page.ordinalFifth', { defaultValue: 'fifth' });
    case 6:
      return i18nT('settings.quality.page.ordinalSixth', { defaultValue: 'sixth' });
    case 7:
      return i18nT('settings.quality.page.ordinalSeventh', { defaultValue: 'seventh' });
    case 8:
      return i18nT('settings.quality.page.ordinalEighth', { defaultValue: 'eighth' });
    default:
      return i18nT('settings.quality.page.ordinalFallback', {
        n,
        defaultValue: 'number {{n}}',
      });
  }
};

interface AlbumUpgradeAttempt {
  id: number;
  album_title?: string | null;
  artist_name?: string | null;
  outcome: string;
  source?: string | null;
  reason?: string | null;
  created_at?: string;
}

/** what the whole-album upgrades did lately, newest first */
export function AlbumUpgradeActivity() {
  const { t } = useTranslation();
  const [attempts, setAttempts] = useState<AlbumUpgradeAttempt[] | null>(null);
  useEffect(() => {
    let live = true;
    call('/api/quality-profile/album-upgrades?limit=5')
      .then((data) => {
        if (live) setAttempts((data.attempts as AlbumUpgradeAttempt[] | undefined) ?? []);
      })
      .catch(() => {
        if (live) setAttempts([]);
      });
    return () => {
      live = false;
    };
  }, []);
  if (!attempts) return null;
  return (
    <div className={s.cardPad} data-testid="album-upgrade-activity">
      <p className={s.fieldNote}>
        <strong>
          {t('settings.quality.page.recentAlbumUpgrades', {
            defaultValue: 'Recent whole-album upgrades',
          })}
        </strong>
      </p>
      {attempts.length ? (
        attempts.map((a) => {
          const name =
            [a.artist_name, a.album_title].filter(Boolean).join(' - ') ||
            t('settings.quality.page.anAlbum', { defaultValue: 'An album' });
          const reason =
            a.reason ||
            t('settings.quality.page.upgradeOutcomeNoRelease', {
              defaultValue: 'no complete release',
            });
          const what =
            a.outcome === 'upgraded'
              ? a.source
                ? t('settings.quality.page.upgradeOutcomeFrom', {
                    source: a.source,
                    defaultValue: 'upgraded from {{source}}',
                  })
                : t('settings.quality.page.upgradeOutcomeUpgraded', { defaultValue: 'upgraded' })
              : t('settings.quality.page.upgradeOutcomeLeft', {
                  reason,
                  defaultValue: 'left as it is: {{reason}}',
                });
          return (
            <p key={a.id} className={s.fieldNote}>
              {t('settings.quality.page.albumActivityLine', {
                name,
                what,
                defaultValue: '{{name}}, {{what}}',
              })}
            </p>
          );
        })
      ) : (
        <p className={s.fieldNote}>
          {t('settings.quality.page.albumActivityEmpty', {
            defaultValue: 'None yet. Albums are looked at by the hourly reconcile.',
          })}
        </p>
      )}
    </div>
  );
}
