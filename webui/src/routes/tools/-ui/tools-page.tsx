/**
 * The Tools page shell: the title, the four pills (Findings, Jobs, History,
 * Tools) and the panels behind them.
 *
 * Note what is NOT on the root: the `page` class. The shell styles
 * `.page { display: none }` and only adds `.active` to vanilla pages, so a
 * React page carrying it renders invisible with every test still passing.
 *
 * The `#tools-page` id IS kept: style.css scopes the cards' rules under it.
 */

import { useLayoutEffect, useRef, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';
import { appURL } from '@/platform/url-base';

import type { ToolsMedia } from '../-tools.media';

import { setToolsMedia, ToolsMediaContext } from '../-tools.media';
import { DownloadCleanupCard } from './download-cleanup';
import { FileLocationsCard } from './file-locations-card';
import {
  BlacklistCard,
  DiscoveryPoolCard,
  ManualLibraryMatchCard,
  MetadataCacheCard,
} from './launcher-cards';
import { LeavingSoonCard } from './leaving-soon';
import { MaintenanceHero } from './maintenance-hero';
import { PathMovesCard } from './path-moves-card';
import { RemovedFoldersCard } from './removed-folders-card';
import { DbUpdaterCard, DuplicateCleanerCard, ReconcileIdsCard } from './scanning-cards';
import { MediaScanCard, MetadataUpdaterCard } from './server-cards';
import { ServerCompareCard } from './server-compare-card';
import { TagFillsCard } from './tag-fills-card';
import { ToolsSection } from './tool-card';
import {
  VideoLibraryScanCard,
  VideoMassRenameCard,
  VideoServerScanCard,
  VideoStudioCards,
} from './video-tool-cards';

export interface ToolsPageProps {
  /** 'video' is the video side's tools page (/tools?media=video). */
  media?: ToolsMedia;
  /** the video maintenance api, backups, rename and the studios are
   *  admin-only on the server, so other profiles don't get them on screen. */
  isAdmin?: boolean;
}

export function ToolsPage({ media = 'music', isAdmin = true }: ToolsPageProps) {
  // during render, not in an effect: children's effects run BEFORE a parent's,
  // so an effect here would let the first fetches go to the other side's api.
  // see -tools.media.ts.
  setToolsMedia(media);
  return (
    <ToolsMediaContext.Provider value={media}>
      {/* keyed: switching sides must not carry one side's jobs, filters or
          open groups into the other */}
      <ToolsPageBody key={media} media={media} isAdmin={isAdmin} />
    </ToolsMediaContext.Provider>
  );
}

/** the four places on the page. findings first: it is the one with work
 *  waiting in it. */
export type ToolsTab = 'findings' | 'jobs' | 'history' | 'tools';

/** Tab captions resolve on every render so they follow the current language. */
function tabLabel(value: ToolsTab): string {
  switch (value) {
    case 'findings':
      return i18nT('tools.page.tabFindings', { defaultValue: 'Findings' });
    case 'jobs':
      return i18nT('tools.page.tabJobs', { defaultValue: 'Jobs' });
    case 'history':
      return i18nT('tools.page.tabHistory', { defaultValue: 'History' });
    case 'tools':
      return i18nT('tools.page.tabTools', { defaultValue: 'Tools' });
  }
}

const MAINTENANCE_TABS: ReadonlyArray<ToolsTab> = ['findings', 'jobs', 'history'];

function ToolsPageBody({ media, isAdmin }: { media: ToolsMedia; isAdmin: boolean }) {
  const { t } = useTranslation();
  const video = media === 'video';
  /* library maintenance changes the shared library, so on the video side it
     lives with the admin profile. everyone else gets the tools they may use. */
  const maintenance = !video || isAdmin;
  const [tab, setTab] = useState<ToolsTab>(maintenance ? 'findings' : 'tools');
  const [pending, setPending] = useState(0);
  /** where the maintenance switch renders: the header is the page's, the
   *  switch's state is the maintenance surface's */
  const [headerSlot, setHeaderSlot] = useState<HTMLDivElement | null>(null);

  /* the white pill slides from one tab to the next instead of blinking
     between them. the tab list measures the selected tab and hands its box to
     the stylesheet; until that has happened once (and anywhere it can't, a
     test's dom has no layout) the selected tab simply carries the fill. */
  const tabList = useRef<HTMLDivElement | null>(null);
  useLayoutEffect(() => {
    const list = tabList.current;
    if (!list) return;
    const place = () => {
      const selected = list.querySelector<HTMLElement>('[aria-selected="true"]');
      if (!selected || !selected.offsetWidth) return;
      list.style.setProperty('--pill-x', `${selected.offsetLeft}px`);
      list.style.setProperty('--pill-y', `${selected.offsetTop}px`);
      list.style.setProperty('--pill-w', `${selected.offsetWidth}px`);
      list.style.setProperty('--pill-h', `${selected.offsetHeight}px`);
      list.dataset.sliding = 'true';
    };
    place();
    if (typeof ResizeObserver === 'undefined') return;
    // the count on Findings arrives late and widens its tab; a narrow window
    // wraps the row
    const observer = new ResizeObserver(place);
    observer.observe(list);
    for (const tab of list.children) observer.observe(tab);
    return () => observer.disconnect();
  }, [tab, pending, maintenance]);

  const tabIds: ReadonlyArray<ToolsTab> = maintenance ? [...MAINTENANCE_TABS, 'tools'] : ['tools'];
  const tabs: ReadonlyArray<readonly [ToolsTab, string]> = tabIds.map(
    (id): readonly [ToolsTab, string] => [id, tabLabel(id)],
  );

  return (
    <div
      className={`page-shell pgf-shell tools-page-container${video ? ' tools-page--video' : ''}`}
      id="tools-page"
      data-tools-media={media}
    >
      <div className="pgf-page">
        <div className="tools-top">
          <div className="tools-top-text">
            <h1 className="pgf-title tools-title">
              {t('tools.page.title', { defaultValue: 'Tools' })}
            </h1>
            <p className="pgf-status tools-sub">
              {/* Says what the Issues page ISN'T, so the two stop reading as
                duplicates of each other (#1210). */}
              {video
                ? t('tools.page.subVideo', {
                    defaultValue:
                      'Library maintenance, scans and the studios. Hand-reported problems live on the Issues page.',
                  })
                : t('tools.page.subMusic', {
                    defaultValue:
                      'Library maintenance and scans. Hand-reported problems live on the Issues page.',
                  })}
            </p>
          </div>
          <div className="tools-top-actions" ref={setHeaderSlot} />
        </div>

        {/* One page, four places. There used to be a Simple and an Advanced
          mode on top of two tabs: the findings only lived in Advanced, so
          every link in Simple quietly switched modes under you. Now each
          thing has one home and the pills say where. */}
        <div
          className="tools-tabs"
          role="tablist"
          aria-label={t('tools.page.ariaSections', { defaultValue: 'Tools sections' })}
          ref={tabList}
        >
          {tabs.map(([value, label]) => (
            <button
              type="button"
              key={value}
              role="tab"
              id={`tools-tab-${value}`}
              aria-selected={tab === value}
              aria-controls={`tools-panel-${value}`}
              className="tools-tab"
              onClick={() => setTab(value)}
            >
              {label}
              {value === 'findings' ? (
                <span
                  className="tools-tab-count"
                  id="repair-findings-tab-badge"
                  style={{ display: pending > 0 ? '' : 'none' }}
                >
                  {pending.toLocaleString()}
                </span>
              ) : null}
            </button>
          ))}
        </div>

        {/* The maintenance panels stay MOUNTED, hidden with the hidden attribute
          rather than unmounted. The surface polls job progress and holds the
          findings filter/page you were on; tearing it down on every pill
          would restart the polling and throw that state away. */}
        {maintenance ? (
          <MaintenanceHero
            tab={tab}
            onTab={setTab}
            headerSlot={headerSlot}
            onPendingChanged={setPending}
          />
        ) : (
          <div className="tools-locked-note" role="note">
            <strong>{t('tools.page.adminsOnly', { defaultValue: 'Admins only' })}</strong>
            <span>
              {t('tools.page.adminsOnlyNote', {
                defaultValue:
                  'Library maintenance changes the shared library, so it lives with the admin profile.',
              })}
            </span>
          </div>
        )}

        <div
          role="tabpanel"
          id="tools-panel-tools"
          aria-labelledby="tools-tab-tools"
          hidden={tab !== 'tools'}
        >
          {video ? (
            <>
              <ToolsSection
                title={t('tools.page.sectionDatabase', { defaultValue: 'Database & Scanning' })}
                blurb={t('tools.page.sectionDatabaseBlurb', {
                  defaultValue:
                    'Reading your media server into SoulSync, and keeping the two in step.',
                })}
              >
                <VideoLibraryScanCard />
                <VideoServerScanCard />
              </ToolsSection>
              {isAdmin ? (
                <>
                  <ToolsSection
                    title={t('tools.page.sectionStudios', { defaultValue: 'Studios' })}
                    blurb={t('tools.page.sectionStudiosBlurb', {
                      defaultValue: 'The visual editors for posters and collections.',
                    })}
                  >
                    <VideoStudioCards />
                  </ToolsSection>
                  <ToolsSection
                    title={t('tools.page.sectionManagement', { defaultValue: 'Management' })}
                    blurb={
                      <>
                        {t('tools.page.videoManagementBlurb', {
                          defaultValue:
                            'File names that follow your templates, and what leaves the server.',
                        })}{' '}
                        <BackupsPointer />
                      </>
                    }
                  >
                    <VideoMassRenameCard />
                    <LeavingSoonCard />
                    <DownloadCleanupCard />
                  </ToolsSection>
                </>
              ) : null}
            </>
          ) : (
            <MusicToolSections isAdmin={isAdmin} />
          )}
        </div>
      </div>
    </div>
  );
}

/* the scans, the cleaner, the updater, the cache and the download
   blacklist change the whole install, so the server keeps them for an admin.
   everyone else gets the tools they may use. */
function MusicToolSections({ isAdmin }: { isAdmin: boolean }) {
  const { t } = useTranslation();
  if (!isAdmin) {
    return (
      <ToolsSection
        title={t('tools.page.sectionMetadataCache', { defaultValue: 'Metadata & Cache' })}
        blurb={t('tools.page.sectionMetadataCacheBlurb', {
          defaultValue: 'Enriching what SoulSync knows, and fixing what it got wrong.',
        })}
      >
        <DiscoveryPoolCard />
        <ManualLibraryMatchCard />
      </ToolsSection>
    );
  }
  return (
    <>
      <ToolsSection
        title={t('tools.page.sectionDatabase', { defaultValue: 'Database & Scanning' })}
        blurb={t('tools.page.sectionDatabaseBlurb', {
          defaultValue: 'Reading your media server into SoulSync, and keeping the two in step.',
        })}
      >
        <DbUpdaterCard />
        <ReconcileIdsCard />
        <DuplicateCleanerCard />
        <MediaScanCard />
        <FileLocationsCard />
        <RemovedFoldersCard />
        <PathMovesCard />
        <ServerCompareCard />
      </ToolsSection>

      <ToolsSection
        title={t('tools.page.sectionMetadataCache', { defaultValue: 'Metadata & Cache' })}
        blurb={t('tools.page.sectionMetadataCacheBlurb', {
          defaultValue: 'Enriching what SoulSync knows, and fixing what it got wrong.',
        })}
      >
        <MetadataUpdaterCard />
        <TagFillsCard />
        <DiscoveryPoolCard />
        <ManualLibraryMatchCard />
      </ToolsSection>

      <ToolsSection
        title={t('tools.page.sectionManagement', { defaultValue: 'Management' })}
        blurb={
          <>
            {t('tools.page.musicManagementBlurb', {
              defaultValue:
                'What SoulSync remembers, and what you told it never to download again.',
            })}{' '}
            <BackupsPointer />
          </>
        }
      >
        <MetadataCacheCard />
        <BlacklistCard />
      </ToolsSection>
    </>
  );
}

/* backups of every database, and moving to a new install, are one page in
   Settings. there were cards for them here too, which did half as much. */
function BackupsPointer() {
  const { t } = useTranslation();
  return (
    <>
      {t('tools.page.backupsLiveIn', { defaultValue: 'Backups live in' })}{' '}
      <a className="tools-section-link" href={appURL('/settings?tab=system&view=backups')}>
        {t('tools.page.settingsLink', { defaultValue: 'Settings' })}
      </a>
      .
    </>
  );
}
