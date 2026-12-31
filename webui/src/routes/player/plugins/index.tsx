/** the pages plugins have of their own */

import { createFileRoute } from '@tanstack/react-router';

import { pluginHref, useMyPlugins } from '../-lib/plugins';
import { Empty, PageTitle, PlayerLink } from '../-ui/kit';
import s from '../-ui/plugins/plugins.module.css';

export const Route = createFileRoute('/player/plugins/')({
  component: PluginsPage,
});

function PluginsPage() {
  const pages = useMyPlugins().filter((p) => p.page);
  return (
    <>
      <PageTitle>Plugins</PageTitle>
      {pages.length ? (
        <div className={s.list}>
          {pages.map((p) => (
            <PlayerLink key={p.id} href={pluginHref(p.id)} className={s.row} data-nav>
              <span className={s.rowText}>
                <span className={s.rowTitle}>{p.name}</span>
                {p.description ? <span className={s.rowSub}>{p.description}</span> : null}
              </span>
            </PlayerLink>
          ))}
        </div>
      ) : (
        <Empty title="No plugins here">
          An admin can add some in SoulSync, under Settings, Plugins.
        </Empty>
      )}
    </>
  );
}
