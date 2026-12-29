/** A form sent with XHR: fetch (and ky) can't say how much of it is out yet. */

/** what the server answered, or null when nothing came back at all */
export class SendError extends Error {
  status: number | null;
  constructor(message: string, status: number | null) {
    super(message);
    this.status = status;
  }
}

export function postForm<T extends { success?: boolean; error?: string }>(
  url: string,
  form: FormData,
  {
    failed,
    onProgress,
    signal,
  }: {
    /** the words when the server said nothing useful */
    failed: (status: number | null) => string;
    onProgress?: (fraction: number) => void;
    signal?: AbortSignal;
  },
): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', url);
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && onProgress) onProgress(event.loaded / event.total);
    };
    xhr.onload = () => {
      let payload: T | null = null;
      try {
        payload = JSON.parse(xhr.responseText) as T;
      } catch {
        payload = null;
      }
      if (xhr.status >= 200 && xhr.status < 300 && payload?.success) resolve(payload);
      else reject(new SendError(payload?.error || failed(xhr.status), xhr.status));
    };
    xhr.onerror = () => reject(new SendError(failed(null), null));
    xhr.onabort = () => reject(new DOMException('stopped', 'AbortError'));
    signal?.addEventListener('abort', () => xhr.abort(), { once: true });
    xhr.send(form);
  });
}
