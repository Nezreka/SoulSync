/**
 * Settings > Plugins: programs people made that add to SoulSync. Bringing one
 * in from GitHub or a file, what each one may do, its settings and its log,
 * the switch that turns all of them off, and the key an AI assistant needs to
 * write one. Everything saves with its own button.
 *
 * A plugin runs on the server, so the page says so before it is one click away,
 * and the server refuses while nothing stands between the network and the admin.
 */

import { type FormEvent, useCallback, useEffect, useRef, useState } from 'react';

import { confirmIdentity } from '@/platform/step-up';

import type { SettingsTabProps } from '../../host';

import { useNav } from '../../nav';
import {
  Btn,
  Card,
  CopyValue,
  FieldLine,
  Item,
  itemClass,
  Items,
  Note,
  Row,
  Switch,
  Tag,
  TextField,
} from '../../ui';
import s from '../../ui/settings.module.css';
import { ViewPanel } from '../downloads/downloads-page';
import { useViewer } from '../people/data';
import { openPeopleSettings } from '../people/people-tab';
import {
  endDevKey,
  findNewer,
  getPlugins,
  isOurs,
  lookAt,
  lookAtFile,
  lookAtUpdate,
  makeDevKey,
  type Plugin,
  type Plugins,
  type Seen,
  setSafeMode,
  switchPlugin,
} from './api';
import { InstallSheet } from './install-sheet';
import { PluginSheet } from './plugin-sheet';
import css from './plugins.module.css';

export const PLUGINS_TAB = 'plugins';
/** plugins other people made carry this topic on github */
const MORE = 'https://github.com/topics/soulsync-plugin';
const GUIDE = 'https://github.com/Nezreka/SoulSync/blob/main/Support/PLUGINS.md';

export const toast = (message: string, type = 'info') =>
  (window as Window & { showToast?: (m: string, t?: string) => void }).showToast?.(message, type);

const EVERY: Record<string, string> = {
  '15m': 'every 15 minutes',
  '1h': 'every hour',
  '6h': 'every 6 hours',
  '24h': 'once a day',
};

/** the one line under a plugin's name */
export function pluginLine(p: Plugin, safe: boolean) {
  if (safe) return 'Off while safe mode is on.';
  if (!p.is_on) return p.error ? `Switched off. ${p.error}` : 'Switched off.';
  if (p.error) return `On, but the last try didn't work. ${p.error}`;
  const kept = p.wants.filter((w) => !w.allowed).length;
  if (kept)
    return `On. ${kept} of the things it asks for ${kept === 1 ? 'is' : 'are'} not allowed.`;
  return p.every && EVERY[p.every] ? `On. It also does something ${EVERY[p.every]}.` : 'On.';
}

function PluginsPage({ opened }: SettingsTabProps) {
  const me = useViewer();
  const place = useNav();
  const here = place.tab === PLUGINS_TAB;
  const [data, setData] = useState<Plugins | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [source, setSource] = useState('');
  const [said, setSaid] = useState<string | null>(null);
  const [seen, setSeen] = useState<Seen | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [key, setKey] = useState<string | null>(null);
  const file = useRef<HTMLInputElement>(null);

  const reload = useCallback(async () => {
    const r = await getPlugins();
    if (r.ok) {
      setData(r.data);
      setError(null);
    } else setError(r.message);
  }, []);

  useEffect(() => {
    if (me.admin && opened > 0) void reload();
  }, [me.admin, opened, reload]);

  const act = async <T,>(
    what: string,
    run: () => Promise<{ ok: true; data: T } | { ok: false; message: string }>,
  ) => {
    if (busy) return null;
    setBusy(what);
    const r = await run();
    setBusy(null);
    if (r.ok) return r.data;
    toast(r.message, 'error');
    return null;
  };

  const look = async (what: string, run: Parameters<typeof act<Seen>>[1]) => {
    if (busy) return;
    setSaid(null);
    setBusy(what);
    const r = await run();
    setBusy(null);
    if (r.ok) setSeen(r.data);
    else setSaid(r.message);
  };

  if (!me.admin) return <div data-stg-new={PLUGINS_TAB} hidden={!here} />;
  const plugins = data?.plugins ?? [];
  const ready = data?.ready ?? [];
  const opening = plugins.find((p) => p.id === open) ?? null;
  const locked = data?.needs_pin === true;

  return (
    <div data-stg-new={PLUGINS_TAB} hidden={!here}>
      <ViewPanel tab={PLUGINS_TAB} view="all" open={here}>
        <div className={s.cards}>
          {error ? <Note>{error}</Note> : null}

          {ready.length ? (
            <Card
              title="Ready to use"
              hint="These come with SoulSync and are kept up to date with it. Nothing is on until you add it."
            >
              <Items className={css.pad}>
                {ready.map((r) => (
                  <Item key={r.id} data-testid="plugin-ready">
                    <div className={`${itemClass.main} ${css.main}`}>
                      <div>{r.name}</div>
                      <div className={`${itemClass.dim} ${css.about}`}>{r.description}</div>
                    </div>
                    <div className={itemClass.cells}>
                      <Btn
                        small
                        icon="plus"
                        aria-label={`Add ${r.name}`}
                        busy={busy === r.source}
                        disabled={!!busy}
                        onClick={() => void look(r.source, () => lookAt(r.source))}
                      >
                        Add
                      </Btn>
                    </div>
                  </Item>
                ))}
              </Items>
            </Card>
          ) : null}

          <Card
            title="Add one from somebody else"
            hint="Small programs that people make for SoulSync. They can add rows and pages to the player, search results, playlists from links, songs for a radio, or a source to download from. They can hear what is played, and control your players, when you allow it."
          >
            <div className={css.pad}>
              <Note>
                A plugin runs on your server and can do what any program on that computer can. Only
                add one from somebody you trust.
              </Note>
              {locked ? (
                <Note
                  action={
                    <Btn small onClick={() => openPeopleSettings()}>
                      Open People
                    </Btn>
                  }
                >
                  Give your profile a PIN or a password first. Without one, anybody in your network
                  could add a plugin.
                </Note>
              ) : null}
              <form
                onSubmit={(e: FormEvent) => {
                  e.preventDefault();
                  if (source.trim()) void look('github', () => lookAt(source.trim()));
                }}
              >
                <FieldLine wrap>
                  <TextField
                    id="plugins-source"
                    aria-label="GitHub address of a plugin"
                    placeholder="github.com/someone/their-plugin"
                    value={source}
                    disabled={locked}
                    autoComplete="off"
                    onChange={(e) => setSource(e.target.value)}
                  />
                  <Btn
                    type="submit"
                    kind="primary"
                    busy={busy === 'github'}
                    disabled={locked || !source.trim() || !!busy}
                  >
                    Look at it
                  </Btn>
                  <Btn
                    icon="folder"
                    busy={busy === 'file'}
                    disabled={locked || !!busy}
                    onClick={() => file.current?.click()}
                  >
                    From a file
                  </Btn>
                </FieldLine>
              </form>
              <input
                ref={file}
                type="file"
                accept=".zip,application/zip"
                hidden
                data-testid="plugin-file"
                onChange={(e) => {
                  const picked = e.target.files?.[0];
                  e.target.value = '';
                  if (picked) void look('file', () => lookAtFile(picked));
                }}
              />
              {said ? <Note>{said}</Note> : null}
              <div className={itemClass.dim}>
                Nothing is added before you have seen what it wants to do.{' '}
                <a className={css.link} href={MORE} target="_blank" rel="noreferrer">
                  Find some on GitHub
                </a>
              </div>
            </div>
          </Card>

          <Card
            title="Your plugins"
            actions={
              plugins.some((p) => p.source && !isOurs(p.source)) ? (
                <Btn
                  small
                  icon="refresh"
                  busy={busy === 'newer'}
                  onClick={async () => {
                    const r = await act('newer', findNewer);
                    if (!r) return;
                    toast(
                      r.found
                        ? `${r.found} update${r.found === 1 ? '' : 's'} found`
                        : 'Everything is up to date',
                    );
                    void reload();
                  }}
                >
                  Look for updates
                </Btn>
              ) : undefined
            }
          >
            <Row
              label="Safe mode"
              htmlFor="plugins-safe-mode"
              help={
                data?.safe_mode_forced
                  ? 'On because SoulSync was started with SOULSYNC_SAFE_MODE.'
                  : 'Turns every plugin off at once. Nothing is lost, they come back when you switch it off.'
              }
            >
              <Switch
                id="plugins-safe-mode"
                checked={data?.safe_mode ?? false}
                disabled={!data || !!busy || data.safe_mode_forced}
                onChange={async (e) => {
                  if (await act('safe', () => setSafeMode(e.target.checked))) void reload();
                }}
              />
            </Row>
            <Items className={css.pad}>
              {data && !plugins.length ? (
                <div className={css.empty}>
                  <b>No plugins yet.</b> Add one of the ready ones, or paste an address above.
                </div>
              ) : null}
              {plugins.map((p) => (
                <Item key={p.id} off={!p.is_on || data?.safe_mode} data-testid="plugin-row">
                  <div className={`${itemClass.main} ${css.main}`}>
                    <div>
                      {p.name} <span className={itemClass.dim}>{p.version}</span>
                      {p.newer ? (
                        <span className={css.new}>
                          <Tag accent>{p.newer} is out</Tag>
                        </span>
                      ) : null}
                    </div>
                    {p.description ? (
                      <div className={`${itemClass.dim} ${css.about}`}>{p.description}</div>
                    ) : null}
                    <div className={`${itemClass.dim} ${css.about}`}>
                      {pluginLine(p, data?.safe_mode ?? false)}
                    </div>
                  </div>
                  <div className={itemClass.cells}>
                    {p.newer ? (
                      <Btn
                        small
                        kind="primary"
                        busy={busy === `update-${p.id}`}
                        disabled={locked && !isOurs(p.source)}
                        onClick={() => void look(`update-${p.id}`, () => lookAtUpdate(p.id))}
                      >
                        Update
                      </Btn>
                    ) : null}
                    <Btn small icon="gear" onClick={() => setOpen(p.id)}>
                      Open
                    </Btn>
                    <Switch
                      aria-label={`Use ${p.name}`}
                      checked={p.is_on}
                      disabled={!!busy}
                      onChange={async (e) => {
                        if (await act(p.id, () => switchPlugin(p.id, e.target.checked)))
                          void reload();
                      }}
                    />
                  </div>
                </Item>
              ))}
            </Items>
          </Card>

          <Card
            title="Make your own"
            hint="A plugin is two small files. The guide has a first one to copy. An AI assistant can write one too: give it the address and the key below. It can only work on plugins that are switched off, and the key ends after a day."
          >
            <div className={css.pad}>
              {key ? (
                <>
                  <CopyValue label="Address (MCP server)" value={`${window.location.origin}/mcp`} />
                  <CopyValue label="Key. It is only shown now" value={key} />
                </>
              ) : data?.dev_key_until ? (
                <Note info>
                  A key works until {new Date(data.dev_key_until * 1000).toLocaleString()}. A new
                  one ends it.
                </Note>
              ) : null}
              <FieldLine wrap>
                <Btn
                  busy={busy === 'key'}
                  disabled={locked || !!busy}
                  onClick={async () => {
                    if (!(await confirmIdentity())) return;
                    const r = await act('key', makeDevKey);
                    if (!r) return;
                    setKey(r.key);
                    void reload();
                  }}
                >
                  {data?.dev_key_until ? 'Make a new key' : 'Make a key for an AI assistant'}
                </Btn>
                {data?.dev_key_until ? (
                  <Btn
                    kind="danger"
                    disabled={!!busy}
                    onClick={async () => {
                      if (!(await confirmIdentity())) return;
                      if (!(await act('key', endDevKey))) return;
                      setKey(null);
                      void reload();
                    }}
                  >
                    End the key
                  </Btn>
                ) : null}
                <a className={css.link} href={GUIDE} target="_blank" rel="noreferrer">
                  Read the guide
                </a>
              </FieldLine>
            </div>
          </Card>
        </div>
      </ViewPanel>

      <InstallSheet
        seen={seen}
        onClose={() => setSeen(null)}
        onDone={(name) => {
          setSeen(null);
          setSource('');
          toast(`${name} is ready`);
          void reload();
        }}
      />
      <PluginSheet plugin={opening} onClose={() => setOpen(null)} onChanged={() => void reload()} />
    </div>
  );
}

export function PluginsTab(props: SettingsTabProps) {
  if (props.part === 'page') return <PluginsPage {...props} />;
  return null;
}
