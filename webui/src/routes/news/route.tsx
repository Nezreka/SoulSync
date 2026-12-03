import { createFileRoute } from '@tanstack/react-router';

import { DiscoverSwitcher } from '@/components/discover-switcher';
import { useReactPageShell } from '@/platform/shell/route-controllers';
import { guardPageAccess } from '@/platform/shell/route-guard';

import { NewsPage } from './-ui/news-page';

/** /news: music news, the stories about your artists (core/discovery/news.py) */
export const Route = createFileRoute('/news')({
  beforeLoad: ({ context }) => {
    guardPageAccess(context.shell.bridge, 'news');
  },
  component: NewsRoute,
});

function NewsRoute() {
  useReactPageShell('news');
  return (
    <>
      <DiscoverSwitcher current="news" />
      <NewsPage />
    </>
  );
}
