import { createFileRoute } from '@tanstack/react-router';
import { useEffect } from 'react';

import { guardPageAccess } from '@/platform/shell/route-guard';

import { onItsSide, socialMedia } from './-side';
import { SOCIAL_TABS, SocialPage, type SocialMedia, type SocialTab } from './-social-page';

export const Route = createFileRoute('/social/')({
  validateSearch: (raw: Record<string, unknown>): { tab?: SocialTab; media?: SocialMedia } => {
    const media = socialMedia(raw.media);
    const tab = SOCIAL_TABS.find((x) => x === raw.tab);
    return { ...(tab ? { tab } : {}), ...(media ? { media } : {}) };
  },
  beforeLoad: ({ context, search }) => {
    guardPageAccess(
      context.shell.bridge,
      'social',
      search.media ? `?media=${search.media}` : undefined,
    );
  },
  component: SocialRoute,
});

function SocialRoute() {
  const { tab, media } = Route.useSearch();
  const { shell } = Route.useRouteContext();
  const navigate = Route.useNavigate();
  useEffect(() => onItsSide(media), [media]);
  return (
    <SocialPage
      profileId={shell.profile?.profileId ?? 0}
      isAdmin={!!shell.profile?.isAdmin}
      media={media}
      tab={tab}
      onTab={(next) => void navigate({ search: (prev) => ({ ...prev, tab: next }) })}
    />
  );
}
