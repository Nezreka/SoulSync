import { useQuery, useQueryClient } from '@tanstack/react-query';
import { createFileRoute } from '@tanstack/react-router';
import { useMemo, useState } from 'react';

import type { RailCard } from './-lib/rails';
import type {
  Person,
  PersonCredit,
  PersonImage,
  PersonLibrary,
  PersonTitle,
} from './-player.types';
import type { CardAction } from './-ui/kit';

import { plainText, plural, shortDate } from './-lib/format';
import { posterSet, remoteImage } from './-lib/images';
import {
  ageOf,
  careerOf,
  type CreditShow,
  type CreditSort,
  dedupeCredits,
  departmentTabs,
  filterCredits,
  roleIn,
  sortCredits,
  yearsActive,
} from './-lib/people';
import { backdropUrl } from './-lib/rails';
import {
  followPerson,
  personLibraryQuery,
  personQuery,
  requestOptionsQuery,
  requestTitle,
  type RequestResult,
} from './-player.api';
import { DetailLayout, ImageRow, InfoPanel, ReadMore, Section } from './-ui/detail';
import { ChevronDownIcon } from './-ui/icons';
import { CardGrid, CardRail, Hero, Tabs, useViewMode, ViewToggle, styles as s } from './-ui/kit';
import { NotFound, NotPartOfProfile } from './-ui/not-part';
import { notify } from './-ui/notice';
import { useSections } from './-ui/sections';
import { Facts } from './-ui/video-facts';

export const Route = createFileRoute('/player/person/$personId')({
  component: PersonPage,
});

const SORTS: { value: CreditSort; label: string }[] = [
  { value: 'newest', label: 'Newest' },
  { value: 'oldest', label: 'Oldest' },
  { value: 'popular', label: 'Most popular' },
  { value: 'rated', label: 'Best rated' },
];

/** a yyyy-mm-dd day as written, not shifted a day back by utc */
const day = (d?: string | null) =>
  d ? shortDate(/^\d{4}-\d{2}-\d{2}$/.test(d) ? `${d}T00:00:00` : d) : '';

const titleHref = (kind: 'movie' | 'show', id: number) =>
  `/player/${kind === 'movie' ? 'movies' : 'tv'}/${id}`;

function creditSubtitle(c: PersonCredit, department: string | null): string {
  const when = c.upcoming
    ? `Coming ${day(c.date) || c.year}`
    : c.year
      ? String(c.year)
      : 'Date to come';
  return [when, roleIn(c, department)].filter(Boolean).join(' · ');
}

/** an owned credit opens the player's page; the rest show what they are */
function creditCard(c: PersonCredit, department: string | null = null): RailCard {
  const owned = !!c.library_id;
  const started = c.watch?.state === 'started';
  return {
    key: `${c.kind}:${c.tmdb_id}`,
    title: c.title,
    subtitle: creditSubtitle(c, department),
    ...(owned
      ? {
          art: posterSet(c.kind, c.library_id!).src,
          artSet: posterSet(c.kind, c.library_id!).srcSet,
        }
      : { art: remoteImage(c.poster) }),
    // yours opens its page; anything else opens a page to ask for it
    href: owned ? titleHref(c.kind, c.library_id!) : `/player/title/${c.kind}/${c.tmdb_id}`,
    shape: 'poster',
    have: owned ? (c.watch?.state === 'watched' ? 'Watched' : 'In your library') : undefined,
    muted: owned ? undefined : 'Not in your library',
    badge: c.upcoming ? 'Coming' : undefined,
    progress: started ? Math.max(0.04, c.watch?.progress ?? 0) : undefined,
    preview: owned ? { kind: c.kind, id: c.library_id! } : undefined,
  };
}

/** one of theirs you own and haven't finished */
function upNextCard(t: PersonTitle): RailCard {
  const w = t.watch;
  const words =
    w?.state === 'started'
      ? t.kind === 'show' && w.episodes
        ? `${w.episodes_watched ?? 0} of ${plural(w.episodes, 'episode')}`
        : 'Keep watching'
      : t.kind === 'show' && w?.episodes
        ? plural(w.episodes, 'episode')
        : 'Not watched yet';
  return {
    key: `next:${t.kind}:${t.library_id}`,
    title: t.title,
    subtitle: [t.year, words].filter(Boolean).join(' · '),
    art: posterSet(t.kind, t.library_id).src,
    artSet: posterSet(t.kind, t.library_id).srcSet,
    href: titleHref(t.kind, t.library_id),
    shape: 'poster',
    progress: w?.state === 'started' ? Math.max(0.04, w.progress) : undefined,
    preview: { kind: t.kind, id: t.library_id },
  };
}

function requestWords(r: RequestResult): [string, 'info' | 'error'] {
  if (r.state === 'got') return ['On your wishlist', 'info'];
  if (r.state === 'asked') return [r.already ? 'Already requested' : 'Requested', 'info'];
  if (r.state === 'on-the-way') return ['Already on the way', 'info'];
  if (r.state === 'owned') return ['Already in your library', 'info'];
  return [r.message, 'error'];
}

function PersonPage() {
  const sections = useSections();
  const id = Number(Route.useParams().personId);
  const ok = sections.video && Number.isFinite(id);
  const person = useQuery({ ...personQuery(id), enabled: ok });
  const library = useQuery({ ...personLibraryQuery(id), enabled: ok });

  if (!sections.video) return <NotPartOfProfile what="Movies and TV" />;
  const local = library.data;
  // the local half draws the page while tmdb is still answering; without
  // tmdb at all (no key, offline) it's still a page of what you have
  if (person.isLoading && !local?.name)
    return <div className={s.skeleton} style={{ height: '60vh', marginTop: '2rem' }} />;
  const p = person.data;
  if ((!p || person.isError) && !local?.titles.length) return <NotFound what="Person" />;
  return <PersonBody id={id} p={p ?? null} local={local ?? null} loading={person.isLoading} />;
}

function PersonBody({
  id,
  p,
  local,
  loading,
}: {
  id: number;
  p: Person | null;
  local: PersonLibrary | null;
  loading: boolean;
}) {
  const credits = useMemo(() => dedupeCredits(p?.credits ?? []), [p]);
  const name = p?.name ?? local?.name ?? 'Person';
  const photo = p?.photo ?? local?.photo ?? null;
  const owned = useMemo(() => credits.filter((c) => c.library_id), [credits]);
  const ownedCount = owned.length || local?.titles.length || 0;
  const career = careerOf(credits);
  const age = ageOf(p?.birthday, p?.deathday);
  const active = yearsActive(career.first, career.last, !p?.deathday);
  const bio = plainText(p?.biography);
  // the backdrop: their best-known title you own
  const scene = owned[0] ?? local?.titles[0] ?? null;
  const upNext = (p?.up_next?.length ? p.up_next : local?.up_next) ?? [];

  return (
    <>
      <Hero
        backdrop={scene?.library_id ? backdropUrl(scene.kind, scene.library_id) : null}
        poster={remoteImage(photo, 'hero')}
        kicker={p?.known_for ?? 'Person'}
        title={name}
        meta={
          <>
            {active ? <span>{active}</span> : null}
            {credits.length ? <span>{plural(credits.length, 'title')}</span> : null}
            {ownedCount ? <span>{ownedCount} in your library</span> : null}
          </>
        }
        overview={bio ? bio.split('\n')[0] : null}
        actions={local?.can_follow ? <FollowButton id={id} name={name} photo={photo} /> : null}
      />

      <DetailLayout
        main={
          <>
            {upNext.length ? (
              <div className={s.detailRail}>
                <CardRail title="Up next for you" cards={upNext.map(upNextCard)} />
              </div>
            ) : null}
            {credits.length ? (
              <div className={s.detailRail}>
                <CardRail
                  title="Known for"
                  cards={credits.slice(0, 14).map((c) => creditCard(c))}
                />
              </div>
            ) : null}
            {loading ? (
              <div className={s.skeleton} style={{ height: '18rem', marginTop: '1rem' }} />
            ) : null}
            {bio && bio.includes('\n') ? (
              <Section title="Biography">
                <ReadMore text={bio} />
              </Section>
            ) : null}
            <Pictures p={p} owned={owned} />
            {credits.length ? <Filmography credits={credits} /> : null}
            <Collaborators people={local?.collaborators ?? []} />
          </>
        }
        side={
          <>
            <InfoPanel title="Career">
              <Facts
                rows={[
                  ['Known for', p?.known_for],
                  [
                    'Born',
                    p?.birthday
                      ? `${day(p.birthday)}${!p.deathday && age !== null ? ` (age ${age})` : ''}`
                      : null,
                  ],
                  [
                    'Died',
                    p?.deathday
                      ? `${day(p.deathday)}${age !== null ? ` (aged ${age})` : ''}`
                      : null,
                  ],
                  ['Birthplace', p?.place_of_birth],
                  ['Years active', active],
                  ['Movies', career.movies ? career.movies.toLocaleString() : null],
                  ['TV shows', career.shows ? career.shows.toLocaleString() : null],
                  [
                    'Best rated',
                    career.best ? `${career.best.title} (${career.best.rating?.toFixed(1)})` : null,
                  ],
                  ['Coming up', career.upcoming ? plural(career.upcoming, 'title') : null],
                  ['In your library', ownedCount ? plural(ownedCount, 'title') : null],
                  [
                    'Also known as',
                    p?.also_known_as?.length ? p.also_known_as.slice(0, 3).join(', ') : null,
                  ],
                ]}
              />
            </InfoPanel>
            {p?.links?.length ? (
              <InfoPanel title="Elsewhere">
                <div className={s.keywords}>
                  {p.links.map((l) => (
                    <a
                      key={l.site}
                      className={s.keyword}
                      href={l.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      data-nav
                    >
                      {l.label}
                    </a>
                  ))}
                </div>
              </InfoPanel>
            ) : null}
          </>
        }
      />
    </>
  );
}

/** follow them: their new work lands on your watchlist (the video side's own follow) */
function FollowButton({ id, name, photo }: { id: number; name: string; photo: string | null }) {
  const queryClient = useQueryClient();
  const following = useQuery(personLibraryQuery(id)).data?.following ?? false;
  const [busy, setBusy] = useState(false);
  return (
    <button
      type="button"
      className={following ? s.btn : s.btnPrimary}
      aria-pressed={following}
      disabled={busy}
      onClick={async () => {
        setBusy(true);
        try {
          const now = await followPerson(id, !following, { name, photo });
          queryClient.setQueryData<PersonLibrary>(personLibraryQuery(id).queryKey, (old) =>
            old ? { ...old, following: now } : old,
          );
          notify(now ? `Following ${name}` : `Stopped following ${name}`);
        } catch (e) {
          notify(e instanceof Error ? e.message : 'Could not change the follow', 'error');
        } finally {
          setBusy(false);
        }
      }}
      data-nav
    >
      {following ? 'Following' : 'Follow'}
    </button>
  );
}

/** their photos, then the scenes they're in: tmdb's tagged stills and the
 * backdrops of their best-known titles you own */
function Pictures({ p, owned }: { p: Person | null; owned: PersonCredit[] }) {
  const photos = p?.photos ?? [];
  const scenes = useMemo(() => {
    const out: PersonImage[] = [...(p?.stills ?? [])];
    for (const c of owned.slice(0, 10))
      out.push({
        thumb: backdropUrl(c.kind, c.library_id!, 780),
        full: backdropUrl(c.kind, c.library_id!, 1280),
        title: c.title,
      });
    return out;
  }, [p, owned]);
  return (
    <>
      {photos.length > 1 ? (
        <Section title={`Photos (${photos.length})`}>
          <ImageRow images={photos} shape="portrait" />
        </Section>
      ) : null}
      {scenes.length ? (
        <Section title="In their films">
          <ImageRow images={scenes} />
        </Section>
      ) : null}
    </>
  );
}

function Filmography({ credits }: { credits: PersonCredit[] }) {
  const tabs = useMemo(() => departmentTabs(credits), [credits]);
  const [department, setDepartment] = useState<string>('all');
  const [show, setShow] = useState<CreditShow>('all');
  const [sort, setSort] = useState<CreditSort>('newest');
  const [view, setView] = useViewMode('filmography');
  const options = useQuery(requestOptionsQuery()).data ?? {};
  const queryClient = useQueryClient();

  const dept = department === 'all' ? null : department;
  const inDept = filterCredits(credits, dept, 'all');
  const shown = sortCredits(filterCredits(credits, dept, show), sort);
  const chips = (
    [
      { value: 'all', label: 'Everything', n: inDept.length },
      { value: 'owned', label: 'In your library', n: inDept.filter((c) => c.library_id).length },
      { value: 'missing', label: 'Not yet', n: inDept.filter((c) => !c.library_id).length },
      { value: 'movie', label: 'Movies', n: inDept.filter((c) => c.kind === 'movie').length },
      { value: 'show', label: 'TV', n: inDept.filter((c) => c.kind === 'show').length },
    ] as { value: CreditShow; label: string; n: number }[]
  ).filter((c) => c.value === 'all' || (c.n > 0 && c.n < inDept.length));

  // the player's ask for a title you don't own, its own rules (request.tsx)
  const actionsFor = (card: RailCard): CardAction[] => {
    const c = shown.find((x) => `${x.kind}:${x.tmdb_id}` === card.key);
    if (!c || c.library_id || (options[c.kind] ?? 'none') === 'none') return [];
    return [
      {
        label: 'Request',
        onSelect: () =>
          void requestTitle({
            kind: c.kind,
            tmdb_id: c.tmdb_id,
            title: c.title,
            year: c.year,
            poster_url: c.poster,
            get: options[c.kind] === 'download',
          }).then((r) => {
            const [words, kind] = requestWords(r);
            notify(kind === 'error' ? words : `${c.title}: ${words.toLowerCase()}`, kind);
            if (r.state === 'got' || r.state === 'owned')
              void queryClient.invalidateQueries({ queryKey: ['player', 'video-catalog'] });
          }),
      },
    ];
  };

  return (
    <section className={s.detailSection} aria-label="Filmography">
      <div className={s.toolbar}>
        <h2 className={s.sectionTitle}>Filmography</h2>
        <div className={s.fieldRow}>
          <span className={s.editorSelect}>
            <select
              value={sort}
              onChange={(e) => setSort(e.target.value as CreditSort)}
              aria-label="Sort"
              data-nav
            >
              {SORTS.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
            <ChevronDownIcon />
          </span>
          <ViewToggle value={view} onChange={setView} />
        </div>
      </div>
      {tabs.length > 1 ? (
        <Tabs
          label="Department"
          value={department}
          options={[
            { value: 'all', label: `All ${credits.length}` },
            ...tabs.map((t) => ({ value: t.department, label: `${t.department} ${t.count}` })),
          ]}
          onChange={(v) => {
            setDepartment(v);
            setShow('all');
          }}
        />
      ) : null}
      {chips.length > 1 ? (
        <div className={s.chips} role="tablist" aria-label="Show" style={{ margin: '0.8rem 0' }}>
          {chips.map((c) => (
            <button
              key={c.value}
              type="button"
              role="tab"
              className={s.filterChip}
              aria-selected={show === c.value}
              onClick={() => setShow(c.value)}
              data-nav
            >
              {c.label} {c.n}
            </button>
          ))}
        </div>
      ) : null}
      <CardGrid cards={shown.map((c) => creditCard(c, dept))} view={view} actionsFor={actionsFor} />
    </section>
  );
}

/** the people they keep working with, from the titles you own */
function Collaborators({ people }: { people: PersonLibrary['collaborators'] }) {
  if (!people.length) return null;
  const cards: RailCard[] = people.map((c) => ({
    key: `p:${c.tmdb_id}`,
    title: c.name,
    subtitle: `${c.job} · ${c.shared} together`,
    art: remoteImage(c.photo),
    href: `/player/person/${c.tmdb_id}`,
    shape: 'poster',
  }));
  return (
    <div className={s.detailRail}>
      <CardRail title="Works often with" cards={cards} round />
    </div>
  );
}
