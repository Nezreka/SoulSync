import { useMutation, useQuery } from '@tanstack/react-query';
import { useState } from 'react';

import { Button } from '@/components/form/form';
import { Notice } from '@/components/primitives';

import type { GamesImportScanItem } from '../-games.types';

import { importReviewedGame, searchGamesCatalog } from '../-games.api';
import styles from './games-import.module.css';

export function ImportMatch({
  item,
  folder,
  system,
  systems,
  disabled,
  onDone,
}: {
  item: GamesImportScanItem;
  folder: string;
  system: string;
  systems: Array<{ code: string; name: string }>;
  disabled: boolean;
  onDone: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [code, setCode] = useState(item.system ?? '');
  const [text, setText] = useState(item.filename.split(' (')[0].replace(/\.[^.]+$/, ''));
  const [query, setQuery] = useState('');
  const [selected, setSelected] = useState(item.game_id);
  const matches = useQuery({
    queryKey: ['games', 'import', 'matches', query, code],
    queryFn: () => searchGamesCatalog(query, code || undefined),
    enabled: editing && Boolean(query),
  });
  const choices =
    matches.data?.results.filter((game) => item.compatible_systems?.includes(game.system)) ?? [];
  const save = useMutation({
    mutationFn: () =>
      importReviewedGame(folder, system, {
        relative_path: item.relative_path!,
        sha1: item.sha1!,
        game_id: selected!,
      }),
    onSuccess: (result) => {
      window.showToast?.(
        result.name +
          ' imported as unverified. ' +
          (result.moved ? 'Original moved.' : 'Original kept.'),
        'success',
      );
      onDone();
    },
  });
  return (
    <div className={styles.match}>
      {editing ? (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            setSelected(null);
            setQuery(text.trim());
          }}
        >
          <select
            className={styles.select}
            aria-label="Match console"
            value={code}
            onChange={(e) => {
              setCode(e.target.value);
              setSelected(null);
            }}
          >
            <option value="">Compatible consoles</option>
            {item.compatible_systems?.map((id) => (
              <option key={id} value={id}>
                {systems.find((s) => s.code === id)?.name ?? id.toUpperCase()}
              </option>
            ))}
          </select>
          <input
            className={styles.input}
            aria-label="Game title"
            value={text}
            onChange={(e) => {
              setText(e.target.value);
              setSelected(null);
              setQuery('');
            }}
          />
          <Button type="submit" size="sm" disabled={!text.trim() || matches.isFetching}>
            Search catalog
          </Button>
          {matches.isError ? <span role="alert">Catalog search failed. Try again.</span> : null}
          {query && matches.isSuccess && !choices.length ? (
            <span>No compatible games found. Try a shorter title.</span>
          ) : null}
          {choices.length ? (
            <select
              className={styles.select}
              aria-label="Catalog match"
              value={selected ?? ''}
              onChange={(e) => setSelected(Number(e.target.value) || null)}
            >
              <option value="">Choose a match</option>
              {choices.map((game) => (
                <option key={game.id} value={game.id} disabled={game.owned}>
                  {game.system.toUpperCase()} · {game.name}
                  {game.owned ? ' (owned)' : ''}
                </option>
              ))}
            </select>
          ) : null}
        </form>
      ) : null}
      {selected ? (
        <Button
          type="button"
          size="sm"
          variant="primary"
          disabled={disabled || save.isPending}
          onClick={() => save.mutate()}
        >
          {save.isPending ? 'Importing…' : 'Import as unverified'}
        </Button>
      ) : null}
      <Button
        type="button"
        size="sm"
        variant="secondary"
        disabled={save.isPending}
        onClick={() => {
          setEditing(!editing);
          setSelected(editing ? item.game_id : null);
          setQuery('');
          save.reset();
        }}
      >
        {editing ? 'Cancel' : item.game_id ? 'Change match' : 'Find match'}
      </Button>
      {save.isError ? <Notice tone="danger">{save.error.message}</Notice> : null}
    </div>
  );
}
