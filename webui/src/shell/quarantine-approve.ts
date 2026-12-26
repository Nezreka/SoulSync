/**
 * approving a quarantined copy of a song that has a file by now (#3040).
 *
 * the server doesn't put it next to the other file any more: asked with
 * `ask`, it says what the two are, and the person picks. every approve button
 * goes through here, so they all ask the same.
 */

interface CopyFacts {
  quality?: string;
  duration_ms?: number | null;
  size?: number | null;
  verified?: boolean;
}

export interface ApproveAnswer {
  success?: boolean;
  error?: string;
  needs_choice?: boolean;
  library_copy?: CopyFacts;
  this_copy?: CopyFacts;
}

function facts(copy: CopyFacts = {}): string {
  const seconds = Math.round((copy.duration_ms || 0) / 1000);
  return [
    copy.quality,
    seconds ? `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}` : '',
    copy.size ? `${(copy.size / 1024 / 1024).toFixed(1)} MB` : '',
    copy.verified ? 'verified' : '',
  ]
    .filter(Boolean)
    .join(', ');
}

/** `post` sends one approve with these extra fields. null: the person changed their mind */
export async function approveQuarantined<T extends ApproveAnswer>(
  post: (extra: Record<string, unknown>) => Promise<T>,
): Promise<T | null> {
  const answer = await post({ ask: true });
  if (!answer.needs_choice) return answer;
  const picked = await window.showChoiceDialog?.({
    title: 'You have this song already',
    message: [
      `In your library: ${facts(answer.library_copy)}`,
      `This copy: ${facts(answer.this_copy)}`,
      '',
      'If you replace it, the old file goes to the deleted files, where you can get it back.',
    ].join('\n'),
    confirmText: 'Replace it',
    altText: 'Keep both',
    cancelText: 'Cancel',
  });
  if (!picked) return null;
  return post({ library_copy: picked === 'alt' ? 'keep_both' : 'replace' });
}
