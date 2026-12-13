/**
 * Games settings panels embedded inside SoulSync's shared /settings tabs
 * (Connections > Games, Downloads > Games, Quality > Games, and Library >
 * Folders / Naming / Import > Games).
 *
 * Uses a lightweight external store (no QueryClientProvider dependency,
 * mirroring video-downloads.ts / video-server.ts) so every shared Settings
 * tab and its unit tests mount cleanly, and fetches `/api/games/*` lazily
 * only when a Games settings view is actually open.
 */

import { useEffect, useState, useSyncExternalStore } from 'react';

import type { GamesBiosSystem, GamesCoreItem, GamesSetup } from '@/routes/games/-games.types';

import { appURL } from '@/platform/url-base';

import { nav } from '../nav';
import {
  Btn,
  Card,
  Note,
  NumberField,
  PathField,
  Row,
  Select,
  Switch,
  Tag,
  TextField,
} from '../ui';
import s from '../ui/settings.module.css';

interface GamesSettingsSnapshot {
  loaded: boolean;
  loading: boolean;
  saving: boolean;
  error: string | null;
  setup: GamesSetup | null;
  cores: GamesCoreItem[];
  bios: GamesBiosSystem[];
  biosFolder: string | null;
  installingCore: string | null;
}

const initial: GamesSettingsSnapshot = {
  loaded: false,
  loading: false,
  saving: false,
  error: null,
  setup: null,
  cores: [],
  bios: [],
  biosFolder: null,
  installingCore: null,
};

function createGamesSettingsStore() {
  let state: GamesSettingsSnapshot = initial;
  const listeners = new Set<() => void>();
  const emit = () => {
    for (const l of listeners) l();
  };
  const set = (patch: Partial<GamesSettingsSnapshot>) => {
    state = { ...state, ...patch };
    emit();
  };

  async function load(force = false): Promise<void> {
    if (state.loading || (state.loaded && !force)) return;
    set({ loading: true, error: null });
    try {
      const [setupRes, coresRes, biosRes] = await Promise.all([
        fetch(appURL('/api/games/setup'), { credentials: 'same-origin' }),
        fetch(appURL('/api/games/cores'), { credentials: 'same-origin' }),
        fetch(appURL('/api/games/bios'), { credentials: 'same-origin' }),
      ]);
      const setup = setupRes.ok ? ((await setupRes.json()) as GamesSetup) : null;
      const coresJson = coresRes.ok
        ? ((await coresRes.json()) as { cores?: GamesCoreItem[] })
        : { cores: [] };
      const biosJson = biosRes.ok
        ? ((await biosRes.json()) as { systems?: GamesBiosSystem[]; bios_folder?: string | null })
        : { systems: [], bios_folder: null };
      set({
        loaded: true,
        loading: false,
        setup,
        cores: coresJson.cores ?? [],
        bios: biosJson.systems ?? [],
        biosFolder: biosJson.bios_folder ?? null,
      });
    } catch (err) {
      set({
        loaded: true,
        loading: false,
        error: err instanceof Error ? err.message : 'Could not load Games settings.',
      });
    }
  }

  async function save(payload: Record<string, unknown>): Promise<boolean> {
    set({ saving: true, error: null });
    try {
      const res = await fetch(appURL('/api/games/settings'), {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (!res.ok) {
        const errBody = (await res.json().catch(() => ({}))) as { error?: string };
        throw new Error(errBody.error || `Save failed (${res.status})`);
      }
      const nextSetup = (await res.json()) as GamesSetup;
      set({ saving: false, setup: nextSetup });
      window.showToast?.('Games settings saved.', 'success');
      return true;
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Could not save Games settings.';
      set({ saving: false, error: msg });
      window.showToast?.(msg, 'error');
      return false;
    }
  }

  async function installCore(coreId: string): Promise<void> {
    set({ installingCore: coreId });
    try {
      const res = await fetch(appURL(`/api/games/cores/${encodeURIComponent(coreId)}/install`), {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: '{}',
      });
      if (!res.ok) {
        const errBody = (await res.json().catch(() => ({}))) as { error?: string };
        throw new Error(errBody.error || 'Core download failed.');
      }
      window.showToast?.(`Installed core ${coreId}.`, 'success');
      await load(true);
    } catch (err) {
      window.showToast?.(err instanceof Error ? err.message : 'Core download failed.', 'error');
    } finally {
      set({ installingCore: null });
    }
  }

  return {
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    get: () => state,
    load,
    save,
    installCore,
    reset: () => {
      state = initial;
      emit();
    },
  };
}

export const gamesSettingsStore = createGamesSettingsStore();

function useGamesSettings(open: boolean): GamesSettingsSnapshot {
  const snap = useSyncExternalStore(
    gamesSettingsStore.subscribe,
    gamesSettingsStore.get,
    gamesSettingsStore.get,
  );
  useEffect(() => {
    if (open && !snap.loaded && !snap.loading) void gamesSettingsStore.load();
  }, [open, snap.loaded, snap.loading]);
  return snap;
}

/* ── Connections > Games ─────────────────────────────────────────────────── */

export function GamesConnectionsView({ open }: { open: boolean }) {
  const snap = useGamesSettings(open);
  const setup = snap.setup;
  const creds = setup?.credentials;

  const [igdbId, setIgdbId] = useState('');
  const [igdbSecret, setIgdbSecret] = useState('');
  const [ssUser, setSsUser] = useState('');
  const [ssPassword, setSsPassword] = useState('');
  const [ssDevId, setSsDevId] = useState('');
  const [ssDevPass, setSsDevPass] = useState('');
  const [turnUrl, setTurnUrl] = useState('');
  const [turnUser, setTurnUser] = useState('');
  const [turnCred, setTurnCred] = useState('');
  const [cleared, setCleared] = useState<Record<string, boolean>>({});

  useEffect(() => {
    if (setup?.play) {
      setTurnUrl(setup.play.turn_url ?? '');
      setTurnUser(setup.play.turn_username ?? '');
    }
  }, [setup?.play?.turn_url, setup?.play?.turn_username]);

  if (!open) return null;

  const markClear = (key: string) => setCleared((prev) => ({ ...prev, [key]: !prev[key] }));
  const clearFlag = (key: string) => {
    if (cleared[key]) setCleared((prev) => ({ ...prev, [key]: false }));
  };

  const onSave = async () => {
    const payload: Record<string, unknown> = {
      turn_url: turnUrl.trim(),
      turn_username: turnUser.trim(),
    };
    const entries: Array<[string, string]> = [
      ['igdb_client_id', igdbId],
      ['igdb_client_secret', igdbSecret],
      ['screenscraper_user', ssUser],
      ['screenscraper_password', ssPassword],
      ['screenscraper_dev_id', ssDevId],
      ['screenscraper_dev_password', ssDevPass],
      ['turn_credential', turnCred],
    ];
    for (const [k, v] of entries) {
      if (v) payload[k] = v;
      else if (cleared[k]) payload[k] = '';
    }
    const ok = await gamesSettingsStore.save(payload);
    if (ok) {
      setIgdbId('');
      setIgdbSecret('');
      setSsUser('');
      setSsPassword('');
      setSsDevId('');
      setSsDevPass('');
      setTurnCred('');
      setCleared({});
    }
  };

  return (
    <div className={s.cards} data-games-settings="connections">
      {setup && !setup.ready ? (
        <Note>
          <strong>Setup incomplete:</strong> Games stays in finish-setup mode until IGDB (Twitch)
          and ScreenScraper credentials are saved ({setup.missing.join(', ')}).
        </Note>
      ) : null}

      <Card
        title="IGDB (Twitch)"
        hint="Required metadata source for titles, descriptions, release dates, genres and co-op player counts. When creating your Twitch app, pick Confidential and set OAuth Redirect URLs to https://localhost (SoulSync uses client-credentials auth and never redirects)."
        actions={
          <Tag accent={Boolean(setup?.configured.igdb)}>
            {setup?.configured.igdb ? 'Connected' : 'Required'}
          </Tag>
        }
      >
        <Row
          label="Client ID"
          htmlFor="games-igdb-client-id"
          help={
            cleared.igdb_client_id
              ? 'Will be cleared on save'
              : creds?.igdb_client_id
                ? 'Stored on server — enter a new value to replace.'
                : 'From dev.twitch.tv/console.'
          }
          field
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <TextField
              id="games-igdb-client-id"
              value={igdbId}
              onChange={(e) => {
                clearFlag('igdb_client_id');
                setIgdbId(e.target.value);
              }}
              placeholder={
                creds?.igdb_client_id ? 'Saved — leave blank to keep' : 'Twitch app client ID'
              }
            />
            {creds?.igdb_client_id ? (
              <Btn
                small
                aria-label="Clear saved Client ID"
                onClick={() => markClear('igdb_client_id')}
              >
                {cleared.igdb_client_id ? 'Keep' : 'Clear'}
              </Btn>
            ) : null}
          </div>
        </Row>
        <Row
          label="Client secret"
          htmlFor="games-igdb-client-secret"
          help={
            cleared.igdb_client_secret
              ? 'Will be cleared on save'
              : creds?.igdb_client_secret
                ? 'Stored write-only — never sent back to the browser.'
                : 'Generated on your Twitch app.'
          }
          field
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <TextField
              id="games-igdb-client-secret"
              type="password"
              value={igdbSecret}
              onChange={(e) => {
                clearFlag('igdb_client_secret');
                setIgdbSecret(e.target.value);
              }}
              placeholder={
                creds?.igdb_client_secret
                  ? 'Saved — leave blank to keep'
                  : 'Twitch app client secret'
              }
            />
            {creds?.igdb_client_secret ? (
              <Btn
                small
                aria-label="Clear saved Client secret"
                onClick={() => markClear('igdb_client_secret')}
              >
                {cleared.igdb_client_secret ? 'Keep' : 'Clear'}
              </Btn>
            ) : null}
          </div>
        </Row>
      </Card>

      <Card
        title="ScreenScraper"
        hint="Required box art and screenshot source (libretro thumbnail packs act as fallback)."
        actions={
          <Tag accent={Boolean(setup?.configured.screenscraper)}>
            {setup?.configured.screenscraper ? 'Connected' : 'Required'}
          </Tag>
        }
      >
        <Row label="Username" htmlFor="games-ss-user" field>
          <TextField
            id="games-ss-user"
            value={ssUser}
            onChange={(e) => setSsUser(e.target.value)}
            placeholder={
              creds?.screenscraper_user ? 'Saved — leave blank to keep' : 'ScreenScraper username'
            }
          />
        </Row>
        <Row label="Password" htmlFor="games-ss-password" field>
          <TextField
            id="games-ss-password"
            type="password"
            value={ssPassword}
            onChange={(e) => setSsPassword(e.target.value)}
            placeholder={
              creds?.screenscraper_password
                ? 'Saved — leave blank to keep'
                : 'ScreenScraper password'
            }
          />
        </Row>
        <Row label="Developer ID (optional)" htmlFor="games-ss-dev-id" field>
          <TextField
            id="games-ss-dev-id"
            value={ssDevId}
            onChange={(e) => setSsDevId(e.target.value)}
            placeholder={creds?.screenscraper_dev_id ? 'Saved' : 'Optional'}
          />
        </Row>
        <Row label="Developer password (optional)" htmlFor="games-ss-dev-pass" field>
          <TextField
            id="games-ss-dev-pass"
            type="password"
            value={ssDevPass}
            onChange={(e) => setSsDevPass(e.target.value)}
            placeholder={creds?.screenscraper_dev_password ? 'Saved' : 'Optional'}
          />
        </Row>
      </Card>

      <Card
        title="Remote play relay (optional TURN)"
        hint="Direct peer-to-peer WebRTC is default; add your own coturn server only for strict symmetric NATs."
      >
        <Row label="TURN URL" htmlFor="games-turn-url" field>
          <TextField
            id="games-turn-url"
            value={turnUrl}
            onChange={(e) => setTurnUrl(e.target.value)}
            placeholder="turn:coturn.example.com:3478"
          />
        </Row>
        <Row label="TURN username" htmlFor="games-turn-user" field>
          <TextField
            id="games-turn-user"
            value={turnUser}
            onChange={(e) => setTurnUser(e.target.value)}
            placeholder="Optional"
          />
        </Row>
        <Row label="TURN credential" htmlFor="games-turn-cred" field>
          <TextField
            id="games-turn-cred"
            type="password"
            value={turnCred}
            onChange={(e) => setTurnCred(e.target.value)}
            placeholder={
              setup?.play?.turn_credential_configured ? 'Saved — leave blank to keep' : 'Optional'
            }
          />
        </Row>
      </Card>

      <div>
        <Btn kind="primary" busy={snap.saving} onClick={() => void onSave()}>
          Save Games connections
        </Btn>
      </div>
    </div>
  );
}

/* ── Downloads > Games ───────────────────────────────────────────────────── */

export function GamesDownloadPolicies({ open }: { open: boolean }) {
  const snap = useGamesSettings(open);
  const acq = snap.setup?.acquisition;

  const [seedRatio, setSeedRatio] = useState(0);
  const [seedHours, setSeedHours] = useState(0);
  const [seedRemoveData, setSeedRemoveData] = useState(true);
  const [autoClearSets, setAutoClearSets] = useState(true);

  useEffect(() => {
    if (acq) {
      setSeedRatio(Number(acq.seed_ratio_goal ?? 0));
      setSeedHours(Number(acq.seed_time_goal_hours ?? 0));
      setSeedRemoveData(acq.seed_remove_data !== false);
      setAutoClearSets(acq.auto_clear_extracted_sets !== false);
    }
  }, [
    acq?.seed_ratio_goal,
    acq?.seed_time_goal_hours,
    acq?.seed_remove_data,
    acq?.auto_clear_extracted_sets,
  ]);

  if (!open) return null;

  return (
    <div className={s.cards} data-games-settings="policies">
      <Card
        title="Games torrent seeding and cartridge-set cleanup"
        hint="Controls when completed ROM and full-set torrents are released from your client (verified library copies are never touched)."
      >
        <div className={s.cardPad}>
          <Note info>
            <strong>Private tracker friendly:</strong> Leaving ratio and hours at <strong>0</strong>{' '}
            keeps game torrents seeding indefinitely so private trackers&apos; ratio and hit-and-run
            rules are always respected.
          </Note>
        </div>
        <Row
          label="Seed ratio goal"
          htmlFor="games-seed-ratio"
          help="Release the torrent once it reaches this upload ratio. 0 = seed forever."
          field
        >
          <NumberField
            id="games-seed-ratio"
            min={0}
            step={0.1}
            value={seedRatio}
            onChange={(e) => setSeedRatio(Math.max(0, Number(e.target.value) || 0))}
          />
        </Row>
        <Row
          label="Seed time goal (hours)"
          htmlFor="games-seed-hours"
          help="Release the torrent after seeding for this many hours. 0 = no time limit."
          field
        >
          <NumberField
            id="games-seed-hours"
            min={0}
            step={1}
            value={seedHours}
            onChange={(e) => setSeedHours(Math.max(0, Number(e.target.value) || 0))}
          />
        </Row>
        <Row
          label="Remove torrent data on release"
          htmlFor="games-seed-remove-data"
          help="Delete the client's staging copy once seeding goals are met (your verified ROM in the Games library folder is preserved)."
        >
          <Switch
            id="games-seed-remove-data"
            checked={seedRemoveData}
            onChange={(e) => setSeedRemoveData(e.target.checked)}
          />
        </Row>
        <Row
          label="Auto-clear extracted cartridge sets"
          htmlFor="games-auto-clear-sets"
          help="After extracting only the wanted title(s) from a No-Intro cartridge full set, clean up unwanted files once seeding rules allow."
        >
          <Switch
            id="games-auto-clear-sets"
            checked={autoClearSets}
            onChange={(e) => setAutoClearSets(e.target.checked)}
          />
        </Row>
      </Card>

      <Card
        title="DAT verification & acquisition invariants"
        hint="Enforced automatically on every wishlist grab and manual release grab."
      >
        <Row
          label="DAT hash verification gate"
          help="Every acquired ROM is hashed against No-Intro / Redump before filing. Failed hashes auto-retry the next source in your Download Hierarchy."
        >
          <Tag accent>Always on</Tag>
        </Row>
        <Row
          label="Cartridge sets vs disc systems"
          help="Cartridge systems extract only wanted titles from full sets; disc systems (PS1 / PS2 / GameCube) search single titles only."
        >
          <Tag>Automatic by system</Tag>
        </Row>
        <Row
          label="Download source order"
          help="Priority across Torrent, Usenet and Soulseek is configured in Downloads → Sources → Games."
        >
          <Btn small kind="ghost" onClick={() => nav.go('downloads', 'sources', { kind: 'games' })}>
            Open Sources
          </Btn>
        </Row>
      </Card>

      <div>
        <Btn
          kind="primary"
          busy={snap.saving}
          onClick={() =>
            void gamesSettingsStore.save({
              seed_ratio_goal: seedRatio,
              seed_time_goal_hours: seedHours,
              seed_remove_data: seedRemoveData,
              auto_clear_extracted_sets: autoClearSets,
            })
          }
        >
          Save Games policies
        </Btn>
      </div>
    </div>
  );
}

/* ── Quality > Games ─────────────────────────────────────────────────────── */

export function GamesQualityView({ open }: { open: boolean }) {
  const snap = useGamesSettings(open);
  const play = snap.setup?.play;
  const acq = snap.setup?.acquisition;

  const [regionOrder, setRegionOrder] = useState('USA,World,Europe,Japan');
  const [discFormat, setDiscFormat] = useState('chd');
  const [maxSessions, setMaxSessions] = useState(2);
  const [runAhead, setRunAhead] = useState(true);

  useEffect(() => {
    if (acq) {
      setRegionOrder(acq.region_preference_order || 'USA,World,Europe,Japan');
      setDiscFormat(acq.disc_format_preference || 'chd');
    }
    if (play) {
      setMaxSessions(play.max_concurrent_sessions ?? 2);
      setRunAhead(play.default_run_ahead_tier1 ?? true);
    }
  }, [
    acq?.region_preference_order,
    acq?.disc_format_preference,
    play?.max_concurrent_sessions,
    play?.default_run_ahead_tier1,
  ]);

  if (!open) return null;

  return (
    <div className={s.cards} data-games-settings="quality">
      <Card
        title="Release preference & upgrades"
        hint="Controls which region dumps and disc image formats SoulSync prefers when ranking candidates and upgrading."
      >
        <Row
          label="Region preference order"
          htmlFor="games-region-order"
          help="Comma-separated priority used for wishlist ranking and 1G1R deduplication (e.g. USA,World,Europe,Japan)."
          field
        >
          <TextField
            id="games-region-order"
            value={regionOrder}
            onChange={(e) => setRegionOrder(e.target.value)}
            placeholder="USA,World,Europe,Japan"
          />
        </Row>
        <Row
          label="Preferred disc format"
          htmlFor="games-disc-format"
          help="CHD is lossless compressed (~40–60% smaller than ISO/BIN-CUE) and triggers automatic upgrade checks on monitored disc titles."
          field
        >
          <Select
            id="games-disc-format"
            value={discFormat}
            onChange={(e) => setDiscFormat(e.target.value)}
            options={[
              { value: 'chd', label: 'CHD (lossless compressed — recommended)' },
              { value: 'iso', label: 'ISO / BIN-CUE (uncompressed)' },
            ]}
          />
        </Row>
      </Card>

      <Card
        title="Server-hosted play & latency"
        hint="Controls live server CPU budget and Tier 1 latency compensation."
      >
        <Row
          label="Max concurrent play sessions"
          htmlFor="games-max-sessions"
          help="Server CPU is the bottleneck. New sessions refuse cleanly when the cap is reached."
          field
        >
          <NumberField
            id="games-max-sessions"
            min={1}
            max={16}
            value={maxSessions}
            onChange={(e) => setMaxSessions(Math.max(1, Number(e.target.value) || 1))}
          />
        </Row>
        <Row
          label="Tier 1 Run-Ahead default"
          htmlFor="games-run-ahead"
          help="Runs 1–2 frames ahead on cartridge systems to cancel internal lag. Automatically disabled whenever more than one controller slot is bound."
        >
          <Switch
            id="games-run-ahead"
            checked={runAhead}
            onChange={(e) => setRunAhead(e.target.checked)}
          />
        </Row>
        <Row
          label="Stream encode profile"
          help="Pinned H.264 4:2:0, fixed 2 s IDR, 0 B-frames, 10 ms Opus for players, and lazy AAC remux for LL-HLS watchers."
        >
          <Tag accent>H.264 · 2 s IDR · 0 B-frames</Tag>
        </Row>
      </Card>

      <div>
        <Btn
          kind="primary"
          busy={snap.saving}
          onClick={() =>
            void gamesSettingsStore.save({
              region_preference_order: regionOrder.trim() || 'USA,World,Europe,Japan',
              disc_format_preference: discFormat,
              max_concurrent_sessions: maxSessions,
              default_run_ahead_tier1: runAhead,
            })
          }
        >
          Save Games quality settings
        </Btn>
      </div>
    </div>
  );
}

/* ── Library > Folders / Naming / Import > Games ─────────────────────────── */

export function GamesLibraryFolders({ open = false }: { open?: boolean }) {
  const snap = useGamesSettings(open);
  const folders = snap.setup?.folders;
  const play = snap.setup?.play;

  const [libDir, setLibDir] = useState('');
  const [biosDir, setBiosDir] = useState('');
  const [coresDir, setCoresDir] = useState('');
  const [savesDir, setSavesDir] = useState('');
  const [datDir, setDatDir] = useState('');

  useEffect(() => {
    if (folders) {
      setLibDir(folders.library_folder ?? '');
      setBiosDir(folders.bios_folder ?? '');
      setDatDir(folders.dat_folder ?? '');
    }
    if (play) {
      setCoresDir(play.cores_folder ?? '');
      setSavesDir(play.saves_folder ?? '');
    }
  }, [
    folders?.library_folder,
    folders?.bios_folder,
    folders?.dat_folder,
    play?.cores_folder,
    play?.saves_folder,
  ]);

  if (!open) return null;

  return (
    <div className={s.cards} data-games-settings="library-folders">
      <Card
        title="Games folders"
        hint="User-supplied storage roots for verified ROMs, BIOS files, downloaded cores and per-profile saves."
      >
        <Row label="Games library folder" htmlFor="games-lib-folder" wide>
          <PathField
            id="games-lib-folder"
            value={libDir}
            onChange={setLibDir}
            placeholder="/app/games/roms"
          />
        </Row>
        <Row
          label="BIOS root folder"
          htmlFor="games-bios-folder"
          help="One subfolder per system (e.g. PSX, PS2). SoulSync verifies by MD5 and never downloads BIOS files."
          wide
        >
          <PathField
            id="games-bios-folder"
            value={biosDir}
            onChange={setBiosDir}
            placeholder="/app/games/bios"
          />
        </Row>
        <Row
          label="Cores folder"
          htmlFor="games-cores-folder"
          help="Optional — SoulSync stores downloaded cores in config/games_cores automatically unless you override it here."
          wide
        >
          <PathField
            id="games-cores-folder"
            value={coresDir}
            onChange={setCoresDir}
            placeholder="Automatic (config/games_cores)"
          />
        </Row>
        <Row
          label="Saves & states folder"
          htmlFor="games-saves-folder"
          help="Optional — SoulSync stores per-profile SRAM and save states in config/games_saves automatically unless you override it here."
          wide
        >
          <PathField
            id="games-saves-folder"
            value={savesDir}
            onChange={setSavesDir}
            placeholder="Automatic (config/games_saves)"
          />
        </Row>
        <Row
          label="Custom DAT folder (optional)"
          htmlFor="games-dat-folder"
          help="Standard DAT catalogs ship with SoulSync; point here only to ingest extra DATs."
          wide
        >
          <PathField
            id="games-dat-folder"
            value={datDir}
            onChange={setDatDir}
            placeholder="Optional"
          />
        </Row>
      </Card>
      <div>
        <Btn
          kind="primary"
          busy={snap.saving}
          onClick={() =>
            void gamesSettingsStore.save({
              library_folder: libDir.trim(),
              bios_folder: biosDir.trim(),
              cores_folder: coresDir.trim(),
              saves_folder: savesDir.trim(),
              dat_folder: datDir.trim(),
            })
          }
        >
          Save Games folders
        </Btn>
      </div>
    </div>
  );
}

export function GamesLibraryNaming({ open = false }: { open?: boolean }) {
  const snap = useGamesSettings(open);
  const acq = snap.setup?.acquisition;

  const [template, setTemplate] = useState('$system/$rom');
  const [colonRule, setColonRule] = useState('delete');

  useEffect(() => {
    if (acq) {
      setTemplate(acq.organization_template || '$system/$rom');
      setColonRule(acq.colon_replacement || 'delete');
    }
  }, [acq?.organization_template, acq?.colon_replacement]);

  if (!open) return null;

  return (
    <div className={s.cards} data-games-settings="library-naming">
      <Card
        title="Folder template & canonical DAT naming"
        hint="Verified ROMs are renamed and organized using $-tokens inside your Games library folder."
      >
        <Row
          label="Organization template"
          htmlFor="games-org-template"
          help="Supports $system, $system_name, $game, $title, $region, $revision and $rom (default: $system/$rom)."
          field
        >
          <TextField
            id="games-org-template"
            value={template}
            onChange={(e) => setTemplate(e.target.value)}
            placeholder="$system/$rom"
          />
        </Row>
        <Row
          label="Colon replacement"
          htmlFor="games-colon-rule"
          help="How colons in game titles (e.g. Zelda: A Link to the Past) are sanitized for cross-platform filesystems."
          field
        >
          <Select
            id="games-colon-rule"
            value={colonRule}
            onChange={(e) => setColonRule(e.target.value)}
            options={[
              { value: 'delete', label: 'Delete colon' },
              { value: 'space', label: 'Replace with space' },
              { value: 'dash', label: 'Replace with dash (-)' },
              { value: 'space_dash', label: 'Replace with space-dash ( - )' },
              { value: 'underscore', label: 'Replace with underscore (_)' },
            ]}
          />
        </Row>
        <Row
          label="Verified-only canonical names"
          help="Unverified dumps, hacks, bad dumps and fan translations are classified and never filed under canonical DAT names."
        >
          <Tag accent>Enforced</Tag>
        </Row>
        <Row
          label="Multi-disc .m3u playlists"
          help="SoulSync automatically writes a unified .m3u playlist for every multi-disc game so memory-card saves stay shared across disc swaps."
        >
          <Tag accent>Automatic</Tag>
        </Row>
      </Card>
      <div>
        <Btn
          kind="primary"
          busy={snap.saving}
          onClick={() =>
            void gamesSettingsStore.save({
              organization_template: template.trim() || '$system/$rom',
              colon_replacement: colonRule,
            })
          }
        >
          Save naming settings
        </Btn>
      </div>
    </div>
  );
}

export function GamesLibraryArtwork({ open = false }: { open?: boolean }) {
  const snap = useGamesSettings(open);
  const cfg = snap.setup?.configured;
  if (!open) return null;
  return (
    <div className={s.cards} data-games-settings="library-tags">
      <Card
        title="Games metadata & artwork waterfall"
        hint="Every verified catalog title is enriched automatically in priority order and cached locally."
      >
        <Row
          label="Metadata provider (IGDB)"
          help="Provides summaries, storylines, genres, ratings, ESRB/PEGI age ratings, screenshots, trailers and co-op player counts."
        >
          <Tag accent={Boolean(cfg?.igdb)}>{cfg?.igdb ? 'Connected' : 'Required'}</Tag>
        </Row>
        <Row
          label="Primary artwork (ScreenScraper)"
          help="Matched by exact ROM SHA-1/MD5/CRC32 hash for boxart, 3D covers, wheels, screenshots and title screens."
        >
          <Tag accent={Boolean(cfg?.screenscraper)}>
            {cfg?.screenscraper ? 'Connected' : 'Required'}
          </Tag>
        </Row>
        <Row
          label="Artwork fallbacks"
          help="Falls back to Libretro thumbnail packs and IGDB covers automatically whenever ScreenScraper has no asset."
        >
          <Tag>ScreenScraper → Libretro → IGDB</Tag>
        </Row>
        <Row
          label="Manage credentials"
          help="Update Twitch IGDB or ScreenScraper credentials in Connections → Games."
        >
          <Btn small kind="ghost" onClick={() => nav.go('connections', 'games')}>
            Open Connections
          </Btn>
        </Row>
      </Card>
    </div>
  );
}

export function GamesLibraryImportAndRuntime({ open = false }: { open?: boolean }) {
  const snap = useGamesSettings(open);
  if (!open) return null;
  return (
    <div className={s.cards} data-games-settings="library-import">
      <Card
        title="Emulator cores manager"
        hint="Zero cores are bundled with SoulSync. Download libretro cores on demand into your persistent cores folder."
      >
        {snap.cores.length === 0 ? (
          <Row label="Loading cores" help="Fetching available libretro cores from this server." />
        ) : (
          snap.cores.map((core) => (
            <Row
              key={core.core_id}
              label={`${core.display_name} (${core.systems.join(', ').toUpperCase()})`}
              help={`${core.license} · ${core.tier.toUpperCase()}${core.arch_floor === 'x86_64' ? ' · x86-64 only' : ''}`}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <Tag accent={core.status === 'installed'}>{core.status}</Tag>
                <Btn
                  small
                  busy={snap.installingCore === core.core_id}
                  onClick={() => void gamesSettingsStore.installCore(core.core_id)}
                >
                  {core.status === 'installed' ? 'Update' : 'Download'}
                </Btn>
              </div>
            </Row>
          ))
        )}
      </Card>

      <Card
        title="BIOS verification checklist"
        hint="Hash checklist only — SoulSync never downloads or links BIOS files. Place your own dumps in the BIOS root folder."
      >
        {snap.bios.length === 0 ? (
          <Row label="No systems checked" help="Configure a BIOS folder under Folders first." />
        ) : (
          snap.bios.map((entry) => (
            <Row
              key={entry.system}
              label={entry.system_name || entry.system.toUpperCase()}
              help={
                entry.files.length > 0
                  ? entry.files.map((f) => `${f.filename} (MD5 ${f.expected_md5})`).join(', ')
                  : 'No BIOS files required for this system.'
              }
            >
              <Tag
                accent={entry.status === 'verified' || entry.status === 'not_required'}
                danger={entry.status === 'present_but_wrong'}
              >
                {entry.status.replace(/_/g, ' ')}
              </Tag>
            </Row>
          ))
        )}
      </Card>
    </div>
  );
}
