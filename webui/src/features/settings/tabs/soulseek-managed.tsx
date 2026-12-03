/**
 * The Soulseek sheet's choice of who runs slskd: the person ("I run slskd
 * myself", the URL and key as always) or SoulSync ("Let SoulSync run it":
 * the Soulseek login only; SoulSync downloads slskd, runs it on this machine
 * and keeps it updated). core/slskd_managed is the server side.
 *
 * Off by default. Nothing here touches the person's own slskd: switching
 * back gives their address and key back as they were.
 */

import { type ReactNode, useCallback, useEffect, useState, useSyncExternalStore } from 'react';

import { type SettingsStore } from '../settings-store';
import {
  ActionRow,
  Btn,
  FieldLine,
  Item,
  Items,
  More,
  NumberField as NumberBox,
  Note,
  PathField,
  Pre,
  Row,
  Say,
  SecretField,
  Segmented,
  SheetField,
  SheetGroup,
  StatusWords,
  Switch,
  TextField,
  type Tone,
  Value,
  itemClass,
} from '../ui';
import { REDACTED_SECRET_SENTINEL } from './parts';
import { type SourcesModel, sourcesModel } from './sources-model';
import { sizeOf } from './system/sizes';

const BASE = '/api/soulseek/managed';

export type RunMode = 'self' | 'managed';

export interface ManagedStatus {
  enabled: boolean;
  state:
    | 'off'
    | 'installing'
    | 'starting'
    | 'running'
    | 'stopping'
    | 'stopped'
    | 'updating'
    | 'error';
  detail: string;
  error: string;
  version: string | null;
  installed: boolean;
  verified: string;
  sha256: string;
  pid: number | null;
  uptime: number | null;
  restarts: number;
  retry_in: number | null;
  install_progress: { bytes: number; total: number } | null;
  network: { connected: boolean; logged_in: boolean; state: string; why: string; why_code: string };
  update: { latest: string | null; checked_at: number | null; result: string; waiting: boolean };
  auto_update: boolean;
  http_port: number | null;
  listen_port: number | null;
  expose_web: boolean;
  username: string;
  has_password: boolean;
  url: string;
  folder: string;
  downloads: string;
  shares: string[];
}

export interface ShareRow {
  path: string;
  bytes: number;
  files: number;
  complete: boolean;
  exists?: boolean;
}

interface Answer {
  success?: boolean;
  error?: string;
  status?: ManagedStatus;
  connection?: { slskd_url: string; api_key_set: boolean };
  shares?: ShareRow[];
  lines?: string[];
  bytes?: number;
  files?: number;
  complete?: boolean;
  path?: string;
}

async function call(path: string, body?: unknown): Promise<Answer> {
  try {
    const response = await fetch(`${BASE}${path}`, {
      method: body === undefined ? 'GET' : 'POST',
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const data = (await response.json()) as Answer;
    if (!response.ok && !data.error) data.error = `the server answered ${response.status}`;
    return data;
  } catch {
    return { success: false, error: "couldn't reach SoulSync" };
  }
}

type Shell = Window & {
  showConfirmDialog?: (o: {
    title: string;
    message: string;
    confirmText?: string;
    destructive?: boolean;
  }) => Promise<boolean>;
  showToast?: (message: string, type: string) => void;
};

const say = (message: string, type: string) => (window as Shell).showToast?.(message, type);

/** the program's state in words and a tone */
export function programWords(st: ManagedStatus): { text: string; tone: Tone } {
  switch (st.state) {
    case 'installing': {
      const p = st.install_progress;
      const pct = p && p.total ? ` (${Math.floor((p.bytes / p.total) * 100)}%)` : '';
      return { text: `Setting up: ${st.detail || 'downloading slskd'}${pct}`, tone: 'busy' };
    }
    case 'starting':
      return { text: st.detail ? `Starting: ${st.detail}` : 'Starting', tone: 'busy' };
    case 'updating': {
      const p = st.install_progress;
      const pct = p && p.total ? ` (${Math.floor((p.bytes / p.total) * 100)}%)` : '';
      return { text: `Updating: ${st.detail}${pct}`, tone: 'busy' };
    }
    case 'running':
      return { text: `Running, version ${st.version ?? '?'}`, tone: 'ok' };
    case 'error':
      // the reason shows under the row, in full
      return {
        text: st.retry_in ? 'Stopped, starting again soon' : 'Stopped with an error',
        tone: 'bad',
      };
    case 'stopped':
      return { text: 'Stopped', tone: 'warn' };
    default:
      return { text: 'Not running', tone: 'idle' };
  }
}

/** on the Soulseek network or not, and why */
export function networkWords(st: ManagedStatus): { text: string; tone: Tone } {
  if (st.state !== 'running') return { text: 'Not connected: slskd isn’t running', tone: 'idle' };
  if (st.network.logged_in) return { text: `Connected as ${st.username}`, tone: 'ok' };
  if (st.network.why) return { text: `Not connected: ${st.network.why}`, tone: 'bad' };
  return { text: 'Connecting to Soulseek', tone: 'busy' };
}

function useManaged(active: boolean) {
  const [status, setStatus] = useState<ManagedStatus | null>(null);
  const refresh = useCallback(async () => {
    const data = await call('');
    if (data.status) setStatus(data.status);
    return data;
  }, []);
  useEffect(() => {
    if (!active) return;
    let stop = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const tick = async () => {
      const data = await call('');
      if (stop) return;
      if (data.status) setStatus(data.status);
      const busy = ['installing', 'starting', 'updating'].includes(data.status?.state ?? '');
      timer = setTimeout(() => void tick(), busy ? 1500 : 4000);
    };
    void tick();
    return () => {
      stop = true;
      if (timer) clearTimeout(timer);
    };
  }, [active]);
  return { status, setStatus, refresh };
}

/** the choice at the top of the Soulseek sheet; renders `own` for "I run
 *  slskd myself", unchanged */
export function SlskdRunChoice({
  store,
  mode,
  own,
  model = sourcesModel,
}: {
  store: SettingsStore;
  mode: RunMode;
  own: ReactNode;
  model?: SourcesModel;
}) {
  const [picked, setPicked] = useState<RunMode>(mode);
  useEffect(() => setPicked(mode), [mode]);
  const open = useSyncExternalStore(model.subscribe, () => model.getState().open);
  const sheetOpen = open === 'soulseek';
  const managed = useManaged(sheetOpen && mode === 'managed');

  async function pick(next: string) {
    const value = next === 'managed' ? 'managed' : 'self';
    if (value === 'self' && mode === 'managed') {
      const ok = await (window as Shell).showConfirmDialog?.({
        title: 'Run slskd yourself again?',
        message:
          'SoulSync stops the slskd it runs for you and goes back to the slskd address and key you had before. Its files stay on disk.',
        confirmText: 'Switch back',
      });
      if (ok === false) return;
      const data = await call('/disable', {});
      if (!data.success) {
        say(data.error || 'Could not switch back', 'error');
        return;
      }
      store.assume('soulseek', {
        run_mode: 'self',
        slskd_url: data.connection?.slskd_url ?? '',
        api_key: data.connection?.api_key_set ? REDACTED_SECRET_SENTINEL : '',
      });
      if (data.status) managed.setStatus(data.status);
      say('Back to your own slskd', 'success');
    }
    setPicked(value);
  }

  return (
    <>
      <SheetGroup title="Connection" />
      <Row
        field
        label="Who runs slskd"
        help="slskd is the program that connects to Soulseek. Run your own, or let SoulSync download it, run it on this machine and keep it updated."
      >
        <Segmented
          id="soulseek-run-mode"
          label="Who runs slskd"
          value={picked}
          onChange={(value) => void pick(value)}
          options={[
            { value: 'self', label: 'I run slskd myself' },
            { value: 'managed', label: 'Let SoulSync run it' },
          ]}
        />
      </Row>
      {picked === 'self' ? (
        own
      ) : mode === 'managed' ? (
        <ManagedView
          status={managed.status}
          setStatus={managed.setStatus}
          refresh={managed.refresh}
          open={sheetOpen}
        />
      ) : (
        <SetupForm
          onDone={(st) => {
            store.assume('soulseek', {
              run_mode: 'managed',
              slskd_url: st.url,
              api_key: REDACTED_SECRET_SENTINEL,
            });
            managed.setStatus(st);
          }}
          onCancel={() => setPicked('self')}
        />
      )}
    </>
  );
}

/** first time: the login, and what happens next in plain words */
export function SetupForm({
  onDone,
  onCancel,
}: {
  onDone: (status: ManagedStatus) => void;
  onCancel: () => void;
}) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function go() {
    setBusy(true);
    setError('');
    const data = await call('/setup', { username, password });
    setBusy(false);
    if (!data.success || !data.status) {
      setError(data.error || 'Could not set it up');
      return;
    }
    setPassword('');
    onDone(data.status);
  }

  return (
    <div id="soulseek-managed-setup">
      <Note info>
        SoulSync downloads the official slskd for this machine from its GitHub releases, checks it,
        and runs it here. It listens on this machine only, with a key SoulSync makes. It shares
        nothing until you pick folders, and it updates itself when nothing is downloading.
      </Note>
      <SheetField
        label="Soulseek username"
        htmlFor="soulseek-managed-username"
        help="Your Soulseek account. A name nobody has used yet makes a new account the first time it signs in."
      >
        <TextField
          full
          id="soulseek-managed-username"
          autoComplete="off"
          maxLength={30}
          value={username}
          onChange={(event) => setUsername(event.target.value)}
        />
      </SheetField>
      <SheetField
        label="Soulseek password"
        htmlFor="soulseek-managed-password"
        help="Saved encrypted, never shown again and never written to a log."
      >
        <SecretField
          id="soulseek-managed-password"
          autoComplete="new-password"
          value={password}
          onChange={setPassword}
        />
      </SheetField>
      <Note>
        Use a login you aren&rsquo;t signed in with anywhere else. Soulseek signs the other place
        out.
      </Note>
      {error ? (
        <Say id="soulseek-managed-setup-error" tone="bad">
          {error}
        </Say>
      ) : null}
      <FieldLine>
        <Btn
          id="soulseek-managed-start"
          kind="primary"
          icon="dl"
          busy={busy}
          disabled={!username.trim() || !password}
          onClick={() => void go()}
        >
          Set it up
        </Btn>
        <Btn kind="ghost" onClick={onCancel}>
          Cancel
        </Btn>
      </FieldLine>
    </div>
  );
}

/** running it: status, the controls, the login, sharing and the rest */
export function ManagedView({
  status,
  setStatus,
  refresh,
  open,
}: {
  status: ManagedStatus | null;
  setStatus: (s: ManagedStatus) => void;
  refresh: () => Promise<Answer>;
  open: boolean;
}) {
  const [busy, setBusy] = useState('');

  async function act(path: string, body: unknown = {}, done?: string) {
    setBusy(path);
    const data = await call(path, body);
    setBusy('');
    if (data.status) setStatus(data.status);
    if (!data.success) say(data.error || 'That didn’t work', 'error');
    else if (done) say(done, 'success');
    return data;
  }

  if (!status) {
    return (
      <ActionRow label="slskd">
        <StatusWords tone="busy">Checking...</StatusWords>
      </ActionRow>
    );
  }
  const program = programWords(status);
  const network = networkWords(status);
  const running = ['running', 'starting', 'installing', 'updating'].includes(status.state);

  return (
    <div id="soulseek-managed">
      <Row field label="slskd" help="The slskd SoulSync runs for you on this machine.">
        <StatusWords id="soulseek-managed-state" tone={program.tone} live>
          {program.text}
        </StatusWords>
        {running ? (
          <>
            <Btn
              id="soulseek-managed-restart"
              small
              icon="refresh"
              busy={busy === '/restart'}
              onClick={() => void act('/restart')}
            >
              Restart
            </Btn>
            <Btn
              id="soulseek-managed-stop"
              small
              busy={busy === '/stop'}
              onClick={() => void act('/stop')}
            >
              Stop
            </Btn>
          </>
        ) : (
          <Btn
            id="soulseek-managed-run"
            small
            kind="primary"
            busy={busy === '/start'}
            onClick={() => void act('/start')}
          >
            Start
          </Btn>
        )}
      </Row>
      <Row
        field
        label="Soulseek network"
        help="Whether slskd is signed in to Soulseek, and why not."
      >
        <StatusWords id="soulseek-managed-network" tone={network.tone} live>
          {network.text}
        </StatusWords>
      </Row>
      {status.state === 'error' && (status.detail || status.error) ? (
        <Say id="soulseek-managed-error" tone="bad">
          {status.detail || status.error}
        </Say>
      ) : null}
      {status.network.why_code === 'port' ? (
        <Note>
          Another program has the Soulseek port. Pick another one under More options, or stop the
          other slskd.
        </Note>
      ) : null}
      {status.network.why_code === 'another_slskd' ? (
        <Note>
          slskd runs only one copy per machine, and another one is running here. Stop it, or pick
          &ldquo;I run slskd myself&rdquo; and point SoulSync at that one.
        </Note>
      ) : null}

      <AccountFields status={status} act={act} busy={busy} />
      <Sharing status={status} open={open} setStatus={setStatus} />

      <More count={5} names="Soulseek port, updates, the slskd page, the log, where it lives">
        <OptionsFields status={status} act={act} busy={busy} refresh={refresh} />
        <LogView open={open} />
        <Row
          label="Where it lives"
          help={`slskd, its settings and its own log are in ${status.folder}. Downloads land in ${status.downloads}, as your download folder says.`}
        >
          <Value id="soulseek-managed-folder">{status.folder}</Value>
        </Row>
        {status.verified ? (
          <Row label="Download check" help={status.verified}>
            <Value>sha256 {status.sha256.slice(0, 12)}&hellip;</Value>
          </Row>
        ) : null}
      </More>
    </div>
  );
}

function AccountFields({
  status,
  act,
  busy,
}: {
  status: ManagedStatus;
  act: (path: string, body?: unknown, done?: string) => Promise<Answer>;
  busy: string;
}) {
  const [username, setUsername] = useState(status.username);
  const [password, setPassword] = useState(status.has_password ? REDACTED_SECRET_SENTINEL : '');
  useEffect(() => setUsername(status.username), [status.username]);
  const changed =
    username.trim() !== status.username ||
    (password !== '' && password !== REDACTED_SECRET_SENTINEL);
  return (
    <>
      <SheetGroup title="Soulseek login" />
      <SheetField label="Username" htmlFor="soulseek-managed-account-username">
        <TextField
          full
          id="soulseek-managed-account-username"
          autoComplete="off"
          maxLength={30}
          value={username}
          onChange={(event) => setUsername(event.target.value)}
        />
      </SheetField>
      <SheetField
        label="Password"
        htmlFor="soulseek-managed-account-password"
        help="Saved encrypted. Type a new one to change it."
      >
        <SecretField
          id="soulseek-managed-account-password"
          autoComplete="new-password"
          value={password}
          onChange={setPassword}
        />
      </SheetField>
      {changed ? (
        <FieldLine>
          <Btn
            id="soulseek-managed-account-save"
            kind="primary"
            small
            busy={busy === '/account'}
            onClick={() =>
              void act('/account', { username, password }, 'Saved. slskd signs in again.').then(
                (data) => {
                  if (data.success) setPassword(REDACTED_SECRET_SENTINEL);
                },
              )
            }
          >
            Save login
          </Btn>
        </FieldLine>
      ) : null}
    </>
  );
}

function Sharing({
  status,
  open,
  setStatus,
}: {
  status: ManagedStatus;
  open: boolean;
  setStatus: (s: ManagedStatus) => void;
}) {
  const [rows, setRows] = useState<ShareRow[] | null>(null);
  const [path, setPath] = useState('');
  const [found, setFound] = useState<ShareRow | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState('');
  const key = status.shares.join('\n');

  useEffect(() => {
    if (!open) return;
    let stop = false;
    void call('/shares').then((data) => {
      if (!stop && data.shares) setRows(data.shares);
    });
    return () => {
      stop = true;
    };
  }, [open, key]);

  async function measure() {
    setBusy('size');
    setError('');
    setFound(null);
    const data = await call('/folder-size', { path });
    setBusy('');
    if (!data.success) setError(data.error || 'Could not read that folder');
    else
      setFound({
        path: data.path ?? path,
        bytes: data.bytes ?? 0,
        files: data.files ?? 0,
        complete: data.complete !== false,
      });
  }

  async function save(paths: string[]) {
    setBusy('save');
    setError('');
    const data = await call('/shares', { paths });
    setBusy('');
    if (!data.success) {
      setError(data.error || 'Could not change what is shared');
      return false;
    }
    if (data.status) setStatus(data.status);
    if (data.shares) setRows(data.shares);
    return true;
  }

  const shared: ShareRow[] =
    rows ?? status.shares.map((p) => ({ path: p, bytes: 0, files: 0, complete: true }));
  const total = shared.reduce((n, r) => n + r.bytes, 0);

  return (
    <>
      <SheetGroup title="Sharing" />
      <Note info>
        On Soulseek, people download from each other. A shared folder can be searched and downloaded
        by anyone on the network, and some people won&rsquo;t let you download from them unless you
        share something. Nothing is shared until you add a folder here. Share only music you are
        happy to give out.
      </Note>
      {shared.length ? (
        <Items id="soulseek-managed-shares">
          {shared.map((row) => (
            <Item key={row.path} off={row.exists === false}>
              <span className={itemClass.main}>
                <span className={itemClass.mono}>{row.path}</span>
              </span>
              <span className={itemClass.dim}>
                {row.exists === false
                  ? 'folder not found'
                  : rows
                    ? `${row.complete ? '' : 'at least '}${sizeOf(row.bytes)}, ${row.files} files`
                    : ''}
              </span>
              <span className={itemClass.cells}>
                <Btn
                  small
                  kind="ghost"
                  busy={busy === 'save'}
                  aria-label={`Stop sharing ${row.path}`}
                  onClick={() => void save(shared.map((r) => r.path).filter((p) => p !== row.path))}
                >
                  Stop sharing
                </Btn>
              </span>
            </Item>
          ))}
        </Items>
      ) : (
        <Row label="Shared folders" help="None. You download, you don't share.">
          <Value id="soulseek-managed-shares-none">Nothing shared</Value>
        </Row>
      )}
      {shared.length && rows ? (
        <Row label="Shared in all" help="What people on Soulseek can see and download from you.">
          <Value>{sizeOf(total)}</Value>
        </Row>
      ) : null}
      <SheetField
        label="Share a folder"
        htmlFor="soulseek-managed-share-path"
        help="A folder on this machine, as SoulSync sees it (in Docker, the path inside the container). Its size shows before anything is shared."
      >
        <PathField
          id="soulseek-managed-share-path"
          value={path}
          placeholder="/music/Shared"
          onChange={(value) => {
            setPath(value);
            setFound(null);
          }}
        />
      </SheetField>
      {error ? (
        <Say id="soulseek-managed-share-error" tone="bad">
          {error}
        </Say>
      ) : null}
      {found ? (
        <Say id="soulseek-managed-share-size" tone="warn">
          {found.path}: {found.complete ? '' : 'at least '}
          {sizeOf(found.bytes)} in {found.files} files. Everyone on Soulseek can browse and download
          it.
        </Say>
      ) : null}
      <FieldLine>
        {found ? (
          <Btn
            id="soulseek-managed-share-add"
            kind="primary"
            small
            busy={busy === 'save'}
            onClick={() =>
              void save([...shared.map((r) => r.path), found.path]).then((ok) => {
                if (ok) {
                  setPath('');
                  setFound(null);
                }
              })
            }
          >
            Share this folder
          </Btn>
        ) : (
          <Btn
            id="soulseek-managed-share-check"
            small
            disabled={!path.trim()}
            busy={busy === 'size'}
            onClick={() => void measure()}
          >
            Check its size
          </Btn>
        )}
      </FieldLine>
    </>
  );
}

function OptionsFields({
  status,
  act,
  busy,
}: {
  status: ManagedStatus;
  act: (path: string, body?: unknown, done?: string) => Promise<Answer>;
  busy: string;
  refresh: () => Promise<Answer>;
}) {
  const [listen, setListen] = useState(String(status.listen_port ?? 50300));
  const [httpPort, setHttpPort] = useState(String(status.http_port ?? ''));
  const [webPassword, setWebPassword] = useState(REDACTED_SECRET_SENTINEL);
  useEffect(() => setListen(String(status.listen_port ?? 50300)), [status.listen_port]);
  useEffect(() => setHttpPort(String(status.http_port ?? '')), [status.http_port]);
  const upd = status.update;
  const checked = upd.checked_at ? new Date(upd.checked_at * 1000).toLocaleString() : 'not yet';

  return (
    <>
      <Row
        field
        label="Soulseek port"
        htmlFor="soulseek-managed-listen-port"
        help="Other people connect to you on this port. Forward it on your router (and map it in Docker) for the best results. Without it, downloads still work, just from fewer people."
      >
        <NumberBox
          id="soulseek-managed-listen-port"
          min="1024"
          max="65535"
          value={listen}
          onChange={(event) => setListen(event.target.value)}
          onBlur={() => {
            if (listen !== String(status.listen_port))
              void act('/options', { listen_port: Number(listen) }, 'Saved. slskd restarts.');
          }}
        />
      </Row>
      <Row
        label="Update slskd automatically"
        htmlFor="soulseek-managed-auto-update"
        help="Once a day SoulSync looks for a new slskd. It updates only when nothing is downloading or uploading, and goes back to the old one if the new one doesn't start."
      >
        <Switch
          id="soulseek-managed-auto-update"
          checked={status.auto_update}
          onChange={(event) => void act('/options', { auto_update: event.target.checked })}
        />
      </Row>
      <ActionRow
        label="Updates"
        help={`Last checked: ${checked}.${upd.latest ? ` Newest slskd: ${upd.latest}.` : ''}`}
      >
        {upd.result ? (
          <StatusWords id="soulseek-managed-update-result" tone={upd.waiting ? 'warn' : 'idle'}>
            {upd.result}
          </StatusWords>
        ) : null}
        <Btn
          id="soulseek-managed-update"
          small
          busy={busy === '/update'}
          onClick={() => void act('/update', {}, 'Checking for a new slskd')}
        >
          Check now
        </Btn>
      </ActionRow>
      <Row
        label="Open the slskd page to your network"
        htmlFor="soulseek-managed-expose-web"
        help="Off: slskd's own page and API answer on this machine only. On: anyone on your network can reach the page and sign in with the user name slskd and the password below."
      >
        <Switch
          id="soulseek-managed-expose-web"
          checked={status.expose_web}
          onChange={(event) =>
            void act('/options', { expose_web: event.target.checked }, 'Saved. slskd restarts.')
          }
        />
      </Row>
      {status.expose_web ? (
        <>
          <Row
            field
            label="slskd page port"
            htmlFor="soulseek-managed-http-port"
            help="In Docker, map this port too."
          >
            <NumberBox
              id="soulseek-managed-http-port"
              min="1024"
              max="65535"
              value={httpPort}
              onChange={(event) => setHttpPort(event.target.value)}
              onBlur={() => {
                if (httpPort !== String(status.http_port))
                  void act('/options', { http_port: Number(httpPort) }, 'Saved. slskd restarts.');
              }}
            />
          </Row>
          <SheetField
            label="slskd page password"
            htmlFor="soulseek-managed-web-password"
            help="For signing in to slskd's page as slskd. SoulSync made one; type your own (8 or more characters) to use it."
          >
            <SecretField
              id="soulseek-managed-web-password"
              autoComplete="new-password"
              value={webPassword}
              onChange={setWebPassword}
            />
          </SheetField>
          {webPassword && webPassword !== REDACTED_SECRET_SENTINEL ? (
            <FieldLine>
              <Btn
                id="soulseek-managed-web-password-save"
                small
                kind="primary"
                onClick={() =>
                  void act(
                    '/options',
                    { web_password: webPassword },
                    'Saved. slskd restarts.',
                  ).then((data) => {
                    if (data.success) setWebPassword(REDACTED_SECRET_SENTINEL);
                  })
                }
              >
                Save password
              </Btn>
            </FieldLine>
          ) : null}
        </>
      ) : null}
    </>
  );
}

function LogView({ open }: { open: boolean }) {
  const [lines, setLines] = useState<string[] | null>(null);
  const [shown, setShown] = useState(false);
  useEffect(() => {
    if (!shown || !open) return;
    let stop = false;
    const load = () =>
      void call('/log?lines=200').then((data) => {
        if (!stop && data.lines) setLines(data.lines);
      });
    load();
    const timer = setInterval(load, 5000);
    return () => {
      stop = true;
      clearInterval(timer);
    };
  }, [shown, open]);
  return (
    <>
      <ActionRow
        label="slskd's log"
        help="What slskd printed lately. Passwords and keys show as [hidden]."
      >
        <Btn id="soulseek-managed-log-toggle" small onClick={() => setShown((v) => !v)}>
          {shown ? 'Hide log' : 'Show log'}
        </Btn>
      </ActionRow>
      {shown ? (
        <Pre id="soulseek-managed-log">
          {lines === null ? 'Loading...' : lines.length ? lines.join('\n') : 'Nothing yet.'}
        </Pre>
      ) : null}
    </>
  );
}
