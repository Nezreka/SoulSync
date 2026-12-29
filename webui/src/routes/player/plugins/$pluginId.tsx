/** a plugin's own page. ?path= is where on it, the plugin knows what that means */

import { useQuery } from '@tanstack/react-query';
import { createFileRoute, useNavigate } from '@tanstack/react-router';
import { useEffect, useState } from 'react';

import { refusalText } from '@/app/api-client';

import { pluginHref, pluginPageQuery, useMyPlugins } from '../-lib/plugins';
import { Empty, styles as k } from '../-ui/kit';
import { NotFound } from '../-ui/not-part';
import s from '../-ui/plugins/plugins.module.css';
import { Section } from '../-ui/plugins/sections';

export const Route = createFileRoute('/player/plugins/$pluginId')({
  validateSearch: (search: Record<string, unknown>): { path?: string } =>
    typeof search.path === 'string' && search.path ? { path: search.path } : {},
  component: PluginPage,
});

function PluginPage() {
  const { pluginId } = Route.useParams();
  const { path = '' } = Route.useSearch();
  const navigate = useNavigate();
  const plugin = useMyPlugins().find((p) => p.id === pluginId);
  const page = useQuery(pluginPageQuery(pluginId, path));
  const [why, setWhy] = useState('');
  useEffect(() => {
    let gone = false;
    setWhy('');
    if (page.error)
      void refusalText(page.error, 'Try again in a moment.').then((t) => !gone && setWhy(t));
    return () => {
      gone = true;
    };
  }, [page.error]);

  if (page.isLoading) return <div className={k.skeleton} style={{ height: '40vh' }} />;
  if (!page.data)
    return why ? (
      <Empty title={plugin ? `${plugin.name} can't show this` : "This page isn't there"}>
        {why}
      </Empty>
    ) : (
      <NotFound what="Page" />
    );
  const { title, subtitle, sections } = page.data;
  return (
    <>
      <header className={s.head}>
        <div>
          <h1 className={s.pageTitle}>{title || plugin?.name || 'Plugin'}</h1>
          {subtitle ? <p className={s.pageSub}>{subtitle}</p> : null}
        </div>
        {plugin?.settings ? (
          <button
            type="button"
            className={k.btn}
            onClick={() =>
              void navigate({ to: '/player/settings', search: { section: 'plugins' } })
            }
            data-nav
          >
            Settings
          </button>
        ) : null}
      </header>
      {sections.length ? (
        sections.map((section, i) => (
          <Section key={i} section={section} back={pluginHref(pluginId, path)} />
        ))
      ) : (
        <Empty title="Nothing here right now" />
      )}
    </>
  );
}
