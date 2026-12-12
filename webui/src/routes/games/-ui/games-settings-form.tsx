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
  // credential fields the user marked for removal; the save sends ""
  const [cleared, setCleared] = useState<ReadonlySet<keyof GamesSettingsBody>>(new Set());

  const markCleared = (field: keyof GamesSettingsBody) =>
    setCleared((prev) => new Set(prev).add(field));
  // typing a replacement value cancels a pending clear of that field
  const typeInto =
    (setter: (value: string) => void, field: keyof GamesSettingsBody) => (value: string) => {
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
    };
    // Only the credentials the user typed into ride along, exactly as
    // typed — never trimmed (whitespace can be part of a password).
    // An omitted credential is left exactly as stored, unless it was
    // marked for clearing, in which case "" removes it server-side.
    const credential = (field: keyof GamesSettingsBody, value: string) => {
      if (value !== '') body[field] = value;
      else if (cleared.has(field)) body[field] = '';
    };
    credential('igdb_client_id', igdbId);
    credential('igdb_client_secret', igdbSecret);
    credential('screenscraper_user', ssUser);
    credential('screenscraper_password', ssPassword);
    credential('screenscraper_dev_id', ssDevId);
    credential('screenscraper_dev_password', ssDevPassword);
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

      <button className={styles.button} type="submit" disabled={save.isPending}>
        {save.isPending ? 'Saving…' : 'Save games settings'}
      </button>
    </form>
  );
}
