/**
 * People: the hero sentence with the counts, search and filter chips,
 * Invite and Add person (the existing flows), and one row per person with
 * what they can actually do in each category, from their effective map.
 * Profiles the migration left on their old settings are flagged "Needs a
 * look" with what it found, and open the editor like any other row.
 */

import { type KeyboardEvent, useMemo, useState } from 'react';

import { useTranslation } from '@/i18n';

import type { PeopleData } from './data';
import type { QualityOptions } from './types';

import { Icon } from './icons';
import {
  type Cell,
  type Filter,
  type PersonRow,
  animeLive,
  changeCount,
  countPeople,
  filterPeople,
  heroParts,
  isAdmin,
  lookReasons,
  metaLine,
  needsLook,
  numberWord,
  personCells,
} from './model';
import { type EditorHooks, openAddPerson, openInviteMaker, openPersonEditor } from './open-editor';
import css from './people.module.css';
import { PlexImportDialog } from './plex-import';

function Avatar({ row }: { row: PersonRow }) {
  const p = row.person;
  return (
    <span
      className={css.av}
      style={{ ['--av' as string]: p.avatar_color || undefined }}
      aria-hidden="true"
    >
      {p.avatar_url ? <img src={p.avatar_url} alt="" /> : (p.name || '?').charAt(0).toUpperCase()}
    </span>
  );
}

function StateCell({ cell, hide }: { cell: Cell; hide?: string }) {
  const tone =
    cell.tone === 'dl'
      ? css.dl
      : cell.tone === 'ask'
        ? css.ask
        : cell.tone === 'plain'
          ? css.plain
          : css.off;
  return (
    <div className={`${css.cell} ${hide ?? ''}`} role="cell">
      <span className={`${css.st} ${tone}`}>
        <i aria-hidden="true" />
        {cell.text}
      </span>
      {cell.sub ? <div className={css.cellSub}>{cell.sub}</div> : null}
    </div>
  );
}

function FollowsChip({ row }: { row: PersonRow }) {
  const { t } = useTranslation();
  if (isAdmin(row))
    return (
      <span className={`${css.tpl} ${css.tplAdmin}`}>
        {t('settings.people.home.chipAdmin', { defaultValue: 'Admin' })}
      </span>
    );
  if (row.failed || !row.perms)
    return (
      <span className={`${css.tpl} ${css.tplLook}`}>
        {t('settings.people.home.chipUnreadable', { defaultValue: 'Unreadable' })}
      </span>
    );
  if (row.perms.mode === 'legacy') {
    return (
      <span className={`${css.tpl} ${css.tplLook}`}>
        {t('settings.people.home.chipNeedsLook', { defaultValue: 'Needs a look' })}
      </span>
    );
  }
  const n = changeCount(row);
  return (
    <span className={css.tpl}>
      {row.perms.template?.name ??
        t('settings.people.home.chipTemplate', { defaultValue: 'Template' })}
      {n ? (
        <b>
          ·{' '}
          {t('settings.people.home.chipChanges', {
            count: n,
            defaultValue_one: '{{count}} change',
            defaultValue_other: '{{count}} changes',
          })}
        </b>
      ) : null}
    </span>
  );
}

function PersonLine({
  row,
  meId,
  quality,
  anime,
  hooks,
}: {
  row: PersonRow;
  meId: number | null;
  quality: QualityOptions | null;
  /** the table has an Anime column (there is an anime library) */
  anime: boolean;
  hooks?: EditorHooks;
}) {
  const { t } = useTranslation();
  const p = row.person;
  const open = () => void openPersonEditor(p, meId, hooks);
  const key = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.target !== e.currentTarget) return;
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      open();
    }
  };
  let body;
  // a whole-row message spans every state column
  const span = anime ? css.span6 : css.span5;
  if (isAdmin(row)) {
    body = (
      <div className={`${css.cell} ${span} ${css.hideSm}`} role="cell">
        <span className={css.t2}>
          {t('settings.people.home.everything', {
            defaultValue: 'Everything, including settings and people',
          })}
        </span>
      </div>
    );
  } else if (p.disabled) {
    body = (
      <div className={`${css.cell} ${span} ${css.hideSm}`} role="cell">
        <span className={css.t2}>
          {t('settings.people.home.turnedOff', {
            defaultValue: 'Turned off. Everything of theirs is kept.',
          })}
        </span>
      </div>
    );
  } else if (!row.perms) {
    body = (
      <div className={`${css.cell} ${span} ${css.hideSm}`} role="cell">
        <span className={css.t2}>
          {t('settings.people.home.unreadableRow', {
            defaultValue: "Couldn't read what they can do. Open them to check.",
          })}
        </span>
      </div>
    );
  } else {
    const cells = personCells(row.perms.effective, quality, row.asks ?? null, anime);
    body = (
      <>
        <StateCell cell={cells.music} hide={css.hideSm} />
        <StateCell cell={cells.movies} hide={css.hideSm} />
        <StateCell cell={cells.tv} hide={css.hideSm} />
        {cells.anime ? <StateCell cell={cells.anime} hide={`${css.hideSm} ${css.hideMd}`} /> : null}
        <StateCell cell={cells.books} hide={`${css.hideSm} ${css.hideMd}`} />
        <StateCell cell={cells.requests} hide={`${css.hideSm} ${css.hideMd}`} />
      </>
    );
  }
  return (
    <div
      className={`${css.prow} ${anime ? css.prowAnime : ''} ${p.disabled ? css.prowOff : ''}`}
      role="row"
      tabIndex={0}
      aria-label={t('settings.people.home.openAccessAria', {
        name: p.name,
        defaultValue: '{{name}}: open their access',
      })}
      onClick={open}
      onKeyDown={key}
    >
      <div className={css.who} role="cell">
        <Avatar row={row} />
        <div style={{ minWidth: 0 }}>
          <div className={css.t1}>
            {p.name}
            {p.disabled ? (
              <span className={css.offPill}>
                {t('settings.people.home.offPill', { defaultValue: 'Off' })}
              </span>
            ) : null}
          </div>
          <div className={css.t2}>{metaLine(p, meId)}</div>
        </div>
      </div>
      <div role="cell">
        <FollowsChip row={row} />
      </div>
      {body}
      <span className={css.chev} aria-hidden="true">
        <Icon name="chev" />
      </span>
    </div>
  );
}

export function PeopleHome({
  data,
  meId,
  hooks,
  onChanged,
}: {
  data: PeopleData;
  meId: number | null;
  hooks?: EditorHooks;
  /** people were added outside the editor (an import from Plex) */
  onChanged?: () => void;
}) {
  const { t } = useTranslation();
  const [filter, setFilter] = useState<Filter>('everyone');
  const [plexOpen, setPlexOpen] = useState(false);
  const [query, setQuery] = useState('');
  const counts = useMemo(() => countPeople(data.people), [data.people]);
  const anime = animeLive(data.catalogue);
  const hero = heroParts(counts, data.waiting);
  const flagged = data.people.filter(needsLook);
  const rows = filterPeople(data.people, filter, query);
  const chips: Array<[Filter, string, number | null]> = [
    ['everyone', t('settings.people.home.chipEveryone', { defaultValue: 'Everyone' }), null],
    ['admins', t('settings.people.home.chipAdmins', { defaultValue: 'Admins' }), null],
    ['changes', t('settings.people.home.chipHasChanges', { defaultValue: 'Has changes' }), null],
    ['off', t('settings.people.home.chipTurnedOff', { defaultValue: 'Turned off' }), null],
  ];
  if (flagged.length)
    chips.push([
      'look',
      t('settings.people.home.chipNeedsLook', { defaultValue: 'Needs a look' }),
      flagged.length,
    ]);

  return (
    <>
      <div className={css.hero}>
        <p className={css.heroLine}>
          {hero.map((part, i) =>
            part.em ? <em key={i}>{part.text}</em> : <span key={i}>{part.text}</span>,
          )}
        </p>
        <div className={css.stats}>
          <div className={css.stat}>
            <div className={css.statN}>{counts.members}</div>
            <div className={css.statL}>
              {t('settings.people.home.statMembers', {
                count: counts.members,
                defaultValue_one: 'Member',
                defaultValue_other: 'Members',
              })}
            </div>
          </div>
          <div className={css.stat}>
            <div className={css.statN}>{counts.admins}</div>
            <div className={css.statL}>
              {t('settings.people.home.statAdmins', {
                count: counts.admins,
                defaultValue_one: 'Admin',
                defaultValue_other: 'Admins',
              })}
            </div>
          </div>
          {data.waiting != null ? (
            <div className={css.stat}>
              <div className={css.statN}>{data.waiting}</div>
              <div className={css.statL}>
                {t('settings.people.home.statWaiting', { defaultValue: 'Waiting' })}
              </div>
            </div>
          ) : null}
        </div>
      </div>

      {flagged.length ? (
        <div className={css.look} role="note">
          <Icon name="warn" />
          <div className={css.lookBody}>
            <b>
              {flagged.length === 1
                ? t('settings.people.home.noticeOne', {
                    name: flagged[0].person.name,
                    defaultValue: '{{name}} needs a look.',
                  })
                : t('settings.people.home.noticeMany', {
                    count: flagged.length,
                    word: numberWord(flagged.length, true),
                    defaultValue: '{{word}} people need a look.',
                  })}
            </b>{' '}
            {flagged.length === 1
              ? t('settings.people.home.noticeBodyOne', {
                  defaultValue:
                    "When people moved to templates, their old settings couldn't be said exactly with a template, so nothing was changed: they still run on them, under the global policy. Open them to pick a template.",
                })
              : t('settings.people.home.noticeBodyMany', {
                  defaultValue:
                    "When people moved to templates, these old settings couldn't be said exactly with a template, so nothing was changed: they still run on them, under the global policy. Open each one to pick a template.",
                })}
            <ul className={css.lookList}>
              {flagged.map((row) => (
                <li key={row.person.id}>
                  <b>{row.person.name}</b>: {lookReasons(row.perms?.needs_look ?? []).join(' ')}
                </li>
              ))}
            </ul>
          </div>
          {flagged.length > 1 && filter !== 'look' ? (
            <button
              type="button"
              className={`${css.btn} ${css.secondary}`}
              onClick={() => setFilter('look')}
            >
              {t('settings.people.home.showThem', { defaultValue: 'Show them' })}
            </button>
          ) : null}
        </div>
      ) : null}

      <div className={css.bar}>
        <label className={css.search}>
          <Icon name="search" />
          <span className={css.srOnly}>
            {t('settings.people.home.findSomeone', { defaultValue: 'Find someone' })}
          </span>
          <input
            type="search"
            placeholder={t('settings.people.home.findSomeone', { defaultValue: 'Find someone' })}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            autoComplete="off"
          />
        </label>
        <div
          className={css.inline}
          role="group"
          aria-label={t('settings.people.home.ariaShow', { defaultValue: 'Show' })}
        >
          {chips.map(([id, label, n]) => (
            <button
              key={id}
              type="button"
              className={`${css.chip} ${id === 'look' ? css.chipWarn : ''}`}
              aria-pressed={filter === id}
              onClick={() => setFilter(id)}
            >
              {label}
              {n ? <span className={css.count}>{n}</span> : null}
            </button>
          ))}
        </div>
        <span className={css.spacer} />
        <button
          type="button"
          className={`${css.btn} ${css.secondary}`}
          id="ppl-plex-import"
          onClick={() => setPlexOpen(true)}
        >
          {t('settings.people.home.importFromPlex', { defaultValue: 'Import from Plex' })}
        </button>
        <button
          type="button"
          className={`${css.btn} ${css.secondary}`}
          onClick={() => {
            if (!openInviteMaker())
              window.showToast?.(
                t('settings.people.home.toastInvitesNotReady', {
                  defaultValue: "Invites aren't ready yet. Reload the page.",
                }),
                'error',
              );
          }}
        >
          {t('settings.people.home.inviteButton', { defaultValue: 'Invite' })}
        </button>
        <button
          type="button"
          className={`${css.btn} ${css.primary}`}
          onClick={() => {
            if (!openAddPerson())
              window.showToast?.(
                t('settings.people.home.toastAddNotReady', {
                  defaultValue: "Adding people isn't ready yet. Reload the page.",
                }),
                'error',
              );
          }}
        >
          <Icon name="plus" />
          {t('settings.people.home.addPerson', { defaultValue: 'Add person' })}
        </button>
      </div>

      <div
        className={css.list}
        role="table"
        aria-label={t('settings.people.home.ariaPeople', { defaultValue: 'People' })}
      >
        <div className={`${css.prow} ${anime ? css.prowAnime : ''} ${css.prowHead}`} role="row">
          <span role="columnheader">
            {t('settings.people.home.colPerson', { defaultValue: 'Person' })}
          </span>
          <span role="columnheader">
            {t('settings.people.home.colFollows', { defaultValue: 'Follows' })}
          </span>
          <span role="columnheader" className={css.hideSm}>
            {t('settings.people.home.colMusic', { defaultValue: 'Music' })}
          </span>
          <span role="columnheader" className={css.hideSm}>
            {t('settings.people.home.colMovies', { defaultValue: 'Movies' })}
          </span>
          <span role="columnheader" className={css.hideSm}>
            {t('settings.people.home.colTv', { defaultValue: 'TV' })}
          </span>
          {anime ? (
            <span role="columnheader" className={`${css.hideSm} ${css.hideMd}`}>
              {t('settings.people.home.colAnime', { defaultValue: 'Anime' })}
            </span>
          ) : null}
          <span role="columnheader" className={`${css.hideSm} ${css.hideMd}`}>
            {t('settings.people.home.colBooks', { defaultValue: 'Books' })}
          </span>
          <span role="columnheader" className={`${css.hideSm} ${css.hideMd}`}>
            {t('settings.people.home.colRequests', { defaultValue: 'Requests' })}
          </span>
          <span />
        </div>
        {rows.length ? (
          rows.map((row) => (
            <PersonLine
              key={row.person.id}
              row={row}
              meId={meId}
              quality={data.quality}
              anime={anime}
              hooks={hooks}
            />
          ))
        ) : (
          <div className={css.empty} role="row">
            <span role="cell">
              {query
                ? t('settings.people.home.emptyQuery', {
                    query: query.trim(),
                    defaultValue: 'Nobody here matches "{{query}}".',
                  })
                : t('settings.people.home.emptyNoMatch', {
                    defaultValue: 'Nobody here matches that.',
                  })}
            </span>
          </div>
        )}
      </div>
      <PlexImportDialog
        open={plexOpen}
        onClose={() => setPlexOpen(false)}
        templates={data.templates}
        signupTemplateId={data.signupTemplateId}
        onImported={onChanged}
      />
      <div className={css.legend} aria-hidden="true">
        <span className={`${css.st} ${css.dl}`}>
          <i />
          {t('settings.people.home.legendRightAway', { defaultValue: 'Gets it right away' })}
        </span>
        <span className={`${css.st} ${css.ask}`}>
          <i />
          {t('settings.people.home.legendAsksFirst', { defaultValue: 'Asks you first' })}
        </span>
        <span className={`${css.st} ${css.off}`}>
          <i />
          {t('settings.people.home.legendCantUse', { defaultValue: "Can't use it" })}
        </span>
        <span>
          {t('settings.people.home.legendClick', {
            defaultValue: 'Click someone to open their access.',
          })}
        </span>
      </div>
    </>
  );
}
