import { constants, copyFileSync, mkdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { copyPinnedRuntime } from './copy-pinned-runtime.mjs';

const [source, destination, licenseDirectory] = process.argv.slice(2);
if (process.argv.length !== 5) {
  throw new Error('Usage: node scripts/package-llama-vulkan.mjs SOURCE DESTINATION LICENSE-DIRECTORY');
}

const vendor = new URL('../vendor/llama-vulkan/', import.meta.url);
const manifestFile = new URL('manifest.json', vendor);
const manifest = JSON.parse(readFileSync(manifestFile, 'utf8'));
const artifacts = manifest.files.map(({ path, bytes, sha256, executable }) => ({
  path: `runtime/${path}`,
  type: 'file',
  bytes,
  sha256,
  executable,
}));

// The upstream aliases are represented by hash-verified regular files.
copyPinnedRuntime(source, artifacts, destination);
copyFileSync(manifestFile, join(destination, 'manifest.json'), constants.COPYFILE_EXCL);

mkdirSync(licenseDirectory, { recursive: true });
for (const filename of ['LICENSE', 'THIRD_PARTY_NOTICES.txt']) {
  copyFileSync(new URL(filename, vendor), join(licenseDirectory, filename), constants.COPYFILE_EXCL);
}
