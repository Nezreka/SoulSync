/**
 * The Library tab (settings-bic DESIGN.md 3.1, 3.3, mockup 03): Folders,
 * Naming, Tags and artwork, Import and files, and Subtitles (the video side's
 * own), one pill each. Each pill says what it is for, for the kind it shows
 * (about.ts), and has a Music / Audiobooks / Podcasts / Video switch (only the kinds it has
 * settings for), opening on the side the page is on. The switch is in the
 * address (`kind`), one per pill.
 *
 * Every pill and every kind stays mounted while another is shown, as on the
 * other rebuilt tabs: an edit that has not saved yet survives a switch, and
 * the search and the key guard find every field. Nothing of one kind shows
 * under another.
 */

import { type ComponentType, useEffect, useSyncExternalStore } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';
import { sidesOffNow, startKind } from '@/platform/sides-off';

import type { SettingsTabProps } from '../../host';
import type { SettingsStore } from '../../settings-store';

import { KindSwitch } from '../../kinds';
import { type SettingsSide, nav, useNav } from '../../nav';
import { Hero, KindBar, KindSay } from '../../ui';
import s from '../../ui/settings.module.css';
import { aboutOf } from '../about';
import { ViewPanel } from '../downloads/downloads-page';
import {
  GamesEmulationAndBios,
  GamesLibraryArtwork,
  GamesLibraryFolders,
  GamesLibraryImport,
  GamesLibraryNaming,
} from '../games-settings';
import {
  AudiobookFolders,
  AudiobookImport,
  AudiobookNaming,
  AudiobookTags,
} from '../library-audiobooks';
import { type Media, MEDIA_LABEL } from '../library-card';
import { MusicFolders, PodcastFolders } from '../library-folders';
import { MusicNaming, PodcastImport, PodcastNaming } from '../library-organization';
import { MusicImport, MusicTags } from '../library-processing';
import { VideoFolders } from '../library-video-folders';
import { VideoImport, VideoNaming, VideoSubtitles, VideoTags } from '../library-video-organization';
import { VideoTitlesCard } from '../library-video-prefs';

const TAB = 'library';

type Part = ComponentType<{ store: SettingsStore; open?: boolean }>;

/** what each pill shows for each kind: its cards and how they save */
const PAGES: Record<string, Partial<Record<Media, { body: Part; say: string }>>> = {
  folders: {
    music: {
      body: MusicFolders,
      get say() {
        return i18nT('settings.library.page.saySavesAsYouTypeChecked', {
          defaultValue: 'Saves as you type. Each folder is checked as you go.',
        });
      },
    },
    audiobooks: {
      body: AudiobookFolders,
      get say() {
        return i18nT('settings.library.page.saySavesAsYouType', {
          defaultValue: 'Saves as you type.',
        });
      },
    },
    podcasts: {
      body: PodcastFolders,
      get say() {
        return i18nT('settings.library.page.saySavesAsYouType', {
          defaultValue: 'Saves as you type.',
        });
      },
    },
    video: {
      body: VideoFoldersBody,
      get say() {
        return i18nT('settings.library.page.sayFolderLeavesLibraries', {
          defaultValue:
            'A folder saves when you leave it. More libraries save with their own Save.',
        });
      },
    },
    games: {
      body: ({ store, open }) => <GamesLibraryFolders store={store} open={open} />,
      get say() {
        return i18nT('settings.library.page.sayFolderLeavesChecked', {
          defaultValue: 'A folder saves when you leave it. Each folder is checked as you go.',
        });
      },
    },
  },
  naming: {
    music: {
      body: MusicNaming,
      get say() {
        return i18nT('settings.library.page.saySavesWithPage', {
          defaultValue: 'Saves with the page.',
        });
      },
    },
    audiobooks: {
      body: AudiobookNaming,
      get say() {
        return i18nT('settings.library.page.saySavesWithPage', {
          defaultValue: 'Saves with the page.',
        });
      },
    },
    podcasts: {
      body: PodcastNaming,
      get say() {
        return i18nT('settings.library.page.saySavesWithPage', {
          defaultValue: 'Saves with the page.',
        });
      },
    },
    video: {
      // which title the library shows sits with the names (#2407)
      body: () => (
        <>
          <VideoTitlesCard />
          <VideoNaming />
        </>
      ),
      get say() {
        return i18nT('settings.library.page.sayTemplateLeaves', {
          defaultValue: 'A template saves when you leave it; a pick saves at once.',
        });
      },
    },
    games: {
      body: ({ open }) => <GamesLibraryNaming open={open} />,
      get say() {
        return i18nT('settings.library.page.sayTemplateLeaves', {
          defaultValue: 'A template saves when you leave it; a pick saves at once.',
        });
      },
    },
  },
  tags: {
    music: {
      body: MusicTags,
      get say() {
        return i18nT('settings.library.page.saySavesWithPage', {
          defaultValue: 'Saves with the page.',
        });
      },
    },
    audiobooks: {
      body: AudiobookTags,
      get say() {
        return i18nT('settings.library.page.saySavesWithPage', {
          defaultValue: 'Saves with the page.',
        });
      },
    },
    video: {
      body: () => <VideoTags />,
      get say() {
        return i18nT('settings.library.page.saySavesAtOnce', { defaultValue: 'Saves at once.' });
      },
    },
    games: {
      body: ({ open }) => <GamesLibraryArtwork open={open} />,
      get say() {
        return i18nT('settings.library.page.sayTagsGames', {
          defaultValue: 'IGDB metadata + ScreenScraper / Libretro / IGDB artwork waterfall.',
        });
      },
    },
  },
  import: {
    music: {
      body: MusicImport,
      get say() {
        return i18nT('settings.library.page.saySavesWithPage', {
          defaultValue: 'Saves with the page.',
        });
      },
    },
    audiobooks: {
      body: AudiobookImport,
      get say() {
        return i18nT('settings.library.page.saySavesWithPage', {
          defaultValue: 'Saves with the page.',
        });
      },
    },
    podcasts: {
      body: PodcastImport,
      get say() {
        return i18nT('settings.library.page.saySavesWithPage', {
          defaultValue: 'Saves with the page.',
        });
      },
    },
    video: {
      body: () => <VideoImport />,
      get say() {
        return i18nT('settings.library.page.sayImportVideo', {
          defaultValue: 'A switch saves at once; a field when you leave it.',
        });
      },
    },
    games: {
      body: ({ open }) => <GamesLibraryImport open={open} />,
      get say() {
        return i18nT('settings.library.page.sayImportGames', {
          defaultValue: 'Strict DAT hash verification on every ROM import.',
        });
      },
    },
  },
};

function VideoFoldersBody({ store }: { store: SettingsStore }) {
  const settings = useSyncExternalStore(store.subscribe, () => store.getState().settings);
  const loads = useSyncExternalStore(store.subscribe, () => store.getState().loads);
  // null until the settings load: both deployment guides show
  return <VideoFolders docker={loads ? !!settings._environment?.docker : null} />;
}

function useSide(): SettingsSide {
  return useSyncExternalStore(
    (listener) => {
      const observer = new MutationObserver(listener);
      observer.observe(document.body, { attributes: true, attributeFilter: ['data-side'] });
      return () => observer.disconnect();
    },
    () => {
      const raw = document.body.getAttribute('data-side');
      return raw === 'video' ? 'video' : raw === 'games' ? 'games' : 'music';
    },
    () => 'music',
  );
}

/** a pill's kind: the address when it names one this pill has, else the side */
export function kindFor(view: string, asked: string | null, side: SettingsSide): Media {
  const kinds = Object.keys(PAGES[view] ?? {}) as Media[];
  if (asked && kinds.includes(asked as Media)) return asked as Media;
  return startKind(kinds, kinds.includes(side) ? side : (kinds[0] ?? 'music'), sidesOffNow());
}

function KindPage({
  view,
  store,
  here,
  asked,
  side,
}: {
  view: string;
  store: SettingsStore;
  here: boolean;
  asked: string | null;
  side: SettingsSide;
}) {
  const { t } = useTranslation();
  const pages = PAGES[view];
  const kinds = Object.keys(pages) as Media[];
  const kind = kindFor(view, here ? asked : null, side);
  return (
    <>
      <Hero>{aboutOf(TAB, view, kind)}</Hero>
      <KindBar>
        <KindSwitch
          id={`stg-library-${view}-kind`}
          label={t('settings.library.page.kindLabel', {
            defaultValue: 'Which kind of media these settings are for',
          })}
          value={kind}
          options={kinds.map((k) => ({ value: k, label: MEDIA_LABEL[k] }))}
          panel={(value) => `stg-library-${view}-${value}`}
          onChange={(next) => nav.patch({ kind: next })}
        />
        <KindSay>{pages[kind]!.say}</KindSay>
      </KindBar>
      {kinds.map((k) => {
        const Body = pages[k]!.body;
        return (
          <div
            key={k}
            id={`stg-library-${view}-${k}`}
            role="tabpanel"
            aria-label={MEDIA_LABEL[k]}
            data-kind={k}
            className={s.cards}
            hidden={k !== kind}
          >
            <Body store={store} open={here && k === kind} />
          </div>
        );
      })}
    </>
  );
}

export function LibraryPage({ store }: SettingsTabProps) {
  const state = useNav();
  const side = useSide();
  const here = state.tab === TAB;
  const view = here ? state.view : 'folders';

  // the video settings load with the tab (soulsync:library-settings-shown,
  // settings-page.tsx); the subtitles pill shows the video side's
  useEffect(() => {
    if (here && view === 'subtitles')
      document.dispatchEvent(new CustomEvent('soulsync:library-settings-shown'));
  }, [here, view]);

  return (
    <div data-stg-new={TAB} className={s.readable} hidden={!here}>
      {['folders', 'naming', 'tags', 'import'].map((key) => (
        <ViewPanel key={key} tab={TAB} view={key} open={view === key}>
          <KindPage
            view={key}
            store={store}
            here={here && view === key}
            asked={state.kind}
            side={side}
          />
        </ViewPanel>
      ))}
      <ViewPanel tab={TAB} view="subtitles" open={view === 'subtitles'}>
        <div className={s.cards}>
          <VideoSubtitles />
        </div>
      </ViewPanel>
      <ViewPanel tab={TAB} view="emulation" open={view === 'emulation'}>
        <div className={s.cards}>
          <GamesEmulationAndBios open={here && view === 'emulation'} />
        </div>
      </ViewPanel>
    </div>
  );
}

/** the Library tab: one page with its pills (settings-bic phase 4) */
export function LibraryTab(props: SettingsTabProps) {
  if (props.part === 'page') return <LibraryPage {...props} />;
  return null;
}
