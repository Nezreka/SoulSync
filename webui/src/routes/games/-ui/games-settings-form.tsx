/**
 * The games settings form: IGDB + ScreenScraper credentials and the
 * three folders. One component, two homes — the finish-setup screen
 * and the Games settings page — so the fields can never drift apart.
 *
 * Credentials are write-only: the server never returns a value, only a
 * configured boolean, so the inputs start empty and only a field the
 * user actually typed into is sent — VERBATIM, never trimmed, because
 * whitespace can be part of a password. A configured field also offers
 * a Clear action, which is how a stored value is removed (the save
 * sends "" for it). Folders are readable, so they start from the saved
 * values and are always sent.
 */

import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import type { GamesSettingsBody, GamesSetup } from '../-games.types';

import { saveGamesSettings } from '../-games.api';
import styles from './games.module.css';

function CredentialField({
  label,
  configured,
  help,
  value,
  onChange,
  cleared = false,
  onClear,
  secret = true,
}: {
  label: string;
  configured: boolean;
  help?: string;
  value: string;
  onChange: (value: string) => void;
  /** the user asked to remove the saved value; the next save sends "" */
  cleared?: boolean;
  onClear?: () => void;
  secret?: boolean;
}) {
  return (
    <label className={styles.field}>
      <span className={styles.fieldLabel}>
        {label}{' '}
        {cleared ? (
          <span className={styles.configuredTag}>Will be cleared on save</span>
        ) : configured ? (
          <span className={styles.configuredTag}>Configured</span>
        ) : null}
      </span>
      <input
        className={styles.fieldInput}
        type={secret ? 'password' : 'text'}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder={configured ? 'Leave blank to keep the saved value' : ''}
        autoComplete="off"
      />
      {configured && !cleared && onClear ? (
        <span>
          <button
            className={styles.buttonPlain}
            type="button"
            onClick={onClear}
            aria-label={`Clear saved ${label}`}
          >
            Clear
          </button>
        </span>
      ) : null}
      {help ? <span className={styles.fieldHelp}>{help}</span> : null}
    </label>
  );
}

function FolderField({
  label,
  help,
  value,
  onChange,
}: {
  label: string;
  help?: string;
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <label className={styles.field}>
      <span className={styles.fieldLabel}>{label}</span>
      <input
        className={styles.fieldInput}
        type="text"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder="/path/on/the/server"
        autoComplete="off"
      />
      {help ? <span className={styles.fieldHelp}>{help}</span> : null}
    </label>
  );
}

type CredentialFieldKey =
  | 'igdb_client_id'
  | 'igdb_client_secret'
  | 'screenscraper_user'
  | 'screenscraper_password'
  | 'screenscraper_dev_id'
  | 'screenscraper_dev_password'
  | 'turn_credential'
  | 'turn_secret';

export function GamesSettingsForm({ setup }: { setup: GamesSetup }) {
  const queryClient = useQueryClient();
  const [igdbId, setIgdbId] = useState('');
  const [igdbSecret, setIgdbSecret] = useState('');
  const [ssUser, setSsUser] = useState('');
  const [ssPassword, setSsPassword] = useState('');
  const [ssDevId, setSsDevId] = useState('');
  const [ssDevPassword, setSsDevPassword] = useState('');
  const [libraryFolder, setLibraryFolder] = useState(setup.folders.library_folder ?? '');
  const [biosFolder, setBiosFolder] = useState(setup.folders.bios_folder ?? '');
  const [datFolder, setDatFolder] = useState(setup.folders.dat_folder ?? '');
  const acq = setup.acquisition;
  const [regionOrder, setRegionOrder] = useState(
    acq?.region_preference_order ?? 'USA,World,Europe,Japan',
  );
  const [orgTemplate, setOrgTemplate] = useState(acq?.organization_template ?? '$system/$rom');
  const [discFormat, setDiscFormat] = useState(acq?.disc_format_preference ?? 'chd');
  const [seedRatio, setSeedRatio] = useState(String(acq?.seed_ratio_goal ?? 0));
  const [seedHours, setSeedHours] = useState(String(acq?.seed_time_goal_hours ?? 0));
  const [seedRemoveData, setSeedRemoveData] = useState(acq?.seed_remove_data ?? true);
  const [autoClearSets, setAutoClearSets] = useState(acq?.auto_clear_extracted_sets ?? true);
  const play = setup.play;
  const [coresFolder, setCoresFolder] = useState(play?.cores_folder ?? '');
  const [savesFolder, setSavesFolder] = useState(play?.saves_folder ?? '');
  const [maxSessions, setMaxSessions] = useState(String(play?.max_concurrent_sessions ?? 2));
  const [defaultRunAhead, setDefaultRunAhead] = useState(play?.default_run_ahead_tier1 ?? true);
  const [turnUrl, setTurnUrl] = useState(play?.turn_url ?? '');
  const [turnUser, setTurnUser] = useState(play?.turn_username ?? '');
  const [turnCred, setTurnCred] = useState('');
  const [turnSecret, setTurnSecret] = useState('');
  // credential fields the user marked for removal; the save sends ""
  const [cleared, setCleared] = useState<ReadonlySet<CredentialFieldKey>>(new Set());

  const markCleared = (field: CredentialFieldKey) => setCleared((prev) => new Set(prev).add(field));
  // typing a replacement value cancels a pending clear of that field
  const typeInto =
    (setter: (value: string) => void, field: CredentialFieldKey) => (value: string) => {
      setter(value);
      if (value) {
        setCleared((prev) => {
          if (!prev.has(field)) return prev;
          const next = new Set(prev);
          next.delete(field);
          return next;
        });
      }
    };

  const save = useMutation({
    mutationFn: (body: GamesSettingsBody) => saveGamesSettings(body),
    onSuccess: (next) => {
      queryClient.setQueryData(['games', 'setup'], next);
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      setIgdbId('');
      setIgdbSecret('');
      setSsUser('');
      setSsPassword('');
      setSsDevId('');
      setSsDevPassword('');
      setTurnCred('');
      setTurnSecret('');
      setCleared(new Set());
      window.showToast?.(
        next.ready ? 'Games settings saved. Setup is complete.' : 'Games settings saved.',
        'success',
      );
    },
    onError: () => {
      window.showToast?.('Could not save the games settings.', 'error');
    },
  });

  const submit = () => {
    const body: GamesSettingsBody = {
      library_folder: libraryFolder,
      bios_folder: biosFolder,
      dat_folder: datFolder,
      region_preference_order: regionOrder,
      organization_template: orgTemplate,
      disc_format_preference: discFormat,
      seed_ratio_goal: Number(seedRatio) || 0,
      seed_time_goal_hours: Number(seedHours) || 0,
      seed_remove_data: seedRemoveData,
      auto_clear_extracted_sets: autoClearSets,
      cores_folder: coresFolder,
      saves_folder: savesFolder,
      max_concurrent_sessions: Number(maxSessions) || 2,
      default_run_ahead_tier1: defaultRunAhead,
      turn_url: turnUrl,
      turn_username: turnUser,
    };
    // Only the credentials the user typed into ride along, exactly as
    // typed — never trimmed (whitespace can be part of a password).
    // An omitted credential is left exactly as stored, unless it was
    // marked for clearing, in which case "" removes it server-side.
    const credential = (field: CredentialFieldKey, value: string) => {
      if (value !== '') body[field] = value;
      else if (cleared.has(field)) body[field] = '';
    };
    credential('igdb_client_id', igdbId);
    credential('igdb_client_secret', igdbSecret);
    credential('screenscraper_user', ssUser);
    credential('screenscraper_password', ssPassword);
    credential('screenscraper_dev_id', ssDevId);
    credential('screenscraper_dev_password', ssDevPassword);
    credential('turn_credential', turnCred);
    credential('turn_secret', turnSecret);
    save.mutate(body);
  };

  return (
    <form
      className={styles.form}
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <section className={styles.fieldGroup}>
        <h3 className={styles.fieldGroupTitle}>IGDB — game metadata</h3>
        <p className={styles.fieldGroupSub}>
          A free Twitch developer app supplies these. IGDB is where titles, summaries, player counts
          and genres come from.
        </p>
        <CredentialField
          label="Client ID"
          configured={setup.credentials.igdb_client_id}
          value={igdbId}
          onChange={typeInto(setIgdbId, 'igdb_client_id')}
          cleared={cleared.has('igdb_client_id')}
          onClear={() => markCleared('igdb_client_id')}
          secret={false}
        />
        <CredentialField
          label="Client secret"
          configured={setup.credentials.igdb_client_secret}
          value={igdbSecret}
          onChange={typeInto(setIgdbSecret, 'igdb_client_secret')}
          cleared={cleared.has('igdb_client_secret')}
          onClear={() => markCleared('igdb_client_secret')}
        />
      </section>

      <section className={styles.fieldGroup}>
        <h3 className={styles.fieldGroupTitle}>ScreenScraper — box art</h3>
        <p className={styles.fieldGroupSub}>
          A free ScreenScraper account supplies box art and screenshots. The developer fields are
          optional; without them the shared anonymous quota applies.
        </p>
        <CredentialField
          label="Username"
          configured={setup.credentials.screenscraper_user}
          value={ssUser}
          onChange={typeInto(setSsUser, 'screenscraper_user')}
          cleared={cleared.has('screenscraper_user')}
          onClear={() => markCleared('screenscraper_user')}
          secret={false}
        />
        <CredentialField
          label="Password"
          configured={setup.credentials.screenscraper_password}
          value={ssPassword}
          onChange={typeInto(setSsPassword, 'screenscraper_password')}
          cleared={cleared.has('screenscraper_password')}
          onClear={() => markCleared('screenscraper_password')}
        />
        <CredentialField
          label="Developer ID (optional)"
          configured={setup.credentials.screenscraper_dev_id}
          value={ssDevId}
          onChange={typeInto(setSsDevId, 'screenscraper_dev_id')}
          cleared={cleared.has('screenscraper_dev_id')}
          onClear={() => markCleared('screenscraper_dev_id')}
          secret={false}
        />
        <CredentialField
          label="Developer password (optional)"
          configured={setup.credentials.screenscraper_dev_password}
          value={ssDevPassword}
          onChange={typeInto(setSsDevPassword, 'screenscraper_dev_password')}
          cleared={cleared.has('screenscraper_dev_password')}
          onClear={() => markCleared('screenscraper_dev_password')}
        />
      </section>

      <section className={styles.fieldGroup}>
        <h3 className={styles.fieldGroupTitle}>Folders</h3>
        <FolderField
          label="Games library folder"
          help="Where verified roms are filed, one subfolder per system. Imports scan a folder you point them at and file matches here."
          value={libraryFolder}
          onChange={setLibraryFolder}
        />
        <FolderField
          label="BIOS root folder"
          help="Your own BIOS dumps, one subfolder per system (BIOS/PSX, BIOS/PS2, …). SoulSync only checks them by hash — it never downloads BIOS files."
          value={biosFolder}
          onChange={setBiosFolder}
        />
        <FolderField
          label="DAT folder (optional)"
          help="Extra No-Intro / Redump DAT files. Leave blank to use the catalogs that ship with SoulSync."
          value={datFolder}
          onChange={setDatFolder}
        />
      </section>

      <section className={styles.fieldGroup}>
        <h3 className={styles.fieldGroupTitle}>Acquisition & organization</h3>
        <p className={styles.fieldGroupSub}>
          Wishlist downloads search Prowlarr (torrent/usenet) and Soulseek, hash-verify every file
          against the DAT, and file verified copies using the template below.
        </p>
        <label className={styles.field}>
          <span className={styles.fieldLabel}>Region preference order</span>
          <input
            className={styles.fieldInput}
            type="text"
            value={regionOrder}
            onChange={(event) => setRegionOrder(event.target.value)}
            placeholder="USA,World,Europe,Japan"
          />
          <span className={styles.fieldHelp}>
            Comma-separated priority order used when ranking candidates across indexers and
            Soulseek.
          </span>
        </label>
        <label className={styles.field}>
          <span className={styles.fieldLabel}>Organization template</span>
          <input
            className={styles.fieldInput}
            type="text"
            value={orgTemplate}
            onChange={(event) => setOrgTemplate(event.target.value)}
            placeholder="$system/$rom"
          />
          <span className={styles.fieldHelp}>
            Tokens: $system, $system_name, $title, $dat_name, $region, $revision, $rom.
          </span>
        </label>
        <label className={styles.field}>
          <span className={styles.fieldLabel}>Disc format preference</span>
          <select
            className={styles.select}
            value={discFormat}
            onChange={(event) => setDiscFormat(event.target.value)}
          >
            <option value="chd">CHD (preferred — single compressed file)</option>
            <option value="iso">ISO / BIN-CUE</option>
          </select>
        </label>
        <div className={styles.controls}>
          <label className={styles.field}>
            <span className={styles.fieldLabel}>Seed ratio goal (0 = off)</span>
            <input
              className={styles.fieldInput}
              type="number"
              min="0"
              step="0.1"
              value={seedRatio}
              onChange={(event) => setSeedRatio(event.target.value)}
            />
          </label>
          <label className={styles.field}>
            <span className={styles.fieldLabel}>Seed time goal in hours (0 = off)</span>
            <input
              className={styles.fieldInput}
              type="number"
              min="0"
              step="1"
              value={seedHours}
              onChange={(event) => setSeedHours(event.target.value)}
            />
          </label>
        </div>
        <label className={styles.checkboxRow}>
          <input
            type="checkbox"
            checked={seedRemoveData}
            onChange={(event) => setSeedRemoveData(event.target.checked)}
          />
          <span>Remove torrent client data once seeding goals are met (library copy stays)</span>
        </label>
        <label className={styles.checkboxRow}>
          <input
            type="checkbox"
            checked={autoClearSets}
            onChange={(event) => setAutoClearSets(event.target.checked)}
          />
          <span>Clear extracted cartridge full sets when no seeding goal applies</span>
        </label>
      </section>

      <section className={styles.fieldGroup}>
        <h3 className={styles.fieldGroupTitle}>Server-hosted play &amp; optional TURN</h3>
        <p className={styles.fieldGroupSub}>
          Emulation runs on the server and streams to clients over WebRTC. Direct P2P is the
          default; supply your own coturn server below only if you need relay fallback behind
          symmetric NATs.
        </p>
        <div className={styles.controls}>
          <label className={styles.field}>
            <span className={styles.fieldLabel}>Max concurrent sessions</span>
            <input
              className={styles.fieldInput}
              type="number"
              min="1"
              max="16"
              value={maxSessions}
              onChange={(event) => setMaxSessions(event.target.value)}
            />
          </label>
          <FolderField
            label="Emulator cores folder (optional)"
            help="Persistent volume for user-downloaded libretro cores (default config/cores)."
            value={coresFolder}
            onChange={setCoresFolder}
          />
          <FolderField
            label="Saves &amp; states folder (optional)"
            help="In-game saves, save states and their backups, for every profile."
            value={savesFolder}
            onChange={setSavesFolder}
          />
        </div>
        <label className={styles.checkboxRow}>
          <input
            type="checkbox"
            checked={defaultRunAhead}
            onChange={(event) => setDefaultRunAhead(event.target.checked)}
          />
          <span>Enable Tier 1 Run-Ahead by default (auto-disabled during multi-slot co-op)</span>
        </label>
        <label className={styles.field}>
          <span className={styles.fieldLabel}>TURN server URL (optional)</span>
          <input
            className={styles.fieldInput}
            type="text"
            value={turnUrl}
            onChange={(event) => setTurnUrl(event.target.value)}
            placeholder="turn:coturn.example.com:3478"
          />
        </label>
        <label className={styles.field}>
          <span className={styles.fieldLabel}>TURN username (optional)</span>
          <input
            className={styles.fieldInput}
            type="text"
            value={turnUser}
            onChange={(event) => setTurnUser(event.target.value)}
          />
        </label>
        <CredentialField
          label="TURN credential (optional)"
          configured={Boolean(play?.turn_credential_configured)}
          value={turnCred}
          onChange={typeInto(setTurnCred, 'turn_credential')}
          cleared={cleared.has('turn_credential')}
          onClear={() => markCleared('turn_credential')}
        />
        <CredentialField
          label="TURN shared secret (optional, coturn ephemeral credentials)"
          configured={Boolean(play?.turn_secret_configured)}
          value={turnSecret}
          onChange={typeInto(setTurnSecret, 'turn_secret')}
          cleared={cleared.has('turn_secret')}
          onClear={() => markCleared('turn_secret')}
        />
      </section>

      <button className={styles.button} type="submit" disabled={save.isPending}>
        {save.isPending ? 'Saving…' : 'Save games settings'}
      </button>
    </form>
  );
}
