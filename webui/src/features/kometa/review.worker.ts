import type { Wanted } from './analysis';
import type { Source } from './files';

import { ReviewError } from './errors';
import { readSources } from './files';
import { extend } from './place';

/** files to read, or text already read (from the server's folder, or a link) */
export interface Job {
  have: Source[];
  files?: File[];
  texts?: Source[];
  into?: Wanted;
}

self.onmessage = async ({ data }: MessageEvent<Job>) => {
  try {
    const given = data.texts ?? (await readSources(data.files ?? []));
    // the first selection is the configuration as it stands; later ones fill it in
    self.postMessage(data.have.length ? extend(data.have, given, data.into) : extend(given, []));
  } catch (error) {
    // Never forward parser excerpts or archive library diagnostics.
    self.postMessage({
      error:
        error instanceof ReviewError
          ? error.message
          : 'Could not read this selection. Check the archive and UTF-8 YAML files.',
    });
  }
};
