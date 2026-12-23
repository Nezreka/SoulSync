/** a question before something is gone, in the app's own dialog */
export async function askFirst(options: {
  title: string;
  message: string;
  confirmText: string;
  destructive?: boolean;
}): Promise<boolean> {
  if (window.showConfirmDialog)
    return window.showConfirmDialog({ cancelText: 'Cancel', ...options });
  return window.confirm(options.message);
}
