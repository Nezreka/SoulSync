/**
 * browse someone's shares (chat.js's peer drawer, same classes): who they
 * are and how their uploads are doing, their folders filtered by text or
 * format, folders that open to their files, and downloads of a file, a
 * whole folder, or whatever's ticked (the dock). friend, block, bookmark
 * and message from the head, as on the user card.
 */
import { useEffect, useMemo, useState } from 'react';

import { useTranslation } from '@/i18n';

import type { ChatUserCard as CardData } from '../-chat.api';

import { chatApi, type ChatApi } from '../-chat.api';
import {
  baseName,
  fileBadge,
  folderBadge,
  selectionTotals,
  visibleDirs,
  visibleFiles,
  type FormatFilter,
  type ShareDir,
  type ShareFile,
} from '../-chat.browse';
import { fmtBytes } from './chat-tools';
import { flipList, onList } from './chat-user-card';

function toast(message: string, type: 'success' | 'error' | 'info' = 'success') {
  (globalThis as { showToast?: (m: string, t?: string) => void }).showToast?.(message, type);
}

export function ChatShareBrowser({
  user,
  api = chatApi,
  onClose,
  onMessage,
  onListsChanged,
}: {
  user: string;
  api?: Pick<ChatApi, 'shares' | 'shareFolder' | 'downloadFrom' | 'user'>;
  onClose: () => void;
  onMessage: (user: string) => void;
  onListsChanged: () => void;
}) {
  const { t } = useTranslation();
  const [dirs, setDirs] = useState<ShareDir[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [card, setCard] = useState<CardData | null>(null);
  const [filter, setFilter] = useState('');
  const [fmt, setFmt] = useState<FormatFilter>('all');
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [cache, setCache] = useState<Record<string, ShareFile[]>>({});
  const [loading, setLoading] = useState<Record<string, boolean>>({});
  const [selected, setSelected] = useState<Record<string, ShareFile>>({});
  const [queueing, setQueueing] = useState(false);
  const [tries, setTries] = useState(0);
  const [, bump] = useState(0);

  useEffect(() => {
    let alive = true;
    setDirs(null);
    setError(null);
    api
      .shares(user)
      .then((r) => alive && setDirs(r.directories ?? []))
      .catch(
        (e: unknown) =>
          alive &&
          setError(
            e instanceof Error
              ? e.message
              : t('chat.browse.loadFailed', { defaultValue: 'Could not browse' }),
          ),
      );
    api
      .user(user)
      .then((c) => alive && setCard(c))
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [api, user, tries, t]);

  const loadFolder = async (dir: string): Promise<ShareFile[] | null> => {
    if (cache[dir]) return cache[dir]!;
    setLoading((l) => ({ ...l, [dir]: true }));
    try {
      const r = await api.shareFolder(user, dir);
      const files = (r.files ?? []).map((f) => ({
        filename: f.filename,
        size: Number(f.size) || 0,
      }));
      setCache((c) => ({ ...c, [dir]: files }));
      return files;
    } catch {
      toast(
        t('chat.browse.readFilesFailed', {
          defaultValue: 'Could not read the files in {{name}}',
          name: baseName(dir),
        }),
        'error',
      );
      return null;
    } finally {
      setLoading((l) => ({ ...l, [dir]: false }));
    }
  };

  const toggle = (dir: string) => {
    const willOpen = !open[dir];
    setOpen((o) => ({ ...o, [dir]: willOpen }));
    if (willOpen) void loadFolder(dir);
  };

  const download = async (files: ShareFile[], what: string) => {
    if (!files.length) {
      toast(t('chat.browse.nothingSelected', { defaultValue: 'Nothing selected' }), 'info');
      return false;
    }
    try {
      const r = await api.downloadFrom(user, files);
      const n = r.queued || files.length;
      toast(
        t('chat.browse.queued', {
          count: n,
          what,
          defaultValue_one: 'Queued {{count}} file from {{what}}, check Downloads',
          defaultValue_other: 'Queued {{count}} files from {{what}}, check Downloads',
        }),
        'success',
      );
      return true;
    } catch (e) {
      toast(
        e instanceof Error
          ? e.message
          : t('chat.browse.queueFailed', { defaultValue: 'Could not queue downloads' }),
        'error',
      );
      return false;
    }
  };

  const shown = useMemo(
    () => (dirs ? visibleDirs(dirs, filter, fmt, cache) : []),
    [dirs, filter, fmt, cache],
  );
  const totals = selectionTotals(selected);
  const status = card?.status;
  const presence =
    status?.presence ||
    status?.status ||
    (status?.isOnline === true
      ? t('chat.browse.online', { defaultValue: 'Online' })
      : status?.isOnline === false
        ? t('chat.browse.offline', { defaultValue: 'Offline' })
        : t('chat.browse.peer', { defaultValue: 'Soulseek Peer' }));
  const info = card?.info;
  const hist = card?.history;
  const formats: [FormatFilter, string][] = [
    ['all', t('chat.browse.formatAll', { defaultValue: 'All' })],
    ['flac', t('chat.browse.formatFlac', { defaultValue: 'FLAC / Lossless' })],
    ['320', t('chat.browse.format320', { defaultValue: 'MP3 320k' })],
    ['vbr', t('chat.browse.formatVbr', { defaultValue: 'VBR / Other' })],
  ];

  const flip = (list: 'friends' | 'blocked' | 'bookmarks') => {
    const on = flipList(list, user);
    bump((n) => n + 1);
    onListsChanged();
    const words = {
      friends: [
        t('chat.browse.friendAdded', { defaultValue: '{{user}} is a friend', user }),
        t('chat.browse.friendRemoved', { defaultValue: "{{user}} isn't a friend any more", user }),
      ],
      blocked: [
        t('chat.browse.blockedToast', { defaultValue: '{{user}} is blocked', user }),
        t('chat.browse.unblocked', { defaultValue: '{{user}} is unblocked', user }),
      ],
      bookmarks: [
        t('chat.browse.bookmarkedToast', { defaultValue: '{{user}} bookmarked', user }),
        t('chat.browse.unbookmarked', { defaultValue: '{{user}} unbookmarked', user }),
      ],
    }[list];
    toast(words[on ? 0 : 1]!, 'success');
  };

  return (
    <>
      <div className="chat-peer-backdrop visible" onClick={onClose} />
      <div
        className="chat-peer-drawer visible"
        role="dialog"
        aria-modal="true"
        aria-label={t('chat.browse.sharesAria', {
          defaultValue: "{{user}}'s shares",
          user,
        })}
        onKeyDown={(e) => e.key === 'Escape' && onClose()}
      >
        <div className="chat-peer-hero">
          <div className="chat-peer-hero-top">
            <div className="chat-peer-identity">
              <div className="chat-peer-av">{user.slice(0, 1).toUpperCase() || '👤'}</div>
              <div className="chat-peer-name-wrap">
                <div className="chat-peer-name">{user}</div>
                <div className="chat-peer-presence">
                  <span className="chat-peer-presence-dot" />
                  <span>{String(presence)}</span>
                </div>
              </div>
            </div>
            <div className="chat-peer-hero-actions">
              <button type="button" className="chat-peer-bm-btn" onClick={() => flip('bookmarks')}>
                {onList('bookmarks', user)
                  ? t('chat.browse.bookmarkedBtn', { defaultValue: '★ Bookmarked' })
                  : t('chat.browse.bookmarkBtn', { defaultValue: '⭐ Bookmark' })}
              </button>
              <button
                type="button"
                className="chat-peer-close"
                title={t('chat.browse.closeTitle', { defaultValue: 'Close (Esc)' })}
                onClick={onClose}
              >
                ×
              </button>
            </div>
          </div>
          <div className="chat-peer-telemetry">
            <div className="chat-peer-stat-card">
              <span className="chat-peer-stat-lbl">
                {t('chat.browse.queueLength', { defaultValue: 'Queue Length' })}
              </span>
              <span className="chat-peer-stat-val">{info?.queueLength ?? '—'}</span>
            </div>
            <div className="chat-peer-stat-card">
              <span className="chat-peer-stat-lbl">
                {t('chat.browse.freeSlots', { defaultValue: 'Free Slots' })}
              </span>
              <span
                className={`chat-peer-stat-val${info?.hasFreeUploadSlot ? ' chat-peer-stat-val--good' : ''}`}
              >
                {info
                  ? info.hasFreeUploadSlot
                    ? t('chat.browse.yes', { defaultValue: 'Yes' })
                    : info.uploadSlots
                      ? String(info.uploadSlots)
                      : t('chat.browse.free', { defaultValue: 'Free' })
                  : '—'}
              </span>
            </div>
            <div className="chat-peer-stat-card">
              <span className="chat-peer-stat-lbl">
                {t('chat.browse.sharedFolders', { defaultValue: 'Shared Folders' })}
              </span>
              <span className="chat-peer-stat-val">{dirs ? dirs.length : '—'}</span>
            </div>
          </div>
          <div className="chat-peer-quickbar">
            {hist && hist.downloads > 0 ? (
              <div className="chat-peer-history-pill">
                ⭐{' '}
                {`${t('chat.browse.downloads', {
                  count: hist.downloads,
                  defaultValue_one: '{{count}} download',
                  defaultValue_other: '{{count}} downloads',
                })}${
                  hist.success_rate != null
                    ? ` · ${t('chat.browse.successRate', {
                        defaultValue: '{{rate}}% success',
                        rate: hist.success_rate,
                      })}`
                    : ''
                }${hist.total_bytes ? ` · ${fmtBytes(hist.total_bytes)}` : ''}`}
              </div>
            ) : null}
            <div className="chat-peer-actions">
              <button type="button" className="chat-peer-act-btn" onClick={() => flip('friends')}>
                {onList('friends', user)
                  ? t('chat.browse.friendOn', { defaultValue: '★ Friend' })
                  : t('chat.browse.friendOff', { defaultValue: '⭐ Friend' })}
              </button>
              <button type="button" className="chat-peer-act-btn" onClick={() => flip('blocked')}>
                {onList('blocked', user)
                  ? t('chat.browse.blockedOn', { defaultValue: '✓ Blocked' })
                  : t('chat.browse.blockOff', { defaultValue: '🚫 Block' })}
              </button>
              <button type="button" className="chat-peer-act-btn" onClick={() => onMessage(user)}>
                {t('chat.browse.message', { defaultValue: '💬 Message' })}
              </button>
            </div>
          </div>
        </div>

        <div className="chat-browse-filter-bar">
          <div className="chat-browse-search-row">
            <input
              className="chat-browse-filter-input"
              type="text"
              placeholder={t('chat.browse.filterPlaceholder', {
                defaultValue: 'Filter folders or search files…',
              })}
              autoComplete="off"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              aria-label={t('chat.browse.filterAria', {
                defaultValue: 'Filter folders or search files',
              })}
            />
            <div className="chat-browse-tree-tools">
              <button
                type="button"
                className="chat-peer-act-btn"
                onClick={() => {
                  const all = Object.fromEntries(shown.map((d) => [d.name, true]));
                  setOpen(all);
                  shown.slice(0, 40).forEach((d) => void loadFolder(d.name));
                }}
              >
                {t('chat.browse.expandAll', { defaultValue: 'Expand all' })}
              </button>
              <button type="button" className="chat-peer-act-btn" onClick={() => setOpen({})}>
                {t('chat.browse.collapseAll', { defaultValue: 'Collapse all' })}
              </button>
            </div>
          </div>
          <div className="chat-browse-format-filters">
            <span className="chat-fmt-filter-label">
              {t('chat.browse.formatLabel', { defaultValue: 'Format:' })}
            </span>
            {formats.map(([k, label]) => (
              <button
                key={k}
                type="button"
                className={`chat-fmt-pill${fmt === k ? ' chat-fmt-pill--active' : ''}`}
                aria-pressed={fmt === k}
                onClick={() => setFmt(k)}
              >
                {label}
              </button>
            ))}
          </div>
        </div>

        <div className="chat-browse-content">
          {error ? (
            <>
              <div className="chat-gif-hint">{error}</div>
              <div className="chat-browse-retry-row">
                <button
                  type="button"
                  className="modal-button modal-button--primary"
                  onClick={() => setTries((n) => n + 1)}
                >
                  {t('chat.browse.tryAgain', { defaultValue: 'Try again' })}
                </button>
              </div>
            </>
          ) : !dirs ? (
            <div className="chat-folder-loading">
              <span className="chat-spinner-micro" />{' '}
              {t('chat.browse.asking', {
                defaultValue: 'Asking {{user}} for their shares…',
                user,
              })}
            </div>
          ) : !shown.length ? (
            <div className="chat-gif-hint">
              {dirs.length
                ? t('chat.browse.noMatch', { defaultValue: 'No folders match that filter' })
                : t('chat.browse.empty', { defaultValue: 'Nothing shared' })}
            </div>
          ) : (
            shown.map((d) => {
              const isOpen = !!open[d.name];
              const badge = folderBadge(d.name);
              const files = cache[d.name] ? visibleFiles(d.name, cache[d.name]!, filter) : null;
              const allTicked = !!files?.length && files.every((x) => selected[x.filename]);
              return (
                <div
                  key={d.name}
                  className={`chat-folder-tree-item${isOpen ? ' chat-folder-tree-item--open' : ''}`}
                >
                  <div className="chat-folder-header">
                    <button
                      type="button"
                      className={`chat-folder-chevron${isOpen ? ' chat-folder-chevron--expanded' : ''}`}
                      title={
                        isOpen
                          ? t('chat.browse.collapse', { defaultValue: 'Collapse' })
                          : t('chat.browse.expand', { defaultValue: 'Expand' })
                      }
                      aria-expanded={isOpen}
                      onClick={() => toggle(d.name)}
                    >
                      ▶
                    </button>
                    <span className="chat-folder-icon">{isOpen ? '📂' : '📁'}</span>
                    <div className="chat-folder-info" title={d.name} onClick={() => toggle(d.name)}>
                      <div className="chat-folder-title-row">
                        <span className="chat-folder-name">{baseName(d.name)}</span>
                        {badge ? (
                          <span className={`chat-folder-badge chat-folder-badge--${badge.kind}`}>
                            {badge.label}
                          </span>
                        ) : null}
                      </div>
                      <span className="chat-folder-meta">
                        {t('chat.browse.fileCount', {
                          count: d.file_count,
                          defaultValue_one: '{{count}} file',
                          defaultValue_other: '{{count}} files',
                        })}
                      </span>
                    </div>
                    <div className="chat-folder-actions">
                      <button
                        type="button"
                        className="chat-folder-dl-btn"
                        title={t('chat.browse.downloadFolderTitle', {
                          defaultValue: 'Download the whole folder',
                        })}
                        onClick={() => {
                          toast(
                            t('chat.browse.fetching', {
                              defaultValue: 'Fetching files in {{name}}…',
                              name: baseName(d.name),
                            }),
                            'info',
                          );
                          void loadFolder(d.name).then((f) => f && download(f, baseName(d.name)));
                        }}
                      >
                        {t('chat.browse.downloadFolder', { defaultValue: '⬇ Download Folder' })}
                      </button>
                    </div>
                  </div>
                  {isOpen ? (
                    <div className="chat-folder-children">
                      {loading[d.name] && !files ? (
                        <div className="chat-folder-loading">
                          <span className="chat-spinner-micro" />{' '}
                          {t('chat.browse.loadingFiles', {
                            defaultValue: 'Loading files in {{name}}…',
                            name: baseName(d.name),
                          })}
                        </div>
                      ) : !files?.length ? (
                        <div className="chat-folder-empty">
                          {t('chat.browse.noFiles', { defaultValue: 'No matching files' })}
                        </div>
                      ) : (
                        <>
                          <div className="chat-folder-subhead">
                            <label className="chat-file-row chat-file-row--folder-all">
                              <input
                                type="checkbox"
                                checked={allTicked}
                                onChange={(e) =>
                                  setSelected((s) => {
                                    const next = { ...s };
                                    for (const x of files) {
                                      if (e.target.checked) next[x.filename] = x;
                                      else delete next[x.filename];
                                    }
                                    return next;
                                  })
                                }
                              />
                              <span className="chat-file-name">
                                {t('chat.browse.selectAll', {
                                  count: files.length,
                                  defaultValue_one: 'Select all in this folder ({{count}} track)',
                                  defaultValue_other:
                                    'Select all in this folder ({{count}} tracks)',
                                })}
                              </span>
                            </label>
                          </div>
                          {files.map((x) => {
                            const fb = fileBadge(x.filename);
                            const on = !!selected[x.filename];
                            return (
                              <label
                                key={x.filename}
                                className={`chat-file-row${on ? ' chat-file-row--selected' : ''}`}
                              >
                                <input
                                  type="checkbox"
                                  checked={on}
                                  onChange={(e) =>
                                    setSelected((s) => {
                                      const next = { ...s };
                                      if (e.target.checked) next[x.filename] = x;
                                      else delete next[x.filename];
                                      return next;
                                    })
                                  }
                                />
                                <span className="chat-file-icon">🎵</span>
                                <span className="chat-file-name" title={x.filename}>
                                  {baseName(x.filename)}
                                </span>
                                {fb ? (
                                  <span className={`chat-audio-badge chat-audio-badge--${fb.kind}`}>
                                    {fb.label}
                                  </span>
                                ) : null}
                                <span className="chat-file-size">{fmtBytes(x.size)}</span>
                                <button
                                  type="button"
                                  className="chat-file-quick-dl"
                                  title={t('chat.browse.downloadTrack', {
                                    defaultValue: 'Download this track',
                                  })}
                                  onClick={(e) => {
                                    e.preventDefault();
                                    void download([x], baseName(x.filename));
                                  }}
                                >
                                  ⬇
                                </button>
                              </label>
                            );
                          })}
                        </>
                      )}
                    </div>
                  ) : null}
                </div>
              );
            })
          )}
        </div>

        {totals.count ? (
          <div className="chat-browse-dock">
            <div className="chat-dock-info">
              <span className="chat-dock-title">
                {t('chat.browse.selected', {
                  count: totals.count,
                  defaultValue_one: '{{count}} file selected',
                  defaultValue_other: '{{count}} files selected',
                })}
              </span>
              <span className="chat-dock-meta">{fmtBytes(totals.bytes)}</span>
            </div>
            <div className="chat-dock-actions">
              <button
                type="button"
                className="chat-dock-btn chat-dock-btn--clear"
                onClick={() => setSelected({})}
              >
                {t('chat.browse.clear', { defaultValue: 'Clear' })}
              </button>
              <button
                type="button"
                className="modal-button modal-button--primary chat-dock-btn chat-dock-btn--download"
                disabled={queueing}
                onClick={() => {
                  setQueueing(true);
                  void download(Object.values(selected), user)
                    .then((ok) => ok && setSelected({}))
                    .finally(() => setQueueing(false));
                }}
              >
                {queueing
                  ? t('chat.browse.queueing', { defaultValue: 'Queueing…' })
                  : t('chat.browse.downloadSelected', { defaultValue: 'Download Selected' })}
              </button>
            </div>
          </div>
        ) : null}
        <div className="chat-peer-drawer-shelf" aria-hidden="true" />
      </div>
    </>
  );
}
