/** which speakers or headphones this browser plays through. nothing at all in a browser that can't pick */

import { useEffect } from 'react';

import {
  canPickOutput,
  chooseOutput,
  moreOutputs,
  refreshOutputs,
  useAudioOutput,
  type AudioOutput,
} from '@/platform/audio-output';

import { notify } from '../notice';
import { HeadphonesIcon } from './icons';
import { PopMenu, type MenuOption } from './menu';

export function OutputMenu() {
  const { chosen, missing, outputs, more } = useAudioOutput();
  useEffect(() => void refreshOutputs(), []);
  if (!canPickOutput()) return null;

  const pick = async (output: AudioOutput | null) => {
    if (!(await chooseOutput(output)))
      notify(`Couldn't play on ${output?.label ?? 'the default output'}`, 'error');
  };
  // one that's unplugged stays in the list: it's what plays again when it's back
  const all = chosen && !outputs.some((o) => o.id === chosen.id) ? [...outputs, chosen] : outputs;
  const options: MenuOption[] = [
    {
      key: '',
      label: 'Default output',
      selected: !chosen,
      onSelect: () => void pick(null),
    },
    ...all.map((o) => ({
      key: o.id,
      label: o.label,
      detail: missing && o.id === chosen?.id ? 'Not connected' : undefined,
      selected: o.id === chosen?.id,
      onSelect: () => void pick(o),
    })),
  ];
  if (more)
    options.push({
      key: 'more',
      label: more === 'ask' ? 'Choose another…' : 'Show all outputs…',
      detail:
        more === 'allow'
          ? 'Your browser asks for the microphone to name them. Nothing is recorded.'
          : undefined,
      keepOpen: true,
      onSelect: () =>
        void moreOutputs().then((ok) => {
          if (!ok && more === 'allow') notify("Your browser didn't allow it", 'info');
        }),
    });
  return (
    <PopMenu
      label={`Output: ${chosen && !missing ? chosen.label : 'default'}`}
      title="Play through"
      icon={<HeadphonesIcon />}
      options={options}
    />
  );
}
