import { unzipSync } from 'fflate';

import { ReviewError } from './errors';

const MB = 1024 * 1024;
const yaml = /\.ya?ml$/i;
export const LIMITS = { files: 512, total: 16 * MB };

export interface Source {
  path: string;
  text: string;
}

// Only names inside the selection. Never resolve a path against the host.
function relative(name: string) {
  const path = name.replaceAll('\\', '/').normalize('NFC');
  if (
    /^\/|^[a-z]:|\p{Cc}/iu.test(path) ||
    path.split('/').some((part) => !part || part === '..' || part === '.')
  ) {
    throw new ReviewError('Unsafe path. Select a folder containing only relative YAML paths.');
  }
  return path;
}

export async function readSources(files: File[]): Promise<Source[]> {
  if (files.length > 1 && files.some((f) => /\.zip$/i.test(f.name)))
    throw new ReviewError('Choose one ZIP or select YAML files separately.');
  const names = new Set<string>();
  let total = 0;
  function reserve(name: string, size: number) {
    const path = relative(name);
    if (names.has(path))
      throw new ReviewError('Duplicate YAML path. Choose a single configuration tree.');
    names.add(path);
    total += size;
    if (names.size > LIMITS.files || size > 2 * MB || total > LIMITS.total || path.length > 512) {
      throw new ReviewError('Select up to 512 YAML files, 2 MiB each and 16 MiB total.');
    }
    return path;
  }
  const result: Source[] = [];
  const decoder = new TextDecoder('utf-8', { fatal: true });
  function add(path: string, bytes: Uint8Array) {
    result.push({ path, text: decoder.decode(bytes) });
  }
  if (files.length === 1 && /\.zip$/i.test(files[0].name)) {
    if (files[0].size > 32 * MB)
      throw new ReviewError('ZIP exceeds 32 MiB. Choose the configuration folder without artwork.');
    const sizes = new Map<string, number>();
    const contents = unzipSync(new Uint8Array(await files[0].arrayBuffer()), {
      filter(entry) {
        if (!yaml.test(entry.name)) return false;
        sizes.set(reserve(entry.name, entry.originalSize), entry.originalSize);
        return true;
      },
    });
    for (const [name, bytes] of Object.entries(contents)) {
      const path = relative(name);
      if (sizes.get(path) !== bytes.length) throw new ReviewError('Invalid ZIP member size.');
      add(path, bytes);
    }
  } else {
    for (const file of files) {
      if (!yaml.test(file.name)) continue;
      const path = reserve(file.webkitRelativePath || file.name, file.size);
      add(path, new Uint8Array(await file.arrayBuffer()));
    }
  }
  if (!result.length) throw new ReviewError('There are no YAML files in that.');
  return result.sort((a, b) => a.path.localeCompare(b.path, 'en'));
}
