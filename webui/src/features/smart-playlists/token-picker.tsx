/**
 * pick several things by typing: genres with how many songs each has, artists
 * and songs from the library, playlists, or plain words. what's picked sits in
 * the box as a chip; enter takes the one lit up, backspace the last chip out.
 */

import { useEffect, useId, useMemo, useRef, useState } from 'react';

import { useTranslation } from '@/i18n';

import s from './smart-editor.module.css';

export interface Choice {
  value: string | number;
  label: string;
  /** shown quietly at the end of the row: "1,204" or an artist */
  note?: string;
}

export interface TokenPickerProps {
  label: string;
  placeholder: string;
  picked: Choice[];
  onChange: (picked: Choice[]) => void;
  /** what there is to pick from, when it's known up front */
  choices?: Choice[];
  /** or asked for as you type */
  search?: (term: string, signal: AbortSignal) => Promise<Choice[]>;
  /** typed words count too, whatever the list has */
  freeText?: boolean;
  max?: number;
  autoFocus?: boolean;
}

const SHOWN = 40;

export function TokenPicker({
  label,
  placeholder,
  picked,
  onChange,
  choices,
  search,
  freeText = false,
  max = 50,
  autoFocus,
}: TokenPickerProps) {
  const id = useId();
  const { t } = useTranslation();
  const [text, setText] = useState('');
  const [open, setOpen] = useState(false);
  const [lit, setLit] = useState(0);
  const [found, setFound] = useState<{ term: string; rows: Choice[] } | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const term = text.trim();

  useEffect(() => {
    if (!search || term.length < 2) return;
    const stop = new AbortController();
    const wait = window.setTimeout(() => {
      search(term, stop.signal)
        .then((rows) => setFound({ term, rows }))
        .catch(() => !stop.signal.aborted && setFound({ term, rows: [] }));
    }, 180);
    return () => {
      window.clearTimeout(wait);
      stop.abort();
    };
  }, [search, term]);

  const rows = useMemo(() => {
    const has = new Set(picked.map((p) => String(p.value).toLowerCase()));
    const want = term.toLowerCase();
    let out: Choice[];
    if (search) {
      out = term.length >= 2 ? (found?.rows ?? []) : [];
      // still the answer to a shorter word: enter mustn't take somebody else
      if (found?.term !== term) out = out.filter((c) => c.label.toLowerCase().includes(want));
      // the very one you typed goes first
      const same = out.findIndex((c) => c.label.toLowerCase() === want);
      if (same > 0) out = [out[same], ...out.slice(0, same), ...out.slice(same + 1)];
    } else {
      const all = choices ?? [];
      // the ones that start with it first, then the ones that hold it
      out = want
        ? [
            ...all.filter((c) => c.label.toLowerCase().startsWith(want)),
            ...all.filter((c) => {
              const at = c.label.toLowerCase().indexOf(want);
              return at > 0;
            }),
          ]
        : all;
    }
    out = out.filter((c) => !has.has(String(c.value).toLowerCase()));
    if (freeText && term && !has.has(want) && !out.some((c) => c.label.toLowerCase() === want))
      out = [
        ...out.slice(0, SHOWN - 1),
        {
          value: term,
          label: term,
          note: t('sync.smart.asTyped', { defaultValue: 'as typed' }),
        },
      ];
    return out.slice(0, SHOWN);
  }, [choices, found, freeText, picked, search, t, term]);

  const full = picked.length >= max;
  const showing = open && !full && rows.length > 0;
  const at = Math.min(lit, rows.length - 1);

  useEffect(() => {
    if (showing) list.current?.children[at]?.scrollIntoView?.({ block: 'nearest' });
  }, [at, showing]);

  const take = (choice: Choice | undefined) => {
    if (!choice || full) return;
    onChange([...picked, choice]);
    setText('');
    setLit(0);
    input.current?.focus();
  };

  return (
    <div
      className={s.tokens}
      onClick={() => input.current?.focus()}
      onBlur={(e) => {
        if (e.currentTarget.contains(e.relatedTarget)) return;
        setOpen(false);
        // leaving with a word typed means it, when any word will do
        if (freeText && term && !full) {
          const is = (c: Choice) => c.label.toLowerCase() === term.toLowerCase();
          if (!picked.some(is))
            onChange([...picked, rows.find(is) ?? { value: term, label: term }]);
          setText('');
        }
      }}
    >
      {picked.map((p) => (
        <span key={String(p.value)} className={s.token}>
          {p.label}
          <button
            type="button"
            aria-label={t('sync.smart.removeToken', {
              label: p.label,
              defaultValue: 'Remove {{label}}',
            })}
            onClick={(e) => {
              e.stopPropagation();
              onChange(picked.filter((x) => x.value !== p.value));
            }}
          >
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path d="M7 7l10 10M17 7L7 17" />
            </svg>
          </button>
        </span>
      ))}
      {full ? null : (
        <input
          ref={input}
          className={s.tokenInput}
          role="combobox"
          aria-label={label}
          aria-expanded={showing}
          aria-controls={`${id}-list`}
          aria-autocomplete="list"
          aria-activedescendant={showing ? `${id}-${at}` : undefined}
          placeholder={picked.length ? '' : placeholder}
          value={text}
          autoFocus={autoFocus}
          onFocus={() => setOpen(true)}
          onChange={(e) => {
            setText(e.target.value);
            setLit(0);
            setOpen(true);
          }}
          onKeyDown={(e) => {
            if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
              e.preventDefault();
              setOpen(true);
              setLit((n) =>
                rows.length ? (n + (e.key === 'ArrowDown' ? 1 : rows.length - 1)) % rows.length : 0,
              );
            } else if (e.key === 'Enter') {
              e.preventDefault();
              if (showing) take(rows[at]);
            } else if (e.key === 'Backspace' && !text && picked.length) {
              onChange(picked.slice(0, -1));
            } else if (e.key === 'Escape' && showing) {
              // the list, not the whole editor
              e.stopPropagation();
              setOpen(false);
            }
          }}
        />
      )}
      {showing ? (
        <ul ref={list} id={`${id}-list`} className={s.choices} role="listbox" aria-label={label}>
          {rows.map((c, i) => (
            <li
              key={String(c.value)}
              id={`${id}-${i}`}
              role="option"
              aria-selected={i === at}
              className={i === at ? `${s.choice} ${s.lit}` : s.choice}
              // before the blur, or the list is gone by the time the click lands
              onMouseDown={(e) => {
                e.preventDefault();
                take(c);
              }}
              onMouseEnter={() => setLit(i)}
            >
              <span>{c.label}</span>
              {c.note ? <em>{c.note}</em> : null}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
