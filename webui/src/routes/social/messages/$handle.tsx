/** what you and one friend wrote to each other, on the manager */

import { createFileRoute } from '@tanstack/react-router';
import { useEffect } from 'react';

import { guardPageAccess } from '@/platform/shell/route-guard';

import { onItsSide, socialMedia, type SocialMedia } from '../-side';
import { SocialPage } from '../-social-page';

export const Route = createFileRoute('/social/messages/$handle')({
  validateSearch: (raw: Record<string, unknown>): { media?: SocialMedia } => {
    const media = socialMedia(raw.media);
    return media ? { media } : {};
  },
  beforeLoad: ({ context, search }) => {
    guardPageAccess(
      context.shell.bridge,
      'social',
      search.media ? `?media=${search.media}` : undefined,
    );
  },
  component: ConversationRoute,
});

function ConversationRoute() {
  const { handle } = Route.useParams();
  const { media } = Route.useSearch();
  const { shell } = Route.useRouteContext();
  const navigate = Route.useNavigate();
  useEffect(() => onItsSide(media), [media]);
  return (
    <SocialPage
      profileId={shell.profile?.profileId ?? 0}
      isAdmin={!!shell.profile?.isAdmin}
      media={media}
      tab="messages"
      handle={handle}
      onTab={(tab) => void navigate({ to: '/social', search: (prev) => ({ ...prev, tab }) })}
    />
  );
}
