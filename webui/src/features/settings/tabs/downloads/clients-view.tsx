/**
 * Downloads > Clients (#2415): one centralized, consistent home for every
 * torrent and usenet client connection (default and additional alike).
 *
 * - Default and additional clients appear in the same list with the same card
 *   grammar, descriptive names, live Test button, and "Used by" library badges.
 * - Editing the default client opens its clean connection sheet (no music/video
 *   policies mixed in); editing or adding an additional client opens the matching
 *   instance sheet.
 * - Multiple libraries share one client connection without duplicating credentials.
 */

import { useEffect, useState } from 'react';

import { useSidesOff } from '@/platform/features';

import { nav } from '../../nav';
import {
  Btn,
  Card,
  Item,
  Items,
  More,
  Note,
  Row,
  Select,
  Sheet,
  SheetField,
  SheetFootSay,
  SheetGroup,
  StatusWords,
  Switch,
  Tag,
  TextField,
  type Tone,
  itemClass,
} from '../../ui';
import s from '../../ui/settings.module.css';
import { fetchJson } from '../sources-model';
import {
  type Client,
  type ClientKind,
  type DownloadRoutingStore,
  TYPES,
  downloadRoutingStore,
  librariesOn,
  librariesUsingClient,
  newClientId,
  typeLabel,
  useDownloadRouting,
} from './download-routing-store';
import { SourceMark } from './sources-view';

type ClientDraft = Client & {
  kind: ClientKind;
  isNew: boolean;
  password?: string;
  api_key?: string;
};

const text = (v: unknown) => (typeof v === 'string' ? v : '');

export function ClientsView({
  onOpenDefault,
  routingStore = downloadRoutingStore,
  active = false,
}: {
  onOpenDefault?: (kind: ClientKind) => void;
  routingStore?: DownloadRoutingStore;
  active?: boolean;
}) {
  const state = useDownloadRouting(routingStore);
  const off = useSidesOff();
  const { clients, libraries, error } = state;
  const [tests, setTests] = useState<Record<string, { tone: Tone; text: string }>>({});
  const [draft, setDraft] = useState<ClientDraft | null>(null);
  const [busy, setBusy] = useState(false);
  const [say, setSay] = useState<{ tone: Tone; text: string } | null>(null);

  useEffect(() => {
    void routingStore.loadRouting();
  }, [routingStore, active]);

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
    const used = librariesUsingClient(kind, c.id, libraries);
    const ok = await window.showConfirmDialog?.({
      title: `Remove ${c.name}?`,
      message: used.length
        ? `${used.map((l) => l.name).join(', ')} will fall back to the default ${kind} client. Nothing in ${c.name} itself is touched.`
        : `SoulSync stops using ${c.name}. Nothing in ${c.name} itself is touched.`,
      confirmText: 'Remove',
      destructive: true,
    });
    if (!ok) return;
    await fetchJson(`/api/download-clients/instances/${kind}/${encodeURIComponent(c.id)}`, {
      method: 'DELETE',
    });
    await Promise.all(
      used.map((lib) =>
        fetchJson(`/api/download-clients/routing/${encodeURIComponent(lib.key)}`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ [`${kind}_client_id`]: '' }),
        }),
      ),
    );
    await routingStore.loadRouting();
  };

  const openClient = (kind: ClientKind, c?: Client) => {
    setSay(null);
    setDraft(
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

  const setField = (patch: Partial<ClientDraft>) => setDraft((c) => (c ? { ...c, ...patch } : c));

  const saveClient = async () => {
    if (!draft) return;
    if (!draft.name.trim() || !draft.url?.trim()) {
      setSay({ tone: 'bad', text: 'A client needs a name and an address.' });
      return;
    }
    setBusy(true);
    setSay(null);
    const taken = [...clients.torrent, ...clients.usenet].map((c) => c.id);
    const id = draft.isNew ? newClientId(draft.name, taken) : draft.id;
    const body: Record<string, unknown> = {
      kind: draft.kind,
      id,
      name: draft.name.trim(),
      type: draft.type,
      url: draft.url?.trim() || '',
      username: draft.username?.trim() || '',
      category: draft.category?.trim() || '',
      completed_path: draft.completed_path?.trim() || '',
    };
    if (draft.password) body.password = draft.password;
    if (draft.kind === 'usenet' && draft.api_key) body.api_key = draft.api_key;
    if (draft.kind === 'torrent') {
      body.save_path = draft.save_path?.trim() || '';
      body.start_torrents = !!draft.start_torrents;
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
      setDraft(null);
      await routingStore.loadRouting();
      void test(draft.kind, id);
    } catch {
      setSay({ tone: 'bad', text: 'Couldn’t reach SoulSync.' });
    } finally {
      setBusy(false);
    }
  };

  const renderClientGroup = (kind: ClientKind, label: string, hint: string) => {
    const list = clients[kind];
    return (
      <Card title={label} hint={hint}>
        <div className={s.cardPad}>
          {list.length ? (
            <Items id={`download-${kind}-client-list`}>
              {list.map((c) => {
                const t = tests[`${kind}:${c.id}`];
                const usedBy = librariesUsingClient(kind, c.id, librariesOn(libraries, off));
                const displayName = c.is_default
                  ? c.custom_name || c.name || `Default (${typeLabel(c.type)})`
                  : c.name;
                return (
                  <Item key={`${kind}:${c.id}`} data-client={`${kind}:${c.id}`}>
                    <SourceMark id={kind} size="sm" />
                    <div className={s.dlClientMeta}>
                      <div className={s.dlClientTop}>
                        <span className={itemClass.main}>{displayName}</span>
                        {c.is_default ? <Tag>Default</Tag> : null}
                        <span className={itemClass.dim}>{typeLabel(c.type)}</span>
                        <span className={itemClass.dim}>{c.url || 'Not configured yet'}</span>
                      </div>
                      <div className={s.dlClientUsage}>
                        <span className={itemClass.dim}>
                          {usedBy.length
                            ? `Used by: ${usedBy.map((l) => l.name).join(', ')}`
                            : 'Not assigned to any library'}
                        </span>
                        {c.category ? (
                          <span className={itemClass.dim}>· Default category: {c.category}</span>
                        ) : null}
                      </div>
                    </div>
                    <span className={itemClass.cells}>
                      {t ? <StatusWords tone={t.tone}>{t.text}</StatusWords> : null}
                      <Btn small kind="ghost" icon="refresh" onClick={() => void test(kind, c.id)}>
                        Test
                      </Btn>
                      {c.is_default ? (
                        <Btn small kind="ghost" icon="gear" onClick={() => onOpenDefault?.(kind)}>
                          Edit
                        </Btn>
                      ) : (
                        <>
                          <Btn small kind="ghost" icon="gear" onClick={() => openClient(kind, c)}>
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
              })}
            </Items>
          ) : (
            <div className={s.dlEmptyClient}>
              <span className={itemClass.dim}>No {kind} client configured yet.</span>
              <Btn small kind="primary" icon="gear" onClick={() => onOpenDefault?.(kind)}>
                Set up default {kind} client
              </Btn>
            </div>
          )}
        </div>
        <Row
          label={`Add another ${kind} client`}
          help={`Optional: add a second ${kind} client to route specific libraries (like 4K Movies or Audiobooks) separately.`}
        >
          <Btn small icon="plus" onClick={() => openClient(kind)}>
            Add {kind} client
          </Btn>
        </Row>
      </Card>
    );
  };

  return (
    <div id="download-clients" data-download-clients="">
      {error ? (
        <Card>
          <Row label="Download clients" help={error}>
            <Btn small onClick={() => void routingStore.loadRouting()}>
              Try again
            </Btn>
          </Row>
        </Card>
      ) : (
        <div className={s.cards}>
          {renderClientGroup(
            'torrent',
            'Torrent clients',
            'qBittorrent, Transmission, Deluge, or aria2 connections shared across libraries',
          )}
          {renderClientGroup(
            'usenet',
            'Usenet clients',
            'SABnzbd or NZBGet connections shared across libraries',
          )}

          <Card>
            <Row
              label="Assign clients to libraries"
              help="Reuse any client above across multiple libraries with independent categories, save paths, and indexers."
            >
              <Btn small kind="ghost" onClick={() => nav.go('downloads', 'libraries')}>
                Open Library Downloads
              </Btn>
            </Row>
            <Row
              label="Seeding, stall timeouts and cleanup"
              help="Rules governing release selection, stalled torrents, seeding goals, and post-import cleanup live in Policies, separate from client credentials."
            >
              <Btn small kind="ghost" onClick={() => nav.go('downloads', 'policies')}>
                Open Policies
              </Btn>
            </Row>
            <More label="Filesystem access: the easiest setup" names="read once when you install">
              <Row
                stack
                label="Point every downloader at the same folder"
                help={
                  <>
                    Torrent and usenet clients write files to{' '}
                    <strong>their own download folders</strong>, not Soulseek&apos;s. SoulSync needs
                    read access to those folders to import the files. The simplest fix: point all
                    your downloaders (Soulseek, qBittorrent, SABnzbd or NZBGet) at the <em>same</em>{' '}
                    download folder. One folder, one path to get right.
                  </>
                }
              >
                <Note info>
                  <ul>
                    <li>
                      <strong>Bare-metal:</strong> set every client&apos;s download path to the same
                      folder (your existing slskd folder works).
                    </li>
                    <li>
                      <strong>Docker:</strong> reuse the <code>./downloads</code> mount you already
                      have for slskd, and point qBit and SAB at <code>/downloads</code> inside their
                      containers too. Or use the commented placeholders in{' '}
                      <code>docker-compose.yml</code> if you want separate folders.
                    </li>
                    <li>
                      <strong>Remote client (NAS or another host):</strong> mount the remote folder
                      locally (SMB, NFS or rclone) before SoulSync can see it.
                    </li>
                  </ul>
                </Note>
              </Row>
            </More>
          </Card>
        </div>
      )}

      <Sheet
        open={!!draft}
        onClose={() => setDraft(null)}
        id="download-client-sheet"
        title={draft?.isNew ? `Add a ${draft.kind} client` : draft?.name || 'Client'}
        titleId="download-client-sheet-title"
        foot={
          <>
            <SheetFootSay>
              {say && draft ? <StatusWords tone={say.tone}>{say.text}</StatusWords> : null}
            </SheetFootSay>
            <Btn onClick={() => setDraft(null)}>Cancel</Btn>
            <Btn kind="primary" busy={busy} onClick={() => void saveClient()}>
              {draft?.isNew ? 'Add client' : 'Save'}
            </Btn>
          </>
        }
      >
        {draft ? (
          <>
            <SheetGroup title="Connection" />
            <SheetField label="Name" htmlFor="dlc-name" help="What it's called in SoulSync.">
              <TextField
                id="dlc-name"
                full
                value={draft.name}
                placeholder={draft.kind === 'torrent' ? '4K Deluge' : 'Second SABnzbd'}
                onChange={(e) => setField({ name: e.target.value })}
              />
            </SheetField>
            <SheetField label="Client" htmlFor="dlc-type">
              <Select
                id="dlc-type"
                value={draft.type}
                options={TYPES[draft.kind]}
                onChange={(e) => setField({ type: e.target.value })}
              />
            </SheetField>
            <SheetField label="WebUI URL" htmlFor="dlc-url">
              <TextField
                id="dlc-url"
                full
                mono
                value={draft.url || ''}
                placeholder={
                  draft.kind === 'torrent' ? 'http://deluge:8112' : 'http://sabnzbd:8080'
                }
                onChange={(e) => setField({ url: e.target.value })}
              />
            </SheetField>
            {draft.kind === 'usenet' ? (
              <SheetField
                label="API key"
                htmlFor="dlc-api-key"
                help={draft.has_api_key ? 'Saved. Type a new one to change it.' : undefined}
              >
                <TextField
                  id="dlc-api-key"
                  full
                  type="password"
                  autoComplete="off"
                  value={draft.api_key || ''}
                  onChange={(e) => setField({ api_key: e.target.value })}
                />
              </SheetField>
            ) : null}
            <SheetField label="Username" htmlFor="dlc-user">
              <TextField
                id="dlc-user"
                full
                autoComplete="off"
                value={draft.username || ''}
                onChange={(e) => setField({ username: e.target.value })}
              />
            </SheetField>
            <SheetField
              label="Password"
              htmlFor="dlc-pass"
              help={draft.has_password ? 'Saved. Type a new one to change it.' : undefined}
            >
              <TextField
                id="dlc-pass"
                full
                type="password"
                autoComplete="new-password"
                value={draft.password || ''}
                onChange={(e) => setField({ password: e.target.value })}
              />
            </SheetField>
            <SheetGroup title="Where it puts things" />
            <SheetField
              label={draft.kind === 'torrent' ? 'Category or label' : 'Category'}
              htmlFor="dlc-category"
              help="Empty uses soulsync. Libraries can override this in Library Downloads."
            >
              <TextField
                id="dlc-category"
                full
                value={draft.category || ''}
                onChange={(e) => setField({ category: e.target.value })}
              />
            </SheetField>
            {draft.kind === 'torrent' ? (
              <SheetField
                label="Save path (optional)"
                htmlFor="dlc-save"
                help="Where the client saves downloads, as the client sees it. Empty uses the client's own."
              >
                <TextField
                  id="dlc-save"
                  full
                  mono
                  value={draft.save_path || ''}
                  onChange={(e) => setField({ save_path: e.target.value })}
                />
              </SheetField>
            ) : null}
            <SheetField
              label="Completed path (optional)"
              htmlFor="dlc-completed"
              help="Where SoulSync finds this client's finished downloads when that differs from what the client reports."
            >
              <TextField
                id="dlc-completed"
                full
                mono
                value={draft.completed_path || ''}
                onChange={(e) => setField({ completed_path: e.target.value })}
              />
            </SheetField>
            {draft.kind === 'torrent' && draft.type === 'qbittorrent' ? (
              <Row
                label="Start the torrents SoulSync adds"
                htmlFor="dlc-start"
                help="For a qBittorrent set to add torrents stopped."
              >
                <Switch
                  id="dlc-start"
                  checked={!!draft.start_torrents}
                  onChange={(e) => setField({ start_torrents: e.target.checked })}
                />
              </Row>
            ) : null}
          </>
        ) : null}
      </Sheet>
    </div>
  );
}
