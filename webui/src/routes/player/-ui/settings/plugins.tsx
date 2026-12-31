/** each plugin on or off for you, and what it wants to know from you */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import {
  mySettingsQuery,
  type MyPlugin,
  type PluginSpot,
  PLUGINS_KEY,
  saveMySettings,
  switchMyPlugin,
  useMyPlugins,
  wantPlugin,
} from '../../-lib/plugins';
import { styles as k } from '../kit';
import { notifyError } from '../notice';
import { PluginFields, type Values } from '../plugins/fields';
import f from '../plugins/plugins.module.css';
import { Card, Row, Switch, useSaved } from './kit';

function Fields({ plugin }: { plugin: MyPlugin }) {
  const saved = useSaved();
  const queryClient = useQueryClient();
  const now = useQuery(mySettingsQuery(plugin.id));
  const [changed, setChanged] = useState<Values>({});
  const save = useMutation({
    mutationFn: () => saveMySettings(plugin.id, changed),
    onSuccess: async (r) => {
      queryClient.setQueryData(mySettingsQuery(plugin.id).queryKey, r);
      setChanged({});
      saved();
      // what it shows may be different now
      await queryClient.invalidateQueries({ queryKey: [...PLUGINS_KEY, 'rows'] });
      await queryClient.invalidateQueries({ queryKey: [...PLUGINS_KEY, 'page'] });
    },
    onError: notifyError("Couldn't save that. Try again."),
  });
  if (!now.data) return null;
  return (
    <div className={f.own}>
      <PluginFields
        fields={now.data.fields}
        values={changed}
        onChange={(key, value) => setChanged((c) => ({ ...c, [key]: value }))}
      />
      <div>
        <button
          type="button"
          className={k.btnPrimary}
          disabled={!Object.keys(changed).length || save.isPending}
          onClick={() => save.mutate()}
          data-nav
        >
          Save
        </button>
      </div>
    </div>
  );
}

/** where it can turn up, in the order they're shown */
const WHERE: Partial<Record<PluginSpot, string>> = {
  home: 'Home',
  explore: 'Explore',
  artist: 'Artists',
  album: 'Albums',
  playlist: 'Playlists',
  movies: 'All movies',
  movie: 'A movie',
  shows: 'All shows',
  show: 'A show',
  search: 'Search',
  actions: 'Menus',
  radio: 'Radio',
  groups: 'Headings in albums',
};

const HEARS: [PluginSpot, string, string][] = [
  ['events', 'Hears about your downloads and playlists', ''],
  ['playing', 'Hears what you play', 'Nothing of a private session.'],
];

function Spots({ plugin }: { plugin: MyPlugin }) {
  const saved = useSaved();
  const queryClient = useQueryClient();
  const spots = plugin.spots ?? {};
  const turn = useMutation({
    mutationFn: (what: PluginSpot) => wantPlugin(plugin.id, { [what]: !spots[what] }),
    onSuccess: async () => {
      saved();
      await queryClient.invalidateQueries({ queryKey: PLUGINS_KEY });
    },
    onError: notifyError("Couldn't change that. Try again."),
  });
  const where = (Object.keys(WHERE) as PluginSpot[]).filter((x) => x in spots);
  return (
    <>
      {where.length ? (
        <Row label="Where you see it" stacked>
          <div className={f.spots}>
            {where.map((x) => (
              <button
                key={x}
                type="button"
                className={f.spot}
                aria-pressed={spots[x]}
                disabled={turn.isPending}
                onClick={() => turn.mutate(x)}
                data-nav
              >
                {WHERE[x]}
              </button>
            ))}
          </div>
        </Row>
      ) : null}
      {HEARS.filter(([x]) => x in spots).map(([x, label, help]) => (
        <Row key={x} label={label} help={help}>
          <Switch
            on={spots[x] === true}
            label={`${plugin.name}: ${label}`}
            busy={turn.isPending}
            onChange={() => turn.mutate(x)}
          />
        </Row>
      ))}
    </>
  );
}

function One({ plugin }: { plugin: MyPlugin }) {
  const saved = useSaved();
  const queryClient = useQueryClient();
  const turn = useMutation({
    mutationFn: (on: boolean) => switchMyPlugin(plugin.id, on),
    onSuccess: async () => {
      saved();
      // everything that has something of it: rows, menus, the sidebar
      await queryClient.invalidateQueries({ queryKey: PLUGINS_KEY });
    },
    onError: notifyError("Couldn't change that. Try again."),
  });
  return (
    <Card label={plugin.name}>
      <Row label={plugin.name} help={plugin.description}>
        <Switch
          on={!plugin.off}
          label={`${plugin.name} for you`}
          busy={turn.isPending}
          onChange={(on) => turn.mutate(on)}
        />
      </Row>
      {plugin.off ? null : <Spots plugin={plugin} />}
      {plugin.settings && !plugin.off ? <Fields plugin={plugin} /> : null}
    </Card>
  );
}

export function PluginsSection() {
  const mine = useMyPlugins();
  return (
    <>
      {mine.map((p) => (
        <One key={p.id} plugin={p} />
      ))}
    </>
  );
}
