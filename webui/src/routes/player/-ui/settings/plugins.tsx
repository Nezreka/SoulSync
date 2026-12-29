/** what each plugin wants to know from you */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import {
  mySettingsQuery,
  type MyPlugin,
  PLUGINS_KEY,
  saveMySettings,
  useMyPlugins,
} from '../../-lib/plugins';
import { styles as k } from '../kit';
import { notifyError } from '../notice';
import { PluginFields, type Values } from '../plugins/fields';
import f from '../plugins/plugins.module.css';
import { Card, useSaved } from './kit';

function One({ plugin }: { plugin: MyPlugin }) {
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
    <Card label={plugin.name}>
      <div className={f.own}>
        <h3 className={f.rowTitle}>{plugin.name}</h3>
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
    </Card>
  );
}

export function PluginsSection() {
  const mine = useMyPlugins().filter((p) => p.settings);
  return (
    <>
      {mine.map((p) => (
        <One key={p.id} plugin={p} />
      ))}
    </>
  );
}
