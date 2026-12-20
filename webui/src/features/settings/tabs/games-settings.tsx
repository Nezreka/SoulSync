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

import type { CSSProperties } from 'react';

import { useEffect, useRef, useState, useSyncExternalStore } from 'react';

import type {
  GamesBiosChecklist,
  GamesBiosSystem,
  GamesBiosUploadResult,
  GamesChdmanStatus,
  GamesCoreItem,
  GamesSetup,
} from '@/routes/games/-games.types';

import { appURL } from '@/platform/url-base';
import {
  type GameHostStatus,
  type RemoteApp,
  type RemoteBridgeStatus,
  type RemoteDiscoveredHost,
  type RemoteGameHost,
  type RemoteHostKind,
  addRemoteHost,
  deleteRemoteHost,
  discoverRemoteHosts,
  fetchGameHost,
  fetchRemoteBridgeStatus,
  fetchRemoteHostApps,
  fetchRemoteHosts,
  installGameHost,
  installRemoteBridge,
  pairRemoteHost,
  startRemoteSession,
  wakeRemoteHost,
} from '@/routes/games/-games.api';
import { formatBytes } from '@/routes/games/-games.format';
import { CONSOLE_BRAND_RGB, ConsoleWordmark } from '@/routes/games/-ui/console-logos';
import biosStyles from '@/routes/games/-ui/cores-bios.module.css';

import type { SettingsStore } from '../settings-store';

import { nav } from '../nav';
import {
  Btn,
  Card,
  Note,
  NumberField,
  PathField,
  Row,
  SectionLabel,
  Select,
  Switch,
  Tag,
  TemplateField,
  TextField,
} from '../ui';
import s from '../ui/settings.module.css';
import { LibPath, checkAttrs, folderChecks, refreshChecks, useSettings } from './library-card';
import { text } from './source-panels';

interface GamesSettingsSnapshot {
  loaded: boolean;
  loading: boolean;
  saving: boolean;
  uploadingBios: boolean;
  organizingBios: boolean;
  installingChdman: boolean;
  error: string | null;
  chdmanError: string | null;
  setup: GamesSetup | null;
  cores: GamesCoreItem[];
  bios: GamesBiosSystem[];
  biosChecklist: GamesBiosChecklist | null;
  biosFolder: string | null;
  chdman: GamesChdmanStatus | null;
  installingCore: string | null;
  /** a bulk install / update, one row per core (#2746) */
  coreBulk:
    | { id: string; status: 'waiting' | 'installing' | 'done' | 'failed'; error?: string }[]
    | null;
  lastBiosUpload: GamesBiosUploadResult | null;
}

const initial: GamesSettingsSnapshot = {
  loaded: false,
  loading: false,
  saving: false,
  uploadingBios: false,
  organizingBios: false,
  installingChdman: false,
  error: null,
  chdmanError: null,
  setup: null,
  cores: [],
  bios: [],
  biosChecklist: null,
  biosFolder: null,
  chdman: null,
  installingCore: null,
  coreBulk: null,
  lastBiosUpload: null,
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
      const [setupRes, coresRes, biosRes, chdmanRes] = await Promise.all([
        fetch(appURL('/api/games/setup'), { credentials: 'same-origin' }),
        fetch(appURL('/api/games/cores'), { credentials: 'same-origin' }),
        fetch(appURL('/api/games/bios'), { credentials: 'same-origin' }),
        fetch(appURL('/api/games/tools/chdman'), { credentials: 'same-origin' }),
      ]);
      const setup = setupRes.ok ? ((await setupRes.json()) as GamesSetup) : null;
      const coresJson = coresRes.ok
        ? ((await coresRes.json()) as { cores?: GamesCoreItem[] })
        : { cores: [] };
      const biosJson = biosRes.ok
        ? ((await biosRes.json()) as GamesBiosChecklist & { bios_folder?: string | null })
        : null;
      const chdmanJson = chdmanRes.ok ? ((await chdmanRes.json()) as GamesChdmanStatus) : null;
      set({
        loaded: true,
        loading: false,
        setup,
        cores: coresJson.cores ?? [],
        bios: biosJson?.systems ?? [],
        biosChecklist: biosJson,
        biosFolder: setup?.folders?.bios_folder ?? biosJson?.bios_folder ?? null,
        chdman: chdmanJson,
        chdmanError: chdmanRes.ok
          ? null
          : 'Could not reach /api/games/tools/chdman (restart SoulSync if you just updated).',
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
      if ('bios_folder' in payload || 'cores_folder' in payload) {
        void load(true);
      }
      return true;
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Could not save Games settings.';
      set({ saving: false, error: msg });
      window.showToast?.(msg, 'error');
      return false;
    }
  }

  async function installOne(coreId: string): Promise<void> {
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
  }

  /** several cores, one after another: each keeps its own result, a failure
   * never undoes or stops the others (#2746) */
  async function installCores(ids: string[]): Promise<void> {
    if (ids.length === 0 || state.coreBulk?.some((r) => r.status === 'installing')) return;
    let rows: NonNullable<GamesSettingsSnapshot['coreBulk']> = ids.map((id) => ({
      id,
      status: 'waiting',
    }));
    set({ coreBulk: rows });
    for (const id of ids) {
      rows = rows.map((r) => (r.id === id ? { ...r, status: 'installing' } : r));
      set({ coreBulk: rows, installingCore: id });
      try {
        await installOne(id);
        rows = rows.map((r) => (r.id === id ? { ...r, status: 'done' } : r));
      } catch (err) {
        rows = rows.map((r) =>
          r.id === id
            ? { ...r, status: 'failed', error: err instanceof Error ? err.message : 'failed' }
            : r,
        );
      }
      set({ coreBulk: rows });
    }
    set({ installingCore: null });
    const failed = rows.filter((r) => r.status === 'failed').length;
    window.showToast?.(
      failed
        ? `${rows.length - failed} of ${rows.length} cores installed, ${failed} failed.`
        : `${rows.length} cores installed.`,
      failed ? 'error' : 'success',
    );
    await load(true);
  }

  async function installCore(coreId: string): Promise<void> {
    set({ installingCore: coreId });
    try {
      await installOne(coreId);
      window.showToast?.(`Installed core ${coreId}.`, 'success');
      await load(true);
    } catch (err) {
      window.showToast?.(err instanceof Error ? err.message : 'Core download failed.', 'error');
    } finally {
      set({ installingCore: null });
    }
  }

  async function uploadBios(files: File[]): Promise<void> {
    if (files.length === 0) return;
    set({ uploadingBios: true });
    try {
      const form = new FormData();
      for (const file of files) form.append('files', file);
      const res = await fetch(appURL('/api/games/bios/upload'), {
        method: 'POST',
        credentials: 'same-origin',
        body: form,
      });
      const body = (await res.json().catch(() => ({}))) as GamesBiosUploadResult & {
        error?: string;
      };
      if (!res.ok) throw new Error(body.error || 'BIOS upload failed.');
      set({
        lastBiosUpload: body,
        biosChecklist: body.checklist,
        bios: body.checklist?.systems ?? state.bios,
      });
      if (body.accepted.length > 0) {
        window.showToast?.(
          `Verified and filed ${body.accepted.length} BIOS file${body.accepted.length === 1 ? '' : 's'}.`,
          'success',
        );
      } else {
        window.showToast?.('No uploaded files matched a supported console BIOS.', 'warning');
      }
    } catch (err) {
      window.showToast?.(err instanceof Error ? err.message : 'BIOS upload failed.', 'error');
    } finally {
      set({ uploadingBios: false });
    }
  }

  async function organizeBios(): Promise<void> {
    set({ organizingBios: true });
    try {
      const res = await fetch(appURL('/api/games/bios/organize'), {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: '{}',
      });
      const body = (await res.json().catch(() => ({}))) as {
        count?: number;
        checklist?: GamesBiosChecklist;
        error?: string;
      };
      if (!res.ok) throw new Error(body.error || 'Could not organize BIOS folder.');
      if (body.checklist) {
        set({ biosChecklist: body.checklist, bios: body.checklist.systems ?? state.bios });
      }
      window.showToast?.(
        body.count
          ? `Organized ${body.count} verified BIOS file${body.count === 1 ? '' : 's'}.`
          : 'Verified BIOS files are already organized.',
        'success',
      );
    } catch (err) {
      window.showToast?.(err instanceof Error ? err.message : 'BIOS organize failed.', 'error');
    } finally {
      set({ organizingBios: false });
    }
  }

  async function removeCore(coreId: string): Promise<void> {
    set({ installingCore: coreId });
    try {
      const res = await fetch(appURL(`/api/games/cores/${encodeURIComponent(coreId)}`), {
        method: 'DELETE',
        credentials: 'same-origin',
      });
      if (!res.ok) {
        const errBody = (await res.json().catch(() => ({}))) as { error?: string };
        throw new Error(errBody.error || 'Could not remove core.');
      }
      window.showToast?.(`Removed core ${coreId}.`, 'info');
      await load(true);
    } catch (err) {
      window.showToast?.(err instanceof Error ? err.message : 'Could not remove core.', 'error');
    } finally {
      set({ installingCore: null });
    }
  }

  async function installChdman(): Promise<void> {
    set({ installingChdman: true, chdmanError: null });
    try {
      const res = await fetch(appURL('/api/games/tools/chdman/install'), {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: '{}',
      });
      const body = (await res.json().catch(() => ({}))) as GamesChdmanStatus & { error?: string };
      if (!res.ok || body.ok === false) {
        throw new Error(body.error || 'Could not download chdman.');
      }
      set({ chdman: body, chdmanError: null });
      window.showToast?.(
        body.version ? `Installed chdman v${body.version}.` : 'Installed chdman.',
        'success',
      );
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Could not download chdman.';
      set({ chdmanError: msg });
      window.showToast?.(msg, 'error');
    } finally {
      set({ installingChdman: false });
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
    installCores,
    removeCore,
    uploadBios,
    organizeBios,
    installChdman,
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
  const [turnSecret, setTurnSecret] = useState('');
  const [udpPorts, setUdpPorts] = useState('');
  const [streamAddress, setStreamAddress] = useState('');
  const [cleared, setCleared] = useState<Record<string, boolean>>({});

  useEffect(() => {
    if (setup?.play) {
      setTurnUrl(setup.play.turn_url ?? '');
      setTurnUser(setup.play.turn_username ?? '');
      setUdpPorts(setup.play.stream_udp_ports ?? '');
      setStreamAddress(setup.play.stream_advertise_address ?? '');
    }
  }, [
    setup?.play?.turn_url,
    setup?.play?.turn_username,
    setup?.play?.stream_udp_ports,
    setup?.play?.stream_advertise_address,
  ]);

  if (!open) return null;

  const markClear = (key: string) => setCleared((prev) => ({ ...prev, [key]: !prev[key] }));
  const clearFlag = (key: string) => {
    if (cleared[key]) setCleared((prev) => ({ ...prev, [key]: false }));
  };

  const onSave = async () => {
    const payload: Record<string, unknown> = {
      turn_url: turnUrl.trim(),
      turn_username: turnUser.trim(),
      stream_udp_ports: udpPorts.trim(),
      stream_advertise_address: streamAddress.trim(),
    };
    const entries: Array<[string, string]> = [
      ['igdb_client_id', igdbId],
      ['igdb_client_secret', igdbSecret],
      ['screenscraper_user', ssUser],
      ['screenscraper_password', ssPassword],
      ['screenscraper_dev_id', ssDevId],
      ['screenscraper_dev_password', ssDevPass],
      ['turn_credential', turnCred],
      ['turn_secret', turnSecret],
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
      setTurnSecret('');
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
        <Row label="TURN shared secret" htmlFor="games-turn-secret" field>
          <TextField
            id="games-turn-secret"
            type="password"
            value={turnSecret}
            onChange={(e) => setTurnSecret(e.target.value)}
            placeholder={
              setup?.play?.turn_secret_configured
                ? 'Saved — leave blank to keep (coturn REST secret)'
                : 'Optional (coturn ephemeral credentials)'
            }
          />
        </Row>
      </Card>

      <Card
        title="Streaming from Docker"
        hint="In Docker's bridge network a game streams from UDP ports your devices can't reach. Publish a range on the container (-p 50000-50019:50000-50019/udp) and enter it here, or run with host networking and leave this blank."
      >
        <Row label="Stream UDP ports" htmlFor="games-udp-ports" field>
          <TextField
            id="games-udp-ports"
            value={udpPorts}
            onChange={(e) => setUdpPorts(e.target.value)}
            placeholder={setup?.play?.stream_udp_ports_effective || '50000-50019'}
          />
        </Row>
        <Row label="Stream address" htmlFor="games-stream-address" field>
          <TextField
            id="games-stream-address"
            value={streamAddress}
            onChange={(e) => setStreamAddress(e.target.value)}
            placeholder={
              setup?.play?.stream_advertise_address_effective ||
              'Blank: the address you open SoulSync at'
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
  const [stallMeta, setStallMeta] = useState(20);
  const [stallDead, setStallDead] = useState(45);
  const [stallKbps, setStallKbps] = useState(1);
  const [stallEtaDays, setStallEtaDays] = useState(0);
  const [stallAttempts, setStallAttempts] = useState(5);

  useEffect(() => {
    if (acq) {
      setSeedRatio(Number(acq.seed_ratio_goal ?? 0));
      setSeedHours(Number(acq.seed_time_goal_hours ?? 0));
      setSeedRemoveData(acq.seed_remove_data !== false);
      setAutoClearSets(acq.auto_clear_extracted_sets !== false);
      setStallMeta(Number(acq.stall_metadata_minutes ?? 20));
      setStallDead(Number(acq.stall_dead_minutes ?? 45));
      setStallKbps(Number(acq.stall_min_kbps ?? 1));
      setStallEtaDays(Number(acq.stall_max_eta_days ?? 0));
      setStallAttempts(Number(acq.stall_max_attempts ?? 5));
    }
  }, [
    acq?.seed_ratio_goal,
    acq?.seed_time_goal_hours,
    acq?.seed_remove_data,
    acq?.auto_clear_extracted_sets,
    acq?.stall_metadata_minutes,
    acq?.stall_dead_minutes,
    acq?.stall_min_kbps,
    acq?.stall_max_eta_days,
    acq?.stall_max_attempts,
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
        title="Stuck downloads"
        hint="A torrent that stops moving is removed from the client, that release is never grabbed again for the game, and the next one is tried. Its data goes too only when it was dead, not just slow, and nothing else uses it. Time SoulSync isn't running never counts. 0 turns a rule off."
      >
        <Row
          label="No metadata after (minutes)"
          htmlFor="games-stall-meta"
          help="A magnet that hasn't found its torrent's metadata by then is dead."
          field
        >
          <NumberField
            id="games-stall-meta"
            min={0}
            step={5}
            value={stallMeta}
            onChange={(e) => setStallMeta(Math.max(0, Number(e.target.value) || 0))}
          />
        </Row>
        <Row
          label="Dead or too slow after (minutes)"
          htmlFor="games-stall-dead"
          help="No seeds or peers, or too slow on average, for this long. A torrent with peers and data coming in is never given up on."
          field
        >
          <NumberField
            id="games-stall-dead"
            min={0}
            step={5}
            value={stallDead}
            onChange={(e) => setStallDead(Math.max(0, Number(e.target.value) || 0))}
          />
        </Row>
        <Row
          label="Too slow under (KB/s)"
          htmlFor="games-stall-kbps"
          help="Averaged over the whole stretch, so a trickle doesn't keep a dead torrent alive."
          field
        >
          <NumberField
            id="games-stall-kbps"
            min={0}
            step={1}
            value={stallKbps}
            onChange={(e) => setStallKbps(Math.max(0, Number(e.target.value) || 0))}
          />
        </Row>
        <Row
          label="Too slow if it would take over (days)"
          htmlFor="games-stall-eta"
          help="At its average speed, with no peers to count on. 0 = off (the default); never for a full set."
          field
        >
          <NumberField
            id="games-stall-eta"
            min={0}
            step={1}
            value={stallEtaDays}
            onChange={(e) => setStallEtaDays(Math.max(0, Number(e.target.value) || 0))}
          />
        </Row>
        <Row
          label="Releases to try per search"
          htmlFor="games-stall-attempts"
          help="After this many stuck releases the game goes back to the wishlist, waiting for a new release. The next scheduled search tries again."
          field
        >
          <NumberField
            id="games-stall-attempts"
            min={0}
            max={50}
            step={1}
            value={stallAttempts}
            onChange={(e) => setStallAttempts(Math.max(0, Number(e.target.value) || 0))}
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
              stall_metadata_minutes: stallMeta,
              stall_dead_minutes: stallDead,
              stall_min_kbps: stallKbps,
              stall_max_eta_days: stallEtaDays,
              stall_max_attempts: stallAttempts,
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
  const [streamRes, setStreamRes] = useState('1080');
  const [highQuality, setHighQuality] = useState(false);
  const [enhanced, setEnhanced] = useState(true);
  const [intro, setIntro] = useState(true);

  useEffect(() => {
    if (acq) {
      setRegionOrder(acq.region_preference_order || 'USA,World,Europe,Japan');
      setDiscFormat(acq.disc_format_preference || 'chd');
    }
    if (play) {
      setMaxSessions(play.max_concurrent_sessions ?? 2);
      setRunAhead(play.default_run_ahead_tier1 ?? true);
      setStreamRes(String(play.stream_resolution ?? 1080));
      setHighQuality(play.high_quality_stream ?? false);
      setEnhanced(play.enhanced_graphics ?? true);
      setIntro(play.console_intro ?? true);
    }
  }, [
    acq?.region_preference_order,
    acq?.disc_format_preference,
    play?.max_concurrent_sessions,
    play?.default_run_ahead_tier1,
    play?.stream_resolution,
    play?.high_quality_stream,
    play?.enhanced_graphics,
    play?.console_intro,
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
          label="Stream quality"
          htmlFor="games-stream-res"
          help="The picture a game streams at, and the bandwidth it takes. 1080p suits most screens and connections; 720p for a slow connection or a phone."
          field
        >
          <Select
            id="games-stream-res"
            value={streamRes}
            onChange={(e) => setStreamRes(e.target.value)}
            options={[
              { value: '720', label: highQuality ? '720p · 16 Mbps' : '720p · 8 Mbps' },
              {
                value: '1080',
                label: highQuality ? '1080p · 35 Mbps' : '1080p · 15 Mbps (recommended)',
              },
              { value: '1440', label: highQuality ? '1440p · 55 Mbps' : '1440p · 25 Mbps' },
            ]}
          />
        </Row>
        <Row
          label="High bitrate streaming"
          htmlFor="games-high-quality"
          help="Raise the video bitrate ceiling for new sessions on all devices. Best on a fast home network. NVIDIA GPUs use a higher quality preset. Turn off if frames drop."
        >
          <Switch
            id="games-high-quality"
            checked={highQuality}
            onChange={(e) => setHighQuality(e.target.checked)}
          />
        </Row>
        <Row
          label="Enhanced 3D graphics"
          htmlFor="games-enhanced"
          help="3D games (PlayStation, N64, PS2, Dreamcast, GameCube, PSP) draw sharper than the console did, matched to the stream quality, and PlayStation polygons stop wobbling. Off draws them at the console's own resolution."
        >
          <Switch
            id="games-enhanced"
            checked={enhanced}
            onChange={(e) => setEnhanced(e.target.checked)}
          />
        </Row>
        <Row
          label="Console start-up intro"
          htmlFor="games-intro"
          help="Play the console's own start-up (the PlayStation logo, the PS2 towers) before the game, as the real console does. Off goes straight to the game."
        >
          <Switch id="games-intro" checked={intro} onChange={(e) => setIntro(e.target.checked)} />
        </Row>
        <Row
          label="Stream encode profile"
          help="H.264 with no B-frames, encoded on the GPU where there is one (NVIDIA, AMD, Intel), 10 ms Opus audio for players, and AAC for watchers."
        >
          <Tag accent>H.264 · 0 B-frames</Tag>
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
              stream_resolution: Number(streamRes) || 1080,
              high_quality_stream: highQuality,
              enhanced_graphics: enhanced,
              console_intro: intro,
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

function GamesPathField({
  id,
  value,
  savedValue,
  onChange,
  onCommit,
  placeholder,
  label,
  role,
  warn,
}: {
  id: string;
  value: string;
  savedValue: string;
  onChange: (next: string) => void;
  onCommit: (next: string) => void;
  placeholder: string;
  label: string;
  role?: 'input' | 'existing';
  warn?: string | null;
}) {
  const [locked, setLocked] = useState(true);
  const inputRef = useRef<HTMLInputElement | null>(null);

  return (
    <PathField
      id={id}
      value={value}
      onChange={onChange}
      placeholder={placeholder}
      locked={locked}
      onLock={(next) => {
        setLocked(next);
        if (!next) setTimeout(() => inputRef.current?.focus(), 0);
      }}
      check={warn ? { tone: 'warn', text: warn } : undefined}
      onCheck={(answer) => folderChecks.set(id, answer)}
      inputProps={{
        ...checkAttrs('games', label, role),
        ref: inputRef,
        onBlur: (event) => {
          const trimmed = event.currentTarget.value.trim();
          if (trimmed !== savedValue) {
            onCommit(trimmed);
          }
        },
      }}
    />
  );
}

function SharedDownloadFolderRow({ store }: { store: SettingsStore }) {
  const settings = useSettings(store);
  const download = text(settings.soulseek?.download_path) || './downloads';
  return (
    <Row
      wide
      label="Download folder, shared with Music"
      htmlFor="games-download-path"
      help="Point this at the same folder as your slskd, torrent and usenet clients."
      more="It is the same setting as the Music and Video download folder, so it is locked here too: change it and Music/Video change with it. Each folder gets a live check under it: whether SoulSync can write there and how much room is left."
    >
      <LibPath
        store={store}
        id="games-download-path"
        check={checkAttrs('games', 'Download folder', 'input')}
        placeholder="./downloads"
        value={download}
        onChange={(v) => store.set('soulseek', 'download_path', v)}
      />
    </Row>
  );
}

export function GamesLibraryFolders({
  store,
  open = false,
}: {
  store?: SettingsStore;
  open?: boolean;
}) {
  const snap = useGamesSettings(open);
  const folders = snap.setup?.folders;
  const play = snap.setup?.play;

  const [libDir, setLibDir] = useState('');
  const [importDir, setImportDir] = useState('');
  const [biosDir, setBiosDir] = useState('');
  const [coresDir, setCoresDir] = useState('');
  const [savesDir, setSavesDir] = useState('');
  const [datDir, setDatDir] = useState('');

  useEffect(() => {
    if (folders) {
      setLibDir(folders.library_folder ?? '');
      setImportDir(folders.import_folder ?? '');
      setBiosDir(folders.bios_folder ?? '');
      setDatDir(folders.dat_folder ?? '');
    }
    if (play) {
      setCoresDir(play.cores_folder ?? '');
      setSavesDir(play.saves_folder ?? '');
    }
    if (open && snap.loaded) {
      refreshChecks('games');
    }
  }, [
    open,
    snap.loaded,
    folders?.library_folder,
    folders?.import_folder,
    folders?.bios_folder,
    folders?.dat_folder,
    play?.cores_folder,
    play?.saves_folder,
  ]);

  if (!open) return null;

  const commitField = (field: string, value: string) => {
    void gamesSettingsStore.save({ [field]: value }).then((ok) => {
      if (ok) refreshChecks('games');
    });
  };

  const looksSwapped =
    /(?:^|[/\\])bios[/\\]?$/i.test(libDir.trim()) ||
    /(?:^|[/\\])roms?[/\\]?$/i.test(biosDir.trim());
  const biosWithFiles = (snap.biosChecklist?.systems ?? snap.bios).filter(
    (b) => b.files.length > 0,
  );
  const biosReadyCount = biosWithFiles.filter((b) => b.ready).length;

  const swapFolders = () => {
    const prevLib = libDir;
    const prevBios = biosDir;
    setLibDir(prevBios);
    setBiosDir(prevLib);
    void gamesSettingsStore
      .save({ library_folder: prevBios.trim(), bios_folder: prevLib.trim() })
      .then((ok) => {
        if (ok) refreshChecks('games');
      });
  };

  return (
    <div className={s.cards} data-games-settings="library-folders">
      {looksSwapped ? (
        <Note
          action={
            <Btn small kind="primary" onClick={swapFolders}>
              Swap Library &amp; BIOS folders
            </Btn>
          }
        >
          <strong>Double-check your folder paths:</strong> Your Games library folder looks like a
          BIOS folder (or your BIOS folder looks like a ROMs folder). Click Swap to fix them.
        </Note>
      ) : null}

      <SectionLabel
        title="Where downloads arrive"
        hint="Files land here first, then are DAT hash-verified and filed into your Games library below"
      />
      <Card>
        {store ? <SharedDownloadFolderRow store={store} /> : null}
        <Row
          wide
          label="Import folder"
          htmlFor="games-import-folder-setting"
          help="Optional. ROMs or disc images dropped here show on the Games Import page."
          more="They're hash-verified against No-Intro & Redump DAT catalogs and filed into your Games library with your naming template, exactly like a download. Keep it apart from the download folder."
        >
          <GamesPathField
            id="games-import-folder-setting"
            label="Import folder"
            role="input"
            value={importDir}
            savedValue={(folders?.import_folder ?? '').trim()}
            onChange={setImportDir}
            onCommit={(val) => commitField('import_folder', val)}
            placeholder="/app/games/import"
          />
        </Row>
      </Card>

      <SectionLabel
        title="Libraries"
        hint="Where verified ROMs, BIOS files, downloaded cores, and per-profile saves live"
      />
      <Card
        actions={
          biosWithFiles.length > 0 ? (
            <Btn small kind="ghost" onClick={() => nav.go('library', 'emulation')}>
              Open Emulation &amp; BIOS ({biosReadyCount}/{biosWithFiles.length} ready)
            </Btn>
          ) : undefined
        }
      >
        <Row
          wide
          label="Games library folder (ROMs)"
          htmlFor="games-lib-folder"
          help="Where SoulSync stores verified ROMs and disc images organized by console."
          warn={snap.loaded && !libDir.trim() ? 'No Games library folder is set yet.' : undefined}
        >
          <GamesPathField
            id="games-lib-folder"
            label="Games library folder"
            value={libDir}
            savedValue={(folders?.library_folder ?? '').trim()}
            onChange={setLibDir}
            onCommit={(val) => commitField('library_folder', val)}
            placeholder="/app/games/roms"
          />
        </Row>
        <Row
          wide
          label="BIOS root folder"
          htmlFor="games-bios-folder"
          help={
            snap.biosChecklist
              ? snap.biosChecklist.folder_reachable
                ? `Reachable · ${biosReadyCount} of ${biosWithFiles.length} BIOS consoles verified. Put BIOS dumps directly in this folder, per-system subfolders, or .zips.`
                : snap.biosChecklist.configured
                  ? 'Configured path is not reachable from the SoulSync server — check mounts/permissions.'
                  : 'Place self-dumped BIOS files here (root, per-system subfolder, or .zip). SoulSync verifies by hash and never downloads BIOS files.'
              : 'Place self-dumped BIOS files here (root, per-system subfolder, or .zip). SoulSync verifies by hash and never downloads BIOS files.'
          }
        >
          <GamesPathField
            id="games-bios-folder"
            label="BIOS root folder"
            role="existing"
            value={biosDir}
            savedValue={(folders?.bios_folder ?? '').trim()}
            onChange={setBiosDir}
            onCommit={(val) => commitField('bios_folder', val)}
            placeholder="/app/games/bios"
          />
        </Row>
        <Row
          wide
          label="Cores folder"
          htmlFor="games-cores-folder"
          help="Optional — SoulSync stores downloaded cores in config/games_cores automatically unless you override it here."
        >
          <GamesPathField
            id="games-cores-folder"
            label="Cores folder"
            value={coresDir}
            savedValue={(play?.cores_folder ?? '').trim()}
            onChange={setCoresDir}
            onCommit={(val) => commitField('cores_folder', val)}
            placeholder="Automatic (config/games_cores)"
          />
        </Row>
        <Row
          wide
          label="Saves & states folder"
          htmlFor="games-saves-folder"
          help="Optional — SoulSync stores per-profile SRAM and save states in config/games_saves automatically unless you override it here."
        >
          <GamesPathField
            id="games-saves-folder"
            label="Saves folder"
            value={savesDir}
            savedValue={(play?.saves_folder ?? '').trim()}
            onChange={setSavesDir}
            onCommit={(val) => commitField('saves_folder', val)}
            placeholder="Automatic (config/games_saves)"
          />
        </Row>
        <Row
          wide
          label="Custom DAT folder (optional)"
          htmlFor="games-dat-folder"
          help="Standard DAT catalogs ship with SoulSync; point here only to ingest extra DATs."
        >
          <GamesPathField
            id="games-dat-folder"
            label="Custom DAT folder"
            role="existing"
            value={datDir}
            savedValue={(folders?.dat_folder ?? '').trim()}
            onChange={setDatDir}
            onCommit={(val) => commitField('dat_folder', val)}
            placeholder="Optional"
          />
        </Row>
      </Card>
    </div>
  );
}

const GAME_TEMPLATE_PH = '$system/$rom';

function applyGameColonRule(text: string, rule: string): string {
  switch (rule) {
    case 'space':
      return text.replace(/:\s*/g, ' ');
    case 'dash':
      return text.replace(/:\s*/g, '- ');
    case 'space_dash':
      return text.replace(/:\s*/g, ' - ');
    case 'underscore':
      return text.replace(/:\s*/g, '_');
    default:
      return text.replace(/:/g, '');
  }
}

function renderGameTemplatePreview(
  tpl: string,
  colonRule: string,
  sample: {
    system: string;
    system_name: string;
    game: string;
    title: string;
    region: string;
    revision: string;
    rom: string;
  },
): { folders: string[]; file: string } {
  const raw = (tpl || '').trim() || GAME_TEMPLATE_PH;
  const vars: Record<string, string> = {
    $system_name: applyGameColonRule(sample.system_name, colonRule),
    $system: sample.system,
    $game: applyGameColonRule(sample.game, colonRule),
    $title: applyGameColonRule(sample.title, colonRule),
    $region: sample.region,
    $revision: sample.revision,
    $rom: applyGameColonRule(sample.rom, colonRule),
  };
  let out = raw;
  for (const [k, v] of Object.entries(vars)) {
    out = out.split(k).join(v);
  }
  const parts = out
    .replace(/\\/g, '/')
    .split('/')
    .map((p) => p.trim())
    .filter(Boolean);
  if (parts.length === 0) return { folders: [sample.system], file: vars.$rom };
  return { folders: parts.slice(0, -1), file: parts[parts.length - 1] };
}

export function GamesLibraryNaming({ open = false }: { open?: boolean }) {
  const snap = useGamesSettings(open);
  const acq = snap.setup?.acquisition;

  const [template, setTemplate] = useState(GAME_TEMPLATE_PH);
  const [colonRule, setColonRule] = useState('delete');

  useEffect(() => {
    if (acq) {
      setTemplate(acq.organization_template || GAME_TEMPLATE_PH);
      setColonRule(acq.colon_replacement || 'delete');
    }
  }, [acq?.organization_template, acq?.colon_replacement]);

  if (!open) return null;

  const commitTemplate = () => {
    const next = template.trim() || GAME_TEMPLATE_PH;
    if (next !== template) setTemplate(next);
    if (next !== (acq?.organization_template || GAME_TEMPLATE_PH)) {
      void gamesSettingsStore.save({ organization_template: next });
    }
  };

  const changeColon = (next: string) => {
    setColonRule(next);
    void gamesSettingsStore.save({ colon_replacement: next });
  };

  const resetDefaults = () => {
    setTemplate(GAME_TEMPLATE_PH);
    setColonRule('delete');
    void gamesSettingsStore.save({
      organization_template: GAME_TEMPLATE_PH,
      colon_replacement: 'delete',
    });
  };

  const romPreview = renderGameTemplatePreview(template, colonRule, {
    system: 'snes',
    system_name: 'Super Nintendo',
    game: 'Legend of Zelda: A Link to the Past (USA)',
    title: 'Legend of Zelda: A Link to the Past',
    region: 'USA',
    revision: 'Rev 1',
    rom: 'Legend of Zelda: A Link to the Past (USA).sfc',
  });

  const discPreview = renderGameTemplatePreview(template, colonRule, {
    system: 'psx',
    system_name: 'Sony PlayStation',
    game: 'Final Fantasy VII (USA)',
    title: 'Final Fantasy VII',
    region: 'USA',
    revision: 'Disc 1',
    rom: 'Final Fantasy VII (USA) (Disc 1).chd',
  });

  return (
    <div className={s.cards} data-games-settings="library-naming">
      <SectionLabel
        title="Path templates"
        hint="Folders split on /, the last part is the file name"
        action={
          <Btn kind="ghost" small icon="undo" onClick={resetDefaults}>
            Reset to defaults
          </Btn>
        }
      />
      <Card>
        <Row
          stack
          label="Game ROM path template"
          htmlFor="games-org-template"
          help="Filled in with Legend of Zelda: A Link to the Past (USA) as the example."
          more="Variables: $system (snes), $system_name (Super Nintendo), $game, $title, $region (USA), $revision (Rev 1), $rom (canonical DAT filename with extension)."
        >
          <div onBlur={commitTemplate}>
            <TemplateField
              id="games-org-template"
              value={template}
              onChange={setTemplate}
              placeholder={GAME_TEMPLATE_PH}
              preview={romPreview}
            />
          </div>
        </Row>

        <Row
          label="Colons in titles"
          htmlFor="games-colon-rule"
          help="File systems don't allow a colon, so it is replaced in game titles and folder names."
        >
          <Select
            id="games-colon-rule"
            value={colonRule}
            onChange={(e) => changeColon(e.target.value)}
            options={[
              { value: 'delete', label: 'Delete (Legend of Zelda A Link to the Past)' },
              { value: 'space', label: 'Space (Legend of Zelda A Link to the Past)' },
              {
                value: 'space_dash',
                label: 'Space dash space (Legend of Zelda - A Link to the Past)',
              },
              { value: 'dash', label: 'Dash (Legend of Zelda- A Link to the Past)' },
              { value: 'underscore', label: 'Underscore (Legend of Zelda_A Link to the Past)' },
            ]}
          />
        </Row>

        <Row
          label="Disc & multi-disc layout"
          help={`Multi-disc games (e.g. ${discPreview.folders.join('/')}/${discPreview.file}) automatically get a unified .m3u playlist alongside their discs so memory-card saves stay shared.`}
        >
          <Tag accent>Automatic .m3u</Tag>
        </Row>

        <Row
          label="Verified-only canonical DAT names"
          help="Unverified dumps, hacks, bad dumps and fan translations are classified separately and never filed under canonical DAT names."
        >
          <Tag accent>Enforced</Tag>
        </Row>
      </Card>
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

export function GamesLibraryImport({ open = false }: { open?: boolean }) {
  const snap = useGamesSettings(open);
  const savedSkip = snap.setup?.acquisition?.scan_exclusions ?? '';
  const [skip, setSkip] = useState(savedSkip);
  useEffect(() => setSkip(savedSkip), [savedSkip]);
  if (!open) return null;
  const commitSkip = () => {
    if (skip.trim() !== savedSkip.trim())
      void gamesSettingsStore.save({ scan_exclusions: skip.trim() });
  };
  const datSystems = snap.setup?.dat?.systems ?? [];
  return (
    <div className={s.cards} data-games-settings="library-import">
      <Card
        title="DAT verification & ROM import"
        hint="Every imported or downloaded ROM is hashed (SHA-1 / MD5 / CRC32) against shipped No-Intro and Redump DAT catalogs before filing."
      >
        <Row
          label="Shipped DAT catalogs"
          help="Included automatically with SoulSync — no external DAT accounts required."
        >
          <Tag accent={datSystems.length > 0}>
            {datSystems.length > 0 ? `${datSystems.length} systems loaded` : 'Ready'}
          </Tag>
        </Row>
        <Row
          label="Strict hash verification"
          help="Bad dumps, hacks, trained ROMs and fan translations are classified separately and never filed as verified retail dumps."
        >
          <Tag accent>Enforced</Tag>
        </Row>
        <Row
          stack
          label="Skip during scans"
          htmlFor="games-scan-exclusions"
          help="Artwork, video, manual and NAS folders (images, videos, manuals, @eaDir, #recycle) and picture, video and document files are always skipped. Add your own here, separated by commas."
          more="A folder name (extras), a path pattern from the scanned folder (snes/media/*), or an extension (.lnk). Skipped files are never opened, moved or counted."
        >
          <TextField
            id="games-scan-exclusions"
            full
            value={skip}
            onChange={(e) => setSkip(e.target.value)}
            onBlur={commitSkip}
            placeholder="extras, snes/beta, .lnk"
          />
        </Row>
        <Row
          label="Emulator cores & BIOS files"
          help="Download libretro cores and verify or upload your own console BIOS dumps."
        >
          <Btn small kind="ghost" onClick={() => nav.go('library', 'emulation')}>
            Open Emulation &amp; BIOS
          </Btn>
        </Row>
      </Card>
    </div>
  );
}

function biosStatusLabel(status: string): string {
  switch (status) {
    case 'verified':
      return 'Verified';
    case 'not_required':
      return 'Optional';
    case 'present_but_wrong':
      return 'Wrong hash';
    case 'folder_unreachable':
      return 'Folder unset';
    default:
      return 'Missing';
  }
}

/**
 * The game host: the program that runs a game and streams it (play is
 * server-hosted). The Docker image has it built in; a Windows server installs
 * the build made for its own version here, in one click.
 */
function GameHostCard() {
  const [host, setHost] = useState<GameHostStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const load = () => {
    fetchGameHost()
      .then((h) => {
        setHost(h);
        setError(null);
      })
      .catch((e: unknown) =>
        setError(e instanceof Error ? e.message : "Couldn't check the game host."),
      );
  };
  useEffect(load, []);
  const install = () => {
    setBusy(true);
    setError(null);
    installGameHost()
      .then(setHost)
      .catch((e: unknown) => setError(e instanceof Error ? e.message : 'The install failed.'))
      .finally(() => setBusy(false));
  };
  const ready = Boolean(host?.installed) && !host?.outdated;
  return (
    <Card
      title="Game host"
      hint="Runs each game on this server and streams it to your screen. Play needs it."
      actions={
        <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
          <Tag accent={ready}>
            {!host
              ? 'Checking…'
              : !host.installed
                ? 'Not installed'
                : host.outdated
                  ? 'Update ready'
                  : 'Ready'}
          </Tag>
          {host?.can_install && (!host.installed || host.outdated) ? (
            <Btn small kind="primary" busy={busy} onClick={install}>
              {busy ? 'Installing…' : host.installed ? 'Update game host' : 'Install game host'}
            </Btn>
          ) : null}
          <Btn small onClick={load}>
            Recheck
          </Btn>
        </div>
      }
    >
      <div
        style={{
          padding: '12px 16px 16px',
          fontSize: 12.5,
          color: 'var(--text-secondary)',
          lineHeight: 1.5,
        }}
      >
        {error ? (
          <span role="alert" style={{ color: 'var(--danger)' }}>
            {error}
          </span>
        ) : !host ? (
          'Checking for the game host…'
        ) : ready ? (
          host.vulkan === false ? (
            "Ready: games play on this server. It has no Vulkan, so Xbox 360 games can't start and PS3 and Xbox games draw through OpenGL."
          ) : (
            'Ready: games play on this server.'
          )
        ) : host.installed && host.outdated ? (
          host.installed_fingerprint ? (
            'This game host was built for another version of SoulSync. Update it so the two match.'
          ) : (
            "This game host's version can't be checked (it was built by hand or before versions were stamped). Update it to the one made for this SoulSync."
          )
        ) : host.can_install ? (
          'Install downloads the game host built for this version of SoulSync (about 60 MB) and checks it before putting it in place.'
        ) : (
          "This server can't install it in one click. The Docker image has it built in; on Linux, build it with make in services/emu_host."
        )}
      </div>
    </Card>
  );
}

/**
 * One-click Remote Streaming Bridge + PC/Steam (Sunshine/Apollo) & PS5/PS4 (Chiaki)
 * host setup & launcher. Admin-only: non-admin profiles never see or launch these
 * hosts, though they can watch an admin's live stream (watch-only, no co-op/handoff).
 */
function RemoteBridgeCard() {
  const [bridge, setBridge] = useState<RemoteBridgeStatus | null>(null);
  const [hosts, setHosts] = useState<RemoteGameHost[]>([]);
  const [discovered, setDiscovered] = useState<RemoteDiscoveredHost[]>([]);
  const [busyInstall, setBusyInstall] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [newKind, setNewKind] = useState<RemoteHostKind>('moonlight');
  const [newHost, setNewHost] = useState('');
  const [newName, setNewName] = useState('');
  const [newMac, setNewMac] = useState('');

  const [pairId, setPairId] = useState<string | null>(null);
  const [pairPin, setPairPin] = useState('');
  const [pairPsn, setPairPsn] = useState('');
  const [pairing, setPairing] = useState(false);

  const [appsByHost, setAppsByHost] = useState<Record<string, RemoteApp[]>>({});

  const load = () => {
    fetchRemoteBridgeStatus()
      .then(setBridge)
      .catch((e: unknown) =>
        setError(e instanceof Error ? e.message : "Couldn't check the remote bridge."),
      );
    fetchRemoteHosts()
      .then((r) => setHosts(r.hosts))
      .catch(() => undefined);
  };
  useEffect(load, []);

  const onInstall = () => {
    setBusyInstall(true);
    setError(null);
    installRemoteBridge()
      .then((b) => {
        setBridge(b);
        setNotice('Remote streaming bridge installed.');
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : 'Bridge install failed.'))
      .finally(() => setBusyInstall(false));
  };

  const onScan = () => {
    setScanning(true);
    setError(null);
    discoverRemoteHosts('all', 1.5)
      .then((r) => {
        setDiscovered(r.discovered);
        if (r.discovered.length === 0) {
          setNotice('No Sunshine/Apollo PCs or PlayStation consoles answered on this LAN.');
        } else {
          setNotice(`Found ${r.discovered.length} remote host(s) on your LAN.`);
        }
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : 'LAN scan failed.'))
      .finally(() => setScanning(false));
  };

  const onAdd = async (
    kind: RemoteHostKind,
    host: string,
    name = '',
    mac = '',
    metadata?: Record<string, unknown>,
  ) => {
    setError(null);
    try {
      await addRemoteHost({
        kind,
        host: host.trim(),
        name: name.trim(),
        mac_address: mac.trim(),
        metadata,
      });
      setNewHost('');
      setNewName('');
      setNewMac('');
      load();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : 'Could not add remote host.');
    }
  };

  const onPair = async (h: RemoteGameHost) => {
    setPairing(true);
    setError(null);
    try {
      await pairRemoteHost(h.id, {
        pin: pairPin.trim(),
        ...(h.kind === 'chiaki' ? { psn_account_id: pairPsn.trim() } : {}),
      });
      setPairId(null);
      setPairPin('');
      setPairPsn('');
      setNotice(`Paired ${h.name}.`);
      load();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : 'Pairing failed.');
    } finally {
      setPairing(false);
    }
  };

  const onWake = async (h: RemoteGameHost) => {
    setError(null);
    try {
      await wakeRemoteHost(h.id);
      setNotice(`Sent wake signal to ${h.name}.`);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : 'Wake failed.');
    }
  };

  const onLoadApps = async (h: RemoteGameHost) => {
    setError(null);
    try {
      const res = await fetchRemoteHostApps(h.id);
      setAppsByHost((prev) => ({ ...prev, [h.id]: res.apps }));
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : 'Could not load apps from host.');
    }
  };

  const onLaunch = async (h: RemoteGameHost, app?: RemoteApp) => {
    setError(null);
    try {
      const res = await startRemoteSession(h.id, {
        app_id: app?.id,
        app_title: app?.title,
        wake: true,
      });
      window.location.assign(appURL(`/games/play/${encodeURIComponent(res.session.session_id)}`));
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : 'Could not start remote stream.');
    }
  };

  const ready = Boolean(bridge?.installed) && !bridge?.outdated;
  return (
    <Card
      title="Remote play bridges (PC / Steam & PS5 / PS4)"
      hint="Stream games from your Sunshine/Apollo PC or PlayStation 5/4 through SoulSync's WebRTC player with zero re-encoding. Admin-only to configure and drive; non-admin profiles can watch live streams without co-op or handoff."
      actions={
        <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
          <Tag accent={ready}>
            {!bridge
              ? 'Checking…'
              : !bridge.installed
                ? 'Bridge not installed'
                : bridge.outdated
                  ? 'Update ready'
                  : 'Bridge ready'}
          </Tag>
          {bridge?.caps?.moonlight ? <Tag accent>PC / Steam</Tag> : null}
          {bridge?.caps?.chiaki ? <Tag accent>PS5 / PS4</Tag> : null}
          {bridge?.can_install && (!bridge.installed || bridge.outdated) ? (
            <Btn small kind="primary" busy={busyInstall} onClick={onInstall}>
              {busyInstall
                ? 'Installing…'
                : bridge.installed
                  ? 'Update remote bridge'
                  : 'Install remote bridge'}
            </Btn>
          ) : null}
          <Btn small busy={scanning} onClick={onScan}>
            {scanning ? 'Scanning…' : 'Scan LAN'}
          </Btn>
        </div>
      }
    >
      <div
        style={{
          padding: '12px 16px 16px',
          display: 'flex',
          flexDirection: 'column',
          gap: 12,
          fontSize: 12.5,
          color: 'var(--text-secondary)',
        }}
      >
        {error ? (
          <span role="alert" style={{ color: 'var(--danger)' }}>
            {error}
          </span>
        ) : null}
        {notice ? <span>{notice}</span> : null}

        {discovered.length > 0 ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            <strong style={{ color: 'var(--text-primary)' }}>Found on your LAN</strong>
            {discovered.map((d) => (
              <div
                key={`${d.kind}-${d.host}`}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 8,
                }}
              >
                <span>
                  {d.name} ({d.kind === 'moonlight' ? 'PC / Steam' : d.host_type || 'PS5'}) ·{' '}
                  <code>{d.host}</code>
                </span>
                {d.saved_id ? (
                  <Tag accent={Boolean(d.paired)}>{d.paired ? 'Paired' : 'Saved'}</Tag>
                ) : (
                  <Btn
                    small
                    onClick={() =>
                      void onAdd(
                        d.kind,
                        d.host,
                        d.name,
                        d.mac_address || '',
                        d.host_type ? { host_type: d.host_type } : undefined,
                      )
                    }
                  >
                    Add
                  </Btn>
                )}
              </div>
            ))}
          </div>
        ) : null}

        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
          <Select
            aria-label="Remote host type"
            value={newKind}
            onChange={(e) => setNewKind(e.target.value as RemoteHostKind)}
          >
            <option value="moonlight">PC / Steam (Sunshine / Apollo)</option>
            <option value="chiaki">PlayStation 5 / 4 (Remote Play)</option>
          </Select>
          <TextField
            aria-label="Host IP or hostname"
            placeholder="192.168.1.50"
            value={newHost}
            onChange={(e) => setNewHost(e.target.value)}
          />
          <TextField
            aria-label="Display name"
            placeholder="Gaming PC or Living Room PS5"
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
          />
          {newKind === 'moonlight' ? (
            <TextField
              aria-label="MAC address (optional for Wake-on-LAN)"
              placeholder="MAC (optional)"
              value={newMac}
              onChange={(e) => setNewMac(e.target.value)}
            />
          ) : null}
          <Btn
            small
            kind="primary"
            disabled={!newHost.trim()}
            onClick={() => void onAdd(newKind, newHost, newName, newMac)}
          >
            Add host
          </Btn>
        </div>

        {hosts.length > 0 ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {hosts.map((h) => (
              <div
                key={h.id}
                style={{
                  border: '1px solid var(--border-subtle)',
                  borderRadius: 8,
                  padding: '10px 12px',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 8,
                }}
              >
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    flexWrap: 'wrap',
                    gap: 8,
                  }}
                >
                  <span>
                    <strong style={{ color: 'var(--text-primary)' }}>{h.name}</strong>{' '}
                    <Tag>
                      {h.kind === 'moonlight'
                        ? 'PC / Steam'
                        : String(h.metadata?.host_type || 'PS5')}
                    </Tag>{' '}
                    <Tag accent={h.paired}>{h.paired ? 'Paired' : 'Not paired'}</Tag>{' '}
                    <code>{h.host}</code>
                  </span>
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                    {!h.paired ? (
                      <Btn
                        small
                        kind="primary"
                        onClick={() => setPairId(pairId === h.id ? null : h.id)}
                      >
                        Pair
                      </Btn>
                    ) : (
                      <>
                        <Btn small onClick={() => void onWake(h)}>
                          Wake
                        </Btn>
                        {h.kind === 'moonlight' ? (
                          <Btn small onClick={() => void onLoadApps(h)}>
                            Apps
                          </Btn>
                        ) : (
                          <Btn small kind="primary" onClick={() => void onLaunch(h)}>
                            Play
                          </Btn>
                        )}
                      </>
                    )}
                    <Btn small kind="ghost" onClick={() => void deleteRemoteHost(h.id).then(load)}>
                      Remove
                    </Btn>
                  </div>
                </div>

                {pairId === h.id ? (
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
                    <TextField
                      aria-label="Pairing PIN"
                      placeholder={
                        h.kind === 'moonlight' ? '4-digit Sunshine PIN' : '8-digit PS5/PS4 PIN'
                      }
                      value={pairPin}
                      onChange={(e) => setPairPin(e.target.value)}
                    />
                    {h.kind === 'chiaki' ? (
                      <TextField
                        aria-label="PSN Account ID"
                        placeholder="PSN Account ID (base64 or decimal)"
                        value={pairPsn}
                        onChange={(e) => setPairPsn(e.target.value)}
                      />
                    ) : null}
                    <Btn
                      small
                      kind="primary"
                      busy={pairing}
                      disabled={!pairPin.trim()}
                      onClick={() => void onPair(h)}
                    >
                      {pairing ? 'Pairing…' : 'Confirm PIN'}
                    </Btn>
                  </div>
                ) : null}

                {appsByHost[h.id]?.length ? (
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                    {appsByHost[h.id].map((app) => (
                      <Btn key={app.id} small onClick={() => void onLaunch(h, app)}>
                        Play {app.title}
                      </Btn>
                    ))}
                  </div>
                ) : null}
              </div>
            ))}
          </div>
        ) : (
          <span>No PC or PlayStation hosts added yet. Click Scan LAN or add an IP above.</span>
        )}
      </div>
    </Card>
  );
}

export function GamesEmulationAndBios({ open = false }: { open?: boolean }) {
  const snap = useGamesSettings(open);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [dragging, setDragging] = useState(false);
  const [coreFilter, setCoreFilter] = useState<'all' | 'installed' | 'missing'>('all');
  const [picked, setPicked] = useState<Set<string>>(() => new Set());

  if (!open) return null;

  const checklist = snap.biosChecklist;
  const biosSystems = (checklist?.systems ?? snap.bios).filter((b) => b.files.length > 0);
  const readyCount = biosSystems.filter((b) => b.ready).length;
  const unrecognized = checklist?.unrecognized_files ?? [];
  const biosConfigured = Boolean(checklist?.configured ?? snap.setup?.folders?.bios_folder);
  const biosReachable = Boolean(checklist?.folder_reachable);

  const handleFiles = (list: FileList | null) => {
    if (!list || list.length === 0) return;
    void gamesSettingsStore.uploadBios(Array.from(list));
  };

  const chdman = snap.chdman;

  return (
    <div className={s.cards} data-games-settings="library-emulation">
      <GameHostCard />
      <RemoteBridgeCard />
      <Card
        title="Disc tools (chdman)"
        hint="Verifies compressed .chd disc images (PlayStation, PS2, Dreamcast, Saturn, Sega CD, PSP) against Redump DATs and converts loose ISO/BIN discs into lossless CHD."
        actions={
          <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
            <Tag accent={Boolean(chdman?.installed)}>
              {chdman
                ? chdman.installed
                  ? chdman.version
                    ? `Ready · v${chdman.version}`
                    : 'Ready'
                  : 'Not installed'
                : snap.loading
                  ? 'Checking…'
                  : 'Unavailable'}
            </Tag>
            {chdman?.installed && chdman.source ? (
              <Tag>{chdman.source === 'managed' ? 'SoulSync managed' : 'System PATH'}</Tag>
            ) : null}
            {chdman && !chdman.installed && chdman.can_install ? (
              <Btn
                small
                kind="primary"
                busy={snap.installingChdman}
                onClick={() => void gamesSettingsStore.installChdman()}
              >
                {snap.installingChdman ? 'Downloading chdman…' : 'Download chdman'}
              </Btn>
            ) : null}
            <Btn small busy={snap.loading} onClick={() => void gamesSettingsStore.load(true)}>
              Recheck
            </Btn>
          </div>
        }
      >
        <div
          style={{ padding: '12px 16px 16px', display: 'flex', flexDirection: 'column', gap: 10 }}
        >
          <div style={{ fontSize: 12.5, color: 'var(--text-secondary)', lineHeight: 1.5 }}>
            {chdman?.installed
              ? 'chdman is ready — Redump .chd disc verification and ISO/BIN → CHD conversion are enabled automatically.'
              : chdman?.can_install
                ? 'Click Download chdman above to fetch the official MAME release and extract only chdman.exe into config/tools/. Docker installs include mame-tools automatically.'
                : chdman?.install_hint
                  ? `Install mame-tools on this host to enable .chd verification: `
                  : 'Checking whether chdman is available on this server…'}
            {chdman && !chdman.installed && !chdman.can_install && chdman.install_hint ? (
              <code>{chdman.install_hint}</code>
            ) : null}
          </div>
          {snap.chdmanError ? <Note>{snap.chdmanError}</Note> : null}
        </div>
      </Card>

      <Card
        title="BIOS verification"
        hint="SoulSync never downloads or links to BIOS files. Drop your self-dumped BIOS files anywhere inside your BIOS folder (root, system subfolder, or .zip) — or upload them directly below."
        actions={
          <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
            <Tag accent={biosReachable}>
              {biosReachable
                ? `${readyCount} / ${biosSystems.length} ready`
                : biosConfigured && !checklist
                  ? 'Checking BIOS…'
                  : biosConfigured
                    ? 'Folder unreachable'
                    : 'Folder not set'}
            </Tag>
            {checklist?.needs_organize ? (
              <Btn
                small
                busy={snap.organizingBios}
                onClick={() => void gamesSettingsStore.organizeBios()}
              >
                Organize into subfolders
              </Btn>
            ) : null}
            <Btn small busy={snap.loading} onClick={() => void gamesSettingsStore.load(true)}>
              Rescan folder
            </Btn>
            <Btn small kind="ghost" onClick={() => nav.go('library', 'folders')}>
              Change folder
            </Btn>
          </div>
        }
      >
        <div
          style={{ padding: '12px 16px 16px', display: 'flex', flexDirection: 'column', gap: 14 }}
        >
          {snap.setup?.folders?.bios_folder ? (
            <div style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>
              Scanning: <code>{snap.setup.folders.bios_folder}</code>
            </div>
          ) : null}
          <div style={{ fontSize: 12.5, color: 'var(--text-secondary)', lineHeight: 1.5 }}>
            PS3 (RPCS3) needs <code>PS3UPDAT.PUP</code>, the PS3 system software update file.
            Original Xbox (xemu) needs <code>mcpx_1.0.bin</code> (512 bytes) and{' '}
            <code>Complex_4627v1.03.bin</code> (256 KiB or 1 MiB); an <code>xbox_hdd.qcow2</code> is
            optional. These are checked by name, size and header, not by hash, so they show no MD5.
            Xbox 360 (Xenia Edge) needs no BIOS.
          </div>

          <div
            className={`${biosStyles.dropzone} ${dragging ? biosStyles.dropzoneActive : ''} ${
              !biosConfigured ? biosStyles.dropzoneDisabled : ''
            }`}
            role="button"
            tabIndex={biosConfigured ? 0 : -1}
            aria-label="Upload your own BIOS files"
            onClick={() => {
              if (biosConfigured) fileInputRef.current?.click();
            }}
            onKeyDown={(e) => {
              if (!biosConfigured) return;
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                fileInputRef.current?.click();
              }
            }}
            onDragOver={(e) => {
              if (!biosConfigured) return;
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragging(false);
              if (biosConfigured) handleFiles(e.dataTransfer.files);
            }}
          >
            <input
              ref={fileInputRef}
              className={biosStyles.dropInput}
              type="file"
              multiple
              accept=".bin,.rom,.pce,.zip"
              onChange={(e) => {
                handleFiles(e.target.files);
                e.target.value = '';
              }}
            />
            <span className={biosStyles.dropTitle}>
              {snap.uploadingBios
                ? 'Verifying uploaded BIOS files…'
                : biosConfigured
                  ? 'Drop your BIOS files or .zip here — or click to browse'
                  : 'Set your BIOS root folder under Library → Folders → Games first'}
            </span>
            <span className={biosStyles.dropHint}>
              Verified PS1, PS2, PS3, Xbox, Dreamcast, Saturn, Sega CD, DS, GBA &amp; PC Engine
              dumps are filed automatically into the right subfolder.
            </span>
          </div>

          {snap.lastBiosUpload ? (
            <div className={biosStyles.uploadReport}>
              {snap.lastBiosUpload.accepted.map((a) => (
                <div key={`${a.saved_as}-${a.md5}`} className={biosStyles.reportRow}>
                  <span>
                    <Tag accent>Verified</Tag> <strong>{a.uploaded_name}</strong> →{' '}
                    <code>{a.saved_as}</code> ({a.note})
                  </span>
                  <span className={biosStyles.mono}>MD5 {a.md5}</span>
                </div>
              ))}
              {snap.lastBiosUpload.rejected.map((r, i) => (
                <div key={`${r.filename}-${i}`} className={biosStyles.reportRow}>
                  <span>
                    <Tag danger>Rejected</Tag> <strong>{r.filename}</strong> — {r.reason}
                  </span>
                  {r.md5 ? <span className={biosStyles.mono}>MD5 {r.md5}</span> : null}
                </div>
              ))}
            </div>
          ) : null}

          <div className={biosStyles.biosGrid}>
            {biosSystems.map((entry) => {
              const rgb = CONSOLE_BRAND_RGB[entry.system] ?? '139, 92, 246';
              return (
                <div
                  key={entry.system}
                  className={`${biosStyles.biosCard} ${
                    entry.ready
                      ? biosStyles.biosCardReady
                      : entry.status === 'present_but_wrong'
                        ? biosStyles.biosCardWrong
                        : ''
                  }`}
                  style={{ '--console-rgb': rgb } as CSSProperties}
                >
                  <div className={biosStyles.cardBanner}>
                    <ConsoleWordmark code={entry.system} className={biosStyles.brandLogo} />
                    <div className={biosStyles.bannerRight}>
                      <Tag accent={entry.ready} danger={entry.status === 'present_but_wrong'}>
                        {biosStatusLabel(entry.status)}
                      </Tag>
                    </div>
                  </div>

                  <div className={biosStyles.cardBody}>
                    <div className={biosStyles.biosMetaBar}>
                      <span className={biosStyles.biosName}>
                        {entry.system_name || entry.system.toUpperCase()}
                      </span>
                      {entry.subfolder ? (
                        <span className={biosStyles.biosSubfolder}>BIOS/{entry.subfolder}</span>
                      ) : null}
                    </div>

                    <div className={biosStyles.biosFileList}>
                      {entry.files.map((f) => (
                        <div key={f.filename} className={biosStyles.biosFile}>
                          <div className={biosStyles.biosFileTop}>
                            <span className={biosStyles.biosFileName}>
                              {f.filename} {!f.required ? '(optional)' : ''}
                            </span>
                            <Tag
                              accent={f.status === 'verified'}
                              danger={f.status === 'present_but_wrong'}
                            >
                              {biosStatusLabel(f.status)}
                            </Tag>
                          </div>
                          <span className={biosStyles.biosFileDesc}>{f.description}</span>
                          {f.status === 'verified' && f.matched_location ? (
                            <span className={biosStyles.biosFileMatch}>
                              Matched <code>{f.matched_location}</code>
                            </span>
                          ) : f.status === 'present_but_wrong' && f.actual_md5 ? (
                            <span className={biosStyles.biosFileMatch}>
                              Found <code>{f.matched_location}</code> (MD5{' '}
                              <code>{f.actual_md5}</code>)
                            </span>
                          ) : null}
                          {f.expected_md5 ? (
                            <div className={biosStyles.hashRow}>
                              <button
                                type="button"
                                className={biosStyles.hashBtn}
                                onClick={() => {
                                  void navigator.clipboard?.writeText(f.expected_md5);
                                  window.showToast?.('Expected MD5 copied', 'success');
                                }}
                              >
                                MD5 {f.expected_md5}
                              </button>
                            </div>
                          ) : null}
                        </div>
                      ))}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>

          {unrecognized.length > 0 ? (
            <div className={biosStyles.diagBox}>
              <h4 className={biosStyles.diagTitle}>
                Unrecognized files in your BIOS folder ({unrecognized.length})
              </h4>
              <div className={biosStyles.diagList}>
                {unrecognized.map((u) => (
                  <div key={`${u.location}-${u.md5}`} className={biosStyles.diagRow}>
                    <span>
                      <strong>{u.location}</strong> ({formatBytes(u.size)})
                    </span>
                    <span className={biosStyles.mono}>MD5 {u.md5}</span>
                  </div>
                ))}
              </div>
            </div>
          ) : null}
        </div>
      </Card>

      <Card
        title="Emulator cores"
        hint="Zero cores are bundled with SoulSync. Download libretro cores on demand into your persistent cores folder; updating keeps battery saves (SRAM) intact."
        actions={
          <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
            <Tag accent={snap.cores.some((c) => c.status !== 'missing')}>
              {snap.cores.filter((c) => c.status !== 'missing').length} / {snap.cores.length}{' '}
              installed
            </Tag>
            <div className={biosStyles.filterRow} role="group" aria-label="Filter emulator cores">
              {(
                [
                  ['all', `All (${snap.cores.length})`],
                  [
                    'installed',
                    `Installed (${snap.cores.filter((c) => c.status !== 'missing').length})`,
                  ],
                  [
                    'missing',
                    `Available (${snap.cores.filter((c) => c.status === 'missing').length})`,
                  ],
                ] as const
              ).map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  className={biosStyles.filterPill}
                  aria-pressed={coreFilter === key}
                  onClick={() => setCoreFilter(key)}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>
        }
      >
        <div style={{ padding: '12px 16px 16px' }}>
          {snap.cores.length > 0
            ? (() => {
                // several at once (#2746): install skips what's installed,
                // update only touches what is
                const compatible = snap.cores.filter((c) => c.arch_supported);
                const toInstall = compatible.filter(
                  (c) => picked.has(c.core_id) && c.status === 'missing',
                );
                const toUpdate = compatible.filter(
                  (c) => picked.has(c.core_id) && c.status !== 'missing',
                );
                const bulk = snap.coreBulk;
                const running = Boolean(bulk?.some((r) => r.status === 'installing'));
                const failed = bulk?.filter((r) => r.status === 'failed') ?? [];
                const done = bulk?.filter((r) => r.status === 'done').length ?? 0;
                return (
                  <div
                    style={{
                      display: 'flex',
                      flexWrap: 'wrap',
                      alignItems: 'center',
                      gap: 8,
                      marginBottom: 12,
                    }}
                  >
                    <Btn
                      small
                      kind="ghost"
                      disabled={running}
                      onClick={() =>
                        setPicked(
                          picked.size === compatible.length
                            ? new Set()
                            : new Set(compatible.map((c) => c.core_id)),
                        )
                      }
                    >
                      {picked.size === compatible.length
                        ? 'Clear selection'
                        : 'Select all compatible'}
                    </Btn>
                    <Btn
                      small
                      kind="primary"
                      disabled={running || toInstall.length === 0}
                      onClick={() =>
                        void gamesSettingsStore.installCores(toInstall.map((c) => c.core_id))
                      }
                    >
                      Install selected ({toInstall.length})
                    </Btn>
                    <Btn
                      small
                      disabled={running || toUpdate.length === 0}
                      title="Battery saves are kept. An Instant Resume state from the old version may not load in the new one."
                      onClick={() =>
                        void gamesSettingsStore.installCores(toUpdate.map((c) => c.core_id))
                      }
                    >
                      Update selected ({toUpdate.length})
                    </Btn>
                    {bulk ? (
                      <span style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
                        {running
                          ? `Installing ${done + failed.length + 1} of ${bulk.length}…`
                          : `${done} of ${bulk.length} done${failed.length ? `, ${failed.length} failed: ${failed.map((f) => `${f.id} (${f.error})`).join(', ')}` : ''}`}
                      </span>
                    ) : null}
                    {!running && failed.length ? (
                      <Btn
                        small
                        kind="ghost"
                        onClick={() =>
                          void gamesSettingsStore.installCores(failed.map((f) => f.id))
                        }
                      >
                        Retry failed
                      </Btn>
                    ) : null}
                  </div>
                );
              })()
            : null}
          {snap.cores.length === 0 ? (
            <div style={{ fontSize: 13, color: 'var(--text-secondary)' }}>
              Fetching available libretro cores from this server…
            </div>
          ) : (
            <div className={biosStyles.coreGrid}>
              {snap.cores
                .filter((c) =>
                  coreFilter === 'all'
                    ? true
                    : coreFilter === 'installed'
                      ? c.status !== 'missing'
                      : c.status === 'missing',
                )
                .map((core) => {
                  const isInstalled = core.status !== 'missing';
                  const primarySys = core.systems[0] || 'snes';
                  const rgb = CONSOLE_BRAND_RGB[primarySys] ?? '139, 92, 246';
                  return (
                    <div
                      key={core.core_id}
                      className={`${biosStyles.coreCard} ${
                        isInstalled ? biosStyles.coreCardInstalled : ''
                      }`}
                      style={{ '--console-rgb': rgb } as CSSProperties}
                    >
                      <div className={biosStyles.cardBanner}>
                        <ConsoleWordmark code={primarySys} className={biosStyles.brandLogo} />
                        <div className={biosStyles.bannerRight}>
                          <Tag accent={core.status === 'installed'}>
                            {core.status === 'installed'
                              ? 'Installed'
                              : core.status === 'update_available'
                                ? 'Update'
                                : 'Available'}
                          </Tag>
                        </div>
                      </div>

                      <div className={biosStyles.cardBody}>
                        <div className={biosStyles.coreTitleBlock}>
                          <h4 className={biosStyles.coreName}>{core.display_name}</h4>
                          <div className={biosStyles.coreSystemsRow}>
                            {core.systems.map((sys) => (
                              <span key={sys} className={biosStyles.sysTag}>
                                {sys.toUpperCase()}
                              </span>
                            ))}
                          </div>
                        </div>

                        <div className={biosStyles.coreSpecs}>
                          <span>{core.tier === 'tier1' ? 'Tier 1' : 'Tier 2'}</span>
                          <span className={biosStyles.specDot}>·</span>
                          <span>{core.license}</span>
                          {core.supports_run_ahead ? (
                            <>
                              <span className={biosStyles.specDot}>·</span>
                              <span>Run-Ahead ({core.default_run_ahead_frames}f)</span>
                            </>
                          ) : null}
                          {core.arch_floor !== 'any' ? (
                            <>
                              <span className={biosStyles.specDot}>·</span>
                              <span>{core.arch_floor} only</span>
                            </>
                          ) : null}
                        </div>

                        {core.notes ? <p className={biosStyles.coreNote}>{core.notes}</p> : null}
                        {core.vulkan && core.host_vulkan === false ? (
                          <p className={biosStyles.coreNote} role="note">
                            {core.vulkan === 'required'
                              ? "This server's game host has no Vulkan, so this core can't start yet. Install or update the game host above on a server with a Vulkan GPU driver."
                              : "This server's game host has no Vulkan, so this core draws through OpenGL. Vulkan is faster."}
                          </p>
                        ) : null}

                        <div className={biosStyles.coreFooter}>
                          {core.version_hash ? (
                            <span className={biosStyles.mono}>
                              sha256 {core.version_hash.slice(0, 10)}
                              {core.size_bytes ? ` · ${formatBytes(core.size_bytes)}` : ''}
                            </span>
                          ) : (
                            <span className={biosStyles.mono}>libretro buildbot</span>
                          )}
                          <div className={biosStyles.coreActions}>
                            {core.arch_supported ? (
                              <label
                                style={{
                                  display: 'inline-flex',
                                  alignItems: 'center',
                                  gap: 4,
                                  fontSize: 12,
                                }}
                              >
                                <input
                                  type="checkbox"
                                  checked={picked.has(core.core_id)}
                                  onChange={(e) => {
                                    const next = new Set(picked);
                                    if (e.target.checked) next.add(core.core_id);
                                    else next.delete(core.core_id);
                                    setPicked(next);
                                  }}
                                  aria-label={`Select ${core.display_name}`}
                                />
                                Select
                              </label>
                            ) : null}
                            <Btn
                              small
                              kind={isInstalled ? undefined : 'primary'}
                              disabled={!core.arch_supported}
                              busy={snap.installingCore === core.core_id}
                              onClick={() => void gamesSettingsStore.installCore(core.core_id)}
                            >
                              {isInstalled ? 'Update' : 'Download'}
                            </Btn>
                            {isInstalled ? (
                              <Btn
                                small
                                kind="ghost"
                                disabled={snap.installingCore === core.core_id}
                                onClick={() => void gamesSettingsStore.removeCore(core.core_id)}
                              >
                                Remove
                              </Btn>
                            ) : null}
                          </div>
                        </div>
                      </div>
                    </div>
                  );
                })}
            </div>
          )}
        </div>
      </Card>
    </div>
  );
}

export const GamesLibraryImportAndRuntime = GamesEmulationAndBios;
