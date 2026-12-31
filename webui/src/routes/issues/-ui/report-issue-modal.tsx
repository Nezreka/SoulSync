import { useForm } from '@tanstack/react-form';
import { useMutation } from '@tanstack/react-query';
import { useMemo } from 'react';
import { z } from 'zod';

import { DialogBody, DialogFooter, DialogFrame, DialogHeader } from '@/components/dialog';
import {
  Button,
  FormError,
  FormField,
  OptionButton,
  OptionButtonGroup,
  OptionCard,
  OptionCardGroup,
  TextArea,
  TextInput,
} from '@/components/form';
import { Show } from '@/components/primitives';
import { t as i18nT, useTranslation } from '@/i18n';

import type { IssueReportPayload } from '../-issues.types';

import { createIssue, createIssueToast } from '../-issues.api';
import {
  createDefaultIssueTitle,
  getIssueCategoriesForEntity,
  ISSUE_PRIORITY_META,
} from '../-issues.helpers';
import { ISSUE_CATEGORY_VALUES, ISSUE_PRIORITY_VALUES } from '../-issues.types';
import styles from './issue-detail-modal.module.css';

export function ReportIssueModal({
  isAdmin,
  onClose,
  onSubmitted,
  payload,
  profileId,
}: {
  isAdmin: boolean;
  onClose: () => void;
  onSubmitted: () => void;
  payload: IssueReportPayload;
  profileId: number;
}) {
  const { t } = useTranslation();
  const categories = useMemo(
    () => getIssueCategoriesForEntity(payload.entityType),
    [payload.entityType],
  );

  const createMutation = useMutation({
    mutationFn: async (values: ReportIssueFormValues) =>
      createIssue(
        {
          entity_type: payload.entityType,
          entity_id: String(payload.entityId),
          category: values.category,
          title: values.title,
          description: values.description,
          // members don't pick priority, the admin does when triaging
          priority: isAdmin ? values.priority : undefined,
        },
        // a game's report goes to the games side's issues
        payload.entityType === 'game' ? 'games' : 'music',
      ),
    onSuccess: (result) => {
      const toast = createIssueToast(result);
      notify(toast.message, toast.type);
      onSubmitted();
    },
  });

  const form = useForm({
    defaultValues: DEFAULT_REPORT_ISSUE_VALUES,
    validators: {
      onSubmit: ({ value }) => validateReportIssueForm(profileId, value),
    },
    onSubmit: async ({ value, formApi }) => {
      const normalizedValues = normalizeReportIssueFormValues(value);

      createMutation.reset();
      formApi.setErrorMap({ onSubmit: undefined });

      try {
        await createMutation.mutateAsync(normalizedValues);
      } catch (mutationError) {
        const message =
          mutationError instanceof Error
            ? mutationError.message
            : t('issues.api.submitFailed', { defaultValue: 'Failed to submit issue' });
        formApi.setErrorMap({ onSubmit: message });
        notify(message, 'error');
        throw mutationError;
      }
    },
  });

  return (
    <DialogFrame
      open={true}
      onOpenChange={(nextOpen) => {
        if (!nextOpen) {
          onClose();
        }
      }}
      className={styles.reportIssueDialog}
    >
      <DialogHeader
        title={reportIssueTitle(payload.entityType)}
        closeLabel={t('issues.report.close', { defaultValue: 'Close report issue modal' })}
      />
      <DialogBody>
        <form
          className={styles.reportIssueForm}
          onSubmit={(event) => {
            event.preventDefault();
            event.stopPropagation();
            void form.handleSubmit().catch(() => undefined);
          }}
        >
          <div className={styles.reportIssueEntityInfo}>
            <div className={styles.reportIssueEntityName}>{payload.entityName}</div>
            <Show when={payload.artistName}>
              {(artistName) => (
                <div className={styles.reportIssueEntityArtist}>
                  {artistName}
                  <Show when={payload.albumTitle}>{(albumTitle) => ` - ${albumTitle}`}</Show>
                </div>
              )}
            </Show>
          </div>

          <FormField
            label={t('issues.report.categoryLabel', { defaultValue: "What's the problem?" })}
            helperText={t('issues.report.categoryHelp', {
              defaultValue: 'Pick the closest match for the report.',
            })}
          >
            <form.Field name="category">
              {(field) => (
                <OptionCardGroup>
                  {categories.map(([category, meta]) => (
                    <OptionCard
                      key={category}
                      description={meta.description}
                      icon={meta.icon}
                      onClick={() => {
                        field.handleChange(category);
                        createMutation.reset();
                        form.setErrorMap({ onSubmit: undefined });
                        if (!form.getFieldMeta('title')?.isTouched) {
                          form.setFieldValue(
                            'title',
                            createDefaultIssueTitle(category, payload.entityName),
                            { dontUpdateMeta: true },
                          );
                        }
                      }}
                      selected={field.state.value === category}
                      title={meta.label}
                    />
                  ))}
                </OptionCardGroup>
              )}
            </form.Field>
          </FormField>

          <form.Subscribe selector={(state) => state.values.category}>
            {(selectedCategory) => (
              <Show when={selectedCategory}>
                <>
                  <form.Field name="title">
                    {(field) => (
                      <FormField
                        helperText={t('issues.report.titleHelp', {
                          defaultValue: 'A short summary that makes the problem obvious.',
                        })}
                        htmlFor="report-issue-title-input"
                        label={t('issues.report.titleLabel', { defaultValue: 'Title' })}
                      >
                        <TextInput
                          id="report-issue-title-input"
                          maxLength={200}
                          onBlur={field.handleBlur}
                          onChange={(event) => {
                            field.handleChange(event.target.value);
                            createMutation.reset();
                            form.setErrorMap({ onSubmit: undefined });
                          }}
                          placeholder={t('issues.report.titlePlaceholder', {
                            defaultValue: 'Brief summary of the issue...',
                          })}
                          value={field.state.value}
                        />
                      </FormField>
                    )}
                  </form.Field>

                  <form.Field name="description">
                    {(field) => (
                      <FormField
                        helperText={t('issues.report.detailsHelp', {
                          defaultValue: 'Include any details that will help triage the issue.',
                        })}
                        htmlFor="report-issue-desc-input"
                        label={t('issues.report.detailsLabel', { defaultValue: 'Details' })}
                      >
                        <TextArea
                          id="report-issue-desc-input"
                          maxLength={2000}
                          onBlur={field.handleBlur}
                          onChange={(event) => field.handleChange(event.target.value)}
                          placeholder={t('issues.report.detailsPlaceholder', {
                            defaultValue: "Provide more details about what's wrong...",
                          })}
                          rows={4}
                          value={field.state.value}
                        />
                      </FormField>
                    )}
                  </form.Field>

                  <Show when={isAdmin}>
                    <form.Field name="priority">
                      {(field) => (
                        <FormField
                          helperText={t('issues.report.priorityHelp', {
                            defaultValue: 'Set the urgency if this needs faster attention.',
                          })}
                          label={t('issues.common.priority', { defaultValue: 'Priority' })}
                        >
                          <OptionButtonGroup>
                            {ISSUE_PRIORITY_VALUES.map((priority) => (
                              <OptionButton
                                key={priority}
                                onClick={() => field.handleChange(priority)}
                                selected={field.state.value === priority}
                              >
                                {ISSUE_PRIORITY_META[priority].label}
                              </OptionButton>
                            ))}
                          </OptionButtonGroup>
                        </FormField>
                      )}
                    </form.Field>
                  </Show>
                </>
              </Show>
            )}
          </form.Subscribe>

          <form.Subscribe selector={(state) => state.errors}>
            {(errors) => {
              const error = getReportIssueFormError(errors);
              return <FormError message={error} />;
            }}
          </form.Subscribe>

          <DialogFooter>
            <Button className={styles.modalButtonSecondary} type="button" onClick={onClose}>
              {t('issues.common.cancel', { defaultValue: 'Cancel' })}
            </Button>
            <form.Subscribe
              selector={(state) => ({
                category: state.values.category,
                isSubmitting: state.isSubmitting,
                title: state.values.title,
              })}
            >
              {(state) => {
                const isSubmitting = state.isSubmitting || createMutation.isPending;
                return (
                  <Button
                    className={styles.modalButtonPrimary}
                    type="submit"
                    disabled={!state.category || !state.title.trim() || isSubmitting}
                  >
                    {isSubmitting
                      ? t('issues.report.submitting', { defaultValue: 'Submitting...' })
                      : t('issues.report.submit', { defaultValue: 'Submit Issue' })}
                  </Button>
                );
              }}
            </form.Subscribe>
          </DialogFooter>
        </form>
      </DialogBody>
    </DialogFrame>
  );
}

const DEFAULT_REPORT_ISSUE_VALUES: ReportIssueFormValues = {
  category: '',
  description: '',
  priority: 'normal',
  title: '',
};

/** built per check: a message reads in the language the page was opened in */
function reportIssueFormSchema() {
  return z.object({
    category: z
      .string()
      .trim()
      .pipe(
        z.enum(ISSUE_CATEGORY_VALUES, {
          error: i18nT('issues.report.errors.category', {
            defaultValue: 'Please select an issue category',
          }),
        }),
      ),
    description: z.string().trim(),
    priority: z.enum(ISSUE_PRIORITY_VALUES),
    title: z
      .string()
      .trim()
      .min(
        1,
        i18nT('issues.report.errors.title', {
          defaultValue: 'Please provide a title for the issue',
        }),
      ),
  });
}

type ReportIssueFormValues = z.input<ReturnType<typeof reportIssueFormSchema>>;
type NormalizedReportIssueFormValues = z.output<ReturnType<typeof reportIssueFormSchema>>;

/** the dialog's title names the kind of thing being reported */
function reportIssueTitle(entityType: IssueReportPayload['entityType']): string {
  if (entityType === 'game') {
    return i18nT('issues.report.titleGame', { defaultValue: 'Report a problem with this game' });
  }
  if (entityType === 'track') {
    return i18nT('issues.report.titleTrack', {
      defaultValue: 'Report a problem with this track',
    });
  }
  if (entityType === 'album') {
    return i18nT('issues.report.titleAlbum', {
      defaultValue: 'Report a problem with this album',
    });
  }
  return i18nT('issues.report.titleArtist', {
    defaultValue: 'Report a problem with this artist',
  });
}

function notify(message: string, type: 'success' | 'error' | 'warning' | 'info' = 'info') {
  window.showToast?.(message, type);
}

function normalizeReportIssueFormValues(
  values: ReportIssueFormValues,
): NormalizedReportIssueFormValues {
  return reportIssueFormSchema().parse(values);
}

function validateReportIssueForm(
  profileId: number,
  values: ReportIssueFormValues,
): string | undefined {
  if (!profileId) {
    return i18nT('issues.report.errors.profileLoading', {
      defaultValue: 'Profile is still loading',
    });
  }
  const result = reportIssueFormSchema().safeParse(values);
  if (result.success) return undefined;
  return (
    result.error.issues[0]?.message ||
    i18nT('issues.report.errors.unable', { defaultValue: 'Unable to submit this issue' })
  );
}

function getReportIssueFormError(errors: Array<unknown>): string {
  const error = errors.find(Boolean);
  if (!error) return '';
  if (typeof error === 'string') return error;
  if (error instanceof Error) return error.message;
  if (typeof error === 'number' || typeof error === 'boolean' || typeof error === 'bigint') {
    return String(error);
  }
  return i18nT('issues.report.errors.unable', { defaultValue: 'Unable to submit this issue' });
}
