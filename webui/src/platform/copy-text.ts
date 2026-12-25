/**
 * Copy text with a toast. navigator.clipboard is missing on plain-http lan
 * installs, so fall back to the old execCommand path before giving up.
 */
export function copyText(text: string, done = 'Copied'): void {
  const legacy = () => {
    try {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand('copy');
      document.body.removeChild(ta);
      window.showToast?.(ok ? done : 'Copy not supported here', ok ? 'success' : 'info');
    } catch {
      window.showToast?.('Copy not supported here', 'info');
    }
  };
  if (navigator.clipboard) {
    void navigator.clipboard
      .writeText(text)
      .then(() => window.showToast?.(done, 'success'), legacy);
  } else {
    legacy();
  }
}
