import { constants, copyFileSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { copyPinnedRuntime } from './copy-pinned-runtime.mjs';

const [source, destination] = process.argv.slice(2);
if (!source || !destination) {
  throw new Error('Usage: node scripts/package-doom.mjs SOURCE DESTINATION');
}

const lockFile = new URL('./doom-runtime.lock.json', import.meta.url);
const lock = JSON.parse(readFileSync(lockFile, 'utf8'));
const assets = lock.assets.map(({ name, bytes, sha256 }) => ({ path: name, type: 'file', bytes, sha256 }));
copyPinnedRuntime(source, assets, destination);
copyFileSync(lockFile, join(destination, 'runtime-manifest.json'), constants.COPYFILE_EXCL);
