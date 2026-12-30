/**
 * #2332: a secondary library. albums a rule matches (holiday music, a genre,
 * an album title) are filed in their own folder instead of the main library,
 * so the media server can show that folder as a library of its own and hide
 * it from listeners off season. off by default (core/library_rules.py).
 *
 * the rule decides per album, never per track, so an album is never split.
 * the albums already owned can be moved over (preview first). the folder is
 * also added to the additional music libraries, so SoulSync reads it.
 */

import { useEffect, useRef, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { SettingsStore } from '../settings-store';

import { Btn, Card, Row, SectionLabel, Switch, TextField } from '../ui';
import s from '../ui/settings.module.css';
import {
  LibPath,
  checkAttrs,
  shell,
  toast,
  useLoadedDraft,
  useLoads,
  useSettings,
} from './library-card';
import { text } from './source-panels';

const KEY = (name: string) => `secondary_${name}`;

type Check = {
  checked?: boolean;
  hidden?: boolean;
  server?: string;
  folder?: string;
  name?: string;
  message?: string;
};
export type Item = {
  album_id: number;
  title: string;
  artist: string;
  why: string;
  action: string;
  src: string;
  dst: string;
};
export type MoveResult = {
  success?: boolean;
  error?: string;
  items?: Item[];
  to_move?: number;
  moved?: number;
  failed?: number;
  /** files that arrived or changed while an album moved: left where they were */
  left?: number;
  /** old files a move could not remove yet (open somewhere): retried later */
  pending?: number;
};

const WHY: Record<string, string> = {
  get holiday() {
    return i18nT('settings.library.secondary.whyHoliday', { defaultValue: 'holiday music' });
  },
  get genre() {
    return i18nT('settings.library.secondary.whyGenre', { defaultValue: 'genre' });
  },
  get 'album title'() {
    return i18nT('settings.library.secondary.whyAlbumTitle', { defaultValue: 'album title' });
  },
};

/** what a finished move says beyond the count: old files it could not
 *  remove yet (retried at the next start or scan), and files that arrived
 *  or changed while it moved (left where they were) */
export function moveNotes(data: MoveResult): string {
  return (
    (data.pending
      ? i18nT('settings.library.secondary.pendingNote', {
          count: data.pending,
          defaultValue_one:
            " Couldn't remove the old copy of {{count}} file yet, it's open somewhere. It'll retry.",
          defaultValue_other:
            " Couldn't remove the old copy of {{count}} files yet, it's open somewhere. It'll retry.",
        })
      : '') +
    (data.left
      ? i18nT('settings.library.secondary.leftNote', {
          count: data.left,
          defaultValue_one: ' {{count}} file that arrived while it moved stayed where they were.',
          defaultValue_other:
            ' {{count}} files that arrived while it moved stayed where they were.',
        })
      : '')
  );
}

/** how often a running move is asked how far it got */
export const MOVE_POLL_MS = 500;

type MoveJob = {
  state?: string;
  done?: number;
  total?: number;
  /** what it waits for before the first album, null while it moves */
  waiting?: string | null;
  result?: MoveResult;
};

/** what moving the owned albums would do, for one library (none: the secondary one) */
export async function previewMove(body: { library?: string }): Promise<MoveResult> {
  const response = await fetch('/api/secondary-library/move', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ apply: false, ...body }),
  });
  const data = (await response.json()) as MoveResult;
  if (!data.success)
    throw new Error(
      data.error || i18nT('settings.library.secondary.errorFailed', { defaultValue: 'failed' }),
    );
  return data;
}

/** move the albums a preview showed. the server runs it in the background;
 *  this asks how far it got until it is done, and says each step */
export async function moveAlbums(
  body: { album_ids: number[]; library?: string },
  onStep: (say: string) => void,
): Promise<MoveResult> {
  const response = await fetch('/api/secondary-library/move', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ apply: true, ...body }),
  });
  const data = (await response.json()) as { success?: boolean; error?: string; job?: MoveJob };
  if (!data.success)
    throw new Error(
      data.error || i18nT('settings.library.secondary.errorFailed', { defaultValue: 'failed' }),
    );
  let job: MoveJob = data.job || {};
  while (job.state === 'running') {
    onStep(
      job.waiting
        ? `${job.waiting}…`
        : i18nT('settings.library.secondary.moving', {
            defaultValue: 'Moving: {{done}} of {{total}} done.',
            done: job.done || 0,
            total: job.total || 0,
          }),
    );
    await new Promise((resolve) => setTimeout(resolve, MOVE_POLL_MS));
    const polled = (await (await fetch('/api/secondary-library/move')).json()) as {
      job?: MoveJob;
    };
    job = polled.job || {};
  }
  if (job.state !== 'done')
    throw new Error(
      job.result?.error ||
        i18nT('settings.library.secondary.stopped', { defaultValue: 'the move stopped' }),
    );
  return { ...job.result, success: true };
}

/** what the card shows from the saved settings */
export function secondaryValues(library: Record<string, unknown>) {
  return {
    enabled: library[KEY('enabled')] === true,
    path: text(library[KEY('path')]),
    name: text(library[KEY('name')]) || 'Holiday',
    holiday: library[KEY('match_holiday')] !== false,
    genres: text(library[KEY('genres')]),
    titles: text(library[KEY('album_titles')]),
  };
}

/**
 * The additional music libraries with the secondary folder in them (#2473):
 * ``path`` joins the list in place of ``replaces``, the half-typed spelling
 * this card added a keystroke ago. A folder the list already had stays, and
 * ``added`` says whether ``path`` is new (only then may it give way later).
 */
export function withSecondaryFolder(
  rows: string[],
  path: string,
  replaces: string | null,
): { next: string[]; added: boolean } {
  const have = rows.includes(path);
  const kept = replaces && replaces !== path ? rows.filter((r) => r !== replaces) : rows;
  return { next: path && !have ? [...kept, path] : kept, added: Boolean(path) && !have };
}

export function SecondaryLibrary({
  store,
  onFolder,
}: {
  store: SettingsStore;
  /** the folder joins the additional music libraries list, in place of
   *  ``replaces`` (the one this card added a keystroke ago, #2473); true when
   *  it was added, false when the list already had it */
  onFolder?: (path: string, replaces: string | null) => boolean;
}) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const loads = useLoads(store);
  const values = secondaryValues((settings.library || {}) as Record<string, unknown>);
  const set = (key: string, value: unknown) => store.set('library', KEY(key), value);
  const name = useLoadedDraft(store, values.name, (raw) => set('name', raw.trim() || 'Holiday'));
  const genres = useLoadedDraft(store, values.genres, (raw) => set('genres', raw));
  const titles = useLoadedDraft(store, values.titles, (raw) => set('album_titles', raw));
  const [check, setCheck] = useState<Check | null>(null);
  const [plan, setPlan] = useState<{ busy: boolean; items: Item[] | null; say: string }>({
    busy: false,
    items: null,
    say: '',
  });
  const noRule = !values.holiday && !values.genres.trim() && !values.titles.trim();

  useEffect(() => {
    if (!loads) return;
    void fetch('/api/secondary-library')
      .then((r) => r.json() as Promise<{ check?: Check }>)
      .then((data) => setCheck(data.check || null))
      .catch(() => setCheck(null));
  }, [loads]);

  // the folder is typed a letter at a time and saved as it goes: each new
  // spelling takes the place of the one this card added, so the list ends up
  // with the finished folder, not one row per keystroke (#2473). a folder the
  // list already had is never taken out
  const added = useRef<string | null>(null);
  useEffect(() => {
    if (!loads || !values.enabled || !onFolder) return;
    const path = values.path.trim();
    const took = onFolder(path, added.current);
    added.current = took ? path : null;
  }, [loads, values.enabled, values.path]); // eslint-disable-line react-hooks/exhaustive-deps

  async function move(apply: boolean) {
    setPlan((p) => ({ ...p, busy: true }));
    try {
      let data: MoveResult;
      if (apply) {
        // only what the preview showed; the server refuses the rest
        const ids = (plan.items || []).filter((i) => i.action === 'move').map((i) => i.album_id);
        data = await moveAlbums({ album_ids: ids }, (say) => setPlan((p) => ({ ...p, say })));
      } else {
        // the rules on screen are the rules previewed
        await store.flush();
        data = await previewMove({});
      }
      const items = data.items || [];
      if (!apply) {
        const todo = data.to_move || 0;
        setPlan({
          busy: false,
          items,
          say: todo
            ? t('settings.library.secondary.wouldMove', {
                count: todo,
                defaultValue_one: '{{count}} album would move to {{name}}.',
                defaultValue_other: '{{count}} albums would move to {{name}}.',
                name: values.name,
              })
            : t('settings.library.secondary.nothingToMove', {
                defaultValue: 'Nothing to move: no album in your main library matches.',
              }),
        });
        return;
      }
      const moved = data.moved || 0;
      setPlan({
        busy: false,
        items,
        say:
          t('settings.library.secondary.moved', {
            count: moved,
            defaultValue_one: 'Moved {{count}} album.',
            defaultValue_other: 'Moved {{count}} albums.',
          }) +
          (data.failed
            ? t('settings.library.secondary.failedBelow', {
                defaultValue: ' {{count}} failed, see below.',
                count: data.failed,
              })
            : '') +
          moveNotes(data) +
          t('settings.library.secondary.rescanAsked', {
            defaultValue: ' Your media server was asked to rescan.',
          }),
      });
      toast(
        t('settings.library.secondary.movedToast', {
          count: moved,
          defaultValue_one: 'Moved {{count}} album to {{name}}',
          defaultValue_other: 'Moved {{count}} albums to {{name}}',
          name: values.name,
        }),
        'success',
      );
    } catch (error) {
      setPlan({
        busy: false,
        items: null,
        say: t('settings.library.secondary.couldNotMove', {
          defaultValue: 'Could not move: {{error}}',
          error: error instanceof Error ? error.message : String(error),
        }),
      });
    }
  }

  async function confirmMove() {
    const todo = (plan.items || []).filter((i) => i.action === 'move').length;
    const confirm = shell().showConfirmDialog;
    if (confirm) {
      const ok = await confirm({
        title: t('settings.library.secondary.confirmMoveTitle', {
          count: todo,
          defaultValue_one: 'Move {{count}} album to {{name}}?',
          defaultValue_other: 'Move {{count}} albums to {{name}}?',
          name: values.name,
        }),
        message: t('settings.library.secondary.confirmMoveMessage', {
          defaultValue:
            'Each album folder moves to the same place inside the secondary folder. Nothing is overwritten, and your media server is asked to rescan.',
        }),
        confirmText: t('settings.library.secondary.confirmMove', { defaultValue: 'Move' }),
        cancelText: t('settings.library.secondary.notNow', { defaultValue: 'Not now' }),
      });
      if (!ok) return;
    }
    await move(true);
  }

  const toMove = (plan.items || []).filter((i) => i.action === 'move').length;
  const serverLabel = (
    check?.server ||
    t('settings.library.secondary.yourMediaServer', { defaultValue: 'Your media server' })
  ).replace(/^\w/, (c) => c.toUpperCase());

  return (
    <>
      <SectionLabel
        title={t('settings.library.secondary.title', { defaultValue: 'Secondary library' })}
        hint={t('settings.library.secondary.hint', {
          defaultValue: "Holiday music, kids' music or anything else in a folder of its own",
        })}
      />
      <Card id="secondary-library">
        {check?.hidden ? (
          <div className={s.rowSay} data-tone="bad" role="alert" id="secondary-library-hidden">
            {check.message ||
              t('settings.library.secondary.hiddenSay', {
                defaultValue:
                  "{{server}} returned none of the music in {{folder}}. Give SoulSync's account access to that library again.",
                server: serverLabel,
                folder: check.folder,
              })}
          </div>
        ) : null}
        <Row
          label={t('settings.library.secondary.matchLabel', {
            defaultValue: 'File matching albums in their own folder',
          })}
          htmlFor="secondary-enabled"
          help={t('settings.library.secondary.matchHelp', {
            defaultValue:
              'Albums a rule below matches go to the secondary folder instead of your music library folder.',
          })}
          more={
            <>
              {t('settings.library.secondary.matchMore', {
                defaultValue:
                  'Add that folder to your media server as its own library. Listener accounts can lose access to it off season, so it stays out of their mixes.',
              })}{' '}
              <strong>
                {t('settings.library.secondary.matchMoreStrong', {
                  defaultValue:
                    "SoulSync's own media server account must keep access to it all year.",
                })}
              </strong>{' '}
              {t('settings.library.secondary.matchMoreTail', {
                defaultValue:
                  'Otherwise those albums look missing to the server. SoulSync still counts them as owned from its own files, and warns you after a scan when the server returns none of them. On Navidrome an admin account always sees every library.',
              })}
            </>
          }
        >
          <Switch
            id="secondary-enabled"
            checked={values.enabled}
            onChange={(event) => set('enabled', event.target.checked)}
          />
        </Row>
        <Row
          wide
          sub
          off={!values.enabled}
          label={t('settings.library.secondary.folderLabel', { defaultValue: 'Secondary folder' })}
          htmlFor="secondary-path"
          help={t('settings.library.secondary.folderHelp', {
            defaultValue:
              'Outside your music library folder, not inside it. Files keep your naming template.',
          })}
        >
          <LibPath
            store={store}
            id="secondary-path"
            check={checkAttrs(
              'music',
              t('settings.library.secondary.folderLabel', { defaultValue: 'Secondary folder' }),
            )}
            placeholder="/music-holiday"
            value={values.path}
            onChange={(v) => set('path', v)}
          />
        </Row>
        <Row
          sub
          field
          off={!values.enabled}
          label={t('settings.library.secondary.nameLabel', { defaultValue: 'Name' })}
          htmlFor="secondary-name"
        >
          <TextField
            id="secondary-name"
            placeholder="Holiday"
            value={name.value}
            onChange={(event) => name.onChange(event.target.value)}
          />
        </Row>
        <Row
          sub
          off={!values.enabled}
          label={t('settings.library.secondary.holidayLabel', { defaultValue: 'Holiday music' })}
          htmlFor="secondary-match-holiday"
          help={t('settings.library.secondary.holidayHelp', {
            defaultValue:
              'Albums that are holiday music: a Christmas or holiday genre, a title like A Very Special Christmas, or your Holiday music flag.',
          })}
          more={t('settings.library.secondary.holidayMore', {
            defaultValue:
              "Only what is true of the whole album counts, so one carol on a pop record leaves the record where it is. Billie Holiday, Madonna's Holiday and other names never count.",
          })}
        >
          <Switch
            id="secondary-match-holiday"
            checked={values.holiday}
            onChange={(event) => set('match_holiday', event.target.checked)}
          />
        </Row>
        <Row
          sub
          field
          off={!values.enabled}
          label={t('settings.library.secondary.genresLabel', { defaultValue: 'Genre contains' })}
          htmlFor="secondary-genres"
          help={t('settings.library.secondary.genresHelp', {
            defaultValue:
              "Words split by | or commas, like children|kids. Checks the album's genres and the artist's main genre.",
          })}
        >
          <TextField
            id="secondary-genres"
            wide
            placeholder="children|kids"
            value={genres.value}
            onChange={(event) => genres.onChange(event.target.value)}
          />
        </Row>
        <Row
          sub
          field
          off={!values.enabled}
          label={t('settings.library.secondary.titlesLabel', {
            defaultValue: 'Album title matches',
          })}
          htmlFor="secondary-album-titles"
          help={t('settings.library.secondary.titlesHelp', {
            defaultValue: 'Whole words split by | or commas, like christmas|xmas.',
          })}
          warn={
            values.enabled && noRule
              ? t('settings.library.secondary.noRuleWarn', {
                  defaultValue: 'No rule is on, so nothing goes to the secondary folder.',
                })
              : undefined
          }
        >
          <TextField
            id="secondary-album-titles"
            wide
            placeholder="christmas|xmas"
            value={titles.value}
            onChange={(event) => titles.onChange(event.target.value)}
          />
        </Row>
        <Row
          sub
          off={!values.enabled}
          label={t('settings.library.secondary.ownedLabel', {
            defaultValue: 'Albums you already have',
          })}
          help={t('settings.library.secondary.ownedHelp', {
            defaultValue:
              'Move the albums in your music library folder that match to the secondary folder. You see the list first.',
          })}
          more={t('settings.library.secondary.ownedMore', {
            defaultValue:
              'An album already in your library stays where it is when more of its tracks download, so it is never split. This is how you move it.',
          })}
        >
          <Btn
            small
            id="secondary-preview"
            busy={plan.busy}
            disabled={!values.enabled}
            onClick={() => void move(false)}
          >
            {t('settings.library.secondary.preview', { defaultValue: 'Preview' })}
          </Btn>
          {toMove ? (
            <Btn
              small
              kind="primary"
              id="secondary-move"
              busy={plan.busy}
              onClick={() => void confirmMove()}
            >
              {t('settings.library.secondary.moveCount', {
                defaultValue: 'Move {{count}}',
                count: toMove,
              })}
            </Btn>
          ) : null}
        </Row>
        <div className={s.rowSay} id="secondary-plan" role="status" hidden={!plan.say}>
          {plan.say}
          {plan.items && plan.items.length ? (
            <ul>
              {plan.items.slice(0, 50).map((item) => (
                <li key={item.album_id}>
                  {item.artist}: {item.title} ({WHY[item.why] || item.why})
                  {item.action === 'move' || item.action === 'moved' ? '' : `: ${item.action}`}
                </li>
              ))}
              {plan.items.length > 50 ? (
                <li>
                  {t('settings.library.secondary.andMore', {
                    defaultValue: 'and {{count}} more',
                    count: plan.items.length - 50,
                  })}
                </li>
              ) : null}
            </ul>
          ) : null}
        </div>
      </Card>
    </>
  );
}
