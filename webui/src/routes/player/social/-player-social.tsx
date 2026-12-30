/** Friends in the player: your friends, your messages, and your own profile */

import { useQuery } from '@tanstack/react-query';
import { useNavigate, useRouteContext } from '@tanstack/react-router';
import { useState } from 'react';

import { Empty, PageTitle, Tabs, styles as k } from '../-ui/kit';
import { NotPartOfProfile } from '../-ui/not-part';
import { useSections } from '../-ui/sections';
import { FriendsTab } from './-friends';
import { Messages } from './-messages';
import { unreadQuery } from './-messages.api';
import { ProfileEditor, type Draft } from './-profile-editor';
import { socialOverviewQuery } from './-social.api';
import s from './-social.module.css';

export type PlayerSocialTab = 'friends' | 'messages' | 'profile';

export function PlayerSocial({
  tab: asked = 'friends',
  handle,
}: {
  tab?: PlayerSocialTab;
  /** whose conversation is open */
  handle?: string;
}) {
  const { shell } = useRouteContext({ from: '/player' });
  const profileId = shell.profile?.profileId ?? 0;
  const navigate = useNavigate();
  const [draft, setDraft] = useState<Draft | null>(null);
  const { friends: allowed } = useSections();
  const overview = useQuery({
    ...socialOverviewQuery(profileId),
    enabled: !!allowed && !!profileId,
  });
  const unread = useQuery({ ...unreadQuery(), enabled: !!allowed }).data?.unread;
  if (!allowed) return <NotPartOfProfile what="Friends" />;
  // friends you can write to are on other servers, so without metasync there's nobody
  const messages = !!overview.data?.configured || !!handle;
  const tab = asked === 'messages' && overview.data && !messages ? 'friends' : asked;
  const go = (next: PlayerSocialTab) =>
    void navigate({
      to: '/player/social',
      search: next === 'friends' ? {} : { tab: next },
      replace: true,
    });
  return (
    <>
      <div className={handle ? s.above : undefined}>
        <PageTitle>Friends</PageTitle>
        <Tabs
          value={tab}
          onChange={go}
          label="Social"
          options={[
            { value: 'friends', label: 'Friends' },
            ...(messages ? [{ value: 'messages' as const, label: 'Messages', count: unread }] : []),
            { value: 'profile', label: 'Your profile' },
          ]}
        />
      </div>
      {tab === 'messages' ? (
        <Messages profileId={profileId} handle={handle} onProfile={() => go('profile')} />
      ) : overview.isLoading ? (
        <div className={k.skeleton} style={{ height: '40vh', marginTop: '1.5rem' }} />
      ) : overview.isError ? (
        <Empty title="Couldn't load your friends">
          The server didn't answer. Try again in a moment.
        </Empty>
      ) : overview.data ? (
        tab === 'friends' ? (
          <FriendsTab profileId={profileId} data={overview.data} onProfile={() => go('profile')} />
        ) : (
          <ProfileEditor
            profileId={profileId}
            profile={overview.data.profile}
            listening={overview.data.listening}
            draft={draft}
            onDraft={setDraft}
          />
        )
      ) : null}
    </>
  );
}
