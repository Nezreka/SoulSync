/**
 * Games Watchlist Global & Per-Item Settings Modal.
 *
 * Mirrors Music's WatchlistGlobalSettingsModal & per-artist settings modal:
 *   - mode="global": configure default scan rules for all watches, toggle
 *     "Global Override" (force defaults onto every watch), or reset custom
 *     per-item rules back to defaults.
 *   - mode="item": toggle "Use global defaults" vs fine-tuned per-item scan
 *     rules (Release Types, 1G1R vs All Regions, Consoles Scope, Region Order,
 *     Min IGDB Rating, Keyword Exclusions, IGDB Discovery, Auto-Wishlist, and
 *     Upgrade Policy).
 */

import { Dialog } from '@base-ui/react/dialog';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';

import { DialogFrame } from '@/components/dialog';
import { Button } from '@/components/form/form';
import { Notice } from '@/components/primitives';

import type { GamesWatchGlobalConfig, GamesWatchItem, GamesWatchRuleConfig } from '../-games.types';

import {
  resetGamesWatchlistDefaults,
  saveGamesWatchlistConfig,
  updateGamesWatch,
} from '../-games.api';
import { ConsoleLogo } from './console-logos';
import styles from './watchlist-settings-modal.module.css';

const RELEASE_TYPE_OPTIONS: Array<{
  key: keyof Pick<
    GamesWatchRuleConfig,
    | 'include_retail'
    | 'include_translations'
    | 'include_hacks'
    | 'include_homebrew'
    | 'include_prototypes'
    | 'include_demos'
    | 'include_revisions'
    | 'include_unlicensed'
  >;
  icon: string;
  title: string;
  desc: string;
}> = [
  {
    key: 'include_retail',
    icon: '🎮',
    title: 'Retail Releases',
    desc: 'Standard verified official No-Intro & Redump commercial games',
  },
  {
    key: 'include_translations',
    icon: '🌐',
    title: 'Fan Translations',
    desc: 'Community English-patched Japan-only RPGs and exclusives',
  },
  {
    key: 'include_hacks',
    icon: '🔧',
    title: 'ROM Hacks & Mods',
    desc: 'MSU-1, randomizers, balance patches, and community hacks',
  },
  {
    key: 'include_homebrew',
    icon: '🧪',
    title: 'Homebrew & Indie',
    desc: 'New aftermarket & community-built retro cartridge/disc releases',
  },
  {
    key: 'include_prototypes',
    icon: '🧬',
    title: 'Prototypes & Betas',
    desc: 'Newly dumped unreleased builds, betas, and debug cartridges',
  },
  {
    key: 'include_demos',
    icon: '🎟️',
    title: 'Demos & Kiosks',
    desc: 'Store kiosk discs, promotional samples, and demo cartridges',
  },
  {
    key: 'include_revisions',
    icon: '🔄',
    title: 'Alternate Revisions',
    desc: 'Keep Rev A / Rev 1 / v1.1 variants alongside original dumps',
  },
  {
    key: 'include_unlicensed',
    icon: '🏴',
    title: 'Unlicensed Releases',
    desc: 'Unlicensed commercial releases (e.g. Tengen, Color Dreams)',
  },
];

const SUPPORTED_CONSOLES: Array<{ code: string; label: string }> = [
  { code: 'snes', label: 'SNES' },
  { code: 'nes', label: 'NES' },
  { code: 'n64', label: 'N64' },
  { code: 'gba', label: 'GBA' },
  { code: 'gbc', label: 'GBC' },
  { code: 'gb', label: 'GB' },
  { code: 'nds', label: 'DS' },
  { code: 'gamecube', label: 'GameCube' },
  { code: 'genesis', label: 'Genesis' },
  { code: 'dreamcast', label: 'Dreamcast' },
  { code: 'saturn', label: 'Saturn' },
  { code: 'psx', label: 'PS1' },
  { code: 'ps2', label: 'PS2' },
  { code: 'ps3', label: 'PS3' },
  { code: 'psp', label: 'PSP' },
  { code: 'xbox', label: 'Xbox' },
  { code: 'xbox360', label: 'Xbox 360' },
];

const REGION_PRESETS = [
  { value: '', label: 'Use Games Settings default order' },
  { value: 'USA, World, Europe, Japan', label: 'USA → World → Europe → Japan' },
  { value: 'Europe, World, USA, Japan', label: 'Europe → World → USA → Japan' },
  { value: 'Japan, World, USA, Europe', label: 'Japan → World → USA → Europe' },
  { value: 'USA', label: 'USA only' },
  { value: 'Europe', label: 'Europe only' },
  { value: 'Japan', label: 'Japan only' },
];

export const DEFAULT_GAMES_WATCH_RULE: GamesWatchRuleConfig = {
  include_retail: true,
  include_translations: false,
  include_hacks: false,
  include_homebrew: false,
  include_prototypes: false,
  include_demos: false,
  include_revisions: false,
  include_unlicensed: false,
  edition_preference: 'one_1g1r',
  systems: [],
  region_preference: '',
  min_rating: 0,
  exclude_terms: '',
  scan_igdb_catalog: true,
  auto_wishlist: true,
  upgrade_policy: 'verified_and_chd',
};

export const DEFAULT_GAMES_WATCH_GLOBAL: GamesWatchGlobalConfig = {
  ...DEFAULT_GAMES_WATCH_RULE,
  global_override_enabled: false,
  custom_watch_count: 0,
};

function hasAnyReleaseType(cfg: GamesWatchRuleConfig): boolean {
  return RELEASE_TYPE_OPTIONS.some((o) => cfg[o.key]);
}

function allReleaseTypesOn(cfg: GamesWatchRuleConfig): boolean {
  return RELEASE_TYPE_OPTIONS.every((o) => cfg[o.key]);
}

export function summarizeWatchRule(cfg: GamesWatchRuleConfig): string {
  const types: string[] = [];
  if (cfg.include_retail) types.push('Retail');
  if (cfg.include_translations) types.push('Translations');
  if (cfg.include_hacks) types.push('Hacks');
  if (cfg.include_homebrew) types.push('Homebrew');
  if (cfg.include_prototypes) types.push('Protos');
  if (cfg.include_demos) types.push('Demos');
  if (cfg.include_revisions) types.push('Revisions');
  if (cfg.include_unlicensed) types.push('Unlicensed');

  const parts: string[] = [types.length > 0 ? types.slice(0, 3).join(' + ') : 'Retail'];
  if (types.length > 3) parts[0] += ` +${types.length - 3}`;
  parts.push(cfg.edition_preference === 'all_regions' ? 'All regions' : '1G1R');
  if (cfg.systems.length > 0) {
    parts.push(
      cfg.systems.length <= 3
        ? cfg.systems.map((s) => s.toUpperCase()).join(', ')
        : `${cfg.systems.length} consoles`,
    );
  }
  if (cfg.min_rating > 0) parts.push(`Min ★${cfg.min_rating}`);
  if (!cfg.auto_wishlist) parts.push('Track only');
  return parts.join(' · ');
}

interface GlobalProps {
  mode: 'global';
  globalConfig: GamesWatchGlobalConfig;
  onClose: () => void;
}

interface ItemProps {
  mode: 'item';
  watch: GamesWatchItem;
  globalConfig: GamesWatchGlobalConfig;
  onClose: () => void;
}

export function GamesWatchlistSettingsModal(props: GlobalProps | ItemProps) {
  const queryClient = useQueryClient();
  const isGlobal = props.mode === 'global';
  const itemWatch = props.mode === 'item' ? props.watch : null;

  const [useDefaults, setUseDefaults] = useState<boolean>(() =>
    itemWatch ? !itemWatch.has_custom_config : false,
  );
  const [globalOverride, setGlobalOverride] = useState<boolean>(
    props.globalConfig.global_override_enabled,
  );
  const [rule, setRule] = useState<GamesWatchRuleConfig>(() => {
    if (itemWatch) {
      return {
        ...DEFAULT_GAMES_WATCH_RULE,
        ...props.globalConfig,
        ...itemWatch.config,
        auto_wishlist: itemWatch.config?.auto_wishlist ?? itemWatch.auto_wishlist,
        region_preference: itemWatch.config?.region_preference ?? itemWatch.region_preference ?? '',
        systems:
          itemWatch.config?.systems ??
          (itemWatch.system_code ? [itemWatch.system_code] : props.globalConfig.systems),
      };
    }
    return { ...DEFAULT_GAMES_WATCH_RULE, ...props.globalConfig };
  });

  useEffect(() => {
    setGlobalOverride(props.globalConfig.global_override_enabled);
  }, [props.globalConfig.global_override_enabled]);

  const saveGlobalMut = useMutation({
    mutationFn: () =>
      saveGamesWatchlistConfig({
        ...rule,
        global_override_enabled: globalOverride,
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games', 'watchlist'] });
      window.showToast?.('Games Watchlist global settings saved.', 'success');
      props.onClose();
    },
    onError: (err) => {
      window.showToast?.(
        err instanceof Error ? err.message : 'Could not save Watchlist settings.',
        'error',
      );
    },
  });

  const resetCustomMut = useMutation({
    mutationFn: () => resetGamesWatchlistDefaults(),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['games', 'watchlist'] });
      window.showToast?.(
        `Reset ${res.reset_count} custom watch${res.reset_count === 1 ? '' : 'es'} back to global defaults.`,
        'success',
      );
    },
    onError: () => window.showToast?.('Could not reset custom watches.', 'error'),
  });

  const saveItemMut = useMutation({
    mutationFn: () => {
      if (!itemWatch) throw new Error('Missing watch item');
      if (useDefaults) {
        return updateGamesWatch(itemWatch.id, {
          use_global_defaults: true,
          auto_wishlist: props.globalConfig.auto_wishlist,
        });
      }
      return updateGamesWatch(itemWatch.id, {
        config: rule,
        auto_wishlist: rule.auto_wishlist,
        region_preference: rule.region_preference,
      });
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games', 'watchlist'] });
      window.showToast?.(
        useDefaults
          ? `${itemWatch?.target ?? 'Watch'} reset to global defaults.`
          : `Saved custom scan rules for ${itemWatch?.target ?? 'watch'}.`,
        'success',
      );
      props.onClose();
    },
    onError: (err) => {
      window.showToast?.(
        err instanceof Error ? err.message : 'Could not save watch rules.',
        'error',
      );
    },
  });

  const toggleConsole = (code: string) => {
    setRule((prev) => {
      const exists = prev.systems.includes(code);
      return {
        ...prev,
        systems: exists ? prev.systems.filter((s) => s !== code) : [...prev.systems, code],
      };
    });
  };

  const toggleAllTypes = (checked: boolean) => {
    setRule((prev) => ({
      ...prev,
      include_retail: checked,
      include_translations: checked,
      include_hacks: checked,
      include_homebrew: checked,
      include_prototypes: checked,
      include_demos: checked,
      include_revisions: checked,
      include_unlicensed: checked,
    }));
  };

  const canSave = isGlobal || !useDefaults ? hasAnyReleaseType(rule) : true;
  const busy = saveGlobalMut.isPending || saveItemMut.isPending || resetCustomMut.isPending;
  const fieldsDisabled = !isGlobal && useDefaults;

  return (
    <DialogFrame open onOpenChange={(open) => !open && props.onClose()} className={styles.popup}>
      <div className={styles.header}>
        <div className={styles.headMain}>
          <Dialog.Title className={styles.title}>
            {isGlobal ? 'Games Watchlist Settings' : `Scan Rules · ${itemWatch?.target ?? ''}`}
          </Dialog.Title>
          <p className={styles.subtitle}>
            {isGlobal
              ? 'Default scan rules for collecting missing games from watched studios, series, scene & DAT rules.'
              : `Fine-tune what SoulSync collects for this ${itemWatch?.kind ?? 'watch'}, or inherit your global defaults.`}
          </p>
        </div>
        <Dialog.Close className={styles.closeBtn} aria-label="Close">
          ×
        </Dialog.Close>
      </div>

      <div className={styles.body}>
        {isGlobal ? (
          <label className={styles.bannerRow}>
            <div className={styles.bannerText}>
              <strong>Override per-item watch rules globally</strong>
              <span className={styles.bannerSub}>
                When enabled, every watched developer, publisher, series & DAT uses these rules and
                ignores per-item overrides.
              </span>
            </div>
            <input
              type="checkbox"
              checked={globalOverride}
              onChange={(e) => setGlobalOverride(e.target.checked)}
            />
          </label>
        ) : (
          <>
            {props.globalConfig.global_override_enabled ? (
              <Notice tone="warning">
                Global Override is currently turned on in Watchlist Settings — per-item rules are
                saved, but global defaults will apply until Global Override is turned off.
              </Notice>
            ) : null}
            <label className={styles.bannerRow}>
              <div className={styles.bannerText}>
                <strong>Use global Watchlist defaults</strong>
                <span className={styles.bannerSub}>
                  Current defaults: {summarizeWatchRule(props.globalConfig)}
                </span>
              </div>
              <input
                type="checkbox"
                checked={useDefaults}
                onChange={(e) => setUseDefaults(e.target.checked)}
              />
            </label>
          </>
        )}

        <div className={fieldsDisabled ? styles.disabledBlock : undefined}>
          {/* ── Release Types ───────────────────────────────────────── */}
          <div className={styles.section}>
            <div className={styles.sectionHead}>
              <span className={styles.sectionLabel}>What to collect (release types)</span>
              <label className={styles.toggleAllLabel}>
                <input
                  type="checkbox"
                  checked={allReleaseTypesOn(rule)}
                  onChange={(e) => toggleAllTypes(e.target.checked)}
                />
                Include everything
              </label>
            </div>
            <div className={styles.optionGrid}>
              {RELEASE_TYPE_OPTIONS.map((opt) => {
                const checked = rule[opt.key];
                return (
                  <label
                    key={opt.key}
                    className={`${styles.optionCard} ${checked ? styles.optionCardChecked : ''}`}
                  >
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={(e) =>
                        setRule((prev) => ({ ...prev, [opt.key]: e.target.checked }))
                      }
                    />
                    <span className={styles.optionIcon} aria-hidden="true">
                      {opt.icon}
                    </span>
                    <span className={styles.optionBody}>
                      <span className={styles.optionTitle}>{opt.title}</span>
                      <span className={styles.optionDesc}>{opt.desc}</span>
                    </span>
                  </label>
                );
              })}
            </div>
            {!hasAnyReleaseType(rule) ? (
              <Notice tone="danger">Select at least one release type before saving.</Notice>
            ) : null}
          </div>

          {/* ── Edition Preference ──────────────────────────────────── */}
          <div className={styles.section} style={{ marginTop: 18 }}>
            <span className={styles.sectionLabel}>Edition deduplication</span>
            <div className={styles.pillStrip} role="group" aria-label="Edition preference">
              <button
                type="button"
                className={styles.pill}
                aria-pressed={rule.edition_preference === 'one_1g1r'}
                onClick={() => setRule((prev) => ({ ...prev, edition_preference: 'one_1g1r' }))}
              >
                One per game · 1G1R (Recommended)
              </button>
              <button
                type="button"
                className={styles.pill}
                aria-pressed={rule.edition_preference === 'all_regions'}
                onClick={() => setRule((prev) => ({ ...prev, edition_preference: 'all_regions' }))}
              >
                All regional editions
              </button>
            </div>
          </div>

          {/* ── Consoles Scope ──────────────────────────────────────── */}
          <div className={styles.section} style={{ marginTop: 18 }}>
            <div className={styles.sectionHead}>
              <span className={styles.sectionLabel}>
                Consoles scope (
                {rule.systems.length === 0 ? 'All consoles' : `${rule.systems.length} selected`})
              </span>
              {rule.systems.length > 0 ? (
                <button
                  type="button"
                  className={styles.pill}
                  onClick={() => setRule((prev) => ({ ...prev, systems: [] }))}
                >
                  Reset to all consoles
                </button>
              ) : null}
            </div>
            <div className={styles.pillStrip} role="group" aria-label="Consoles scope">
              {SUPPORTED_CONSOLES.map((c) => {
                const active = rule.systems.includes(c.code);
                return (
                  <button
                    key={c.code}
                    type="button"
                    className={styles.pill}
                    aria-pressed={active}
                    onClick={() => toggleConsole(c.code)}
                  >
                    <ConsoleLogo code={c.code} size={14} />
                    {c.label}
                  </button>
                );
              })}
            </div>
          </div>

          {/* ── Region, Rating, Upgrade & Keyword Exclusions ────────── */}
          <div className={styles.formGrid} style={{ marginTop: 18 }}>
            <label className={styles.field}>
              <span className={styles.fieldLabel}>Region preference</span>
              <select
                className={styles.select}
                value={rule.region_preference}
                onChange={(e) =>
                  setRule((prev) => ({ ...prev, region_preference: e.target.value }))
                }
              >
                {REGION_PRESETS.map((opt) => (
                  <option key={opt.value || 'default'} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </label>

            <label className={styles.field}>
              <span className={styles.fieldLabel}>Minimum IGDB rating</span>
              <select
                className={styles.select}
                value={String(rule.min_rating)}
                onChange={(e) =>
                  setRule((prev) => ({ ...prev, min_rating: Number(e.target.value) || 0 }))
                }
              >
                <option value="0">Any rating (collect everything)</option>
                <option value="60">60+ (Decent & better)</option>
                <option value="70">70+ (Good & better)</option>
                <option value="75">75+ (Great titles)</option>
                <option value="80">80+ (Classics only)</option>
                <option value="85">85+ (All-time essentials)</option>
              </select>
            </label>

            <label className={styles.field}>
              <span className={styles.fieldLabel}>Upgrade policy</span>
              <select
                className={styles.select}
                value={rule.upgrade_policy}
                onChange={(e) =>
                  setRule((prev) => ({
                    ...prev,
                    upgrade_policy: e.target.value as GamesWatchRuleConfig['upgrade_policy'],
                  }))
                }
              >
                <option value="verified_and_chd">Verified DAT dump + CHD</option>
                <option value="verified_only">Verified DAT dump only</option>
                <option value="none">Do not upgrade existing copies</option>
              </select>
            </label>

            <label className={styles.field}>
              <span className={styles.fieldLabel}>Exclude keywords (comma-separated)</span>
              <input
                type="text"
                className={styles.input}
                value={rule.exclude_terms}
                onChange={(e) => setRule((prev) => ({ ...prev, exclude_terms: e.target.value }))}
                placeholder="e.g. Demo, Kiosk, Sports, Compilation"
              />
            </label>
          </div>

          {/* ── Behavior Switches ───────────────────────────────────── */}
          <div className={styles.section} style={{ marginTop: 18 }}>
            <label className={styles.switchRow}>
              <span className={styles.switchLabel}>
                <span>Auto-add missing matches to Games Wishlist</span>
                <span className={styles.fieldHint}>
                  Turn off to track matches without automatically queuing them for download.
                </span>
              </span>
              <input
                type="checkbox"
                checked={rule.auto_wishlist}
                onChange={(e) => setRule((prev) => ({ ...prev, auto_wishlist: e.target.checked }))}
              />
            </label>

            <label className={styles.switchRow}>
              <span className={styles.switchLabel}>
                <span>Discover studio back-catalog from IGDB</span>
                <span className={styles.fieldHint}>
                  For watched developers & publishers, also pull missing retro titles from IGDB even
                  before local DAT enrichment finishes.
                </span>
              </span>
              <input
                type="checkbox"
                checked={rule.scan_igdb_catalog}
                onChange={(e) =>
                  setRule((prev) => ({ ...prev, scan_igdb_catalog: e.target.checked }))
                }
              />
            </label>
          </div>
        </div>
      </div>

      <div className={styles.footer}>
        {isGlobal && props.globalConfig.custom_watch_count > 0 ? (
          <div className={styles.footerLeft}>
            <Button
              variant="ghost"
              disabled={busy}
              onClick={() => {
                void (async () => {
                  const ok = await window.showConfirmDialog?.({
                    title: 'Reset custom watch rules',
                    message: `Reset ${props.globalConfig.custom_watch_count} watch${props.globalConfig.custom_watch_count === 1 ? '' : 'es'} with custom rules back to global defaults?`,
                    confirmText: 'Reset all',
                    destructive: true,
                  });
                  if (ok === false) return;
                  resetCustomMut.mutate();
                })();
              }}
            >
              Reset {props.globalConfig.custom_watch_count} custom watch
              {props.globalConfig.custom_watch_count === 1 ? '' : 'es'}
            </Button>
          </div>
        ) : null}

        <Button variant="ghost" onClick={props.onClose}>
          Cancel
        </Button>
        <Button
          variant="primary"
          disabled={!canSave || busy}
          onClick={() => (isGlobal ? saveGlobalMut.mutate() : saveItemMut.mutate())}
        >
          {busy ? 'Saving…' : 'Save rules'}
        </Button>
      </div>
    </DialogFrame>
  );
}
