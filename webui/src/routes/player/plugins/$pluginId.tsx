/** a plugin's own page. ?path= is where on it, the plugin knows what that means */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { createFileRoute, useNavigate } from '@tanstack/react-router';
import { useEffect, useState } from 'react';

import { refusalText } from '@/app/api-client';

import { remoteImage } from '../-lib/images';
import { usePlaysMissing } from '../-lib/missing-songs';
import { pluginHref, pluginPageQuery, useMyPlugins } from '../-lib/plugins';
import { playerSettingsQuery, savePlayerSettings } from '../-player.api';
import { Empty, PlayButton, styles as k } from '../-ui/kit';
import { NotFound } from '../-ui/not-part';
import { notifyError } from '../-ui/notice';
import { playItems } from '../-ui/playback/use-player';
import s from '../-ui/plugins/plugins.module.css';
import { Buttons, Facts, queueOf, Section, songsOf } from '../-ui/plugins/sections';

export const Route = createFileRoute('/player/plugins/$pluginId')({
  validateSearch: (search: Record<string, unknown>): { path?: string } =>
    typeof search.path === 'string' && search.path ? { path: search.path } : {},
  component: PluginPage,
});

/** its page beside Movies and Music, for this profile */
function PinButton({ plugin }: { plugin: string }) {
  const queryClient = useQueryClient();
  const pinned = useQuery(playerSettingsQuery()).data?.settings.sidebar_plugins ?? [];
  const on = pinned.includes(plugin);
  const save = useMutation({
    mutationFn: () =>
      savePlayerSettings({
        sidebar_plugins: on ? pinned.filter((p) => p !== plugin) : [...pinned, plugin],
      }),
    onSuccess: (settings) =>
      queryClient.setQueryData(playerSettingsQuery().queryKey, (old) =>
        old ? { ...old, settings } : old,
      ),
    onError: notifyError("Couldn't save the sidebar"),
  });
  return (
    <button
      type="button"
      className={k.btn}
      aria-pressed={on}
      disabled={save.isPending}
      onClick={() => save.mutate()}
      data-nav
    >
      {on ? 'In your sidebar' : 'Add to sidebar'}
    </button>
  );
}

function PluginPage() {
  const { pluginId } = Route.useParams();
  const { path = '' } = Route.useSearch();
  const navigate = useNavigate();
  const plugin = useMyPlugins().find((p) => p.id === pluginId);
  const page = useQuery(pluginPageQuery(pluginId, path));
  const missing = usePlaysMissing();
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
  const { title, subtitle, sections, facts = [], buttons = [] } = page.data;
  const image = remoteImage(page.data.image ?? '');
  const here = pluginHref(pluginId, path);
  const queue = page.data.play ? queueOf(title, songsOf(sections), here, missing) : [];
  return (
    <>
      <header className={s.head}>
        {image ? <img className={s.headArt} src={image} alt="" /> : null}
        <div className={s.headText}>
          <h1 className={s.pageTitle}>{title || plugin?.name || 'Plugin'}</h1>
          {subtitle ? <p className={s.pageSub}>{subtitle}</p> : null}
          {facts.length ? <Facts facts={facts} /> : null}
        </div>
        <div className={s.headButtons}>
          {page.data.play ? (
            <PlayButton
              onPlay={queue.length ? () => playItems(queue) : undefined}
              why="None of these songs are in your library"
            />
          ) : null}
          <Buttons buttons={buttons} plugin={pluginId} />
          {plugin && !path ? <PinButton plugin={plugin.id} /> : null}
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
        </div>
      </header>
      {sections.length ? (
        sections.map((section, i) => <Section key={i} section={section} back={here} />)
      ) : (
        <Empty title="Nothing here right now" />
      )}
    </>
  );
}
