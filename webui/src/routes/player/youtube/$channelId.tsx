import { useQuery } from '@tanstack/react-query';
import { createFileRoute, useNavigate } from '@tanstack/react-router';

import { resumeFrom } from '../-engine/resume';
import { clockDuration, compactCount, plainText } from '../-lib/format';
import { remoteImage, youtubeThumb } from '../-lib/images';
import { youtubeItems } from '../-lib/play-items';
import { ytVideoCard } from '../-lib/rails';
import { progressLookupQuery, youtubeChannelQuery } from '../-player.api';
import { DetailLayout, InfoPanel, Section } from '../-ui/detail';
import {
  Badge,
  CardGrid,
  CardRail,
  Empty,
  Hero,
  PlayButton,
  ResumePlay,
  Tabs,
  useViewMode,
  ViewToggle,
  styles as s,
} from '../-ui/kit';
import { NotFound, NotPartOfProfile } from '../-ui/not-part';
import { getEngine, playItems } from '../-ui/playback/use-player';
import { openVideoFrom, useYoutubePlay } from '../-ui/playback/youtube';
import { useSections } from '../-ui/sections';
import { Facts } from '../-ui/video-facts';
import {
  MarkChannelButton,
  channelMarkWords,
  useChannelWatchedConfirm,
  useYoutubeCardActions,
} from '../-ui/youtube-watched';

type ChannelTab = 'all' | 'unwatched' | 'downloaded' | 'embed';

export const Route = createFileRoute('/player/youtube/$channelId')({
  validateSearch: (search: Record<string, unknown>): { show?: ChannelTab; video?: string } => ({
    ...(search.show === 'downloaded' ||
    search.show === 'embed' ||
    search.show === 'unwatched' ||
    search.show === 'all'
      ? { show: search.show }
      : {}),
    // a recently added video: the channel opens on it
    ...(typeof search.video === 'string' && search.video ? { video: search.video } : {}),
  }),
  component: ChannelPage,
});

function ChannelPage() {
  const sections = useSections();
  const ytActions = useYoutubeCardActions();
  const [askMarkChannel, markChannelSheet] = useChannelWatchedConfirm();
  const [playYoutube, youtubeDialog] = useYoutubePlay();
  const [view, setView] = useViewMode('channel');
  const { channelId } = Route.useParams();
  const { show = 'all', video } = Route.useSearch();
  const navigate = useNavigate({ from: '/player/youtube/$channelId' });
  const data = useQuery({ ...youtubeChannelQuery(channelId), enabled: sections.video });
  // the video the page opens on: where you got to in it
  const saved = useQuery({
    ...progressLookupQuery('youtube', video ? [video] : []),
    enabled: sections.video && !!video,
  });

  if (!sections.video) return <NotPartOfProfile what="YouTube" single />;
  if (data.isLoading)
    return <div className={s.skeleton} style={{ height: '60vh', marginTop: '2rem' }} />;
  if (!data.data || data.isError) return <NotFound what="Channel" />;

  const { channel, videos } = data.data;
  const downloaded = videos.filter((v) => v.downloaded);
  const unwatched = videos.filter((v) => !v.watched);
  const shown =
    show === 'downloaded'
      ? downloaded
      : show === 'embed'
        ? videos.filter((v) => !v.downloaded)
        : show === 'unwatched'
          ? unwatched
          : videos;
  // the whole channel, the way a show's "mark watched" is: it asks first
  const marks = channelMarkWords(unwatched.length, videos.length);
  const markChannel = () =>
    askMarkChannel({
      id: channel.id,
      title: channel.title,
      unwatched: unwatched.length,
      total: videos.length,
    });
  const about = plainText(channel.description);
  const latest = videos.filter((v) => v.published_at).slice(0, 16);
  // newest first: what "play newest" starts and plays on through
  const newest = [...videos].sort((a, b) =>
    (b.published_at ?? '').localeCompare(a.published_at ?? ''),
  );
  const popular = [...videos]
    .filter((v) => v.views)
    .sort((a, b) => (b.views ?? 0) - (a.views ?? 0))
    .slice(0, 16);
  const art = remoteImage(channel.banner, 'hero') ?? youtubeThumb(videos[0]?.thumbnail, 'hero');
  // opened from recently added: that video leads the page, play one click away
  const focus = video ? videos.find((v) => v.id === video) : undefined;

  return (
    <>
      {focus ? (
        <Hero
          backdrop={youtubeThumb(focus.thumbnail, 'hero') ?? art}
          poster={remoteImage(channel.avatar)}
          posterShape="square"
          posterRound
          kicker={channel.title}
          title={focus.title}
          meta={
            <>
              {focus.published_at ? (
                <span>{new Date(focus.published_at).toLocaleDateString()}</span>
              ) : null}
              {focus.duration_seconds ? <span>{clockDuration(focus.duration_seconds)}</span> : null}
              {focus.views ? <span>{compactCount(focus.views)} views</span> : null}
              {focus.downloaded ? <span>Downloaded</span> : null}
            </>
          }
          overview={null}
          actions={
            <>
              <ResumePlay
                at={focus.downloaded ? resumeFrom(saved.data?.[focus.id]) : null}
                onPlay={(from) => playYoutube([focus], 0, from ? { from } : undefined)}
                why=""
              />
              <PlayButton
                label="Play newest"
                primary={false}
                onPlay={newest.length ? () => playYoutube(newest) : undefined}
                why="This channel has no videos yet."
              />
              {videos.length ? (
                <MarkChannelButton label={marks.label} onClick={markChannel} />
              ) : null}
            </>
          }
        />
      ) : (
        <Hero
          backdrop={art}
          poster={remoteImage(channel.avatar)}
          posterShape="square"
          posterRound
          kicker={channel.handle ?? 'YouTube channel'}
          title={channel.title}
          meta={
            <>
              {channel.subscribers ? (
                <span>{compactCount(channel.subscribers)} subscribers</span>
              ) : null}
              <span>{videos.length.toLocaleString()} videos</span>
              {videos.length ? (
                <span>
                  {unwatched.length
                    ? `${unwatched.length.toLocaleString()} unwatched`
                    : 'All watched'}
                </span>
              ) : null}
              {downloaded.length ? (
                <span>{downloaded.length.toLocaleString()} downloaded</span>
              ) : null}
            </>
          }
          badges={
            channel.followed ? (
              <div className={s.badges}>
                <Badge>Following</Badge>
              </div>
            ) : null
          }
          overview={about ? about.split('\n')[0] : null}
          actions={
            <>
              <PlayButton
                label="Play newest"
                onPlay={newest.length ? () => playYoutube(newest) : undefined}
                why="This channel has no videos yet."
              />
              <PlayButton
                label="Shuffle"
                primary={false}
                onPlay={
                  newest.some((v) => v.downloaded)
                    ? () => {
                        // a queue you asked for: it plays as picked
                        playItems(youtubeItems(newest));
                        getEngine().toggleShuffle();
                      }
                    : undefined
                }
                why="Shuffle plays your downloaded videos, and none are downloaded yet."
              />
              {videos.length ? (
                <MarkChannelButton label={marks.label} onClick={markChannel} />
              ) : null}
            </>
          }
        />
      )}

      <DetailLayout
        main={
          <>
            {latest.length > 3 ? (
              <div className={s.detailRail}>
                <CardRail
                  title="Latest"
                  cards={latest.map((v) => ytVideoCard(v, false))}
                  onOpen={openVideoFrom(playYoutube, latest)}
                  actionsFor={ytActions}
                />
              </div>
            ) : null}
            {popular.length > 3 ? (
              <div className={s.detailRail}>
                <CardRail
                  title="Most watched"
                  cards={popular.map((v) => ytVideoCard(v, false))}
                  onOpen={openVideoFrom(playYoutube, popular)}
                  actionsFor={ytActions}
                />
              </div>
            ) : null}
            <Section title="All videos">
              <div className={s.rail}>
                <div className={s.toolbar}>
                  <Tabs
                    label="Show"
                    value={show}
                    options={[
                      { value: 'all', label: `All ${videos.length}` },
                      { value: 'unwatched', label: `Unwatched ${unwatched.length}` },
                      { value: 'downloaded', label: `Downloaded ${downloaded.length}` },
                      { value: 'embed', label: `Embed ${videos.length - downloaded.length}` },
                    ]}
                    onChange={(next) => void navigate({ search: { show: next }, replace: true })}
                  />
                  <ViewToggle value={view} onChange={setView} />
                </div>
                {shown.length ? (
                  <CardGrid
                    cards={shown.map((v) => ytVideoCard(v, false))}
                    onOpen={openVideoFrom(playYoutube, shown)}
                    actionsFor={ytActions}
                    shape="wide"
                    view={view}
                  />
                ) : (
                  <Empty
                    title={
                      show === 'downloaded'
                        ? 'Nothing downloaded from this channel'
                        : show === 'unwatched'
                          ? 'All watched'
                          : 'No videos here'
                    }
                  >
                    {show === 'downloaded'
                      ? 'Downloads you make from this channel in SoulSync show up here.'
                      : show === 'unwatched'
                        ? 'You’ve watched everything SoulSync lists from this channel.'
                        : 'SoulSync hasn’t listed this channel’s videos yet.'}
                  </Empty>
                )}
              </div>
            </Section>
          </>
        }
        side={
          <>
            <InfoPanel title="About">
              <Facts
                rows={[
                  ['Handle', channel.handle],
                  ['Subscribers', channel.subscribers ? compactCount(channel.subscribers) : null],
                  ['Videos', videos.length.toLocaleString()],
                  ['Downloaded', downloaded.length ? downloaded.length.toLocaleString() : null],
                  ['Following', channel.followed ? 'Yes' : null],
                ]}
              />
              {about ? <p className={s.aboutText}>{about}</p> : null}
            </InfoPanel>
          </>
        }
      />
      {youtubeDialog}
      {markChannelSheet}
    </>
  );
}
