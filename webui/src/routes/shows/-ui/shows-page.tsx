/**
 * /shows: concerts in your area by the artists you watch, own, play and are
 * recommended, each saying why it's here. The area is a city or postal code
 * you type (only that text leaves the server, never your ip).
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useMemo, useState } from 'react';

import { appURL } from '@/platform/url-base';

import {
  byMonth,
  dateParts,
  findPlaces,
  type Place,
  RADII,
  REASON_LABELS,
  saveArea,
  type Show,
  type ShowArea,
  type ShowReason,
  SHOWS_KEY,
  showsQuery,
} from '../-shows.api';
import s from './shows.module.css';

const FILTERS: (ShowReason | 'all')[] = ['all', 'watchlist', 'library', 'listened', 'recommended'];

export function ShowsPage() {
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

  return (
    <div className={s.page} data-testid="shows-page">
      <header className={s.head}>
        <div>
          <div className={s.eyebrow}>Live</div>
          <h1 className={s.h1}>Shows near you</h1>
          <div className={s.meta}>
            {area ? (
              <>
                Within {area.radius_km} km of {area.label}
                <button type="button" className={s.link} onClick={() => setEditing(true)}>
                  Change
                </button>
              </>
            ) : (
              'Concerts by the artists you watch, own and play, close to home.'
            )}
          </div>
        </div>
        {area && shows.length ? (
          <a
            className={s.btn}
            href={appURL(`/api/discover/shows.ics${filter === 'all' ? '' : `?reason=${filter}`}`)}
            download="shows-near-you.ics"
          >
            Add to calendar
          </a>
        ) : null}
      </header>

      {!data ? (
        <div className={s.empty} aria-busy="true">
          Loading…
        </div>
      ) : !area || editing ? (
        <AreaPicker
          current={area}
          onDone={() => setEditing(false)}
          onCancel={area ? () => setEditing(false) : undefined}
        />
      ) : !data.configured ? (
        <div className={s.empty}>
          Shows need a Ticketmaster key: add one in Settings, Connections (the Concerts service).
        </div>
      ) : (
        <>
          <div className={s.pills} role="group" aria-label="Show">
            {FILTERS.map((f) =>
              f === 'all' || counts[f] ? (
                <button
                  key={f}
                  type="button"
                  aria-pressed={filter === f}
                  onClick={() => setFilter(f)}
                >
                  {f === 'all' ? 'All' : REASON_LABELS[f]}
                  <span className={s.count}>{counts[f] ?? 0}</span>
                </button>
              ) : null,
            )}
          </div>
          {data.error ? (
            <div className={s.note} role="status">
              The last search didn’t come through, so these are from before.
            </div>
          ) : null}
          {!visible.length ? (
            <div className={s.empty}>
              {data.refreshing
                ? 'Looking for shows in your area…'
                : `Nothing coming up by your artists${data.events_in_area ? `, out of ${data.events_in_area} shows in the area` : ''}.`}
            </div>
          ) : (
            byMonth(visible).map(([month, list]) => (
              <section key={month} className={s.month} aria-label={month}>
                <h2 className={s.monthTitle}>{month}</h2>
                <ol className={s.list}>
                  {list.map((sh) => (
                    <ShowRow key={sh.id} show={sh} />
                  ))}
                </ol>
              </section>
            ))
          )}
        </>
      )}
    </div>
  );
}

function ShowRow({ show }: { show: Show }) {
  const d = dateParts(show.date);
  const time =
    show.datetime.length > 10 && show.datetime.endsWith('Z')
      ? new Date(show.datetime).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
      : '';
  return (
    <li className={s.row} data-show={show.id}>
      <div className={s.date} aria-label={`${d.weekday} ${d.day} ${d.month}`}>
        <span className={s.weekday}>{d.weekday}</span>
        <span className={s.day}>{d.day}</span>
        <span className={s.mon}>{d.month}</span>
      </div>
      {show.image ? (
        <img className={s.image} src={show.image} alt="" loading="lazy" />
      ) : (
        <span className={s.image} aria-hidden />
      )}
      <div className={s.text}>
        <div className={s.title}>{show.title}</div>
        <div className={s.sub}>
          {[show.venue, show.city].filter(Boolean).join(' · ')}
          {show.km != null ? ` · ${Math.round(show.km)} km` : ''}
          {time ? ` · ${time}` : ''}
        </div>
        <div className={s.chips}>
          {show.artists.map((a) => (
            <span
              key={a.name}
              className={s.chip}
              data-reason={a.reason}
              title={REASON_LABELS[a.reason]}
            >
              {a.name}
              <span className={s.chipWhy}>{REASON_LABELS[a.reason]}</span>
            </span>
          ))}
        </div>
      </div>
      {show.url ? (
        <a className={s.tickets} href={show.url} target="_blank" rel="noreferrer noopener">
          Tickets
        </a>
      ) : null}
    </li>
  );
}

function AreaPicker({
  current,
  onDone,
  onCancel,
}: {
  current: ShowArea | null;
  onDone: () => void;
  onCancel?: () => void;
}) {
  const qc = useQueryClient();
  const [text, setText] = useState('');
  const [places, setPlaces] = useState<Place[] | null>(null);
  const [picked, setPicked] = useState<Place | null>(
    current ? { ...current, country_code: current.country_code ?? '' } : null,
  );
  const [radius, setRadius] = useState(current?.radius_km ?? 80);
  const [error, setError] = useState('');

  // look the place up as they type (after a short pause)
  useEffect(() => {
    const t = text.trim();
    if (t.length < 2) {
      setPlaces(null);
      return;
    }
    let live = true;
    const timer = setTimeout(() => {
      findPlaces(t)
        .then((res) => live && setPlaces(res.places ?? []))
        .catch(() => live && setPlaces([]));
    }, 300);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [text]);

  const save = useMutation({
    mutationFn: (area: (Place & { radius_km: number }) | null) => saveArea(area),
    onSuccess: (res) => {
      if (!res.success) {
        setError(res.error || "Couldn't save that area.");
        return;
      }
      void qc.invalidateQueries({ queryKey: SHOWS_KEY });
      onDone();
    },
    onError: () => setError("Couldn't save that area."),
  });

  return (
    <section className={s.picker} aria-label="Your area">
      <h2 className={s.pickerTitle}>Where are you?</h2>
      <p className={s.note}>
        A city or postal code. Only what you type is looked up, never your location or address.
      </p>
      <input
        className={s.input}
        type="search"
        value={text}
        placeholder={picked?.label || 'Portland, or 97201'}
        aria-label="City or postal code"
        onChange={(e) => setText(e.target.value)}
      />
      {places ? (
        places.length ? (
          <ul className={s.places} role="listbox" aria-label="Places">
            {places.map((p) => (
              <li key={`${p.lat},${p.lon}`}>
                <button
                  type="button"
                  role="option"
                  aria-selected={picked?.lat === p.lat && picked?.lon === p.lon}
                  onClick={() => {
                    setPicked(p);
                    setPlaces(null);
                    setText('');
                  }}
                >
                  {p.label}
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <div className={s.note}>No place by that name.</div>
        )
      ) : null}
      {picked ? <div className={s.pickedPlace}>{picked.label}</div> : null}
      <label className={s.radius}>
        <span>How far you’ll go</span>
        <select value={radius} onChange={(e) => setRadius(Number(e.target.value))}>
          {RADII.map((r) => (
            <option key={r} value={r}>
              {r} km
            </option>
          ))}
        </select>
      </label>
      {error ? (
        <p className={s.error} role="alert">
          {error}
        </p>
      ) : null}
      <div className={s.pickerActions}>
        {current ? (
          <button
            type="button"
            className={s.linkDanger}
            disabled={save.isPending}
            onClick={() => save.mutate(null)}
          >
            Forget my area
          </button>
        ) : null}
        {onCancel ? (
          <button type="button" className={s.btn} onClick={onCancel}>
            Cancel
          </button>
        ) : null}
        <button
          type="button"
          className={s.btnPrimary}
          disabled={!picked || save.isPending}
          onClick={() => picked && save.mutate({ ...picked, radius_km: radius })}
        >
          {save.isPending ? 'Saving…' : 'Show me'}
        </button>
      </div>
    </section>
  );
}
