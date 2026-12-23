/**
 * A game's metadata fields with where each came from, and locks (#2780):
 * an admin sees every field's source, edits a field by hand (an explicit
 * override, even of a locked value), and locks fields and artwork so
 * imports, re-indexing and online refreshes keep them.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { Button, Switch, TextArea, TextInput } from '@/components/form/form';
import { Badge, Notice, Skeleton } from '@/components/primitives';

import styles from './metadata-fields-panel.module.css';
import {
  FIELD_LABELS,
  fetchGameFields,
  fieldText,
  lockGameFields,
  type MetaFieldState,
  saveGameField,
  SOURCE_LABELS,
} from './metadata.api';

export function MetadataFieldsPanel({ gameId }: { gameId: number }) {
  const queryClient = useQueryClient();
  const key = ['games', 'metadata', 'fields', gameId];
  const query = useQuery({ queryKey: key, queryFn: () => fetchGameFields(gameId) });
  const save = useMutation({
    mutationFn: (body: { field: string; value?: unknown; lock?: boolean }) =>
      saveGameField(gameId, body),
    onSuccess: (data) => {
      queryClient.setQueryData(key, data);
      void queryClient.invalidateQueries({ queryKey: ['games', 'title'] });
    },
    onError: (err) =>
      window.showToast?.(err instanceof Error ? err.message : 'Couldn’t save.', 'error'),
  });

  // one request for all of them: 17 at once came back in any order, and each
  // answer put the switches where they were when it was made
  const lockAll = useMutation({
    mutationFn: (locked: boolean) => lockGameFields({ game_ids: [gameId], fields: 'all', locked }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: key });
      void queryClient.invalidateQueries({ queryKey: ['games', 'title'] });
    },
    onError: (err) =>
      window.showToast?.(err instanceof Error ? err.message : 'Couldn’t save.', 'error'),
  });

  if (query.isPending) return <Skeleton className={styles.skeleton} />;
  if (!query.data)
    return (
      <Notice tone="danger">
        {query.error instanceof Error ? query.error.message : 'The fields could not be read.'}
      </Notice>
    );
  const fields = query.data.fields.filter((f) => f.kind === 'field');
  const art = query.data.fields.filter((f) => f.kind === 'art');

  return (
    <div className={styles.panel}>
      <p className={styles.sub}>
        Where each field came from. A locked field or picture stays as it is through imports,
        re-indexing and online refreshes; editing it here is the only way to change it.
      </p>
      <div className={styles.bulk}>
        <Button
          size="sm"
          variant="secondary"
          disabled={lockAll.isPending}
          onClick={() => lockAll.mutate(true)}
        >
          Lock everything
        </Button>
        <Button
          size="sm"
          variant="ghost"
          disabled={lockAll.isPending}
          onClick={() => lockAll.mutate(false)}
        >
          Unlock everything
        </Button>
      </div>
      <ul className={styles.list}>
        {fields.map((f) => (
          <FieldRow
            key={f.field}
            state={f}
            busy={save.isPending}
            onSave={(value) => save.mutateAsync({ field: f.field, value })}
            onLock={(lock) => save.mutate({ field: f.field, lock })}
          />
        ))}
      </ul>
      <ul className={styles.artList} aria-label="Artwork and media">
        {art.map((a) => (
          <li key={a.field} className={styles.artRow}>
            <span className={styles.label}>{FIELD_LABELS[a.field] ?? a.field}</span>
            <span className={styles.value}>
              {a.value ? (
                <>
                  <SourceBadge source={a.source} />
                  {a.in_place ? (
                    <Badge tone={a.status === 'ok' ? 'neutral' : 'warning'}>
                      {a.status === 'ok' ? 'in place' : `in place · ${a.status ?? 'missing'}`}
                    </Badge>
                  ) : null}
                </>
              ) : (
                <span className={styles.empty}>none</span>
              )}
            </span>
            <LockSwitch
              label={FIELD_LABELS[a.field] ?? a.field}
              locked={a.locked}
              disabled={save.isPending}
              onChange={(lock) => save.mutate({ field: a.field, lock })}
            />
          </li>
        ))}
      </ul>
    </div>
  );
}

function SourceBadge({ source }: { source: string | null | undefined }) {
  if (!source) return null;
  return (
    <Badge tone={source === 'user' ? 'success' : 'info'}>{SOURCE_LABELS[source] ?? source}</Badge>
  );
}

function LockSwitch({
  label,
  locked,
  disabled,
  onChange,
}: {
  label: string;
  locked: boolean;
  disabled: boolean;
  onChange: (lock: boolean) => void;
}) {
  return (
    <span className={styles.lock}>
      <Switch
        checked={locked}
        disabled={disabled}
        onCheckedChange={(on) => onChange(Boolean(on))}
        aria-label={`Lock ${label}`}
      />
      <span aria-hidden="true">{locked ? 'Locked' : 'Lock'}</span>
    </span>
  );
}

function FieldRow({
  state,
  busy,
  onSave,
  onLock,
}: {
  state: MetaFieldState;
  busy: boolean;
  onSave: (value: string) => Promise<unknown>;
  onLock: (lock: boolean) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState('');
  const label = FIELD_LABELS[state.field] ?? state.field;
  const text = fieldText(state.value);
  const long = state.field === 'summary';
  return (
    <li className={styles.row}>
      <span className={styles.label}>{label}</span>
      {editing ? (
        <form
          className={styles.edit}
          onSubmit={(e) => {
            e.preventDefault();
            // closed once it's saved: a save that failed took what you typed with it
            onSave(draft).then(
              () => setEditing(false),
              () => {},
            );
          }}
        >
          {long ? (
            <TextArea
              className={styles.textarea}
              value={draft}
              rows={5}
              onChange={(e) => setDraft(e.target.value)}
              aria-label={label}
            />
          ) : (
            <TextInput
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              aria-label={label}
            />
          )}
          <div className={styles.editActions}>
            <Button size="sm" variant="primary" type="submit" disabled={busy}>
              Save{state.locked ? ' over the lock' : ''}
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setEditing(false)}>
              Cancel
            </Button>
          </div>
        </form>
      ) : (
        <span className={styles.value}>
          {text ? (
            <span className={long ? styles.clamp : undefined}>{text}</span>
          ) : (
            <span className={styles.empty}>empty</span>
          )}
          <SourceBadge source={state.source} />
          <Button
            size="sm"
            variant="ghost"
            aria-label={`Edit ${label}`}
            onClick={() => {
              setDraft(text);
              setEditing(true);
            }}
          >
            Edit
          </Button>
        </span>
      )}
      <LockSwitch label={label} locked={state.locked} disabled={busy} onChange={onLock} />
    </li>
  );
}
