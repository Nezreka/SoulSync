/**
 * Download clients (#2336): more than one torrent or usenet client, and which
 * library downloads through which.
 *
 * Your download clients: the default clients (set up in the Torrent and
 * Usenet sheets) and any more of either kind, each with its own address,
 * category, save path and completed path. Where each library downloads:
 * Music, Audiobooks and every movie and TV library can pick a client and
 * override its category, save path and completed path. A library with
 * nothing set uses the default client, as before.
 *
 * The server: api/download_clients.py, core/downloads/routing.py. A video
 * grab reads its library's routing (core/video/libraries.client_routing),
 * an audiobook grab the Audiobooks routing, music the Music routing.
 */

import { useEffect, useState } from 'react';

import {
  Btn,
  Card,
  FieldNote,
  Item,
  Items,
  itemClass,
  Row,
  SectionLabel,
  Select,
  Sheet,
  SheetField,
  SheetFootSay,
  SheetGroup,
  StatusWords,
  Switch,
  TextField,
  type Tone,
} from '../../ui';
import { fetchJson } from '../sources-model';

export type ClientKind = 'torrent' | 'usenet';

export interface Client {
  id: string;
  name: string;
  type: string;
  url?: string;
  username?: string;
  has_password?: boolean;
  has_api_key?: boolean;
  category?: string;
  save_path?: string;
  completed_path?: string;
  start_torrents?: boolean;
  is_default?: boolean;
}

export interface LibraryRouting {
  key: string;
  name: string;
  media_type?: string;
  overrides: Record<string, unknown>;
}

const TYPES: Record<ClientKind, { value: string; label: string }[]> = {
  torrent: [
    { value: 'qbittorrent', label: 'qBittorrent' },
    { value: 'transmission', label: 'Transmission' },
    { value: 'deluge', label: 'Deluge' },
    { value: 'aria2', label: 'aria2' },
  ],
  usenet: [
    { value: 'sabnzbd', label: 'SABnzbd' },
    { value: 'nzbget', label: 'NZBGet' },
  ],
};

export const typeLabel = (type: string) =>
  [...TYPES.torrent, ...TYPES.usenet].find((t) => t.value === type)?.label || type;

/** an id for a new client: its name as a slug, unique among the ids there are */
export function newClientId(name: string, taken: string[]): string {
  const base =
    name
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '')
      .slice(0, 32) || 'client';
  let id = base === 'default' ? 'default-2' : base;
  for (let n = 2; taken.includes(id); n += 1) id = `${base}-${n}`;
  return id;
}

/** the libraries a person sets routing on: Music, Audiobooks and each movie
 *  and TV library. The kind-wide Movies / TV Shows routing (set through the
 *  API before this page) only shows when it holds something. */
export function shownLibraries(all: LibraryRouting[]): LibraryRouting[] {
  const named: Record<string, string> = {
    movies: 'Every movie library (unless set on the library)',
    tv: 'Every TV library (unless set on the library)',
  };
  return all
    .filter((lib) => !(lib.key in named) || Object.keys(lib.overrides || {}).length > 0)
    .map((lib) => (lib.key in named ? { ...lib, name: named[lib.key] } : lib));
}

const text = (v: unknown) => (typeof v === 'string' ? v : '');

/** what a library downloads through, in a line */
export function routeSummary(lib: LibraryRouting, clients: Record<ClientKind, Client[]>): string {
  const o = lib.overrides || {};
  const name = (kind: ClientKind, id: string) => clients[kind].find((c) => c.id === id)?.name || id;
  const parts: string[] = [];
  const t = text(o.torrent_client_id);
  const u = text(o.usenet_client_id);
  if (t && t !== 'default') parts.push(`torrents to ${name('torrent', t)}`);
  if (u && u !== 'default') parts.push(`usenet to ${name('usenet', u)}`);
  const cats = [text(o.torrent_category), text(o.usenet_category)].filter(Boolean);
  if (cats.length) parts.push(`category ${[...new Set(cats)].join(' / ')}`);
  if (text(o.torrent_save_path)) parts.push(`saves to ${text(o.torrent_save_path)}`);
  if (!parts.length) return 'The default clients';
  const line = parts.join(', ');
  return line.charAt(0).toUpperCase() + line.slice(1);
}

/** what a library's downloads honour (the server reads only these):
 *  video libraries all four, audiobooks the client and category (their
 *  folder is the audiobook setting the import reads), music the client */
export function routeFieldsFor(key: string): { category: boolean; paths: boolean } {
  if (key === 'music') return { category: false, paths: false };
  if (key === 'audiobooks') return { category: true, paths: false };
  return { category: true, paths: true };
}

type ClientDraft = Client & {
  kind: ClientKind;
  isNew: boolean;
  password?: string;
  api_key?: string;
};
type RouteDraft = { lib: LibraryRouting; fields: Record<string, string> };

const ROUTE_FIELDS = [
  'torrent_client_id',
  'usenet_client_id',
  'torrent_category',
  'usenet_category',
  'torrent_save_path',
  'completed_path',
];

export function DownloadClients({ onOpenDefault }: { onOpenDefault?: (kind: ClientKind) => void }) {
  const [clients, setClients] = useState<Record<ClientKind, Client[]>>({ torrent: [], usenet: [] });
  const [libraries, setLibraries] = useState<LibraryRouting[]>([]);
  const [error, setError] = useState('');
  const [tests, setTests] = useState<Record<string, { tone: Tone; text: string }>>({});
  const [client, setClient] = useState<ClientDraft | null>(null);
  const [route, setRoute] = useState<RouteDraft | null>(null);
  const [busy, setBusy] = useState(false);
  const [say, setSay] = useState<{ tone: Tone; text: string } | null>(null);

  const load = async () => {
    try {
      const data = await fetchJson('/api/download-clients/routing');
      if (!data.success) {
        setError(text(data.error) || 'Couldn’t read the download clients.');
        return;
      }
      setError('');
      setClients({
        torrent: (data.torrent as Client[]) || [],
        usenet: (data.usenet as Client[]) || [],
      });
      setLibraries((data.libraries as LibraryRouting[]) || []);
    } catch {
      setError('Couldn’t reach SoulSync.');
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const test = async (kind: ClientKind, id: string) => {
    const key = `${kind}:${id}`;
    setTests((t) => ({ ...t, [key]: { tone: 'busy', text: 'Testing…' } }));
    try {
      const data = await fetchJson(
        `/api/download-clients/instances/${kind}/${encodeURIComponent(id)}/test`,
        { method: 'POST' },
      );
      setTests((t) => ({
        ...t,
        [key]: data.connected
          ? { tone: 'ok', text: 'Connected' }
          : { tone: 'bad', text: text(data.error) || 'Not connected' },
      }));
    } catch {
      setTests((t) => ({ ...t, [key]: { tone: 'bad', text: 'Couldn’t test it' } }));
    }
  };

  const remove = async (kind: ClientKind, c: Client) => {
    const used = libraries.some((lib) => lib.overrides?.[`${kind}_client_id`] === c.id);
    const ok = await window.showConfirmDialog?.({
      title: `Remove ${c.name}?`,
      message: used
        ? `Libraries set to ${c.name} go back to the default client. Nothing in ${c.name} itself is touched.`
        : `SoulSync stops using ${c.name}. Nothing in ${c.name} itself is touched.`,
      confirmText: 'Remove',
      destructive: true,
    });
    if (!ok) return;
    await fetchJson(`/api/download-clients/instances/${kind}/${encodeURIComponent(c.id)}`, {
      method: 'DELETE',
    });
    // a library still pointing at it would fall back anyway; say it plainly
    await Promise.all(
      libraries
        .filter((lib) => lib.overrides?.[`${kind}_client_id`] === c.id)
        .map((lib) =>
          fetchJson(`/api/download-clients/routing/${encodeURIComponent(lib.key)}`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ [`${kind}_client_id`]: '' }),
          }),
        ),
    );
    await load();
  };

  const saveClient = async () => {
    if (!client) return;
    if (!client.name.trim() || !client.url?.trim()) {
      setSay({ tone: 'bad', text: 'A client needs a name and an address.' });
      return;
    }
    setBusy(true);
    setSay(null);
    const taken = [...clients.torrent, ...clients.usenet].map((c) => c.id);
    const id = client.isNew ? newClientId(client.name, taken) : client.id;
    const body: Record<string, unknown> = {
      kind: client.kind,
      id,
      name: client.name.trim(),
      type: client.type,
      url: client.url?.trim() || '',
      username: client.username?.trim() || '',
      category: client.category?.trim() || '',
      completed_path: client.completed_path?.trim() || '',
    };
    // a blank secret on an edit keeps the saved one
    if (client.password) body.password = client.password;
    if (client.kind === 'usenet' && client.api_key) body.api_key = client.api_key;
    if (client.kind === 'torrent') {
      body.save_path = client.save_path?.trim() || '';
      body.start_torrents = !!client.start_torrents;
    }
    try {
      const data = await fetchJson('/api/download-clients/instances', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      if (!data.success) {
        setSay({ tone: 'bad', text: text(data.error) || 'Couldn’t save it.' });
        return;
      }
      setClient(null);
      await load();
      void test(client.kind, id);
    } catch {
      setSay({ tone: 'bad', text: 'Couldn’t reach SoulSync.' });
    } finally {
      setBusy(false);
    }
  };

  const saveRoute = async (reset = false) => {
    if (!route) return;
    setBusy(true);
    setSay(null);
    const url = `/api/download-clients/routing/${encodeURIComponent(route.lib.key)}`;
    try {
      const data = reset
        ? await fetchJson(url, { method: 'DELETE' })
        : await fetchJson(url, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(
              Object.fromEntries(ROUTE_FIELDS.map((f) => [f, (route.fields[f] || '').trim()])),
            ),
          });
      if (!data.success) {
        setSay({ tone: 'bad', text: text(data.error) || 'Couldn’t save it.' });
        return;
      }
      setRoute(null);
      await load();
    } catch {
      setSay({ tone: 'bad', text: 'Couldn’t reach SoulSync.' });
    } finally {
      setBusy(false);
    }
  };

  const openClient = (kind: ClientKind, c?: Client) => {
    setSay(null);
    setClient(
      c
        ? { ...c, kind, isNew: false, password: '', api_key: '' }
        : {
            kind,
            isNew: true,
            id: '',
            name: '',
            type: TYPES[kind][0].value,
            url: '',
            username: '',
            category: '',
            save_path: '',
            completed_path: '',
            start_torrents: false,
          },
    );
  };

  const openRoute = (lib: LibraryRouting) => {
    setSay(null);
    setRoute({
      lib,
      fields: Object.fromEntries(ROUTE_FIELDS.map((f) => [f, text(lib.overrides?.[f])])),
    });
  };

  const setField = (patch: Partial<ClientDraft>) => setClient((c) => (c ? { ...c, ...patch } : c));
  const setRouteField = (field: string, value: string) =>
    setRoute((r) => (r ? { ...r, fields: { ...r.fields, [field]: value } } : r));

  const clientRows = (kind: ClientKind) =>
    clients[kind].map((c) => {
      const t = tests[`${kind}:${c.id}`];
      return (
        <Item key={`${kind}:${c.id}`} data-client={`${kind}:${c.id}`}>
          <span className={itemClass.main}>{c.is_default ? 'Default' : c.name}</span>
          <span className={itemClass.dim}>{typeLabel(c.type)}</span>
          <span className={itemClass.dim}>{c.url || 'No address'}</span>
          <span className={itemClass.cells}>
            {t ? <StatusWords tone={t.tone}>{t.text}</StatusWords> : null}
            <Btn small kind="ghost" icon="refresh" onClick={() => void test(kind, c.id)}>
              Test
            </Btn>
            {c.is_default ? (
              <Btn small kind="ghost" icon="gear" onClick={() => onOpenDefault?.(kind)}>
                Settings
              </Btn>
            ) : (
              <>
                <Btn small kind="ghost" onClick={() => openClient(kind, c)}>
                  Edit
                </Btn>
                <Btn
                  small
                  kind="ghost"
                  aria-label={`Remove ${c.name}`}
                  onClick={() => void remove(kind, c)}
                >
                  Remove
                </Btn>
              </>
            )}
          </span>
        </Item>
      );
    });

  const shown = shownLibraries(libraries);
  const pickOptions = (kind: ClientKind) => [
    { value: '', label: 'The default client' },
    ...clients[kind].filter((c) => !c.is_default).map((c) => ({ value: c.id, label: c.name })),
  ];

  return (
    <div id="download-clients" data-download-clients="">
      <SectionLabel
        title="Download clients"
        hint="More than one torrent or usenet client, and which library downloads through which"
      />
      <Card>
        {error ? (
          <Row label="Download clients" help={error}>
            <Btn small onClick={() => void load()}>
              Try again
            </Btn>
          </Row>
        ) : (
          <>
            <Row
              stack
              label="Your download clients"
              help="The default clients come from the Torrent and Usenet settings. Add more to send a library somewhere else: a 4K library to its own Deluge, audiobooks to their own qBittorrent."
            >
              <Items id="download-client-list">
                {clientRows('torrent')}
                {clientRows('usenet')}
              </Items>
            </Row>
            <Row label="Add a client">
              <Btn small icon="plus" onClick={() => openClient('torrent')}>
                Torrent client
              </Btn>
              <Btn small icon="plus" onClick={() => openClient('usenet')}>
                Usenet client
              </Btn>
            </Row>
            <Row
              stack
              label="Where each library downloads"
              help="A library with nothing set uses the default clients. A video library's sources, indexers and category stay on its own card in the library settings."
            >
              <Items id="download-routing-list">
                {shown.map((lib) => (
                  <Item key={lib.key} data-routing={lib.key}>
                    <span className={itemClass.main}>{lib.name}</span>
                    <span className={itemClass.dim}>{routeSummary(lib, clients)}</span>
                    <span className={itemClass.cells}>
                      <Btn
                        small
                        kind="ghost"
                        aria-label={`Change where ${lib.name} downloads`}
                        onClick={() => openRoute(lib)}
                      >
                        Change
                      </Btn>
                    </span>
                  </Item>
                ))}
              </Items>
            </Row>
          </>
        )}
      </Card>

      <Sheet
        open={!!client}
        onClose={() => setClient(null)}
        id="download-client-sheet"
        title={client?.isNew ? `Add a ${client.kind} client` : client?.name || 'Client'}
        titleId="download-client-sheet-title"
        foot={
          <>
            <SheetFootSay>
              {say && client ? <StatusWords tone={say.tone}>{say.text}</StatusWords> : null}
            </SheetFootSay>
            <Btn onClick={() => setClient(null)}>Cancel</Btn>
            <Btn kind="primary" busy={busy} onClick={() => void saveClient()}>
              {client?.isNew ? 'Add client' : 'Save'}
            </Btn>
          </>
        }
      >
        {client ? (
          <>
            <SheetGroup title="Connection" />
            <SheetField label="Name" htmlFor="dlc-name" help="What it's called in SoulSync.">
              <TextField
                id="dlc-name"
                full
                value={client.name}
                placeholder={client.kind === 'torrent' ? '4K Deluge' : 'Second SABnzbd'}
                onChange={(e) => setField({ name: e.target.value })}
              />
            </SheetField>
            <SheetField label="Client" htmlFor="dlc-type">
              <Select
                id="dlc-type"
                value={client.type}
                options={TYPES[client.kind]}
                onChange={(e) => setField({ type: e.target.value })}
              />
            </SheetField>
            <SheetField label="Address" htmlFor="dlc-url">
              <TextField
                id="dlc-url"
                full
                mono
                value={client.url || ''}
                placeholder={
                  client.kind === 'torrent' ? 'http://deluge:8112' : 'http://sabnzbd:8080'
                }
                onChange={(e) => setField({ url: e.target.value })}
              />
            </SheetField>
            {client.kind === 'usenet' ? (
              <SheetField
                label="API key"
                htmlFor="dlc-api-key"
                help={client.has_api_key ? 'Saved. Type a new one to change it.' : undefined}
              >
                <TextField
                  id="dlc-api-key"
                  full
                  type="password"
                  autoComplete="off"
                  value={client.api_key || ''}
                  onChange={(e) => setField({ api_key: e.target.value })}
                />
              </SheetField>
            ) : null}
            <SheetField label="Username" htmlFor="dlc-user">
              <TextField
                id="dlc-user"
                full
                autoComplete="off"
                value={client.username || ''}
                onChange={(e) => setField({ username: e.target.value })}
              />
            </SheetField>
            <SheetField
              label="Password"
              htmlFor="dlc-pass"
              help={client.has_password ? 'Saved. Type a new one to change it.' : undefined}
            >
              <TextField
                id="dlc-pass"
                full
                type="password"
                autoComplete="new-password"
                value={client.password || ''}
                onChange={(e) => setField({ password: e.target.value })}
              />
            </SheetField>
            <SheetGroup title="Where it puts things" />
            <SheetField
              label={client.kind === 'torrent' ? 'Category / label' : 'Category'}
              htmlFor="dlc-category"
              help="Empty uses soulsync."
            >
              <TextField
                id="dlc-category"
                full
                value={client.category || ''}
                onChange={(e) => setField({ category: e.target.value })}
              />
            </SheetField>
            {client.kind === 'torrent' ? (
              <SheetField
                label="Save path"
                htmlFor="dlc-save"
                help="Where the client saves downloads, as the client sees it. Empty uses the client's own."
              >
                <TextField
                  id="dlc-save"
                  full
                  mono
                  value={client.save_path || ''}
                  onChange={(e) => setField({ save_path: e.target.value })}
                />
              </SheetField>
            ) : null}
            <SheetField
              label="Completed path"
              htmlFor="dlc-completed"
              help="Where SoulSync finds this client's finished downloads, when that isn't the path the client reports (another container)."
            >
              <TextField
                id="dlc-completed"
                full
                mono
                value={client.completed_path || ''}
                onChange={(e) => setField({ completed_path: e.target.value })}
              />
            </SheetField>
            {client.kind === 'torrent' && client.type === 'qbittorrent' ? (
              <SheetField
                label="Start the torrents SoulSync adds"
                htmlFor="dlc-start"
                help="For a qBittorrent set to add torrents stopped."
              >
                <Switch
                  id="dlc-start"
                  checked={!!client.start_torrents}
                  onChange={(e) => setField({ start_torrents: e.target.checked })}
                />
              </SheetField>
            ) : null}
          </>
        ) : null}
      </Sheet>

      <Sheet
        open={!!route}
        onClose={() => setRoute(null)}
        id="download-routing-sheet"
        title={route ? `Where ${route.lib.name} downloads` : 'Library'}
        titleId="download-routing-sheet-title"
        foot={
          <>
            <SheetFootSay>
              {say && route ? <StatusWords tone={say.tone}>{say.text}</StatusWords> : null}
            </SheetFootSay>
            <Btn kind="ghost" onClick={() => void saveRoute(true)}>
              Use the defaults
            </Btn>
            <Btn kind="primary" busy={busy} onClick={() => void saveRoute()}>
              Save
            </Btn>
          </>
        }
      >
        {route ? (
          <RouteFields route={route} pickOptions={pickOptions} setRouteField={setRouteField} />
        ) : null}
      </Sheet>
    </div>
  );
}

function RouteFields({
  route,
  pickOptions,
  setRouteField,
}: {
  route: RouteDraft;
  pickOptions: (kind: ClientKind) => { value: string; label: string }[];
  setRouteField: (field: string, value: string) => void;
}) {
  const show = routeFieldsFor(route.lib.key);
  return (
    <>
      <SheetGroup title="Torrents" />
      <SheetField label="Torrent client" htmlFor="dlr-torrent">
        <Select
          id="dlr-torrent"
          value={route.fields.torrent_client_id === 'default' ? '' : route.fields.torrent_client_id}
          options={pickOptions('torrent')}
          onChange={(e) => setRouteField('torrent_client_id', e.target.value)}
        />
      </SheetField>
      {show.category ? (
        <SheetField label="Category / label" htmlFor="dlr-tcat" help="Empty uses the client's.">
          <TextField
            id="dlr-tcat"
            full
            value={route.fields.torrent_category}
            onChange={(e) => setRouteField('torrent_category', e.target.value)}
          />
        </SheetField>
      ) : null}
      {show.paths ? (
        <SheetField
          label="Save path"
          htmlFor="dlr-tsave"
          help="Where the client saves this library's downloads, as the client sees it. Empty uses the client's."
        >
          <TextField
            id="dlr-tsave"
            full
            mono
            value={route.fields.torrent_save_path}
            onChange={(e) => setRouteField('torrent_save_path', e.target.value)}
          />
        </SheetField>
      ) : null}
      <SheetGroup title="Usenet" />
      <SheetField label="Usenet client" htmlFor="dlr-usenet">
        <Select
          id="dlr-usenet"
          value={route.fields.usenet_client_id === 'default' ? '' : route.fields.usenet_client_id}
          options={pickOptions('usenet')}
          onChange={(e) => setRouteField('usenet_client_id', e.target.value)}
        />
      </SheetField>
      {show.category ? (
        <SheetField label="Category" htmlFor="dlr-ucat" help="Empty uses the client's.">
          <TextField
            id="dlr-ucat"
            full
            value={route.fields.usenet_category}
            onChange={(e) => setRouteField('usenet_category', e.target.value)}
          />
        </SheetField>
      ) : null}
      {show.paths ? (
        <>
          <SheetGroup title="Finished downloads" />
          <SheetField
            label="Completed path"
            htmlFor="dlr-completed"
            help="Where SoulSync finds this library's finished downloads, when that isn't where the client says (another container). Empty uses the client's."
          >
            <TextField
              id="dlr-completed"
              full
              mono
              value={route.fields.completed_path}
              onChange={(e) => setRouteField('completed_path', e.target.value)}
            />
          </SheetField>
        </>
      ) : null}
      {!show.category ? (
        <FieldNote>Music downloads use the client&apos;s own category and folders.</FieldNote>
      ) : null}
    </>
  );
}
