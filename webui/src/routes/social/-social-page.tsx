/**
 * Social, on the manager: your friends, your messages, the public catalog, what you follow on
 * other servers, the links you gave out, and your own profile. one page for the
 * whole app, opened from the music, video and games menus (?media=). the parts
 * are the player's own, so both sides always show the same thing.
 */

import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';

import { PageFrame, PageHeader, PagePills } from '@/components/page-header';
import { usePermNotOff, usePermOn } from '@/platform/shell/my-permissions';
import { appURL } from '@/platform/url-base';

import { playlistFollowsQuery } from '../player/-lib/playlist-follows';
import { SHARE_LINKS_PERMISSION, shareLinksQuery } from '../player/-lib/share-links';
import { LinkIcon, PlusIcon } from '../player/-ui/icons';
import { Empty, styles as k } from '../player/-ui/kit';
import { ManagerStage, managerStage } from '../player/-ui/manager-stage';
import { MenuHosts } from '../player/-ui/menu-hosts';
import { CatalogSearch } from '../player/-ui/music/catalog-search';
import { AddByLink } from '../player/-ui/music/followed-playlists';
import { ShareLinksSection } from '../player/-ui/settings/share-links';
import { FriendsTab } from '../player/social/-friends';
import { Messages } from '../player/social/-messages';
import { unreadQuery } from '../player/social/-messages.api';
import { ProfileEditor, type Draft } from '../player/social/-profile-editor';
import { socialOverviewQuery } from '../player/social/-social.api';
import { Following } from './-following';
import { PickPlaylist } from './-pick-playlist';
import { SOCIAL_TABS, type SocialMedia, type SocialTab } from './-side';
import s from './-social-page.module.css';

const LEAD: Record<SocialTab, string> = {
  friends: "People on other SoulSync servers, and what they're playing.",
  messages: 'You and your friends. Nobody in between can read it.',
  catalog: 'Playlists other servers share with everybody. Mirror one, or make it your own.',
  following: 'Playlists from other servers that stay up to date here.',
  links: 'What you share, and who can still open it.',
  profile: 'What other people see of you.',
};

export function SocialPage({
  profileId,
  isAdmin,
  media,
  tab: asked,
  handle,
  onTab,
}: {
  profileId: number;
  isAdmin: boolean;
  media?: SocialMedia;
  tab?: SocialTab;
  /** whose conversation is open */
  handle?: string;
  onTab: (tab: SocialTab) => void;
}) {
  const friends = usePermNotOff('music.social');
  const links = usePermOn(SHARE_LINKS_PERMISSION);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [adding, setAdding] = useState(false);
  const [sharing, setSharing] = useState(false);
  const overview = useQuery({
    ...socialOverviewQuery(profileId),
    enabled: friends && !!profileId,
  });
  // friends you can write to are on other servers, so without metasync there's nobody
  const writes =
    friends && (!!overview.data?.configured || (asked === 'messages' && !overview.data));
  const tabs = SOCIAL_TABS.filter((x) =>
    x === 'friends' || x === 'profile'
      ? friends
      : x === 'messages'
        ? writes
        : x === 'links'
          ? links
          : true,
  );
  const tab = asked && tabs.includes(asked) ? asked : tabs[0];
  const unread = useQuery({ ...unreadQuery(), enabled: writes }).data?.unread;
  const follows = useQuery(playlistFollowsQuery());
  const given = useQuery({ ...shareLinksQuery(), enabled: links });
  const waiting = overview.data?.incoming.length ?? 0;
  const counts: Partial<Record<SocialTab, number>> = {
    friends: overview.data?.friends.length,
    messages: unread,
    following: follows.data?.length,
    links: given.data?.filter((x) => x.state !== 'ended').length,
  };
  const label: Record<SocialTab, string> = {
    friends: 'Friends',
    messages: 'Messages',
    catalog: 'Catalog',
    following: 'Following',
    links: 'Your links',
    profile: 'Your profile',
  };
  return (
    <PageFrame id="social-page" data-page-root="social">
      <div className={handle ? s.above : s.always}>
        <PageHeader
          title="Social"
          subtitle={
            waiting && tab === 'friends' ? (
              <>
                <b>{waiting}</b> {waiting === 1 ? 'person wants' : 'people want'} to be friends
              </>
            ) : (
              LEAD[tab]
            )
          }
          actions={
            <>
              <button type="button" className="pgf-btn" onClick={() => setAdding(true)}>
                <LinkIcon />
                Add by link
              </button>
              {links ? (
                <button
                  type="button"
                  className="pgf-btn pgf-btn--main"
                  onClick={() => setSharing(true)}
                >
                  <PlusIcon />
                  Share a playlist
                </button>
              ) : null}
            </>
          }
        />
        <PagePills
          ariaLabel="Social"
          value={tab}
          onChange={onTab}
          pills={tabs.map((id) => ({ id, label: label[id], count: counts[id] || null }))}
        />
      </div>
      <ManagerStage stage={managerStage(media)} hosts={<MenuHosts />}>
        {tab === 'catalog' ? (
          <CatalogSearch />
        ) : tab === 'following' ? (
          <Following onAdd={() => setAdding(true)} onCatalog={() => onTab('catalog')} />
        ) : tab === 'links' ? (
          <ShareLinksSection />
        ) : tab === 'messages' ? (
          <Messages profileId={profileId} handle={handle} onProfile={() => onTab('profile')} />
        ) : overview.isLoading ? (
          <div className={`${k.skeleton} ${s.waiting}`} />
        ) : overview.data ? (
          tab === 'friends' ? (
            <>
              <FriendsTab
                profileId={profileId}
                data={overview.data}
                onProfile={() => onTab('profile')}
              />
              {overview.data.configured || !isAdmin ? null : (
                <a
                  className={`${k.btn} ${s.connect}`}
                  href={appURL('/settings?tab=connections&view=metasync')}
                >
                  Connect MetaSync
                </a>
              )}
            </>
          ) : (
            <ProfileEditor
              profileId={profileId}
              profile={overview.data.profile}
              listening={overview.data.listening}
              draft={draft}
              onDraft={setDraft}
            />
          )
        ) : (
          <Empty title="Couldn't load your friends">
            The server didn't answer. Try again in a moment.
          </Empty>
        )}
        {adding ? <AddByLink onClose={() => setAdding(false)} /> : null}
        {sharing ? <PickPlaylist onClose={() => setSharing(false)} /> : null}
      </ManagerStage>
    </PageFrame>
  );
}
