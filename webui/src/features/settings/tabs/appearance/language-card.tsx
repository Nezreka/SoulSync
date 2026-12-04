import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { availablePacks, setLanguage, type LanguagePack } from '@/i18n';

import { Btn, Card, FieldLine, Note, Row, Select } from '../../ui';

type LanguageOption = { value: string; label: string };

type ProfileContext = { profileId: number; isAdmin: boolean };

type Shell = Window & {
  getCurrentProfileContext?: () => ProfileContext | null;
  showToast?: (message: string, type?: string) => void;
  showConfirmDialog?: (options: {
    title: string;
    message: string;
    confirmText?: string;
    cancelText?: string;
    destructive?: boolean;
  }) => Promise<boolean>;
};

/** Language names are written in their own language — a person looking for
 *  Russian should not have to read "Russian" in English. */
const LANGUAGE_NAMES: Record<string, string> = {
  en: 'English',
  ru: 'Русский',
  de: 'Deutsch',
  fr: 'Français',
  es: 'Español',
  it: 'Italiano',
  pt: 'Português',
  pl: 'Polski',
  uk: 'Українська',
  zh: '中文',
  ja: '日本語',
  ko: '한국어',
};

function nameFor(code: string): string {
  if (LANGUAGE_NAMES[code]) return LANGUAGE_NAMES[code];
  try {
    // the browser knows every tag; the map above only covers the common ones
    return new Intl.DisplayNames([code], { type: 'language' }).of(code) || code.toUpperCase();
  } catch {
    return code.toUpperCase();
  }
}

/** The app's confirm sheet, not `window.confirm` — the native dialog ignores the
 *  app's styling, blocks the tab and cannot be translated by the page. */
function ask(opts: {
  title: string;
  message: string;
  confirmText?: string;
  cancelText?: string;
}): Promise<boolean> {
  const shell = window as Shell;
  if (typeof shell.showConfirmDialog === 'function') {
    return shell.showConfirmDialog({ ...opts, destructive: true });
  }
  return Promise.resolve(window.confirm(opts.message));
}

/** The language picker, download and upload controls (Settings → Appearance). */
export function LanguageCard() {
  const { t, i18n } = useTranslation();
  const [packs, setPacks] = useState<LanguagePack[]>(() => availablePacks());
  // Uploading, removing and resetting are admin-only on the server; showing the
  // controls to everyone else just gives them a 403.
  const isAdmin = (window as Shell).getCurrentProfileContext?.()?.isAdmin === true;

  const languages: LanguageOption[] = packs.map((pack) => ({
    value: pack.code,
    label:
      pack.coverage > 0 && pack.coverage < 1
        ? `${nameFor(pack.code)} — ${Math.round(pack.coverage * 100)}%`
        : nameFor(pack.code),
  }));
  const current = i18n.language || 'en';

  // The list travels in the page payload, so opening the tab fetches nothing; a
  // pack written by hand appears after the reload that follows a write.

  const download = () => {
    const link = document.createElement('a');
    link.href = `/api/i18n/${encodeURIComponent(current)}/download`;
    link.download = `${current}.json`;
    document.body.appendChild(link);
    link.click();
    link.remove();
  };

  const remove = async (pack: LanguagePack) => {
    const confirmed = await ask({
      title: t('common.action.delete'),
      message: t('common.language.removeAsk', { name: nameFor(pack.code) }),
      confirmText: t('common.action.confirm'),
      cancelText: t('common.action.cancel'),
    });
    if (!confirmed) return;
    try {
      const response = await fetch(`/api/i18n/${encodeURIComponent(pack.code)}`, {
        method: 'DELETE',
        credentials: 'same-origin',
      });
      const data = (await response.json()) as { success?: boolean; error?: string };
      if (!response.ok || !data.success) {
        window.showToast?.(data.error || t('common.language.removeFailed'), 'error');
        return;
      }
      setPacks((list) => list.filter((p) => p.code !== pack.code));
      window.showToast?.(t('common.language.removed', { name: nameFor(pack.code) }), 'success');
    } catch {
      window.showToast?.(t('common.language.removeFailed'), 'error');
    }
  };

  /** Remove every uploaded pack: the interface goes back to what the app ships. */
  const resetAll = async () => {
    const confirmed = await ask({
      title: t('common.language.resetAll'),
      message: t('common.language.resetAllAsk'),
      confirmText: t('common.action.confirm'),
      cancelText: t('common.action.cancel'),
    });
    if (!confirmed) return;
    try {
      const response = await fetch('/api/i18n/reset', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify({}),
      });
      const data = (await response.json()) as {
        success?: boolean;
        removed?: string[];
        error?: string;
      };
      if (!response.ok || !data.success) {
        window.showToast?.(data.error || t('common.language.removeFailed'), 'error');
        return;
      }
      window.showToast?.(
        t('common.language.resetDone', { count: data.removed?.length ?? 0 }),
        'success',
      );
      location.reload();
    } catch {
      window.showToast?.(t('common.language.removeFailed'), 'error');
    }
  };

  /** Drop the pack on top of this language and fall back to what ships. */
  const restore = async () => {
    const confirmed = await ask({
      title: t('common.language.restore'),
      message: t('common.language.restoreAsk', { name: nameFor(current) }),
      confirmText: t('common.action.confirm'),
      cancelText: t('common.action.cancel'),
    });
    if (!confirmed) return;
    try {
      const response = await fetch(`/api/i18n/${encodeURIComponent(current)}`, {
        method: 'DELETE',
        credentials: 'same-origin',
      });
      const data = (await response.json()) as { success?: boolean; error?: string };
      if (!response.ok || !data.success) {
        window.showToast?.(data.error || t('common.language.removeFailed'), 'error');
        return;
      }
      location.reload();
    } catch {
      window.showToast?.(t('common.language.removeFailed'), 'error');
    }
  };

  const upload = async (file: File) => {
    try {
      const bundle = JSON.parse(await file.text()) as { language?: string; namespaces?: unknown };
      // the file name wins: renaming ru.json to de.json is how one retargets a pack
      const fromName = file.name.replace(/\.[^.]*$/, '').split('_')[0];
      const language = fromName || bundle.language || current;
      const response = await fetch('/api/i18n/upload', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify({ language, namespaces: bundle.namespaces, _filename: file.name }),
      });
      const data = (await response.json()) as { success?: boolean; error?: string };
      if (!response.ok || !data.success) {
        window.showToast?.(data.error || t('common.language.uploadFailed'), 'error');
        return;
      }
      window.showToast?.(t('common.language.uploaded'), 'success');
      await setLanguage(language);
      location.reload();
    } catch (error) {
      window.showToast?.(`${t('common.language.uploadFailed')}: ${String(error)}`, 'error');
    }
  };

  return (
    <Card title={t('common.language.title')} hint={t('common.language.hint')}>
      <Row field label={t('common.language.label')} htmlFor="i18n-language">
        <Select
          id="i18n-language"
          value={current}
          options={languages}
          onChange={(event) => {
            void setLanguage(event.target.value).then(() => location.reload());
          }}
        />
      </Row>
      <Row label={t('common.language.download')} help={t('common.language.downloadHint')}>
        <FieldLine>
          <Btn small kind="ghost" onClick={download}>
            {t('common.action.download')} {current}.json
          </Btn>
          {isAdmin && packs.find((pack) => pack.code === current)?.removable ? (
            <Btn small kind="ghost" onClick={() => void restore()}>
              {t('common.language.restore')}
            </Btn>
          ) : null}
        </FieldLine>
      </Row>
      {isAdmin && packs.some((pack) => pack.removable) ? (
        <Row label={t('common.language.installed')} help={t('common.language.installedHint')}>
          <FieldLine>
            {packs
              .filter((pack) => pack.removable)
              .map((pack) => (
                <Btn key={pack.code} small kind="ghost" onClick={() => void remove(pack)}>
                  {nameFor(pack.code)} ✕
                </Btn>
              ))}
          </FieldLine>
        </Row>
      ) : null}
      {isAdmin && packs.some((pack) => pack.removable) ? (
        <Row label={t('common.language.resetAll')} help={t('common.language.resetAllHint')}>
          <FieldLine>
            <Btn small kind="danger" onClick={() => void resetAll()}>
              {t('common.language.resetAllButton')}
            </Btn>
          </FieldLine>
        </Row>
      ) : null}
      <Note>{t('common.language.restart')}</Note>
      {isAdmin ? (
        <Row label={t('common.language.upload')} help={t('common.language.uploadHint')}>
          <FieldLine>
            <input
              type="file"
              accept=".json,application/json"
              onChange={(event) => {
                const file = event.target.files?.[0];
                if (file) void upload(file);
                event.target.value = '';
              }}
            />
          </FieldLine>
        </Row>
      ) : null}
    </Card>
  );
}
