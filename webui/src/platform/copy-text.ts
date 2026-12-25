/** the way that works on plain http, where the browser has no clipboard */
function theOldWay(text: string): boolean {
  try {
    const area = document.createElement('textarea');
    area.value = text;
    area.setAttribute('readonly', '');
    area.style.position = 'fixed';
    area.style.opacity = '0';
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand('copy');
    area.remove();
    return ok;
  } catch {
    return false;
  }
}

/** On the clipboard? For a button that says so itself. */
export async function putOnClipboard(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    /* fall through to the old way */
  }
  return theOldWay(text);
}

/**
 * Copy text with a toast. navigator.clipboard is missing on plain-http lan
 * installs, so fall back to the old execCommand path before giving up.
 */
export function copyText(text: string, done = 'Copied'): void {
  const legacy = () => {
    const ok = theOldWay(text);
    window.showToast?.(ok ? done : 'Copy not supported here', ok ? 'success' : 'info');
  };
  if (navigator.clipboard) {
    void navigator.clipboard
      .writeText(text)
      .then(() => window.showToast?.(done, 'success'), legacy);
  } else {
    legacy();
  }
}
