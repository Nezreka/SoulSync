/**
 * /shows: every upcoming concert in your area by the artists you watch, own,
 * play and are recommended, your own artists first. Discover's "Upcoming
 * concerts" shelf is the way in (its See all lands here) and reads the same
 * query. The area is a city or postal code you type (only that text leaves
 * the server, never your ip).
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  type CSSProperties,
  type KeyboardEvent,
  type ReactNode,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';

import { Skeleton } from '@/components/primitives';
import { useTranslation } from '@/i18n';
import { appURL } from '@/platform/url-base';

import {
  applySavedArea,
  dateParts,
  findPlaces,
  isYours,
  KEY_SETTINGS_PATH,
  type Place,
  placeName,
  RADII,
  REASON_LABELS,
  refreshShows,
  saveArea,
  type Show,
  type ShowArea,
  showIcsHref,
  type ShowReason,
  SHOWS_KEY,
  type ShowsPayload,
  showsQuery,
  showsState,
  widerRadius,
} from '../-shows.api';
import { paletteFor } from '../../discover/-discover.posters';
import s from './shows.module.css';

const FILTERS: (ShowReason | 'all')[] = ['all', 'watchlist', 'library', 'listened', 'recommended'];

export function ShowsPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const q = useQuery(showsQuery());
  const data = q.data;
  const [editing, setEditing] = useState(false);
  const [filter, setFilter] = useState<ShowReason | 'all'>('all');
  const shows = useMemo(() => data?.shows ?? [], [data]);
  const counts = useMemo(() => {
    const c: Record<string, number> = { all: shows.length };
    for (const sh of shows) c[sh.reason] = (c[sh.reason] ?? 0) + 1;
    return c;
  }, [shows]);
  const visible = filter === 'all' ? shows : shows.filter((sh) => sh.reason === filter);
  const area = data?.area ?? null;
  const state = q.isError && !data ? 'load-failed' : showsState(data);

  const save = useMutation({
    mutationFn: saveArea,
    onSuccess: (res) => {
      if (!res.success) {
        window.showToast?.(
          res.error || t('shows.page.saveFailed', { defaultValue: "Couldn't save that area" }),
          'error',
        );
        return;
      }
      applySavedArea(qc, res);
    },
    onError: () =>
      window.showToast?.(
        t('shows.page.saveFailed', { defaultValue: "Couldn't save that area" }),
        'error',
      ),
  });
  const retry = useMutation({
    mutationFn: refreshShows,
    onSuccess: (res) => {
      if (!res.success) {
        window.showToast?.(
          res.error || t('shows.page.startFailed', { defaultValue: "Couldn't start the search" }),
          'error',
        );
        return;
      }
      qc.setQueryData<ShowsPayload>(SHOWS_KEY, (old) => (old ? { ...old, refreshing: true } : old));
      void qc.invalidateQueries({ queryKey: SHOWS_KEY });
    },
    onError: () =>
      window.showToast?.(
        t('shows.page.startFailed', { defaultValue: "Couldn't start the search" }),
        'error',
      ),
  });
  const setRadius = (km: number) => {
    if (area) save.mutate({ ...area, country_code: area.country_code ?? '', radius_km: km });
  };
  const searchingLabel = area
    ? t('shows.page.searchingWithin', {
        radius: area.radius_km,
        place: placeName(area.label),
        defaultValue: 'Looking for concerts within {{radius}} km of {{place}}…',
      })
    : '';

  return (
    <div className={s.page} data-testid="shows-page">
      <a className={s.back} href={appURL('/discover')} data-back-to-discover="">
        <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true">
          <path
            d="M15 5l-7 7 7 7"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
        {t('shows.page.backToDiscover', { defaultValue: 'Discover' })}
      </a>
      <header className={s.head}>
        <div>
          <h1 className={s.h1}>{t('shows.page.title', { defaultValue: 'Upcoming concerts' })}</h1>
          <p className={s.lede}>
            {t('shows.page.lede', {
              defaultValue: 'Your artists on stage near you, soonest first.',
            })}
          </p>
        </div>
        {state === 'list' ? (
          <a
            className={s.btn}
            href={appURL(`/api/discover/shows.ics${filter === 'all' ? '' : `?reason=${filter}`}`)}
            download="upcoming-concerts.ics"
          >
            <CalendarIcon />
            {t('shows.page.addAllToCalendar', { defaultValue: 'Add all to calendar' })}
          </a>
        ) : null}
      </header>

      {area && !editing && state !== 'loading' ? (
        <div
          className={s.areaBar}
          role="group"
          aria-label={t('shows.page.yourArea', { defaultValue: 'Your area' })}
        >
          <button
            type="button"
            className={s.placeBtn}
            onClick={() => setEditing(true)}
            title={t('shows.page.changeArea', { defaultValue: 'Change your area' })}
          >
            <PinIcon />
            <span className={s.placeLabel}>{area.label}</span>
            <span className={s.placeChange}>
              {t('shows.page.change', { defaultValue: 'Change' })}
            </span>
          </button>
          <label className={s.radiusInline}>
            <select
              value={area.radius_km}
              disabled={save.isPending}
              aria-label={t('shows.page.howFar', { defaultValue: 'How far you’ll go' })}
              onChange={(e) => setRadius(Number(e.target.value))}
            >
              {radiusOptions(area.radius_km).map((r) => (
                <option key={r} value={r}>
                  {t('shows.page.withinRadius', {
                    radius: r,
                    defaultValue: 'Within {{radius}} km',
                  })}
                </option>
              ))}
            </select>
          </label>
          {data?.refreshing && state === 'list' ? (
            <span className={s.live} role="status">
              <span className={s.liveDot} aria-hidden="true" />
              {t('shows.page.checkingDates', { defaultValue: 'Checking for new dates…' })}
            </span>
          ) : null}
        </div>
      ) : null}

      {state === 'loading' ? (
        <ShowsSkeleton
          label={t('shows.page.loading', { defaultValue: 'Loading your concerts…' })}
        />
      ) : state === 'load-failed' ? (
        <Notice
          tone="error"
          title={t('shows.page.loadFailedTitle', { defaultValue: 'Couldn’t load your concerts' })}
          body={t('shows.page.loadFailedBody', {
            defaultValue: 'SoulSync didn’t answer. Check that it’s running and try again.',
          })}
          action={
            <button type="button" className={s.btnPrimary} onClick={() => void q.refetch()}>
              {t('shows.page.tryAgain', { defaultValue: 'Try again' })}
            </button>
          }
        />
      ) : !area || editing ? (
        <AreaPicker
          current={area}
          configured={data?.configured ?? true}
          saving={save.isPending}
          onSave={(place, radius) =>
            save.mutate(
              { ...place, radius_km: radius },
              {
                onSuccess: (res) => {
                  if (res.success) setEditing(false);
                },
              },
            )
          }
          onForget={() => save.mutate(null, { onSuccess: () => setEditing(false) })}
          onCancel={area ? () => setEditing(false) : undefined}
        />
      ) : state === 'no-key' ? (
        <Notice
          tone="setup"
          title={t('shows.page.addKeyTitle', { defaultValue: 'Add a Ticketmaster key' })}
          body={t('shows.page.addKeyBody', {
            defaultValue:
              'Concerts come from Ticketmaster. A free key goes in Settings, Connections, the Concerts service. Your area is saved, so shows turn up as soon as the key is in.',
          })}
          action={
            <a className={s.btnPrimary} href={appURL(KEY_SETTINGS_PATH)} data-key-settings="">
              {t('shows.page.openSettings', { defaultValue: 'Open Settings' })}
            </a>
          }
        />
      ) : state === 'searching' ? (
        <ShowsSkeleton label={searchingLabel} />
      ) : state === 'failed' ? (
        <Notice
          tone="error"
          title={t('shows.page.failedTitle', { defaultValue: 'Ticketmaster didn’t answer' })}
          body={data?.error || t('shows.page.failedBody', { defaultValue: 'The search failed.' })}
          action={
            <button
              type="button"
              className={s.btnPrimary}
              disabled={retry.isPending}
              onClick={() => retry.mutate()}
            >
              {retry.isPending
                ? t('shows.page.trying', { defaultValue: 'Trying…' })
                : t('shows.page.tryAgain', { defaultValue: 'Try again' })}
            </button>
          }
        />
      ) : state === 'none' ? (
        <NoShows
          area={area}
          eventsInArea={data?.events_in_area ?? 0}
          saving={save.isPending}
          onWider={setRadius}
        />
      ) : (
        <>
          {data?.error ? (
            <div className={s.staleNote} role="status">
              {t('shows.page.staleNote', {
                defaultValue: 'The last search didn’t come through, so these are from before.',
              })}
              <button
                type="button"
                className={s.link}
                disabled={retry.isPending}
                onClick={() => retry.mutate()}
              >
                {t('shows.page.tryAgain', { defaultValue: 'Try again' })}
              </button>
            </div>
          ) : null}
          <div
            className={s.pills}
            role="group"
            aria-label={t('shows.page.filterAria', { defaultValue: 'Show' })}
          >
            {FILTERS.map((f) =>
              f === 'all' || counts[f] ? (
                <button
                  key={f}
                  type="button"
                  aria-pressed={filter === f}
                  onClick={() => setFilter(f)}
                >
                  {f === 'all'
                    ? t('shows.page.filterAll', { defaultValue: 'All' })
                    : REASON_LABELS[f]}
                  <span className={s.count}>{counts[f] ?? 0}</span>
                </button>
              ) : null,
            )}
          </div>
          <ShowGroups shows={visible} grouped={filter === 'all'} />
        </>
      )}
    </div>
  );
}

/** the radius choices, with a saved odd one kept in the list */
function radiusOptions(current: number): number[] {
  return RADII.includes(current) ? RADII : [...RADII, current].sort((a, b) => a - b);
}

function ShowGroups({ shows, grouped }: { shows: Show[]; grouped: boolean }) {
  const { t } = useTranslation();
  if (!grouped) {
    return (
      <ol className={s.list}>
        {shows.map((sh) => (
          <ShowRow key={sh.id} show={sh} />
        ))}
      </ol>
    );
  }
  const yours = shows.filter(isYours);
  const more = shows.filter((sh) => !isYours(sh));
  return (
    <>
      {yours.length ? (
        <section
          className={s.group}
          aria-label={t('shows.page.groupYours', { defaultValue: 'Your artists' })}
        >
          <h2 className={s.groupTitle}>
            {t('shows.page.groupYours', { defaultValue: 'Your artists' })}{' '}
            <span className={s.groupCount}>{yours.length}</span>
          </h2>
          <ol className={s.list}>
            {yours.map((sh) => (
              <ShowRow key={sh.id} show={sh} />
            ))}
          </ol>
        </section>
      ) : null}
      {more.length ? (
        <section
          className={s.group}
          aria-label={t('shows.page.groupMore', { defaultValue: 'More you might like' })}
        >
          <h2 className={s.groupTitle}>
            {t('shows.page.groupMore', { defaultValue: 'More you might like' })}{' '}
            <span className={s.groupCount}>{more.length}</span>
          </h2>
          <ol className={s.list}>
            {more.map((sh) => (
              <ShowRow key={sh.id} show={sh} />
            ))}
          </ol>
        </section>
      ) : null}
    </>
  );
}

function ShowRow({ show }: { show: Show }) {
  const { t } = useTranslation();
  const d = dateParts(show.date);
  const time =
    show.datetime.length > 10 && show.datetime.endsWith('Z')
      ? new Date(show.datetime).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
      : '';
  const lead = show.artists[0]?.name || show.artist_name;
  return (
    <li className={s.row} data-show={show.id} data-yours={isYours(show) ? '' : undefined}>
      <div className={s.date} aria-label={`${d.weekday} ${d.day} ${d.month}`}>
        <span className={s.mon}>{d.month}</span>
        <span className={s.day}>{d.day}</span>
        <span className={s.weekday}>{d.weekday}</span>
      </div>
      {show.image ? (
        <img className={s.image} src={show.image} alt="" loading="lazy" />
      ) : (
        // no picture: the name on its own colour, like the shelf's cards
        <span
          className={`${s.image} ${s.imageType}`}
          style={{ '--poster-rgb': paletteFor(lead) } as CSSProperties}
          aria-hidden
        >
          {lead}
        </span>
      )}
      <div className={s.text}>
        <div className={s.artist}>{lead}</div>
        <div className={s.sub}>
          {[show.venue, show.city].filter(Boolean).join(', ')}
          {show.km != null
            ? t('shows.page.kmAway', {
                km: Math.round(show.km),
                defaultValue: ' · {{km}} km away',
              })
            : ''}
          {time ? ` · ${time}` : ''}
        </div>
        {show.title && show.title !== lead ? (
          <div className={s.eventTitle} title={show.title}>
            {show.title}
          </div>
        ) : null}
        <div className={s.chips}>
          {show.artists.map((a) => (
            <span
              key={a.name}
              className={s.chip}
              data-reason={a.reason}
              title={REASON_LABELS[a.reason]}
            >
              {show.artists.length > 1 ? `${a.name} · ` : ''}
              {REASON_LABELS[a.reason]}
            </span>
          ))}
        </div>
      </div>
      <div className={s.rowActions}>
        <a
          className={s.iconBtn}
          href={appURL(showIcsHref(show.id))}
          download={`${lead || 'concert'}.ics`}
          aria-label={t('shows.page.addOneAria', {
            artist: lead,
            defaultValue: 'Add {{artist}} to your calendar',
          })}
          title={t('shows.page.addToCalendar', { defaultValue: 'Add to calendar' })}
        >
          <CalendarIcon />
        </a>
        {show.url ? (
          <a className={s.tickets} href={show.url} target="_blank" rel="noreferrer noopener">
            {t('shows.page.tickets', { defaultValue: 'Tickets' })}
          </a>
        ) : null}
      </div>
    </li>
  );
}

function ShowsSkeleton({ label }: { label: string }) {
  return (
    <div className={s.skeleton} aria-busy="true">
      <p className={s.searching} role="status">
        <span className={s.liveDot} aria-hidden="true" />
        {label}
      </p>
      {[0, 1, 2, 3].map((i) => (
        <div key={i} className={s.skelRow}>
          <Skeleton className={s.skelDate} />
          <Skeleton className={s.skelImage} />
          <div className={s.skelText}>
            <Skeleton className={s.skelLine} />
            <Skeleton className={s.skelLineShort} />
          </div>
        </div>
      ))}
    </div>
  );
}

function Notice({
  title,
  body,
  action,
  tone,
}: {
  title: string;
  body: ReactNode;
  action?: ReactNode;
  tone?: 'setup' | 'error';
}) {
  return (
    <section
      className={s.notice}
      data-tone={tone}
      role={tone === 'error' ? 'alert' : undefined}
      aria-label={title}
    >
      <h2 className={s.noticeTitle}>{title}</h2>
      <p className={s.noticeBody}>{body}</p>
      {action ? <div className={s.noticeActions}>{action}</div> : null}
    </section>
  );
}

function NoShows({
  area,
  eventsInArea,
  saving,
  onWider,
}: {
  area: ShowArea;
  eventsInArea: number;
  saving: boolean;
  onWider: (km: number) => void;
}) {
  const { t } = useTranslation();
  const wider = widerRadius(area.radius_km);
  const others = eventsInArea
    ? t('shows.page.othersInArea', {
        count: eventsInArea,
        defaultValue: ' Ticketmaster lists {{count}} other concerts there.',
        defaultValue_one: ' Ticketmaster lists {{count}} other concert there.',
      })
    : '';
  return (
    <Notice
      title={t('shows.page.noneTitle', {
        radius: area.radius_km,
        defaultValue: 'Nothing from your artists within {{radius}} km',
      })}
      body={t('shows.page.noneBody', {
        place: placeName(area.label),
        others,
        defaultValue:
          'None of the artists you watch, own, play or are recommended has a date near {{place}} in the next year.{{others}}',
      })}
      action={
        wider ? (
          <button
            type="button"
            className={s.btnPrimary}
            disabled={saving}
            onClick={() => onWider(wider)}
          >
            {saving
              ? t('shows.page.looking', { defaultValue: 'Looking…' })
              : t('shows.page.lookWithin', {
                  radius: wider,
                  defaultValue: 'Look within {{radius}} km',
                })}
          </button>
        ) : undefined
      }
    />
  );
}

function AreaPicker({
  current,
  configured,
  saving,
  onSave,
  onForget,
  onCancel,
}: {
  current: ShowArea | null;
  configured: boolean;
  saving: boolean;
  onSave: (place: Place, radius: number) => void;
  onForget: () => void;
  onCancel?: () => void;
}) {
  const { t } = useTranslation();
  const [text, setText] = useState('');
  const [places, setPlaces] = useState<Place[] | null>(null);
  const [looking, setLooking] = useState(false);
  const [lookupFailed, setLookupFailed] = useState(false);
  const [active, setActive] = useState(0);
  const [radius, setRadius] = useState(current?.radius_km ?? 80);
  // enter pressed before the lookup answered: take the first place when it does
  const pendingEnter = useRef(false);

  // look the place up as they type (after a short pause)
  useEffect(() => {
    const query = text.trim();
    setLookupFailed(false);
    if (query.length < 2) {
      setPlaces(null);
      setLooking(false);
      return;
    }
    let live = true;
    setLooking(true);
    const timer = setTimeout(() => {
      findPlaces(query)
        .then((res) => {
          if (!live) return;
          if (!res.success) setLookupFailed(true);
          setPlaces(res.places ?? []);
          setActive(0);
        })
        .catch(() => {
          if (!live) return;
          setLookupFailed(true);
          setPlaces([]);
        })
        .finally(() => {
          if (live) setLooking(false);
        });
    }, 300);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [text]);

  useEffect(() => {
    if (!pendingEnter.current || looking || !places) return;
    pendingEnter.current = false;
    if (places.length) onSave(places[0], radius);
  }, [looking, places, onSave, radius]);

  const onKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'ArrowDown' && places?.length) {
      e.preventDefault();
      setActive((i) => Math.min(places.length - 1, i + 1));
    } else if (e.key === 'ArrowUp' && places?.length) {
      e.preventDefault();
      setActive((i) => Math.max(0, i - 1));
    } else if (e.key === 'Enter') {
      e.preventDefault();
      if (places?.length && !looking) onSave(places[active] ?? places[0], radius);
      else if (text.trim().length >= 2) pendingEnter.current = true;
    } else if (e.key === 'Escape' && onCancel) {
      onCancel();
    }
  };

  const typed = text.trim();
  const status = saving
    ? t('shows.page.statusSaving', { defaultValue: 'Saving your area…' })
    : looking
      ? t('shows.page.statusLookingUp', {
          place: typed,
          defaultValue: 'Looking up “{{place}}”…',
        })
      : lookupFailed
        ? t('shows.page.statusLookupFailed', {
            defaultValue: 'Couldn’t look that up right now. Try again in a moment.',
          })
        : places && !places.length
          ? t('shows.page.statusNoPlace', {
              place: typed,
              defaultValue:
                'No place called “{{place}}”. Try a city name or a different postal code.',
            })
          : places?.length
            ? t('shows.page.statusPickPlace', {
                defaultValue: 'Pick your place, or press Enter for the first one.',
              })
            : '';

  return (
    <section
      className={s.picker}
      aria-label={t('shows.page.pickArea', { defaultValue: 'Pick your area' })}
    >
      <div className={s.pickerHead}>
        <span className={s.pickerIcon} aria-hidden="true">
          <PinIcon />
        </span>
        <div>
          <h2 className={s.pickerTitle}>
            {current
              ? t('shows.page.changeArea', { defaultValue: 'Change your area' })
              : t('shows.page.whereAreYou', { defaultValue: 'Where are you?' })}
          </h2>
          <p className={s.pickerNote}>
            {t('shows.page.pickerNote', {
              defaultValue:
                'A city or postal code. Only what you type is looked up, never your location.',
            })}
          </p>
        </div>
      </div>
      {!configured ? (
        <p className={s.pickerWarn} role="note">
          {t('shows.page.alsoNeedsKey', {
            defaultValue: 'Concerts also need a Ticketmaster key.',
          })}{' '}
          <a href={appURL(KEY_SETTINGS_PATH)} className={s.link}>
            {t('shows.page.addKeyLink', { defaultValue: 'Add one in Settings' })}
          </a>
        </p>
      ) : null}
      <div className={s.searchRow}>
        <input
          className={s.input}
          type="search"
          value={text}
          placeholder={
            current?.label || t('shows.page.placeholder', { defaultValue: 'Portland, or 97201' })
          }
          aria-label={t('shows.page.cityOrPostal', { defaultValue: 'City or postal code' })}
          aria-describedby="shows-place-status"
          autoFocus
          disabled={saving}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={onKey}
        />
        <select
          className={s.radiusSelect}
          value={radius}
          aria-label={t('shows.page.howFar', { defaultValue: 'How far you’ll go' })}
          onChange={(e) => setRadius(Number(e.target.value))}
        >
          {radiusOptions(radius).map((r) => (
            <option key={r} value={r}>
              {t('shows.page.withinRadius', {
                radius: r,
                defaultValue: 'Within {{radius}} km',
              })}
            </option>
          ))}
        </select>
      </div>
      <p id="shows-place-status" className={s.lookup} role="status" aria-live="polite">
        {looking || saving ? <span className={s.spinner} aria-hidden="true" /> : null}
        {status}
      </p>
      {places?.length ? (
        <ul
          className={s.places}
          role="listbox"
          aria-label={t('shows.page.placesList', { defaultValue: 'Places' })}
        >
          {places.map((p, i) => (
            <li key={`${p.lat},${p.lon}`}>
              <button
                type="button"
                role="option"
                aria-selected={i === active}
                disabled={saving}
                onMouseEnter={() => setActive(i)}
                onClick={() => onSave(p, radius)}
              >
                <PinIcon />
                <span className={s.placeOption}>{p.label}</span>
                {i === active ? (
                  <kbd className={s.kbd}>{t('shows.page.enterKey', { defaultValue: 'Enter' })}</kbd>
                ) : null}
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      {current || onCancel ? (
        <div className={s.pickerActions}>
          {current ? (
            <button type="button" className={s.linkDanger} disabled={saving} onClick={onForget}>
              {t('shows.page.forgetArea', { defaultValue: 'Forget my area' })}
            </button>
          ) : null}
          {onCancel ? (
            <button type="button" className={s.btn} onClick={onCancel}>
              {t('shows.page.cancel', { defaultValue: 'Cancel' })}
            </button>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}

export function PinIcon() {
  return (
    <svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true">
      <path
        d="M12 21s-6.5-5.6-6.5-11A6.5 6.5 0 0 1 18.5 10c0 5.4-6.5 11-6.5 11z"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinejoin="round"
      />
      <circle cx="12" cy="10" r="2.3" fill="none" stroke="currentColor" strokeWidth="1.8" />
    </svg>
  );
}

function CalendarIcon() {
  return (
    <svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true">
      <rect
        x="4"
        y="5.5"
        width="16"
        height="14.5"
        rx="2.5"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.8"
      />
      <path
        d="M4 10h16M8.5 3.5v4M15.5 3.5v4"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinecap="round"
      />
    </svg>
  );
}
