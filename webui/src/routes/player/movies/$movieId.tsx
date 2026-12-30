import { useQuery } from '@tanstack/react-query';
import { createFileRoute, useNavigate } from '@tanstack/react-router';
import { useState } from 'react';

import { resumeFrom } from '../-engine/resume';
import { runtime, shortDate } from '../-lib/format';
import { backdropSet } from '../-lib/images';
import { movieItem } from '../-lib/play-items';
import { playSearch, usePlayOnArrival } from '../-lib/play-on-arrival';
import { backdropUrl, moreLikeThis, posterUrl, proxiedImage } from '../-lib/rails';
import { rankVersions, resolutionLabel } from '../-lib/video';
import {
  extrasQuery,
  movieDetailQuery,
  movieFilesQuery,
  versionsQuery,
  progressLookupQuery,
  videoCatalogQuery,
} from '../-player.api';
import { ChaptersRow } from '../-ui/chapters-row';
import { Comments } from '../-ui/comments';
import { MoreButton } from '../-ui/context-menu';
import { CopyButton } from '../-ui/copy-button';
import {
  CollectionRail,
  DetailLayout,
  ExtrasVideos,
  Reviews,
  Gallery,
  InfoPanel,
  Keywords,
  MoreLikeThis,
  ownedByTmdb,
  RelatedDiscoveryRails,
  Section,
} from '../-ui/detail';
import { Badge, Hero, ResumePlay, VerdictBadge, styles as s } from '../-ui/kit';
import { CrewList, mergeCrew, StudioLink, VideoGenreLinks } from '../-ui/links';
import { NotFound, NotPartOfProfile } from '../-ui/not-part';
import { playItems } from '../-ui/playback/use-player';
import { PluginRows } from '../-ui/plugins/sections';
import { RateButton } from '../-ui/ratings/rate-sheet';
import { ServerReviews } from '../-ui/ratings/reviews-section';
import { ServerScore } from '../-ui/ratings/title-rating';
import { titleReport } from '../-ui/report-issue';
import { useSections } from '../-ui/sections';
import { BackgroundTrailer, TrailerButton } from '../-ui/trailer';
import {
  Facts,
  fileLanguages,
  LanguageSummary,
  languageName,
  languageNames,
  meaningfulAwards,
  money,
  Ratings,
} from '../-ui/video-facts';
import { CastRow, OtherLibraryCopies, VersionPicker } from '../-ui/video-parts';
import { WatchlistButton } from '../-ui/watchlist';

export const Route = createFileRoute('/player/movies/$movieId')({
  // ?play=1: the manager's Play button (#2525)
  validateSearch: playSearch,
  component: MoviePage,
});

function MoviePage() {
  const sections = useSections();
  const id = Number(Route.useParams().movieId);
  const { play: playNow } = Route.useSearch();
  const navigate = useNavigate();
  const ok = sections.movies && Number.isFinite(id);
  const detail = useQuery({ ...movieDetailQuery(id), enabled: ok, retry: false });
  const files = useQuery({ ...movieFilesQuery(id), enabled: ok, retry: false });
  // the same film in another library (the 4K one keeps its own row)
  const copies = useQuery({ ...versionsQuery('movie', id), enabled: ok });
  const saved = useQuery({ ...progressLookupQuery('movie', [String(id)]), enabled: ok });
  const catalog = useQuery({ ...videoCatalogQuery(), enabled: ok });
  const extras = useQuery({ ...extrasQuery('movie', id), enabled: ok });
  // the version play uses: the one picked, else the best
  const [version, setVersion] = useState<number | null>(null);
  const arrived = detail.data && files.data ? rankVersions(files.data.files ?? [])[0] : undefined;
  usePlayOnArrival(
    playNow,
    detail.data && arrived ? () => playItems([movieItem(detail.data, arrived.id)], 0) : undefined,
    !sections.movies || detail.isError || (!!files.data && !arrived) || files.isError,
  );

  if (!sections.movies) return <NotPartOfProfile what="Movies" />;
  if (detail.isLoading)
    return <div className={s.skeleton} style={{ height: '60vh', marginTop: '2rem' }} />;
  const m = detail.data;
  if (!m || detail.isError) return <NotFound what="Movie" />;

  const best = rankVersions(files.data?.files ?? [])[0];
  const playFile = version ?? best?.id ?? null;
  // #2565: a stream folder plays it: with no file it's the play, with one
  // it's a choice for when the server is busy or the drive is elsewhere
  const stream = files.data?.stream?.state === 'ok' ? files.data.stream : null;
  const resumeAt = resumeFrom(saved.data?.[String(id)]);
  const director = m.crew?.filter((c) => c.job === 'Director');
  const writers = m.crew?.filter(
    (c) => c.job === 'Screenplay' || c.job === 'Writer' || c.job === 'Story',
  );
  const crew = mergeCrew([...(director ?? []), ...(writers ?? []).slice(0, 4)]).slice(0, 6);
  const seconds = best?.runtime_seconds ?? (m.runtime_minutes ? m.runtime_minutes * 60 : null);
  const langs = fileLanguages(best);
  const subs = langs.subs.length ? langs.subs : languageNames(m.subtitle_langs);
  const tmdbId = catalog.data?.movies.find((x) => x.id === id)?.tmdb_id ?? null;
  const owned = ownedByTmdb(catalog.data?.movies ?? []);
  const genreMatches = moreLikeThis(catalog.data?.movies ?? [], { id, genres: m.genres ?? [] });
  const ends = seconds ? new Date(Date.now() + seconds * 1000) : null;
  const rateMeta = { title: m.title, subtitle: m.year ? String(m.year) : null };

  return (
    <>
      <Hero
        backdrop={m.has_backdrop !== false ? backdropUrl('movie', id) : null}
        backdropSrcSet={backdropSet('movie', id).srcSet}
        poster={m.has_poster !== false ? posterUrl('movie', id, 500) : null}
        title={m.title}
        trailer={<BackgroundTrailer kind="movie" id={id} />}
        logo={m.logo ? proxiedImage(m.logo) : null}
        meta={
          <>
            {m.year ? <span>{m.year}</span> : null}
            {seconds ? <span>{runtime(seconds)}</span> : null}
            <VideoGenreLinks kind="movies" genres={(m.genres ?? []).slice(0, 3)} />
          </>
        }
        badges={
          <>
            <div className={s.badges}>
              {m.content_rating ? <Badge>{m.content_rating}</Badge> : null}
              {best?.resolution ? <Badge>{resolutionLabel(best.resolution)}</Badge> : null}
              {best?.dynamic_range ? <Badge>{best.dynamic_range}</Badge> : null}
              {best?.atmos ? <Badge>Atmos</Badge> : null}
              {best?.playable ? (
                <VerdictBadge verdict={best.playable.verdict} reasons={best.playable.reasons} />
              ) : null}
              {stream ? <Badge>Stream</Badge> : null}
              {m.watched ? <Badge tone="yes">Watched</Badge> : null}
            </div>
            <Ratings d={m} extra={<ServerScore kind="movie" id={String(id)} />} />
          </>
        }
        overview={m.overview}
        actions={
          <>
            <ResumePlay
              at={resumeAt}
              onPlay={
                best
                  ? (from) => playItems([movieItem(m, playFile)], 0, { from })
                  : stream
                    ? (from) => playItems([movieItem(m, 'stream')], 0, { from })
                    : undefined
              }
              why={
                files.data?.stream
                  ? `Its stream can't play: ${files.data.stream.error || files.data.stream.state}.`
                  : "There's no file for this yet."
              }
            />
            {best ? <CopyButton key={id} kind="movie" id={String(id)} title={m.title} /> : null}
            <WatchlistButton kind="movie" id={id} />
            <RateButton kind="movie" id={String(id)} meta={rateMeta} />
            <TrailerButton kind="movie" id={id} />
            <MoreButton
              label={m.title}
              heroClassName={s.btn}
              target={() => ({
                kind: 'movie',
                page: true,
                id: String(id),
                // the library's check; without one it may still be watched on plex: both offered
                watched: m.watched ? true : undefined,
                title: m.title,
                artwork: m.has_poster ? `/api/video/poster/movie/${id}` : null,
                download: best ? { type: 'movie', id: String(id) } : null,
                report: titleReport(
                  'movie',
                  id,
                  m.title,
                  files.data?.files,
                  version,
                  m.year ? String(m.year) : undefined,
                ),
                extraActions: [
                  ...(best && stream
                    ? [
                        {
                          label: 'Play from stream',
                          onSelect: () =>
                            playItems([movieItem(m, 'stream')], 0, {
                              from: resumeAt ? 'saved' : 'start',
                            }),
                        },
                      ]
                    : []),
                  ...(best
                    ? [
                        {
                          label: 'Start a Watch Party',
                          onSelect: () =>
                            void navigate({
                              to: '/player/watching',
                              search: {
                                start: `movie:${id}`,
                                title: m.title,
                                artwork: m.has_poster ? `/api/video/poster/movie/${id}` : undefined,
                                backdrop: m.has_backdrop
                                  ? `/api/video/backdrop/movie/${id}`
                                  : undefined,
                              },
                            }),
                        },
                      ]
                    : []),
                ],
              })}
            />
            {ends ? (
              <span className={s.notYet}>
                Ends at {ends.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}
              </span>
            ) : null}
          </>
        }
      />

      <DetailLayout
        main={
          <>
            {m.tagline || extras.data?.keywords?.length ? (
              <Section title="About">
                {m.tagline ? <p className={s.tagline}>“{m.tagline}”</p> : null}
                <Keywords words={extras.data?.keywords} />
              </Section>
            ) : null}
            {best ? (
              <ChaptersRow
                itemType="movie"
                itemId={String(id)}
                part={playFile}
                duration={seconds}
                onPlayAt={(t) => playItems([movieItem(m, playFile)], 0, { startAt: t })}
              />
            ) : null}
            <ExtrasVideos videos={extras.data?.videos} />
            <Reviews extras={extras.data} />
            <CastRow cast={m.cast} />
            <CollectionRail collection={extras.data?.collection} owned={owned} selfTmdb={tmdbId} />
            <RelatedDiscoveryRails
              kind="movie"
              selfId={id}
              cast={m.cast}
              leadCrew={director}
              studioOrNetwork={m.studio}
              catalog={catalog.data}
              franchiseCollectionName={extras.data?.collection?.name}
            />
            <MoreLikeThis
              extras={extras.data}
              owned={owned}
              fallback={genreMatches}
              selfTmdb={tmdbId}
            />
            <PluginRows place="movie" id={id} />
            <Gallery gallery={extras.data?.gallery} />
            <ServerReviews kind="movie" id={String(id)} title={m.title} meta={rateMeta} />
            <Comments itemType="movie" itemId={String(id)} title={m.title} />
          </>
        }
        side={
          <>
            {files.data?.files?.length ? (
              <InfoPanel title={files.data.files.length > 1 ? 'Your copies' : 'Your copy'}>
                <VersionPicker
                  files={files.data.files}
                  bare
                  value={version}
                  onChange={setVersion}
                />
                <OtherLibraryCopies
                  versions={copies.data}
                  currentId={id}
                  onPlay={(v) =>
                    playItems([
                      movieItem({ id: v.item_id, title: m.title, year: m.year }, v.file_id),
                    ])
                  }
                />
              </InfoPanel>
            ) : null}
            {crew.length ? (
              <InfoPanel title="Crew">
                <CrewList people={crew} />
              </InfoPanel>
            ) : null}
            <InfoPanel title="Details">
              <Facts
                rows={[
                  ['Studio', m.studio ? <StudioLink studio={m.studio} /> : null],
                  ['Released', shortDate(m.release_date)],
                  ['Streaming since', shortDate(m.digital_release_date)],
                  ['Runtime', seconds ? runtime(seconds) : null],
                  ['Rated', m.content_rating],
                  ['Country', extras.data?.facts?.countries?.join(', ')],
                  [
                    'Language',
                    extras.data?.facts?.original_language
                      ? languageName(extras.data.facts.original_language)
                      : null,
                  ],
                  ['Budget', money(extras.data?.facts?.budget)],
                  ['Box office', money(extras.data?.facts?.revenue)],
                  ['Awards', meaningfulAwards(m.awards)],
                  [
                    'After the credits',
                    m.mediastinger ? 'Stay for a scene during or after the credits' : null,
                  ],
                ]}
              />
            </InfoPanel>
            {langs.audio.length || subs.length ? (
              <InfoPanel title="Languages">
                <Facts
                  rows={[
                    ['Audio', langs.audio.length ? <LanguageSummary names={langs.audio} /> : null],
                    ['Subtitles', subs.length ? <LanguageSummary names={subs} /> : null],
                  ]}
                />
              </InfoPanel>
            ) : null}
          </>
        }
      />
    </>
  );
}
