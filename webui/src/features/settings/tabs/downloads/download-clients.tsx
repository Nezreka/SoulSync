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

import { t as i18nT, useTranslation } from '@/i18n';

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
    movies: i18nT('settings.downloads.clients.libNameMovies', {
      defaultValue: 'Every movie library (unless set on the library)',
    }),
    tv: i18nT('settings.downloads.clients.libNameTv', {
      defaultValue: 'Every TV library (unless set on the library)',
    }),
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
  if (t && t !== 'default')
    parts.push(
      i18nT('settings.downloads.clients.summaryTorrents', {
        name: name('torrent', t),
        defaultValue: 'torrents to {{name}}',
      }),
    );
  if (u && u !== 'default')
    parts.push(
      i18nT('settings.downloads.clients.summaryUsenet', {
        name: name('usenet', u),
        defaultValue: 'usenet to {{name}}',
      }),
    );
  const cats = [text(o.torrent_category), text(o.usenet_category)].filter(Boolean);
  if (cats.length)
    parts.push(
      i18nT('settings.downloads.clients.summaryCategory', {
        category: [...new Set(cats)].join(' / '),
        defaultValue: 'category {{category}}',
      }),
    );
  if (text(o.torrent_save_path))
    parts.push(
      i18nT('settings.downloads.clients.summarySavesTo', {
        path: text(o.torrent_save_path),
        defaultValue: 'saves to {{path}}',
      }),
    );
  if (!parts.length)
    return i18nT('settings.downloads.clients.summaryDefault', {
      defaultValue: 'The default clients',
    });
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
  const { t } = useTranslation();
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
        setError(
          text(data.error) ||
            t('settings.downloads.clients.errorReadClients', {
              defaultValue: 'Couldn’t read the download clients.',
            }),
        );
        return;
      }
      setError('');
      setClients({
        torrent: (data.torrent as Client[]) || [],
        usenet: (data.usenet as Client[]) || [],
      });
      setLibraries((data.libraries as LibraryRouting[]) || []);
    } catch {
      setError(
        t('settings.downloads.clients.errorReachSoulsync', {
          defaultValue: 'Couldn’t reach SoulSync.',
        }),
      );
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const test = async (kind: ClientKind, id: string) => {
    const key = `${kind}:${id}`;
    setTests((prev) => ({
      ...prev,
      [key]: {
        tone: 'busy',
        text: t('settings.downloads.clients.testing', { defaultValue: 'Testing…' }),
      },
    }));
    try {
      const data = await fetchJson(
        `/api/download-clients/instances/${kind}/${encodeURIComponent(id)}/test`,
        { method: 'POST' },
      );
      setTests((prev) => ({
        ...prev,
        [key]: data.connected
          ? {
              tone: 'ok',
              text: t('settings.downloads.clients.connected', { defaultValue: 'Connected' }),
            }
          : {
              tone: 'bad',
              text:
                text(data.error) ||
                t('settings.downloads.clients.notConnected', { defaultValue: 'Not connected' }),
            },
      }));
    } catch {
      setTests((prev) => ({
        ...prev,
        [key]: {
          tone: 'bad',
          text: t('settings.downloads.clients.errorTest', { defaultValue: 'Couldn’t test it' }),
        },
      }));
    }
  };

  const remove = async (kind: ClientKind, c: Client) => {
    const used = libraries.some((lib) => lib.overrides?.[`${kind}_client_id`] === c.id);
    const ok = await window.showConfirmDialog?.({
      title: t('settings.downloads.clients.removeTitle', {
        name: c.name,
        defaultValue: 'Remove {{name}}?',
      }),
      message: used
        ? t('settings.downloads.clients.removeAskUsed', {
            name: c.name,
            defaultValue:
              'Libraries set to {{name}} go back to the default client. Nothing in {{name}} itself is touched.',
          })
        : t('settings.downloads.clients.removeAskUnused', {
            name: c.name,
            defaultValue: 'SoulSync stops using {{name}}. Nothing in {{name}} itself is touched.',
          }),
      confirmText: t('settings.downloads.clients.confirmRemove', { defaultValue: 'Remove' }),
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
      setSay({
        tone: 'bad',
        text: t('settings.downloads.clients.errorNeedNameAddress', {
          defaultValue: 'A client needs a name and an address.',
        }),
      });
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
        setSay({
          tone: 'bad',
          text:
            text(data.error) ||
            t('settings.downloads.clients.errorSaveFailed', { defaultValue: 'Couldn’t save it.' }),
        });
        return;
      }
      setClient(null);
      await load();
      void test(client.kind, id);
    } catch {
      setSay({
        tone: 'bad',
        text: t('settings.downloads.clients.errorReachSoulsync', {
          defaultValue: 'Couldn’t reach SoulSync.',
        }),
      });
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
        setSay({
          tone: 'bad',
          text:
            text(data.error) ||
            t('settings.downloads.clients.errorSaveFailed', { defaultValue: 'Couldn’t save it.' }),
        });
        return;
      }
      setRoute(null);
      await load();
    } catch {
      setSay({
        tone: 'bad',
        text: t('settings.downloads.clients.errorReachSoulsync', {
          defaultValue: 'Couldn’t reach SoulSync.',
        }),
      });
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
      const testResult = tests[`${kind}:${c.id}`];
      return (
        <Item key={`${kind}:${c.id}`} data-client={`${kind}:${c.id}`}>
          <span className={itemClass.main}>
            {c.is_default
              ? t('settings.downloads.clients.badgeDefault', { defaultValue: 'Default' })
              : c.name}
          </span>
          <span className={itemClass.dim}>{typeLabel(c.type)}</span>
          <span className={itemClass.dim}>
            {c.url || t('settings.downloads.clients.noAddress', { defaultValue: 'No address' })}
          </span>
          <span className={itemClass.cells}>
            {testResult ? (
              <StatusWords tone={testResult.tone}>{testResult.text}</StatusWords>
            ) : null}
            <Btn small kind="ghost" icon="refresh" onClick={() => void test(kind, c.id)}>
              {t('settings.downloads.clients.btnTest', { defaultValue: 'Test' })}
            </Btn>
            {c.is_default ? (
              <Btn small kind="ghost" icon="gear" onClick={() => onOpenDefault?.(kind)}>
                {t('settings.downloads.clients.btnSettings', { defaultValue: 'Settings' })}
              </Btn>
            ) : (
              <>
                <Btn small kind="ghost" onClick={() => openClient(kind, c)}>
                  {t('settings.downloads.clients.btnEdit', { defaultValue: 'Edit' })}
                </Btn>
                <Btn
                  small
                  kind="ghost"
                  aria-label={t('settings.downloads.clients.removeAria', {
                    name: c.name,
                    defaultValue: 'Remove {{name}}',
                  })}
                  onClick={() => void remove(kind, c)}
                >
                  {t('settings.downloads.clients.btnRemove', { defaultValue: 'Remove' })}
                </Btn>
              </>
            )}
          </span>
        </Item>
      );
    });

  const shown = shownLibraries(libraries);
  const newKindWord =
    client?.kind === 'torrent'
      ? t('settings.downloads.clients.kindTorrent', { defaultValue: 'torrent' })
      : t('settings.downloads.clients.kindUsenet', { defaultValue: 'usenet' });
  const pickOptions = (kind: ClientKind) => [
    {
      value: '',
      label: t('settings.downloads.clients.pickDefaultClient', {
        defaultValue: 'The default client',
      }),
    },
    ...clients[kind].filter((c) => !c.is_default).map((c) => ({ value: c.id, label: c.name })),
  ];

  return (
    <div id="download-clients" data-download-clients="">
      <SectionLabel
        title={t('settings.downloads.clients.sectionTitle', { defaultValue: 'Download clients' })}
        hint={t('settings.downloads.clients.sectionHint', {
          defaultValue:
            'More than one torrent or usenet client, and which library downloads through which',
        })}
      />
      <Card>
        {error ? (
          <Row
            label={t('settings.downloads.clients.sectionTitle', {
              defaultValue: 'Download clients',
            })}
            help={error}
          >
            <Btn small onClick={() => void load()}>
              {t('settings.downloads.clients.tryAgain', { defaultValue: 'Try again' })}
            </Btn>
          </Row>
        ) : (
          <>
            <Row
              stack
              label={t('settings.downloads.clients.yourClientsLabel', {
                defaultValue: 'Your download clients',
              })}
              help={t('settings.downloads.clients.yourClientsHelp', {
                defaultValue:
                  'The default clients come from the Torrent and Usenet settings. Add more to send a library somewhere else: a 4K library to its own Deluge, audiobooks to their own qBittorrent.',
              })}
            >
              <Items id="download-client-list">
                {clientRows('torrent')}
                {clientRows('usenet')}
              </Items>
            </Row>
            <Row
              label={t('settings.downloads.clients.addClientLabel', {
                defaultValue: 'Add a client',
              })}
            >
              <Btn small icon="plus" onClick={() => openClient('torrent')}>
                {t('settings.downloads.clients.btnTorrentClient', {
                  defaultValue: 'Torrent client',
                })}
              </Btn>
              <Btn small icon="plus" onClick={() => openClient('usenet')}>
                {t('settings.downloads.clients.btnUsenetClient', {
                  defaultValue: 'Usenet client',
                })}
              </Btn>
            </Row>
            <Row
              stack
              label={t('settings.downloads.clients.whereLabel', {
                defaultValue: 'Where each library downloads',
              })}
              help={t('settings.downloads.clients.whereHelp', {
                defaultValue:
                  "A library with nothing set uses the default clients. A video library's sources, indexers and category stay on its own card in the library settings.",
              })}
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
                        aria-label={t('settings.downloads.clients.changeWhereAria', {
                          name: lib.name,
                          defaultValue: 'Change where {{name}} downloads',
                        })}
                        onClick={() => openRoute(lib)}
                      >
                        {t('settings.downloads.clients.btnChange', { defaultValue: 'Change' })}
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
        title={
          client?.isNew
            ? t('settings.downloads.clients.addClientTitle', {
                kind: newKindWord,
                defaultValue: 'Add a {{kind}} client',
              })
            : client?.name ||
              t('settings.downloads.clients.sheetTitleClient', { defaultValue: 'Client' })
        }
        titleId="download-client-sheet-title"
        foot={
          <>
            <SheetFootSay>
              {say && client ? <StatusWords tone={say.tone}>{say.text}</StatusWords> : null}
            </SheetFootSay>
            <Btn onClick={() => setClient(null)}>
              {t('common.action.cancel', { defaultValue: 'Cancel' })}
            </Btn>
            <Btn kind="primary" busy={busy} onClick={() => void saveClient()}>
              {client?.isNew
                ? t('settings.downloads.clients.addClientSubmit', { defaultValue: 'Add client' })
                : t('common.action.save', { defaultValue: 'Save' })}
            </Btn>
          </>
        }
      >
        {client ? (
          <>
            <SheetGroup
              title={t('settings.downloads.clients.groupConnection', {
                defaultValue: 'Connection',
              })}
            />
            <SheetField
              label={t('settings.downloads.clients.labelName', { defaultValue: 'Name' })}
              htmlFor="dlc-name"
              help={t('settings.downloads.clients.nameHelp', {
                defaultValue: "What it's called in SoulSync.",
              })}
            >
              <TextField
                id="dlc-name"
                full
                value={client.name}
                placeholder={
                  client.kind === 'torrent'
                    ? t('settings.downloads.clients.placeholderTorrentName', {
                        defaultValue: '4K Deluge',
                      })
                    : t('settings.downloads.clients.placeholderUsenetName', {
                        defaultValue: 'Second SABnzbd',
                      })
                }
                onChange={(e) => setField({ name: e.target.value })}
              />
            </SheetField>
            <SheetField
              label={t('settings.downloads.clients.fieldClient', { defaultValue: 'Client' })}
              htmlFor="dlc-type"
            >
              <Select
                id="dlc-type"
                value={client.type}
                options={TYPES[client.kind]}
                onChange={(e) => setField({ type: e.target.value })}
              />
            </SheetField>
            <SheetField
              label={t('settings.downloads.clients.fieldAddress', { defaultValue: 'Address' })}
              htmlFor="dlc-url"
            >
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
                label={t('settings.downloads.clients.labelApiKey', { defaultValue: 'API key' })}
                htmlFor="dlc-api-key"
                help={
                  client.has_api_key
                    ? t('settings.downloads.clients.savedSecretHint', {
                        defaultValue: 'Saved. Type a new one to change it.',
                      })
                    : undefined
                }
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
            <SheetField
              label={t('settings.downloads.clients.labelUsername', {
                defaultValue: 'Username',
              })}
              htmlFor="dlc-user"
            >
              <TextField
                id="dlc-user"
                full
                autoComplete="off"
                value={client.username || ''}
                onChange={(e) => setField({ username: e.target.value })}
              />
            </SheetField>
            <SheetField
              label={t('settings.downloads.clients.labelPassword', { defaultValue: 'Password' })}
              htmlFor="dlc-pass"
              help={
                client.has_password
                  ? t('settings.downloads.clients.savedSecretHint', {
                      defaultValue: 'Saved. Type a new one to change it.',
                    })
                  : undefined
              }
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
            <SheetGroup
              title={t('settings.downloads.clients.groupWhereItPuts', {
                defaultValue: 'Where it puts things',
              })}
            />
            <SheetField
              label={
                client.kind === 'torrent'
                  ? t('settings.downloads.clients.fieldCategoryLabel', {
                      defaultValue: 'Category / label',
                    })
                  : t('settings.downloads.clients.fieldCategory', { defaultValue: 'Category' })
              }
              htmlFor="dlc-category"
              help={t('settings.downloads.clients.categoryHelp', {
                defaultValue: 'Empty uses soulsync.',
              })}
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
                label={t('settings.downloads.clients.labelSavePath', {
                  defaultValue: 'Save path',
                })}
                htmlFor="dlc-save"
                help={t('settings.downloads.clients.savePathHelp', {
                  defaultValue:
                    "Where the client saves downloads, as the client sees it. Empty uses the client's own.",
                })}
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
              label={t('settings.downloads.clients.labelCompletedPath', {
                defaultValue: 'Completed path',
              })}
              htmlFor="dlc-completed"
              help={t('settings.downloads.clients.completedPathHelp', {
                defaultValue:
                  "Where SoulSync finds this client's finished downloads, when that isn't the path the client reports (another container).",
              })}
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
                label={t('settings.downloads.clients.labelStartTorrents', {
                  defaultValue: 'Start the torrents SoulSync adds',
                })}
                htmlFor="dlc-start"
                help={t('settings.downloads.clients.startTorrentsHelp', {
                  defaultValue: 'For a qBittorrent set to add torrents stopped.',
                })}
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
        title={
          route
            ? t('settings.downloads.clients.routeTitle', {
                name: route.lib.name,
                defaultValue: 'Where {{name}} downloads',
              })
            : t('settings.downloads.clients.routeTitleFallback', { defaultValue: 'Library' })
        }
        titleId="download-routing-sheet-title"
        foot={
          <>
            <SheetFootSay>
              {say && route ? <StatusWords tone={say.tone}>{say.text}</StatusWords> : null}
            </SheetFootSay>
            <Btn kind="ghost" onClick={() => void saveRoute(true)}>
              {t('settings.downloads.clients.useDefaults', {
                defaultValue: 'Use the defaults',
              })}
            </Btn>
            <Btn kind="primary" busy={busy} onClick={() => void saveRoute()}>
              {t('common.action.save', { defaultValue: 'Save' })}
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
  const { t } = useTranslation();
  const show = routeFieldsFor(route.lib.key);
  return (
    <>
      <SheetGroup
        title={t('settings.downloads.clients.groupTorrents', { defaultValue: 'Torrents' })}
      />
      <SheetField
        label={t('settings.downloads.clients.labelTorrentClient', {
          defaultValue: 'Torrent client',
        })}
        htmlFor="dlr-torrent"
      >
        <Select
          id="dlr-torrent"
          value={route.fields.torrent_client_id === 'default' ? '' : route.fields.torrent_client_id}
          options={pickOptions('torrent')}
          onChange={(e) => setRouteField('torrent_client_id', e.target.value)}
        />
      </SheetField>
      {show.category ? (
        <SheetField
          label={t('settings.downloads.clients.fieldCategoryLabel', {
            defaultValue: 'Category / label',
          })}
          htmlFor="dlr-tcat"
          help={t('settings.downloads.clients.categoryRouteHelp', {
            defaultValue: "Empty uses the client's.",
          })}
        >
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
          label={t('settings.downloads.clients.labelSavePath', { defaultValue: 'Save path' })}
          htmlFor="dlr-tsave"
          help={t('settings.downloads.clients.savePathRouteHelp', {
            defaultValue:
              "Where the client saves this library's downloads, as the client sees it. Empty uses the client's.",
          })}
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
      <SheetGroup title={t('settings.downloads.clients.groupUsenet', { defaultValue: 'Usenet' })} />
      <SheetField
        label={t('settings.downloads.clients.labelUsenetClient', {
          defaultValue: 'Usenet client',
        })}
        htmlFor="dlr-usenet"
      >
        <Select
          id="dlr-usenet"
          value={route.fields.usenet_client_id === 'default' ? '' : route.fields.usenet_client_id}
          options={pickOptions('usenet')}
          onChange={(e) => setRouteField('usenet_client_id', e.target.value)}
        />
      </SheetField>
      {show.category ? (
        <SheetField
          label={t('settings.downloads.clients.fieldCategory', { defaultValue: 'Category' })}
          htmlFor="dlr-ucat"
          help={t('settings.downloads.clients.categoryRouteHelp', {
            defaultValue: "Empty uses the client's.",
          })}
        >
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
          <SheetGroup
            title={t('settings.downloads.clients.groupFinishedDownloads', {
              defaultValue: 'Finished downloads',
            })}
          />
          <SheetField
            label={t('settings.downloads.clients.labelCompletedPath', {
              defaultValue: 'Completed path',
            })}
            htmlFor="dlr-completed"
            help={t('settings.downloads.clients.completedPathRouteHelp', {
              defaultValue:
                "Where SoulSync finds this library's finished downloads, when that isn't where the client says (another container). Empty uses the client's.",
            })}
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
        <FieldNote>
          {t('settings.downloads.clients.noteMusicUsesClient', {
            defaultValue: "Music downloads use the client's own category and folders.",
          })}
        </FieldNote>
      ) : null}
    </>
  );
}
