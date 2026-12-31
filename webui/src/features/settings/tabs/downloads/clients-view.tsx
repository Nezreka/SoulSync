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

import { useTranslation } from '@/i18n';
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
  const { t } = useTranslation();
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
    setTests((prev) => ({
      ...prev,
      [key]: {
        tone: 'busy',
        text: t('settings.downloads.clientsView.testing', { defaultValue: 'Testing…' }),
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
              text: t('settings.downloads.clientsView.connected', { defaultValue: 'Connected' }),
            }
          : {
              tone: 'bad',
              text:
                text(data.error) ||
                t('settings.downloads.clientsView.notConnected', {
                  defaultValue: 'Not connected',
                }),
            },
      }));
    } catch {
      setTests((prev) => ({
        ...prev,
        [key]: {
          tone: 'bad',
          text: t('settings.downloads.clientsView.errorTest', { defaultValue: 'Couldn’t test it' }),
        },
      }));
    }
  };

  const remove = async (kind: ClientKind, c: Client) => {
    const used = librariesUsingClient(kind, c.id, libraries);
    const kindWord =
      kind === 'torrent'
        ? t('settings.downloads.clientsView.kindTorrent', { defaultValue: 'torrent' })
        : t('settings.downloads.clientsView.kindUsenet', { defaultValue: 'usenet' });
    const ok = await window.showConfirmDialog?.({
      title: t('settings.downloads.clientsView.removeTitle', {
        name: c.name,
        defaultValue: 'Remove {{name}}?',
      }),
      message: used.length
        ? t('settings.downloads.clientsView.removeAskUsed', {
            names: used.map((l) => l.name).join(', '),
            kind: kindWord,
            name: c.name,
            defaultValue:
              '{{names}} will fall back to the default {{kind}} client. Nothing in {{name}} itself is touched.',
          })
        : t('settings.downloads.clientsView.removeAskUnused', {
            name: c.name,
            defaultValue: 'SoulSync stops using {{name}}. Nothing in {{name}} itself is touched.',
          }),
      confirmText: t('settings.downloads.clientsView.confirmRemove', { defaultValue: 'Remove' }),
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
      setSay({
        tone: 'bad',
        text: t('settings.downloads.clientsView.errorNeedNameAddress', {
          defaultValue: 'A client needs a name and an address.',
        }),
      });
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
        setSay({
          tone: 'bad',
          text:
            text(data.error) ||
            t('settings.downloads.clientsView.errorSaveFailed', {
              defaultValue: 'Couldn’t save it.',
            }),
        });
        return;
      }
      setDraft(null);
      await routingStore.loadRouting();
      void test(draft.kind, id);
    } catch {
      setSay({
        tone: 'bad',
        text: t('settings.downloads.clientsView.errorReachSoulsync', {
          defaultValue: 'Couldn’t reach SoulSync.',
        }),
      });
    } finally {
      setBusy(false);
    }
  };

  const renderClientGroup = (kind: ClientKind, label: string, hint: string) => {
    const list = clients[kind];
    const kindWord =
      kind === 'torrent'
        ? t('settings.downloads.clientsView.kindTorrent', { defaultValue: 'torrent' })
        : t('settings.downloads.clientsView.kindUsenet', { defaultValue: 'usenet' });
    return (
      <Card title={label} hint={hint}>
        <div className={s.cardPad}>
          {list.length ? (
            <Items id={`download-${kind}-client-list`}>
              {list.map((c) => {
                const testResult = tests[`${kind}:${c.id}`];
                const usedBy = librariesUsingClient(kind, c.id, librariesOn(libraries, off));
                const displayName = c.is_default
                  ? c.custom_name ||
                    c.name ||
                    t('settings.downloads.clientsView.clientDefaultType', {
                      type: typeLabel(c.type),
                      defaultValue: 'Default ({{type}})',
                    })
                  : c.name;
                return (
                  <Item key={`${kind}:${c.id}`} data-client={`${kind}:${c.id}`}>
                    <SourceMark id={kind} size="sm" />
                    <div className={s.dlClientMeta}>
                      <div className={s.dlClientTop}>
                        <span className={itemClass.main}>{displayName}</span>
                        {c.is_default ? (
                          <Tag>
                            {t('settings.downloads.clientsView.badgeDefault', {
                              defaultValue: 'Default',
                            })}
                          </Tag>
                        ) : null}
                        <span className={itemClass.dim}>{typeLabel(c.type)}</span>
                        <span className={itemClass.dim}>
                          {c.url ||
                            t('settings.downloads.clientsView.notConfiguredYet', {
                              defaultValue: 'Not configured yet',
                            })}
                        </span>
                      </div>
                      <div className={s.dlClientUsage}>
                        <span className={itemClass.dim}>
                          {usedBy.length
                            ? t('settings.downloads.clientsView.usedBy', {
                                names: usedBy.map((l) => l.name).join(', '),
                                defaultValue: 'Used by: {{names}}',
                              })
                            : t('settings.downloads.clientsView.notAssigned', {
                                defaultValue: 'Not assigned to any library',
                              })}
                        </span>
                        {c.category ? (
                          <span className={itemClass.dim}>
                            {t('settings.downloads.clientsView.defaultCategory', {
                              category: c.category,
                              defaultValue: '· Default category: {{category}}',
                            })}
                          </span>
                        ) : null}
                      </div>
                    </div>
                    <span className={itemClass.cells}>
                      {testResult ? (
                        <StatusWords tone={testResult.tone}>{testResult.text}</StatusWords>
                      ) : null}
                      <Btn small kind="ghost" icon="refresh" onClick={() => void test(kind, c.id)}>
                        {t('settings.downloads.clientsView.btnTest', { defaultValue: 'Test' })}
                      </Btn>
                      {c.is_default ? (
                        <Btn small kind="ghost" icon="gear" onClick={() => onOpenDefault?.(kind)}>
                          {t('settings.downloads.clientsView.btnEdit', { defaultValue: 'Edit' })}
                        </Btn>
                      ) : (
                        <>
                          <Btn small kind="ghost" icon="gear" onClick={() => openClient(kind, c)}>
                            {t('settings.downloads.clientsView.btnEdit', {
                              defaultValue: 'Edit',
                            })}
                          </Btn>
                          <Btn
                            small
                            kind="ghost"
                            aria-label={t('settings.downloads.clientsView.removeAria', {
                              name: c.name,
                              defaultValue: 'Remove {{name}}',
                            })}
                            onClick={() => void remove(kind, c)}
                          >
                            {t('settings.downloads.clientsView.btnRemove', {
                              defaultValue: 'Remove',
                            })}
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
              <span className={itemClass.dim}>
                {t('settings.downloads.clientsView.emptyForKind', {
                  kind: kindWord,
                  defaultValue: 'No {{kind}} client configured yet.',
                })}
              </span>
              <Btn small kind="primary" icon="gear" onClick={() => onOpenDefault?.(kind)}>
                {t('settings.downloads.clientsView.setUpDefault', {
                  kind: kindWord,
                  defaultValue: 'Set up default {{kind}} client',
                })}
              </Btn>
            </div>
          )}
        </div>
        <Row
          label={t('settings.downloads.clientsView.addAnotherLabel', {
            kind: kindWord,
            defaultValue: 'Add another {{kind}} client',
          })}
          help={t('settings.downloads.clientsView.addAnotherHelp', {
            kind: kindWord,
            defaultValue:
              'Optional: add a second {{kind}} client to route specific libraries (like 4K Movies or Audiobooks) separately.',
          })}
        >
          <Btn small icon="plus" onClick={() => openClient(kind)}>
            {t('settings.downloads.clientsView.addClientBtn', {
              kind: kindWord,
              defaultValue: 'Add {{kind}} client',
            })}
          </Btn>
        </Row>
      </Card>
    );
  };

  const draftKindWord =
    draft?.kind === 'torrent'
      ? t('settings.downloads.clientsView.kindTorrent', { defaultValue: 'torrent' })
      : t('settings.downloads.clientsView.kindUsenet', { defaultValue: 'usenet' });

  return (
    <div id="download-clients" data-download-clients="">
      {error ? (
        <Card>
          <Row
            label={t('settings.downloads.clientsView.sectionTitle', {
              defaultValue: 'Download clients',
            })}
            help={error}
          >
            <Btn small onClick={() => void routingStore.loadRouting()}>
              {t('settings.downloads.clientsView.tryAgain', { defaultValue: 'Try again' })}
            </Btn>
          </Row>
        </Card>
      ) : (
        <div className={s.cards}>
          {renderClientGroup(
            'torrent',
            t('settings.downloads.clientsView.torrentClientsTitle', {
              defaultValue: 'Torrent clients',
            }),
            t('settings.downloads.clientsView.torrentClientsHint', {
              defaultValue:
                'qBittorrent, Transmission, Deluge, or aria2 connections shared across libraries',
            }),
          )}
          {renderClientGroup(
            'usenet',
            t('settings.downloads.clientsView.usenetClientsTitle', {
              defaultValue: 'Usenet clients',
            }),
            t('settings.downloads.clientsView.usenetClientsHint', {
              defaultValue: 'SABnzbd or NZBGet connections shared across libraries',
            }),
          )}

          <Card>
            <Row
              label={t('settings.downloads.clientsView.assignLabel', {
                defaultValue: 'Assign clients to libraries',
              })}
              help={t('settings.downloads.clientsView.assignHelp', {
                defaultValue:
                  'Reuse any client above across multiple libraries with independent categories, save paths, and indexers.',
              })}
            >
              <Btn small kind="ghost" onClick={() => nav.go('downloads', 'libraries')}>
                {t('settings.downloads.clientsView.btnOpenLibraryDownloads', {
                  defaultValue: 'Open Library Downloads',
                })}
              </Btn>
            </Row>
            <Row
              label={t('settings.downloads.clientsView.seedingLabel', {
                defaultValue: 'Seeding, stall timeouts and cleanup',
              })}
              help={t('settings.downloads.clientsView.seedingHelp', {
                defaultValue:
                  'Rules governing release selection, stalled torrents, seeding goals, and post-import cleanup live in Policies, separate from client credentials.',
              })}
            >
              <Btn small kind="ghost" onClick={() => nav.go('downloads', 'policies')}>
                {t('settings.downloads.clientsView.btnOpenPolicies', {
                  defaultValue: 'Open Policies',
                })}
              </Btn>
            </Row>
            <More
              label={t('settings.downloads.clientsView.moreFsLabel', {
                defaultValue: 'Filesystem access: the easiest setup',
              })}
              names={t('settings.downloads.clientsView.moreFsNames', {
                defaultValue: 'read once when you install',
              })}
            >
              <Row
                stack
                label={t('settings.downloads.clientsView.sameFolderLabel', {
                  defaultValue: 'Point every downloader at the same folder',
                })}
                help={
                  <>
                    {t('settings.downloads.clientsView.fsIntro', {
                      defaultValue: 'Torrent and usenet clients write files to ',
                    })}
                    <strong>
                      {t('settings.downloads.clientsView.fsOwnFolders', {
                        defaultValue: 'their own download folders',
                      })}
                    </strong>
                    {t('settings.downloads.clientsView.fsNotSoulseek', {
                      defaultValue:
                        ", not Soulseek's. SoulSync needs read access to those folders to import the files. The simplest fix: point all your downloaders (Soulseek, qBittorrent, SABnzbd or NZBGet) at the ",
                    })}
                    <em>{t('settings.downloads.clientsView.fsSame', { defaultValue: 'same' })}</em>
                    {t('settings.downloads.clientsView.fsDownloadFolder', {
                      defaultValue: ' download folder. One folder, one path to get right.',
                    })}
                  </>
                }
              >
                <Note info>
                  <ul>
                    <li>
                      <strong>
                        {t('settings.downloads.clientsView.fsBareMetalTitle', {
                          defaultValue: 'Bare-metal:',
                        })}
                      </strong>
                      {t('settings.downloads.clientsView.fsBareMetalText', {
                        defaultValue:
                          " set every client's download path to the same folder (your existing slskd folder works).",
                      })}
                    </li>
                    <li>
                      <strong>Docker:</strong>
                      {t('settings.downloads.clientsView.fsDockerReuse', {
                        defaultValue: ' reuse the ',
                      })}
                      <code>./downloads</code>
                      {t('settings.downloads.clientsView.fsDockerMount', {
                        defaultValue:
                          ' mount you already have for slskd, and point qBit and SAB at ',
                      })}
                      <code>/downloads</code>
                      {t('settings.downloads.clientsView.fsDockerInside', {
                        defaultValue:
                          ' inside their containers too. Or use the commented placeholders in ',
                      })}
                      <code>docker-compose.yml</code>
                      {t('settings.downloads.clientsView.fsDockerSeparate', {
                        defaultValue: ' if you want separate folders.',
                      })}
                    </li>
                    <li>
                      <strong>
                        {t('settings.downloads.clientsView.fsRemoteTitle', {
                          defaultValue: 'Remote client (NAS or another host):',
                        })}
                      </strong>
                      {t('settings.downloads.clientsView.fsRemoteText', {
                        defaultValue:
                          ' mount the remote folder locally (SMB, NFS or rclone) before SoulSync can see it.',
                      })}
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
        title={
          draft?.isNew
            ? t('settings.downloads.clientsView.addClientTitle', {
                kind: draftKindWord,
                defaultValue: 'Add a {{kind}} client',
              })
            : draft?.name ||
              t('settings.downloads.clientsView.sheetTitleClient', { defaultValue: 'Client' })
        }
        titleId="download-client-sheet-title"
        foot={
          <>
            <SheetFootSay>
              {say && draft ? <StatusWords tone={say.tone}>{say.text}</StatusWords> : null}
            </SheetFootSay>
            <Btn onClick={() => setDraft(null)}>
              {t('common.action.cancel', { defaultValue: 'Cancel' })}
            </Btn>
            <Btn kind="primary" busy={busy} onClick={() => void saveClient()}>
              {draft?.isNew
                ? t('settings.downloads.clientsView.addClientSubmit', {
                    defaultValue: 'Add client',
                  })
                : t('common.action.save', { defaultValue: 'Save' })}
            </Btn>
          </>
        }
      >
        {draft ? (
          <>
            <SheetGroup
              title={t('settings.downloads.clientsView.groupConnection', {
                defaultValue: 'Connection',
              })}
            />
            <SheetField
              label={t('settings.downloads.clientsView.labelName', { defaultValue: 'Name' })}
              htmlFor="dlc-name"
              help={t('settings.downloads.clientsView.nameHelp', {
                defaultValue: "What it's called in SoulSync.",
              })}
            >
              <TextField
                id="dlc-name"
                full
                value={draft.name}
                placeholder={
                  draft.kind === 'torrent'
                    ? t('settings.downloads.clientsView.placeholderTorrentName', {
                        defaultValue: '4K Deluge',
                      })
                    : t('settings.downloads.clientsView.placeholderUsenetName', {
                        defaultValue: 'Second SABnzbd',
                      })
                }
                onChange={(e) => setField({ name: e.target.value })}
              />
            </SheetField>
            <SheetField
              label={t('settings.downloads.clientsView.fieldClient', { defaultValue: 'Client' })}
              htmlFor="dlc-type"
            >
              <Select
                id="dlc-type"
                value={draft.type}
                options={TYPES[draft.kind]}
                onChange={(e) => setField({ type: e.target.value })}
              />
            </SheetField>
            <SheetField
              label={t('settings.downloads.clientsView.fieldWebuiUrl', {
                defaultValue: 'WebUI URL',
              })}
              htmlFor="dlc-url"
            >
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
                label={t('settings.downloads.clientsView.labelApiKey', {
                  defaultValue: 'API key',
                })}
                htmlFor="dlc-api-key"
                help={
                  draft.has_api_key
                    ? t('settings.downloads.clientsView.savedSecretHint', {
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
                  value={draft.api_key || ''}
                  onChange={(e) => setField({ api_key: e.target.value })}
                />
              </SheetField>
            ) : null}
            <SheetField
              label={t('settings.downloads.clientsView.labelUsername', {
                defaultValue: 'Username',
              })}
              htmlFor="dlc-user"
            >
              <TextField
                id="dlc-user"
                full
                autoComplete="off"
                value={draft.username || ''}
                onChange={(e) => setField({ username: e.target.value })}
              />
            </SheetField>
            <SheetField
              label={t('settings.downloads.clientsView.labelPassword', {
                defaultValue: 'Password',
              })}
              htmlFor="dlc-pass"
              help={
                draft.has_password
                  ? t('settings.downloads.clientsView.savedSecretHint', {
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
                value={draft.password || ''}
                onChange={(e) => setField({ password: e.target.value })}
              />
            </SheetField>
            <SheetGroup
              title={t('settings.downloads.clientsView.groupWhereItPuts', {
                defaultValue: 'Where it puts things',
              })}
            />
            <SheetField
              label={
                draft.kind === 'torrent'
                  ? t('settings.downloads.clientsView.fieldCategoryOrLabel', {
                      defaultValue: 'Category or label',
                    })
                  : t('settings.downloads.clientsView.fieldCategory', {
                      defaultValue: 'Category',
                    })
              }
              htmlFor="dlc-category"
              help={t('settings.downloads.clientsView.categoryHelp', {
                defaultValue:
                  'Empty uses soulsync. Libraries can override this in Library Downloads.',
              })}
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
                label={t('settings.downloads.clientsView.labelSavePathOptional', {
                  defaultValue: 'Save path (optional)',
                })}
                htmlFor="dlc-save"
                help={t('settings.downloads.clientsView.savePathHelp', {
                  defaultValue:
                    "Where the client saves downloads, as the client sees it. Empty uses the client's own.",
                })}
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
              label={t('settings.downloads.clientsView.labelCompletedPathOptional', {
                defaultValue: 'Completed path (optional)',
              })}
              htmlFor="dlc-completed"
              help={t('settings.downloads.clientsView.completedPathHelp', {
                defaultValue:
                  "Where SoulSync finds this client's finished downloads when that differs from what the client reports.",
              })}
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
                label={t('settings.downloads.clientsView.labelStartTorrents', {
                  defaultValue: 'Start the torrents SoulSync adds',
                })}
                htmlFor="dlc-start"
                help={t('settings.downloads.clientsView.startTorrentsHelp', {
                  defaultValue: 'For a qBittorrent set to add torrents stopped.',
                })}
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
