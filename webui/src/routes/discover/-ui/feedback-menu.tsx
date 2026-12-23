import { QueryClientContext } from '@tanstack/react-query';
import { useContext, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { Explanation } from '../-discover.explanation';

import { type FeedbackAction, type FeedbackEntity, postDiscoverFeedback } from '../-discover.api';
import { ActionMenu, type ActionMenuItem } from '../../artist-detail/-ui/action-menu';

/**
 * The ⋯ on a recommendation: save for later, more like this, less like this,
 * not now, block.
 *
 * The answer is stored with the explanation the item was shown with, which is
 * how "less like this" knows which seed brought it. More and less re-rank the
 * artist shelves; not now and block hide the item everywhere (the server
 * filters every discover surface), so the card goes at once instead of
 * waiting for the refetch.
 */

export const NOT_NOW_DAYS = 30;

export function feedbackToast(action: FeedbackAction, entity: FeedbackEntity): string {
  const artist = entity.type === 'artist' ? entity.name : entity.artist_name || entity.name;
  switch (action) {
    case 'save':
      return i18nT('discover.feedback.savedToast', { defaultValue: 'Saved to your inbox' });
    case 'more':
      return i18nT('discover.feedback.moreToast', {
        name: entity.name,
        defaultValue: "You'll see more like {{name}}",
      });
    case 'less':
      return i18nT('discover.feedback.lessToast', {
        name: entity.name,
        defaultValue: "You'll see less like {{name}}",
      });
    case 'not_now':
      return i18nT('discover.feedback.notNowToast', {
        days: NOT_NOW_DAYS,
        defaultValue: 'Hidden for {{days}} days',
      });
    case 'block':
      return i18nT('discover.feedback.blockedToast', {
        artist,
        defaultValue: 'Blocked {{artist}}',
      });
  }
}

export function feedbackItems(
  entity: FeedbackEntity,
  answer: (action: FeedbackAction) => void,
): ActionMenuItem[] {
  const artist = entity.type === 'artist' ? entity.name : entity.artist_name || entity.name;
  return [
    {
      key: 'save',
      label: i18nT('discover.feedback.saveForLater', { defaultValue: 'Save for later' }),
      title: i18nT('discover.feedback.saveTitle', { defaultValue: 'Keep it in your inbox' }),
      className: 'discover-feedback-save',
      onSelect: () => answer('save'),
    },
    {
      key: 'more',
      label: i18nT('discover.feedback.moreLikeThis', { defaultValue: 'More like this' }),
      className: 'discover-feedback-more',
      onSelect: () => answer('more'),
    },
    {
      key: 'less',
      label: i18nT('discover.feedback.lessLikeThis', { defaultValue: 'Less like this' }),
      className: 'discover-feedback-less',
      onSelect: () => answer('less'),
    },
    {
      key: 'not_now',
      label: i18nT('discover.feedback.notNow', { defaultValue: 'Not now' }),
      title: i18nT('discover.feedback.notNowTitle', {
        days: NOT_NOW_DAYS,
        defaultValue: 'Hide it for {{days}} days',
      }),
      className: 'discover-feedback-not-now',
      onSelect: () => answer('not_now'),
    },
    {
      key: 'block',
      label: i18nT('discover.feedback.blockArtist', {
        artist,
        defaultValue: 'Block {{artist}}',
      }),
      title: i18nT('discover.feedback.blockTitle', {
        defaultValue: 'Never recommend or download this artist',
      }),
      className: 'discover-feedback-block',
      danger: true,
      onSelect: () => answer('block'),
    },
  ];
}

export function FeedbackMenu({
  entity,
  explanation,
  onHidden,
  className,
}: {
  entity: FeedbackEntity;
  explanation?: Explanation;
  /** Not now or block landed: the caller drops the card. */
  onHidden?: () => void;
  className?: string;
}) {
  const { t } = useTranslation();
  // optional: the menu still records an answer where no query client is mounted
  const queryClient = useContext(QueryClientContext);
  const [busy, setBusy] = useState(false);

  const answer = (action: FeedbackAction) => {
    if (busy) return;
    setBusy(true);
    postDiscoverFeedback({ action, entity, explanation })
      .then((res) => {
        if (res.success === false) throw new Error(res.error || 'not saved');
        window.showToast?.(feedbackToast(action, entity), 'success');
        if (action === 'not_now' || action === 'block') onHidden?.();
        // hiding can touch any shelf; more and less re-rank the artist ones;
        // a save lands in the inbox, whose nav badge polls on its own timer
        if (action === 'save') window.refreshDiscoverInboxBadge?.();
        void queryClient?.invalidateQueries({ queryKey: ['discover'] });
      })
      .catch(() => {
        window.showToast?.(
          t('discover.feedback.saveFailed', {
            defaultValue: "Couldn't save that. Try again in a moment.",
          }),
          'error',
        );
      })
      .finally(() => setBusy(false));
  };

  return (
    <ActionMenu
      items={feedbackItems(entity, answer)}
      className="discover-feedback-menu"
      trigger={({ onClick, ...props }) => (
        <button
          type="button"
          {...props}
          className={`discover-feedback-trigger${className ? ` ${className}` : ''}`}
          aria-label={t('discover.feedback.triggerAria', {
            name: entity.name,
            defaultValue: 'Tell discovery about {{name}}',
          })}
          title={t('discover.feedback.triggerTitle', {
            defaultValue: 'More like this, less like this, not now, block',
          })}
          disabled={busy}
          onClick={(e) => {
            // the cards are links: the menu opens, the card does not navigate
            e.preventDefault();
            onClick(e);
          }}
        >
          ⋯
        </button>
      )}
    />
  );
}
