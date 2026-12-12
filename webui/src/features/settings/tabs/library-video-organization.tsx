/**
 * The video organization settings (video-organization.ts), drawn where DESIGN
 * 3.3 puts each one (settings-bic phase 4):
 *   Library > Naming, Video: the movie, episode and YouTube templates with an
 *     example under each, and colons in titles;
 *   Library > Import and files, Video: when a file finishes, ffprobe, replace,
 *     the recycle bin;
 *   Library > Tags and artwork, Video: subtitles carried along, artwork, NFO;
 *   Library > Subtitles: the whole subtitles group, the provider chain on the
 *     shared order list;
 *   Quality > YouTube: SponsorBlock and embedded subtitles (YoutubeFileOptions);
 *   Downloads > Behaviour, Video: the YouTube follow count (YoutubeFollowCount).
 * The minimum free disk space is drawn beside the download folder on Folders.
 *
 * It is one object on the server, saved whole: a switch or a pick saves at
 * once, a text field when it is left, as before. Each block listens for its
 * own fields being left (VoBlock).
 */

import { type ReactNode, useEffect, useRef, useState } from 'react';

import {
  Btn,
  Card,
  Mark,
  More,
  Note,
  NumberField,
  OrderList,
  Row,
  SectionLabel,
  Segmented,
  Select,
  StatusWords,
  Switch,
  TemplateField,
  TestAction,
  TextField,
  type Tone,
} from '../ui';
import s from '../ui/settings.module.css';
import { shell, useBusyGate } from './library-card';
import {
  ANIME_EG,
  EPISODE_EG,
  MISSING_SUBS_JOB,
  MOVIE_EG,
  RESOLUTION_KEYS,
  SUBCHAIN_NETWORK_IDS,
  YOUTUBE_EG,
  WHISPER_ORDER,
  episodeMinutes,
  etaWords,
  jobLine,
  renderTemplate,
  resLabelField,
  subchainMeta,
  useVideoOrganization,
  videoOrganization,
  whisperBytes,
  withResolutionLabel,
  type WhisperStatus,
} from './video-organization';

/** the text fields that save when left (the browser's change event) */
const SAVED_WHEN_LEFT: Record<string, true> = {
  'vo-res-label-2160p': true,
  'vo-res-label-1080p': true,
  'vo-res-label-720p': true,
  'vo-res-label-480p': true,
  'vo-movie-template': true,
  'vo-episode-template': true,
  'vo-anime-episode-template': true,
  'vo-youtube-template': true,
  'vo-recycle-days': true,
  'vo-recycle-path': true,
  'vo-min-free': true,
  'vo-yt-follow-count': true,
  'vo-sub-min-score': true,
  'vo-sub-daily-quota': true,
  'vo-sub-upgrade-delta': true,
  'vo-sub-worker-interval': true,
  'vo-sub-worker-batch': true,
  'vo-ai-wait': true,
};

const save = (key: string, value: string | boolean) =>
  void videoOrganization.change({ [key]: value });

const MOVIE_PH = '$title ($year)/$title ($year) $quality';
const EPISODE_PH = '$series/Season $season/$series - S$seasonE$episode - $episodetitle $quality';
const YOUTUBE_PH = '$channel/Season $year/$channel - $sxe - $title';
const ANIME_PH =
  '$series/Season $season/$series - S$seasonE$episode - $absolute - $episodetitle $quality';

/**
 * A block of video organization settings: it loads them, says when they are
 * loading or failed (with Retry), turns its controls off meanwhile, and saves
 * a text field that is left (the languages are checked first).
 */
function VoBlock({ id, children }: { id?: string; children: ReactNode }) {
  const { status } = useVideoOrganization();
  const block = useRef<HTMLDivElement | null>(null);
  const busy = status === 'loading' || status === 'failed';
  useBusyGate(block, busy);
  useEffect(() => {
    const el = block.current;
    if (!el) return;
    const left = (event: Event) => {
      const target = (event.target as Element | null)?.id || '';
      if (target === 'vo-sub-langs') videoOrganization.commitLangs();
      else if (SAVED_WHEN_LEFT[target]) void videoOrganization.save();
    };
    el.addEventListener('change', left);
    return () => el.removeEventListener('change', left);
  }, []);
  return (
    <div
      id={id}
      ref={block}
      className={s.stack}
      aria-busy={status === 'idle' ? undefined : busy ? 'true' : 'false'}
    >
      {busy ? (
        <p className={s.loadNote} role="status">
          {status === 'loading' ? (
            'Loading saved video settings...'
          ) : (
            <>
              Could not load saved video settings.{' '}
              <button
                type="button"
                className="stg-library-retry"
                onClick={() => void videoOrganization.load()}
              >
                Retry
              </button>
            </>
          )}
        </p>
      ) : null}
      {children}
    </div>
  );
}

function Check({
  id,
  field,
  label,
  help,
  more,
  sub,
  disabled,
}: {
  id: string;
  field: string;
  label: ReactNode;
  help?: ReactNode;
  more?: ReactNode;
  sub?: boolean;
  disabled?: boolean;
}) {
  const { form, status } = useVideoOrganization();
  // off while the settings load, as every control of the block is
  const busy = status === 'loading' || status === 'failed';
  return (
    <Row label={label} htmlFor={id} help={help} more={more} sub={sub} off={disabled}>
      <Switch
        id={id}
        checked={!!form[field]}
        disabled={busy || disabled}
        onChange={(event) => save(field, event.target.checked)}
      />
    </Row>
  );
}

/** a field typed in: the value kept, saved when it is left (the block hears it) */
function useField(field: string) {
  const { form } = useVideoOrganization();
  return {
    value: String(form[field] ?? ''),
    onChange: (value: string) => videoOrganization.edit({ [field]: value }),
  };
}

function Num({
  id,
  field,
  min,
  max,
  step = '1',
  unit,
  placeholder,
}: {
  id: string;
  field: string;
  min: string;
  max?: string;
  step?: string;
  unit?: string;
  placeholder?: string;
}) {
  const f = useField(field);
  return (
    <NumberField
      id={id}
      min={min}
      max={max}
      step={step}
      unit={unit}
      placeholder={placeholder}
      value={f.value}
      onChange={(event) => f.onChange(event.target.value)}
    />
  );
}

// ── Naming > Video ──

function useExamples() {
  const { form, loads } = useVideoOrganization();
  const colons = String(form.colon_replacement || 'delete');
  const example = (field: string, placeholder: string, eg: Record<string, string>, ext: string) =>
    loads
      ? renderTemplate(
          String(form[field] || '') || placeholder,
          withResolutionLabel(eg, form),
          colons,
        ) + ext
      : null;
  return {
    movie: example('movie_template', MOVIE_PH, MOVIE_EG, '.mkv'),
    episode: example('episode_template', EPISODE_PH, EPISODE_EG, '.mkv'),
    // an empty anime template means anime uses the episode template, so that
    // is what it shows, drawn on an anime sample
    anime: loads
      ? renderTemplate(
          String(form.anime_episode_template || '') ||
            String(form.episode_template || '') ||
            EPISODE_PH,
          withResolutionLabel(ANIME_EG, form),
          colons,
        ) + '.mkv'
      : null,
    youtube: example('youtube_template', YOUTUBE_PH, YOUTUBE_EG, '.mp4'),
  };
}

/** "a/b/c.mkv" as the template field's folders and file */
const crumbs = (path: string | null) => {
  if (!path) return null;
  const parts = path.split('/').filter(Boolean);
  return { folders: parts.slice(0, -1), file: parts[parts.length - 1] };
};

function VideoTemplate({
  id,
  field,
  label,
  placeholder,
  example,
  help,
  more,
}: {
  id: string;
  field: string;
  label: string;
  placeholder: string;
  example: string | null;
  help: ReactNode;
  more?: ReactNode;
}) {
  const f = useField(field);
  return (
    <Row stack label={label} htmlFor={id} help={help} more={more}>
      <TemplateField
        id={id}
        value={f.value}
        onChange={f.onChange}
        placeholder={placeholder}
        preview={crumbs(example)}
      />
      {/* the example as one line too, as before */}
      <code hidden id={`${id.replace('-template', '')}-preview`}>
        {example ?? '…'}
      </code>
    </Row>
  );
}

export function VideoNaming() {
  const { form } = useVideoOrganization();
  const eg = useExamples();
  async function reset() {
    const confirm = shell().showConfirmDialog;
    if (confirm) {
      const ok = await confirm({
        title: 'Put the standard layout back?',
        message:
          'The movie, episode and YouTube templates go back to the Radarr and Sonarr standard. So do when a file finishes (copy), ffprobe, replace and carry subtitles (on), artwork, NFO and downloading subtitles (off), subtitle languages (en), the recycle bin (on, 7 days), SponsorBlock (off), minimum free space (0) and the YouTube follow count (5). Colons, the provider chain, Whisper and the advanced subtitle numbers stay.',
        confirmText: 'Put it back',
        cancelText: 'Keep mine',
      });
      if (!ok) return;
    }
    void videoOrganization.reset();
  }
  return (
    <VoBlock id="organization-video-panel">
      <SectionLabel
        title="Path templates"
        hint="Folders split on /, the last part is the file name"
        action={
          <Btn kind="ghost" small icon="undo" id="vo-reset" onClick={() => void reset()}>
            Reset to defaults
          </Btn>
        }
      />
      <Card>
        <VideoTemplate
          id="vo-movie-template"
          field="movie_template"
          label="Movie path template"
          placeholder={MOVIE_PH}
          example={eg.movie}
          help="Filled in with The Matrix (1999) as the example."
          more={
            <>
              Variables: $title, $titlefirst, $year, $quality (like Bluray-1080p), $resolution,
              $source, $codec, $edition, $audiolangs, $sublangs, $tmdbid, $imdbid.{' '}
              <code>[$audiolangs]</code> gives <code>[JA+EN]</code> and disappears when a file has
              no language tags.
            </>
          }
        />
        <VideoTemplate
          id="vo-episode-template"
          field="episode_template"
          label="Episode path template"
          placeholder={EPISODE_PH}
          example={eg.episode}
          help="Filled in with Dexter: Resurrection, its first episode, as the example."
          more="Variables: $series, $season (01), $seasonraw (1), $episode (01), $episodetitle, $year, $quality, $resolution, $source, $codec, $audiolangs, $sublangs, $tmdbid, $imdbid, $tvdbid (the show's ids), $absolute (001, the episode's number counted across every season, for anime)."
        />
        <VideoTemplate
          id="vo-anime-episode-template"
          field="anime_episode_template"
          label="Anime episode path template"
          placeholder={ANIME_PH}
          example={eg.anime}
          help="Used for anime shows (set by hand, or in a library marked Anime) instead of the episode template. Leave it empty and anime is named like any other show."
          more="Same variables as episodes. Add $absolute for the episode's number counted across every season (026 for S02E01 when season 1 has 25), the way anime releases are numbered, but keep S$seasonE$episode in it too: that's what your media server matches on."
        />
        <Row
          label="Colons in titles"
          htmlFor="vo-colon-replacement"
          help="File systems don't allow a colon, so it is replaced in movie and episode names. Mass Rename brings files you have in line."
        >
          <Select
            id="vo-colon-replacement"
            value={String(form.colon_replacement ?? '')}
            onChange={(event) => save('colon_replacement', event.target.value)}
            options={[
              { value: 'delete', label: 'Delete (Dexter Resurrection)' },
              { value: 'smart', label: 'Smart (Dexter - Resurrection, 12:30 becomes 12-30)' },
              { value: 'space_dash_space', label: 'Space dash space (Dexter - Resurrection)' },
              { value: 'dash', label: 'Dash (Dexter- Resurrection)' },
            ]}
          />
        </Row>
        <VideoTemplate
          id="vo-youtube-template"
          field="youtube_template"
          label="YouTube path template"
          placeholder={YOUTUBE_PH}
          example={eg.youtube}
          help="Followed YouTube channels are organized as a TV show."
          more={
            <>
              Variables: $channel, $year, $sxe (s2024e0315, so Plex and Jellyfin index episodes
              without an online agent), $date (2024-03-15), $month (03), $day (15), $title,
              $videoid. Plex tip: set the YouTube library&apos;s agent to{' '}
              <strong>Personal Media Shows</strong>; episode titles then come straight from the file
              name, and the channel folder gets its poster and fanart on its own.
            </>
          }
        />
      </Card>
      <ResolutionLabels />
    </VoBlock>
  );
}

/** #2466: what $resolution says, per resolution, with the movie template's
 *  result for each one as you type */
function ResolutionLabels() {
  const { form, loads } = useVideoOrganization();
  const colons = String(form.colon_replacement || 'delete');
  const tmpl = String(form.movie_template || '') || MOVIE_PH;
  const usesIt = /\$\{?resolution\b/.test(tmpl);
  return (
    <>
      <SectionLabel
        title="Resolution labels"
        hint="What $resolution says in your templates. Leave one empty to keep it as is"
      />
      <Card>
        {RESOLUTION_KEYS.map((key) => (
          <ResolutionLabel
            key={key}
            res={key}
            preview={
              loads && usesIt
                ? renderTemplate(
                    tmpl,
                    withResolutionLabel({ ...MOVIE_EG, resolution: key }, form),
                    colons,
                  )
                    .split('/')
                    .pop() + '.mkv'
                : null
            }
          />
        ))}
        {usesIt ? null : (
          <Note info>
            Your movie template doesn&apos;t use $resolution, so these change nothing there yet. Add
            it like <code>$title ($year) [$resolution]</code>. Mass Rename brings files you have in
            line.
          </Note>
        )}
      </Card>
    </>
  );
}

function ResolutionLabel({ res, preview }: { res: string; preview: string | null }) {
  const f = useField(resLabelField(res));
  return (
    <Row
      label={res === '480p' ? 'SD (480p, 576p)' : res}
      htmlFor={`vo-res-label-${res}`}
      help={preview ? `Example: ${preview}` : undefined}
    >
      <TextField
        id={`vo-res-label-${res}`}
        placeholder={res}
        value={f.value}
        onChange={(event) => f.onChange(event.target.value)}
      />
    </Row>
  );
}

/** what the last torrent import did, from GET /api/video/organization/hardlinks */
export interface HardlinkLast {
  ok?: boolean;
  message?: string;
  download_dir?: string;
  library_dir?: string;
}

/** one real link test, from POST /api/video/organization/hardlinks/check */
export interface HardlinkCheck {
  ok?: boolean;
  message?: string;
  download_dir?: string;
  library_dir?: string;
}

const HARDLINKS_URL = '/api/video/organization/hardlinks';

/**
 * Whether hardlinks really work (#2763): the last torrent import's outcome
 * (a copy because the folders are on two mounts is said here, not only in a
 * log line), and a Check hardlinks button that makes a real link between
 * the download and library folders.
 */
export function HardlinkStatus({ on }: { on: boolean }) {
  // asked once the video settings loaded, so the tab still loads on demand
  const { status } = useVideoOrganization();
  const loaded = status === 'loaded';
  const [last, setLast] = useState<HardlinkLast | null>(null);
  const [folder, setFolder] = useState('');
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<{ tone: Tone; text: string; results: HardlinkCheck[] }>({
    tone: 'idle',
    text: '',
    results: [],
  });
  useEffect(() => {
    if (!loaded) return;
    let live = true;
    fetch(HARDLINKS_URL, { headers: { Accept: 'application/json' } })
      .then((r) => (r.ok ? r.json() : null))
      .then((data: { last?: HardlinkLast | null } | null) => {
        if (live) setLast(data?.last ?? null);
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [loaded]);
  const check = async () => {
    setBusy(true);
    try {
      const r = await fetch(`${HARDLINKS_URL}/check`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify(folder.trim() ? { download_dir: folder.trim() } : {}),
      });
      const data = (await r.json().catch(() => ({}))) as {
        success?: boolean;
        ok?: boolean;
        error?: string;
        results?: HardlinkCheck[];
      };
      if (!data.success) {
        setSaid({ tone: 'bad', text: data.error || 'The check failed.', results: [] });
      } else {
        setSaid({
          tone: data.ok ? 'ok' : 'bad',
          text: data.ok ? 'Hardlinks work' : "Hardlinks aren't possible",
          results: data.results || [],
        });
      }
    } catch {
      setSaid({ tone: 'bad', text: 'The check failed.', results: [] });
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      {on && last && !last.ok && last.message ? (
        <Note>
          <span id="vo-hardlinks-last">{last.message}</span>
        </Note>
      ) : null}
      {on && last?.ok ? (
        <Note info>
          <span id="vo-hardlinks-last">
            The last torrent went in as a hardlink: the torrent folder and the library show the same
            file under two names, and it takes the disk once, not twice.
          </span>
        </Note>
      ) : null}
      <Row
        sub
        off={!on}
        label="Check hardlinks"
        htmlFor="vo-hardlinks-folder"
        help="Makes a real hardlink from the download folder into each library folder and says if it worked. Leave the folder empty to use the one your last torrent came from."
      >
        <TextField
          id="vo-hardlinks-folder"
          placeholder="/downloads/complete"
          value={folder}
          onChange={(event) => setFolder(event.target.value)}
        />
        <TestAction
          label="Check hardlinks"
          buttonId="vo-hardlinks-check"
          statusId="vo-hardlinks-said"
          tone={said.tone}
          said={said.text}
          busy={busy}
          onTest={() => void check()}
        />
      </Row>
      {said.results.map((res, i) => (
        <Note key={i} info={!!res.ok}>
          <span className="vo-hardlinks-result">{res.message}</span>
        </Note>
      ))}
    </>
  );
}

export function VideoImport() {
  const { form } = useVideoOrganization();
  const recyclePath = useField('recycle_path');
  const recycle = !!form.recycle_deletes;
  return (
    <VoBlock>
      <SectionLabel title="When a file finishes" />
      <Card>
        <Row
          label="When a file finishes"
          htmlFor="vo-transfer-mode"
          help="How a finished download goes from the download folder into your library."
        >
          <Segmented
            id="vo-transfer-mode"
            label="When a file finishes"
            value={String(form.transfer_mode || 'copy')}
            options={[
              { value: 'copy', label: 'Copy in, then remove the source' },
              { value: 'move', label: 'Move into the library' },
            ]}
            onChange={(value) => save('transfer_mode', value)}
          />
        </Row>
        <Check
          id="vo-hardlinks"
          field="torrent_hardlinks"
          label="Hardlink torrents instead of copying"
          help="A torrent keeps seeding the same file your library plays, so it doesn't take the disk twice. Needs the download and library folders on one mount; a copy is made when they aren't."
        />
        <HardlinkStatus on={!!form.torrent_hardlinks} />
        <Check
          id="vo-verify"
          field="verify_with_ffprobe"
          label="Verify with ffprobe"
          help="Tag by the file's real resolution and reject corrupt or sample files. Needs ffmpeg; uses the release name without it."
        />
        <Check
          id="vo-replace"
          field="replace_existing"
          label="Replace an existing copy when the new one is better"
          help="Deletes the old file when an upgrade lands."
        />
      </Card>

      <SectionLabel title="Deleting" />
      <Card>
        <Check
          id="vo-recycle"
          field="recycle_deletes"
          label="Recycle deleted files instead of erasing them"
          help="Replaced copies, cleaned-up YouTube episodes and dismissed imports go to a recycle folder instead of being deleted."
          more={
            <>
              A hidden <code>.ss_recycle</code> folder inside the library (Plex, Jellyfin and
              Navidrome are told to skip it): a safety net if something is replaced by mistake.
              Copies are kept for torrents.
            </>
          }
        />
        <Row
          sub
          field
          off={!recycle}
          label="Keep recycled files for"
          htmlFor="vo-recycle-days"
          help="Older recycled files are removed for good, as new files are recycled."
        >
          <Num
            id="vo-recycle-days"
            field="recycle_keep_days"
            min="1"
            max="365"
            placeholder="7"
            unit="days"
          />
        </Row>
        <Row
          sub
          wide
          off={!recycle}
          label="Recycle folder"
          htmlFor="vo-recycle-path"
          help="Optional. One folder for everything; keep it on the same drive as your libraries so moves are instant, and outside any folder your media server scans. Empty uses a hidden .ss_recycle folder per library."
        >
          <TextField
            full
            mono
            id="vo-recycle-path"
            placeholder="empty: .ss_recycle inside each library"
            value={recyclePath.value}
            onChange={(event) => recyclePath.onChange(event.target.value)}
          />
        </Row>
      </Card>
    </VoBlock>
  );
}

export function VideoTags() {
  return (
    <VoBlock>
      <Card>
        <Check
          id="vo-subs"
          field="carry_subtitles"
          label="Carry matching subtitles"
          help="Sibling .srt and .ass files come along with the video, renamed to match."
        />
        <Check
          id="vo-artwork"
          field="save_artwork"
          label="Save artwork into the folder"
          help="poster.jpg, fanart.jpg and clearlogo.png (and season posters for shows) next to the movie or in the show folder."
          more="Off by default: Plex and Jellyfin usually fetch their own once the folder is named cleanly. Turn it on to pin specific art, or for offline and local-assets setups."
        />
        <Check
          id="vo-nfo"
          field="write_nfo"
          label="Write NFO metadata files"
          help="Kodi and Jellyfin style movie.nfo and tvshow.nfo (title, plot, rating, genres, cast, ids), so the library is fully portable."
          more="Off by default. Plex ignores them; Jellyfin, Kodi and Emby use them."
        />
      </Card>
    </VoBlock>
  );
}

// ── Quality > YouTube and Downloads > Behaviour, Video ──

export function YoutubeFileOptions() {
  const { form } = useVideoOrganization();
  // Quality > YouTube: the video settings load with the pill, from either side
  useEffect(() => void videoOrganization.load(), []);
  return (
    <VoBlock>
      <SectionLabel title="What a YouTube file contains" />
      <Card>
        <Row
          label="YouTube: SponsorBlock"
          htmlFor="vo-sponsorblock"
          help="Uses the community SponsorBlock database at download time."
          more={
            <>
              <strong>Mark</strong> adds chapters you can skip (sponsor, self-promo, intro, outro);{' '}
              <strong>Cut</strong> removes sponsor, self-promo and interaction segments from the
              file.
            </>
          }
        >
          <Segmented
            id="vo-sponsorblock"
            label="YouTube: SponsorBlock"
            value={String(form.youtube_sponsorblock || 'off')}
            options={[
              { value: 'off', label: 'Off' },
              { value: 'mark', label: 'Mark as chapters' },
              { value: 'remove', label: 'Cut them out' },
            ]}
            onChange={(value) => save('youtube_sponsorblock', value)}
          />
        </Row>
        <Check
          id="vo-yt-subs"
          field="youtube_embed_subs"
          label="YouTube: embed subtitles"
          help="YouTube's subtitles in your subtitle languages (Library, Subtitles) go into the file, so Plex and Jellyfin offer them without sidecar files."
        />
      </Card>
    </VoBlock>
  );
}

export function YoutubeFollowCount() {
  // Behaviour on the music side: the video settings were never shown there
  useEffect(() => void videoOrganization.load(), []);
  return (
    <VoBlock>
      <Card title="YouTube" hint="Followed channels. Saves when the field is left.">
        <Row
          field
          label="Videos to grab when you follow a channel"
          htmlFor="vo-yt-follow-count"
          help="Following a channel grabs its most recent ones, then watches for anything new. 0 grabs only new uploads."
          more="It is also the rolling keep the last few current net the channel scan uses. It never pulls the whole back catalogue."
        >
          <Num
            id="vo-yt-follow-count"
            field="youtube_follow_count"
            min="0"
            max="100"
            placeholder="5"
            unit="videos"
          />
        </Row>
      </Card>
    </VoBlock>
  );
}

// ── Subtitles ──

/** the subtitle provider chain, on the shared order list; Whisper stays
 *  pinned last while it is on, downloaded and has its engine */
function SubtitleChain() {
  const { order, whisper, loads } = useVideoOrganization();
  const whisperOn = !!(
    whisper &&
    whisper.enabled &&
    (whisper.installed?.length || whisper.downloaded) &&
    whisper.engine
  );
  const name = (id: string) => subchainMeta(id).name;
  const mark = (id: string) => (
    <Mark icon={id === 'embedded' ? 'box' : id === 'whisper' ? 'wave' : 'news'} size="sm" />
  );
  const pool = SUBCHAIN_NETWORK_IDS.filter((id) => !order.includes(id));
  // nothing is drawn until the settings load, as before
  return (
    <div id="subchain-widget">
      {loads ? (
        <OrderList
          label="Subtitle providers, tried from the top"
          items={order.map((id) => ({ id, name: name(id), mark: mark(id) }))}
          role={(_id, index) => (index === 0 ? 'Tried first' : `Fallback ${index}`)}
          dropText={(_id, index) =>
            index === 0 ? 'Drop here: tried first' : `Drop here: fallback ${index}`
          }
          afterText={(next) => `${name(next[0] ?? '')} is tried first.`}
          onChange={(next) => videoOrganization.setOrder(next)}
          pool={pool.map((id) => ({
            id,
            name: name(id),
            mark: mark(id),
            line: id === 'embedded' ? 'Needs no key' : 'Needs its API key (Connections)',
          }))}
          poolHead={
            <>
              {/* right under the order: it is tried after every one of them */}
              {whisperOn ? (
                <div className={s.pinned} data-pinned="whisper">
                  {mark('whisper')}
                  <span>
                    <b>{name('whisper')}</b>
                    <StatusWords tone="ok">
                      Last resort, after the wait, on its own queue
                    </StatusWords>
                  </span>
                </div>
              ) : null}
              <SectionLabel title="Not used" hint="Add one to try it after the others" />
            </>
          }
          poolEmpty="Every provider is in the chain."
          keepText="Keep at least one provider: subtitles need somewhere to come from"
          removeLabel="Stop using"
          menuBodyClass="stg-menu-open"
        />
      ) : null}
    </div>
  );
}

/** AI subtitles: this server's hardware, the models (several can be
 *  installed), the quick test, the switch, and the queue */
function Whisper() {
  const { whisper: st, form, whisperError, status, ai } = useVideoOrganization();
  const busy = status === 'loading' || status === 'failed';
  const picked = String(form.whisper_model || '');
  const dl = st?.download || {};
  const downloading = dl.state === 'downloading';
  const installed = st?.installed ?? (st?.downloaded && st?.model ? [st.model] : []);
  const pickedReady = installed.includes(picked);
  const usable = installed.length > 0 && !!st?.engine;
  const meta = st?.models?.[picked];
  const pct =
    downloading && (dl.total_bytes || 0) > 0
      ? Math.round(((dl.downloaded_bytes || 0) / (dl.total_bytes || 1)) * 100)
      : 0;
  const testing = ai?.bench?.running || null;

  let button = 'Install model';
  let buttonOff = false;
  if (st) {
    if (downloading) {
      button = `Installing ${dl.model || picked}… ${pct}%`;
      buttonOff = true;
    } else if (pickedReady) {
      button = `${picked} installed`;
      buttonOff = true;
    } else
      button = `Install ${picked}${meta?.size_bytes ? ` (${whisperBytes(meta.size_bytes)})` : ''}`;
  }

  let statusText = '';
  if (st) {
    const bits: string[] = [];
    if (installed.length)
      bits.push(
        `Installed: ${installed
          .map((n) => {
            const m = st.models?.[n];
            return `${n} (${whisperBytes(m?.disk_bytes || m?.size_bytes)})`;
          })
          .join(', ')}.`,
      );
    else bits.push('No model installed yet.');
    const speed = meta?.bench?.speed;
    if (pickedReady && speed)
      bits.push(
        `Quick test: ${speed}x real time on the ${meta?.bench?.device === 'cuda' ? 'graphics card' : 'CPU'}, ${episodeMinutes(speed)}.`,
      );
    if (!st.engine)
      bits.push(
        `The transcription engine is missing on the server: ${st.engine_hint || 'install faster-whisper'}.`,
      );
    statusText = bits.join(' ');
  }
  const order = WHISPER_ORDER.filter((n) => !st?.models || st.models[n]);
  const option = (value: string) => {
    const m = st?.models?.[value];
    const tags = [
      installed.includes(value) ? 'installed' : '',
      st?.recommended === value ? 'suggested here' : '',
    ].filter(Boolean);
    return {
      value,
      label: m ? `${m.label}: ${m.blurb}${tags.length ? ` (${tags.join(', ')})` : ''}` : value,
    };
  };
  const hw = st?.hardware;
  const pack = st?.gpu_pack;
  const jobs = ai?.jobs ?? [];
  const running = jobs.find((j) => j.state === 'running');
  const waiting = jobs.filter((j) => j.state !== 'running').length;

  return (
    <>
      <Row
        wide
        label="AI subtitles"
        htmlFor="vo-whisper-model"
        help="When no provider has subtitles, this server listens to the video's own audio and writes them. No key, no quota, nothing leaves the server."
        more="The files are named Movie.ai.en.srt so Plex, Jellyfin, Emby and Kodi still read them as English, and SoulSync replaces them with the first real subtitle that turns up. Bigger models are slower and better. Several can be installed; the one picked here is used."
      >
        <div className={s.fieldNote} id="vo-ai-hardware">
          {hw?.summary
            ? `This server: ${hw.summary}.${st?.recommended ? ` Suggested model: ${st.recommended}.` : ''}${hw.cuda_problem && hw.gpu ? ` The graphics card can't be used: ${hw.cuda_problem}.` : ''}`
            : ''}
        </div>
        <div className={s.whisperLine}>
          <Select
            id="vo-whisper-model"
            aria-label="AI subtitle model"
            value={picked}
            onChange={(event) => videoOrganization.pickModel(event.target.value)}
            options={order.map(option)}
          />
          <Btn
            small
            icon={pickedReady ? 'check' : 'dl'}
            id="vo-whisper-dl"
            disabled={busy || buttonOff}
            onClick={() => void videoOrganization.download()}
          >
            {button}
          </Btn>
          {downloading ? (
            <Btn
              small
              kind="ghost"
              icon="x"
              id="vo-whisper-cancel"
              onClick={() => void videoOrganization.cancelDownload()}
            >
              Cancel
            </Btn>
          ) : null}
          {pickedReady && !downloading ? (
            <>
              <Btn
                small
                kind="ghost"
                icon="refresh"
                id="vo-ai-bench"
                busy={testing === picked}
                disabled={busy || !!testing || !st?.engine}
                onClick={() => void videoOrganization.bench(picked)}
              >
                {testing === picked ? 'Testing…' : 'Quick test'}
              </Btn>
              <Btn
                small
                kind="ghost"
                icon="x"
                id="vo-ai-remove"
                disabled={busy}
                onClick={() => void videoOrganization.removeModel(picked)}
              >
                Remove
              </Btn>
            </>
          ) : null}
        </div>
        <div className={s.progress} id="vo-whisper-progress" hidden={!downloading}>
          <div
            className={s.progressBar}
            id="vo-whisper-progress-bar"
            style={st ? { width: `${downloading ? Math.min(100, pct) : 0}%` } : undefined}
          />
        </div>
        <div className={s.fieldNote} id="vo-whisper-status">
          {statusText}
        </div>
        <div className={s.lineError} id="vo-whisper-error" hidden={!whisperError} role="alert">
          {whisperError}
        </div>
      </Row>
      <Row
        sub
        label="Make subtitles with AI when none can be found"
        htmlFor="vo-whisper-enabled"
        off={!!st && !usable}
        help={
          st && !usable
            ? 'Install a model first (and the transcription engine on the server).'
            : 'For a wanted language that no provider has, after the wait below. You can always make them by hand in the player or on a title.'
        }
      >
        <Switch
          id="vo-whisper-enabled"
          checked={!!form.whisper_enabled}
          // off until a model is installed and the engine is there; never
          // switched off here, so a later save keeps what was asked for
          disabled={busy || (!!st && !usable)}
          onChange={(event) => void videoOrganization.toggleWhisper(event.target.checked)}
        />
      </Row>
      <Row
        sub
        field
        label="Wait for real subtitles first"
        htmlFor="vo-ai-wait"
        help="Hours a new title waits for a real subtitle before AI makes one."
      >
        <Num id="vo-ai-wait" field="ai_subs_wait_hours" min="0" max="720" unit="hours" />
      </Row>
      <Check
        sub
        id="vo-ai-pause"
        field="ai_subs_pause_while_watching"
        label="Wait while someone is watching"
        help="Background AI work pauses so playback keeps the CPU. Subtitles someone asked for keep going, and a graphics card never waits."
      />
      <Row
        sub
        label="Run it on"
        htmlFor="vo-ai-device"
        help={
          hw?.cuda
            ? `${hw.gpu || 'An NVIDIA card'} found.`
            : pack?.offer
              ? `${hw?.gpu || 'An NVIDIA card'} is visible, but the libraries to use it aren't installed, so the CPU does the work.`
              : 'No usable NVIDIA card found.'
        }
        more="An NVIDIA graphics card makes AI subtitles and Whisper lyrics many times faster than the CPU. It needs NVIDIA's CUDA libraries, which the standard image leaves out because they are about 2 GB. When a card is visible without them, Add GPU support downloads them once, next to the models. Any other card, or none, uses the CPU."
      >
        <Select
          id="vo-ai-device"
          aria-label="Where AI subtitles run"
          value={String(form.whisper_device || 'auto')}
          onChange={(event) => save('whisper_device', event.target.value)}
          options={[
            { value: 'auto', label: 'The graphics card when there is one' },
            { value: 'cpu', label: 'The CPU only' },
            { value: 'cuda', label: 'The NVIDIA graphics card' },
          ]}
        />
        <GpuPack pack={pack} />
      </Row>
      <div className={s.fieldNote} id="vo-ai-queue" hidden={!jobs.length}>
        {running
          ? `Making ${running.language} subtitles now: ${Math.round((running.progress || 0) * 100)}%${running.eta_seconds ? `, ${etaWords(running.eta_seconds)}` : ''}.`
          : ai?.watching
            ? 'Waiting while someone watches.'
            : ''}
        {waiting ? ` ${waiting} waiting.` : ''}{' '}
        {running ? (
          <Btn
            small
            kind="ghost"
            icon="x"
            id="vo-ai-cancel"
            onClick={() => void videoOrganization.cancelAiJob(running.id)}
          >
            Stop
          </Btn>
        ) : null}
      </div>
    </>
  );
}

export function VideoSubtitles() {
  const { form, loads, langsError, job } = useVideoOrganization();
  const langs = useField('subtitle_langs');
  // the ignore switches only mean something while embedded subs count
  const ignoresOff = loads > 0 && !form.subtitle_use_embedded;
  return (
    <VoBlock>
      <SectionLabel title="Which subtitles" />
      <Card>
        <Check
          id="vo-subs-dl"
          field="download_subtitles"
          label="Download subtitles"
          help="External .srt files next to the video, from the providers below, only for what's missing."
          more="On by default for new imports. Free tiers are limited (about 20 downloads a day each), so anything missed is tried again later."
        />
        <Row
          field
          label="Subtitle languages"
          htmlFor="vo-sub-langs"
          help="Language codes in order, like en,es. Each is 2 or 3 letters, separated by commas, spaces or semicolons."
          more="One .srt per language is written as <video>.<lang>.srt."
        >
          <TextField
            id="vo-sub-langs"
            placeholder="en"
            invalid={!!langsError}
            value={langs.value}
            onChange={(event) => langs.onChange(event.target.value)}
          />
          <div className={s.lineError} id="vo-sub-langs-error" hidden={!langsError} role="alert">
            {langsError}
          </div>
        </Row>
        <Row
          label="Hearing-impaired preference"
          htmlFor="vo-sub-hi-forced"
          help="A tiebreak only, never a filter: when two subtitles score the same, the hearing-impaired one (sound cues, speaker names) wins."
        >
          <Segmented
            id="vo-sub-hi-forced"
            label="Hearing-impaired preference"
            value={String(form.subtitle_hi_forced || 'off')}
            options={[
              { value: 'off', label: 'Off, best match wins' },
              { value: 'prefer_hi', label: 'Prefer hearing-impaired' },
            ]}
            onChange={(value) => save('subtitle_hi_forced', value)}
          />
        </Row>
        <Check
          id="vo-sub-forced"
          field="subtitle_forced"
          label="Also grab forced subtitles"
          help="A forced track (the lines for scenes in another language) per language, as <video>.<lang>.forced.srt."
          more="For when you watch without full subtitles. Many titles have none, so these often stay missing."
        />
      </Card>

      <SectionLabel
        title="Already have it when"
        hint="What the video already has: a sidecar next to it, and its own embedded tracks"
      />
      <Card>
        <Check
          id="vo-sub-use-embedded"
          field="subtitle_use_embedded"
          label="Count embedded subtitles"
          help="A sidecar (.en.srt, .eng.srt, .English.sdh.srt, or an unlabeled .srt whose language is detected) always counts."
        />
        <Check
          sub
          id="vo-sub-ignore-pgs"
          field="subtitle_ignore_pgs"
          label="…except PGS (Blu-ray image subs)"
          disabled={ignoresOff}
        />
        <Check
          sub
          id="vo-sub-ignore-vobsub"
          field="subtitle_ignore_vobsub"
          label="…except VobSub (DVD image subs)"
          disabled={ignoresOff}
        />
        <Check
          sub
          id="vo-sub-ignore-ass"
          field="subtitle_ignore_ass"
          label="…except ASS/SSA (styled subs)"
          disabled={ignoresOff}
          help="Ignore image subs if your players can't show them (or transcode for them) and you'd rather have a text .srt."
        />
      </Card>

      <SectionLabel
        title="Providers"
        hint="Tried from the top until one has subtitles. API keys are on Connections"
      />
      <Card>
        <div className={s.cardPad}>
          <SubtitleChain />
        </div>
        <Whisper />
        <Check
          id="vo-sub-autosync"
          field="subtitle_autosync"
          label="Auto-sync subtitles to audio"
          help="After a download, the timing is shifted to match the video's own audio (ffsubsync, offline). A failed sync keeps the original."
          more="Needs the ffsubsync Python package on the server."
        />
        <More
          label="More options"
          count={5}
          names="match score, daily quota, upgrade threshold, retry timing"
        >
          <Row
            field
            label="Minimum match score"
            htmlFor="vo-sub-min-score"
            help="A candidate scoring below this is a miss and never downloads."
          >
            <Num id="vo-sub-min-score" field="subtitle_min_score" min="0" max="200" />
          </Row>
          <Row
            field
            label="Daily quota per provider"
            htmlFor="vo-sub-daily-quota"
            help="The most subtitle downloads per provider per day (UTC)."
          >
            <Num id="vo-sub-daily-quota" field="subtitle_daily_quota" min="1" max="1000" />
          </Row>
          <Row
            field
            label="Upgrade threshold"
            htmlFor="vo-sub-upgrade-delta"
            help="A new candidate must beat the current subtitle by this much to replace it."
          >
            <Num id="vo-sub-upgrade-delta" field="subtitle_upgrade_min_delta" min="0" max="200" />
          </Row>
          <Row
            field
            label="Retry every"
            htmlFor="vo-sub-worker-interval"
            help="How often the wanted loop tries misses again."
          >
            <Num
              id="vo-sub-worker-interval"
              field="subtitle_worker_interval_min"
              min="5"
              max="1440"
              unit="minutes"
            />
          </Row>
          <Row
            field
            label="Retries per cycle"
            htmlFor="vo-sub-worker-batch"
            help="The most wanted rows tried in one worker cycle."
          >
            <Num id="vo-sub-worker-batch" field="subtitle_worker_batch" min="1" max="200" />
          </Row>
        </More>
      </Card>

      <SectionLabel title="Videos already in your library" />
      <Card>
        <Row
          label="Missing Subtitles job"
          help={<span id="vo-sub-job-status">{jobLine(job) || 'On the Tools page'}</span>}
          more="New imports are covered on their own. The Missing Subtitles job on the Tools page checks everything you already have on a schedule and queues what's missing; turn on its Dry Run to review findings first."
        >
          <Btn
            small
            id="vo-sub-open-job"
            onClick={() =>
              // Tools opens the job's card and lights it up from ?job=
              document.dispatchEvent(
                new CustomEvent('soulsync:video-navigate', {
                  detail: { page: 'video-tools', job: MISSING_SUBS_JOB },
                }),
              )
            }
          >
            Open on Tools
          </Btn>
        </Row>
      </Card>
    </VoBlock>
  );
}

/** the GPU pack (#2442): the NVIDIA libraries Whisper needs on a graphics
 *  card. the plain image leaves them out (about 2 GB), so a visible card
 *  can't be used until they're downloaded, once, beside the models */
function GpuPack({ pack }: { pack: WhisperStatus['gpu_pack'] }) {
  if (!pack || (!pack.offer && !pack.installed)) return null;
  async function remove() {
    const confirm = shell().showConfirmDialog;
    if (confirm) {
      const ok = await confirm({
        title: 'Remove GPU support?',
        message:
          'The NVIDIA libraries are deleted and AI subtitles and Whisper lyrics go back to the CPU after the next restart. You can add them again any time.',
        confirmText: 'Remove',
        cancelText: 'Keep it',
      });
      if (!ok) return;
    }
    void videoOrganization.removeGpuPack();
  }
  if (pack.installed) {
    return (
      <div className={s.fieldNote} id="vo-gpu-pack">
        {pack.working
          ? 'GPU support is installed and working.'
          : "GPU support is installed, but the card still can't be used. Restart the server, and check the container can see the card."}{' '}
        <Btn small kind="ghost" icon="x" id="vo-gpu-pack-remove" onClick={() => void remove()}>
          Remove
        </Btn>
      </div>
    );
  }
  if (pack.state === 'installing') {
    return (
      <div className={s.fieldNote} id="vo-gpu-pack">
        Downloading GPU support (about 2 GB). This takes a few minutes; it keeps going if you leave
        the page.
      </div>
    );
  }
  return (
    <div className={s.fieldNote} id="vo-gpu-pack">
      {pack.state === 'failed' && pack.error ? `Adding GPU support failed: ${pack.error}. ` : ''}
      <Btn
        small
        icon="dl"
        id="vo-gpu-pack-add"
        onClick={() => void videoOrganization.installGpuPack()}
      >
        {pack.state === 'failed' ? 'Try again' : 'Add GPU support (about 2 GB)'}
      </Btn>{' '}
      Downloads the NVIDIA libraries once, next to the models. They survive updates, and no
      container change is needed.
    </div>
  );
}
