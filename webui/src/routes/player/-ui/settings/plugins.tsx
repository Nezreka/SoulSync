/** each plugin on or off for you, and what it wants to know from you */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import {
  mySettingsQuery,
  type MyPlugin,
  PLUGINS_KEY,
  saveMySettings,
  switchMyPlugin,
  useMyPlugins,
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

const HEARS = {
  events: 'It hears about your downloads and playlists.',
  playing: 'It hears what you play, but nothing of a private session.',
};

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
  const help = [plugin.description, ...(plugin.hears ?? []).map((what) => HEARS[what])];
  return (
    <Card label={plugin.name}>
      <Row label={plugin.name} help={help.filter(Boolean).join(' ')}>
        <Switch
          on={!plugin.off}
          label={`${plugin.name} for you`}
          busy={turn.isPending}
          onChange={(on) => turn.mutate(on)}
        />
      </Row>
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
