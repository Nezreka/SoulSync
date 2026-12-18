import { analyze } from './analysis';
import { ReviewError } from './errors';
import { readSources } from './files';

self.onmessage = async ({ data }: MessageEvent<File[]>) => {
  try {
    const report = analyze(await readSources(data));
    self.postMessage({ report });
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
