/**
 * friends, on this server and on others (metasync): what they're playing,
 * requests, finding somebody, and your own profile. nothing is shared until
 * you make one and switch it on.
 */

import { useQuery } from '@tanstack/react-query';
import { createFileRoute, useRouteContext } from '@tanstack/react-router';
import { useState } from 'react';

import { Empty, PageTitle, Tabs, styles as k } from '../-ui/kit';
import { NotPartOfProfile } from '../-ui/not-part';
import { useSections } from '../-ui/sections';
import { FriendsTab } from './-friends';
import { ProfileEditor, type Draft } from './-profile-editor';
import { socialOverviewQuery } from './-social.api';

export const Route = createFileRoute('/player/social/')({
  // your own page links back to the form
  validateSearch: (raw: Record<string, unknown>): { tab?: 'profile' } =>
    raw.tab === 'profile' ? { tab: 'profile' } : {},
  component: SocialPage,
});

type Tab = 'friends' | 'profile';

function SocialPage() {
  const { shell } = useRouteContext({ from: '/player' });
  const profileId = shell.profile?.profileId ?? 0;
  const [tab, setTab] = useState<Tab>(Route.useSearch().tab ?? 'friends');
  const [draft, setDraft] = useState<Draft | null>(null);
  const { friends: allowed } = useSections();
  const overview = useQuery({
    ...socialOverviewQuery(profileId),
    enabled: !!allowed && !!profileId,
  });
  if (!allowed) return <NotPartOfProfile what="Friends" />;
  return (
    <>
      <PageTitle>Friends</PageTitle>
      <Tabs
        value={tab}
        onChange={setTab}
        label="Social"
        options={[
          { value: 'friends', label: 'Friends' },
          { value: 'profile', label: 'Your profile' },
        ]}
      />
      {overview.isLoading ? (
        <div className={k.skeleton} style={{ height: '40vh', marginTop: '1.5rem' }} />
      ) : overview.isError ? (
        <Empty title="Couldn't load your friends">
          The server didn't answer. Try again in a moment.
        </Empty>
      ) : overview.data ? (
        tab === 'friends' ? (
          <FriendsTab
            profileId={profileId}
            data={overview.data}
            onProfile={() => setTab('profile')}
          />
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
