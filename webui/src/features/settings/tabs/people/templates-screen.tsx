/**
 * Templates: a card per template with who follows it, then the selected
 * one's rows (the editor's rail and rows, minus anything personal) and its
 * Sidebar & look. Rename, Duplicate, New and Delete (with somewhere to move
 * its followers first), and "New people start as", the sign-up template.
 *
 * Sidebar & look replaces the old "What new profiles see": every template
 * carries its own sidebar, so there is one place for it.
 */

import { useEffect, useMemo, useRef, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { PeopleData } from './data';
import type { FeatureCatalogue, PermMap, PermValue, Sidebar, Template } from './types';

import {
  createTemplate,
  deleteTemplate,
  getFeatureCatalogue,
  putSignupTemplate,
  putTemplate,
  type TemplateBody,
} from './api';
import { CategoryRows, Rail, SaveBar } from './controls';
import { Icon } from './icons';
import { categoriesFor, changedRows, listWords, rowsFor, sameValue } from './model';
import css from './people.module.css';
import { SidebarLook } from './sidebar-look';
import { useDryRun } from './use-dry-run';

const toast = (message: string, type = 'success') => window.showToast?.(message, type);

function uniqueName(base: string, templates: Template[]): string {
  const names = new Set(templates.map((tpl) => tpl.name.toLowerCase()));
  if (!names.has(base.toLowerCase())) return base;
  for (let i = 2; i < 100; i += 1) {
    const name = `${base} ${i}`;
    if (!names.has(name.toLowerCase())) return name;
  }
  return `${base} ${Date.now()}`;
}

function followersLine(template: Template, data: PeopleData): string {
  const names = template.followers.map((f) => f.name);
  if (!names.length)
    return i18nT('settings.people.templates.followersNone', {
      defaultValue: 'Nobody follows it yet. Changes reach new people who start on it.',
    });
  const who =
    names.length > 4
      ? i18nT('settings.people.templates.andOthers', {
          list: names.slice(0, 3).join(', '),
          count: names.length - 3,
          defaultValue: '{{list}} and {{count}} others',
        })
      : listWords(names);
  const own = template.followers.reduce((n, f) => {
    const row = data.people.find((p) => p.person.id === f.id);
    return (
      n + (row?.perms?.mode === 'template' ? Object.keys(row.perms.overrides || {}).length : 0)
    );
  }, 0);
  if (own)
    return i18nT('settings.people.templates.followersReachOwn', {
      count: own,
      who,
      defaultValue_one: 'Changes reach {{who}} now. {{count}} personal change stays as it is.',
      defaultValue_other: 'Changes reach {{who}} now. {{count}} personal changes stay as they are.',
    });
  return i18nT('settings.people.templates.followersReach', {
    who,
    defaultValue: 'Changes reach {{who}} now.',
  });
}

function Faces({ template, data }: { template: Template; data: PeopleData }) {
  const { t } = useTranslation();
  const color = (id: number) => data.people.find((p) => p.person.id === id)?.person.avatar_color;
  return (
    <span className={css.tcardF}>
      {template.followers.length ? (
        <span className={css.faces} aria-hidden="true">
          {template.followers.slice(0, 4).map((f) => (
            <span key={f.id} style={{ ['--av' as string]: color(f.id) || undefined }}>
              {f.name.charAt(0).toUpperCase()}
            </span>
          ))}
        </span>
      ) : null}
      {template.followers.length
        ? t('settings.people.templates.peopleCount', {
            count: template.followers.length,
            defaultValue_one: '{{count}} person',
            defaultValue_other: '{{count}} people',
          })
        : t('settings.people.templates.facesNone', { defaultValue: 'Nobody yet' })}
    </span>
  );
}

const sidebarOf = (t: Template | undefined): Sidebar => ({
  off: [...(t?.sidebar?.off ?? [])],
  locked: !!t?.sidebar?.locked,
});
const sameSidebar = (a: Sidebar, b: Sidebar) =>
  a.locked === b.locked && sameValue(a.off as PermValue, b.off as PermValue);

export function TemplatesScreen({ data, onSaved }: { data: PeopleData; onSaved: () => void }) {
  const { t } = useTranslation();
  const { catalogue, templates } = data;
  const categories = useMemo(() => categoriesFor(catalogue, 'T'), [catalogue]);
  const [selectedId, setSelectedId] = useState<number | null>(templates[0]?.id ?? null);
  const selected = templates.find((tpl) => tpl.id === selectedId) ?? templates[0];
  const [category, setCategory] = useState('movies');
  const [draft, setDraft] = useState<PermMap>(selected?.perms ?? {});
  const [sidebar, setSidebar] = useState<Sidebar>(sidebarOf(selected));
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [renaming, setRenaming] = useState<{ name: string; description: string } | null>(null);
  const [renameError, setRenameError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<{ to: number | null; error: string | null } | null>(
    null,
  );
  const [features, setFeatures] = useState<FeatureCatalogue | null>(null);
  const [featuresError, setFeaturesError] = useState<string | null>(null);
  const [signupError, setSignupError] = useState<string | null>(null);
  const renameRef = useRef<HTMLInputElement>(null);

  // another template, or a save, starts the draft from what is saved; a
  // reload that changed nothing here keeps what is being edited
  const savedKey = JSON.stringify([selected?.id, selected?.perms, selected?.sidebar]);
  useEffect(() => {
    const [, perms, side] = JSON.parse(savedKey) as [number, PermMap | null, Sidebar | null];
    setDraft(perms ?? {});
    setSidebar({ off: [...(side?.off ?? [])], locked: !!side?.locked });
    setSaveError(null);
  }, [savedKey]);
  useEffect(() => {
    if (renaming) renameRef.current?.focus();
  }, [renaming]);
  useEffect(() => {
    if (category !== 'look' || features) return;
    const ctrl = new AbortController();
    getFeatureCatalogue(ctrl.signal)
      .then((r) => {
        if (r.ok) setFeatures(r.data);
        else setFeaturesError(r.message);
      })
      .catch(() => {});
    return () => ctrl.abort();
  }, [category, features]);

  const saved = selected?.perms ?? {};
  const changed = useMemo(() => changedRows(saved, draft), [saved, draft]);
  const sidebarChanged = !!selected && !sameSidebar(sidebarOf(selected), sidebar);
  const dirty = Object.keys(changed).length > 0 || sidebarChanged;
  const body: TemplateBody | null = dirty
    ? {
        ...(Object.keys(changed).length ? { perms: changed } : {}),
        ...(sidebarChanged ? { sidebar } : {}),
      }
    : null;
  const dry = useDryRun(body, (b) => putTemplate(selected!.id, b, true));

  const unsaved = useMemo(() => {
    const out = new Set<string>();
    for (const c of categories) {
      if (c.id === 'look') {
        if (sidebarChanged) out.add('look');
      } else if (rowsFor(catalogue, c.id, 'T').some((r) => r.id in changed)) out.add(c.id);
    }
    return out;
  }, [catalogue, categories, changed, sidebarChanged]);

  const pick = async (id: number) => {
    if (id === selected?.id) return;
    if (dirty) {
      const ok = await (window.showConfirmDialog?.({
        title: t('settings.people.templates.leaveTitle', {
          name: selected?.name ?? '',
          defaultValue: 'Leave {{name}} without saving?',
        }),
        message: t('settings.people.templates.leaveMessage', {
          defaultValue: 'The changes you made to it are dropped.',
        }),
        confirmText: t('settings.people.templates.leaveConfirm', {
          defaultValue: 'Drop them',
        }),
        destructive: true,
      }) ?? Promise.resolve(true));
      if (!ok) return;
    }
    setRenaming(null);
    setDeleting(null);
    setSelectedId(id);
  };

  const create = async (from?: Template) => {
    const name = uniqueName(
      from
        ? t('settings.people.templates.copyName', {
            name: from.name,
            defaultValue: '{{name}} copy',
          })
        : t('settings.people.templates.newTemplate', { defaultValue: 'New template' }),
      templates,
    );
    const r = await createTemplate({
      name,
      ...(from ? { from_template_id: from.id, description: from.description ?? undefined } : {}),
    });
    if (!r.ok) {
      toast(r.message, 'error');
      return;
    }
    toast(
      from
        ? t('settings.people.templates.madeName', { name, defaultValue: 'Made {{name}}' })
        : t('settings.people.templates.madeFromAdult', {
            defaultValue: 'New template made from Adult',
          }),
    );
    setSelectedId(r.data.template.id);
    setRenaming({ name: r.data.template.name, description: r.data.template.description ?? '' });
    onSaved();
  };

  const rename = async () => {
    if (!selected || !renaming) return;
    const name = renaming.name.trim();
    if (!name) {
      setRenameError(
        t('settings.people.templates.renameEmpty', { defaultValue: 'Give it a name.' }),
      );
      return;
    }
    const r = await putTemplate(selected.id, { name, description: renaming.description.trim() });
    if (!r.ok) {
      setRenameError(
        r.code === 'duplicate_name'
          ? t('settings.people.templates.renameDuplicate', {
              name,
              defaultValue: "There's already a template called {{name}}.",
            })
          : r.message,
      );
      return;
    }
    setRenaming(null);
    setRenameError(null);
    onSaved();
  };

  const remove = async (reassignTo?: number) => {
    if (!selected) return;
    const r = await deleteTemplate(selected.id, reassignTo);
    if (!r.ok) {
      if (r.code === 'has_followers') {
        setDeleting({
          to: null,
          error: t('settings.people.templates.hasFollowers', {
            defaultValue: 'People still follow it. Pick where they go first.',
          }),
        });
      } else if (r.code === 'signup_template') {
        setDeleting({
          to: null,
          error: t('settings.people.templates.isSignupTemplate', {
            name: selected.name,
            defaultValue: 'New people start as {{name}}. Pick another sign-up template first.',
          }),
        });
      } else setDeleting({ to: deleting?.to ?? null, error: r.message });
      return;
    }
    const moved = r.data.moved.map((m) => m.name);
    toast(
      moved.length
        ? t('settings.people.templates.deletedMoved', {
            name: selected.name,
            list: listWords(moved),
            defaultValue: 'Deleted {{name}}. {{list}} moved.',
          })
        : t('settings.people.templates.deleted', {
            name: selected.name,
            defaultValue: 'Deleted {{name}}',
          }),
    );
    setDeleting(null);
    setSelectedId(templates.find((tpl) => tpl.id !== selected.id)?.id ?? null);
    onSaved();
  };

  const startDelete = async () => {
    if (!selected) return;
    if (selected.id === data.signupTemplateId) {
      setDeleting({
        to: null,
        error: t('settings.people.templates.isSignupTemplate', {
          name: selected.name,
          defaultValue: 'New people start as {{name}}. Pick another sign-up template first.',
        }),
      });
      return;
    }
    if (selected.followers.length) {
      setDeleting({ to: templates.find((tpl) => tpl.id !== selected.id)?.id ?? null, error: null });
      return;
    }
    const ok = await (window.showConfirmDialog?.({
      title: t('settings.people.templates.deleteTitle', {
        name: selected.name,
        defaultValue: 'Delete {{name}}?',
      }),
      message: t('settings.people.templates.deleteMessage', {
        defaultValue: 'Nobody follows it, so nobody changes. This cannot be undone.',
      }),
      confirmText: t('common.action.delete', { defaultValue: 'Delete' }),
      destructive: true,
    }) ?? Promise.resolve(true));
    if (ok) await remove();
  };

  const setSignup = async (id: number) => {
    setSignupError(null);
    const r = await putSignupTemplate(id);
    if (!r.ok) {
      setSignupError(r.message);
      return;
    }
    const name =
      templates.find((tpl) => tpl.id === id)?.name ??
      t('settings.people.templates.that', { defaultValue: 'that' });
    toast(
      t('settings.people.templates.signupSet', {
        name,
        defaultValue: 'New people start as {{name}}',
      }),
    );
    onSaved();
  };

  const save = async () => {
    if (!selected || !body) return;
    setSaving(true);
    setSaveError(null);
    const r = await putTemplate(selected.id, body);
    setSaving(false);
    if (!r.ok) {
      setSaveError(r.message);
      return;
    }
    toast(
      t('settings.people.templates.savedTemplate', {
        name: selected.name,
        defaultValue: '{{name}} saved',
      }),
    );
    onSaved();
  };

  const currentCat = categories.find((c) => c.id === category) ?? categories[0];
  const others = templates.filter((tpl) => tpl.id !== selected?.id);

  return (
    <>
      <div className={css.tcards}>
        {templates.map((tpl) => (
          <button
            key={tpl.id}
            type="button"
            className={css.tcard}
            aria-pressed={tpl.id === selected?.id}
            onClick={() => void pick(tpl.id)}
          >
            <span className={css.tcardN}>
              {tpl.name}
              {tpl.id === data.signupTemplateId ? (
                <span className={`${css.tag} ${css.tagAccent}`}>
                  {t('settings.people.templates.signupTag', { defaultValue: 'Sign-up' })}
                </span>
              ) : null}
            </span>
            <span className={css.tcardD}>
              {tpl.description ||
                t('settings.people.templates.ownTemplate', { defaultValue: 'Your own template.' })}
            </span>
            <Faces template={tpl} data={data} />
          </button>
        ))}
        <button
          type="button"
          className={`${css.tcard} ${css.tcardNew}`}
          onClick={() => void create()}
        >
          <Icon name="plus" />
          {t('settings.people.templates.newTemplate', { defaultValue: 'New template' })}
        </button>
      </div>

      <div className={css.starts}>
        <label>
          <b>
            {t('settings.people.templates.signupLabel', { defaultValue: 'New people start as' })}
          </b>
          <select
            className={css.sel}
            value={data.signupTemplateId ?? ''}
            onChange={(e) => void setSignup(Number(e.target.value))}
          >
            {data.signupTemplateId == null ? (
              <option value="">
                {t('settings.people.templates.signupPick', { defaultValue: 'Pick one' })}
              </option>
            ) : null}
            {templates.map((tpl) => (
              <option key={tpl.id} value={tpl.id}>
                {tpl.name}
              </option>
            ))}
          </select>
        </label>
        <span className={`${css.t2} ${css.wrap}`}>
          {t('settings.people.templates.signupHint', {
            defaultValue: 'when they sign in with Plex or OIDC. Invites pick their own template.',
          })}
        </span>
        {signupError ? <span className={css.error}>{signupError}</span> : null}
      </div>

      {selected && currentCat ? (
        <div className={css.split}>
          <Rail
            label={t('settings.people.templates.railLabel', {
              defaultValue: 'Template categories',
            })}
            idPrefix="ppl-tpl"
            categories={categories}
            current={currentCat.id}
            marked={unsaved}
            markTitle={t('settings.people.templates.notSaved', { defaultValue: 'Not saved yet' })}
            onSelect={setCategory}
          />
          <div id="ppl-tpl-pane" role="tabpanel" aria-labelledby={`ppl-tpl-tab-${currentCat.id}`}>
            <div className={css.paneHead}>
              {renaming ? (
                <div className={css.inline}>
                  <input
                    ref={renameRef}
                    className={css.field}
                    aria-label={t('settings.people.templates.nameAria', {
                      defaultValue: 'Template name',
                    })}
                    maxLength={60}
                    value={renaming.name}
                    onChange={(e) => setRenaming({ ...renaming, name: e.target.value })}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') void rename();
                      if (e.key === 'Escape') setRenaming(null);
                    }}
                  />
                  <input
                    className={css.field}
                    aria-label={t('settings.people.templates.descAria', {
                      defaultValue: "What it's for",
                    })}
                    placeholder={t('settings.people.templates.descPlaceholder', {
                      defaultValue: "What it's for (optional)",
                    })}
                    maxLength={200}
                    style={{ flex: '1 1 260px' }}
                    value={renaming.description}
                    onChange={(e) => setRenaming({ ...renaming, description: e.target.value })}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') void rename();
                      if (e.key === 'Escape') setRenaming(null);
                    }}
                  />
                  <button
                    type="button"
                    className={`${css.btn} ${css.primary}`}
                    onClick={() => void rename()}
                  >
                    {t('settings.people.templates.saveName', { defaultValue: 'Save name' })}
                  </button>
                  <button
                    type="button"
                    className={`${css.btn} ${css.secondary}`}
                    onClick={() => {
                      setRenaming(null);
                      setRenameError(null);
                    }}
                  >
                    {t('common.action.cancel', { defaultValue: 'Cancel' })}
                  </button>
                  {renameError ? (
                    <span className={css.error} role="alert">
                      {renameError}
                    </span>
                  ) : null}
                </div>
              ) : (
                <>
                  <div>
                    <h2 className={css.h2}>{selected.name}</h2>
                    <p className={css.paneSub}>{followersLine(selected, data)}</p>
                  </div>
                  <button
                    type="button"
                    className={css.link}
                    onClick={() =>
                      setRenaming({ name: selected.name, description: selected.description ?? '' })
                    }
                  >
                    {t('settings.people.templates.renameButton', { defaultValue: 'Rename' })}
                  </button>
                  <button type="button" className={css.link} onClick={() => void create(selected)}>
                    {t('settings.people.templates.duplicate', { defaultValue: 'Duplicate' })}
                  </button>
                  <button type="button" className={css.link} onClick={() => void startDelete()}>
                    {t('common.action.delete', { defaultValue: 'Delete' })}
                  </button>
                </>
              )}
            </div>

            {deleting ? (
              <div className={css.reassign} role="alert">
                {deleting.error && !selected.followers.length ? (
                  <span>{deleting.error}</span>
                ) : (
                  <>
                    <span>
                      {deleting.error ? `${deleting.error} ` : ''}
                      <b>{listWords(selected.followers.map((f) => f.name))}</b>
                      {t('settings.people.templates.followsMove', {
                        count: selected.followers.length,
                        template: selected.name,
                        defaultValue_one:
                          ' follows {{template}}. Move them to another template first; their own changes go with them.',
                        defaultValue_other:
                          ' follow {{template}}. Move them all to another template first; their own changes go with them.',
                      })}
                    </span>
                    <select
                      className={css.sel}
                      aria-label={t('settings.people.templates.moveAria', {
                        defaultValue: 'Move them to',
                      })}
                      value={deleting.to ?? ''}
                      onChange={(e) => setDeleting({ ...deleting, to: Number(e.target.value) })}
                    >
                      {others.map((tpl) => (
                        <option key={tpl.id} value={tpl.id}>
                          {tpl.name}
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      className={`${css.btn} ${css.danger}`}
                      disabled={!deleting.to}
                      onClick={() => void remove(deleting.to ?? undefined)}
                    >
                      {t('settings.people.templates.moveAndDelete', {
                        defaultValue: 'Move and delete',
                      })}
                    </button>
                  </>
                )}
                <button
                  type="button"
                  className={`${css.btn} ${css.secondary}`}
                  onClick={() => setDeleting(null)}
                >
                  {t('common.action.cancel', { defaultValue: 'Cancel' })}
                </button>
              </div>
            ) : null}

            {!selected.readable || !selected.perms ? (
              <div className={`${css.note} ${css.noteInfo}`}>
                <Icon name="warn" />
                <span>
                  <b>
                    {t('settings.people.templates.unreadableTitle', {
                      defaultValue: "This template can't be read.",
                    })}
                  </b>{' '}
                  {t('settings.people.templates.unreadableBody', {
                    defaultValue:
                      "Its followers can't be given anything until it is fixed, so they get nothing for now. Move them to another template, then delete it.",
                  })}
                </span>
              </div>
            ) : currentCat.id === 'look' ? (
              <SidebarLook
                template={selected}
                perms={draft}
                catalogue={catalogue}
                features={features}
                error={featuresError}
                value={sidebar}
                onChange={setSidebar}
              />
            ) : (
              <CategoryRows
                catalogue={catalogue}
                category={currentCat.id}
                layer="T"
                values={draft}
                ceiling={data.policy}
                quality={data.quality}
                onChange={(id: string, v: PermValue) => setDraft((d) => ({ ...d, [id]: v }))}
              />
            )}

            <SaveBar
              dirty={dirty}
              checking={dry.checking}
              impact={dry.impact}
              catalogue={catalogue}
              quality={data.quality}
              scope="template"
              error={saveError ?? dry.error}
              saving={saving}
              saveLabel={t('settings.people.templates.saveTemplate', {
                name: selected.name,
                defaultValue: 'Save {{name}}',
              })}
              onDiscard={() => {
                setDraft(selected.perms ?? {});
                setSidebar(sidebarOf(selected));
                setSaveError(null);
              }}
              onSave={() => void save()}
            />
          </div>
        </div>
      ) : (
        <p className={css.empty}>
          {t('settings.people.templates.empty', {
            defaultValue: 'No templates yet. Make one to start.',
          })}
        </p>
      )}
    </>
  );
}
