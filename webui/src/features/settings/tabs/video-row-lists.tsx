/**
 * The video side's two row editors (SETTINGS_PORT.md, video pass V3c):
 * Notifications on the Connections tab (a Discord / webhook / Telegram
 * connection per block, the events it hears as chips, Test, a delete that
 * asks first; on the parts since settings-bic phase 6) and Import Lists on the
 * Discovery tab (a TMDB / IMDb / Plex list per row, on the parts since
 * settings-bic phase 5: column headers, a delete that asks first). Were
 * video-settings.js.
 * Each loads each time the video settings page is shown; a row saves alone
 * when one of its fields changes (a text field when it is left), as before.
 *
 * As before, the rows are drawn from the server's list when it loads and
 * when a row is added or removed; a row saved keeps what was typed in it (the
 * page did not draw it again), except a notification whose type changed,
 * which is drawn again so its URL or token fields swap.
 */

import { useEffect, useRef, useSyncExternalStore } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import { Btn, Card, CheckChips, Note, Row as SettingRow, Select, Switch, TextField } from '../ui';
import s from '../ui/settings.module.css';
import { videoShown } from './video-shown';

/** [value, label] with the label read in the current language when shown */
function optionPair(value: string, label: () => string): [string, string] {
  const pair: [string, string] = [value, ''];
  Object.defineProperty(pair, 1, { get: label, enumerable: true });
  return pair;
}

type Row = Record<string, unknown> & { id: number };

const toast = (message: string, type: string) =>
  (window as Window & { showToast?: (m: string, t: string) => void }).showToast?.(message, type);
const str = (v: unknown) => (typeof v === 'string' ? v : typeof v === 'number' ? String(v) : '');

/**
 * One list: the server's rows, the rows as last drawn, and what each drawn
 * row's fields hold now.
 */
function createRows(url: string) {
  let state = {
    /** null until loaded: the editor shows nothing (a non-admin's 403 too) */
    rows: null as Row[] | null,
    drawn: [] as Row[],
    fields: {} as Record<number, Row>,
    /** extra from the load (the notification events) */
    extra: {} as Record<string, unknown>,
  };
  const listeners = new Set<() => void>();
  const set = (next: Partial<typeof state>) => {
    state = { ...state, ...next };
    for (const listener of listeners) listener();
  };
  /** draw the rows again from the server's list */
  const draw = (rows: Row[]) =>
    set({
      rows,
      drawn: rows.map((r) => ({ ...r })),
      fields: Object.fromEntries(rows.map((r) => [r.id, { ...r }])),
    });

  return {
    url,
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    get: () => state,
    load: async (key: string) => {
      try {
        const r = await fetch(url, { headers: { Accept: 'application/json' } });
        const d = r.ok ? ((await r.json()) as Record<string, unknown> | null) : null;
        if (!d) return;
        state = { ...state, extra: d };
        draw((d[key] as Row[]) || []);
      } catch {
        // non-admins get a 403: the section stays empty
      }
    },
    draw,
    edit: (id: number, field: string, value: unknown) =>
      set({ fields: { ...state.fields, [id]: { ...state.fields[id], [field]: value } } }),
    /** a row saved: the server's copy replaces the list's, not what is shown */
    saved: (res: Row) => set({ rows: (state.rows || []).map((r) => (r.id === res.id ? res : r)) }),
    reset: () => {
      state = { rows: null, drawn: [], fields: {}, extra: {} };
    },
  };
}

export const importLists = createRows('/api/video/downloads/config/import-lists');
export const notifications = createRows('/api/video/notifications');
type Rows = ReturnType<typeof createRows>;

function useRows(model: Rows) {
  return useSyncExternalStore(model.subscribe, model.get);
}

const post = (url: string, body: unknown) =>
  fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });

if (typeof document !== 'undefined') {
  let seen = videoShown.get();
  videoShown.subscribe(() => {
    if (videoShown.get() === seen) return;
    seen = videoShown.get();
    void importLists.load('lists');
    void notifications.load('connections');
  });
}

/** the browser's change event inside a row, which saves that row. it is
 *  heard before React's own (React listens at its root), so the row is read
 *  off the page, as the page did */
function useRowChange(onChange: (row: HTMLElement, field: string | null) => void) {
  const host = useRef<HTMLDivElement | null>(null);
  const latest = useRef(onChange);
  latest.current = onChange;
  useEffect(() => {
    const el = host.current;
    if (!el) return;
    const changed = (event: Event) => {
      const target = event.target as HTMLElement;
      const row = target.closest<HTMLElement>('[data-vq-implist], [data-vq-notify]');
      if (!row) return;
      latest.current(
        row,
        target.getAttribute('data-vq-nt-f') || target.getAttribute('data-vq-il-f'),
      );
    };
    el.addEventListener('change', changed);
    return () => el.removeEventListener('change', changed);
  }, []);
  return host;
}

// ── import lists ──

/** a field of a row, off the page */
function rowValue(row: HTMLElement, attr: string, k: string): string | boolean {
  const el = row.querySelector<HTMLInputElement>(`[${attr}="${k}"]`);
  return el ? (el.type === 'checkbox' ? el.checked : el.value) : '';
}

/** _impListFromRow */
function listBody(row: HTMLElement) {
  const val = (k: string) => rowValue(row, 'data-vq-il-f', k);
  return {
    id: parseInt(row.getAttribute('data-vq-implist') || '', 10),
    name: val('name'),
    source: val('source'),
    ref: val('ref'),
    media: val('media'),
    monitor: val('monitor'),
    enabled: val('enabled'),
  };
}

export const IMPORT_SOURCES: Array<[string, string]> = [
  optionPair('tmdb_list', () =>
    i18nT('settings.common.videoRowLists.importSourceTmdbList', { defaultValue: 'TMDB list' }),
  ),
  optionPair('tmdb_chart', () =>
    i18nT('settings.common.videoRowLists.importSourceTmdbChart', { defaultValue: 'TMDB chart' }),
  ),
  optionPair('imdb_list', () =>
    i18nT('settings.common.videoRowLists.importSourceImdbList', { defaultValue: 'IMDb list' }),
  ),
  optionPair('plex_watchlist', () =>
    i18nT('settings.common.videoRowLists.importSourcePlexWatchlist', {
      defaultValue: 'Plex Watchlist',
    }),
  ),
];

/** what goes in the List field, by where the list comes from */
export const IMPORT_REF_HINT: Record<string, string> = {
  get tmdb_list() {
    return i18nT('settings.common.videoRowLists.refHintTmdbList', { defaultValue: 'TMDB list id' });
  },
  get tmdb_chart() {
    return i18nT('settings.common.videoRowLists.refHintTmdbChart', {
      defaultValue: 'chart, like trending_movies',
    });
  },
  get imdb_list() {
    return i18nT('settings.common.videoRowLists.refHintImdbList', {
      defaultValue: 'IMDb ls id or link',
    });
  },
  get plex_watchlist() {
    return i18nT('settings.common.videoRowLists.refHintPlexWatchlist', {
      defaultValue: 'not needed',
    });
  },
};

const IMPORT_MEDIA: Array<[string, string]> = [
  optionPair('both', () =>
    i18nT('settings.common.videoRowLists.mediaBoth', { defaultValue: 'Both' }),
  ),
  optionPair('movie', () =>
    i18nT('settings.common.videoRowLists.mediaMovies', { defaultValue: 'Movies' }),
  ),
  optionPair('show', () =>
    i18nT('settings.common.videoRowLists.mediaShows', { defaultValue: 'Shows' }),
  ),
];

const IMPORT_MONITOR: Array<[string, string]> = [
  optionPair('future', () =>
    i18nT('settings.common.videoRowLists.monitorFuture', { defaultValue: 'Future episodes' }),
  ),
  optionPair('all', () =>
    i18nT('settings.common.videoRowLists.monitorAll', { defaultValue: 'All aired' }),
  ),
  optionPair('latest_season', () =>
    i18nT('settings.common.videoRowLists.monitorLatestSeason', { defaultValue: 'Latest season' }),
  ),
  optionPair('first_season', () =>
    i18nT('settings.common.videoRowLists.monitorFirstSeason', { defaultValue: 'First season' }),
  ),
  optionPair('pilot', () =>
    i18nT('settings.common.videoRowLists.monitorPilot', { defaultValue: 'Pilot' }),
  ),
];

const opts = (list: Array<[string, string]>) => list.map(([value, label]) => ({ value, label }));

/** the lists as the hero reads them: null until they loaded */
export function useImportListLines() {
  const { rows, drawn, fields } = useRows(importLists);
  if (rows === null) return null;
  return drawn.map((l) => ({
    name: str(fields[l.id]?.name),
    enabled: !!fields[l.id]?.enabled,
  }));
}

function ImportListRows() {
  const { t } = useTranslation();
  const { rows, drawn, fields } = useRows(importLists);
  const host = useRowChange((row) => {
    void (async () => {
      try {
        const r = await post(importLists.url, listBody(row));
        const res = r.ok ? ((await r.json()) as (Row & { success?: boolean }) | null) : null;
        if (!res || !res.success) {
          toast(
            t('settings.common.videoRowLists.listErrorInvalid', {
              defaultValue: 'A list needs a valid source and list',
            }),
            'error',
          );
          return;
        }
        importLists.saved(res);
      } catch {
        toast(
          t('settings.common.videoRowLists.listErrorSave', {
            defaultValue: 'Couldn’t save the list',
          }),
          'error',
        );
      }
    })();
  });

  async function remove(id: number) {
    const name =
      str(fields[id]?.name).trim() ||
      t('settings.common.videoRowLists.listFallbackName', { defaultValue: 'this list' });
    const confirm = window.showConfirmDialog;
    if (confirm) {
      const ok = await confirm({
        title: t('settings.common.videoRowLists.deleteTitle', {
          defaultValue: 'Delete {{name}}?',
          name,
        }),
        message: t('settings.common.videoRowLists.deleteListMessage', {
          defaultValue: 'SoulSync stops watching it. What it already added stays where it is.',
        }),
        confirmText: t('common.action.delete', { defaultValue: 'Delete' }),
        cancelText: t('settings.common.videoRowLists.keepIt', { defaultValue: 'Keep it' }),
        destructive: true,
      });
      if (!ok) return;
    }
    try {
      const r = await fetch(`${importLists.url}/${id}`, { method: 'DELETE' });
      const res = r.ok ? ((await r.json()) as { success?: boolean } | null) : null;
      if (!res || !res.success) throw new Error();
      importLists.draw((importLists.get().rows || []).filter((l) => l.id !== id));
    } catch {
      toast(
        t('settings.common.videoRowLists.listErrorDelete', {
          defaultValue: 'Couldn’t delete the list',
        }),
        'error',
      );
    }
  }

  const field = (id: number, k: string) => str(fields[id]?.[k]);
  const edit = (id: number, k: string) => (event: { target: { value: string } }) =>
    importLists.edit(id, k, event.target.value);

  return (
    <div id="vq-implist-rows" className={s.cardPad} ref={host}>
      {rows === null ? null : drawn.length ? (
        <>
          <div className={s.ilHead} aria-hidden="true">
            <span>{t('settings.common.videoRowLists.name', { defaultValue: 'Name' })}</span>
            <span>{t('settings.common.videoRowLists.from', { defaultValue: 'From' })}</span>
            <span>{t('settings.common.videoRowLists.list', { defaultValue: 'List' })}</span>
            <span>{t('settings.common.videoRowLists.adds', { defaultValue: 'Adds' })}</span>
            <span>
              {t('settings.common.videoRowLists.followedShowCol', {
                defaultValue: 'A followed show gets',
              })}
            </span>
            <span>{t('settings.common.videoRowLists.on', { defaultValue: 'On' })}</span>
            <span />
          </div>
          {drawn.map((l) => {
            const name =
              field(l.id, 'name').trim() ||
              t('settings.common.videoRowLists.listFallbackName', { defaultValue: 'this list' });
            const source = field(l.id, 'source');
            const movies = field(l.id, 'media') === 'movie';
            return (
              <div className={s.ilRow} key={l.id} data-vq-implist={l.id}>
                <TextField
                  full
                  data-vq-il-f="name"
                  aria-label={t('settings.common.videoRowLists.listNameAria', {
                    defaultValue: 'List name',
                  })}
                  placeholder={t('settings.common.videoRowLists.name', { defaultValue: 'Name' })}
                  value={field(l.id, 'name')}
                  onChange={edit(l.id, 'name')}
                />
                <Select
                  data-vq-il-f="source"
                  aria-label={t('settings.common.videoRowLists.from', { defaultValue: 'From' })}
                  value={source}
                  options={opts(IMPORT_SOURCES)}
                  onChange={edit(l.id, 'source')}
                />
                <TextField
                  full
                  mono
                  data-vq-il-f="ref"
                  aria-label={t('settings.common.videoRowLists.list', { defaultValue: 'List' })}
                  placeholder={
                    IMPORT_REF_HINT[source] ??
                    t('settings.common.videoRowLists.refHintFallback', {
                      defaultValue: 'list id, chart or ls id',
                    })
                  }
                  value={field(l.id, 'ref')}
                  onChange={edit(l.id, 'ref')}
                />
                <Select
                  data-vq-il-f="media"
                  aria-label={t('settings.common.videoRowLists.adds', { defaultValue: 'Adds' })}
                  value={field(l.id, 'media')}
                  options={opts(IMPORT_MEDIA)}
                  onChange={edit(l.id, 'media')}
                />
                <Select
                  data-vq-il-f="monitor"
                  aria-label={t('settings.common.videoRowLists.followedShowAria', {
                    defaultValue: 'What a followed show gets',
                  })}
                  title={
                    movies
                      ? t('settings.common.videoRowLists.onlyShowsTitle', {
                          defaultValue: 'Only used for shows',
                        })
                      : undefined
                  }
                  className={movies ? s.ilDim : undefined}
                  value={field(l.id, 'monitor')}
                  options={opts(IMPORT_MONITOR)}
                  onChange={edit(l.id, 'monitor')}
                />
                <Switch
                  data-vq-il-f="enabled"
                  aria-label={t('settings.common.videoRowLists.useListAria', {
                    defaultValue: 'Use this list',
                  })}
                  checked={!!fields[l.id]?.enabled}
                  onChange={(event) => importLists.edit(l.id, 'enabled', event.target.checked)}
                />
                <Btn
                  kind="ghost"
                  small
                  iconOnly
                  icon="x"
                  data-vq-implist-del={l.id}
                  aria-label={t('settings.common.videoRowLists.deleteAria', {
                    defaultValue: 'Delete {{name}}',
                    name,
                  })}
                  onClick={() => void remove(l.id)}
                />
              </div>
            );
          })}
        </>
      ) : (
        <p className={s.listEmpty}>
          {t('settings.common.videoRowLists.listEmpty', { defaultValue: 'No import lists yet.' })}
        </p>
      )}
    </div>
  );
}

async function addImportList() {
  try {
    const r = await post(importLists.url, {
      name: 'New list',
      source: 'tmdb_chart',
      ref: 'trending_movies',
    });
    const res = r.ok ? ((await r.json()) as (Row & { success?: boolean }) | null) : null;
    if (!res || !res.success) throw new Error();
    importLists.draw([...(importLists.get().rows || []), res]);
  } catch {
    toast(
      i18nT('settings.common.videoRowLists.listErrorAdd', { defaultValue: 'Couldn’t add a list' }),
      'error',
    );
  }
}

/** Discovery > Import Lists (video side): the lists, a row each, with
 *  column headers; a delete asks first */
export function ImportListsCard() {
  const { t } = useTranslation();
  const lines = useImportListLines();
  const allOff = !!lines?.length && lines.every((l) => !l.enabled);
  return (
    <div id="video-import-lists">
      <Card
        title={t('settings.common.videoRowLists.cardTitleImport', { defaultValue: 'Import lists' })}
        hint={t('settings.common.videoRowLists.cardHintImport', {
          defaultValue:
            'Anything new on a list is added on its own. Each row saves when you change it.',
        })}
        actions={
          <Btn small icon="plus" data-vq-implist-add="" onClick={() => void addImportList()}>
            {t('settings.common.videoRowLists.addListButton', { defaultValue: 'Add list' })}
          </Btn>
        }
      >
        {allOff ? (
          <div className={s.cardPad}>
            <Note>
              {t('settings.common.videoRowLists.importAllOffNote', {
                defaultValue: 'Every list is switched off, so nothing is added from them.',
              })}
            </Note>
          </div>
        ) : null}
        <ImportListRows />
        <SettingRow
          label={t('settings.common.videoRowLists.howAddsLabel', {
            defaultValue: 'How a list adds things',
          })}
          help={t('settings.common.videoRowLists.howAddsHelp', {
            defaultValue:
              'Movies go to the wishlist and shows are followed, with what a followed show gets. Only new members of a list are added, so removing something never brings it back.',
          })}
          more={
            <>
              {t('settings.common.videoRowLists.howAddsMoreLead', { defaultValue: 'The' })}{' '}
              <strong>
                {t('settings.common.videoRowLists.syncImportListsStrong', {
                  defaultValue: 'Sync Import Lists',
                })}
              </strong>{' '}
              {t('settings.common.videoRowLists.howAddsMoreTail', {
                defaultValue:
                  'automation checks them. List takes a TMDB list id, a TMDB chart (trending_movies, top_shows and so on) or an IMDb ls id or link. Plex Watchlist needs none.',
              })}
            </>
          }
        />
      </Card>
    </div>
  );
}

// ── notifications ──

export const NOTIFY_EVENT_LABEL: Record<string, string> = {
  get video_download_completed() {
    return i18nT('settings.common.videoRowLists.eventImported', { defaultValue: 'Imported' });
  },
  get video_upgrade_completed() {
    return i18nT('settings.common.videoRowLists.eventUpgraded', { defaultValue: 'Upgraded' });
  },
  get video_import_failed() {
    return i18nT('settings.common.videoRowLists.eventImportFailed', {
      defaultValue: 'Import failed',
    });
  },
  get video_download_failed() {
    return i18nT('settings.common.videoRowLists.eventFailed', { defaultValue: 'Failed' });
  },
  get video_wishlist_item_added() {
    return i18nT('settings.common.videoRowLists.eventWishlisted', { defaultValue: 'Wishlisted' });
  },
  get video_watchlist_added() {
    return i18nT('settings.common.videoRowLists.eventFollowed', { defaultValue: 'Followed' });
  },
};

/** _notifyFromBlock */
function notifyBody(block: HTMLElement) {
  const val = (k: string) => rowValue(block, 'data-vq-nt-f', k);
  return {
    id: parseInt(block.getAttribute('data-vq-notify') || '', 10),
    name: val('name'),
    type: val('type'),
    url: val('url'),
    token: val('token'),
    chat_id: val('chat_id'),
    server: val('server'),
    topic: val('topic'),
    priority: val('priority'),
    enabled: val('enabled'),
    events: [...block.querySelectorAll<HTMLInputElement>('[data-vq-nt-ev]')]
      .filter((cb) => cb.checked)
      .map((cb) => cb.getAttribute('data-vq-nt-ev') || ''),
  };
}

function NotifyBlocks() {
  const { t } = useTranslation();
  const { rows, drawn, fields, extra } = useRows(notifications);
  const events = (Array.isArray(extra.events) ? extra.events : []) as string[];
  const host = useRowChange((block, changed) => {
    void (async () => {
      try {
        const r = await post(notifications.url, notifyBody(block));
        const res = (await r.json().catch(() => null)) as
          | (Row & { success?: boolean; error?: string })
          | null;
        if (!r.ok || !res || !res.success) {
          toast(
            res?.error ||
              t('settings.common.videoRowLists.notifyErrorInvalid', {
                defaultValue: 'A connection needs a valid target',
              }),
            'error',
          );
          return;
        }
        notifications.saved(res);
        // a new type swaps the target fields: drawn again
        if (changed === 'type') notifications.draw(notifications.get().rows || []);
      } catch {
        toast(
          t('settings.common.videoRowLists.notifyErrorSave', {
            defaultValue: 'Couldn’t save the connection',
          }),
          'error',
        );
      }
    })();
  });

  async function remove(id: number) {
    const name =
      str(fields[id]?.name).trim() ||
      t('settings.common.videoRowLists.notifyFallbackName', { defaultValue: 'this connection' });
    const confirm = window.showConfirmDialog;
    if (confirm) {
      const ok = await confirm({
        title: t('settings.common.videoRowLists.deleteTitle', {
          defaultValue: 'Delete {{name}}?',
          name,
        }),
        message: t('settings.common.videoRowLists.deleteNotifyMessage', {
          defaultValue: 'SoulSync stops sending to it. Nothing already sent is touched.',
        }),
        confirmText: t('common.action.delete', { defaultValue: 'Delete' }),
        cancelText: t('settings.common.videoRowLists.keepIt', { defaultValue: 'Keep it' }),
        destructive: true,
      });
      if (!ok) return;
    }
    try {
      const r = await fetch(`${notifications.url}/${id}`, { method: 'DELETE' });
      const res = r.ok ? ((await r.json()) as { success?: boolean } | null) : null;
      if (!res || !res.success) throw new Error();
      notifications.draw((notifications.get().rows || []).filter((c) => c.id !== id));
    } catch {
      toast(
        t('settings.common.videoRowLists.notifyErrorDelete', {
          defaultValue: 'Couldn’t delete the connection',
        }),
        'error',
      );
    }
  }

  async function test(button: HTMLButtonElement) {
    const block = button.closest<HTMLElement>('[data-vq-notify]');
    if (!block) return;
    button.disabled = true;
    try {
      const r = await post(`${notifications.url}/test`, notifyBody(block));
      const j = (await r.json().catch(() => null)) as { success?: boolean; error?: string } | null;
      button.disabled = false;
      if (r.ok && j && j.success)
        toast(
          t('settings.common.videoRowLists.testSent', {
            defaultValue: 'Test sent. Check the channel.',
          }),
          'success',
        );
      else
        toast(
          (j && j.error) ||
            t('settings.common.videoRowLists.testFailed', { defaultValue: 'Test failed' }),
          'error',
        );
    } catch {
      button.disabled = false;
      toast(
        t('settings.common.videoRowLists.testFailed', { defaultValue: 'Test failed' }),
        'error',
      );
    }
  }

  const field = (id: number, k: string) => str(fields[id]?.[k]);
  const edit = (id: number, k: string) => (event: { target: { value: string } }) =>
    notifications.edit(id, k, event.target.value);

  return (
    <div id="vq-notify-rows" className={s.cardPad} ref={host}>
      {rows === null ? null : drawn.length ? (
        drawn.map((c) => {
          // the target fields follow the type the row was drawn with
          const tg = c.type === 'telegram';
          const wants = NOTIFY_TARGETS[str(c.type)] || NOTIFY_TARGETS.webhook;
          const tokenLabel =
            TOKEN_LABEL[str(c.type)] ||
            t('settings.common.videoRowLists.tokenFallback', { defaultValue: 'Token' });
          const name =
            field(c.id, 'name').trim() ||
            t('settings.common.videoRowLists.notifyFallbackName', {
              defaultValue: 'this connection',
            });
          const ticked = (fields[c.id]?.events as string[] | undefined) || [];
          return (
            <div className={s.ntBlock} key={c.id} data-vq-notify={c.id}>
              <div className={s.ntHead}>
                <TextField
                  full
                  data-vq-nt-f="name"
                  aria-label={t('settings.common.videoRowLists.connNameAria', {
                    defaultValue: 'Connection name',
                  })}
                  placeholder={t('settings.common.videoRowLists.name', { defaultValue: 'Name' })}
                  value={field(c.id, 'name')}
                  onChange={edit(c.id, 'name')}
                />
                <Select
                  data-vq-nt-f="type"
                  aria-label={t('settings.common.videoRowLists.sendsToAria', {
                    defaultValue: 'Sends to',
                  })}
                  value={field(c.id, 'type')}
                  options={NOTIFY_TYPES}
                  onChange={edit(c.id, 'type')}
                />
                <Switch
                  data-vq-nt-f="enabled"
                  aria-label={t('settings.common.videoRowLists.useAria', {
                    defaultValue: 'Use {{name}}',
                    name,
                  })}
                  checked={!!fields[c.id]?.enabled}
                  onChange={(event) => notifications.edit(c.id, 'enabled', event.target.checked)}
                />
                <Btn
                  small
                  data-vq-notify-test={c.id}
                  aria-label={t('settings.common.videoRowLists.testAria', {
                    defaultValue: 'Test {{name}}',
                    name,
                  })}
                  onClick={(event) => void test(event.currentTarget)}
                >
                  {t('settings.common.videoRowLists.testButton', { defaultValue: 'Test' })}
                </Btn>
                <Btn
                  kind="ghost"
                  small
                  iconOnly
                  icon="x"
                  data-vq-notify-del={c.id}
                  aria-label={t('settings.common.videoRowLists.deleteAria', {
                    defaultValue: 'Delete {{name}}',
                    name,
                  })}
                  onClick={() => void remove(c.id)}
                />
              </div>
              <div className={s.ntTarget}>
                <span className={s.grow} hidden={!wants.url}>
                  <TextField
                    full
                    mono
                    data-vq-nt-f="url"
                    aria-label={t('settings.common.videoRowLists.webhookUrl', {
                      defaultValue: 'Webhook URL',
                    })}
                    placeholder={t('settings.common.videoRowLists.webhookUrl', {
                      defaultValue: 'Webhook URL',
                    })}
                    value={field(c.id, 'url')}
                    onChange={edit(c.id, 'url')}
                  />
                </span>
                <span className={s.grow} hidden={!wants.server}>
                  <TextField
                    full
                    mono
                    data-vq-nt-f="server"
                    aria-label={t('settings.common.videoRowLists.serverUrlAria', {
                      defaultValue: 'Server URL',
                    })}
                    placeholder={
                      c.type === 'ntfy'
                        ? t('settings.common.videoRowLists.serverPlaceholderNtfy', {
                            defaultValue: 'https://ntfy.sh (or your own)',
                          })
                        : 'http://your-nas:8080'
                    }
                    value={field(c.id, 'server')}
                    onChange={edit(c.id, 'server')}
                  />
                </span>
                <span className={s.grow} hidden={!wants.topic}>
                  <TextField
                    full
                    mono
                    data-vq-nt-f="topic"
                    aria-label={t('settings.common.videoRowLists.topic', { defaultValue: 'Topic' })}
                    placeholder={t('settings.common.videoRowLists.topic', {
                      defaultValue: 'Topic',
                    })}
                    value={field(c.id, 'topic')}
                    onChange={edit(c.id, 'topic')}
                  />
                </span>
                <span className={s.grow} hidden={!wants.token}>
                  <TextField
                    full
                    mono
                    data-vq-nt-f="token"
                    aria-label={tokenLabel}
                    placeholder={tokenLabel}
                    value={field(c.id, 'token')}
                    onChange={edit(c.id, 'token')}
                  />
                </span>
                <span className={s.grow} hidden={!tg}>
                  <TextField
                    full
                    mono
                    data-vq-nt-f="chat_id"
                    aria-label={t('settings.common.videoRowLists.chatId', {
                      defaultValue: 'Chat id',
                    })}
                    placeholder={t('settings.common.videoRowLists.chatId', {
                      defaultValue: 'Chat id',
                    })}
                    value={field(c.id, 'chat_id')}
                    onChange={edit(c.id, 'chat_id')}
                  />
                </span>
                <span hidden={!wants.priority}>
                  <TextField
                    mono
                    data-vq-nt-f="priority"
                    aria-label={
                      c.type === 'ntfy'
                        ? t('settings.common.videoRowLists.priorityAriaNtfy', {
                            defaultValue: 'Priority, 1 to 5',
                          })
                        : t('settings.common.videoRowLists.priorityAriaOther', {
                            defaultValue: 'Priority, 0 to 10',
                          })
                    }
                    placeholder={
                      c.type === 'ntfy'
                        ? t('settings.common.videoRowLists.priorityNtfy', {
                            defaultValue: 'Priority 1-5',
                          })
                        : t('settings.common.videoRowLists.priorityOther', {
                            defaultValue: 'Priority 0-10',
                          })
                    }
                    value={field(c.id, 'priority')}
                    onChange={edit(c.id, 'priority')}
                  />
                </span>
              </div>
              {fields[c.id]?.enabled && !ticked.length ? (
                <p className={s.rowWarnText} data-vq-nt-deaf="">
                  {t('settings.common.videoRowLists.noEventsWarn', {
                    defaultValue:
                      'Hears no events yet, so nothing is sent here. Pick at least one below.',
                  })}
                </p>
              ) : null}
              <CheckChips
                label={t('settings.common.videoRowLists.hearsLabel', {
                  defaultValue: 'What {{name}} hears',
                  name,
                })}
                options={events.map((ev) => ({ value: ev, label: NOTIFY_EVENT_LABEL[ev] || ev }))}
                value={ticked}
                inputAttrs={(ev) => ({ 'data-vq-nt-ev': ev })}
                onToggle={(ev, on) =>
                  notifications.edit(
                    c.id,
                    'events',
                    // in the page's order, as the boxes were read
                    events.filter((e) => (e === ev ? on : ticked.includes(e))),
                  )
                }
              />
            </div>
          );
        })
      ) : (
        <p className={s.listEmpty}>
          {t('settings.common.videoRowLists.notifyEmpty', { defaultValue: 'No connections yet.' })}
        </p>
      )}
    </div>
  );
}

const NOTIFY_TYPES = [
  { value: 'discord', label: 'Discord' },
  {
    value: 'webhook',
    get label() {
      return i18nT('settings.common.videoRowLists.notifyTypeWebhook', { defaultValue: 'Webhook' });
    },
  },
  { value: 'telegram', label: 'Telegram' },
  { value: 'ntfy', label: 'ntfy' },
  { value: 'gotify', label: 'Gotify' },
  { value: 'pushbullet', label: 'Pushbullet' },
];

/** which target fields each type asks for, the same rules the server checks */
const NOTIFY_TARGETS: Record<
  string,
  { url?: boolean; server?: boolean; topic?: boolean; token?: boolean; priority?: boolean }
> = {
  discord: { url: true },
  webhook: { url: true },
  telegram: { token: true },
  ntfy: { server: true, topic: true, token: true, priority: true },
  gotify: { server: true, token: true, priority: true },
  pushbullet: { token: true },
};

const TOKEN_LABEL: Record<string, string> = {
  get telegram() {
    return i18nT('settings.common.videoRowLists.tokenBot', { defaultValue: 'Bot token' });
  },
  get ntfy() {
    return i18nT('settings.common.videoRowLists.tokenAccessOptional', {
      defaultValue: 'Access token (optional)',
    });
  },
  get gotify() {
    return i18nT('settings.common.videoRowLists.tokenApplication', {
      defaultValue: 'Application token',
    });
  },
  get pushbullet() {
    return i18nT('settings.common.videoRowLists.tokenAccess', { defaultValue: 'Access token' });
  },
};

/** the connections as the hero reads them: null until they loaded */
export function useNotifyLines() {
  const { rows, drawn, fields } = useRows(notifications);
  if (rows === null) return null;
  return drawn.map((c) => ({
    name: str(fields[c.id]?.name),
    enabled: !!fields[c.id]?.enabled,
    events: ((fields[c.id]?.events as string[] | undefined) || []).length,
  }));
}

async function addNotification() {
  try {
    const r = await post(notifications.url, {
      name: 'Discord',
      type: 'discord',
      url: 'https://discord.com/api/webhooks/REPLACE-ME',
    });
    const res = r.ok ? ((await r.json()) as (Row & { success?: boolean }) | null) : null;
    if (!res || !res.success) throw new Error();
    notifications.draw([...(notifications.get().rows || []), res]);
  } catch {
    toast(
      i18nT('settings.common.videoRowLists.notifyErrorAdd', {
        defaultValue: 'Couldn’t add a connection',
      }),
      'error',
    );
  }
}

/** Connections > Notifications (video side): each connection a block with its
 *  name, where it sends, a switch, Test and a delete that asks first, then
 *  its target and the events it hears as chips */
export function NotificationsCard() {
  const { t } = useTranslation();
  const lines = useNotifyLines();
  const allOff = !!lines?.length && lines.every((l) => !l.enabled);
  return (
    <div id="video-notifications">
      <Card
        title={t('settings.page.headings.notifications', { defaultValue: 'Notifications' })}
        hint={t('settings.common.videoRowLists.notifyCardHint', {
          defaultValue:
            "Get told when something happens with your movies and shows: Discord, any webhook (raw JSON), Telegram, ntfy, Gotify or Pushbullet. A note that fails tries again a few times; Automations, Activity shows the ones that didn't go out. Each connection saves when you change it. Music sends its own from Automations, with a Notify step.",
        })}
        actions={
          <Btn small icon="plus" data-vq-notify-add="" onClick={() => void addNotification()}>
            {t('settings.common.videoRowLists.addConnButton', {
              defaultValue: 'Add connection',
            })}
          </Btn>
        }
      >
        {allOff ? (
          <div className={s.cardPad}>
            <Note>
              {t('settings.common.videoRowLists.notifyAllOffNote', {
                defaultValue: 'Every connection is switched off, so nothing is sent.',
              })}
            </Note>
          </div>
        ) : null}
        <NotifyBlocks />
      </Card>
    </div>
  );
}
